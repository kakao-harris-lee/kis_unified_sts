"""What the REAL deployed files under ``config/tos_runtime/paper/`` must MEAN — loaders,

refusals, cross-file agreement, and the bootproof fixture's own pins. The
``file::key -> literal`` register that used to sit here was retired (operator decision
2026-12-03): 55 of its 57 leaves are files the tenant trees copy byte-identically
(``test_tenant_tree_copies.py``), and the two that are not now have named assertions of
their own below.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from tos_runtime.authority.epoch import AuthorityConfigError, load_authority_config
from tos_runtime.brokercap.scopes import BrokerScopeConfigError, load_broker_scopes
from tos_runtime.compose._construction_config import (
    CONSTRUCTION_CONFIG_NAME,
    ConstructionConfigError,
    load_construction_config,
)
from tos_runtime.compose._egress_coordinates import (
    EgressCoordinateConfigError,
    load_egress_coordinates,
)
from tos_runtime.compose._engine_config import EngineConfigError, load_engine_config
from tos_runtime.compose._engine_wiring import (
    EngineDriverConfigError,
    load_engine_driver_config,
)
from tos_runtime.compose._preconditions import (
    CoordinatorPreconditionsConfigError,
    load_coordinator_preconditions_config,
)
from tos_runtime.compose._risk_attestations import (
    RiskAttestationConfigError,
    load_risk_attestations,
)
from tos_runtime.currentness.config import (
    CurrentnessConfigError,
    load_currentness_config,
)
from tos_runtime.marketfeed.policy import (
    CRITICAL_INPUT_POLICY_CONFIG_NAME,
    load_critical_input_policy,
)
from tos_runtime.posttrade.config import FinalityConfigError, load_finality_config
from tos_runtime.release.config import (
    ReleaseAdmissionConfigError,
    load_release_config,
)
from tos_runtime.safety.monitoring import MonitoringConfigError, MonitoringService
from tos_runtime.time.config import TimeConfigError, load_time_config

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_REPO_ROOT = Path(__file__).resolve().parents[4]
_DEPLOY_DIR = _REPO_ROOT / "config" / "tos_runtime" / "paper"

_ENVIRONMENT_LABEL = "non-live-test"

_ADOPTED_BY_THIS_WAVE: tuple[str, ...] = (
    "time.yaml",
    "authority.yaml",
    "release.yaml",
    "currentness.yaml",
    "risk_attestations.yaml",
    "egress_coordinates.yaml",
    "broker_scopes.yaml",
    "engine.yaml",
    "engine_driver.yaml",
    "coordinator_preconditions.yaml",
    "finality.yaml",
    "monitor_coverage.yaml",
)


def _read(name: str) -> str:
    return (_DEPLOY_DIR / name).read_text(encoding="utf-8")


def _mapping(name: str) -> dict[str, Any]:
    raw = yaml.safe_load(_read(name))
    assert isinstance(raw, dict), f"{name} did not load as a mapping"
    return raw


def _leaves(node: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Every non-mapping node, as ``(dotted.path, value)``. A list is ONE leaf."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _leaves(value, f"{prefix}.{key}" if prefix else str(key))
    else:
        yield prefix, node


def _deploy_copy(tmp_path: Path, *names: str) -> Path:
    """Copy REAL deploy files into ``tmp_path`` so a test may mutate them — the named ones,"""
    dest = tmp_path / "deploy"
    dest.mkdir(exist_ok=True)
    for name in names or _ADOPTED_BY_THIS_WAVE:
        (dest / name).write_text(_read(name), encoding="utf-8")
    return dest


def _resolve_dotted(mapping: dict[str, Any], dotted: str) -> Any:
    cursor: Any = mapping
    for key in dotted.split("."):
        cursor = cursor[key]
    return cursor


def _substitute_scalar_line(path: Path, dotted_key: str, new_value_text: str) -> None:
    """Rewrite the one YAML line holding ``dotted_key``'s scalar so it holds"""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    parts = dotted_key.split(".")
    start = 0
    for anchor in parts[:-1]:
        anchor_pattern = re.compile(rf"^\s*{re.escape(anchor)}:\s*$")
        anchor_hits = [
            i for i in range(start, len(lines)) if anchor_pattern.match(lines[i])
        ]
        assert (
            anchor_hits
        ), f"{path.name}: anchor {anchor!r} of {dotted_key!r} not found"
        start = anchor_hits[0] + 1
    key = parts[-1]
    pattern = re.compile(rf"^(\s*){re.escape(key)}:(?:\s|$)")
    hits = [i for i in range(start, len(lines)) if pattern.match(lines[i])]
    if len(parts) == 1:
        assert len(hits) == 1, (
            f"{path.name}: {key!r} matched {len(hits)} lines, expected exactly 1 "
            "(add a dotted anchor)"
        )
    assert hits, f"{path.name}: {dotted_key!r} matched no line"
    index = hits[0]
    match = pattern.match(lines[index])
    assert match is not None
    lines[index] = f"{match.group(1)}{key}: {new_value_text}\n"
    path.write_text("".join(lines), encoding="utf-8")


