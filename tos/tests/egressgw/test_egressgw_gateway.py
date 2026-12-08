"""§4-§6 — the Broker Egress Gateway end to end: steps 15-19, fail-closed, and at-most-one."""

from __future__ import annotations

import inspect
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from tos.brokeradapter import SyntheticFillPolicy, SyntheticPaperTransport
from tos.brokercap import (
    AssetScope,
    AuthorizationClass,
    BrokerEnvironment,
    CapabilityTuple,
    EconomicEffect,
    OperationClass,
)
from tos.egress import ClaimObservation, RestrictiveLatchState
from tos.egressgw import (
    AllFalseGatewayAuthority,
    BrokerApplicability,
    BrokerEgressGateway,
    CandidateConstruction,
    GatewayEvidenceRecord,
    RecordingGatewayEvidenceSink,
    SendAttemptLedger,
    SendBoundaryContext,
    SendHaltReason,
    SendVerifyItem,
    VerifyOutcome,
    build_order_conformance_proof,
    outbound_binding_mismatch,
    seal_matches_outbound,
    send_boundary_context,
    verify_send_boundary,
)
from tos.egressgw.construction import candidate_command_verdict
from tos.engine import (
    AttemptRequest,
    CommitmentStep,
    EgressResultKind,
    EgressResultPayload,
    InstrumentKey,
    StageOutcome,
)
from tos.ioc import ConformanceResult
from tos.ordering import OrderingEvent

from ..brokercap._brokercap_strategies import issue_profile, live_scope, profile_key
from ._egressgw_fixtures import (
    CAPABILITY_NONCE,
    LOT_SIZE,
    PRINCIPAL,
    REQUEST_DIGEST,
    SCHEME,
    RaisingTransport,
    WrongAttemptTransport,
    attempt_request,
    build_gateway,
    construction,
    declared_transport,
    egress_request,
    full_fill_transport,
    happy_context,
    ordering,
    quorum_certificate,
)


class _OrderWitnessTransport:
    """A transport that snapshots the evidence sink at the moment it is called."""

    def __init__(self, sink: RecordingGatewayEvidenceSink) -> None:
        self._sink = sink
        self.kinds_at_call: tuple[str, ...] = ()
        self.calls = 0

    def send_once(
        self,
        attempt: AttemptRequest,
        *,
        instrument_key: InstrumentKey,
        reference: OrderingEvent = OrderingEvent(),
        **_: Any,
    ) -> EgressResultPayload:
        """Record what had already been written before the first byte."""
        self.calls += 1
        self.kinds_at_call = self._sink.kinds
        return EgressResultPayload(
            instrument_key=instrument_key,
            attempt_id=attempt.attempt_id,
            kind=EgressResultKind.ACK,
            reference=reference,
        )


def test_the_baseline_send_is_accepted_and_records_every_step_in_order() -> None:
    """(§1.3 / §4.6) verify → SEND_SEALED → SEND_STARTED → POTENTIALLY_LIVE → transport → evidence."""
    attempt, context = happy_context()
    gateway, sink = build_gateway(attempt=attempt, context=context)
    handoff = gateway(attempt)
    assert handoff.accepted_for_transmission is True
    assert handoff.handoff_reference == attempt.attempt_id
    non_item_kinds = tuple(kind for kind in sink.kinds if kind != "VERIFY_ITEM")
    assert non_item_kinds == (
        "SEND_SEALED",
        "SEND_STARTED",
        "POTENTIALLY_LIVE_OBSERVED",
        "NETWORK_CALL_ENTERED",
        "EGRESS_RESULT_RECORDED",
    )
    assert sink.kinds[:7] == ("VERIFY_ITEM",) * 7


def test_the_baseline_send_records_the_commitment_step_sequence_exactly() -> None:
    """(Phase 3 wave 3 KW3-GW) The stamped CommitmentStep sequence is exactly [15,15,16,17,18,19]."""
    attempt, context = happy_context()
    gateway, sink = build_gateway(attempt=attempt, context=context)
    assert gateway(attempt).accepted_for_transmission is True

    collapsed: list[CommitmentStep] = []
    previous_kind: str | None = None
    for record in sink.records:
        assert record.step is not None, f"{record.kind} was never stamped with a step"
        if record.kind == "VERIFY_ITEM" and previous_kind == "VERIFY_ITEM":
            previous_kind = record.kind
            continue
        collapsed.append(record.step)
        previous_kind = record.kind

    assert collapsed == [
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_STARTED_DURABLE,
        CommitmentStep.POTENTIALLY_LIVE_TRANSITION,
        CommitmentStep.NETWORK_CALL,
        CommitmentStep.EVIDENCE_RECORD,
    ]


def test_mutation_swapping_two_record_kinds_makes_the_step_sequence_assertion_red() -> (
    None
):
    """(Phase 3 wave 3 KW3-GW mutation) Swapping two records' emission order goes red."""

    class _SwappingSink:
        def __init__(self) -> None:
            self._delegate = RecordingGatewayEvidenceSink()
            self._held: GatewayEvidenceRecord | None = None

        def record(self, record: GatewayEvidenceRecord) -> None:
            if record.kind == "POTENTIALLY_LIVE_OBSERVED":
                self._held = record
                return
            if record.kind == "NETWORK_CALL_ENTERED" and self._held is not None:
                self._delegate.record(record)
                self._delegate.record(self._held)
                self._held = None
                return
            self._delegate.record(record)

        @property
        def records(self) -> tuple[GatewayEvidenceRecord, ...]:
            return self._delegate.records

    attempt, context = happy_context()
    sink = _SwappingSink()
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context},
        transport=full_fill_transport(),
        sink=sink,
    )
    assert gateway(attempt).accepted_for_transmission is True

    collapsed: list[CommitmentStep] = []
    previous_kind: str | None = None
    for record in sink.records:
        if record.kind == "VERIFY_ITEM" and previous_kind == "VERIFY_ITEM":
            previous_kind = record.kind
            continue
        assert record.step is not None
        collapsed.append(record.step)
        previous_kind = record.kind

    expected = [
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_STARTED_DURABLE,
        CommitmentStep.POTENTIALLY_LIVE_TRANSITION,
        CommitmentStep.NETWORK_CALL,
        CommitmentStep.EVIDENCE_RECORD,
    ]
    assert collapsed != expected, "the swap must be observable — this is the RED proof"
    assert collapsed == [
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_STARTED_DURABLE,
        CommitmentStep.NETWORK_CALL,
        CommitmentStep.POTENTIALLY_LIVE_TRANSITION,
        CommitmentStep.EVIDENCE_RECORD,
    ]


