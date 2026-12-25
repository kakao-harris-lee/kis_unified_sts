"""CP-3 stock tenant tree ``cp3-setup-d-stock-005930`` (rescope M2, 2026-10-22)."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from tos.canonical import EV_L1_PROVISIONAL_VERSION, get_scheme
from tos.dsl import ContextValue
from tos.dsl.serialization import parse_strategy
from tos.dsl.vocabulary import DecisionKind, evaluate_policy
from tos.engine import DecisionTickPayload, EngineEvent
from tos.engine.admission import (
    AdmissionVerdict,
    policy_work_steps,
    strategy_admissible,
)
from tos.engine.vocabulary import CommitmentStep, EventKind, StageOutcome
from tos.ioc import ConformanceAxis
from tos.venue import OrderAdmissibilityResult, OrderShapeFields
from tos.venue.predicates import order_shape_admissible
from tos_runtime.calendar.ports import FixedWallClockReference
from tos_runtime.compose._construction_config import load_construction_config
from tos_runtime.compose._transport_wiring import TransportKind
from tos_runtime.compose._venue_wiring import VenuePolicyScopeMismatch
from tos_runtime.compose.root import compose_paper_runtime
from tos_runtime.strategy.loader import _iter_strategy_paths, _refuse_stray_files
from tos_runtime.venue import (
    load_order_construction_policy,
    load_venue_constraint_policy,
)

from . import _fixtures as fx
from .conftest import (
    _VENUE_POLICY_ACCOUNT,
    _VENUE_POLICY_ENVIRONMENT,
    _VENUE_POLICY_INSTRUMENT,
    is_host_tool_state,
)
from .test_compose_root import (
    _action_flow_inputs_for,
    _aggregate_inputs,
    _LiveRuntimeFacts,
    _reach_trusted,
)
from .test_deploy_config import _kst_unix_ms
from .test_deploy_policies import _filled
from .test_kis_mock_e2e_honesty import _sealed_mock_deployment
from .test_venue_wiring import _kind_count, _rows

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_REPO_ROOT = Path(__file__).resolve().parents[4]
_LONG = _REPO_ROOT / "config" / "tos_runtime" / "cp3-setup-d-long"
_STOCK = _REPO_ROOT / "config" / "tos_runtime" / "cp3-setup-d-stock-005930"
_SCHEME = get_scheme(EV_L1_PROVISIONAL_VERSION)

_DIFFERS_FROM_LONG: dict[str, frozenset[str] | None] = {
    "README.md": None,
    "fields.yaml": frozenset(
        {
            "fields.8.params.open_hour",
            "fields.8.params.open_minute",
            "publish.15",
            "publish.16",
        }
    ),
    "RENDER.yaml": frozenset(
        {
            "tree_id",
            "account.env_key",
            "instrument",
            "market",
            "slots.23",
        }
    ),
    "broker_scopes.yaml": frozenset({"active_scope", "scopes.2.profile_evidence_ok"}),
    "engine.yaml": frozenset(),
    "coordinator_preconditions.yaml": frozenset({"nonlive_broker_consuming.admitted"}),
    "authority.yaml": frozenset(
        {"containment_bound_ms", "standing_approval_max_uses_per_action"}
    ),
    "egress_coordinates.yaml": frozenset({"endpoint.value", "route_identity.value"}),
    "finality.yaml": frozenset({"witness"}),
    "construction.yaml": frozenset(
        {
            "instrument_class",
            "price_field_key",
            "shape_price_field_key",
            "close_price_field_key",
        }
    ),
    "marketfeed.yaml": frozenset({"instrument_class", "unit"}),
    "aggregate_risk_policy.yaml": frozenset(
        {"policy_id", "_runtime.unit", "risk_dimensions.0"}
    ),
    "action_flow_policy.yaml": frozenset({"policy_id"}),
    "critical_input_policy.yaml": frozenset(
        {"policy_id", "issuer_principal_id", "fields.15", "fields.16"}
    ),
    "order_construction_policy.yaml": frozenset(
        {
            "policy_id",
            "unit_multiplier_currency_and_numeric_rules.0",
            "_runtime.construction.effect_dimensions.0.unit",
            "_runtime.wire_codec",
            "policy_generation",
            "_model_view.policy_generation",
            "approved_by.3",
            "approved_by.4",
        }
    ),
    "strategies/setup_d_long.strategy.yaml": frozenset({"policy.rules.3"}),
    "strategy_bindings.yaml": frozenset(
        {"strategies.setup_d_long.strategy.bindings.m2_probe_entry_enabled"}
    ),
    "venue_constraint_policy.yaml": frozenset(
        {
            "policy_id",
            "approved_by",
            "effective_from",
            "scope.market_segments.0",
            "approved_sources",
            "session_phase_state_machines.0",
            "instrument_and_contract_rules.0",
            "price_band_tick_and_lot_rules",
            "residual_risks",
            "_model_view.shape_constraints.tick_size",
            "_model_view.shape_constraints.price_band_ticks",
            "_model_view.shape_constraints.max_quantity",
            "_runtime.instrument_class",
            "_runtime.quantity_unit",
        }
    ),
}


def _files(tree: Path) -> set[str]:
    return {
        str(p.relative_to(tree))
        for p in tree.rglob("*")
        if p.is_file() and not is_host_tool_state(p.relative_to(tree))
    }


def _leaves(node: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            out.update(_leaves(value, f"{prefix}{key}."))
        return out or {prefix.rstrip("."): {}}
    if isinstance(node, list):
        out = {}
        for index, value in enumerate(node):
            out.update(_leaves(value, f"{prefix}{index}."))
        return out or {prefix.rstrip("."): []}
    return {prefix.rstrip("."): node}


def _differing_paths(name: str) -> set[str]:
    long_leaves = _leaves(yaml.safe_load((_LONG / name).read_text(encoding="utf-8")))
    stock_leaves = _leaves(yaml.safe_load((_STOCK / name).read_text(encoding="utf-8")))
    return {
        key
        for key in set(long_leaves) | set(stock_leaves)
        if long_leaves.get(key, object()) != stock_leaves.get(key, object())
    }


def _covered(path: str, allowed: frozenset[str]) -> bool:
    return any(path == a or path.startswith(a + ".") for a in allowed)


_STOCK_ONLY = {"broker_facts.yaml", "fill_observer.yaml"}


def test_the_stock_tree_has_exactly_the_long_trees_files() -> None:
    assert _files(_STOCK) == _files(_LONG) | _STOCK_ONLY


def _tree_copies(tmp_path: Path) -> tuple[Path, Path]:
    """``(LONG, STOCK)`` copied under ``tmp_path``, where a file may be injected."""
    long_copy = tmp_path / _LONG.name
    stock_copy = tmp_path / _STOCK.name
    shutil.copytree(_LONG, long_copy)
    shutil.copytree(_STOCK, stock_copy)
    return long_copy, stock_copy


def test_an_ignored_tool_state_directory_is_not_counted_as_tenant_content(
    tmp_path: Path,
) -> None:
    """The clause above holds unchanged on a checkout carrying `.omc/` or `__pycache__`."""
    long_copy, stock_copy = _tree_copies(tmp_path)
    clean = _files(stock_copy)
    (stock_copy / ".omc" / "state").mkdir(parents=True, exist_ok=True)
    (stock_copy / ".omc" / "state" / "x.json").write_text("{}\n", encoding="utf-8")
    (stock_copy / ".omc" / "a").mkdir(exist_ok=True)
    (stock_copy / ".omc" / "a" / "b.jsonl").write_text("{}\n", encoding="utf-8")
    (stock_copy / "__pycache__").mkdir(exist_ok=True)
    (stock_copy / "__pycache__" / "x.pyc").write_bytes(b"")
    assert _files(stock_copy) == clean
    assert _files(stock_copy) == _files(long_copy) | _STOCK_ONLY


@pytest.mark.parametrize(
    "relative",
    ["extra.yaml", ".tool-state.json", "strategies/.extra.strategy.yaml"],
    ids=["non-dot", "root-dot-file", "dot-strategy"],
)
def test_an_unknown_file_still_fails_the_file_set_clause(
    tmp_path: Path, relative: str
) -> None:
    """The enumeration above skips tool-state DIRECTORIES only — every leaf still goes red."""
    long_copy, stock_copy = _tree_copies(tmp_path)
    (stock_copy / relative).write_text("extra: true\n", encoding="utf-8")
    assert relative in _files(stock_copy)
    assert _files(stock_copy) != _files(long_copy) | _STOCK_ONLY


def test_a_dot_prefixed_strategy_file_is_one_the_runtime_loads(tmp_path: Path) -> None:
    """Why the clause above must see a dot LEAF: this one is a strategy, not tool state."""
    # SAFETY: `Path(".extra.strategy.yaml").suffix == ".yaml"`, so `_iter_strategy_paths`
    # yields it and `_refuse_stray_files` does not refuse it — a file-set guard that skipped
    # every dot-prefixed path would hide a LIVE STRATEGY committed under `strategies/`.
    _, stock_copy = _tree_copies(tmp_path)
    planted = stock_copy / "strategies" / ".extra.strategy.yaml"
    planted.write_text("extra: true\n", encoding="utf-8")
    assert planted in set(_iter_strategy_paths(stock_copy / "strategies"))
    _refuse_stray_files(stock_copy / "strategies")
    assert not is_host_tool_state(planted.relative_to(stock_copy))


@pytest.mark.parametrize("name", sorted(_files(_LONG)))
def test_every_file_is_a_byte_copy_or_differs_only_where_declared(name: str) -> None:
    long_bytes = (_LONG / name).read_bytes()
    stock_bytes = (_STOCK / name).read_bytes()
    if name not in _DIFFERS_FROM_LONG:
        assert stock_bytes == long_bytes, f"{name} must stay a byte copy of LONG"
        return
    assert stock_bytes != long_bytes, f"{name} is declared different but is identical"
    allowed = _DIFFERS_FROM_LONG[name]
    if allowed is None:
        return
    differing = _differing_paths(name)
    stray = sorted(p for p in differing if not _covered(p, allowed))
    assert stray == [], f"{name}: undeclared differences {stray}"
    unused = sorted(
        a for a in allowed if not any(_covered(p, frozenset({a})) for p in differing)
    )
    assert unused == [], f"{name}: declared but not different {unused}"


def test_the_stock_tree_carries_the_operator_decisions() -> None:
    """005930 · Setup D LONG as-is · 1 share · krx-stock 09:00-15:30 · MOCK order (PR-3a)."""
    vcp = yaml.safe_load((_STOCK / "venue_constraint_policy.yaml").read_text("utf-8"))
    shape = vcp["_model_view"]["shape_constraints"]
    assert (shape["tick_size"], shape["lot_size"], shape["max_quantity"]) == (
        None,
        1,
        1,
    )
    assert vcp["_runtime"] == {
        "instrument_class": "krx-stock",
        "quantity_unit": "SHARES",
        "currency": "KRW",
        "price_scale": 100,
        "band_source": yaml.safe_load(
            (_LONG / "venue_constraint_policy.yaml").read_text("utf-8")
        )["_runtime"]["band_source"],
    }
    calendar = yaml.safe_load((_STOCK / "calendar.yaml").read_text("utf-8"))
    continuous = [
        w for w in calendar["sessions"]["krx-stock"] if w["phase"] == "CONTINUOUS"
    ]
    assert [(w["start"], w["end"]) for w in continuous] == [("09:00", "15:30")]
    ocp = yaml.safe_load((_STOCK / "order_construction_policy.yaml").read_text("utf-8"))
    sizing = ocp["_runtime"]["construction"]["sizing"]
    assert (sizing["max_quantity"], sizing["min_quantity"]) == (1, 1)
    scopes = yaml.safe_load((_STOCK / "broker_scopes.yaml").read_text("utf-8"))
    assert scopes["active_scope"] == "MOCK_STOCK_ORDER"
    (mock,) = [s for s in scopes["scopes"] if s["name"] == "MOCK_STOCK_ORDER"]
    assert mock["profile_evidence_ok"] is True
    pre = yaml.safe_load((_STOCK / "coordinator_preconditions.yaml").read_text("utf-8"))
    assert pre == {
        "live_authorization_state": "NOT_AUTHORIZED",
        "nonlive_broker_consuming": {"admitted": True},
    }
    for tree in ("cp3-setup-d-long", "cp3-setup-d-short"):
        other = _REPO_ROOT / "config" / "tos_runtime" / tree
        assert (
            yaml.safe_load((other / "broker_scopes.yaml").read_text("utf-8"))[
                "active_scope"
            ]
            == "SYNTHETIC_FUTURES_ORDER"
        )
    render = yaml.safe_load((_STOCK / "RENDER.yaml").read_text("utf-8"))
    assert render["account"] == {"env_key": "KIS_STOCK_ACCOUNT_NO"}
    assert render["direction"] == {"mode": "declared", "value": "LONG"}
    stock_policy = yaml.safe_load(
        (_STOCK / "strategies/setup_d_long.strategy.yaml").read_text("utf-8")
    )
    long_policy = yaml.safe_load(
        (_LONG / "strategies/setup_d_long.strategy.yaml").read_text("utf-8")
    )
    assert stock_policy["dsl_version"] == long_policy["dsl_version"]
    assert (
        stock_policy["config_binding_version"] == long_policy["config_binding_version"]
    )
    assert stock_policy["policy"]["default"] == long_policy["policy"]["default"]
    assert len(long_policy["policy"]["rules"]) == 3
    assert stock_policy["policy"]["rules"][:3] == long_policy["policy"]["rules"]
    (probe,) = stock_policy["policy"]["rules"][3:]
    assert probe["decision"]["rationale"].startswith("R4-M2-PROBE-ENTRY-LONG:")


def _stock_strategy_and_config() -> tuple[Any, dict[str, Any]]:
    """The committed stock strategy (issued + admitted) and its committed bindings."""
    raw = yaml.safe_load(
        (_STOCK / "strategies/setup_d_long.strategy.yaml").read_text("utf-8")
    )
    strategy = parse_strategy(raw)
    entry = yaml.safe_load((_STOCK / "strategy_bindings.yaml").read_text("utf-8"))[
        "strategies"
    ]["setup_d_long.strategy"]
    assert entry["config_binding_version"] == raw["config_binding_version"]
    return strategy, dict(entry["bindings"])


def _decide(strategy: Any, resolved: dict[str, Any], config: dict[str, Any]) -> Any:
    """Evaluate the policy the way the engine does — the kernel's own pure evaluator."""
    return evaluate_policy(
        strategy.policy, {"capsule": {"resolved_values": resolved}, "config": config}
    )


