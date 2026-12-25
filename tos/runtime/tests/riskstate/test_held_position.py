"""Tests for the one-use, broker-sourced held-position proof cache."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from tos.engine.records import InstrumentKey
from tos_runtime.recon.ports import (
    WitnessOrder,
    WitnessOrderState,
    WitnessScope,
    WitnessSnapshot,
    WitnessUnavailable,
)
from tos_runtime.riskstate.held_position import (
    HeldPositionCell,
    HeldPositionConfig,
    HeldPositionCurrentness,
    HeldPositionProof,
    HeldPositionRefresh,
    PositionSide,
    RclTip,
)

_ACCOUNT = "acct-1"
_INSTRUMENT = "005930"
_DATE = "20261029"
_GENERATION = 23
_PROPOSAL_ID = "close-proposal-1"
_RCL_TIP = RclTip(writer_epoch=4, last_seq=23)
_SCOPE = WitnessScope(
    account=_ACCOUNT,
    instrument_keys=(InstrumentKey(account=_ACCOUNT, instrument=_INSTRUMENT),),
    as_of_generation=_GENERATION,
)


class _Clock:
    def __init__(
        self,
        now_ms: int = 1_000,
        today: str | None = _DATE,
        rcl_tip: RclTip | None = _RCL_TIP,
    ) -> None:
        self.now = now_ms
        self.date = today
        self.tip = rcl_tip

    def now_ms(self) -> int:
        return self.now

    def today(self) -> str | None:
        return self.date


def _snapshot(
    *,
    positions: tuple[tuple[str, Decimal], ...] = ((_INSTRUMENT, Decimal("12")),),
    positions_complete: bool = True,
    independent: bool = True,
    provenance: str = "kis-mock-stock",
    generation: int | None = _GENERATION,
    inquiry_date: str | None = _DATE,
    orders: tuple[WitnessOrder, ...] = (),
) -> WitnessSnapshot:
    return WitnessSnapshot(
        observed_at_generation=generation,
        orders=orders,
        positions=positions,
        positions_complete=positions_complete,
        provenance=provenance,
        independent_of_evidence_store=independent,
        order_inquiry_date=inquiry_date,
    )


def _cell(
    clock: _Clock | None = None,
    tip_compatible: Callable[[RclTip, RclTip], bool] | None = None,
) -> tuple[HeldPositionCell, _Clock]:
    active_clock = clock or _Clock()
    return (
        HeldPositionCell(
            config=HeldPositionConfig(max_age_ms=500),
            clock=active_clock,
            rcl_tip_reader=lambda: active_clock.tip,
            tip_compatible=tip_compatible,
        ),
        active_clock,
    )


def _publish_outcome(
    cell: HeldPositionCell,
    snapshot: WitnessSnapshot | None = None,
    *,
    confirming_snapshot: WitnessSnapshot | None = _snapshot(),
    scope: WitnessScope = _SCOPE,
    age_origin_ms: int | None = 900,
    confirming_age_origin_ms: int | None = 950,
    trading_date: str = _DATE,
    rcl_tip_at_start: RclTip | None = _RCL_TIP,
) -> HeldPositionRefresh:
    """What one publication did to the cell, for the callers that assert the exact outcome."""
    pending_token = cell.mark_pending(scope)
    return cell.publish(
        scope,
        snapshot if snapshot is not None else _snapshot(),
        confirming_snapshot=confirming_snapshot,
        age_origin_ms=age_origin_ms,
        confirming_age_origin_ms=confirming_age_origin_ms,
        trading_date=trading_date,
        rcl_tip_at_start=rcl_tip_at_start,
        pending_token=pending_token,
    )


def _publish(
    cell: HeldPositionCell,
    snapshot: WitnessSnapshot | None = None,
    **keys: Any,
) -> bool:
    return _publish_outcome(cell, snapshot, **keys) is HeldPositionRefresh.PUBLISHED


def _consume(
    cell: HeldPositionCell,
    scope: WitnessScope = _SCOPE,
    side: PositionSide = PositionSide.LONG,
    proposal_id: str | None = _PROPOSAL_ID,
) -> HeldPositionProof | None:
    return cell.consume(scope, side, proposal_id=proposal_id)


def _unread_refresh(
    cell: HeldPositionCell,
    first: object = None,
    confirmation: object = None,
    *,
    scope: WitnessScope | None = _SCOPE,
) -> HeldPositionRefresh:
    """One refresh that never completed its double read; what it did to the cached proof."""
    return cell.retain(
        cell.mark_pending(scope), scope=scope, first=first, confirmation=confirmation
    )


def test_fresh_independent_complete_stock_proof_is_scoped_and_one_use() -> None:
    cell, _ = _cell()

    assert _publish(cell)
    proof = _consume(cell, _SCOPE, PositionSide.LONG)

    assert proof is not None
    assert proof.scope == _SCOPE
    assert proof.proposal_id == _PROPOSAL_ID
    assert proof.side is PositionSide.LONG
    assert proof.held_quantity == Decimal("12")
    assert proof.trading_date == _DATE
    assert proof.age_origin_ms == 900
    assert proof.max_age_ms == 500
    assert cell.validate_consumed(proof) == HeldPositionCurrentness(
        current_now_ms=1_000,
        current_trading_date=_DATE,
        rcl_tip=_RCL_TIP,
    )
    assert cell.validate_consumed(proof) is None
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_scope_mismatch_cannot_consume_or_relabel_a_published_snapshot() -> None:
    cell, _ = _cell()
    other_scope = replace(
        _SCOPE,
        instrument_keys=(InstrumentKey(account=_ACCOUNT, instrument="000660"),),
    )

    assert _publish(cell)
    assert _consume(cell, other_scope, PositionSide.LONG) is None
    assert _consume(cell, _SCOPE, PositionSide.LONG) is not None

    bound_scope = replace(_SCOPE, attempt_ids=(_PROPOSAL_ID,))
    assert not _publish(cell, scope=bound_scope)


def test_publish_rejects_snapshot_generation_mismatched_from_captured_tip() -> None:
    cell, _ = _cell()
    mismatched_scope = replace(_SCOPE, as_of_generation=_GENERATION + 1)

    assert not _publish(
        cell,
        _snapshot(generation=_GENERATION + 1),
        confirming_snapshot=_snapshot(generation=_GENERATION + 1),
        scope=mismatched_scope,
    )


def test_publish_rejects_known_empty_rcl_tip_without_inventing_zero_generation() -> (
    None
):
    empty_tip = RclTip(writer_epoch=4, last_seq=None)
    cell, _ = _cell(_Clock(rcl_tip=empty_tip))

    assert not _publish(cell, rcl_tip_at_start=empty_tip)


def test_missing_proposal_id_burns_the_matching_snapshot() -> None:
    cell, _ = _cell()
    assert _publish(cell)

    assert _consume(cell, _SCOPE, PositionSide.LONG, proposal_id=None) is None
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_consume_for_accepts_verified_tip_gap_without_relabeling_snapshot() -> None:
    current_tip = RclTip(writer_epoch=4, last_seq=24)
    cell, clock = _cell(
        tip_compatible=lambda origin, current: origin == _RCL_TIP
        and current == current_tip
    )
    assert _publish(cell)
    clock.tip = current_tip

    proof = cell.consume_for(
        _ACCOUNT, _INSTRUMENT, PositionSide.LONG, proposal_id=_PROPOSAL_ID
    )

    assert proof is not None
    assert proof.scope == _SCOPE
    assert proof.scope.as_of_generation == _GENERATION
    assert proof.observed_at_generation == _GENERATION
    assert proof.rcl_tip == _RCL_TIP
    assert cell.validate_consumed(proof) == HeldPositionCurrentness(
        current_now_ms=1_000,
        current_trading_date=_DATE,
        rcl_tip=current_tip,
    )


@pytest.mark.parametrize(
    "current_tip",
    [
        pytest.param(RclTip(writer_epoch=5, last_seq=24), id="epoch-changed"),
        pytest.param(RclTip(writer_epoch=4, last_seq=25), id="unverified-next-row"),
    ],
)
def test_consume_for_rejects_unverified_tip_gap_and_burns_matching_proof(
    current_tip: RclTip,
) -> None:
    cell, clock = _cell(
        tip_compatible=lambda origin, current: origin == _RCL_TIP
        and current == RclTip(writer_epoch=4, last_seq=24)
    )
    assert _publish(cell)
    clock.tip = current_tip

    assert (
        cell.consume_for(
            _ACCOUNT, _INSTRUMENT, PositionSide.LONG, proposal_id=_PROPOSAL_ID
        )
        is None
    )
    clock.tip = _RCL_TIP
    assert (
        cell.consume_for(
            _ACCOUNT, _INSTRUMENT, PositionSide.LONG, proposal_id=_PROPOSAL_ID
        )
        is None
    )


def test_step9_rechecks_gap_and_returns_verified_cas_tip() -> None:
    verified_tip = RclTip(writer_epoch=4, last_seq=24)
    cell, clock = _cell(
        tip_compatible=lambda origin, current: origin == _RCL_TIP
        and current == verified_tip
    )
    assert _publish(cell)
    clock.tip = verified_tip
    proof = cell.consume_for(
        _ACCOUNT, _INSTRUMENT, PositionSide.LONG, proposal_id=_PROPOSAL_ID
    )
    assert proof is not None

    clock.tip = RclTip(writer_epoch=4, last_seq=25)
    assert cell.validate_consumed(proof) is None


def test_consume_for_requires_exact_base_identity_and_dates() -> None:
    cell, _ = _cell()
    historical_scope = replace(_SCOPE, order_dates=(_DATE,))
    assert _publish(cell, scope=historical_scope)

    assert (
        cell.consume_for(
            _ACCOUNT, _INSTRUMENT, PositionSide.LONG, proposal_id=_PROPOSAL_ID
        )
        is None
    )
    assert cell.consume(historical_scope, PositionSide.LONG, proposal_id=_PROPOSAL_ID)


@pytest.mark.parametrize(
    "snapshot",
    [
        pytest.param(_snapshot(positions_complete=False), id="incomplete"),
        pytest.param(_snapshot(independent=False), id="not-independent"),
        pytest.param(_snapshot(provenance="synthetic-ledger"), id="synthetic"),
        pytest.param(_snapshot(generation=None), id="generation-missing"),
        pytest.param(_snapshot(generation=_GENERATION + 1), id="wrong-generation"),
        pytest.param(_snapshot(inquiry_date=None), id="date-missing"),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="order-1",
                        quantity=Decimal("12"),
                        remaining=Decimal("2"),
                        state=WitnessOrderState.PARTIAL,
                        order_date=_DATE,
                    ),
                )
            ),
            id="competing-partial-order",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="order-unknown",
                        quantity=None,
                        remaining=None,
                        state=WitnessOrderState.UNKNOWN,
                        order_date=_DATE,
                    ),
                )
            ),
            id="unknown-order",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="cancelled-order",
                        quantity=Decimal("1"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.CANCELLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="cancel-terminal-unproven",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="filled-no-remaining",
                        quantity=Decimal("1"),
                        remaining=None,
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="filled-missing-remaining",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="",
                        quantity=Decimal("1"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="filled-identity-missing",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="duplicate-id",
                        quantity=Decimal("1"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="duplicate-id",
                        quantity=Decimal("1"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="filled-identity-duplicate",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="order-cancelled",
                        quantity=Decimal("12"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.CANCELLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="cancel-terminal-unproven",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="order-filled-missing-remaining",
                        quantity=Decimal("12"),
                        remaining=None,
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="filled-missing-remaining",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="",
                        quantity=Decimal("12"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="filled-identity-missing",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="duplicate-id",
                        quantity=Decimal("12"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="duplicate-id",
                        quantity=Decimal("12"),
                        remaining=Decimal(0),
                        state=WitnessOrderState.FILLED,
                        order_date=_DATE,
                    ),
                )
            ),
            id="filled-identity-duplicate",
        ),
        pytest.param(
            _snapshot(positions=(("000660", Decimal("12")),)),
            id="out-of-scope-position",
        ),
        pytest.param(
            _snapshot(positions=((_INSTRUMENT, Decimal("NaN")),)),
            id="non-finite-position",
        ),
    ],
)
def test_untrusted_or_incomplete_snapshot_never_publishes(
    snapshot: WitnessSnapshot,
) -> None:
    cell, _ = _cell()

    assert not _publish(cell, snapshot)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_stale_or_cross_date_snapshot_is_burned_and_unavailable() -> None:
    cell, clock = _cell()
    assert _publish(cell)
    clock.now = 1_401
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None

    assert _publish(
        cell,
        age_origin_ms=1_400,
        confirming_age_origin_ms=1_400,
    )
    clock.date = "20261030"
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_a_scheduled_refresh_keeps_the_previous_proof_until_a_newer_one_publishes() -> (
    None
):
    """Issue #1010's failing input: a CLOSE proposed right after a new plan marked the"""
    cell, clock = _cell()
    assert _publish(cell)

    cell.mark_pending(_SCOPE)
    clock.now = 1_300
    proof = _consume(cell, _SCOPE, PositionSide.LONG)
    assert proof is not None
    assert proof.age_origin_ms == 900

    assert _publish(cell, age_origin_ms=1_250, confirming_age_origin_ms=1_280)
    replacing = _consume(cell, _SCOPE, PositionSide.LONG)
    assert replacing is not None
    assert replacing.age_origin_ms == 1_250


