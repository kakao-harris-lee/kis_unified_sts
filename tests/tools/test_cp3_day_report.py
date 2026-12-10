"""``tools/tos_cp3/day_report.py`` — `sts tos day` (tenant·날짜별 한 표).

계획 ``docs/plans/2026-11-29-tos-full-loop-trial-plan.md`` §4 A3 · JSON 계약은
``docs/plans/2026-11-29-kimi-ux-briefs.md`` K1(``tos-days/1``).

입력은 전부 **합성**이다 — tmp_path 에 손으로 쓴 세 저장소(evidence · marketfeed ·
inbox)와 세션 로그, 그리고 지어낸 트리 선언이다. 종목 코드 · 가격 · 수량은 실제
시세·체결과 무관한 둥근 값이다(공개 저장소). 실 상태 디렉터리(``~/.local/state/tos``)
는 읽지 않는다.
"""

from __future__ import annotations

import datetime as dt
import functools
import itertools
import json
import os
import re
import shutil
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.tos_cp3 import bars_explain as be
from tools.tos_cp3 import day_report as dr
from tools.tos_cp3 import export_bars, export_symbols, redact
from tools.tos_cp3 import session_inputs as si
from tools.tos_cp3 import status_board as sb

EVIDENCE_COLUMNS_SQL = (
    "CREATE TABLE entries (seq INTEGER PRIMARY KEY, segment_id TEXT, kind TEXT NOT NULL,"
    " record_class TEXT NOT NULL, runtime_identity_json TEXT, payload_json TEXT NOT NULL,"
    " entry_digest TEXT NOT NULL, chain_digest TEXT NOT NULL,"
    " key_generation INTEGER NOT NULL, appended_at_monotonic_ns INTEGER NOT NULL)"
)
MARKETFEED_SQL = (
    "CREATE TABLE snapshots (snapshot_id TEXT, instrument TEXT, as_of_ms INTEGER,"
    " snapshot_json TEXT); CREATE TABLE preimages (snapshot_id TEXT,"
    " raw_event_id TEXT, preimage_json TEXT)"
)
INBOX_SQL = (
    "CREATE TABLE events (seq INTEGER PRIMARY KEY, kind TEXT NOT NULL,"
    " payload_json TEXT NOT NULL, handling_started_evidence_seq INTEGER,"
    " consumed_evidence_seq INTEGER)"
)

#: 지어낸 종목·계좌·가격. 실제 종목 코드도, 실제 체결가도 아니다.
STRATEGY_SYMBOL = "000001"
CANARY_SYMBOL = "000003"
FUTURES_INSTRUMENT = "A00001"
ACCOUNT = "0000000000"
PRICE_SCALE = 100
#: 봉 문서가 가격을 싣는 **발행 이름**. 그 트리의 construction/fields 가 말한다.
PRICE_FIELD = "close_x100"
ENTRY_KRW = 100_000
TARGET_KRW = 101_500
STOP_KRW = 99_000
CANARY_EXIT_KRW = 100_500
#: 진입 봉이 말한 가격. 전송가(``ENTRY_KRW``)보다 낮게 둔 둥근 값이다 — 매수를 그보다
#: 비싸게 보냈으므로 결정가→전송가 차이가 양수(불리)로 나와야 한다.
DECISION_KRW = 80_000

REVISION = "a" * 40
STOP_RULE = "R5-EXIT-STOP-LOSS"
#: 출하 트리 다섯 모두의 기본 결정 id — 커널은 NO_ACTION 봉마다 이것을 싣는다.
DEFAULT_RULE = "R0-DEFAULT-NO-ACTION"
TARGET_RULE = "R6-EXIT-TAKE-PROFIT"
ENTRY_RULE = "R1-ENTRY-Z"

WINDOW_FROM, WINDOW_TO = dt.date(2026, 12, 3), dt.date(2026, 12, 9)
TODAY = dt.date(2026, 12, 10)
TRADING_DAYS = ("20261203", "20261204", "20261207", "20261208", "20261209")

PROPOSAL_OUTCOME = "ActionProposal"
NO_ACTION_OUTCOME = "NoActionOutcome"


# --------------------------------------------------------------------------- #
# 합성 잎 — 봉 하나가 선언 한 줄
# --------------------------------------------------------------------------- #


@dataclass
class Bar:
    """한 봉: 그 봉의 결정과, 그 봉에서 난 주문 · 체결 · 포지션 사유."""

    day: str
    minute: str
    outcome: str = NO_ACTION_OUTCOME
    halt: str | None = None
    halt_step: str = "INDEPENDENT_APPROVAL"
    send: tuple[str, str, int] | None = None
    #: 그 전송의 주문 수량. 전량 체결은 이 수량만큼 채운다 — 부분 체결을 만들려면
    #: 이것을 ``partial_qty`` 보다 크게 둔다.
    qty: int = 1
    ack: str | None = None
    fill_krw: int | None = None
    absent: str | None = None
    #: ``ack`` 가 적는 egress 결과의 종류. 접수가 확인되지 않은 전송은 ``UNKNOWN`` 이다.
    egress_kind: str = "ACK"
    #: 런타임이 뒤에 재조회로 닫은 결과(``UNCERTAIN_SEND_RECONCILED`` 의 ``outcome``).
    reconciled: str | None = None
    #: 브로커 쪽에서 **관측된** 부분 체결 수량. 전량 체결은 관측되지 않았다.
    partial_qty: str | None = None
    #: 늦게 보인 후보 행(``UNCERTAIN_SEND_LATE_CANDIDATE``) — 런타임은 이 attempt 의
    #: «받지 않았다» 판정을 더 믿지 않고 수량을 그대로 미결로 둔다.
    late_candidate: bool = False
    #: 그 attempt 를 다시 연 ``RESULT_UNMATCHED`` 행의 처분. ``"DUPLICATE"`` 는 열지 않는다.
    unmatched_disposition: str | None = None
    #: 그 행이 베낀 결과의 종류. 적용된 결과와 네 칸이 같으면 **재전달**이라 열지 않는다.
    unmatched_kind: str = "ACK"
    #: 이 봉 **앞에** 부팅 행(``TIME_SERVICE_STARTUP``)을 둔다 — 장중 재시작.
    boot: bool = False
    #: 그 봉의 ``RISK_STATE_OBSERVED`` 가 실은 보유 증명 상태. 없으면 행이 없다.
    proof: str | None = None
    #: 그 attempt 의 ``FILL_OBSERVER_OVERDUE`` 가 적은 대기(ms). 없으면 행이 없다.
    waited_ms: int | None = None
    #: 그 전송의 ``TRANSPORT_SEND`` 가 적은 시각(``HHMMSS``)과 지연. 없으면 행이 없다.
    sent_at: str | None = None
    latency_ms: int | None = None
    #: 그 attempt 의 ``ACK_UNTRACKABLE`` 사유 — 런타임이 접수를 추적하지 못했다.
    #: ``perf`` 는 뒤에 추적이 되살아나도 이 사유를 **지우지 않는다**.
    untrackable: str | None = None
    #: 이 봉 뒤에 적힌 ``BROKER_FLAT_RELEASE`` 의 permit 꼬리표. 전송과 무관하다 —
    #: 그 행은 attempt 가 아니라 **예약** 하나를 푼 기록이다. 예약 id 는 런타임과 같은
    #: 모양으로 짓는다(:func:`reservation_id`) — 계좌 번호가 그 안에 들어 있다.
    flat_release: str | None = None
    #: 그 해제 행 뒤에 ``RCL_REFUSED`` 를 둔다 — 원장이 거부해 예약이 남은 모양.
    #: 증거 행은 원장 전이 **앞에** 적히므로 거부돼도 해제 행은 이미 있다.
    flat_release_refused: bool = False
    flat_release_detail: str = "disk I/O error"


def reservation_id(permit: str, instrument: str = STRATEGY_SYMBOL) -> str:
    """런타임과 같은 예약 id — ``resv-{계좌}-{종목}-{permit}``.

    출처는 ``tos/runtime/src/tos_runtime/rcl/reservation_identity.py``
    ``permit_reservation_id`` 다. **계좌 번호가 식별자 안에 들어 있다** — 그래서
    도구가 그것을 빼는지가 시험할 거리가 된다.
    """
    return f"resv-{ACCOUNT}-{instrument}-{permit}"


def masked_reservation_id(permit: str, instrument: str = STRATEGY_SYMBOL) -> str:
    """같은 id 에서 계좌만 자리 표시로 바뀐 모양 — 문서에 실리는 값."""
    return f"resv-{dr.ACCOUNT_IN_ID_PLACEHOLDER}-{instrument}-{permit}"


def _raw_event_id(instrument: str, day: str, minute: str) -> str:
    return f"{instrument}:1m:{day}T{minute}00+0900"


def _as_of_ms(raw_event_id: str) -> int:
    """그 봉 id 가 말하는 시각(ms) — 합성 잎의 snapshot ``as_of_ms``.

    실제 잎과 같이 **봉의 시각**이어야 한다. 봉 번호로 매기면 한 날에 걸친 두 세대의
    첫 봉 시각이 같아져 세대 순서를 가릴 수 없다.
    """
    stamp = raw_event_id.split(":1m:", 1)[1]
    return int(dt.datetime.strptime(stamp, "%Y%m%dT%H%M%S%z").timestamp() * 1000)


def _rows(
    instrument: str,
    bars: list[Bar],
    prelude: list[tuple[int, str, dict[str, Any]]] | None = None,
) -> tuple[
    list[tuple[int, str, dict[str, Any]]],
    list[tuple[int, str, str]],
    list[tuple[str, str]],
]:
    """``(evidence 행, inbox tick 행, (snapshot_id, raw_event_id))``.

    ``prelude`` 는 **첫 봉보다 앞의** evidence 행이다 — 그 앞에는 결정 기록이 없으므로
    그 행의 주문·체결은 날을 정할 수 없다(실제 잎에서 세션 경계에 생기는 모양).
    """
    entries: list[tuple[int, str, dict[str, Any]]] = [
        (1, "VENUE_POLICY_BOUND", {"price_scale": PRICE_SCALE}),
        (2, "TIME_SERVICE_STARTUP", {}),
        *(prelude or []),
    ]
    ticks: list[tuple[int, str, str]] = []
    bar_ids: list[tuple[str, str]] = []
    for index, bar in enumerate(bars, start=1):
        base = 100 * index
        snapshot_id = f"snap-{index}"
        capsule_id = f"capsule-{index}"
        bar_ids.append((snapshot_id, _raw_event_id(instrument, bar.day, bar.minute)))
        ticks.append((index, capsule_id, snapshot_id))
        if bar.boot:
            # 이 봉 앞의 재시작. 런타임은 부팅마다 포지션 사유를 PRESENT 에서
            # 다시 시작하고 **바뀔 때만** 행을 쓴다.
            entries.append((base - 50, "TIME_SERVICE_STARTUP", {}))
        if bar.absent is not None:
            entries.append((base, "POSITION_CONTEXT_ABSENT", {"reason": bar.absent}))
        if bar.proof is not None:
            entries.append(
                (
                    base + 10,
                    "RISK_STATE_OBSERVED",
                    {"close_effect": {"proof_status": bar.proof}},
                )
            )
        entries.append(
            (
                base + 1,
                "DECISION_OUTCOME_EMITTED",
                {"capsule_id": capsule_id, "outcome_type": bar.outcome},
            )
        )
        if bar.halt is not None:
            entries.append(
                (
                    base + 2,
                    "FLOW_HALTED",
                    {"halt_reason": bar.halt, "step": bar.halt_step},
                )
            )
        if bar.flat_release is not None:
            # 런타임이 적는 칸 그대로
            # (``tos_runtime/posttrade/broker_flat_release.py`` ``_release``).
            resv = reservation_id(bar.flat_release, instrument)
            entries.append(
                (
                    base + 14,
                    "BROKER_FLAT_RELEASE",
                    {
                        "reservation_id": resv,
                        "account": ACCOUNT,
                        "instrument": instrument,
                        "reason": "BROKER_FLAT_RELEASE",
                        "command_id": f"broker-flat-release-{resv}",
                        "trading_date": bar.day,
                        "rcl_writer_epoch": 7,
                        "rcl_last_seq": base + 13,
                        "first_balance_read_started_ms": 1_000,
                        "confirmation_balance_read_started_ms": 1_600,
                    },
                )
            )
            if bar.flat_release_refused:
                # ``_release`` 의 실패 분기 — 원장이 받지 않았고 예약은 남아 있다.
                entries.append(
                    (
                        base + 15,
                        "BROKER_FLAT_RELEASE_HELD",
                        {
                            "account": ACCOUNT,
                            "instrument": instrument,
                            "verdict": "RCL_REFUSED",
                            "reservation_id": resv,
                            "command_id": f"broker-flat-release-{resv}",
                            "detail": bar.flat_release_detail,
                        },
                    )
                )
        if bar.send is not None:
            attempt, side, price = bar.send
            entries.append(
                (
                    base + 3,
                    "SEND_SEALED",
                    {
                        "kind": "SEND_SEALED",
                        "send_seal": {
                            "attempt_id": attempt,
                            "action": "NEW_ORDER",
                            "outbound_side": side,
                            "outbound_quantity": str(bar.qty),
                            "outbound_price": str(price * PRICE_SCALE),
                            "instrument_key": {
                                "account": ACCOUNT,
                                "instrument": instrument,
                            },
                        },
                    },
                )
            )
            if bar.ack is not None:
                entries.append(
                    (
                        base + 4,
                        "EGRESS_RESULT_CONSUMED",
                        {
                            "kind": "EGRESS_RESULT_CONSUMED",
                            "attempt_id": attempt,
                            "broker_execution_id": bar.ack,
                            "egress_result_kind": bar.egress_kind,
                            "knowledge": "ACKNOWLEDGED",
                            "trading_date": bar.day,
                        },
                    )
                )
            if bar.untrackable is not None:
                entries.append(
                    (
                        base + 13,
                        "FILL_OBSERVER_ACK_UNTRACKABLE",
                        {"attempt_id": attempt, "reason": bar.untrackable},
                    )
                )
            if bar.sent_at is not None:
                entries.append(
                    (
                        base + 12,
                        "TRANSPORT_SEND",
                        {
                            "attempt_id": attempt,
                            "sent": True,
                            "send_started_time": bar.sent_at,
                            "latency_ms": bar.latency_ms,
                        },
                    )
                )
            if bar.waited_ms is not None:
                entries.append(
                    (
                        base + 11,
                        "FILL_OBSERVER_OVERDUE",
                        {"attempt_id": attempt, "waited_ms": bar.waited_ms},
                    )
                )
            if bar.reconciled is not None:
                entries.append(
                    (
                        base + 6,
                        "UNCERTAIN_SEND_RECONCILED",
                        {"attempt_id": attempt, "outcome": bar.reconciled},
                    )
                )
            if bar.late_candidate:
                entries.append(
                    (
                        base + 8,
                        "UNCERTAIN_SEND_LATE_CANDIDATE",
                        {"attempt_id": attempt, "trading_date": bar.day},
                    )
                )
            if bar.unmatched_disposition is not None:
                entries.append(
                    (
                        base + 9,
                        "RESULT_UNMATCHED",
                        {
                            "attempt_id": attempt,
                            "egress_result_kind": bar.unmatched_kind,
                            "broker_execution_id": bar.ack,
                            "result_disposition": bar.unmatched_disposition,
                        },
                    )
                )
            if bar.partial_qty is not None:
                entries.append(
                    (
                        base + 7,
                        "FILL_OBSERVED",
                        {
                            "attempt_id": attempt,
                            "broker_execution_id": bar.ack,
                            "trading_date": bar.day,
                            "kind": "PARTIAL_FILL",
                            "filled_quantity": bar.partial_qty,
                            "remaining_quantity": "0",
                            "reason": "partial",
                        },
                    )
                )
            if bar.fill_krw is not None:
                entries.append(
                    (
                        base + 5,
                        "FILL_OBSERVED",
                        {
                            "attempt_id": attempt,
                            "broker_execution_id": bar.ack,
                            "trading_date": bar.day,
                            "kind": "FULL_FILL",
                            "filled_quantity": str(bar.qty),
                            "remaining_quantity": "0",
                            "reason": "filled",
                            "avg_execution_price": str(bar.fill_krw),
                            "executed_amount": str(bar.fill_krw),
                        },
                    )
                )
    return entries, ticks, bar_ids


def write_leaf(
    leaf: Path,
    instrument: str,
    bars: list[Bar],
    prelude: list[tuple[int, str, dict[str, Any]]] | None = None,
) -> Path:
    """세 저장소를 가진 잎 하나 — ``perf`` 와 상태판이 둘 다 읽을 수 있는 모양."""
    leaf.mkdir(parents=True, exist_ok=True)
    entries, ticks, bar_ids = _rows(instrument, bars, prelude)

    conn = sqlite3.connect(leaf / si.EVIDENCE_FILE_NAME)
    conn.execute(EVIDENCE_COLUMNS_SQL)
    conn.execute(f"PRAGMA user_version = {si.PINNED_EVIDENCE_SCHEMA_VERSION}")
    for seq, kind, payload in entries:
        conn.execute(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                seq,
                "segment-1",
                kind,
                "ENGINE",
                json.dumps({"code_digest": "0" * 64}),
                json.dumps({"masked_keys": [], "payload": payload}),
                f"entry-{seq}",
                f"chain-{seq}",
                0,
                seq * 1000,
            ),
        )
    conn.commit()
    conn.close()

    conn = sqlite3.connect(leaf / si.MARKETFEED_FILE_NAME)
    conn.executescript(MARKETFEED_SQL)
    conn.execute(f"PRAGMA user_version = {si.PINNED_MARKETFEED_SCHEMA_VERSION}")
    for snapshot_id, raw_event_id in bar_ids:
        conn.execute(
            "INSERT INTO snapshots VALUES (?, ?, ?, ?)",
            (snapshot_id, instrument, _as_of_ms(raw_event_id), "{}"),
        )
        conn.execute(
            "INSERT INTO preimages VALUES (?, ?, ?)",
            (snapshot_id, raw_event_id, json.dumps({"entries": []})),
        )
    conn.commit()
    conn.close()

    conn = sqlite3.connect(leaf / si.INBOX_FILE_NAME)
    conn.executescript(INBOX_SQL)
    conn.execute(f"PRAGMA user_version = {si.PINNED_INBOX_SCHEMA_VERSION}")
    for index, capsule_id, snapshot_id in ticks:
        payload = {
            "decision_tick": {
                "capsule": {
                    "capsule_id": capsule_id,
                    "critical_input_snapshot": {"snapshot_id": snapshot_id},
                }
            }
        }
        conn.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
            (
                index,
                "DECISION_TICK",
                json.dumps(payload),
                100 * index,
                100 * index + 99,
            ),
        )
    conn.commit()
    conn.close()
    return leaf


def append_decision(leaf: Path, instrument: str, bar: Bar, *, index: int) -> None:
    """이미 있는 잎에 결정 하나를 덧붙인다 — 세 저장소 모두에.

    살아 있는 잎은 리더가 읽는 **동안에도** 자란다. 쓰는 순서는 런타임의 것과 같다:
    스냅숏이 먼저, 그 다음 그것을 가리키는 틱, 마지막에 그 결정 기록. ``index`` 는
    :func:`write_leaf` 가 봉에 매긴 것과 같은 번호여야 한다(그 다음 번호).
    """
    base = 100 * index
    snapshot_id, capsule_id = f"snap-{index}", f"capsule-{index}"
    raw_event_id = _raw_event_id(instrument, bar.day, bar.minute)

    conn = sqlite3.connect(leaf / si.MARKETFEED_FILE_NAME)
    conn.execute(
        "INSERT INTO snapshots VALUES (?, ?, ?, ?)",
        (snapshot_id, instrument, _as_of_ms(raw_event_id), "{}"),
    )
    conn.execute(
        "INSERT INTO preimages VALUES (?, ?, ?)",
        (snapshot_id, raw_event_id, json.dumps({"entries": []})),
    )
    conn.commit()
    conn.close()

    conn = sqlite3.connect(leaf / si.INBOX_FILE_NAME)
    conn.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
        (
            index,
            "DECISION_TICK",
            json.dumps(
                {
                    "decision_tick": {
                        "capsule": {
                            "capsule_id": capsule_id,
                            "critical_input_snapshot": {"snapshot_id": snapshot_id},
                        }
                    }
                }
            ),
            base,
            base + 99,
        ),
    )
    conn.commit()
    conn.close()

    conn = sqlite3.connect(leaf / si.EVIDENCE_FILE_NAME)
    conn.execute(
        "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            base + 1,
            "segment-1",
            "DECISION_OUTCOME_EMITTED",
            "ENGINE",
            json.dumps({"code_digest": "0" * 64}),
            json.dumps(
                {
                    "masked_keys": [],
                    "payload": {"capsule_id": capsule_id, "outcome_type": bar.outcome},
                }
            ),
            f"entry-{base + 1}",
            f"chain-{base + 1}",
            0,
            (base + 1) * 1000,
        ),
    )
    conn.commit()
    conn.close()


# --------------------------------------------------------------------------- #
# 합성 세계 — 트리 선언 · 세션 로그 · 역할 목록 · 봉 문서
# --------------------------------------------------------------------------- #


@dataclass
class TreeSpec:
    tree_id: str
    market: str
    symbol: str | None
    environment: str
    direction: str = "LONG"
    sessions: dict[str, str] = field(default_factory=dict)
    bars: list[Bar] = field(default_factory=list)
    #: 그 트리의 전략이 선언하는 규칙 id — «이 트리에 손절이 있나» 를 이것이 말한다.
    rules: tuple[str, ...] = ()


def write_tree(root: Path, spec: TreeSpec) -> Path:
    tree = root / spec.tree_id
    tree.mkdir(parents=True)
    instrument = (
        "" if spec.symbol is None else f'instrument:\n  pattern: "{spec.symbol}"\n'
    )
    (tree / "RENDER.yaml").write_text(
        f'tree_id: "{spec.tree_id}"\nmarket: "{spec.market}"\n'
        f'direction:\n  value: "{spec.direction}"\n{instrument}',
        encoding="utf-8",
    )
    (tree / dr.BROKER_SCOPES_FILE).write_text(
        "active_scope: THE_ONE\n"
        "scopes:\n"
        '  - name: "OTHER"\n'
        "    profile_key:\n"
        '      environment: "NOT_THIS_ONE"\n'
        '  - name: "THE_ONE"\n'
        "    profile_key:\n"
        f'      environment: "{spec.environment}"\n',
        encoding="utf-8",
    )
    # 그 트리의 전략 — 규칙 id 가 있는 자리다(손절이 이 트리에 있나를 여기서 읽는다).
    strategies = tree / "strategies"
    strategies.mkdir()
    # 출하 트리와 같은 모양 — 규칙마다 ``target`` 이 있고, 기본 결정이 있다.
    (strategies / f"{spec.tree_id}.strategy.yaml").write_text(
        "policy:\n  rules:\n"
        + "".join(
            f'    - decision:\n        rationale: "{rule_id}: 합성 규칙."\n'
            f'        target: {{rationale: "{rule_id}: 합성 대상."}}\n'
            for rule_id in spec.rules
        )
        + f'  default: {{rationale: "{DEFAULT_RULE}: 아무 규칙도 발화하지 않았다."}}\n',
        encoding="utf-8",
    )
    # 가격 필드의 **발행 이름과 배수** — 결정가를 봉 문서에서 읽는 데 쓴다.
    (tree / "construction.yaml").write_text(
        f'price_field_key: "{PRICE_FIELD}"\n', encoding="utf-8"
    )
    (tree / "fields.yaml").write_text(
        "publish:\n"
        f"  - {{field: close, as: {PRICE_FIELD}, scale: {{mult: {PRICE_SCALE}}}}}\n",
        encoding="utf-8",
    )
    (tree / dr.CALENDAR_FILE).write_text(
        'calendar_version: "synthetic-1"\nholidays:\n  - "2026-12-25"\n'
        "session_overrides: {}\n",
        encoding="utf-8",
    )
    return tree


SESSION_LOG = """\
{date} 08:46:18 checkout ok: repo=/synthetic/wt repo_commit={revision}
{date} 08:46:19 market={market} (tree and producer agree) · transport=synthetic
{date} 08:46:20 instrument={instrument} · data leaf {leaf}
{date} 08:46:21 === RENDER tree={tree} direction={direction} out=/synthetic/render
rendered: /synthetic/render
  tree_id:         {tree}
  source_revision: {revision}
{date} 08:46:22 === BOOT label=synthetic stop in 100s (15:40)
{date} 08:46:23 run pid=1
"""


def write_session(
    sessions_root: Path,
    *,
    label: str,
    day: str,
    spec: TreeSpec,
    leaf: Path,
    outcome: str,
    revision: str | None = REVISION,
) -> Path:
    """한 세션 디렉터리. ``outcome`` 은 ``ended`` · ``abort`` · ``preboot``.

    ``revision=None`` 이면 러너가 리비전을 적지 않은 세션이다(그 커밋을 알 수 없다).
    """
    session = sessions_root / f"{label}-{day}"
    session.mkdir(parents=True)
    date = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    text = SESSION_LOG.format(
        date=date,
        revision=revision or "",
        market=spec.market,
        instrument=spec.symbol or FUTURES_INSTRUMENT,
        leaf=leaf,
        tree=spec.tree_id,
        direction=spec.direction,
    )
    if revision is None:
        # 러너가 렌더 리비전을 적지 않았다 — `session_revision` 이 읽는 줄이 없다.
        text = (
            "\n".join(
                line for line in text.splitlines() if "source_revision" not in line
            )
            + "\n"
        )
    if outcome == "preboot":
        # 아직 부팅 전 — BOOT 줄부터가 없다(오늘 아침의 세션 디렉터리).
        return _truncate(session, text, f"{date} 08:46:22 === BOOT")
    if outcome == "abort":
        text += f"{date} 08:46:24 ABORT: release digest BEHIND — 잎을 열지 않았다\n"
    else:
        text += f"{date} 15:50:01 === END run rc=0\n"
    (session / "session.log").write_text(text, encoding="utf-8")
    return session


def _truncate(session: Path, text: str, marker: str) -> Path:
    (session / "session.log").write_text(text.split(marker)[0], encoding="utf-8")
    return session


