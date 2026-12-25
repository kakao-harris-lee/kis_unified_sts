"""Replay's simulated position and its one fill model (plan P4 §2 D7)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError
from tos.canonical import (
    EV_L1_PROVISIONAL_VERSION,
    ArtifactIntegrityError,
    CanonicalizationScheme,
    get_scheme,
)
from tos.dsl import (
    ContextValue,
    ContextValueView,
    PositionContext,
    PositionSide,
    ScalarValue,
    flat_position_context,
    project_position_context,
)
from tos.egressgw import (
    AdmittedPriceObservation,
    DerivationOutcome,
    ProposedConstructionEnvelope,
    SizingBound,
    VenueQuantityConstraint,
    derive_order_size,
    resolve_field_per_unit_risk,
)
from tos.engine import CAPSULE_CONTEXT_SOURCE
from tos.ioc import QuantityUnitKind
from tos_runtime.compose._construction_config import (
    CONSTRUCTION_CONFIG_NAME,
    ConstructionConfigError,
    load_construction_config,
)
from tos_runtime.compose._marketfeed_wiring import (
    MarketFeedConfigError,
    load_position_context_config,
)
from tos_runtime.marketfeed.ports import PositionContextReason
from tos_runtime.venue import (
    ORDER_CONSTRUCTION_POLICY_CONFIG_NAME,
    VenuePolicyConfigError,
    load_order_construction_policy,
)

from ._base import Cp3RunnerRefusal
from .conservative_fill import (
    FILL_MODEL_CONSERVATIVE,
    LIMIT_UNFILLED,
    UNFILLED_REASONS,
    ConservativeFillPlan,
    resolve_fill,
)

__all__ = [
    "CARRIES_ACROSS_SESSIONS",
    "DECLARED_UNIT_SOURCE",
    "DEFAULT_UNIT_SOURCE",
    "ENTRY_PRICE_BASIS",
    "ENTRY_PRICE_BASIS_NOTE",
    "ENTRY_SIZE_DENIED",
    "ENTRY_UNIT_UNAVAILABLE",
    "FIELD_UNIT_SOURCE",
    "FILL_MODEL",
    "FILL_MODEL_NEXT_BAR",
    "FILL_MODEL_SAME_BAR",
    "FILL_DAY_BOUNDARY",
    "FILL_PRICE_UNUSABLE",
    "GAP_EXIT_FIRST_VISIBLE_BAR",
    "GAP_FILL_AFTER_SKIPPED_BARS",
    "GAP_REENTRY_NEXT_BAR",
    "NEXT_BAR_FILL_MODEL",
    "POSITION_MODE_RECORDED",
    "POSITION_MODE_SIMULATED",
    "RESEARCH_FILL_NOTE",
    "SAME_BAR_FILL",
    "SCHEME",
    "FillModel",
    "PositionSimulation",
    "RoundTrip",
    "SimulationConfig",
    "fill_model_for",
    "load_simulation_config",
]

SCHEME: CanonicalizationScheme = get_scheme(EV_L1_PROVISIONAL_VERSION)

POSITION_MODE_SIMULATED = "simulated"

POSITION_MODE_RECORDED = "recorded"

ENTRY_PRICE_BASIS = "ORDER"

GAP_REENTRY_NEXT_BAR = "reentry_next_bar"

GAP_EXIT_FIRST_VISIBLE_BAR = "exit_first_visible_bar"

GAP_FILL_AFTER_SKIPPED_BARS = "fill_after_skipped_bars"

FILL_MODEL = (
    "체결 모델 하나: ACTION · FLAT 결정은 그 봉의 price_field_key 값에 전량 체결되고, "
    "그 결과 포지션은 다음 봉부터 보인다(라이브도 그 봉의 결정 전에 포지션을 읽는다). "
    "라이브에는 이 모델에 없는 공백이 있다 — 전송이 미결인 동안(진입을 보내고 체결 정산 "
    "전, 청산을 보내고 정산 전) 그 봉은 포지션 이름공간을 아예 싣지 않아 side EQ FLAT "
    "진입 가드까지 포함해 포지션을 읽는 규칙이 전부 거짓이고(계획 §2 D3), 체결되지 않는 "
    "지정가는 라이브에서 포지션이 되지 않는다. 그래서 시뮬레이션이 보이는 «포지션이 처음 "
    "보인 봉의 청산»과 «청산 다음 봉의 재진입»은 라이브가 미루거나 아예 내지 않을 "
    f"결정이고, 그 수가 {GAP_EXIT_FIRST_VISIBLE_BAR} · {GAP_REENTRY_NEXT_BAR} 다."
)

FILL_MODEL_SAME_BAR = "same_bar_price"

FILL_MODEL_NEXT_BAR = "next_bar_price"

FILL_PRICE_UNUSABLE = "fill_price_unusable"

FILL_DAY_BOUNDARY = "day_boundary"

# SAFETY: 참고 모델의 두 이름은 tools/tos_cp3/hypothetical_pnl.py::ASSUMPTIONS 의 사본이다(수입 방화벽이 두 트리를 가른다) — 달라지면 같은 리플레이의 포지션 줄과 손익 블록이 서로 다른 체결 모델을 말한다
ASSUMPTION_FILL_AT_DECISION_BAR_CLOSE = "FILL_AT_DECISION_BAR_CLOSE"

ASSUMPTION_FILL_ALWAYS = "FILL_ALWAYS_ASSUMED"

ASSUMPTION_FILL_AT_NEXT_BAR = "FILL_AT_NEXT_BAR"

ASSUMPTION_FILL_AT_LIMIT = "FILL_AT_LIMIT_WITH_PENETRATION_AND_ADVERSE_SLIPPAGE"

ASSUMPTION_FILL_NOT_ASSUMED = "FILL_NOT_ASSUMED_UNFILLED_COUNTED"

# SAFETY: 체결과 무관한 나머지 가정도 같은 사본이다 — 보수 모델은 체결가가 불리한 틱을 이미 담으므로 그 목록에서 NO_SLIPPAGE 를 뺀다(남겨 두면 같은 줄에 «슬리피지 없음» 과 «불리한 슬리피지» 가 나란히 찍힌다)
ASSUMPTION_NO_SLIPPAGE = "NO_SLIPPAGE"

_OTHER_ASSUMPTIONS = ("NO_FEES", "ONE_CONTRACT", "ONE_POSITION_AT_A_TIME")

RESEARCH_FILL_NOTE = (
    "거래일 경계를 넘는 보류 결정은 체결하지 않고 "
    f"{FILL_DAY_BOUNDARY} 로 센다 — 라이브가 보내는 DAY 주문은 그날 장 마감에 만료되므로, "
    "어느 날 마지막 봉의 결정을 다음 거래일 첫 봉에 체결하면 라이브가 내지 않을 체결이 된다. "
    "보수 시나리오의 재호가도 여기서 끝난다(다시 걸려면 라이브가 새 주문을 내야 한다). "
    "거래일은 봉의 KST 달력 날짜다 — 주간 세션(선물 08:45, 주식 09:00 시작)만 "
    "리플레이하므로 세션과 날짜가 같고, 자정을 넘는 야간 세션을 담게 되면 이 비교부터 "
    "고쳐야 한다. "
    f"저널에 빠진 봉이 있으면 t+1 은 1분 뒤가 아니라 저널의 다음 봉이다 — 그 체결은 막지 "
    f"않고 {GAP_FILL_AFTER_SKIPPED_BARS} 로 따로 센다. "
    "포지션이 처음 보이는 봉의 bars_held 는 참고 모델에서 1, 연구 모델에서 0 이다(체결이 한 "
    "봉 늦으므로) — bars_held >= N 규칙은 연구 모델에서 한 봉 늦게 발화한다. 출하 트리에는 "
    "그런 규칙이 없어 오늘 영향받는 결정은 없다."
)

NEXT_BAR_FILL_MODEL = (
    "연구용 체결 모델(계획 §4.3): 봉 t 의 ACTION · FLAT 결정은 그 봉에서 체결되지 않고 "
    "다음 봉 t+1 의 {field} 값에 전량 체결된다 — 그 필드가 시가면 계획이 말하는 «다음 봉 "
    "시가» 모델이고, 다른 필드를 주면 그 필드의 값이다. 체결된 포지션은 체결 봉 t+1 "
    "부터 보인다. 마지막 봉의 결정은 체결할 다음 봉이 없어 미체결로 남고, t+1 에 그 "
    f"필드 값이 쓸 수 없으면 그 결정은 {FILL_PRICE_UNUSABLE} 로 세고 버린다(나중 봉에 "
    "체결하지 않는다). unrealized 는 이 모델에서도 트리가 선언한 price_field_key 로 "
    "재고, entry_price_basis 는 ORDER 그대로다 — 규칙이 읽는 이름공간의 모양을 모델이 "
    "바꾸지 않게 하려는 것이고, 그래서 두 모델의 차이는 체결 «가격» 뿐이다. 실제 TOS 는 "
    "LIMIT 를 보내므로 이 모델은 미체결 · 부분 체결 · 재지정을 아직 보지 않는다(그것은 "
    "보수 시나리오의 일이고, 그것 없이는 Gate 3 를 열지 않는다). 라이브와의 공백은 "
    f"{GAP_EXIT_FIRST_VISIBLE_BAR} · {GAP_REENTRY_NEXT_BAR} 로 참고 모델과 같게 센다."
)

ENTRY_PRICE_BASIS_NOTE = (
    "entry_price_basis 는 시뮬레이션에서 언제나 ORDER(그 봉의 지정가)다 — 라이브는 "
    "FULL_FILL 을 관측하면 EXECUTION(브로커 평균 체결가)으로 바꿔 쓰므로, 같은 봉에서도 "
    "unrealized_bp 를 다른 진입가에서 재게 된다."
)

CARRIES_ACROSS_SESSIONS = (
    "시뮬레이션 포지션은 세션 경계에서 초기화되지 않는다 — 주식 스윙은 라이브에서도 "
    "다음 날로 넘어가고 bars_held 는 벽시계로 센다(계획 §11 #3)."
)

DECLARED_UNIT_SOURCE = "order_construction_policy risk_budget/per_unit_risk"

FIELD_UNIT_SOURCE = "order_construction_policy risk_budget/per_unit_risk_field_key"

DEFAULT_UNIT_SOURCE = "replay default (one unit)"

ENTRY_UNIT_UNAVAILABLE = "entry_unit_unavailable"

ENTRY_SIZE_DENIED = "entry_size_denied"

ACTION_KIND = "ACTION"

FLAT_KIND = "FLAT"

_DEFAULT_UNIT = 1

_SOURCE_REF_PREFIX = "replay:"

# SAFETY: the stand-in quantity unit is the SAME object on the bound and on the venue constraint, so the kernel's unit-agreement check passes without replay naming a unit it has not read — it loads no venue policy, and printing a market fact nothing on disk says would be a claim about the venue
_SIMULATED_QUANTITY_UNIT = QuantityUnitKind.BASE_UNIT

_UNREADABLE_POLICY: tuple[type[Exception], ...] = (
    VenuePolicyConfigError,
    ArtifactIntegrityError,
    OSError,
    ValueError,
)


@dataclass(frozen=True)
class FillModel:
    """Which bar's which field one simulated decision is filled at."""

    name: str
    price_field_key: str | None
    note: str
    plan: ConservativeFillPlan | None = None

    @property
    def fills_next_bar(self) -> bool:
        """Whether a decision waits for the next bar instead of filling on its own."""
        return self.price_field_key is not None or self.plan is not None

    @property
    def pnl_assumptions(self) -> tuple[str, ...]:
        """이 모델이 손익 블록에 싣는 가정 이름 — 체결에 관한 두 줄만 모델을 따른다."""
        if self.plan is not None:
            return (
                ASSUMPTION_FILL_AT_LIMIT,
                ASSUMPTION_FILL_NOT_ASSUMED,
                *_OTHER_ASSUMPTIONS,
            )
        if self.price_field_key is None:
            return (
                ASSUMPTION_FILL_AT_DECISION_BAR_CLOSE,
                ASSUMPTION_FILL_ALWAYS,
                ASSUMPTION_NO_SLIPPAGE,
                *_OTHER_ASSUMPTIONS,
            )
        return (
            f"{ASSUMPTION_FILL_AT_NEXT_BAR}_{self.price_field_key.upper()}",
            ASSUMPTION_FILL_NOT_ASSUMED,
            ASSUMPTION_NO_SLIPPAGE,
            *_OTHER_ASSUMPTIONS,
        )

    def as_json(self) -> dict[str, object]:
        """The model facts every report carries, so no table is read as the other model's."""
        return {
            "fill_model_id": self.name,
            "fill_price_field_key": self.price_field_key,
            "fill_model": self.note,
            "fill_pnl_assumptions": list(self.pnl_assumptions),
            "conservative_fill": (
                None if self.plan is None else self.plan.model_dump(mode="json")
            ),
        }


