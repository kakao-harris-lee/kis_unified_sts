#!/usr/bin/env python3
"""TOS 한 장 상태판 — «오늘 무엇이 돌았고 무엇이 막혔나» (읽기 전용).

계획 ``docs/plans/2026-10-22-tos-rescope-plan.md`` §2 문장 5 · §3 M4. 운영자가 한 명령
(``sts tos status``)으로 하루를 본다. 보여 주는 것:

* CP-3 tenant 세션(``cp3-sessions/<label>-YYYYMMDD``) 마다 부팅·종료·rc·ABORT 줄, 렌더
  digest(source_revision · activation) 와 런타임 ``code_digest`` 대 ``release.yaml``
  ``expected_code_digest``.
* 그 세션 날짜로 한정한 틱 수, 결정 종류, 보류(DECISION_WITHHELD 등) 사유와 흐름 정지 사유
  분포(4단계 UNKNOWN 은 따로 떼어 이름을 붙인다 — 선물 트리는 결정 전용, 그 밖의 트리는
  standing 거절 사유별로. :func:`_fmt_flow_halts`),
  M5 첫 수(값을 쥐고도 UNKNOWN 으로 거절된 post-boot 봉), ``MARKETFEED_FIELD_REFUSED``
  행, ``VENUE_BAND_OBSERVED`` 행, ``MARKETFEED_PASS_OVERRUN`` 행 수와 가장 긴 pass(#949).
* 그 세션 날짜의 잔고 평탄 예약 해제 — 풀린 예약 수와, 원장이 거부해 **아직** 풀리지
  않은 시도의 수·사유(:func:`_flat_release_day`). 돌고 있는 날이면 뒤 폴이 다시 시도할 수
  있으므로 «지금까지» 의 수다. 해제는 체결 증명이 아니다(결정 기록 DR-0006).
  거부로 끝난 시도는 «확인» 한 줄이 된다(:func:`_flat_release_issues`) — 막힘이 아니다.
* **계좌마다의 계좌 위험 판정** — 판의 맨 위 블록(설계
  ``docs/plans/2026-12-05-tos-account-risk-design.md`` §4.6-2). 판정 · 기준 · 사유 ·
  수치는 ``sts tos account-risk verdict`` 와 **같은 문서**에서 고르고
  (:func:`account_risk_block`), 1단계는 표시 전용이라 세션에 적용되지 않고 이 판의
  종료 코드도 움직이지 않는다(:func:`run`).
* 생산자 지연(journal ``as_of_ms`` − 분 마감) p50/p90 과 생산자 카운터. 지연 p50 이
  설정 한도를 넘거나 버린 봉(``late_completed``)이 설정 수에 닿으면 «확인» 한 줄이 된다
  (:func:`_producer_issues` — ``config/tos_status_board.yaml::producer`` · #1341).
  세션 디렉터리에 ``clock_check.json`` 이 있으면 부팅 전 시계 점검도 같은 자리에서 —
  ``skewed`` 는 «확인», ``ok``/``unmeasured`` 는 tenant 줄 한 줄뿐이고, 파일이 없는
  세션은 아무것도 보이지 않는다(:func:`clock_check`). 셋 다 막힘이 아니다.
* 상주 paper 세션(``paper-sessions`` · ``paper-ops`` pid) 상태와 그 세션의
  ``MARKETFEED_PASS_OVERRUN`` · 권한 행.
* 세션마다 **신규 위험 정지 래치** — 그 부팅 구간에서 래치에 거부된 결정 틱 수와 래치를
  건 증거 행(:func:`new_risk_halt` · #1412). 래치는 재부팅을 넘어 살아남으므로 그 행은
  앞날의 것일 수 있다. 거부된 틱은 결정 행을 남기지 않아, 세지 않으면 「틱이 적다」로만
  보인다.
* 세션마다 권한 행 — ``AUTHORITY_WITNESS_LOST``(#957) 수와 standing 세션 승인
  ``APPROVAL_STANDING_BOUND/CONSUMED/REFUSED/NOT_COVERED``(#955) 수·사유.
* 세는 트리(지금은 LONG)마다 **깨끗한 거래일 누적** 과 목표 — 창의 시작, 가장 오래된
  깨끗한 날, 마지막으로 깨진 날과 그 사유. 거래일은 그 트리의 tenant 캘린더에서
  읽으므로 주말·휴장(12-25 · 12-31)은 세지도 깨지도 않고, **깨진 거래일은 그날만 세지
  않는다** — 앞의 기록을 지우지 않는다(2026-11-11 완화,
  ``docs/plans/2026-11-11-tos-paper-ready-relaxation.md`` §2 문장 1 «연속은 요구하지
  않는다»). 세는 트리와 창·목표는 ``config/tos_status_board.yaml::clean_streak`` 에
  있고, **깨끗한 하루인가는 일지(**``sts tos day``**)의 날짜 행이 정한다** — 판은 그
  판정을 세기만 한다(:func:`tree_streak` · 2026-12-06 운영자 결정 D1).

**읽기 전용.** sqlite 는 :func:`tools.tos_cp3.session_inputs._connect_ro`
(``file:…?mode=ro`` + ``PRAGMA user_version`` 핀)로만 연다. 파일은 읽기만 하고, 프로세스
생존은 ``/proc/<pid>/cmdline`` 을 읽어 판단한다(신호를 보내지 않는다).

**tos import 없음.** 방화벽(TOS-FW-R)상 ``tools/`` 는 ``tos``/``tos_runtime`` 를 import
할 수 없다. 저장소 모양은 ``session_inputs`` 가 이미 미러링해 둔 상수·리더를 그대로 쓴다 —
틱↔봉 결합(capsule_id · evidence seq 괄호)과 M5 계수를 두 번 구현하지 않기 위해서다.

Usage::

    sts tos status                       # 오늘(KST)
    sts tos status --date 2026-10-22     # 특정 날짜
    sts tos status --json                # 기계용
    .venv/bin/python tools/tos_cp3/status_board.py --date 2026-10-22
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import os
import re
import sys
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import flat_release  # noqa: E402
from tools.tos_cp3 import session_day as sd  # noqa: E402
from tools.tos_cp3 import session_inputs as si  # noqa: E402

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tools.tos_cp3 import account_risk_config
    from tools.tos_cp3.day_report import DayVerdict

DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "tos_status_board.yaml"
KST = ZoneInfo("Asia/Seoul")

BLOCK = "막힘"
WARN = "확인"

NORMAL_END_RCS = frozenset({0, 143})

STALE_HALT_REASON = "TIME_NOT_ADMITTED"

STAGE_UNKNOWN_HALT_REASON = "STAGE_UNKNOWN"
INDEPENDENT_APPROVAL_STEP = "INDEPENDENT_APPROVAL"
DECISION_ONLY_MARKET = "futures"
STEP4_UNKNOWN_EXPECTED_LABEL = "4단계 승인 없음(선물 결정 전용 — 예상)"
STANDING_DETAIL_MARKER = "standing: "
STEP4_UNKNOWN_STANDING_LABEL = "4단계 승인 없음(standing: {reason})"

FIELD_REFUSED_KIND = "MARKETFEED_FIELD_REFUSED"
STALE_FIELD_REASON = "stale"
BAND_OBSERVED_KIND = "VENUE_BAND_OBSERVED"
PASS_OVERRUN_KIND = "MARKETFEED_PASS_OVERRUN"
AUTHORITY_WITNESS_LOST_KIND = "AUTHORITY_WITNESS_LOST"
STANDING_APPROVAL_KINDS: Mapping[str, str] = {
    "bound": "APPROVAL_STANDING_BOUND",
    "consumed": "APPROVAL_STANDING_CONSUMED",
    "refused": "APPROVAL_STANDING_REFUSED",
    "not_covered": "APPROVAL_STANDING_NOT_COVERED",
}
SEND_SEALED_KIND = "SEND_SEALED"
HANDLING_STARTED_KIND = "EVENT_HANDLING_STARTED"
#: 드라이버가 처리한 사건마다 남기는 영수증과, 그 영수증이 「신규 위험 정지 래치에 걸려
#: 거부됐다」고 적는 ``halt_reason``
#: (``tos_runtime/engine/driver.py`` · ``engine/orthostate_projection.py`` — 방화벽상 그
#: 모듈을 import 할 수 없어 여기 다시 적는다). 그 영수증의 결정 틱은 결정 행을 아예
#: 남기지 않으므로, 세지 않으면 판에는 「틱이 적다」로만 보인다(#1412).
EVENT_CONSUMED_KIND = "EVENT_CONSUMED"
NEW_RISK_HALT_REASON = "NEW_RISK_HALTED_BY_COUPLING_VIOLATION"
#: 래치를 건 증거 행 — 둘 중 하나가 ``inbox.record_new_risk_halt`` 를 부른다.
NEW_RISK_LATCH_KINDS: tuple[str, ...] = (
    "COUPLING_VIOLATION",
    "ORTHOSTATE_OWNERSHIP_VIOLATION",
)
NEW_RISK_HALT_ISSUE = "신규 위험 정지 래치가 결정 틱을 거부"
#: 래치를 건 행을 날짜로 자르지 않고 찾았는데도 못 찾았을 때. 래치는 재부팅을 넘어
#: 살아남으므로 「없었다」가 아니라 「이 잎에 그 행이 없다」다.
NEW_RISK_LATCH_NOT_IN_LEAF = "래치를 건 행이 이 잎에 없다"
#: 포지션 이름공간을 켠 tenant 가 포지션을 싣지 못한 **사유 변화**마다 남기는 행
#: (``tos_runtime/marketfeed/scheduler.py::POSITION_CONTEXT_ABSENT_KIND`` — 방화벽상 그
#: 모듈을 import 할 수 없어 여기 다시 적는다). 켜지 않은 트리에는 이 행이 아예 없다.
POSITION_CONTEXT_ABSENT_KIND = "POSITION_CONTEXT_ABSENT"
POSITION_PRESENT_REASON = "PRESENT"
QUEUED_UNTIL_RECOVERY_KIND = "MARKETFEED_QUEUED_UNTIL_RECOVERY"
#: 청산이 보유 증명 없이 멎는 단계 (``tos/src/tos/engine/vocabulary.py`` 의 단계 이름).
#: 그 봉은 ``STAGE_UNKNOWN`` 만 보이고 **왜** 는 아래 행에 따로 있다.
AGGREGATE_RISK_STEP = "AGGREGATE_RISK_DECISION"
#: 보유 증명 상태를 적는 행과 그 키 — ``tos_runtime/riskstate/service.py::_OBSERVED_KIND``
#: 와 ``riskstate/close_effect.py::close_effect_audit`` 의 ``proof_status``. 방화벽상 그
#: 모듈을 import 할 수 없어 여기 다시 적는다. CLOSE 가 아닌 봉의 행에는 이 블록이 없다.
RISK_STATE_OBSERVED_KIND = "RISK_STATE_OBSERVED"
CLOSE_EFFECT_KEY = "close_effect"
PROOF_STATUS_KEY = "proof_status"
#: 찾을 자리를 찾아봤는데 값이 없을 때 쓰는 칸. 「증명이 없었다」와 「증거가 그 봉을
#: 적지 않았다」를 한 칸으로 그리면 둘 다 거짓이 된다.
NOT_IN_EVIDENCE = "증거에 없음"
EXIT_EVAL_LABEL = "청산 평가"
#: 잔고 평탄 해제 줄의 이름표. 수는 **그 세션 날짜**의 것이고, 세션이 아직 돌고 있으면
#: 뒤 폴이 다시 시도해 같은 날에 풀 수 있으므로 «지금까지» 다(결정 기록 DR-0006).
FLAT_RELEASE_LABEL = "잔고 평탄 예약 해제(이 세션 날짜 · 지금까지)"
#: 거부 행에 ``detail`` 이 없을 때 세는 자리 — 「사유가 없었다」가 아니라 「그 행이 적지
#: 않았다」다. 일지의 같은 자리와 같은 낱말을 쓴다.
FLAT_RELEASE_NO_DETAIL = "사유 모름"
#: 생산자 요약의 두 수 — 발행한 봉과, 기다림 한도를 넘겨 **발행되지 않은** 봉
#: (프레임에는 들어간다). 버려진 분에는 tenant 가 틱을 아예 받지 못한다(#1341).
PUBLISHED_COUNTER = "published"
LATE_COMPLETED_COUNTER = "late_completed"
PRODUCER_DELAY_ISSUE = "생산자 봉 도착 지연 p50"
PRODUCER_LATE_ISSUE = "발행되지 않은 늦게 완료된 봉(late_completed)"
#: 세션 래퍼가 부팅 전에 세션 디렉터리에 적는 시계 점검. ``offset_ms`` 는 로컬 − 서버라
#: **양수면 호스트 시계가 앞선다**. 스키마를 모르거나 파일이 없으면 판은 아무것도 보이지
#: 않는다 — 래퍼가 이 파일을 쓰기 전의 날(과 상주 paper 세션)에 없던 사실을 만들지 않기
#: 위해서다.
CLOCK_CHECK_FILE = "clock_check.json"
CLOCK_CHECK_SCHEMA = "tos-cp3-clock-check/1"
CLOCK_OK = "ok"
CLOCK_SKEWED = "skewed"
CLOCK_UNMEASURED = "unmeasured"
CLOCK_OUTCOMES: tuple[str, ...] = (CLOCK_OK, CLOCK_SKEWED, CLOCK_UNMEASURED)
CLOCK_LABEL = "부팅 전 시계 점검"
CLOCK_SKEWED_ISSUE = "부팅 전 시계가 어긋난 채 세션이 떴다"
#: 점검을 돌렸는데 오프셋 칸이 비었다 — 「0 이었다」가 아니라 「그 파일이 적지 않았다」다.
CLOCK_OFFSET_NOT_MEASURED = "오프셋 모름"

#: 거부로 끝난 해제 시도의 확인 줄 머리. 일지는 이미 그 날을 깨끗한 날에서 빼는데
#: (2026-12-06 운영자 결정 D2), 판에 줄이 없으면 운영자가 그 예약을 찾아 읽을 이유가
#: 생기지 않는다. **확인이지 막힘이 아니다** — 그 세션의 실행은 믿을 수 있다.
FLAT_RELEASE_REFUSED_ISSUE = "잔고 평탄 해제를 시도했으나 원장이 거부"

#: 걸어간 거래일에 일지의 행이 없다. 있을 수 없는 자리지만, 없을 때 **세지는 않는다**
#: — 행이 없는 날을 깨끗한 날로 넘기면 판이 일지보다 큰 수를 말한다.
STREAK_ROW_MISSING = "일지에 그 날의 행이 없다"
#: 일지가 깨끗한 날이 아니라고 했는데 사유 한 줄이 비었을 때. 수는 일지의 것이다.
STREAK_NOT_CLEAN = "일지가 깨끗한 날로 세지 않았다"

#: 계좌 위험 블록의 이름표와 그 아래 한 줄(설계 §4.6-2 — 「상태판 맨 위에 사유와
#: 수치를 보인다」). 1단계는 **표시 전용**이다: 이 판정은 세션에 아무것도 적용하지
#: 않고(2단계가 별도 승인을 받는다), 어느 상태에서도 청산을 막지 않는다(설계 §4.1).
ACCOUNT_RISK_LABEL = "계좌 위험"
ACCOUNT_RISK_STAGE_NOTE = (
    "1단계 · 표시 전용 — 세션에 적용하지 않는다 · 청산은 어느 상태에서도 막지 않는다"
)
#: 설정에 그 tenant 의 계좌 항목이 없다 — 설계 §4.1 의 ``NOT_CONFIGURED`` 이고
#: 「숨은 우회가 아니라 보이는 스위치」 다. 화면도 같은 낱말을 쓴다.
ACCOUNT_RISK_NOT_CONFIGURED = "계좌 위험 미설정"
#: 한 줄에 적는 불완전 사유의 수. 나머지는 수로만 센다 — 사유마다 자유 텍스트
#: ``detail`` 이 붙어 전부 적으면 한 줄이 화면을 덮는다. 전문은 ``verdict`` 명령과
#: ``/tos`` 의 패널이 그대로 보인다.
ACCOUNT_RISK_REASON_HEAD = 2
#: 아무 것도 재지 못한 줄의 수치 칸. «없음»(재서 없다) · 0(재 보니 그만큼이다)과
#: 셋 다 다른 사실이고, 화면도 같은 낱말을 쓴다.
ACCOUNT_RISK_NOT_MEASURED = "알 수 없음"
AUTHORITY_KINDS: tuple[str, ...] = (
    AUTHORITY_WITNESS_LOST_KIND,
    *STANDING_APPROVAL_KINDS.values(),
)
BOOT_KIND = "TIME_SERVICE_STARTUP"
_SESSION_DIR_RE = re.compile(r"^(?P<label>[a-z0-9][a-z0-9-]*?)-(?P<day>\d{8})$")
_PAPER_DIR_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})-(?P<hms>\d{6})-(?P<direction>[A-Z]+)$"
)
BOOTPROOF_OK = "boot proof: OK"
_BOOTPROOF_INSTRUMENT_RE = re.compile(r"· (?P<instrument>[A-Z0-9]+)$")
_BOOTPROOF_BASELINE_RE = re.compile(r"baseline_seq=(?P<seq>-?\d+)")
_LOG_LINE_RE = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (?P<msg>.*)$")


@dataclass(frozen=True)
class StreakTree:
    """누적 판정이 세는 한 트리 — 세션 디렉터리 label 과 그 트리의 tenant 캘린더."""

    label: str
    calendar_yaml: Path


@dataclass(frozen=True)
class StreakConfig:
    """``config/tos_status_board.yaml::clean_streak`` 의 값(2026-11-11 완화 §2 문장 1)."""

    target_days: int
    window_days: int
    clean_run_rcs: frozenset[int]
    trees: tuple[StreakTree, ...]


@dataclass(frozen=True)
class ProducerConfig:
    """``config/tos_status_board.yaml::producer`` 의 값(#1341)."""

    delay_p50_warn_ms: int
    delay_min_samples: int
    late_completed_warn_count: int


@dataclass(frozen=True)
class BoardConfig:
    """``config/tos_status_board.yaml`` 의 값."""

    state_dir: Path
    clean_streak: StreakConfig
    producer: ProducerConfig
    tenant_sessions_subdir: str = "cp3-sessions"
    tenant_cron_log_glob: str = "cp3-*-tenant-daily.cron.log"
    paper_sessions_subdir: str = "paper-sessions"
    paper_ops_subdir: str = "paper-ops"
    paper_data_subdir: str = "paper-data"
    paper_runtime_cmdline_needle: str = "tos_runtime"
    paper_driver_cmdline_needle: str = "tos_paper_session"
    stale_refusal_ratio_max: float = 0.005
    latency_percentiles: tuple[int, ...] = (50, 90)
    history_days: int = 10


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> BoardConfig:
    """YAML 을 읽어 :class:`BoardConfig` 로. 빠진 키는 거부한다(조용한 기본값 없음)."""
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: 최상위가 매핑이 아니다")
    required = (
        "state_dir",
        "tenant_sessions_subdir",
        "tenant_cron_log_glob",
        "paper_sessions_subdir",
        "paper_ops_subdir",
        "paper_data_subdir",
        "paper_runtime_cmdline_needle",
        "paper_driver_cmdline_needle",
        "stale_refusal_ratio_max",
        "latency_percentiles",
        "history_days",
        "clean_streak",
        "producer",
    )
    missing = [key for key in required if key not in raw]
    if missing:
        raise ValueError(f"{path}: 키가 없다 {missing}")
    blank = [
        key
        for key in ("paper_runtime_cmdline_needle", "paper_driver_cmdline_needle")
        if not str(raw[key] or "").strip()
    ]
    if blank:
        raise ValueError(f"{path}: 빈 값은 허용하지 않는다 {blank}")
    return BoardConfig(
        state_dir=expand_path(str(raw["state_dir"])),
        clean_streak=load_streak_config(raw["clean_streak"], path=path),
        producer=load_producer_config(raw["producer"], path=path),
        tenant_sessions_subdir=str(raw["tenant_sessions_subdir"]),
        tenant_cron_log_glob=str(raw["tenant_cron_log_glob"]),
        paper_sessions_subdir=str(raw["paper_sessions_subdir"]),
        paper_ops_subdir=str(raw["paper_ops_subdir"]),
        paper_data_subdir=str(raw["paper_data_subdir"]),
        paper_runtime_cmdline_needle=str(raw["paper_runtime_cmdline_needle"]),
        paper_driver_cmdline_needle=str(raw["paper_driver_cmdline_needle"]),
        stale_refusal_ratio_max=float(raw["stale_refusal_ratio_max"]),
        latency_percentiles=tuple(int(p) for p in raw["latency_percentiles"]),
        history_days=int(raw["history_days"]),
    )


def load_producer_config(raw: Any, *, path: Path) -> ProducerConfig:
    """``producer`` 블록. 빠진 키와 1 보다 작은 값은 거부한다(조용한 기본값 없음)."""
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: producer 가 매핑이 아니다")
    required = ("delay_p50_warn_ms", "delay_min_samples", "late_completed_warn_count")
    missing = [key for key in required if key not in raw]
    if missing:
        raise ValueError(f"{path}: producer 에 키가 없다 {missing}")
    values = {key: int(raw[key]) for key in required}
    bad = sorted(key for key, value in values.items() if value < 1)
    if bad:
        raise ValueError(f"{path}: producer 의 값은 1 이상이어야 한다 {bad}")
    return ProducerConfig(**values)


def load_streak_config(raw: Any, *, path: Path) -> StreakConfig:
    """``clean_streak`` 블록. 빠진 키·빈 목록·창보다 큰 목표는 거부한다."""
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: clean_streak 가 매핑이 아니다")
    required = (
        "target_days",
        "window_days",
        "clean_run_rcs",
        "trees",
    )
    missing = [key for key in required if key not in raw]
    if missing:
        raise ValueError(f"{path}: clean_streak 에 키가 없다 {missing}")
    target, window = int(raw["target_days"]), int(raw["window_days"])
    if target < 1:
        raise ValueError(
            f"{path}: clean_streak.target_days={target} 는 1 이상이어야 한다"
        )
    if window < target:
        raise ValueError(
            f"{path}: clean_streak.window_days={window} 가 target_days={target} 보다 작다"
        )
    rcs = frozenset(int(rc) for rc in raw["clean_run_rcs"])
    if not rcs:
        raise ValueError(f"{path}: clean_streak.clean_run_rcs 가 비었다")
    entries = raw["trees"]
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{path}: clean_streak.trees 가 비었다")
    trees: list[StreakTree] = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict) or not entry.get("label"):
            raise ValueError(f"{path}: clean_streak.trees[{i}] 에 label 이 없다")
        if not entry.get("calendar_yaml"):
            raise ValueError(
                f"{path}: clean_streak.trees[{i}] 에 calendar_yaml 이 없다"
            )
        candidate = expand_path(str(entry["calendar_yaml"]))
        trees.append(
            StreakTree(
                label=str(entry["label"]),
                calendar_yaml=(
                    candidate if candidate.is_absolute() else REPO_ROOT / candidate
                ),
            )
        )
    labels = [tree.label for tree in trees]
    if len(set(labels)) != len(labels):
        raise ValueError(f"{path}: clean_streak.trees 의 label 이 겹친다 {labels}")
    return StreakConfig(
        target_days=target,
        window_days=window,
        clean_run_rcs=rcs,
        trees=tuple(trees),
    )


