"""DR-0007 E4 — a close that EXPIRED having executed nothing counts as zero (#1348 · #1242)."""

from __future__ import annotations

from decimal import Decimal

from tos.engine.records import EgressResultPayload
from tos.engine.vocabulary import EgressResultKind
from tos.rcl import CapacityState
from tos_runtime.posttrade.close_history import (
    CloseHistoryRefusal,
    durable_close_history,
)
from tos_runtime.recon.ports import (
    WitnessOrder,
    WitnessOrderState,
    WitnessScope,
    WitnessSnapshot,
)

from . import test_release_consumer as cycle
from .conftest import Rig


class _ZeroCloseWitness:
    """Entry filled, close finished having executed nothing — the witness half of the release."""

    def __init__(self, state: WitnessOrderState) -> None:
        self._state = state

    def observe(self, _scope: WitnessScope) -> WitnessSnapshot:
        return WitnessSnapshot(
            observed_at_generation=1,
            orders=(
                WitnessOrder(
                    attempt_id=cycle._ENTRY_ATTEMPT,
                    broker_execution_id="exec-relc-entry",
                    quantity=cycle._ENTRY_QTY,
                    remaining=Decimal("0"),
                    state=WitnessOrderState.FILLED,
                ),
                WitnessOrder(
                    attempt_id=cycle._CLOSE_ATTEMPT,
                    broker_execution_id="exec-relc-close",
                    quantity=Decimal("0"),
                    remaining=Decimal("0"),
                    state=self._state,
                ),
            ),
            positions=((cycle._INSTRUMENT, cycle._ENTRY_QTY),),
            positions_complete=True,
            provenance="independent-broker-double",
            independent_of_evidence_store=True,
        )


def _arrange_non_execution_close(
    rig: Rig, kind: EgressResultKind
) -> EgressResultPayload:
    """A filled entry plus a close whose terminal receipt carries no fill magnitude."""
    cycle._record_join(
        rig.evidence_store,
        attempt_id=cycle._ENTRY_ATTEMPT,
        permit_identity=cycle._ENTRY_PERMIT,
    )
    cycle._record_join(
        rig.evidence_store,
        attempt_id=cycle._CLOSE_ATTEMPT,
        permit_identity=cycle._CLOSE_PERMIT,
    )
    cycle._commit_named_reservation(
        rig.rcl_log,
        reservation_id=cycle._entry_reservation_id(),
        to_state=CapacityState.POSITION_CONSUMED,
        command_id="cmd-nonexec-entry",
    )
    cycle._commit_named_reservation(
        rig.rcl_log,
        reservation_id=cycle._close_reservation_id(),
        to_state=CapacityState.POTENTIALLY_LIVE,
        command_id="cmd-nonexec-close",
    )
    cycle._record_receipt(
        rig.evidence_store,
        attempt_id=cycle._ENTRY_ATTEMPT,
        filled=cycle._ENTRY_QTY,
        remaining=Decimal("0"),
        broker_execution_id="exec-relc-entry",
    )
    rig.evidence_store.append(
        {"idempotency_key": f"synthetic-fqp-proof:{cycle._ENTRY_ATTEMPT}"},
        kind="POSTTRADE_FINALITY_PROOF",
        record_class="POSTTRADE_FINALITY_PROOF",
    )
    rig.evidence_store.append(
        {
            "attempt_id": cycle._CLOSE_ATTEMPT,
            "instrument_key": {
                "account": cycle._ACCOUNT,
                "instrument": cycle._INSTRUMENT,
            },
            "egress_result_kind": kind.value,
            "broker_execution_id": "exec-relc-close",
        },
        kind="EGRESS_RESULT_CONSUMED",
        record_class="EGRESS_RESULT_CONSUMED",
    )
    return EgressResultPayload(
        instrument_key=cycle._KEY,
        attempt_id=cycle._CLOSE_ATTEMPT,
        kind=kind,
        broker_execution_id="exec-relc-close",
    )


def _history(rig: Rig):
    return durable_close_history(
        rig.rcl_log,
        rig.evidence_store,
        account=cycle._ACCOUNT,
        instrument=cycle._INSTRUMENT,
        entry_reservation_id=cycle._entry_reservation_id(),
    )


def test_a_close_that_executed_nothing_leaves_the_whole_entry_to_close(
    rig: Rig,
) -> None:
    """Without this the released close stays ``FILL_UNPROVEN`` and the next CLOSE is refused"""
    payload = _arrange_non_execution_close(rig, EgressResultKind.EXPIRED)
    consumer = cycle._cycle_consumer(
        rig, witness=_ZeroCloseWitness(WitnessOrderState.EXPIRED)
    )

    assert consumer.consume(payload).released is True
    history = _history(rig)

    assert history.proven
    assert history.entry_quantity == cycle._ENTRY_QTY
    assert (history.prior_quantity, history.total_quantity) == (
        Decimal("0"),
        Decimal("0"),
    )


def test_a_cancel_settled_close_is_still_refused(rig: Rig) -> None:
    """The key-off shape, and D1's: everything E4 needs except an ``EXPIRED`` receipt.

    A tenant without ``fill_observer.yaml::day_order_expiry`` never produces an ``EXPIRED``
    receipt at all, so this branch cannot become true there. Closing a cancel-settled close at
    zero is 해소 설계 D1, which waits for D3 (order D3 -> D1 -> D2).
    """
    payload = _arrange_non_execution_close(rig, EgressResultKind.CANCEL_ACK)
    consumer = cycle._cycle_consumer(
        rig, witness=_ZeroCloseWitness(WitnessOrderState.CANCELLED)
    )

    assert consumer.consume(payload).released is True
    assert _history(rig).refusal is CloseHistoryRefusal.FILL_UNPROVEN


def test_a_close_whose_release_is_not_proven_is_still_refused(rig: Rig) -> None:
    """The same receipt with no proven RCL release: nothing may be counted as closed."""
    _arrange_non_execution_close(rig, EgressResultKind.EXPIRED)

    assert _history(rig).refusal is CloseHistoryRefusal.FILL_UNPROVEN


def test_a_partially_filled_close_that_then_expired_is_not_zero(rig: Rig) -> None:
    """#1244: a partial fill left a position; reading its terminal as zero would lose it."""
    payload = _arrange_non_execution_close(rig, EgressResultKind.EXPIRED)
    rig.evidence_store.append(
        {
            "attempt_id": cycle._CLOSE_ATTEMPT,
            "instrument_key": {
                "account": cycle._ACCOUNT,
                "instrument": cycle._INSTRUMENT,
            },
            "egress_result_kind": "PARTIAL_FILL",
            "filled_quantity": "4",
            "remaining_quantity": "6",
            "broker_execution_id": "exec-relc-close",
        },
        kind="EGRESS_RESULT_CONSUMED",
        record_class="EGRESS_RESULT_CONSUMED",
    )
    rig.evidence_store.append(
        {
            "attempt_id": cycle._CLOSE_ATTEMPT,
            "instrument_key": {
                "account": cycle._ACCOUNT,
                "instrument": cycle._INSTRUMENT,
            },
            "egress_result_kind": EgressResultKind.EXPIRED.value,
            "broker_execution_id": "exec-relc-close",
        },
        kind="EGRESS_RESULT_CONSUMED",
        record_class="EGRESS_RESULT_CONSUMED",
    )
    consumer = cycle._cycle_consumer(
        rig, witness=_ZeroCloseWitness(WitnessOrderState.EXPIRED)
    )
    consumer.consume(payload)

    assert _history(rig).refusal is CloseHistoryRefusal.FILL_UNPROVEN