def test_the_committed_stock_strategy_is_admissible_within_its_engine_budget() -> None:
    """R4 keeps the strategy admissible: every compare still reads a capsule operand."""
    strategy, _ = _stock_strategy_and_config()
    result = strategy_admissible(strategy)
    assert result.verdict is AdmissionVerdict.ADMISSIBLE, result.reasons
    budget = yaml.safe_load((_STOCK / "engine.yaml").read_text("utf-8"))[
        "dsl_evaluation_budget_steps"
    ]
    assert policy_work_steps(strategy.policy) == 31 <= budget


def test_the_m2_probe_proposes_an_entry_only_while_its_binding_is_on() -> None:
    """R4 fires on the entry window alone — with every other Setup D gate false/absent."""
    strategy, config = _stock_strategy_and_config()
    assert config["m2_probe_entry_enabled"] is True

    decision = _decide(
        strategy,
        {
            "entry_window": True,
            "hi_vol": False,
            "stall_ok": False,
            "reversal_ok": False,
            "z_x1000": 0,
            "vwap_reverted": False,
            "eod": False,
        },
        config,
    )
    assert decision.kind is DecisionKind.ACTION
    assert decision.rationale.startswith("R4-M2-PROBE-ENTRY-LONG:")
    assert decision.target is not None
    assert (decision.target.direction, decision.target.position_effect) == (
        "LONG",
        "OPEN",
    )
    assert decision.target.quantity_basis == "RISK"
    r1_target = strategy.policy.rules[0].decision.target
    assert r1_target is not None
    assert (decision.target.account, decision.target.instrument) == (
        r1_target.account,
        r1_target.instrument,
    )

    assert (
        _decide(strategy, {"entry_window": False}, config).kind
        is DecisionKind.NO_ACTION
    )
    assert _decide(strategy, {}, config).kind is DecisionKind.NO_ACTION

    off = dict(config, m2_probe_entry_enabled=False)
    assert _decide(strategy, {"entry_window": True}, off).kind is DecisionKind.NO_ACTION
    gates = {
        "entry_window": True,
        "hi_vol": True,
        "stall_ok": True,
        "reversal_ok": True,
        "z_x1000": config["z_entry_max_x1000"] - 1,
    }
    for cfg in (config, off):
        r1 = _decide(strategy, gates, cfg)
        assert r1.kind is DecisionKind.ACTION
        assert r1.rationale.startswith("R1-ENTRY-LONG:")