def test_mutation_dropping_the_step_18_record_makes_the_step_sequence_assertion_red() -> (
    None
):
    """(Phase 3 wave 3 KW3-GW mutation) A sink that silently drops ``NETWORK_CALL_ENTERED``"""

    class _DroppingSink:
        def __init__(self) -> None:
            self._delegate = RecordingGatewayEvidenceSink()

        def record(self, record: GatewayEvidenceRecord) -> None:
            if record.kind == "NETWORK_CALL_ENTERED":
                return
            self._delegate.record(record)

        @property
        def records(self) -> tuple[GatewayEvidenceRecord, ...]:
            return self._delegate.records

    attempt, context = happy_context()
    sink = _DroppingSink()
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context},
        transport=full_fill_transport(),
        sink=sink,
    )
    assert gateway(attempt).accepted_for_transmission is True

    collapsed: list[CommitmentStep] = []
    previous_kind: str | None = None
    for record in sink.records:
        if record.kind == "VERIFY_ITEM" and previous_kind == "VERIFY_ITEM":
            previous_kind = record.kind
            continue
        assert record.step is not None
        collapsed.append(record.step)
        previous_kind = record.kind

    full_expected = [
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_BOUNDARY_VERIFICATION,
        CommitmentStep.SEND_STARTED_DURABLE,
        CommitmentStep.POTENTIALLY_LIVE_TRANSITION,
        CommitmentStep.NETWORK_CALL,
        CommitmentStep.EVIDENCE_RECORD,
    ]
    assert (
        collapsed != full_expected
    ), "the drop must be observable — this is the RED proof"
    assert len(collapsed) == len(full_expected) - 1
    assert CommitmentStep.NETWORK_CALL not in collapsed


def test_each_failure_path_stamps_the_step_where_it_actually_failed() -> None:
    """(Phase 3 wave 3 KW3-GW) Every ``SEND_REFUSED`` record's step matches its own halt site —"""
    attempt_a, _ = happy_context()
    sink_a = RecordingGatewayEvidenceSink()
    gateway_a = BrokerEgressGateway(
        contexts={}, transport=full_fill_transport(), sink=sink_a
    )
    gateway_a(attempt_a)
    assert sink_a.records[-1].halt_reason is SendHaltReason.CONTEXT_MISSING
    assert sink_a.records[-1].step is CommitmentStep.SEND_BOUNDARY_VERIFICATION

    attempt_b, context_b = happy_context()
    gateway_b, sink_b = build_gateway(
        attempt=attempt_b, context=context_b, transport=full_fill_transport()
    )
    assert gateway_b(attempt_b).accepted_for_transmission is True
    gateway_b(attempt_b)
    assert sink_b.records[-1].halt_reason is SendHaltReason.ATTEMPT_ALREADY_CONSUMED
    assert sink_b.records[-1].step is CommitmentStep.SEND_STARTED_DURABLE

    attempt_c, context_c = happy_context(transmission_capability=None)
    gateway_c, sink_c = build_gateway(attempt=attempt_c, context=context_c)
    gateway_c(attempt_c)
    assert sink_c.records[-1].halt_reason is SendHaltReason.VERIFY_ITEM_UNKNOWN
    assert sink_c.records[-1].step is CommitmentStep.SEND_BOUNDARY_VERIFICATION

    attempt_d, context_d = happy_context(outbound_quantity=Decimal("999"))
    gateway_d, sink_d = build_gateway(
        attempt=attempt_d, context=context_d, transport=full_fill_transport()
    )
    gateway_d(attempt_d)
    assert (
        sink_d.records[-1].halt_reason
        is SendHaltReason.OUTBOUND_NOT_BOUND_TO_CONSTRUCTION
    )
    assert sink_d.records[-1].step is CommitmentStep.SEND_BOUNDARY_VERIFICATION

    attempt_e, context_e = happy_context(principal="someone-else")
    gateway_e, sink_e = build_gateway(attempt=attempt_e, context=context_e)
    gateway_e(attempt_e)
    assert sink_e.records[-1].halt_reason is SendHaltReason.SEND_SEAL_UNCONSTRUCTABLE
    assert sink_e.records[-1].step is CommitmentStep.SEND_BOUNDARY_VERIFICATION

    attempt_f, context_f = happy_context()
    ledger_f = SendAttemptLedger()
    assert ledger_f.claim(
        attempt_id="other-attempt",
        capability_nonce=context_f.capability_nonce,
        action_flow_permit_nonce=context_f.action_flow_permit_nonce,
        principal=context_f.principal,
        request_digest=context_f.request_digest,
    )
    sink_f = RecordingGatewayEvidenceSink()
    gateway_f = BrokerEgressGateway(
        contexts={attempt_f.attempt_id: context_f},
        transport=full_fill_transport(),
        sink=sink_f,
        ledger=ledger_f,
    )
    gateway_f(attempt_f)
    assert sink_f.records[-1].halt_reason is SendHaltReason.SINGLE_USE_CLAIM_REFUSED
    assert sink_f.records[-1].step is CommitmentStep.SEND_STARTED_DURABLE

    attempt_g, context_g = happy_context()
    sink_g = RecordingGatewayEvidenceSink()
    gateway_g = BrokerEgressGateway(
        contexts={attempt_g.attempt_id: context_g}, transport=None, sink=sink_g
    )
    gateway_g(attempt_g)
    assert sink_g.records[-1].halt_reason is SendHaltReason.TRANSPORT_UNAVAILABLE
    assert sink_g.records[-1].step is CommitmentStep.NETWORK_CALL

    attempt_h, context_h = happy_context()
    sink_h = RecordingGatewayEvidenceSink()
    gateway_h = BrokerEgressGateway(
        contexts={attempt_h.attempt_id: context_h},
        transport=RaisingTransport(),
        sink=sink_h,
    )
    gateway_h(attempt_h)
    assert sink_h.records[-1].halt_reason is SendHaltReason.TRANSPORT_RAISED
    assert sink_h.records[-1].step is CommitmentStep.NETWORK_CALL

    attempt_i, context_i = happy_context()
    sink_i = RecordingGatewayEvidenceSink()
    gateway_i = BrokerEgressGateway(
        contexts={attempt_i.attempt_id: context_i},
        transport=WrongAttemptTransport(),
        sink=sink_i,
    )
    gateway_i(attempt_i)
    assert (
        sink_i.records[-1].halt_reason
        is SendHaltReason.RESULT_ATTEMPT_IDENTITY_MISMATCH
    )
    assert sink_i.records[-1].step is CommitmentStep.EVIDENCE_RECORD


def _non_item_kinds(sink: RecordingGatewayEvidenceSink) -> tuple[str, ...]:
    return tuple(kind for kind in sink.kinds if kind != "VERIFY_ITEM")


def test_an_absent_transport_records_the_halt_sequence_exactly() -> None:
    """The whole record sequence, not only its last row: an absent transport is refused AFTER"""
    attempt, context = happy_context()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context}, transport=None, sink=sink
    )
    assert gateway(attempt).accepted_for_transmission is None

    assert _non_item_kinds(sink) == (
        "SEND_SEALED",
        "SEND_STARTED",
        "POTENTIALLY_LIVE_OBSERVED",
        "SEND_REFUSED",
    )
    assert sink.kinds[:7] == ("VERIFY_ITEM",) * 7
    assert sink.records[-1].halt_reason is SendHaltReason.TRANSPORT_UNAVAILABLE
    assert sink.records[-1].step is CommitmentStep.NETWORK_CALL


