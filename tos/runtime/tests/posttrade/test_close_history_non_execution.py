"""A close that finished having executed nothing counts as zero (DR-0007 E4 · D1; #1242)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from tos.engine.records import EgressResultPayload
from tos.engine.vocabulary import EgressResultKind
from tos.rcl import CapacityState
from tos_runtime.posttrade.close_history import (
    CloseHistoryRefusal,
    durable_close_history,
)
from tos_runtime.posttrade.close_quantities import (
    ReceiptObservation,
    final_non_execution_zero,
)
from tos_runtime.posttrade.uncertain_send import UNCERTAIN_SEND_LATE_CANDIDATE_KIND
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


@pytest.mark.parametrize(
    ("kind", "witness_state"),
    [
        (EgressResultKind.EXPIRED, WitnessOrderState.EXPIRED),
        (EgressResultKind.CANCEL_ACK, WitnessOrderState.CANCELLED),
    ],
)
def test_a_close_that_executed_nothing_leaves_the_whole_entry_to_close(
    rig: Rig, kind: EgressResultKind, witness_state: WitnessOrderState
) -> None:
    """Without this the released close stays ``FILL_UNPROVEN`` and the next CLOSE is refused"""
    payload = _arrange_non_execution_close(rig, kind)
    consumer = cycle._cycle_consumer(rig, witness=_ZeroCloseWitness(witness_state))

    assert consumer.consume(payload).released is True
    history = _history(rig)

    assert history.proven
    assert history.entry_quantity == cycle._ENTRY_QTY
    assert (history.prior_quantity, history.total_quantity) == (
        Decimal("0"),
        Decimal("0"),
    )


def test_a_rejected_close_is_still_refused(rig: Rig) -> None:
    """A terminal kind no measurement admitted: the proven set, not «nothing filled», decides."""
    payload = _arrange_non_execution_close(rig, EgressResultKind.REJECT)
    consumer = cycle._cycle_consumer(
        rig, witness=_ZeroCloseWitness(WitnessOrderState.CANCELLED)
    )

    assert consumer.consume(payload).released is True
    assert _history(rig).refusal is CloseHistoryRefusal.FILL_UNPROVEN


def test_a_close_the_late_candidate_watch_named_is_still_refused(rig: Rig) -> None:
    """A broker row the released send could own: its zero is not the scope's zero (#1164)."""
    payload = _arrange_non_execution_close(rig, EgressResultKind.CANCEL_ACK)
    consumer = cycle._cycle_consumer(
        rig, witness=_ZeroCloseWitness(WitnessOrderState.CANCELLED)
    )
    assert consumer.consume(payload).released is True
    rig.evidence_store.append(
        {"attempt_id": cycle._CLOSE_ATTEMPT},
        kind=UNCERTAIN_SEND_LATE_CANDIDATE_KIND,
        record_class=UNCERTAIN_SEND_LATE_CANDIDATE_KIND,
    )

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


def _receipt(
    kind: str,
    *,
    filled: Decimal | None = None,
    non_execution_proof: bool = True,
    partial_proof: bool = False,
) -> ReceiptObservation:
    return ReceiptObservation(
        attempt_id=cycle._CLOSE_ATTEMPT,
        account=cycle._ACCOUNT,
        instrument=cycle._INSTRUMENT,
        egress_result_kind=kind,
        filled_quantity=filled,
        remaining_quantity=None if filled is None else Decimal("6"),
        finality_proof_recorded=False,
        partial_fill_proof_recorded=partial_proof,
        partial_fill_obligation_quantity=None if not partial_proof else filled,
        non_execution_proof_recorded=non_execution_proof,
    )


def _zero(rows: tuple[ReceiptObservation, ...]) -> bool:
    return final_non_execution_zero(
        rows,
        attempt_id=cycle._CLOSE_ATTEMPT,
        account=cycle._ACCOUNT,
        instrument=cycle._INSTRUMENT,
    )


def test_the_proven_zero_predicate_needs_both_of_its_guards() -> None:
    """#1379: isolates the two guards the integrated refusal tests cannot distinguish."""
    expired = _receipt(EgressResultKind.EXPIRED.value)
    assert _zero((expired,)) is True

    partial = _receipt(
        EgressResultKind.PARTIAL_FILL.value, filled=Decimal("4"), partial_proof=True
    )
    assert _zero((partial, expired)) is False, "a partial fill left a position (#1244)"

    assert (
        _zero((_receipt(EgressResultKind.EXPIRED.value, non_execution_proof=False),))
        is False
    ), "the receipt's silence is not a proven zero"
