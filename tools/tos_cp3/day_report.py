#!/usr/bin/env python3
"""`sts tos day` — tenant·날짜별 진입·청산·손익·보유·미해결을 한 표로(읽기 전용).

계획 ``docs/plans/2026-11-29-tos-full-loop-trial-plan.md`` §4 A3. 세는 규칙은 새로
만들지 않는다 — 체결·FIFO 손익·집계 밖은 :mod:`tools.tos_cp3.perf`, 부팅 결과와
포지션 값 부재는 :mod:`tools.tos_cp3.status_board`, 역할과 종목명은
``config/tos_stock_tenants/TENANTS.yaml``, 리비전은 세션의 ``finality.yaml``
(``source_revision``)이다. ``--json`` 은 ``tos-days/1`` 계약
(``docs/plans/2026-11-29-kimi-ux-briefs.md`` K1)이다.

읽기 전용이다. sqlite 는 ``perf``/``status_board`` 의 리더(``file:…?mode=ro``)로만
열고, 쓰는 것은 ``sts tos export-days`` 의 목적지 문서 하나뿐이다.

잎은 **세대**로 읽는다. 규칙을 바꿔 잎을 새로 열면 이전 세대는
``<tree>-data/archive/<종목>.<꼬리표>`` 로 옮겨지고 새 잎이 **같은 자리**에 생기므로,
세션이 적은 잎 경로만 믿으면 그 전 날들이 «거래 0 · 손익 0 · 깨끗» 으로 읽힌다. 세대
마다 자기 기록이 말하는 날을 모아 그 날의 수를 그 세대에서 읽고, FIFO 와 보유는 세대를
넘지 않는다(새 잎은 빈 장부로 시작한다). 셀 수 없는 날은 0 이 아니라 **모름**이다.

판정(``clean``)은 **구간과 무관**하고 **잎을 보관해도 지난 날이 바뀌지 않는다** — 같은
날은 어떤 ``--from``/``--to`` 로 봐도, 그 잎이 지금 어느 자리에 있어도 같은 값이어야
한다. 라이브 세대의 미해결 주문은 그 날과 그 **뒤의 모든 날**을 더럽히고(아직 체결될
수 있다), 보관된 세대의 미해결은 그 세대가 **마지막으로 선 날**까지 더럽히고(살아 있던
동안 그렇게 났다 — 뒤의 세대는 자기 장부로 판정한다), 런타임이 비체결로 닫은 주문은
자기 날만 더럽힌다(:func:`_taint_span` · :func:`_still_open`). 그 날의 잔고 평탄 해제
시도가 원장의 거부로 끝났으면(``broker_flat_release_refusals``) 그 날도 깨끗한 날이
아니다 — 뒤에 그 예약이 어떻게 됐는지는 이 도구가 읽지 않는다. 상태판의 «깨끗한
거래일 누적» 도 이 판정을 그대로 센다(:func:`tree_day_verdicts`) — 깨끗한 하루의
규칙은 저장소에 이 한 자리뿐이다.

그 저녁의 **종료 점검**(세션 디렉터리의 ``session_end_check.json`` · cron 래퍼가 쓰고
런북 §7.2-f-2 가 설명한다)도 날짜 행에 실린다(:func:`read_end_check`). 기록이 없으면
(이 점검 전의 날 · 브로커가 없는 선물 tenant) 판정은 그대로이고, ``not_flat`` 과
「모름」은 그 날을 깨끗한 날에서 뺀다. 증거의 마감 보유와 브로커 조회가 갈린 날은
어느 쪽이 맞는지 모른다는 것이 발견이므로, 역시 깨끗한 날이 아니다.

R2.1(설계 ``docs/plans/2026-12-01-tos-r2-measurement-and-failure-design.md`` §1)이
같은 표에 더한 것: **출처**(``source`` — 전송이 말한다), **비용**(율은
``config/execution.yaml``, 계산은 :mod:`tools.tos_cp3.costs`), **위험**(세대마다
``risk`` — :mod:`tools.tos_cp3.risk_stats`), **미해결 대기의 하한**, 그리고 봉마다의
**청산 평가 가능 여부**와 위험 단계 보유 증명(:func:`status_board.exit_evaluability` ·
:func:`status_board.risk_stage_proof`). 율이 설정에 없으면 그 칸은 0 이 아니라
``null`` 이고, 그 사실은 문서 머리의 ``cost_assumptions`` 가 적는다.
"""

from __future__ import annotations

import argparse
import bisect
import datetime as _dt
import json
import os
import re
import sys
import unicodedata
from collections import Counter, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import (  # noqa: E402
    bars_explain,
    costs,
    execution_stats,
    export_bars,
    export_symbols,
    flat_release,
    inspect_session,
    perf,
    redact,
    risk_stats,
    status_board,  # noqa: E402
)
from tools.tos_cp3 import session_day as sd  # noqa: E402
from tools.tos_cp3 import session_inputs as si  # noqa: E402

__all__ = [
    "BOOT_NOT_RUN",
    "BOOT_OK",
    "BOOT_REFUSED",
    "BOOT_RUNNING",
    "CLEAN_REASON_ELSEWHERE",
    "CLEAN_REASON_NOT_RUN",
    "CLEAN_REASON_REFUSED",
    "CLEAN_REASON_RUNNING",
    "COST_CONTRACT_UNRESOLVED",
    "COST_UNSET",
    "DAYS_SCHEMA",
    "DAYS_SUBDIR",
    "DEFAULT_WINDOW_DAYS",
    "DOCUMENT_NAME",
    "DOCUMENT_POLICY",
    "END_CHECK_DISAGREEMENT",
    "END_CHECK_FILE",
    "END_CHECK_FLAT",
    "END_CHECK_NOT_FLAT",
    "END_CHECK_SCHEMA",
    "END_CHECK_UNKNOWN",
    "END_CHECK_UNREADABLE",
    "EXECUTION_CONFIG",
    "GENERATION_ARCHIVED",
    "GENERATION_LIVE",
    "LIVE_GENERATION",
    "PNL_BASIS_NOTE",
    "PRECISION_BAR",
    "PRECISION_SECOND",
    "RISK_BASIS_NOTE",
    "ROLE_CANARY",
    "ROLE_SIGNAL_ONLY",
    "ROLE_STRATEGY",
    "SESSION_REF_DEFAULT",
    "SESSION_REF_ENV",
    "SLIPPAGE_NOT_APPLIED",
    "SOURCE_REAL",
    "SOURCE_SYNTHETIC",
    "STOP_EXECUTION_VERDICTS",
    "STOP_NOT_SENT",
    "STOP_PARTIAL",
    "STOP_RULE_ABSENT",
    "STOP_RULE_IDS_KEY",
    "STOP_RULE_UNKNOWN",
    "STOP_UNFILLED",
    "SUMMARY_LABELS",
    "TENANTS_FILE",
    "DayVerdict",
    "boot_result",
    "build_document",
    "clean_days",
    "cost_contract",
    "count_days",
    "day_report",
    "document_path",
    "export_days",
    "load_assumptions",
    "load_stock_roles",
    "load_stop_rule_ids",
    "main",
    "pin_revision",
    "read_end_check",
    "render_text",
    "run",
    "source_of",
    "strategy_summary",
    "tenant_block",
    "transport_of",
    "tree_day_verdicts",
    "tree_rule_ids",
]

#: 화면 작업자와 같은 글을 본다 — K1 블록의 계약 이름.
DAYS_SCHEMA = "tos-days/1"

#: ``export_bars`` 가 정한 목적지 규약(``$TOS_OPERATOR_PROJECTION_DIR`` 아래 하위
#: 디렉터리 하나)을 그대로 쓴다. 파일 이름은 고정이라 route 에 경로 조각이 없다.
DAYS_SUBDIR = "days"
DOCUMENT_NAME = "window.json"

#: 손익에 늘 붙는 말. 증거에 수수료·세금·슬리피지가 없다(``perf`` 의 집계 규칙).
PNL_BASIS_NOTE = "수수료·세금·슬리피지 전"

#: 계약의 ``source`` — 그 수가 **실제 브로커(모의 계좌)의 체결**에서 온 것인가,
#: 합성 전송에서 온 것인가. 출처가 다른 수는 한 합계에 넣지 않는다(설계 §1.2).
SOURCE_REAL = "real"
SOURCE_SYNTHETIC = "synthetic"

#: 전송 이름 → 출처. 모르는 전송은 ``None`` 이다 — 「실제」로 둘러대지 않는다.
SOURCE_BY_TRANSPORT: dict[str, str] = {
    "KIS_MOCK": SOURCE_REAL,
    "SYNTHETIC": SOURCE_SYNTHETIC,
}

#: 비용 가정을 읽는 설정 파일. 값은 코드가 아니라 이 파일이 말한다.
EXECUTION_CONFIG = REPO_ROOT / "config" / "execution.yaml"

#: 설정에 값이 없는 율. 그 칸은 0 이 아니라 이 말이다.
COST_UNSET = "미설정"

#: 그 tenant 의 계약 규격을 고르지 못했을 때의 말. 다른 tenant 가 율을 읽었더라도
#: 이 tenant 의 비용 칸은 전부 «미설정» 이고, 그 이유는 머리의 비용 가정 블록이
#: 아니라 **이 tenant** 에 있다.
COST_CONTRACT_UNRESOLVED = f"비용 가정 없음 — 이 tenant 의 계약 규격을 고르지 못했다(비용 칸은 전부 {COST_UNSET})"

#: 비용 후 손익이 **빼지 않은** 비용. 관측된 체결에는 슬리피지 가정을 더하지
#: 않는다(설계 §1.2) — 결정가와 체결가의 차이가 이미 관측값이다.
SLIPPAGE_NOT_APPLIED = (
    "슬리피지 가정 — 관측된 체결에는 적용하지 않는다"
    "(결정가·전송가·체결가의 차이가 이미 관측값이다)"
)

#: 위험 통계가 딛고 선 열. 세대를 넘겨 더하지 않는다(새 잎은 빈 장부다).
RISK_BASIS_NOTE = "이 세대의 구간 내 날짜별 비용 후 손익"

#: 어느 규칙 id 가 «손절» 인가를 **설정**이 말한다 — 규칙 이름을 파이썬에 적지
#: 않는다(비협상 규칙 «Configuration-driven only»). 자리는 이미 규칙 id 분류를
#: 담고 있는 ``config/tos_bars_explain.yaml`` 이고, 선언이 없으면 손절 발화를
#: 가릴 수 없으므로 집행 판정은 ``null`` 이다(«발화 없음» 이 아니다).
STOP_RULE_IDS_KEY = "stop_rule_ids"

#: 시각의 정밀도(설계 §1.4 의 안 «가» — 도구만). 결정과 체결 관측은 **봉**(1분)이고
#: 전송만 초다. 증거에 브로커 체결 시각이 없어 그 이상은 만들지 않는다.
PRECISION_BAR = "bar_1m"
PRECISION_SECOND = "second"

#: 게이트 문서(``docs/plans/2026-12-01-tos-risk-first-gates.md`` §3)의 값들.
#: 하루의 판정을 접을 때 «앞의 발화가 전부 미체결이거나 미전송» 인지를 이것으로 본다
#: — 그 문서의 UNFILLED 는 «재지정 · 다음 봉 포함해 그날 닫히지 않음» 이고,
#: NOT_SENT 는 «발화했으나 주문이 나가지 않음» 이다. 둘 다 그 발화가 포지션을 닫지
#: 않았다는 뜻이므로 뒤의 발화가 그 날의 결과를 말한다.
STOP_UNFILLED = "UNFILLED"
STOP_NOT_SENT = "NOT_SENT"
#: 부분 체결 — 접는 규칙 밖이다. 앞쪽에 끼면 그 날은 접지 않는다(``_stop_verdict``).
STOP_PARTIAL = "PARTIAL"


ROLE_STRATEGY = "strategy"
ROLE_CANARY = "canary"
ROLE_SIGNAL_ONLY = "signal_only"

#: ``TENANTS.yaml::roles`` 의 역할 이름 중 판정 밖인 것. 그 밖의 주식 역할은
#: 전략이고, 주식이 아닌 트리는 주문을 내지 않으므로 «신호만» 이다.
CANARY_ROLE_NAME = "canary"

TENANTS_FILE = REPO_ROOT / "config" / "tos_stock_tenants" / "TENANTS.yaml"

BOOT_OK = "ok"
BOOT_REFUSED = "refused"
BOOT_NOT_RUN = "not_run"
#: 아직 끝나지 않은 세션의 날. 판정하지 않는다 — «깨끗» 도 «더럽» 도 아니다.
BOOT_RUNNING = "running"

#: 라이브 자리에 있는 잎의 세대 이름. 보관된 세대는 디렉터리 이름의 꼬리표를 쓴다.
LIVE_GENERATION = "live"

#: 계약의 ``generation_state`` — 그 미해결·체결이 **지금 도는 잎**의 것인가, 보관된 잎의
#: 것인가. 판정은 이 둘을 가른다: 라이브의 미해결 주문은 아직 체결될 수 있고, 보관된
#: 잎의 것은 그 세대가 살아 있던 날까지만 더럽힌다(:func:`_taint_span`).
GENERATION_LIVE = "live"
GENERATION_ARCHIVED = "archived"

#: 보관 디렉터리 이름 — 이전 세대의 잎이 옮겨지는 자리(``perf`` 와 같은 규약).
ARCHIVE_DIRNAME = perf.ARCHIVE_DIRNAME

#: 집계 밖 attempt 에 붙는 **내부** 표식(:func:`_still_open`). 계약에 없는 키이므로
#: :func:`_public` 이 문서로 나가기 전에 벗긴다.
STILL_OPEN_KEY = "_still_open"

#: 구간 밖 미해결 주문이 왜 날짜 행에 없는지. 「없다」 가 아니라 이 사유로 적는다.
OUTSIDE_BEFORE = "구간 이전부터 열려 있다"
OUTSIDE_AFTER = "구간 뒤의 날이다"
OUTSIDE_NO_ROW = "구간 안이지만 그 tenant 의 거래일 행이 아니다"
OUTSIDE_UNDATED = "날짜를 정할 수 없다"

#: 짝 없는 매도가 집계 밖인 사유 — ``perf`` 의 같은 문장.
UNMATCHED_SELL_REASON = "이 잎에 대응하는 매수 체결이 없다"

#: 잔고 평탄 해제가 적힌 증거 행의 종류(``flat_release`` 가 읽는 그 이름). 원장의 전이
#: 원인은 ``FINAL_QUANTITY_PROOF`` 하나뿐이라, 이 해제를 체결로 증명된 해제와 가르는
#: 것은 이 종류 이름 하나다 — 그래서 줄에 그대로 적는다(결정 기록 DR-0006 §4-2).
BROKER_FLAT_RELEASE_KIND = flat_release.BROKER_FLAT_RELEASE_KIND

#: 해제 줄의 머리. «왜 이것이 체결 증명이 아닌가» 를 매번 적는다 — 원장을 따로 읽은
#: 사람이 같은 행을 주문별 증명으로 읽지 않게. 상태판도 **같은 문장**을 쓴다.
FLAT_RELEASE_NOTE = flat_release.FLAT_RELEASE_NOTE

#: 거부 줄의 머리. 아는 것만 적는다 — 그 시도가 어떻게 끝났는지와 그 날의 판정이다.
#: 「예약이 남아 있다」 고는 말하지 않는다: 그 예약은 뒤에 체결 증명으로 풀렸을 수
#: 있고, 이 도구는 원장을 열지 않아 그것을 모른다.
FLAT_RELEASE_REFUSED_NOTE = (
    "그 날의 마지막 시도가 거부로 끝났다"
    "(뒤의 원장 상태는 이 도구가 읽지 않는다 · 그 날은 깨끗한 날이 아니다)"
)

#: 예약 식별자 안에 있던 계좌 번호의 자리 표시(``flat_release._without_account``).
ACCOUNT_IN_ID_PLACEHOLDER = flat_release.ACCOUNT_IN_ID_PLACEHOLDER

#: 세션 디렉터리의 종료 점검 기록 — 그 저녁에 cron 래퍼가 모의 계좌를 조회한 결과다
#: (``tools/tos_cp3/runners/cp3_tenant_daily.sh`` step 6c · 런북 §7.2-f-2). 이 도구는
#: **읽기만** 한다.
END_CHECK_FILE = "session_end_check.json"
END_CHECK_SCHEMA = "tos-cp3-session-end-check/1"
END_CHECK_FLAT = "flat"
END_CHECK_NOT_FLAT = "not_flat"
END_CHECK_UNKNOWN = "unknown"
_END_CHECK_OUTCOMES = frozenset({END_CHECK_FLAT, END_CHECK_NOT_FLAT, END_CHECK_UNKNOWN})

#: 읽을 수 없거나 모르는 스키마의 기록에 붙는 ``reason``. 그런 기록은 「모름」이다.
END_CHECK_UNREADABLE = "unreadable_record"

#: 증거(원장 FIFO)와 브로커 조회가 «마감에 주식이 남았는가» 에서 갈릴 때의 말. 어느
#: 쪽이 맞는지 이 도구는 모른다 — **갈렸다는 것 자체가 발견**이다.
END_CHECK_DISAGREEMENT = "증거와 브로커 조회가 어긋난다"

STOP_EXECUTION_VERDICTS = (
    "UNOBSERVED",
    STOP_NOT_SENT,
    "QUERY_FAILED",
    STOP_UNFILLED,
    "OBSERVED",
    STOP_PARTIAL,
)

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ISO_SECONDS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}")


def _one_of(*values: str) -> re.Pattern[str]:
    """그 값들 중 하나와 **정확히** 같을 때만 맞는 모양."""
    return re.compile("|".join(re.escape(value) for value in values))


# SAFETY: 닫힌 어휘는 **그 모양일 때만** 면제한다 — 모양을 보지 않고 키 이름만으로 면제하면 그 자리에 든 자유 텍스트와 계좌가 공개 표면으로 나간다
DOCUMENT_POLICY = redact.DocumentPolicy(
    vocabulary={
        "schema": _one_of(DAYS_SCHEMA),
        "role": _one_of(ROLE_STRATEGY, ROLE_CANARY, ROLE_SIGNAL_ONLY),
        "boot": _one_of(BOOT_OK, BOOT_REFUSED, BOOT_NOT_RUN, BOOT_RUNNING),
        "outcome": _one_of(*sorted(_END_CHECK_OUTCOMES)),
        "generation_state": _one_of(GENERATION_LIVE, GENERATION_ARCHIVED),
        "verdict": _one_of(*STOP_EXECUTION_VERDICTS),
        "decision_bar_precision": _one_of(PRECISION_BAR, PRECISION_SECOND),
        "send_started_time_precision": _one_of(PRECISION_BAR, PRECISION_SECOND),
        "fill_observed_bar_precision": _one_of(PRECISION_BAR, PRECISION_SECOND),
        "date": _ISO_DATE,
        "from": _ISO_DATE,
        "to": _ISO_DATE,
        "generated_at": _ISO_SECONDS,
    },
    count_maps=frozenset({"exits_by_rule", "impossible_by_reason", "by_proof_status"}),
    mask_keys=False,
)

BROKER_SCOPES_FILE = "broker_scopes.yaml"
CALENDAR_FILE = "calendar.yaml"
FINALITY_FILE = "finality.yaml"

#: 세션이 그날 렌더한 트리가 놓이는 자리 — ``finality.yaml::source_revision`` 이
#: 여기 있다(러너 로그가 같은 값을 적는다).
SESSION_RENDER_SUBDIR = "render"

#: ``broker_scopes.yaml`` 의 활성 scope 가 말하는 환경 → 계약의 transport 이름.
#: 모르는 환경은 그 토큰을 그대로 내보낸다 — 「모의」로 둘러대지 않는다.
TRANSPORT_BY_ENVIRONMENT: dict[str, str] = {
    "MOCK_VTS": "KIS_MOCK",
    "SYNTHETIC": "SYNTHETIC",
}

#: 운영 구간의 고정 리비전을 담은 호스트 파일. 경로는 환경변수로 덮을 수 있다.
SESSION_REF_ENV = "CP3_DAILY_SESSION_REF"
SESSION_REF_DEFAULT = "~/.config/kis-probes/tos-session-ref"

#: ``--from`` 을 주지 않았을 때 보는 달력일 수(거래일 다섯 날이 들어가는 창).
DEFAULT_WINDOW_DAYS = 7

ExportRefusal = export_bars.ExportRefusal


@dataclass(frozen=True)
class Note:
    """읽지 못한 것 하나. ``blocking`` 이면 그 수를 셀 수 없다는 뜻이다.

    둘을 가른다 — 체결을 읽지 못하면 그 tenant 의 손익·왕복이 **모르는 수**이므로
    종료코드로 올린다. 결정 기록만 읽지 못한 경우(규칙을 바꿔 **새로 연 잎**은 첫 봉
    전까지 스냅샷이 없어 결정 리더가 거부한다)는 체결 쪽 수가 그대로 참이므로
    사유만 적는다. 그것으로 매일 1 을 내면 구간 경계마다 종료코드를 못 쓴다.
    """

    text: str
    # SAFETY: 결정 기록만 못 읽은 잎을 blocking 으로 올리면 잎을 새로 여는 날마다 종료코드가 1 이 되어 아무도 그 코드를 보지 않게 된다 — blocking 은 체결을 못 읽은 경우만이다
    blocking: bool = False


@dataclass(frozen=True)
class _Leaf:
    """한 잎을 두 리더로 한 번씩 읽은 결과 — 체결 쪽과 결정 쪽."""

    path: Path
    report: perf.LeafReport
    facts: status_board.LeafFacts
    #: ``attempt_id`` → 그 주문의 ``SEND_SEALED`` evidence seq.
    sealed_seq: dict[str, int] = field(default_factory=dict)

    @property
    def records(self) -> list[dict[str, Any]]:
        return self.facts.records or []


