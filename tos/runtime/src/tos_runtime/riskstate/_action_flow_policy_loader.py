"""``tos_runtime.riskstate._action_flow_policy_loader`` — the Action Flow Policy INSTANCE"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError, model_validator
from tos.afg import (
    ActionClassKind,
    ActionFlowDimensionKind,
    ActionFlowPolicy,
    ActionFlowScopeKind,
    ScopeIndependenceEvidence,
)
from tos.canonical import CanonicalizationScheme
from tos.rcl import CapacityComponent, CapacityVector

from tos_runtime.riskstate._riskstate_primitives import (
    NonNegativeDecimal,
    UnreadTemplateLeaf,
)
from tos_runtime.venue._policy_primitives import (
    AcceptedSchemaVersion,
    ActionClassToken,
    FilledStr,
    IssuedStatus,
    OptionalFilledStr,
    PolicyDocumentModel,
    SingletonScopeList,
    TemplateMapping,
    TemplateRuleList,
    VenuePolicyConfigError,
    check_canonical_digest,
    enum_token,
    load_mapping,
    render_validation_error,
)

__all__ = [
    "ACTION_FLOW_POLICY_CONFIG_NAME",
    "DeploymentFlowFacts",
    "LoadedActionFlowPolicy",
    "load_action_flow_policy",
]

ACTION_FLOW_POLICY_CONFIG_NAME = "action_flow_policy.yaml"

AfgArtifactType = Literal["ACTION_FLOW_POLICY"]

ActionFlowDimensionToken = Annotated[
    ActionFlowDimensionKind, enum_token(ActionFlowDimensionKind)
]

ActionFlowScopeToken = Annotated[ActionFlowScopeKind, enum_token(ActionFlowScopeKind)]

ActionClassKindToken = Annotated[ActionClassKind, enum_token(ActionClassKind)]


@dataclass(frozen=True)
class DeploymentFlowFacts:
    """The three admission witnesses DR-0003 §2.3 names as **declarations**, never"""

    concurrent_consumers_share_one_envelope: bool
    envelope_reset_on_duplicate: bool
    duplicate_event_created_new_allowance: bool


@dataclass(frozen=True)
class LoadedActionFlowPolicy:
    """A loaded, kernel-issued Action Flow Policy plus its ``_runtime`` derived facts"""

    policy: ActionFlowPolicy
    flow_dimension_id: str
    limits: Mapping[str, CapacityVector]
    scope_independence: ScopeIndependenceEvidence
    covered_scopes: tuple[ActionFlowScopeKind, ...]
    required_scopes: frozenset[ActionFlowScopeKind]
    applicable_action_flow_scopes: tuple[str, ...]
    action_class_map: Mapping[Any, ActionClassKind]
    deployment_facts: DeploymentFlowFacts
    side_tokens: tuple[str, str]


class AfgModelViewBlock(PolicyDocumentModel):
    """``_model_view`` — the kernel-issued half of the action flow policy."""

    policy_generation: int
    policy_version: FilledStr
    governed_dimensions: list[ActionFlowDimensionToken]
    governed_scopes: list[ActionFlowScopeToken]
    governed_action_classes: list[ActionClassKindToken]
    bundle_member_kind: FilledStr
    signer_identity: OptionalFilledStr
    approval_identity: OptionalFilledStr
    evidence_package_ref: OptionalFilledStr


class LimitsBlock(PolicyDocumentModel):
    """``_runtime.limits`` — the four flow ceilings, all on the one flow dimension."""

    hard_limit: NonNegativeDecimal
    runtime_limit: NonNegativeDecimal
    envelope_max: NonNegativeDecimal
    decision_effective_limit: NonNegativeDecimal


class ScopeIndependenceBlock(PolicyDocumentModel):
    """``_runtime.scope_independence`` — the eight axes DR-0003 requires as declarations."""

    # SAFETY: every axis is an explicit true/false — a null scope-independence axis is UNKNOWN, never assumed either way, and assuming it would let two scopes share one envelope unnoticed
    scope: ActionFlowScopeToken
    allocation_separated: bool
    refill_separated: bool
    broker_enforcement_separated: bool
    credential_session_state_separated: bool
    failure_domain_separated: bool
    final_route_separated: bool
    basis_is_local_counter_only: bool
    basis_is_scheduler_priority_only: bool


class DeploymentFactsBlock(PolicyDocumentModel):
    """``_runtime.deployment_facts`` — the three admission witnesses (DR-0003 §2.3)."""

    # SAFETY: each is a governed DECLARATION, never observed or defaulted — a null here would admit a deployment whose envelope sharing nobody has stated
    concurrent_consumers_share_one_envelope: bool
    envelope_reset_on_duplicate: bool
    duplicate_event_created_new_allowance: bool


class SideTokensBlock(PolicyDocumentModel):
    """``_runtime.side_tokens`` — the broker's own buy / sell spelling."""

    buy: FilledStr
    sell: FilledStr

    @model_validator(mode="after")
    def _tokens_are_distinct(self) -> SideTokensBlock:
        # SAFETY: one token cannot distinguish a directional buy from a directional sell, so every flow would be counted against the same side
        if self.buy == self.sell:
            raise ValueError(
                f"_runtime.side_tokens.buy and .sell are both {self.buy!r} — the two "
                "tokens must be distinct to distinguish a directional buy from a "
                "directional sell"
            )
        return self


