#!/usr/bin/env python3
"""`sts tos perf` — 종목·날짜별 체결과 손익(읽기 전용).

계획 ``docs/plans/2026-11-19-tos-usage-plan.md`` §5 «`sts tos perf` 최소판».
tenant 잎의 durable evidence 만 읽는다 — sqlite 는 ``file:...?mode=ro`` 로 열고
아무것도 쓰지 않는다. 방화벽(TOS-FW-R)상 이 모듈은 ``tos``/``tos_runtime`` 를
import 하지 않는다. 읽는 종류 이름은 런타임이 적는 상수와 같고, 그 출처를 아래
상수 옆에 적어 둔다.

**가격 기준 — 체결가가 있으면 체결가로.** 런타임이 적는 ``FILL_OBSERVED`` 는
브로커의 평균 체결가를 ``avg_execution_price`` 로 적는다
(``tos/runtime/src/tos_runtime/posttrade/fill_observer.py`` ``_emit``; 파서는
``tos/runtime/src/tos_runtime/recon/witness_kis.py`` ``KisOrderRow.avg_prvs``).
그 값은 브로커가 찍은 **원 단위 정수**다 — 트리의 ``price_scale`` 로 나누지
않는다. 그 키가 없거나 비어 있는 체결(그 필드가 생기기 전에 기록된 잎, 또는
브로커 행이 모호했던 체결)은 ``SEND_SEALED`` 의 ``send_seal.outbound_price``
— **보낸 주문의 지정가**(ORD_UNPR × price_scale) — 로 떨어진다. 도구는 어느
기준이 쓰였는지를 표와 JSON 양쪽에 적고, 가격을 지어내지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import (  # noqa: E402
    redact,
    status_board,
)
from tools.tos_cp3 import session_inputs as si  # noqa: E402
from tools.tos_cp3.inspect_session import (  # noqa: E402
    TENANT_DATA_PARENT_SUFFIX,
)

__all__ = [
    "Fill",
    "LeafReport",
    "PRICE_BASIS",
    "SIGNALS_ONLY_NOTE",
    "SymbolReport",
    "TENANT_DATA_PARENT_SUFFIX",
    "TENANT_TREE_GLOB",
    "UNKNOWN_SYMBOL",
    "build_report",
    "discover_leaves",
    "main",
    "read_leaf",
    "render_text",
    "run",
]

SEND_SEALED_KIND = "SEND_SEALED"
FILL_OBSERVED_KIND = "FILL_OBSERVED"
#: KIS_MOCK 전송 어댑터만 적는 행 — SYNTHETIC 잎에는 아예 없다
#: (``tos/runtime/src/tos_runtime/transport/kis_mock/adapter.py`` ``_finish``).
TRANSPORT_SEND_KIND = "TRANSPORT_SEND"
#: 체결 관측이 늦은 attempt 한 건당 한 줄
#: (``tos/runtime/src/tos_runtime/posttrade/fill_observer.py`` ``_check_overdue``).
FILL_OBSERVER_OVERDUE_KIND = "FILL_OBSERVER_OVERDUE"
ACK_UNTRACKABLE_KIND = "FILL_OBSERVER_ACK_UNTRACKABLE"
ENGINE_RESERVATION_ABSENT_KIND = "FILL_OBSERVER_ENGINE_RESERVATION_ABSENT"
CANCEL_UNSUPPORTED_KIND = "FILL_OBSERVER_CANCEL_UNSUPPORTED"
EGRESS_RESULT_CONSUMED_KIND = "EGRESS_RESULT_CONSUMED"
VENUE_POLICY_BOUND_KIND = "VENUE_POLICY_BOUND"
UNCERTAIN_SEND_RECONCILED_KIND = "UNCERTAIN_SEND_RECONCILED"
RESERVATION_DISCARDED_UNSENT_KIND = "RESERVATION_DISCARDED_UNSENT"
UNCERTAIN_SEND_LATE_CANDIDATE_KIND = "UNCERTAIN_SEND_LATE_CANDIDATE"
RESULT_UNMATCHED_KIND = "RESULT_UNMATCHED"
#: 잔고 평탄 해제를 **시도한** 한 건당 한 줄
#: (``tos/runtime/src/tos_runtime/posttrade/broker_flat_release.py`` ``_release``).
#:
#: 커널은 ``RELEASED`` 로 가는 전이를 ``FINAL_QUANTITY_PROOF`` 하나로만 받으므로
#: 원장 행만 읽으면 이 해제가 주문별 체결 증명으로 읽힌다. 그것이 아니라 «인식된
#: 비거래 변화» 라는 사실은 이 행에만 있다(결정 기록 DR-0006 —
#: ``docs/plans/2026-12-04-tos-reservation-release-amendment.md`` §4-2).
#:
#: **시도이지 결과가 아니다.** ``_release`` 는 이 행을 **원장 전이 앞에** 적는다.
#: 전이가 거부되면 예약은 ``POSITION_CONSUMED`` 로 남고 런타임이
#: :data:`BROKER_FLAT_RELEASE_HELD_KIND` 에 ``RCL_REFUSED`` 를 적는다. 그래서 이
#: 행만 세면 풀리지 않은 예약이 해제로, 거부 뒤 재시도가 해제 두 건으로 읽힌다 —
#: :func:`_flat_release_outcomes` 가 두 종류를 ``(거래일, command_id)`` 로 짝지어 가른다.
BROKER_FLAT_RELEASE_KIND = "BROKER_FLAT_RELEASE"

#: 해제가 **일어나지 않은** 평가의 판정 한 줄. 두 부류가 섞여 있다.
#:
#: ``RCL_REFUSED`` 는 ``_release`` 의 실패 분기가 적는다 — 해제 행은 이미 적혔고
#: 원장이 받지 않았다는 뜻이며, ``reservation_id`` · ``command_id`` · ``detail`` 을
#: 담는다. ``__call__`` 이 이 판정을 ``_note`` 로 보내지 **않으므로** 거부마다 한
#: 줄씩 난다(프로세스당 한 번이 아니다 — 그 중복 제거는 다른 판정에만 걸린다).
#: 이 행에도 ``trading_date`` 는 없다 — 날은 같은 명령의 바로 앞 해제 행이 말한다.
#:
#: 나머지 판정(``NOT_ELIGIBLE`` · ``NOT_FLAT`` · ``SETTLING`` …)은 **풀 예약이
#: 없었거나 아직 조건이 아니었던** 평가이고 ``trading_date`` 칸이 없다. 그래서
#: 날짜 행에 세울 근거가 없고, 지배적인 판정이 「풀 예약이 없다」 라서 일지에 실으면
#: 거의 모든 날에 아무 뜻 없는 줄이 난다. 이 모듈은 ``RCL_REFUSED`` 만 쓴다.
BROKER_FLAT_RELEASE_HELD_KIND = "BROKER_FLAT_RELEASE_HELD"

#: 원장이 그 해제를 받지 않았다는 판정 값
#: (``broker_flat_release.py`` ``BrokerFlatVerdict.RCL_REFUSED``).
RCL_REFUSED_VERDICT = "RCL_REFUSED"

#: 런타임 식별자 안의 계좌 번호가 있던 자리. 문서를 걷는 redactor 와 같은 표식을
#: 쓴다 — 화면이 두 가지 «가려진 계좌» 를 보이지 않게(``redact.ACCOUNT_PLACEHOLDER``).
ACCOUNT_IN_ID_PLACEHOLDER = redact.ACCOUNT_PLACEHOLDER

RECONCILED_BOUND = "bound"
RECONCILED_NEVER_ACCEPTED = "never_accepted"

#: 이미 적용한 결과의 재전달로 처분된 ``RESULT_UNMATCHED`` — attempt 를 다시 열지 않는다.
DUPLICATE_DISPOSITION = "DUPLICATE"

#: 「주문을 가리키지 못한 응답」 — 런타임의 재조회 판정이 판단 근거로 삼은 그 결과들.
#: 뒤에 이것이 아닌 결과가 오면 그 판정은 더 이상 지금의 사실이 아니다.
UNCERTAIN_RESULT_KINDS = frozenset({"TIMEOUT", "UNKNOWN"})

FULL_FILL = "FULL_FILL"
PARTIAL_FILL = "PARTIAL_FILL"
FILL_RESULT_KINDS = frozenset({FULL_FILL, PARTIAL_FILL})
NON_FILL_TERMINAL_KINDS = frozenset({"CANCEL_ACK", "EXPIRED", "REJECT"})

BUY, SELL = "BUY", "SELL"

#: 모든 CP-3 tenant 트리 — 주식 셋과 선물 둘. 주식만 훑으면 선물 두 트리의 잎이
#: 보고서에 아예 없고, «체결이 없다» 와 «읽지도 않았다» 가 구분되지 않는다
#: (계획 2026-11-29-tos-full-loop-trial-plan.md §4 A3). 체결이 없는 잎은
#: :data:`SIGNALS_ONLY_NOTE` 로 표시하고 손익을 지어내지 않는다.
TENANT_TREE_GLOB = "cp3-setup-d-*"
ARCHIVE_DIRNAME = "archive"
UNKNOWN_SYMBOL = "종목 모름"

#: 읽었지만 체결이 한 건도 없는 잎. 선물 두 트리가 늘 이 줄이고(진입이 독립 승인
#: 단계에서 멈춘다 — 운영자 결정 2026-11-05), 규칙을 바꿔 새로 연 주식 잎도 체결 전까지
#: 이 줄이다. 손익은 적지 않는다.
SIGNALS_ONLY_NOTE = "신호만(체결 없음)"

PRICE_BASIS = "EXECUTION_PRICE_WITH_SEALED_FALLBACK"

BASIS_EXECUTION = "EXECUTION"
BASIS_ORDER_PRICE = "ORDER_PRICE"
BASIS_MIXED = "MIXED"

FALLBACK_MARK = "*"

PRICE_BASIS_NOTE_LINES: tuple[str, ...] = (
    "체결가는 FILL_OBSERVED 의 avg_execution_price — 브로커의 평균 체결가다",
    "  (tos/runtime/src/tos_runtime/posttrade/fill_observer.py::_emit).",
    "그 값은 브로커가 찍은 원 단위 정수다 — price_scale 로 나누지 않는다.",
    "그 키가 없는 체결은 SEND_SEALED 의 send_seal.outbound_price —",
    "  보낸 주문의 지정가(ORD_UNPR × price_scale) — 로 떨어진다.",
    f"손익에 «{FALLBACK_MARK}» 가 붙은 줄은 그 지정가가 섞여 있다는 뜻이다.",
)

PRICE_BASIS_NOTE = " ".join(line.strip() for line in PRICE_BASIS_NOTE_LINES)

AGGREGATION_NOTE_LINES: tuple[str, ...] = (
    "손익은 수수료·세금·슬리피지 전이다 — 증거에 그 값이 없다.",
    "왕복·승은 FIFO 로 닫힌 lot 조각마다 센다 — 매수 둘을 한 번에 턴 매도는 왕복 2 다.",
)

AGGREGATION_NOTE = " ".join(line.strip() for line in AGGREGATION_NOTE_LINES)

STATUS_FILLED = "FILLED"
STATUS_NO_FILL = "NO_FILL"
STATUS_UNRESOLVED = "UNRESOLVED"


@dataclass(frozen=True)
class _Order:
    """한 ``SEND_SEALED`` — 보낸 주문의 방향·수량·지정가."""

    seq: int
    attempt_id: str
    side: str | None
    quantity: Decimal | None
    order_price: Decimal | None
    instrument: str | None
    account: str | None


@dataclass(frozen=True)
class Fill:
    """관측된 전량 체결 하나. 브로커의 체결가가 있으면 그것, 없으면 주문의 지정가."""

    leaf_order: int
    seq: int
    attempt_id: str
    broker_execution_id: str | None
    trading_date: str
    side: str
    quantity: Decimal
    order_price: Decimal | None
    execution_price: Decimal | None = None
    #: 이 체결을 낳은 ``SEND_SEALED`` 의 evidence seq, 또는 그 행이 없으면 ``None``.
    #: 증거에는 브로커 체결 **시각**이 없으므로(``FILL_OBSERVED`` 는 ``trading_date``
    #: 만 적는다), 주문을 낸 결정 봉을 찾으려면 체결의 seq 가 아니라 **주문의** seq 가
    #: 필요하다 — 체결은 몇 봉 뒤에 관측될 수 있다. ``export_symbols`` 가 이 값으로
    #: 그 봉의 시각을 적는다. 집계에는 쓰이지 않고 ``--json`` 출력에도 나가지 않는다.
    order_seq: int | None = None

    @property
    def price(self) -> Decimal | None:
        """손익에 쓰이는 가격 — 체결가가 있으면 체결가, 없으면 지정가."""
        return (
            self.order_price if self.execution_price is None else self.execution_price
        )

    @property
    def basis(self) -> str:
        """:attr:`price` 가 어디서 왔는지."""
        return BASIS_ORDER_PRICE if self.execution_price is None else BASIS_EXECUTION


@dataclass
class LeafReport:
    """한 잎을 한 번 읽은 결과. 거부는 문자열로 남긴다 — 보고서는 죽지 않는다."""

    path: Path
    symbol: str | None = None
    account: str | None = None
    price_scale: int | None = None
    fills: list[Fill] = field(default_factory=list)
    attempts: list[dict[str, Any]] = field(default_factory=list)
    unattributed_fills: list[dict[str, Any]] = field(default_factory=list)
    #: 잔고 평탄으로 **풀린** 예약, 거래일·예약 하나당 한 줄
    #: (:func:`_flat_release_outcomes`). attempt 가 아니라 예약의 사실이므로 집계에도
    #: ``--json`` 출력에도 들어가지 않는다 — 일지(``day_report``)가 날짜 행에 싣는다.
    broker_flat_releases: list[dict[str, Any]] = field(default_factory=list)
    #: 그 거래일의 마지막 시도가 **원장의 거부로 끝난** 예약. 해제가 아니므로 따로
    #: 센다. 그 뒤 예약이 어떻게 됐는지는 이 모듈이 말하지 않는다 — 원장을 읽지 않는다.
    broker_flat_release_refusals: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


@dataclass
class _DayRow:
    buy_fills: int = 0
    sell_fills: int = 0
    qty_bought: Decimal = Decimal(0)
    qty_sold: Decimal = Decimal(0)
    closed_round_trips: int = 0
    wins: int = 0
    pnl: Decimal = Decimal(0)
    open_quantity_end: Decimal = Decimal(0)
    pnl_known: bool = True
    bases: set[str] = field(default_factory=set)

    @property
    def pnl_basis(self) -> str | None:
        if not self.pnl_known or not self.bases:
            return None
        return BASIS_MIXED if len(self.bases) > 1 else next(iter(self.bases))


@dataclass
class SymbolReport:
    """한 종목(= 한 tenant)의 날짜별 집계와, 집계에 넣지 못한 것들."""

    symbol: str
    days: dict[str, _DayRow] = field(default_factory=dict)
    open_lots: list[dict[str, Any]] = field(default_factory=list)
    unmatched_sell_fills: list[dict[str, Any]] = field(default_factory=list)
    unresolved_attempts: list[dict[str, Any]] = field(default_factory=list)
    unattributed_fills: list[dict[str, Any]] = field(default_factory=list)


def _num(value: Decimal) -> str:
    """지수 표기 없이 — JSON 과 표에 같은 문자열이 가도록."""
    return format(value.normalize(), "f")


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _whole(value: Any) -> int | None:
    """런타임이 정수로 적는 밀리초 — 정수가 아닌 것은 지어내지 않고 ``None``."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _finite(value: Decimal | None) -> Decimal | None:
    """``NaN`` · ``sNaN`` · ``Infinity`` 는 금액이 아니다 — ``_num`` 에 닿기 전에 떨군다."""
    return value if value is not None and value.is_finite() else None