def _text_set_null(path: Path, dotted_key: str) -> None:
    """Flip one scalar leaf back to ``null`` (named-TBD), asserting it was filled first — a"""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert (
        _resolve_dotted(raw, dotted_key) is not None
    ), f"{path.name}:{dotted_key} was already null"
    _substitute_scalar_line(path, dotted_key, "null")


def _no_op_observer() -> Any:
    raise AssertionError("observer must not be reached during config load")


def _monitoring_service(config_dir: Path) -> MonitoringService:
    """Construct the service purely to exercise its config load — every injected observer"""
    return MonitoringService(
        config_path=config_dir / "monitor_coverage.yaml",
        evidence_tip_observer=lambda: _no_op_observer(),
        inbox_unconsumed_observer=lambda: _no_op_observer(),
        monotonic_ns=lambda: _no_op_observer(),
        evidence_recorder=lambda *_args, **_kwargs: _no_op_observer(),
    )


@dataclass(frozen=True)
class _LoadablePin:
    """One adopted file that loads cleanly, plus the one leaf a mutation nulls."""

    label: str
    files: tuple[str, ...]
    load: Callable[[Path], object]
    error: type[Exception]
    mutate: tuple[str, str]


_LOADABLE: tuple[_LoadablePin, ...] = (
    _LoadablePin(
        label="time.yaml",
        files=("time.yaml",),
        load=lambda d: load_time_config(d / "time.yaml"),
        error=TimeConfigError,
        mutate=("time.yaml", "MAX_time_source_precision_ms"),
    ),
    _LoadablePin(
        label="authority.yaml",
        files=("authority.yaml",),
        load=lambda d: load_authority_config(d / "authority.yaml"),
        error=AuthorityConfigError,
        mutate=("authority.yaml", "containment_bound_ms"),
    ),
    _LoadablePin(
        label="release.yaml",
        files=("release.yaml",),
        load=lambda d: load_release_config(d / "release.yaml"),
        error=ReleaseAdmissionConfigError,
        mutate=("release.yaml", "admission_result"),
    ),
    _LoadablePin(
        label="currentness.yaml",
        files=("currentness.yaml",),
        load=lambda d: load_currentness_config(d / "currentness.yaml"),
        error=CurrentnessConfigError,
        mutate=("currentness.yaml", "B_capability_claim_to_send"),
    ),
    _LoadablePin(
        label="risk_attestations.yaml",
        files=("risk_attestations.yaml",),
        load=lambda d: load_risk_attestations(d / "risk_attestations.yaml"),
        error=RiskAttestationConfigError,
        mutate=("risk_attestations.yaml", "numerically_safe.attested"),
    ),
    _LoadablePin(
        label="egress_coordinates.yaml",
        files=("egress_coordinates.yaml",),
        load=lambda d: load_egress_coordinates(
            d / "egress_coordinates.yaml", environment_label=_ENVIRONMENT_LABEL
        ),
        error=EgressCoordinateConfigError,
        mutate=("egress_coordinates.yaml", "route_identity.value"),
    ),
    _LoadablePin(
        label="broker_scopes.yaml",
        files=("broker_scopes.yaml",),
        load=lambda d: load_broker_scopes(
            d / "broker_scopes.yaml", environment_label=_ENVIRONMENT_LABEL
        ),
        error=BrokerScopeConfigError,
        mutate=("broker_scopes.yaml", "active_scope"),
    ),
    _LoadablePin(
        label="engine.yaml",
        files=("engine.yaml",),
        load=lambda d: load_engine_config(d / "engine.yaml"),
        error=EngineConfigError,
        mutate=("engine.yaml", "max_unresolved_send_per_scope"),
    ),
    _LoadablePin(
        label="engine_driver.yaml",
        files=("engine_driver.yaml",),
        load=lambda d: load_engine_driver_config(d / "engine_driver.yaml"),
        error=EngineDriverConfigError,
        mutate=("engine_driver.yaml", "replay_window_events"),
    ),
    _LoadablePin(
        label="coordinator_preconditions.yaml",
        files=("coordinator_preconditions.yaml",),
        load=lambda d: load_coordinator_preconditions_config(
            d / "coordinator_preconditions.yaml"
        ),
        error=CoordinatorPreconditionsConfigError,
        mutate=("coordinator_preconditions.yaml", "live_authorization_state"),
    ),
    _LoadablePin(
        label="monitor_coverage.yaml",
        files=("monitor_coverage.yaml",),
        load=_monitoring_service,
        error=MonitoringConfigError,
        mutate=("monitor_coverage.yaml", "coverage.bounds.max_inbox_unconsumed"),
    ),
)