@pytest.mark.parametrize(
    ("exit_field", "rationale_prefix"),
    [("vwap_reverted", "R2-EXIT-VWAP-REVERTED:"), ("eod", "R3-EXIT-EOD:")],
)
def test_the_exits_win_over_the_m2_probe(
    exit_field: str, rationale_prefix: str
) -> None:
    """First-match ordering: R4 sits AFTER R2/R3, so a live exit always wins."""
    strategy, config = _stock_strategy_and_config()
    decision = _decide(strategy, {"entry_window": True, exit_field: True}, config)
    assert decision.kind is DecisionKind.FLAT
    assert decision.rationale.startswith(rationale_prefix)
    assert decision.target is not None
    assert (decision.target.direction, decision.target.position_effect) == (
        "SHORT",
        "CLOSE",
    )


def test_the_m2_probe_does_not_widen_the_standing_approvals_action_set() -> None:
    """The standing approval's derived actions come from the strategy's target pairs."""
    strategy, _ = _stock_strategy_and_config()
    pairs = set()
    stack: list[Any] = [strategy.model_dump(mode="json")]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            effect, direction = node.get("position_effect"), node.get("direction")
            if isinstance(effect, str) and isinstance(direction, str):
                pairs.add((effect, direction))
            stack.extend(node.values())
        elif isinstance(node, list | tuple):
            stack.extend(node)
    assert pairs == {("OPEN", "LONG"), ("CLOSE", "SHORT")}


