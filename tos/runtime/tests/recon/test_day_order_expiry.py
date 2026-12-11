"""DR-0007 E1 · E2 — the witness reading of a DAY order whose trading day ended (#1348)."""

from __future__ import annotations

from decimal import Decimal

from tos_runtime.recon.ports import WitnessOrder, WitnessOrderState
from tos_runtime.recon.witness_kis import (
    KisOrderRow,
    KisStockBrokerWitness,
    origin_claims,
)

_TODAY = "20261209"
_LAPSED_DAY = "20261207"
_ODNO = "0000004470"


def _unfilled(**overrides: object) -> KisOrderRow:
    """The 12-09 · 12-11 모의 measurement with synthetic values: unchanged for 9 trading days."""
    row: dict[str, object] = {
        "ord_dt": _LAPSED_DAY,
        "odno": _ODNO,
        "orgn_odno": "0000000000",
        "pdno": "005930",
        "ord_qty": "1",
        "tot_ccld_qty": "0",
        "rmn_qty": "1",
        "rjct_qty": "0",
        "cncl_yn": "N",
        "cncl_cfrm_qty": "0",
    }
    row.update(overrides)
    return KisOrderRow.from_wire(row)


def _read(
    row: KisOrderRow,
    *,
    today: str | None = _TODAY,
    rows: tuple[KisOrderRow, ...] = (),
    day_order_expiry: bool = True,
) -> WitnessOrder:
    return KisStockBrokerWitness._order_from_row(  # noqa: SLF001
        row,
        origins=origin_claims(rows or (row,)),
        today=today,
        day_order_expiry=day_order_expiry,
    )


def test_a_day_order_whose_trading_day_ended_has_no_executable_quantity_left() -> None:
    """The broker leaves 잔여 at the ordered quantity for ever; DAY + calendar says zero."""
    order = _read(_unfilled())

    assert order.state is WitnessOrderState.EXPIRED
    assert (order.quantity, order.remaining) == (Decimal("0"), Decimal("0"))


def test_the_same_row_on_its_own_trading_date_is_still_a_live_order() -> None:
    order = _read(_unfilled(ord_dt=_TODAY))

    assert order.state is WitnessOrderState.ACKED
    assert order.remaining == Decimal("1")


def test_a_row_another_row_names_as_its_original_order_is_not_expired() -> None:
    """A 정정/취소 row naming this one as 원주문 states the outcome — the calendar does not."""
    row = _unfilled()
    derived = _unfilled(odno="0000004471", orgn_odno=_ODNO, cncl_yn="Y", rmn_qty="0")

    assert _read(row, rows=(row, derived)).state is WitnessOrderState.ACKED


def test_without_a_trusted_trading_date_nothing_expires() -> None:
    assert _read(_unfilled(), today=None).state is WitnessOrderState.ACKED


def test_with_the_key_off_the_witness_reports_what_it_reports_today() -> None:
    order = _read(_unfilled(), day_order_expiry=False)

    assert order.state is WitnessOrderState.ACKED
    assert order.remaining == Decimal("1")