def _loadable_ids() -> list[str]:
    return [pin.label for pin in _LOADABLE]


@pytest.mark.parametrize("pin", _LOADABLE, ids=_loadable_ids())
def test_real_deploy_file_loads_through_its_real_loader(pin: _LoadablePin) -> None:
    """A-2: the file an operator actually deploys is read by the loader that reads it at"""
    pin.load(_DEPLOY_DIR)


@pytest.mark.parametrize("pin", _LOADABLE, ids=_loadable_ids())
def test_named_tbd_mutation_of_one_approved_value_refuses(
    pin: _LoadablePin, tmp_path: Path
) -> None:
    """Mutation lens: the SAME real values with exactly one approved leaf flipped back to"""
    config_dir = _deploy_copy(tmp_path, *pin.files)
    file_name, key = pin.mutate
    _text_set_null(config_dir / file_name, key)
    with pytest.raises(pin.error, match=re.escape(key.split(".")[-1])):
        pin.load(config_dir)


def test_live_authorization_state_is_the_only_supported_posture() -> None:
    """Proposal §1 [S] — the single value ``compose/_preconditions.py``'s"""
    assert (
        _mapping("coordinator_preconditions.yaml")["live_authorization_state"]
        == "NOT_AUTHORIZED"
    )


def test_nonlive_broker_consuming_is_not_admitted() -> None:
    """Proposal §4.1 ⚠ — the narrower posture. Turning this on is a separate operator"""
    admitted = _mapping("coordinator_preconditions.yaml")["nonlive_broker_consuming"][
        "admitted"
    ]
    assert admitted is False


def test_active_scope_is_the_only_non_broker_reaching_scope() -> None:
    """Proposal §4.1 ⚠ — ``SYNTHETIC_FUTURES_ORDER`` is the one scope in the table that"""
    assert _mapping("broker_scopes.yaml")["active_scope"] == "SYNTHETIC_FUTURES_ORDER"


def test_release_admission_is_admit_paired_with_no_restriction() -> None:
    """Proposal §4.1 ⚠ — ``ADMIT`` (never the non-existent ``ADMITTED`` the proposal's own"""
    release = _mapping("release.yaml")
    assert release["admission_result"] == "ADMIT"
    assert release["restriction_present"] is False
    assert release["restriction_state_resolved"] is True


def test_all_six_risk_attestations_are_operator_asserted() -> None:
    """Proposal §4.1 ⚠ — six step 6/7 admission witnesses with NO Phase 2 producer. These"""
    attestations = _mapping("risk_attestations.yaml")
    assert sorted(attestations) == [
        "all_fields_attributed",
        "economic_commitment_exclusive",
        "flow_commitment_exclusive",
        "limit_source_is_injected_envelope",
        "numerically_safe",
        "valuation_ok",
    ]
    for field, block in attestations.items():
        assert block["attested"] is True, field


def test_replay_window_covers_the_whole_inbox() -> None:
    """Proposal §4.2 ⚠ (review-794 HIGH-1): the file's own header warns that a window smaller"""
    assert _mapping("engine_driver.yaml")["replay_window_events"] == 1_000_000


def test_only_one_send_may_be_unresolved_per_scope() -> None:
    """One outstanding send per scope — the shipped bound, asserted on the deploy file.

    ``engine.yaml`` is the one adopted file the tenant trees do NOT copy byte-identically
    (``test_tenant_tree_copies.py`` lists it as a declared divergence), so a silent edit
    here is caught by nothing else.
    """
    # SAFETY: raising this admits a second unresolved send in the same scope, which is
    # how one decision becomes two live orders at the broker.
    assert _mapping("engine.yaml")["max_unresolved_send_per_scope"] == 1