SAME_BAR_FILL = FillModel(
    name=FILL_MODEL_SAME_BAR, price_field_key=None, note=FILL_MODEL
)


def fill_model_for(
    next_bar_fill_field: str | None = None,
    conservative: ConservativeFillPlan | None = None,
) -> FillModel:
    """The fill model this run uses — the reference one unless a research model is asked for."""
    if conservative is not None:
        return FillModel(
            name=FILL_MODEL_CONSERVATIVE,
            price_field_key=None,
            note=f"{conservative.note()} {RESEARCH_FILL_NOTE}",
            plan=conservative,
        )
    if next_bar_fill_field is None:
        return SAME_BAR_FILL
    return FillModel(
        name=FILL_MODEL_NEXT_BAR,
        price_field_key=next_bar_fill_field,
        note=(
            f"{NEXT_BAR_FILL_MODEL.format(field=next_bar_fill_field)} "
            f"{RESEARCH_FILL_NOTE}"
        ),
    )


@dataclass(frozen=True)
class SimulationConfig:
    """What the tree declares that the simulated position stands on."""

    price_field_key: str
    bar_interval_ms: int
    held_qty: int | None
    held_qty_source: str
    risk_budget: int | None = None
    per_unit_risk_field_key: str | None = None
    sizing_bound: SizingBound | None = None

    def as_json(self, fill: FillModel = SAME_BAR_FILL) -> dict[str, object]:
        """The facts the report publishes so a reader can check the fill model."""
        return {
            "price_field_key": self.price_field_key,
            "bar_interval_ms": self.bar_interval_ms,
            "held_qty": self.held_qty,
            "held_qty_source": self.held_qty_source,
            "risk_budget": self.risk_budget,
            "per_unit_risk_field_key": self.per_unit_risk_field_key,
            "entry_price_basis": ENTRY_PRICE_BASIS,
            "entry_price_basis_note": ENTRY_PRICE_BASIS_NOTE,
            "carries_across_sessions": CARRIES_ACROSS_SESSIONS,
            **fill.as_json(),
        }