class AfgRuntimeBlock(PolicyDocumentModel):
    """``_runtime`` — the flow dimension, its limits, and the declared deployment facts."""

    flow_dimension_id: FilledStr
    limits: LimitsBlock
    scope_independence: ScopeIndependenceBlock
    covered_scopes: list[ActionFlowScopeToken]
    required_scopes: list[ActionFlowScopeToken]
    applicable_action_flow_scopes: list[ActionFlowScopeToken]
    action_class_map: dict[ActionClassToken, ActionClassKindToken]
    deployment_facts: DeploymentFactsBlock
    side_tokens: SideTokensBlock


class ActionFlowPolicyDocument(PolicyDocumentModel):
    """The whole ``action_flow_policy.yaml`` INSTANCE document."""

    artifact_type: AfgArtifactType
    schema_version: AcceptedSchemaVersion
    policy_id: FilledStr
    policy_version: UnreadTemplateLeaf = None
    action_flow_generation: int
    canonical_digest: str
    # SAFETY: a DRAFT (or any other non-ISSUED) policy records a flow allocation still under review — activating one would meter sends against limits nobody approved
    status: IssuedStatus
    environment_scope: list[str]
    safety_cell_scope: list[str]
    broker_scope: list[str]
    legal_portfolio_scope: list[str]
    account_scope: SingletonScopeList
    credential_session_route_and_endpoint_scope: list[str]
    venue_and_instrument_scope: list[str]
    strategy_intent_and_cause_scope: list[str]
    global_scope_included: bool
    hard_safety_envelope: TemplateMapping
    runtime_safety_profile: TemplateMapping
    action_classes: TemplateRuleList
    resource_dimensions_and_units: TemplateRuleList
    scope_aggregation_and_shared_limit_rules: TemplateRuleList
    rate_burst_queue_and_in_flight_limits: TemplateRuleList
    cause_amplification_limits: TemplateRuleList
    retry_reconnect_replay_and_redelivery_rules: TemplateRuleList
    protective_flow_reservations: TemplateRuleList
    trustworthy_time_and_refill_rules: TemplateRuleList
    atomic_risk_and_flow_commitment_rules: TemplateRuleList
    materiality_default: UnreadTemplateLeaf = None
    unknown_disposition: UnreadTemplateLeaf = None
    invalidation_and_containment_rules: TemplateRuleList
    recovery_and_non_revival_rules: TemplateRuleList
    compatibility_requirements: TemplateRuleList
    approved_by: TemplateRuleList
    effective_from: str | None
    review_due: str | None
    authority: TemplateMapping
    evidence: TemplateMapping
    model_view: AfgModelViewBlock = Field(alias="_model_view")
    runtime: AfgRuntimeBlock = Field(alias="_runtime")

    @model_validator(mode="after")
    def _generations_agree(self) -> ActionFlowPolicyDocument:
        # SAFETY: two disagreeing generation numbers in one document leave which one the evidence records undecided, so a leaf could be bound to a generation nobody issued
        if self.model_view.policy_generation != self.action_flow_generation:
            raise ValueError(
                f"_model_view.policy_generation {self.model_view.policy_generation!r} "
                f"!= top-level action_flow_generation "
                f"{self.action_flow_generation!r} — refusing"
            )
        return self

    @model_validator(mode="after")
    def _runtime_stays_inside_the_governed_sets(self) -> ActionFlowPolicyDocument:
        governed_dimensions = self.model_view.governed_dimensions
        # SAFETY: a flow dimension the policy does not govern would meter sends on a counter the kernel never refills, so the gate would open permanently
        if self.runtime.flow_dimension_id not in {
            dimension.value for dimension in governed_dimensions
        }:
            raise ValueError(
                f"_runtime.flow_dimension_id {self.runtime.flow_dimension_id!r} is not "
                f"among _model_view.governed_dimensions "
                f"{sorted(d.value for d in governed_dimensions)!r}"
            )
        governed_scopes = self.model_view.governed_scopes
        # SAFETY: independence evidence for a scope outside the governed set proves nothing about the scope the limits are actually kept in
        if self.runtime.scope_independence.scope not in governed_scopes:
            raise ValueError(
                f"_runtime.scope_independence.scope "
                f"{self.runtime.scope_independence.scope!r} is not among "
                f"_model_view.governed_scopes "
                f"{sorted(s.value for s in governed_scopes)!r}"
            )
        governed_action_classes = self.model_view.governed_action_classes
        for kind in self.runtime.action_class_map.values():
            # SAFETY: mapping a venue action onto a class the policy does not govern would meter it against an allowance that is never checked
            if kind not in governed_action_classes:
                raise ValueError(
                    f"_runtime.action_class_map maps onto {kind!r}, which is not among "
                    f"_model_view.governed_action_classes "
                    f"{sorted(c.value for c in governed_action_classes)!r}"
                )
        return self