def test_the_render_direction_anchor_still_matches_exactly_once() -> None:
    """``_apply_rules`` requires EXACTLY ONE match of each RENDER.yaml anchor line."""
    text = (_STOCK / "strategies/setup_d_long.strategy.yaml").read_text("utf-8")
    lines = text.split("\n")
    manifest = yaml.safe_load((_STOCK / "RENDER.yaml").read_text("utf-8"))
    slots = [
        s
        for s in manifest["slots"]
        if s["file"] == "strategies/setup_d_long.strategy.yaml"
    ]
    assert len(slots) == 3
    for slot in slots:
        assert lines.count(slot["anchor"]) == 1, slot["key"]


def _stock_policy(tmp_path: Path) -> Any:
    raw = _filled(
        _STOCK / "venue_constraint_policy.yaml",
        environment=_VENUE_POLICY_ENVIRONMENT,
        account=_VENUE_POLICY_ACCOUNT,
        instrument=_VENUE_POLICY_INSTRUMENT,
    )
    path = tmp_path / "venue_constraint_policy.yaml"
    path.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    return load_venue_constraint_policy(path, scheme=_SCHEME)


@pytest.mark.parametrize(
    ("won", "expected"),
    [
        ("199900", OrderAdmissibilityResult.ADMISSIBLE),
        ("199950", OrderAdmissibilityResult.INADMISSIBLE),
        ("270000", OrderAdmissibilityResult.ADMISSIBLE),
        ("270100", OrderAdmissibilityResult.INADMISSIBLE),
        ("1999", OrderAdmissibilityResult.ADMISSIBLE),
        ("2001", OrderAdmissibilityResult.INADMISSIBLE),
        ("200000", OrderAdmissibilityResult.ADMISSIBLE),
        ("200100", OrderAdmissibilityResult.INADMISSIBLE),
        ("500000", OrderAdmissibilityResult.ADMISSIBLE),
        ("500500", OrderAdmissibilityResult.INADMISSIBLE),
        ("1001000", OrderAdmissibilityResult.ADMISSIBLE),
        ("1000500", OrderAdmissibilityResult.INADMISSIBLE),
        (
            "10000000",
            OrderAdmissibilityResult.UNKNOWN,
        ),
    ],
)
def test_the_stock_tree_tick_ladder_resolves_each_rung(
    tmp_path: Path, won: str, expected: OrderAdmissibilityResult
) -> None:
    """The REAL stock file's ``price_band_ticks`` (×100), through the kernel predicate. The"""
    loaded = _stock_policy(tmp_path)
    assert loaded.policy.shape_constraints.tick_size is None
    constraints = loaded.policy.shape_constraints.model_copy(
        update={"price_min": 0, "price_max": 10**12}
    )
    shape = OrderShapeFields(
        price=int(won) * loaded.price_scale,
        quantity=1,
        order_type="LIMIT",
        tif="DAY",
        side="BUY",
        position_effect="OPEN",
        silently_rounded=False,
    )
    assert order_shape_admissible(shape, constraints) is expected