def test_a_raising_transport_records_the_halt_sequence_exactly() -> None:
    """The same sequence plus ``NETWORK_CALL_ENTERED``: the call was entered before it failed,"""
    attempt, context = happy_context()
    sink = RecordingGatewayEvidenceSink()
    transport = RaisingTransport()
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context}, transport=transport, sink=sink
    )
    assert gateway(attempt).accepted_for_transmission is None
    assert transport.calls == 1

    assert _non_item_kinds(sink) == (
        "SEND_SEALED",
        "SEND_STARTED",
        "POTENTIALLY_LIVE_OBSERVED",
        "NETWORK_CALL_ENTERED",
        "SEND_REFUSED",
    )
    assert sink.kinds[:7] == ("VERIFY_ITEM",) * 7
    assert sink.records[-1].halt_reason is SendHaltReason.TRANSPORT_RAISED
    assert sink.records[-1].step is CommitmentStep.NETWORK_CALL


_MOCK_SEND_TUPLE = CapabilityTuple(
    environment=BrokerEnvironment.BROKER_SIMULATION,
    operation_class=OperationClass.ORDER_SEND,
    economic_effect=EconomicEffect.BROKER_RESOURCE_ONLY,
    asset_scope=AssetScope.STOCK,
    authorization_class=AuthorizationClass.MOCK_ORDER,
)
_SIM_PROFILE = issue_profile(
    profile_key=profile_key(environment="SIM", instrument_class="EQ"),
    live_scope=live_scope(mode="NON_LIVE", action_classes=()),
    environment_class=BrokerEnvironment.BROKER_SIMULATION,
)


def _unresolved_applicability_context() -> tuple[AttemptRequest, SendBoundaryContext]:
    """Every verify item admits, yet the transport declared no nature at all."""
    return happy_context(
        transport_nature=None,
        live_scope_valid=True,
        capability_tuples=(_MOCK_SEND_TUPLE,),
        broker_capability_profile=_SIM_PROFILE,
    )


def test_an_unresolved_broker_applicability_halts_even_with_every_item_admitting() -> (
    None
):
    """``BROKER_APPLICABILITY_UNRESOLVED`` is reachable through the public call, not only"""
    attempt, context = _unresolved_applicability_context()
    verification = verify_send_boundary(attempt=attempt, context=context)

    assert verification.applicability is BrokerApplicability.UNKNOWN
    assert [verdict.outcome for verdict in verification.verdicts] == [
        VerifyOutcome.SATISFIED
    ] * len(verification.verdicts)
    assert verification.admitted is not True
    assert verification.halt_reason is SendHaltReason.BROKER_APPLICABILITY_UNRESOLVED
    assert verification.halt_item is None


def test_the_unresolved_applicability_halt_is_what_the_gateway_records() -> None:
    """The same halt through ``BrokerEgressGateway.__call__``: nothing is sealed, nothing is"""
    attempt, context = _unresolved_applicability_context()
    gateway, sink = build_gateway(attempt=attempt, context=context)

    assert gateway(attempt).accepted_for_transmission is None

    assert _non_item_kinds(sink) == ("SEND_REFUSED",)
    assert sink.records[-1].halt_reason is (
        SendHaltReason.BROKER_APPLICABILITY_UNRESOLVED
    )
    assert sink.records[-1].step is CommitmentStep.SEND_BOUNDARY_VERIFICATION
    assert sink.records[-1].item is None


def test_send_started_is_written_before_the_first_byte() -> None:
    """(RFC-005 §12:360 / ADR-002-002 §11.4:606) The claim / SEND_STARTED / first-byte order."""
    attempt, context = happy_context()
    sink = RecordingGatewayEvidenceSink()
    transport = _OrderWitnessTransport(sink)
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context}, transport=transport, sink=sink
    )
    assert gateway(attempt).accepted_for_transmission is True
    assert transport.calls == 1
    assert "SEND_SEALED" in transport.kinds_at_call
    assert "SEND_STARTED" in transport.kinds_at_call
    assert "EGRESS_RESULT_RECORDED" not in transport.kinds_at_call


def test_the_authorized_coordinates_cross_the_seam_as_opaque_ordered_scalars() -> None:
    """(RFC-002 §10.8:739) Broker-specific interpretation stays behind the adapter boundary."""
    attempt, context = happy_context()
    transport = full_fill_transport()
    gateway, _ = build_gateway(attempt=attempt, context=context, transport=transport)
    gateway(attempt)
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert context.authorized_coordinates is not None
    assert request.coordinate("account") == context.authorized_coordinates.account
    assert request.coordinate("environment") == "non-live-test"
    assert [name for name, _ in request.coordinates] == [
        "endpoint",
        "account",
        "environment",
        "action",
        "method",
        "route_identity",
        "credential_generation",
        "broker_session_generation",
        "egress_generation",
        "active_principal",
    ]


def test_every_gateway_record_carries_the_all_false_authority_block() -> None:
    """(§4 / ADR-002-013 §4.3) A gateway verdict is verified data, never permission."""
    attempt, context = happy_context()
    gateway, sink = build_gateway(attempt=attempt, context=context)
    gateway(attempt)
    for record in sink.records:
        effect = record.authority_effect
        for name in type(effect).model_fields:
            assert getattr(effect, name) is False
    with pytest.raises(ValidationError, match="must be false"):
        AllFalseGatewayAuthority(approves=True)


def test_the_gateway_authority_block_makes_no_transmits_claim() -> None:
    """(§0.4 E5 honesty) The boundary that delegates step 18 does not claim "does not transmit"."""
    assert "transmits" not in AllFalseGatewayAuthority.model_fields