_END_REFRESH = [
    pytest.param(lambda cell: cell.mark_pending(_SCOPE), id="still-in-flight"),
    pytest.param(_unread_refresh, id="never-read"),
]


@pytest.mark.parametrize("end_refresh", _END_REFRESH)
def test_a_retained_proof_is_still_refused_once_it_is_past_max_age(
    end_refresh: Callable[[HeldPositionCell], object],
) -> None:
    """Retention is not an extension: the bound is the reading's own age origin against the"""
    cell, clock = _cell()
    assert _publish(cell)

    end_refresh(cell)
    clock.now = 1_401
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


@pytest.mark.parametrize("end_refresh", _END_REFRESH)
def test_a_scheduled_refresh_keeps_a_proof_awaiting_its_commit_fence(
    end_refresh: Callable[[HeldPositionCell], object],
) -> None:
    """The step-9 fence outlives the next plan too: only the consumed proof's own age, date"""
    cell, _ = _cell()
    assert _publish(cell)
    proof = _consume(cell, _SCOPE, PositionSide.LONG)
    assert proof is not None

    end_refresh(cell)
    assert cell.validate_consumed(proof) is not None


def test_a_refresh_that_found_no_cached_proof_says_so_instead_of_keeping_one() -> None:
    """#1444 (1): the empty cache's own outcome, so HELD_POSITION_REFRESH's KEPT share counts"""
    cell, _ = _cell()

    assert _unread_refresh(cell) is HeldPositionRefresh.NOTHING_TO_KEEP
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_invalidation_or_a_refused_publication_burns_the_previous_proof() -> None:
    cell, _ = _cell()
    assert _publish(cell)
    cell.invalidate()
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None

    assert _publish(cell)
    assert (
        _publish_outcome(cell, _snapshot(positions=())) is HeldPositionRefresh.REJECTED
    )
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