def test_the_dsl_evaluation_budget_is_the_shipped_bound() -> None:
    """The step ceiling a single DSL evaluation may spend, on the same uncopied file."""
    # SAFETY: this is the only bound that stops a tenant's declarative rules from
    # evaluating without end inside one bar's decision.
    assert _mapping("engine.yaml")["dsl_evaluation_budget_steps"] == 64


def test_an_outstanding_send_becomes_unresolved_after_two_seconds() -> None:
    """``engine/_timeout_tracker.py`` marks a pending send timed out once this much has

    passed since it started (``now_ms - started_at_ms >= max_send_result_wait_ms``).
    """
    # SAFETY: raising this leaves a send the broker may already have filled counted as
    # still in flight for longer, and the scope stays occupied by an attempt whose
    # result nobody has demanded yet.
    assert _mapping("time.yaml")["MAX_send_result_wait_ms"] == 2000


def test_a_critical_input_is_stale_at_the_consumer_after_one_second() -> None:
    """``marketfeed/time_projection.py`` passes this as ``maximum_consumer_age_ms`` — the

    ceiling on a critical input's age measured where it is CONSUMED, not where it was
    produced.
    """
    # SAFETY: raising this admits an older critical input as fresh, so a decision is
    # taken on a price the market has already left.
    assert _mapping("time.yaml")["MAX_critical_input_consumer_receipt_age_ms"] == 1000


def test_the_clock_trust_bounds_are_the_shipped_three() -> None:
    """The three bounds ``time/service.py`` judges a clock by — disagreement between

    sources, how far ahead of now a timestamp may sit, and how long this process may
    have been suspended. ``authority/iap.py`` reads the latter two as well.
    """
    time_cfg = _mapping("time.yaml")
    # SAFETY: each of these is a ceiling above which the time owner STOPS trusting the
    # clock. Raising any of them makes it keep trusting a worse one, and every
    # freshness and ordering verdict downstream is computed from that clock.
    assert time_cfg["MAX_time_source_disagreement_ms"] == 50
    assert time_cfg["MAX_future_timestamp_tolerance_ms"] == 50
    assert time_cfg["MAX_process_suspension_ms"] == 2000


def test_the_capsule_digest_binds_both_the_account_and_the_instrument() -> None:
    """``compose/_request_digest.py``'s default stand-in digests exactly these

    construction fields (``{name: getattr(construction, name) for name in
    capsule_terminus_fields}``), so the list IS the digest's preimage.
    """
    # SAFETY: dropping "instrument" leaves the synthetic capsule's request digest equal
    # for two different instruments, so a duplicate check that compares digests stops
    # telling one instrument's send from another's.
    assert _mapping("egress_coordinates.yaml")["capsule_terminus_fields"]["value"] == [
        "account",
        "instrument",
    ]


def test_time_trading_calendar_version_matches_the_deployed_calendar() -> None:
    """``calendar/owner.py:170-179`` refuses to boot (``SessionCalendarMismatch``) when the"""
    assert (
        _mapping("time.yaml")["trading_calendar_version"]
        == _mapping("calendar.yaml")["calendar_version"]
    )


def test_snapshot_heartbeat_is_shorter_than_the_closed_evaluate_interval() -> None:
    """The ``TIME_HEALTH_SNAPSHOT`` heartbeat must be STRICTLY shorter than the closed-session"""
    heartbeat_ms = _mapping("time.yaml")["time_health_snapshot_heartbeat_ms"]
    closed_interval_ms = _mapping("marketfeed.yaml")["time_evaluate_closed_interval_ms"]
    assert heartbeat_ms < closed_interval_ms, (
        f"time_health_snapshot_heartbeat_ms={heartbeat_ms} must be < "
        f"time_evaluate_closed_interval_ms={closed_interval_ms}"
    )


def test_required_dimensions_is_the_whole_mandated_floor() -> None:
    """Operator 2026-09-23 "그대로 사용" — proposal §6 item 6 had left this a design call;"""
    from tos.cur import MANDATED_DIMENSION_FLOOR

    declared = _mapping("currentness.yaml")["required_dimensions"]
    assert declared == sorted(key.value for key in MANDATED_DIMENSION_FLOOR)
    assert len(declared) == 9