def expand_path(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(value)))


def percentile(values: Sequence[int], p: int) -> int | None:
    """Nearest-rank 백분위. 빈 입력이면 ``None``."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def bar_close_ms(raw_event_id: str) -> int | None:
    """``A05611:1m:20261022T084500+0900`` → 그 1분봉 마감(시작 + 60s)의 epoch ms."""
    try:
        stamp = raw_event_id.split(si._RAW_EVENT_ID_SEPARATOR, 1)[1]
        start = _dt.datetime.strptime(stamp, si._RAW_EVENT_ID_STAMP_FORMAT)
    except (IndexError, ValueError):
        return None
    return int(start.timestamp() * 1000) + 60_000


def pid_alive(pid: int | None, needle: str, *, proc_root: Path = Path("/proc")) -> bool:
    """``pid`` 가 살아 있고 그 cmdline 에 ``needle`` 이 있으면 True(pid 재사용 방지)."""
    if pid is None:
        return False
    try:
        cmdline = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError:
        return False
    return needle in cmdline.replace(b"\0", b" ").decode("utf-8", "replace")


def _read_json(path: Path) -> Any | None:
    """읽지 못한 파일은 **없는 파일과 같다**(세 부르는 자리가 모두 그렇게 쓴다).

    ``ValueError`` 가 ``json.JSONDecodeError`` 보다 넓은 것은 UTF-8 이 아닌 바이트다 —
    ``read_text`` 의 ``UnicodeDecodeError`` 도 ``ValueError`` 이고, 그것까지 여기서
    받지 않으면 판 전체가 그 파일 하나에 멈춘다.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _last_json_line(path: Path) -> dict[str, Any] | None:
    try:
        lines = [
            ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()
        ]
    except OSError:
        return None
    for line in reversed(lines):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _hhmmss(ts: str | None) -> str:
    return ts[11:] if ts else "—"


@dataclass
class RunnerLog:
    """``session.log`` (``run_tenant_session.sh`` 의 log() 흐름)에서 읽은 사실."""

    first_ts: str | None = None
    repo_commit: str | None = None
    market: str | None = None
    instrument: str | None = None
    data_leaf: str | None = None
    tree_id: str | None = None
    direction: str | None = None
    source_revision: str | None = None
    activation: str | None = None
    band_declared: bool | None = None
    band_line_ok: bool = False
    band_digest: str | None = None
    boot_at: str | None = None
    run_pid: int | None = None
    producer_pid: int | None = None
    stop_at: str | None = None
    end_at: str | None = None
    run_rc: int | None = None
    producer_rc: int | None = None
    aborts: list[str] = field(default_factory=list)


_RUNNER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("repo_commit", re.compile(r"checkout ok: .*repo_commit=(\w+)")),
    ("market", re.compile(r"^market=(\w+) \(tree and producer agree\)")),
    ("data_leaf", re.compile(r"instrument=(\S+) · data leaf (\S+)")),
    ("render", re.compile(r"=== RENDER tree=(\S+) direction=(\S+)")),
    ("band_ok", re.compile(r"band line ok · .*digest=(\w+)")),
    ("band_slot", re.compile(r"^render: \S+ declares a band_journal_path slot")),
    ("band_off", re.compile(r"^render: \S+ declares no band source")),
    ("boot", re.compile(r"=== BOOT ")),
    ("run_pid", re.compile(r"^run pid=(\d+)")),
    ("producer_pid", re.compile(r"^producer pid=(\d+)")),
    ("stop", re.compile(r"=== STOP ")),
    ("end_run", re.compile(r"=== END run rc=(\d+)")),
    ("end_producer", re.compile(r"=== END producer rc=(\d+)")),
    ("abort", re.compile(r"^ABORT: (.*)")),
)
_RENDER_FIELD_RE = re.compile(r"^\s+(source_revision|activation):\s+(.*)$")


def parse_runner_log(text: str) -> RunnerLog:
    out = RunnerLog()
    for line in text.splitlines():
        stamped = _LOG_LINE_RE.match(line)
        if stamped is None:
            render = _RENDER_FIELD_RE.match(line)
            if render is not None:
                setattr(out, render.group(1), render.group(2).strip())
            continue
        ts, msg = stamped.group("ts"), stamped.group("msg")
        if out.first_ts is None:
            out.first_ts = ts
        for name, pattern in _RUNNER_PATTERNS:
            m = pattern.search(msg)
            if m is None:
                continue
            if name == "repo_commit":
                out.repo_commit = m.group(1)
            elif name == "market" and out.market is None:
                out.market = m.group(1)
            elif name == "data_leaf":
                out.instrument, out.data_leaf = m.group(1), m.group(2)
            elif name == "render":
                out.tree_id, out.direction = m.group(1), m.group(2)
            elif name == "band_ok":
                out.band_line_ok, out.band_digest = True, m.group(1)
            elif name == "band_slot":
                out.band_declared = True
            elif name == "band_off":
                out.band_declared = False
            elif name == "boot":
                out.boot_at = ts
            elif name == "run_pid":
                out.run_pid = int(m.group(1))
            elif name == "producer_pid":
                out.producer_pid = int(m.group(1))
            elif name == "stop":
                out.stop_at = ts
            elif name == "end_run":
                out.run_rc, out.end_at = int(m.group(1)), ts
            elif name == "end_producer":
                out.producer_rc = int(m.group(1))
            elif name == "abort":
                out.aborts.append(m.group(1))
            break
    return out


_EXPECTED_CODE_DIGEST_RE = re.compile(
    r"^expected_code_digest:\s*[\"']?([0-9a-f]{64})[\"']?\s*$", re.M
)


def expected_code_digest(config_dir: Path) -> str | None:
    """렌더된 트리 ``release.yaml`` 의 (주석이 아닌) ``expected_code_digest``."""
    try:
        text = (config_dir / "release.yaml").read_text(encoding="utf-8")
    except OSError:
        return None
    m = _EXPECTED_CODE_DIGEST_RE.search(text)
    return m.group(1) if m else None


def clock_check(session_dir: Path) -> dict[str, Any] | None:
    """부팅 전 시계 점검(``clock_check.json``). 파일이 없거나 모르는 모양이면 ``None``.

    계약은 :data:`CLOCK_CHECK_SCHEMA` 이고 판정도 한도도 **그 파일의 것**이다 — 판은
    옮겨 적기만 한다. 판이 그리는 칸만 골라 담는다.
    """
    raw = _read_json(session_dir / CLOCK_CHECK_FILE)
    if not isinstance(raw, Mapping) or raw.get("schema") != CLOCK_CHECK_SCHEMA:
        return None
    outcome = raw.get("outcome")
    if outcome not in CLOCK_OUTCOMES:
        return None
    return {
        "outcome": str(outcome),
        "offset_ms": raw.get("offset_ms"),
        "warn_abs_offset_ms": raw.get("warn_abs_offset_ms"),
        "servers_asked": raw.get("servers_asked"),
        "servers_answered": raw.get("servers_answered"),
        "reason": raw.get("reason"),
    }


def producer_facts(session_dir: Path, percentiles: Sequence[int]) -> dict[str, Any]:
    """journal 지연 분포 + producer-summary 카운터 + band 줄 + 부팅 전 시계 점검."""
    latencies: list[int] = []
    rows = 0
    journal = session_dir / "journal.jsonl"
    try:
        lines = journal.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        rows += 1
        close = bar_close_ms(str(row.get("raw_event_id", "")))
        as_of = row.get("as_of_ms")
        if close is not None and isinstance(as_of, int):
            latencies.append(as_of - close)
    summary = _read_json(session_dir / "producer" / "producer-summary.json")
    counters = summary.get("counters") if isinstance(summary, dict) else None
    return {
        "journal_rows": rows,
        # ``median`` 은 판정이 쓰는 수고, ``p…`` 는 **보여 줄** 백분위다. 둘을 한 칸으로
        # 쓰면 `latency_percentiles` 를 고치는 것만으로 #1341 의 판정이 꺼진다.
        # SAFETY: ``median`` 은 판정이 쓰는 수고 ``p…`` 는 보여 줄 백분위다 — 둘을 한 칸으로 쓰면 ``latency_percentiles`` 를 고치는 것만으로 #1341 의 판정이 꺼진다
        "latency_ms": {f"p{p}": percentile(latencies, p) for p in percentiles}
        | {
            "median": percentile(latencies, 50),
            "max": max(latencies) if latencies else None,
            "n": len(latencies),
        },
        "counters": counters,
        "band_line": _last_json_line(session_dir / "producer" / "band.jsonl"),
        "clock_check": clock_check(session_dir),
    }


@dataclass
class LeafFacts:
    """한 데이터 잎을 한 번 읽은 결과. 잎은 세션을 누적하므로 날짜로 자른다."""

    records: list[dict[str, Any]] | None = None
    snapshots: tuple[si.Snapshot, ...] | None = None
    extra_rows: list[tuple[int, str, dict[str, Any]]] = field(default_factory=list)
    code_digest_by_seq: dict[int, str | None] = field(default_factory=dict)
    boot_seqs: list[int] = field(default_factory=list)
    #: 신규 위험 정지 래치에 걸려 거부된 결정 틱의 영수증 ``seq``, 오름차순.
    new_risk_halted_seqs: list[int] = field(default_factory=list)
    error: str | None = None
    #: 이 읽기가 시작될 때 저장소의 가장 큰 ``seq``. 그 뒤 행이 하나도 붙지 않았는지
    #: 보는 열쇠다(:func:`read_leaf_cached`). 저장소를 열지 못했으면 ``None``.
    max_seq: int | None = None