@pytest.mark.parametrize(
    "first",
    [
        pytest.param(None, id="nothing-read"),
        pytest.param(WitnessUnavailable("balance GET timed out"), id="timed-out"),
        pytest.param(_snapshot(positions_complete=False), id="partial-positions"),
        pytest.param(_snapshot(independent=False), id="not-independent"),
        pytest.param(_snapshot(), id="first-read-still-shows-the-holding"),
    ],
)
def test_a_refresh_without_a_contradicting_answer_keeps_the_previous_proof(
    first: object,
) -> None:
    """#1442: one timed-out balance GET burned a proof the broker had never contradicted."""
    cell, _ = _cell()
    assert _publish(cell)

    assert _unread_refresh(cell, first) is HeldPositionRefresh.KEPT

    proof = _consume(cell, _SCOPE, PositionSide.LONG)
    assert proof is not None and proof.age_origin_ms == 900


@pytest.mark.parametrize(
    ("first", "confirmation", "scope"),
    [
        pytest.param(_snapshot(positions=()), None, _SCOPE, id="flat"),
        pytest.param(
            _snapshot(positions=((_INSTRUMENT, Decimal("11")),)),
            None,
            _SCOPE,
            id="other-quantity",
        ),
        pytest.param(
            _snapshot(
                orders=(
                    WitnessOrder(
                        attempt_id=None,
                        broker_execution_id="working-order",
                        quantity=Decimal("1"),
                        remaining=Decimal("1"),
                        state=WitnessOrderState.ACKED,
                        order_date=_DATE,
                    ),
                )
            ),
            None,
            _SCOPE,
            id="order-that-can-still-fill",
        ),
        pytest.param(
            _snapshot(generation=_GENERATION + 1), None, _SCOPE, id="other-generation"
        ),
        pytest.param(
            _snapshot(), _snapshot(positions=()), _SCOPE, id="confirming-read-is-flat"
        ),
        pytest.param(_snapshot(), None, None, id="no-scope-to-compare-against"),
    ],
)
def test_an_answered_read_that_no_longer_shows_the_holding_burns_the_proof(
    first: WitnessSnapshot, confirmation: object, scope: WitnessScope | None
) -> None:
    cell, _ = _cell()
    assert _publish(cell)

    assert (
        _unread_refresh(cell, first, confirmation, scope=scope)
        is HeldPositionRefresh.BURNED
    )
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_stock_witness_cannot_claim_short_position_side() -> None:
    cell, _ = _cell()
    assert _publish(cell)

    assert _consume(cell, _SCOPE, PositionSide.SHORT) is None
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_complete_flat_stock_snapshot_cannot_supply_positive_close_quantity() -> None:
    cell, _ = _cell()

    assert (
        _publish_outcome(cell, _snapshot(positions=())) is HeldPositionRefresh.REJECTED
    )
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_bad_time_origin_or_untrusted_current_date_invalidates() -> None:
    clock = _Clock(today=None)
    cell, _ = _cell(clock)

    assert not _publish(cell)
    clock.date = _DATE
    assert not _publish(cell, age_origin_ms=clock.now + 1)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_missing_or_changed_rcl_tip_refuses_publication() -> None:
    cell, clock = _cell()
    assert not _publish(cell, rcl_tip_at_start=None)
    clock.tip = None
    assert not _publish(cell)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_rcl_tip_is_rechecked_at_publish_and_consumption() -> None:
    cell, clock = _cell()
    clock.tip = RclTip(writer_epoch=4, last_seq=24)
    assert not _publish(cell, rcl_tip_at_start=_RCL_TIP)

    clock.tip = _RCL_TIP
    assert _publish(cell)
    clock.tip = RclTip(writer_epoch=4, last_seq=24)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_missing_age_origin_is_unknown() -> None:
    cell, _ = _cell()

    assert not _publish(cell, age_origin_ms=None)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_missing_or_earlier_confirmation_view_is_unknown() -> None:
    cell, _ = _cell()

    assert not _publish(cell, confirming_snapshot=None)
    assert not _publish(cell, confirming_age_origin_ms=None)
    assert not _publish(cell, confirming_age_origin_ms=899)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_balance_10_then_external_flatten_then_balance_0_is_refused() -> None:
    cell, _ = _cell()

    first = _snapshot(positions=((_INSTRUMENT, Decimal("10")),))
    confirming = _snapshot(positions=())

    assert not _publish(cell, first, confirming_snapshot=confirming)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