@dataclass(frozen=True)
class RoundTrip:
    """One simulated round trip — the fill pair the hypothetical PnL also counts."""

    entry_raw_event_id: str
    entry_time_kst: str
    entry_rule_id: str | None
    entry_price: int
    held_qty: int
    exit_raw_event_id: str
    exit_time_kst: str
    exit_rule_id: str | None
    exit_price: int
    bars_held: int
    unrealized: int
    unrealized_bp: int

    def as_json(self) -> dict[str, object]:
        """One round trip as JSON-native fields."""
        return {
            "entry_raw_event_id": self.entry_raw_event_id,
            "entry_time_kst": self.entry_time_kst,
            "entry_rule_id": self.entry_rule_id,
            "entry_price": self.entry_price,
            "held_qty": self.held_qty,
            "exit_raw_event_id": self.exit_raw_event_id,
            "exit_time_kst": self.exit_time_kst,
            "exit_rule_id": self.exit_rule_id,
            "exit_price": self.exit_price,
            "bars_held": self.bars_held,
            "unrealized": self.unrealized,
            "unrealized_bp": self.unrealized_bp,
        }


@dataclass(frozen=True)
class _OpenFill:
    """The simulated entry a later FLAT decision closes."""

    raw_event_id: str
    time_kst: str
    rule_id: str | None
    price: int
    held_qty: int
    as_of_ms: int
    ordinal: int