_CASES: list[tuple[str, SendVerifyItem, dict[str, Any]]] = [
    (
        "no capability",
        SendVerifyItem.VALID_UNUSED_TRANSMISSION_CAPABILITY,
        {"transmission_capability": None},
    ),
    (
        "replayed capability nonce",
        SendVerifyItem.VALID_UNUSED_TRANSMISSION_CAPABILITY,
        {
            "prior_claims": (
                ClaimObservation(
                    nonce=CAPABILITY_NONCE,
                    principal=PRINCIPAL,
                    request_digest=REQUEST_DIGEST,
                ),
            )
        },
    ),
    (
        "allowance withheld",
        SendVerifyItem.ALLOWED_ACCOUNT_INSTRUMENT_ACTION_AND_MAX_QUANTITY,
        {"account_instrument_action_allowed": False},
    ),
    (
        "max quantity allowance withheld",
        SendVerifyItem.ALLOWED_ACCOUNT_INSTRUMENT_ACTION_AND_MAX_QUANTITY,
        {"max_quantity_within_allowance": None},
    ),
    (
        "stale broker constraint generation",
        SendVerifyItem.VENUE_SESSION_ACCOUNT_AND_BROKER_CONSTRAINT_GENERATION,
        {"broker_constraint_generation_current": None},
    ),
    (
        "stale venue facts",
        SendVerifyItem.VENUE_SESSION_ACCOUNT_AND_BROKER_CONSTRAINT_GENERATION,
        {"session_facts_current": False},
    ),
    ("no construction", SendVerifyItem.ORDER_CONSTRUCTION, {"construction": None}),
    (
        "unfenced conformance proof",
        SendVerifyItem.ORDER_CONSTRUCTION,
        {"conformance_proof": None},
    ),
    (
        "restrictive latch is denied",
        SendVerifyItem.CURRENTNESS,
        {"restrictive_latch_state": RestrictiveLatchState.DENY_LATCHED},
    ),
    (
        "unknown latch state is latched",
        SendVerifyItem.CURRENTNESS,
        {"restrictive_latch_state": None},
    ),
    (
        "no currentness proof",
        SendVerifyItem.CURRENTNESS,
        {"egress_currentness_proof": None},
    ),
    (
        "no currentness result",
        SendVerifyItem.CURRENTNESS,
        {"egress_currentness_result": None},
    ),
    (
        "outbound digest substituted",
        SendVerifyItem.ACTUAL_OUTBOUND_CONFORMANCE,
        {"capsule_egress_request_digest": "tampered-digest"},
    ),
    (
        "outbound coordinates substituted",
        SendVerifyItem.ACTUAL_OUTBOUND_CONFORMANCE,
        {"authorized_coordinates": None},
    ),
]


@pytest.mark.parametrize(
    ("label", "item", "override"),
    [(label, item, override) for label, item, override in _CASES],
    ids=[label for label, _, _ in _CASES],
)
def test_one_restrictive_fact_stops_the_send_at_that_item(
    label: str, item: SendVerifyItem, override: dict[str, Any]
) -> None:
    """(§4.2 / §10.8:761) Any missing, stale, conflicting, or unverifiable fact is a rejection."""
    del label
    attempt, context = happy_context(**override)
    transport = full_fill_transport()
    gateway, sink = build_gateway(attempt=attempt, context=context, transport=transport)
    handoff = gateway(attempt)
    assert handoff.accepted_for_transmission is None
    assert transport.requests == ()
    refusal = sink.records[-1]
    assert refusal.kind == "SEND_REFUSED"
    assert refusal.item is item
    assert refusal.halt_reason in {
        SendHaltReason.VERIFY_ITEM_DENIED,
        SendHaltReason.VERIFY_ITEM_UNKNOWN,
    }
    assert (refusal.detail or "").strip(), "a restrictive stop must record its reason"


_FOLDED_OVERRIDES: list[tuple[str, dict[str, Any]]] = [
    ("attempt identity mismatch", {"reservation_attempt_id": "attempt-other"}),
    ("stale commitment epoch", {"commitment_epoch_current": None}),
    ("non-admitting session phase", {"observed_session_phase": "AUCTION"}),
    ("no venue decision", {"venue_decision": None}),
    ("no approval consumption", {"approval_consumed_for_this_intent": None}),
    ("action flow commitment stale", {"action_flow_commitment_current": None}),
]


@pytest.mark.parametrize(
    "override",
    [override for _, override in _FOLDED_OVERRIDES],
    ids=[label for label, _ in _FOLDED_OVERRIDES],
)
def test_a_folded_items_input_is_no_longer_judged_at_the_boundary(
    override: dict[str, Any],
) -> None:
    """(plan S2-b) The fold is deliberate: the earlier stage owns this input now."""
    attempt, context = happy_context(**override)
    gateway, _ = build_gateway(attempt=attempt, context=context)
    assert gateway(attempt).accepted_for_transmission is True


def test_the_deferred_mesh_stops_a_broker_reaching_send_before_any_transport_call() -> (
    None
):
    """(§4.2 MAJOR-2) The mesh is required for a broker-reaching send and denies it."""
    from ._egressgw_fixtures import synthetic_nature

    attempt, context = happy_context(
        transport_nature=synthetic_nature(reaches_broker=True, route_bearing=True)
    )
    transport = full_fill_transport()
    gateway, sink = build_gateway(attempt=attempt, context=context, transport=transport)
    assert gateway(attempt).accepted_for_transmission is None
    assert transport.requests == ()
    assert sink.records[-1].item is SendVerifyItem.VALID_LIVE_SCOPE


def test_a_missing_context_is_a_stop_never_a_skip() -> None:
    """(§10.8:761) Without the verify list's facts there is nothing to verify against."""
    attempt, context = happy_context()
    transport = full_fill_transport()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(contexts={}, transport=transport, sink=sink)
    assert gateway(attempt).accepted_for_transmission is None
    assert transport.requests == ()
    assert sink.records[-1].halt_reason is SendHaltReason.CONTEXT_MISSING
    del context


def test_a_context_without_a_scope_is_a_stop() -> None:
    """(§10.8:761) The send's scope is a required fact."""
    attempt, context = happy_context(instrument_key=None)
    gateway, sink = build_gateway(attempt=attempt, context=context)
    assert gateway(attempt).accepted_for_transmission is None
    assert sink.records[-1].halt_reason is SendHaltReason.CONTEXT_MISSING


def test_an_absent_transport_is_a_stop_never_a_skip() -> None:
    """(design #34 §4.2) A missing send boundary is not a licence to skip it."""
    attempt, context = happy_context()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context}, transport=None, sink=sink
    )
    assert gateway(attempt).accepted_for_transmission is None
    assert sink.records[-1].halt_reason is SendHaltReason.TRANSPORT_UNAVAILABLE


def _forged(**override: Any):
    """Run the gateway over the baseline with one forged outbound binding."""
    attempt, context = happy_context(**override)
    transport = full_fill_transport()
    gateway, sink = build_gateway(attempt=attempt, context=context, transport=transport)
    handoff = gateway(attempt)
    return handoff, transport, sink, gateway


def test_a_forged_outbound_quantity_never_reaches_the_transport() -> None:
    """(MINOR-2 / EGRESS-INV-004:155-157) The seam quantity must be the derived quantity."""
    handoff, transport, sink, _ = _forged(outbound_quantity=Decimal("999"))
    assert handoff.accepted_for_transmission is None
    assert transport.requests == ()
    assert (
        sink.records[-1].halt_reason
        is SendHaltReason.OUTBOUND_NOT_BOUND_TO_CONSTRUCTION
    )
    assert "is not the derived quantity" in (sink.records[-1].detail or "")


def test_a_forged_outbound_price_never_reaches_the_transport() -> None:
    """(MINOR-2) The seam price must be the derived price."""
    handoff, transport, sink, _ = _forged(outbound_price=Decimal("1"))
    assert handoff.accepted_for_transmission is None
    assert transport.requests == ()
    assert (
        sink.records[-1].halt_reason
        is SendHaltReason.OUTBOUND_NOT_BOUND_TO_CONSTRUCTION
    )