def test_changed_terminal_order_rows_between_reads_are_refused() -> None:
    cell, _ = _cell()
    first = _snapshot()
    confirming = _snapshot(
        orders=(
            WitnessOrder(
                attempt_id=None,
                broker_execution_id="new-fill",
                quantity=Decimal("1"),
                remaining=Decimal(0),
                state=WitnessOrderState.FILLED,
                order_date=_DATE,
            ),
        )
    )

    assert not _publish(cell, first, confirming_snapshot=confirming)
    assert _consume(cell, _SCOPE, PositionSide.LONG) is None


@pytest.mark.parametrize(
    ("state", "quantity", "proven"),
    [
        pytest.param(WitnessOrderState.FILLED, Decimal("1"), True, id="filled"),
        pytest.param(
            WitnessOrderState.CANCELLED,
            Decimal("0"),
            True,
            id="cancel-executed-nothing",
        ),
        pytest.param(
            WitnessOrderState.CANCELLED, Decimal("1"), False, id="cancel-after-a-fill"
        ),
        pytest.param(WitnessOrderState.ACKED, Decimal("0"), False, id="still-working"),
    ],
)
def test_which_order_rows_leave_the_read_balance_proven(
    state: WitnessOrderState, quantity: Decimal, proven: bool
) -> None:
    """A row may be ignored only when it executed nothing and can never fill again (D1)."""
    cell, _ = _cell()
    snapshot = _snapshot(
        orders=(
            WitnessOrder(
                attempt_id=None,
                broker_execution_id="terminal-order",
                quantity=quantity,
                remaining=Decimal(0),
                state=state,
                order_date=_DATE,
            ),
        )
    )

    published = _publish(cell, snapshot, confirming_snapshot=snapshot)

    assert published is proven
    assert (_consume(cell, _SCOPE, PositionSide.LONG) is not None) is proven