def test_a_claimed_capability_may_be_sent_with_for_half_a_second() -> None:
    """``currentness/config.py`` reads this key as ``max_claim_to_send_bound_ms`` — the

    window between claiming a transmission capability and actually sending with it.
    """
    # SAFETY: raising this lets a capability claimed on facts that have since changed
    # still carry a send, which is the stale-claim path currentness exists to close.
    assert _mapping("currentness.yaml")["B_capability_claim_to_send"] == 500


def test_monitor_coverage_bounds_use_the_earlier_recommended_values() -> None:
    """Operator 2026-09-23 "추천 값이 있으면 활용". Proposal §6 item 5 called these "상위"""
    bounds = _mapping("monitor_coverage.yaml")["coverage"]["bounds"]
    assert bounds["max_evidence_tip_stall_ms"] == 60_000
    assert bounds["max_inbox_unconsumed"] == 100


@pytest.mark.parametrize("key", ["source_revision"])
def test_finality_undetermined_keys_are_still_null(key: str) -> None:
    """What is STILL unfilled after the 2026-09-23 operator answers."""
    assert _mapping("finality.yaml")[key] is None


def test_finality_refuses_while_those_keys_are_undetermined() -> None:
    """The refusal key moved from ``value_date`` to ``source_revision`` when the former was"""
    with pytest.raises(FinalityConfigError, match="source_revision"):
        load_finality_config(_DEPLOY_DIR / "finality.yaml")


def test_the_finality_settlement_day_and_overdue_wait_are_the_shipped_pair() -> None:
    """The two filled finality values the release path reads: the settlement day stamped

    on every finality record (``posttrade/finality.py``) and how long an unproven
    release waits before ``posttrade/release_consumer.py`` records it overdue.
    """
    finality = _mapping("finality.yaml")
    # SAFETY: a different value_date stamps the wrong settlement day on records the
    # reconciliation reads back, and raising release_proof_wait_ms delays the overdue
    # evidence for a capacity release that never proved — the signal that a
    # reservation is stuck.
    assert finality["value_date"] == "T+1"
    assert finality["release_proof_wait_ms"] == 60000


def _critical_input_scheme() -> Any:
    from tos.canonical import EV_L1_PROVISIONAL_VERSION, get_scheme

    return get_scheme(EV_L1_PROVISIONAL_VERSION)


def _critical_input_field_keys(config_dir: Path) -> frozenset[str]:
    loaded = load_critical_input_policy(
        config_dir / CRITICAL_INPUT_POLICY_CONFIG_NAME,
        scheme=_critical_input_scheme(),
    )
    return frozenset(loaded.fields_by_key)


def test_construction_price_field_keys_match_the_deployed_critical_input_policy() -> (
    None
):
    """A-4, both branches of proposal §5.4 — whichever one the deployment lands on:"""
    construction_path = _DEPLOY_DIR / CONSTRUCTION_CONFIG_NAME
    policy_path = _DEPLOY_DIR / CRITICAL_INPUT_POLICY_CONFIG_NAME
    if not construction_path.is_file():
        assert not policy_path.is_file(), (
            "critical_input_policy.yaml is adopted but construction.yaml is not — "
            "proposal §5.4 admits only 'both' or 'neither'"
        )
        return
    assert policy_path.is_file(), (
        "construction.yaml and critical_input_policy.yaml must be adopted TOGETHER — "
        "the construction loader cannot cross-check the policy file itself"
    )
    construction = _mapping(CONSTRUCTION_CONFIG_NAME)
    declared = _critical_input_field_keys(_DEPLOY_DIR)
    assert construction["price_field_key"] in declared
    assert construction["shape_price_field_key"] in declared


_FIXTURE_SENTENCE = "부팅 증명 픽스처 — 거래 전략 아님 · 대칭은 전략 제안 경로 착지 후 · 운영자 선택 (가) 2026-09-23"

_FIXTURE_PROVENANCE = "2026-09-23-tos-paper-coordinates-and-first-boot-design.md"

_BOOTPROOF_FIXTURE_FILES: tuple[str, ...] = (
    "construction.yaml",
    "marketfeed.yaml",
    "critical_input_policy.yaml",
    "strategies/bootproof_band.strategy.yaml",
)