def _kind_rows(
    conn: Any, kinds: Sequence[str], *, after_seq: int = -1
) -> list[tuple[int, str, dict[str, Any]]]:
    """``(seq, kind, record)`` — 그 종류의 evidence 행, seq 오름차순(``(kind, seq)`` 인덱스)."""
    marks = ",".join("?" * len(kinds))
    return [
        (
            int(seq),
            str(kind),
            si._evidence_record(payload_json, seq=int(seq), kind=str(kind)),
        )
        for seq, kind, payload_json in conn.execute(
            f"SELECT seq, kind, payload_json FROM entries WHERE kind IN ({marks})"
            " AND seq > ? ORDER BY seq",
            (*kinds, after_seq),
        )
    ]


def pass_overrun_summary(
    rows: Iterable[tuple[int, Mapping[str, Any]]],
) -> dict[str, Any]:
    """``MARKETFEED_PASS_OVERRUN`` 행 수와 가장 긴 pass(``pass_ms`` 최대) 한 행."""
    rows = list(rows)
    timed = [
        (seq, p)
        for seq, p in rows
        if isinstance(p.get("pass_ms"), int) and not isinstance(p.get("pass_ms"), bool)
    ]
    worst = None
    if timed:
        seq, p = max(timed, key=lambda sp: sp[1]["pass_ms"])
        worst = {"seq": seq} | {
            key: p.get(key)
            for key in ("pass_ms", "budget_ms", "tick_ms", "after_pass_ms")
        }
    return {"rows": len(rows), "worst": worst}


def position_context_absence(
    rows: Iterable[tuple[int, Mapping[str, Any]]],
) -> dict[str, Any] | None:
    """이 구간 끝에 **힘을 갖고 있는** 포지션 부재 사유. ``PRESENT`` 거나 행이 없으면 ``None``."""
    latest: tuple[int, Mapping[str, Any]] | None = None
    for seq, payload in rows:
        if latest is None or seq >= latest[0]:
            latest = (seq, payload)
    if latest is None:
        return None
    seq, payload = latest
    reason = payload.get("reason")
    # SAFETY: 사유는 **변할 때만** 기록된다 — 마지막 행이 PRESENT 면 그 뒤 모든 봉이 포지션을 실었다는 뜻이므로 아무것도 보이지 않아야 한다. 행 수를 세어 보이면 아침에 한 번 비었던 트리가 하루 종일 빨갛게 남는다
    if not isinstance(reason, str) or reason == POSITION_PRESENT_REASON:
        return None
    return {
        "seq": seq,
        "reason": reason,
        "bound_refusal": payload.get("bound_refusal"),
        "as_of_ms": payload.get("as_of_ms"),
    }


def exit_evaluability(
    records: Iterable[Mapping[str, Any]],
    absence_rows: Iterable[tuple[int, Mapping[str, Any]]],
    *,
    boot_seqs: Sequence[int],
) -> dict[str, Any] | None:
    """봉마다 «청산 평가 가능 여부» — 포지션 값이 있으면 가능, 없으면 불가와 그 사유 코드."""
    return _exit_evaluability(
        (int(record["evidence_seq"]) for record in records), absence_rows, boot_seqs
    )


def _exit_evaluability(
    sample_seqs: Iterable[int],
    absence_rows: Iterable[tuple[int, Mapping[str, Any]]],
    boot_seqs: Sequence[int],
) -> dict[str, Any] | None:
    # SAFETY: seq 로만 정렬한다 — 기본 정렬은 동률 seq 에서 payload(매핑)를 비교하려 들어 TypeError 로 상태판 전체를 잃는다
    rows = sorted(
        ((int(seq), payload) for seq, payload in absence_rows),
        key=lambda row: row[0],
    )
    if not rows:
        # SAFETY: 사유 행 0 은 «이름공간을 끔» 과 «켰는데 내내 PRESENT» 둘 다이고 증거로 가를 수 없다 — 둘 중 하나로 단정해 수를 내면 한쪽에서 거짓이 되므로 아예 내지 않는다
        return None
    possible = unrecorded = 0
    by_reason: Counter[str] = Counter()
    # SAFETY: 부팅 경계마다 PRESENT 로 되돌린다 — TickScheduler 는 생성 때 _last_position_reason 을 PRESENT 로 두고(marketfeed/scheduler.py) 사유가 **바뀔 때만** 행을 쓰므로, 재시작 뒤 포지션이 보이는 봉에는 행이 없다. 앞 부팅의 사유를 이어 쓰면 평가된 봉을 「손절 꺼짐」으로, 반대로 앞 부팅의 PRESENT 를 이어 쓰면 꺼진 봉을 「가능」으로 적는다
    events = sorted(
        [(int(seq), POSITION_PRESENT_REASON) for seq in boot_seqs]
        + [(seq, payload.get("reason")) for seq, payload in rows],
        key=lambda event: event[0],
    )
    index = 0
    standing: str | None = None
    for seq in sorted(sample_seqs):
        # SAFETY: 그 봉의 결정 행보다 **앞선** 행만 그 봉의 것이다(사유 행은 봉의 EVENT_HANDLING_STARTED 앞에 쓰인다) — 뒤의 행까지 당겨 쓰면 다음 봉에서 바뀐 사유를 이 봉에 적어 「손절이 왜 꺼졌나」를 틀린 사유로 답한다
        while index < len(events) and events[index][0] < seq:
            reason = events[index][1]
            standing = reason if isinstance(reason, str) else None
            index += 1
        if standing is None:
            unrecorded += 1
        elif standing == POSITION_PRESENT_REASON:
            possible += 1
        else:
            by_reason[standing] += 1
    impossible = sum(by_reason.values())
    return {
        "bars": possible + impossible + unrecorded,
        "possible": possible,
        "impossible": impossible,
        "impossible_by_reason": dict(sorted(by_reason.items())),
        # 포지션을 실을 때까지 부팅 행도 사유 행도 없는 봉.
        "unrecorded": unrecorded,
    }


def _proof_status(payload: Mapping[str, Any]) -> str | None:
    """한 ``RISK_STATE_OBSERVED`` 행이 실은 보유 증명 상태, 블록이 없으면 ``None``."""
    effect = payload.get(CLOSE_EFFECT_KEY)
    if not isinstance(effect, Mapping):
        return None
    status = effect.get(PROOF_STATUS_KEY)
    return status if isinstance(status, str) else None


def risk_stage_proof(
    records: Sequence[Mapping[str, Any]],
    risk_rows: Iterable[tuple[int, Mapping[str, Any]]],
) -> dict[str, Any] | None:
    """청산이 위험 단계에서 멎은 봉의 **보유 증명 상태**. 그런 봉이 없으면 ``None``."""
    return _risk_stage_proof(records, risk_rows, ())


def _risk_stage_proof(
    records: Sequence[Mapping[str, Any]],
    risk_rows: Iterable[tuple[int, Mapping[str, Any]]],
    boot_seqs: Sequence[int],
) -> dict[str, Any] | None:
    boundaries = sorted([int(r["evidence_seq"]) for r in records] + list(boot_seqs))
    halted = sorted(
        int(record["evidence_seq"])
        for record in records
        if record.get("flow_halt_reason") == STAGE_UNKNOWN_HALT_REASON
        and record.get("flow_halt_step") == AGGREGATE_RISK_STEP
    )
    if not halted:
        return None
    rows = sorted(
        ((int(seq), _proof_status(payload)) for seq, payload in risk_rows),
        key=lambda row: row[0],
    )
    counts: Counter[str] = Counter()
    without_close = 0
    for seq in halted:
        # SAFETY: 증명 행은 그 봉의 결정 행 뒤 · **다음 봉의 결정 행 앞**까지만 그 봉의 것이다 — 상한을 두지 않으면 뒷봉의 PROOF_ACCEPTED 를 이 봉에 적어 「증명이 있었는데 멎었다」는 거짓을 낸다
        index = bisect_right(boundaries, seq)
        upper = boundaries[index] if index < len(boundaries) else None
        found = [
            status
            for row_seq, status in rows
            if row_seq > seq and (upper is None or row_seq < upper)
        ]
        if not found:
            counts[NOT_IN_EVIDENCE] += 1
        elif found[-1] is None:
            # SAFETY: close_effect 는 CLOSE 일 때만 붙는다 — 진입 봉의 정지를 「청산의 보유 증명이 증거에 없다」로 세면 있지도 않은 청산 결손을 운영자에게 보고한다
            without_close += 1
        else:
            counts[found[-1]] += 1
    return {
        "bars": len(halted),
        "by_proof_status": dict(sorted(counts.items())),
        # 창 안에 행은 있는데 ``close_effect`` 가 없는 봉 — 청산이 아니라 진입의 정지다.
        "without_close_effect": without_close,
    }


def authority_summary(
    rows: Iterable[tuple[int, str, Mapping[str, Any]]],
    *,
    first_tick_seq: int | None,
    first_send_seq: int | None,
) -> dict[str, Any]:
    """권한 행(:data:`AUTHORITY_KINDS`) 요약 — 증인 상실 수와 standing 승인 종류별 수·사유."""
    lost = 0
    mid_session: list[int] = []
    no_tick_yet: list[int] = []
    counts = dict.fromkeys(STANDING_APPROVAL_KINDS, 0)
    by: dict[str, Counter[str]] = {
        "consumed": Counter(),
        "refused": Counter(),
        "not_covered": Counter(),
    }
    names = {kind: key for key, kind in STANDING_APPROVAL_KINDS.items()}
    for seq, kind, p in rows:
        if kind == AUTHORITY_WITNESS_LOST_KIND:
            lost += 1
            before_send = first_send_seq is None or seq < first_send_seq
            if not before_send or (
                first_tick_seq is not None and seq >= first_tick_seq
            ):
                mid_session.append(seq)
            elif first_tick_seq is None:
                no_tick_yet.append(seq)
        elif kind in names:
            key = names[kind]
            counts[key] += 1
            if key in by:
                field_name = "action" if key == "consumed" else "reason"
                by[key][str(p.get(field_name))] += 1
    return {
        "witness_lost": lost,
        "witness_lost_mid_session": len(mid_session),
        "witness_lost_mid_session_seqs": mid_session,
        "witness_lost_before_first_tick": len(no_tick_yet),
        "witness_lost_before_first_tick_seqs": no_tick_yet,
        "standing": counts,
        "standing_consumed_by_action": dict(sorted(by["consumed"].items())),
        "standing_refused_by_reason": dict(sorted(by["refused"].items())),
        "standing_not_covered_by_reason": dict(sorted(by["not_covered"].items())),
    }


def new_risk_halt(
    halted_seqs: Sequence[int],
    latch_rows: Iterable[tuple[int, str, Mapping[str, Any]]],
) -> dict[str, Any] | None:
    """이 구간에서 신규 위험 정지 래치에 거부된 결정 틱 수와, 래치를 건 증거 행.

    세는 것은 **거부된 틱**이지 위반 행이 아니다. 래치는 재부팅을 넘어 살아남으므로
    앞날에 걸린 잎은 오늘 위반 행이 하나도 없으면서 하루 종일 거부된다 — 래치를 건
    행은 거부된 첫 틱 **앞**의 가장 가까운 위반 행을 날짜로 자르지 않고 찾는다.
    거부된 틱이 없으면 ``None``: 위반 행만 있고 거부가 없으면 이미 풀린 래치다.
    """
    # SAFETY: 래치는 재부팅을 넘어 살아남는다 — 래치를 건 행을 날짜로 자르면 앞날에 걸린 잎이 오늘 위반 행 하나 없이 하루 종일 거부되는데 그 행을 찾지 못한다
    if not halted_seqs:
        return None
    first = min(halted_seqs)
    latch = max(
        (row for row in latch_rows if row[0] <= first),
        key=lambda row: row[0],
        default=None,
    )
    violations = None if latch is None else latch[2].get("violations")
    return {
        "halted_ticks": len(halted_seqs),
        "latched_kind": None if latch is None else latch[1],
        "latched_seq": None if latch is None else latch[0],
        "violations": (
            [str(v) for v in violations] if isinstance(violations, list) else None
        ),
    }


def max_evidence_seq(data_dir: Path) -> int | None:
    """그 잎 evidence 저장소의 가장 큰 ``seq``. 열지 못했거나 행이 없으면 ``None``."""
    try:
        conn = si._connect_ro(
            data_dir / si.EVIDENCE_FILE_NAME,
            label="evidence",
            pinned_version=si.PINNED_EVIDENCE_SCHEMA_VERSION,
        )
    except (si.SessionInputsError, OSError, ValueError):
        return None
    try:
        (value,) = conn.execute("SELECT MAX(seq) FROM entries").fetchone()
    except Exception:  # noqa: BLE001 — sqlite3.Error 등. 비교할 수 없으면 다시 읽는다
        return None
    finally:
        conn.close()
    return None if value is None else int(value)


def read_leaf_cached(data_dir: Path, leaves: dict[str, LeafFacts] | None) -> LeafFacts:
    """이미 읽어 둔 그 잎, 또는 새로 읽은 것. ``leaves`` 는 읽은 것을 받아 둔다.

    한 프로세스가 같은 잎을 두 번 읽는 자리가 있다(상태판의 세션 읽기와 일지의 세대
    읽기). 잎은 날마다 길어지므로 그 두 번째 읽기가 거래일마다 는다(#1333).
    """
    if leaves is None:
        return read_leaf(data_dir)
    key = str(data_dir)
    cached = leaves.get(key)
    # SAFETY: 행이 하나라도 붙었으면 다시 읽는다 — 라이브 잎에서 먼저 읽어 둔 결정 기록을 나중에 읽은 체결과 함께 쓰면 그 체결의 봉이 한 봉 앞으로 잡힌다(#1333)
    if (
        cached is not None
        and cached.error is None
        and cached.max_seq is not None
        and cached.max_seq == max_evidence_seq(data_dir)
    ):
        return cached
    leaves[key] = facts = read_leaf(data_dir)
    return facts


def read_leaf(data_dir: Path) -> LeafFacts:
    """``session_inputs`` 의 리더로 잎을 읽는다. 거부는 문자열로 돌려준다(상태판은 죽지 않는다)."""
    facts = LeafFacts()
    # SAFETY: 읽기 **앞**에서 잰다 — 읽는 중에 붙은 행은 뒤에서 재면 이 사실에 없는데도 같은 수가 되어, 그 행을 못 본 사본이 다시 쓰인다
    facts.max_seq = max_evidence_seq(data_dir)
    try:
        # SAFETY: 결정 기록과 스냅숏은 **같은 한 번의 읽기**에서 온다 — 따로 읽으면 라이브 잎에서 뒤의 읽기만 가진 봉이 생겨, 기록 없는 스냅숏이 그 날의 봉 수에 선다
        facts.records, facts.snapshots = si.live_decisions(data_dir)
        conn = si._connect_ro(
            data_dir / si.EVIDENCE_FILE_NAME,
            label="evidence",
            pinned_version=si.PINNED_EVIDENCE_SCHEMA_VERSION,
        )
        try:
            facts.extra_rows = _kind_rows(
                conn,
                (
                    FIELD_REFUSED_KIND,
                    BAND_OBSERVED_KIND,
                    PASS_OVERRUN_KIND,
                    POSITION_CONTEXT_ABSENT_KIND,
                    QUEUED_UNTIL_RECOVERY_KIND,
                    RISK_STATE_OBSERVED_KIND,
                    SEND_SEALED_KIND,
                    *AUTHORITY_KINDS,
                    *NEW_RISK_LATCH_KINDS,
                    *flat_release.KINDS,
                ),
            )
            # SAFETY: 거부된 틱은 payload 로만 가려낸다 — 종류로 전부 끌어오면 잎이 한 거래일마다 수백 행씩 늘어나는 영수증을 모두 파싱하게 되고, 날로 자르면 앞날에 걸린 래치가 오늘 보이지 않는다
            facts.new_risk_halted_seqs = [
                int(seq)
                for (seq,) in conn.execute(
                    "SELECT seq FROM entries WHERE kind = ?"
                    " AND json_extract(payload_json, '$.payload.halt_reason') = ?"
                    " ORDER BY seq",
                    (EVENT_CONSUMED_KIND, NEW_RISK_HALT_REASON),
                )
            ]
            facts.boot_seqs = [
                int(seq)
                for (seq,) in conn.execute(
                    "SELECT seq FROM entries WHERE kind = ? ORDER BY seq", (BOOT_KIND,)
                )
            ]
            seqs = sorted({int(r["evidence_seq"]) for r in facts.records})
            for chunk_start in range(0, len(seqs), 500):
                chunk = seqs[chunk_start : chunk_start + 500]
                marks = ",".join("?" * len(chunk))
                for seq, identity in conn.execute(
                    f"SELECT seq, runtime_identity_json FROM entries WHERE seq IN ({marks})",
                    chunk,
                ):
                    digest = None
                    if identity:
                        try:
                            digest = json.loads(identity).get("code_digest")
                        except (json.JSONDecodeError, AttributeError):
                            digest = None
                    facts.code_digest_by_seq[int(seq)] = digest
        finally:
            conn.close()
    except (si.SessionInputsError, OSError, ValueError) as exc:
        facts.error = f"{type(exc).__name__}: {exc}"
    except (
        Exception
    ) as exc:  # noqa: BLE001 — sqlite3.Error 등, 상태판은 사유를 보여 준다
        facts.error = f"{type(exc).__name__}: {exc}"
    return facts


