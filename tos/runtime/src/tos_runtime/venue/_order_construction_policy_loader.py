"""tos_runtime.venue._order_construction_policy_loader — the Order"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from tos.canonical import CanonicalizationScheme
from tos.egressgw import (
    DERIVED_AXES,
    EffectBasis,
    EffectDimensionSpec,
    LotRoundingPolicy,
    SizingBound,
)
from tos.ioc import AxisBinding, ConformanceAxis, OrderConstructionPolicy
from tos.venue import ActionClass

from tos_runtime.venue._policy_primitives import (
    TBD_STR,
    AcceptedSchemaVersion,
    ActionClassToken,
    FilledStr,
    FilledStrList,
    IssuedStatus,
    NonEmptyStr,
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
from tos_runtime.venue.construction_rules import ActionClassShape, ConstructionRules

__all__ = [
    "ORDER_CONSTRUCTION_POLICY_CONFIG_NAME",
    "LoadedOrderConstructionPolicy",
    "load_order_construction_policy",
]

ORDER_CONSTRUCTION_POLICY_CONFIG_NAME = "order_construction_policy.yaml"

OcpArtifactType = Literal["ORDER_CONSTRUCTION_POLICY"]

_AUTHORIZED_AXES_DERIVED_FROM_SCOPE: frozenset[ConformanceAxis] = frozenset(
    {
        ConformanceAxis.ENVIRONMENT,
        ConformanceAxis.ORDER_TYPE,
        ConformanceAxis.ACCOUNT,
        ConformanceAxis.INSTRUMENT,
    }
)

_DIRECTION_NAMED_ACTION_CLASSES: frozenset[ActionClass] = frozenset(
    {ActionClass.NEW_LONG, ActionClass.NEW_SHORT}
)

ConformanceAxisToken = Annotated[ConformanceAxis, enum_token(ConformanceAxis)]

EffectBasisToken = Annotated[EffectBasis, enum_token(EffectBasis)]

LotRoundingToken = Annotated[LotRoundingPolicy, enum_token(LotRoundingPolicy)]


def _non_blank_direction(value: str) -> str:
    # SAFETY: a blank direction key would map to no signal_direction the engine ever produces, so the arm it declares is unreachable while the mirror check counts it as present
    if not value.strip():
        raise ValueError("direction key must be a non-empty string")
    return value


DirectionToken = Annotated[str, AfterValidator(_non_blank_direction)]


@dataclass(frozen=True)
class LoadedOrderConstructionPolicy:
    """A loaded, kernel-issued Order Construction Policy plus its wire-codec"""

    policy: OrderConstructionPolicy
    canonicalization_version: str
    wire_codec_kind: str | None
    wire_fields: frozenset[str]
    construction_generation: int | None
    construction_rules: ConstructionRules


class OcpScopeBlock(PolicyDocumentModel):
    """``scope`` — the one deployment coordinate this construction policy is approved for."""

    environments: SingletonScopeList
    safety_cells: list[str]
    brokers: SingletonScopeList
    accounts: SingletonScopeList
    venues: list[str]
    market_segments: list[str]
    instruments: SingletonScopeList
    contracts: list[str]
    action_classes: list[ActionClassToken]
    order_types: SingletonScopeList


class OcpModelViewBlock(PolicyDocumentModel):
    """``_model_view`` — the kernel-issued generation and version of this policy."""

    policy_generation: int
    policy_version: FilledStr


class WireCodecBlock(PolicyDocumentModel):
    """``_runtime.wire_codec`` — the broker wire codec a non-synthetic transport serializes with."""

    kind: NonEmptyStr
    wire_fields: FilledStrList


class SizingBlock(PolicyDocumentModel):
    """``_runtime.construction.sizing`` — the quantity bound every proposal is derived inside."""

    max_quantity: int
    min_quantity: int
    lot_size: int
    risk_budget: int
    per_unit_risk: int | None = None
    per_unit_risk_field_key: str | None = None
    max_notional: int | None
    lot_rounding: LotRoundingToken
    admitted_quantity_bases: FilledStrList

    @field_validator("per_unit_risk_field_key")
    @classmethod
    def _field_key_is_an_admitted_key(cls, value: str | None) -> str | None:
        # SAFETY: a key with surrounding whitespace is refused HERE, not silently stripped — ' risk_unit_x100' matches no admitted field_key, so trimming it would guess which field the operator meant and leaving it would deny every entry at run time with a denial that names a key the document does not contain
        if value is None:
            return None
        if not value.strip() or value != value.strip() or value == TBD_STR:
            raise ValueError(
                "must be a non-empty admitted field key with no surrounding "
                f"whitespace, or absent — got {value!r}"
            )
        return value

    @model_validator(mode="after")
    def _exactly_one_risk_unit(self) -> SizingBlock:
        # SAFETY: preferring either of two declared risk units silently widens the other, and declaring neither leaves the derived quantity unbounded (P4 §2 D6)
        if self.per_unit_risk_field_key is None:
            if self.per_unit_risk is None:
                raise ValueError(
                    "declares neither 'per_unit_risk' (an int) nor "
                    "'per_unit_risk_field_key' — exactly one risk unit must be declared"
                )
            return self
        if self.per_unit_risk is not None:
            raise ValueError(
                "authors both 'per_unit_risk' and 'per_unit_risk_field_key' — exactly "
                "one risk unit may be declared, because preferring either one silently "
                "widens the other"
            )
        return self


class AxisRow(PolicyDocumentModel):
    """One ``_runtime.construction.axes`` row — an authorized conformance axis binding."""

    axis: ConformanceAxisToken
    value: NonEmptyStr

    @model_validator(mode="after")
    def _axis_is_authorizable_and_filled(self) -> AxisRow:
        # SAFETY: QUANTITY/PRICE/UNIT are produced by the G5 derivation (tos.egressgw.construction.derive_order_size), never authorized here — authorizing one would pin a derived value to a literal nobody recomputed (ADR-002-020 §10:284 'ambiguity is denial')
        if self.axis in DERIVED_AXES:
            raise ValueError(
                f"declares the derived axis {self.axis.value} — QUANTITY/PRICE/UNIT are "
                "produced by the G5 derivation, never authorized here"
            )
        # SAFETY: a second declaration of a scope-derived axis can drift apart from the scope value, and then two axis bindings disagree about the same coordinate
        if self.axis in _AUTHORIZED_AXES_DERIVED_FROM_SCOPE:
            raise ValueError(
                f"restates {self.axis.value}, which is derived from scope — do not "
                "re-declare it under _runtime.construction.axes"
            )
        if self.value == TBD_STR:
            raise ValueError(
                f"value for axis {self.axis.value} is still the template placeholder "
                f"{TBD_STR!r} — operator-fill before activation"
            )
        return self


class ActionShapeRow(PolicyDocumentModel):
    """One ``(action class, direction)`` arm — the side / position effect it maps to."""

    side: FilledStr
    position_effect: FilledStr


class EffectDimensionRow(PolicyDocumentModel):
    """One ``_runtime.construction.effect_dimensions`` row."""

    dimension_id: FilledStr
    basis: EffectBasisToken
    unit: FilledStr
    scale: FilledStr


def _refuse_missing_mirror(
    present: tuple[ActionClass, str], missing: tuple[ActionClass, str]
) -> None:
    raise ValueError(
        f"action_class_shape declares ({present[0].value}, {present[1]}) but not its "
        f"mirror ({missing[0].value}, {missing[1]}) — long/short symmetry is a repo "
        "non-negotiable (CLAUDE.md: 'Futures must preserve long/short symmetry. "
        "Entry/exit direction follows signal_direction') and a mapping that admits one "
        "direction of an action class but not its mirror is a policy error, not a "
        "narrower scope"
    )


class ConstructionBlock(PolicyDocumentModel):
    """``_runtime.construction`` — the machine-readable construction rules of one generation."""

    sizing: SizingBlock
    axes: list[AxisRow]
    action_class_shape: dict[ActionClassToken, dict[DirectionToken, ActionShapeRow]]
    effect_dimensions: list[EffectDimensionRow]

    @model_validator(mode="after")
    def _mirror_arms_are_declared_in_pairs(self) -> ConstructionBlock:
        # SAFETY: admitting one direction of an action class but not its mirror is a policy error, not a narrower scope — the unmirrored direction would be denied at send time with no rule naming it
        declared = {
            (action, direction)
            for action, directions in self.action_class_shape.items()
            for direction in directions
        }
        pairs: list[tuple[tuple[ActionClass, str], tuple[ActionClass, str]]] = [
            ((ActionClass.NEW_LONG, "LONG"), (ActionClass.NEW_SHORT, "SHORT"))
        ]
        pairs.extend(
            ((action, "LONG"), (action, "SHORT"))
            for action in sorted(
                {
                    action
                    for action, _direction in declared
                    if action not in _DIRECTION_NAMED_ACTION_CLASSES
                },
                key=lambda a: a.value,
            )
        )
        for left, right in pairs:
            if (left in declared) != (right in declared):
                present, missing = (left, right) if left in declared else (right, left)
                _refuse_missing_mirror(present, missing)
        return self


class OcpRuntimeBlock(PolicyDocumentModel):
    """``_runtime`` — the runtime-only completion of the kernel-issued construction policy."""

    canonicalization_version: NonEmptyStr
    wire_codec: WireCodecBlock | None
    construction: ConstructionBlock


class OrderConstructionPolicyDocument(PolicyDocumentModel):
    """The whole ``order_construction_policy.yaml`` INSTANCE document."""

    artifact_type: OcpArtifactType
    schema_version: AcceptedSchemaVersion
    policy_id: FilledStr
    policy_generation: int
    construction_generation: int | None
    canonical_digest: str
    # SAFETY: a DRAFT (or any other non-ISSUED) policy records a decision still under review — constructing orders from one would send under rules nobody approved
    status: IssuedStatus
    effective_from: str | None
    review_due: str | None
    signer_identity: OptionalFilledStr
    approval_identity: OptionalFilledStr
    evidence_package_ref: OptionalFilledStr
    scope: OcpScopeBlock
    intent_schema_versions: TemplateRuleList
    authorized_construction_envelope_schema_versions: TemplateRuleList
    canonical_broker_command_schema_versions: TemplateRuleList
    economic_effect_envelope_schema_versions: TemplateRuleList
    order_conformance_proof_schema_versions: TemplateRuleList
    field_presence_and_mapping_rules: TemplateRuleList
    account_instrument_contract_and_route_rules: TemplateRuleList
    direction_side_and_position_effect_rules: TemplateRuleList
    unit_multiplier_currency_and_numeric_rules: TemplateRuleList
    price_tick_lot_quantity_and_rounding_rules: TemplateRuleList
    order_type_time_in_force_expiration_and_mode_rules: TemplateRuleList
    split_aggregation_retry_cancel_amend_and_replace_rules: TemplateRuleList
    canonicalization_and_duplicate_field_rules: TemplateRuleList
    serializer_sdk_signer_and_actual_outbound_rules: TemplateRuleList
    compiler_dependency_and_compatibility_rules: TemplateRuleList
    economic_effect_and_capacity_rules: TemplateRuleList
    invalidation_and_failure_responses: TemplateRuleList
    common_mode_requirements: TemplateRuleList
    residual_risks: TemplateRuleList
    approved_by: TemplateRuleList
    authority: TemplateMapping
    evidence: TemplateMapping
    model_view: OcpModelViewBlock = Field(alias="_model_view")
    runtime: OcpRuntimeBlock = Field(alias="_runtime")

    @model_validator(mode="after")
    def _generations_agree(self) -> OrderConstructionPolicyDocument:
        # SAFETY: two disagreeing generation numbers in one document leave which one the evidence records undecided, so a leaf could be bound to a generation nobody issued
        if self.model_view.policy_generation != self.policy_generation:
            raise ValueError(
                f"_model_view.policy_generation {self.model_view.policy_generation!r} "
                f"!= top-level policy_generation {self.policy_generation!r} — refusing"
            )
        return self


def _build_sizing_bound(block: SizingBlock) -> SizingBound:
    return SizingBound(
        risk_budget=Decimal(block.risk_budget),
        per_unit_risk=(
            None if block.per_unit_risk is None else Decimal(block.per_unit_risk)
        ),
        per_unit_risk_field_key=block.per_unit_risk_field_key,
        lot_size=Decimal(block.lot_size),
        lot_rounding=block.lot_rounding,
        min_quantity=Decimal(block.min_quantity),
        max_quantity=Decimal(block.max_quantity),
        max_notional=(
            None if block.max_notional is None else Decimal(block.max_notional)
        ),
        quantity_unit=None,
        admitted_quantity_bases=frozenset(block.admitted_quantity_bases),
    )


def _build_construction_rules(
    block: ConstructionBlock,
    *,
    environment: str,
    order_type: str,
    account: str,
    instrument: str,
) -> ConstructionRules:
    sizing_bound = _build_sizing_bound(block.sizing)
    derived = (
        AxisBinding(axis=ConformanceAxis.ENVIRONMENT, value=environment),
        AxisBinding(axis=ConformanceAxis.ORDER_TYPE, value=order_type),
        AxisBinding(axis=ConformanceAxis.ACCOUNT, value=account),
        AxisBinding(axis=ConformanceAxis.INSTRUMENT, value=instrument),
    )
    return ConstructionRules(
        sizing_bound=sizing_bound,
        admitted_quantity_bases=sizing_bound.admitted_quantity_bases,
        authorized_axes=derived
        + tuple(AxisBinding(axis=row.axis, value=row.value) for row in block.axes),
        action_class_shape={
            (action, direction): ActionClassShape(
                side=row.side, position_effect=row.position_effect
            )
            for action, directions in block.action_class_shape.items()
            for direction, row in directions.items()
        },
        effect_dimensions=tuple(
            EffectDimensionSpec(
                dimension_id=row.dimension_id,
                basis=row.basis,
                unit=row.unit,
                scale=row.scale,
            )
            for row in block.effect_dimensions
        ),
    )


def load_order_construction_policy(
    path: Path, *, scheme: CanonicalizationScheme
) -> LoadedOrderConstructionPolicy:
    """Load, fail-closed-validate, and kernel-issue an Order Construction"""
    raw = load_mapping(path, "order construction policy")
    try:
        document = OrderConstructionPolicyDocument.model_validate(raw)
    except ValidationError as exc:
        raise VenuePolicyConfigError(
            render_validation_error(exc, path, "order construction policy")
        ) from exc

    canonicalization_version = document.runtime.canonicalization_version
    # SAFETY: a document canonicalized under a different scheme version would digest to a value this process can never reproduce, so every later integrity check would read as tampering (plan §2 decision 6)
    if canonicalization_version != scheme.version:
        raise VenuePolicyConfigError(
            f"{path}: _runtime.canonicalization_version {canonicalization_version!r} "
            f"!= the injected compose scheme's version {scheme.version!r} — refusing "
            "(plan §2 decision 6)"
        )

    policy = OrderConstructionPolicy.issue(
        scheme=scheme,
        policy_id=document.policy_id,
        policy_generation=document.policy_generation,
        policy_version=document.model_view.policy_version,
        signer_identity=document.signer_identity,
        approval_identity=document.approval_identity,
        evidence_package_ref=document.evidence_package_ref,
    )
    assert isinstance(policy, OrderConstructionPolicy)
    check_canonical_digest(raw, path, policy.canonical_digest, "policy")

    wire_codec = document.runtime.wire_codec
    return LoadedOrderConstructionPolicy(
        policy=policy,
        canonicalization_version=canonicalization_version,
        wire_codec_kind=None if wire_codec is None else wire_codec.kind,
        wire_fields=(
            frozenset() if wire_codec is None else frozenset(wire_codec.wire_fields)
        ),
        construction_generation=document.construction_generation,
        construction_rules=_build_construction_rules(
            document.runtime.construction,
            environment=document.scope.environments[0],
            order_type=document.scope.order_types[0],
            account=document.scope.accounts[0],
            instrument=document.scope.instruments[0],
        ),
    )
