"""``tos_runtime.compose._marketfeed_wiring`` — the tick-scheduler compose wiring (TOS tick-source"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from tos.canonical import CanonicalizationScheme

from tos_runtime._named_tbd import reject_named_tbd
from tos_runtime.calendar.owner import SessionFactsOwner
from tos_runtime.compose._riskstate_wiring import build_position_context_reader
from tos_runtime.compose._types import ConstructionConfig
from tos_runtime.engine.driver import EngineDriver
from tos_runtime.engine.inbox import SqliteEventInbox
from tos_runtime.evidence.store import SqliteEvidenceStore
from tos_runtime.marketfeed.journal import JsonLinesObservationJournal
from tos_runtime.marketfeed.policy import (
    CRITICAL_INPUT_POLICY_CONFIG_NAME,
    load_critical_input_policy,
)
from tos_runtime.marketfeed.scheduler import PassBudget, TickScheduler
from tos_runtime.marketfeed.store import MARKETFEED_FILE_NAME, SqliteSnapshotStore
from tos_runtime.marketfeed.time_pacer import TimeEvaluationPacer
from tos_runtime.marketfeed.time_projection import (
    _DELAY_BOUND_FIELDS,
    RuntimeTimeProjection,
)
from tos_runtime.rcl.projection import ReservationProjectionReader
from tos_runtime.riskstate.close_bound import EntryCloseBound
from tos_runtime.riskstate.position_context import EvidencePositionContextReader
from tos_runtime.time.config import TrustworthyTimeConfig
from tos_runtime.time.service import TrustworthyTimeService
from tos_runtime.time.sources import MonotonicSource

__all__ = [
    "MARKETFEED_CONFIG_NAME",
    "MarketFeedConfig",
    "MarketFeedConfigError",
    "PositionContextConfig",
    "build_tick_scheduler",
    "load_marketfeed_config",
    "load_position_context_config",
]

MARKETFEED_CONFIG_NAME = "marketfeed.yaml"

_VALID_INTAKE_KINDS = ("journal",)

_STR_FIELDS: tuple[str, ...] = (
    "instrument_class",
    "account",
    "direction",
    "quantity_basis",
    "unit",
)
_INT_FIELDS: tuple[str, ...] = (
    "poll_interval_ms",
    "snapshot_age_bound",
    "interval_width",
    "time_evaluate_closed_interval_ms",
)


class MarketFeedConfigError(Exception):
    """Raised when ``marketfeed.yaml`` is missing, malformed, or carries an unfilled"""


@dataclass(frozen=True)
class PositionContextConfig:
    """A tree's ``position_context`` block — opt-in per tenant, off by default (plan P4 §2 D5)."""

    enabled: bool
    bar_interval_ms: int | None


@dataclass(frozen=True)
class MarketFeedConfig:
    """A loaded, validated ``marketfeed.yaml`` (module docstring)."""

    instruments: tuple[str, ...]
    instrument_class: str
    account: str
    direction: str
    quantity_basis: str
    unit: str
    intake_kind: str
    journal_path: Path | None
    journal_pass_allowance_ms: int | None
    poll_interval_ms: int
    snapshot_age_bound: int
    interval_width: int
    time_evaluate_closed_interval_ms: int
    position_context: PositionContextConfig | None = None


def _load_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise MarketFeedConfigError(f"marketfeed config file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MarketFeedConfigError(
            f"marketfeed config file could not be read: {path}"
        ) from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise MarketFeedConfigError(
            f"marketfeed config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise MarketFeedConfigError(
            f"{path}: marketfeed config must be a top-level mapping"
        )
    return raw