def store_facts(leaf: LeafFacts, day: str, pre_boot: frozenset[str]) -> dict[str, Any]:
    """한 세션 날짜(KST ``YYYYMMDD``)로 자른 런타임 사실."""
    if leaf.error is not None or leaf.records is None or leaf.snapshots is None:
        return {"error": leaf.error or "store not read"}
    passed = [
        snap
        for snap in leaf.snapshots
        if (d := si.session_day_of(snap.raw_event_id)) is None or d <= day
    ]
    has_day = any(si.session_day_of(snap.raw_event_id) == day for snap in passed)
    has_unreadable = any(
        si.session_day_of(snap.raw_event_id) is None for snap in passed
    )
    if has_day or has_unreadable:
        try:
            day_snaps, scope = si.scope_to_session_day(passed, pre_boot)
        except si.SessionInputsError as exc:
            return {"error": f"세션 범위 거부 — {exc}"}
        if scope.session_day != day:
            return {
                "error": f"세션 범위 거부 — 저장소가 말하는 세션 날짜 {scope.session_day} ≠ {day}"
            }
    else:
        day_snaps = []
        scope = si.SessionScope(
            session_day=day,
            days_present=tuple(
                sorted(
                    {
                        d
                        for d in (si.session_day_of(x.raw_event_id) for x in passed)
                        if d
                    }
                )
            ),
            all_days_total=len(leaf.snapshots),
        )
    day_ids = {snap.snapshot_id for snap in day_snaps}
    ticks = [r for r in leaf.records if r["snapshot_id"] in day_ids]
    post_boot = [r for r in ticks if r["raw_event_id"] not in pre_boot]
    outcomes = Counter(r["outcome_kind"] for r in ticks)
    withheld = Counter(
        f"{r['evidence_kind']}/{r['pipeline_halt_reason']}"
        for r in ticks
        if r["outcome_kind"] == si.NO_OUTCOME_KIND
    )
    flow_halts = Counter(
        r["flow_halt_reason"] for r in ticks if r.get("flow_halt_reason") is not None
    )
    step4_rows = [
        r
        for r in ticks
        if r.get("flow_halt_reason") == STAGE_UNKNOWN_HALT_REASON
        and r.get("flow_halt_step") == INDEPENDENT_APPROVAL_STEP
    ]
    step4_unknown = len(step4_rows)
    step4_standing: Counter[str] = Counter()
    for r in step4_rows:
        _, marker, standing_reason = str(r.get("flow_halt_detail") or "").rpartition(
            STANDING_DETAIL_MARKER
        )
        if marker:
            step4_standing[standing_reason] += 1
    withheld_post_boot = [
        r for r in post_boot if r["outcome_kind"] == si.NO_OUTCOME_KIND
    ]
    stale = sum(
        1 for r in withheld_post_boot if r["pipeline_halt_reason"] == STALE_HALT_REASON
    )
    other = [
        f"{r['raw_event_id']} {r['evidence_kind']}/{r['pipeline_halt_reason']}"
        for r in withheld_post_boot
        if r["pipeline_halt_reason"] != STALE_HALT_REASON
    ]

    m5_block = si.consumed_field_states(
        snapshots=day_snaps, pre_boot=pre_boot, scope=scope
    )

    refused_rows = [
        p
        for _seq, kind, p in leaf.extra_rows
        if kind == FIELD_REFUSED_KIND
        and si.session_day_of(str(p.get("raw_event_id", ""))) == day
    ]
    refused_by_reason: Counter[str] = Counter()
    for p in refused_rows:
        for reason in p.get("refused_by_reason") or {}:
            refused_by_reason[reason] += 1
    ages = [p["age_ms"] for p in refused_rows if isinstance(p.get("age_ms"), int)]
    non_stale_refused = [
        f"{p.get('raw_event_id')} {reason}"
        for p in refused_rows
        for reason in (p.get("refused_by_reason") or {})
        if reason != STALE_FIELD_REASON
    ]
    seq_range = session_seq_range(leaf, ticks)
    band_rows: list[dict[str, Any]] | None
    pass_overrun: dict[str, Any] | None
    position_context: dict[str, Any] | None = None
    exit_eval: dict[str, Any] | None = None
    risk_proof: dict[str, Any] | None = None
    halt_latch: dict[str, Any] | None
    if seq_range is None:
        band_rows = None
        pass_overrun = None
        authority = None
        halt_latch = None
    else:
        lo, hi = seq_range
        halt_latch = new_risk_halt(
            [
                s
                for s in leaf.new_risk_halted_seqs
                if lo <= s and (hi is None or s < hi)
            ],
            (row for row in leaf.extra_rows if row[1] in NEW_RISK_LATCH_KINDS),
        )
        pass_overrun = pass_overrun_summary(
            (seq, p)
            for seq, kind, p in leaf.extra_rows
            if kind == PASS_OVERRUN_KIND and lo <= seq and (hi is None or seq < hi)
        )
        in_segment = [
            row
            for row in leaf.extra_rows
            if lo <= row[0] and (hi is None or row[0] < hi)
        ]
        sends = [seq for seq, kind, _ in in_segment if kind == SEND_SEALED_KIND]
        authority = authority_summary(
            (row for row in in_segment if row[1] in AUTHORITY_KINDS),
            first_tick_seq=(
                min(int(r["evidence_seq"]) for r in ticks) if ticks else None
            ),
            first_send_seq=min(sends) if sends else None,
        )
        band_rows = [
            {
                key: p.get(key)
                for key in (
                    "outcome",
                    "reason",
                    "detail",
                    "trading_date",
                    "basis",
                    "price_min",
                    "price_max",
                    "narrowed_intraday",
                )
            }
            | {"seq": seq}
            for seq, kind, p in leaf.extra_rows
            if kind == BAND_OBSERVED_KIND and lo <= seq and (hi is None or seq < hi)
        ]
    day_span = day_seq_span(leaf, ticks)
    if day_span is not None:
        day_lo, day_hi = day_span
        in_day = [
            row
            for row in leaf.extra_rows
            if day_lo <= row[0] and (day_hi is None or row[0] < day_hi)
        ]
        # SAFETY: 대기열에서 재생된 봉의 포지션은 결정 때가 아니라 enqueue 전에 고정된다.
        queued = {
            (p["instrument"], p["as_of_ms"]): seq
            for seq, kind, p in leaf.extra_rows
            if kind == QUEUED_UNTIL_RECOVERY_KIND
            and isinstance(p.get("instrument"), str)
            and isinstance(p.get("as_of_ms"), int)
        }
        queued_by_snapshot = {
            snap.snapshot_id: queued[(snap.instrument, snap.as_of_ms)]
            for snap in day_snaps
            if (snap.instrument, snap.as_of_ms) in queued
        }
        sample_seqs = []
        for tick in ticks:
            decision_seq = int(tick["evidence_seq"])
            queued_seq = queued_by_snapshot.get(tick["snapshot_id"], decision_seq)
            sample_seqs.append(min(decision_seq, queued_seq))
        earliest = min(sample_seqs)
        eval_lo = max((b for b in leaf.boot_seqs if b <= earliest), default=-1)
        exit_eval = _exit_evaluability(
            sample_seqs,
            (
                (seq, p)
                for seq, kind, p in leaf.extra_rows
                if kind == POSITION_CONTEXT_ABSENT_KIND
                and eval_lo <= seq
                and (day_hi is None or seq < day_hi)
            ),
            leaf.boot_seqs,
        )
        risk_proof = _risk_stage_proof(
            ticks,
            ((seq, p) for seq, kind, p in in_day if kind == RISK_STATE_OBSERVED_KIND),
            leaf.boot_seqs,
        )
    position_span = day_span or seq_range
    if position_span is not None:
        lo, hi = position_span
        latest_boot = max(
            b for b in leaf.boot_seqs if lo <= b and (hi is None or b < hi)
        )
        position_context = position_context_absence(
            (seq, p)
            for seq, kind, p in leaf.extra_rows
            if kind == POSITION_CONTEXT_ABSENT_KIND
            and latest_boot <= seq
            and (hi is None or seq < hi)
        )
    code_digests = sorted(
        {
            d
            for d in (
                leaf.code_digest_by_seq.get(int(r["evidence_seq"])) for r in ticks
            )
            if d
        }
    )
    post_boot_consumed = int(m5_block["counts"]["post_boot_consumed_ids"])
    m5 = int(
        m5_block["m5_post_boot_consumed_ids_with_a_present_value_refused_as_unknown"]
    )
    return {
        "ticks": len(ticks),
        "post_boot_ticks": len(post_boot),
        "outcomes": dict(sorted(outcomes.items())),
        "withheld_by_reason": dict(sorted(withheld.items())),
        "flow_halts": dict(sorted(flow_halts.items())),
        "flow_halts_independent_approval_unknown": step4_unknown,
        "flow_halts_independent_approval_standing": dict(
            sorted(step4_standing.items())
        ),
        "capacity_denied": sum(1 for r in ticks if r.get("capacity_denied")),
        "handed_off": sum(1 for r in ticks if r.get("handed_off")),
        "stale_withheld_post_boot": stale,
        "other_withheld_post_boot": other,
        "post_boot_consumed_ids": post_boot_consumed,
        "m5_present_value_refused_as_unknown": m5,
        "m5_ratio": (m5 / post_boot_consumed) if post_boot_consumed else None,
        "m5_unknown_field_causes": m5_block["unknown_field_causes"],
        "consumed_snapshots": len(day_snaps),
        "field_refused_rows": len(refused_rows),
        "field_refused_by_reason": dict(sorted(refused_by_reason.items())),
        "field_refused_max_age_ms": max(ages) if ages else None,
        "field_refused_non_stale": non_stale_refused,
        "band_observed": band_rows,
        "pass_overrun": pass_overrun,
        "position_context": position_context,
        # 사유 행이 한 줄이라도 있는 날에만 값이 있다. 0 줄은 «이름공간을 끔» 과
        # «켰는데 내내 PRESENT» 둘 다여서 가를 수 없으므로 ``null`` 이다.
        "exit_evaluability": exit_eval,
        "risk_stage_proof": risk_proof,
        "broker_flat_release": _flat_release_day(leaf.extra_rows, day),
        # 래치에 거부된 결정 틱이 한 틱이라도 있는 세션에만 값이 있다.
        "new_risk_halt": halt_latch,
        "authority": authority,
        "seq_range": list(seq_range) if seq_range else None,
        "code_digests": code_digests,
    }


def _flat_release_day(
    rows: Sequence[tuple[int, str, Mapping[str, Any]]], day: str
) -> dict[str, Any] | None:
    """그 거래일의 잔고 평탄 해제 결과 — 풀린 예약 수와, 아직 풀리지 않은 시도의 사유.

    가르기는 :func:`flat_release.outcomes` 하나다(일지와 같은 수를 말해야 한다). 날은
    그 해제 행이 적은 ``trading_date`` 로 고르는데, 거부 행에는 그 칸이 없어 **같은
    명령의 앞 해제 행**이 날을 말한다. 그래서 날로 자르기 **전에** 잎의 모든 행을
    가르기에 넣는다 — 날로 먼저 자르면 거부가 짝을 잃는다.

    세션이 아직 돌고 있으면 뒤 폴이 같은 날에 다시 시도해 풀 수 있다. 그래서 이것은
    결과가 아니라 «지금까지» 다(:data:`FLAT_RELEASE_LABEL`).

    ``trading_date`` 가 없는 항목은 세지 않는다 — 어느 날의 것인지 말할 근거가 없다.
    일지(``day_report``)가 그 항목을 날짜 없는 묶음으로 따로 싣는다.

    해제도 거부도 없으면 ``None`` — 줄을 내지 않는다.
    """
    releases, refusals = flat_release.outcomes(
        [
            (kind, dict(record))
            for _seq, kind, record in rows
            if kind in flat_release.KINDS
        ]
    )
    released = sum(1 for item in releases if item["trading_date"] == day)
    refused = [item for item in refusals if item["trading_date"] == day]
    if not released and not refused:
        return None
    reasons = Counter(item["detail"] or FLAT_RELEASE_NO_DETAIL for item in refused)
    return {
        "released": released,
        "refused": len(refused),
        "refused_by_reason": dict(sorted(reasons.items())),
    }


def day_seq_span(
    leaf: LeafFacts, ticks: Sequence[Mapping[str, Any]]
) -> tuple[int, int | None] | None:
    """그 날의 첫 틱 부팅부터 마지막 틱 뒤 첫 부팅 또는 다음 날짜 결정 행 전까지."""
    # SAFETY: session_seq_range 와 달리 **다음** 부팅에서 끊지 않는다 — 같은 잎에서 같은 날 두 번 부팅하면(장중 재시작) 그 날의 틱은 두 구간에 걸치는데, 첫 구간에서 끊으면 두 번째 부팅 뒤의 사유 행 · 증명 행이 통째로 빠져 그 봉들을 앞 부팅의 상태로 적는다
    if not leaf.boot_seqs or not ticks:
        return None
    seqs = [int(record["evidence_seq"]) for record in ticks]
    starts = [boot for boot in leaf.boot_seqs if boot <= min(seqs)]
    if not starts:
        return None
    last = max(seqs)
    upper = min((boot for boot in leaf.boot_seqs if boot > last), default=None)
    day = si.session_day_of(str(ticks[-1].get("raw_event_id", "")))
    if day is not None:
        for record in leaf.records or ():
            seq = int(record["evidence_seq"])
            if seq > last and (upper is None or seq < upper):
                other_day = si.session_day_of(str(record.get("raw_event_id", "")))
                if other_day is not None and other_day > day:
                    upper = seq
    return starts[-1], upper


def session_seq_range(
    leaf: LeafFacts, ticks: Sequence[Mapping[str, Any]]
) -> tuple[int, int | None] | None:
    """이 세션의 부팅 구간 ``[boot, 다음 boot)`` evidence seq 범위."""
    if not leaf.boot_seqs:
        return None
    if ticks:
        first = min(int(r["evidence_seq"]) for r in ticks)
        starts = [b for b in leaf.boot_seqs if b <= first]
        if not starts:
            return None
        start = starts[-1]
    else:
        start = leaf.boot_seqs[-1]
        if any(int(r["evidence_seq"]) > start for r in leaf.records or ()):
            return None
    later = [b for b in leaf.boot_seqs if b > start]
    return start, (later[0] if later else None)


@dataclass
class TenantSession:
    name: str
    label: str
    day: str
    path: Path
    runner: RunnerLog
    status: str
    run_alive: bool
    producer_alive: bool
    expected_code_digest: str | None
    producer: dict[str, Any]
    store: dict[str, Any] | None
    boot_snapshot_error: str | None = None
    issues: list[tuple[str, str]] = field(default_factory=list)


def _session_status(runner: RunnerLog, run_alive: bool, producer_alive: bool) -> str:
    if runner.aborts:
        return "ABORT"
    if runner.end_at is not None:
        return "ENDED" if runner.run_rc in NORMAL_END_RCS else "FAILED"
    if runner.boot_at is not None:
        return "RUNNING" if run_alive else "LOST"
    return "PRE-BOOT" if producer_alive else "NOT-BOOTED"