_UNRENDERED_PLACEHOLDERS: dict[str, Any] = {
    "construction.yaml::account": "TBD",
    "construction.yaml::instrument": "TBD",
    "marketfeed.yaml::instruments": ["TBD"],
    "marketfeed.yaml::account": "TBD",
    "marketfeed.yaml::journal_path": "TBD",
}

_FIXTURE_VALUE_PINS: dict[str, Any] = {
    "construction.yaml::account": "TBD",
    "construction.yaml::instrument": "TBD",
    "construction.yaml::action_class": "NEW_LONG",
    "construction.yaml::outbound_side": "BUY",
    "construction.yaml::instrument_class": "krx-index-futures",
    "construction.yaml::price_field_key": "close",
    "construction.yaml::shape_price_field_key": "close",
    "marketfeed.yaml::instruments": ["TBD"],
    "marketfeed.yaml::account": "TBD",
    "marketfeed.yaml::journal_path": "TBD",
    "marketfeed.yaml::instrument_class": "krx-index-futures",
    "marketfeed.yaml::direction": "LONG",
    "marketfeed.yaml::quantity_basis": "RISK",
    "marketfeed.yaml::unit": "CONTRACTS",
    "marketfeed.yaml::intake_kind": "journal",
    "marketfeed.yaml::poll_interval_ms": 400,
    "marketfeed.yaml::journal_pass_allowance_ms": 100,
    "marketfeed.yaml::time_evaluate_closed_interval_ms": 60000,
    "marketfeed.yaml::snapshot_age_bound": 20,
    "marketfeed.yaml::interval_width": 10,
    "critical_input_policy.yaml::policy_id": "tos-paper-critical-input-bootproof-g1",
    "critical_input_policy.yaml::policy_version": "1.0.0",
    "critical_input_policy.yaml::policy_generation": 1,
    "critical_input_policy.yaml::issuer_principal_id": (
        "tos-paper-critical-input-issuer-bootproof-g1"
    ),
    "critical_input_policy.yaml::environment": "paper",
    "critical_input_policy.yaml::decision_class": "entry",
    "critical_input_policy.yaml::intended_use": "entry-decision",
    "critical_input_policy.yaml::fields": [
        {
            "field_key": field_key,
            "unit": "KRW",
            "scale": "minor",
            "multiplier": "1",
            "sign": "POSITIVE",
            "max_age_ms": 600000,
        }
        for field_key in ("close", "lower_band", "upper_band")
    ],
    "strategies/bootproof_band.strategy.yaml::dsl_version": "tos-paper-bootproof-dsl-g1",
    "strategies/bootproof_band.strategy.yaml::config_binding_version": (
        "tos-paper-bootproof-cfg-g1"
    ),
    "strategies/bootproof_band.strategy.yaml::policy.rules": [
        {
            "all_of": [
                {
                    "left": {"ref": ["capsule", "resolved_values", "close"]},
                    "op": "LT",
                    "right": {"ref": ["capsule", "resolved_values", "lower_band"]},
                }
            ],
            "decision": {
                "kind": "ACTION",
                "rationale": "부팅 증명 픽스처 — close 가 lower_band 아래. 거래 근거 아님.",
                "target": {
                    "kind": "ACTION",
                    "account": "TBD",
                    "instrument": "TBD",
                    "direction": "LONG",
                    "position_effect": "OPEN",
                    "quantity_basis": "RISK",
                    "edge_or_confidence": "bootproof-fixture",
                    "rationale": "부팅 증명 픽스처 — 거래 전략 아님.",
                },
            },
        }
    ],
    "strategies/bootproof_band.strategy.yaml::policy.default.kind": "NO_ACTION",
    "strategies/bootproof_band.strategy.yaml::policy.default.rationale": (
        "부팅 증명 픽스처 — 밴드 안. 제안 없음."
    ),
}


def _fixture_leaf_refs() -> dict[str, Any]:
    found: dict[str, Any] = {}
    for name in _BOOTPROOF_FIXTURE_FILES:
        raw = yaml.safe_load((_DEPLOY_DIR / name).read_text(encoding="utf-8"))
        for path, value in _leaves(raw):
            found[f"{name}::{path}"] = value
    return found


@pytest.mark.parametrize("name", _BOOTPROOF_FIXTURE_FILES)
def test_bootproof_fixture_says_what_it_is(name: str) -> None:
    """Each fixture file must say, in its own header, that it is a boot proof and not a"""
    text = (_DEPLOY_DIR / name).read_text(encoding="utf-8")
    assert _FIXTURE_SENTENCE in text, name
    assert _FIXTURE_PROVENANCE in text, name