@dataclass(frozen=True)
class _Index:
    """한 잎을 **한 번만** 훑어 만든 색인 — 날짜별 결정 기록과 seq 로 찾는 봉·사유.

    색인이 없으면 날마다·주문마다 잎의 모든 기록을 다시 훑는다(그 잎이 한 달을 쌓으면
    날짜 행 하나가 수만 줄을 다시 읽는다).
    """

    records_by_day: dict[str, list[dict[str, Any]]]
    seqs: list[int]
    bars: list[str]
    bar_days: list[str | None]

    def _at_or_before(self, seq: int | None) -> int:
        if seq is None or not self.seqs:
            return -1
        return bisect.bisect_right(self.seqs, seq) - 1

    def bar_of_seq(self, seq: int | None) -> str | None:
        """그 evidence seq 직전에 평가된 봉의 id — ``_bar_at_or_before`` 와 같은 도출."""
        found = self._at_or_before(seq)
        return None if found < 0 else self.bars[found]

    def day_of_seq(self, seq: int | None) -> str | None:
        """그 evidence seq 직전에 평가된 봉의 세션 날짜(``YYYYMMDD``)."""
        found = self._at_or_before(seq)
        return None if found < 0 else self.bar_days[found]


@dataclass(frozen=True)
class _Generation:
    """한 잎 세대 — 그 잎 자기 기록이 말하는 날과, 그 날들의 체결 집계.

    세대가 둘 이상인 이유: 규칙을 바꿔 잎을 새로 열면 이전 잎은 보관으로 가고 새 잎이
    같은 자리에 생긴다. 그 둘은 **다른 장부**다.
    """

    tag: str
    leaf: _Leaf
    index: _Index
    rows: dict[str, dict[str, Any]]
    unresolved: dict[str, list[dict[str, Any]]]
    undated: list[dict[str, Any]]
    unattributed: list[dict[str, Any]]
    unmatched: list[dict[str, Any]]
    sends_by_day: dict[str, int]
    days: frozenset[str]
    #: 날짜별 닫힌 왕복의 매수·매도 금액 — 비용은 왕복마다 걸린다(:func:`_round_trips`).
    round_trips: dict[str, list[_RoundTrip]] = field(default_factory=dict)
    #: 날짜별 최대 미해결 대기(ms). 하한이다 — 재시작하면 0 에서 다시 센다.
    waited_ms: dict[str, int] = field(default_factory=dict)
    #: 날짜별 잔고 평탄 해제(:data:`BROKER_FLAT_RELEASE_KIND`), 그리고 그 행의
    #: 거래일을 정할 수 없어 어느 날짜 행에도 설 수 없는 것들.
    flat_releases: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    flat_releases_undated: list[dict[str, Any]] = field(default_factory=list)
    #: 같은 모양으로, 원장이 거부해 **풀리지 않은** 해제 시도.
    flat_refusals: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    flat_refusals_undated: list[dict[str, Any]] = field(default_factory=list)
    #: 날짜별 **모든** attempt, 봉인 seq 순(= 전송 시간순). ``perf --json`` 은
    #: 운영자가 볼 것만 싣는다 — 전건은 ``read_leaf`` 의 ``attempts`` 다.
    attempts_by_day: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: ``attempt_id`` → 그 주문의 전량 체결.
    fills_by_attempt: dict[str, perf.Fill] = field(default_factory=dict)
    #: 봉 id → 그 봉에서 나간 주문(여러 건이면 첫 전송).
    sends_by_bar: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: 결정 리더까지 읽었나 — 구간에 닿지 않는 세대는 체결 쪽만 읽는다.
    decisions_read: bool = True
    #: 보관 디렉터리 아래 있나. 보관은 **이력**이다 — 런타임은 그 잎을 더 추적하지 않는다.
    archived: bool = False
    #: 이 세대의 첫 봉 시각(ms). 한 날에 걸친 세대들의 순서가 이것으로 정해진다.
    started_ms: int | None = None
    #: 그 잎 디렉터리의 mtime — 첫 봉을 읽지 못한 세대의 차선 순서(보관으로 옮겨진 때).
    moved_ms: float = 0.0

    @property
    def state(self) -> str:
        """계약의 ``generation_state``."""
        return GENERATION_ARCHIVED if self.archived else GENERATION_LIVE

    @property
    def first_day(self) -> str | None:
        return min(self.days) if self.days else None

    @property
    def last_day(self) -> str | None:
        return max(self.days) if self.days else None

    @property
    def end_open_quantity(self) -> int:
        """이 세대가 마지막으로 남긴 미청산 수량 — 다음 세대는 이것을 모른다."""
        last = self.last_day
        return 0 if last is None else _carry(self, last)


def _num(value: str | None) -> int | float | None:
    """문자열 수량·금액을 JSON 수로. 정수면 정수로(화면이 소수점을 그리지 않게)."""
    if value is None:
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return int(parsed) if parsed == parsed.to_integral_value() else float(parsed)


def _int(value: str | None) -> int:
    parsed = _num(value)
    return 0 if parsed is None else int(parsed)


def load_stock_roles(path: Path = TENANTS_FILE) -> dict[str, dict[str, str]]:
    """``TENANTS.yaml`` 의 종목 → 이름·역할. 읽지 못하면 빈 매핑(줄은 그대로 난다)."""
    import yaml

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    # SAFETY: 디코딩 실패도 «판독 불가» 다 — 올려보내면 그 저녁의 일지가 통째로 나지 않는다
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    tenants = raw.get("tenants") if isinstance(raw, dict) else None
    if not isinstance(tenants, list):
        return {}
    out: dict[str, dict[str, str]] = {}
    for entry in tenants:
        if not isinstance(entry, dict):
            continue
        symbol = entry.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            continue
        out[symbol] = {
            "name": str(entry["name"]) if isinstance(entry.get("name"), str) else "",
            "role": str(entry["role"]) if isinstance(entry.get("role"), str) else "",
        }
    return out


def _role_of(tenant: export_symbols.Tenant, roles: dict[str, dict[str, str]]) -> str:
    """계약의 역할 — 주식이 아닌 트리는 주문을 내지 않으므로 «신호만» 이다."""
    if tenant.market != export_symbols.KIND_STOCK:
        return ROLE_SIGNAL_ONLY
    declared = roles.get(tenant.symbol or "", {}).get("role")
    return ROLE_CANARY if declared == CANARY_ROLE_NAME else ROLE_STRATEGY


def _role_undeclared(
    tenant: export_symbols.Tenant, roles: dict[str, dict[str, str]]
) -> bool:
    """역할표가 이 주식 트리의 역할을 말하지 않나 — 역할표를 읽지 못한 경우를 포함한다.

    :func:`_role_of` 는 그런 트리를 «전략» 으로 낸다. 주식이 아닌 트리는 역할표를
    보지 않으므로 여기서도 묻지 않는다.
    """
    # SAFETY: 역할을 모르는 주식 트리를 «전략» 과 구별하지 않으면 선언상 카나리아의 실적이 전략 합계에 들어간다
    return tenant.market == export_symbols.KIND_STOCK and not roles.get(
        tenant.symbol or "", {}
    ).get("role")


def _label_of(
    tenant: export_symbols.Tenant, roles: dict[str, dict[str, str]]
) -> str | None:
    """종목명. 선언한 곳이 없으면 ``None`` — 지어내지 않는다."""
    name = roles.get(tenant.symbol or "", {}).get("name")
    return name if name else None


def transport_of(tree_dir: Path) -> str | None:
    """그 트리의 활성 scope 가 말하는 전송 — ``KIS_MOCK`` 이거나 ``SYNTHETIC``.

    값은 코드가 아니라 ``broker_scopes.yaml`` 이 말한다(비협상 규칙
    «Configuration-driven only»). 읽지 못하면 ``None`` 이다.
    """
    import yaml

    try:
        raw = yaml.safe_load(
            (tree_dir / BROKER_SCOPES_FILE).read_text(encoding="utf-8")
        )
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(raw, dict):
        return None
    active = raw.get("active_scope")
    scopes = raw.get("scopes")
    if not isinstance(active, str) or not isinstance(scopes, list):
        return None
    for scope in scopes:
        if not isinstance(scope, dict) or scope.get("name") != active:
            continue
        profile = scope.get("profile_key")
        environment = profile.get("environment") if isinstance(profile, dict) else None
        if not isinstance(environment, str) or not environment:
            return None
        return TRANSPORT_BY_ENVIRONMENT.get(environment, environment)
    return None


def source_of(transport: str | None) -> str | None:
    """그 전송이 말하는 출처 — ``real``(모의 계좌의 실제 체결) · ``synthetic``.

    모르는 전송은 ``None`` 이다. 「실제」로 둘러대면 합성 수가 실체결 합계에 섞인다.
    """
    return None if transport is None else SOURCE_BY_TRANSPORT.get(transport)


def cost_contract(
    symbol: str | None, *, market: str, config_path: Path = EXECUTION_CONFIG
) -> str | None:
    """그 종목의 계약 규격 이름 — 생산자와 **같은 방법**(``symbol_prefix`` 접두 일치).

    읽지 못하거나 등록되지 않은 종목이면 ``None`` 이고, 그러면 비용 칸은 모두
    «미설정» 이다(:func:`load_assumptions`).
    """
    if not symbol:
        return None
    import yaml

    from shared.instruments.contract_spec import (
        ContractSpecRegistry,
        resolve_contract_spec,
    )

    block = (
        "stock_contract_spec"
        if market == export_symbols.KIND_STOCK
        else "futures_contract_spec"
    )
    try:
        registry = ContractSpecRegistry.from_yaml(str(config_path), block=block)
        return resolve_contract_spec(symbol, registry).name
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return None


def load_assumptions(
    contract: str | None, config_path: Path = EXECUTION_CONFIG
) -> costs.CostAssumptions:
    """그 계약의 비용 가정. 읽지 못하면 율이 전부 ``None`` 이다."""
    # SAFETY: 읽지 못한 비용률을 0 으로 채우면 비용 후 손익이 비용 전과 같은 수가 되어 운영자가 「비용을 뺀 수」로 읽는다
    import yaml

    if contract is None:
        return costs.CostAssumptions(None, None, None, {})
    try:
        return costs.load_cost_assumptions(config_path, contract)
    except (OSError, ValueError, ArithmeticError, yaml.YAMLError):
        return costs.CostAssumptions(None, None, None, {})


def load_stop_rule_ids(
    path: Path = bars_explain.PROBE_CONFIG_PATH,
) -> frozenset[str] | None:
    """«이 규칙은 손절이다» 로 선언된 규칙 id 들. 선언이 **없으면** ``None``.

    ``None`` 과 빈 집합은 다르다 — ``None`` 은 「어느 규칙이 손절인지 모른다」이고,
    빈 집합은 「손절 규칙이 하나도 선언되지 않았다」다. 둘 다 발화를 가릴 수 없으므로
    집행 판정은 ``null`` 이지만, 전자는 설정이 빠진 것이고 후자는 운영자의 선언이다.
    """
    # SAFETY: 규칙 id 를 파이썬에 적으면 tenant 가 규칙 이름을 바꾼 날 손절 집행이 조용히 «발화 없음» 이 된다 — 그것이 게이트가 기다리는 바로 그 값이다
    import yaml

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    declared = raw.get(STOP_RULE_IDS_KEY) if isinstance(raw, dict) else None
    if not isinstance(declared, list):
        return None
    return frozenset(str(item) for item in declared if isinstance(item, str) and item)


def tree_rule_ids(tree_dir: Path) -> frozenset[str] | None:
    """그 트리의 전략이 선언한 규칙 id 전부. 읽지 못하면 ``None``(빈 집합이 아니다).

    전략 파일을 고르는 것은 :func:`inspect_session._sole_strategy_file`, 규칙 id
    도출은 :func:`bars_explain.rule_id_of` — 둘 다 이미 있는 것을 쓴다(커널의
    ``cp3/strategy.py::_rule_id`` 와 어긋나면 엉뚱한 규칙을 가린다).

    세 자리를 다 모은다 — 커널 ``cp3/strategy.py::_rule_index`` 가 등록하는 자리와
    같다: 규칙의 ``decision.rationale`` · 그 ``decision.target.rationale`` ·
    ``policy.default.rationale``. 봉마다 실리는 id 는 그 색인에서 나온다.
    """
    import yaml

    try:
        path = inspect_session._sole_strategy_file(tree_dir)
        strategy = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (inspect_session.InspectRefusal, OSError, yaml.YAMLError):
        return None
    if not isinstance(strategy, dict):
        return None
    policy = strategy.get("policy")
    if not isinstance(policy, dict):
        return None
    rules = policy.get("rules")
    if not isinstance(rules, list):
        return None
    rationales: list[Any] = []
    for rule in rules:
        decision = rule.get("decision") if isinstance(rule, dict) else None
        if not isinstance(decision, dict):
            continue
        rationales.append(decision.get("rationale"))
        target = decision.get("target")
        if isinstance(target, dict):
            rationales.append(target.get("rationale"))
    # SAFETY: 기본 결정의 id 를 빠뜨리면 NO_ACTION 봉마다 실리는 그 id 가 「지금 트리에 없는 규칙」으로 보여, 실제로 거래한 날마다 손절 판정이 null 이 된다 — 커널은 보류되지 않은 모든 봉에 rule_index 의 id 를 싣는다
    default = policy.get("default")
    if isinstance(default, dict):
        rationales.append(default.get("rationale"))
    found: set[str] = set()
    for rationale in rationales:
        rule_id = bars_explain.rule_id_of(
            rationale if isinstance(rationale, str) else None
        )
        if rule_id is not None:
            found.add(rule_id)
    return frozenset(found)


def _price_field_of(tree_dir: Path) -> tuple[str | None, int | None]:
    """그 트리가 가격으로 쓰는 **발행 필드 이름과 배수** — 내보내기와 같은 도출.

    값은 ``construction.yaml::price_field_key`` 와 ``fields.yaml::publish`` 가
    말한다(:func:`export_bars._price_field`). 읽지 못하면 ``(None, None)`` 이고,
    그러면 결정가를 모르므로 가격 차이 칸이 ``null`` 이다.
    """
    import yaml

    try:
        fields_doc = yaml.safe_load(
            (tree_dir / bars_explain.FIELDS_FILE_NAME).read_text(encoding="utf-8")
        )
        if not isinstance(fields_doc, dict):
            return None, None
        return export_bars._price_field(tree_dir, fields_doc)
    except (OSError, yaml.YAMLError, bars_explain.ExplainRefusal):
        return None, None


def _rate(value: Decimal | None) -> str | None:
    """율 하나를 문자열로 — 지수 표기 없이. ``None`` 은 «미설정» 이다."""
    return None if value is None else format(value, "f")


def _cost_block(contract: str | None, a: costs.CostAssumptions) -> dict[str, Any]:
    """문서 머리의 비용 가정 한 덩이 — 쓰인 율, 그 설정 경로, 그리고 미설정 목록."""
    rates = {
        "commission_rate": a.commission_rate,
        "sell_tax_rate": a.sell_tax_rate,
        "slippage": a.slippage,
    }
    unset = [name for name, value in sorted(rates.items()) if value is None]
    if not a.sell_tax_applicable:
        # 선물 계약의 거래세는 **해당 없음**이다 — 「값을 정하지 않았다」가 아니다.
        unset = [name for name in unset if name != "sell_tax_rate"]
    return {
        "contract": contract,
        **{name: _rate(value) for name, value in rates.items()},
        "sell_tax_applicable": a.sell_tax_applicable,
        "sources": dict(sorted(a.sources.items())),
        "unset": unset,
    }


def _cell(value: Decimal | int | None) -> int | float | None:
    """금액 하나를 JSON 수로. ``None`` 은 «모름»·«미설정» 이고 **0 이 아니다**."""
    return None if value is None else _num(format(Decimal(value), "f"))


def pin_revision(env: dict[str, str] | None = None) -> tuple[str | None, Path]:
    """운영 구간의 고정 리비전과 그 파일 자리. 파일이 없으면 ``(None, 자리)``."""
    source = os.environ if env is None else env
    raw = source.get(SESSION_REF_ENV, "").strip() or SESSION_REF_DEFAULT
    path = status_board.expand_path(raw)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None, path
    for line in text.splitlines():
        token = line.strip()
        if token and not token.startswith("#"):
            return token.split()[0], path
    return None, path