def read_tenant_session(
    path: Path,
    *,
    leaves: dict[str, LeafFacts],
    cfg: BoardConfig,
    proc_root: Path | None,
    with_store: bool = True,
) -> TenantSession:
    """한 세션 디렉터리. ``proc_root=None`` 이면 생존 확인을 하지 않는다(지난 날짜)."""
    m = _SESSION_DIR_RE.match(path.name)
    assert m is not None
    try:
        runner = parse_runner_log((path / "session.log").read_text(encoding="utf-8"))
    except OSError:
        runner = RunnerLog()
    needle = str(path)
    run_alive = proc_root is not None and pid_alive(
        runner.run_pid, needle, proc_root=proc_root
    )
    producer_alive = proc_root is not None and pid_alive(
        runner.producer_pid, needle, proc_root=proc_root
    )
    status = _session_status(runner, run_alive, producer_alive)

    store: dict[str, Any] | None = None
    boot_snapshot_error: str | None = None
    if with_store and runner.boot_at and not runner.data_leaf:
        store = {
            "error": "session.log 에 'instrument=… · data leaf …' 줄이 없어 저장소를 열 수 없다"
        }
    elif with_store and runner.data_leaf and runner.boot_at:
        leaf = leaves.get(runner.data_leaf)
        if leaf is None:
            leaf = leaves[runner.data_leaf] = read_leaf(Path(runner.data_leaf))
        boot_snapshot = path / "producer" / "boot-journal-snapshot.json"
        try:
            pre_boot = si.read_boot_snapshot(boot_snapshot)
        except (OSError, si.SessionInputsError, json.JSONDecodeError) as exc:
            pre_boot = frozenset()
            boot_snapshot_error = f"{type(exc).__name__}: {exc}"
        store = store_facts(leaf, m.group("day"), pre_boot)

    session = TenantSession(
        name=path.name,
        label=m.group("label"),
        day=m.group("day"),
        path=path,
        runner=runner,
        status=status,
        run_alive=run_alive,
        producer_alive=producer_alive,
        expected_code_digest=expected_code_digest(path / "config"),
        producer=producer_facts(path, cfg.latency_percentiles),
        store=store,
        boot_snapshot_error=boot_snapshot_error,
    )
    session.issues = tenant_issues(session, cfg)
    return session


def _position_context_issues(
    absence: Mapping[str, Any] | None,
) -> list[tuple[str, str]]:
    """포지션 부재가 남아 있으면 한 줄 — 「체결 대기」와 「손절이 결손으로 꺼짐」을 가른다."""
    if not absence:
        return []
    refusal = absence.get("bound_refusal")
    detail = f" ({refusal})" if refusal else ""
    return [
        (
            WARN,
            f"{POSITION_CONTEXT_ABSENT_KIND} {absence.get('reason')}{detail} "
            f"seq {absence.get('seq')} — 이 사유가 서 있는 동안 포지션을 읽는 규칙은 "
            "전부 거짓이다(선언한 손절이 발화하지 않는다)",
        )
    ]