def test_the_stock_tree_tick_ladder_is_contiguous_from_one_won(tmp_path: Path) -> None:
    """No gap between rungs: every ×100 integer from 1원 to the top row's bound has a row."""
    rows = _stock_policy(tmp_path).policy.shape_constraints.price_band_ticks
    assert rows is not None and rows[0].band_min == 100
    for below, above in zip(rows, rows[1:]):
        assert above.band_min == below.band_max + 1


def test_the_stock_tree_states_the_price_scale_a_kis_mock_boot_checks(
    tmp_path: Path,
) -> None:
    """PR #927 review M1: ``ORD_UNPR = price / price_scale`` must divide by the scale the"""
    raw = _filled(
        _STOCK / "venue_constraint_policy.yaml",
        environment=_VENUE_POLICY_ENVIRONMENT,
        account=_VENUE_POLICY_ACCOUNT,
        instrument=_VENUE_POLICY_INSTRUMENT,
    )
    path = tmp_path / "venue_constraint_policy.yaml"
    path.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    assert load_venue_constraint_policy(path, scheme=_SCHEME).price_scale == 100


def _install_stock_tree(config_dir: Path, *, band_journal: Path | None = None) -> str:
    """The stock tree's calendar + its two filled venue policies over the fixture tree."""
    calendar_text = (_STOCK / "calendar.yaml").read_text(encoding="utf-8")
    (config_dir / "calendar.yaml").write_text(calendar_text, encoding="utf-8")
    time_path = config_dir / "time.yaml"
    time_cfg = yaml.safe_load(time_path.read_text(encoding="utf-8"))
    time_cfg["trading_calendar_version"] = yaml.safe_load(calendar_text)[
        "calendar_version"
    ]
    time_path.write_text(yaml.safe_dump(time_cfg, sort_keys=False), encoding="utf-8")
    for name in ("venue_constraint_policy.yaml", "order_construction_policy.yaml"):
        raw = _filled(
            _STOCK / name,
            environment=_VENUE_POLICY_ENVIRONMENT,
            account=_VENUE_POLICY_ACCOUNT,
            instrument=_VENUE_POLICY_INSTRUMENT,
            admits_flat_exit=name == "order_construction_policy.yaml",
        )
        if band_journal is not None and name == "venue_constraint_policy.yaml":
            raw["_runtime"]["band_source"]["band_journal_path"] = str(band_journal)
        (config_dir / name).write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
    venue = load_venue_constraint_policy(
        config_dir / "venue_constraint_policy.yaml", scheme=_SCHEME
    )
    ocp = load_order_construction_policy(
        config_dir / "order_construction_policy.yaml", scheme=_SCHEME
    )
    del ocp
    digest = venue.policy.canonical_digest
    assert digest is not None, "the loaded stock VCP carries no canonical_digest"
    return digest