def test_stale_fetch_token_cannot_publish_over_a_newer_pending_refresh() -> None:
    cell, _ = _cell()
    old_token = cell.mark_pending(_SCOPE)
    current_token = cell.mark_pending(_SCOPE)

    assert (
        cell.publish(
            _SCOPE,
            _snapshot(),
            confirming_snapshot=_snapshot(),
            age_origin_ms=900,
            confirming_age_origin_ms=950,
            trading_date=_DATE,
            rcl_tip_at_start=_RCL_TIP,
            pending_token=old_token,
        )
        is HeldPositionRefresh.SUPERSEDED
    )
    assert (
        cell.publish(
            _SCOPE,
            _snapshot(),
            confirming_snapshot=_snapshot(),
            age_origin_ms=900,
            confirming_age_origin_ms=950,
            trading_date=_DATE,
            rcl_tip_at_start=_RCL_TIP,
            pending_token=current_token,
        )
        is HeldPositionRefresh.PUBLISHED
    )
    assert _consume(cell, _SCOPE, PositionSide.LONG) is not None


def test_a_stale_worker_tokens_unread_refresh_does_not_clear_a_newer_proof() -> None:
    cell, _ = _cell()
    stale_token = cell.mark_pending(_SCOPE)
    current_token = cell.mark_pending(_SCOPE)
    assert (
        cell.publish(
            _SCOPE,
            _snapshot(),
            confirming_snapshot=_snapshot(),
            age_origin_ms=900,
            confirming_age_origin_ms=950,
            trading_date=_DATE,
            rcl_tip_at_start=_RCL_TIP,
            pending_token=current_token,
        )
        is HeldPositionRefresh.PUBLISHED
    )

    assert (
        cell.retain(
            stale_token,
            scope=_SCOPE,
            first=_snapshot(positions=()),
            confirmation=None,
        )
        is HeldPositionRefresh.SUPERSEDED
    )
    assert _consume(cell, _SCOPE, PositionSide.LONG) is not None


def test_commit_validation_rechecks_and_burns_currentness() -> None:
    cell, clock = _cell()
    assert _publish(cell)
    proof = _consume(cell, _SCOPE, PositionSide.LONG)
    assert proof is not None

    clock.now = proof.age_origin_ms + proof.max_age_ms + 1
    assert cell.validate_consumed(proof) is None
    assert cell.validate_consumed(proof) is None

    clock.now = 1_000
    assert _publish(cell)
    proof = _consume(cell, _SCOPE, PositionSide.LONG)
    assert proof is not None
    clock.date = "20261030"
    assert cell.validate_consumed(proof) is None


def test_consumption_is_atomic_across_callers() -> None:
    from concurrent.futures import ThreadPoolExecutor

    cell, _ = _cell()
    assert _publish(cell)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(
            pool.map(lambda _index: _consume(cell, _SCOPE, PositionSide.LONG), range(2))
        )
    assert sum(result is not None for result in results) == 1