@dataclass(frozen=True)
class _PendingFill:
    """The decision one bar made, waiting for the next bar's fill price."""

    decision_kind: str
    rule_id: str | None
    held_qty: int | None
    decided_raw_event_id: str
    decided_time_kst: str
    decided_session_day: str
    limit_price: int
    armed_as_of_ms: int
    reprices_left: int = 0

    def as_json(self) -> dict[str, object]:
        """The decision no bar filled, as the report publishes it."""
        return {
            "decision_kind": self.decision_kind,
            "rule_id": self.rule_id,
            "held_qty": self.held_qty,
            "decided_raw_event_id": self.decided_raw_event_id,
            "decided_time_kst": self.decided_time_kst,
            "decided_session_day": self.decided_session_day,
            "limit_price": self.limit_price,
        }


def _exact_positive_int(value: object) -> int | None:
    """``value`` as a positive int, only when it already IS one (no coercion)."""
    if type(value) is not int or value <= 0:
        return None
    return value


def _exact_quotient(budget: Decimal, per_unit: Decimal) -> int | None:
    """``budget / per_unit`` only when it already IS a positive integer (no rounding)."""
    if per_unit == 0:
        return None
    # SAFETY: the FIXED-N path takes only an EXACT positive integer quotient and otherwise stands in one unit — it is a known simplification that skips the authored lot policy and the quantity bounds (the field path below runs live's own derivation instead), and rounding a fractional quotient here would be a second sizing model whose held_qty a rule can read and disagree with what live sends
    raw: Decimal = budget / per_unit
    if raw <= 0 or raw != raw.to_integral_value():
        return None
    return int(raw)


@dataclass(frozen=True)
class _DeclaredSizing:
    """Where one simulated fill's quantity comes from — a fixed N, or a per-bar field."""

    held_qty: int | None
    source: str
    risk_budget: int | None = None
    per_unit_risk_field_key: str | None = None
    sizing_bound: SizingBound | None = None


def _declared_sizing(
    config_dir: Path, *, scheme: CanonicalizationScheme
) -> _DeclaredSizing:
    """The quantity one simulated fill holds, and where that number came from."""
    path = config_dir / ORDER_CONSTRUCTION_POLICY_CONFIG_NAME
    try:
        bound = load_order_construction_policy(
            path, scheme=scheme
        ).construction_rules.sizing_bound
    except _UNREADABLE_POLICY:
        return _DeclaredSizing(_DEFAULT_UNIT, DEFAULT_UNIT_SOURCE)
    budget, per_unit = bound.risk_budget, bound.per_unit_risk
    field_key = bound.per_unit_risk_field_key
    if field_key is not None:
        # SAFETY: the WHOLE loaded bound is carried, not just the budget — live sizes every entry inside this envelope's lot policy, quantity floor/ceiling and notional ceiling, so a replay that divided the budget alone would stand in a quantity live denies, and a rule would read a holding live never had
        return _DeclaredSizing(
            None,
            FIELD_UNIT_SOURCE,
            None if budget is None else int(budget),
            field_key,
            bound,
        )
    if budget is None or per_unit is None:
        return _DeclaredSizing(_DEFAULT_UNIT, DEFAULT_UNIT_SOURCE)
    quantity = _exact_quotient(budget, per_unit)
    if quantity is None:
        return _DeclaredSizing(_DEFAULT_UNIT, DEFAULT_UNIT_SOURCE)
    return _DeclaredSizing(quantity, DECLARED_UNIT_SOURCE)


