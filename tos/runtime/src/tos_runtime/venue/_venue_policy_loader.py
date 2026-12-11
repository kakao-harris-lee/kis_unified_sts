"""tos_runtime.venue._venue_policy_loader — the Venue Constraint Policy half"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator, model_validator
from tos.canonical import CanonicalizationScheme
from tos.egressgw import VenueQuantityConstraint
from tos.ioc import QuantityUnitKind
from tos.venue import (
    ActionPhaseAdmission,
    ConstraintClass,
    ConstraintDependencyClosure,
    DependencyEdge,
    PriceBandTick,
    VenueConstraintPolicy,
    VenueShapeConstraints,
)

from tos_runtime.venue._policy_primitives import (
    AcceptedSchemaVersion,
    ActionClassToken,
    FilledStr,
    FilledStrList,
    IssuedStatus,
    NonEmptyStr,
    PolicyDocumentModel,
    PositiveInt,
    SingletonScopeList,
    TemplateMapping,
    TemplateRuleList,
    VenuePolicyConfigError,
    check_canonical_digest,
    enum_token,
    load_mapping,
    render_validation_error,
)
from tos_runtime.venue.band_journal import (
    BAND_SOURCE_KIND_PRODUCER_JOURNAL,
    ProducerJournalBandSource,
)
from tos_runtime.venue.band_source import (
    BAND_SOURCE_BOUND_TRADING_DATE_KST,
    BAND_SOURCE_FAILURE_UNKNOWN,
    BAND_SOURCE_READ_ON_TOKENS,
    BandSourceConfig,
    band_source_digest,
)

__all__ = [
    "VENUE_POLICY_CONFIG_NAME",
    "VenuePolicyScope",
    "LoadedVenuePolicy",
    "load_venue_constraint_policy",
]

VENUE_POLICY_CONFIG_NAME = "venue_constraint_policy.yaml"

_NULLABLE_SHAPE_BOUNDS: tuple[str, ...] = (
    "price_min",
    "price_max",
    "tick_size",
    "lot_size",
    "min_quantity",
    "max_quantity",
)

_BAND_SOURCE_KINDS: frozenset[str] = frozenset({BAND_SOURCE_KIND_PRODUCER_JOURNAL})

VenueArtifactType = Literal["VENUE_CONSTRAINT_POLICY"]

ConstraintClassToken = Annotated[ConstraintClass, enum_token(ConstraintClass)]

QuantityUnitToken = Annotated[QuantityUnitKind, enum_token(QuantityUnitKind)]


@dataclass(frozen=True)
class VenuePolicyScope:
    """The structured venue policy scope (plan §4.1, corrected field set —"""

    environment: str
    broker: str
    account: str
    venue: str
    market_segment: str
    instrument: str
    instrument_class: str
    currency: str | None
    quantity_unit: QuantityUnitKind


@dataclass(frozen=True)
class LoadedVenuePolicy:
    """A loaded, kernel-issued Venue Constraint Policy plus its structured"""

    policy: VenueConstraintPolicy
    scope: VenuePolicyScope
    quantity_constraint: VenueQuantityConstraint
    null_shape_bounds: tuple[str, ...]
    band_source: BandSourceConfig | None = None
    band_source_digest: str | None = None
    price_scale: int | None = None


class ScopeBlock(PolicyDocumentModel):
    """``scope`` — the one deployment coordinate this policy is approved for."""

    environments: SingletonScopeList
    safety_cells: list[str]
    brokers: SingletonScopeList
    accounts: SingletonScopeList
    venues: SingletonScopeList
    market_segments: SingletonScopeList
    instruments: SingletonScopeList
    contracts: list[str]
    action_classes: list[ActionClassToken]


class AdmittingPhaseRuleRow(PolicyDocumentModel):
    """One ``_model_view.admitting_phase_rules`` row."""

    action: ActionClassToken
    admitting_phases: list[str]


class DependencyEdgeRow(PolicyDocumentModel):
    """One ``_model_view.dependency_closure.edges`` row."""

    node: FilledStr
    dependents: FilledStrList


class DependencyClosureBlock(PolicyDocumentModel):
    """``_model_view.dependency_closure``."""

    edges: list[DependencyEdgeRow]


class PriceBandTickRow(PolicyDocumentModel):
    """One rung of the per-price-band tick ladder."""

    band_min: PositiveInt
    band_max: int
    tick: PositiveInt

    @model_validator(mode="after")
    def _rung_is_non_empty(self) -> PriceBandTickRow:
        # SAFETY: band_min > band_max names an empty rung, so every price it was meant to govern falls through to another rung's tick and an off-grid order is admitted
        if self.band_min > self.band_max:
            raise ValueError("band_min > band_max")
        return self


class ShapeConstraintsBlock(PolicyDocumentModel):
    """``_model_view.shape_constraints`` — the kernel's venue shape bounds, as declared."""

    price_min: int | None
    price_max: int | None
    tick_size: int | None
    lot_size: int | None
    min_quantity: int | None
    max_quantity: int | None
    price_band_ticks: list[PriceBandTickRow] | None = None
    allowed_order_types: list[str]
    allowed_tifs: list[str]
    allowed_sides: list[str]
    allowed_position_effects: list[str]

    @field_validator("price_band_ticks")
    @classmethod
    def _table_is_declared_or_absent(
        cls, rows: list[PriceBandTickRow] | None
    ) -> list[PriceBandTickRow] | None:
        # SAFETY: an empty list is not "no table" — it would leave every price without a rung while the ladder rule below still forces the flat tick to null
        if rows is not None and not rows:
            raise ValueError("must be a non-empty list of rows, or null for no table")
        return rows

    @model_validator(mode="after")
    def _ladder_rules(self) -> ShapeConstraintsBlock:
        rows = self.price_band_ticks
        if rows is None:
            return self
        # SAFETY: the table governs every price, so a surviving flat tick_size would be a second, disagreeing grid for the same order
        if self.tick_size is not None:
            raise ValueError(
                "_model_view.shape_constraints.price_band_ticks is declared AND "
                f"tick_size carries a literal ({self.tick_size!r}) — the table governs "
                "every price, so tick_size must be null"
            )
        # SAFETY: overlapping or descending rungs make the tick for a price depend on row order, so the same price resolves to two different grids
        for index in range(1, len(rows)):
            if rows[index].band_min <= rows[index - 1].band_max:
                raise ValueError(
                    f"price_band_ticks[{index}] overlaps or precedes row {index - 1} — "
                    "rows must be ascending and disjoint"
                )
        return self


class ModelViewBlock(PolicyDocumentModel):
    """``_model_view`` — the kernel-issued half of the venue policy."""

    admitting_phase_rules: list[AdmittingPhaseRuleRow]
    required_constraint_classes: list[ConstraintClassToken]
    shape_constraints: ShapeConstraintsBlock
    dependency_closure: DependencyClosureBlock


class BandSourceBlock(PolicyDocumentModel):
    """``_runtime.band_source`` — the declared broker price-band source (plan §4.1)."""

    kind: FilledStr
    instrument: FilledStr
    price_scale: PositiveInt
    bound: FilledStr
    read_on: list[str]
    failure: FilledStr
    band_journal_path: FilledStr
    approved_source_prefixes: list[str]

    @field_validator("kind")
    @classmethod
    def _kind_has_a_reader(cls, kind: str) -> str:
        # SAFETY: the runtime has no reader for any other kind, and a declared-but-unreadable source boots as "band always None", indistinguishable from a broker outage
        if kind not in _BAND_SOURCE_KINDS:
            raise ValueError(f"{kind!r} is not one of {sorted(_BAND_SOURCE_KINDS)!r}")
        return kind

    @field_validator("bound")
    @classmethod
    def _bound_is_implemented(cls, bound: str) -> str:
        # SAFETY: the trading-date bond (plan §4.4a) is the only invalidation this runtime implements, so any other declared bond would never fire
        if bound != BAND_SOURCE_BOUND_TRADING_DATE_KST:
            raise ValueError(f"{bound!r} is not {BAND_SOURCE_BOUND_TRADING_DATE_KST!r}")
        return bound

    @field_validator("failure")
    @classmethod
    def _failure_is_implemented(cls, failure: str) -> str:
        # SAFETY: every read/validation failure is band None and therefore kernel UNKNOWN (plan §4.6); declaring another response would promise a fallback that does not exist
        if failure != BAND_SOURCE_FAILURE_UNKNOWN:
            raise ValueError(f"{failure!r} is not {BAND_SOURCE_FAILURE_UNKNOWN!r}")
        return failure

    @field_validator("read_on")
    @classmethod
    def _read_on_is_implemented(cls, read_on: list[str]) -> list[str]:
        # SAFETY: a token outside that set names a read instant nothing implements (plan §4.3), and an empty list reads the band never
        if not read_on or set(read_on) - BAND_SOURCE_READ_ON_TOKENS:
            raise ValueError(
                f"{read_on!r} must be a non-empty subset of "
                f"{sorted(BAND_SOURCE_READ_ON_TOKENS)!r}"
            )
        return read_on

    @field_validator("approved_source_prefixes")
    @classmethod
    def _prefixes_approve_a_named_writer(cls, prefixes: list[str]) -> list[str]:
        # SAFETY: an empty list approves no writer (so the band is permanently absent) and an empty ENTRY approves every one of them (2026-10-15 plan §3.4 C1)
        if not prefixes or any(not prefix.strip() for prefix in prefixes):
            raise ValueError(
                f"{prefixes!r} must be a non-empty list of non-empty strings"
            )
        return prefixes


class RuntimeBlock(PolicyDocumentModel):
    """``_runtime`` — the runtime-only completion of the kernel-issued policy."""

    instrument_class: NonEmptyStr
    quantity_unit: QuantityUnitToken
    currency: str | None
    price_scale: PositiveInt | None = None
    band_source: BandSourceBlock | None = None

    @model_validator(mode="after")
    def _price_scale_is_filled_where_it_is_read(self) -> RuntimeBlock:
        # SAFETY: an explicit `price_scale: null` is an unfilled leaf, not "no scale" — admitting it would leave band and order price compared in units nobody declared
        if self.price_scale is None and "price_scale" in self.model_fields_set:
            raise ValueError("_runtime.price_scale must be a positive int, not null")
        if self.band_source is not None and self.price_scale is None:
            raise ValueError(
                "_runtime.price_scale must be a positive int — a band source cannot be "
                "enabled with an absent value here (plan §4.1)"
            )
        return self


class VenueConstraintPolicyDocument(PolicyDocumentModel):
    """The whole ``venue_constraint_policy.yaml`` INSTANCE document."""

    artifact_type: VenueArtifactType
    schema_version: AcceptedSchemaVersion
    policy_id: FilledStr
    policy_generation: int
    canonical_digest: str
    # SAFETY: a DRAFT (or any other non-ISSUED) policy records a decision still under review — activating one would send orders under constraints nobody approved
    status: IssuedStatus
    approved_by: TemplateRuleList
    effective_from: str | None
    review_due: str | None
    scope: ScopeBlock
    approved_sources: TemplateRuleList
    source_continuity_rules: TemplateRuleList
    session_phase_state_machines: TemplateRuleList
    halt_suspension_and_tradability_rules: TemplateRuleList
    instrument_and_contract_rules: TemplateRuleList
    price_band_tick_and_lot_rules: TemplateRuleList
    quantity_notional_and_rounding_rules: TemplateRuleList
    order_type_time_in_force_and_routing_rules: TemplateRuleList
    account_permission_rules: TemplateRuleList
    margin_collateral_and_buying_power_rules: TemplateRuleList
    borrow_locate_and_short_sale_rules: TemplateRuleList
    settlement_currency_and_expiration_rules: TemplateRuleList
    broker_capability_requirements: TemplateRuleList
    corroboration_and_independence_rules: TemplateRuleList
    dependency_and_invalidation_rules: TemplateRuleList
    conservative_failure_responses: TemplateRuleList
    protective_only_restrictions: TemplateRuleList
    residual_risks: TemplateRuleList
    authority: TemplateMapping
    evidence: TemplateMapping
    model_view: ModelViewBlock = Field(alias="_model_view")
    runtime: RuntimeBlock = Field(alias="_runtime")

    @model_validator(mode="after")
    def _cross_block_bonds(self) -> VenueConstraintPolicyDocument:
        scope_action_classes = frozenset(self.scope.action_classes)
        for rule in self.model_view.admitting_phase_rules:
            # SAFETY: a policy that admits an action outside its own declared scope would authorize sending in a coordinate the approval never covered
            if rule.action not in scope_action_classes:
                raise ValueError(
                    "_model_view.admitting_phase_rules declares action "
                    f"{rule.action!r} which is not in scope.action_classes "
                    f"{sorted(a.value for a in scope_action_classes)!r} — a policy "
                    "may not admit an action outside its own declared scope"
                )
        band_source = self.runtime.band_source
        if band_source is None:
            return self
        shape = self.model_view.shape_constraints
        # SAFETY: two sources for one bound — the band source fills price_min/price_max, so a surviving literal would silently win or lose depending on read order
        if shape.price_min is not None or shape.price_max is not None:
            raise ValueError(
                "_runtime.band_source is declared AND "
                "_model_view.shape_constraints.price_min/price_max carry literals "
                f"({shape.price_min!r}/{shape.price_max!r}) — two sources "
                "for one bound; the band source fills them, so the literals must be null"
            )
        # SAFETY: a band read for one contract folded onto another contract's policy is the "wrong contract/account mapping" of ADR-002-019:357
        if band_source.instrument != self.scope.instruments[0]:
            raise ValueError(
                f"_runtime.band_source.instrument {band_source.instrument!r} != "
                f"scope.instruments' sole element {self.scope.instruments[0]!r} — a band "
                "read for one contract would be folded onto another contract's policy "
                "(plan §4.4b)"
            )
        # SAFETY: a disagreeing scale compares the band and the order price in different units (plan §4.1 가격 척도)
        if self.runtime.price_scale != band_source.price_scale:
            raise ValueError(
                f"_runtime.price_scale {self.runtime.price_scale!r} != "
                f"_runtime.band_source.price_scale {band_source.price_scale!r} — the band "
                "and the order price would be compared in different units"
            )
        return self


def _as_decimal(value: int | None) -> Decimal | None:
    """``VenueShapeConstraints``'s numeric bounds are plain ``int`` (venue is"""
    return None if value is None else Decimal(value)


def _scope_identity(scope: VenuePolicyScope) -> str:
    """The composed scope identity string the kernel ``VenueConstraintPolicy"""
    return "/".join(
        (
            scope.environment,
            scope.broker,
            scope.account,
            scope.venue,
            scope.market_segment,
            scope.instrument,
        )
    )


def _build_scope(document: VenueConstraintPolicyDocument) -> VenuePolicyScope:
    scope = document.scope
    return VenuePolicyScope(
        environment=scope.environments[0],
        broker=scope.brokers[0],
        account=scope.accounts[0],
        venue=scope.venues[0],
        market_segment=scope.market_segments[0],
        instrument=scope.instruments[0],
        instrument_class=document.runtime.instrument_class,
        currency=document.runtime.currency,
        quantity_unit=document.runtime.quantity_unit,
    )


def _build_shape_constraints(
    block: ShapeConstraintsBlock,
) -> tuple[VenueShapeConstraints, tuple[str, ...]]:
    price_band_ticks = (
        None
        if block.price_band_ticks is None
        else tuple(
            PriceBandTick(band_min=row.band_min, band_max=row.band_max, tick=row.tick)
            for row in block.price_band_ticks
        )
    )
    null_bounds = tuple(
        name
        for name in _NULLABLE_SHAPE_BOUNDS
        if getattr(block, name) is None
        and not (name == "tick_size" and price_band_ticks is not None)
    )
    constraints = VenueShapeConstraints(
        price_min=block.price_min,
        price_max=block.price_max,
        tick_size=block.tick_size,
        price_band_ticks=price_band_ticks,
        lot_size=block.lot_size,
        min_quantity=block.min_quantity,
        max_quantity=block.max_quantity,
        allowed_order_types=frozenset(block.allowed_order_types),
        allowed_tifs=frozenset(block.allowed_tifs),
        allowed_sides=frozenset(block.allowed_sides),
        allowed_position_effects=frozenset(block.allowed_position_effects),
    )
    return constraints, null_bounds


def _build_band_source(block: BandSourceBlock | None) -> BandSourceConfig | None:
    if block is None:
        return None
    return ProducerJournalBandSource(
        kind=block.kind,
        instrument=block.instrument,
        price_scale=block.price_scale,
        bound=block.bound,
        read_on=tuple(block.read_on),
        failure=block.failure,
        band_journal_path=block.band_journal_path,
        approved_source_prefixes=tuple(block.approved_source_prefixes),
    )


def load_venue_constraint_policy(
    path: Path,
    *,
    scheme: CanonicalizationScheme,
) -> LoadedVenuePolicy:
    """Load, fail-closed-validate, and kernel-issue a Venue Constraint Policy"""
    raw = load_mapping(path, "venue constraint policy")
    try:
        document = VenueConstraintPolicyDocument.model_validate(raw)
    except ValidationError as exc:
        raise VenuePolicyConfigError(
            render_validation_error(exc, path, "venue constraint policy")
        ) from exc

    scope = _build_scope(document)
    shape_constraints, null_bounds = _build_shape_constraints(
        document.model_view.shape_constraints
    )
    band_source = _build_band_source(document.runtime.band_source)

    policy = VenueConstraintPolicy.issue(
        scheme=scheme,
        policy_id=document.policy_id,
        policy_generation=document.policy_generation,
        scope=_scope_identity(scope),
        admitting_phase_rules=tuple(
            ActionPhaseAdmission(
                action=rule.action, admitting_phases=frozenset(rule.admitting_phases)
            )
            for rule in document.model_view.admitting_phase_rules
        ),
        required_constraint_classes=frozenset(
            document.model_view.required_constraint_classes
        ),
        shape_constraints=shape_constraints,
        dependency_closure=ConstraintDependencyClosure(
            edges=tuple(
                DependencyEdge(node=edge.node, dependents=frozenset(edge.dependents))
                for edge in document.model_view.dependency_closure.edges
            )
        ),
    )
    assert isinstance(policy, VenueConstraintPolicy)
    check_canonical_digest(raw, path, policy.canonical_digest, "policy")

    return LoadedVenuePolicy(
        policy=policy,
        scope=scope,
        quantity_constraint=VenueQuantityConstraint(
            lot_size=_as_decimal(shape_constraints.lot_size),
            min_quantity=_as_decimal(shape_constraints.min_quantity),
            max_quantity=_as_decimal(shape_constraints.max_quantity),
            quantity_unit=scope.quantity_unit,
        ),
        null_shape_bounds=null_bounds,
        band_source=band_source,
        band_source_digest=(
            None if band_source is None else band_source_digest(band_source)
        ),
        price_scale=document.runtime.price_scale,
    )