def _positive(value: Decimal | None) -> Decimal | None:
    """0 이나 음수인 «가격» 은 가격이 아니다 — 브로커가 아직 못 찍은 것으로 본다."""
    return value if value is not None and value.is_finite() and value > 0 else None


def _dig(record: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(record, dict):
            return None
        record = record.get(key)
    return record


def discover_leaves(
    *, state_dir: Path, config_dir: Path, tree_glob: str = TENANT_TREE_GLOB
) -> list[Path]:
    """tenant 트리마다 **살아 있는** 잎 하나씩. 보관된 잎은 ``--leaf`` 로만 읽는다."""
    leaves: list[Path] = []
    for tree in sorted(config_dir.glob(tree_glob)):
        if not tree.is_dir():
            continue
        parent = state_dir / f"{tree.name}{TENANT_DATA_PARENT_SUFFIX}"
        if not parent.is_dir():
            continue
        for child in sorted(parent.iterdir()):
            if child.name == ARCHIVE_DIRNAME or not child.is_dir():
                continue
            if (child / si.EVIDENCE_FILE_NAME).is_file():
                leaves.append(child)
    return leaves


def _price_scale_at(scales: list[tuple[int, int]], seq: int) -> int | None:
    """``seq`` 직전에 마지막으로 바인딩된 ``price_scale``."""
    current: int | None = None
    for bound_seq, scale in scales:
        if bound_seq > seq:
            break
        current = scale
    return current


def _rows(conn: Any, kinds: tuple[str, ...]) -> list[tuple[int, str, dict[str, Any]]]:
    marks = ",".join("?" * len(kinds))
    return [
        (
            int(seq),
            str(kind),
            si._evidence_record(payload, seq=int(seq), kind=str(kind)),
        )
        for seq, kind, payload in conn.execute(
            f"SELECT seq, kind, payload_json FROM entries WHERE kind IN ({marks})"
            " ORDER BY seq",
            kinds,
        )
    ]


def read_leaf(path: Path, *, leaf_order: int = 0) -> LeafReport:
    """한 잎의 체결·주문·미해결 attempt. 읽기만 한다."""
    report = LeafReport(path=path)
    try:
        conn = si._connect_ro(
            path / si.EVIDENCE_FILE_NAME,
            label="evidence",
            pinned_version=si.PINNED_EVIDENCE_SCHEMA_VERSION,
        )
    except (si.SessionInputsError, OSError) as exc:
        report.error = f"{type(exc).__name__}: {exc}"
        return report
    try:
        rows = _rows(
            conn,
            (
                SEND_SEALED_KIND,
                FILL_OBSERVED_KIND,
                TRANSPORT_SEND_KIND,
                FILL_OBSERVER_OVERDUE_KIND,
                ACK_UNTRACKABLE_KIND,
                ENGINE_RESERVATION_ABSENT_KIND,
                CANCEL_UNSUPPORTED_KIND,
                EGRESS_RESULT_CONSUMED_KIND,
                VENUE_POLICY_BOUND_KIND,
                UNCERTAIN_SEND_RECONCILED_KIND,
                RESERVATION_DISCARDED_UNSENT_KIND,
                UNCERTAIN_SEND_LATE_CANDIDATE_KIND,
                RESULT_UNMATCHED_KIND,
                BROKER_FLAT_RELEASE_KIND,
                BROKER_FLAT_RELEASE_HELD_KIND,
            ),
        )
    except Exception as exc:  # noqa: BLE001 — sqlite3.Error 등. 사유를 보여 준다
        report.error = f"{type(exc).__name__}: {exc}"
        return report
    finally:
        conn.close()
    _fold_leaf(report, rows, leaf_order=leaf_order)
    return report


def _fold_leaf(
    report: LeafReport,
    rows: list[tuple[int, str, dict[str, Any]]],
    *,
    leaf_order: int,
) -> None:
    """읽은 행을 잎 보고서로 접는다(순수 함수 — 테스트가 행만 주고 부를 수 있다)."""
    scales: list[tuple[int, int]] = [
        (seq, int(record["price_scale"]))
        for seq, kind, record in rows
        if kind == VENUE_POLICY_BOUND_KIND
        and isinstance(record.get("price_scale"), int)
        and not isinstance(record.get("price_scale"), bool)
    ]
    report.price_scale = scales[-1][1] if scales else None

    orders: dict[str, _Order] = {}
    last_result_kind: dict[str, str] = {}
    untrackable: dict[str, str] = {}
    fills: dict[str, Fill] = {}
    partial: dict[str, Decimal] = {}
    partial_rows: dict[str, list[dict[str, str | None]]] = {}
    send_stamp: dict[str, tuple[str | None, int | None]] = {}
    overdue_waited: dict[str, int] = {}
    absent: dict[str, dict[str, Any]] = {}
    cancel_held: dict[str, str] = {}
    broker_id: dict[str, str] = {}
    acked_date: dict[str, str] = {}
    reconciled: dict[str, str] = {}
    discarded_unsent: dict[str, str] = {}
    reopened: set[str] = set()
    consumed_seq: dict[str, int] = {}
    consumed_filled: dict[str, Decimal | None] = {}
    applied: dict[str, set[tuple[Any, ...]]] = {}
    unmatched_rows: list[tuple[int, dict[str, Any]]] = []
    flat_rows: list[tuple[str, dict[str, Any]]] = []

    for seq, kind, record in rows:
        if kind == SEND_SEALED_KIND:
            seal = record.get("send_seal")
            if not isinstance(seal, dict):
                continue
            attempt = seal.get("attempt_id")
            if not isinstance(attempt, str):
                continue
            raw_price = _decimal(seal.get("outbound_price"))
            scale = _price_scale_at(scales, seq)
            orders[attempt] = _Order(
                seq=seq,
                attempt_id=attempt,
                side=seal.get("outbound_side"),
                quantity=_decimal(seal.get("outbound_quantity")),
                order_price=(
                    None
                    if raw_price is None or not scale
                    else raw_price / Decimal(scale)
                ),
                instrument=_dig(seal, "instrument_key", "instrument"),
                account=_dig(seal, "instrument_key", "account"),
            )
        elif kind == TRANSPORT_SEND_KIND:
            attempt = record.get("attempt_id")
            if isinstance(attempt, str):
                send_stamp[attempt] = _send_stamp(record)
        elif kind == FILL_OBSERVER_OVERDUE_KIND:
            attempt = record.get("attempt_id")
            waited = _whole(record.get("waited_ms"))
            if isinstance(attempt, str) and waited is not None:
                previous = overdue_waited.get(attempt)
                overdue_waited[attempt] = (
                    waited if previous is None else max(previous, waited)
                )
        elif kind == EGRESS_RESULT_CONSUMED_KIND:
            attempt = record.get("attempt_id")
            result_kind = record.get("egress_result_kind")
            if isinstance(attempt, str) and isinstance(result_kind, str):
                last_result_kind[attempt] = result_kind
            if isinstance(attempt, str):
                consumed_seq[attempt] = seq
                consumed_filled[attempt] = _decimal(record.get("filled_quantity"))
                signature = _applied_signature(record)
                if signature is not None:
                    applied.setdefault(attempt, set()).add(signature)
            _remember(broker_id, record, "broker_execution_id")
            _remember(acked_date, record, "trading_date")
        elif kind == RESULT_UNMATCHED_KIND:
            unmatched_rows.append((seq, record))
        elif kind in (BROKER_FLAT_RELEASE_KIND, BROKER_FLAT_RELEASE_HELD_KIND):
            # SAFETY: 해제 행은 원장 전이 앞에 적히므로 거부·재시도 행과 함께 봐야 한다 — 이 행만 세면 풀리지 않은 예약을 해제로, 재시도를 해제 두 건으로 센다
            flat_rows.append((kind, record))
        elif kind == UNCERTAIN_SEND_LATE_CANDIDATE_KIND:
            attempt = record.get("attempt_id")
            if isinstance(attempt, str):
                reopened.add(attempt)
        elif kind == ACK_UNTRACKABLE_KIND:
            attempt = record.get("attempt_id")
            if isinstance(attempt, str):
                untrackable[attempt] = str(record.get("reason"))
            _remember(broker_id, record, "broker_execution_id")
        elif kind == ENGINE_RESERVATION_ABSENT_KIND:
            attempt = record.get("attempt_id")
            if isinstance(attempt, str):
                absent[attempt] = {
                    "kind": record.get("kind"),
                    "filled_quantity": record.get("filled_quantity"),
                    "reason": record.get("reason"),
                }
            _remember(broker_id, record, "broker_execution_id")
            _remember(acked_date, record, "trading_date")
        elif kind == UNCERTAIN_SEND_RECONCILED_KIND:
            attempt = record.get("attempt_id")
            outcome = record.get("outcome")
            if isinstance(attempt, str) and isinstance(outcome, str):
                reconciled[attempt] = outcome
            _remember(broker_id, record, "broker_execution_id")
            _remember(acked_date, record, "trading_date")
        elif kind == RESERVATION_DISCARDED_UNSENT_KIND:
            attempt = record.get("attempt_id")
            reason = record.get("reason")
            if isinstance(attempt, str) and isinstance(reason, str):
                discarded_unsent[attempt] = reason
        elif kind == CANCEL_UNSUPPORTED_KIND:
            attempt = record.get("attempt_id")
            if isinstance(attempt, str):
                cancel_held[attempt] = str(record.get("reason"))
            _remember(broker_id, record, "broker_execution_id")
            _remember(acked_date, record, "trading_date")
        elif kind == FILL_OBSERVED_KIND:
            if record.get("kind") == PARTIAL_FILL:
                attempt = record.get("attempt_id")
                quantity = _decimal(record.get("filled_quantity"))
                if isinstance(attempt, str) and quantity is not None and quantity > 0:
                    partial[attempt] = quantity
                    partial_rows.setdefault(attempt, []).append(
                        _partial_fill_document(quantity, record)
                    )
                continue
            if record.get("kind") != FULL_FILL:
                continue
            attempt = record.get("attempt_id")
            quantity = _decimal(record.get("filled_quantity"))
            date = record.get("trading_date")
            if not isinstance(attempt, str) or quantity is None or quantity <= 0:
                continue
            order = orders.get(attempt)
            side = order.side if order is not None else None
            if side not in (BUY, SELL) or not isinstance(date, str) or not date:
                report.unattributed_fills.append(
                    {
                        "attempt_id": attempt,
                        "broker_execution_id": record.get("broker_execution_id"),
                        "trading_date": date if isinstance(date, str) else None,
                        "quantity": _num(quantity),
                        "side": side,
                        "reason": (
                            "주문 방향 모름(SEND_SEALED 없음)"
                            if side not in (BUY, SELL)
                            else "거래일 없음"
                        ),
                    }
                )
                continue
            fills[attempt] = Fill(
                leaf_order=leaf_order,
                seq=seq,
                attempt_id=attempt,
                broker_execution_id=record.get("broker_execution_id"),
                trading_date=date,
                side=str(side),
                quantity=quantity,
                order_price=order.order_price if order is not None else None,
                execution_price=_positive(_decimal(record.get("avg_execution_price"))),
                order_seq=order.seq if order is not None else None,
            )

    report.fills = sorted(fills.values(), key=lambda f: f.seq)
    report.broker_flat_releases, report.broker_flat_release_refusals = (
        _flat_release_outcomes(flat_rows)
    )
    report.symbol = _sole(order.instrument for order in orders.values())
    report.account = _sole(order.account for order in orders.values())
    reopened |= _reopened_by_unmatched(
        unmatched_rows,
        consumed_seq=consumed_seq,
        filled=consumed_filled,
        applied=applied,
    )
    for attempt, order in sorted(orders.items(), key=lambda kv: kv[1].seq):
        never_sent = _resolved_as_never_sent(
            reconciled.get(attempt), discarded_unsent.get(attempt)
        )
        status = STATUS_FILLED
        if attempt not in fills:
            terminal = last_result_kind.get(attempt)
            status = (
                STATUS_NO_FILL
                if never_sent or terminal in NON_FILL_TERMINAL_KINDS
                else STATUS_UNRESOLVED
            )
        partial_quantity = partial.get(attempt)
        started_time, latency_ms = send_stamp.get(attempt, (None, None))
        report.attempts.append(
            {
                "attempt_id": attempt,
                "status": status,
                "side": order.side,
                "quantity": None if order.quantity is None else _num(order.quantity),
                "order_price_krw": (
                    None if order.order_price is None else _num(order.order_price)
                ),
                "broker_execution_id": (
                    fills[attempt].broker_execution_id
                    if attempt in fills
                    else broker_id.get(attempt)
                ),
                "trading_date": (
                    fills[attempt].trading_date
                    if attempt in fills
                    else acked_date.get(attempt)
                ),
                "last_egress_result_kind": last_result_kind.get(attempt),
                "ack_untrackable_reason": untrackable.get(attempt),
                "partial_filled_quantity": (
                    None if partial_quantity is None else _num(partial_quantity)
                ),
                "engine_reservation_absent": absent.get(attempt),
                "cancel_unsupported_reason": cancel_held.get(attempt),
                "uncertain_send_outcome": reconciled.get(attempt),
                "discarded_unsent_reason": discarded_unsent.get(attempt),
                "reopened": attempt in reopened,
                "leaf": str(report.path),
                "send_started_time": started_time,
                "send_latency_ms": latency_ms,
                "partial_fills": partial_rows.get(attempt, []),
                # SAFETY: 프로세스-로컬 시계로 센 하한이다 — 재시작하면 0 에서 다시 세므로, 실제 미해결 시간으로 읽으면 더 오래 열려 있던 주문을 짧게 본다
                "unresolved_waited_ms": overdue_waited.get(attempt),
            }
        )


def _send_stamp(record: dict[str, Any]) -> tuple[str | None, int | None]:
    """한 ``TRANSPORT_SEND`` 행의 (전송 시각, 지연).

    두 값은 **같은 행에서 한 쌍으로** 나온다 — 한 attempt 에 행이 둘 이상이면 시각을
    앞 행에서, 지연을 뒤 행에서 가져오는 섞인 쌍이 생긴다.
    """
    # SAFETY: 페이서가 거절한 행(sent=False)은 아무것도 보내지 않았는데 latency_ms 가 0 에 가깝다 — 실으면 나가지 않은 전송이 «0ms 에 끝난 전송» 으로 읽힌다
    if record.get("sent") is False:
        return None, None
    started = record.get("send_started_time")
    return (
        started if isinstance(started, str) and started else None,
        _whole(record.get("latency_ms")),
    )


def _partial_fill_document(
    quantity: Decimal, record: dict[str, Any]
) -> dict[str, str | None]:
    """관측된 부분 체결 한 행 — 수량만 남기지 않고 가격·금액까지.

    가격은 :data:`FILL_OBSERVED_KIND` 의 ``avg_execution_price``(브로커 평균
    체결가, 원 단위 정수 — ``price_scale`` 로 나누지 않는다), 금액은
    ``executed_amount``(``tot_ccld_amt``)다.
    """
    # SAFETY: 세 값은 그 행까지의 브로커 누계(tot_ccld_qty · avg_prvs · tot_ccld_amt)다 — 줄끼리 더하면 같은 체결을 두 번 센다
    price = _positive(_decimal(record.get("avg_execution_price")))
    amount = _finite(_decimal(record.get("executed_amount")))
    return {
        "quantity": _num(quantity),
        "avg_price": None if price is None else _num(price),
        "amount": None if amount is None else _num(amount),
    }


#: 거부 줄 없이 끝났지만 다른 날의 뒤 시도가 «풀리지 않았다» 를 말해 주는 시도의 사유.
FLAT_RELEASE_SUPERSEDED_DETAIL = (
    "거부 줄 없이 끝난 시도 — 같은 명령의 뒤 시도가 있어 이 날에는 풀리지 않았다"
)


def _flat_release_outcomes(
    rows: list[tuple[str, dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """해제 **시도** 행들을 결과로 가른다 — 풀린 예약과 거부로 남은 예약.

    ``_release`` 가 증거 행을 원장 전이 **앞에** 적으므로 해제 행 하나는 시도일
    뿐이다. 그 뒤에 같은 ``command_id`` 의 ``RCL_REFUSED`` 가 오면 그 시도는
    풀지 못했고, 예약은 ``POSITION_CONSUMED`` 로 남아 다음 폴이 다시 적는다.

    가르는 단위는 ``(거래일, command_id)`` 다. 거부 행에는 ``trading_date`` 칸이
    없고 ``_release`` 가 자기 해제 행 **바로 뒤에** 적으므로, 거부의 날은 같은 명령의
    마지막 해제 행이 적은 거래일이다. 한 날 안에서는 기록된 순서대로 그 날의
    **마지막 시도**만 본다: 거부 줄이 붙지 않은 시도면 풀린 예약, 붙었으면 그 날을
    거부로 끝낸 예약이다. 어느 쪽이든 거래일·예약 하나는 항목 하나다.

    짝지을 해제 행이 없는 거부는 버린다 — 거래일은 해제 행에만 있어 날짜 행에
    세울 근거가 없고, 런타임이 해제 행을 먼저 적으므로 읽은 범위 밖이라는 뜻이다.

    거부 줄이 없어도 **다른 날의 뒤 시도**가 있으면 앞 시도는 풀지 못한 것이다 —
    런타임은 ``POSITION_CONSUMED`` 로 남은 예약만 다시 시도한다. 그 앞 시도는
    :data:`FLAT_RELEASE_SUPERSEDED_DETAIL` 을 사유로 풀리지 않은 쪽에 선다.

    남는 불확실: 두 쓰기 사이에서 프로세스가 멈추고 **뒤 시도도 없으면** 해제 행만
    남는다. 증거만으로는 그것과 성공을 가를 수 없다 — 이 도구는 ``rcl.sqlite3`` 를
    열지 않는다(``session_inputs`` 는 marketfeed · evidence · inbox 셋만 읽는다).
    """
    attempt: dict[tuple[str | None, str], dict[str, Any]] = {}
    refusal: dict[tuple[str | None, str], str | None] = {}
    last: dict[str, tuple[str | None, str]] = {}
    order: list[tuple[str | None, str]] = []
    for kind, record in rows:
        command = _text(record.get("command_id"))
        if command is None:
            continue
        if kind == BROKER_FLAT_RELEASE_KIND:
            item = _broker_flat_release(record)
            # SAFETY: 날을 키에 넣지 않으면 D 에 거부되고 D+1 에 풀린 예약이 D+1 의 해제 한 건으로만 남아, 거부로 끝난 D 가 아무 일 없던 깨끗한 날로 읽힌다
            key = (item["trading_date"], command)
            earlier = last.get(command)
            # SAFETY: 런타임은 아직 풀리지 않은 예약만 다시 시도한다 — 다른 날의 뒤 시도가 있는데 앞 시도를 해제로 두면 두 쓰기 사이에서 멈춘 날이 일어나지 않은 해제 한 건으로 깨끗하게 읽힌다
            if earlier is not None and earlier != key:
                refusal.setdefault(earlier, FLAT_RELEASE_SUPERSEDED_DETAIL)
            if key not in attempt:
                order.append(key)
            attempt[key] = item
            refusal.pop(key, None)
            last[command] = key
        elif record.get("verdict") == RCL_REFUSED_VERDICT and command in last:
            # SAFETY: 원장의 거부 사유는 예약 식별자를 그대로 인용한다(``rcl/gates.py`` 의 «reservation 'resv-{계좌}-…' is actually held at …») — 식별자만 가리면 계좌가 사유 문장으로 문서에 실린다
            refusal[last[command]] = _without_account(
                record.get("detail"), _text(record.get("account"))
            )
    releases: list[dict[str, Any]] = []
    refusals: list[dict[str, Any]] = []
    for key in order:
        item = attempt[key]
        if key not in refusal:
            releases.append(item)
            continue
        refusals.append(
            {
                "reservation_id": item["reservation_id"],
                "command_id": item["command_id"],
                "trading_date": item["trading_date"],
                "detail": refusal[key],
            }
        )
    return releases, refusals


def _broker_flat_release(record: dict[str, Any]) -> dict[str, Any]:
    """해제 시도 하나 — 그 행에 **있는** 것만.

    행에는 수량도, 관측된 브로커 수량도 **없다**. 시각도 없다: 두 잔고 읽기의
    ``*_balance_read_started_ms`` 는 프로세스-로컬 단조 시계의 값이라 시각이 아니고,
    뺀 **간격**만 뜻을 갖는다(그 해제를 낸 폴의 잔고 두 읽기 사이).
    ``instrument`` 는 그 tenant 의 종목이라 문서가 이미 머리에 적는다.

    계좌 번호는 ``account`` 칸에만 있는 것이 아니라 두 식별자 **안에** 들어 있다
    (``resv-{계좌}-{종목}-{permit}`` — 런타임의 ``permit_reservation_id``). 그 칸은
    싣지 않고, 식별자에서는 그 행이 적은 계좌 값을 그대로 지운다.
    """
    first = _whole(record.get("first_balance_read_started_ms"))
    confirmation = _whole(record.get("confirmation_balance_read_started_ms"))
    account = _text(record.get("account"))
    return {
        "reservation_id": _without_account(record.get("reservation_id"), account),
        # DR-0006 §4-2 가 이름을 지정한 자리. 계좌를 가린 뒤라 원장 행과 글자
        # 그대로 같지는 않다 — permit 과 종목이 어느 예약인지를 말한다.
        "command_id": _without_account(record.get("command_id"), account),
        "trading_date": _text(record.get("trading_date")),
        "rcl_writer_epoch": _whole(record.get("rcl_writer_epoch")),
        "rcl_last_seq": _whole(record.get("rcl_last_seq")),
        # SAFETY: 읽기 하나가 없으면 간격은 0 이 아니라 모름이다 — 0 으로 적으면 두 번 읽지 않은 해제가 「두 읽기가 같은 순간」으로 읽힌다
        "balance_reads_gap_ms": (
            None if first is None or confirmation is None else confirmation - first
        ),
    }


def _without_account(value: Any, account: str | None) -> str | None:
    """런타임 식별자에서 계좌 번호를 뺀다 — 그 행이 적은 값 그대로.

    # SAFETY: 문서를 걷는 redactor 는 이름표 없는 8자리 계좌를 패턴으로 가리지 못하고 값 규칙은 그 과정의 ``*ACCOUNT*`` 환경변수에 기댄다 — 읽는 자리에서 빼지 않으면 공개 저장소·외부 접속 화면에 계좌 번호가 그대로 실린다
    """
    text = _text(value)
    if text is None or account is None:
        return text
    return text.replace(account, ACCOUNT_IN_ID_PLACEHOLDER)


def _text(value: Any) -> str | None:
    """런타임이 문자열로 적는 식별자 — 문자열이 아니거나 비면 지어내지 않고 ``None``."""
    return value if isinstance(value, str) and value else None


def _resolved_as_never_sent(outcome: str | None, discard_reason: str | None) -> bool:
    """런타임이 «브로커가 받지 않았다» 로 닫은 attempt — 미해결이 아니라 비체결 종료다."""
    # SAFETY: ambiguous·unprovable_time 을 여기 넣으면 브로커에 살아 있을 수 있는 주문이 집계 밖에서 조용히 사라진다
    return outcome == RECONCILED_NEVER_ACCEPTED or discard_reason is not None


def _never_sent(attempt: dict[str, Any]) -> bool:
    """:func:`_resolved_as_never_sent`, 접은 attempt 문서에서 다시 읽는 쪽."""
    return _resolved_as_never_sent(
        attempt["uncertain_send_outcome"], attempt["discarded_unsent_reason"]
    )


def _applied_signature(record: dict[str, Any]) -> tuple[Any, ...] | None:
    """적용된 결과 한 건의 네 칸 서명 — 되풀이된 거부 행을 알아보는 열쇠(런타임과 같은 규칙)."""
    kind = record.get("egress_result_kind")
    odno = record.get("broker_execution_id")
    if kind not in FILL_RESULT_KINDS:
        return (kind, None, None, odno)
    filled = _decimal(record.get("filled_quantity"))
    remaining = _decimal(record.get("remaining_quantity"))
    if filled is None or remaining is None:
        return None
    return (kind, filled, remaining, odno)


def _unmatched_signature(record: dict[str, Any]) -> tuple[Any, ...] | None:
    """거부된 결과 행의 같은 네 칸 — 네 칸이 성립하지 않으면 «같은 결과» 로 보지 않는다."""
    kind = record.get("egress_result_kind")
    filled = _decimal(record.get("filled_quantity"))
    remaining = _decimal(record.get("remaining_quantity"))
    if kind in FILL_RESULT_KINDS:
        if filled is None or remaining is None:
            return None
    elif filled is not None or remaining is not None:
        return None
    return (kind, filled, remaining, record.get("broker_execution_id"))


def _reopened_by_unmatched(
    rows: list[tuple[int, dict[str, Any]]],
    *,
    consumed_seq: dict[str, int],
    filled: dict[str, Decimal | None],
    applied: dict[str, set[tuple[Any, ...]]],
) -> set[str]:
    """``RESULT_UNMATCHED`` 가 **다시 연** attempt — 런타임 포지션 리더와 같은 규칙.

    DUPLICATE 로 처분된 행은 보지 않는다. 이미 적용된 결과를 되풀이한 행(체결 수량이
    덮이고, 적용된 결과보다 앞의 행이거나 같은 네 칸 서명)도 아니다. 그 밖의 행은
    그 attempt 를 다시 연다 — 적용된 결과가 아예 없는 attempt 의 행도 그렇다.
    """
    out: set[str] = set()
    for seq, record in rows:
        if record.get("result_disposition") == DUPLICATE_DISPOSITION:
            continue
        attempt = record.get("attempt_id")
        if not isinstance(attempt, str):
            continue
        if attempt not in consumed_seq:
            out.add(attempt)
            continue
        covered = (_decimal(record.get("filled_quantity")) or Decimal(0)) <= (
            filled.get(attempt) or Decimal(0)
        )
        signature = _unmatched_signature(record)
        replayed = signature is not None and signature in applied.get(attempt, set())
        if not (covered and (seq < consumed_seq[attempt] or replayed)):
            out.add(attempt)
    return out


def _remember(store: dict[str, str], record: dict[str, Any], field_name: str) -> None:
    """``record`` 의 ``field_name`` 이 문자열이면 그 attempt 의 마지막 값으로 기억한다."""
    attempt = record.get("attempt_id")
    value = record.get(field_name)
    if isinstance(attempt, str) and isinstance(value, str) and value:
        store[attempt] = value


def _sole(values: Any) -> str | None:
    """값이 하나로 모이면 그 값, 비었거나 갈리면 ``None`` — 추측하지 않는다."""
    distinct = {value for value in values if isinstance(value, str) and value}
    return distinct.pop() if len(distinct) == 1 else None


def build_report(leaves: list[LeafReport]) -> dict[str, Any]:
    """잎 보고서들을 종목별 집계로."""
    by_symbol: dict[str, SymbolReport] = {}
    fills_by_symbol: dict[str, list[Fill]] = {}
    for leaf in leaves:
        if not (leaf.fills or leaf.attempts or leaf.unattributed_fills):
            continue
        symbol = leaf.symbol or UNKNOWN_SYMBOL
        report = by_symbol.setdefault(symbol, SymbolReport(symbol=symbol))
        report.unresolved_attempts.extend(
            attempt for attempt in leaf.attempts if _needs_an_operators_eye(attempt)
        )
        report.unattributed_fills.extend(leaf.unattributed_fills)
        fills_by_symbol.setdefault(symbol, []).extend(leaf.fills)
    for symbol, fills in fills_by_symbol.items():
        _fifo(
            by_symbol[symbol],
            sorted(fills, key=lambda f: (f.trading_date, f.leaf_order, f.seq)),
        )
    return {
        "price_basis": {
            "basis": PRICE_BASIS,
            "execution_price_in_evidence": any(
                fill.execution_price is not None
                for leaf in leaves
                for fill in leaf.fills
            ),
            "note": PRICE_BASIS_NOTE,
        },
        "aggregation_note": AGGREGATION_NOTE,
        "leaves": [
            {
                "path": str(leaf.path),
                "symbol": leaf.symbol,
                "account": leaf.account,
                "price_scale": leaf.price_scale,
                "fills": len(leaf.fills),
                "signals_only": leaf.error is None and not leaf.fills,
                "error": leaf.error,
            }
            for leaf in leaves
        ],
        "symbols": [
            _symbol_document(by_symbol[symbol]) for symbol in sorted(by_symbol)
        ],
    }


def _needs_an_operators_eye(attempt: dict[str, Any]) -> bool:
    """집계에 들어가지 않았는데 브로커 쪽에 무언가 있었던 attempt."""
    if attempt["status"] == STATUS_FILLED:
        return False
    return (
        attempt["status"] == STATUS_UNRESOLVED
        or attempt["partial_filled_quantity"] is not None
        or _never_sent(attempt)
    )


def _fifo(report: SymbolReport, fills: list[Fill]) -> None:
    """FIFO 매칭. 가격을 모르는 체결은 손익에서 빼고 그 날을 «손익 모름» 으로 표시한다."""
    lots: deque[list[Any]] = deque()
    for fill in fills:
        row = report.days.setdefault(fill.trading_date, _DayRow())
        if fill.side == BUY:
            row.buy_fills += 1
            row.qty_bought += fill.quantity
            lots.append([fill.quantity, fill.price, fill])
            if fill.price is None:
                row.pnl_known = False
        else:
            row.sell_fills += 1
            row.qty_sold += fill.quantity
            remaining = fill.quantity
            while remaining > 0 and lots:
                lot = lots[0]
                take = min(remaining, lot[0])
                lot[0] -= take
                remaining -= take
                row.closed_round_trips += 1
                if fill.price is None or lot[1] is None:
                    row.pnl_known = False
                else:
                    pnl = (fill.price - lot[1]) * take
                    row.pnl += pnl
                    row.bases |= {fill.basis, lot[2].basis}
                    if pnl > 0:
                        row.wins += 1
                if lot[0] == 0:
                    lots.popleft()
            if remaining > 0:
                report.unmatched_sell_fills.append(_fill_document(fill, remaining))
        row.open_quantity_end = sum((lot[0] for lot in lots), Decimal(0))
    report.open_lots = [_fill_document(lot[2], lot[0]) for lot in lots if lot[0] > 0]


def _fill_document(fill: Fill, quantity: Decimal) -> dict[str, Any]:
    return {
        "trading_date": fill.trading_date,
        "side": fill.side,
        "quantity": _num(quantity),
        "order_price_krw": (
            None if fill.order_price is None else _num(fill.order_price)
        ),
        "execution_price_krw": (
            None if fill.execution_price is None else _num(fill.execution_price)
        ),
        "price_basis": fill.basis,
        "broker_execution_id": fill.broker_execution_id,
        "attempt_id": fill.attempt_id,
    }


def _symbol_document(report: SymbolReport) -> dict[str, Any]:
    days = [
        {
            "date": date,
            "buy_fills": row.buy_fills,
            "sell_fills": row.sell_fills,
            "quantity_bought": _num(row.qty_bought),
            "quantity_sold": _num(row.qty_sold),
            "closed_round_trips": row.closed_round_trips,
            "wins": row.wins,
            "pnl_krw": None if not row.pnl_known else _num(row.pnl),
            "pnl_basis": row.pnl_basis,
            "open_quantity_end": _num(row.open_quantity_end),
        }
        for date, row in sorted(report.days.items())
    ]
    rows = list(report.days.values())
    total_known = all(row.pnl_known for row in rows)
    total_bases = {basis for row in rows for basis in row.bases}
    return {
        "symbol": report.symbol,
        "days": days,
        "totals": {
            "buy_fills": sum(row.buy_fills for row in rows),
            "sell_fills": sum(row.sell_fills for row in rows),
            "quantity_bought": _num(sum((row.qty_bought for row in rows), Decimal(0))),
            "quantity_sold": _num(sum((row.qty_sold for row in rows), Decimal(0))),
            "closed_round_trips": sum(row.closed_round_trips for row in rows),
            "wins": sum(row.wins for row in rows),
            "pnl_krw": (
                _num(sum((row.pnl for row in rows), Decimal(0)))
                if total_known
                else None
            ),
            "pnl_basis": (
                None
                if not total_known or not total_bases
                else (BASIS_MIXED if len(total_bases) > 1 else next(iter(total_bases)))
            ),
            "open_quantity": _num(
                sum((Decimal(lot["quantity"]) for lot in report.open_lots), Decimal(0))
            ),
        },
        "open_lots": report.open_lots,
        "unmatched_sell_fills": report.unmatched_sell_fills,
        "unresolved_attempts": report.unresolved_attempts,
        "unattributed_fills": report.unattributed_fills,
    }


_HEADERS: tuple[tuple[str, int], ...] = (
    ("종목", 8),
    ("날짜", 10),
    ("매수", 5),
    ("매도", 5),
    ("매수량", 7),
    ("매도량", 7),
    ("보유", 5),
    ("왕복", 5),
    ("승", 4),
    ("손익", 14),
)


def _money(value: str | None) -> str:
    if value is None:
        return "모름"
    whole = Decimal(value)
    return f"{whole:,.0f}" if whole == whole.to_integral_value() else f"{whole:,}"


def _pnl_cell(value: str | None, basis: str | None) -> str:
    """지정가가 섞인 손익에는 표시를 붙인다 — 어느 기준인지 표에서 보이게."""
    mark = FALLBACK_MARK if basis in (BASIS_ORDER_PRICE, BASIS_MIXED) else ""
    return _money(value) + mark


def _width(text: str) -> int:
    """터미널에서 차지하는 칸 수 — 한글은 두 칸이다(표가 틀어지지 않게)."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _row(cells: list[str]) -> str:
    out = []
    for index, (cell, (_, width)) in enumerate(zip(cells, _HEADERS, strict=True)):
        pad = " " * max(0, width - _width(cell))
        out.append(cell + pad if index < 2 else pad + cell)
    return "  ".join(out)


def render_text(document: dict[str, Any]) -> str:
    lines = ["sts tos perf — 종목·날짜별 체결·손익 (읽기 전용)", ""]
    lines.append(f"가격 기준: {document['price_basis']['basis']}")
    lines.extend(f"  {line}" for line in PRICE_BASIS_NOTE_LINES)
    lines.append("")
    lines.append("집계 규칙:")
    lines.extend(f"  {line}" for line in AGGREGATION_NOTE_LINES)
    lines.append("")
    lines.append("읽은 잎:")
    for leaf in document["leaves"]:
        if leaf["error"]:
            lines.append(f"  ✗ {leaf['path']} — {leaf['error']}")
            continue
        note = f" — {SIGNALS_ONLY_NOTE}" if leaf["signals_only"] else ""
        lines.append(
            f"  {leaf['symbol'] or UNKNOWN_SYMBOL:<8} {leaf['path']}"
            f"  (price_scale={leaf['price_scale']}, 체결 {leaf['fills']}건){note}"
        )
    if not document["leaves"]:
        lines.append("  (없음)")
    lines.append("")
    lines.append(_row([name for name, _ in _HEADERS]))
    for symbol in document["symbols"]:
        for day in symbol["days"]:
            lines.append(
                _row(
                    [
                        symbol["symbol"],
                        day["date"],
                        str(day["buy_fills"]),
                        str(day["sell_fills"]),
                        day["quantity_bought"],
                        day["quantity_sold"],
                        day["open_quantity_end"],
                        str(day["closed_round_trips"]),
                        str(day["wins"]),
                        _pnl_cell(day["pnl_krw"], day["pnl_basis"]),
                    ]
                )
            )
        total = symbol["totals"]
        lines.append(
            _row(
                [
                    symbol["symbol"],
                    "합계",
                    str(total["buy_fills"]),
                    str(total["sell_fills"]),
                    total["quantity_bought"],
                    total["quantity_sold"],
                    total["open_quantity"],
                    str(total["closed_round_trips"]),
                    str(total["wins"]),
                    _pnl_cell(total["pnl_krw"], total["pnl_basis"]),
                ]
            )
        )
    if not any(symbol["days"] for symbol in document["symbols"]):
        lines.append("  (관측된 체결 없음)")
    lines.extend(_render_leftovers(document))
    return "\n".join(lines) + "\n"


def _price_label(fill_document: dict[str, Any]) -> str:
    """체결 한 건의 가격을 쓰인 기준과 함께 — «@체결가 193,300» / «@지정가 193,400»."""
    if fill_document.get("execution_price_krw") is not None:
        return f"@체결가 {_money(fill_document['execution_price_krw'])}"
    return f"@지정가 {_money(fill_document['order_price_krw'])}"


def _render_leftovers(document: dict[str, Any]) -> list[str]:
    """집계에 넣지 못한 것들 — 열린 수량 · 짝 없는 매도 · 미해결 attempt."""
    lines: list[str] = []
    for symbol in document["symbols"]:
        name = symbol["symbol"]
        for lot in symbol["open_lots"]:
            lines.append(
                f"  {name} 보유 {lot['quantity']}주 — {lot['trading_date']} 매수 "
                f"odno={lot['broker_execution_id']} {_price_label(lot)} "
                "(아직 TOS 가 닫지 않았다)"
            )
        for sell in symbol["unmatched_sell_fills"]:
            lines.append(
                f"  {name} 짝 없는 매도 {sell['quantity']}주 — "
                f"{sell['trading_date']} odno={sell['broker_execution_id']} "
                "(이 잎에 대응하는 매수 체결이 없다)"
            )
        for stray in symbol["unattributed_fills"]:
            lines.append(
                f"  {name} 집계 못 한 체결 {stray['quantity']}주 — "
                f"odno={stray['broker_execution_id']} · 사유 {stray['reason']}"
            )
        for attempt in symbol["unresolved_attempts"]:
            label = (
                "미해결" if attempt["status"] == STATUS_UNRESOLVED else "비체결 종료"
            )
            lines.append(
                f"  {name} {label} {attempt['side']} {attempt['quantity']}주 "
                f"@지정가 {_money(attempt['order_price_krw'])} — "
                f"odno={attempt['broker_execution_id']} · "
                f"사유 {_attempt_cause(attempt)} · {_attempt_observation(attempt)}"
            )
    return ["", "집계 밖:", *lines] if lines else []


def _attempt_cause(attempt: dict[str, Any]) -> str:
    """이 attempt 가 집계 밖에 있는 사유 — 런타임이 적은 것 중 가장 구체적인 것."""
    if attempt["uncertain_send_outcome"] == RECONCILED_NEVER_ACCEPTED:
        return (
            f"미접수(마지막 결과 {attempt['last_egress_result_kind']} → 재조회로 확인)"
        )
    if attempt["discarded_unsent_reason"] is not None:
        return f"미전송 종료({attempt['discarded_unsent_reason']})"
    if attempt["cancel_unsupported_reason"] is not None:
        return f"취소 보류({attempt['cancel_unsupported_reason']})"
    if attempt["ack_untrackable_reason"] is not None:
        return str(attempt["ack_untrackable_reason"])
    return f"마지막 결과 {attempt['last_egress_result_kind']}"


def _attempt_observation(attempt: dict[str, Any]) -> str:
    """브로커 쪽에서 **관측된** 것. «체결 관측 없음» 은 정말로 없을 때만 적는다(#1120)."""
    partial = attempt["partial_filled_quantity"]
    if partial is not None:
        return f"부분 체결 {partial}주 관측(전량 체결은 관측되지 않았다)"
    absent = attempt["engine_reservation_absent"]
    if absent is not None:
        quantity = absent.get("filled_quantity")
        observed = absent.get("kind") or "결과"
        tail = "" if quantity is None else f" {quantity}주"
        return f"브로커 체결 관측 · 엔진 미보유({observed}{tail})"
    if _never_sent(attempt):
        return "전송되지 않음(체결 없음)"
    return "체결 관측 없음(채워졌는지 모른다)"


def run(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    state_dir: str | None = None,
    leaf_paths: tuple[str, ...] = (),
    tree_glob: str = TENANT_TREE_GLOB,
    config_dir: Path | None = None,
    as_json: bool = False,
) -> tuple[str, int]:
    """(출력, 종료코드). 읽을 잎이 없거나 읽히지 않는 잎이 있으면 1."""
    if leaf_paths:
        paths = []
        for raw in leaf_paths:
            resolved = Path(raw).expanduser().resolve()
            if resolved not in paths:
                paths.append(resolved)
    else:
        root = (
            status_board.expand_path(state_dir)
            if state_dir is not None
            else status_board.load_config(config_path).state_dir
        )
        paths = discover_leaves(
            state_dir=root,
            config_dir=config_dir or (REPO_ROOT / "config" / "tos_runtime"),
            tree_glob=tree_glob,
        )
    leaves = [read_leaf(path, leaf_order=index) for index, path in enumerate(paths)]
    document = build_report(leaves)
    text = (
        json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        if as_json
        else render_text(document)
    )
    failed = not leaves or any(leaf.error for leaf in leaves)
    return text, (1 if failed else 0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--config", type=Path, default=status_board.DEFAULT_CONFIG_PATH)
    parser.add_argument("--state-dir", default=None)
    parser.add_argument(
        "--leaf",
        action="append",
        default=[],
        help="읽을 잎을 직접 지정(반복 가능) — 보관된 잎은 이 방법으로만 읽는다",
    )
    parser.add_argument("--tree-glob", default=TENANT_TREE_GLOB)
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    text, code = run(
        config_path=args.config,
        state_dir=args.state_dir,
        leaf_paths=tuple(args.leaf),
        tree_glob=args.tree_glob,
        as_json=args.json,
    )
    sys.stdout.write(text)
    return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