def _flat_release_issues(block: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """원장의 거부로 끝난 해제 시도가 있으면 한 줄 — 수와 사유를 그대로.

    가르기도 사유 문장도 :func:`flat_release.outcomes` 의 것이다(판의 해제 줄과 같은
    수). 계좌 번호는 거기서 이미 지워졌다. 푼 예약만 있는 날은 줄을 내지 않는다 —
    그것은 사고가 아니라 그 날의 수다.
    """
    if not block or not block["refused"]:
        return []
    reasons = " · ".join(
        f"«{reason}» {count}건" for reason, count in block["refused_by_reason"].items()
    )
    return [
        (
            WARN,
            f"{FLAT_RELEASE_REFUSED_ISSUE} {block['refused']}건({reasons})"
            " — 그 예약은 이 날 풀리지 않았고 일지는 이 날을 깨끗한 날로 세지 않는다",
        )
    ]


def _producer_issues(
    producer: Mapping[str, Any], pcfg: ProducerConfig
) -> list[tuple[str, str]]:
    """봉이 늦게 오거나 버려지고 있으면 «확인» — 돌고 있는 세션에서도 올라온다(#1341).

    지연은 journal 로 재므로 세션이 돌고 있는 동안에도 있다(생산자 요약은 끝난 뒤에만
    있다 — 버린 봉은 그래서 끝난 세션에서만 센다). 표본이
    ``delay_min_samples`` 보다 적으면 판정하지 않는다. 둘 다 확인이지 막힘이 아니다 —
    그 세션의 실행은 믿을 수 있고, 운영자가 봐야 하는 것은 「그 분의 틱이 없었다」다.

    판정하는 수는 ``latency_ms["median"]`` 이다 — 설정의 ``latency_percentiles`` 가
    무엇을 **보여 주든** 같은 수를 본다.
    """
    issues: list[tuple[str, str]] = []
    lat = producer["latency_ms"]
    median = lat["median"]
    if (
        isinstance(median, int)
        and lat["n"] >= pcfg.delay_min_samples
        and median > pcfg.delay_p50_warn_ms
    ):
        issues.append(
            (
                WARN,
                f"{PRODUCER_DELAY_ISSUE} {median}ms > {pcfg.delay_p50_warn_ms}ms"
                f" (journal {lat['n']}봉) — 지연이 생산자의 기다림 한도를 넘긴 봉은"
                " 프레임에만 들어가고 발행되지 않는다",
            )
        )
    counters = producer.get("counters") or {}
    late = counters.get(LATE_COMPLETED_COUNTER)
    if isinstance(late, int) and late >= pcfg.late_completed_warn_count:
        issues.append(
            (
                WARN,
                f"{PRODUCER_LATE_ISSUE} {late}개 ≥ {pcfg.late_completed_warn_count}개"
                f" (발행 {counters.get(PUBLISHED_COUNTER)}개)"
                " — 그 분에는 tenant 가 틱을 받지 못했다",
            )
        )
    return issues


def _clock_check_issues(clock: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """부팅 전 시계가 어긋난 채 떴으면 «확인» 한 줄 — 판정과 한도는 그 파일의 것이다.

    ``ok`` · ``unmeasured`` 는 줄을 내지 않는다(tenant 줄에는 그대로 보인다) — 못 쟀다는
    것은 시계가 틀렸다는 뜻이 아니고, 그것을 확인으로 올리면 서버에 닿지 않는 날마다
    다섯 줄이 선다.
    """
    if not clock or clock["outcome"] != CLOCK_SKEWED:
        return []
    return [
        (
            WARN,
            f"{CLOCK_SKEWED_ISSUE} — {_fmt_clock_offset(clock)}"
            " — 시계가 앞선 만큼 봉 도착 지연이 커지고, 기다림 한도를 넘긴 봉은"
            " 발행되지 않는다",
        )
    ]


def _overrun_issues(overrun: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """진단 행이라 막힘이 아니라 확인이다 — 런타임은 이 행으로 아무것도 결정하지 않는다(#949)."""
    if not overrun or not overrun.get("rows"):
        return []
    return [
        (
            WARN,
            f"{PASS_OVERRUN_KIND} {overrun['rows']}행 — {_fmt_overrun_worst(overrun)}",
        )
    ]


def _new_risk_halt_issues(block: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """래치에 거부된 결정 틱이 있으면 «막힘» — :func:`new_risk_halt`.

    틱은 계속 돌지만 그 세션은 새 위험을 하나도 열지 못한다. 거부된 틱은 결정 행을
    남기지 않으므로 판의 다른 줄에는 「틱이 적다」로만 보인다(#1412 의 12-17 사고).
    """
    # SAFETY: 래치가 걸리면 틱은 계속 돌지만 그 세션은 새 위험을 하나도 열지 못한다 — 거부된 틱은 결정 행을 남기지 않아 판의 다른 줄에는 「틱이 적다」로만 보인다(#1412 의 12-17 사고)
    if not block:
        return []
    return [(BLOCK, f"{NEW_RISK_HALT_ISSUE} — {_fmt_new_risk_halt(block)}")]


def _fmt_new_risk_halt(block: Mapping[str, Any]) -> str:
    seq = block["latched_seq"]
    where = (
        NEW_RISK_LATCH_NOT_IN_LEAF
        if seq is None
        else f"래치 {block['latched_kind']} seq {seq}"
    )
    violations = block["violations"]
    detail = f" ({' · '.join(violations)})" if violations else ""
    return (
        f"{NEW_RISK_HALT_REASON} {block['halted_ticks']}틱 · {where}{detail}"
        " — 재부팅으로 풀리지 않는다(운영자 재무장만)"
    )


def _authority_issues(auth: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """장중 증인 상실은 막힘, standing 거절·미적용은 확인 — :func:`authority_summary`."""
    if not auth or "error" in auth:
        return []
    issues: list[tuple[str, str]] = []
    if auth["witness_lost_mid_session"]:
        seqs = ",".join(str(x) for x in auth["witness_lost_mid_session_seqs"])
        issues.append(
            (
                BLOCK,
                f"{AUTHORITY_WITNESS_LOST_KIND} 장중 {auth['witness_lost_mid_session']}행"
                f" (seq {seqs}; 첫 틱 뒤 또는 송신 봉인 뒤)"
                " — 이후 송신은 재부팅 전까지 거절된다(fail-closed)",
            )
        )
    if auth["witness_lost_before_first_tick"]:
        seqs = ",".join(str(x) for x in auth["witness_lost_before_first_tick_seqs"])
        issues.append(
            (
                WARN,
                f"{AUTHORITY_WITNESS_LOST_KIND} 첫 틱 전 상실"
                f" {auth['witness_lost_before_first_tick']}행 (seq {seqs})"
                " — 장 전 부팅이면 설계상, 첫 봉 뒤에도 남아 있으면 확인 필요",
            )
        )
    for key, reasons in (
        ("refused", auth["standing_refused_by_reason"]),
        ("not_covered", auth["standing_not_covered_by_reason"]),
    ):
        if auth["standing"][key]:
            issues.append(
                (
                    WARN,
                    f"{STANDING_APPROVAL_KINDS[key]} {auth['standing'][key]}행"
                    f" ({_fmt_counts(reasons)})",
                )
            )
    return issues


def _fmt_authority(auth: Mapping[str, Any] | None) -> str:
    if auth is None:
        return "권한 행: 부팅 구간을 정할 수 없어 보지 못함"
    st = auth["standing"]
    detail = {
        "consumed": auth["standing_consumed_by_action"],
        "refused": auth["standing_refused_by_reason"],
        "not_covered": auth["standing_not_covered_by_reason"],
    }
    parts = [f"BOUND {st['bound']}"]
    for key, label in (
        ("consumed", "CONSUMED"),
        ("refused", "REFUSED"),
        ("not_covered", "NOT_COVERED"),
    ):
        extra = f" ({_fmt_counts(detail[key])})" if st[key] else ""
        parts.append(f"{label} {st[key]}{extra}")
    return (
        f"{AUTHORITY_WITNESS_LOST_KIND} {auth['witness_lost']}행"
        f" (장중 {auth['witness_lost_mid_session']}"
        + (
            f" · 첫 틱 전 {auth['witness_lost_before_first_tick']}"
            if auth["witness_lost_before_first_tick"]
            else ""
        )
        + ")"
        f" · standing 승인 {' · '.join(parts)}"
    )


def _fmt_overrun_worst(overrun: Mapping[str, Any]) -> str:
    w = overrun.get("worst")
    if not w:
        return "pass_ms 없음"
    return (
        f"최악 pass {w['pass_ms']}ms > 창 {w['budget_ms']}ms"
        f" (tick {w['tick_ms']}ms + post-pass {w['after_pass_ms']}ms, seq {w['seq']})"
    )


def _fmt_overrun(overrun: Mapping[str, Any] | None) -> str:
    if overrun is None:
        return f"{PASS_OVERRUN_KIND}: 부팅 구간을 정할 수 없어 보지 못함"
    if not overrun["rows"]:
        return f"{PASS_OVERRUN_KIND} 0행"
    return f"{PASS_OVERRUN_KIND} {overrun['rows']}행 · {_fmt_overrun_worst(overrun)}"


def tenant_issues(s: TenantSession, cfg: BoardConfig) -> list[tuple[str, str]]:
    issues: list[tuple[str, str]] = []
    r = s.runner
    for line in r.aborts:
        issues.append((BLOCK, f"ABORT: {line}"))
    if s.status == "NOT-BOOTED":
        issues.append(
            (
                BLOCK,
                "런타임이 부팅하지 않았고 러너 프로세스도 없다(session.log 끝 확인)",
            )
        )
    elif s.status == "PRE-BOOT":
        issues.append((WARN, "생산자는 돌고 있으나 런타임 부팅 전"))
    elif s.status == "LOST":
        issues.append((BLOCK, f"런타임 pid {r.run_pid} 가 END 기록 없이 사라졌다"))
    elif s.status == "FAILED":
        issues.append((BLOCK, f"런타임 종료 rc={r.run_rc} (정상은 0/143)"))
    if r.producer_rc is not None and r.producer_rc not in NORMAL_END_RCS:
        issues.append((BLOCK, f"생산자 종료 rc={r.producer_rc}"))
    if r.boot_at and r.band_declared is not False and not r.band_line_ok:
        issues.append((WARN, "부팅 전 band 줄 없음(band plan §4 수용 1)"))
    counters = s.producer.get("counters") or {}
    for key in ("fetch_error", "produce_error"):
        if counters.get(key):
            issues.append((WARN, f"생산자 {key}={counters[key]}"))
    issues.extend(_producer_issues(s.producer, cfg.producer))
    issues.extend(_clock_check_issues(s.producer.get("clock_check")))
    if s.boot_snapshot_error is not None:
        issues.append(
            (
                WARN,
                "부팅 스냅샷을 읽지 못해 pre-boot 봉을 빼지 않고 셌다 — "
                f"{s.boot_snapshot_error}",
            )
        )
    if r.boot_at and s.expected_code_digest is None:
        issues.append(
            (
                WARN,
                "release.yaml 의 expected_code_digest 를 찾지 못해 code_digest 를 대조하지 않았다",
            )
        )
    st = s.store
    if st is not None:
        if "error" in st:
            issues.append((BLOCK, f"런타임 저장소 상태 모름 — {st['error']}"))
        else:
            if st["ticks"] == 0:
                if s.status in ("RUNNING", "PRE-BOOT"):
                    issues.append((WARN, "부팅했지만 아직 소비한 틱이 없다"))
                else:
                    issues.append((BLOCK, "부팅한 세션이 틱을 하나도 소비하지 않았다"))
            for line in st["other_withheld_post_boot"]:
                issues.append((BLOCK, f"stale 이 아닌 보류: {line}"))
            for line in st["field_refused_non_stale"]:
                issues.append((BLOCK, f"stale 이 아닌 필드 거절: {line}"))
            ratio = st["m5_ratio"]
            if ratio is not None and ratio > cfg.stale_refusal_ratio_max:
                level = WARN if s.status in ("RUNNING", "PRE-BOOT") else BLOCK
                suffix = " (진행 중 — 판정은 종료 뒤)" if level == WARN else ""
                issues.append(
                    (
                        level,
                        f"stale 거절(M5 ①) {st['m5_present_value_refused_as_unknown']}"
                        f"/{st['post_boot_consumed_ids']} = {ratio:.3%}"
                        f" > {cfg.stale_refusal_ratio_max:.1%}{suffix}",
                    )
                )
            bands = st["band_observed"]
            if bands is None:
                if r.band_declared:
                    issues.append(
                        (
                            WARN,
                            "부팅 구간을 정할 수 없어 VENUE_BAND_OBSERVED 를 보지 못했다",
                        )
                    )
            else:
                for b in bands:
                    if b["outcome"] != "OBSERVED":
                        issues.append(
                            (
                                BLOCK,
                                f"VENUE_BAND_OBSERVED {b['outcome']} seq {b['seq']}"
                                f" reason={b['reason']} detail={b['detail']}",
                            )
                        )
                    elif str(b["trading_date"]) != s.day:
                        issues.append(
                            (
                                WARN,
                                f"VENUE_BAND_OBSERVED trading_date {b['trading_date']}"
                                f" ≠ 세션 날짜 {s.day} (seq {b['seq']})",
                            )
                        )
                if r.band_declared and not bands:
                    issues.append(
                        (
                            WARN,
                            "band 를 선언한 트리인데 이 부팅 구간에 VENUE_BAND_OBSERVED 행 없음",
                        )
                    )
            issues.extend(_new_risk_halt_issues(st.get("new_risk_halt")))
            issues.extend(_flat_release_issues(st.get("broker_flat_release")))
            issues.extend(_overrun_issues(st["pass_overrun"]))
            issues.extend(_position_context_issues(st.get("position_context")))
            issues.extend(_authority_issues(st["authority"]))
            if (
                s.expected_code_digest
                and st["code_digests"]
                and st["code_digests"] != [s.expected_code_digest]
            ):
                issues.append(
                    (
                        BLOCK,
                        f"런타임 code_digest {','.join(d[:12] for d in st['code_digests'])}"
                        f" ≠ release.yaml {s.expected_code_digest[:12]}",
                    )
                )
    return issues


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def paper_segment_rows(
    cfg: BoardConfig,
    bootproof: Sequence[str],
    report: Mapping[str, Any] | None,
    kinds: Sequence[str],
) -> list[tuple[int, str, dict[str, Any]]] | dict[str, str] | None:
    """상주 paper 세션 부팅 구간의 ``kinds`` 행. 잎이나 기준 seq 를 모르면 ``None``,"""
    if not bootproof or BOOTPROOF_OK not in bootproof[0]:
        return None
    report = report if isinstance(report, Mapping) else {}
    baseline = report.get("baseline_evidence_seq")
    if not isinstance(baseline, int) and len(bootproof) > 2:
        m = _BOOTPROOF_BASELINE_RE.search(bootproof[2])
        baseline = int(m.group("seq")) if m else None
    data_dir = report.get("data_dir")
    if not data_dir and bootproof:
        m = _BOOTPROOF_INSTRUMENT_RE.search(bootproof[0].strip())
        if m:
            data_dir = str(
                cfg.state_dir / cfg.paper_data_subdir / m.group("instrument")
            )
    if not isinstance(baseline, int) or not data_dir:
        return None
    try:
        conn = si._connect_ro(
            Path(data_dir) / si.EVIDENCE_FILE_NAME,
            label="evidence",
            pinned_version=si.PINNED_EVIDENCE_SCHEMA_VERSION,
        )
        try:
            rows = _kind_rows(conn, (BOOT_KIND, *kinds), after_seq=baseline)
            (first_tick,) = conn.execute(
                "SELECT MIN(seq) FROM entries WHERE kind = ? AND seq > ?",
                (HANDLING_STARTED_KIND, baseline),
            ).fetchone()
        finally:
            conn.close()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — sqlite3.Error 등, 상태판은 사유를 보여 준다
        return {"error": f"{type(exc).__name__}: {exc}"}
    boots = [seq for seq, kind, _ in rows if kind == BOOT_KIND]
    hi = boots[1] if len(boots) > 1 else None
    if first_tick is not None and (hi is None or first_tick < hi):
        rows.append((int(first_tick), HANDLING_STARTED_KIND, {}))
    return [row for row in rows if row[1] != BOOT_KIND and (hi is None or row[0] < hi)]


def paper_facts(
    cfg: BoardConfig, date_iso: str, *, proc_root: Path | None
) -> dict[str, Any]:
    """그 날짜의 상주 paper 세션. ``proc_root=None`` 이면 pid 생존을 보지 않는다(지난 날짜)."""
    root = cfg.state_dir / cfg.paper_sessions_subdir
    try:
        candidates = sorted(
            p
            for p in root.iterdir()
            if p.is_dir()
            and (m := _PAPER_DIR_RE.match(p.name))
            and m.group("date") == date_iso
        )
    except OSError:
        candidates = []
    ops = cfg.state_dir / cfg.paper_ops_subdir
    runtime_pid = _read_pid(ops / "paper-session.pid")
    driver_pid = _read_pid(ops / "paper-session.driver.pid")
    facts: dict[str, Any] = {
        "session": None,
        "live_check": proc_root is not None,
        "runtime_alive": proc_root is not None
        and pid_alive(
            runtime_pid, cfg.paper_runtime_cmdline_needle, proc_root=proc_root
        ),
        "driver_alive": proc_root is not None
        and pid_alive(driver_pid, cfg.paper_driver_cmdline_needle, proc_root=proc_root),
        "issues": [],
    }
    if not candidates:
        facts["issues"].append((WARN, f"{date_iso} 상주 paper 세션 디렉터리 없음"))
        return facts
    session = candidates[-1]
    try:
        bootproof = (session / "bootproof.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        bootproof = []
    report = _read_json(session / "report.json")
    facts["session"] = session.name
    facts["bootproof"] = bootproof[0] if bootproof else None
    if isinstance(report, dict):
        facts["report"] = {
            key: report.get(key)
            for key in (
                "verdict",
                "exit_code",
                "stop_reason",
                "started_kst",
                "ended_kst",
                "events_consumed",
                "stale_withheld",
                "stale_ratio",
                "worktree_commit",
            )
        }
        breakdown = report.get("decision_breakdown_delta") or {}
        facts["report"]["outcomes"] = breakdown.get("outcomes")
        facts["report"]["withheld"] = breakdown.get("withheld")
        facts["report"]["flow_halted"] = breakdown.get("flow_halted")
    else:
        facts["report"] = None
    rows = paper_segment_rows(
        cfg, bootproof, report, (PASS_OVERRUN_KIND, SEND_SEALED_KIND, *AUTHORITY_KINDS)
    )
    if isinstance(rows, dict):
        facts["pass_overrun"] = facts["authority"] = rows
        facts["issues"].append(
            (WARN, f"{PASS_OVERRUN_KIND}·권한 행을 읽지 못했다 — {rows['error']}")
        )
    elif rows is None:
        facts["pass_overrun"] = facts["authority"] = None
    else:
        facts["pass_overrun"] = pass_overrun_summary(
            (seq, p) for seq, kind, p in rows if kind == PASS_OVERRUN_KIND
        )
        ticks = [seq for seq, kind, _ in rows if kind == HANDLING_STARTED_KIND]
        sends = [seq for seq, kind, _ in rows if kind == SEND_SEALED_KIND]
        facts["authority"] = authority_summary(
            (row for row in rows if row[1] in AUTHORITY_KINDS),
            first_tick_seq=min(ticks) if ticks else None,
            first_send_seq=min(sends) if sends else None,
        )
        facts["issues"].extend(_overrun_issues(facts["pass_overrun"]))
        facts["issues"].extend(_authority_issues(facts["authority"]))
    if not facts["bootproof"] or BOOTPROOF_OK not in facts["bootproof"]:
        facts["issues"].append(
            (BLOCK, f"boot proof 가 OK 가 아니다: {facts['bootproof']!r}")
        )
    if facts["report"] is not None:
        if facts["report"].get("verdict") != "ok":
            facts["issues"].append(
                (
                    BLOCK,
                    f"paper verdict={facts['report'].get('verdict')} rc={facts['report'].get('exit_code')}",
                )
            )
    elif not facts["live_check"]:
        facts["issues"].append(
            (BLOCK, "지난 날짜인데 report.json 이 없다(세션이 정상 종료되지 않음)")
        )
    elif not (facts["runtime_alive"] and facts["driver_alive"]):
        facts["issues"].append(
            (BLOCK, "report.json 없이 상주 런타임/드라이버가 멈춰 있다")
        )
    return facts


SETTLED_STATUSES = frozenset({"ENDED", "FAILED", "ABORT", "LOST"})


@dataclass(frozen=True)
class TreeCalendar:
    """한 트리가 거래하는 날 — tenant 캘린더에서 읽은 휴장일 집합."""

    version: str
    holidays: frozenset[_dt.date]


def load_tree_calendar(path: Path) -> TreeCalendar:
    """tenant 캘린더의 휴장일을 :mod:`tools.tos_cp3.session_day` 로 읽는다."""
    import yaml

    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise sd.SessionDayError(f"{path}: 최상위가 매핑이 아니다")
    sd.validate_overrides(data, text=text)
    version = data.get("calendar_version")
    if not isinstance(version, str) or not version:
        raise sd.SessionDayError(f"{path}: calendar_version 이 문자열이 아니다")
    try:
        holidays = sd.holidays_of(data)
    except sd.SessionDayError as exc:
        raise sd.SessionDayError(f"{path}: {exc}") from exc
    return TreeCalendar(version=version, holidays=holidays)


def day_clean(session: TenantSession | None, scfg: StreakConfig) -> str:
    """그 세션이 깨끗하게 돌았나 — 깨끗하면 ``""``, 아니면 **왜 아닌지** 한 줄.

    **깨끗한 거래일의 판정 전부가 아니다.** 이것은 러너 로그가 말하는 것(세션 상태와
    런타임 종료 rc)뿐이고, 누적이 세는 «깨끗한 하루» 는 일지의 날짜 행이 정한다
    (:func:`tools.tos_cp3.day_report.tree_day_verdicts`). 일지는 이 함수를
    :func:`day_report.boot_result` 로 부르므로 그 판정은 늘 이것을 **포함한다**.
    """
    if session is None:
        return "세션 디렉터리 없음"
    r = session.runner
    if session.status != "ENDED":
        detail = f": {r.aborts[0]}" if r.aborts else ""
        return f"세션 상태 {session.status}{detail}"
    if r.run_rc not in scfg.clean_run_rcs:
        return f"런타임 종료 rc={r.run_rc} (깨끗은 {sorted(scfg.clean_run_rcs)})"
    return ""


def day_pending(session: TenantSession | None) -> str | None:
    """상태판 날짜를 아직 판정할 수 없는 이유 — 없으면 ``None``."""
    if session is None:
        return "세션 디렉터리 아직 없음"
    if session.status not in SETTLED_STATUSES:
        return f"세션 {session.status}"
    return None


def journal_verdicts(
    tree: StreakTree,
    *,
    cfg: BoardConfig,
    sessions: Mapping[str, TenantSession],
    days: Sequence[_dt.date],
    today: _dt.date,
    leaves: dict[str, LeafFacts] | None = None,
) -> dict[str, DayVerdict]:
    """일지(``sts tos day``)의 날짜 행 판정을 날짜별로 — 깨끗한 하루의 규칙은 거기 있다.

    import 를 함수 안에서 하는 이유는 방향 하나다: ``day_report`` 가 이 모듈을 import
    하므로 머리에서 가져오면 두 모듈이 서로를 import 한다(``flat_release`` 를 따로
    뗀 것과 같은 이유). 여기서는 함께 쓰는 것이 판정 하나뿐이라 모듈을 더 쪼개지 않고
    부르는 자리에서 가져온다.
    """
    from tools.tos_cp3 import day_report

    return dict(
        day_report.tree_day_verdicts(
            cfg=cfg,
            tree=tree,
            sessions=sessions,
            days=days,
            today=today,
            leaves=leaves,
        )
    )


def _streak_day_reason(verdict: DayVerdict | None) -> str:
    """일지의 판정 한 날 → 누적이 적을 말. 깨끗한 날이면 ``""``."""
    if verdict is None:
        return STREAK_ROW_MISSING
    if verdict.clean is True:
        return ""
    return verdict.reason or STREAK_NOT_CLEAN


def tree_streak(
    tree: StreakTree,
    *,
    sessions: Mapping[tuple[str, str], TenantSession],
    day: _dt.date,
    today: _dt.date,
    cfg: BoardConfig,
    leaves: dict[str, LeafFacts] | None = None,
) -> dict[str, Any]:
    """한 트리의 «창 안에서 깨끗한 거래일이 몇 날인가» — **누적**.

    깨끗한 하루의 조건을 이 함수가 다시 적지 않는다. 창 안의 거래일을 한 번에
    :func:`journal_verdicts` 에 넘겨 일지의 판정을 받고, 여기서는 그것을 **세기만**
    한다(2026-12-06 운영자 결정 — 판과 일지가 한 날을 다르게 말하지 않게). 일지를
    읽지 못하면 수를 내지 않고 ``error`` 한 줄을 남긴다.
    """
    # SAFETY: 깨끗한 하루의 조건을 여기서 다시 적지 않고 일지의 판정을 받아 세기만 한다 — 판과 일지가 한 날을 다르게 말하지 않게(2026-12-06 운영자 결정)
    scfg = cfg.clean_streak
    out: dict[str, Any] = {
        "label": tree.label,
        "target_days": scfg.target_days,
        "window_days": scfg.window_days,
        "calendar": str(tree.calendar_yaml),
        "calendar_version": None,
        "days": 0,
        "met": False,
        "start": None,
        "pending": None,
        "broke_on": None,
        "broke_reason": None,
        "window_start": None,
        "error": None,
    }
    try:
        calendar = load_tree_calendar(tree.calendar_yaml)
    except (OSError, sd.SessionDayError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    out["calendar_version"] = calendar.version
    walk = [day - _dt.timedelta(days=i) for i in range(scfg.window_days)]
    trading = sorted(d for d in walk if sd.is_trading_day(d, calendar.holidays))
    try:
        verdicts = journal_verdicts(
            tree,
            cfg=cfg,
            sessions={key[0]: s for key, s in sessions.items() if key[1] == tree.label},
            days=trading,
            today=today,
            leaves=leaves,
        )
    # SAFETY: 일지를 읽지 못한 트리를 옛 규칙으로 되돌려 세면 그 날 판이 조용히 더 큰 수를 말한다 — 읽지 못한 것은 수가 아니라 오류다
    except Exception as exc:  # noqa: BLE001 — 사유는 그대로 판에 싣는다
        out["error"] = f"일지를 읽지 못했다 — {type(exc).__name__}: {exc}"
        return out
    clean = 0
    start: _dt.date | None = None
    walked: _dt.date | None = None
    cursor = day
    # SAFETY: 연도 커버리지 거부는 2026-11-20 에 없어졌다(운영자 지시 — 「캘린더 관리가
    # 리스크가 안 되어도 돼」 · #1147 이 생산자에서 먼저 걷었다). 달력은 아는 휴장일만
    # 담고, 적히지 않은 평일은 어느 해든 거래일이므로 이 walk 은 해를 넘어가도 멈추지
    # 않는다. 그 전에는 2027-01-01 부터 누적 절이 오류만 찍었다.
    for _ in range(scfg.window_days):
        walked = cursor
        if sd.is_trading_day(cursor, calendar.holidays):
            session = sessions.get((cursor.strftime("%Y%m%d"), tree.label))
            pending = day_pending(session) if cursor == day == today else None
            if pending is not None:
                out["pending"] = pending
            else:
                why = _streak_day_reason(verdicts.get(cursor.isoformat()))
                if why:
                    if out["broke_on"] is None:
                        out["broke_on"] = cursor.isoformat()
                        out["broke_reason"] = why
                else:
                    clean += 1
                    start = cursor
                    if clean >= scfg.target_days:
                        break
        cursor -= _dt.timedelta(days=1)
    out["days"] = clean
    out["met"] = clean >= scfg.target_days
    out["start"] = start.isoformat() if start else None
    out["window_start"] = walked.isoformat() if walked else None
    return out


def _session_dirs(cfg: BoardConfig) -> list[Path]:
    root = cfg.state_dir / cfg.tenant_sessions_subdir
    try:
        return sorted(
            p for p in root.iterdir() if p.is_dir() and _SESSION_DIR_RE.match(p.name)
        )
    except OSError:
        return []


def cron_lines(cfg: BoardConfig, date_iso: str) -> dict[str, str]:
    """크론 래퍼 로그마다 그 날짜의 마지막 줄."""
    out: dict[str, str] = {}
    for path in sorted(cfg.state_dir.glob(cfg.tenant_cron_log_glob)):
        try:
            lines = [
                ln
                for ln in path.read_text(encoding="utf-8").splitlines()
                if ln.startswith(date_iso)
            ]
        except OSError:
            continue
        if lines:
            out[path.name] = lines[-1]
    return out


@dataclass(frozen=True)
class AccountRiskPaths:
    """계좌 위험 판정이 읽을 네 자리. ``None`` 은 **그 모듈의 기본값**이다.

    상태판은 경로를 스스로 고르지 않는다 — 네 자리 모두 ``sts tos account-risk
    verdict`` 와 같은 규약으로 풀리고(설정 · tenant 트리 · 봉 뿌리 · 계약 규격),
    봉 뿌리는 거기서도 ``$TOS_OPERATOR_PROJECTION_DIR`` 이다. 상태 뿌리만 여기
    없다: 그것은 상태판 설정(``BoardConfig.state_dir``)이 이미 말한다.
    """

    config_path: Path | None = None
    config_dir: Path | None = None
    bars_dir: Path | None = None
    execution_config: Path | None = None


def account_risk_block(
    cfg: BoardConfig,
    *,
    paths: AccountRiskPaths,
    now: _dt.datetime,
    tenants: Iterable[str | None] = (),
) -> dict[str, Any]:
    """계좌마다의 지금 판정 — ``account-risk verdict --json`` 의 문서를 **그대로**.

    상태판은 계좌 위험을 스스로 세지 않는다. 설정에서 별칭을 읽고 계좌마다
    :func:`tools.tos_cp3.account_risk_records.evaluate` 를 한 번 부른 뒤 그
    ``verdict_document`` 를 싣는다 — CLI · 내보내기 · API · 화면의 수가 한 자리에서
    나오게(지시 §5). ``tenants`` 는 그 날 돈 tenant 들이고, 어느 계좌도 자기 목록에
    담지 않은 것이 «계좌 위험 미설정» 이다.

    **판정 시각은 늘 지금**이다(``--at`` 없는 ``verdict`` 와 같다). 그래서 지난 날짜의
    상태판에도 오늘의 판정이 실리고, 어느 날의 판정인지는 줄마다의 ``evaluated_day`` ·
    ``evaluated_at`` 이 말한다 — 지난 날을 그 날의 봉으로 다시 내는 길은 ``verdict
    --at`` 하나뿐이다.

    수입을 함수 안에서 늦게 한다: 계좌 위험 쪽 모듈이 모두 이 모듈을 import 하므로
    (``BoardConfig`` · ``KST``) 위에서 가져오면 순환한다. ``evaluate`` 자신이 사실
    수집 모듈을 같은 이유로 늦게 가져온다.
    """
    from tools.tos_cp3 import account_risk_config as arc

    config_dir = (
        arc.DEFAULT_TENANT_CONFIG_DIR if paths.config_dir is None else paths.config_dir
    )
    load = arc.load(paths.config_path, tenant_config_dir=config_dir)
    if load.unreadable:
        # SAFETY: 읽지 못한 설정을 «계좌 없음» 으로 그리면 한도 없는 허용과 구별되지 않는다 — 설계 §4.1 은 그때 모든 계좌가 UNKNOWN 이다
        return {"error": load.unreadable, "accounts": [], "unconfigured_tenants": []}
    claimed = {t for limits in load.accounts.values() for t in limits.tenants}
    return {
        "error": None,
        "accounts": [
            _account_risk_row(
                alias,
                cfg=cfg,
                paths=paths,
                config_dir=config_dir,
                now=now,
                load=load,
            )
            for alias in sorted(load.accounts)
        ],
        "unconfigured_tenants": sorted({t for t in tenants if t and t not in claimed}),
    }


def _account_risk_row(
    alias: str,
    *,
    cfg: BoardConfig,
    paths: AccountRiskPaths,
    config_dir: Path,
    now: _dt.datetime,
    load: account_risk_config.ConfigLoad,
) -> dict[str, Any]:
    """계좌 하나의 판정 문서. 무엇이 나든 **그 계좌만** ``UNKNOWN`` 이 된다."""
    from tools.tos_cp3 import account_risk as ar
    from tools.tos_cp3 import account_risk_records as arr

    try:
        facts, judged, found = arr.evaluate(
            alias,
            evaluated_at=now,
            state_dir=cfg.state_dir,
            config_dir=config_dir,
            bars_dir=paths.bars_dir,
            cfg=cfg,
            config_path=paths.config_path,
            execution_config=paths.execution_config,
        )
    # SAFETY: 한 계좌의 예외가 올라가면 상태판과 내보내기가 통째로 멎고, 그 침묵은 화면에서 «한도 안» 과 구별되지 않는다
    except Exception as exc:
        failed = ar.AccountFacts(
            alias=alias,
            resolution=load.resolve(alias),
            evaluated_day=now.date(),
            evaluated_at=now.time(),
            day_closed=False,
            incompleteness=(
                ar.Incompleteness(
                    reason=ar.COLLECT_FAILED, detail=f"{type(exc).__name__}: {exc}"
                ),
            ),
        )
        document = arr.verdict_document(
            ar.verdict(failed), failed, arr.RecordsRead(path="")
        )
        # SAFETY: 재지 못한 수를 0 으로 실으면 «고점 0 · 연속 손실 0 · 기록 0줄» 이 측정한 값처럼 읽힌다 — 문서 모양은 그대로 두고 값만 비운다
        document["numbers"] = dict.fromkeys(document["numbers"])
        document["measurement_gaps"] = None
        document["records"] = {**document["records"], "count": None, "faults": None}
        return document
    return arr.verdict_document(judged, facts, found)


def build_board(
    cfg: BoardConfig,
    *,
    day: _dt.date,
    today: _dt.date,
    proc_root: Path = Path("/proc"),
    account_risk: AccountRiskPaths | None = None,
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    """상태판 문서. pid 생존은 ``day == today`` 일 때만 본다 — 지난 날짜의 pid 는 의미가 없다.

    ``account_risk`` 를 주지 않으면 계좌 위험을 **재지 않는다**(그 칸이 ``null``) —
    계좌마다 그 tenant 의 잎을 다시 읽는 일이므로, 그것을 부르는 자리(``run`` ·
    ``export-status``)가 경로를 쥐고 들어온다. ``now`` 는 ``day`` · ``today`` 와 같은
    손잡이다: 계좌 판정은 **지금**의 것이라 날짜가 아니라 시각까지 필요하다.
    """
    now = _dt.datetime.now(KST) if now is None else now
    live_root: Path | None = proc_root if day == today else None
    day_key = day.strftime("%Y%m%d")
    date_iso = day.isoformat()
    leaves: dict[str, LeafFacts] = {}
    dirs = _session_dirs(cfg)
    on_day = [
        read_tenant_session(p, leaves=leaves, cfg=cfg, proc_root=live_root)
        for p in dirs
        if _SESSION_DIR_RE.match(p.name).group("day") == day_key  # type: ignore[union-attr]
    ]
    history_days = sorted(
        {
            _SESSION_DIR_RE.match(p.name).group("day")  # type: ignore[union-attr]
            for p in dirs
        }
        - {day_key},
    )
    earlier = [d for d in history_days if d < day_key]
    keep = cfg.history_days - 1
    history_days = earlier[-keep:] if keep > 0 else []
    history = [
        read_tenant_session(p, leaves=leaves, cfg=cfg, proc_root=None)
        for p in dirs
        if _SESSION_DIR_RE.match(p.name).group("day") in history_days  # type: ignore[union-attr]
    ]
    paper = paper_facts(cfg, date_iso, proc_root=live_root)
    scfg = cfg.clean_streak
    by_key: dict[tuple[str, str], TenantSession] = {
        (s.day, s.label): s for s in history + on_day
    }
    window = {
        (day - _dt.timedelta(days=i)).strftime("%Y%m%d")
        for i in range(scfg.window_days)
    }
    for p in dirs:
        m = _SESSION_DIR_RE.match(p.name)
        assert m is not None
        key = (m.group("day"), m.group("label"))
        if key in by_key or key[0] not in window:
            continue
        by_key[key] = read_tenant_session(
            p, leaves=leaves, cfg=cfg, proc_root=None, with_store=False
        )
    streak = [
        tree_streak(tree, sessions=by_key, day=day, today=today, cfg=cfg, leaves=leaves)
        for tree in scfg.trees
    ]
    issues: list[tuple[str, str, str]] = []
    if not on_day:
        issues.append((WARN, "tenant", f"{date_iso} CP-3 tenant 세션 디렉터리 없음"))
    for s in on_day:
        issues.extend((level, s.name, text) for level, text in s.issues)
    issues.extend((level, "paper", text) for level, text in paper["issues"])
    for t in streak:
        if t["error"]:
            issues.append(
                (
                    WARN,
                    f"streak/{t['label']}",
                    f"깨끗한 거래일을 셀 수 없다 — {t['error']}",
                )
            )
    return {
        "date": date_iso,
        "state_dir": str(cfg.state_dir),
        "generated_kst": now.isoformat(timespec="seconds"),
        "tenant_sessions": [_session_json(s) for s in on_day],
        "cron": cron_lines(cfg, date_iso),
        "paper": paper,
        # 계좌마다의 지금 판정, 또는 재지 않았으면 ``null``. 그 날 돈 tenant 를 함께
        # 넘긴다 — 어느 계좌도 담지 않은 tenant 가 «계좌 위험 미설정» 이다.
        "account_risk": (
            None
            if account_risk is None
            else account_risk_block(
                cfg,
                paths=account_risk,
                now=now,
                tenants=[s.runner.tree_id for s in on_day],
            )
        ),
        "history": [
            _history_row(s)
            for s in sorted(history + on_day, key=lambda s: (s.day, s.label))
        ],
        "clean_streak": streak,
        "issues": [
            {"level": lv, "where": where, "text": text} for lv, where, text in issues
        ],
    }


def _session_json(s: TenantSession) -> dict[str, Any]:
    r = s.runner
    return {
        "name": s.name,
        "label": s.label,
        "day": s.day,
        "status": s.status,
        "run_alive": s.run_alive,
        "producer_alive": s.producer_alive,
        "instrument": r.instrument,
        "market": r.market,
        "tree_id": r.tree_id,
        "direction": r.direction,
        "repo_commit": r.repo_commit,
        "activation": r.activation,
        "expected_code_digest": s.expected_code_digest,
        "band_declared": r.band_declared,
        "band_line_ok": r.band_line_ok,
        "band_digest": r.band_digest,
        "started": r.first_ts,
        "boot_at": r.boot_at,
        "stop_at": r.stop_at,
        "end_at": r.end_at,
        "run_rc": r.run_rc,
        "producer_rc": r.producer_rc,
        "aborts": r.aborts,
        "producer": s.producer,
        "store": s.store,
        "issues": [{"level": lv, "text": t} for lv, t in s.issues],
    }


def _history_row(s: TenantSession) -> dict[str, Any]:
    st = s.store or {}
    return {
        "day": s.day,
        "label": s.label,
        "status": s.status,
        "run_rc": s.runner.run_rc,
        "ticks": st.get("ticks"),
        "stale": st.get("m5_present_value_refused_as_unknown"),
        "other_withheld": len(st.get("other_withheld_post_boot") or []),
        "band": None if st.get("band_observed") is None else len(st["band_observed"]),
        "overrun": (st.get("pass_overrun") or {}).get("rows"),
        "witness_lost": (st.get("authority") or {}).get("witness_lost"),
        "witness_lost_mid_session": (st.get("authority") or {}).get(
            "witness_lost_mid_session"
        ),
        "store_error": st.get("error"),
        "blocks": sum(1 for lv, _ in s.issues if lv == BLOCK),
    }


def _fmt_counts(counts: Mapping[str, Any] | None) -> str:
    if not counts:
        return "없음"
    return " · ".join(f"{k} {v}" for k, v in counts.items())


def _fmt_clock_offset(clock: Mapping[str, Any]) -> str:
    """부호 있는 오프셋과 그 파일의 한도 — 양수면 호스트 시계가 서버보다 앞선다."""
    offset = clock["offset_ms"]
    measured = (
        f"{offset:+d}ms" if isinstance(offset, int) else CLOCK_OFFSET_NOT_MEASURED
    )
    return f"로컬−서버 {measured} (한도 ±{clock['warn_abs_offset_ms']}ms)"


def _fmt_clock(clock: Mapping[str, Any]) -> str:
    """tenant 줄의 시계 점검 — 판정 · 오프셋 · 물어본 서버 수, 있으면 사유."""
    reason = f" · {clock['reason']}" if clock["reason"] else ""
    return (
        f"{CLOCK_LABEL}: {clock['outcome']} · {_fmt_clock_offset(clock)}"
        f" · 서버 {clock['servers_answered']}/{clock['servers_asked']}{reason}"
    )


def _fmt_flow_halts(store: Mapping[str, Any], market: str | None) -> str:
    """흐름 정지 사유 분포. 4단계 UNKNOWN 은 떼어 이름을 붙인다 — 선물은 결정 전용, 그 밖은 standing 거절 사유별."""
    counts = dict(store["flow_halts"])
    step4 = store.get("flow_halts_independent_approval_unknown") or 0
    if not step4:
        return _fmt_counts(counts)
    if market == DECISION_ONLY_MARKET:
        labels = {STEP4_UNKNOWN_EXPECTED_LABEL: step4}
    else:
        labels = {
            STEP4_UNKNOWN_STANDING_LABEL.format(reason=reason): n
            for reason, n in (
                store.get("flow_halts_independent_approval_standing") or {}
            ).items()
        }
    if not labels:
        return _fmt_counts(counts)
    rest = counts.get(STAGE_UNKNOWN_HALT_REASON, 0) - sum(labels.values())
    if rest > 0:
        counts[STAGE_UNKNOWN_HALT_REASON] = rest
    else:
        counts.pop(STAGE_UNKNOWN_HALT_REASON, None)
    counts.update(labels)
    return _fmt_counts(counts)


def _fmt_exit_eval(block: Mapping[str, Any]) -> str:
    """봉마다 «청산 평가 가능 여부» 한 줄 — 사유 코드는 원문 그대로 붙인다."""
    parts = [f"가능 {block['possible']}"]
    if block["impossible"]:
        parts.append(
            f"포지션 값 없음 {block['impossible']}"
            f"({_fmt_counts(block['impossible_by_reason'])})"
            " → 손절 · 목표 평가 불가"
        )
    if block["unrecorded"]:
        parts.append(f"사유 행 없음 {block['unrecorded']}({NOT_IN_EVIDENCE})")
    return f"{EXIT_EVAL_LABEL}({block['bars']}봉): " + " · ".join(parts)


def _fmt_risk_proof(block: Mapping[str, Any]) -> str:
    """위험 단계에서 멎은 청산 — ``STAGE_UNKNOWN`` 옆에 그 봉의 보유 증명 상태."""
    parts = []
    if block["by_proof_status"]:
        parts.append(f"보유 증명 {_fmt_counts(block['by_proof_status'])}")
    if block["without_close_effect"]:
        parts.append(
            f"청산 아님({CLOSE_EFFECT_KEY} 없음) {block['without_close_effect']}"
        )
    return f"위험 단계 {STAGE_UNKNOWN_HALT_REASON} {block['bars']}봉 · " + " · ".join(
        parts
    )


def _fmt_flat_release(block: Mapping[str, Any]) -> str:
    """그 세션 날짜의 잔고 평탄 해제 한 줄 — 해제는 체결 증명이 아니라는 말을 달고.

    사유별 수는 :func:`_fmt_counts` 로 적지 않는다. 이 사유는 코드가 아니라 원장이
    쓴 문장이고, 그 문장이 수로 끝나면(«… at seq 42») 붙인 수가 문장의 일부로 읽힌다.
    """
    parts = [f"해제 {block['released']}건"]
    if block["refused"]:
        reasons = " · ".join(
            f"«{reason}» {count}건"
            for reason, count in block["refused_by_reason"].items()
        )
        parts.append(f"원장 거부로 아직 안 풀림 {block['refused']}건({reasons})")
    body = " · ".join(parts)
    return f"{FLAT_RELEASE_LABEL}: {body} — {flat_release.FLAT_RELEASE_NOTE}"


def _fmt_account_reason(reason: Mapping[str, Any]) -> str:
    """사유 하나 — 코드와, 있으면 측정값·한도. ``detail`` 은 적지 않는다.

    불완전 사유의 ``detail`` 은 잎 경로 · 예외 메시지 같은 자유 텍스트라 한 줄에
    전부 적으면 상태판이 그 문장들로 덮인다. 전문은 ``sts tos account-risk verdict``
    와 ``/tos`` 의 패널에 그대로 있다.
    """
    parts = [str(reason.get("code"))]
    if reason.get("measured") is not None:
        parts.append(f"측정 {reason['measured']}")
    if reason.get("limit") is not None:
        parts.append(f"한도 {reason['limit']}")
    return " ".join(parts)


def _fmt_account_risk(row: Mapping[str, Any]) -> str:
    """계좌 하나를 한 줄로 — 판정 · 기준 · 사유 · 수치 · 기록.

    수를 하나도 새로 세지 않는다: 전부 ``verdict_document`` 가 낸 값 그대로다.
    ``COLLECT_FAILED`` 가 있으면 **아무 것도 재지 못한 줄**이라 수치 칸은 전부
    «알 수 없음» 이다 — 그 줄의 ``null`` 은 «열린 lot 이 없다» 와 다른 사실이다.
    """
    from tools.tos_cp3 import account_risk as ar

    numbers = row.get("numbers") or {}
    parts = [
        f"판정 {row.get('evaluated_day')} {row.get('evaluated_at')} KST",
        f"기준 {row.get('pnl_basis') or '없음'}",
    ]
    parts += [f"한도 {_fmt_account_reason(r)}" for r in row.get("limit_reasons") or []]
    flags = list(row.get("incompleteness_reasons") or [])
    if flags:
        head = " · ".join(
            _fmt_account_reason(r) for r in flags[:ACCOUNT_RISK_REASON_HEAD]
        )
        rest = len(flags) - ACCOUNT_RISK_REASON_HEAD
        parts.append(f"불완전 {head}" + (f" (그 밖 {rest}건)" if rest > 0 else ""))
    unmeasured = any(f.get("code") == ar.COLLECT_FAILED for f in flags)
    gaps = row.get("measurement_gaps")
    records = row.get("records") or {}
    faults = records.get("faults")
    parts += [
        f"일 손실 {_fmt_cell(numbers.get('daily_loss_path_max_krw'), unmeasured)}",
        f"낙폭 {_fmt_cell(numbers.get('drawdown_path_max_krw'), unmeasured)}",
        f"고점 {_fmt_cell(numbers.get('peak_krw'), unmeasured)}",
        f"연속 손실 {_fmt_cell(numbers.get('consecutive_losses'), unmeasured)}",
        "가장 오래된 lot "
        f"{_fmt_cell(numbers.get('oldest_open_lot_holding_days'), unmeasured, unit=' 거래일')}",
        f"MDD 해제 {_fmt_cell(numbers.get('mdd_release_count'), unmeasured, unit='회')}",
        f"측정 공백 {_fmt_cell(None if gaps is None else len(gaps), unmeasured, unit='건')}",
        f"기록 {_fmt_cell(records.get('count'), unmeasured, unit='줄')}"
        + ("" if faults is None else f"(읽지 못한 줄 {len(faults)})"),
    ]
    return f"  {row.get('account_alias')}  [{row.get('state')}] " + " · ".join(parts)


def _fmt_cell(value: Any, unmeasured: bool, *, unit: str = "") -> str:
    """수치 칸 하나 — 세 가지가 다 다르다: 0 · «없음» · «알 수 없음».

    재지 못한 줄(``COLLECT_FAILED``)은 «알 수 없음» 이고, 재서 없는 값(열린 lot 이
    없다 · 봉이 없어 금액을 못 낸다)은 «없음» 이다. 둘 중 어느 것도 0 으로 적지
    않는다 — 0 은 «재 보니 그만큼이다» 라는 뜻이고 화면에서 «한도 안» 으로 읽힌다.
    """
    if unmeasured:
        return ACCOUNT_RISK_NOT_MEASURED
    return "없음" if value is None else f"{value}{unit}"


def _short(value: str | None, n: int = 12) -> str:
    return value[:n] if value else "—"


def render_text(board: Mapping[str, Any]) -> str:
    out: list[str] = []
    add = out.append
    blocks = [i for i in board["issues"] if i["level"] == BLOCK]
    warns = [i for i in board["issues"] if i["level"] == WARN]
    add(f"TOS 상태판 — {board['date']} (KST) · 읽기 전용 · {board['state_dir']}")
    verdict = "막힘 있음" if blocks else ("확인 필요" if warns else "이상 없음")
    add(
        f"판정: {verdict} (막힘 {len(blocks)} · 확인 {len(warns)}) · 생성 {board['generated_kst']}"
    )
    account_risk = board.get("account_risk")
    if account_risk is not None:
        add("")
        add(f"■ {ACCOUNT_RISK_LABEL} ({ACCOUNT_RISK_STAGE_NOTE})")
        # 판정은 늘 **지금**의 것이다. 지난 날짜를 그리는 판에서는 그 날의 판정으로
        # 읽히므로(그 날 «허용» 이었다는 뜻이 된다) 어느 순간의 것인지 적는다.
        judged = sorted(
            {
                str(row["evaluated_day"])
                for row in account_risk["accounts"]
                if row.get("evaluated_day")
                and str(row["evaluated_day"]) != board["date"]
            }
        )
        if judged:
            add(
                f"  아래 판정은 지금 {' · '.join(judged)} 의 것이다 — "
                f"이 판이 그리는 {board['date']} 의 것이 아니다"
            )
        if account_risk["error"]:
            # 별칭은 설정이 말한다 — 그것을 읽지 못했으면 어느 계좌를 적을 수도 없다.
            add(
                f"  설정을 읽지 못해 모든 계좌가 UNKNOWN 이다 — {account_risk['error']}"
            )
        for row in account_risk["accounts"]:
            add(_fmt_account_risk(row))
        if account_risk["unconfigured_tenants"]:
            tenants = " · ".join(account_risk["unconfigured_tenants"])
            add(f"  {ACCOUNT_RISK_NOT_CONFIGURED} — {tenants}")
        if account_risk["accounts"]:
            add("  사유 전문: sts tos account-risk verdict --account <별칭>")
    add("")
    add("■ CP-3 tenant 세션")
    if not board["tenant_sessions"]:
        add("  (없음)")
    for s in board["tenant_sessions"]:
        alive = " · 런타임 살아 있음" if s["run_alive"] else ""
        add(
            f"  {s['name']}  {s['direction'] or '?'} {s['instrument'] or '?'}  [{s['status']}]{alive}"
        )
        add(
            f"    시작 {_hhmmss(s['started'])} · 부팅 {_hhmmss(s['boot_at'])} · 정지 {_hhmmss(s['stop_at'])}"
            f" · 종료 {_hhmmss(s['end_at'])} (run rc={s['run_rc']}, producer rc={s['producer_rc']})"
        )
        st = s["store"] or {}
        code = ",".join(_short(d) for d in st.get("code_digests") or []) or "—"
        match = ""
        if st.get("code_digests") and s["expected_code_digest"]:
            match = (
                " = release.yaml"
                if st["code_digests"] == [s["expected_code_digest"]]
                else " ≠ release.yaml"
            )
        add(
            f"    rev {_short(s['repo_commit'])} · tree {s['tree_id'] or '—'} · {s['activation'] or 'activation —'}"
            f" · code_digest {code}{match}"
        )
        if "error" in st:
            add(f"    저장소: 상태 모름 — {st['error']}")
        elif st:
            add(
                f"    틱 {st['ticks']} (post-boot {st['post_boot_ticks']}) · 결정 {_fmt_counts(st['outcomes'])}"
            )
            add(f"    보류 사유: {_fmt_counts(st['withheld_by_reason'])}")
            add(
                f"    흐름 정지: {_fmt_flow_halts(st, s['market'])}"
                f" · capacity_denied {st['capacity_denied']} · handed_off {st['handed_off']}"
            )
            ratio = st["m5_ratio"]
            add(
                f"    stale 거절(M5 ①: 값 있는 UNKNOWN) {st['m5_present_value_refused_as_unknown']}"
                f"/{st['post_boot_consumed_ids']} ({'—' if ratio is None else f'{ratio:.3%}'})"
                f" · TIME_NOT_ADMITTED 보류(post-boot) {st['stale_withheld_post_boot']}"
                f" · 그 밖의 보류 {len(st['other_withheld_post_boot'])}"
                f" · UNKNOWN 원인 {_fmt_counts({k: v.get('post_boot') for k, v in st['m5_unknown_field_causes'].items()})}"
            )
            age = st["field_refused_max_age_ms"]
            add(
                f"    MARKETFEED_FIELD_REFUSED {st['field_refused_rows']}행"
                f" ({_fmt_counts(st['field_refused_by_reason'])}{'' if age is None else f' · 최대 age {age}ms'})"
            )
            if st["band_observed"] is None:
                add("    VENUE_BAND_OBSERVED: 부팅 구간을 정할 수 없어 보지 못함")
            elif st["band_observed"]:
                for b in st["band_observed"]:
                    if b["outcome"] == "OBSERVED":
                        add(
                            f"    VENUE_BAND_OBSERVED OBSERVED {b['trading_date']} basis {b['basis']}"
                            f" [{b['price_min']}, {b['price_max']}] narrowed={b['narrowed_intraday']}"
                        )
                    else:
                        add(
                            f"    VENUE_BAND_OBSERVED {b['outcome']} reason={b['reason']}"
                            f" detail={b['detail']} (seq {b['seq']})"
                        )
            elif s["band_declared"] is False:
                add("    VENUE_BAND_OBSERVED 0행 (이 트리는 band 를 끔)")
            else:
                add("    VENUE_BAND_OBSERVED 0행")
            if st.get("new_risk_halt"):
                add(f"    {_fmt_new_risk_halt(st['new_risk_halt'])}")
            if st.get("exit_evaluability"):
                add(f"    {_fmt_exit_eval(st['exit_evaluability'])}")
            if st.get("risk_stage_proof"):
                add(f"    {_fmt_risk_proof(st['risk_stage_proof'])}")
            if st.get("broker_flat_release"):
                add(f"    {_fmt_flat_release(st['broker_flat_release'])}")
            add(f"    {_fmt_overrun(st['pass_overrun'])}")
            add(f"    {_fmt_authority(st['authority'])}")
        else:
            add("    저장소: 부팅 전이라 읽지 않음")
        band = "있음 " + _short(s["band_digest"]) if s["band_line_ok"] else "없음"
        p = s["producer"]
        lat = p["latency_ms"]
        lat_txt = " · ".join(
            f"{k} {v}ms" for k, v in lat.items() if k.startswith("p") and v is not None
        )
        c = p.get("counters") or {}
        counters = (
            f"published {c.get('published')} · fetch_error {c.get('fetch_error')} · produce_error {c.get('produce_error')}"
            f" · skipped_behind {c.get('skipped_behind')} · late_completed {c.get('late_completed')}"
            if c
            else "summary 아직 없음"
        )
        add(
            f"    생산자: journal {p['journal_rows']}줄 · 지연(as_of−분마감) {lat_txt or '—'} · 최대 {lat['max']}ms · band 줄 {band}"
        )
        add(f"    생산자 카운터: {counters}")
        clock = p.get("clock_check")
        if clock:
            add(f"    {_fmt_clock(clock)}")
    if board["cron"]:
        add("  크론 마지막 줄:")
        for name, line in board["cron"].items():
            add(f"    {name}: {line}")
    add("")
    add("■ 상주 paper")
    paper = board["paper"]
    alive = (
        f"런타임 {'살아 있음' if paper['runtime_alive'] else '없음'}"
        f" · 드라이버 {'살아 있음' if paper['driver_alive'] else '없음'}"
        if paper["live_check"]
        else "지난 날짜 — 프로세스 생존은 보지 않음"
    )
    add(f"  {paper['session'] or '(오늘 세션 없음)'} · {alive}")
    if paper.get("session"):
        add(f"    {paper.get('bootproof') or 'bootproof 없음'}")
        rep = paper.get("report")
        if rep:
            add(
                f"    verdict {rep['verdict']} rc={rep['exit_code']} stop={rep['stop_reason']}"
                f" · 소비 {rep['events_consumed']} · stale 보류 {rep['stale_withheld']} ({rep['stale_ratio']})"
            )
            add(
                f"    결정 {_fmt_counts(rep.get('outcomes'))} · 보류 {_fmt_counts(rep.get('withheld'))}"
            )
            add(f"    흐름 정지 {_fmt_counts(rep.get('flow_halted'))}")
        else:
            add("    report.json 아직 없음(세션 진행 중이면 정상)")
        po = paper.get("pass_overrun")
        if po is None:
            add(f"    {PASS_OVERRUN_KIND}: 잎·기준 seq 를 몰라 보지 못함")
        elif "error" in po:
            add(f"    {PASS_OVERRUN_KIND}: 읽지 못함 — {po['error']}")
        else:
            add(f"    {_fmt_overrun(po)}")
        pa = paper.get("authority")
        if pa is None:
            add("    권한 행: 잎·기준 seq 를 몰라 보지 못함")
        elif "error" in pa:
            add(f"    권한 행: 읽지 못함 — {pa['error']}")
        else:
            add(f"    {_fmt_authority(pa)}")
    add("")
    if board["history"]:
        label_w = max(10, *(len(h["label"]) for h in board["history"]))
        add("■ 최근 세션(날짜별)")
        add(
            "  날짜      세션" + " " * (label_w - 2) + "상태        rc   틱"
            "   stale 기타 band 초과 상실/장중 막힘"
        )
        for h in board["history"]:
            err = " 저장소모름" if h["store_error"] else ""
            lost = (
                "None"
                if h["witness_lost"] is None
                else f"{h['witness_lost']}/{h['witness_lost_mid_session']}"
            )
            add(
                f"  {h['day']}  {h['label']:<{label_w}}  {h['status']:<10}"
                f"  {str(h['run_rc']):>3}"
                f"  {str(h['ticks']):>4}  {str(h['stale']):>4}  {h['other_withheld']:>3}  {str(h['band']):>3}  {str(h['overrun']):>3}  {lost:>9}"
                f"  {h['blocks']:>3}{err}"
            )
        add("")
    streak = board.get("clean_streak") or []
    if streak:
        add(
            f"■ 깨끗한 거래일 누적 (창 {streak[0]['window_days']}일 · 목표"
            f" {streak[0]['target_days']} 거래일 · 끝난 거래일만 · 연속 아님"
            " · 판정에는 넣지 않는다)"
        )
        for t in streak:
            line = f"  {t['label']:<10} {t['days']}/{t['target_days']}"
            line += " ✔ 목표 충족" if t["met"] else ""
            if t["start"]:
                line += f" · 가장 오래된 깨끗한 날 {t['start']}"
            add(line)
            if t["window_start"]:
                add(f"    센 창 {t['window_start']} ~ {board['date']}")
            if t["pending"]:
                add(f"    {board['date']} 보류 — {t['pending']}")
            if t["broke_on"]:
                add(
                    f"    마지막 깨진 거래일 {t['broke_on']} — {t['broke_reason']}"
                    " (누적을 지우지 않는다)"
                )
            if t["error"]:
                add(f"    셀 수 없다 — {t['error']}")
            add(f"    캘린더 {t['calendar']} ({t['calendar_version'] or '모름'})")
        add("")
    add("■ 막힌 것 / 확인할 것")
    if not board["issues"]:
        add("  없음")
    for i in board["issues"]:
        add(f"  [{i['level']}] {i['where']}: {i['text']}")
    return "\n".join(out) + "\n"


def today_kst() -> _dt.date:
    return _dt.datetime.now(KST).date()


def run(
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    state_dir: str | None = None,
    date: str | None = None,
    as_json: bool = False,
    proc_root: Path = Path("/proc"),
) -> tuple[str, int]:
    """(출력, 종료코드). 막힘이 있으면 1, 없으면 0.

    **계좌 위험은 이 종료 코드를 움직이지 않는다.** 이 판의 «막힘» 은 「그 세션의
    실행을 믿을 수 없다」 는 뜻이다(:func:`tenant_issues` — ABORT · 부팅 실패 · 사라진
    런타임 · 비정상 rc · 읽지 못한 저장소 · digest 불일치). ``NEW_RISK_DENIED`` 는 그
    종류가 아니다: 1단계는 세션에 아무것도 적용하지 않으므로 그 계좌의 세션들은 그대로
    돌고 있고, 그것을 막힘으로 세면 판정 줄과 띠의 색 · 내보내기의 ``blocked`` 수가
    「돌지 못했다」 를 가리킨다. 계좌 하나의 판정을 종료 코드로 받아야 하는 자리에는
    ``sts tos account-risk verdict`` 가 있다(그쪽은 ``NEW_RISK_DENIED`` · ``UNKNOWN``
    을 1 로 낸다 — :data:`account_risk_records.VERDICT_EXIT_CODES`).
    """
    cfg = load_config(config_path)
    if state_dir is not None:
        cfg = BoardConfig(**{**cfg.__dict__, "state_dir": expand_path(state_dir)})
    day = _dt.date.fromisoformat(date) if date else today_kst()
    board = build_board(
        cfg,
        day=day,
        today=today_kst(),
        proc_root=proc_root,
        account_risk=AccountRiskPaths(),
    )
    text = (
        json.dumps(board, ensure_ascii=False, indent=2, default=str) + "\n"
        if as_json
        else render_text(board)
    )
    blocked = any(i["level"] == BLOCK for i in board["issues"])
    return text, (1 if blocked else 0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (기본: 오늘 KST)")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    text, code = run(
        config_path=args.config,
        state_dir=args.state_dir,
        date=args.date,
        as_json=args.json,
    )
    sys.stdout.write(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