def _boot(
    config_dir,
    data_dir,
    custody_root,
    *,
    hour: int,
    minute: int,
    construction=None,
):
    """``test_compose_root._compose`` with the construction's class set to ``krx-stock`` and"""
    fx.write_band_strategy_file(config_dir)
    facts = _LiveRuntimeFacts()
    runtime = compose_paper_runtime(
        config_dir,
        data_dir,
        custody_root,
        "non-live-test",
        construction=(
            fx.construction_config(instrument_class="krx-stock")
            if construction is None
            else construction
        ),
        aggregate_risk_inputs_provider=_aggregate_inputs,
        action_flow_inputs_provider=_action_flow_inputs_for(facts),
        transport_kind=TransportKind.KIS_MOCK,
        wall_clock=FixedWallClockReference(_kst_unix_ms(2026, 10, 19, hour, minute)),
    )
    facts.runtime = runtime
    return runtime


def _mock_stock_deployment(
    config_dir, custody_root, server, monkeypatch, *, band_journal: Path | None = None
) -> str:
    """The fixture tree sealed to the fake KIS host (dry_run), THEN the stock tree's files."""
    _sealed_mock_deployment(
        config_dir, custody_root, server, monkeypatch, mode="dry_run"
    )
    return _install_stock_tree(config_dir, band_journal=band_journal)