def _flow_limits(
    block: LimitsBlock, *, flow_dimension_id: str
) -> dict[str, CapacityVector]:
    return {
        name: CapacityVector(
            components=(
                CapacityComponent(
                    dimension_id=flow_dimension_id, magnitude=getattr(block, name)
                ),
            )
        )
        for name in block.__class__.model_fields
    }


def load_action_flow_policy(
    path: Path, *, scheme: CanonicalizationScheme
) -> LoadedActionFlowPolicy:
    """Load, fail-closed-validate, and kernel-issue an Action Flow Policy INSTANCE document"""
    raw = load_mapping(path, "action flow policy")
    try:
        document = ActionFlowPolicyDocument.model_validate(raw)
    except ValidationError as exc:
        raise VenuePolicyConfigError(
            render_validation_error(exc, path, "action flow policy")
        ) from exc

    model_view = document.model_view
    runtime = document.runtime
    policy = ActionFlowPolicy.issue(
        scheme=scheme,
        policy_id=document.policy_id,
        policy_generation=model_view.policy_generation,
        policy_version=model_view.policy_version,
        governed_dimensions=tuple(model_view.governed_dimensions),
        governed_scopes=tuple(model_view.governed_scopes),
        governed_action_classes=tuple(model_view.governed_action_classes),
        bundle_member_kind=model_view.bundle_member_kind,
        signer_identity=model_view.signer_identity,
        approval_identity=model_view.approval_identity,
        evidence_package_ref=model_view.evidence_package_ref,
    )
    assert isinstance(policy, ActionFlowPolicy)
    check_canonical_digest(raw, path, policy.canonical_digest, "policy")

    independence = runtime.scope_independence
    facts = runtime.deployment_facts
    return LoadedActionFlowPolicy(
        policy=policy,
        flow_dimension_id=runtime.flow_dimension_id,
        limits=_flow_limits(
            runtime.limits, flow_dimension_id=runtime.flow_dimension_id
        ),
        scope_independence=ScopeIndependenceEvidence(
            scope=independence.scope,
            allocation_separated=independence.allocation_separated,
            refill_separated=independence.refill_separated,
            broker_enforcement_separated=independence.broker_enforcement_separated,
            credential_session_state_separated=independence.credential_session_state_separated,
            failure_domain_separated=independence.failure_domain_separated,
            final_route_separated=independence.final_route_separated,
            basis_is_local_counter_only=independence.basis_is_local_counter_only,
            basis_is_scheduler_priority_only=independence.basis_is_scheduler_priority_only,
        ),
        covered_scopes=tuple(runtime.covered_scopes),
        required_scopes=frozenset(runtime.required_scopes),
        applicable_action_flow_scopes=tuple(
            scope.value for scope in runtime.applicable_action_flow_scopes
        ),
        action_class_map=dict(runtime.action_class_map),
        deployment_facts=DeploymentFlowFacts(
            concurrent_consumers_share_one_envelope=facts.concurrent_consumers_share_one_envelope,
            envelope_reset_on_duplicate=facts.envelope_reset_on_duplicate,
            duplicate_event_created_new_allowance=facts.duplicate_event_created_new_allowance,
        ),
        side_tokens=(runtime.side_tokens.buy, runtime.side_tokens.sell),
    )