def test_an_absent_outbound_scalar_is_a_stop_never_a_pass_through() -> None:
    """(MINOR-2 fail-closed) ``None`` is an unbound scalar, not "no opinion"."""
    for override in ({"outbound_quantity": None}, {"outbound_price": None}):
        handoff, transport, sink, _ = _forged(**override)
        assert handoff.accepted_for_transmission is None
        assert transport.requests == ()
        assert (
            sink.records[-1].halt_reason
            is SendHaltReason.OUTBOUND_NOT_BOUND_TO_CONSTRUCTION
        )


def test_a_forged_outbound_side_never_reaches_the_transport() -> None:
    """(ADR-002-020 §11:301) A route default may not silently flip the declared side."""
    handoff, transport, sink, _ = _forged(outbound_side="SELL")
    assert handoff.accepted_for_transmission is None
    assert transport.requests == ()
    assert "is not the side the command declares" in (sink.records[-1].detail or "")


def test_an_absent_outbound_side_is_a_stop() -> None:
    """(ADR-002-020 §11:301) An undeclared side cannot authorize a side."""
    handoff, transport, sink, _ = _forged(outbound_side=None)
    assert handoff.accepted_for_transmission is None
    assert transport.requests == ()
    assert (
        sink.records[-1].halt_reason
        is SendHaltReason.OUTBOUND_NOT_BOUND_TO_CONSTRUCTION
    )


def test_an_outbound_request_for_another_command_is_refused() -> None:
    """(MINOR-2 / EGRESS-INV-004) Item 17 stays satisfied yet the request is for another command."""
    attempt, context = happy_context(
        egress_request=egress_request("some-other-command-digest"),
        quorum_commit_certificate=quorum_certificate("some-other-command-digest"),
    )
    verification = verify_send_boundary(attempt=attempt, context=context)
    assert verification.admitted is True, "item 17 must still pass — that is the point"
    transport = full_fill_transport()
    gateway, sink = build_gateway(attempt=attempt, context=context, transport=transport)
    assert gateway(attempt).accepted_for_transmission is None
    assert transport.requests == ()
    assert (
        sink.records[-1].halt_reason
        is SendHaltReason.OUTBOUND_NOT_BOUND_TO_CONSTRUCTION
    )
    assert "different command digest" in (sink.records[-1].detail or "")


def test_a_binding_failure_burns_no_capability_or_permit() -> None:
    """(MINOR-2 placement) The check runs before the step-16 claim, so no nonce is consumed."""
    _, _, _, gateway = _forged(outbound_quantity=Decimal("999"))
    assert gateway.ledger.claims == ()
    assert gateway.ledger.attempt_consumed(gateway.verifications[0].attempt_id) is False


def test_the_binding_predicate_accepts_the_consistent_baseline() -> None:
    """(both ways) A correctly wired context reports no mismatch — the check is not a blanket."""
    _, context = happy_context()
    assert outbound_binding_mismatch(context) is None


def test_a_diverging_claim_and_active_principal_halts_as_seal_unconstructable() -> None:
    """(design §1.1 A2) A gap no verify item or the binding check closes — the seal does."""
    attempt, context = happy_context(principal="someone-else")
    gateway, sink = build_gateway(attempt=attempt, context=context)

    handoff = gateway(attempt)

    assert handoff.accepted_for_transmission is None
    assert gateway.ledger.claims == ()
    assert gateway.ledger.attempt_consumed(attempt.attempt_id) is False
    assert "SEND_SEALED" not in sink.kinds
    assert "SEND_STARTED" not in sink.kinds
    assert sink.records[-1].halt_reason is SendHaltReason.SEND_SEAL_UNCONSTRUCTABLE


def test_send_sealed_carries_the_full_seal_and_send_started_carries_only_its_digest() -> (
    None
):
    """(design §1.2) ``SEND_SEALED`` carries the whole seal; ``SEND_STARTED`` only its digest."""
    attempt, context = happy_context()
    gateway, sink = build_gateway(attempt=attempt, context=context)

    assert gateway(attempt).accepted_for_transmission is True

    (sealed_record,) = [r for r in sink.records if r.kind == "SEND_SEALED"]
    (started_record,) = [r for r in sink.records if r.kind == "SEND_STARTED"]
    (result_record,) = [r for r in sink.records if r.kind == "EGRESS_RESULT_RECORDED"]

    assert sealed_record.send_seal is not None
    seal = sealed_record.send_seal
    assert sealed_record.send_seal_digest is None
    assert started_record.send_seal is None
    assert started_record.send_seal_digest == seal.seal_digest
    assert result_record.send_seal_digest == seal.seal_digest


def test_the_claim_is_sourced_from_the_seal_via_claim_request_digest() -> None:
    """(design §1.2; independent review finding #3) The step-16 claim binds"""
    attempt, context = happy_context()
    assert context.request_digest == REQUEST_DIGEST
    gateway, sink = build_gateway(attempt=attempt, context=context)

    assert gateway(attempt).accepted_for_transmission is True

    (sealed_record,) = [r for r in sink.records if r.kind == "SEND_SEALED"]
    seal = sealed_record.send_seal
    assert seal is not None
    assert seal.claim_request_digest == REQUEST_DIGEST
    capability_claim, permit_claim = gateway.ledger.claims
    assert capability_claim.request_digest == seal.claim_request_digest
    assert permit_claim.request_digest == seal.claim_request_digest
    assert capability_claim.request_digest == context.request_digest
    assert seal.request_bytes_digest != seal.claim_request_digest


def test_transport_arguments_equal_the_seal_via_seal_matches_outbound() -> None:
    """(design §1.4 "유일 원천") The exact values ``send_once`` received are the seal's own."""
    attempt, context = happy_context()
    transport = full_fill_transport()
    gateway, sink = build_gateway(attempt=attempt, context=context, transport=transport)

    assert gateway(attempt).accepted_for_transmission is True

    (request,) = transport.requests
    (sealed_record,) = [r for r in sink.records if r.kind == "SEND_SEALED"]
    seal = sealed_record.send_seal
    assert seal is not None
    assert transport.requests[-1].seal_digest == seal.seal_digest
    assert (
        seal_matches_outbound(
            seal,
            coordinates=request.coordinates,
            quantity=request.quantity,
            price=request.price,
            side=request.side,
            instrument_key=request.instrument_key,
            attempt_id=request.attempt.attempt_id,
            seal_digest=request.seal_digest,
        )
        is True
    )


def test_mk2_a_resolver_asked_twice_never_leaks_its_second_answer_into_the_transport_call() -> (
    None
):
    """(mutation M-K2) The seal is built once, from one resolution; a later, differently-valued"""
    attempt, context = happy_context()
    calls = {"n": 0}

    def _resolver(_: AttemptRequest) -> SendBoundaryContext:
        calls["n"] += 1
        if calls["n"] == 1:
            return context
        _, fresh = happy_context(outbound_quantity=Decimal("40"))
        return fresh

    transport = full_fill_transport()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(contexts=_resolver, transport=transport, sink=sink)

    handoff = gateway(attempt)

    assert handoff.accepted_for_transmission is True
    assert calls["n"] == 1
    (request,) = transport.requests
    assert request.quantity == context.outbound_quantity
    assert request.quantity != Decimal("40")