def test_every_bootproof_fixture_leaf_is_pinned() -> None:
    """Completeness gate — the same one the 18 approved files get. A leaf added to a fixture"""
    unaccounted = sorted(
        ref for ref in _fixture_leaf_refs() if ref not in _FIXTURE_VALUE_PINS
    )
    assert not unaccounted, f"unpinned boot-proof fixture leaves: {unaccounted}"


def test_no_bootproof_pin_names_a_leaf_that_no_longer_exists() -> None:
    present = _fixture_leaf_refs()
    stale = sorted(ref for ref in _FIXTURE_VALUE_PINS if ref not in present)
    assert not stale, f"_FIXTURE_VALUE_PINS names leaves that no longer exist: {stale}"


@pytest.mark.parametrize("ref", sorted(_FIXTURE_VALUE_PINS))
def test_bootproof_fixture_value_is_unchanged(ref: str) -> None:
    name, dotted = ref.split("::", 1)
    raw = yaml.safe_load((_DEPLOY_DIR / name).read_text(encoding="utf-8"))
    assert _resolve_dotted(raw, dotted) == _FIXTURE_VALUE_PINS[ref]


@pytest.mark.parametrize("ref", sorted(_UNRENDERED_PLACEHOLDERS))
def test_unrendered_coordinate_slot_carries_the_placeholder_its_loader_refuses(
    ref: str,
) -> None:
    """Every coordinate slot carries the SAME named-TBD token, and its loader refuses it."""
    name, dotted = ref.split("::", 1)
    raw = yaml.safe_load((_DEPLOY_DIR / name).read_text(encoding="utf-8"))
    assert _resolve_dotted(raw, dotted) == _UNRENDERED_PLACEHOLDERS[ref]