def _require_str(raw: Any, key: str, path: Path) -> str:
    value = raw.get(key) if isinstance(raw, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise MarketFeedConfigError(
            f"{path}: {key!r} is missing, still null (named-TBD), or not a non-empty string"
        )
    reject_named_tbd(
        value, field=key, context=str(path), error_cls=MarketFeedConfigError
    )
    return value


def _require_int(raw: Any, key: str, path: Path) -> int:
    value = raw.get(key) if isinstance(raw, dict) else None
    if isinstance(value, bool) or not isinstance(value, int):
        raise MarketFeedConfigError(
            f"{path}: {key!r} is missing, still null (named-TBD), or not an int"
        )
    return value


def _require_instruments(raw: Any, path: Path) -> tuple[str, ...]:
    value = raw.get("instruments") if isinstance(raw, dict) else None
    if not isinstance(value, list) or not value:
        raise MarketFeedConfigError(
            f"{path}: 'instruments' is missing, still null (named-TBD), or not a non-empty "
            "list — a bare string is not accepted (the list shape is what lets a "
            "misconfigured multi-symbol deployment be expressed, and therefore refused)"
        )
    if not all(isinstance(item, str) and item.strip() for item in value):
        raise MarketFeedConfigError(
            f"{path}: every 'instruments' entry must be a non-empty string"
        )
    for item in value:
        reject_named_tbd(
            item,
            field="instruments",
            context=str(path),
            error_cls=MarketFeedConfigError,
        )
    return tuple(value)


def _require_intake_kind(raw: Any, path: Path) -> str:
    value = raw.get("intake_kind") if isinstance(raw, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise MarketFeedConfigError(
            f"{path}: 'intake_kind' is missing, still null (named-TBD), or not a non-empty "
            f"string — must be one of {_VALID_INTAKE_KINDS!r} (module docstring: intake "
            "selection never defaults)"
        )
    if value not in _VALID_INTAKE_KINDS:
        raise MarketFeedConfigError(
            f"{path}: intake_kind={value!r} is not one of {_VALID_INTAKE_KINDS!r}"
        )
    return value


def _resolve_journal_path(raw: Any, path: Path, *, intake_kind: str) -> Path | None:
    """Enforce the module docstring's "journal_path is required XOR forbidden" rule."""
    present = isinstance(raw, dict) and raw.get("journal_path") is not None
    if intake_kind == "journal":
        if not present:
            raise MarketFeedConfigError(
                f"{path}: 'journal_path' is missing or still null (named-TBD) — required when "
                "intake_kind: journal"
            )
        return Path(_require_str(raw, "journal_path", path))
    if present:
        raise MarketFeedConfigError(
            f"{path}: 'journal_path' is set but intake_kind={intake_kind!r} — a non-journal "
            "intake_kind must leave journal_path null (module docstring: neither intake kind "
            "is a silent fallback for the other, and a stray journal_path would look "
            "load-bearing while being ignored)"
        )
    return None


def _resolve_journal_pass_allowance_ms(
    raw: Any, path: Path, *, intake_kind: str
) -> int | None:
    """Enforce the module docstring's "``journal_pass_allowance_ms`` is required XOR"""
    present = isinstance(raw, dict) and raw.get("journal_pass_allowance_ms") is not None
    if intake_kind != "journal":
        if present:
            raise MarketFeedConfigError(
                f"{path}: 'journal_pass_allowance_ms' is set but "
                f"intake_kind={intake_kind!r} — this key budgets the journal poll phase "
                "only and is not read for any other intake kind (module docstring), so a "
                "stray value would look load-bearing while being ignored"
            )
        return None
    if not present:
        raise MarketFeedConfigError(
            f"{path}: 'journal_pass_allowance_ms' is missing or still null (named-TBD) — "
            "required when intake_kind: journal, because the freshness budget cannot be "
            "checked without the runtime's own worst-case pass duration"
        )
    value = _require_int(raw, "journal_pass_allowance_ms", path)
    if value <= 0:
        raise MarketFeedConfigError(
            f"{path}: 'journal_pass_allowance_ms' must be positive (got {value}) — a "
            "zero or negative allowance asserts a pass that costs no time, which would "
            "hand the whole budget to poll_interval_ms and re-open the very gap this key "
            "exists to close"
        )
    return value


_POSITION_CONTEXT_KEY = "position_context"

_POSITION_CONTEXT_KEYS: frozenset[str] = frozenset({"enabled", "bar_interval_ms"})


def _require_position_context(raw: Any, path: Path) -> PositionContextConfig | None:
    """Validate the optional ``position_context`` block — an absent block is OFF, not a default."""
    block = raw.get(_POSITION_CONTEXT_KEY) if isinstance(raw, dict) else None
    if block is None:
        return None
    if not isinstance(block, dict):
        raise MarketFeedConfigError(
            f"{path}: {_POSITION_CONTEXT_KEY!r} must be a mapping of "
            f"{sorted(_POSITION_CONTEXT_KEYS)}, got {type(block).__name__}"
        )
    unknown = sorted(set(block) - _POSITION_CONTEXT_KEYS)
    if unknown:
        raise MarketFeedConfigError(
            f"{path}: {_POSITION_CONTEXT_KEY!r} carries unrecognized key(s) {unknown} — "
            f"only {sorted(_POSITION_CONTEXT_KEYS)} are read, and a stray key would look "
            "load-bearing while being ignored"
        )
    enabled = block.get("enabled")
    if not isinstance(enabled, bool):
        raise MarketFeedConfigError(
            f"{path}: {_POSITION_CONTEXT_KEY}.enabled is missing, still null (named-TBD), or "
            f"not a bool (got {enabled!r}) — the position namespace never defaults on"
        )
    bar_interval_ms = block.get("bar_interval_ms")
    if bar_interval_ms is not None and (
        isinstance(bar_interval_ms, bool)
        or not isinstance(bar_interval_ms, int)
        or bar_interval_ms <= 0
    ):
        raise MarketFeedConfigError(
            f"{path}: {_POSITION_CONTEXT_KEY}.bar_interval_ms must be a positive int (got "
            f"{bar_interval_ms!r}) — ``bars_held`` divides by it"
        )
    if enabled and bar_interval_ms is None:
        raise MarketFeedConfigError(
            f"{path}: {_POSITION_CONTEXT_KEY}.enabled is true but bar_interval_ms is missing "
            "or still null (named-TBD) — a declared time-exit bound cannot count bars without "
            "the tree's own bar period; refusing to boot"
        )
    return PositionContextConfig(enabled=enabled, bar_interval_ms=bar_interval_ms)


def load_position_context_config(config_dir: Path) -> PositionContextConfig | None:
    """``marketfeed.yaml``'s ``position_context`` block alone — boot reads it before the rest."""
    path = config_dir / MARKETFEED_CONFIG_NAME
    if not path.is_file():
        return None
    return _require_position_context(_load_mapping(path), path)


def load_marketfeed_config(path: Path) -> MarketFeedConfig:
    """Load and fail-closed-validate ``marketfeed.yaml`` from ``path`` (module docstring)."""
    raw = _load_mapping(path)
    instruments = _require_instruments(raw, path)
    intake_kind = _require_intake_kind(raw, path)
    journal_path = _resolve_journal_path(raw, path, intake_kind=intake_kind)
    journal_pass_allowance_ms = _resolve_journal_pass_allowance_ms(
        raw, path, intake_kind=intake_kind
    )
    str_values = {field: _require_str(raw, field, path) for field in _STR_FIELDS}
    int_values = {field: _require_int(raw, field, path) for field in _INT_FIELDS}
    if int_values["time_evaluate_closed_interval_ms"] <= 0:
        raise MarketFeedConfigError(
            f"{path}: 'time_evaluate_closed_interval_ms' must be positive — a closed session "
            "that is never re-evaluated never sees the session open"
        )
    return MarketFeedConfig(
        instruments=instruments,
        instrument_class=str_values["instrument_class"],
        account=str_values["account"],
        direction=str_values["direction"],
        quantity_basis=str_values["quantity_basis"],
        unit=str_values["unit"],
        intake_kind=intake_kind,
        journal_path=journal_path,
        journal_pass_allowance_ms=journal_pass_allowance_ms,
        poll_interval_ms=int_values["poll_interval_ms"],
        snapshot_age_bound=int_values["snapshot_age_bound"],
        interval_width=int_values["interval_width"],
        time_evaluate_closed_interval_ms=int_values["time_evaluate_closed_interval_ms"],
        position_context=_require_position_context(raw, path),
    )


def _load_config_within_freshness_budget(
    path: Path, time_config: TrustworthyTimeConfig
) -> MarketFeedConfig:
    """Load ``marketfeed.yaml`` and, for ``intake_kind: journal``, refuse a pacing that"""
    config = load_marketfeed_config(path)
    if config.intake_kind != "journal":
        return config
    assert config.journal_pass_allowance_ms is not None
    delay_bound_sum: int = sum(
        getattr(time_config, field_name) for field_name in _DELAY_BOUND_FIELDS
    )
    budget_ms = time_config.max_time_conservative_freshness_age_ms - delay_bound_sum
    runtime_share_ms = config.poll_interval_ms + config.journal_pass_allowance_ms
    if runtime_share_ms > budget_ms:
        raise MarketFeedConfigError(
            f"{path}: intake_kind: journal paces outside the conservative freshness "
            f"budget — poll_interval_ms={config.poll_interval_ms} + "
            f"journal_pass_allowance_ms={config.journal_pass_allowance_ms} = "
            f"{runtime_share_ms} ms, but the budget is "
            f"MAX_time_conservative_freshness_age_ms="
            f"{time_config.max_time_conservative_freshness_age_ms} - "
            f"sum(delay_bounds)={delay_bound_sum} = {budget_ms} ms, which leaves the "
            f"upstream collector {budget_ms - runtime_share_ms} ms of headroom. An "
            "observation arriving just after a pass would then be read STALE and dropped "
            "(consumed, never retried) — refusing to boot"
        )
    return config


def _time_pacer_pass(
    config: MarketFeedConfig,
    time_service: TrustworthyTimeService,
    session_owner: SessionFactsOwner,
    monotonic: MonotonicSource,
) -> Callable[[], bool]:
    """The periodic time-health evaluation the ``run`` loop owes the time service (plan"""

    def session_known_closed() -> bool:
        context = session_owner.session_context(config.instrument_class)
        return context is not None and not context.is_open

    return TimeEvaluationPacer(
        evaluate=time_service.evaluate,
        session_known_closed=session_known_closed,
        closed_interval_ms=config.time_evaluate_closed_interval_ms,
        monotonic_ms=monotonic.now_ms,
    ).before_decide


def _pass_budget(
    config: MarketFeedConfig, monotonic: MonotonicSource
) -> PassBudget | None:
    """This config's per-pass measurement, or ``None`` when it declares no allowance."""
    if config.journal_pass_allowance_ms is None:
        return None
    return PassBudget(
        monotonic=monotonic, allowance_ms=config.journal_pass_allowance_ms
    )


def _build_time_projection(
    config: MarketFeedConfig,
    time_config: TrustworthyTimeConfig,
    time_service: TrustworthyTimeService,
    session_owner: SessionFactsOwner,
) -> RuntimeTimeProjection:
    """The lane-C time projection the scheduler resolves through — split out of"""
    return RuntimeTimeProjection(
        config=time_config,
        time_service=time_service,
        session_owner=session_owner,
        instrument_class=config.instrument_class,
        snapshot_age_bound=config.snapshot_age_bound,
        interval_width=config.interval_width,
    )


def _position_context_source(
    config: MarketFeedConfig,
    *,
    config_dir: Path,
    inbox: SqliteEventInbox,
    evidence_store: SqliteEvidenceStore,
    scheme: CanonicalizationScheme,
    construction: ConstructionConfig | None,
    reservation_projection: ReservationProjectionReader | None,
    entry_close_bound_reader: Callable[[], EntryCloseBound] | None,
) -> EvidencePositionContextReader | None:
    """The tick-time position projection this tree turned ON, or ``None`` when it did not."""
    declared = config.position_context
    if declared is None or not declared.enabled:
        return None
    if (
        construction is None
        or reservation_projection is None
        or entry_close_bound_reader is None
    ):
        raise MarketFeedConfigError(
            f"{config_dir}: {_POSITION_CONTEXT_KEY}.enabled is true but this compose passed no "
            "position evidence (scope, reservation projection, CLOSE-bound reader) — the "
            "namespace would be silently absent and every rule reading it permanently false; "
            "refusing to boot"
        )
    price_field_key = construction.price_field_key
    if price_field_key is None:
        raise MarketFeedConfigError(
            f"{config_dir}: {_POSITION_CONTEXT_KEY}.enabled is true but construction.yaml "
            "declares no price_field_key — the bar price a position's unrealized figure is "
            "taken from must be the SAME admitted value the order's limit price is; refusing "
            "to boot"
        )
    assert declared.bar_interval_ms is not None
    return build_position_context_reader(
        config_dir=config_dir,
        scheme=scheme,
        construction=construction,
        evidence_store=evidence_store,
        inbox=inbox,
        projection=reservation_projection,
        close_bound_reader=entry_close_bound_reader,
        price_field_key=price_field_key,
        bar_interval_ms=declared.bar_interval_ms,
    )


def build_tick_scheduler(
    *,
    config_dir: Path,
    data_dir: Path,
    scheme: CanonicalizationScheme,
    time_config: TrustworthyTimeConfig,
    time_service: TrustworthyTimeService,
    session_owner: SessionFactsOwner,
    driver: EngineDriver | None,
    inbox: SqliteEventInbox,
    evidence_store: SqliteEvidenceStore,
    monotonic: MonotonicSource,
    after_pass: Callable[[], None] | None = None,
    construction: ConstructionConfig | None = None,
    reservation_projection: ReservationProjectionReader | None = None,
    entry_close_bound_reader: Callable[[], EntryCloseBound] | None = None,
) -> TickScheduler | None:
    """Build the tick scheduler, or ``None`` when this wave is not configured (module docstring)."""
    config_path = config_dir / MARKETFEED_CONFIG_NAME
    if not config_path.is_file():
        return None
    config = _load_config_within_freshness_budget(config_path, time_config)
    policy = load_critical_input_policy(
        config_dir / CRITICAL_INPUT_POLICY_CONFIG_NAME, scheme=scheme
    )
    assert config.journal_path is not None
    intake = JsonLinesObservationJournal(config.journal_path)
    time_projection = _build_time_projection(
        config, time_config, time_service, session_owner
    )
    return TickScheduler(
        instruments=config.instruments,
        instrument_class=config.instrument_class,
        account=config.account,
        direction=config.direction,
        quantity_basis=config.quantity_basis,
        unit=config.unit,
        policy=policy,
        scheme=scheme,
        intake=intake,
        store=SqliteSnapshotStore(data_dir / MARKETFEED_FILE_NAME),
        time_projection=time_projection,
        time_service=time_service,
        session_owner=session_owner,
        driver=driver,
        inbox=inbox,
        evidence_store=evidence_store,
        poll_interval_ms=config.poll_interval_ms,
        before_decide=_time_pacer_pass(config, time_service, session_owner, monotonic),
        after_pass=after_pass,
        pass_budget=_pass_budget(config, monotonic),
        position_context=_position_context_source(
            config,
            config_dir=config_dir,
            inbox=inbox,
            evidence_store=evidence_store,
            scheme=scheme,
            construction=construction,
            reservation_projection=reservation_projection,
            entry_close_bound_reader=entry_close_bound_reader,
        ),
    )