def test_mk1_send_once_reads_only_seal_attributes_never_context_again() -> None:
    """(mutation M-K1, structural pin) ``send_once``'s arguments never read ANY ``context.*``"""
    import ast
    import textwrap

    call_source = textwrap.dedent(inspect.getsource(BrokerEgressGateway.__call__))
    seal_and_claim_source = textwrap.dedent(
        inspect.getsource(BrokerEgressGateway._seal_and_claim)
    )

    def _bound_names(value: ast.expr | None) -> list[str]:
        """Bare names a binding target would receive: the value itself if it's a bare"""
        if value is None:
            return []
        if isinstance(value, ast.Name):
            return [value.id]
        if isinstance(value, (ast.Tuple, ast.List)):
            return [elt.id for elt in value.elts if isinstance(elt, ast.Name)]
        return []

    for source, label in (
        (call_source, "__call__"),
        (seal_and_claim_source, "_seal_and_claim"),
    ):
        alias_offenders = [
            ast.dump(node)
            for node in ast.walk(ast.parse(source))
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
            and "context" in _bound_names(node.value)
        ]
        assert alias_offenders == [], (
            f"{label} aliases the bare name 'context' via assignment, annotated assignment, "
            f"walrus, or tuple-unpacking ({alias_offenders}) — an alias is exactly the "
            "substitution surface a direct-attribute-only scan misses (mutation M1b/M1e/M1f, "
            "independent review finding #4 and its re-review residual R1)"
        )

    sanctioned_context_call_signatures = frozenset(
        {
            "verify_send_boundary",
            "outbound_binding_mismatch",
            "outbound_coordinates",
            "build_send_seal",
            "self._seal_and_claim",
            "self._record_uncertain",
        }
    )

    def _call_signature(func: ast.expr) -> str | None:
        if isinstance(func, ast.Name):
            return func.id
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "self"
        ):
            return f"self.{func.attr}"
        return None

    for source, label in (
        (call_source, "__call__"),
        (seal_and_claim_source, "_seal_and_claim"),
    ):
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            receives_bare_context = any(
                isinstance(arg, ast.Name) and arg.id == "context" for arg in node.args
            ) or any(
                isinstance(kw.value, ast.Name) and kw.value.id == "context"
                for kw in node.keywords
            )
            if not receives_bare_context:
                continue
            signature = _call_signature(node.func)
            assert signature in sanctioned_context_call_signatures, (
                f"{label} passes the bare name 'context' into {signature!r} "
                f"({ast.dump(node)}) — this is not one of the sanctioned call sites "
                f"{sorted(sanctioned_context_call_signatures)}. A new consumer of the raw "
                "context object must be added to this allowlist deliberately, not slip "
                "through silently (independent review finding #4, re-review residual R1)"
            )

    tree = ast.parse(call_source)
    send_once_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "send_once"
    ]
    assert len(send_once_calls) == 1, "expected exactly one send_once call in __call__"
    (call_node,) = send_once_calls

    subtree_nodes: list[ast.AST] = []
    for arg in call_node.args:
        subtree_nodes.extend(ast.walk(arg))
    for kw in call_node.keywords:
        subtree_nodes.extend(ast.walk(kw.value))

    name_offenders = [
        ast.dump(node)
        for node in subtree_nodes
        if isinstance(node, ast.Name) and node.id == "context"
    ]
    assert name_offenders == [], (
        f"send_once's call subtree still reads the bare name 'context' ({name_offenders}) — "
        "step 18 must source only from the seal, with zero exceptions, positional or keyword, "
        "at any nesting depth (design #34 phase 4 작업 6 §0/§1.2, mutation M1/M1d, independent "
        "review finding #4)"
    )

    getattr_offenders = [
        ast.dump(node)
        for node in subtree_nodes
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and node.args
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "context"
    ]
    assert getattr_offenders == [], (
        f"send_once's call subtree reads context via getattr() ({getattr_offenders}) — "
        "getattr(context, ...) is exactly the substitution surface direct-attribute scanning "
        "misses (mutation M1c, independent review finding #4)"
    )


def test_the_same_attempt_is_never_sent_twice() -> None:
    """(§6 / RFC-005 §12:362 item 6) A repeat of the same triple is refused, not resent."""
    attempt, context = happy_context()
    transport = full_fill_transport()
    gateway, sink = build_gateway(attempt=attempt, context=context, transport=transport)
    assert gateway(attempt).accepted_for_transmission is True
    assert gateway(attempt).accepted_for_transmission is None
    assert len(transport.requests) == 1
    assert sink.records[-1].halt_reason is SendHaltReason.ATTEMPT_ALREADY_CONSUMED


def test_the_same_bindings_reproduce_the_same_attempt_identity() -> None:
    """(design #31 §4.3) Content addressing is what makes a "retry" collide with itself."""
    attempt_a, _ = happy_context()
    attempt_b, _ = happy_context()
    assert attempt_a.attempt_id == attempt_b.attempt_id


def test_a_second_gateway_sharing_the_ledger_also_refuses_the_replay() -> None:
    """(§6) The refusal lives in the ledger, not in one gateway instance's memory."""
    attempt, context = happy_context()
    ledger = SendAttemptLedger()
    first_transport = full_fill_transport()
    second_transport = full_fill_transport()
    first = BrokerEgressGateway(
        contexts={attempt.attempt_id: context},
        transport=first_transport,
        sink=RecordingGatewayEvidenceSink(),
        ledger=ledger,
    )
    second = BrokerEgressGateway(
        contexts={attempt.attempt_id: context},
        transport=second_transport,
        sink=RecordingGatewayEvidenceSink(),
        ledger=ledger,
    )
    assert first(attempt).accepted_for_transmission is True
    assert second(attempt).accepted_for_transmission is None
    assert len(first_transport.requests) == 1
    assert second_transport.requests == ()


def test_the_claim_consumes_both_nonces_exactly_once() -> None:
    """(ADR-002-013 §11.2 step 17) Capability and permit nonces are each claimed once."""
    attempt, context = happy_context()
    gateway, _ = build_gateway(attempt=attempt, context=context)
    gateway(attempt)
    nonces = [claim.nonce for claim in gateway.ledger.claims]
    concrete_nonces = [nonce for nonce in nonces if nonce is not None]
    assert len(concrete_nonces) == len(nonces), "no claimed nonce may be null"
    assert context.capability_nonce is not None
    assert context.action_flow_permit_nonce is not None
    assert sorted(concrete_nonces) == sorted(
        {context.capability_nonce, context.action_flow_permit_nonce}
    )


def test_a_ledger_claim_without_a_bound_principal_fails_closed() -> None:
    """(egress §5.6) A ``None`` principal or request digest can never be single-use-proven."""
    ledger = SendAttemptLedger()
    assert (
        ledger.claim(
            attempt_id="a-1",
            capability_nonce="n-1",
            action_flow_permit_nonce="n-2",
            principal=None,
            request_digest="rd",
        )
        is False
    )
    assert ledger.claims == ()