def test_unrendered_fixtures_refuse_through_their_own_loaders_naming_the_key() -> None:
    """The committed (unrendered) fixtures must REFUSE, each naming its own coordinate key."""
    with pytest.raises(ConstructionConfigError, match="account"):
        load_construction_config(_DEPLOY_DIR / CONSTRUCTION_CONFIG_NAME)

    from tos_runtime.compose._marketfeed_wiring import (
        MarketFeedConfigError,
        load_marketfeed_config,
    )

    with pytest.raises(MarketFeedConfigError, match="instruments"):
        load_marketfeed_config(_DEPLOY_DIR / "marketfeed.yaml")

    from tos_runtime.strategy.loader import StrategyLoadError, load_strategies

    def _never(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the named-TBD walk precedes parse/admit")

    with pytest.raises(StrategyLoadError, match="target.account"):
        load_strategies(_DEPLOY_DIR / "strategies", parse=_never, admit=_never)


def _rendered_marketfeed_mapping(tmp_path: Path, **overrides: Any) -> Path:
    """The COMMITTED ``marketfeed.yaml`` with only its three coordinate slots filled — what"""
    raw = _mapping("marketfeed.yaml")
    raw["instruments"] = ["101W09"]
    raw["account"] = "00000000-01"
    raw["journal_path"] = str(tmp_path / "journal.jsonl")
    raw.update(overrides)
    path = tmp_path / "marketfeed.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path


def test_the_committed_pacing_fits_the_approved_freshness_budget(
    tmp_path: Path,
) -> None:
    """The two approved files are cross-checked against EACH OTHER, by the guard that runs at"""
    from tos_runtime.compose._marketfeed_wiring import (
        _load_config_within_freshness_budget,
    )

    time_config = load_time_config(_DEPLOY_DIR / "time.yaml")
    config = _load_config_within_freshness_budget(
        _rendered_marketfeed_mapping(tmp_path), time_config
    )
    assert config.poll_interval_ms == 400
    assert config.journal_pass_allowance_ms == 100


def test_the_superseded_poll_interval_would_be_refused_at_boot(tmp_path: Path) -> None:
    """The regression pin with a named input: restore ONLY the superseded"""
    from tos_runtime.compose._marketfeed_wiring import (
        MarketFeedConfigError,
        _load_config_within_freshness_budget,
    )

    time_config = load_time_config(_DEPLOY_DIR / "time.yaml")
    path = _rendered_marketfeed_mapping(tmp_path, poll_interval_ms=1000)

    with pytest.raises(MarketFeedConfigError, match="paces outside the conservative"):
        _load_config_within_freshness_budget(path, time_config)


def test_critical_input_policy_loads_as_committed() -> None:
    """The one fixture with no coordinate slot — it carries neither account nor instrument, so"""
    field_keys = _critical_input_field_keys(_DEPLOY_DIR)
    assert field_keys == frozenset({"close", "lower_band", "upper_band"})


def test_bootproof_strategy_quantity_basis_equals_the_ocp_admitted_set() -> None:
    """OCP sizing proposal §4 ②'s own condition, now checkable: the deployed strategy file's"""
    strategy = _mapping("strategies/bootproof_band.strategy.yaml")
    basis = strategy["policy"]["rules"][0]["decision"]["target"]["quantity_basis"]
    ocp = _mapping("order_construction_policy.yaml")
    admitted = ocp["_runtime"]["construction"]["sizing"]["admitted_quantity_bases"]
    assert admitted == [basis]


def test_bootproof_direction_is_consistent_across_every_file_that_carries_one() -> None:
    """The committed direction is LONG in every slot that carries one. The SHORT variant is a"""
    ocp = _mapping("order_construction_policy.yaml")
    axes = ocp["_runtime"]["construction"]["axes"]
    direction_axes = [entry for entry in axes if entry["axis"] == "DIRECTION"]
    assert len(direction_axes) == 1
    assert direction_axes[0]["value"] == "LONG"

    construction = _mapping(CONSTRUCTION_CONFIG_NAME)
    shape = ocp["_runtime"]["construction"]["action_class_shape"]
    action_class = construction["action_class"]
    assert action_class == "NEW_LONG"
    assert shape[action_class]["LONG"]["side"] == construction["outbound_side"]

    strategy = _mapping("strategies/bootproof_band.strategy.yaml")
    target = strategy["policy"]["rules"][0]["decision"]["target"]
    assert target["direction"] == "LONG"
    assert target["position_effect"] == shape[action_class]["LONG"]["position_effect"]
    assert _mapping("marketfeed.yaml")["direction"] == "LONG"


def test_ocp_scope_still_authorizes_both_directions() -> None:
    """⚠ The non-negotiable long/short symmetry rule, as a mechanical pin: committing ONE"""
    ocp = _mapping("order_construction_policy.yaml")
    assert set(ocp["scope"]["action_classes"]) == {"NEW_LONG", "NEW_SHORT", "CLOSE"}
    shape = ocp["_runtime"]["construction"]["action_class_shape"]
    assert set(shape) == {"NEW_LONG", "NEW_SHORT", "CLOSE"}
    assert set(shape["CLOSE"]) == {"LONG", "SHORT"}


def test_envelope_and_profile_govern_the_are_dimension() -> None:
    """The ARE policy's own ceiling map must cover every dimension it governs."""
    are = _mapping("aggregate_risk_policy.yaml")
    dimension_ids = set(are["_runtime"]["dimension_ids"])
    ceilinged = set(are["_runtime"]["envelope_max"])

    assert dimension_ids <= ceilinged, (
        "every ARE-governed dimension needs a real declared ceiling "
        f"(ARE {sorted(dimension_ids)} vs envelope_max {sorted(ceilinged)})"
    )
    assert ceilinged <= dimension_ids, "a ceiling for an ungoverned dimension is dead"


def test_envelope_maximum_admits_the_deployments_own_effective_limit() -> None:
    """``_runtime.envelope_max`` must actually admit what this deployment sizes to."""
    from decimal import Decimal

    are = _mapping("aggregate_risk_policy.yaml")
    dimension_id = "INSTRUMENT::LONG_SHORT_DELTA_DIRECTIONAL"
    effective_limit = Decimal(str(are["_runtime"]["effective_limits"][dimension_id]))
    ceiling = Decimal(str(are["_runtime"]["envelope_max"][dimension_id]))

    assert ceiling >= effective_limit
    assert ceiling == Decimal(
        1
    ), "the value measured off safety_envelope.yaml before plan S2-a deleted it"


def test_the_requirement_that_asked_for_this_value_is_still_in_the_are_policy() -> None:
    """The envelope value is only justified while the ARE keeps asking for it."""
    requirements = _mapping("aggregate_risk_policy.yaml")["compatibility_requirements"]
    assert any(
        "INSTRUMENT::LONG_SHORT_DELTA_DIRECTIONAL" in line and "envelope_max" in line
        for line in requirements
    ), requirements