def load_simulation_config(
    config_dir: Path, *, scheme: CanonicalizationScheme = SCHEME
) -> SimulationConfig | None:
    """This tree's declared position inputs, or ``None`` when it does not enable them."""
    try:
        declared = load_position_context_config(config_dir)
    except MarketFeedConfigError as exc:
        raise Cp3RunnerRefusal(
            f"{config_dir}: position_context refused — {exc}"
        ) from exc
    if declared is None or not declared.enabled:
        return None
    try:
        construction = load_construction_config(config_dir / CONSTRUCTION_CONFIG_NAME)
    except ConstructionConfigError as exc:
        raise Cp3RunnerRefusal(
            f"{config_dir}: construction.yaml refused — {exc}"
        ) from exc
    price_field_key = construction.price_field_key
    if price_field_key is None:
        raise Cp3RunnerRefusal(
            f"{config_dir}: position_context.enabled is true but construction.yaml declares "
            "no price_field_key — the bar price a position's unrealized figure is taken from "
            "must be the SAME admitted value the order's limit price is"
        )
    assert declared.bar_interval_ms is not None
    sizing = _declared_sizing(config_dir, scheme=scheme)
    return SimulationConfig(
        price_field_key=price_field_key,
        bar_interval_ms=declared.bar_interval_ms,
        held_qty=sizing.held_qty,
        held_qty_source=sizing.source,
        risk_budget=sizing.risk_budget,
        per_unit_risk_field_key=sizing.per_unit_risk_field_key,
        sizing_bound=sizing.sizing_bound,
    )


