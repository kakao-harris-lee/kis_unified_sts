"""§4.1 — the send-boundary verify list and its honest disposition partition."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from tos.egressgw import (
    ADMITTING_VERIFY_OUTCOMES,
    DEFERRED_ITEMS,
    FOLDED_VERIFY_ITEMS,
    PROVISIONAL_ITEMS,
    REALIZED_ITEMS,
    SEND_VERIFY_ITEMS,
    ArtifactIntegrityError,
    BrokerApplicability,
    SendVerifyItem,
    VerifyDisposition,
    VerifyItemVerdict,
    VerifyOutcome,
    verify_item_number,
    verify_send_boundary,
)

from ._egressgw_fixtures import happy_context


def _disposition(item: SendVerifyItem) -> VerifyDisposition:
    """The shipped disposition of ``item``."""
    if item in REALIZED_ITEMS:
        return VerifyDisposition.REALIZED_STRUCTURAL
    if item in PROVISIONAL_ITEMS:
        return VerifyDisposition.PROVISIONAL_STAND_IN
    return VerifyDisposition.DEFERRED_APPLICABILITY


def test_the_verify_list_is_every_unfolded_item_exactly_once() -> None:
    """The boundary list is every member that was not folded, with no duplicates."""
    assert len(set(SEND_VERIFY_ITEMS)) == len(SEND_VERIFY_ITEMS)
    assert set(SEND_VERIFY_ITEMS) == set(SendVerifyItem) - FOLDED_VERIFY_ITEMS


def test_a_folded_item_cannot_be_given_a_verdict() -> None:
    """(plan S2-b) A folded item is judged by its earlier stage, never at the boundary."""
    from tos.egressgw.records import _verdict

    for item in FOLDED_VERIFY_ITEMS:
        with pytest.raises(ArtifactIntegrityError, match="plan S2-b fold"):
            _verdict(item, VerifyOutcome.SATISFIED)


def test_the_dispositions_partition_the_list() -> None:
    """(§4.1) Realized ∪ Provisional ∪ Deferred is the whole list, and the three are disjoint."""
    assert set(SEND_VERIFY_ITEMS) == REALIZED_ITEMS | PROVISIONAL_ITEMS | DEFERRED_ITEMS
    assert not (REALIZED_ITEMS & PROVISIONAL_ITEMS)
    assert not (REALIZED_ITEMS & DEFERRED_ITEMS)
    assert not (PROVISIONAL_ITEMS & DEFERRED_ITEMS)


def test_the_deferred_item_is_live_scope() -> None:
    """(§4.1) Live Scope — the one the mesh removal and the S2-b fold left."""
    assert {SendVerifyItem.VALID_LIVE_SCOPE} == DEFERRED_ITEMS


def test_each_disposition_holds_exactly_the_items_it_is_shipped_with() -> None:
    """Which item carries which disposition, by member — not by how many.

    The partition test above proves the three sets tile the list disjointly, which a
    SWAP between two of them satisfies: move
    ``ALLOWED_ACCOUNT_INSTRUMENT_ACTION_AND_MAX_QUANTITY`` into ``REALIZED_ITEMS`` and
    ``VALID_UNUSED_TRANSMISSION_CAPABILITY`` into ``PROVISIONAL_ITEMS`` and the counts
    stay 4/2/1 and every other egressgw test still passes.
    """
    # SAFETY: the disposition is the honesty marker each verify verdict record
    # carries — calling a PROVISIONAL_STAND_IN item REALIZED_STRUCTURAL claims a
    # send was structurally verified when it was only stood in for.
    assert {
        SendVerifyItem.VALID_UNUSED_TRANSMISSION_CAPABILITY,
        SendVerifyItem.ORDER_CONSTRUCTION,
        SendVerifyItem.CURRENTNESS,
        SendVerifyItem.ACTUAL_OUTBOUND_CONFORMANCE,
    } == REALIZED_ITEMS
    assert {
        SendVerifyItem.ALLOWED_ACCOUNT_INSTRUMENT_ACTION_AND_MAX_QUANTITY,
        SendVerifyItem.VENUE_SESSION_ACCOUNT_AND_BROKER_CONSTRAINT_GENERATION,
    } == PROVISIONAL_ITEMS


def test_item_numbers_are_derived_from_the_normative_order() -> None:
    """(§4.1) A number is the RFC's own position, never a re-assigned label."""
    for position, item in enumerate(SEND_VERIFY_ITEMS, start=1):
        assert verify_item_number(item) == position