def session_revision(session: status_board.TenantSession) -> str | None:
    """그 세션이 돈 리비전 — 러너 로그가 적은 ``source_revision``, 없으면 렌더 파일."""
    if session.runner.source_revision:
        return session.runner.source_revision
    import yaml

    finality = session.path / SESSION_RENDER_SUBDIR / FINALITY_FILE
    try:
        raw = yaml.safe_load(finality.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    value = raw.get("source_revision") if isinstance(raw, dict) else None
    return value if isinstance(value, str) and value else None


def trading_days(
    tree_dir: Path, start: _dt.date, end: _dt.date
) -> tuple[list[_dt.date], str | None]:
    """구간 안에서 그 트리가 거래하는 날. 캘린더를 읽지 못하면 구간의 모든 날과 사유."""
    span = [
        start + _dt.timedelta(days=offset) for offset in range((end - start).days + 1)
    ]
    try:
        calendar = status_board.load_tree_calendar(tree_dir / CALENDAR_FILE)
    except (OSError, sd.SessionDayError) as exc:
        return span, f"{type(exc).__name__}: {exc}"
    return [day for day in span if sd.is_trading_day(day, calendar.holidays)], None


def _settled(session: status_board.TenantSession | None) -> bool:
    """그 세션의 날을 판정할 수 있나 — 끝나지 않은 세션은 판정 대상이 아니다."""
    return session is not None and session.status in status_board.SETTLED_STATUSES


def _booted(session: status_board.TenantSession | None) -> bool:
    """러너가 잎을 열고 봉을 돌렸나. 거부로 끝난 세션은 **열지 않았다**."""
    if session is None:
        return False
    return session.runner.boot_at is not None and not session.runner.aborts


def _bars_ran(session: status_board.TenantSession | None) -> bool:
    """그 날 **봉이 돌았나** — 러너가 BOOT 까지 갔으면 참이다.

    :func:`_booted` 과 다른 점: 부팅 **뒤** 에 적힌 ABORT 도 봉이 돈 날로 센다.
    ``run_tenant_session.sh`` 는 producer 가 장중에 멎은 날의 ABORT 를 BOOT 뒤에
    적는다 — 그것을 「잎을 열지 않았다」로 읽으면 그 날 집행된 손절의 판정이 사라진다.
    """
    return session is not None and session.runner.boot_at is not None


def _ongoing(
    session: status_board.TenantSession | None, today: _dt.date | None
) -> bool:
    """아직 끝나지 않은 날인가 — **오늘(또는 그 뒤)**의 세션이고 상태가 종료 상태가 아닐 때.

    지난 날짜의 비종료 상태는 «도는 중» 이 아니라 그때 죽은 세션이다(지난 날짜에는
    생존 확인을 하지 않는다 — ``_sessions_by_tenant``). 그것을 진행 중으로 적으면 그
    날이 영원히 판정 밖에 남는다.
    """
    # SAFETY: 지난 날짜의 비종료 상태를 «도는 중» 으로 적으면 그 날이 영원히 판정 밖에 남는다 — 그것은 그때 죽은 세션이다
    if session is None or _settled(session):
        return False
    return today is None or session.day >= today.strftime("%Y%m%d")


def boot_result(
    session: status_board.TenantSession | None,
    scfg: status_board.StreakConfig,
    *,
    today: _dt.date | None = None,
) -> tuple[str, str | None]:
    """그날의 부팅 결과와 사유. 판정은 상태판의 :func:`status_board.day_clean` 것이다."""
    if session is None:
        return BOOT_NOT_RUN, None
    runner = session.runner
    if runner.aborts:
        return BOOT_REFUSED, runner.aborts[0]
    ongoing = _ongoing(session, today)
    if runner.boot_at is None:
        # SAFETY: 아직 부팅 전인 오늘을 «부팅 전에 끝났다» 로 적으면 운영자가 이미 끝난 날로 읽는다
        if ongoing:
            return BOOT_RUNNING, f"아직 부팅 전 — 세션 상태 {session.status}"
        return BOOT_REFUSED, f"부팅 전에 끝났다 — 세션 상태 {session.status}"
    why = status_board.day_clean(session, scfg)
    # SAFETY: 끝나지 않은 세션의 날을 ok 로 적으면 그 날이 «깨끗한 날» 로 세어진다 — 아직 아무것도 판정할 수 없다
    if ongoing:
        return BOOT_RUNNING, f"{why} (아직 끝나지 않았다)" if why else None
    if why:
        return BOOT_REFUSED, why
    return BOOT_OK, None


def _sealed_seq(facts: status_board.LeafFacts) -> dict[str, int]:
    """``attempt_id`` → 그 주문의 ``SEND_SEALED`` evidence seq."""
    sealed: dict[str, int] = {}
    for seq, kind, record in facts.extra_rows:
        if kind != status_board.SEND_SEALED_KIND:
            continue
        seal = record.get("send_seal")
        attempt = seal.get("attempt_id") if isinstance(seal, dict) else None
        if isinstance(attempt, str):
            sealed[attempt] = seq
    return sealed


def _index_leaf(leaf: _Leaf) -> _Index:
    """잎의 기록을 한 번 훑어 색인으로 — 이후의 모든 질문은 이 색인에 한다."""
    ordered = sorted(leaf.records, key=lambda record: int(record["evidence_seq"]))
    by_day: dict[str, list[dict[str, Any]]] = {}
    seqs: list[int] = []
    bars: list[str] = []
    bar_days: list[str | None] = []
    for record in ordered:
        seq, bar = int(record["evidence_seq"]), str(record["raw_event_id"])
        day = si.session_day_of(bar)
        seqs.append(seq)
        bars.append(bar)
        bar_days.append(day)
        if day is not None:
            by_day.setdefault(day, []).append(record)
    return _Index(records_by_day=by_day, seqs=seqs, bars=bars, bar_days=bar_days)


def _day_facts(
    gen: _Generation, day_key: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """그날 그 세대의 «청산 평가 가능 여부» 와 위험 단계 보유 증명 — 상태판과 같은 도출.

    사유 행은 **변할 때만** 기록되고 런타임은 부팅마다 ``PRESENT`` 에서 다시
    시작하므로, 앞 부팅의 사유를 뒤 부팅의 봉에 물려주면 평가된 봉이 「손절 꺼짐」
    으로 읽힌다. 이 도구가 따로 세지 않고 M5 의
    :func:`status_board.exit_evaluability` 하나에 묻는 이유가 그것이다 — 그 함수가
    부팅 경계에서 ``PRESENT`` 로 되돌린다.
    """
    # SAFETY: 부팅 행을 넘기지 않거나 구간을 날의 모든 부팅으로 잡지 않으면 같은 날 재시작 뒤의 봉이 앞 부팅의 사유를 물려받아, 포지션을 실은 봉이 「청산 평가 불가」로 적힌다(#1241 의 3)
    records = gen.index.records_by_day.get(day_key, [])
    span = status_board.day_seq_span(gen.leaf.facts, records)
    if not records or span is None:
        return None, None
    low, high = span
    in_day = [
        row
        for row in gen.leaf.facts.extra_rows
        if low <= row[0] and (high is None or row[0] < high)
    ]
    return (
        status_board.exit_evaluability(
            records,
            (
                (seq, payload)
                for seq, kind, payload in in_day
                if kind == status_board.POSITION_CONTEXT_ABSENT_KIND
            ),
            boot_seqs=[
                boot
                for boot in gen.leaf.facts.boot_seqs
                if low <= boot and (high is None or boot < high)
            ],
        ),
        status_board.risk_stage_proof(
            records,
            (
                (seq, payload)
                for seq, kind, payload in in_day
                if kind == status_board.RISK_STATE_OBSERVED_KIND
            ),
        ),
    )


def _merge_exit_eval(
    blocks: Sequence[dict[str, Any] | None],
) -> dict[str, Any] | None:
    """한 날의 세대들의 «청산 평가» 를 하나로. 어느 세대에도 사유 행이 없으면 ``None``."""
    found = [block for block in blocks if block is not None]
    if not found:
        return None
    reasons: Counter[str] = Counter()
    for block in found:
        reasons.update(block["impossible_by_reason"])
    return {
        "bars": sum(block["bars"] for block in found),
        "possible": sum(block["possible"] for block in found),
        "impossible": sum(block["impossible"] for block in found),
        "impossible_by_reason": dict(sorted(reasons.items())),
        "unrecorded": sum(block["unrecorded"] for block in found),
    }


def _merge_risk_proof(
    blocks: Sequence[dict[str, Any] | None],
) -> dict[str, Any] | None:
    """한 날의 세대들의 보유 증명 상태를 하나로. 멎은 봉이 없으면 ``None``."""
    found = [block for block in blocks if block is not None]
    if not found:
        return None
    statuses: Counter[str] = Counter()
    for block in found:
        statuses.update(block["by_proof_status"])
    return {
        "bars": sum(block["bars"] for block in found),
        "by_proof_status": dict(sorted(statuses.items())),
        "without_close_effect": sum(block["without_close_effect"] for block in found),
    }


def _merge_day(into: dict[str, Any], row: dict[str, Any]) -> None:
    """같은 날의 다른 잎·종목 줄을 하나로. 손익은 모르는 줄이 하나라도 있으면 모름."""
    into["buy_fills"] += row["buy_fills"]
    into["sell_fills"] += row["sell_fills"]
    into["closed_round_trips"] += row["closed_round_trips"]
    into["wins"] += row["wins"]
    into["open_quantity_end"] = str(
        Decimal(into["open_quantity_end"]) + Decimal(row["open_quantity_end"])
    )
    if row["pnl_krw"] is None or into["pnl_krw"] is None:
        into["pnl_krw"] = None
    else:
        into["pnl_krw"] = str(Decimal(into["pnl_krw"]) + Decimal(row["pnl_krw"]))
    into["bases"] |= _bases_of(row)


def _bases_of(row: dict[str, Any]) -> set[str]:
    """그 줄이 쓴 손익 기준 — ``perf`` 의 날짜 줄은 하나, 이미 합친 줄은 집합이다."""
    found = row.get("bases")
    if isinstance(found, set):
        return set(found)
    basis = row.get("pnl_basis")
    return {basis} if basis is not None else set()


def _day_rows(symbols: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``perf`` 의 종목 문서들에서 날짜별 줄 하나씩."""
    rows: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        for row in symbol["days"]:
            current = rows.get(row["date"])
            if current is None:
                rows[row["date"]] = {
                    "buy_fills": row["buy_fills"],
                    "sell_fills": row["sell_fills"],
                    "closed_round_trips": row["closed_round_trips"],
                    "wins": row["wins"],
                    "pnl_krw": row["pnl_krw"],
                    "open_quantity_end": row["open_quantity_end"],
                    "bases": _bases_of(row),
                }
                continue
            _merge_day(current, row)
    return rows


@dataclass(frozen=True)
class _RoundTrip:
    """닫힌 왕복 하나 — 매수·매도 **체결 금액**과 비용 전 손익."""

    buy_amount: Decimal
    sell_amount: Decimal
    pnl: Decimal


def _round_trips(report: perf.LeafReport) -> dict[str, list[_RoundTrip]]:
    """그 잎의 체결을 ``perf`` 와 **같은 순서·같은 FIFO** 로 짝지어 날짜별 왕복.

    비용은 왕복마다 「매수 금액 + 매도 금액」 에 걸리는데 ``perf`` 의 날짜 줄은 그
    금액을 싣지 않는다(짝지은 수량·가격은 :func:`perf._fifo` 안에만 있다). 그래서
    같은 입력을 같은 순서로 다시 짝짓는다 — 순서가 어긋나면 그 금액으로 뺀 비용이
    화면의 비용 전 손익과 **다른 왕복**의 것이 된다. :func:`_after_costs` 가 왕복
    수를 ``perf`` 의 것과 맞춰 보는 이유도 그것이다.

    가격을 모르는 체결은 왕복으로 세지 않는다 — ``perf`` 가 그 날을 「손익 모름」
    으로 적고(:attr:`perf._DayRow.pnl_known`), 그 날의 비용 칸도 ``None`` 이다.
    """
    lots: deque[list[Any]] = deque()
    out: dict[str, list[_RoundTrip]] = {}
    for fill in sorted(
        report.fills, key=lambda f: (f.trading_date, f.leaf_order, f.seq)
    ):
        if fill.side == perf.BUY:
            lots.append([fill.quantity, fill.price])
            continue
        remaining = fill.quantity
        while remaining > 0 and lots:
            lot = lots[0]
            take = min(remaining, lot[0])
            lot[0] -= take
            remaining -= take
            if fill.price is not None and lot[1] is not None:
                out.setdefault(fill.trading_date, []).append(
                    _RoundTrip(
                        buy_amount=lot[1] * take,
                        sell_amount=fill.price * take,
                        pnl=(fill.price - lot[1]) * take,
                    )
                )
            if lot[0] == 0:
                lots.popleft()
    return out


def _waited_by_day(leaf: _Leaf, index: _Index) -> dict[str, int]:
    """날짜별 최대 ``unresolved_waited_ms`` — 그 잎의 **모든** attempt 에서.

    ``perf`` 의 종목 문서는 운영자가 볼 attempt 만 싣는다
    (:func:`perf._needs_an_operators_eye`) — 전건은 ``read_leaf`` 의 ``attempts`` 다.
    """
    out: dict[str, int] = {}
    for attempt in leaf.report.attempts:
        waited = attempt["unresolved_waited_ms"]
        if not isinstance(waited, int):
            continue
        day_key: str | None = attempt["trading_date"]
        if not isinstance(day_key, str) or not day_key:
            day_key = index.day_of_seq(leaf.sealed_seq.get(str(attempt["attempt_id"])))
        if isinstance(day_key, str) and day_key:
            out[day_key] = max(out.get(day_key, waited), waited)
    return out


def _attempts_by_day(
    leaf: _Leaf, index: _Index
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    """``(날짜별 attempt(전송 시간순), 봉 id → 그 봉에서 나간 주문)``.

    날은 그 주문의 거래일이고, 거래일이 없으면 그 주문을 낸 봉의 날이다
    (:func:`_unresolved_by_day` 와 같은 귀속).
    """
    by_day: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    by_bar: dict[str, dict[str, Any]] = {}
    for attempt in leaf.report.attempts:
        seq = leaf.sealed_seq.get(str(attempt["attempt_id"]))
        bar = index.bar_of_seq(seq)
        if bar is not None and bar not in by_bar:
            by_bar[bar] = attempt
        day_key: str | None = attempt["trading_date"]
        if not isinstance(day_key, str) or not day_key:
            day_key = index.day_of_seq(seq)
        if isinstance(day_key, str) and day_key:
            by_day.setdefault(day_key, []).append(
                (seq if seq is not None else -1, attempt)
            )
    return (
        {
            day_key: [attempt for _, attempt in sorted(rows, key=lambda row: row[0])]
            for day_key, rows in by_day.items()
        },
        by_bar,
    )


def _sum_costs(
    cells: Sequence[Mapping[str, Decimal | None]],
) -> dict[str, Decimal | None]:
    """왕복마다의 비용을 더한다. 한 칸이라도 모르면 그 칸은 ``None`` 이다."""
    # SAFETY: 모르는 비용을 0 으로 더하면 비용 후 손익이 「비용을 뺀 수」로 읽힌다 — 율이 미설정인 구간의 성과가 실제보다 좋게 보인다
    out: dict[str, Decimal | None] = {}
    for key in ("commission", "tax", "total"):
        values = [cell[key] for cell in cells]
        out[key] = (
            None
            if any(value is None for value in values)
            else sum((value for value in values if value is not None), Decimal(0))
        )
    return out


def _after_costs(
    gen: _Generation, day_key: str, assumptions: costs.CostAssumptions
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """그 세대가 그날 닫은 왕복의 ``(수수료, 세금, 비용 후 손익)``.

    왕복이 없는 날은 ``(0, 0, 0)`` 이다 — 「뺄 비용이 없다」 와 「비용률을 모른다」
    를 한 칸으로 그리면 둘 다 거짓이 된다(``hypothetical_pnl`` 의 같은 이유).
    """
    # SAFETY: 왕복이 없는 날은 ``(0, 0, 0)`` 이다 — 「뺄 비용이 없다」 와 「비용률을 모른다」 를 한 칸으로 그리면 둘 다 거짓이 된다
    row = gen.rows.get(day_key)
    gross = Decimal(0) if row is None else _amount(row["pnl_krw"])
    # SAFETY: 손익을 모르는 날의 비용 후 손익은 셀 수 없다 — 비용 전 손익이 None 인 칸 옆에 수를 적으면 그 수가 그 날의 결과로 읽힌다
    if gross is None:
        return None, None, None
    trips = gen.round_trips.get(day_key, [])
    # SAFETY: perf 가 센 왕복 수와 이 짝짓기의 수가 다르면 두 쪽이 같은 왕복을 말하는 것이 아니다 — 그 금액으로 뺀 비용 후 손익은 옆 칸의 비용 전 손익과 짝이 맞지 않는다
    if row is not None and len(trips) != int(row["closed_round_trips"]):
        return None, None, None
    cells = _sum_costs(
        [
            costs.round_trip_costs(trip.buy_amount, trip.sell_amount, assumptions)
            for trip in trips
        ]
    )
    total = cells["total"]
    return cells["commission"], cells["tax"], (None if total is None else gross - total)


def _amount(value: Any) -> Decimal | None:
    """``perf`` 가 문자열로 적은 금액 하나 — 수가 아니면 **모름**이다."""
    if not isinstance(value, str):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _cost_cells(
    generations: Sequence[_Generation],
    day_key: str,
    assumptions: costs.CostAssumptions,
    *,
    countable: bool,
) -> dict[str, Any]:
    """그날의 수수료 · 세금 · 비용 후 손익 — 세대가 둘이면 셋 다 알 때만 더한다."""
    if not countable:
        return {"commission_krw": None, "tax_krw": None, "pnl_after_costs_krw": None}
    triples = [_after_costs(gen, day_key, assumptions) for gen in generations]
    merged: list[Decimal | None] = []
    for index in range(3):
        values = [triple[index] for triple in triples]
        merged.append(
            None
            if any(value is None for value in values)
            else sum((value for value in values if value is not None), Decimal(0))
        )
    return {
        "commission_krw": _cell(merged[0]),
        "tax_krw": _cell(merged[1]),
        "pnl_after_costs_krw": _cell(merged[2]),
    }


def _generation_risk(
    gen: _Generation,
    *,
    day_keys: Sequence[str],
    countable: Mapping[str, bool],
    assumptions: costs.CostAssumptions,
) -> dict[str, Any]:
    """그 세대의 날짜별 비용 후 손익으로 낙폭 통계 — 세대를 넘겨 더하지 않는다.

    손익을 모르는 날이 하나라도 끼면 셋 다 ``None`` 이다(:func:`risk_stats.drawdown_stats`).
    """
    # SAFETY: risk_stats 에는 Decimal 과 None 만 넘긴다 — int·float 를 섞으면 누적에서 타입이 섞이거나 예외가 난다
    days = [key for key in day_keys if key in gen.days]
    series: list[Decimal | None] = [
        _after_costs(gen, key, assumptions)[2] if countable.get(key, False) else None
        for key in days
    ]
    stats = risk_stats.drawdown_stats(series)
    streak = stats["max_loss_streak"]
    return {
        "days_counted": len(days),
        "mdd_krw": _cell(stats["mdd"]),
        "worst_day_krw": _cell(stats["worst_day"]),
        "max_loss_streak_days": None if streak is None else int(streak),
        "basis_note": RISK_BASIS_NOTE,
    }


def _unresolved_by_day(
    leaf: _Leaf, index: _Index, symbols: Sequence[dict[str, Any]]
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """집계 밖 attempt 를 ``(날짜별, 날짜를 정할 수 없는 것)`` 으로.

    거래일이 없는 attempt 는 그 주문을 낸 봉의 날로 떨어뜨리고, 그래도 날을 모르면
    **버리지 않고** 두 번째 목록으로 낸다.
    """
    # SAFETY: 날을 정할 수 없는 미해결 주문을 버리면 브로커에 살아 있을 수 있는 주문이 어느 표에도 없이 사라진다
    out: dict[str, list[dict[str, Any]]] = {}
    undated: list[dict[str, Any]] = []
    for symbol in symbols:
        for attempt in symbol["unresolved_attempts"]:
            day_key = attempt["trading_date"]
            if not isinstance(day_key, str) or not day_key:
                seq = leaf.sealed_seq.get(str(attempt["attempt_id"]))
                day_key = index.day_of_seq(seq)
            entry = {
                "side": attempt["side"],
                "qty": _num(attempt["quantity"]),
                "limit_price": _num(attempt["order_price_krw"]),
                "reason": (
                    f"{perf._attempt_cause(attempt)} · "
                    f"{perf._attempt_observation(attempt)}"
                ),
                STILL_OPEN_KEY: _still_open(attempt),
            }
            if isinstance(day_key, str) and day_key:
                out.setdefault(day_key, []).append(entry)
            else:
                undated.append(entry)
    return out, undated


def _flat_releases_by_day(
    items: list[dict[str, Any]],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """해제(또는 거부된 해제)를 ``(날짜별, 날짜를 정할 수 없는 것)`` 으로.

    날은 그 행의 ``trading_date`` 다 — 해제를 낸 폴이 그 거래일 안에서 잔고를 두 번
    읽은 것이 인식 조건이므로(결정 기록 DR-0006 §4-1), 다른 날의 봉으로 떨어뜨릴
    근거가 없다. 거부 항목의 ``trading_date`` 도 그 시도의 해제 행이 적은 값이다
    (:func:`flat_release.outcomes` 가 ``(거래일, command_id)`` 로 가른다).
    """
    # SAFETY: 날을 정할 수 없는 해제를 버리면 예약이 풀린 사실이 어느 표에도 없이 사라지고, 원장에는 FINAL_QUANTITY_PROOF 만 남아 체결로 증명된 해제처럼 읽힌다
    out: dict[str, list[dict[str, Any]]] = {}
    undated: list[dict[str, Any]] = []
    for item in items:
        day_key = item["trading_date"]
        if isinstance(day_key, str) and len(day_key) == 8 and day_key.isdigit():
            out.setdefault(day_key, []).append(item)
        else:
            undated.append(item)
    return out, undated


def _still_open(attempt: dict[str, Any]) -> bool:
    """그 주문이 **아직 체결될 수 있나** — 뒷날의 판정을 바꾸는 것은 이것뿐이다.

    런타임이 «브로커가 받지 않았다» 로 닫은 attempt(:func:`perf._never_sent`)는
    미해결이 아니라 비체결 종료다 — 다시 채워지지 않는다. 다만 런타임 자신이 그
    판정을 더 믿지 않는 자리가 있고(포지션 리더의 ``_read_never_accepted``), 그 네
    경우는 :func:`perf._never_sent_retraction` 하나가 말한다 — ``perf`` 의 ``status``
    와 라벨도 같은 함수를 읽으므로 CLI 와 일지가 같은 주문을 서로 다르게 적지 않는다.
    """
    # SAFETY: 런타임이 그 판정을 되돌리는 경우를 여기서 보지 않으면 브로커에 살아 있는 수량이 일지에서 «없던 일» 로 읽힌다
    if not perf._never_sent(attempt):
        return True
    return perf._never_sent_retraction(attempt) is not None


def _public(entry: dict[str, Any]) -> dict[str, Any]:
    """내부 표식을 벗긴 사본 — ``tos-days/1`` 에 없는 키는 문서에 넣지 않는다."""
    return {key: value for key, value in entry.items() if key != STILL_OPEN_KEY}


def _stray_entries(
    symbols: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``perf`` 가 집계에 넣지 못한 체결 — ``(방향 모름·날 모름, 짝 없는 매도)``.

    ``perf`` 는 이것들을 종목 문서에만 적는다. 날짜 행까지 오지 않으면 그 날이
    «왕복 0 · 깨끗» 으로 읽히는데, 실제로는 세지 못한 체결이 있었던 날이다.
    """
    unattributed = [
        {
            "date": _iso(stray["trading_date"]),
            "side": stray["side"],
            "qty": _num(stray["quantity"]),
            "reason": stray["reason"],
        }
        for symbol in symbols
        for stray in symbol["unattributed_fills"]
    ]
    unmatched = [
        {
            "date": _iso(sell["trading_date"]),
            "side": sell["side"],
            "qty": _num(sell["quantity"]),
            "reason": UNMATCHED_SELL_REASON,
        }
        for symbol in symbols
        for sell in symbol["unmatched_sell_fills"]
    ]
    return unattributed, unmatched


def _stray_taints_every_day(entry: Mapping[str, Any]) -> bool:
    """이 집계 밖 체결이 그 tenant 의 **모든 날**을 빼나 — 날짜 행과 ``taints`` 가 읽는 한 자리.

    날을 모르는 체결은 라이브 세대에서 어느 날의 것일 수도 있다. 보관된 세대의 것은
    어느 날도 빼지 않는다 — 날을 모르고 그 잎은 더 자라지 않는다.
    """
    return entry["date"] is None and entry["generation_state"] == GENERATION_LIVE


def _stray_cells(
    entry: dict[str, Any], gen: _Generation, rendered_dates: Sequence[str]
) -> dict[str, Any]:
    """집계 밖 체결 하나에 세대와 판정 영향을 붙인다 — 이미 관측된 체결은 그 날만 뺀다."""
    cells = {**entry, "leaf_generation": gen.tag, "generation_state": gen.state}
    # SAFETY: 모든 날을 빼는 이 한 건의 칸을 거짓으로 적으면 화면이 모든 날을 더럽다고 그리면서 그 원인 항목에는 경고를 달지 않는다 — 운영자가 왜 더러운지 찾을 자리가 없다
    return {
        **cells,
        "taints": (
            bool(rendered_dates)
            if _stray_taints_every_day(cells)
            else _taints_entry(
                gen, day_key=entry["date"], day_keys=rendered_dates, forward=False
            )
        ),
    }


def _iso(day_key: Any) -> str | None:
    """``YYYYMMDD`` → ``YYYY-MM-DD``. 날이 아니면 ``None`` — 지어내지 않는다."""
    if not isinstance(day_key, str) or len(day_key) != 8 or not day_key.isdigit():
        return None
    return f"{day_key[:4]}-{day_key[4:6]}-{day_key[6:]}"


def _generation_tag(path: Path, bases: Sequence[str], live_name: str | None) -> str:
    """그 잎 디렉터리의 세대 이름 — 보관이면 꼬리표, 지금 쓰는 잎이면 :data:`LIVE_GENERATION`.

    보관이 아닌 잎이 둘 이상일 수 있다 — 선물 트리는 월물마다 잎이 하나이고 롤 뒤에도
    지난 월물의 잎이 그 자리에 남는다.
    """
    if path.parent.name != ARCHIVE_DIRNAME:
        # SAFETY: 월물이 구른 선물 트리의 잎 둘을 다 `live` 로 적으면 두 세대가 같은 이름으로 서서 어느 쪽 수인지 가릴 수 없다
        return LIVE_GENERATION if path.name == live_name else path.name
    for base in sorted(bases, key=len, reverse=True):
        if path.name.startswith(f"{base}."):
            return path.name[len(base) + 1 :]
    return path.name


def _is_this_leaf(name: str, bases: Sequence[str]) -> bool:
    """그 보관 디렉터리가 이 잎의 이전 세대인가 — 다른 월물·다른 종목은 아니다."""
    return any(name == base or name.startswith(f"{base}.") for base in bases)


def _candidate_leaves(
    *,
    tenant: export_symbols.Tenant,
    sessions: dict[str, status_board.TenantSession],
    state_dir: Path,
    live_name: str | None,
) -> tuple[list[tuple[str, Path]], list[Note]]:
    """이 tenant 의 잎 세대 전부 — 라이브 자리와 러너가 말한 자리, 그리고 보관된 것 전부.

    세션이 적은 잎 경로만 모으면 **재창세 전의 날**이 새 잎에서 읽힌다(그 잎에는 그 날의
    기록이 없으니 «거래 0 · 손익 0 · 깨끗» 으로 읽힌다). 보관 디렉터리를 같이 찾는다.
    """
    named: list[Path] = []
    for day_key in sorted(sessions):
        leaf = sessions[day_key].runner.data_leaf
        if leaf:
            named.append(Path(leaf))
    fallback = export_symbols._leaf_path(state_dir, tenant)
    if fallback is not None:
        named.append(fallback)
    bases = sorted(
        {path.name for path in named} | ({live_name} if live_name else set())
    )

    notes: list[Note] = []
    found: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    data_root = state_dir / f"{tenant.tree_id}{perf.TENANT_DATA_PARENT_SUFFIX}"
    archive = data_root / ARCHIVE_DIRNAME
    children = sorted(archive.iterdir()) if archive.is_dir() else []
    for child in children + named:
        if child in seen:
            continue
        seen.add(child)
        if not child.is_dir() or (
            child.parent.name == ARCHIVE_DIRNAME
            and not _is_this_leaf(child.name, bases)
        ):
            continue
        tag = _generation_tag(child, bases, live_name)
        if not (child / si.EVIDENCE_FILE_NAME).is_file():
            notes.append(
                Note(
                    f"{tenant.tree_id} 세대 {tag}: 잎이 아니다(체결 기록 파일이 없다)"
                    " — 세대로 세지 않았다"
                    " (보관으로 옮겨진 잎일 수 있다 — `sts tos perf --leaf <보관 잎>` 로 읽는다)"
                )
            )
            continue
        found.append((tag, child))
    return found, notes


def _snapshot_facts(path: Path) -> tuple[frozenset[str] | None, int | None]:
    """그 잎이 가진 봉의 날과 **첫 봉의 시각(ms)** — 시세 저장소만 읽는 싼 질의.

    시각은 한 날에 걸친 세대들의 순서다(꼬리표 이름은 순서가 아니다). 읽지 못하면
    ``(None, None)`` 이고 그때 순서는 디렉터리 mtime 으로 내려간다.
    """
    try:
        snapshots = si.read_snapshots(path)
    except Exception:  # noqa: BLE001 — 사유는 결정 리더가 다시 말한다
        return None, None
    days = {si.session_day_of(snapshot.raw_event_id) for snapshot in snapshots}
    started = min((snapshot.as_of_ms for snapshot in snapshots), default=None)
    return frozenset(day for day in days if day is not None), started


def _moved_ms(path: Path) -> float:
    """그 잎 디렉터리의 mtime — 보관으로 옮겨진 때. 읽지 못하면 ``0.0``."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _read_generation(
    tag: str,
    path: Path,
    *,
    order: int,
    window: frozenset[str],
    leaves: dict[str, status_board.LeafFacts] | None = None,
) -> _Generation:
    """한 세대 — 체결 리더는 늘, 결정 리더는 구간에 닿는 세대만."""
    archived = path.parent.name == ARCHIVE_DIRNAME
    moved = _moved_ms(path)
    report = perf.read_leaf(path, leaf_order=order)
    if report.error is not None:
        blank = _Leaf(path=path, report=report, facts=status_board.LeafFacts())
        return _Generation(
            tag=tag,
            leaf=blank,
            index=_index_leaf(blank),
            rows={},
            unresolved={},
            undated=[],
            unattributed=[],
            unmatched=[],
            sends_by_day={},
            days=frozenset(),
            archived=archived,
            moved_ms=moved,
        )
    document = perf.build_report([report])
    rows = _day_rows(document["symbols"])
    cheap, started = _snapshot_facts(path)
    days = set(rows) | {fill.trading_date for fill in report.fills}
    if cheap is not None:
        days |= cheap
    # SAFETY: 구간에 닿지 않는 세대까지 결정 리더로 읽으면 보관 세대가 쌓인 tenant 에서 이 명령이 분 단위로 길어진다 — 그 세대에서 쓰는 것은 체결과 날뿐이다
    # SAFETY: 거래일이 없는 미해결 주문이 있는 세대는 건너뛰지 않는다 — 결정 기록을 읽지 않으면 그 주문의 날이 «정할 수 없다» 로 보이고, 그 한 건이 tenant 의 모든 날을 깨끗한 날에서 뺀다
    full = (
        cheap is None
        or bool(days & window)
        or any(
            not isinstance(attempt["trading_date"], str) or not attempt["trading_date"]
            for symbol in document["symbols"]
            for attempt in symbol["unresolved_attempts"]
        )
    )
    facts = (
        status_board.read_leaf_cached(path, leaves)
        if full
        else status_board.LeafFacts()
    )
    leaf = _Leaf(path=path, report=report, facts=facts, sealed_seq=_sealed_seq(facts))
    index = _index_leaf(leaf)
    days |= set(index.records_by_day)
    trips = _round_trips(report)
    waited = _waited_by_day(leaf, index)
    attempts, sends_by_bar = _attempts_by_day(leaf, index)
    unresolved, undated = _unresolved_by_day(leaf, index, document["symbols"])
    days |= set(unresolved)
    releases, releases_undated = _flat_releases_by_day(report.broker_flat_releases)
    refusals, refusals_undated = _flat_releases_by_day(
        report.broker_flat_release_refusals
    )
    # SAFETY: 해제 행만 있는 날을 세대의 날로 세지 않으면 「어느 세대에도 그날의 기록이 없다」 로 차단하는데 그 문장이 거짓이다 — 그 세대가 그 날의 행을 가지고 있다
    days |= set(releases) | set(refusals)
    unattributed, unmatched = _stray_entries(document["symbols"])
    sends: Counter[str] = Counter()
    for seq in leaf.sealed_seq.values():
        day = index.day_of_seq(seq)
        if day is not None:
            sends[day] += 1
    return _Generation(
        tag=tag,
        leaf=leaf,
        index=index,
        rows=rows,
        unresolved=unresolved,
        undated=undated,
        unattributed=unattributed,
        unmatched=unmatched,
        sends_by_day=dict(sends),
        days=frozenset(days),
        round_trips=trips,
        waited_ms=waited,
        flat_releases=releases,
        flat_releases_undated=releases_undated,
        flat_refusals=refusals,
        flat_refusals_undated=refusals_undated,
        attempts_by_day=attempts,
        fills_by_attempt={fill.attempt_id: fill for fill in report.fills},
        sends_by_bar=sends_by_bar,
        decisions_read=full,
        archived=archived,
        started_ms=started,
        moved_ms=moved,
    )


def _generations(
    *,
    tenant: export_symbols.Tenant,
    sessions: dict[str, status_board.TenantSession],
    state_dir: Path,
    live_name: str | None,
    window: frozenset[str],
    leaves: dict[str, status_board.LeafFacts] | None = None,
) -> tuple[list[_Generation], list[Note], str | None]:
    """세대 전부(오래된 것부터)와, 읽지 못한 사유들, 그리고 «셀 수 없다» 한 문장."""
    candidates, notes = _candidate_leaves(
        tenant=tenant, sessions=sessions, state_dir=state_dir, live_name=live_name
    )
    generations: list[_Generation] = []
    unreadable: str | None = None
    for order, (tag, path) in enumerate(candidates):
        gen = _read_generation(tag, path, order=order, window=window, leaves=leaves)
        error = gen.leaf.report.error
        if error is not None:
            notes.append(
                Note(
                    f"{tenant.tree_id} 세대 {tag}: 체결을 읽지 못했다 — {error}",
                    blocking=True,
                )
            )
            # SAFETY: 읽지 못한 tenant 의 손익을 0 으로, 그 날들을 «깨끗» 으로 적으면 운영자가 셀 수 없는 구간을 성과 0 과 무사고로 읽는다
            unreadable = (
                f"체결을 읽지 못했다({export_symbols._reduce_error(error)})"
                " — 이 tenant 의 손익과 깨끗한 날은 셀 수 없다"
            )
            continue
        if gen.leaf.facts.error is not None:
            notes.append(
                Note(
                    f"{tenant.tree_id} 세대 {tag}: 결정 기록을 읽지 못했다 "
                    f"(결정·전송·포지션 사유가 비었다) — {gen.leaf.facts.error}"
                )
            )
        for label, undated in (
            ("잔고 평탄 해제", gen.flat_releases_undated),
            ("원장이 거부한 잔고 평탄 해제", gen.flat_refusals_undated),
        ):
            if undated:
                notes.append(
                    Note(
                        f"{tenant.tree_id} 세대 {tag}: {label}"
                        f" {len(undated)}건의 거래일을 정할 수 없다"
                        " — 날짜 행에 세우지 못했다"
                    )
                )
        generations.append(gen)
    generations.sort(key=_generation_order)
    return generations, notes, unreadable


def _generation_order(gen: _Generation) -> tuple[Any, ...]:
    """세대의 순서 — 날, 그리고 한 날에 걸친 것은 **첫 봉의 시각**이 가른다.

    꼬리표 이름은 순서가 아니다(사람이 붙인 말이다) — 이름으로 세우면 장중 재창세에서
    «이전 세대 X 는 여기서 끝난다» 가 엉뚱한 세대를 가리킨다. 첫 봉을 읽지 못한 세대는
    디렉터리 mtime(보관으로 옮겨진 때)으로, 그것도 같으면 꼬리표로 내려간다.
    """
    return (
        gen.first_day or "99999999",
        gen.last_day or "99999999",
        gen.started_ms is None,
        gen.started_ms or 0,
        gen.moved_ms,
        gen.tag,
    )


def _carry(gen: _Generation, day_key: str) -> int:
    """그 세대의 장부가 그날 마감에 아는 미청산 수량 — 그 세대 안에서만 이어진다."""
    prior = [row for date, row in sorted(gen.rows.items()) if date <= day_key]
    return _int(prior[-1]["open_quantity_end"]) if prior else 0


def _effective(generations: Sequence[_Generation], day_key: str) -> _Generation | None:
    """그날 **서 있던** 세대 — 그날 이전에 시작한 세대 중 가장 새것."""
    started = [
        gen
        for gen in generations
        if gen.first_day is not None and gen.first_day <= day_key
    ]
    return started[-1] if started else None


def _attributed(generations: Sequence[_Generation], day_key: str) -> list[_Generation]:
    """그날의 기록을 실제로 가진 세대 — 한 날에 둘일 수 있다(장중 재창세)."""
    return [gen for gen in generations if day_key in gen.days]


def _holding(generations: Sequence[_Generation], day_key: str) -> int:
    """그날 마감의 보유 — 그날을 가진 세대들의 합, 없으면 서 있던 세대의 이월."""
    mine = _attributed(generations, day_key)
    if not mine:
        standing = _effective(generations, day_key)
        mine = [] if standing is None else [standing]
    return sum(_carry(gen, day_key) for gen in mine)


def _merged_row(
    generations: Sequence[_Generation], day_key: str
) -> dict[str, Any] | None:
    """그날의 체결 줄 — 세대가 둘이면 수를 합치고 손익은 둘 다 알 때만 더한다."""
    rows = [gen.rows[day_key] for gen in generations if day_key in gen.rows]
    if not rows:
        return None
    merged = {**rows[0], "bases": set(rows[0]["bases"])}
    for row in rows[1:]:
        _merge_day(merged, row)
    return merged


def _boundary_notes(generations: Sequence[_Generation]) -> dict[str, dict[str, Any]]:
    """세대가 끝난 날 → 그 사실과 이전 세대가 남긴 미청산. 새 잎은 빈 장부로 시작한다.

    한 세대의 끝은 **그 세대가 끝난 뒤에 처음 시작한 세대**의 첫 날이다. 한 날에 둘 이상이
    끝났으면(장중에 잎을 여러 번 새로 연 날) 그 날에서 **더한다** — 날마다 덮어쓰면 미청산을
    남긴 세대가 겹친 세대에 가려진다(A 가 미청산으로 끝나고 B 가 다음 날 하루만 돌고 같은
    날 또 새 잎이 열리면, (A,B) 가 (B,새 잎) 에 덮여 A 의 미청산이 사라졌다).
    """
    # SAFETY: 한 날의 경계를 덮어쓰면 미청산을 남긴 세대가 겹친 세대에 가려져 그 날이 «깨끗» 으로 세어진다
    out: dict[str, dict[str, Any]] = {}
    for index, older in enumerate(generations):
        if older.last_day is None:
            continue
        # SAFETY: 그 세대가 끝나기 전에 시작한 세대를 후임으로 보면 아직 그 세대가 돌던 날에 미청산을 적는다
        newer = next(
            (
                gen
                for gen in generations[index + 1 :]
                if gen.first_day is not None and gen.first_day >= older.last_day
            ),
            None,
        )
        if newer is None or newer.first_day is None:
            continue
        day_key = newer.first_day
        left = older.end_open_quantity
        note = f"새 잎 `{newer.tag}` — 이전 세대 `{older.tag}` 는 여기서 끝난다"
        if left:
            note += f" · 그 세대는 미청산 {left}주로 끝났다(새 잎은 그것을 모른다)"
        bucket = out.setdefault(day_key, {"note": "", "left": 0, "olders": []})
        bucket["note"] = f"{bucket['note']} · {note}" if bucket["note"] else note
        bucket["left"] += left
        bucket["olders"].append((older.tag, left))
    return out


#: 끝이 없는 구간의 끝 — 어떤 ``YYYYMMDD`` 보다 크다(라이브 세대의 미해결).
_OPEN_END = "99999999"


def _taint_span(
    gen: _Generation, day_key: str | None, *, forward: bool
) -> tuple[str, str] | None:
    """이 한 건이 «깨끗한 날» 에서 빼는 날들 — 닫힌 구간. 빼지 않으면 ``None``.

    라이브 세대의 미해결 주문은 브로커에 아직 살아 있을 수 있어 **뒷날에도** 체결될 수
    있다 — 그 날부터 끝이 없다(잎이 그 주문을 해결로 적으면 그때부터 빠진다). 날을
    정할 수 없으면 모든 날이다. 보관된 세대의 미해결은 그 세대가 **마지막으로 선
    날**까지다. 런타임이 비체결로 닫은 것(:func:`_still_open` 이 거짓)과 이미 관측된
    체결은 자기 날만이다.
    """
    # SAFETY: 런타임이 «브로커가 받지 않았다» 로 닫은 주문을 아직 열린 주문처럼 다루면 그 날 뒤의 모든 날이 영영 깨끗한 날에서 빠진다 — 그 주문은 다시 채워지지 않는다
    if not forward:
        return None if day_key is None else (day_key, day_key)
    if not gen.archived:
        return ("" if day_key is None else day_key, _OPEN_END)
    # SAFETY: 보관된 세대의 미해결을 그 세대의 마지막 날 뒤까지 더럽히면 그 tenant 의 깨끗한 날이 영구히 0 에 묶인다 — 런타임은 보관 잎을 더 추적하지 않으므로 그 주문은 증거에서 결코 «해결됨» 이 될 수 없고, 다음 세대는 빈 장부로 시작한다
    # SAFETY: 거꾸로 그 날만 더럽히면 잎을 보관하는 순간 멎어 있던 날들이 소급해서 «깨끗» 이 된다(#1361) — 잎 교체는 멎은 tenant 를 푸는 유일한 길인데 그 조치가 게이트 기록의 수를 바꾼다
    last = gen.last_day
    if last is None:
        return None
    return (day_key or gen.first_day or last, last)


@dataclass(frozen=True)
class _Taints:
    """미해결 주문이 더럽히는 날 — **구간과 무관하게** 정해진다.

    같은 날은 어떤 ``--from``/``--to`` 로 봐도 같은 판정이어야 하고, 그 잎이 지금 라이브
    자리에 있든 보관으로 옮겨졌든 같아야 한다. 그래서 판정의 입력은 구간도 자리도 아니라
    세대와 날이다(:func:`_taint_span`).
    """

    spans: tuple[tuple[str, str], ...]

    def hits(self, day_key: str) -> bool:
        """그 날이 미해결 주문 때문에 깨끗한 날이 아닌가."""
        return any(start <= day_key <= end for start, end in self.spans)


def _unresolved_taints(generations: Sequence[_Generation]) -> _Taints:
    """세대별 미해결 주문 → :class:`_Taints`. 건마다 :func:`_taint_span` 이 날들을 말한다."""
    spans: list[tuple[str, str]] = []
    for gen in generations:
        dated = [
            (day_key, entry)
            for day_key, entries in gen.unresolved.items()
            for entry in entries
        ]
        for day_key, entry in dated + [(None, entry) for entry in gen.undated]:
            span = _taint_span(gen, day_key, forward=entry[STILL_OPEN_KEY])
            if span is not None:
                spans.append(span)
    return _Taints(spans=tuple(spans))


def _taints_entry(
    gen: _Generation, *, day_key: str | None, day_keys: Sequence[str], forward: bool
) -> bool:
    """이 한 건이 구간의 어느 날을 «깨끗한 날» 에서 빼나 — 계약의 ``taints``."""
    span = _taint_span(gen, day_key, forward=forward)
    return span is not None and any(
        span[0] <= rendered <= span[1] for rendered in day_keys
    )


@dataclass(frozen=True)
class _BarFacts:
    """내보낸 봉 문서가 아는 것 — 봉마다 발화한 규칙 id 와 그 봉의 가격.

    ``read`` 와 ``bars`` 가 따로 있는 이유: 규칙 id 가 **없다**는 것은 「그 봉은
    손절이 아니었다」 와 「그 봉이 이 문서에 없다」 둘 다이고, 뒤쪽을 앞쪽으로 읽으면
    손절이 실제로 닫은 날이 «발화 없음»(``UNOBSERVED``)으로 보고된다.
    """

    #: 문서를 **읽었나**. 거짓이면 ``bars`` 는 비어 있고 그 날에 대해 아무것도 모른다.
    read: bool = False
    #: 그 문서가 담은 봉 id 전부 — 규칙이 발화하지 않은 봉도 담는다.
    bars: frozenset[str] = frozenset()
    rules: dict[str, str] = field(default_factory=dict)
    prices: dict[str, Decimal] = field(default_factory=dict)


def _bar_facts(
    bars_dir: Path | None,
    session_name: str | None,
    *,
    price_field: str | None = None,
    price_scale: int | None = None,
) -> _BarFacts:
    """내보낸 봉 문서의 봉 → 발화한 규칙 id, 그리고 그 봉의 **결정가**.

    규칙 id 는 durable evidence 에 **없다**(``session_inputs.build_live_lineage``
    의 ``rule_id``: always null) — 유일하게 그것을 아는 기록이 이 문서다. 봉의
    가격도 증거에 없다(발행 필드 값은 봉 문서에만 있다). 없으면 빈 매핑이고,
    그때 청산은 규칙별로 갈리지 않고 결정가는 ``null`` 이다(지어내지 않는다).
    """
    if bars_dir is None or not session_name:
        return _BarFacts()
    try:
        raw = json.loads(
            (bars_dir / export_bars.BARS_SUBDIR / f"{session_name}.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, json.JSONDecodeError, UnicodeError):
        return _BarFacts()
    bars = raw.get("bars") if isinstance(raw, dict) else None
    if not isinstance(bars, list):
        return _BarFacts()
    rules: dict[str, str] = {}
    prices: dict[str, Decimal] = {}
    covered: set[str] = set()
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        event_id, rule_id = bar.get("raw_event_id"), bar.get("decision_rule_id")
        if not isinstance(event_id, str) or not event_id:
            continue
        covered.add(event_id)
        if isinstance(rule_id, str) and rule_id:
            rules[event_id] = rule_id
        price = _bar_price(bar, price_field, price_scale)
        if price is not None:
            prices[event_id] = price
    return _BarFacts(read=True, bars=frozenset(covered), rules=rules, prices=prices)


def _bar_price(
    bar: Mapping[str, Any], price_field: str | None, price_scale: int | None
) -> Decimal | None:
    """한 봉의 결정가 — 발행 필드 값을 그 필드의 배수로 나눈 것."""
    # SAFETY: 배수를 모를 때 1 로 떨어지면 가격이 100배가 되고 가격 차이도 100배가 된다 — 틀려 보이지 않고 아주 나쁜 집행처럼 보인다
    if not price_field or not price_scale or price_scale <= 0:
        return None
    for key in ("fields", "env_values"):
        values = bar.get(key)
        if not isinstance(values, Mapping) or price_field not in values:
            continue
        raw = values[price_field]
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            continue
        try:
            return _positive(Decimal(str(raw)) / Decimal(price_scale))
        except (InvalidOperation, ArithmeticError):
            return None
    return None


def _positive(value: Decimal | None) -> Decimal | None:
    """0 이하인 «가격» 은 가격이 아니다 — :func:`risk_stats.adverse_diff` 가 거부한다."""
    return value if value is not None and value.is_finite() and value > 0 else None


def _exits_by_rule(
    generations: Sequence[_Generation],
    *,
    day_key: str,
    exit_side: str,
    rule_by_bar: dict[str, str],
) -> dict[str, int]:
    """그날 닫힌 체결을 **닫은 규칙**별로. 규칙을 모르는 체결은 세지 않는다."""
    if not rule_by_bar:
        return {}
    counts: Counter[str] = Counter()
    for gen in generations:
        for fill in gen.leaf.report.fills:
            if fill.trading_date != day_key or fill.side != exit_side:
                continue
            bar = gen.index.bar_of_seq(fill.order_seq)
            rule_id = None if bar is None else rule_by_bar.get(bar)
            if rule_id is not None:
                counts[rule_id] += 1
    return dict(sorted(counts.items()))


def _count(value: Any) -> int | None:
    """수량 하나를 정수로. 수가 아니거나 정수가 아니거나 0 이하면 ``None`` 이다."""
    parsed = value if isinstance(value, Decimal) else _amount(value)
    if parsed is None or not parsed.is_finite() or parsed != parsed.to_integral_value():
        return None
    whole = int(parsed)
    return whole if whole > 0 else None


def _quantities(
    attempt: Mapping[str, Any], fill: perf.Fill | None
) -> tuple[int | None, int | None]:
    """그 주문의 ``(주문 수량, 체결 수량)``. 모르는 수량은 ``None`` 이다."""
    # SAFETY: 미해결 주문의 체결 수량을 0 으로 넘기면 「미체결」로 분류되어, 아직 채워질 수 있는 주문이 집행 실패로 적힌다
    ordered = _count(attempt["quantity"])
    if fill is not None:
        return ordered, _count(fill.quantity)
    # SAFETY: 부분 체결 행은 브로커 누계다 — 줄끼리 더하지 않고 마지막 누계를 그대로 읽는다
    partial = _count(attempt["partial_filled_quantity"])
    if partial is not None:
        return ordered, partial
    if attempt["status"] == perf.STATUS_NO_FILL:
        # SAFETY: 런타임이 «받지 않았다» 를 되돌린 주문의 체결 수량은 0 이 아니라 모름이다 — 브로커에 남은 수량을 0 으로 적으면 미체결로 분류되고 재시도 추정까지 그 수를 딛는다
        retracted = perf._never_sent(dict(attempt)) and _still_open(dict(attempt))
        return ordered, (None if retracted else 0)
    return ordered, None


def _never_received(attempt: Mapping[str, Any]) -> bool:
    """브로커가 그 주문을 **받지 않았다** — 미체결 전송이 아니다.

    런타임 자신이 그 판정을 되돌리는 자리가 있고(:func:`_still_open`), 되돌린
    주문은 브로커에 살아 있을 수 있으므로 여기서도 전송으로 센다.
    """
    # SAFETY: 되돌려진 판정까지 「받지 않았다」로 세면 브로커에 남은 수량이 집행 통계에서 빠져, 그 날의 체결 상태 합이 실제 전송보다 작아진다
    return perf._never_sent(dict(attempt)) and not _still_open(dict(attempt))


def _fill_states(
    generations: Sequence[_Generation], day_key: str
) -> dict[str, int | None]:
    """그날 전송의 체결 상태별 건수와, 같은 방향 재시도의 **추정** 건수.

    재지정 사건은 증거에 없다 — 재시도는 «앞 전송이 비체결로 끝난 뒤 같은 방향의
    새 전송» 으로 추정한 수이고, 키 이름이 그것을 말한다
    (:func:`execution_stats.same_side_retry_count_estimated`).

    브로커가 받지 않은 주문은 넷 중 어디에도 들어가지 않는다 — 그것은 «미체결 전송»
    이 아니라 나가지 않은 주문이고, ``never_sent`` 로 따로 센다.
    """
    pairs: list[tuple[int, int | None]] = []
    retries = 0
    unreadable = 0
    never_sent = 0
    for gen in generations:
        # SAFETY: 재시도는 세대 안에서만 이어 센다 — 한 세대의 마지막 전송과 다음 세대의 첫 전송을 붙여 세면 새 잎의 첫 주문이 이전 장부의 재시도로 적힌다
        sends: list[tuple[str, int | None]] = []
        for attempt in gen.attempts_by_day.get(day_key, []):
            if _never_received(attempt):
                never_sent += 1
                continue
            ordered, filled = _quantities(
                attempt, gen.fills_by_attempt.get(str(attempt["attempt_id"]))
            )
            side = attempt["side"]
            if ordered is None or side not in (perf.BUY, perf.SELL):
                # SAFETY: 수량이나 방향을 읽지 못한 전송을 조용히 버리면 그 날의 체결 상태 합이 전송 수보다 작은데 아무도 그 차이를 모른다
                unreadable += 1
                continue
            pairs.append((ordered, filled))
            sends.append((str(side), filled))
        retries += execution_stats.same_side_retry_count_estimated(sends)
    counts: dict[str, int | None] = dict(execution_stats.fill_state_counts(pairs))
    counts["never_sent"] = never_sent
    counts["attempts_unreadable"] = unreadable
    counts["same_side_retries_estimated"] = retries
    return counts


def _price_paths(
    generations: Sequence[_Generation], day_key: str, prices: Mapping[str, Decimal]
) -> list[dict[str, Any]]:
    """그날 전송마다 결정가 → 전송가 → 체결가의 **불리한 쪽이 양수**인 차이.

    결정가는 그 전송을 낸 봉의 가격 필드다(전송 seq → 봉 연결은 이미 있다). 봉을
    못 찾거나 봉 문서가 없으면 ``null`` 이다. 브로커가 받지 않은 주문은 줄이 나지
    않는다 — 집행된 가격이 없으므로 가격 차이도 없다.
    """
    out: list[dict[str, Any]] = []
    for gen in generations:
        for attempt in gen.attempts_by_day.get(day_key, []):
            side = attempt["side"]
            if side not in (perf.BUY, perf.SELL) or _never_received(attempt):
                continue
            bar = gen.index.bar_of_seq(
                gen.leaf.sealed_seq.get(str(attempt["attempt_id"]))
            )
            fill = gen.fills_by_attempt.get(str(attempt["attempt_id"]))
            # SAFETY: 체결가가 없을 때 지정가로 떨어뜨리면 전송가→체결가 차이가 늘 0 이 되어 「언제나 지정가에 체결됐다」로 읽힌다
            fill_price = None if fill is None else _positive(fill.execution_price)
            decision = None if bar is None else prices.get(bar)
            sent = _positive(_amount(attempt["order_price_krw"]))
            path = execution_stats.price_path(str(side), decision, sent, fill_price)
            out.append(
                {
                    "side": side,
                    "decision_bar_id": bar,
                    "decision_bar_precision": PRECISION_BAR,
                    "decision_price_krw": _cell(decision),
                    "sent_price_krw": _cell(sent),
                    "fill_price_krw": _cell(fill_price),
                    **{key: _cell(value) for key, value in path.items()},
                }
            )
    return out


def _stop_execution(
    generations: Sequence[_Generation],
    day_key: str,
    *,
    facts: _BarFacts,
    stop_rule_ids: frozenset[str] | None,
    in_tree: bool | None,
    tree_rules: frozenset[str] | None,
    boot: str,
    bars_ran: bool,
    no_records: bool,
    unreadable: bool,
) -> dict[str, Any]:
    """``null`` 판정의 사유가 여럿이므로 옆 키들이 그것을 가른다 — 한 칸으로 읽지 말 것.

    어느 규칙이 손절인지는 **설정**이 말하고(:func:`load_stop_rule_ids`), 그 규칙이
    이 트리에 있는지는 트리의 전략이, 어느 봉이 그것을 발화했는지는 내보낸 봉
    문서만 안다. 판정이 ``null`` 인 사유는 서로 다른 뜻이다:
    ``rule_ids_declared`` 거짓(설정에 목록이 없거나 비었다) · ``stop_rule_in_tree``
    가 거짓(이 트리에 손절 규칙이 없다)이나 ``null``(트리의 규칙이나 그 선언을 읽지
    못했다) · ``decision_bars_covered`` 거짓(그 날의 결정 봉을 봉 문서가 다 담지
    않았다 · 그 날의 기록을 읽지 못했다 · 봉이 돌았는데 그 날의 기록이 없다 · 그 날 뒤에
    트리의 규칙이 바뀌었다 · 봉인 행을
    다 읽지 못한 세대가 그 날의 기록을 갖는다) · 그 날 **봉이 돌지 않았다**(세션이
    없다 · BOOT 전에 끝났다 — 봉이 돈 뒤 장중에 죽거나 producer 가 멎거나 ``rc`` 가
    불량한 날은 판정한다) · 그 날이 아직 진행 중이다 · 발화마다의 ``verdict`` 가 ``null``
    (전송됐는데 체결 수량을 모르거나, 체결은 있고 주문 수량을 몰라 부분·전량을 가를 수
    없거나, 전송이 있었는지 자체를 모른다) · ``firings`` 가 여러
    세대에 걸치거나 섞인 결과여서 하루로 접을 수 없는 날.
    """
    # SAFETY: 선언이 빈 목록인 것과 없는 것을 「발화 없음」으로 읽지 않는다 — 어느 규칙이 손절인지 모르는 날이 UNOBSERVED 로 보고되면 게이트가 열리지 않는 사실이 열린 것처럼 보인다
    declared = bool(stop_rule_ids)
    declared_ids = stop_rule_ids or frozenset()
    firings: list[dict[str, Any]] = []
    # SAFETY: 그 날의 기록을 읽지 못한 날(잎을 읽지 못했다 · 봉이 돌았는데 어느 세대에도 기록이 없다)을 「결정 봉이 전부 담겼다」로 두면 발화를 셀 수 없는 날이 UNOBSERVED 로 보고된다 — 봉 문서에 손절 봉이 있어도 그 날의 색인에는 없으므로 아무 발화도 세지 못한다
    covered = not (no_records or unreadable)
    day_bars: set[str] = set()
    # SAFETY: 진행 중인 날의 마지막 결정 봉은 봉인이 아직 오지 않았을 수 있다 — 그 발화를 NOT_SENT 로 적으면 지금 나가는 중인 손절이 「집행이 멎었다」로 보고된다. 그 앞의 봉은 뒤의 결정이 났으므로 봉인이 없는 것이 사실이다
    pending_bar = (
        _last_decision_bar(generations, day_key) if boot == BOOT_RUNNING else None
    )
    for gen in generations:
        day_records = gen.index.records_by_day.get(day_key, [])
        # SAFETY: 봉인 행을 다 읽지 못한 세대(결정 기록은 읽혔고 extra_rows 가 비었다)는 그 날의 전송 유무를 모른다 — 「전송이 없었다」로 읽으면 실제로 전송·체결된 손절이 NOT_SENT 로 보고된다
        # SAFETY: 그 세대가 **그 날의** 기록을 가질 때만 그 날을 못 센다 — 옛 세대의 결손으로 다른 세대의 날까지 묶으면 멀쩡한 날이 null 이 된다. 결정 기록을 하나도 읽지 못한 세대는 예외다(그 날에 무엇을 했는지 알 수 없다)
        sends_unknown = gen.leaf.facts.error is not None and (
            bool(day_records) or not gen.index.records_by_day
        )
        if sends_unknown:
            covered = False
        for record in day_records:
            bar = str(record["raw_event_id"])
            day_bars.add(bar)
            if bar not in facts.bars:
                # SAFETY: 봉 문서가 그 날의 결정 봉을 다 담지 않으면 어느 봉이 손절이었는지 알 수 없다 — 규칙 id 가 비었다고 「발화 없음」으로 적으면 손절이 실제로 닫은 날이 UNOBSERVED 로 보고된다
                covered = False
                continue
            rule_id = facts.rules.get(bar)
            # SAFETY: 지금 트리에 없는 규칙 id 가 그 날 발화했으면 그 날 뒤에 트리가 바뀐 것이다 — 지금의 손절 이름으로 옛 날을 세면 손절이 실제로 닫은 날이 UNOBSERVED 로 보고된다(옛 이름을 설정에 남기면 「이 트리에 손절 규칙이 없다」로도 읽힌다)
            if (
                tree_rules is not None
                and rule_id is not None
                and rule_id not in tree_rules
            ):
                covered = False
            if not declared or rule_id is None or rule_id not in declared_ids:
                continue
            firings.append(
                _stop_firing(
                    gen,
                    bar=bar,
                    rule_id=rule_id,
                    send_unknown=sends_unknown or bar == pending_bar,
                )
            )
    # SAFETY: 봉 문서가 손절이라고 적은 봉이 그 날의 색인에 없으면 그 발화를 셀 수 없다 — 그래도 「발화 없음」으로 적으면 손절이 닫은 날이 UNOBSERVED 로 보고된다(잎을 새로 열어 그 날의 기록이 사라진 날의 모양)
    if declared and any(
        rule_id in declared_ids and bar not in day_bars
        for bar, rule_id in facts.rules.items()
    ):
        covered = False
    return {
        "rule_ids_declared": declared,
        # 선언된 손절 규칙이 **이 트리의 전략에** 있나. 없으면(카나리아 · 선물)
        # 그 날은 «발화 없음» 이 아니다 — 발화할 규칙 자체가 없다.
        "stop_rule_in_tree": in_tree,
        # 그 날의 결정 봉이 **전부** 봉 문서에 있고 그 날을 셀 수 있나.
        "decision_bars_covered": covered,
        "verdict": _stop_verdict(
            firings,
            declared=declared,
            in_tree=in_tree,
            bars_ran=bars_ran,
            running=boot == BOOT_RUNNING,
            covered=covered,
        ),
        "firings": firings,
    }


def _stop_verdict(
    firings: Sequence[dict[str, Any]],
    *,
    declared: bool,
    in_tree: bool | None,
    bars_ran: bool,
    running: bool,
    covered: bool,
) -> str | None:
    """그 날 그 tenant 의 ``STOP_EXECUTION`` — 접을 수 없으면 ``null`` 이다.

    ``bars_ran`` 은 그 날 **봉이 돌았나**(:func:`_bars_ran` — 러너가 BOOT 까지
    갔다)다. 부팅 결과가 «거부» 인 날은 두 가지다: BOOT 전에 끝난 날(봉이 돌지
    않았다)과, 봉이 돈 뒤 장중에 죽거나 producer 가 멎거나 ``rc`` 가 불량해 깨끗하지
    않은 날. 뒤쪽은 판정한다 — 그 날 실제로 집행된 손절의 판정을 지우지 않는다.
    """
    # SAFETY: 손절 규칙이 없는 트리(카나리아 · 선물)와 봉이 돌지 않은 날(세션 없음 · BOOT 전 종료)과 진행 중인 날을 UNOBSERVED 로 적으면 「손절 규칙이 있는데 한 번도 발화하지 않았다」로 읽힌다 — 게이트 문서의 UNOBSERVED 는 그 뜻이다. 진행 중인 날은 뒤에 발화가 더 올 수 있으므로 날 판정만 접지 않고 발화별 판정은 그대로 둔다
    if not declared or in_tree is not True or not bars_ran or running or not covered:
        return None
    if not firings:
        return execution_stats.stop_execution(
            stop_fired=False,
            sent=False,
            ordered_qty=None,
            filled_qty=None,
            query_failed=False,
        )
    # SAFETY: 세대가 둘인 날의 발화를 한 판정으로 접으면 다른 장부의 주문을 「재지정」으로 읽는다 — 새 잎은 이전 세대의 주문을 모른다
    if len({firing["leaf_generation"] for firing in firings}) > 1:
        return None
    # SAFETY: 게이트 문서의 UNFILLED 는 «재지정 · 다음 봉 포함해 그날 닫히지 않음» 이고 NOT_SENT 는 «나가지 않음» 이다 — 앞의 발화가 전부 그 둘이면 포지션은 그대로였으므로 그 날의 결과는 마지막 발화의 것이다. 앞쪽에 부분 체결이 끼면 포지션이 줄어든 뒤의 발화라 마지막 판정이 그 날을 말하지 않으므로 값을 만들지 않는다
    if all(
        firing["verdict"] in (STOP_UNFILLED, STOP_NOT_SENT) for firing in firings[:-1]
    ):
        last = firings[-1]["verdict"]
        return last if isinstance(last, str) else None
    return None


def _last_decision_bar(generations: Sequence[_Generation], day_key: str) -> str | None:
    """그 날 **마지막** 결정 기록의 봉 — 봉인을 아직 기다릴 수 있는 봉은 이것뿐이다."""
    last: str | None = None
    for gen in generations:
        for record in gen.index.records_by_day.get(day_key, []):
            last = str(record["raw_event_id"])
    return last


def _stop_firing(
    gen: _Generation, *, bar: str, rule_id: str, send_unknown: bool
) -> dict[str, Any]:
    """손절 발화 하나 — 그 봉에서 나간 주문과 그 결과.

    ``send_unknown`` 은 «이 봉의 전송이 있었는지 알 수 없다» 다(봉인 행을 다 읽지 못한
    세대 · 진행 중인 날의 마지막 봉). 봉인을 **읽었으면** 전송은 사실이므로 그 발화의
    판정은 그대로다 — 모르는 것은 봉인이 없는 경우뿐이다.
    """
    attempt = gen.sends_by_bar.get(bar)
    fill = (
        None
        if attempt is None
        else gen.fills_by_attempt.get(str(attempt["attempt_id"]))
    )
    ordered, filled = (None, None) if attempt is None else _quantities(attempt, fill)
    return {
        "rule_id": rule_id,
        "leaf_generation": gen.tag,
        "decision_bar_id": bar,
        "decision_bar_precision": PRECISION_BAR,
        "send_started_time": None if attempt is None else attempt["send_started_time"],
        "send_started_time_precision": PRECISION_SECOND,
        "fill_observed_bar_id": (
            None if fill is None else gen.index.bar_of_seq(fill.seq)
        ),
        "fill_observed_bar_precision": PRECISION_BAR,
        # SAFETY: 봉인이 없는 것이 「나가지 않았다」인지 「아직 모른다」인지 가른다 — 모르는 것을 NOT_SENT 로 적으면 집행이 멎지 않은 손절이 멎은 것으로 보고된다
        "verdict": (
            None
            if attempt is None and send_unknown
            else execution_stats.stop_execution(
                stop_fired=True,
                # SAFETY: 런타임이 «브로커가 받지 않았다» 로 닫은 주문을 전송됐다고 적으면 판정이 UNFILLED(집행 실패)가 되어, 나가지도 않은 손절을 「나갔는데 안 채워졌다」로 읽는다
                sent=attempt is not None and not _never_received(attempt),
                ordered_qty=ordered,
                filled_qty=filled,
                # SAFETY: ACK 미추적 사유는 뒤에 날짜 복구로 추적이 되살아나도 지워지지 않는다(perf 는 그 행을 그대로 들고 있다) — 그 사유만 보고 QUERY_FAILED 를 적으면 **체결까지 관측된** 손절이 「결과를 모른다」로 보고된다
                query_failed=(
                    attempt is not None
                    and attempt["status"] == perf.STATUS_UNRESOLVED
                    and attempt["ack_untrackable_reason"] is not None
                ),
            )
        ),
    }


def _decisions(generations: Sequence[_Generation], day_key: str) -> dict[str, Any]:
    """그날 **결정된 제안**과 **봉인된 주문**의 수, 그리고 마지막 흐름 정지.

    둘을 따로 낸다 — 제안이 있고 전송이 0 인 tenant(선물 두 트리)는 «거래가 없었다»
    가 아니라 «주문에 이르지 못했다» 이고, 한 수로 합치면 그 사실이 사라진다.
    """
    proposals = 0
    sends = 0
    halt: dict[str, Any] | None = None
    for gen in generations:
        today = gen.index.records_by_day.get(day_key, [])
        proposals += sum(
            1 for record in today if record["outcome_kind"] == si.PROPOSAL_KIND
        )
        sends += gen.sends_by_day.get(day_key, 0)
        block = export_symbols._halt_block(today, day_key, None)
        if block["last_flow"] is not None:
            halt = block["last_flow"]
    return {"proposals": proposals, "sends": sends, "halt": halt}


def _pnl_cells(row: dict[str, Any] | None, *, countable: bool) -> dict[str, Any]:
    """손익과 그 기준 — 셀 수 없는 날의 손익은 0 이 아니라 ``None`` 이다."""
    if not countable:
        return {"pnl_krw": None, "pnl_has_limit_price_fallback": False}
    if row is None:
        return {"pnl_krw": 0, "pnl_has_limit_price_fallback": False}
    bases = row["bases"]
    return {
        "pnl_krw": _num(row["pnl_krw"]),
        "pnl_has_limit_price_fallback": bool(
            bases & {perf.BASIS_ORDER_PRICE, perf.BASIS_MIXED}
        ),
    }


def _total_cell(
    day_blocks: Sequence[dict[str, Any]], key: str, *, countable: bool
) -> int | float | None:
    """구간 합계 한 칸 — 날 하나라도 모르면 ``None``(``pnl_krw`` 와 같은 규칙)."""
    values = [day[key] for day in day_blocks]
    if not countable or any(value is None for value in values):
        return None
    return _cell(sum((Decimal(str(value)) for value in values), Decimal(0)))


def _count_total(day_blocks: Sequence[dict[str, Any]], key: str) -> int | None:
    """구간의 건수 합 — 날 하나라도 모르면 ``None``(아는 것만 더해 0 으로 메우지 않는다)."""
    values = [day[key] for day in day_blocks]
    if any(value is None for value in values):
        return None
    return int(sum(values))


def _resolve_symbol(
    tenant: export_symbols.Tenant,
    sessions: dict[str, status_board.TenantSession],
    day_keys: Sequence[str],
) -> str | None:
    """그 tenant 의 종목. 선물 트리는 계약 코드를 선언하지 않는다(월물이 구른다) —
    그날 돈 세션이 말한 월물을 쓰고, 세션이 없으면 비운다(``export_symbols`` 와 같은 규칙).
    """
    symbol = tenant.symbol
    for day_key in day_keys:
        session = sessions.get(day_key)
        if symbol is None and session is not None and session.runner.instrument:
            symbol = session.runner.instrument
    return symbol


def _outside_days(
    generations: Sequence[_Generation],
    *,
    rendered: frozenset[str],
    day_keys: Sequence[str],
) -> list[dict[str, Any]]:
    """날짜 행에 설 수 없는 미해결 주문 — 날을 모르는 것과 구간 밖의 날에 열린 것.

    행이 없는 날의 미해결을 조용히 버리면 «구간 전부 미해결 0» 이 된다. 이 목록에
    있다는 것이 곧 «이 구간의 판정을 바꾼다» 는 뜻은 아니다 — 그것은 ``taints`` 가
    말한다(구간 뒤의 날에 열린 것과, 그 세대가 산 날이 구간에 닿지 않는 보관 세대의
    것은 바꾸지 않는다).
    """
    start_key = day_keys[0] if day_keys else None
    end_key = day_keys[-1] if day_keys else None
    out: list[dict[str, Any]] = []
    for gen in generations:
        for day_key, entries in sorted(gen.unresolved.items()):
            if day_key in rendered:
                continue
            if start_key is not None and day_key < start_key:
                why = OUTSIDE_BEFORE
            elif end_key is not None and day_key > end_key:
                why = OUTSIDE_AFTER
            else:
                why = OUTSIDE_NO_ROW
            out.extend(
                {
                    **_public(entry),
                    "date": _iso(day_key),
                    "why": why,
                    "leaf_generation": gen.tag,
                    "generation_state": gen.state,
                    "taints": _taints_entry(
                        gen,
                        day_key=day_key,
                        day_keys=day_keys,
                        forward=entry[STILL_OPEN_KEY],
                    ),
                }
                for entry in entries
            )
        # SAFETY: 비체결로 닫힌 주문을 «날을 모른다» 는 이유로 모든 날에 묻으면 그 tenant 의 깨끗한 날이 영구히 0 이 된다 — 그 주문은 어느 날에도 채워지지 않는다
        out.extend(
            {
                **_public(entry),
                "date": None,
                "why": OUTSIDE_UNDATED,
                "leaf_generation": gen.tag,
                "generation_state": gen.state,
                "taints": _taints_entry(
                    gen,
                    day_key=None,
                    day_keys=day_keys,
                    forward=entry[STILL_OPEN_KEY],
                ),
            }
            for entry in gen.undated
        )
    return out


def _generation_note(
    *,
    tags: Sequence[str],
    day_key: str,
    unknown: bool,
    boundary: dict[str, dict[str, Any]],
) -> str | None:
    """그 날의 잎 세대에 대해 수로는 보이지 않는 것."""
    parts: list[str] = []
    if unknown:
        parts.append("어느 세대에도 그날의 기록이 없다 — 체결·손익을 셀 수 없다")
    if len(tags) > 1:
        body = " · ".join(f"`{tag}`" for tag in tags)
        parts.append(
            f"한 날에 세대 {len(tags)}개: {body}"
            " — 수는 합쳤고 손익은 전부 아는 경우만 더했다"
        )
    found = boundary.get(day_key)
    if found is not None:
        parts.append(str(found["note"]))
    return " · ".join(parts) if parts else None


def _end_check_record(
    outcome: str,
    *,
    holding_qty: int | None = None,
    open_order_count: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """계약의 ``end_check`` 한 덩이 — 키는 늘 네 개다."""
    return {
        "outcome": outcome,
        "holding_qty": holding_qty,
        "open_order_count": open_order_count,
        "reason": reason,
    }


def _end_check_int(value: Any) -> int | None:
    """기록의 수 하나. 수가 아니면 **모름**이다 — 0 으로 떨어뜨리지 않는다."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def read_end_check(
    session: status_board.TenantSession | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """그 세션의 종료 점검 기록과, 온전히 읽지 못했을 때의 사유 한 문장.

    ``None`` 은 «기록이 없다» 다 — 이 점검 전의 날이거나, 물어볼 브로커가 없는 선물
    tenant 다. 그 날의 판정은 전과 같다(지난 날들을 뒤늦게 더럽히지 않는다).

    파일이 **있는데** 아는 스키마·결과가 아니면 「모름」으로 읽고 사유를 적는다.
    """
    # SAFETY: 모양을 모르는 기록을 「평탄」으로 읽지 않는다 — 그러면 깨뜨린 기록 하나가 남은 보유를 지우고, 이 점검이 있는 이유가 없어진다
    if session is None:
        return None, None
    path = session.path / END_CHECK_FILE
    if not path.is_file():
        return None, None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return (
            _end_check_record(END_CHECK_UNKNOWN, reason=END_CHECK_UNREADABLE),
            f"{session.name} 의 {END_CHECK_FILE} 를 읽지 못했다"
            f" ({type(exc).__name__}) — 모름으로 읽는다",
        )
    if not isinstance(raw, dict) or raw.get("schema") != END_CHECK_SCHEMA:
        return (
            _end_check_record(END_CHECK_UNKNOWN, reason=END_CHECK_UNREADABLE),
            f"{session.name} 의 {END_CHECK_FILE} 가 {END_CHECK_SCHEMA} 가 아니다"
            " — 모름으로 읽는다",
        )
    outcome = raw.get("outcome")
    if outcome not in _END_CHECK_OUTCOMES:
        return (
            _end_check_record(END_CHECK_UNKNOWN, reason=END_CHECK_UNREADABLE),
            f"{session.name} 의 종료 점검 결과를 모른다 — 모름으로 읽는다",
        )
    reason = raw.get("reason")
    return (
        _end_check_record(
            str(outcome),
            holding_qty=_end_check_int(raw.get("holding_qty")),
            open_order_count=_end_check_int(raw.get("open_order_count")),
            reason=reason if isinstance(reason, str) and reason else None,
        ),
        None,
    )


def _end_check_disagrees(end_check: dict[str, Any] | None, holding: int) -> bool:
    """증거의 마감 보유와 브로커 조회가 «주식이 남았는가» 에서 갈리는가.

    미체결 주문만 남은 ``not_flat``(보유 0)은 어긋남이 **아니다** — 두 기록이 「주식은
    없다」로 같은 말을 한다. 그 날은 ``not_flat`` 자체로 이미 깨끗한 날이 아니다.
    """
    if end_check is None:
        return False
    if end_check["outcome"] == END_CHECK_FLAT:
        return holding > 0
    if end_check["outcome"] == END_CHECK_NOT_FLAT:
        qty = end_check["holding_qty"]
        return qty is not None and qty > 0 and holding == 0
    return False


def _end_check_phrase(end_check: dict[str, Any]) -> str:
    """기록 하나를 한 구절로. 수가 없으면 「모름」이라고 적는다 — 0 이 아니다."""
    held = end_check["holding_qty"]
    orders = end_check["open_order_count"]
    body = {
        END_CHECK_FLAT: "평탄",
        END_CHECK_NOT_FLAT: "평탄하지 않다",
        END_CHECK_UNKNOWN: "확인하지 못했다(모름)",
    }[end_check["outcome"]]
    tail = f" · 사유 {end_check['reason']}" if end_check["reason"] else ""
    return (
        f"{body} · {'보유 모름' if held is None else f'보유 {held}주'}"
        f" · {'미체결 모름' if orders is None else f'미체결 {orders}건'}{tail}"
    )


def tenant_block(
    *,
    tenant: export_symbols.Tenant,
    roles: dict[str, dict[str, str]],
    tree_dir: Path,
    sessions: dict[str, status_board.TenantSession],
    days: Sequence[_dt.date],
    state_dir: Path,
    scfg: status_board.StreakConfig,
    bars_dir: Path | None,
    today: _dt.date | None = None,
    execution_config: Path = EXECUTION_CONFIG,
    stop_rules_config: Path = bars_explain.PROBE_CONFIG_PATH,
    leaves: dict[str, status_board.LeafFacts] | None = None,
) -> tuple[dict[str, Any], list[Note]]:
    """한 tenant 의 날짜 행과 합계, 그리고 읽지 못한 것·셀 수 없는 것의 사유들."""
    role = _role_of(tenant, roles)
    can_trade = tenant.market == export_symbols.KIND_STOCK
    day_keys = [day.strftime("%Y%m%d") for day in days]
    rendered = frozenset(day_keys)
    symbol = _resolve_symbol(tenant, sessions, day_keys)
    contract = cost_contract(symbol, market=tenant.market, config_path=execution_config)
    assumptions = load_assumptions(contract, execution_config)
    generations, errors, unreadable = _generations(
        tenant=tenant,
        sessions=sessions,
        state_dir=state_dir,
        live_name=symbol,
        window=rendered,
        leaves=leaves,
    )
    outside = _outside_days(generations, rendered=rendered, day_keys=day_keys)
    rendered_dates = [day.isoformat() for day in days]
    unattributed = [
        _stray_cells(entry, gen, rendered_dates)
        for gen in generations
        for entry in gen.unattributed
    ]
    unmatched = [
        _stray_cells(entry, gen, rendered_dates)
        for gen in generations
        for entry in gen.unmatched
    ]
    stray_days = {
        entry["date"] for entry in unattributed + unmatched if entry["date"] is not None
    }
    # SAFETY: 라이브 세대에서 날을 정할 수 없는 집계 밖 체결을 어느 날에도 묻지 않으면 세지 못한 체결이 그 구간의 성과 0·무사고로 읽힌다
    stray_everywhere = any(
        _stray_taints_every_day(entry) for entry in unattributed + unmatched
    )
    # SAFETY: 판정을 구간에 의존하게 하면 같은 날이 --from/--to 에 따라 깨끗/더럽으로 뒤집혀 «깨끗한 날 누적» 이 볼 때마다 달라진다
    taints = _unresolved_taints(generations)
    boundary = _boundary_notes(generations)
    for day_key, found in sorted(boundary.items()):
        for older_tag, left in found["olders"]:
            if not left:
                continue
            errors.append(
                Note(
                    f"{tenant.tree_id} {_iso(day_key)}: 이전 세대 {older_tag} 가"
                    f" 미청산 {left}주로 끝났다 — 새 잎의 보유는 그것을 모른다"
                )
            )
    entry_side, exit_side = (
        (perf.SELL, perf.BUY) if tenant.direction == "SHORT" else (perf.BUY, perf.SELL)
    )
    bars_by_session: dict[str, _BarFacts] = {}
    price_field, price_scale = _price_field_of(tree_dir)
    stop_rule_ids = load_stop_rule_ids(stop_rules_config)
    # 선언된 손절 규칙이 **이 트리에** 있나. 트리의 규칙을 읽지 못하면 ``None``
    # 이고, 그때 그 날의 손절 판정은 «발화 없음» 이 아니라 모름이다.
    tree_rules = tree_rule_ids(tree_dir)
    # SAFETY: 선언이 비었을 때 「이 트리에 손절이 없다」로 단정하지 않는다 — 어느 id 가 손절인지 모르는 채로 트리를 가릴 수는 없다
    stop_in_tree = (
        None
        if tree_rules is None or not stop_rule_ids
        else bool(tree_rules & stop_rule_ids)
    )

    day_blocks: list[dict[str, Any]] = []
    countable_by_day: dict[str, bool] = {}
    for day, day_key in zip(days, day_keys, strict=True):
        session = sessions.get(day_key)
        boot, boot_reason = boot_result(session, scfg, today=today)
        mine = _attributed(generations, day_key)
        # SAFETY: 부팅한 날의 기록이 어느 세대에도 없으면 그 날은 «거래 0» 이 아니라 모름이다 — 0 으로 적으면 재창세 전의 날들이 깨끗한 날로 세어진다
        unknown = _booted(session) and _settled(session) and not mine
        # SAFETY: BOOT 뒤에 ABORT 가 적힌 날(생산자가 장중에 멎었다)도 봉은 돌았다 — 그 날의 기록이 0 인데 손절을 판정하면 발화를 셀 수 없는 날이 UNOBSERVED 로 보고된다(#1245 리뷰)
        no_records = _bars_ran(session) and _settled(session) and not mine
        if unknown:
            errors.append(
                Note(
                    f"{tenant.tree_id} {day.isoformat()}: 부팅했는데 어느 세대에도"
                    " 그날의 기록이 없다 — 체결·손익을 셀 수 없다",
                    blocking=True,
                )
            )
        row = _merged_row(mine, day_key)
        fills = {perf.BUY: 0, perf.SELL: 0}
        if row is not None:
            fills = {perf.BUY: row["buy_fills"], perf.SELL: row["sell_fills"]}
        day_unresolved = [
            entry for gen in mine for entry in gen.unresolved.get(day_key, [])
        ]
        holding = _holding(generations, day_key)
        # 그 저녁 브로커가 말한 것. 기록이 없으면(이 점검 전의 날 · 선물) 판정은 그대로다.
        # SAFETY: 구간과 무관하다 — 그 날 세션의 성질이므로 --from/--to 를 어떻게 잡아도 같은 값이어야 한다
        end_check, end_check_error = read_end_check(session)
        if end_check_error is not None:
            errors.append(
                Note(f"{tenant.tree_id} {day.isoformat()}: {end_check_error}")
            )
        end_check_split = _end_check_disagrees(end_check, holding)
        if end_check_split and end_check is not None:
            # SAFETY: 둘이 갈린 날을 깨끗한 날로 세지 않는다 — 어느 쪽이 맞는지 모르는 것이 곧 발견이고, 「증거가 0 이라 괜찮다」 가 익일 보유를 넘긴 바로 그 침묵이다
            errors.append(
                Note(
                    f"{tenant.tree_id} {day.isoformat()}: {END_CHECK_DISAGREEMENT}"
                    f" — 증거의 마감 보유 {holding}주 · 종료 점검"
                    f" {_end_check_phrase(end_check)}",
                    blocking=True,
                )
            )
        countable = (
            can_trade
            and unreadable is None
            and not unknown
            and boot != BOOT_NOT_RUN
            and not (boot == BOOT_RUNNING and row is None)
        )
        countable_by_day[day_key] = countable
        if session is not None and session.name not in bars_by_session:
            bars_by_session[session.name] = _bar_facts(
                bars_dir,
                session.name,
                price_field=price_field,
                price_scale=price_scale,
            )
        bar_facts = _BarFacts() if session is None else bars_by_session[session.name]
        tags = [gen.tag for gen in mine]
        facts = [_day_facts(gen, day_key) for gen in mine]
        exit_eval = _merge_exit_eval([block for block, _ in facts])
        risk_proof = _merge_risk_proof([block for _, block in facts])
        waited = [gen.waited_ms[day_key] for gen in mine if day_key in gen.waited_ms]
        flat_refusals = [
            entry for gen in mine for entry in gen.flat_refusals.get(day_key, [])
        ]
        day_blocks.append(
            {
                "date": day.isoformat(),
                "boot": boot,
                "boot_reason": boot_reason,
                "entries": fills[entry_side],
                "exits": fills[exit_side],
                "round_trips": 0 if row is None else row["closed_round_trips"],
                "wins": 0 if row is None else row["wins"],
                **_pnl_cells(row, countable=countable),
                **_cost_cells(mine, day_key, assumptions, countable=countable),
                "exits_by_rule": _exits_by_rule(
                    mine,
                    day_key=day_key,
                    exit_side=exit_side,
                    rule_by_bar=bar_facts.rules,
                ),
                # 전송마다 결정가 → 전송가 → 체결가(불리한 쪽이 양수).
                "price_paths": _price_paths(mine, day_key, bar_facts.prices),
                # 그날 전송의 체결 상태 건수와 같은 방향 재시도의 **추정** 건수.
                "fill_states": _fill_states(mine, day_key),
                # 손절 집행 — 판정이 ``null`` 인 사유는 옆 키들이 가른다.
                "stop_execution": _stop_execution(
                    mine,
                    day_key,
                    facts=bar_facts,
                    stop_rule_ids=stop_rule_ids,
                    in_tree=stop_in_tree,
                    tree_rules=tree_rules,
                    boot=boot,
                    bars_ran=_bars_ran(session),
                    no_records=no_records,
                    unreadable=unreadable is not None,
                ),
                "holding_at_close": holding,
                "end_check": end_check,
                "unresolved": [_public(entry) for entry in day_unresolved],
                # 하한이다 — 키 이름에 적는다. 그 날 어느 attempt 도 대기 행을
                # 남기지 않았으면 ``None`` 이고, 0 은 「0ms 기다렸다」 다.
                "unresolved_waited_ms_max_lower_bound": (
                    max(waited) if waited else None
                ),
                # 그 날 잔고 평탄으로 **푼** 예약. 빈 목록은 «읽었고 한 건도
                # 없었다» 다 — 원장 원인이 체결 증명과 같은 값이므로, 센 건수가
                # 둘을 가른다. 거부로 풀리지 않은 시도는 들어오지 않는다: 섞으면
                # 이 길이가 해제 건수가 아니게 되고 화면이 다시 세야 한다.
                "broker_flat_releases": [
                    entry
                    for gen in mine
                    for entry in gen.flat_releases.get(day_key, [])
                ],
                # 그 날의 마지막 시도가 원장의 거부로 끝난 예약. 해제가 아니라 사고
                # 쪽 사실이고 사유(``detail``)가 붙는다 — 그 날을 깨끗한 날에서 뺀다.
                "broker_flat_release_refusals": flat_refusals,
                "position_absent": [
                    {"reason": reason, "bars": bars}
                    for reason, bars in (
                        exit_eval["impossible_by_reason"] if exit_eval else {}
                    ).items()
                ],
                # M5 와 같은 두 블록 — 봉마다 청산을 평가할 수 있었나, 위험 단계에서
                # 멎은 봉의 보유 증명은 무엇이었나. 사유 행이 없는 날은 ``None`` 이다.
                "exit_evaluability": exit_eval,
                "risk_stage_proof": risk_proof,
                "decisions": _decisions(mine, day_key),
                "leaf_generation": tags[0] if len(tags) == 1 else None,
                "leaf_generation_note": _generation_note(
                    tags=tags, day_key=day_key, unknown=unknown, boundary=boundary
                ),
                "clean": (
                    None
                    if boot == BOOT_RUNNING
                    else (
                        unreadable is None
                        and not unknown
                        and boot == BOOT_OK
                        and holding == 0
                        and not day_unresolved
                        # SAFETY: 거부로 끝난 시도를 판정에서 빼면 예약이 풀리지 않았을 수 있는 날이 «무사고» 로 세어지고, 운영자가 그 줄을 찾아 읽을 이유가 사라진다
                        and not flat_refusals
                        and not taints.hits(day_key)
                        and not stray_everywhere
                        and day.isoformat() not in stray_days
                        and not boundary.get(day_key, {}).get("left")
                        and (
                            end_check is None
                            or (
                                end_check["outcome"] == END_CHECK_FLAT
                                and not end_check_split
                            )
                        )
                    )
                ),
            }
        )

    known = [day["pnl_krw"] for day in day_blocks if day["pnl_krw"] is not None]
    transport = transport_of(tree_dir)
    return (
        {
            "tenant": tenant.tree_id,
            "symbol": symbol,
            "label": _label_of(tenant, roles),
            "role": role,
            "transport": transport,
            # 그 수가 실체결인가 합성인가. 전송이 말한다(코드가 정하지 않는다).
            "source": source_of(transport),
            # 이 tenant 의 비용률이 어느 계약 규격에서 왔나 — 율 자체는 문서
            # 머리의 ``cost_assumptions`` 에 있다. 모르면 ``None`` 이고 그때
            # 비용 칸은 전부 «미설정» 이다.
            "cost_contract": contract,
            "error": unreadable,
            "generations": [
                {
                    "tag": gen.tag,
                    "from": _iso(gen.first_day),
                    "to": _iso(gen.last_day),
                    "days_in_window": len(gen.days & rendered),
                    "fills": len(gen.leaf.report.fills),
                    "open_quantity_end": gen.end_open_quantity,
                    "decisions_read": gen.decisions_read,
                    # 세대마다 따로 — 새 잎은 빈 장부로 시작하므로 낙폭을 세대
                    # 경계로 이어 세면 없던 손실이 생긴다.
                    "risk": _generation_risk(
                        gen,
                        day_keys=day_keys,
                        countable=countable_by_day,
                        assumptions=assumptions,
                    ),
                }
                for gen in generations
            ],
            "unresolved_outside_days": outside,
            "unattributed_fills": unattributed,
            "unmatched_sell_fills": unmatched,
            "days": day_blocks,
            "totals": {
                "entries": _count_total(day_blocks, "entries"),
                "exits": _count_total(day_blocks, "exits"),
                # SAFETY: 날짜 행이 없는 구간의 마감 보유를 0 으로 적으면 운영자가 «구간을 평탄하게 끝냈다» 로 읽는다 — 모르는 것은 «모름» 이다
                "holding_at_close": (
                    day_blocks[-1]["holding_at_close"] if day_blocks else None
                ),
                "unresolved_count": sum(len(day["unresolved"]) for day in day_blocks),
                "round_trips": sum(day["round_trips"] for day in day_blocks),
                "wins": sum(day["wins"] for day in day_blocks),
                "pnl_krw": (
                    _num(str(sum((Decimal(str(v)) for v in known), Decimal(0))))
                    if can_trade and len(known) == len(day_blocks)
                    else None
                ),
                **{
                    key: _total_cell(day_blocks, key, countable=can_trade)
                    for key in ("commission_krw", "tax_krw", "pnl_after_costs_krw")
                },
                "days_clean": sum(1 for day in day_blocks if day["clean"] is True),
                "days_total": len(day_blocks),
                "days": count_days(day_blocks),
            },
        },
        errors,
    )


def _sessions_by_tenant(
    *,
    cfg: status_board.BoardConfig,
    days: Sequence[_dt.date],
    today: _dt.date,
    proc_root: Path,
) -> dict[str, dict[str, status_board.TenantSession]]:
    """트리마다 ``{YYYYMMDD: 그날의 세션}`` — 상태판·종목 문서와 같은 고르기."""
    out: dict[str, dict[str, status_board.TenantSession]] = {}
    for day in days:
        day_key = day.strftime("%Y%m%d")
        found = export_symbols._sessions_by_tree(
            cfg, day_key, proc_root=proc_root if day == today else None
        )
        for tree_id, session in found.items():
            out.setdefault(tree_id, {})[day_key] = session
    return out


def count_days(days: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """«깨끗한 날 n / m (진행 중 k일 제외)» — 행들을 **날짜로** 센다.

    tenant 마다의 수를 더하면 세 tenant 가 도는 날이 세 날로 세어진다. 판정은 구간의
    **날**에 대한 것이므로(계획 §0-1), 그 날의 행이 전부 깨끗해야 한다. 깨끗/더럽의
    판정은 날짜 행의 ``clean`` 이고(``None`` 은 아직 판정할 수 없는 날), 이미 더러운
    날이 섞여 있으면 그 날은 «진행 중» 이 아니라 더러운 날이다.
    """
    by_date: dict[str, list[bool | None]] = {}
    for day in days:
        by_date.setdefault(day["date"], []).append(day["clean"])
    clean = pending = 0
    for marks in by_date.values():
        if any(mark is False for mark in marks):
            continue
        # SAFETY: 아직 끝나지 않은 날을 분모에 넣으면 «3/5» 가 되어 운영자가 진행 중인 날을 실패한 날로 읽는다
        if any(mark is None for mark in marks):
            pending += 1
            continue
        clean += 1
    return {"clean": clean, "total": len(by_date) - pending, "pending": pending}


def clean_days(
    document: dict[str, Any],
    *,
    tenants: Sequence[dict[str, Any]] | None = None,
) -> tuple[int, int, int]:
    """판정 대상(전략 tenant)의 날을 센다. ``tenants`` 는 문서의 부분집합으로 좁힌다."""
    counts = count_days(
        day
        for tenant in (document["tenants"] if tenants is None else tenants)
        if tenant["role"] == ROLE_STRATEGY
        for day in tenant["days"]
    )
    return counts["clean"], counts["total"], counts["pending"]


#: 아직 끝나지 않은 날 — 러너가 사유를 적지 않았을 때의 말.
CLEAN_REASON_RUNNING = "진행 중 — 이 날은 판정하지 않는다"

#: 그 날 세션 디렉터리가 아예 없었다.
CLEAN_REASON_NOT_RUN = "세션이 돌지 않았다"

#: 부팅이 거부됐는데 러너가 사유를 적지 않았을 때. :func:`boot_result` 는 늘 사유를
#: 내지만, 비어 있다면 「이유가 없었다」가 아니라 「적히지 않았다」다.
CLEAN_REASON_REFUSED = "부팅 거부 — 사유 모름"

#: 깨끗한 날이 아닌데 **날짜 행이 적은 것 중에는** 그 날을 뺀 사실이 없을 때의 말.
#: 판정은 날짜 행 밖의 사실(앞선 날의 미해결 주문 · 세대 사이의 미청산 …)로도
#: 갈린다. 그때 사유를 지어내지 않고 어디를 읽어야 하는지만 적는다.
CLEAN_REASON_ELSEWHERE = (
    "일지가 이 날을 깨끗한 날로 세지 않았다"
    " — 사유는 날짜 행 밖에 있다(`sts tos day` 의 그 tenant 절)"
)


@dataclass(frozen=True)
class DayVerdict:
    """한 거래일에 대한 일지의 판정과, 깨끗한 날이 아닌 이유 한 줄.

    ``clean`` 은 날짜 행의 ``clean`` **그대로**다 — ``None`` 은 아직 판정할 수 없는
    날이고, 깨끗한 날이 아니다. 상태판의 누적 절이 이 값을 그대로 세므로 «깨끗한
    하루» 의 규칙은 :func:`tenant_block` 한 자리뿐이다.
    """

    clean: bool | None
    reason: str | None


def _verdict_reason(day: Mapping[str, Any], tenant: Mapping[str, Any]) -> str | None:
    """그 날이 깨끗한 날이 **아닌** 이유 — 문서가 이미 적은 사실만 읽어 옮긴다.

    판정을 다시 하지 않는다. ``clean`` 은 :func:`tenant_block` 이 이미 낸 값이고 이
    함수는 그것이 참이 아닌 날에 **보일 말**을 만들 뿐이다. 그래서 판정 조건이 늘어도
    수는 움직이지 않는다 — 여기서 이름 붙이지 못한 사유는
    :data:`CLEAN_REASON_ELSEWHERE` 한 문장으로 떨어진다.
    """
    if day["clean"] is True:
        return None
    if day["boot"] == BOOT_RUNNING:
        return (
            f"진행 중 — {day['boot_reason']}"
            if day["boot_reason"]
            else CLEAN_REASON_RUNNING
        )
    parts: list[str] = []
    if tenant["error"]:
        parts.append(str(tenant["error"]))
    if day["boot"] == BOOT_NOT_RUN:
        parts.append(CLEAN_REASON_NOT_RUN)
    elif day["boot"] == BOOT_REFUSED:
        # 러너·세션이 적은 말 그대로다 — 「부팅 거부」를 앞에 덧대면 세 겹 대시가 된다.
        parts.append(str(day["boot_reason"] or CLEAN_REASON_REFUSED))
    if day["unresolved"]:
        parts.append(f"미해결 주문 {len(day['unresolved'])}건")
    refusals = day["broker_flat_release_refusals"]
    if refusals:
        parts.append(
            f"원장이 거부한 잔고 평탄 해제 {len(refusals)}건"
            f" — {FLAT_RELEASE_REFUSED_NOTE}"
        )
    if day["holding_at_close"]:
        parts.append(f"마감 보유 {day['holding_at_close']}주")
    end_check = day["end_check"]
    if end_check is not None:
        split = _end_check_disagrees(end_check, day["holding_at_close"])
        if split or end_check["outcome"] != END_CHECK_FLAT:
            head = f"{END_CHECK_DISAGREEMENT} — " if split else ""
            parts.append(f"종료 점검 {head}{_end_check_phrase(end_check)}")
    if day["leaf_generation_note"]:
        parts.append(str(day["leaf_generation_note"]))
    strays = [
        entry
        for key in ("unattributed_fills", "unmatched_sell_fills")
        for entry in tenant[key]
        if entry["taints"] and entry["date"] in (None, day["date"])
    ]
    if strays:
        parts.append(f"집계 밖 체결 {len(strays)}건")
    outside = [
        entry
        for entry in tenant["unresolved_outside_days"]
        if entry["taints"] and (entry["date"] is None or entry["date"] <= day["date"])
    ]
    if outside:
        parts.append(f"날짜 행 밖의 미해결 주문 {len(outside)}건")
    return " · ".join(parts) if parts else CLEAN_REASON_ELSEWHERE


def tree_day_verdicts(
    *,
    cfg: status_board.BoardConfig,
    tree: status_board.StreakTree,
    sessions: Mapping[str, status_board.TenantSession],
    days: Sequence[_dt.date],
    today: _dt.date,
    roles_path: Path = TENANTS_FILE,
    execution_config: Path = EXECUTION_CONFIG,
    stop_rules_config: Path = bars_explain.PROBE_CONFIG_PATH,
    leaves: dict[str, status_board.LeafFacts] | None = None,
) -> dict[str, DayVerdict]:
    """누적이 세는 트리의 날마다 일지의 판정 — 상태판이 부르는 **그 한 자리**.

    트리의 tenant 는 누적 설정이 이미 가리키고 있다: 세는 트리의 ``calendar_yaml``
    이 놓인 디렉터리가 그 tenant 트리이고, 그 트리의 이름은 ``RENDER.yaml`` 의
    ``tree_id`` 가 말한다(:func:`export_symbols.discover_tenants` — 이름표를 코드에
    적지 않는다). 세션은 상태판이 그 label 로 **이미 읽은** 것을 그대로 받는다.

    ``bars_dir`` 를 주지 않는다: 내보낸 봉 문서는 규칙 id 와 결정가만 말하고
    ``clean`` 에 들어가지 않는다 — 판 하나에 쓸모없는 파일 읽기를 늘리지 않는다.
    """
    tree_dir = tree.calendar_yaml.parent
    tenants = export_symbols.discover_tenants(
        config_dir=tree_dir.parent, tree_glob=tree_dir.name
    )
    # SAFETY: tenant 를 하나로 고르지 못한 채 넘어가면 그 트리의 깨끗한 날이 조용히 다른 트리의 수가 된다
    if len(tenants) != 1:
        raise ExportRefusal(
            f"{tree_dir}: 이 트리의 tenant 선언이 {len(tenants)}개다 — 하나여야 한다"
        )
    block, _ = tenant_block(
        tenant=tenants[0],
        roles=load_stock_roles(roles_path),
        tree_dir=tree_dir,
        sessions=dict(sessions),
        days=days,
        state_dir=cfg.state_dir,
        scfg=cfg.clean_streak,
        bars_dir=None,
        today=today,
        execution_config=execution_config,
        stop_rules_config=stop_rules_config,
        leaves=leaves,
    )
    return {
        row["date"]: DayVerdict(clean=row["clean"], reason=_verdict_reason(row, block))
        for row in block["days"]
    }


def _sum_cell(tenants: Sequence[dict[str, Any]], key: str) -> int | float | None:
    """묶음 합계 한 칸 — tenant 하나라도 모르면 ``None``(아는 것만 더해 0 으로 메우지 않는다)."""
    values = [tenant["totals"][key] for tenant in tenants]
    if any(value is None for value in values):
        return None
    return _cell(sum((Decimal(str(value)) for value in values), Decimal(0)))


#: 역할을 모르는 주식 tenant 가 있어 전략 합계를 내지 않았다는 말. CLI 의 머리 줄과
#: 전략 합계 자리가 같은 말을 쓴다.
_SUMMARY_UNJUDGEABLE = "판정 불가 — 역할표가 어떤 주식 tenant 의 역할을 말하지 않는다"

#: 묶음의 금액 칸. 출처를 확인할 수 없는 묶음에서는 더하지 않는다.
_AMOUNT_CELLS = ("pnl_krw", "commission_krw", "tax_krw", "pnl_after_costs_krw")

#: 더하지 않은 금액 자리에 수 대신 나는 말(CLI).
_AMOUNTS_NOT_SUMMED = "출처를 확인할 수 없어 더하지 않는다"


def _amounts_not_summed(source: str | None, tenants: int) -> bool:
    """그 묶음의 금액을 더하지 않는가 — 출처가 갈리거나 모르는 tenant 가 둘 이상일 때.

    ``broker_scopes.yaml`` 을 읽지 못해 전송이 ``None`` 인 묶음과, 가린 뒤 이름이
    같아져 실제 전송이 서로 다른 채 한 줄로 묶인 묶음이 모두 여기로 온다
    (:func:`_bucket_source`). 둘 다 그 tenant 들의 실제 전송이 같다고 말할 수 없다.
    """
    # SAFETY: 출처가 서로 다를 수 있는 손익을 수 하나로 내면 운영자가 섞인 수로 운영 구간의 계속/중단을 정한다
    return source is None and tenants > 1


def _bucket_source(bucket: Sequence[dict[str, Any]]) -> str | None:
    """그 묶음이 공개할 출처 — 구성원이 모두 같은 출처를 말할 때만 그 값이다.

    전송 **이름**으로 되묻지 않는다: 가린 이름은 :data:`SOURCE_BY_TRANSPORT` 에
    없으므로, 이름에서 구하면 가려진 구간의 멀쩡한 묶음이 전부 «출처 모름» 이 되고
    tenant 행의 ``source``(가리기 전 이름에서 구한 값)와 갈린다. 읽는 쪽도 같은
    규칙으로 대조한다(``services/dashboard/routes/tos_days.py``).
    """
    sources = {tenant["source"] for tenant in bucket}
    return sources.pop() if len(sources) == 1 else None


def _transport_row(
    name: str | None, bucket: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """한 전송의 전략 합계 줄. 금액을 더하지 않는 묶음은 금액 칸만 ``None`` 이다."""
    source = _bucket_source(bucket)
    unsummed = _amounts_not_summed(source, len(bucket))
    return {
        "transport": name,
        "source": source,
        "tenants": len(bucket),
        "round_trips": sum(t["totals"]["round_trips"] for t in bucket),
        "wins": sum(t["totals"]["wins"] for t in bucket),
        **{
            key: (None if unsummed else _sum_cell(bucket, key)) for key in _AMOUNT_CELLS
        },
        "cost_contracts": [t["cost_contract"] for t in bucket],
        # SAFETY: tenant 의 `days_clean` 을 더하지 않고 그 전송의 tenant 들을 날짜로 다시 센다 — 더하면 전략 tenant 2개 × 5거래일이 «8 / 10» 이 되어 머리 줄·화면의 «3 / 5» 와 갈린다
        "days": count_days(day for t in bucket for day in t["days"]),
    }


SUMMARY_LABELS = ("transport", "source", "cost_contract")


def strategy_summary(tenants: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """전략 tenant 만의 합계 — 카나리아 · 신호만은 빼고, 전송별로 따로 더한다.

    tenant 블록만의 순수 함수다. CLI 텍스트와 화면이 같은 값을 읽도록 문서에 한 번 싣는다.

    :data:`SUMMARY_LABELS` 는 읽는 쪽이 tenant 행과 합계 줄 사이에서 **같은 값인지
    대조하는** 이름표다(``services/dashboard/routes/tos_days.py::_check_transports``).
    합계는 그 셋을 건네받은 블록에서 그대로 베끼고 다시 가리지 않으므로, 호출자가
    **가린 뒤의 값**을 건네야 한다.
    """
    strategy = [tenant for tenant in tenants if tenant["role"] == ROLE_STRATEGY]
    by_transport: dict[str | None, list[dict[str, Any]]] = {}
    for tenant in strategy:
        by_transport.setdefault(tenant["transport"], []).append(tenant)
    order: list[str | None] = [
        *sorted(name for name in by_transport if name is not None)
    ]
    if None in by_transport:
        order.append(None)
    return {
        "days": count_days(day for tenant in strategy for day in tenant["days"]),
        "transports": [_transport_row(name, by_transport[name]) for name in order],
    }


def build_document(
    *,
    cfg: status_board.BoardConfig,
    start: _dt.date,
    end: _dt.date,
    today: _dt.date,
    config_dir: Path,
    bars_dir: Path | None,
    roles_path: Path = TENANTS_FILE,
    env: dict[str, str] | None = None,
    proc_root: Path = Path("/proc"),
    tree_glob: str = export_symbols.TENANT_TREE_GLOB_ALL,
    execution_config: Path = EXECUTION_CONFIG,
    stop_rules_config: Path = bars_explain.PROBE_CONFIG_PATH,
) -> tuple[dict[str, Any], list[Note]]:
    """``tos-days/1`` 문서와, 읽지 못한 잎의 사유들."""
    span = [
        start + _dt.timedelta(days=offset) for offset in range((end - start).days + 1)
    ]
    sessions = _sessions_by_tenant(cfg=cfg, days=span, today=today, proc_root=proc_root)
    roles = load_stock_roles(roles_path)
    pinned_sha, pin_path = pin_revision(env)

    tenants: list[dict[str, Any]] = []
    errors: list[Note] = []
    calendar_notes: list[Note] = []
    revisions: set[str] = set()
    unreadable_sessions = 0
    undeclared_roles = False
    for tenant in export_symbols.discover_tenants(
        config_dir=config_dir, tree_glob=tree_glob
    ):
        tree_dir = config_dir / tenant.tree_id
        days, calendar_error = trading_days(tree_dir, start, end)
        if calendar_error is not None:
            calendar_notes.append(
                Note(
                    f"{tenant.tree_id}: 캘린더를 읽지 못해 구간의 모든 날을 행으로 냈다"
                    f" — {calendar_error}"
                )
            )
        if _role_undeclared(tenant, roles):
            undeclared_roles = True
            errors.append(
                Note(
                    f"{tenant.tree_id}: 역할표({roles_path.name})가 이 주식 tenant 의"
                    " 역할을 말하지 않는다 — 전략 합계를 내지 않는다"
                )
            )
        mine = sessions.get(tenant.tree_id, {})
        for session in mine.values():
            revision = session_revision(session)
            if revision is not None:
                revisions.add(revision)
            elif _booted(session):
                # SAFETY: 리비전을 읽지 못한 세션을 세지 않으면 «고정됨» 이 「전부 그 커밋에서 돌았다」 가 아니라 「읽힌 것 중에는 다른 게 없다」 가 된다
                unreadable_sessions += 1
        block, leaf_errors = tenant_block(
            tenant=tenant,
            roles=roles,
            tree_dir=tree_dir,
            sessions=mine,
            days=days,
            state_dir=cfg.state_dir,
            scfg=cfg.clean_streak,
            bars_dir=bars_dir,
            today=today,
            execution_config=execution_config,
            stop_rules_config=stop_rules_config,
        )
        tenants.append(block)
        errors.extend(leaf_errors)

    sha = pinned_sha
    if sha is None and len(revisions) == 1:
        sha = next(iter(revisions))
    document: dict[str, Any] = {
        "schema": DAYS_SCHEMA,
        "generated_at": _dt.datetime.now(status_board.KST).isoformat(
            timespec="seconds"
        ),
        "window": {"from": start.isoformat(), "to": end.isoformat()},
        "revision": {
            "sha": sha,
            "pinned": (
                pinned_sha is not None
                and unreadable_sessions == 0
                and not (revisions - {pinned_sha})
            ),
            "unreadable_sessions": unreadable_sessions,
        },
        "pnl_basis_note": PNL_BASIS_NOTE,
        # 쓰인 율과 그 설정 경로, 그리고 «미설정» — 비용 후 칸이 null 인 이유가
        # 「계산하지 않았다」가 아니라 「율이 설정에 없다」임을 여기서 읽는다.
        "cost_assumptions": {
            "contracts": [
                _cost_block(contract, load_assumptions(contract, execution_config))
                for contract in sorted(
                    {
                        block["cost_contract"]
                        for block in tenants
                        if block["cost_contract"] is not None
                    }
                )
            ],
            "after_costs_excludes": [SLIPPAGE_NOT_APPLIED],
        },
        "strategy_summary": None,
        "tenants": tenants,
    }
    # 마지막에 문서를 통째로 걸어 경로·계좌를 지운다 — 집계 밖 사유와 부팅 거부 사유는
    # 런타임·러너가 적은 자유 텍스트라 언제든 호스트 경로를 물고 올 수 있고, 이 문서는
    # 대시보드가 그대로 브라우저에 보낸다(``export_symbols`` 의 같은 이유).
    account_values = redact.account_values_from_env()
    extra_paths = [str(cfg.state_dir), str(pin_path)]
    # SAFETY: 이 문서의 이름과 닫힌 어휘는 읽는 쪽이 대조하는 공개 계약이다 — 설정된 계좌 값이 키 이름이나 `schema` · `role` · 날짜와 같아져 그것이 바뀌면 그 구간의 일지가 통째로 «일지 없음» 이 된다
    redacted = redact.redact_mapping(
        document,
        account_values=account_values,
        extra_paths=extra_paths,
        policy=DOCUMENT_POLICY,
    )
    # SAFETY: 묶음의 이름표(전송 · 출처 · 비용 계약)는 tenant 행에 실린 그 값이어야 한다 — 한 번 더 가리면 자리 표시의 낱말이 또 가려져(`<계좌>` → `<<경로>>`) 읽는 쪽의 대조가 어긋나 그 구간의 일지가 통째로 거부되고, 가리기 전에 묶으면 가려진 뒤 같아지는 이름이 한 이름의 두 줄로 남는다
    labelled = [
        {
            **block,
            **{
                key: (
                    None
                    if block[key] is None
                    else redact.redact_text(
                        block[key],
                        account_values=account_values,
                        extra_paths=extra_paths,
                    )
                )
                for key in SUMMARY_LABELS
            },
        }
        for block in tenants
    ]
    # SAFETY: 역할을 모르는 주식 tenant 가 하나라도 있으면 합계를 내지 않는다 — 내면 그 수가 「전략 tenant 의 실적」 이 아니라 「역할을 못 읽은 트리까지 더한 수」 다
    redacted["strategy_summary"] = (
        None if undeclared_roles else strategy_summary(labelled)
    )
    return redacted, errors + calendar_notes


_HEADERS: tuple[tuple[str, int], ...] = (
    ("날짜", 10),
    ("부팅", 8),
    ("진입", 5),
    ("청산", 5),
    ("왕복", 5),
    ("승", 4),
    ("손익", 13),
    ("비용후", 13),
    ("보유", 5),
    ("미해결", 7),
)

#: 거래세가 그 계약에 없을 때의 말 — «미설정» 과 다르다(설정할 값이 없다).
TAX_NOT_APPLICABLE = "해당 없음"

#: 비용 가정 줄의 율 이름 → 표시 이름.
_RATE_LABELS: tuple[tuple[str, str], ...] = (
    ("commission_rate", "수수료(편도)"),
    ("sell_tax_rate", "거래세"),
    ("slippage", "슬리피지"),
)


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _row(cells: Sequence[str]) -> str:
    out = []
    for index, (cell, (_, width)) in enumerate(zip(cells, _HEADERS, strict=True)):
        pad = " " * max(0, width - _width(cell))
        out.append(cell + pad if index < 2 else pad + cell)
    return "  ".join(out)


def _money(value: Any) -> str:
    if value is None:
        return "—"
    return f"{value:,}"


def _count_cell(value: int | None) -> str:
    """건수·수량 한 칸 — ``None`` 은 «모름» 이고 0 이 아니다(``_money`` 와 같은 표시)."""
    return "—" if value is None else str(value)


ROLE_LABELS = {
    ROLE_STRATEGY: "전략",
    ROLE_CANARY: "카나리아",
    ROLE_SIGNAL_ONLY: "신호만",
}

#: 표의 부팅 칸. 계약의 값은 그대로 두고, 아직 끝나지 않은 날만 말로 적는다.
BOOT_LABELS = {BOOT_RUNNING: "진행 중"}


def _cost_assumption_lines(document: dict[str, Any]) -> list[str]:
    """문서 머리의 비용 가정 — 쓰인 율마다 값(없으면 «미설정»)과 그 설정 경로."""
    block = document["cost_assumptions"]
    lines: list[str] = []
    # 계약 규격을 고르지 못한 것은 머리가 아니라 **그 tenant** 줄이 말한다
    # (:data:`COST_CONTRACT_UNRESOLVED`) — 어느 tenant 의 칸이 비었는지가 중요하다.
    for entry in block["contracts"]:
        lines.append(f"비용 가정 {entry['contract']}:")
        for name, label in _RATE_LABELS:
            applicable = name != "sell_tax_rate" or entry["sell_tax_applicable"]
            value = entry[name] or (COST_UNSET if applicable else TAX_NOT_APPLICABLE)
            # 해당 없는 율에는 설정 경로를 붙이지 않는다 — 읽을 자리가 없다.
            where = entry["sources"].get(name) if applicable else None
            lines.append(f"  {label} {value}{f' — {where}' if where else ''}")
    for why in block["after_costs_excludes"]:
        lines.append(f"비용 후 손익이 빼지 않은 것: {why}")
    return lines


def _diff_phrase(label: str, krw: Any, bp: Any) -> str:
    """가격 차이 한 구절 — 불리한 쪽이 양수다. 모르면 «모름» 이다."""
    if krw is None:
        return f"{label} 모름"
    return f"{label} {krw:+,}({'모름' if bp is None else f'{bp:+,.1f}'}bp)"


def _execution_lines(day: dict[str, Any]) -> list[str]:
    """집행에 대해 **수로는 보이지 않는** 것 — 조용한 날에는 한 줄도 나지 않는다."""
    lines: list[str] = []
    for path in day["price_paths"]:
        # 차이가 0 인 전송은 줄을 늘리지 않는다 — 지정가 그대로 체결된 날이다.
        if not any(path[key] for key in ("decision_to_send_krw", "send_to_fill_krw")):
            continue
        lines.append(
            f"가격 차이 {path['side']} ·"
            f" {_diff_phrase('결정→전송', path['decision_to_send_krw'], path['decision_to_send_bp'])}"
            f" · {_diff_phrase('전송→체결', path['send_to_fill_krw'], path['send_to_fill_bp'])}"
        )
    states = day["fill_states"]
    noisy = ("partial", "unfilled", "unknown", "never_sent", "attempts_unreadable")
    retries = states["same_side_retries_estimated"]
    if any(states[key] for key in noisy) or retries:
        body = " · ".join(
            f"{label} {states[key]}"
            for key, label in (
                ("full", "전량"),
                ("partial", "부분"),
                ("unfilled", "미체결"),
                ("unknown", "모름"),
                ("never_sent", "브로커 미접수"),
                ("attempts_unreadable", "읽지 못한 전송"),
            )
            if states[key]
        )
        tail = f" · 같은 방향 재시도(추정) {retries}" if retries else ""
        lines.append(f"체결 상태 {body}{tail}")
    stop = day["stop_execution"]
    for firing in stop["firings"]:
        lines.append(
            f"손절 집행 {firing['verdict'] or '게이트 문서에 없는 경우'}"
            f" — 결정 봉 {firing['decision_bar_id']}(1분)"
            f" · 전송 {firing['send_started_time'] or '모름'}(초)"
            f" · 체결 관측 봉 {firing['fill_observed_bar_id'] or '없음'}(1분)"
            f" · 규칙 {firing['rule_id']} · 세대 {firing['leaf_generation']}"
        )
    # 그 날에만 있는 null 사유 — 트리에 손절 규칙이 없거나 선언이 없는 것은 그
    # tenant 의 성질이므로 tenant 줄이 말한다(:func:`_tenant_warn_lines`).
    if (
        stop["verdict"] is None
        and stop["rule_ids_declared"]
        and stop["stop_rule_in_tree"] is True
        and not stop["decision_bars_covered"]
    ):
        lines.append(
            "손절 집행 모름 — 그 날의 결정 봉을 가릴 수 없다"
            "(봉 문서가 다 담지 않았다 · 그 날의 기록을 읽지 못했다"
            " · 봉이 돌았는데 그 날의 기록이 없다"
            " · 그 날 뒤에 트리의 규칙이 바뀌었다 · 봉인 행을 다 읽지 못했다)"
        )
    return lines


def _gap(value: Any) -> str:
    """잔고 두 읽기의 간격 — 모르는 간격은 0ms 가 아니라 «모름» 이다."""
    return "모름" if value is None else f"{value}ms"


def _day_notes(day: dict[str, Any], *, role: str, transport: str | None) -> list[str]:
    """한 날 아래 펼치는 문장들 — 수로는 보이지 않는 것만."""
    lines: list[str] = []
    date = day["date"]
    if day["boot"] == BOOT_REFUSED:
        lines.append(f"    {date} 부팅 거부 — {day['boot_reason']}")
    elif day["boot"] == BOOT_NOT_RUN:
        lines.append(f"    {date} 세션이 돌지 않았다")
    elif day["boot"] == BOOT_RUNNING:
        why = f" — {day['boot_reason']}" if day["boot_reason"] else ""
        lines.append(f"    {date} 진행 중{why} · 이 날은 판정하지 않는다")
    elif day["boot_reason"]:
        lines.append(f"    {date} {day['boot_reason']}")
    if day["leaf_generation_note"]:
        lines.append(f"    {date} {day['leaf_generation_note']}")
    rules = day["exits_by_rule"]
    if rules:
        counted = sum(rules.values())
        unknown = day["exits"] - counted
        tail = f" · 규칙 미상 {unknown}" if unknown > 0 else ""
        body = " · ".join(f"{rule} {count}" for rule, count in rules.items())
        lines.append(f"    {date} 청산 규칙: {body}{tail}")
    elif day["exits"]:
        lines.append(
            f"    {date} 청산 {day['exits']}건의 규칙 미상 — 내보낸 봉 문서가 없다"
            "(규칙 id 는 증거에 없다)"
        )
    decisions = day["decisions"]
    if decisions["proposals"] and not decisions["sends"]:
        halt = decisions["halt"]
        why = "" if halt is None else f" — {halt['reason']} ({halt['step']})"
        lines.append(
            f"    {date} 결정(제안) {decisions['proposals']} · 전송 0{why}"
            f" · 전송 {transport or '모름'} · 역할 {ROLE_LABELS.get(role, role)}"
        )
    # 왕복이 있었던 날만 — 거래가 없는 날의 «수수료 0» 은 줄만 늘린다. 율이
    # 미설정이면 세 칸이 «—» 로 나고, 그 이유는 머리의 비용 가정 블록에 있다.
    if day["round_trips"]:
        lines.append(
            f"    {date} 수수료 {_money(day['commission_krw'])}"
            f" · 거래세 {_money(day['tax_krw'])}"
            f" · 비용 후 {_money(day['pnl_after_costs_krw'])}"
        )
    for item in day["unresolved"]:
        lines.append(
            f"    {date} 미해결 {item['side']} {item['qty']}주 "
            f"@지정가 {_money(item['limit_price'])} — {item['reason']}"
        )
    releases = day["broker_flat_releases"]
    if releases:
        lines.append(
            f"    {date} 잔고 평탄으로 예약 해제 {len(releases)}건"
            f" — {FLAT_RELEASE_NOTE}"
        )
        lines.extend(
            f"    {date}   예약 {item['reservation_id']}"
            f" · 명령 {item['command_id']}"
            f" · 원장 epoch {item['rcl_writer_epoch']} seq {item['rcl_last_seq']}"
            f" · 잔고 두 읽기 간격 {_gap(item['balance_reads_gap_ms'])}"
            for item in releases
        )
    refusals = day["broker_flat_release_refusals"]
    if refusals:
        lines.append(
            f"    {date} 잔고 평탄 해제를 시도했으나 원장이 거부"
            f" {len(refusals)}건 — {FLAT_RELEASE_REFUSED_NOTE}"
        )
        lines.extend(
            f"    {date}   예약 {item['reservation_id']}"
            f" · 명령 {item['command_id']}"
            f" · 사유 {item['detail'] or '모름'}"
            for item in refusals
        )
    waited = day["unresolved_waited_ms_max_lower_bound"]
    if waited is not None:
        lines.append(f"    {date} 미해결 최대 대기 {waited}ms 이상(하한)")
    # 포지션 값이 없는 봉은 손절·목표가 전부 거짓이 된다 — M5 의 상태판과 **같은**
    # 문장으로 적는다(문구가 둘이면 두 화면이 서로 다른 말을 한다).
    if day["exit_evaluability"]:
        body = status_board._fmt_exit_eval(day["exit_evaluability"])
        lines.append(f"    {date} {body}")
    if day["risk_stage_proof"]:
        body = status_board._fmt_risk_proof(day["risk_stage_proof"])
        lines.append(f"    {date} {body}")
    lines.extend(f"    {date} {body}" for body in _execution_lines(day))
    # 종료 점검은 **평탄하지 않거나 모름이거나 증거와 갈린** 날만 한 줄 난다. 평탄한
    # 저녁은 래퍼도 조용하다(알림 없음) — 여기서도 줄을 늘리지 않는다.
    end_check = day["end_check"]
    if end_check is not None:
        split = _end_check_disagrees(end_check, day["holding_at_close"])
        if split or end_check["outcome"] != END_CHECK_FLAT:
            head = f"{END_CHECK_DISAGREEMENT} — " if split else ""
            lines.append(
                f"    {date} 종료 점검 — {head}{_end_check_phrase(end_check)}"
                f" · 증거의 마감 보유 {day['holding_at_close']}주"
            )
    return lines


def _pending_tail(pending: int) -> str:
    return f" (진행 중 {pending}일 제외)" if pending else ""


def _clean_days_label(counts: Mapping[str, int]) -> str:
    """«깨끗한 날 3 / 4 (진행 중 1일 제외)» — 머리 줄과 전송 합계가 같은 말을 쓴다."""
    return (
        f"깨끗한 날 {counts['clean']} / {counts['total']}"
        f"{_pending_tail(counts['pending'])}"
    )


#: 판정을 바꾸지 않는 집계 밖 항목에 붙는 말. 목록에 **있다**는 것과 날을 뺀다는 것은
#: 다르다 — 보관된 세대의 미해결은 그 세대가 산 날까지만 더럽히고, 구간 뒤의 날에 열린
#: 주문은 그 전 날을 더럽히지 않는다.
HISTORY_NOTE = "이력 · 이 구간의 «깨끗한 날» 수에 영향이 없다"


def _mark(entry: dict[str, Any]) -> str:
    return "⚠ " if entry["taints"] else ""


def _history_tail(entry: dict[str, Any]) -> str:
    return "" if entry["taints"] else f" · {HISTORY_NOTE}"


def _outside_line(entry: dict[str, Any]) -> str:
    """구간 밖 미해결 한 줄 — 어느 세대의 것인지(이력인지)까지 적는다."""
    tail = " · 이력" if entry["generation_state"] == GENERATION_ARCHIVED else ""
    return (
        f"    {entry['date'] or '날짜 모름'} {entry['side']} {entry['qty']}주"
        f" @지정가 {_money(entry['limit_price'])} — {entry['why']}"
        f" · 세대 {entry['leaf_generation']}{tail} · {entry['reason']}"
    )


#: 그 트리에 손절 규칙이 없을 때·트리의 규칙을 읽지 못했을 때의 말. 둘 다 그 날이
#: «발화 없음»(UNOBSERVED)이 **아니라는** 뜻이다 — 발화할 규칙 자체가 없거나 모른다.
STOP_RULE_ABSENT = (
    "손절 규칙 없음 — 이 트리의 전략에 손절 규칙이 없다(그 날의 손절 집행 판정은 null)"
)
STOP_RULE_UNKNOWN = (
    "손절 규칙 모름 — 이 트리의 전략 규칙이나 손절 id 선언을 읽지 못했다"
)


def _stop_rule_lines(tenant: dict[str, Any]) -> list[str]:
    """그 tenant 의 손절 규칙에 대해 날짜 행 밖에서 한 번만 적을 것."""
    states = {day["stop_execution"]["stop_rule_in_tree"] for day in tenant["days"]}
    if False in states:
        return [STOP_RULE_ABSENT]
    if None in states:
        return [STOP_RULE_UNKNOWN]
    return []


def _tenant_warn_lines(tenant: dict[str, Any]) -> list[str]:
    """그 tenant 의 날짜 행 **밖**에 있는 것 — 세대, 구간 밖 미해결, 집계 밖 체결."""
    lines: list[str] = []
    if tenant["cost_contract"] is None:
        # 다른 tenant 는 율을 읽었는데 이 tenant 만 읽지 못한 날이 있다 — 그 비용
        # 칸이 왜 비었는지 tenant 줄에서 읽히게 한다(JSON 은 `cost_contract: null`).
        lines.append(f"  {COST_CONTRACT_UNRESOLVED}")
    lines.extend(f"  {line}" for line in _stop_rule_lines(tenant))
    generations = tenant["generations"]
    if len(generations) > 1:
        body = " · ".join(
            f"{gen['tag']}({gen['from'] or '날 모름'}~{gen['to'] or '날 모름'}"
            f", 구간 내 {gen['days_in_window']}일)"
            for gen in generations
        )
        lines.append(f"  잎 세대 {len(generations)}개: {body}")
    tainting = [e for e in tenant["unresolved_outside_days"] if e["taints"]]
    history = [e for e in tenant["unresolved_outside_days"] if not e["taints"]]
    if tainting:
        lines.append("  ⚠ 날짜를 정할 수 없는 / 구간 이전부터 열린 미해결:")
        lines.extend(_outside_line(entry) for entry in tainting)
        lines.append(
            "    이 미해결이 열린 날과 그 뒤의 날은 «깨끗한 날» 에 넣지 않는다"
        )
    if history:
        lines.append(f"  구간 밖 미해결 {len(history)}건 — {HISTORY_NOTE}:")
        lines.extend(_outside_line(entry) for entry in history)
    for entry in tenant["unattributed_fills"]:
        lines.append(
            f"  {_mark(entry)}집계 못 한 체결 {entry['qty']}주 —"
            f" {entry['date'] or '날짜 모름'} · 세대 {entry['leaf_generation']}"
            f"{_history_tail(entry)} · {entry['reason']}"
        )
    for entry in tenant["unmatched_sell_fills"]:
        lines.append(
            f"  {_mark(entry)}짝 없는 매도 {entry['qty']}주 —"
            f" {entry['date'] or '날짜 모름'} · 세대 {entry['leaf_generation']}"
            f"{_history_tail(entry)} · {entry['reason']}"
        )
    pending = [day for day in tenant["days"] if day["clean"] is None]
    if pending:
        lines.append(f"  진행 중 {len(pending)}일 — 아직 판정하지 않는다")
    return lines


def _tenant_warned(tenant: dict[str, Any]) -> bool:
    """그 tenant 의 «깨끗한 날» 수 옆에 경고를 붙이나 — 판정을 **바꾸는** 것이 있을 때만.

    목록에 있다는 것만으로는 붙이지 않는다(이력이 영원히 경고로 남는다).
    """
    return bool(tenant["error"]) or any(
        entry["taints"]
        for key in (
            "unresolved_outside_days",
            "unattributed_fills",
            "unmatched_sell_fills",
        )
        for entry in tenant[key]
    )


def render_text(document: dict[str, Any], *, notes: Sequence[Note] = ()) -> str:
    """사람이 읽는 표 — 맨 위에 리비전 · 구간 · 깨끗한 날."""
    window = document["window"]
    revision = document["revision"]
    unreadable = revision.get("unreadable_sessions") or 0
    summary = document["strategy_summary"]
    days_label = (
        _SUMMARY_UNJUDGEABLE
        if summary is None
        else f"{_clean_days_label(summary['days'])} (전략 tenant 의 날)"
    )
    lines = [
        "sts tos day — tenant·날짜별 진입·청산·손익 (읽기 전용)",
        "",
        f"리비전: {revision['sha'] or '모름'}"
        f" ({'고정됨' if revision['pinned'] else '고정 안 됨'})"
        + (f" · 리비전을 읽지 못한 세션 {unreadable}" if unreadable else ""),
        f"구간: {window['from']} ~ {window['to']} · {days_label}",
        f"손익: {document['pnl_basis_note']} · 서로 다른 출처의 손익은 더하지 않는다",
        *_cost_assumption_lines(document),
        "",
    ]
    for tenant in document["tenants"]:
        role = tenant["role"]
        lines.append(
            f"[{ROLE_LABELS.get(role, role)}] {tenant['tenant']}"
            f" · {tenant['symbol'] or '종목 모름'}"
            f"{' ' + tenant['label'] if tenant['label'] else ''}"
            f" · {tenant['transport'] or '전송 모름'}"
            f"({tenant['source'] or '출처 모름'})"
        )
        if tenant["error"]:
            lines.append(f"  ⚠ {tenant['error']}")
        lines.extend(_tenant_warn_lines(tenant))
        lines.append(_row([name for name, _ in _HEADERS]))
        notes_lines: list[str] = []
        for day in tenant["days"]:
            lines.append(
                _row(
                    [
                        day["date"],
                        BOOT_LABELS.get(day["boot"], day["boot"]),
                        str(day["entries"]),
                        str(day["exits"]),
                        str(day["round_trips"]),
                        str(day["wins"]),
                        _money(day["pnl_krw"])
                        + ("*" if day["pnl_has_limit_price_fallback"] else ""),
                        _money(day["pnl_after_costs_krw"]),
                        str(day["holding_at_close"]),
                        str(len(day["unresolved"])),
                    ]
                )
            )
            notes_lines.extend(
                _day_notes(day, role=role, transport=tenant["transport"])
            )
        totals = tenant["totals"]
        lines.append(
            _row(
                [
                    "합계",
                    ("⚠ " if _tenant_warned(tenant) else "")
                    + f"깨끗 {totals['days']['clean']}/{totals['days']['total']}"
                    + _pending_tail(totals["days"]["pending"]),
                    _count_cell(totals["entries"]),
                    _count_cell(totals["exits"]),
                    str(totals["round_trips"]),
                    str(totals["wins"]),
                    _money(totals["pnl_krw"]),
                    _money(totals["pnl_after_costs_krw"]),
                    _count_cell(totals["holding_at_close"]),
                    _count_cell(totals["unresolved_count"]),
                ]
            )
        )
        lines.extend(notes_lines)
        lines.append("")
    lines.extend(_strategy_total_lines(document))
    if notes:
        lines.append("")
        lines.append("읽지 못한 것:")
        lines.extend(f"  {'✗' if note.blocking else '·'} {note.text}" for note in notes)
    return "\n".join(lines) + "\n"


def _strategy_total_lines(document: dict[str, Any]) -> list[str]:
    summary = document["strategy_summary"]
    if summary is None:
        return [f"전략 tenant 합계: {_SUMMARY_UNJUDGEABLE}"]
    transports = summary["transports"]
    if not transports:
        return ["전략 tenant 합계: (없음)"]
    lines = []
    for entry in transports:
        if _amounts_not_summed(entry["source"], entry["tenants"]):
            pnl = f"{_money(None)} ({_AMOUNTS_NOT_SUMMED})"
        elif entry["pnl_krw"] is None:
            pnl = "모름"
        else:
            pnl = _money(entry["pnl_krw"])
        lines.append(
            f"전략 합계 ({entry['transport'] or '전송 모름'}"
            f" · {entry['source'] or '출처 모름'}):"
            f" 왕복 {entry['round_trips']} · 승 "
            f"{entry['wins']} · 손익 {pnl} · {_clean_days_label(entry['days'])}"
        )
    lines.append("  (카나리아 · 신호만 tenant 는 이 합계에서 뺀다)")
    return lines


def _window(
    date_from: str | None, date_to: str | None, today: _dt.date
) -> tuple[_dt.date, _dt.date]:
    end = _dt.date.fromisoformat(date_to) if date_to else today
    start = (
        _dt.date.fromisoformat(date_from)
        if date_from
        else end - _dt.timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    )
    if start > end:
        raise ValueError(f"--from {start} 가 --to {end} 보다 늦다")
    return start, end


def day_report(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    state_dir: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    config_dir: Path | None = None,
    bars_dir: Path | None = None,
    roles_path: Path = TENANTS_FILE,
    proc_root: Path = Path("/proc"),
    tree_glob: str = export_symbols.TENANT_TREE_GLOB_ALL,
    execution_config: Path = EXECUTION_CONFIG,
    stop_rules_config: Path = bars_explain.PROBE_CONFIG_PATH,
) -> tuple[dict[str, Any], list[Note]]:
    """설정을 읽어 문서를 만든다 — ``run`` 과 ``export_days`` 가 같은 길을 쓴다."""
    cfg = status_board.load_config(config_path)
    if state_dir is not None:
        cfg = status_board.BoardConfig(
            **{**cfg.__dict__, "state_dir": status_board.expand_path(state_dir)}
        )
    today = status_board.today_kst()
    start, end = _window(date_from, date_to, today)
    resolved_bars = bars_dir
    if resolved_bars is None:
        try:
            resolved_bars = export_bars.default_out_dir()
        except ExportRefusal:
            resolved_bars = None
    return build_document(
        cfg=cfg,
        start=start,
        end=end,
        today=today,
        config_dir=config_dir or (REPO_ROOT / "config" / "tos_runtime"),
        bars_dir=resolved_bars,
        roles_path=roles_path,
        proc_root=proc_root,
        tree_glob=tree_glob,
        execution_config=execution_config,
        stop_rules_config=stop_rules_config,
    )


def run(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    state_dir: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    config_dir: Path | None = None,
    bars_dir: Path | None = None,
    as_json: bool = False,
) -> tuple[str, int]:
    """(출력, 종료코드). 수를 **셀 수 없는** 것이 있으면 1 — 판정이 아니라 읽기 결과다.

    셋뿐이다: 어떤 세대의 체결을 읽지 못했거나, 부팅한 날의 기록이 어느 세대에도
    없거나, 그 날의 마감 보유가 증거와 브로커의 종료 점검에서 갈렸다.
    """
    document, notes = day_report(
        config_path=config_path,
        state_dir=state_dir,
        date_from=date_from,
        date_to=date_to,
        config_dir=config_dir,
        bars_dir=bars_dir,
    )
    text = (
        json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        if as_json
        else render_text(document, notes=notes)
    )
    return text, (1 if any(note.blocking for note in notes) else 0)


def document_path(out_dir: Path) -> Path:
    """문서가 놓일 자리."""
    return out_dir / DAYS_SUBDIR / DOCUMENT_NAME


def export_days(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    out_dir: Path | None = None,
    state_dir: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    config_dir: Path | None = None,
    bars_dir: Path | None = None,
) -> Path:
    """문서를 만들어 ``export-symbols`` 와 같은 디렉터리에 쓰고, 그 자리를 돌려준다."""
    destination = export_bars.default_out_dir() if out_dir is None else out_dir
    document, _ = day_report(
        config_path=config_path,
        state_dir=state_dir,
        date_from=date_from,
        date_to=date_to,
        config_dir=config_dir,
        bars_dir=bars_dir,
    )
    path = document_path(destination)
    try:
        export_bars._write_atomically(
            path, json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n"
        )
    except OSError as exc:
        raise ExportRefusal(f"{path}: 거래 일지 문서를 쓰지 못했다: {exc}") from exc
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools.tos_cp3.day_report",
        description="tenant·날짜별 진입·청산·손익·보유·미해결을 한 표로(읽기 전용).",
    )
    parser.add_argument("--config", type=Path, default=status_board.DEFAULT_CONFIG_PATH)
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--from", dest="date_from", default=None, help="YYYY-MM-DD")
    parser.add_argument("--to", dest="date_to", default=None, help="YYYY-MM-DD")
    parser.add_argument(
        "--bars-dir",
        default=None,
        help=f"내보낸 봉 문서 루트 (기본: ${export_bars.PROJECTION_DIR_ENV})",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--export",
        action="store_true",
        help="표 대신 문서를 내보내기 디렉터리에 쓴다(sts tos export-days)",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help=f"--export 의 대상 루트 (기본: ${export_bars.PROJECTION_DIR_ENV})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    bars_dir = None if args.bars_dir is None else Path(args.bars_dir)
    try:
        if args.export:
            path = export_days(
                config_path=args.config,
                out_dir=None if args.out_dir is None else Path(args.out_dir),
                state_dir=args.state_dir,
                date_from=args.date_from,
                date_to=args.date_to,
                bars_dir=bars_dir,
            )
            print(f"wrote {path}")
            return 0
        text, code = run(
            config_path=args.config,
            state_dir=args.state_dir,
            date_from=args.date_from,
            date_to=args.date_to,
            bars_dir=bars_dir,
            as_json=args.json,
        )
    except (ExportRefusal, ValueError, OSError) as exc:
        print(f"day refused: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