def test_the_stock_tree_boots_and_a_session_attempt_sends_nothing(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    tmp_path: Path,
    server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    venue_digest = _mock_stock_deployment(config_dir, custody_root, server, monkeypatch)
    runtime = _boot(config_dir, data_dir, custody_root, hour=10, minute=0)
    _reach_trusted(runtime)

    bound = _rows(runtime, "VENUE_POLICY_BOUND")
    assert [row["canonical_digest"] for row in bound] == [venue_digest]
    assert runtime.venue.shape_constraints.tick_size is None
    ticks = runtime.venue.shape_constraints.price_band_ticks
    assert ticks is not None and len(ticks) == 7
    assert runtime.venue.quantity_constraint.max_quantity == 1
    assert runtime.session_facts.phase_for_step3("krx-stock") == "CONTINUOUS"

    results = runtime.run_once((fx.crossing_event(),))
    flow = results[0].flow
    assert flow is not None
    verdicts = {v.step: v for v in flow.verdicts}
    assert verdicts[CommitmentStep.CANDIDATE_COMMAND_CONSTRUCTION].outcome is (
        StageOutcome.ADMIT
    )
    assert verdicts[CommitmentStep.VENUE_ADMISSIBILITY_DECISION].outcome is (
        StageOutcome.UNKNOWN
    )
    assert set(verdicts) == {
        CommitmentStep.DECISION_PROPOSAL,
        CommitmentStep.CANDIDATE_COMMAND_CONSTRUCTION,
        CommitmentStep.VENUE_ADMISSIBILITY_DECISION,
    }
    assert _kind_count(runtime, "SEND_SEALED") == 0

    runtime.rcl_log.close()
    runtime.evidence_store.close()


def test_at_0850_the_futures_session_is_open_but_the_stock_one_is_not(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    tmp_path: Path,
    server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stock tree's session is ``krx-stock``: 08:50 is futures CONTINUOUS, stock not."""
    _mock_stock_deployment(config_dir, custody_root, server, monkeypatch)
    runtime = _boot(config_dir, data_dir, custody_root, hour=8, minute=50)
    assert runtime.session_facts.phase_for_step3("krx-index-futures") == "CONTINUOUS"
    assert runtime.session_facts.phase_for_step3("krx-stock") != "CONTINUOUS"
    runtime.rcl_log.close()
    runtime.evidence_store.close()


def test_the_stock_ocp_declares_the_kis_mock_wire_codec_and_a_null_one_refuses_the_boot(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B3 (2026-10-24 dry-run). Generation 3 of this tree's OCP said ``wire_codec: null``, and"""
    from tos_runtime.transport.kis_mock.codec import KIS_ORDER_CASH_WIRE_FIELDS

    ocp = load_order_construction_policy(
        _write_filled(config_dir.parent, "order_construction_policy.yaml"),
        scheme=_SCHEME,
    )
    assert ocp.wire_codec_kind == "kis-order-cash-v1"
    assert ocp.wire_fields == KIS_ORDER_CASH_WIRE_FIELDS
    assert ocp.policy.policy_generation == 5

    _mock_stock_deployment(config_dir, custody_root, server, monkeypatch)
    path = config_dir / "order_construction_policy.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["_runtime"]["wire_codec"] = None
    path.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    with pytest.raises(VenuePolicyScopeMismatch, match="kis-order-cash-v1"):
        _boot(config_dir, data_dir, custody_root, hour=10, minute=0)


def _write_filled(directory: Path, name: str) -> Path:
    raw = _filled(
        _STOCK / name,
        environment=_VENUE_POLICY_ENVIRONMENT,
        account=_VENUE_POLICY_ACCOUNT,
        instrument=_VENUE_POLICY_INSTRUMENT,
        admits_flat_exit=name == "order_construction_policy.yaml",
    )
    path = directory / name
    path.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    return path


def test_the_stock_trees_mock_scope_egress_and_broker_facts_agree() -> None:
    """The three facts item 5 / item 6 / item 12 read off this tree, pinned against their own"""
    from tos.brokercap import mock_order_without_position_or_cash
    from tos_runtime.brokercap import load_broker_scopes
    from tos_runtime.brokercap.instance import load_instance_documents
    from tos_runtime.transport.kis_mock.broker_facts import load_broker_facts_config

    scopes = load_broker_scopes(
        _STOCK / "broker_scopes.yaml", environment_label="paper"
    )
    assert scopes.active_scope.name == "MOCK_STOCK_ORDER"
    assert mock_order_without_position_or_cash(scopes.active_scope.capability_tuples)

    assert scopes.instance_path is not None
    (mock_doc,) = [
        d
        for d in load_instance_documents(scopes.instance_path)
        if d.environment == "MOCK_VTS"
    ]
    egress = yaml.safe_load((_STOCK / "egress_coordinates.yaml").read_text("utf-8"))
    assert egress["endpoint"]["value"] == (
        f"{mock_doc.rest_base}/uapi/domestic-stock/v1/trading/order-cash"
    )
    assert "openapivts" in egress["endpoint"]["value"]

    facts = load_broker_facts_config(_STOCK / "broker_facts.yaml")
    assert facts.balance_tr_id.startswith("V")


_RAW_CLOSE_FIELD_KEY = "close_x100"
_SNAPPED_CLOSE_FIELD_KEY = "close_tick_x100"
_OFF_GRID_CLOSE_X100 = 17_935_000
_SNAPPED_CLOSE_X100 = 17_930_000


def _shipped_construction(tmp_path: Path):
    """The tree's OWN ``construction.yaml``, with only its two deployment coordinates filled."""
    raw = yaml.safe_load((_STOCK / "construction.yaml").read_text(encoding="utf-8"))
    assert (raw["account"], raw["instrument"]) == ("TBD", "TBD")
    raw["account"] = _VENUE_POLICY_ACCOUNT
    raw["instrument"] = _VENUE_POLICY_INSTRUMENT
    path = tmp_path / "shipped-construction.yaml"
    path.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    return load_construction_config(path)


def _band_journal(tmp_path: Path) -> Path:
    """One ``cp3-band/1`` line whose bounds straddle the measured close, on the ladder."""
    path = tmp_path / "band.jsonl"
    path.write_text(
        json.dumps(
            {
                "kind": "cp3-band/1",
                "source_id": "tos-cp3-live/0.1.0",
                "instrument": _VENUE_POLICY_INSTRUMENT,
                "trading_date": "20261019",
                "tr_id": "FHKST01010100",
                "upper": "200000.00",
                "lower": "160000.00",
                "basis": "180000.00",
                "raw_payload_digest": "b" * 64,
                "producer_continuity_id": "band-probe/1",
                "as_of_ms": 1_760_577_960_000,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _tick_carrying_the_measured_close(*, snapped_field: bool, seq: int = 1):
    """The suite's crossing tick, with the 12-18 journal's own off-grid close aboard."""
    base = fx.crossing_event(seq=seq)
    payload = base.decision_tick
    assert payload is not None
    published = {_RAW_CLOSE_FIELD_KEY: _OFF_GRID_CLOSE_X100}
    if snapped_field:
        published[_SNAPPED_CLOSE_FIELD_KEY] = _SNAPPED_CLOSE_X100
    view = payload.value_view
    assert view is not None
    return EngineEvent(
        kind=EventKind.DECISION_TICK,
        decision_tick=DecisionTickPayload(
            instrument_key=payload.instrument_key,
            capsule=payload.capsule,
            time=payload.time,
            reference=payload.reference,
            value_view=view.model_copy(
                update={
                    "values": view.values
                    + tuple(
                        ContextValue(
                            field_key=field_key,
                            value=value,
                            as_of=seq,
                            payload_digest=f"payload-digest-{seq}",
                            observation_ref=f"raw-compose-{seq}",
                        )
                        for field_key, value in published.items()
                    )
                }
            ),
        ),
    )


def test_an_off_grid_close_is_constructed_and_judged_at_the_snapped_price(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    tmp_path: Path,
    server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#1390: the shipped tree's two price keys both read the snapped field, so the bar whose"""
    _mock_stock_deployment(
        config_dir,
        custody_root,
        server,
        monkeypatch,
        band_journal=_band_journal(tmp_path),
    )
    runtime = _boot(
        config_dir,
        data_dir,
        custody_root,
        hour=10,
        minute=0,
        construction=_shipped_construction(tmp_path),
    )
    _reach_trusted(runtime)
    assert runtime.venue.shape_constraints.price_min == 16_000_000

    results = runtime.run_once((_tick_carrying_the_measured_close(snapped_field=True),))
    flow = results[0].flow
    assert flow is not None
    verdicts = {v.step: v for v in flow.verdicts}

    construction = runtime.construction_stage.construction
    assert construction is not None and construction.command is not None
    price_axis = construction.command.axis_value(ConformanceAxis.PRICE)
    assert price_axis is not None and Decimal(price_axis) == _SNAPPED_CLOSE_X100
    assert runtime.venue_stage.resolved_shape is not None
    assert runtime.venue_stage.resolved_shape.price == _SNAPPED_CLOSE_X100
    assert verdicts[CommitmentStep.VENUE_ADMISSIBILITY_DECISION].outcome is (
        StageOutcome.ADMIT
    )
    assert (
        order_shape_admissible(
            runtime.venue_stage.resolved_shape.model_copy(
                update={"price": _OFF_GRID_CLOSE_X100}
            ),
            runtime.venue.shape_constraints,
        )
        is OrderAdmissibilityResult.INADMISSIBLE
    )

    runtime.rcl_log.close()
    runtime.evidence_store.close()


def test_a_bar_whose_snapped_field_is_absent_constructs_nothing_and_sends_nothing(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    tmp_path: Path,
    server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail-closed half: the producer OMITS the key off the ladder, and an absent price is a"""
    _mock_stock_deployment(
        config_dir,
        custody_root,
        server,
        monkeypatch,
        band_journal=_band_journal(tmp_path),
    )
    runtime = _boot(
        config_dir,
        data_dir,
        custody_root,
        hour=10,
        minute=0,
        construction=_shipped_construction(tmp_path),
    )
    _reach_trusted(runtime)

    results = runtime.run_once(
        (_tick_carrying_the_measured_close(snapped_field=False),)
    )
    flow = results[0].flow
    assert flow is not None
    verdicts = {v.step: v for v in flow.verdicts}

    construction = runtime.construction_stage.construction
    assert construction is not None and construction.command is None
    assert verdicts[CommitmentStep.CANDIDATE_COMMAND_CONSTRUCTION].outcome is (
        StageOutcome.DENY
    )
    assert runtime.venue_stage.resolved_shape is None
    assert CommitmentStep.VENUE_ADMISSIBILITY_DECISION not in verdicts
    assert _kind_count(runtime, "SEND_SEALED") == 0

    runtime.rcl_log.close()
    runtime.evidence_store.close()


def test_a_leaf_recorded_under_the_previous_price_key_reboots_without_diverging(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    tmp_path: Path,
    server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Design §4: boot replay re-derives from the recorded inbox rows, so moving the price"""
    _mock_stock_deployment(
        config_dir,
        custody_root,
        server,
        monkeypatch,
        band_journal=_band_journal(tmp_path),
    )
    shipped = _shipped_construction(tmp_path)
    previous = replace(
        shipped,
        price_field_key=_RAW_CLOSE_FIELD_KEY,
        shape_price_field_key=_RAW_CLOSE_FIELD_KEY,
    )
    runtime = _boot(
        config_dir, data_dir, custody_root, hour=10, minute=0, construction=previous
    )
    _reach_trusted(runtime)
    results = runtime.run_once((_tick_carrying_the_measured_close(snapped_field=True),))
    assert results[0].flow is not None
    digests = [row["outcome_digest"] for row in _rows(runtime, "EVENT_CONSUMED")]
    assert any(digests), "nothing recorded — the replay compare below would be trivial"
    runtime.rcl_log.close()
    runtime.evidence_store.close()

    rebooted = _boot(
        config_dir, data_dir, custody_root, hour=10, minute=1, construction=shipped
    )
    assert [row["outcome_digest"] for row in _rows(rebooted, "EVENT_CONSUMED")] == (
        digests
    )
    *_, replayed = _rows(rebooted, "REPLAY_VERDICT_IDENTICAL")
    assert replayed["total_compared"] == len(digests)
    assert _kind_count(rebooted, "REPLAY_DIVERGED") == 0
    rebooted.rcl_log.close()
    rebooted.evidence_store.close()
