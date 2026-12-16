"""``tos_runtime.riskstate._aggregate_risk_policy_loader`` — the Aggregate Risk Policy"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator
from tos.are import (
    AdverseScenarioKind,
    AggregateRiskPolicy,
    RiskDimensionKind,
    RiskScopeKind,
)
from tos.canonical import CanonicalizationScheme
from tos.rcl import CapacityComponent, CapacityVector

from tos_runtime.riskstate._riskstate_primitives import (
    NonNegativeDecimal,
    UnreadTemplateLeaf,
)
from tos_runtime.venue._policy_primitives import (
    AcceptedSchemaVersion,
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
    "AGGREGATE_RISK_POLICY_CONFIG_NAME",
    "LoadedAggregateRiskPolicy",
    "load_aggregate_risk_policy",
]

AGGREGATE_RISK_POLICY_CONFIG_NAME = "aggregate_risk_policy.yaml"

AreArtifactType = Literal["AGGREGATE_RISK_POLICY"]

RiskDimensionToken = Annotated[RiskDimensionKind, enum_token(RiskDimensionKind)]

RiskScopeToken = Annotated[RiskScopeKind, enum_token(RiskScopeKind)]

AdverseScenarioToken = Annotated[AdverseScenarioKind, enum_token(AdverseScenarioKind)]


@dataclass(frozen=True)
class LoadedAggregateRiskPolicy:
    """A loaded, kernel-issued Aggregate Risk Policy plus its ``_runtime`` derived facts"""

    policy: AggregateRiskPolicy
    dimension_ids: Mapping[tuple[RiskScopeKind, RiskDimensionKind], str]
    effective_limits: CapacityVector
    envelope_max: CapacityVector
    required_scenario_kinds: frozenset[AdverseScenarioKind]
    required_scopes: frozenset[RiskScopeKind]
    applicable_risk_scopes: tuple[str, ...]
    unit: str
    instrument_scope: str
    account_scope: str


class DimensionIdRow(PolicyDocumentModel):
    """One ``_runtime.dimension_ids`` entry — the (scope, dimension) pair its key composes."""

    scope: RiskScopeToken
    dimension: RiskDimensionToken


class AreModelViewBlock(PolicyDocumentModel):
    """``_model_view`` — the kernel-issued half of the aggregate risk policy."""

    policy_generation: int
    policy_version: FilledStr
    governed_dimensions: list[RiskDimensionToken]
    governed_scopes: list[RiskScopeToken]
    signer_identity: OptionalFilledStr
    approval_identity: OptionalFilledStr
    evidence_package_ref: OptionalFilledStr


class AreRuntimeBlock(PolicyDocumentModel):
    """``_runtime`` — the dimension ids, their limits, and the required token sets."""

    unit: FilledStr
    dimension_ids: dict[str, DimensionIdRow]
    effective_limits: dict[str, NonNegativeDecimal]
    envelope_max: dict[str, NonNegativeDecimal]
    required_scenario_kinds: list[AdverseScenarioToken]
    required_scopes: list[RiskScopeToken]
    applicable_risk_scopes: list[RiskScopeToken]

    @model_validator(mode="after")
    def _dimension_id_keys_compose_their_own_pair(self) -> AreRuntimeBlock:
        # SAFETY: the composed '<scope>::<dimension>' id is what RCL looks capacity up by, so a key that does not spell its own pair would bind a limit to a dimension nobody governs
        for dimension_id, row in self.dimension_ids.items():
            expected_id = f"{row.scope.value}::{row.dimension.value}"
            if dimension_id != expected_id:
                raise ValueError(
                    f"_runtime.dimension_ids[{dimension_id!r}] key != the required "
                    f"'<scope>::<dimension>' convention {expected_id!r}"
                )
        return self

    @model_validator(mode="after")
    def _limits_name_only_governed_dimension_ids(self) -> AreRuntimeBlock:
        known_ids = frozenset(self.dimension_ids)
        # SAFETY: a limit keyed on an id no dimension declares is a ceiling nothing reads — the dimension it was meant to bound would run unbounded
        for block_name, block in (
            ("effective_limits", self.effective_limits),
            ("envelope_max", self.envelope_max),
        ):
            for dimension_id in block:
                if dimension_id not in known_ids:
                    raise ValueError(
                        f"_runtime.{block_name} key {dimension_id!r} is not among "
                        f"_runtime.dimension_ids' own values {sorted(known_ids)!r}"
                    )
        # SAFETY: every ARE-governed dimension must have a real envelope ceiling, or step 6 compares a proposal against a bound that was never declared
        missing = sorted(known_ids - frozenset(self.envelope_max))
        if missing:
            raise ValueError(
                f"_runtime.envelope_max declares no ceiling for governed dimension "
                f"id(s) {missing!r} — every ARE-governed dimension must have a real "
                "envelope ceiling"
            )
        return self


class AggregateRiskPolicyDocument(PolicyDocumentModel):
    """The whole ``aggregate_risk_policy.yaml`` INSTANCE document."""

    artifact_type: AreArtifactType
    schema_version: AcceptedSchemaVersion
    policy_id: FilledStr
    policy_version: UnreadTemplateLeaf = None
    aggregate_risk_generation: int
    canonical_digest: str
    # SAFETY: a DRAFT (or any other non-ISSUED) policy records a risk allocation still under review — activating one would size positions against limits nobody approved
    status: IssuedStatus
    environment_scope: list[str]
    safety_cell_scope: list[str]
    legal_portfolio_scope: list[str]
    account_scope: SingletonScopeList
    strategy_scope: list[str]
    venue_scope: list[str]
    instrument_scope: SingletonScopeList
    currency_scope: list[str]
    global_scope_included: bool
    hard_safety_envelope: TemplateMapping
    runtime_safety_profile: TemplateMapping
    risk_dimensions: TemplateRuleList
    scope_aggregation_rules: TemplateRuleList
    valuation_and_uncertainty_rules: TemplateRuleList
    scenario_set_requirements: TemplateRuleList
    netting_hedge_and_correlation_rules: TemplateRuleList
    margin_collateral_and_liquidity_rules: TemplateRuleList
    numerical_safety_rules: TemplateRuleList
    dependency_closure_rules: TemplateRuleList
    materiality_default: UnreadTemplateLeaf = None
    unknown_disposition: UnreadTemplateLeaf = None
    compatibility_requirements: TemplateRuleList
    invalidation_conditions: TemplateRuleList
    approved_by: TemplateRuleList
    effective_from: str | None
    review_due: str | None
    authority: TemplateMapping
    evidence: TemplateMapping
    model_view: AreModelViewBlock = Field(alias="_model_view")
    runtime: AreRuntimeBlock = Field(alias="_runtime")

    @model_validator(mode="after")
    def _generations_agree(self) -> AggregateRiskPolicyDocument:
        # SAFETY: two disagreeing generation numbers in one document leave which one the evidence records undecided, so a leaf could be bound to a generation nobody issued
        if self.model_view.policy_generation != self.aggregate_risk_generation:
            raise ValueError(
                f"_model_view.policy_generation {self.model_view.policy_generation!r} "
                f"!= top-level aggregate_risk_generation "
                f"{self.aggregate_risk_generation!r} — refusing"
            )
        return self

    @model_validator(mode="after")
    def _dimension_ids_stay_inside_the_governed_sets(
        self,
    ) -> AggregateRiskPolicyDocument:
        governed_scopes = frozenset(self.model_view.governed_scopes)
        governed_dimensions = frozenset(self.model_view.governed_dimensions)
        for dimension_id, row in self.runtime.dimension_ids.items():
            ctx = f"_runtime.dimension_ids[{dimension_id!r}]"
            # SAFETY: a dimension id outside the policy's own governed sets would carry a limit the kernel never aggregates, so that scope's exposure would accumulate unchecked
            if row.scope not in governed_scopes:
                raise ValueError(
                    f"{ctx}.scope {row.scope.value!r} is not among the policy's own "
                    f"_model_view.governed_scopes "
                    f"{sorted(s.value for s in governed_scopes)!r}"
                )
            if row.dimension not in governed_dimensions:
                raise ValueError(
                    f"{ctx}.dimension {row.dimension.value!r} is not among the policy's "
                    f"own _model_view.governed_dimensions "
                    f"{sorted(d.value for d in governed_dimensions)!r}"
                )
        return self


def _capacity_vector(magnitudes: Mapping[str, Decimal], *, unit: str) -> CapacityVector:
    return CapacityVector(
        components=tuple(
            CapacityComponent(dimension_id=dimension_id, magnitude=magnitude, unit=unit)
            for dimension_id, magnitude in magnitudes.items()
        )
    )


def load_aggregate_risk_policy(
    path: Path, *, scheme: CanonicalizationScheme
) -> LoadedAggregateRiskPolicy:
    """Load, fail-closed-validate, and kernel-issue an Aggregate Risk Policy INSTANCE document"""
    raw = load_mapping(path, "aggregate risk policy")
    try:
        document = AggregateRiskPolicyDocument.model_validate(raw)
    except ValidationError as exc:
        raise VenuePolicyConfigError(
            render_validation_error(exc, path, "aggregate risk policy")
        ) from exc

    model_view = document.model_view
    runtime = document.runtime
    policy = AggregateRiskPolicy.issue(
        scheme=scheme,
        policy_id=document.policy_id,
        policy_generation=model_view.policy_generation,
        policy_version=model_view.policy_version,
        governed_dimensions=tuple(model_view.governed_dimensions),
        governed_scopes=tuple(model_view.governed_scopes),
        signer_identity=model_view.signer_identity,
        approval_identity=model_view.approval_identity,
        evidence_package_ref=model_view.evidence_package_ref,
    )
    assert isinstance(policy, AggregateRiskPolicy)
    check_canonical_digest(raw, path, policy.canonical_digest, "policy")

    return LoadedAggregateRiskPolicy(
        policy=policy,
        dimension_ids={
            (row.scope, row.dimension): dimension_id
            for dimension_id, row in runtime.dimension_ids.items()
        },
        effective_limits=_capacity_vector(
            dict(runtime.effective_limits), unit=runtime.unit
        ),
        envelope_max=_capacity_vector(dict(runtime.envelope_max), unit=runtime.unit),
        required_scenario_kinds=frozenset(runtime.required_scenario_kinds),
        required_scopes=frozenset(runtime.required_scopes),
        applicable_risk_scopes=tuple(
            scope.value for scope in runtime.applicable_risk_scopes
        ),
        unit=runtime.unit,
        instrument_scope=document.instrument_scope[0],
        account_scope=document.account_scope[0],
    )
