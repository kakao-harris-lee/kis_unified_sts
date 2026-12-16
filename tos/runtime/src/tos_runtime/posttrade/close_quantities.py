"""What one attempt's own receipts prove about the final quantity of a close."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from tos.engine.vocabulary import EgressResultKind

from tos_runtime.posttrade.partial_fill import (
    ResultQuantity,
    cancelled_partial_quantity,
)

__all__ = [
    "ReceiptObservation",
    "final_cancelled_partial_quantity",
    "final_full_fill_quantity",
    "final_non_execution_zero",
    "proven_close_quantity",
]

# SAFETY: 체결 0 이 관측으로 증명된 종결만 담는다 — 거부(`REJECT`)처럼 아무도 모양을 재지 않은 종결을 여기 더하면 이력이 그 시도를 근거 없이 0 으로 읽는다 (DR-0007 E4 · 해소 설계 D1)
_ZERO_CLOSE_KINDS = frozenset(
    (EgressResultKind.EXPIRED.value, EgressResultKind.CANCEL_ACK.value)
)


@dataclass(frozen=True)
class ReceiptObservation:
    attempt_id: str | None
    account: str | None
    instrument: str | None
    egress_result_kind: str | None
    filled_quantity: Decimal | None
    remaining_quantity: Decimal | None
    finality_proof_recorded: bool
    partial_fill_proof_recorded: bool
    partial_fill_obligation_quantity: Decimal | None
    non_execution_proof_recorded: bool = False


def final_full_fill_quantity(
    rows: tuple[ReceiptObservation, ...],
    *,
    attempt_id: str,
    account: str,
    instrument: str,
) -> Decimal | None:
    """Return only one unambiguous terminal FULL_FILL quantity for ``attempt_id``."""
    matching = tuple(row for row in rows if row.attempt_id == attempt_id)
    if not matching:
        return None
    if any(row.account != account or row.instrument != instrument for row in matching):
        return None
    terminal = matching[-1]
    if terminal.egress_result_kind != EgressResultKind.FULL_FILL.value:
        return None
    if terminal.filled_quantity is None or terminal.remaining_quantity is None:
        return None
    try:
        quantity = Decimal(terminal.filled_quantity)
        remaining = Decimal(terminal.remaining_quantity)
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not quantity.is_finite() or quantity <= 0 or remaining != 0:
        return None
    full_fills = tuple(
        row
        for row in matching
        if row.egress_result_kind == EgressResultKind.FULL_FILL.value
    )
    for row in full_fills:
        if (
            row.filled_quantity is None
            or row.remaining_quantity is None
            or row.finality_proof_recorded is not True
        ):
            return None
        try:
            if (
                Decimal(row.filled_quantity) != quantity
                or Decimal(row.remaining_quantity) != 0
            ):
                return None
        except (InvalidOperation, TypeError, ValueError):
            return None
    if not full_fills or terminal.finality_proof_recorded is not True:
        return None
    return quantity


def final_cancelled_partial_quantity(
    rows: tuple[ReceiptObservation, ...],
    *,
    attempt_id: str,
    account: str,
    instrument: str,
) -> Decimal | None:
    """The position a cancelled/expired partial fill left for ``attempt_id`` to close (#980)."""
    matching = tuple(row for row in rows if row.attempt_id == attempt_id)
    if not matching:
        return None
    if any(row.account != account or row.instrument != instrument for row in matching):
        return None
    terminal = matching[-1]
    # SAFETY: without the attempt's own partial-fill finality proof the quantity is an
    # unwitnessed reading of receipts, and a CLOSE sized from it would discharge a position
    # no proof backs.
    if terminal.partial_fill_proof_recorded is not True:
        return None
    quantity = cancelled_partial_quantity(
        tuple(
            ResultQuantity(
                kind=row.egress_result_kind,
                filled=row.filled_quantity,
                remaining=row.remaining_quantity,
            )
            for row in matching
        ),
        terminal_kind=terminal.egress_result_kind,
    )
    # SAFETY: the receipts may have grown since the proof was issued (a late, unmatched fill) —
    # only the quantity the recorded obligation names may size a CLOSE (#1160 review MEDIUM-1).
    if quantity is None or quantity != terminal.partial_fill_obligation_quantity:
        return None
    return quantity


def final_non_execution_zero(
    rows: tuple[ReceiptObservation, ...],
    *,
    attempt_id: str,
    account: str,
    instrument: str,
) -> bool:
    """Whether ``attempt_id`` ended as a PROVEN non-execution close: nothing filled, zero owed."""
    matching = tuple(row for row in rows if row.attempt_id == attempt_id)
    if not matching:
        return False
    if any(row.account != account or row.instrument != instrument for row in matching):
        return False
    terminal = matching[-1]
    if terminal.egress_result_kind not in _ZERO_CLOSE_KINDS:
        return False
    # SAFETY: 부분 체결 뒤의 취소·만료는 «아무것도 체결하지 않았다» 가 아니다 — 0 으로 치면 그 체결이 남긴 보유를 이력이 잃고 다음 청산이 그만큼 작게 나간다 (#1244 · 해소 설계 D2 의 일)
    if terminal.partial_fill_proof_recorded or any(
        row.filled_quantity is not None and row.filled_quantity > 0 for row in matching
    ):
        return False
    # SAFETY: «수량 0» 은 영수증의 침묵이 아니라 비체결 ORDER_FQP 증명 행이 적은 0 이다 — 증명 없이 넘기면 근거 없는 청산을 이력이 통과시킨다
    return terminal.non_execution_proof_recorded


def proven_close_quantity(
    rows: tuple[ReceiptObservation, ...],
    *,
    attempt_id: str,
    account: str,
    instrument: str,
    release_proven: bool,
    on_late_candidate_watch: bool,
) -> tuple[Decimal | None, bool]:
    """``(closed quantity, executed nothing)`` for one close candidate, or ``(None, False)``."""
    quantity = final_full_fill_quantity(
        rows, attempt_id=attempt_id, account=account, instrument=instrument
    )
    if quantity is not None:
        return quantity, False
    # SAFETY: 해제가 증명된 체결 0 청산만 0 으로 넘긴다 — 해제가 증명되지 않은 후보까지 넘기면 아직 체결될 수 있는 청산을 «없었다» 로 읽고 그 보유를 이력이 잃는다 (DR-0007 E4 · 해소 설계 D1)
    # SAFETY: «뒤늦은 후보»(#1164)에 오른 시도는 그 전송의 것일 수 있는 브로커 행이 뒤늦게 보인 시도다 — 0 으로 넘기면 그 주문이 아직 들고 있을지 모르는 포지션 위로 다음 청산이 나간다 (해소 설계 D1 조건 4)
    if (
        release_proven
        and not on_late_candidate_watch
        and final_non_execution_zero(
            rows, attempt_id=attempt_id, account=account, instrument=instrument
        )
    ):
        return Decimal(0), True
    return None, False
