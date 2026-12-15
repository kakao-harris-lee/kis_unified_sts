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
]

# SAFETY: `EXPIRED` 하나뿐이다 — `CANCEL_ACK`(해소 설계 D1)을 여기 더하면 설정 키에 갇히지 않은 채로 «취소 정리된 청산 뒤 재전송» 이 바로 켜진다. D1 은 두 상위 설계가 정한 D3 → D1 → D2 순서를 따라 D3 뒤 별도 PR 로 간다 (운영자 결정 2026-12-16)
_ZERO_CLOSE_KINDS = frozenset((EgressResultKind.EXPIRED.value,))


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