class PositionSimulation:
    """Carries one simulated position across the replayed bars, in journal order."""

    def __init__(
        self,
        config: SimulationConfig,
        *,
        side: PositionSide,
        fill: FillModel = SAME_BAR_FILL,
        scheme: CanonicalizationScheme = SCHEME,
    ) -> None:
        """Bind the simulation to the tree's declared inputs and its one ACTION direction."""
        self._config = config
        self._side = side
        self._fill = fill
        self._scheme = scheme
        self._open: _OpenFill | None = None
        self._pending: _PendingFill | None = None
        self._round_trips: list[RoundTrip] = []
        self._ordinal = 0
        self._exit_ordinal: int | None = None
        self._reentry_next_bar = 0
        self._exit_first_visible_bar = 0
        self._fill_after_skipped_bars = 0
        self._refusals: dict[str, int] = {
            ENTRY_UNIT_UNAVAILABLE: 0,
            ENTRY_SIZE_DENIED: 0,
        }
        model_reasons = (
            UNFILLED_REASONS if fill.plan is not None else (FILL_PRICE_UNUSABLE,)
        )
        self._unfilled: dict[str, int] = dict.fromkeys(
            (*model_reasons, FILL_DAY_BOUNDARY), 0
        )
        self._reprices = 0 if fill.plan is None else fill.plan.reprice_bars

    @property
    def fill(self) -> FillModel:
        """The fill model this run was bound to."""
        return self._fill

    @property
    def round_trips(self) -> tuple[RoundTrip, ...]:
        """Every round trip the simulated fills closed, oldest first."""
        return tuple(self._round_trips)

    @property
    def pending_fill(self) -> dict[str, object] | None:
        """The decision still waiting for a fill bar at the end of the replay, or ``None``."""
        pending = self._pending
        return None if pending is None else pending.as_json()

    @property
    def unfilled_decisions(self) -> dict[str, int] | None:
        """The decisions no bar filled, or ``None`` where the model fills on the decision bar."""
        return dict(self._unfilled) if self._fill.fills_next_bar else None

    @property
    def live_gap(self) -> dict[str, int]:
        """The two decision counts live may not reproduce (:data:`FILL_MODEL`'s gap)."""
        gap = {
            GAP_REENTRY_NEXT_BAR: self._reentry_next_bar,
            GAP_EXIT_FIRST_VISIBLE_BAR: self._exit_first_visible_bar,
        }
        if self._fill.fills_next_bar:
            gap[GAP_FILL_AFTER_SKIPPED_BARS] = self._fill_after_skipped_bars
        return gap

    @property
    def entry_refusals(self) -> dict[str, int]:
        """The entries this replay did NOT open, by what live's own derivation denied."""
        return dict(self._refusals)

    @property
    def open_fill(self) -> dict[str, object] | None:
        """The still-open simulated entry at the end of the replay, or ``None``."""
        held = self._open
        if held is None:
            return None
        return {
            "entry_raw_event_id": held.raw_event_id,
            "entry_time_kst": held.time_kst,
            "entry_rule_id": held.rule_id,
            "entry_price": held.price,
            "held_qty": held.held_qty,
        }

    def price_of(self, values: Mapping[str, ScalarValue]) -> int | None:
        """This bar's declared price field as a positive int, or ``None``."""
        return _exact_positive_int(values.get(self._config.price_field_key))

    def _risk_unit_view(
        self,
        values: Mapping[str, ScalarValue],
        *,
        field_key: str,
        as_of_ms: int,
        raw_event_id: str,
    ) -> ContextValueView:
        """This bar's declared risk unit as the one admitted value view live reads it from."""
        source_ref = f"{_SOURCE_REF_PREFIX}{raw_event_id}"
        raw = values.get(field_key)
        digest = self._scheme.compute_digest(
            {"source_ref": source_ref, "as_of": as_of_ms, "field_key": field_key}
        )
        # SAFETY: a value the DSL cannot carry is LEFT OUT rather than coerced, so the kernel denies it as a missing risk unit — projecting it as a number would size an entry off something no admitted field ever held
        entries = (
            (
                ContextValue(
                    field_key=field_key,
                    value=raw,
                    as_of=as_of_ms,
                    payload_digest=self._scheme.compute_digest(
                        {"field_key": field_key, "value": raw, "as_of": as_of_ms}
                    ),
                    observation_ref=source_ref,
                ),
            )
            if isinstance(raw, (bool, int, float, str))
            else ()
        )
        return ContextValueView(
            snapshot_id=source_ref,
            snapshot_canonical_digest=digest,
            values=entries,
            canonical_digest=digest,
            canonicalization_version=self._scheme.version,
        )

    def _entry_unit(
        self,
        values: Mapping[str, ScalarValue],
        *,
        quantity_basis: str | None,
        price: int,
        as_of_ms: int,
        raw_event_id: str,
    ) -> tuple[int | None, str | None]:
        """``(one simulated entry's size, the refusal counted)`` — one of the two is ``None``."""
        config = self._config
        if config.held_qty is not None:
            return config.held_qty, None
        bound = config.sizing_bound
        field_key = None if bound is None else bound.per_unit_risk_field_key
        if bound is None or field_key is None:
            return None, ENTRY_UNIT_UNAVAILABLE
        # SAFETY: the stand-in venue constraint IS the bound — compose already refuses to boot a tree whose bound is wider than its venue policy (_cross_check_ocp_sizing_bound), so this is as strict as the constraint live derives against, and replay reads no venue policy to copy
        constraint = VenueQuantityConstraint(
            lot_size=bound.lot_size,
            min_quantity=bound.min_quantity,
            max_quantity=bound.max_quantity,
            quantity_unit=_SIMULATED_QUANTITY_UNIT,
        )
        try:
            envelope = ProposedConstructionEnvelope(
                sizing_bound=bound.model_copy(
                    update={"quantity_unit": _SIMULATED_QUANTITY_UNIT}
                )
            )
            view = self._risk_unit_view(
                values,
                field_key=field_key,
                as_of_ms=as_of_ms,
                raw_event_id=raw_event_id,
            )
        # SAFETY: a key the kernel refuses to CARRY (a wildcard / 'latest' form the OCP loader still admits as a non-empty string) is counted, not raised — live would never match it and would deny that send, so crashing the inspection here would lose every other bar's row over one unauthorable key
        except (ValidationError, ArtifactIntegrityError):
            return None, ENTRY_UNIT_UNAVAILABLE
        sized, refused = resolve_field_per_unit_risk(
            envelope, quantity_basis=quantity_basis, view=view
        )
        if refused is not None:
            return None, ENTRY_UNIT_UNAVAILABLE
        derived = derive_order_size(
            quantity_basis=quantity_basis,
            envelope=sized,
            price=AdmittedPriceObservation(
                source=CAPSULE_CONTEXT_SOURCE,
                value=Decimal(price),
                snapshot_digest=f"{_SOURCE_REF_PREFIX}{raw_event_id}",
            ),
            venue_constraint=constraint,
        )
        if derived.outcome is not DerivationOutcome.DERIVED:
            return None, ENTRY_SIZE_DENIED
        quantity = derived.quantity
        assert quantity is not None
        # SAFETY: an authored lot_size is an integer (the OCP loader reads it with require_int), so every quantity the kernel admits is a whole lot multiple and int() truncates nothing — a truncated held_qty would be a size live never sends, read by the very rules that decide the exit
        return int(quantity), None

    def context(
        self, *, price: int | None, as_of_ms: int, raw_event_id: str
    ) -> tuple[PositionContext | None, str | None]:
        """``(this bar's position context, absence reason)`` — never a partial context."""
        if price is None:
            # SAFETY: an unusable price leaves the namespace absent and the simulated state untouched, exactly as live's PRICE_FIELD_UNUSABLE does — projecting the previous bar's price here would publish an unrealized figure no bar ever showed
            return None, PositionContextReason.PRICE_FIELD_UNUSABLE.value
        held = self._open
        if held is None:
            return self._flat(as_of_ms=as_of_ms, raw_event_id=raw_event_id)
        return self._projected(held, price=price, as_of_ms=as_of_ms)

    def _flat(
        self, *, as_of_ms: int, raw_event_id: str
    ) -> tuple[PositionContext | None, str | None]:
        """The proven-flat context for one replayed bar, via the kernel's own constructor."""
        try:
            return (
                flat_position_context(
                    source_ref=f"{_SOURCE_REF_PREFIX}{raw_event_id}",
                    as_of=as_of_ms,
                    scheme=self._scheme,
                ),
                None,
            )
        except ArtifactIntegrityError:
            return None, PositionContextReason.PROJECTION_REFUSED.value

    def _projected(
        self, held: _OpenFill, *, price: int, as_of_ms: int
    ) -> tuple[PositionContext | None, str | None]:
        """``held``'s context at ``price``, via the kernel's own projection (plan P4 §2 D4)."""
        try:
            return (
                project_position_context(
                    side=self._side,
                    held_qty=held.held_qty,
                    entry_price=held.price,
                    entry_price_basis=ENTRY_PRICE_BASIS,
                    entry_as_of=held.as_of_ms,
                    price=price,
                    as_of=as_of_ms,
                    bar_interval_ms=self._config.bar_interval_ms,
                    source_ref=f"{_SOURCE_REF_PREFIX}{held.raw_event_id}",
                    scheme=self._scheme,
                ),
                None,
            )
        except ArtifactIntegrityError:
            return None, PositionContextReason.PROJECTION_REFUSED.value

    def settle(
        self,
        *,
        values: Mapping[str, ScalarValue],
        as_of_ms: int,
        raw_event_id: str,
        time_kst: str,
        session_day: str,
    ) -> None:
        """Fill what the previous bar left pending — called BEFORE this bar's :meth:`context`."""
        pending, self._pending = self._pending, None
        if pending is None:
            return
        if pending.decided_session_day != session_day:
            # SAFETY: 라이브의 DAY 주문은 그날 마감에 만료된다 — 어제의 보류 결정을 오늘 첫 봉에 체결하면 라이브가 내지 않을 진입·청산을 성적에 싣고, 재호가도 여기서 함께 끝난다(RESEARCH_FILL_NOTE)
            self._unfilled[FILL_DAY_BOUNDARY] += 1
            return
        price, held_qty = self._fill_price(pending, values, as_of_ms)
        if price is None:
            return
        if as_of_ms - pending.armed_as_of_ms > self._config.bar_interval_ms:
            # SAFETY: 저널에 봉이 빠졌으면 이 체결은 «다음 분» 이 아니라 «다음 기록된 봉» 에서 났다 — 막지는 않되 세어서 보고에 싣는다, 그 수가 많으면 구간의 체결 시점이 라이브와 멀어진다
            self._fill_after_skipped_bars += 1
        # SAFETY: this bar is self._ordinal + 1 because apply() has not counted it yet — the two live-gap counts are bar DISTANCES from the fill, so a fill recorded one ordinal early would miss both
        ordinal = self._ordinal + 1
        if pending.decision_kind == ACTION_KIND:
            assert held_qty is not None
            self._enter(
                rule_id=pending.rule_id,
                price=price,
                held_qty=held_qty,
                as_of_ms=as_of_ms,
                raw_event_id=raw_event_id,
                time_kst=time_kst,
                ordinal=ordinal,
            )
            return
        held = self._open
        assert held is not None
        self._close(
            held,
            rule_id=pending.rule_id,
            price=price,
            as_of_ms=as_of_ms,
            raw_event_id=raw_event_id,
            time_kst=time_kst,
            ordinal=ordinal,
        )

    def _fill_price(
        self, pending: _PendingFill, values: Mapping[str, ScalarValue], as_of_ms: int
    ) -> tuple[int | None, int | None]:
        """``(이 봉의 체결가, 체결 수량)`` — 체결되지 않으면 ``(None, None)`` 이고 그 사유를 센다."""
        plan = self._fill.plan
        if plan is None:
            field_key = self._fill.price_field_key
            assert field_key is not None
            price = _exact_positive_int(values.get(field_key))
            if price is None:
                # SAFETY: a decision whose own fill bar has no usable price is counted and DROPPED, never carried to a later bar — filling it further on would report an entry at a price this model never named, and dropping it silently would make the day look as though it decided less than it did
                self._unfilled[FILL_PRICE_UNUSABLE] += 1
                return None, None
            return price, pending.held_qty
        outcome = resolve_fill(
            plan,
            buying=self._buying(pending.decision_kind),
            limit_price=pending.limit_price,
            held_qty=pending.held_qty or _DEFAULT_UNIT,
            values=values,
            apply_partial=pending.decision_kind == ACTION_KIND,
        )
        if outcome.filled:
            return outcome.price, outcome.held_qty
        assert outcome.reason is not None
        if outcome.reason == LIMIT_UNFILLED and pending.reprices_left > 0:
            limit = self.price_of(values)
            if limit is not None:
                # SAFETY: 다시 내는 지정가는 **이 봉**의 선언된 가격이다 — 처음 가격 그대로 걸어 두면 가격이 떠난 지정가가 영원히 미체결로 남아 재지정이 아무 일도 하지 않는다
                self._pending = replace(
                    pending,
                    limit_price=limit,
                    reprices_left=pending.reprices_left - 1,
                    armed_as_of_ms=as_of_ms,
                )
                return None, None
        self._unfilled[outcome.reason] += 1
        return None, None

    def _buying(self, decision_kind: str) -> bool:
        """이 결정이 매수인가 — LONG tenant 의 진입과 SHORT tenant 의 청산이 매수다."""
        # SAFETY: 방향과 결정 종류를 함께 본다(비협상 규칙 «Futures must preserve long/short symmetry») — 한쪽만 보면 SHORT tenant 에서 관통 조건과 슬리피지 부호가 모두 뒤집혀, 체결되지 않을 지정가가 체결되고 그 값도 유리한 쪽으로 밀린다
        entering = decision_kind == ACTION_KIND
        return entering == (self._side == PositionSide.LONG)

    def _enter(
        self,
        *,
        rule_id: str | None,
        price: int,
        held_qty: int,
        as_of_ms: int,
        raw_event_id: str,
        time_kst: str,
        ordinal: int,
    ) -> None:
        """Open one simulated fill at ``price``, counting the re-entry live may not make."""
        if self._exit_ordinal == ordinal - 1:
            self._reentry_next_bar += 1
        self._open = _OpenFill(
            raw_event_id=raw_event_id,
            time_kst=time_kst,
            rule_id=rule_id,
            price=price,
            held_qty=held_qty,
            as_of_ms=as_of_ms,
            ordinal=ordinal,
        )

    def _close(
        self,
        held: _OpenFill,
        *,
        rule_id: str | None,
        price: int,
        as_of_ms: int,
        raw_event_id: str,
        time_kst: str,
        ordinal: int,
    ) -> None:
        """Close ``held`` at ``price`` and record the round trip the hypothetical PnL counts."""
        if held.ordinal == ordinal - 1:
            self._exit_first_visible_bar += 1
        self._exit_ordinal = ordinal
        projected, _absent = self._projected(held, price=price, as_of_ms=as_of_ms)
        self._open = None
        self._round_trips.append(
            RoundTrip(
                entry_raw_event_id=held.raw_event_id,
                entry_time_kst=held.time_kst,
                entry_rule_id=held.rule_id,
                entry_price=held.price,
                held_qty=held.held_qty,
                exit_raw_event_id=raw_event_id,
                exit_time_kst=time_kst,
                exit_rule_id=rule_id,
                exit_price=price,
                bars_held=0 if projected is None else int(projected.bars_held or 0),
                unrealized=0 if projected is None else int(projected.unrealized or 0),
                unrealized_bp=(
                    0 if projected is None else int(projected.unrealized_bp or 0)
                ),
            )
        )

    def apply(
        self,
        *,
        decision_kind: str | None,
        rule_id: str | None,
        price: int | None,
        values: Mapping[str, ScalarValue],
        quantity_basis: str | None,
        as_of_ms: int,
        raw_event_id: str,
        time_kst: str,
        session_day: str,
    ) -> None:
        """Fill this bar's decision at ``price``, or hold it for the next bar's fill price."""
        # SAFETY: the ordinal counts EVERY replayed bar, a priceless one included — the two live-gap counts are bar DISTANCES, so skipping a bar here would print an exit two bars after its entry as one on the first bar the position was visible
        self._ordinal += 1
        if price is None or decision_kind is None:
            return
        if self._pending is not None:
            # SAFETY: 이 봉의 settle 이 다시 건 지정가가 아직 일하고 있다 — 같은 봉의 결정으로 새 지정가를 걸면 재호가 횟수가 매 봉 되돌아가 상한이 아무 일도 하지 않고(8봉 동안 limit_unfilled 7 → 0), 덮인 결정은 세어지지도 않는다. 라이브도 미결 주문 위에 같은 주문을 또 내지 않는다
            return
        held = self._open
        if decision_kind == ACTION_KIND and held is None:
            unit, refused = self._entry_unit(
                values,
                quantity_basis=quantity_basis,
                price=price,
                as_of_ms=as_of_ms,
                raw_event_id=raw_event_id,
            )
            if unit is None:
                # SAFETY: a size live's own derivation refuses opens NO simulated entry — the kernel decides it here (egressgw resolve_field_per_unit_risk + derive_order_size), so opening one would show a holding, a declared stop and a round trip live never had
                assert refused is not None
                self._refusals[refused] += 1
                return
            if self._fill.fills_next_bar:
                # SAFETY: the size is derived HERE, on the decision bar live would have built the order from, and carried to the fill — re-deriving it on the fill bar would size the entry off a risk unit live never read for that order
                self._pending = _PendingFill(
                    decision_kind=ACTION_KIND,
                    rule_id=rule_id,
                    held_qty=unit,
                    decided_raw_event_id=raw_event_id,
                    decided_time_kst=time_kst,
                    decided_session_day=session_day,
                    limit_price=price,
                    armed_as_of_ms=as_of_ms,
                    reprices_left=self._reprices,
                )
                return
            self._enter(
                rule_id=rule_id,
                price=price,
                held_qty=unit,
                as_of_ms=as_of_ms,
                raw_event_id=raw_event_id,
                time_kst=time_kst,
                ordinal=self._ordinal,
            )
            return
        if decision_kind != FLAT_KIND or held is None:
            # SAFETY: ACTION while held and FLAT while flat are both no-ops — live halts the second entry at the capacity stage (AT_MOST_ONE_EXPOSURE_HELD) and sends no exit with nothing to close, so stacking here would invent a round trip and a position size the kernel would never have produced
            return
        if self._fill.fills_next_bar:
            self._pending = _PendingFill(
                decision_kind=FLAT_KIND,
                rule_id=rule_id,
                held_qty=held.held_qty,
                decided_raw_event_id=raw_event_id,
                decided_time_kst=time_kst,
                decided_session_day=session_day,
                limit_price=price,
                armed_as_of_ms=as_of_ms,
                reprices_left=self._reprices,
            )
            return
        self._close(
            held,
            rule_id=rule_id,
            price=price,
            as_of_ms=as_of_ms,
            raw_event_id=raw_event_id,
            time_kst=time_kst,
            ordinal=self._ordinal,
        )