def test_a_raised_transport_leaves_the_attempt_consumed_and_resubmits_nothing() -> None:
    """(RFC-005 §11:322-323) A missing acknowledgement is never read as "not accepted"."""
    attempt, context = happy_context()
    transport = RaisingTransport()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context}, transport=transport, sink=sink
    )
    assert gateway(attempt).accepted_for_transmission is None
    assert transport.calls == 1
    assert sink.records[-1].halt_reason is SendHaltReason.TRANSPORT_RAISED
    assert gateway.ledger.attempt_consumed(attempt.attempt_id) is True
    assert gateway(attempt).accepted_for_transmission is None
    assert transport.calls == 1


def test_a_result_naming_another_attempt_is_refused() -> None:
    """(design #31 §2.1(ii)) A late or reordered result never transitions someone else."""
    attempt, context = happy_context()
    transport = WrongAttemptTransport()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(
        contexts={attempt.attempt_id: context}, transport=transport, sink=sink
    )
    assert gateway(attempt).accepted_for_transmission is None
    assert (
        sink.records[-1].halt_reason is SendHaltReason.RESULT_ATTEMPT_IDENTITY_MISMATCH
    )
    assert gateway.results == ()


@pytest.mark.parametrize("kind", [EgressResultKind.UNKNOWN, EgressResultKind.TIMEOUT])
def test_an_uncertain_outcome_records_the_all_restrictive_ladder(
    kind: EgressResultKind,
) -> None:
    """(ADR-002-004 §12.4:640-646) No retry, no capacity release, no assumed rejection."""
    attempt, context = happy_context()
    gateway, sink = build_gateway(
        attempt=attempt, context=context, transport=declared_transport(kind)
    )
    assert gateway(attempt).accepted_for_transmission is True
    uncertain = sink.records[-1]
    assert uncertain.kind == "UNCERTAIN_SEND"
    detail = uncertain.detail or ""
    assert "no_retry=True" in detail
    assert "no_capacity_release=True" in detail
    assert "no_assume_rejection=True" in detail
    assert "start_reconciliation=True" in detail
    assert "same_order_retry_allowed=False" in detail


def test_a_definite_outcome_records_no_uncertain_ladder() -> None:
    """(both ways) The restrictive ladder is recorded for uncertainty, not for every send."""
    attempt, context = happy_context()
    gateway, sink = build_gateway(attempt=attempt, context=context)
    gateway(attempt)
    assert "UNCERTAIN_SEND" not in sink.kinds


def test_a_partial_fill_is_retained_as_a_partial_fill() -> None:
    """(RFC-005 §11:338-339) Partial stays partial; the filled part is never re-requested."""
    attempt, context = happy_context()
    half = SyntheticPaperTransport(
        SyntheticFillPolicy(fill_numerator=1, fill_denominator=2, lot_size=LOT_SIZE)
    )
    gateway, _ = build_gateway(attempt=attempt, context=context, transport=half)
    assert gateway(attempt).accepted_for_transmission is True
    (result,) = gateway.results
    assert result.kind is EgressResultKind.PARTIAL_FILL
    assert result.filled_quantity == Decimal("10")
    assert result.remaining_quantity == Decimal("10")


def test_a_rejection_is_recorded_without_a_fill_magnitude() -> None:
    """(design #31 §2.2) Only fill kinds carry magnitudes."""
    attempt, context = happy_context()
    gateway, _ = build_gateway(
        attempt=attempt,
        context=context,
        transport=declared_transport(EgressResultKind.REJECT),
    )
    gateway(attempt)
    (result,) = gateway.results
    assert result.kind is EgressResultKind.REJECT
    assert result.filled_quantity is None


def test_the_verification_is_retained_for_evidence_even_when_it_refuses() -> None:
    """(§4.2 "중단 사유 기록") The refused verification stays inspectable."""
    attempt, context = happy_context(broker_constraint_generation_current=None)
    gateway, _ = build_gateway(attempt=attempt, context=context)
    gateway(attempt)
    (verification,) = gateway.verifications
    assert verification.admitted is not True
    item = SendVerifyItem.VENUE_SESSION_ACCOUNT_AND_BROKER_CONSTRAINT_GENERATION
    assert verification.halt_item is item
    outcomes = {v.item: v.outcome for v in verification.verdicts}
    assert outcomes[item] is VerifyOutcome.UNKNOWN
    assert len(verification.verdicts) == 7


def test_a_denied_construction_never_reaches_the_send_boundary() -> None:
    """(§3.1 ↔ §4.1 item 13) A denied derivation cannot produce an admitted send."""
    from ._egressgw_fixtures import admitted_price

    denied = construction(price=admitted_price(value=None))
    attempt, context = happy_context(construction=denied)
    transport = full_fill_transport()
    gateway, _ = build_gateway(attempt=attempt, context=context, transport=transport)
    assert gateway(attempt).accepted_for_transmission is None
    assert transport.requests == ()


def _built_construction() -> Any:
    """A real, fully-built CandidateConstruction produced by the actual construction sites."""
    built = construction()
    assert built.command is not None
    return built


@pytest.mark.parametrize(
    "field",
    ["conformance_result", "numerical_result"],
    ids=["conformance-unknown", "numerical-unknown"],
)
def test_a_native_unknown_ioc_verdict_is_unknown_never_a_pass(field: str) -> None:
    """(TOS-GAP-001 / ADR-002-020 §14:374) A native ``UNKNOWN`` ioc verdict on an otherwise"""
    malformed = _built_construction().model_copy(
        update={field: ConformanceResult.UNKNOWN}
    )
    verdict = candidate_command_verdict(malformed)
    assert verdict.outcome is StageOutcome.UNKNOWN
    assert (verdict.reason or "").strip(), "a restrictive stop must record its reason"


@pytest.mark.parametrize(
    "field",
    ["conformance_result", "numerical_result"],
    ids=["conformance-absent", "numerical-absent"],
)
def test_a_none_ioc_verdict_cannot_reach_the_send_boundary_context(field: str) -> None:
    """(TOS-GAP-001) The exact ``conformance_result=None`` shape that used to raise"""
    malformed = _built_construction().model_copy(update={field: None})
    with pytest.raises(ValidationError, match="ioc verdict|missing"):
        happy_context(construction=malformed)


def _model_construct_malformed_construction(**overrides: Any) -> CandidateConstruction:
    """Bypass the ``records.py`` shape validator directly (repo idiom,"""
    base = _built_construction()
    fields: dict[str, Any] = {
        "derivation": base.derivation,
        "intent": base.intent,
        "envelope": base.envelope,
        "policy": base.policy,
        "command": base.command,
        "conformance_result": base.conformance_result,
        "numerical_result": base.numerical_result,
        "no_silent_widening_ok": base.no_silent_widening_ok,
        "denial_reason": base.denial_reason,
        "authority_effect": base.authority_effect,
    }
    fields.update(overrides)
    return CandidateConstruction.model_construct(**fields)