def test_a_non_member_has_no_verify_item_number() -> None:
    """(fail-closed) An item outside the closed set is not a verify item."""
    with pytest.raises(ArtifactIntegrityError, match="not one of the RFC-002"):
        verify_item_number("NOT_AN_ITEM")  # type: ignore[arg-type]


def test_only_two_outcomes_admit_and_they_are_enumerated_positively() -> None:
    """(§4.2 / §7) The gate is positive membership, never ``is not DENIED``."""
    assert {
        VerifyOutcome.SATISFIED,
        VerifyOutcome.NOT_APPLICABLE,
    } == ADMITTING_VERIFY_OUTCOMES
    assert VerifyOutcome.UNKNOWN not in ADMITTING_VERIFY_OUTCOMES
    assert VerifyOutcome.DENIED not in ADMITTING_VERIFY_OUTCOMES


def test_verify_outcomes_are_not_truthy_testable() -> None:
    """(truthy-sentinel seal) ``if outcome:`` would read DENIED as a pass — so it raises."""
    for outcome in VerifyOutcome:
        with pytest.raises(TypeError, match="not truthy-testable"):
            bool(outcome)
    for applicability in BrokerApplicability:
        with pytest.raises(TypeError, match="not truthy-testable"):
            bool(applicability)


@pytest.mark.parametrize(
    "item",
    sorted(REALIZED_ITEMS | PROVISIONAL_ITEMS),
)
def test_not_applicable_is_unconstructable_outside_the_deferred_mesh(
    item: SendVerifyItem,
) -> None:
    """(§4.2) Only the deferred mesh may be explicitly N/A — the model forbids the rest."""
    with pytest.raises(ValidationError, match="cannot be recorded NOT_APPLICABLE"):
        VerifyItemVerdict(
            item=item,
            disposition=_disposition(item),
            outcome=VerifyOutcome.NOT_APPLICABLE,
        )


def test_a_deferred_item_may_be_not_applicable() -> None:
    """(§4.2, both ways) The recorded positive N/A judgement is constructable where it belongs."""
    verdict = VerifyItemVerdict(
        item=SendVerifyItem.VALID_LIVE_SCOPE,
        disposition=VerifyDisposition.DEFERRED_APPLICABILITY,
        outcome=VerifyOutcome.NOT_APPLICABLE,
    )
    assert verdict.outcome is VerifyOutcome.NOT_APPLICABLE


def test_the_baseline_run_judges_every_item_in_the_normative_order() -> None:
    """(§10.8:761) One judgement per item, in the RFC's order — an unevaluated item is a stop."""
    attempt, context = happy_context()
    verification = verify_send_boundary(attempt=attempt, context=context)
    assert verification.admitted is True
    assert tuple(v.item for v in verification.verdicts) == SEND_VERIFY_ITEMS


def test_the_baseline_run_is_four_satisfied_realize_and_one_not_applicable() -> None:
    """(§4.1 정직 귀결) The honest shape of a synthetic slice run, asserted numerically."""
    attempt, context = happy_context()
    verification = verify_send_boundary(attempt=attempt, context=context)
    by_disposition: dict[VerifyDisposition, list[VerifyOutcome]] = {}
    for verdict in verification.verdicts:
        by_disposition.setdefault(verdict.disposition, []).append(verdict.outcome)
    assert (
        by_disposition[VerifyDisposition.REALIZED_STRUCTURAL]
        == [VerifyOutcome.SATISFIED] * 4
    )
    assert (
        by_disposition[VerifyDisposition.PROVISIONAL_STAND_IN]
        == [VerifyOutcome.SATISFIED] * 2
    )
    assert (
        by_disposition[VerifyDisposition.DEFERRED_APPLICABILITY]
        == [VerifyOutcome.NOT_APPLICABLE] * 1
    )


def test_every_deferred_verdict_records_the_no_broker_reached_justification() -> None:
    """(§4.7 MAJOR-2 정정) The N/A reason is "no broker reached", never "no live arming"."""
    attempt, context = happy_context()
    verification = verify_send_boundary(attempt=attempt, context=context)
    for verdict in verification.verdicts:
        if verdict.disposition is VerifyDisposition.DEFERRED_APPLICABILITY:
            reason = verdict.reason or ""
            assert "no broker route was reached" in reason
            assert "NOT 'no live scope was armed'" in reason