def write_bars_document(
    bars_dir: Path,
    session_name: str,
    instrument: str,
    bars: list[Bar],
    rules: dict[str, str],
    prices: dict[str, int] | None = None,
) -> Path:
    """내보낸 봉 문서 — 규칙 id 와 봉의 가격이 있는 유일한 기록(증거에는 없다).

    ``prices`` 는 그 봉의 가격(원)이고, 문서에는 발행 배수를 곱한 정수로 실린다.
    """
    path = bars_dir / export_bars.BARS_SUBDIR / f"{session_name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "session": session_name,
                "bars": [
                    {
                        "raw_event_id": _raw_event_id(instrument, bar.day, bar.minute),
                        "decision_rule_id": rules.get(bar.minute),
                        "fields": (
                            {}
                            if (prices or {}).get(bar.minute) is None
                            else {PRICE_FIELD: (prices or {})[bar.minute] * PRICE_SCALE}
                        ),
                    }
                    for bar in bars
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


STRATEGY_BARS = [
    # 12-03 왕복 하나 — 목표로 닫힌다.
    Bar(
        "20261203",
        "0900",
        PROPOSAL_OUTCOME,
        send=("a-1", "BUY", ENTRY_KRW),
        ack="1",
        fill_krw=ENTRY_KRW,
    ),
    Bar(
        "20261203",
        "1000",
        PROPOSAL_OUTCOME,
        send=("a-2", "SELL", TARGET_KRW),
        ack="2",
        fill_krw=TARGET_KRW,
    ),
    # 12-04 왕복 하나 — 손절로 닫힌다.
    Bar(
        "20261204",
        "0900",
        PROPOSAL_OUTCOME,
        send=("a-3", "BUY", ENTRY_KRW),
        ack="3",
        fill_krw=ENTRY_KRW,
    ),
    Bar(
        "20261204",
        "1000",
        PROPOSAL_OUTCOME,
        send=("a-4", "SELL", STOP_KRW),
        ack="4",
        fill_krw=STOP_KRW,
    ),
    # 12-07 결정만 — 거래 0.
    Bar("20261207", "0900"),
    # 12-09 진입은 체결, 청산 주문은 접수 불명 — 보유 1 · 미해결 1.
    Bar(
        "20261209",
        "0900",
        PROPOSAL_OUTCOME,
        send=("a-5", "BUY", ENTRY_KRW),
        ack="5",
        fill_krw=ENTRY_KRW,
    ),
    Bar("20261209", "1000", absent="QUANTITY_UNSETTLED"),
    Bar("20261209", "1001", PROPOSAL_OUTCOME, send=("a-6", "SELL", TARGET_KRW)),
]

CANARY_BARS = [
    Bar(
        "20261203",
        "0900",
        PROPOSAL_OUTCOME,
        send=("c-1", "BUY", ENTRY_KRW),
        ack="6",
        fill_krw=ENTRY_KRW,
    ),
    Bar(
        "20261203",
        "1000",
        PROPOSAL_OUTCOME,
        send=("c-2", "SELL", CANARY_EXIT_KRW),
        ack="7",
        fill_krw=CANARY_EXIT_KRW,
    ),
]

FUTURES_BARS = [
    Bar("20261203", "0900", PROPOSAL_OUTCOME, halt="STAGE_DENIED"),
    Bar("20261203", "0901", PROPOSAL_OUTCOME, halt="STAGE_DENIED"),
    Bar("20261203", "0902", NO_ACTION_OUTCOME),
]


@dataclass
class World:
    cfg: sb.BoardConfig
    trees: Path
    bars_dir: Path
    roles: Path
    pin: Path


@pytest.fixture
def world(tmp_path: Path) -> World:
    """세 tenant(전략 · 카나리아 · 신호만) · 거래일 다섯 날."""
    state = tmp_path / "state"
    sessions_root = state / sb.load_config().tenant_sessions_subdir
    sessions_root.mkdir(parents=True)
    trees = tmp_path / "trees"
    bars_dir = tmp_path / "projection"

    strategy = TreeSpec(
        tree_id=f"cp3-setup-d-stock-{STRATEGY_SYMBOL}",
        market="stock",
        symbol=STRATEGY_SYMBOL,
        environment="MOCK_VTS",
        rules=(ENTRY_RULE, TARGET_RULE, STOP_RULE),
    )
    # 카나리아와 선물 트리는 출하 트리와 같이 **손절 규칙이 없다**.
    canary = TreeSpec(
        tree_id=f"cp3-setup-d-stock-{CANARY_SYMBOL}",
        market="stock",
        symbol=CANARY_SYMBOL,
        environment="MOCK_VTS",
        rules=(ENTRY_RULE, TARGET_RULE),
    )
    futures = TreeSpec(
        tree_id="cp3-setup-d-long",
        market="futures",
        symbol=None,
        environment="SYNTHETIC",
        rules=(ENTRY_RULE, TARGET_RULE),
    )
    for spec in (strategy, canary, futures):
        write_tree(trees, spec)

    strategy_leaf = write_leaf(
        state / f"{strategy.tree_id}-data" / STRATEGY_SYMBOL,
        STRATEGY_SYMBOL,
        STRATEGY_BARS,
    )
    canary_leaf = write_leaf(
        state / f"{canary.tree_id}-data" / CANARY_SYMBOL, CANARY_SYMBOL, CANARY_BARS
    )
    futures_leaf = write_leaf(
        state / f"{futures.tree_id}-data" / FUTURES_INSTRUMENT,
        FUTURES_INSTRUMENT,
        FUTURES_BARS,
    )

    label = f"stock-{STRATEGY_SYMBOL}-r1"
    for day, outcome in (
        ("20261203", "ended"),
        ("20261204", "ended"),
        ("20261207", "ended"),
        ("20261208", "abort"),
        ("20261209", "ended"),
    ):
        write_session(
            sessions_root,
            label=label,
            day=day,
            spec=strategy,
            leaf=strategy_leaf,
            outcome=outcome,
        )
    write_session(
        sessions_root,
        label=f"stock-{CANARY_SYMBOL}-r1",
        day="20261203",
        spec=canary,
        leaf=canary_leaf,
        outcome="ended",
    )
    write_session(
        sessions_root,
        label="long",
        day="20261203",
        spec=futures,
        leaf=futures_leaf,
        outcome="ended",
    )

    write_bars_document(
        bars_dir,
        f"{label}-20261203",
        STRATEGY_SYMBOL,
        [bar for bar in STRATEGY_BARS if bar.day == "20261203"],
        {"0900": ENTRY_RULE, "1000": TARGET_RULE},
        # 진입 봉의 가격은 전송가보다 **낮다** — 결정가→전송가 차이가 양수(불리)다.
        {"0900": DECISION_KRW, "1000": TARGET_KRW},
    )
    write_bars_document(
        bars_dir,
        f"{label}-20261204",
        STRATEGY_SYMBOL,
        [bar for bar in STRATEGY_BARS if bar.day == "20261204"],
        {"0900": ENTRY_RULE, "1000": STOP_RULE},
        {"0900": ENTRY_KRW, "1000": STOP_KRW},
    )

    roles = tmp_path / "TENANTS.yaml"
    roles.write_text(
        'schema: "tos-stock-tenants/1"\ntenants:\n'
        f'  - {{symbol: "{STRATEGY_SYMBOL}", name: "합성전자", role: "experiment-a"}}\n'
        f'  - {{symbol: "{CANARY_SYMBOL}", name: "합성카나리아", role: "canary"}}\n',
        encoding="utf-8",
    )
    pin = tmp_path / "tos-session-ref"
    pin.write_text(f"{REVISION}\n", encoding="utf-8")

    config = sb.load_config()
    return World(
        cfg=sb.BoardConfig(**{**config.__dict__, "state_dir": state}),
        trees=trees,
        bars_dir=bars_dir,
        roles=roles,
        pin=pin,
    )


def _document(world: World, **overrides: Any) -> dict[str, Any]:
    document, _ = _build(world, **overrides)
    return document


def _build(world: World, **overrides: Any) -> tuple[dict[str, Any], list[str]]:
    kwargs: dict[str, Any] = {
        "cfg": world.cfg,
        "start": WINDOW_FROM,
        "end": WINDOW_TO,
        "today": TODAY,
        "config_dir": world.trees,
        "bars_dir": world.bars_dir,
        "roles_path": world.roles,
        "env": {dr.SESSION_REF_ENV: str(world.pin)},
        "proc_root": Path("/nonexistent-proc"),
    }
    kwargs.update(overrides)
    return dr.build_document(**kwargs)


def _tenant(document: dict[str, Any], tree_id: str) -> dict[str, Any]:
    (found,) = [t for t in document["tenants"] if t["tenant"] == tree_id]
    return found


def _day(tenant: dict[str, Any], date: str) -> dict[str, Any]:
    (found,) = [day for day in tenant["days"] if day["date"] == date]
    return found


STRATEGY_TREE = f"cp3-setup-d-stock-{STRATEGY_SYMBOL}"
CANARY_TREE = f"cp3-setup-d-stock-{CANARY_SYMBOL}"
FUTURES_TREE = "cp3-setup-d-long"


# --------------------------------------------------------------------------- #
# 계약
# --------------------------------------------------------------------------- #


def test_the_document_names_the_contract_and_the_window(world: World) -> None:
    """화면 작업자가 보는 계약 이름과 구간 — K1 블록 그대로."""
    document = _document(world)
    assert document["schema"] == dr.DAYS_SCHEMA
    assert document["window"] == {"from": "2026-12-03", "to": "2026-12-09"}
    assert document["pnl_basis_note"] == dr.PNL_BASIS_NOTE
    assert document["generated_at"].endswith("+09:00")


def test_every_contract_key_is_present(world: World) -> None:
    """K1 의 키가 하나라도 없으면 화면이 그 칸을 못 그린다."""
    document = _document(world)
    assert set(document) == {
        "schema",
        "generated_at",
        "window",
        "revision",
        "pnl_basis_note",
        "cost_assumptions",
        "strategy_summary",
        "tenants",
    }
    assert set(document["revision"]) == {"sha", "pinned", "unreadable_sessions"}
    assert set(document["cost_assumptions"]) == {"contracts", "after_costs_excludes"}
    tenant = _tenant(document, STRATEGY_TREE)
    assert set(tenant) == {
        "tenant",
        "symbol",
        "label",
        "role",
        "transport",
        "source",
        "cost_contract",
        "error",
        "generations",
        "unresolved_outside_days",
        "unattributed_fills",
        "unmatched_sell_fills",
        "days",
        "totals",
    }
    assert tenant["error"] is None
    assert tenant["unresolved_outside_days"] == []
    assert tenant["unattributed_fills"] == []
    assert tenant["unmatched_sell_fills"] == []
    assert [gen["tag"] for gen in tenant["generations"]] == [dr.LIVE_GENERATION]
    assert set(tenant["generations"][0]) == {
        "tag",
        "from",
        "to",
        "days_in_window",
        "fills",
        "open_quantity_end",
        "decisions_read",
        "risk",
    }
    assert set(tenant["generations"][0]["risk"]) == {
        "days_counted",
        "mdd_krw",
        "worst_day_krw",
        "max_loss_streak_days",
        "basis_note",
    }
    assert set(tenant["totals"]) == {
        "entries",
        "exits",
        "holding_at_close",
        "unresolved_count",
        "round_trips",
        "wins",
        "pnl_krw",
        "commission_krw",
        "tax_krw",
        "pnl_after_costs_krw",
        "days_clean",
        "days_total",
        "days",
    }
    assert set(_day(tenant, "2026-12-03")["stop_execution"]) == {
        "rule_ids_declared",
        "stop_rule_in_tree",
        "decision_bars_covered",
        "verdict",
        "firings",
    }
    assert set(_day(tenant, "2026-12-03")) == {
        "date",
        "boot",
        "boot_reason",
        "entries",
        "exits",
        "round_trips",
        "wins",
        "pnl_krw",
        "pnl_has_limit_price_fallback",
        "commission_krw",
        "tax_krw",
        "pnl_after_costs_krw",
        "exits_by_rule",
        "price_paths",
        "fill_states",
        "stop_execution",
        "holding_at_close",
        "end_check",
        "unresolved",
        "unresolved_waited_ms_max_lower_bound",
        "broker_flat_releases",
        "broker_flat_release_refusals",
        "position_absent",
        "exit_evaluability",
        "risk_stage_proof",
        "decisions",
        "leaf_generation",
        "leaf_generation_note",
        "clean",
    }
    assert _day(tenant, "2026-12-03")["leaf_generation"] == dr.LIVE_GENERATION
    assert _day(tenant, "2026-12-03")["leaf_generation_note"] is None
    assert _day(tenant, "2026-12-03")["clean"] is True


def test_rows_are_the_tenants_trading_days(world: World) -> None:
    """주말은 행이 아니다 — 거래일은 그 트리의 캘린더가 말한다."""
    tenant = _tenant(_document(world), STRATEGY_TREE)
    assert [day["date"] for day in tenant["days"]] == [
        f"{day[:4]}-{day[4:6]}-{day[6:]}" for day in TRADING_DAYS
    ]


def test_roles_and_transports_come_from_config(world: World) -> None:
    """역할은 TENANTS.yaml, 전송은 그 트리의 broker_scopes.yaml 이 말한다."""
    document = _document(world)
    assert [(t["tenant"], t["role"], t["transport"]) for t in document["tenants"]] == [
        (FUTURES_TREE, dr.ROLE_SIGNAL_ONLY, "SYNTHETIC"),
        (STRATEGY_TREE, dr.ROLE_STRATEGY, "KIS_MOCK"),
        (CANARY_TREE, dr.ROLE_CANARY, "KIS_MOCK"),
    ]
    assert _tenant(document, STRATEGY_TREE)["label"] == "합성전자"
    assert _tenant(document, FUTURES_TREE)["label"] is None


# --------------------------------------------------------------------------- #
# 날짜 행
# --------------------------------------------------------------------------- #


def test_a_round_trip_day_counts_the_win_and_the_pnl(world: World) -> None:
    """왕복이 있는 날 — 진입 1 · 청산 1 · 왕복 1 · 승 1 · 손익은 체결가 차이."""
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")
    assert day["boot"] == dr.BOOT_OK
    assert day["boot_reason"] is None
    assert (day["entries"], day["exits"], day["round_trips"], day["wins"]) == (
        1,
        1,
        1,
        1,
    )
    assert day["pnl_krw"] == TARGET_KRW - ENTRY_KRW
    assert day["pnl_has_limit_price_fallback"] is False
    assert day["holding_at_close"] == 0
    assert day["unresolved"] == []


def test_a_losing_day_has_no_win(world: World) -> None:
    """손절로 닫힌 날 — 왕복 1 · 승 0 · 손익 음수."""
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-04")
    assert (day["round_trips"], day["wins"]) == (1, 0)
    assert day["pnl_krw"] == STOP_KRW - ENTRY_KRW


def test_exits_split_by_the_rule_that_closed_them(world: World) -> None:
    """손절로 닫힘과 목표로 닫힘을 가른다 — 규칙 id 는 내보낸 봉 문서가 안다."""
    tenant = _tenant(_document(world), STRATEGY_TREE)
    assert _day(tenant, "2026-12-03")["exits_by_rule"] == {TARGET_RULE: 1}
    assert _day(tenant, "2026-12-04")["exits_by_rule"] == {STOP_RULE: 1}


def test_without_a_bars_document_the_rule_is_not_invented(world: World) -> None:
    """규칙 id 는 durable evidence 에 없다 — 문서가 없으면 빈 매핑이다(0 이 아니다)."""
    document = _document(world, bars_dir=None)
    tenant = _tenant(document, STRATEGY_TREE)
    assert _day(tenant, "2026-12-03")["exits_by_rule"] == {}
    assert _day(tenant, "2026-12-03")["exits"] == 1


def test_a_day_with_a_session_and_no_fills_is_not_a_day_that_did_not_run(
    world: World,
) -> None:
    """거래 0 인 날과 안 돈 날은 다르다 — 돈 날의 0 만 0 이고, 안 돈 날은 모름이다."""
    tenant = _tenant(_document(world), STRATEGY_TREE)
    quiet = _day(tenant, "2026-12-07")
    assert quiet["boot"] == dr.BOOT_OK
    assert (quiet["entries"], quiet["exits"], quiet["pnl_krw"]) == (0, 0, 0)
    canary = _tenant(_document(world), CANARY_TREE)
    missing = _day(canary, "2026-12-07")
    assert missing["boot"] == dr.BOOT_NOT_RUN
    # 세션이 없는 날은 «본전» 이 아니다 — 아무것도 측정하지 않았다.
    assert missing["pnl_krw"] is None
    assert missing["clean"] is False


def test_a_refused_boot_shows_the_runners_own_reason(world: World) -> None:
    """부팅 거부는 러너가 적은 사유 그대로 — 그날은 깨끗하지 않다."""
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-08")
    assert day["boot"] == dr.BOOT_REFUSED
    assert "BEHIND" in day["boot_reason"]


def test_holding_at_close_and_the_unresolved_order_are_both_reported(
    world: World,
) -> None:
    """세션 종료 뒤 보유와 접수 불명 주문 — 둘 다 그 날 행에 선다."""
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-09")
    assert day["holding_at_close"] == 1
    (unresolved,) = day["unresolved"]
    assert unresolved["side"] == "SELL"
    assert unresolved["qty"] == 1
    assert unresolved["limit_price"] == TARGET_KRW
    assert "체결 관측 없음" in unresolved["reason"]


def test_position_absence_is_counted_in_bars_not_in_rows(world: World) -> None:
    """사유는 변할 때만 기록된다 — 봉마다 그때 서 있던 사유를 센다."""
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-09")
    assert day["position_absent"] == [{"reason": "QUANTITY_UNSETTLED", "bars": 2}]
    assert (
        _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")["position_absent"]
        == []
    )


def test_a_signal_only_tenant_says_decided_n_sent_zero(world: World) -> None:
    """결정은 났는데 전송이 0 이면 «거래 없음» 이 아니다 — 수로 그렇게 말한다."""
    day = _day(_tenant(_document(world), FUTURES_TREE), "2026-12-03")
    assert day["decisions"]["proposals"] == 2
    assert day["decisions"]["sends"] == 0
    assert day["decisions"]["halt"]["reason"] == "STAGE_DENIED"
    assert day["decisions"]["halt"]["step"] == "INDEPENDENT_APPROVAL"
    # 체결 자리가 없는 tenant 의 손익은 0 이 아니라 None 이다 — 0 은 «본전» 으로 읽힌다.
    assert day["pnl_krw"] is None
    assert day["entries"] == 0
    assert _tenant(_document(world), FUTURES_TREE)["totals"]["pnl_krw"] is None


def test_a_trading_tenant_counts_its_sends(world: World) -> None:
    """전송 수는 봉인된 주문 수다 — 그 주문을 낸 봉의 날로 센다."""
    tenant = _tenant(_document(world), STRATEGY_TREE)
    assert _day(tenant, "2026-12-03")["decisions"]["sends"] == 2
    assert _day(tenant, "2026-12-09")["decisions"]["sends"] == 2


# --------------------------------------------------------------------------- #
# 합계 · 깨끗한 날 · 리비전
# --------------------------------------------------------------------------- #


def test_clean_days_need_a_boot_no_holding_and_no_unresolved(world: World) -> None:
    """깨끗한 날 = 부팅 ok · 보유 0 · 미해결 없음. 다섯 날 중 셋."""
    totals = _tenant(_document(world), STRATEGY_TREE)["totals"]
    assert totals["days_total"] == 5
    assert totals["days_clean"] == 3
    assert totals["round_trips"] == 2
    assert totals["wins"] == 1
    assert totals["pnl_krw"] == (TARGET_KRW - ENTRY_KRW) + (STOP_KRW - ENTRY_KRW)


def test_the_window_totals_carry_the_entries_exits_holding_and_unresolved(
    world: World,
) -> None:
    """#1358: 구간의 진입 · 청산 · 마감 보유 · 미해결이 ``totals`` 에 실린다.

    세 소비자(CLI · API · 화면)가 같은 칸을 읽게 하려면 생산자가 한 번 세야 한다 —
    이 네 값이 없던 동안 화면의 합계 행은 그 자리에 «—» 를 보였다.
    """
    tenant = _tenant(_document(world), STRATEGY_TREE)
    totals = tenant["totals"]
    assert totals["entries"] == 3
    assert totals["exits"] == 2
    assert totals["unresolved_count"] == 1
    assert totals["entries"] == sum(day["entries"] for day in tenant["days"])
    assert totals["exits"] == sum(day["exits"] for day in tenant["days"])
    assert totals["unresolved_count"] == sum(
        len(day["unresolved"]) for day in tenant["days"]
    )
    assert totals["holding_at_close"] == tenant["days"][-1]["holding_at_close"] == 1


def test_a_window_without_a_trading_day_does_not_claim_a_closing_holding(
    world: World,
) -> None:
    """날짜 행이 없으면 마감 보유는 0 이 아니라 «모름» 이다 — 평탄하게 끝났다는 말이 아니다."""
    document, _ = _build(world, start=dt.date(2026, 12, 5), end=dt.date(2026, 12, 6))
    totals = _tenant(document, STRATEGY_TREE)["totals"]
    assert totals["days"] == {"clean": 0, "total": 0, "pending": 0}
    assert totals["holding_at_close"] is None
    assert (totals["entries"], totals["exits"], totals["unresolved_count"]) == (0, 0, 0)


def test_an_uncountable_day_leaves_the_window_entries_unknown() -> None:
    """날 하나의 건수를 모르면 구간의 합도 «모름» 이다 — 아는 날만 더해 0 으로 메우지 않는다."""
    blocks = [{"entries": 2, "exits": 1}, {"entries": None, "exits": 0}]
    assert dr._count_total(blocks, "entries") is None
    assert dr._count_total(blocks, "exits") == 1


def test_the_top_line_counts_only_the_strategy_tenants_days(world: World) -> None:
    """맨 위 «깨끗한 날 n / m» 은 판정 대상의 날이다 — tenant 수로 부풀지 않는다."""
    assert dr.clean_days(_document(world)) == (3, 5, 0)


def test_holding_carries_into_the_days_after_the_fill(world: World) -> None:
    """체결이 없는 날의 보유는 0 이 아니라 직전에 남아 있던 수량이다."""
    document = _document(world, end=dt.date(2026, 12, 11))
    tenant = _tenant(document, STRATEGY_TREE)
    assert _day(tenant, "2026-12-10")["boot"] == dr.BOOT_NOT_RUN
    assert _day(tenant, "2026-12-10")["holding_at_close"] == 1
    assert _day(tenant, "2026-12-11")["holding_at_close"] == 1
    # 보유가 남은 날은 깨끗하지 않다 — 7 거래일 중 셋만 깨끗하다.
    assert tenant["totals"]["days_total"] == 7
    assert tenant["totals"]["days_clean"] == 3


def test_a_futures_tenant_takes_its_contract_month_from_the_session(
    world: World,
) -> None:
    """선물 트리는 월물을 선언하지 않는다 — 그날 돈 세션이 말한 것을 쓴다."""
    assert _tenant(_document(world), FUTURES_TREE)["symbol"] == FUTURES_INSTRUMENT


def test_the_revision_is_pinned_when_the_host_file_names_what_ran(
    world: World,
) -> None:
    """고정 파일이 있고 모든 세션이 그 커밋에서 돌았으면 고정됨이다."""
    document = _document(world)
    assert document["revision"] == {
        "sha": REVISION,
        "pinned": True,
        "unreadable_sessions": 0,
    }


def test_a_pinned_sha_carrying_a_ten_digit_run_survives_the_redactor(
    world: World,
) -> None:
    """#1217: ``REVISION`` 이 ``a``*40 이라 이 버그가 여기서 보이지 않았다.

    실제 커밋 sha 안의 10자리 숫자열은 계좌 패턴에 걸려 ``a<계좌>bcdef…`` 로 나갔다.
    """
    sha = "a1234567890bcdef0123456789abcdef01234567"
    world.pin.write_text(sha + "\n", encoding="utf-8")
    assert _document(world)["revision"]["sha"] == sha


def test_an_account_shaped_pin_value_is_still_masked(world: World) -> None:
    """고정 파일 한 줄은 아무도 검증하지 않는다 — sha 모양이 아니면 그대로 가린다."""
    world.pin.write_text("5020591501\n", encoding="utf-8")
    assert _document(world)["revision"]["sha"] == "<계좌>"


def test_without_the_pin_file_the_window_is_not_pinned(world: World) -> None:
    """고정 파일이 없으면 세션이 쓴 리비전을 보이되 «고정 안 됨» 이다."""
    world.pin.unlink()
    document = _document(world)
    assert document["revision"] == {
        "sha": REVISION,
        "pinned": False,
        "unreadable_sessions": 0,
    }


def test_a_session_on_another_revision_breaks_the_pin(
    world: World, tmp_path: Path
) -> None:
    """구간 중 리비전이 바뀌면 고정이 깨진 것이다 — 조용히 넘기지 않는다."""
    world.pin.write_text("b" * 40 + "\n", encoding="utf-8")
    document = _document(world)
    assert document["revision"]["pinned"] is False


#: 합계 줄만 보는 합성 구간 — 지어낸 다섯 거래일.
TOTAL_DAYS = ("2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09")


def _totals_tenant(
    name: str,
    marks: Sequence[bool | None],
    *,
    role: str = dr.ROLE_STRATEGY,
    transport: str | None = "KIS_MOCK",
    round_trips: int = 0,
    wins: int = 0,
    pnl_krw: int | float | None = 0,
    commission_krw: int | float | None = None,
    cost_contract: str | None = None,
) -> dict[str, Any]:
    """합계 줄만 보는 합성 tenant — ``marks`` 는 ``TOTAL_DAYS`` 날마다의 ``clean``."""
    days = [{"date": date, "clean": clean} for date, clean in zip(TOTAL_DAYS, marks)]
    return {
        "tenant": name,
        "role": role,
        "transport": transport,
        "source": dr.source_of(transport),
        "cost_contract": cost_contract,
        "days": days,
        "totals": {
            "round_trips": round_trips,
            "wins": wins,
            "pnl_krw": pnl_krw,
            "commission_krw": commission_krw,
            "tax_krw": None,
            "pnl_after_costs_krw": None,
            "days_clean": sum(1 for day in days if day["clean"] is True),
            "days_total": len(days),
        },
    }


def _summarized(tenants: list[dict[str, Any]]) -> dict[str, Any]:
    return {"tenants": tenants, "strategy_summary": dr.strategy_summary(tenants)}


def test_the_strategy_total_leaves_out_canary_and_signal_only() -> None:
    """전략 합계는 전략 tenant 만, 그리고 전송별로 따로 더한다."""
    document = _summarized(
        [
            _totals_tenant(
                "a",
                [True, True, False, False, False],
                round_trips=2,
                wins=1,
                pnl_krw=500,
            ),
            _totals_tenant(
                "b",
                [True, False, False, False, False],
                transport="SYNTHETIC",
                round_trips=1,
                wins=1,
                pnl_krw=700,
            ),
            _totals_tenant(
                "c",
                [True] * 5,
                role=dr.ROLE_CANARY,
                round_trips=9,
                wins=9,
                pnl_krw=9000,
            ),
        ]
    )
    lines = dr._strategy_total_lines(document)
    assert len(lines) == 3
    assert "KIS_MOCK" in lines[0] and "500" in lines[0]
    assert "SYNTHETIC" in lines[1] and "700" in lines[1]
    assert "9,000" not in "\n".join(lines)


def test_the_transport_total_counts_clean_days_by_date_not_by_tenant() -> None:
    """한 전송의 합계는 날짜로 센다 — tenant 2개 × 5일은 «8 / 10» 이 아니라 «3 / 5» 다."""
    document = _summarized(
        [
            _totals_tenant("a", [True] * 5),
            _totals_tenant("b", [True, True, True, False, False]),
        ]
    )
    lines = dr._strategy_total_lines(document)
    assert "깨끗한 날 3 / 5" in lines[0]
    assert "8 / 10" not in "\n".join(lines)
    assert "진행 중" not in lines[0]


def test_the_transport_total_leaves_a_running_day_out_of_the_denominator() -> None:
    """아직 끝나지 않은 날은 분모에서 빠지고 그만큼 표기가 붙는다."""
    document = _summarized(
        [
            _totals_tenant("a", [True, True, True, False, None]),
            _totals_tenant("b", [True, True, True, True, True]),
        ]
    )
    lines = dr._strategy_total_lines(document)
    assert "깨끗한 날 3 / 4 (진행 중 1일 제외)" in lines[0]


def test_two_transports_do_not_mix_their_clean_days() -> None:
    """전송이 둘이면 서로의 날이 섞이지 않는다 — 줄마다 그 전송의 tenant 만 센다."""
    document = _summarized(
        [
            _totals_tenant("a", [True] * 5),
            _totals_tenant("b", [True, True, True, False, False]),
            _totals_tenant(
                "c", [True, False, False, False, False], transport="SYNTHETIC"
            ),
        ]
    )
    lines = dr._strategy_total_lines(document)
    assert "KIS_MOCK" in lines[0] and "깨끗한 날 3 / 5" in lines[0]
    assert "SYNTHETIC" in lines[1] and "깨끗한 날 1 / 5" in lines[1]


def test_the_transport_total_line_agrees_with_the_header(world: World) -> None:
    """실제 문서에서도 머리 줄과 전송 합계 줄의 «깨끗한 날» 이 같은 수를 적는다."""
    document, notes = _build(world)
    text = dr.render_text(document, notes=notes)
    clean, total, _ = dr.clean_days(document)
    header = next(line for line in text.splitlines() if line.startswith("구간: "))
    totals = [line for line in text.splitlines() if line.startswith("전략 합계 ")]
    assert f"깨끗한 날 {clean} / {total}" in header
    assert totals
    for line in totals:
        assert f"깨끗한 날 {clean} / {total}" in line


def _days(clean: int, total: int, pending: int = 0) -> dict[str, int]:
    return {"clean": clean, "total": total, "pending": pending}


def test_two_strategies_on_the_same_five_days_summarize_to_five_days() -> None:
    tenants = [
        _totals_tenant("a", [True] * 5),
        _totals_tenant("b", [True, True, True, False, False]),
    ]
    summary = dr.strategy_summary(tenants)
    assert summary["days"] == _days(3, 5)
    assert [t["days"] for t in summary["transports"]] == [_days(3, 5)]
    assert summary["transports"][0]["tenants"] == 2


def test_canary_and_signal_only_tenants_are_not_in_the_summary() -> None:
    tenants = [
        _totals_tenant("a", [True] * 5, round_trips=1, wins=1, pnl_krw=100),
        _totals_tenant(
            "c", [False] * 5, role=dr.ROLE_CANARY, round_trips=9, pnl_krw=9000
        ),
        _totals_tenant(
            "s", [False] * 5, role=dr.ROLE_SIGNAL_ONLY, transport="SYNTHETIC"
        ),
    ]
    summary = dr.strategy_summary(tenants)
    assert summary["days"] == _days(5, 5)
    assert [t["transport"] for t in summary["transports"]] == ["KIS_MOCK"]
    assert summary["transports"][0]["pnl_krw"] == 100


def test_an_unknown_pnl_nulls_only_that_transports_pnl() -> None:
    tenants = [
        _totals_tenant("a", [True] * 5, pnl_krw=500),
        _totals_tenant("b", [True] * 5, pnl_krw=None),
        _totals_tenant("c", [True] * 5, transport="SYNTHETIC", pnl_krw=700),
    ]
    by_transport = {
        t["transport"]: t for t in dr.strategy_summary(tenants)["transports"]
    }
    assert by_transport["KIS_MOCK"]["pnl_krw"] is None
    assert by_transport["SYNTHETIC"]["pnl_krw"] == 700


def test_amounts_are_summed_exactly_and_unset_costs_stay_null() -> None:
    tenants = [
        _totals_tenant("a", [True] * 5, pnl_krw=100, commission_krw=1),
        _totals_tenant("b", [True] * 5, pnl_krw=250, commission_krw=2),
    ]
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert entry["pnl_krw"] == 350
    assert entry["commission_krw"] == 3
    assert entry["tax_krw"] is None
    assert entry["pnl_after_costs_krw"] is None


def test_a_running_day_is_pending_and_out_of_the_summary_denominator() -> None:
    tenants = [
        _totals_tenant("a", [True, True, True, False, None]),
        _totals_tenant("b", [True, True, True, True, True]),
    ]
    summary = dr.strategy_summary(tenants)
    assert summary["days"] == _days(3, 4, 1)
    assert summary["transports"][0]["days"] == _days(3, 4, 1)


def test_a_dirty_row_and_a_running_row_on_one_date_make_a_dirty_day() -> None:
    tenants = [
        _totals_tenant("a", [False]),
        _totals_tenant("b", [None]),
    ]
    assert dr.strategy_summary(tenants)["days"] == _days(0, 1)


def test_two_strategies_on_one_transport_sum_round_trips_and_wins() -> None:
    tenants = [
        _totals_tenant("a", [True] * 5, round_trips=2, wins=2),
        _totals_tenant("b", [True] * 5, round_trips=4, wins=3),
    ]
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert (entry["round_trips"], entry["wins"]) == (6, 5)


def _with_costs(tenant: dict[str, Any], **cells: int | float | None) -> dict[str, Any]:
    tenant["totals"].update(cells)
    return tenant


def test_tax_and_after_cost_pnl_are_summed_when_every_tenant_knows_them() -> None:
    tenants = [
        _with_costs(
            _totals_tenant("a", [True] * 5), tax_krw=3, pnl_after_costs_krw=100
        ),
        _with_costs(
            _totals_tenant("b", [True] * 5), tax_krw=4, pnl_after_costs_krw=250
        ),
    ]
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert (entry["tax_krw"], entry["pnl_after_costs_krw"]) == (7, 350)


def test_a_cell_one_tenant_does_not_know_is_null_without_nulling_the_others() -> None:
    tenants = [
        _with_costs(
            _totals_tenant("a", [True] * 5),
            commission_krw=10,
            tax_krw=3,
            pnl_after_costs_krw=100,
        ),
        _with_costs(
            _totals_tenant("b", [True] * 5),
            commission_krw=20,
            tax_krw=None,
            pnl_after_costs_krw=250,
        ),
    ]
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert entry["tax_krw"] is None
    assert (entry["commission_krw"], entry["pnl_after_costs_krw"]) == (30, 350)


def test_fees_are_added_exactly_before_the_one_conversion() -> None:
    tenants = [
        _totals_tenant("a", [True] * 5, commission_krw=100.005),
        _totals_tenant("b", [True] * 5, commission_krw=100.02),
    ]
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert entry["commission_krw"] == 200.025


def test_transports_are_ordered_by_name_with_an_unknown_transport_last() -> None:
    tenants = [
        _totals_tenant("u", [True] * 5, transport=None),
        _totals_tenant("s", [True] * 5, transport="SYNTHETIC"),
        _totals_tenant("k", [True] * 5, transport="KIS_MOCK"),
    ]
    entries = dr.strategy_summary(tenants)["transports"]
    assert [e["transport"] for e in entries] == ["KIS_MOCK", "SYNTHETIC", None]
    assert [e["source"] for e in entries] == [dr.SOURCE_REAL, dr.SOURCE_SYNTHETIC, None]
    lines = dr._strategy_total_lines(_summarized(tenants[::-1]))
    assert "전송 모름" in lines[2]


def test_cost_contracts_follow_the_tenant_order() -> None:
    tenants = [
        _totals_tenant("a", [True] * 5, cost_contract="kr-stock"),
        _totals_tenant("b", [True] * 5, cost_contract=None),
    ]
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert entry["cost_contracts"] == ["kr-stock", None]


def test_the_summary_is_the_same_for_the_same_tenants() -> None:
    tenants = [
        _totals_tenant("a", [True, None, False, True, True], pnl_krw=5),
        _totals_tenant("b", [True] * 5, transport="SYNTHETIC"),
    ]
    assert dr.strategy_summary(tenants) == dr.strategy_summary(tenants)


def test_a_tenants_day_counts_are_there_whatever_its_role() -> None:
    tenants = [
        _totals_tenant("c", [True, None, False, True, True], role=dr.ROLE_CANARY)
    ]
    assert dr.strategy_summary(tenants) == {"days": _days(0, 0), "transports": []}
    assert dr.count_days(tenants[0]["days"]) == _days(3, 4, 1)


def test_the_built_document_carries_the_summary_and_per_tenant_day_counts(
    world: World,
) -> None:
    document, _ = _build(world)
    assert document["strategy_summary"] == dr.strategy_summary(document["tenants"])
    for tenant in document["tenants"]:
        assert tenant["totals"]["days"] == dr.count_days(tenant["days"])
    strategy = _tenant(document, STRATEGY_TREE)
    assert strategy["totals"]["days"]["clean"] == strategy["totals"]["days_clean"]


def test_the_built_summary_groups_redacted_transport_names_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """가린 뒤 같아진 이름은 한 줄이지만, 그 줄의 금액은 더한 수가 아니다."""
    blocks = {
        STRATEGY_TREE: _totals_tenant(
            "a",
            [True] * 5,
            transport="MOCK-1234567890",
            round_trips=1,
            wins=1,
            commission_krw=5,
        ),
        CANARY_TREE: _totals_tenant(
            "b",
            [True, True, True, False, True],
            transport="MOCK-2345678901",
            round_trips=2,
            wins=1,
            commission_krw=7,
        ),
    }

    def fake_block(*, tenant: Any, **_: Any) -> tuple[dict[str, Any], list[Any]]:
        block = blocks.get(tenant.tree_id)
        if block is None:
            block = _totals_tenant(tenant.tree_id, [True] * 5, role=dr.ROLE_CANARY)
        return block, []

    monkeypatch.setattr(dr, "tenant_block", fake_block)
    document, _ = _build(world)
    (entry,) = document["strategy_summary"]["transports"]
    assert entry["transport"] == "MOCK-<계좌>"
    assert entry["source"] is None
    assert entry["tenants"] == 2
    assert (entry["round_trips"], entry["wins"]) == (3, 2)
    assert entry["commission_krw"] is None
    assert entry["days"] == _days(4, 5)
    assert document["strategy_summary"] == dr.strategy_summary(document["tenants"])
    lines = dr._strategy_total_lines(document)
    assert len([line for line in lines if "MOCK-<계좌>" in line]) == 1
    published = {
        t["transport"] for t in document["tenants"] if t["role"] == dr.ROLE_STRATEGY
    }
    assert published == {entry["transport"]}
    assert redact.redact_mapping(document) == document


def test_a_pin_path_equal_to_a_document_key_does_not_raise_while_summarizing(
    world: World,
) -> None:
    document, _ = _build(world, env={dr.SESSION_REF_ENV: "tax_krw"})
    assert document["strategy_summary"]["days"] is not None
    assert document["strategy_summary"]["transports"]


def test_a_pin_path_equal_to_a_document_key_does_not_rename_that_key(
    world: World,
) -> None:
    """고정 파일 경로가 키와 같아도 내보낸 문서의 필드 이름은 그대로여야 한다."""
    from services.dashboard.routes.tos_days import TosDaysDocument

    document, _ = _build(world, env={dr.SESSION_REF_ENV: "tax_krw"})
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert "tax_krw" in day
    assert redact.PATH_PLACEHOLDER not in day
    (entry,) = document["strategy_summary"]["transports"]
    assert "tax_krw" in entry
    assert redact.PATH_PLACEHOLDER not in entry
    TosDaysDocument.model_validate(document)


def test_a_pin_path_equal_to_a_transport_name_keeps_the_rows_source(
    world: World,
) -> None:
    """가려진 전송의 요약 줄도 구성원 tenant 와 **같은 출처**를 말해야 한다.

    실패 입력: 고정 파일 경로가 ``KIS_MOCK`` 인 구간. 전송 이름이 ``<경로>`` 로
    가려지는데 tenant 의 출처는 가리기 전 이름에서 나온 ``real`` 이라, 요약 줄의
    출처를 가린 이름에서 다시 구하면 멀쩡한 문서가 통째로 schema mismatch 가 되고
    라우트는 그것을 «일지 없음» 으로 돌려준다.
    """
    from services.dashboard.routes.tos_days import TosDaysDocument

    document, _ = _build(world, env={dr.SESSION_REF_ENV: "KIS_MOCK"})
    strategy = _tenant(document, STRATEGY_TREE)
    (entry,) = document["strategy_summary"]["transports"]
    assert strategy["transport"] == entry["transport"] == redact.PATH_PLACEHOLDER
    assert entry["source"] == strategy["source"] == dr.SOURCE_REAL
    assert entry["pnl_krw"] == strategy["totals"]["pnl_krw"]
    TosDaysDocument.model_validate(document)


AMOUNT_CELLS = ("pnl_krw", "commission_krw", "tax_krw", "pnl_after_costs_krw")


def _unknown_source_pair() -> list[dict[str, Any]]:
    """전송을 읽지 못한 전략 tenant 둘 — 실제 전송도 손익의 출처도 서로 다를 수 있다."""
    return [
        _with_costs(
            _totals_tenant("a", [True] * 5, transport=None, pnl_krw=100, round_trips=1),
            commission_krw=1,
            tax_krw=2,
            pnl_after_costs_krw=97,
        ),
        _with_costs(
            _totals_tenant("b", [True] * 5, transport=None, pnl_krw=-90, round_trips=2),
            commission_krw=3,
            tax_krw=4,
            pnl_after_costs_krw=-97,
        ),
    ]


def test_two_tenants_of_an_unknown_source_do_not_have_their_amounts_summed() -> None:
    """출처를 확인할 수 없는 두 손익은 수 하나로 나지 않는다."""
    tenants = _unknown_source_pair()
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert (entry["transport"], entry["source"]) == (None, None)
    assert [entry[cell] for cell in AMOUNT_CELLS] == [None] * len(AMOUNT_CELLS)
    assert (entry["tenants"], entry["round_trips"]) == (2, 3)
    assert entry["days"] == _days(5, 5)
    assert [t["totals"]["pnl_krw"] for t in tenants] == [100, -90]


def test_one_tenant_of_an_unknown_source_still_reports_its_own_amounts() -> None:
    """tenant 가 하나뿐인 «전송 모름» 줄은 더한 것이 아니라 그 tenant 의 값이다."""
    tenants = [_totals_tenant("u", [True] * 5, transport=None, pnl_krw=100)]
    (entry,) = dr.strategy_summary(tenants)["transports"]
    assert (entry["tenants"], entry["pnl_krw"]) == (1, 100)


def test_the_text_says_an_unknown_sources_amounts_were_not_summed() -> None:
    lines = dr._strategy_total_lines(_summarized(_unknown_source_pair()))
    (line,) = [text for text in lines if text.startswith("전략 합계")]
    assert "손익 — (출처를 확인할 수 없어 더하지 않는다)" in line
    assert "손익 10" not in line


def test_an_unreadable_role_table_leaves_the_strategy_summary_out(
    world: World, tmp_path: Path
) -> None:
    """역할표를 읽지 못하면 카나리아가 전략으로 세어지므로 합계를 내지 않는다."""
    document, notes = _build(world, roles_path=tmp_path / "gone.yaml")
    assert document["strategy_summary"] is None
    stock = [t for t in document["tenants"] if t["tenant"] != FUTURES_TREE]
    assert {t["role"] for t in stock} == {dr.ROLE_STRATEGY}
    assert [note.text for note in notes if CANARY_TREE in note.text]
    assert not any(note.blocking for note in notes)
    text = dr.render_text(document, notes=notes)
    assert text.count("판정 불가 — ") == 2


def test_a_role_table_that_is_not_utf8_is_unreadable_not_a_crash(
    world: World, tmp_path: Path
) -> None:
    """역할표를 **디코딩**하지 못하는 것도 «판독 불가» 다 — 일지 전체가 멎지 않는다.

    실패 입력: 역할표 내용이 단일 바이트 ``0xff``. 파일 부재와 같은 길을 타야
    하는데 ``UnicodeDecodeError`` 가 올라와 그 저녁의 일지가 아예 나지 않았다.
    """
    from services.dashboard.routes.tos_days import TosDaysDocument

    broken = tmp_path / "not-utf8.yaml"
    broken.write_bytes(b"\xff")
    document, notes = _build(world, roles_path=broken)
    assert document["strategy_summary"] is None
    strategy = _tenant(document, STRATEGY_TREE)
    assert [day["date"] for day in strategy["days"]] == list(TOTAL_DAYS)
    assert [note.text for note in notes if CANARY_TREE in note.text]
    assert not any(note.blocking for note in notes)
    assert dr.render_text(document, notes=notes).count("판정 불가 — ") == 2
    TosDaysDocument.model_validate(document)


def test_a_stock_tenant_the_role_table_omits_leaves_the_summary_out(
    world: World,
) -> None:
    """선언된 카나리아는 그대로지만, 역할이 없는 주식 tenant 가 있으면 합계는 없다."""
    world.roles.write_text(
        'schema: "tos-stock-tenants/1"\ntenants:\n'
        f'  - {{symbol: "{CANARY_SYMBOL}", name: "합성카나리아", role: "canary"}}\n',
        encoding="utf-8",
    )
    document, notes = _build(world)
    assert document["strategy_summary"] is None
    assert _tenant(document, CANARY_TREE)["role"] == dr.ROLE_CANARY
    assert [note.text for note in notes if STRATEGY_TREE in note.text]


def test_a_futures_tree_is_not_waiting_for_a_role_in_the_stock_table(
    world: World,
) -> None:
    """선물 트리는 역할표를 보지 않는다 — 그 트리 때문에 합계가 빠지지는 않는다."""
    document, _ = _build(world)
    assert _tenant(document, FUTURES_TREE)["role"] == dr.ROLE_SIGNAL_ONLY
    assert document["strategy_summary"] is not None


def test_the_text_reads_the_summary_instead_of_counting_again() -> None:
    summary = dr.strategy_summary([_totals_tenant("a", [True] * 5, wins=1)])
    summary["days"] = _days(1, 2, 3)
    summary["transports"][0]["days"] = _days(4, 5, 6)
    document = {
        "window": {"from": "2026-12-03", "to": "2026-12-09"},
        "revision": {"sha": None, "pinned": False, "unreadable_sessions": 0},
        "pnl_basis_note": dr.PNL_BASIS_NOTE,
        "cost_assumptions": {"contracts": [], "after_costs_excludes": []},
        "strategy_summary": summary,
        "tenants": [],
    }
    text = dr.render_text(document)
    assert "깨끗한 날 1 / 2 (진행 중 3일 제외) (전략 tenant 의 날)" in text
    assert "깨끗한 날 4 / 5 (진행 중 6일 제외)" in text


def test_the_tenant_total_row_leaves_a_running_day_out_of_the_denominator(
    world: World,
) -> None:
    _preboot_session(world, "20261207")
    document, notes = _build(world, today=dt.date(2026, 12, 7))
    text = dr.render_text(document, notes=notes)
    section = text.split("[전략] " + STRATEGY_TREE, 1)[1].split("\n\n", 1)[0]
    row = next(line for line in section.splitlines() if line.startswith("합계"))
    assert "깨끗 2/4 (진행 중 1일 제외)" in row


# --------------------------------------------------------------------------- #
# 사람이 읽는 표 · 내보내기
# --------------------------------------------------------------------------- #


def test_the_table_opens_with_the_revision_window_and_clean_days(
    world: World,
) -> None:
    """맨 위 세 줄 — 고정 리비전 · 구간 · 깨끗한 날."""
    document, notes = _build(world)
    text = dr.render_text(document, notes=notes)
    assert "리비전: " + REVISION + " (고정됨)" in text
    assert "구간: 2026-12-03 ~ 2026-12-09 · 깨끗한 날" in text
    assert dr.PNL_BASIS_NOTE in text


def test_the_totals_row_shows_the_holding_and_the_unresolved_count(
    world: World,
) -> None:
    """합계 줄은 마지막 날의 보유와 구간의 미해결 수를 적는다 — 빈 칸이 아니다."""
    document, notes = _build(world)
    lines = [
        line.split()
        for line in dr.render_text(document, notes=notes).splitlines()
        if line.startswith("합계")
    ]
    strategy = [cells for cells in lines if cells[1] == "깨끗" and cells[2] == "3/5"]
    # 합계 · 깨끗 3/5 · 진입 3 · 청산 2 · 왕복 2 · 승 1 · 손익 500 · 비용 후 모름
    # (이 세계의 종목은 계약 규격에 없어 율이 미설정이다) · 보유 1 · 미해결 1
    assert strategy == [
        ["합계", "깨끗", "3/5", "3", "2", "2", "1", "500", "—", "1", "1"]
    ]


def test_the_totals_row_prints_the_documents_own_window_cells(world: World) -> None:
    """#1358: 합계 줄은 문서의 ``totals`` 를 읽는다 — 날짜 행을 다시 세지 않는다.

    문서의 네 칸을 바꿔 적으면 줄도 그 값을 적는다. 다시 센다면 3 · 2 · 1 · 1 이 나온다.
    """
    document, notes = _build(world)
    _tenant(document, STRATEGY_TREE)["totals"].update(
        {"entries": 9, "exits": 8, "holding_at_close": None, "unresolved_count": 7}
    )
    lines = [
        line.split()
        for line in dr.render_text(document, notes=notes).splitlines()
        if line.startswith("합계")
    ]
    strategy = [cells for cells in lines if cells[1] == "깨끗" and cells[2] == "3/5"]
    assert strategy == [
        ["합계", "깨끗", "3/5", "9", "8", "2", "1", "500", "—", "—", "7"]
    ]


def test_the_table_says_decided_and_sent_for_a_signal_only_tenant(
    world: World,
) -> None:
    """운영자가 «깨끗한 날» 을 거래 진척으로 읽지 않게, 그 줄이 말로 적힌다."""
    document, notes = _build(world)
    text = dr.render_text(document, notes=notes)
    assert "[신호만] cp3-setup-d-long" in text
    assert "결정(제안) 2 · 전송 0" in text
    assert "전송 SYNTHETIC · 역할 신호만" in text


def test_the_table_shows_the_closing_rules_and_the_unresolved_order(
    world: World,
) -> None:
    document, notes = _build(world)
    text = dr.render_text(document, notes=notes)
    assert f"청산 규칙: {TARGET_RULE} 1" in text
    assert f"청산 규칙: {STOP_RULE} 1" in text
    assert "미해결 SELL 1주" in text
    # M5 의 상태판과 **같은** 문구다 — 두 화면이 다른 말을 하지 않게 그 함수를 쓴다.
    assert "포지션 값 없음 2(QUANTITY_UNSETTLED 2) → 손절 · 목표 평가 불가" in text
    assert "부팅 거부 — release digest BEHIND" in text


def test_export_writes_the_same_document_beside_the_other_exports(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``export-days`` 는 ``export-symbols`` 와 같은 디렉터리에 쓴다."""
    out = tmp_path / "out"
    monkeypatch.setenv(dr.SESSION_REF_ENV, str(world.pin))
    monkeypatch.setenv(export_bars.PROJECTION_DIR_ENV, str(out))
    code = dr.main(
        [
            "--export",
            "--state-dir",
            str(world.cfg.state_dir),
            "--from",
            WINDOW_FROM.isoformat(),
            "--to",
            WINDOW_TO.isoformat(),
            "--bars-dir",
            str(world.bars_dir),
        ]
    )
    assert code == 0
    written = json.loads(dr.document_path(out).read_text(encoding="utf-8"))
    assert written["schema"] == dr.DAYS_SCHEMA
    assert written["window"] == {"from": "2026-12-03", "to": "2026-12-09"}


def test_the_cli_wires_the_day_command(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`sts tos day --json` 이 계약 문서를 낸다 — click 래퍼까지 한 번 지난다."""
    from click.testing import CliRunner

    from cli.main import cli

    monkeypatch.setenv(dr.SESSION_REF_ENV, str(tmp_path / "absent-ref"))
    monkeypatch.delenv(export_bars.PROJECTION_DIR_ENV, raising=False)
    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "day",
            "--state-dir",
            str(world.cfg.state_dir),
            "--from",
            WINDOW_FROM.isoformat(),
            "--to",
            WINDOW_TO.isoformat(),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    document = json.loads(result.output)
    assert document["schema"] == dr.DAYS_SCHEMA
    assert document["revision"]["pinned"] is False


def test_the_document_carries_no_host_path(world: World) -> None:
    """이 문서는 대시보드가 그대로 브라우저에 보낸다 — 경로가 섞이면 가려진다."""
    document = _document(world)
    assert str(world.cfg.state_dir) not in json.dumps(document, ensure_ascii=False)


def _run(world: World, monkeypatch: pytest.MonkeyPatch) -> tuple[str, int]:
    monkeypatch.setenv(dr.SESSION_REF_ENV, str(world.pin))
    return dr.run(
        state_dir=str(world.cfg.state_dir),
        date_from=WINDOW_FROM.isoformat(),
        date_to=WINDOW_TO.isoformat(),
        config_dir=world.trees,
        bars_dir=world.bars_dir,
    )


def test_a_leaf_whose_fills_cannot_be_read_is_blocking(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """체결을 못 읽으면 그 tenant 의 수가 «모름» 이다 — 사유와 함께 종료코드 1."""
    leaf = world.cfg.state_dir / f"{STRATEGY_TREE}-data" / STRATEGY_SYMBOL
    (leaf / si.EVIDENCE_FILE_NAME).write_text("not a sqlite file", encoding="utf-8")

    text, code = _run(world, monkeypatch)

    assert code == 1
    assert "체결을 읽지 못했다" in text
    assert "✗" in text
    # 읽지 못한 tenant 는 0 원 · 깨끗한 날로 적히지 않는다 — 셀 수 없다고 적힌다.
    tenant = _tenant(_document(world), STRATEGY_TREE)
    assert tenant["error"] is not None
    assert tenant["totals"]["days_clean"] == 0
    assert tenant["totals"]["pnl_krw"] is None
    assert all(day["pnl_krw"] is None for day in tenant["days"])
    assert dr.clean_days(_document(world)) == (0, 5, 0)


def test_a_leaf_the_runner_named_but_that_is_gone_says_where_to_look(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """구간 경계에 잎을 새로 열면 그 전 잎은 보관으로 간다 — 사유가 그 자리를 가리킨다."""
    leaf = world.cfg.state_dir / f"{STRATEGY_TREE}-data" / STRATEGY_SYMBOL
    for name in (si.EVIDENCE_FILE_NAME, si.MARKETFEED_FILE_NAME, si.INBOX_FILE_NAME):
        (leaf / name).unlink()

    text, code = _run(world, monkeypatch)

    assert code == 1
    assert "보관으로 옮겨진 잎일 수 있다" in text


def test_a_booted_day_with_no_record_in_any_generation_is_unknown(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """부팅한 날의 기록이 어느 세대에도 없으면 «거래 0 · 깨끗» 이 아니라 모름이다."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(
        parent / STRATEGY_SYMBOL,
        STRATEGY_SYMBOL,
        [bar for bar in STRATEGY_BARS if bar.day == "20261203"],
    )

    text, code = _run(world, monkeypatch)

    assert code == 1
    assert "어느 세대에도" in text
    tenant = _tenant(_document(world), STRATEGY_TREE)
    for date in ("2026-12-04", "2026-12-07", "2026-12-09"):
        day = _day(tenant, date)
        assert day["boot"] == dr.BOOT_OK
        assert day["pnl_krw"] is None
        assert day["clean"] is False
        assert day["leaf_generation"] is None
        assert "셀 수 없다" in day["leaf_generation_note"]
    # 그 전 날(기록이 있는 날)은 그대로 세어진다.
    assert _day(tenant, "2026-12-03")["pnl_krw"] == TARGET_KRW - ENTRY_KRW
    assert dr.clean_days(_document(world)) == (1, 5, 0)


# --------------------------------------------------------------------------- #
# 잎 세대 — 재창세 전의 날을 새 잎에서 읽지 않는다
# --------------------------------------------------------------------------- #

ARCHIVE_TAG = "pre-rules-20261205"


def regenesis(
    world: World,
    *,
    early: list[Bar],
    late: list[Bar],
    tag: str = ARCHIVE_TAG,
) -> None:
    """라이브 잎을 보관으로 옮기고 **같은 자리**에 새 잎을 만든다(규칙을 바꾼 날의 모양)."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(parent / "archive" / f"{STRATEGY_SYMBOL}.{tag}", STRATEGY_SYMBOL, early)
    write_leaf(parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, late)


def test_days_before_a_regenesis_are_read_from_the_archived_generation(
    world: World,
) -> None:
    """세션이 적은 잎 경로는 재창세 뒤에도 그대로다 — 그 전 날은 보관된 세대에서 읽는다."""
    regenesis(
        world,
        early=[bar for bar in STRATEGY_BARS if bar.day in ("20261203", "20261204")],
        late=[bar for bar in STRATEGY_BARS if bar.day in ("20261207", "20261209")],
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    early = _day(tenant, "2026-12-03")
    assert early["leaf_generation"] == ARCHIVE_TAG
    assert (early["round_trips"], early["wins"]) == (1, 1)
    assert early["pnl_krw"] == TARGET_KRW - ENTRY_KRW
    assert _day(tenant, "2026-12-04")["pnl_krw"] == STOP_KRW - ENTRY_KRW
    assert _day(tenant, "2026-12-07")["leaf_generation"] == dr.LIVE_GENERATION
    assert [gen["tag"] for gen in tenant["generations"]] == [
        ARCHIVE_TAG,
        dr.LIVE_GENERATION,
    ]
    assert tenant["generations"][0]["from"] == "2026-12-03"
    assert tenant["generations"][0]["to"] == "2026-12-04"
    # 구간의 왕복과 손익이 두 세대에 걸쳐 그대로 선다.
    assert tenant["totals"]["round_trips"] == 2
    assert tenant["totals"]["pnl_krw"] == (TARGET_KRW - ENTRY_KRW) + (
        STOP_KRW - ENTRY_KRW
    )


def test_holding_and_fifo_do_not_cross_a_generation_boundary(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """새 잎은 빈 장부로 시작한다 — 이전 세대의 보유를 이어받지 않고, 그 사실을 적는다."""
    regenesis(
        world,
        early=[
            Bar(
                "20261203",
                "0900",
                PROPOSAL_OUTCOME,
                send=("e-1", "BUY", ENTRY_KRW),
                ack="21",
                fill_krw=ENTRY_KRW,
            ),
            Bar("20261204", "0900"),
        ],
        late=[
            Bar(
                "20261207",
                "0900",
                PROPOSAL_OUTCOME,
                send=("l-1", "BUY", ENTRY_KRW),
                ack="22",
                fill_krw=ENTRY_KRW,
            ),
            Bar(
                "20261207",
                "1000",
                PROPOSAL_OUTCOME,
                send=("l-2", "SELL", TARGET_KRW),
                ack="23",
                fill_krw=TARGET_KRW,
            ),
        ],
    )
    text, _ = _run(world, monkeypatch)
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert _day(tenant, "2026-12-03")["holding_at_close"] == 1
    assert _day(tenant, "2026-12-04")["holding_at_close"] == 1
    new_leaf = _day(tenant, "2026-12-07")
    assert new_leaf["holding_at_close"] == 0
    assert (new_leaf["round_trips"], new_leaf["pnl_krw"]) == (
        1,
        TARGET_KRW - ENTRY_KRW,
    )
    assert "새 잎" in new_leaf["leaf_generation_note"]
    assert ARCHIVE_TAG in new_leaf["leaf_generation_note"]
    assert "미청산 1주로 끝났다" in new_leaf["leaf_generation_note"]
    # 이전 세대가 남긴 것은 그 날을 깨끗한 날에서 뺀다.
    assert new_leaf["clean"] is False
    assert "미청산 1주로 끝났다" in text


def test_two_generations_on_one_day_show_both_parts(world: World) -> None:
    """장중에 잎을 새로 열면 한 날에 두 세대다 — 수는 합치고 그 사실을 적는다."""
    regenesis(
        world,
        early=[
            Bar(
                "20261203",
                "0900",
                PROPOSAL_OUTCOME,
                send=("m-1", "BUY", ENTRY_KRW),
                ack="31",
                fill_krw=ENTRY_KRW,
            ),
            Bar(
                "20261203",
                "1000",
                PROPOSAL_OUTCOME,
                send=("m-2", "SELL", TARGET_KRW),
                ack="32",
                fill_krw=TARGET_KRW,
            ),
        ],
        late=[
            Bar(
                "20261203",
                "1300",
                PROPOSAL_OUTCOME,
                send=("m-3", "BUY", ENTRY_KRW),
                ack="33",
                fill_krw=ENTRY_KRW,
            ),
            Bar(
                "20261203",
                "1400",
                PROPOSAL_OUTCOME,
                send=("m-4", "SELL", TARGET_KRW),
                ack="34",
                fill_krw=TARGET_KRW,
            ),
        ],
    )
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")

    assert (day["entries"], day["exits"], day["round_trips"]) == (2, 2, 2)
    assert day["pnl_krw"] == 2 * (TARGET_KRW - ENTRY_KRW)
    assert day["holding_at_close"] == 0
    assert day["leaf_generation"] is None
    assert "한 날에 세대 2개" in day["leaf_generation_note"]
    assert ARCHIVE_TAG in day["leaf_generation_note"]


def test_an_archive_directory_that_is_not_a_leaf_is_a_note(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """보관 밑의 디렉터리가 잎이 아니면 세대로 세지 않고 그 사실만 적는다."""
    archive = world.cfg.state_dir / f"{STRATEGY_TREE}-data" / "archive"
    (archive / f"{STRATEGY_SYMBOL}.half-moved").mkdir(parents=True)

    text, code = _run(world, monkeypatch)

    assert code == 0
    assert "half-moved" in text
    assert "잎이 아니다" in text
    tenant = _tenant(_document(world), STRATEGY_TREE)
    assert [gen["tag"] for gen in tenant["generations"]] == [dr.LIVE_GENERATION]
    assert tenant["totals"]["days_clean"] == 3


# --------------------------------------------------------------------------- #
# 아직 판정할 수 없는 날 · 구간 밖 미해결 · 집계 밖 체결 · 리비전
# --------------------------------------------------------------------------- #


def _preboot_session(world: World, day: str) -> None:
    """그 날의 세션을 «아직 부팅 전» 모양으로 다시 쓴다."""
    sessions_root = world.cfg.state_dir / sb.load_config().tenant_sessions_subdir
    shutil.rmtree(sessions_root / f"stock-{STRATEGY_SYMBOL}-r1-{day}")
    write_session(
        sessions_root,
        label=f"stock-{STRATEGY_SYMBOL}-r1",
        day=day,
        spec=TreeSpec(
            tree_id=STRATEGY_TREE,
            market="stock",
            symbol=STRATEGY_SYMBOL,
            environment="MOCK_VTS",
        ),
        leaf=world.cfg.state_dir / f"{STRATEGY_TREE}-data" / STRATEGY_SYMBOL,
        outcome="preboot",
    )


def test_a_session_that_has_not_booted_yet_today_is_not_judged(world: World) -> None:
    """오늘 아침의 세션은 «깨끗» 도 «더럽» 도 아니다 — 분모에서 뺀다."""
    _preboot_session(world, "20261207")
    document, notes = _build(world, today=dt.date(2026, 12, 7))
    tenant = _tenant(document, STRATEGY_TREE)
    today = _day(tenant, "2026-12-07")

    assert today["boot"] == dr.BOOT_RUNNING
    assert "아직 부팅 전" in today["boot_reason"]
    assert today["clean"] is None
    # 아직 아무 체결도 없는 진행 중인 날의 손익은 0 이 아니라 모름이다.
    assert today["pnl_krw"] is None
    assert dr.clean_days(document) == (2, 4, 1)
    text = dr.render_text(document, notes=notes)
    assert "깨끗한 날 2 / 4 (진행 중 1일 제외)" in text
    assert "진행 중" in text


def test_a_past_day_that_never_booted_is_refused_not_running(world: World) -> None:
    """지난 날짜의 비종료 상태는 «도는 중» 이 아니다 — 그때 죽은 세션이다."""
    _preboot_session(world, "20261207")
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-07")

    assert day["boot"] == dr.BOOT_REFUSED
    assert "부팅 전에 끝났다" in day["boot_reason"]
    assert day["clean"] is False


UNDATED_SEND = [
    (
        3,
        "SEND_SEALED",
        {
            "kind": "SEND_SEALED",
            "send_seal": {
                "attempt_id": "x-1",
                "action": "NEW_ORDER",
                "outbound_side": "SELL",
                "outbound_quantity": "1",
                "outbound_price": str(TARGET_KRW * PRICE_SCALE),
                "instrument_key": {
                    "account": ACCOUNT,
                    "instrument": STRATEGY_SYMBOL,
                },
            },
        },
    )
]


def test_unresolved_orders_with_no_day_row_are_listed_at_the_window_level(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """날을 정할 수 없는 미해결과 구간 이전부터 열린 미해결은 버리지 않는다."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(
        parent / STRATEGY_SYMBOL,
        STRATEGY_SYMBOL,
        [
            # 구간(12-03~)보다 앞의 날에 열린 주문 — 행이 없어 날짜 표에 설 수 없다.
            Bar(
                "20261202",
                "0900",
                PROPOSAL_OUTCOME,
                send=("b-1", "BUY", ENTRY_KRW),
                ack="41",
            ),
            *STRATEGY_BARS,
        ],
        UNDATED_SEND,
    )

    text, code = _run(world, monkeypatch)
    tenant = _tenant(_document(world), STRATEGY_TREE)
    outside = tenant["unresolved_outside_days"]

    assert code == 0
    assert [(entry["date"], entry["why"]) for entry in outside] == [
        ("2026-12-02", dr.OUTSIDE_BEFORE),
        (None, dr.OUTSIDE_UNDATED),
    ]
    assert outside[0]["side"] == "BUY"
    assert outside[1]["side"] == "SELL"
    # 둘 다 라이브 세대의 것이고 판정을 바꾼다 — 날을 모르는 쪽은 모든 날을 뺀다.
    assert [(entry["generation_state"], entry["taints"]) for entry in outside] == [
        (dr.GENERATION_LIVE, True),
        (dr.GENERATION_LIVE, True),
    ]
    # 보수적으로: 풀리지 않은 미해결이 있는 tenant 의 날은 깨끗한 날에 넣지 않는다.
    assert tenant["totals"]["days_clean"] == 0
    assert all(day["clean"] is False for day in tenant["days"])
    assert dr.clean_days(_document(world)) == (0, 5, 0)
    assert "날짜를 정할 수 없는 / 구간 이전부터 열린 미해결" in text
    assert "⚠ 깨끗 0/5" in text


STRAY_FILLS = [
    # 주문 없이 관측된 체결 — 방향을 모르니 집계에 들어가지 못한다.
    (
        3,
        "FILL_OBSERVED",
        {
            "attempt_id": "z-1",
            "broker_execution_id": "51",
            "trading_date": "20261204",
            "kind": "FULL_FILL",
            "filled_quantity": "1",
            "remaining_quantity": "0",
            "reason": "filled",
        },
    ),
    # 짝 없는 매도 — 이 잎에 대응하는 매수 체결이 없다.
    (
        4,
        "SEND_SEALED",
        {
            "kind": "SEND_SEALED",
            "send_seal": {
                "attempt_id": "z-2",
                "action": "NEW_ORDER",
                "outbound_side": "SELL",
                "outbound_quantity": "1",
                "outbound_price": str(TARGET_KRW * PRICE_SCALE),
                "instrument_key": {"account": ACCOUNT, "instrument": STRATEGY_SYMBOL},
            },
        },
    ),
    (
        5,
        "FILL_OBSERVED",
        {
            "attempt_id": "z-2",
            "broker_execution_id": "52",
            "trading_date": "20261207",
            "kind": "FULL_FILL",
            "filled_quantity": "1",
            "remaining_quantity": "0",
            "reason": "filled",
            "avg_execution_price": str(TARGET_KRW),
        },
    ),
]


def test_fills_outside_the_aggregate_reach_the_day_rows(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``perf`` 가 세지 못한 체결은 tenant 블록에 서고, 그 날은 깨끗한 날이 아니다."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, STRATEGY_BARS, STRAY_FILLS)

    text, code = _run(world, monkeypatch)
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert code == 0
    assert [(e["date"], e["qty"]) for e in tenant["unattributed_fills"]] == [
        ("2026-12-04", 1)
    ]
    assert "주문 방향 모름" in tenant["unattributed_fills"][0]["reason"]
    assert [(e["date"], e["qty"]) for e in tenant["unmatched_sell_fills"]] == [
        ("2026-12-07", 1)
    ]
    assert _day(tenant, "2026-12-04")["clean"] is False
    assert _day(tenant, "2026-12-07")["clean"] is False
    assert _day(tenant, "2026-12-03")["clean"] is True
    assert tenant["totals"]["days_clean"] == 1
    assert "집계 못 한 체결" in text
    assert "짝 없는 매도" in text


#: 거래일이 없는 집계 밖 체결 하나 — 주문(``SEND_SEALED``)이 없어 방향도 날도 모른다.
UNDATED_STRAY_FILL = [
    (
        3,
        "FILL_OBSERVED",
        {
            "attempt_id": "y-1",
            "broker_execution_id": "61",
            "kind": "FULL_FILL",
            "filled_quantity": "1",
            "remaining_quantity": "0",
            "reason": "filled",
        },
    )
]


def test_an_undated_stray_fill_in_a_live_generation_taints_every_day(
    world: World,
) -> None:
    """날을 모르는 집계 밖 체결은 라이브 세대에서 모든 날을 뺀다 — 칸이 그 판정과 같아야 한다.

    화면은 ``taints`` 가 참인 항목에만 경고를 단다. 모든 날을 빼면서 칸을 거짓으로 적으면
    운영자는 전부 더러운 표를 보고 그 원인 항목을 어디서도 찾지 못한다.
    """
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(
        parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, STRATEGY_BARS, UNDATED_STRAY_FILL
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    (entry,) = tenant["unattributed_fills"]
    assert (entry["date"], entry["generation_state"], entry["taints"]) == (
        None,
        dr.GENERATION_LIVE,
        True,
    )
    assert all(day["clean"] is False for day in tenant["days"])
    assert tenant["totals"]["days_clean"] == 0


def test_an_undated_stray_fill_in_an_archived_generation_taints_no_day(
    world: World,
) -> None:
    """보관된 세대의 날 모르는 집계 밖 체결은 어느 날도 빼지 않는다 — 칸도 판정과 같이 거짓."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(
        parent / "archive" / f"{STRATEGY_SYMBOL}.{ARCHIVE_TAG}",
        STRATEGY_SYMBOL,
        [*round_trip("20261203", "s1"), *round_trip("20261204", "s2")],
        UNDATED_STRAY_FILL,
    )
    write_leaf(parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, round_trip("20261207", "s3"))
    tenant = _tenant(_document(world), STRATEGY_TREE)

    (entry,) = tenant["unattributed_fills"]
    assert (entry["date"], entry["generation_state"], entry["taints"]) == (
        None,
        dr.GENERATION_ARCHIVED,
        False,
    )
    # 그 세대의 날은 그 세대의 기록으로 판정한다 — 12-08 은 부팅 거부, 12-09 는 기록 없음.
    assert [(day["date"], day["clean"]) for day in tenant["days"]] == [
        ("2026-12-03", True),
        ("2026-12-04", True),
        ("2026-12-07", True),
        ("2026-12-08", False),
        ("2026-12-09", False),
    ]


def test_a_session_whose_revision_cannot_be_read_breaks_the_pin(world: World) -> None:
    """«고정됨» 은 구간의 모든 세션이 그 커밋에서 돌았다는 뜻이다 — 읽히지 않으면 모른다."""
    sessions_root = world.cfg.state_dir / sb.load_config().tenant_sessions_subdir
    shutil.rmtree(sessions_root / f"stock-{STRATEGY_SYMBOL}-r1-20261204")
    write_session(
        sessions_root,
        label=f"stock-{STRATEGY_SYMBOL}-r1",
        day="20261204",
        spec=TreeSpec(
            tree_id=STRATEGY_TREE,
            market="stock",
            symbol=STRATEGY_SYMBOL,
            environment="MOCK_VTS",
        ),
        leaf=world.cfg.state_dir / f"{STRATEGY_TREE}-data" / STRATEGY_SYMBOL,
        outcome="ended",
        revision=None,
    )
    document, notes = _build(world)

    assert document["revision"]["unreadable_sessions"] == 1
    assert document["revision"]["pinned"] is False
    assert "리비전을 읽지 못한 세션 1" in dr.render_text(document, notes=notes)


def test_a_new_leaf_without_a_bar_yet_is_a_note_not_a_failure(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """규칙을 바꿔 새로 연 잎은 첫 봉 전까지 결정 리더가 거부한다 — 체결 수는 그대로 참이다.

    그것으로 종료코드 1 을 내면 구간 경계마다(잎을 새로 여는 날마다) 종료코드를 못 쓴다.
    """
    leaf = world.cfg.state_dir / f"{CANARY_TREE}-data" / CANARY_SYMBOL
    (leaf / si.MARKETFEED_FILE_NAME).unlink()

    text, code = _run(world, monkeypatch)

    assert code == 0
    assert "결정 기록을 읽지 못했다" in text
    assert "✗" not in text
    # 체결 쪽은 그대로 — 카나리아의 왕복과 손익이 사라지지 않는다.
    document, _ = _build(world)
    assert _tenant(document, CANARY_TREE)["totals"]["round_trips"] == 1


# --------------------------------------------------------------------------- #
# 판정은 구간과 무관하다 — 라이브 세대의 미해결은 앞으로, 보관된 세대의 것은 이력
# --------------------------------------------------------------------------- #


def round_trip(
    day: str,
    prefix: str,
    *,
    open_at: str = "0900",
    close_at: str = "1000",
    exit_krw: int = TARGET_KRW,
) -> list[Bar]:
    """그 날 열고 그 날 닫는 왕복 하나 — attempt 는 ``prefix`` 로 가른다."""
    return [
        Bar(
            day,
            open_at,
            PROPOSAL_OUTCOME,
            send=(f"{prefix}-in", "BUY", ENTRY_KRW),
            ack=f"{prefix}-a",
            fill_krw=ENTRY_KRW,
        ),
        Bar(
            day,
            close_at,
            PROPOSAL_OUTCOME,
            send=(f"{prefix}-out", "SELL", exit_krw),
            ack=f"{prefix}-b",
            fill_krw=exit_krw,
        ),
    ]


def unresolved_send(day: str, minute: str, prefix: str, side: str = "SELL") -> Bar:
    """접수는 됐고 체결은 없는 주문 — ``perf`` 가 «미해결» 로 적는다(거래일은 ACK 가 말한다)."""
    return Bar(
        day,
        minute,
        PROPOSAL_OUTCOME,
        send=(f"{prefix}-open", side, TARGET_KRW),
        ack=f"{prefix}-c",
    )


def never_accepted_send(
    day: str,
    minute: str,
    prefix: str,
    *,
    partial_qty: str | None = None,
    egress_kind: str = "UNKNOWN",
    late_candidate: bool = False,
    unmatched_disposition: str | None = None,
    unmatched_kind: str = "ACK",
) -> Bar:
    """전송 결과가 불명이었다가 **브로커가 받지 않았다** 로 닫힌 주문.

    ``perf`` 는 이것을 «미해결» 이 아니라 «비체결 종료» 로 적는다 — 뒤에 채워지지
    않는다. 나머지 인자는 런타임이 그 판정을 **더 믿지 않는** 자리들이다: 관측된 부분
    체결, 뒤늦은 접수(``egress_kind``), 늦은 후보 행, 다시 연 결과 행.
    """
    return Bar(
        day,
        minute,
        PROPOSAL_OUTCOME,
        send=(f"{prefix}-never", "BUY", ENTRY_KRW),
        ack=f"{prefix}-u",
        egress_kind=egress_kind,
        reconciled="never_accepted",
        partial_qty=partial_qty,
        late_candidate=late_candidate,
        unmatched_disposition=unmatched_disposition,
        unmatched_kind=unmatched_kind,
    )


def write_generations(
    world: World, *, archived: dict[str, list[Bar]], live: list[Bar] | None = None
) -> None:
    """보관 세대 여럿과 라이브 잎 하나를 그 tenant 의 data 자리에 만든다."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    for tag, bars in archived.items():
        write_leaf(
            parent / "archive" / f"{STRATEGY_SYMBOL}.{tag}", STRATEGY_SYMBOL, bars
        )
    if live is not None:
        write_leaf(parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, live)


#: 보관된 잎에 미해결 하나(12-03) · 라이브 잎에 미해결 하나(12-09). 005930 카나리아의 모양이다.
HISTORY_WORLD: dict[str, Any] = {
    "archived": {
        "gen-old": [
            *round_trip("20261203", "o1"),
            unresolved_send("20261203", "1100", "o2"),
        ]
    },
    "live": [
        *round_trip("20261204", "l1"),
        *round_trip("20261207", "l2"),
        unresolved_send("20261209", "0900", "l3", side="BUY"),
    ],
}


def test_an_unresolved_order_in_an_archived_generation_is_history(world: World) -> None:
    """보관된 잎의 미해결은 그 세대가 산 날까지만 더럽힌다 — 뒷 세대의 날을 묶지 않는다.

    런타임은 보관 잎을 더 추적하지 않으므로 그 주문은 증거에서 결코 «해결됨» 이 될 수
    없다. 라이브처럼 끝없이 다루면 그 tenant 의 깨끗한 날이 영구히 0 이다. ``gen-old``
    는 12-03 하루만 살았으므로 그 날뿐이다.
    """
    write_generations(world, **HISTORY_WORLD)
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert len(_day(tenant, "2026-12-03")["unresolved"]) == 1
    assert _day(tenant, "2026-12-03")["clean"] is False
    assert _day(tenant, "2026-12-04")["clean"] is True
    assert _day(tenant, "2026-12-07")["clean"] is True
    # 라이브 세대의 미해결(12-09)은 그 날부터 앞으로 더럽힌다 — 그 날뿐이다(구간의 끝).
    assert _day(tenant, "2026-12-09")["clean"] is False
    assert tenant["totals"]["days_clean"] == 2


#: 운영이 쓰는 보관 이름 — ``<종목>.gen<N>.<보관한 날>`` (런북 §7.2-f-1).
STUCK_TAG = "gen3.20261209"

#: 12-04 의 진입 지정가가 접수 뒤 체결되지 않은 잎 — 그 뒤의 날은 손절·목표를 한 봉도
#: 평가하지 못한다(호스트 000660 의 12-07~12-09 모양 · #1348).
STUCK_BARS = [
    *round_trip("20261203", "t1"),
    unresolved_send("20261204", "0900", "t2", side="BUY"),
    *round_trip("20261207", "t3"),
    *round_trip("20261209", "t4"),
]


def archive_live_leaf(world: World, tag: str = STUCK_TAG) -> Path:
    """라이브 자리의 잎을 **내용을 바꾸지 않고** 보관 자리로 옮긴다 — 잎 교체의 앞 절반."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    moved = parent / "archive" / f"{STRATEGY_SYMBOL}.{tag}"
    moved.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(parent / STRATEGY_SYMBOL), str(moved))
    return moved


def _verdict_counts(document: dict[str, Any]) -> dict[str, Any]:
    """판정으로 읽히는 수 전부 — 날짜별 ``clean`` · tenant 합계 · 전략 합계."""
    tenant = _tenant(document, STRATEGY_TREE)
    return {
        "clean": [(day["date"], day["clean"]) for day in tenant["days"]],
        "totals": {
            key: tenant["totals"][key] for key in ("days_clean", "days_total", "days")
        },
        "strategy_summary": document["strategy_summary"]["days"],
        "clean_days": dr.clean_days(document),
    }


def test_archiving_a_stuck_leaf_does_not_change_a_past_days_verdict(
    world: World,
) -> None:
    """잎을 보관해도 그 세대가 살아 있던 날의 판정과 수는 그대로다(#1361).

    멎은 tenant 를 푸는 길은 잎 교체뿐인데, 그 조치가 멎어 있던 날들을 소급해서 깨끗하게
    만들면 같은 명령·같은 잎 입력에서 게이트 기록의 표가 재생성되지 않는다.
    """
    write_generations(world, archived={}, live=STUCK_BARS)
    before = _verdict_counts(_document(world))

    archive_live_leaf(world)
    after = _verdict_counts(_document(world))

    assert before["clean"] == [
        ("2026-12-03", True),
        ("2026-12-04", False),
        ("2026-12-07", False),
        ("2026-12-08", False),
        ("2026-12-09", False),
    ]
    assert before["totals"]["days_clean"] == 1
    assert after == before


def test_a_generation_opened_after_the_archived_one_is_judged_on_its_own(
    world: World,
) -> None:
    """새 잎은 빈 장부로 시작한다 — 보관된 세대의 미해결은 그 세대의 마지막 날이 끝이다."""
    write_generations(
        world,
        archived={
            "gen3.20261207": [
                *round_trip("20261203", "g1"),
                unresolved_send("20261204", "0900", "g2", side="BUY"),
                *round_trip("20261207", "g3"),
            ]
        },
        live=round_trip("20261209", "g4"),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert [(day["date"], day["clean"]) for day in tenant["days"]] == [
        ("2026-12-03", True),
        ("2026-12-04", False),
        ("2026-12-07", False),
        ("2026-12-08", False),
        ("2026-12-09", True),
    ]
    assert tenant["totals"]["days_clean"] == 2
    assert _day(tenant, "2026-12-09")["leaf_generation"] == dr.LIVE_GENERATION


def test_an_undated_unresolved_order_in_an_archived_generation_taints_its_days(
    world: World,
) -> None:
    """날을 정할 수 없는 미해결은 그 세대가 산 날 전부를 뺀다 — 보관이 그 수를 바꾸지 않는다.

    라이브였을 때 이 한 건은 모든 날을 뺐다(날을 모르니 어느 날일 수도 있다). 보관 뒤에
    아무 날도 빼지 않으면 같은 결손이다.
    """
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(
        parent / "archive" / f"{STRATEGY_SYMBOL}.{STUCK_TAG}",
        STRATEGY_SYMBOL,
        [
            *round_trip("20261203", "u1"),
            *round_trip("20261204", "u2"),
            *round_trip("20261207", "u3"),
        ],
        UNDATED_SEND,
    )
    write_leaf(parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, round_trip("20261209", "u4"))
    tenant = _tenant(_document(world), STRATEGY_TREE)

    (entry,) = tenant["unresolved_outside_days"]
    assert (entry["why"], entry["generation_state"], entry["taints"]) == (
        dr.OUTSIDE_UNDATED,
        dr.GENERATION_ARCHIVED,
        True,
    )
    assert [(day["date"], day["clean"]) for day in tenant["days"]] == [
        ("2026-12-03", False),
        ("2026-12-04", False),
        ("2026-12-07", False),
        ("2026-12-08", False),
        ("2026-12-09", True),
    ]
    assert tenant["totals"]["days_clean"] == 1


def test_a_live_unresolved_order_taints_the_days_after_it(world: World) -> None:
    """라이브 세대의 미해결은 뒷날에도 체결될 수 있다 — 그 뒤의 날을 깨끗한 날에서 뺀다."""
    write_generations(
        world,
        archived={},
        live=[
            *round_trip("20261203", "k1"),
            unresolved_send("20261204", "0900", "k2"),
            *round_trip("20261207", "k3"),
            *round_trip("20261209", "k4"),
        ],
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert [day["clean"] for day in tenant["days"]] == [
        True,
        False,
        False,
        False,
        False,
    ]
    assert tenant["totals"]["days_clean"] == 1


def _then_two_clean_days(opening: Bar) -> list[Bar]:
    """12-03 에 그 주문 하나 · 12-04 와 12-07 은 깨끗한 왕복만 — 라이브 잎 하나."""
    return [opening, *round_trip("20261204", "z1"), *round_trip("20261207", "z2")]


CLEAN_AFTER = ("2026-12-04", "2026-12-07")


def test_an_order_closed_as_never_sent_taints_only_its_own_day(world: World) -> None:
    """런타임이 «브로커가 받지 않았다» 로 닫은 주문은 그 날만 더럽힌다.

    ``perf`` 가 «비체결 종료» 로 적는 이 attempt 는 뒤에 채워질 수 없다. 라이브
    미해결처럼 앞으로 더럽히면 그 뒤의 모든 날이 영영 깨끗한 날에서 빠진다.
    """
    write_generations(
        world,
        archived={},
        live=_then_two_clean_days(never_accepted_send("20261203", "0900", "n1")),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    (entry,) = _day(tenant, "2026-12-03")["unresolved"]
    assert "전송되지 않음" in entry["reason"]
    # 내부 표식은 계약에 없다 — 문서로 새어 나가면 안 된다.
    assert dr.STILL_OPEN_KEY not in entry
    assert _day(tenant, "2026-12-03")["clean"] is False
    assert [_day(tenant, date)["clean"] for date in CLEAN_AFTER] == [True, True]


def test_a_never_sent_order_before_the_window_does_not_taint_it(world: World) -> None:
    """그 날이 구간 밖이면 목록에는 서되 이 구간의 깨끗한 날 수를 바꾸지 않는다."""
    write_generations(
        world,
        archived={},
        live=_then_two_clean_days(never_accepted_send("20261203", "0900", "n1")),
    )
    tenant = _tenant(_document(world, start=dt.date(2026, 12, 4)), STRATEGY_TREE)

    assert [
        (entry["why"], entry["taints"]) for entry in tenant["unresolved_outside_days"]
    ] == [(dr.OUTSIDE_BEFORE, False)]
    assert dr.STILL_OPEN_KEY not in tenant["unresolved_outside_days"][0]
    assert [_day(tenant, date)["clean"] for date in CLEAN_AFTER] == [True, True]


def test_a_genuinely_unresolved_live_order_still_taints_forward(world: World) -> None:
    """접수는 됐고 체결은 모르는 주문은 그대로다 — 그 날과 뒤의 모든 날을 뺀다."""
    write_generations(
        world,
        archived={},
        live=_then_two_clean_days(unresolved_send("20261203", "0900", "u1")),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert _day(tenant, "2026-12-03")["clean"] is False
    assert [_day(tenant, date)["clean"] for date in CLEAN_AFTER] == [False, False]


def test_a_never_sent_order_with_a_partial_fill_still_taints_forward(
    world: World,
) -> None:
    """부분 체결이 관측됐으면 «받지 않았다» 를 믿지 않는다 — 채워진 수량이 있다."""
    write_generations(
        world,
        archived={},
        live=_then_two_clean_days(
            never_accepted_send("20261203", "0900", "p1", partial_qty="1")
        ),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    (entry,) = _day(tenant, "2026-12-03")["unresolved"]
    assert "부분 체결" in entry["reason"]
    assert _day(tenant, "2026-12-03")["clean"] is False
    assert [_day(tenant, date)["clean"] for date in CLEAN_AFTER] == [False, False]


#: 런타임이 «브로커가 받지 않았다» 판정을 **더 믿지 않는** 세 자리. 포지션 리더
#: (`tos_runtime.riskstate.position`)가 보는 것과 같다: 뒤늦은 접수, 늦은 후보 행,
#: 그리고 DUPLICATE 가 아닌 `RESULT_UNMATCHED` 행.
RETRACTED = {
    "뒤늦은 접수": {"egress_kind": "ACK"},
    "늦은 후보 행": {"late_candidate": True},
    "다시 연 결과 행": {"unmatched_disposition": "ORPHAN_NO_RESERVATION"},
}


@pytest.mark.parametrize("why", sorted(RETRACTED))
def test_a_never_sent_verdict_the_runtime_retracted_still_taints_forward(
    world: World, why: str
) -> None:
    """런타임이 수량을 다시 미결로 두는 주문은 일지에서도 뒷날을 더럽힌다.

    포지션 리더는 이 셋 중 하나라도 있으면 «받지 않았다» 판정을 쓰지 않고 그 수량을
    그대로 미결로 센다. 일지만 닫힌 것으로 읽으면 브로커에 살아 있을 수 있는 주문이
    «없던 일» 이 된다.
    """
    write_generations(
        world,
        archived={},
        live=_then_two_clean_days(
            never_accepted_send("20261203", "0900", "r1", **RETRACTED[why])
        ),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert _day(tenant, "2026-12-03")["clean"] is False
    assert [_day(tenant, date)["clean"] for date in CLEAN_AFTER] == [False, False]


#: 이미 적용한 결과의 **재전달** — 런타임도 이 행으로는 attempt 를 열지 않는다.
#: DUPLICATE 로 처분된 행이거나, 적용된 결과와 네 칸 서명이 같은 행이다.
REDELIVERED = {
    "DUPLICATE 처분": {"unmatched_disposition": "DUPLICATE"},
    "같은 서명": {
        "unmatched_disposition": "ORPHAN_NO_RESERVATION",
        "unmatched_kind": "UNKNOWN",
    },
}


@pytest.mark.parametrize("why", sorted(REDELIVERED))
def test_a_redelivered_unmatched_row_does_not_retract_the_verdict(
    world: World, why: str
) -> None:
    """재전달된 결과 행은 attempt 를 열지 않는다 — 그것까지 열면 다시 뒷날이 영영 묶인다."""
    write_generations(
        world,
        archived={},
        live=_then_two_clean_days(
            never_accepted_send("20261203", "0900", "d1", **REDELIVERED[why])
        ),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert _day(tenant, "2026-12-03")["clean"] is False
    assert [_day(tenant, date)["clean"] for date in CLEAN_AFTER] == [True, True]


WINDOWS = (
    (dt.date(2026, 12, 3), dt.date(2026, 12, 9)),
    # 보관된 세대의 미해결(12-03)이 `--from` 보다 앞인 구간.
    (dt.date(2026, 12, 4), dt.date(2026, 12, 9)),
    # 라이브 세대의 미해결(12-09)이 `--to` 보다 뒤인 구간.
    (dt.date(2026, 12, 3), dt.date(2026, 12, 7)),
    (dt.date(2026, 12, 4), dt.date(2026, 12, 7)),
)

#: 구간이 달라도 같아야 하는 칸들.
WINDOW_INVARIANT = ("clean", "pnl_krw", "holding_at_close", "round_trips", "unresolved")


def test_a_days_cells_do_not_depend_on_the_window(world: World) -> None:
    """같은 날은 어떤 `--from`/`--to` 로 봐도 같다 — 구간이 판정의 입력이면 누적 수가 흔들린다."""
    write_generations(world, **HISTORY_WORLD)
    documents = {
        window: _document(world, start=window[0], end=window[1]) for window in WINDOWS
    }

    for one, two in itertools.combinations(WINDOWS, 2):
        for tree in (STRATEGY_TREE, CANARY_TREE, FUTURES_TREE):
            left = {day["date"]: day for day in _tenant(documents[one], tree)["days"]}
            right = {day["date"]: day for day in _tenant(documents[two], tree)["days"]}
            shared = sorted(set(left) & set(right))
            assert shared, (tree, one, two)
            for date in shared:
                assert [left[date][cell] for cell in WINDOW_INVARIANT] == [
                    right[date][cell] for cell in WINDOW_INVARIANT
                ], (tree, date, one, two)


def test_an_order_dated_after_the_window_does_not_taint_the_days_before_it(
    world: World,
) -> None:
    """구간 뒤의 날에 열린 미해결은 그 전 날들을 더럽히지 않는다 — 목록에는 그대로 선다."""
    document, notes = _build(world, end=dt.date(2026, 12, 7))
    tenant = _tenant(document, STRATEGY_TREE)
    outside = tenant["unresolved_outside_days"]

    assert [(entry["why"], entry["taints"]) for entry in outside] == [
        (dr.OUTSIDE_AFTER, False)
    ]
    assert [day["clean"] for day in tenant["days"]] == [True, True, True]
    assert tenant["totals"]["days_clean"] == 3
    assert dr.HISTORY_NOTE in dr.render_text(document, notes=notes)


def test_the_outside_list_says_whose_generation_and_whether_it_counts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """구간 밖 미해결의 각 건에 세대 상태와 판정 영향이 붙는다 — 이력은 수를 바꾸지 않는다."""
    write_generations(
        world,
        # 구간(12-03~)보다 앞의 날에 열렸고, 그 잎은 보관됐다 — 이력이다.
        archived={"gen-old": [unresolved_send("20261202", "0900", "h1")]},
        live=STRATEGY_BARS,
    )

    text, code = _run(world, monkeypatch)
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert code == 0
    assert [
        (entry["generation_state"], entry["taints"], entry["why"])
        for entry in tenant["unresolved_outside_days"]
    ] == [(dr.GENERATION_ARCHIVED, False, dr.OUTSIDE_BEFORE)]
    # 이력은 그 tenant 의 깨끗한 날 수를 바꾸지 않고, 합계에 경고도 붙이지 않는다.
    assert tenant["totals"]["days_clean"] == 3
    assert dr.HISTORY_NOTE in text
    assert "⚠ 깨끗" not in text


def test_a_generation_left_open_is_not_hidden_by_an_overlapping_one(
    world: World,
) -> None:
    """A 가 미청산으로 끝나고 B 가 다음 날 하루만 돌고 같은 날 또 새 잎이 열린 모양.

    경계를 날로 덮어쓰면 (A,B) 가 (B,live) 에 가려져 A 의 미청산이 사라지고 그 날이
    «깨끗» 으로 읽혔다(2차 리뷰 MEDIUM-1).
    """
    write_generations(
        world,
        archived={
            # A — 12-03 에 매수만 체결되고 끝난다(미청산 1).
            "gen-a": [
                Bar(
                    "20261203",
                    "0900",
                    PROPOSAL_OUTCOME,
                    send=("a1-in", "BUY", ENTRY_KRW),
                    ack="a1-a",
                    fill_krw=ENTRY_KRW,
                )
            ],
            # B — 12-04 오전만 돌고 비어서 끝난다.
            "gen-b": round_trip("20261204", "b1", open_at="1000", close_at="1100"),
        },
        # 같은 날 오후에 또 새 잎.
        live=round_trip("20261204", "c1", open_at="1300", close_at="1400"),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)
    day = _day(tenant, "2026-12-04")

    assert [gen["tag"] for gen in tenant["generations"]] == [
        "gen-a",
        "gen-b",
        dr.LIVE_GENERATION,
    ]
    assert "gen-a" in day["leaf_generation_note"]
    assert "미청산 1주로 끝났다" in day["leaf_generation_note"]
    # 그 미청산은 한 번만 센다 — 세대를 쌍마다 더하면 1 주가 2 주가 된다.
    assert day["leaf_generation_note"].count("미청산") == 1
    assert day["clean"] is False


def test_an_intraday_chain_leaves_its_open_quantity_on_its_own_day(
    world: World,
) -> None:
    """장중에 잎을 새로 연 날의 미청산은 **그 날**에 선다 — 며칠 뒤의 새 잎 경계가 아니다.

    한 세대의 후임은 «그 세대가 끝난 뒤에 처음 시작한 세대» 다. 끝난 날보다 앞서 시작한
    세대를 건너뛰면 그 날 남긴 미청산이 다음 거래일의 경계에 적혀 엉뚱한 날이 깨끗한
    날에서 빠진다(호스트 000660 · 005380 의 11-20 세대 사슬에서 관측).
    """
    write_generations(
        world,
        archived={
            # 오전 — 매수만 체결되고 끝난다(미청산 1).
            "morning": [
                Bar(
                    "20261203",
                    "0900",
                    PROPOSAL_OUTCOME,
                    send=("i1-in", "BUY", ENTRY_KRW),
                    ack="i1-a",
                    fill_krw=ENTRY_KRW,
                )
            ],
            # 같은 날 오후에 또 새 잎 — 왕복 하나로 비어서 끝난다.
            "afternoon": round_trip("20261203", "i2", open_at="1300", close_at="1400"),
        },
        live=round_trip("20261207", "i3"),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)
    same_day, later = _day(tenant, "2026-12-03"), _day(tenant, "2026-12-07")

    assert "미청산 1주로 끝났다" in same_day["leaf_generation_note"]
    assert same_day["clean"] is False
    assert "미청산" not in (later["leaf_generation_note"] or "")
    assert later["clean"] is True


def test_same_day_generations_are_ordered_by_their_first_bar_not_by_tag(
    world: World,
) -> None:
    """꼬리표 이름은 순서가 아니다 — 한 날에 걸친 세대는 첫 봉 시각으로 세운다."""
    write_generations(
        world,
        archived={
            "zz-morning": round_trip("20261203", "m1", open_at="0900", close_at="1000"),
            "aa-afternoon": round_trip(
                "20261203", "m2", open_at="1300", close_at="1400"
            ),
        },
        live=round_trip("20261204", "m3"),
    )
    tenant = _tenant(_document(world), STRATEGY_TREE)

    assert [gen["tag"] for gen in tenant["generations"]] == [
        "zz-morning",
        "aa-afternoon",
        dr.LIVE_GENERATION,
    ]
    assert (
        "한 날에 세대 2개: `zz-morning` · `aa-afternoon`"
        in _day(tenant, "2026-12-03")["leaf_generation_note"]
    )


def test_a_second_month_leaf_of_a_futures_tree_is_not_also_called_live(
    world: World,
) -> None:
    """선물 트리는 월물마다 잎이 하나다 — 롤 뒤의 두 잎을 다 `live` 로 적지 않는다."""
    spec = TreeSpec(
        tree_id=FUTURES_TREE,
        market="futures",
        symbol="A00002",
        environment="SYNTHETIC",
    )
    rolled = write_leaf(
        world.cfg.state_dir / f"{FUTURES_TREE}-data" / "A00002",
        "A00002",
        [Bar("20261204", "0900", PROPOSAL_OUTCOME, halt="STAGE_DENIED")],
    )
    write_session(
        world.cfg.state_dir / sb.load_config().tenant_sessions_subdir,
        label="long",
        day="20261204",
        spec=spec,
        leaf=rolled,
        outcome="ended",
    )
    tags = [
        gen["tag"] for gen in _tenant(_document(world), FUTURES_TREE)["generations"]
    ]

    assert len(tags) == 2
    assert tags.count(dr.LIVE_GENERATION) == 1
    assert "A00002" in tags or "A00001" in tags


# --------------------------------------------------------------------------- #
# 종료 점검 — 그 저녁 브로커가 말한 것 (리뷰 M3 · 런북 §7.2-f-2)
# --------------------------------------------------------------------------- #


def _sessions_root(world: World) -> Path:
    return world.cfg.state_dir / sb.load_config().tenant_sessions_subdir


def write_end_check(
    world: World,
    day: str,
    *,
    label: str = f"stock-{STRATEGY_SYMBOL}-r1",
    outcome: str = dr.END_CHECK_FLAT,
    holding_qty: int | None = 0,
    open_order_count: int | None = 0,
    reason: str | None = None,
    schema: str | None = dr.END_CHECK_SCHEMA,
    body: str | None = None,
) -> Path:
    """래퍼가 쓰는 그 문서 — 전부 지어낸 값이다(계좌도 지문도 없다)."""
    path = _sessions_root(world) / f"{label}-{day}" / dr.END_CHECK_FILE
    if body is not None:
        path.write_text(body, encoding="utf-8")
        return path
    path.write_text(
        json.dumps(
            {
                "schema": schema,
                "tenant": "STOCK",
                "symbol": STRATEGY_SYMBOL,
                "trading_date": f"{day[:4]}-{day[4:6]}-{day[6:]}",
                "checked_at": f"{day[:4]}-{day[4:6]}-{day[6:]}T15:45:00+09:00",
                "outcome": outcome,
                "rc": 0,
                "holding_qty": holding_qty,
                "open_order_count": open_order_count,
                "reason": reason,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_m3_a_day_with_no_record_carries_null_and_keeps_its_verdict(
    world: World,
) -> None:
    """이 점검 전의 날을 뒤늦게 더럽히지 않는다 — `null` 은 판정에 영향이 없다."""
    document = _document(world)
    tenant = _tenant(document, STRATEGY_TREE)
    assert [day["end_check"] for day in tenant["days"]] == [None] * 5
    assert tenant["totals"]["days_clean"] == 3
    assert dr.clean_days(document)[0] == 3


def test_m3_a_futures_tenant_has_no_broker_to_record(world: World) -> None:
    document = _document(world)
    futures = _tenant(document, FUTURES_TREE)
    assert _day(futures, "2026-12-03")["end_check"] is None


def test_m3_a_flat_record_is_read_and_changes_nothing(world: World) -> None:
    """괜찮은 저녁은 래퍼도 조용하다 — 표도 줄을 늘리지 않는다."""
    write_end_check(world, "20261203")
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert day["end_check"] == {
        "outcome": dr.END_CHECK_FLAT,
        "holding_qty": 0,
        "open_order_count": 0,
        "reason": None,
    }
    assert day["clean"] is True
    assert _tenant(document, STRATEGY_TREE)["totals"]["days_clean"] == 3
    assert "종료 점검" not in dr.render_text(document, notes=notes)


def test_m3_a_not_flat_record_takes_the_day_out_of_the_clean_count(
    world: World,
) -> None:
    write_end_check(
        world,
        "20261203",
        outcome=dr.END_CHECK_NOT_FLAT,
        holding_qty=0,
        open_order_count=1,
    )
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert day["clean"] is False
    assert dr.clean_days(document)[0] == 2
    text = dr.render_text(document, notes=notes)
    assert "2026-12-03 종료 점검 — 평탄하지 않다 · 보유 0주 · 미체결 1건" in text
    # 보유에 대해서는 두 기록이 같은 말을 한다 — 어긋남이 아니다.
    assert dr.END_CHECK_DISAGREEMENT not in text


def test_m3_an_unknown_record_is_not_a_clean_day(world: World) -> None:
    """끊긴 세션(래퍼의 `interrupted`)도 「모름」이고, 모름은 평탄이 아니다."""
    write_end_check(
        world,
        "20261203",
        outcome=dr.END_CHECK_UNKNOWN,
        holding_qty=None,
        open_order_count=None,
        reason="interrupted",
    )
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert day["clean"] is False
    assert day["end_check"]["reason"] == "interrupted"
    text = dr.render_text(document, notes=notes)
    assert "2026-12-03 종료 점검 — 확인하지 못했다(모름)" in text
    assert "보유 모름 · 미체결 모름 · 사유 interrupted" in text


def test_m3_flat_while_the_evidence_holds_shares_is_the_finding(
    world: World,
) -> None:
    """12-09 는 증거가 보유 1 로 끝난 날이다 — 브로커가 평탄이라면 둘 중 하나가 틀렸다."""
    write_end_check(world, "20261209")
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-09")
    assert day["holding_at_close"] == 1
    assert day["clean"] is False
    text = dr.render_text(document, notes=notes)
    assert f"2026-12-09 종료 점검 — {dr.END_CHECK_DISAGREEMENT}" in text
    assert "증거의 마감 보유 1주" in text
    blocking = [note for note in notes if note.blocking]
    assert any(dr.END_CHECK_DISAGREEMENT in note.text for note in blocking)


def test_m3_not_flat_shares_while_the_evidence_says_zero_is_the_finding(
    world: World,
) -> None:
    write_end_check(
        world,
        "20261203",
        outcome=dr.END_CHECK_NOT_FLAT,
        holding_qty=2,
        open_order_count=0,
    )
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert day["holding_at_close"] == 0
    assert day["clean"] is False
    text = dr.render_text(document, notes=notes)
    assert f"2026-12-03 종료 점검 — {dr.END_CHECK_DISAGREEMENT}" in text
    assert any(
        dr.END_CHECK_DISAGREEMENT in note.text and note.blocking for note in notes
    )


@pytest.mark.parametrize(
    "written",
    [
        {"body": "{ not json"},
        {"schema": "tos-cp3-session-end-check/9"},
        {"outcome": "probably-fine"},
    ],
)
def test_m3_a_record_it_cannot_read_is_unknown_never_flat(
    world: World, written: dict[str, Any]
) -> None:
    write_end_check(world, "20261203", **written)
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert day["end_check"] == {
        "outcome": dr.END_CHECK_UNKNOWN,
        "holding_qty": None,
        "open_order_count": None,
        "reason": dr.END_CHECK_UNREADABLE,
    }
    assert day["clean"] is False
    assert any("모름으로 읽는다" in note.text for note in notes)


def test_m3_a_quantity_that_is_not_a_number_is_unknown_not_zero(
    world: World,
) -> None:
    write_end_check(
        world,
        "20261203",
        outcome=dr.END_CHECK_NOT_FLAT,
        holding_qty="1",  # type: ignore[arg-type]
        open_order_count=True,  # type: ignore[arg-type]
    )
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")
    assert day["end_check"]["holding_qty"] is None
    assert day["end_check"]["open_order_count"] is None


def test_m3_the_verdict_is_the_same_in_any_window(world: World) -> None:
    """그 날 세션의 성질이다 — `--from`/`--to` 로 뒤집히지 않는다."""
    write_end_check(world, "20261204", outcome=dr.END_CHECK_NOT_FLAT, holding_qty=0)
    wide = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-04")
    narrow_doc = _document(world, start=dt.date(2026, 12, 4), end=dt.date(2026, 12, 4))
    narrow = _day(_tenant(narrow_doc, STRATEGY_TREE), "2026-12-04")
    assert wide["clean"] is False and narrow["clean"] is False
    assert wide["end_check"] == narrow["end_check"]


def test_m3_a_running_day_is_still_not_judged(world: World) -> None:
    """진행 중인 날은 기록이 있어도 판정 보류다 — 그 날은 아직 끝나지 않았다.

    (실제로는 종료 점검이 세션이 멎은 뒤에만 돌므로 그런 기록은 없다. 그래도
    판정 보류가 먼저라는 것을 고정한다 — 「모름」이 `null` 을 `false` 로 바꾸면
    오늘 아침이 실패한 날로 읽힌다.)
    """
    _preboot_session(world, "20261207")
    write_end_check(world, "20261207", outcome=dr.END_CHECK_NOT_FLAT, holding_qty=1)
    document = _document(world, today=dt.date(2026, 12, 7))
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-07")
    assert day["boot"] == dr.BOOT_RUNNING
    assert day["clean"] is None


# --------------------------------------------------------------------------- #
# R2.1 M4 — 출처 · 비용 · 위험 · 미해결 대기 · 청산 평가
# --------------------------------------------------------------------------- #

#: 손으로 쓴 둥근 율. 실제 수수료·거래세가 아니다(공개 저장소).
COMMISSION_RATE = "0.001"
SELL_TAX_RATE = "0.002"

STOCK_CONTRACT = "synthetic_stock_a"
CANARY_CONTRACT = "synthetic_stock_b"
FUTURES_CONTRACT = "synthetic_futures"

_SPEC_BODY = """\
    multiplier_krw_per_point: 1
    tick_size_points: 1
    tick_value_krw: 1
    commission_rate: {rate}
    symbol_prefix: "{prefix}"
"""


def write_execution_config(
    path: Path, *, sell_tax_rate: str | None = SELL_TAX_RATE
) -> Path:
    """합성 ``execution.yaml`` — 이 세계의 종목에만 맞는 계약 규격과 비용 가정."""
    tax = "null" if sell_tax_rate is None else sell_tax_rate
    path.write_text(
        "stock_contract_spec:\n"
        f"  {STOCK_CONTRACT}:\n"
        + _SPEC_BODY.format(rate=COMMISSION_RATE, prefix=STRATEGY_SYMBOL)
        + f"  {CANARY_CONTRACT}:\n"
        + _SPEC_BODY.format(rate=COMMISSION_RATE, prefix=CANARY_SYMBOL)
        + "futures_contract_spec:\n"
        f"  {FUTURES_CONTRACT}:\n"
        + _SPEC_BODY.format(rate=COMMISSION_RATE, prefix=FUTURES_INSTRUMENT)
        + "cost_assumptions:\n"
        f"  stock_sell_tax_rate: {tax}\n"
        "  hypothetical_slippage: null\n",
        encoding="utf-8",
    )
    return path


def _priced(
    world: World,
    tmp_path: Path,
    *,
    sell_tax_rate: str | None = SELL_TAX_RATE,
    **kw: Any,
) -> dict[str, Any]:
    """율이 설정된 세계의 문서."""
    config = write_execution_config(
        tmp_path / "execution.yaml", sell_tax_rate=sell_tax_rate
    )
    return _document(world, execution_config=config, **kw)


def rewrite_strategy_leaf(
    world: World,
    bars: list[Bar],
    prelude: list[tuple[int, str, dict[str, Any]]] | None = None,
) -> None:
    """라이브 잎을 그 봉들로 다시 쓴다 — 공유 fixture 의 뜻은 그대로 둔다."""
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, bars, prelude)


def test_m4_the_source_is_what_the_transport_says(world: World) -> None:
    """``real`` 은 모의 계좌의 실제 체결, ``synthetic`` 은 합성 전송이다."""
    document = _document(world)
    assert [(t["tenant"], t["source"]) for t in document["tenants"]] == [
        (FUTURES_TREE, dr.SOURCE_SYNTHETIC),
        (STRATEGY_TREE, dr.SOURCE_REAL),
        (CANARY_TREE, dr.SOURCE_REAL),
    ]
    assert dr.source_of(None) is None
    assert dr.source_of("SOMETHING_ELSE") is None


def test_m4_the_two_sources_do_not_share_a_total(world: World) -> None:
    """출처가 다른 수치는 한 합계에 들어가지 않는다 — 합계 줄이 출처를 적는다."""
    document, notes = _build(world)
    lines = [
        line
        for line in dr.render_text(document, notes=notes).splitlines()
        if line.startswith("전략 합계 ")
    ]
    assert len(lines) == 1
    assert f"KIS_MOCK · {dr.SOURCE_REAL}" in lines[0]
    # 합성 전송의 tenant 는 신호만이라 전략 합계에 없다. 섞이지 않는다는 뜻이다.
    assert dr.SOURCE_SYNTHETIC not in lines[0]
    mixed = dr._strategy_total_lines(
        _summarized(
            [
                _totals_tenant("a", [True] * 5, pnl_krw=500),
                _totals_tenant("b", [True] * 5, transport="SYNTHETIC", pnl_krw=700),
            ]
        )
    )
    assert f"KIS_MOCK · {dr.SOURCE_REAL}" in mixed[0] and "500" in mixed[0]
    assert f"SYNTHETIC · {dr.SOURCE_SYNTHETIC}" in mixed[1] and "700" in mixed[1]


def test_m4_the_head_names_the_rates_their_path_and_the_unset_ones(
    world: World, tmp_path: Path
) -> None:
    """문서 머리의 비용 가정 — 쓰인 율, 그 설정 경로, 그리고 «미설정»."""
    config = write_execution_config(tmp_path / "execution.yaml", sell_tax_rate=None)
    document, notes = _build(world, execution_config=config)
    block = document["cost_assumptions"]
    stock = next(e for e in block["contracts"] if e["contract"] == STOCK_CONTRACT)
    assert stock["commission_rate"] == COMMISSION_RATE
    assert stock["sell_tax_rate"] is None
    assert stock["slippage"] is None
    assert stock["sell_tax_applicable"] is True
    assert stock["unset"] == ["sell_tax_rate", "slippage"]
    assert (
        stock["sources"]["sell_tax_rate"]
        == "config/execution.yaml::cost_assumptions.stock_sell_tax_rate"
    )
    futures = next(e for e in block["contracts"] if e["contract"] == FUTURES_CONTRACT)
    # 선물의 거래세는 «해당 없음» 이다 — 미설정 목록에 넣지 않는다.
    assert futures["sell_tax_applicable"] is False
    assert futures["unset"] == ["slippage"]
    assert block["after_costs_excludes"] == [dr.SLIPPAGE_NOT_APPLIED]
    text = dr.render_text(document, notes=notes)
    assert f"비용 가정 {STOCK_CONTRACT}:" in text
    assert f"거래세 {dr.COST_UNSET} — config/execution.yaml::cost_assumptions" in text
    assert dr.SLIPPAGE_NOT_APPLIED in text
    assert _tenant(document, STRATEGY_TREE)["cost_contract"] == STOCK_CONTRACT


def test_m4_a_round_trip_day_carries_commission_tax_and_after_costs(
    world: World, tmp_path: Path
) -> None:
    """왕복마다 수수료 =(매수+매도)×편도율 · 세금 = 매도×세율 · 비용 후 = 손익 − 비용."""
    tenant = _tenant(_priced(world, tmp_path), STRATEGY_TREE)
    won = _day(tenant, "2026-12-03")
    assert won["commission_krw"] == 201.5  # (100_000 + 101_500) × 0.001
    assert won["tax_krw"] == 203  # 101_500 × 0.002
    assert won["pnl_krw"] == 1_500
    assert won["pnl_after_costs_krw"] == 1_095.5
    lost = _day(tenant, "2026-12-04")
    assert lost["commission_krw"] == 199  # (100_000 + 99_000) × 0.001
    assert lost["tax_krw"] == 198  # 99_000 × 0.002
    assert lost["pnl_after_costs_krw"] == -1_397
    assert tenant["totals"]["commission_krw"] == 400.5
    assert tenant["totals"]["tax_krw"] == 401
    assert tenant["totals"]["pnl_after_costs_krw"] == -301.5


def test_m4_a_day_that_closed_nothing_has_no_cost_and_that_is_not_unknown(
    world: World, tmp_path: Path
) -> None:
    """왕복이 없는 날의 비용은 0 이다 — «뺄 비용이 없다» 와 «율을 모른다» 는 다르다."""
    tenant = _tenant(_priced(world, tmp_path), STRATEGY_TREE)
    quiet = _day(tenant, "2026-12-07")
    assert (quiet["pnl_krw"], quiet["commission_krw"]) == (0, 0)
    assert (quiet["tax_krw"], quiet["pnl_after_costs_krw"]) == (0, 0)
    # 진입만 체결된 날도 닫힌 왕복이 없다.
    opened = _day(tenant, "2026-12-09")
    assert (opened["round_trips"], opened["pnl_after_costs_krw"]) == (0, 0)


def test_m4_an_unset_rate_leaves_the_cell_null_and_the_gross_untouched(
    world: World, tmp_path: Path
) -> None:
    """세율 미설정: 수수료는 숫자, 세금과 비용 후는 ``null``. 비용 전은 종전과 같다."""
    tenant = _tenant(_priced(world, tmp_path, sell_tax_rate=None), STRATEGY_TREE)
    day = _day(tenant, "2026-12-03")
    assert day["commission_krw"] == 201.5
    assert day["tax_krw"] is None
    assert day["pnl_after_costs_krw"] is None
    assert day["pnl_krw"] == TARGET_KRW - ENTRY_KRW
    assert tenant["totals"]["pnl_krw"] == (TARGET_KRW - ENTRY_KRW) + (
        STOP_KRW - ENTRY_KRW
    )
    assert tenant["totals"]["pnl_after_costs_krw"] is None


def test_m4_without_a_contract_spec_every_cost_cell_is_unset(world: World) -> None:
    """등록되지 않은 종목은 율을 모른다 — 0 으로 채우지 않는다."""
    document = _document(world)
    tenant = _tenant(document, STRATEGY_TREE)
    assert tenant["cost_contract"] is None
    assert document["cost_assumptions"]["contracts"] == []
    day = _day(tenant, "2026-12-03")
    assert (day["commission_krw"], day["tax_krw"]) == (None, None)
    assert day["pnl_after_costs_krw"] is None
    assert day["pnl_krw"] == TARGET_KRW - ENTRY_KRW


def test_m4_the_generation_risk_reads_the_after_costs_series(
    world: World, tmp_path: Path
) -> None:
    """세대마다 날짜순 비용 후 손익 열 → MDD · 최악 일일손익 · 연속 손실 일수."""
    tenant = _tenant(_priced(world, tmp_path), STRATEGY_TREE)
    (generation,) = tenant["generations"]
    risk = generation["risk"]
    # 열 = [+1,095.5(12-03) · −1,397(12-04) · 0(12-07) · 0(12-09)]
    assert risk["days_counted"] == 4
    assert risk["worst_day_krw"] == -1_397
    assert risk["mdd_krw"] == 1_397  # 고점 1,095.5 → −301.5
    assert risk["max_loss_streak_days"] == 1
    assert risk["basis_note"] == dr.RISK_BASIS_NOTE


def test_m4_risk_is_null_when_a_day_of_the_series_is_unknown(world: World) -> None:
    """손익을 모르는 날이 끼면 셋 다 ``null`` 이다 — 0 은 «낙폭 없음» 으로 읽힌다."""
    (generation,) = _tenant(_document(world), FUTURES_TREE)["generations"]
    assert generation["risk"]["days_counted"] == 1
    assert generation["risk"]["mdd_krw"] is None
    assert generation["risk"]["worst_day_krw"] is None
    assert generation["risk"]["max_loss_streak_days"] is None


def test_m4_risk_does_not_cross_a_generation_boundary(
    world: World, tmp_path: Path
) -> None:
    """세대마다 따로 — 새 잎은 빈 장부로 시작하므로 낙폭을 이어 세지 않는다."""
    regenesis(
        world,
        early=[bar for bar in STRATEGY_BARS if bar.day == "20261203"],
        late=[bar for bar in STRATEGY_BARS if bar.day == "20261204"],
    )
    tenant = _tenant(_priced(world, tmp_path), STRATEGY_TREE)
    early, late = tenant["generations"]
    # 이긴 날만 가진 세대는 낙폭이 없고, 진 날만 가진 세대가 그 손실을 가진다.
    assert (early["risk"]["mdd_krw"], early["risk"]["worst_day_krw"]) == (0, 1_095.5)
    assert (late["risk"]["mdd_krw"], late["risk"]["worst_day_krw"]) == (1_397, -1_397)


def test_m4_the_day_carries_the_lower_bound_of_the_unresolved_wait(
    world: World,
) -> None:
    """그날 최대 ``unresolved_waited_ms`` — 키 이름이 하한임을 적는다."""
    bars = [
        (
            replace(bar, waited_ms=4_000)
            if bar.send == ("a-6", "SELL", TARGET_KRW)
            else bar
        )
        for bar in STRATEGY_BARS
    ]
    rewrite_strategy_leaf(world, bars)
    document, notes = _build(world)
    tenant = _tenant(document, STRATEGY_TREE)
    assert _day(tenant, "2026-12-09")["unresolved_waited_ms_max_lower_bound"] == 4_000
    assert _day(tenant, "2026-12-03")["unresolved_waited_ms_max_lower_bound"] is None
    assert "미해결 최대 대기 4000ms 이상(하한)" in dr.render_text(document, notes=notes)


def test_m4_the_wait_is_read_from_every_attempt_not_only_the_visible_ones(
    world: World,
) -> None:
    """``perf --json`` 은 운영자가 볼 attempt 만 싣는다 — 대기는 전건에서 읽는다."""
    bars = [
        (
            replace(bar, waited_ms=2_500)
            if bar.send is not None and bar.send[0] == "a-1"
            else bar
        )
        for bar in STRATEGY_BARS
    ]
    rewrite_strategy_leaf(world, bars)
    tenant = _tenant(_document(world), STRATEGY_TREE)
    # a-1 은 전량 체결로 끝난 주문이라 미해결 목록에 없다. 그래도 대기는 읽힌다.
    day = _day(tenant, "2026-12-03")
    assert day["unresolved"] == []
    assert day["unresolved_waited_ms_max_lower_bound"] == 2_500


ABSENT_FIRST = "BOUND_REFUSED"
ABSENT_SECOND = "QUANTITY_UNSETTLED"

TWO_BOOT_BARS = [
    # 첫 부팅: 포지션 값이 없다.
    Bar("20261203", "0900", absent=ABSENT_FIRST),
    # 장중 재시작 뒤 포지션이 보인다 — 사유는 **바뀔 때만** 기록되므로 행이 없다.
    Bar("20261203", "0901", boot=True),
    Bar("20261203", "0902"),
    # 또 한 번 재시작하고, 이번에는 그 봉에서 다시 값이 없어진다.
    Bar("20261203", "0903", boot=True, absent=ABSENT_SECOND),
]


def test_m4_a_restart_does_not_hand_the_previous_boots_reason_to_the_next_bar(
    world: World,
) -> None:
    """하루에 부팅 둘 — 앞 부팅의 사유를 물려주면 평가된 봉이 «평가 불가» 로 적힌다.

    양방향으로 고정한다: 부재 → (재시작) → 가능, 그리고 가능 → (재시작) → 부재.
    #1241 의 3: 색인이 부팅 경계에서 초기화하지 않아 뒤 봉이 앞 부팅의 사유를
    물려받았다.
    """
    rewrite_strategy_leaf(world, TWO_BOOT_BARS)
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert day["exit_evaluability"] == {
        "bars": 4,
        "possible": 2,
        "impossible": 2,
        "impossible_by_reason": {ABSENT_FIRST: 1, ABSENT_SECOND: 1},
        "unrecorded": 0,
    }
    # 같은 수를 기존 키도 말한다 — 앞 부팅의 사유가 세 봉으로 불어나지 않는다.
    assert day["position_absent"] == [
        {"reason": ABSENT_FIRST, "bars": 1},
        {"reason": ABSENT_SECOND, "bars": 1},
    ]
    text = dr.render_text(document, notes=notes)
    assert f"포지션 값 없음 2({ABSENT_FIRST} 1 · {ABSENT_SECOND} 1)" in text


def test_m4_a_day_without_an_absence_row_says_nothing_rather_than_possible(
    world: World,
) -> None:
    """사유 행이 0 인 날은 «이름공간을 끔» 과 «내내 PRESENT» 둘 다다 — 수를 내지 않는다."""
    rewrite_strategy_leaf(world, [Bar("20261203", "0900"), Bar("20261203", "0901")])
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")
    assert day["exit_evaluability"] is None
    assert day["position_absent"] == []
    assert day["risk_stage_proof"] is None


PROOF_STATUS = "PROOF_ABSENT"

RISK_STAGE_BARS = [
    Bar(
        "20261203",
        "0900",
        PROPOSAL_OUTCOME,
        halt="STAGE_UNKNOWN",
        halt_step="AGGREGATE_RISK_DECISION",
        proof=PROOF_STATUS,
    ),
    Bar(
        "20261203",
        "0901",
        PROPOSAL_OUTCOME,
        halt="STAGE_UNKNOWN",
        halt_step="AGGREGATE_RISK_DECISION",
    ),
]


def test_m4_a_bar_halted_at_the_risk_stage_carries_its_holding_proof(
    world: World,
) -> None:
    """``STAGE_UNKNOWN`` 옆에 그 봉의 보유 증명 상태 — 증거에 없으면 그렇게 적는다."""
    rewrite_strategy_leaf(world, RISK_STAGE_BARS)
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    assert day["risk_stage_proof"] == {
        "bars": 2,
        "by_proof_status": {PROOF_STATUS: 1, sb.NOT_IN_EVIDENCE: 1},
        "without_close_effect": 0,
    }
    text = dr.render_text(document, notes=notes)
    assert f"위험 단계 STAGE_UNKNOWN 2봉 · 보유 증명 {PROOF_STATUS} 1" in text


def test_m4_the_same_input_twice_is_byte_identical(
    world: World, tmp_path: Path
) -> None:
    """같은 잎 입력으로 두 번 만든 문서는 바이트가 같다(생성 시각만 뺀다)."""
    config = write_execution_config(tmp_path / "execution.yaml")
    first = _document(world, execution_config=config)
    second = _document(world, execution_config=config)
    for document in (first, second):
        document.pop("generated_at")
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True
    )


# --------------------------------------------------------------------------- #
# R2.1 M4 — 가격 차이 · 체결 상태 · 손절 집행 (M6 의 순수 함수로)
# --------------------------------------------------------------------------- #


def _paths(day: dict[str, Any], side: str) -> dict[str, Any]:
    (found,) = [path for path in day["price_paths"] if path["side"] == side]
    return found


def test_m4_the_price_path_is_adverse_positive_from_decision_to_send_to_fill(
    world: World,
) -> None:
    """결정가 → 전송가 → 체결가, **불리한 쪽이 양수**(원과 bp 둘 다)."""
    tenant = _tenant(_document(world), STRATEGY_TREE)
    buy = _paths(_day(tenant, "2026-12-03"), "BUY")
    assert buy["decision_bar_id"].endswith("20261203T090000+0900")
    assert buy["decision_bar_precision"] == dr.PRECISION_BAR
    assert (buy["decision_price_krw"], buy["sent_price_krw"]) == (
        DECISION_KRW,
        ENTRY_KRW,
    )
    # 결정 봉보다 20,000원 비싸게 매수를 보냈다 — 불리하므로 양수, 2,500bp.
    assert buy["decision_to_send_krw"] == ENTRY_KRW - DECISION_KRW
    assert buy["decision_to_send_bp"] == 2_500
    # 지정가 그대로 체결됐다.
    assert (buy["fill_price_krw"], buy["send_to_fill_krw"]) == (ENTRY_KRW, 0)
    sell = _paths(_day(tenant, "2026-12-03"), "SELL")
    assert (sell["decision_to_send_krw"], sell["send_to_fill_bp"]) == (0, 0)


def test_m4_a_bar_the_document_does_not_price_leaves_the_decision_leg_null(
    world: World,
) -> None:
    """봉 문서가 없거나 그 봉의 가격이 없으면 결정가 쪽 두 칸만 ``null`` 이다."""
    # 12-09 는 봉 문서를 내보내지 않은 날이다.
    buy = _paths(_day(_tenant(_document(world), STRATEGY_TREE), "2026-12-09"), "BUY")
    assert buy["decision_price_krw"] is None
    assert (buy["decision_to_send_krw"], buy["decision_to_send_bp"]) == (None, None)
    # 전송가 → 체결가는 증거만으로 알 수 있으므로 그대로 난다.
    assert buy["send_to_fill_krw"] == 0


def test_m4_an_unobserved_fill_price_does_not_fall_back_to_the_limit(
    world: World,
) -> None:
    """체결가를 관측하지 못한 주문의 전송가→체결가는 0 이 아니라 ``null`` 이다."""
    sell = _paths(_day(_tenant(_document(world), STRATEGY_TREE), "2026-12-09"), "SELL")
    assert sell["fill_price_krw"] is None
    assert (sell["send_to_fill_krw"], sell["send_to_fill_bp"]) == (None, None)


def test_m4_the_fill_states_count_the_days_sends(world: World) -> None:
    """전량 · 부분 · 미체결 · 모름의 건수. 미해결 주문은 0 이 아니라 «모름» 이다."""
    tenant = _tenant(_document(world), STRATEGY_TREE)
    assert _day(tenant, "2026-12-03")["fill_states"] == {
        "full": 2,
        "partial": 0,
        "unfilled": 0,
        "unknown": 0,
        "never_sent": 0,
        "attempts_unreadable": 0,
        "same_side_retries_estimated": 0,
    }
    # 12-09 는 진입만 체결되고 청산 주문의 결과를 모르는 날이다.
    assert _day(tenant, "2026-12-09")["fill_states"]["unknown"] == 1
    assert _day(tenant, "2026-12-09")["fill_states"]["unfilled"] == 0


#: 브로커가 **받은** 뒤 체결 없이 끝난 결과 종류(``perf.NON_FILL_TERMINAL_KINDS``).
REJECTED = "REJECT"

RETRY_BARS = [
    # 접수된 뒤 체결 없이 끝난 매수 — 체결 0 이고 브로커는 이것을 받았다.
    Bar(
        "20261203",
        "0900",
        PROPOSAL_OUTCOME,
        send=("r-1", "BUY", ENTRY_KRW),
        ack="r-ack-1",
        egress_kind=REJECTED,
    ),
    # 같은 날 같은 방향의 새 전송. 재지정 사건은 증거에 없으므로 **추정**이다.
    Bar(
        "20261203",
        "0901",
        PROPOSAL_OUTCOME,
        send=("r-2", "BUY", ENTRY_KRW),
        ack="r-ack-2",
        fill_krw=ENTRY_KRW,
    ),
]


def test_m4_a_same_side_send_after_an_unfilled_one_is_an_estimated_retry(
    world: World,
) -> None:
    """같은 방향 재시도는 추정이다 — 키 이름의 ``estimated`` 가 그것을 말한다."""
    rewrite_strategy_leaf(world, RETRY_BARS)
    states = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")["fill_states"]
    assert states["unfilled"] == 1
    assert states["full"] == 1
    assert states["never_sent"] == 0
    assert states["same_side_retries_estimated"] == 1


def write_stop_rules(path: Path, *rule_ids: str) -> Path:
    """«이 규칙 id 는 손절이다» 를 선언하는 설정. 규칙 이름은 코드에 없다."""
    path.write_text(
        f"{dr.STOP_RULE_IDS_KEY}:\n"
        + "".join(f'  - "{rule_id}"\n' for rule_id in rule_ids),
        encoding="utf-8",
    )
    return path


def test_m4_without_a_declared_stop_rule_the_verdict_is_null_not_unobserved(
    world: World, tmp_path: Path
) -> None:
    """손절 규칙 id 선언이 없으면 발화를 가릴 수 없다 — «발화 없음» 이 아니라 ``null``."""
    empty = tmp_path / "no-stop-rules.yaml"
    empty.write_text("schema: tos-bars-explain/1\n", encoding="utf-8")
    block = _day(
        _tenant(_document(world, stop_rules_config=empty), STRATEGY_TREE), "2026-12-04"
    )["stop_execution"]
    assert block == {
        "rule_ids_declared": False,
        # 어느 id 가 손절인지 모르면 트리를 가릴 수도 없다.
        "stop_rule_in_tree": None,
        "decision_bars_covered": True,
        "verdict": None,
        "firings": [],
    }


def test_m4_a_declared_stop_that_never_fired_is_unobserved(
    world: World, tmp_path: Path
) -> None:
    """선언은 있고 그날 발화가 없으면 게이트 문서의 ``UNOBSERVED`` 다."""
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _day(
        _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE), "2026-12-03"
    )["stop_execution"]
    assert block["rule_ids_declared"] is True
    assert block["verdict"] == "UNOBSERVED"
    assert block["firings"] == []


def test_m4_a_stop_that_fired_and_filled_is_observed_with_its_three_times(
    world: World, tmp_path: Path
) -> None:
    """결정 봉(1분) · 전송 시각(초) · 체결을 관측한 봉(1분)과 ``OBSERVED``."""
    rewrite_strategy_leaf(
        world,
        [
            (
                replace(bar, sent_at="100005", latency_ms=42)
                if bar.send == ("a-4", "SELL", STOP_KRW)
                else bar
            )
            for bar in STRATEGY_BARS
        ],
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _day(
        _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE), "2026-12-04"
    )["stop_execution"]
    assert block["verdict"] == "OBSERVED"
    (firing,) = block["firings"]
    assert firing["rule_id"] == STOP_RULE
    assert firing["decision_bar_id"].endswith("20261204T100000+0900")
    assert firing["decision_bar_precision"] == dr.PRECISION_BAR
    assert firing["send_started_time"] == "100005"
    assert firing["send_started_time_precision"] == dr.PRECISION_SECOND
    assert firing["fill_observed_bar_id"].endswith("20261204T100000+0900")
    assert firing["fill_observed_bar_precision"] == dr.PRECISION_BAR
    assert firing["verdict"] == "OBSERVED"


def test_m4_a_stop_that_fired_without_a_send_is_not_sent(
    world: World, tmp_path: Path
) -> None:
    """발화했는데 주문이 나가지 않은 날은 ``NOT_SENT`` 다 — 집행이 멎은 것이 발견이다."""
    rewrite_strategy_leaf(
        world,
        [
            # 12-04 의 손절 봉에서 주문이 나가지 않았다 — 결정만 있다.
            Bar("20261204", "0900", PROPOSAL_OUTCOME),
            Bar("20261204", "1000", PROPOSAL_OUTCOME),
        ],
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _day(
        _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE), "2026-12-04"
    )["stop_execution"]
    (firing,) = block["firings"]
    assert firing["verdict"] == dr.STOP_NOT_SENT
    assert firing["send_started_time"] is None
    assert firing["fill_observed_bar_id"] is None
    # 발화가 하나면 그 판정이 그 날의 판정이다.
    assert block["verdict"] == dr.STOP_NOT_SENT


def test_m4_the_execution_blocks_are_byte_identical_twice(
    world: World, tmp_path: Path
) -> None:
    """같은 입력이면 가격 차이 · 체결 상태 · 손절 집행도 바이트가 같다."""
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    runs = []
    for _ in range(2):
        tenant = _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE)
        runs.append(
            json.dumps(
                [
                    {
                        key: day[key]
                        for key in ("price_paths", "fill_states", "stop_execution")
                    }
                    for day in tenant["days"]
                ],
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    assert runs[0] == runs[1]


def test_m4_the_table_says_the_price_gap_the_fill_states_and_the_stop(
    world: World, tmp_path: Path
) -> None:
    """표에도 같은 말이 난다 — 차이가 0 인 전송은 줄을 늘리지 않는다."""
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document, notes = _build(world, stop_rules_config=config)
    text = dr.render_text(document, notes=notes)
    assert "2026-12-03 가격 차이 BUY · 결정→전송 +20,000(+2,500.0bp)" in text
    assert "2026-12-09 체결 상태 전량 1 · 모름 1" in text
    assert "2026-12-04 손절 집행 OBSERVED — 결정 봉 " in text
    assert "· 규칙 R5-EXIT-STOP-LOSS" in text
    # 지정가 그대로 체결된 전송은 가격 차이 줄이 나지 않는다.
    assert "2026-12-04 가격 차이" not in text


# --------------------------------------------------------------------------- #
# M4 리뷰 대응 — 손절 판정의 두 HIGH, 빈 선언, 재지정, 미접수
# --------------------------------------------------------------------------- #

UNTRACKABLE_REASON = "trading_date_unknown"


def _stop_block(world: World, config: Path, date: str) -> dict[str, Any]:
    tenant = _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE)
    return _day(tenant, date)["stop_execution"]


def _stop_bars(**kwargs: Any) -> list[Bar]:
    """12-04 의 손절 봉 하나 — 진입은 그 앞 봉에서 체결된다."""
    return [
        Bar(
            "20261204",
            "0900",
            PROPOSAL_OUTCOME,
            send=("s-1", "BUY", ENTRY_KRW),
            ack="s-ack-1",
            fill_krw=ENTRY_KRW,
        ),
        Bar("20261204", "1000", PROPOSAL_OUTCOME, **kwargs),
    ]


def test_m4_an_untrackable_ack_that_later_filled_is_observed_not_query_failed(
    world: World, tmp_path: Path
) -> None:
    """ACK 미추적 사유는 추적이 되살아나도 지워지지 않는다 — 체결을 봤으면 OBSERVED 다."""
    rewrite_strategy_leaf(
        world,
        _stop_bars(
            send=("s-2", "SELL", STOP_KRW),
            ack="s-ack-2",
            untrackable=UNTRACKABLE_REASON,
            fill_krw=STOP_KRW,
        ),
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert block["verdict"] == "OBSERVED"
    assert block["firings"][0]["verdict"] == "OBSERVED"


def test_m4_an_untrackable_ack_that_is_still_unresolved_is_query_failed(
    world: World, tmp_path: Path
) -> None:
    """추적하지 못한 채 미해결로 남은 손절은 ``QUERY_FAILED`` 다 — 결과를 모른다."""
    rewrite_strategy_leaf(
        world,
        _stop_bars(
            send=("s-2", "SELL", STOP_KRW),
            ack="s-ack-2",
            untrackable=UNTRACKABLE_REASON,
        ),
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    assert _stop_block(world, config, "2026-12-04")["verdict"] == "QUERY_FAILED"


def test_m4_a_bars_document_that_misses_the_day_is_unknown_not_unobserved(
    world: World, tmp_path: Path
) -> None:
    """봉 문서가 그 날의 결정 봉을 담지 않으면 «발화 없음» 이 아니라 모름(``null``)이다."""
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    # 12-09 는 봉 문서를 내보내지 않은 날이다(세션은 돌았고 결정도 있다).
    missing = _stop_block(world, config, "2026-12-09")
    assert missing["rule_ids_declared"] is True
    assert missing["decision_bars_covered"] is False
    assert missing["verdict"] is None
    assert missing["firings"] == []
    # 내보내기 루트가 아예 없는 경우도 같다.
    document, notes = _build(world, bars_dir=None, stop_rules_config=config)
    nowhere = _day(_tenant(document, STRATEGY_TREE), "2026-12-04")["stop_execution"]
    assert (nowhere["decision_bars_covered"], nowhere["verdict"]) == (False, None)
    # 표에도 「발화 없음」이 아니라 모름으로 난다.
    assert "손절 집행 모름 — 그 날의 결정 봉을 가릴 수 없다" in dr.render_text(
        document, notes=notes
    )


def test_m4_a_complete_document_with_no_stop_is_unobserved(
    world: World, tmp_path: Path
) -> None:
    """그 날의 결정 봉이 전부 담긴 문서에 손절이 없으면 ``UNOBSERVED`` 다."""
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-03")
    assert block["decision_bars_covered"] is True
    assert block["verdict"] == "UNOBSERVED"


def test_m4_an_empty_stop_rule_list_reads_as_undeclared(
    world: World, tmp_path: Path
) -> None:
    """빈 목록도 «어느 규칙이 손절인지 모른다» 다 — ``UNOBSERVED`` 로 적지 않는다."""
    empty = tmp_path / "empty-stop-rules.yaml"
    empty.write_text(f"{dr.STOP_RULE_IDS_KEY}: []\n", encoding="utf-8")
    assert dr.load_stop_rule_ids(empty) == frozenset()
    block = _stop_block(world, empty, "2026-12-04")
    assert block["rule_ids_declared"] is False
    assert block["verdict"] is None


def _resent_stop(second: dict[str, Any]) -> list[Bar]:
    """같은 날 손절이 두 번 발화한 잎 — 앞의 것은 접수된 뒤 체결 없이 끝났다."""
    return [
        *_stop_bars(
            send=("s-2", "SELL", STOP_KRW),
            ack="s-ack-2",
            egress_kind=REJECTED,
        ),
        Bar("20261204", "1001", PROPOSAL_OUTCOME, **second),
    ]


def test_m4_a_resent_stop_that_finally_filled_is_observed_for_the_day(
    world: World, tmp_path: Path
) -> None:
    """게이트 문서의 UNFILLED 는 «그날 닫히지 않음» 이다 — 마지막에 닫혔으면 OBSERVED."""
    rewrite_strategy_leaf(
        world,
        _resent_stop(
            {
                "send": ("s-3", "SELL", STOP_KRW),
                "ack": "s-ack-3",
                "fill_krw": STOP_KRW,
            }
        ),
    )
    write_bars_document(
        world.bars_dir,
        f"stock-{STRATEGY_SYMBOL}-r1-20261204",
        STRATEGY_SYMBOL,
        _resent_stop({}),
        {"0900": ENTRY_RULE, "1000": STOP_RULE, "1001": STOP_RULE},
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [
        "UNFILLED",
        "OBSERVED",
    ]
    assert block["verdict"] == "OBSERVED"
    assert {firing["leaf_generation"] for firing in block["firings"]} == {
        dr.LIVE_GENERATION
    }


def test_m4_a_stop_that_never_closed_that_day_is_unfilled(
    world: World, tmp_path: Path
) -> None:
    """두 번 다 체결되지 않았으면 그 날의 판정은 ``UNFILLED`` 다."""
    rewrite_strategy_leaf(
        world,
        _resent_stop(
            {
                "send": ("s-3", "SELL", STOP_KRW),
                "ack": "s-ack-3",
                "egress_kind": REJECTED,
            }
        ),
    )
    write_bars_document(
        world.bars_dir,
        f"stock-{STRATEGY_SYMBOL}-r1-20261204",
        STRATEGY_SYMBOL,
        _resent_stop({}),
        {"0900": ENTRY_RULE, "1000": STOP_RULE, "1001": STOP_RULE},
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [
        "UNFILLED",
        "UNFILLED",
    ]
    assert block["verdict"] == dr.STOP_UNFILLED


def test_m4_a_fill_followed_by_another_firing_makes_no_day_verdict(
    world: World, tmp_path: Path
) -> None:
    """체결 뒤에 또 발화한 날은 게이트 문서에 없는 섞임이다 — 값을 만들지 않는다."""
    bars = [
        *_stop_bars(send=("s-2", "SELL", STOP_KRW), ack="s-ack-2", fill_krw=STOP_KRW),
        Bar(
            "20261204",
            "1001",
            PROPOSAL_OUTCOME,
            send=("s-3", "SELL", STOP_KRW),
            ack="s-ack-3",
            egress_kind=REJECTED,
        ),
    ]
    rewrite_strategy_leaf(world, bars)
    write_bars_document(
        world.bars_dir,
        f"stock-{STRATEGY_SYMBOL}-r1-20261204",
        STRATEGY_SYMBOL,
        bars,
        {"0900": ENTRY_RULE, "1000": STOP_RULE, "1001": STOP_RULE},
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [
        "OBSERVED",
        "UNFILLED",
    ]
    assert block["verdict"] is None


def _unfilled_send(attempt: str) -> dict[str, Any]:
    """접수된 뒤 체결 없이 끝난 전송 — 그 봉의 손절은 ``UNFILLED`` 다."""
    return {
        "send": (attempt, "SELL", STOP_KRW),
        "ack": f"{attempt}-ack",
        "egress_kind": REJECTED,
    }


def _partial_send(attempt: str) -> dict[str, Any]:
    """두 주 중 한 주만 관측된 전송 — 그 봉의 손절은 ``PARTIAL`` 이다."""
    return {
        "send": (attempt, "SELL", STOP_KRW),
        "ack": f"{attempt}-ack",
        "qty": 2,
        "partial_qty": "1",
    }


def _filled_send(attempt: str) -> dict[str, Any]:
    """전량 체결까지 관측된 전송 — 그 봉의 손절은 ``OBSERVED`` 다."""
    return {
        "send": (attempt, "SELL", STOP_KRW),
        "ack": f"{attempt}-ack",
        "fill_krw": STOP_KRW,
    }


def _two_stop_firings(
    world: World, first: dict[str, Any], second: dict[str, Any]
) -> None:
    """12-04 에 손절이 두 번 발화한 잎과, 두 봉을 손절로 적은 그 날의 봉 문서."""
    bars = [
        _stop_bars()[0],
        Bar("20261204", "1000", PROPOSAL_OUTCOME, **first),
        Bar("20261204", "1001", PROPOSAL_OUTCOME, **second),
    ]
    rewrite_strategy_leaf(world, bars)
    write_bars_document(
        world.bars_dir,
        f"stock-{STRATEGY_SYMBOL}-r1-20261204",
        STRATEGY_SYMBOL,
        bars,
        {"0900": ENTRY_RULE, "1000": STOP_RULE, "1001": STOP_RULE},
    )


def test_m10_a_partly_filled_stop_is_partial_not_null(
    world: World, tmp_path: Path
) -> None:
    """부분 체결은 «결과를 모른다» 가 아니다 — 일부만 닫힌 손절을 그렇게 적는다."""
    rewrite_strategy_leaf(world, _stop_bars(**_partial_send("s-2")))
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [dr.STOP_PARTIAL]
    assert block["verdict"] == dr.STOP_PARTIAL


def test_m10_a_stop_that_did_not_go_out_then_filled_is_observed_for_the_day(
    world: World, tmp_path: Path
) -> None:
    """나가지 않은 발화는 포지션을 닫지 않았다 — 뒤의 발화가 그 날의 결과다."""
    _two_stop_firings(world, {}, _filled_send("s-3"))
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [
        dr.STOP_NOT_SENT,
        "OBSERVED",
    ]
    assert block["verdict"] == "OBSERVED"


def test_m10_an_unfilled_stop_then_a_partial_one_is_partial_for_the_day(
    world: World, tmp_path: Path
) -> None:
    """앞이 미체결이면 그 날의 결과는 마지막 발화의 것이다 — 그것이 부분 체결이어도."""
    _two_stop_firings(world, _unfilled_send("s-2"), _partial_send("s-3"))
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [
        dr.STOP_UNFILLED,
        dr.STOP_PARTIAL,
    ]
    assert block["verdict"] == dr.STOP_PARTIAL


def test_m10_a_partial_stop_before_another_firing_makes_no_day_verdict(
    world: World, tmp_path: Path
) -> None:
    """앞의 발화가 일부를 닫았으면 마지막 판정이 그 날을 말하지 않는다 — ``null`` 이다."""
    _two_stop_firings(world, _partial_send("s-2"), _filled_send("s-3"))
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [
        dr.STOP_PARTIAL,
        "OBSERVED",
    ]
    assert block["verdict"] is None


NEVER_SENT_BARS = [
    # 결과 불명이었다가 «브로커가 받지 않았다» 로 닫힌 매수 — 나가지 않은 주문이다.
    never_accepted_send("20261203", "0900", "n"),
    Bar(
        "20261203",
        "0901",
        PROPOSAL_OUTCOME,
        send=("n-2", "BUY", ENTRY_KRW),
        ack="n-ack",
        fill_krw=ENTRY_KRW,
    ),
]


def test_m4_an_order_the_broker_never_received_is_not_an_unfilled_send(
    world: World,
) -> None:
    """미접수는 «미체결 전송» 이 아니다 — 넷에서 빼고 ``never_sent`` 로 센다."""
    rewrite_strategy_leaf(world, NEVER_SENT_BARS)
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")
    assert day["fill_states"] == {
        "full": 1,
        "partial": 0,
        "unfilled": 0,
        "unknown": 0,
        "never_sent": 1,
        "attempts_unreadable": 0,
        # 앞 전송이 나가지 않았으므로 뒤의 전송은 재시도가 아니다.
        "same_side_retries_estimated": 0,
    }
    # 집행된 가격이 없는 주문은 가격 차이 줄도 없다.
    assert [path["side"] for path in day["price_paths"]] == ["BUY"]


def test_m4_a_retracted_never_sent_verdict_counts_as_a_send(world: World) -> None:
    """런타임이 그 판정을 되돌린 주문은 브로커에 살아 있을 수 있다 — 전송으로 센다."""
    rewrite_strategy_leaf(
        world,
        [
            never_accepted_send("20261203", "0900", "n", late_candidate=True),
            NEVER_SENT_BARS[1],
        ],
    )
    states = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")["fill_states"]
    assert states["never_sent"] == 0
    assert states["unknown"] == 1


def test_m4_retries_are_not_counted_across_a_generation_boundary(
    world: World,
) -> None:
    """한 세대의 마지막 전송과 다음 세대의 첫 전송은 이어 세지 않는다 — 다른 장부다."""
    regenesis(
        world,
        early=[RETRY_BARS[0]],
        late=[replace(RETRY_BARS[1], minute="0905")],
    )
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")
    assert day["fill_states"]["unfilled"] == 1
    assert day["fill_states"]["full"] == 1
    assert day["fill_states"]["same_side_retries_estimated"] == 0


def test_m4_a_tenant_without_a_contract_says_why_its_cost_cells_are_empty(
    world: World, tmp_path: Path
) -> None:
    """다른 tenant 는 율을 읽었는데 이 tenant 만 읽지 못한 경우를 줄로 적는다."""
    config = write_execution_config(tmp_path / "execution.yaml")
    # 카나리아의 계약 규격만 빼면 그 tenant 의 비용 칸이 비는 이유가 보여야 한다.
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            f'    symbol_prefix: "{CANARY_SYMBOL}"', '    symbol_prefix: "ZZZZZZ"'
        ),
        encoding="utf-8",
    )
    document, notes = _build(world, execution_config=config)
    assert _tenant(document, STRATEGY_TREE)["cost_contract"] == STOCK_CONTRACT
    assert _tenant(document, CANARY_TREE)["cost_contract"] is None
    lines = dr._tenant_warn_lines(_tenant(document, CANARY_TREE))
    assert any(dr.COST_CONTRACT_UNRESOLVED in line for line in lines)
    assert dr.COST_CONTRACT_UNRESOLVED in dr.render_text(document, notes=notes)


# --------------------------------------------------------------------------- #
# M4 리뷰 2회차 — 셀 수 없는 날 · 손절 규칙이 없는 트리 · 세대를 넘은 발화
# --------------------------------------------------------------------------- #


def test_m4_a_day_whose_records_are_missing_cannot_judge_the_stop(
    world: World, tmp_path: Path
) -> None:
    """부팅했는데 그 날의 기록이 어느 세대에도 없으면 발화를 셀 수 없다 — ``null`` 이다.

    봉 문서는 그 날의 손절을 적고 있는데 잎에는 그 날이 없다(잎을 새로 열어 그 전
    날들이 사라진 날의 모양). «발화 없음» 으로 적으면 닫힌 손절이 UNOBSERVED 다.
    """
    rewrite_strategy_leaf(
        world, [bar for bar in STRATEGY_BARS if bar.day == "20261203"]
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert block["stop_rule_in_tree"] is True
    assert block["decision_bars_covered"] is False
    assert block["verdict"] is None
    assert block["firings"] == []


def test_m4_a_leaf_it_cannot_read_cannot_judge_the_stop(
    world: World, tmp_path: Path
) -> None:
    """체결을 읽지 못한 tenant 의 손절 판정은 «발화 없음» 이 아니라 ``null`` 이다."""
    leaf = world.cfg.state_dir / f"{STRATEGY_TREE}-data" / STRATEGY_SYMBOL
    (leaf / si.EVIDENCE_FILE_NAME).write_text("not a sqlite file", encoding="utf-8")
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    tenant = _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE)
    assert tenant["error"] is not None
    for date in ("2026-12-03", "2026-12-04"):
        block = _day(tenant, date)["stop_execution"]
        assert block["decision_bars_covered"] is False
        assert block["verdict"] is None


def test_m4_a_tree_without_a_stop_rule_is_never_unobserved(
    world: World, tmp_path: Path
) -> None:
    """손절 규칙이 없는 트리(카나리아 · 선물)의 날은 «발화 없음» 이 아니다."""
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document, notes = _build(world, stop_rules_config=config)
    canary = _tenant(document, CANARY_TREE)
    block = _day(canary, "2026-12-03")["stop_execution"]
    assert block["rule_ids_declared"] is True
    assert block["stop_rule_in_tree"] is False
    assert block["verdict"] is None
    # 전략 트리는 그 규칙을 선언했으므로 그 날은 판정이 난다.
    strategy = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")["stop_execution"]
    assert (strategy["stop_rule_in_tree"], strategy["verdict"]) == (True, "UNOBSERVED")
    # tenant 줄에 한 번만 적힌다 — 날마다 다섯 줄로 늘리지 않는다.
    text = dr.render_text(document, notes=notes)
    assert text.count(dr.STOP_RULE_ABSENT) == 2  # 카나리아와 선물
    assert dr.STOP_RULE_UNKNOWN not in text


def test_m4_a_tree_whose_rules_cannot_be_read_is_unknown_not_absent(
    world: World, tmp_path: Path
) -> None:
    """트리의 전략을 읽지 못하면 «손절 없음» 이 아니라 모름이다 — 둘은 다른 말이다."""
    shutil.rmtree(world.trees / STRATEGY_TREE / "strategies")
    assert dr.tree_rule_ids(world.trees / STRATEGY_TREE) is None
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document, notes = _build(world, stop_rules_config=config)
    block = _day(_tenant(document, STRATEGY_TREE), "2026-12-03")["stop_execution"]
    assert block["stop_rule_in_tree"] is None
    assert block["verdict"] is None
    assert dr.STOP_RULE_UNKNOWN in dr.render_text(document, notes=notes)


def test_m4_a_day_the_tenant_did_not_run_cannot_judge_the_stop(
    world: World, tmp_path: Path
) -> None:
    """세션이 아예 돌지 않은 날은 «발화 없음» 이 아니다 — 돌지 않았다."""
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    # 카나리아는 12-04 에 세션이 없다. 손절 규칙이 있는 전략 트리로 본다.
    document = _document(world, stop_rules_config=config)
    quiet = _day(_tenant(document, STRATEGY_TREE), "2026-12-07")
    assert quiet["boot"] == dr.BOOT_OK
    assert quiet["stop_execution"]["verdict"] is None  # 봉 문서가 없는 날이다
    tenant = _tenant(_document(world, stop_rules_config=config), CANARY_TREE)
    not_run = _day(tenant, "2026-12-04")
    assert not_run["boot"] == dr.BOOT_NOT_RUN
    assert not_run["stop_execution"]["verdict"] is None


def test_m4_firings_in_two_generations_on_one_day_make_no_day_verdict(
    world: World, tmp_path: Path
) -> None:
    """한 날에 두 세대가 발화하면 접지 않는다 — 새 잎은 이전 세대의 주문을 모른다."""
    early = [
        *_stop_bars(
            send=("s-2", "SELL", STOP_KRW), ack="s-ack-2", egress_kind=REJECTED
        ),
    ]
    late = [
        Bar(
            "20261204",
            "1001",
            PROPOSAL_OUTCOME,
            send=("s-3", "SELL", STOP_KRW),
            ack="s-ack-3",
            fill_krw=STOP_KRW,
        ),
    ]
    parent = world.cfg.state_dir / f"{STRATEGY_TREE}-data"
    shutil.rmtree(parent / STRATEGY_SYMBOL)
    write_leaf(
        parent / "archive" / f"{STRATEGY_SYMBOL}.{ARCHIVE_TAG}", STRATEGY_SYMBOL, early
    )
    write_leaf(parent / STRATEGY_SYMBOL, STRATEGY_SYMBOL, late)
    write_bars_document(
        world.bars_dir,
        f"stock-{STRATEGY_SYMBOL}-r1-20261204",
        STRATEGY_SYMBOL,
        [*early, *late],
        {"0900": ENTRY_RULE, "1000": STOP_RULE, "1001": STOP_RULE},
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [
        (firing["leaf_generation"], firing["verdict"]) for firing in block["firings"]
    ] == [(ARCHIVE_TAG, "UNFILLED"), (dr.LIVE_GENERATION, "OBSERVED")]
    # 세대가 둘이면 접을 수 없다 — 발화마다의 판정은 그대로 읽힌다.
    assert block["verdict"] is None


def test_m4_a_stop_bar_the_evidence_does_not_have_is_not_no_firing(
    world: World, tmp_path: Path
) -> None:
    """봉 문서가 손절이라고 적은 봉이 그 날의 기록에 없으면 셀 수 없다 — ``null`` 이다.

    그 날의 다른 봉은 문서에 있으므로 「문서가 그 봉을 안 담았다」 쪽 검사로는
    걸리지 않는다. 반대 방향(문서에는 있고 기록에는 없다)을 따로 본다.
    """
    kept = _stop_bars()[0]
    rewrite_strategy_leaf(world, [kept])
    write_bars_document(
        world.bars_dir,
        f"stock-{STRATEGY_SYMBOL}-r1-20261204",
        STRATEGY_SYMBOL,
        [kept, Bar("20261204", "1000", PROPOSAL_OUTCOME)],
        {"0900": ENTRY_RULE, "1000": STOP_RULE},
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert block["decision_bars_covered"] is False
    assert block["verdict"] is None
    assert block["firings"] == []


# --------------------------------------------------------------------------- #
# R2 #1245 — 그 날 뒤에 바뀐 트리 · 진행 중인 날 · 부팅이 거부된 날
# --------------------------------------------------------------------------- #

RENAMED_STOP_RULE = "R5-EXIT-STOP-LOSS-V2"


def rename_tree_stop_rule(world: World) -> None:
    """트리의 손절 규칙 이름만 바꿔 쓴다 — 옛 날의 봉 문서는 옛 이름을 그대로 갖는다."""
    path = world.trees / STRATEGY_TREE / "strategies" / f"{STRATEGY_TREE}.strategy.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(STOP_RULE, RENAMED_STOP_RULE),
        encoding="utf-8",
    )
    assert dr.tree_rule_ids(world.trees / STRATEGY_TREE) == frozenset(
        {ENTRY_RULE, TARGET_RULE, RENAMED_STOP_RULE, DEFAULT_RULE}
    )


def test_r2_a_tree_renamed_after_the_day_cannot_judge_that_days_stop(
    world: World, tmp_path: Path
) -> None:
    """설정을 새 이름으로 고쳐도 옛 날은 판정하지 않는다 — 그 날 뒤에 트리가 바뀌었다."""
    rename_tree_stop_rule(world)
    config = write_stop_rules(tmp_path / "stop-rules.yaml", RENAMED_STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert block["stop_rule_in_tree"] is True
    assert block["decision_bars_covered"] is False
    assert block["verdict"] is None
    # 그 날의 봉 문서가 지금 트리의 규칙만 적은 날은 그대로 판정이 난다.
    assert _stop_block(world, config, "2026-12-03")["verdict"] == "UNOBSERVED"


def test_r2_a_tree_renamed_with_the_old_name_left_in_the_config_is_null_too(
    world: World, tmp_path: Path
) -> None:
    """설정에 옛 이름을 남긴 재현도 ``null`` 이다 — 이슈의 두 재현이 한 자리로 모인다."""
    rename_tree_stop_rule(world)
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert block["stop_rule_in_tree"] is False
    assert block["decision_bars_covered"] is False
    assert block["verdict"] is None


def test_r2_a_tree_it_cannot_read_still_covers_the_decision_bars(
    world: World, tmp_path: Path
) -> None:
    """트리를 읽지 못하면 «그 날 뒤에 바뀌었다» 로 읽지 않는다 — 기존 동작 그대로다."""
    shutil.rmtree(world.trees / STRATEGY_TREE / "strategies")
    assert dr.tree_rule_ids(world.trees / STRATEGY_TREE) is None
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert block["stop_rule_in_tree"] is None
    assert block["decision_bars_covered"] is True
    assert block["verdict"] is None


def test_r2_the_table_names_the_tree_that_changed_after_that_day(
    world: World, tmp_path: Path
) -> None:
    """사유 줄이 그 경우도 말한다 — 봉 문서 탓으로만 읽히지 않는다."""
    rename_tree_stop_rule(world)
    config = write_stop_rules(tmp_path / "stop-rules.yaml", RENAMED_STOP_RULE)
    document, notes = _build(world, stop_rules_config=config)
    assert "그 날 뒤에 트리의 규칙이 바뀌었다" in dr.render_text(document, notes=notes)


def test_r2_a_running_day_makes_no_day_verdict_but_keeps_its_firings(
    world: World, tmp_path: Path
) -> None:
    """진행 중인 날은 잠정 판정을 내지 않는다 — 세션이 닫히기 전에 발화가 더 올 수 있다."""
    _preboot_session(world, "20261204")
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document = _document(world, stop_rules_config=config, today=dt.date(2026, 12, 4))
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-04")
    assert day["boot"] == dr.BOOT_RUNNING
    block = day["stop_execution"]
    assert block["decision_bars_covered"] is True
    # 발화별 판정은 그대로다 — 그 발화는 이미 종결됐다.
    assert [firing["verdict"] for firing in block["firings"]] == ["OBSERVED"]
    assert block["verdict"] is None


def test_r2_a_refused_boot_cannot_judge_the_stop(world: World, tmp_path: Path) -> None:
    """BOOT 전에 끝난 날은 «발화 없음» 이 아니다 — 그 날은 봉이 돌지 않았다."""
    # 12-08 의 세션을 BOOT 줄 없이 다시 쓴다 — 지난 날짜의 비부팅은 «거부» 다.
    _preboot_session(world, "20261208")
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document = _document(world, stop_rules_config=config)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-08")
    assert day["boot"] == dr.BOOT_REFUSED
    assert "부팅 전에 끝났다" in day["boot_reason"]
    block = day["stop_execution"]
    assert block["rule_ids_declared"] is True
    assert block["stop_rule_in_tree"] is True
    # 봉 문서의 문제가 아니다 — 그 날은 봉이 돌지 않았다.
    assert block["decision_bars_covered"] is True
    assert block["verdict"] is None


def break_one_band_row(leaf: Path) -> None:
    """``SqliteEvidenceStore`` 가 쓰지 않는 모양의 행 하나 — perf 는 읽지 않는 종류다.

    결정 기록을 읽은 **뒤** 상태판의 ``_kind_rows`` 가 그 행에서 거부되므로, 그 잎은
    «체결을 읽지 못했다» 가 아니라 메모만 남고 봉인·전송이 전부 빈다.
    """
    conn = sqlite3.connect(leaf / si.EVIDENCE_FILE_NAME)
    try:
        conn.execute(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                9_000,
                "segment-1",
                sb.BAND_OBSERVED_KIND,
                "ENGINE",
                None,
                json.dumps({"masked_keys": []}),
                "entry-9000",
                "chain-9000",
                0,
                9_000_000,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    facts = sb.read_leaf(leaf)
    # 그 잎의 결정 기록은 읽혔다 — 비는 것은 봉인 쪽뿐이다.
    assert facts.error is not None
    assert facts.records
    assert facts.extra_rows == []


def test_r2_a_partly_read_leaf_cannot_say_a_stop_was_not_sent(
    world: World, tmp_path: Path
) -> None:
    """봉인 행을 다 읽지 못한 세대는 전송 유무를 모른다 — NOT_SENT 를 지어내지 않는다."""
    break_one_band_row(world.cfg.state_dir / f"{STRATEGY_TREE}-data" / STRATEGY_SYMBOL)
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert [firing["verdict"] for firing in block["firings"]] == [None]
    assert block["decision_bars_covered"] is False
    assert block["verdict"] is None


def test_r2_a_running_days_last_firing_without_a_seal_is_not_yet_not_sent(
    world: World, tmp_path: Path
) -> None:
    """진행 중인 날의 마지막 결정 봉은 봉인을 아직 기다릴 수 있다 — 그 앞의 봉은 아니다."""
    _two_stop_firings(world, {}, {})
    _preboot_session(world, "20261204")
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document = _document(world, stop_rules_config=config, today=dt.date(2026, 12, 4))
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-04")
    assert day["boot"] == dr.BOOT_RUNNING
    block = day["stop_execution"]
    assert [firing["verdict"] for firing in block["firings"]] == [
        dr.STOP_NOT_SENT,
        None,
    ]
    assert block["verdict"] is None


def crash_session_after_boot(world: World, day: str) -> None:
    """부팅한 뒤 END 줄 없이 끝난 세션 — 봉은 돌았고 그 날은 깨끗하지 않다(상태 LOST)."""
    path = (
        world.cfg.state_dir
        / sb.load_config().tenant_sessions_subdir
        / f"stock-{STRATEGY_SYMBOL}-r1-{day}"
        / "session.log"
    )
    path.write_text(
        "".join(
            line
            for line in path.read_text(encoding="utf-8").splitlines(keepends=True)
            if "=== END" not in line
        ),
        encoding="utf-8",
    )


def test_r2_a_session_that_died_after_boot_still_judges_its_stop(
    world: World, tmp_path: Path
) -> None:
    """장중에 죽은 날은 봉이 돌았다 — 그 날 집행된 손절의 판정을 지우지 않는다."""
    crash_session_after_boot(world, "20261204")
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document = _document(world, stop_rules_config=config)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-04")
    # 부팅 결과는 «거부» 로 적히지만 거부된 것은 부팅이 아니다 — 봉은 돌았다.
    assert day["boot"] == dr.BOOT_REFUSED
    assert "LOST" in day["boot_reason"]
    block = day["stop_execution"]
    assert [firing["verdict"] for firing in block["firings"]] == ["OBSERVED"]
    assert block["verdict"] == "OBSERVED"


# --------------------------------------------------------------------------- #
# #1245 리뷰 — 기본 규칙 id · 부팅 뒤 ABORT · 세대별 결손 · 진행 중 · 사유 줄
# --------------------------------------------------------------------------- #


def _every_rationale_id(node: Any, found: set[str]) -> set[str]:
    """그 문서의 **모든** ``rationale`` 에서 나온 규칙 id — 세 자리를 따로 세지 않는다."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "rationale" and isinstance(value, str):
                rule_id = be.rule_id_of(value)
                if rule_id is not None:
                    found.add(rule_id)
            _every_rationale_id(value, found)
    elif isinstance(node, list):
        for item in node:
            _every_rationale_id(item, found)
    return found


SHIPPED_TREES = sorted((dr.REPO_ROOT / "config" / "tos_runtime").glob("cp3-setup-d-*"))


def test_r2_the_shipped_trees_rule_ids_cover_their_whole_strategy() -> None:
    """출하 트리의 전략 YAML 에 적힌 모든 rationale 의 id 가 집합에 있어야 한다.

    커널의 ``_rule_index`` 는 규칙 결정 · 그 ``target`` · 기본 결정의 rationale 을
    모두 등록하고, 봉마다 그 id 가 실린다. 집합에 빠진 id 가 있으면 그 봉이 「지금
    트리에 없는 규칙」으로 보여 그 날의 손절 판정이 null 이 된다.
    """
    assert [tree.name for tree in SHIPPED_TREES]  # 트리를 못 찾으면 테스트가 빈다
    for tree in SHIPPED_TREES:
        found = dr.tree_rule_ids(tree)
        assert found is not None, tree.name
        (strategy,) = sorted((tree / "strategies").glob("*.strategy.yaml"))
        every = _every_rationale_id(
            yaml.safe_load(strategy.read_text(encoding="utf-8")), set()
        )
        assert every, tree.name
        assert found >= every, (tree.name, sorted(every - found))
        # 기본 결정의 id 는 NO_ACTION 봉마다 실린다 — 빠지면 거래일이 전부 null 이다.
        assert DEFAULT_RULE in found, tree.name


def test_r2_a_no_action_bars_default_rule_id_does_not_void_the_day(
    world: World, tmp_path: Path
) -> None:
    """NO_ACTION 봉이 실은 기본 규칙 id 는 «그 날 뒤에 트리가 바뀌었다» 가 아니다."""
    bars = [
        *[bar for bar in STRATEGY_BARS if bar.day == "20261204"],
        Bar("20261204", "1001", NO_ACTION_OUTCOME),
    ]
    rewrite_strategy_leaf(world, bars)
    write_bars_document(
        world.bars_dir,
        f"stock-{STRATEGY_SYMBOL}-r1-20261204",
        STRATEGY_SYMBOL,
        bars,
        {"0900": ENTRY_RULE, "1000": STOP_RULE, "1001": DEFAULT_RULE},
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    block = _stop_block(world, config, "2026-12-04")
    assert block["decision_bars_covered"] is True
    assert block["verdict"] == "OBSERVED"


def test_r2_an_abort_written_after_boot_still_judges_the_stop(
    world: World, tmp_path: Path
) -> None:
    """러너가 봉이 돈 **뒤** 에 적는 ABORT 는 «부팅이 거부됐다» 가 아니다."""
    path = (
        world.cfg.state_dir
        / sb.load_config().tenant_sessions_subdir
        / f"stock-{STRATEGY_SYMBOL}-r1-20261204"
        / "session.log"
    )
    path.write_text(
        path.read_text(encoding="utf-8")
        + "2026-12-04 15:50:02 ABORT: the producer halted in the session"
        " (producer rc=1, run rc=0)\n",
        encoding="utf-8",
    )
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    day = _day(
        _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE), "2026-12-04"
    )
    assert day["boot"] == dr.BOOT_REFUSED
    assert "producer halted" in day["boot_reason"]
    block = day["stop_execution"]
    assert [firing["verdict"] for firing in block["firings"]] == ["OBSERVED"]
    assert block["verdict"] == "OBSERVED"


def test_r2_a_day_that_booted_without_any_record_cannot_say_unobserved(
    world: World, tmp_path: Path
) -> None:
    """BOOT 뒤 ABORT 이고 그 날의 결정 기록이 0 이면 발화를 셀 수 없다.

    12-08 의 세션은 BOOT 줄 뒤에 ABORT 가 적혀 있고(생산자가 장중에 멎은 날의 모양)
    어느 세대도 그 날의 기록을 갖지 않는다. «부팅했는데 기록이 없다» 는
    :func:`day_report._booted` 로만 보면 ABORT 가 있는 이 날을 놓치고, 그 날이
    «발화 없음» 으로 보고된다.
    """
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document, notes = _build(world, stop_rules_config=config)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-08")
    assert day["boot"] == dr.BOOT_REFUSED
    block = day["stop_execution"]
    assert block["rule_ids_declared"] is True
    assert block["stop_rule_in_tree"] is True
    assert block["firings"] == []
    assert block["decision_bars_covered"] is False
    assert block["verdict"] is None
    assert "봉이 돌았는데 그 날의 기록이 없다" in dr.render_text(document, notes=notes)


def add_market_bar_only(leaf: Path, instrument: str, day: str, minute: str) -> None:
    """그 잎의 **시세 저장소에만** 봉 하나를 더한다 — 결정 기록이 없는 봉이다.

    그 세대는 그 날을 «가진» 세대로 셈해지지만(:func:`day_report._attributed` 는
    시세 봉의 날도 본다) 그 날의 결정 기록은 하나도 없다.
    """
    raw_event_id = _raw_event_id(instrument, day, minute)
    snapshot_id = f"snap-{day}-{minute}"
    conn = sqlite3.connect(leaf / si.MARKETFEED_FILE_NAME)
    try:
        conn.execute(
            "INSERT INTO snapshots VALUES (?, ?, ?, ?)",
            (snapshot_id, instrument, _as_of_ms(raw_event_id), "{}"),
        )
        conn.execute(
            "INSERT INTO preimages VALUES (?, ?, ?)",
            (snapshot_id, raw_event_id, json.dumps({"entries": []})),
        )
        conn.commit()
    finally:
        conn.close()


def test_r2_a_partly_read_generation_only_voids_the_days_it_has_records_for(
    world: World, tmp_path: Path
) -> None:
    """봉인을 다 읽지 못한 옛 세대가 그 날의 기록이 없는 날까지 못 세게 하지는 않는다."""
    regenesis(
        world,
        early=[bar for bar in STRATEGY_BARS if bar.day == "20261203"],
        late=[bar for bar in STRATEGY_BARS if bar.day == "20261204"],
    )
    archive = (
        world.cfg.state_dir
        / f"{STRATEGY_TREE}-data"
        / "archive"
        / f"{STRATEGY_SYMBOL}.{ARCHIVE_TAG}"
    )
    # 옛 세대는 12-04 의 시세 봉만 갖는다 — 그 날의 결정 기록은 없다.
    add_market_bar_only(archive, STRATEGY_SYMBOL, "20261204", "0800")
    break_one_band_row(archive)
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    tenant = _tenant(_document(world, stop_rules_config=config), STRATEGY_TREE)
    # 전제: 12-04 에 두 세대가 걸려 있다 — 그래서 한 세대로 적히지 않는다.
    assert _day(tenant, "2026-12-04")["leaf_generation"] is None
    # 12-03 은 그 세대가 기록을 가진 날이다 — 그 날은 셀 수 없다.
    early = _day(tenant, "2026-12-03")["stop_execution"]
    assert (early["decision_bars_covered"], early["verdict"]) == (False, None)
    # 12-04 의 결정 기록은 라이브 세대만의 것이다 — 옛 세대의 결손이 묶지 않는다.
    late = _day(tenant, "2026-12-04")["stop_execution"]
    assert late["decision_bars_covered"] is True
    assert late["verdict"] == "OBSERVED"


def alive_proc_root(world: World, day: str, tmp_path: Path) -> Path:
    """그 세션의 ``run pid`` 가 살아 있는 ``/proc`` 대역 — 상태를 RUNNING 으로 만든다."""
    session = (
        world.cfg.state_dir
        / sb.load_config().tenant_sessions_subdir
        / f"stock-{STRATEGY_SYMBOL}-r1-{day}"
    )
    proc = tmp_path / "proc" / "1"
    proc.mkdir(parents=True)
    (proc / "cmdline").write_bytes(b"bash\x00" + str(session).encode() + b"\x00")
    return tmp_path / "proc"


def test_r2_a_booted_day_still_running_makes_no_day_verdict(
    world: World, tmp_path: Path
) -> None:
    """부팅해 봉이 도는 중인 날은 판정하지 않는다 — 봉이 돌았는지와는 다른 사유다."""
    crash_session_after_boot(world, "20261204")
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document = _document(
        world,
        stop_rules_config=config,
        today=dt.date(2026, 12, 4),
        proc_root=alive_proc_root(world, "20261204", tmp_path),
    )
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-04")
    # 부팅은 했다(BOOT 줄이 있다) — 그래서 「봉이 돌지 않았다」로는 걸리지 않는다.
    assert day["boot"] == dr.BOOT_RUNNING
    assert "RUNNING" in day["boot_reason"]
    block = day["stop_execution"]
    assert block["decision_bars_covered"] is True
    assert [firing["verdict"] for firing in block["firings"]] == ["OBSERVED"]
    assert block["verdict"] is None


def test_r2_the_reason_line_names_the_unread_seal_rows(
    world: World, tmp_path: Path
) -> None:
    """사유 줄이 «봉인 행을 다 읽지 못한 세대» 도 적는다 — 봉 문서 탓으로만 읽히지 않는다."""
    break_one_band_row(world.cfg.state_dir / f"{STRATEGY_TREE}-data" / STRATEGY_SYMBOL)
    config = write_stop_rules(tmp_path / "stop-rules.yaml", STOP_RULE)
    document, notes = _build(world, stop_rules_config=config)
    assert "봉인 행을 다 읽지 못했다" in dr.render_text(document, notes=notes)


# --------------------------------------------------------------------------- #
# 잔고 평탄 해제 — 결정 기록 DR-0006
# (``docs/plans/2026-12-04-tos-reservation-release-amendment.md`` §4 · §6-4)
# --------------------------------------------------------------------------- #

#: 12-03 에 왕복 하나 · 그 날 예약 하나가 잔고 평탄으로 풀린다. 12-04 · 12-07 은 깨끗한
#: 왕복만 — 해제는 그 날에만 서야 한다.
FLAT_RELEASE_BARS = [
    *round_trip("20261203", "f1"),
    Bar("20261203", "1100", flat_release="p1"),
    *round_trip("20261204", "f2"),
    *round_trip("20261207", "f3"),
]

#: 같은 날, 원장이 거부해 그 날의 시도가 거부로 끝난 모양 — 해제가 아니다.
REFUSED_RELEASE_BARS = [
    *round_trip("20261203", "f1"),
    Bar("20261203", "1100", flat_release="p1", flat_release_refused=True),
    *round_trip("20261204", "f2"),
]

#: :data:`FLAT_RELEASE_BARS` 와 **같은 세 날**인데 12-03 의 시도만 거부로 끝난다 —
#: 그 한 가지 차이가 깨끗한 날 수를 하나 줄여야 한다.
REFUSED_ON_A_COUNTED_DAY_BARS = [
    *round_trip("20261203", "f1"),
    Bar("20261203", "1100", flat_release="p1", flat_release_refused=True),
    *round_trip("20261204", "f2"),
    *round_trip("20261207", "f3"),
]

#: 12-03 에 거부로 끝나고 12-04 에 **같은 예약**이 풀린다. 날마다 다른 사실이다.
REFUSED_THEN_RELEASED_NEXT_DAY_BARS = [
    *round_trip("20261203", "f1"),
    Bar("20261203", "1100", flat_release="p1", flat_release_refused=True),
    *round_trip("20261204", "f2"),
    Bar("20261204", "1100", flat_release="p1"),
    *round_trip("20261207", "f3"),
]


def test_a_broker_flat_release_stands_on_its_own_day_with_what_the_row_carries(
    world: World,
) -> None:
    """DR-0006 의 사실은 증거 행에만 있다 — 일지가 그 행을 그 날에 보인다.

    원장의 전이 원인은 커널이 받는 유일한 값(``FINAL_QUANTITY_PROOF``)이라, 원장만
    읽으면 이 해제가 주문별 체결 증명으로 읽힌다.
    """
    rewrite_strategy_leaf(world, FLAT_RELEASE_BARS)
    tenant = _tenant(_document(world), STRATEGY_TREE)

    (release,) = _day(tenant, "2026-12-03")["broker_flat_releases"]
    assert release == {
        "reservation_id": masked_reservation_id("p1"),
        "command_id": f"broker-flat-release-{masked_reservation_id('p1')}",
        "trading_date": "20261203",
        "rcl_writer_epoch": 7,
        "rcl_last_seq": 313,
        "balance_reads_gap_ms": 600,
    }
    # 그 날만이다 — 앞뒤 날은 읽었고 한 건도 없었다.
    for date in ("2026-12-04", "2026-12-07", "2026-12-09"):
        assert _day(tenant, date)["broker_flat_releases"] == []
    assert all(day["broker_flat_release_refusals"] == [] for day in tenant["days"])


def test_a_day_without_a_flat_release_carries_the_empty_lists_and_no_line(
    world: World,
) -> None:
    """해제가 없는 날은 키가 **있고** 빈 목록이다 — 줄은 나지 않는다(이웃과 같다)."""
    document, notes = _build(world)
    tenant = _tenant(document, STRATEGY_TREE)

    assert all(day["broker_flat_releases"] == [] for day in tenant["days"])
    assert all(day["broker_flat_release_refusals"] == [] for day in tenant["days"])
    assert "잔고 평탄" not in dr.render_text(document, notes=notes)


def test_the_flat_release_line_is_not_a_fill_nor_a_broker_refusal(
    world: World,
) -> None:
    """체결로 증명된 해제도, «브로커 미접수» 도 아니라고 줄이 적는다."""
    rewrite_strategy_leaf(world, FLAT_RELEASE_BARS)
    document, notes = _build(world)
    text = dr.render_text(document, notes=notes)

    assert "2026-12-03 잔고 평탄으로 예약 해제 1건" in text
    assert "체결 증명이 아니라 인식된 비거래 변화" in text
    assert dr.BROKER_FLAT_RELEASE_KIND in text
    assert f"예약 {masked_reservation_id('p1')}" in text


def test_a_flat_release_is_counted_as_neither_a_send_nor_a_fill(world: World) -> None:
    """해제는 전송도 체결도 아니다 — ``never_sent`` 도, 체결 수도 늘지 않는다."""
    rewrite_strategy_leaf(world, FLAT_RELEASE_BARS)
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")

    assert day["fill_states"] == {
        "full": 2,
        "partial": 0,
        "unfilled": 0,
        "unknown": 0,
        "never_sent": 0,
        "attempts_unreadable": 0,
        "same_side_retries_estimated": 0,
    }
    assert (day["entries"], day["exits"], day["round_trips"]) == (1, 1, 1)
    assert day["unresolved"] == []
    # 해제 자체는 사고가 아니다(DR-0006 이 Non-Live 범위에서 받아들인 경로다).
    assert day["clean"] is True


def test_the_identifiers_reach_the_document_without_the_account_number(
    world: World,
) -> None:
    """예약 id 는 ``resv-{계좌}-{종목}-{permit}`` 다 — 계좌는 문서에 들어가지 않는다.

    문서 전체를 걷는 redactor 는 이름표 없는 8자리 계좌를 가리지 못하고(값 규칙은 그
    과정의 ``*ACCOUNT*`` 환경변수에 기댄다), 그래서 식별자를 읽는 자리에서 뺀다.
    """
    rewrite_strategy_leaf(world, FLAT_RELEASE_BARS)
    document = _document(world)

    assert ACCOUNT in reservation_id("p1")
    assert ACCOUNT not in json.dumps(document, ensure_ascii=False)
    assert redact.redact_mapping(document) == document


def test_a_release_the_ledger_refused_is_shown_as_an_attempt_that_ended_refused(
    world: World,
) -> None:
    """증거 행은 원장 전이 **앞에** 적힌다 — 거부된 시도는 해제가 아니다.

    줄은 아는 것만 적는다: 그 시도가 거부로 끝났다는 것과 그 날의 판정이다. 그 예약이
    지금도 남아 있는지는 이 도구가 모른다(원장을 열지 않는다 — 뒤에 체결 증명으로
    풀렸을 수 있다). 해제 건수에는 결코 들어가지 않는다.
    """
    rewrite_strategy_leaf(world, REFUSED_RELEASE_BARS)
    document, notes = _build(world)
    tenant = _tenant(document, STRATEGY_TREE)
    day = _day(tenant, "2026-12-03")

    assert day["broker_flat_releases"] == []
    assert day["broker_flat_release_refusals"] == [
        {
            "reservation_id": masked_reservation_id("p1"),
            "command_id": f"broker-flat-release-{masked_reservation_id('p1')}",
            "trading_date": "20261203",
            "detail": "disk I/O error",
        }
    ]
    text = dr.render_text(document, notes=notes)
    assert "2026-12-03 잔고 평탄 해제를 시도했으나 원장이 거부 1건" in text
    assert "그 날의 마지막 시도가 거부로 끝났다" in text
    assert "뒤의 원장 상태는 이 도구가 읽지 않는다" in text
    assert "그 날은 깨끗한 날이 아니다" in text
    # 거짓이 될 수 있는 말은 적지 않는다 — 예약은 뒤에 체결 증명으로 풀렸을 수 있다.
    assert "예약이 남아 있다" not in text
    assert "disk I/O error" in text
    assert "잔고 평탄으로 예약 해제" not in text


def test_a_day_whose_release_attempt_ended_refused_is_not_a_clean_day(
    world: World,
) -> None:
    """거부로 끝난 시도가 있는 끝난 날은 깨끗한 날이 아니다(이슈 #1317 운영자 판단).

    원장을 읽지 않으므로 그 예약이 뒤에 풀렸는지 모른다 — 모르는 것을 «무사고» 로
    세면 운영자가 그 줄을 찾아 읽을 이유가 없어진다.
    """
    rewrite_strategy_leaf(world, FLAT_RELEASE_BARS)
    taken = dr.clean_days(_document(world))
    rewrite_strategy_leaf(world, REFUSED_ON_A_COUNTED_DAY_BARS)
    document, notes = _build(world)
    tenant = _tenant(document, STRATEGY_TREE)
    day = _day(tenant, "2026-12-03")

    assert day["clean"] is False
    assert len(day["broker_flat_release_refusals"]) == 1
    # 그 한 가지 차이로 그 날이 분자에서 빠진다 — 분모와 «진행 중» 은 그대로다.
    assert dr.clean_days(document) == (taken[0] - 1, taken[1], taken[2])
    assert tenant["totals"]["days_clean"] == taken[0] - 1
    assert "그 날은 깨끗한 날이 아니다" in dr.render_text(document, notes=notes)


def test_a_refusal_on_one_day_does_not_hide_behind_the_next_days_release(
    world: World,
) -> None:
    """판정의 단위는 ``(거래일, 예약)`` 이다 — D 의 거부와 D+1 의 해제가 둘 다 선다.

    명령 하나의 마지막 시도만 보면 D 가 아무 일 없던 날로 읽혀 깨끗한 날에 들어간다.
    """
    rewrite_strategy_leaf(world, REFUSED_THEN_RELEASED_NEXT_DAY_BARS)
    tenant = _tenant(_document(world), STRATEGY_TREE)
    refused = _day(tenant, "2026-12-03")
    released = _day(tenant, "2026-12-04")

    assert refused["broker_flat_releases"] == []
    assert [
        item["trading_date"] for item in refused["broker_flat_release_refusals"]
    ] == ["20261203"]
    assert refused["clean"] is False
    assert [item["trading_date"] for item in released["broker_flat_releases"]] == [
        "20261204"
    ]
    assert released["broker_flat_release_refusals"] == []
    # 해제 자체는 사고가 아니다(DR-0006 이 Non-Live 범위에서 받아들인 경로다).
    assert released["clean"] is True


def test_a_refusal_on_a_day_still_running_is_still_not_judged(world: World) -> None:
    """진행 중인 날은 거부 줄이 있어도 판정 보류다 — 그 날은 아직 끝나지 않았다."""
    rewrite_strategy_leaf(
        world,
        [
            *round_trip("20261207", "f1"),
            Bar("20261207", "1100", flat_release="p1", flat_release_refused=True),
        ],
    )
    _preboot_session(world, "20261207")
    document = _document(world, today=dt.date(2026, 12, 7))
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-07")

    assert day["boot"] == dr.BOOT_RUNNING
    assert len(day["broker_flat_release_refusals"]) == 1
    assert day["clean"] is None


def test_the_refusal_verdict_is_the_same_in_any_window(world: World) -> None:
    """그 날 잎이 가진 행의 성질이다 — `--from`/`--to` 로 뒤집히지 않는다."""
    rewrite_strategy_leaf(world, REFUSED_THEN_RELEASED_NEXT_DAY_BARS)
    wide = _tenant(_document(world), STRATEGY_TREE)
    narrow = _tenant(
        _document(world, start=dt.date(2026, 12, 4), end=dt.date(2026, 12, 4)),
        STRATEGY_TREE,
    )
    one_day = _tenant(
        _document(world, start=dt.date(2026, 12, 3), end=dt.date(2026, 12, 3)),
        STRATEGY_TREE,
    )

    for cell in ("clean", "broker_flat_release_refusals", "broker_flat_releases"):
        assert _day(one_day, "2026-12-03")[cell] == _day(wide, "2026-12-03")[cell]
        assert _day(narrow, "2026-12-04")[cell] == _day(wide, "2026-12-04")[cell]
    assert _day(one_day, "2026-12-03")["clean"] is False
    assert _day(narrow, "2026-12-04")["clean"] is True


def test_a_refused_release_retried_and_taken_shows_one_release(world: World) -> None:
    """거부 뒤 같은 날 다시 적는다 — 그 날의 마지막 시도가 결정한다(판정도 그대로)."""
    rewrite_strategy_leaf(
        world,
        [
            *round_trip("20261203", "f1"),
            Bar("20261203", "1100", flat_release="p1", flat_release_refused=True),
            Bar("20261203", "1101", flat_release="p1"),
        ],
    )
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")

    assert len(day["broker_flat_releases"]) == 1
    assert day["broker_flat_release_refusals"] == []
    assert day["clean"] is True


def test_a_refusal_for_another_reservation_does_not_cancel_this_release(
    world: World,
) -> None:
    """짝은 ``command_id`` 로 맞춘다 — 다른 예약의 거부가 이 해제를 지우지 않는다."""
    rewrite_strategy_leaf(
        world,
        [
            *round_trip("20261203", "f1"),
            Bar("20261203", "1100", flat_release="p1"),
            Bar(
                "20261203",
                "1101",
                flat_release="p2",
                flat_release_refused=True,
                flat_release_detail="expected_seq mismatch",
            ),
        ],
    )
    day = _day(_tenant(_document(world), STRATEGY_TREE), "2026-12-03")

    assert [item["reservation_id"] for item in day["broker_flat_releases"]] == [
        masked_reservation_id("p1")
    ]
    (refusal,) = day["broker_flat_release_refusals"]
    assert refusal["reservation_id"] == masked_reservation_id("p2")
    assert refusal["detail"] == "expected_seq mismatch"


def test_a_flat_release_whose_day_cannot_be_read_is_not_dropped(world: World) -> None:
    """거래일을 정할 수 없는 해제는 조용히 사라지지 않고 사유 줄이 된다."""
    rewrite_strategy_leaf(
        world,
        [*round_trip("20261203", "g1")],
        prelude=[
            (
                3,
                "BROKER_FLAT_RELEASE",
                {
                    "reservation_id": reservation_id("undated"),
                    "account": ACCOUNT,
                    "command_id": f"broker-flat-release-{reservation_id('undated')}",
                    "trading_date": None,
                    "rcl_writer_epoch": 7,
                    "rcl_last_seq": 2,
                    "first_balance_read_started_ms": 1_000,
                    "confirmation_balance_read_started_ms": 1_600,
                },
            )
        ],
    )
    document, notes = _build(world)
    tenant = _tenant(document, STRATEGY_TREE)

    assert all(day["broker_flat_releases"] == [] for day in tenant["days"])
    (note,) = [note for note in notes if "거래일을 정할 수 없다" in note.text]
    assert "잔고 평탄 해제 1건의 거래일을 정할 수 없다" in note.text
    # 셀 수 없게 만드는 것이 아니다 — 종료코드를 올리지 않는다.
    assert note.blocking is False


def test_a_withheld_flat_release_verdict_is_not_a_release(world: World) -> None:
    """``RCL_REFUSED`` 가 아닌 ``BROKER_FLAT_RELEASE_HELD`` 는 일지에 서지 않는다.

    그 행들은 **풀 예약이 없던** 평가의 판정이고 ``trading_date`` 칸이 없다 — 날짜 행에
    세울 근거가 없다. ``NOT_ELIGIBLE`` 은 풀 예약이 없는 tenant 의 평상 상태다.
    """
    rewrite_strategy_leaf(
        world,
        [*round_trip("20261203", "h1")],
        prelude=[
            (
                3,
                "BROKER_FLAT_RELEASE_HELD",
                {
                    "account": ACCOUNT,
                    "instrument": STRATEGY_SYMBOL,
                    "verdict": "NOT_ELIGIBLE",
                    "settle_ms": 30_000,
                    "confirm_interval_ms": 5_000,
                },
            )
        ],
    )
    document, notes = _build(world)
    tenant = _tenant(document, STRATEGY_TREE)

    assert all(day["broker_flat_releases"] == [] for day in tenant["days"])
    assert all(day["broker_flat_release_refusals"] == [] for day in tenant["days"])
    assert "잔고 평탄" not in dr.render_text(document, notes=notes)
    assert all("NOT_ELIGIBLE" not in note.text for note in notes)


def test_a_day_whose_only_record_is_a_release_belongs_to_that_generation(
    world: World,
) -> None:
    """해제 행만 있는 날도 그 세대의 날이다 — «기록이 없다» 는 그 날 거짓이 된다.

    잎의 봉은 12-03 뿐이고 12-04 에는 해제 행 하나만 있다. 그 행을 세대의 날로 세지
    않으면 12-04 는 «부팅했는데 어느 세대에도 그날의 기록이 없다» 로 종료코드를
    올리는데, 그 문장 자체가 거짓이다 — 그 세대가 그 날의 행을 가지고 있다.
    """
    rewrite_strategy_leaf(
        world,
        round_trip("20261203", "r1"),
        prelude=[
            (
                3,
                "BROKER_FLAT_RELEASE",
                {
                    "reservation_id": reservation_id("p9"),
                    "account": ACCOUNT,
                    "command_id": f"broker-flat-release-{reservation_id('p9')}",
                    "trading_date": "20261204",
                    "rcl_writer_epoch": 7,
                    "rcl_last_seq": 2,
                    "first_balance_read_started_ms": 1_000,
                    "confirmation_balance_read_started_ms": 1_600,
                },
            )
        ],
    )
    document, notes = _build(world)
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-04")

    assert len(day["broker_flat_releases"]) == 1
    assert day["leaf_generation"] == dr.LIVE_GENERATION
    assert day["leaf_generation_note"] is None
    # 봉도 해제도 없는 다른 날들은 여전히 «모름» 이다 — 바뀌는 것은 12-04 뿐이다.
    missing = [note.text for note in notes if "그날의 기록이 없다" in note.text]
    assert missing and not any("2026-12-04" in text for text in missing)


# --------------------------------------------------------------------------- #
# 가리기 — 한 번만 가리고, 그 값을 tenant 행과 합계 줄이 함께 쓴다
# --------------------------------------------------------------------------- #

ALIAS_ENV = "REVIEW_ACCOUNT_ALIAS"
SECOND_SYMBOL = "000002"
SECOND_TREE = f"cp3-setup-d-stock-{SECOND_SYMBOL}"
SYNTHETIC_STOCK_SYMBOL = "000004"
WIDE_SYMBOLS = (STRATEGY_SYMBOL, CANARY_SYMBOL, SECOND_SYMBOL, SYNTHETIC_STOCK_SYMBOL)


def symbol_named_contract(symbol: str) -> str:
    """그 종목의 계약 이름 — 출하 설정처럼 **종목 코드를 이름에 담는다**.

    출하 ``config/execution.yaml`` 의 주식 계약은 ``krx_stock_005930`` 이다. 그 모양이
    이 결함의 운반체다: 지울 값이 종목과 같으면 계약 이름 **안에서** 가려지고, 그
    가려진 이름이 tenant 행과 합계 줄 두 곳에 실린다.
    """
    return f"synthetic_stock_{symbol}"


def write_symbol_named_contracts(path: Path) -> Path:
    """네 종목과 선물의 합성 ``execution.yaml`` — 계약 이름이 종목을 담는 모양."""
    path.write_text(
        "stock_contract_spec:\n"
        + "".join(
            f"  {symbol_named_contract(symbol)}:\n"
            + _SPEC_BODY.format(rate=COMMISSION_RATE, prefix=symbol)
            for symbol in WIDE_SYMBOLS
        )
        + "futures_contract_spec:\n"
        + f"  {FUTURES_CONTRACT}:\n"
        + _SPEC_BODY.format(rate=COMMISSION_RATE, prefix=FUTURES_INSTRUMENT)
        + "cost_assumptions:\n"
        + f"  stock_sell_tax_rate: {SELL_TAX_RATE}\n"
        + "  hypothetical_slippage: null\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def wide_world(world: World) -> World:
    """전략 주식 tenant 둘이 한 전송을 쓰고 셋째가 다른 전송을 쓰는 세계.

    기본 세계의 전략 tenant 는 하나뿐이라 합계 줄의 ``cost_contracts`` 가 한 칸이고
    전송 묶음도 하나다. 읽는 쪽이 대조하는 것은 **목록과 그 순서**이므로, 그 대조가
    실제로 걸리는 모양(한 전송에 둘 · 전송 둘 · 카나리아 하나)을 여기서 만든다.
    """
    sessions_root = world.cfg.state_dir / sb.load_config().tenant_sessions_subdir
    for symbol, environment in (
        (SECOND_SYMBOL, "MOCK_VTS"),
        (SYNTHETIC_STOCK_SYMBOL, "SYNTHETIC"),
    ):
        spec = TreeSpec(
            tree_id=f"cp3-setup-d-stock-{symbol}",
            market="stock",
            symbol=symbol,
            environment=environment,
            rules=(ENTRY_RULE, TARGET_RULE, STOP_RULE),
        )
        write_tree(world.trees, spec)
        leaf = write_leaf(
            world.cfg.state_dir / f"{spec.tree_id}-data" / symbol, symbol, STRATEGY_BARS
        )
        write_session(
            sessions_root,
            label=f"stock-{symbol}-r1",
            day="20261203",
            spec=spec,
            leaf=leaf,
            outcome="ended",
        )
    world.roles.write_text(
        'schema: "tos-stock-tenants/1"\ntenants:\n'
        f'  - {{symbol: "{STRATEGY_SYMBOL}", name: "합성전자", role: "experiment-a"}}\n'
        f'  - {{symbol: "{CANARY_SYMBOL}", name: "합성카나리아", role: "canary"}}\n'
        f'  - {{symbol: "{SECOND_SYMBOL}", name: "합성화학", role: "experiment-b"}}\n'
        f'  - {{symbol: "{SYNTHETIC_STOCK_SYMBOL}", name: "합성중공업",'
        ' role: "experiment-c"}\n',
        encoding="utf-8",
    )
    return world


def only_these_account_values(
    monkeypatch: pytest.MonkeyPatch, accounts: Mapping[str, str] | None = None
) -> None:
    """이 과정의 계좌 환경을 시험이 **전부** 정한다.

    ``account_values_from_env`` 는 이름에 ``ACCOUNT`` 가 든 변수를 모두 읽으므로,
    호스트에 그런 변수가 하나라도 있으면 같은 시험이 호스트마다 다른 값을 지운다.
    """
    for name in list(os.environ):
        if redact.ACCOUNT_ENV_SUBSTRING in name.upper():
            monkeypatch.delenv(name, raising=False)
    for name, value in (accounts or {}).items():
        monkeypatch.setenv(name, value)


def _all_strings(value: Any, *, keys: bool) -> Iterator[str]:
    """문서의 모든 문자열 — ``keys`` 면 키까지."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for name, item in value.items():
            if keys and isinstance(name, str):
                yield name
            yield from _all_strings(item, keys=keys)
    elif isinstance(value, list):
        for item in value:
            yield from _all_strings(item, keys=keys)


def _redactable_strings(value: Any, key: str | None = None) -> Iterator[str]:
    """가려졌어야 할 문자열들 — 닫힌 어휘의 낱말과 스키마 키 이름은 뺀다.

    닫힌 어휘의 낱말은 비밀이 무엇이든 그 자리에 있으므로 숨기는 것이 없고(그래서
    선언이 면제한다), 스키마 키 이름은 가리기가 바꾸지 않는다. 그 둘을 뺀 나머지
    전부에서는 지울 값이 사라져야 한다 — **자료인 키**(``count_maps``)도 그 나머지에 든다.
    """
    policy = dr.DOCUMENT_POLICY
    if isinstance(value, str):
        shape = policy.vocabulary.get(key) if key is not None else None
        if shape is None or not shape.fullmatch(value):
            yield value
    elif isinstance(value, dict):
        for name, item in value.items():
            if key in policy.count_maps and isinstance(name, str):
                yield name
            yield from _redactable_strings(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _redactable_strings(item, key)


def _schema_keys(value: Any, key: str | None = None) -> set[str]:
    """스키마가 정한 키들 — 한 자리라도 이름이 바뀌면 읽는 쪽이 그 필드를 못 찾는다.

    자료인 키(``count_maps`` 의 칸 이름)는 빼고 센다. 그 이름은 선언과 런타임 기록에서
    온 값이라 가릴 값에 따라 **바뀌는 것이 맞다**(:func:`_key_rules_hold` 가 본다).
    """
    found: set[str] = set()
    if isinstance(value, dict):
        if key in dr.DOCUMENT_POLICY.count_maps:
            return found
        for name, item in value.items():
            found.add(name)
            found |= _schema_keys(item, name)
    elif isinstance(value, list):
        for item in value:
            found |= _schema_keys(item, key)
    return found


def _survives(document: dict[str, Any], value: str) -> bool:
    """가려졌어야 할 값이 남았나 — 자리 표시 **안**과 선언된 면제는 빼고.

    자리 표시가 그 낱말을 담을 수 있다(``<계좌>`` 의 «계좌»). 한 번만 가린 문서에도
    그 자리 표시는 남으므로, 자리 표시를 가른 뒤에 찾는다.
    """
    rendered = "\u0000".join(_redactable_strings(document))
    for placeholder in (redact.PATH_PLACEHOLDER, redact.ACCOUNT_PLACEHOLDER):
        rendered = rendered.replace(placeholder, "\u0000")
    return value in rendered


def _key_rules_hold(
    value: Any,
    *,
    account_values: Sequence[str],
    extra_paths: Sequence[str],
    key: str | None = None,
) -> None:
    """키의 두 규칙 — 스키마 이름은 애초에 가릴 것이 없고, 자료인 키는 이미 지워져 있다.

    앞의 것이 생산자가 스키마 키를 가리지 않아도 되는 근거다(하나라도 경로·계좌 모양을
    담으면 여기서 red). 뒤의 것이 자료인 키에서 계좌·경로가 빠져나가지 않았다는 근거다.
    """
    if isinstance(value, dict):
        data_keys = key in dr.DOCUMENT_POLICY.count_maps
        for name, item in value.items():
            if isinstance(name, str):
                if data_keys:
                    assert (
                        redact.redact_text(
                            name,
                            account_values=account_values,
                            extra_paths=extra_paths,
                        )
                        == name
                    ), f"자료인 키가 가릴 값을 담았다: {name!r}"
                else:
                    assert (
                        redact.redact_text(name) == name
                    ), f"스키마 키가 가릴 모양을 담았다: {name!r}"
            _key_rules_hold(
                item,
                account_values=account_values,
                extra_paths=extra_paths,
                key=name,
            )
    elif isinstance(value, list):
        for item in value:
            _key_rules_hold(
                item, account_values=account_values, extra_paths=extra_paths, key=key
            )


def _labels_agree(document: dict[str, Any]) -> None:
    """합계 줄의 이름표가 그 줄이 덮는 tenant 행과 같은 공개 값인가.

    읽는 쪽의 대조를 그대로 다시 한다
    (``services/dashboard/routes/tos_days.py::_check_transports``) — 거기서 거부되면
    그 구간의 일지가 통째로 «일지 없음» 이 되므로, 어긋나는 자리를 여기서 이름으로 짚는다.
    """
    strategy = [t for t in document["tenants"] if t["role"] == dr.ROLE_STRATEGY]
    buckets: dict[str | None, list[dict[str, Any]]] = {}
    for tenant in strategy:
        buckets.setdefault(tenant["transport"], []).append(tenant)
    lines = {
        line["transport"]: line for line in document["strategy_summary"]["transports"]
    }
    assert len(lines) == len(document["strategy_summary"]["transports"])
    assert set(lines) == set(buckets)
    for name, line in lines.items():
        bucket = buckets[name]
        assert line["tenants"] == len(bucket)
        assert line["cost_contracts"] == [t["cost_contract"] for t in bucket]
        sources = {t["source"] for t in bucket}
        assert line["source"] == (sources.pop() if len(sources) == 1 else None)


def redaction_case(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    alias: str | None = None,
    accounts: Mapping[str, str] | None = None,
    session_ref: str | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    """그 가리기 설정에서 생산자가 내놓는 문서 — 계약 이름이 종목을 담는 세계에서."""
    if accounts is None:
        accounts = {} if alias is None else {ALIAS_ENV: alias}
    only_these_account_values(monkeypatch, accounts)
    return _document(
        world,
        execution_config=write_symbol_named_contracts(tmp_path / "execution.yaml"),
        env={
            dr.SESSION_REF_ENV: str(world.pin if session_ref is None else session_ref)
        },
        **overrides,
    )


def served_answer(document: dict[str, Any], path: Path) -> Any:
    """그 문서를 파일로 두고 라우트가 읽은 답 — 화면이 받는 것 그대로.

    모델만 통과시키면 route 의 스키마 대조(``_SUPPORTED_SCHEMA``)가 시험되지 않는다.
    """
    from services.dashboard.routes import tos_days as route

    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return route._read_document(path)


def test_the_summary_and_the_tenant_rows_name_one_public_contract(
    wide_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex 3회째 지적의 재현 입력 — 계좌 별명이 종목과 같고 고정 경로가 «계좌» 다.

    실패하던 값: 합계 줄의 계약 이름만 두 번 가려져
    ``synthetic_stock_<<경로>>`` 가 됐다(자리 표시 ``<계좌>`` 의 낱말이 문서를 닫는
    두 번째 패스에서 다시 경로로 걸린다). tenant 행은 ``synthetic_stock_<계좌>`` 였고,
    읽는 쪽의 목록 대조가 어긋나 그 구간의 일지가 통째로 «일지 없음» 이 됐다.
    """
    from services.dashboard.routes.tos_days import TosDaysDocument

    document = redaction_case(
        wide_world, tmp_path, monkeypatch, alias=STRATEGY_SYMBOL, session_ref="계좌"
    )
    masked = symbol_named_contract(redact.ACCOUNT_PLACEHOLDER)
    masked_tree = f"cp3-setup-d-stock-{redact.ACCOUNT_PLACEHOLDER}"
    assert _tenant(document, masked_tree)["cost_contract"] == masked
    (line,) = [
        entry
        for entry in document["strategy_summary"]["transports"]
        if entry["transport"] == "KIS_MOCK"
    ]
    assert line["cost_contracts"] == [masked, symbol_named_contract(SECOND_SYMBOL)]
    assert not _survives(document, STRATEGY_SYMBOL)
    _labels_agree(document)
    TosDaysDocument.model_validate(document)


def _captured_build(
    world: World, config: Path
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """기준 문서와, 그것을 만든 **가리기 앞의** tenant 블록들.

    블록 하나는 잎의 세 저장소를 읽어 만든다. 설정마다 그것을 다시 읽으면 아래 훑기가
    분 단위가 되므로, 블록을 한 번 만들어 설정마다 같은 입력으로 쓴다 — 훑는 것은
    블록을 만드는 길이 아니라 그 블록을 문서로 닫는 길(가리기와 합계)이다.
    """
    blocks: dict[str, dict[str, Any]] = {}
    real = dr.tenant_block

    def capture(*, tenant: Any, **kwargs: Any) -> tuple[dict[str, Any], list[Any]]:
        block, errors = real(tenant=tenant, **kwargs)
        blocks[tenant.tree_id] = block
        return block, errors

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(dr, "tenant_block", capture)
        document = _document(world, execution_config=config)
    return document, blocks


def _replay_blocks(blocks: dict[str, dict[str, Any]]) -> Any:
    """같은 블록을 다시 내는 ``tenant_block`` — 설정마다 사본을 준다."""

    def replay(*, tenant: Any, **_: Any) -> tuple[dict[str, Any], list[Any]]:
        return json.loads(json.dumps(blocks[tenant.tree_id])), []

    return replay


def cache_the_readers(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    """설정마다 같은 파일을 다시 읽지 않게 입력 리더를 기억시킨다.

    훑기는 한 설정을 한 번 돌 때마다 YAML 스무 개를 다시 읽었다(한 바퀴 41ms 중 14ms).
    그 파일들은 훑는 동안 **바뀌지 않으므로** 기억시켜도 같은 입력이고, 훑는 길
    (가리기 · 합계 · 라우트)은 그대로다 — :func:`_replay_blocks` 와 같은 이유다.
    """
    for name in ("load_assumptions", "trading_days", "load_stock_roles"):
        monkeypatch.setattr(
            dr, name, functools.lru_cache(maxsize=None)(getattr(dr, name))
        )
    found = tuple(
        export_symbols.discover_tenants(
            config_dir=world.trees, tree_glob=export_symbols.TENANT_TREE_GLOB_ALL
        )
    )
    monkeypatch.setattr(export_symbols, "discover_tenants", lambda **_: iter(found))


def _fragments(text: str) -> set[str]:
    """그 문자열의 조각들 — 구획과 각 구획의 첫 글자.

    가릴 값이 식별자와 **같을** 때만이 아니라 그 **안**에 있을 때도 깨졌다(계약 이름
    안의 종목 · ``tos-days/1`` 안의 ``day``). 조각까지 후보로 세워야 그 모양이 걸린다.
    """
    out: set[str] = {text[:1]}
    for part in re.split(r"[-_/:.T+ ]", text):
        if part:
            out.add(part)
            out.add(part[:1])
    return out


def _inner(text: str) -> set[str]:
    """닫힌 어휘 한 값의 대표 조각들 — 앞 한 글자 · 가운데 둘 · 뒤 둘.

    면제는 값 **전체**가 그 어휘의 모양일 때만 걸리므로(``fullmatch``), 어느 조각을
    가릴 값으로 세우든 지나는 길이 같다. 전부 세워도 덮는 것이 늘지 않아 대표만 센다.
    """
    middle = len(text) // 2
    return {text, text[:1], text[middle : middle + 2], text[-2:]}


def _vocabulary_values(value: Any, key: str | None = None) -> Iterator[str]:
    """선언된 닫힌 어휘 자리에 실제로 든 값들 — 그 **안**의 조각까지 훑기 위해."""
    if isinstance(value, str):
        shape = dr.DOCUMENT_POLICY.vocabulary.get(key) if key is not None else None
        if shape is not None and shape.fullmatch(value):
            yield value
    elif isinstance(value, dict):
        for name, item in value.items():
            yield from _vocabulary_values(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _vocabulary_values(item, key)


def _published_strings(document: dict[str, Any]) -> list[str]:
    """그 문서가 싣는 **모든** 문자열(값과 키)과 그 조각 · 자리 표시와 그 낱말.

    후보는 손으로 고르지 않고 문서에서 거둔다 — 필드가 하나 늘면 후보도 늘어난다.
    닫힌 어휘 자리의 값은 :func:`_inner` 의 대표 조각까지 센다: 읽는 쪽이 뜻으로
    대조하는 값이라, 그 안의 조각이 가릴 값이 되어도 문서가 서야 한다.
    """
    names: set[str] = {
        redact.PATH_PLACEHOLDER,
        redact.ACCOUNT_PLACEHOLDER,
        redact.PATH_PLACEHOLDER.strip("<>"),
        redact.ACCOUNT_PLACEHOLDER.strip("<>"),
        "<",
        ">",
        "/",
        "-",
        "_",
        ".",
    }
    for text in _all_strings(document, keys=True):
        if len(text) > 40:
            continue
        names.add(text)
        names |= _fragments(text)
    for text in sorted(set(_vocabulary_values(document))):
        names |= _inner(text)
    return sorted(name for name in names if name)


ALIAS_PATH_PAIRS = tuple(
    ({ALIAS_ENV: alias}, path)
    for alias in (
        STRATEGY_SYMBOL,
        symbol_named_contract(STRATEGY_SYMBOL),
        "KIS_MOCK",
        "strategy",
        "tax_krw",
        "tos-days",
        "2026-12-03",
        "1",
    )
    for path in (
        "계좌",
        "경로",
        "KIS_MOCK",
        "strategy",
        "tos-days/1",
        "2026-12-03",
        "1",
    )
)

#: 계좌 값이 **둘 이상**인 과정 — 하나로는 두 식별자를 같은 자리 표시로 덮을 수 없다.
MULTI_ACCOUNT_SETS = tuple(
    ({"A_ACCOUNT": first, "B_ACCOUNT": second}, path)
    for first, second in (
        ("2026-12-03", "2026-12-04"),
        ("-12-03", "-12-04"),
        (STRATEGY_SYMBOL, SECOND_SYMBOL),
        (symbol_named_contract(STRATEGY_SYMBOL), symbol_named_contract(SECOND_SYMBOL)),
        ("KIS_MOCK", "SYNTHETIC"),
        ("strategy", "canary"),
        (STRATEGY_TREE, SECOND_TREE),
        ("tos-days", "tax_krw"),
    )
    for path in (None, "계좌", "경로")
)


def test_no_redaction_setting_can_take_the_journal_off_the_page(
    wide_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """부류를 고정한다 — 가릴 값이 문서의 무엇과 같아도 **라우트가 일지를 내준다**.

    네 사례가 같은 부류였다: 가릴 값이 전송 이름과 같을 때(``KIS_MOCK``), 키 이름과
    같을 때(``tax_krw``), 계약 이름 **안**에 있을 때(종목), 그리고 읽는 쪽이 **뜻으로**
    대조하는 닫힌 어휘와 같을 때(``tos-days/1`` 의 조각 · ``strategy`` · 날짜). 그래서
    설정을 하나씩 고치지 않고, 문서가 싣는 문자열과 그 조각을 전부 거둬 차례로
    「가릴 값」 으로 세운다.

    설정마다 묻는 것은 다섯이다. (ⓐ) **라우트가** 그 문서를 파일에서 읽어 내주는가
    (모델만 통과시키면 route 의 스키마 대조가 시험되지 않는다 — 그래서 47개 설정이
    모델은 통과하면서 화면에서는 «일지 없음» 이었다), (ⓑ) 가려졌어야 할 값이 값과
    **자료인 키**에 남지 않았는가, (ⓒ) 합계 줄의 이름표가 그 줄이 덮는 tenant 행과
    같은가, (ⓓ) 필드 이름이 하나도 바뀌지 않았고 스키마 이름은 애초에 가릴 것이
    없는가, (ⓔ) 그 과정에서 CLI 글도 서는가.
    """
    from services.dashboard.routes import tos_days as route

    config = write_symbol_named_contracts(tmp_path / "execution.yaml")
    only_these_account_values(monkeypatch, None)
    baseline, blocks = _captured_build(wide_world, config)
    route.TosDaysDocument.model_validate(baseline)
    _labels_agree(baseline)
    candidates = _published_strings(baseline)
    assert len(candidates) >= 300

    settings: list[tuple[dict[str, str], str | None]] = [
        *(({ALIAS_ENV: name}, None) for name in candidates),
        *(({}, name) for name in candidates),
        *ALIAS_PATH_PAIRS,
        *MULTI_ACCOUNT_SETS,
    ]
    assert len(settings) >= 700
    monkeypatch.setattr(dr, "tenant_block", _replay_blocks(blocks))
    cache_the_readers(monkeypatch, wide_world)
    state_dir = str(wide_world.cfg.state_dir)
    served = tmp_path / dr.DOCUMENT_NAME
    for accounts, session_ref in settings:
        why = f"accounts={accounts} session_ref={session_ref!r}"
        only_these_account_values(monkeypatch, accounts)
        ref = str(wide_world.pin) if session_ref is None else session_ref
        document, _ = _build(
            wide_world, execution_config=config, env={dr.SESSION_REF_ENV: ref}
        )
        served.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        answer = route._read_document(served)
        assert (
            answer.available
        ), f"라우트가 일지를 내주지 않는다 ({why}): {answer.reason}"
        _labels_agree(document)
        pin = str(dr.pin_revision({dr.SESSION_REF_ENV: ref})[1])
        hidden = [state_dir, pin]
        hidden += [value for value in accounts.values() if len(value.strip()) >= 6]
        for value in hidden:
            assert not _survives(document, value), f"{value!r} 가 남았다 ({why})"
        assert _schema_keys(document) == _schema_keys(baseline), why
        _key_rules_hold(
            document,
            account_values=sorted(redact.account_values_from_env()),
            extra_paths=[state_dir, pin],
        )
        assert dr.render_text(document)


def test_an_account_value_equal_to_a_document_key_renames_nothing(
    wide_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """설정된 계좌 값이 필드 이름과 같아도 그 필드는 사라지지 않는다.

    실패 입력: 이름에 ``ACCOUNT`` 가 든 변수의 값이 ``tax_krw`` 인 과정. 가리기가
    문서의 **키**까지 걸던 동안 그 이름이 ``<계좌>`` 로 바뀌어 합계 줄의 필수 칸이
    사라지고, 읽는 쪽이 문서를 통째로 거부했다. #1306 은 같은 부류의 입구 하나
    (``extra_paths``)만 막았다.
    """
    from services.dashboard.routes.tos_days import TosDaysDocument

    document = redaction_case(wide_world, tmp_path, monkeypatch, alias="tax_krw")
    (line,) = [
        entry
        for entry in document["strategy_summary"]["transports"]
        if entry["transport"] == "KIS_MOCK"
    ]
    assert "tax_krw" in line
    assert redact.ACCOUNT_PLACEHOLDER not in line
    assert "tax_krw" in _day(_tenant(document, STRATEGY_TREE), "2026-12-03")
    TosDaysDocument.model_validate(document)


def test_a_target_inside_the_schema_name_still_leaves_the_contract_name(
    wide_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """읽는 쪽은 ``schema`` 를 **상수와 같은지**로 본다 — 한 글자만 바뀌어도 거부한다.

    실패 입력(Codex 재리뷰): 고정 파일 경로가 ``1`` · ``-`` · ``tos-days`` 이거나
    계좌 값이 ``tos-days`` 인 과정. ``tos-days/<경로>`` · ``<계좌>/1`` 이 되어 라우트가
    «unsupported schema» 로 그 구간의 일지를 통째로 내주지 않았다.
    """
    for accounts, session_ref in (
        ({}, "1"),
        ({}, "-"),
        ({}, "tos-days"),
        ({ALIAS_ENV: "tos-days"}, None),
        ({ALIAS_ENV: "days/1"}, None),
    ):
        document = redaction_case(
            wide_world,
            tmp_path,
            monkeypatch,
            accounts=accounts,
            session_ref=session_ref,
        )
        why = f"accounts={accounts} session_ref={session_ref!r}"
        assert document["schema"] == dr.DAYS_SCHEMA, why
        assert served_answer(document, tmp_path / dr.DOCUMENT_NAME).available, why


def test_a_target_equal_to_a_role_still_leaves_the_strategy_tenants(
    wide_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """읽는 쪽은 ``role`` 로 전략 tenant 를 **고른다** — 가리면 그 문서에 전략이 없다.

    실패 입력(Codex 재리뷰): 계좌 값이나 고정 경로가 ``strategy`` 인 과정. 역할이
    자리 표시가 되어 읽는 쪽에는 전략 tenant 가 0개인데 합계 줄은 그대로 있어,
    「합계가 tenant 와 어긋난다」 로 문서가 거부됐다.
    """
    for accounts, session_ref in (
        ({ALIAS_ENV: "strategy"}, None),
        ({}, "strategy"),
        ({}, "rate"),
        ({ALIAS_ENV: "canary"}, None),
    ):
        document = redaction_case(
            wide_world,
            tmp_path,
            monkeypatch,
            accounts=accounts,
            session_ref=session_ref,
        )
        why = f"accounts={accounts} session_ref={session_ref!r}"
        roles = {tenant["role"] for tenant in document["tenants"]}
        assert roles == {dr.ROLE_STRATEGY, dr.ROLE_CANARY, dr.ROLE_SIGNAL_ONLY}, why
        assert served_answer(document, tmp_path / dr.DOCUMENT_NAME).available, why


def test_two_account_values_equal_to_two_dates_keep_the_days_apart(
    wide_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """날짜는 읽는 쪽이 **묶는 키**다 — 둘이 한 이름이 되면 날 수가 어긋난다.

    실패 입력(Codex 재리뷰): ``*ACCOUNT*`` 변수 둘이 각각 ``2026-12-03`` ·
    ``2026-12-04`` 인 과정. 두 날이 같은 자리 표시로 합쳐져, 읽는 쪽이 다시 센 날 수가
    생산자의 수와 달라 문서가 거부됐다.
    """
    document = redaction_case(
        wide_world,
        tmp_path,
        monkeypatch,
        accounts={"A_ACCOUNT": "2026-12-03", "B_ACCOUNT": "2026-12-04"},
    )
    dates = [day["date"] for day in _tenant(document, STRATEGY_TREE)["days"]]
    assert dates == sorted(set(dates))
    assert {"2026-12-03", "2026-12-04"} <= set(dates)
    assert served_answer(document, tmp_path / dr.DOCUMENT_NAME).available


def test_an_account_value_inside_a_rule_id_is_removed_from_the_count_keys(
    wide_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """셈 매핑의 키는 **자료**다 — 규칙 id 안의 계좌는 거기서도 지워야 한다.

    ``exits_by_rule`` 의 키는 그 트리 선언에서 온 규칙 id 다. 스키마 이름을 그대로
    두는 선언이 그 키까지 그대로 두면, 같은 값이 ``stop_execution`` 의 ``rule_id``
    에서는 가려진 채 키에서는 파일 · 라우트 · CLI 글에 그대로 남는다.
    """
    document = redaction_case(
        wide_world,
        tmp_path,
        monkeypatch,
        alias=STOP_RULE,
        stop_rules_config=write_stop_rules(tmp_path / "rules.yaml", STOP_RULE),
    )
    day = _day(_tenant(document, STRATEGY_TREE), "2026-12-04")
    assert day["exits_by_rule"] == {redact.ACCOUNT_PLACEHOLDER: 1}
    (firing,) = day["stop_execution"]["firings"]
    assert firing["rule_id"] == redact.ACCOUNT_PLACEHOLDER
    assert STOP_RULE not in json.dumps(document, ensure_ascii=False)
    assert STOP_RULE not in dr.render_text(document)
    answer = served_answer(document, tmp_path / dr.DOCUMENT_NAME)
    assert answer.available
    assert STOP_RULE not in answer.document.model_dump_json(by_alias=True)


def test_the_declared_stop_verdicts_are_the_ones_the_judge_can_make() -> None:
    """선언한 어휘가 ``execution_stats.stop_execution`` 의 판정 **전부**인가.

    선언이 모자라면 그 판정이 든 날의 값이 가려져 화면이 뜻을 잃고, 넘치면 그 자리에
    든 다른 문자열이 면제된다. 그래서 그 함수의 입력 전부를 돌려 만든 판정과 센다.
    """
    from tools.tos_cp3 import execution_stats

    made = {
        execution_stats.stop_execution(
            stop_fired=fired,
            sent=sent,
            ordered_qty=ordered,
            filled_qty=filled,
            query_failed=failed,
        )
        for fired in (True, False)
        for sent in (True, False)
        for ordered in (None, 1, 2)
        for filled in (None, 0, 1, 2)
        for failed in (True, False)
    }
    assert made - {None} == set(dr.STOP_EXECUTION_VERDICTS)