@pytest.mark.parametrize(
    "overrides",
    [
        {"conformance_result": None},
        {"numerical_result": None, "conformance_result": ConformanceResult.CONFORMANT},
    ],
    ids=["conformance-none", "numerical-none"],
)
def test_step2_model_construct_bypass_none_verdict_never_admits(
    overrides: dict[str, Any],
) -> None:
    """(M1, TOS-GAP-001) The exact ``None`` ioc-verdict shape the constructor and"""
    malformed = _model_construct_malformed_construction(**overrides)
    verdict = candidate_command_verdict(malformed)
    assert verdict.outcome is not StageOutcome.ADMIT
    assert (verdict.reason or "").strip(), "a restrictive stop must record its reason"


def test_the_mapping_and_the_resolver_paths_produce_the_identical_verification() -> (
    None
):
    """(design #35 §3.1/§3.2) The union is additive: the mapping path is unchanged."""
    attempt, context = happy_context()

    mapped_gateway, mapped_sink = build_gateway(attempt=attempt, context=context)
    mapped_handoff = mapped_gateway(attempt)

    resolved_gateway = BrokerEgressGateway(
        contexts=lambda _attempt: context,
        transport=full_fill_transport(),
        sink=RecordingGatewayEvidenceSink(),
    )
    resolved_handoff = resolved_gateway(attempt)

    assert mapped_handoff.accepted_for_transmission is True
    assert resolved_handoff == mapped_handoff
    (mapped_verification,) = mapped_gateway.verifications
    (resolved_verification,) = resolved_gateway.verifications
    assert resolved_verification == mapped_verification
    assert resolved_gateway.results == mapped_gateway.results
    assert mapped_sink.kinds == ("VERIFY_ITEM",) * 7 + (
        "SEND_SEALED",
        "SEND_STARTED",
        "POTENTIALLY_LIVE_OBSERVED",
        "NETWORK_CALL_ENTERED",
        "EGRESS_RESULT_RECORDED",
    )


def test_the_resolver_is_asked_exactly_once_per_attempt_and_is_given_the_attempt() -> (
    None
):
    """(design #35 §3.3) One call per attempt, handed the live attempt — no re-entry, no loop."""
    attempt, context = happy_context()
    seen: list[AttemptRequest] = []

    def resolver(request: AttemptRequest) -> Any:
        seen.append(request)
        return context

    gateway = BrokerEgressGateway(
        contexts=resolver,
        transport=full_fill_transport(),
        sink=RecordingGatewayEvidenceSink(),
    )
    assert gateway(attempt).accepted_for_transmission is True
    assert seen == [attempt]
    assert seen[0] is attempt


def test_a_resolver_that_returns_none_is_the_same_recorded_context_missing_stop() -> (
    None
):
    """(design #35 §3.1 (1)) The lazy form of a missing entry is the same fail-closed stop."""
    attempt, _context = happy_context()
    transport = full_fill_transport()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(
        contexts=lambda _attempt: None, transport=transport, sink=sink
    )

    assert gateway(attempt).accepted_for_transmission is None
    assert transport.requests == ()
    assert gateway.results == ()
    (record,) = sink.records
    assert record.kind == "SEND_REFUSED"
    assert record.halt_reason is SendHaltReason.CONTEXT_MISSING
    assert record.detail is not None
    assert "no send-boundary context is bound" in record.detail


def test_a_contexts_argument_that_is_neither_shape_admits_nothing() -> None:
    """(design #35 §3.1) Both admitted shapes are positive membership — the rest is a stop."""
    attempt, _context = happy_context()
    transport = full_fill_transport()
    sink = RecordingGatewayEvidenceSink()
    gateway = BrokerEgressGateway(
        contexts="not a mapping and not callable",  # type: ignore[arg-type]
        transport=transport,
        sink=sink,
    )

    assert gateway(attempt).accepted_for_transmission is None
    assert transport.requests == ()
    (record,) = sink.records
    assert record.halt_reason is SendHaltReason.CONTEXT_MISSING
    assert record.detail is not None
    assert "no send-boundary context is bound" in record.detail


def test_the_shipped_factory_derives_the_flow_bound_fields_and_never_takes_them() -> (
    None
):
    """(design #35 §3.1 (2)) The factory's derived fields cannot be supplied by a caller."""
    parameters = inspect.signature(send_boundary_context).parameters
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY
        for parameter in parameters.values()
    )
    for derived in (
        "reservation_attempt_id",
        "reservation_conformance_proof_digest",
        "reservation_action_flow_permit_identity",
        "approval_intent_binding_digest",
        "egress_request",
        "quorum_commit_certificate",
        "outbound_quantity",
        "outbound_price",
    ):
        assert derived not in parameters, f"{derived} must be derived, not injected"

    built = construction()
    assert built.command is not None
    proof = build_order_conformance_proof(
        construction=built,
        scheme=SCHEME,
        proof_id="ocp-proof-factory",
        proof_generation=1,
        required_authority_scope=("scope-1",),
    )
    assert proof is not None
    attempt = attempt_request(proof_digest=proof.canonical_digest or "")
    context = send_boundary_context(
        attempt=attempt,
        construction=built,
        conformance_proof=proof,
        reference=ordering(),
        egress_request_for_command=egress_request,
        quorum_certificate_for_command=quorum_certificate,
    )
    assert context.reservation_attempt_id == attempt.attempt_id
    assert (
        context.reservation_conformance_proof_digest == attempt.conformance_proof_digest
    )
    assert (
        context.reservation_action_flow_permit_identity
        == attempt.action_flow_permit_identity
    )
    assert context.construction is built
    assert context.outbound_quantity == built.derivation.quantity
    assert context.outbound_price == built.derivation.price
    assert context.egress_request is not None
    assert (
        context.egress_request.canonical_command_digest
        == built.command.canonical_digest
    )
    assert context.quorum_commit_certificate is not None
    assert (
        context.quorum_commit_certificate.canonical_command_digest
        == built.command.canonical_digest
    )
    assert built.intent is not None
    assert context.approval_intent_binding_digest == built.intent.canonical_digest


def test_the_factory_binds_no_item_17_artifact_when_no_command_was_constructed() -> (
    None
):
    """(design #35 §3.1 (2), ∅ both ways) No command ⇒ no digest ⇒ nothing built against one."""
    from ._egressgw_fixtures import admitted_price

    denied = construction(price=admitted_price(value=None))
    assert denied.command is None
    context = send_boundary_context(
        attempt=attempt_request(proof_digest="proof-digest-absent-command"),
        construction=denied,
        conformance_proof=None,
        reference=ordering(),
        egress_request_for_command=egress_request,
        quorum_certificate_for_command=quorum_certificate,
    )
    assert context.egress_request is None
    assert context.quorum_commit_certificate is None
    assert context.approval_intent_binding_digest is None
    assert context.outbound_quantity is None
    assert context.outbound_price is None
