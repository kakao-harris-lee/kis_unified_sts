"""The standing approval's SYNTHETIC arm (운영자 결정 2026-11-29 「선물 한 바퀴 열자」) — the"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from tos.brokercap import AuthorizationClass, BrokerEnvironment, EconomicEffect
from tos.engine.vocabulary import StageOutcome
from tos.rcl import CapacityState
from tos_runtime.authority.standing import (
    STANDING_APPROVAL_RELPATH,
    SYNTHETIC_ORDER_CLASS,
    StandingApprovalSource,
)
from tos_runtime.brokercap import (
    is_mock_order_class,
    is_synthetic_order_class,
    load_active_instance_document,
    load_broker_scopes,
)
from tos_runtime.operations.dependency_admission import observe_runtime_artifact
from tos_runtime.rcl.log import SqliteCommitLog
from tos_runtime.rcl.projection import (
    SqliteReservationProjectionReader,
    outstanding_reservations,
)
from tos_runtime.recon.ports import WitnessScope

from . import _fixtures as fx
from .test_compose_root import _compose, _reach_trusted
from .test_contract_roll_replay import _kind_count, _recorded_outcome_digests
from .test_kis_mock_fill_finality_e2e import _ORDER_PATH, _deploy, _rows
from .test_standing_session_approval import (
    _ENV,
    _FIXTURE_QTY,
    _GENERIC_STEP4_UNKNOWN,
    _document,
    _one_pass,
    _standing_uses,
    _step4,
    _write,
)
from .test_synthetic_venue_ledger_e2e import (
    _boot_with_the_production_risk_service,
    _close_runtime,
    _entry_exit_mapping,
    _reservations,
)
from .test_venue_ledger_wiring import turn_the_venue_ledger_on

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_USES = 2


def _opt_in(config_dir: Path, uses: int = _USES) -> None:
    """Declare this tree's own ``standing_approval_max_uses_per_action`` — the opt-in."""
    path = config_dir / "authority.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["standing_approval_max_uses_per_action"] = uses
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def _synthetic_document(config_dir: Path, **overrides: Any) -> dict[str, Any]:
    """The artifact a correct operator would write for the fixture SYNTHETIC tree."""
    document = _document(config_dir, **overrides)
    document["authorization_class"] = SYNTHETIC_ORDER_CLASS
    return document


def _entry_action(max_uses: int = 1) -> dict[str, Any]:
    return {
        "position_effect": "OPEN",
        "direction": "LONG",
        "side": fx.SIDE,
        "max_uses": max_uses,
    }


def _deployed(config_dir: Path, custody_root: Path, **overrides: Any) -> None:
    """The opted-in tree PLUS its artifact — the two halves the SYNTHETIC arm needs."""
    _opt_in(config_dir)
    _write(custody_root, _synthetic_document(config_dir, **overrides))


def _booted(tmp_path: Path, config_dir: Path, data_dir: Path, custody_root: Path):
    runtime = _compose(tmp_path, config_dir, data_dir, custody_root)
    _reach_trusted(runtime)
    return runtime


def _close(runtime) -> None:
    runtime.rcl_log.close()
    runtime.evidence_store.close()


def test_the_opted_in_synthetic_tree_admits_step4_on_the_standing_artifact(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    """The whole point: entry passes step 4 with no per-proposal approval file at all."""
    _deployed(config_dir, custody_root)
    runtime = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        (bound,) = _rows(runtime, "APPROVAL_STANDING_BOUND")
        result = _one_pass(runtime)
        assert _step4(result).outcome is StageOutcome.ADMIT
        assert result.flow is not None and result.flow.handed_off is True
        assert [p.name for p in (custody_root / "approvals").iterdir()] == [
            "standing-session.yaml"
        ]
        (consumed,) = _rows(runtime, "APPROVAL_STANDING_CONSUMED")
        assert consumed["artifact_digest"] == bound["artifact_digest"]
        assert consumed["slot"] == 1
        assert _standing_uses(runtime) == [consumed["rcl_command_id"]]
    finally:
        _close(runtime)


def test_without_the_opt_in_key_the_same_deployment_halts_at_step4(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    """The control, and the mutation: the key is what switches the arm on, byte for byte."""
    _write(custody_root, _synthetic_document(config_dir))
    assert "standing_approval_max_uses_per_action" not in yaml.safe_load(
        (config_dir / "authority.yaml").read_text(encoding="utf-8")
    )
    runtime = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        verdict = _step4(_one_pass(runtime))
        assert verdict.outcome is StageOutcome.UNKNOWN
        assert verdict.reason == _GENERIC_STEP4_UNKNOWN
        assert _standing_uses(runtime) == []
        for kind in (
            "APPROVAL_STANDING_BOUND",
            "APPROVAL_STANDING_REFUSED",
            "APPROVAL_STANDING_NOT_COVERED",
        ):
            assert _rows(runtime, kind) == []
    finally:
        _close(runtime)


def test_the_opt_in_key_without_the_artifact_halts_at_step4(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    """The other half of the pair: opting in grants nothing on its own."""
    _opt_in(config_dir)
    fx.write_band_strategy_file(config_dir)
    runtime = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        assert not (custody_root / STANDING_APPROVAL_RELPATH).exists()
        assert _step4(_one_pass(runtime)).outcome is StageOutcome.UNKNOWN
        assert _rows(runtime, "APPROVAL_STANDING_BOUND") == []
        assert _standing_uses(runtime) == []
    finally:
        _close(runtime)


def test_a_mock_derived_artifact_is_refused_by_a_synthetic_tree(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    """Cross-class: the stock tenant's own artifact carries no class key, and this tree says no."""
    _opt_in(config_dir)
    _write(custody_root, _document(config_dir))
    runtime = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        assert _rows(runtime, "APPROVAL_STANDING_BOUND") == []
        assert [r["reason"] for r in _rows(runtime, "APPROVAL_STANDING_REFUSED")] == [
            "authorization_class_not_for_this_tree"
        ]
        assert _step4(_one_pass(runtime)).outcome is StageOutcome.UNKNOWN
        assert _standing_uses(runtime) == []
    finally:
        _close(runtime)


def test_a_synthetic_artifact_is_refused_by_the_mock_tree(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    server,
) -> None:
    """The mirror direction, on the real KIS MOCK deployment this repo actually sends from."""
    from .test_kis_mock_e2e_honesty import _boot

    _deploy(config_dir, custody_root, server, monkeypatch)
    _write(custody_root, _synthetic_document(config_dir))
    runtime = _boot(tmp_path, config_dir, data_dir, custody_root)
    try:
        assert _rows(runtime, "APPROVAL_STANDING_BOUND") == []
        assert [r["reason"] for r in _rows(runtime, "APPROVAL_STANDING_REFUSED")] == [
            "authorization_class_not_for_this_tree"
        ]
        assert _step4(_one_pass(runtime)).outcome is StageOutcome.UNKNOWN
        assert server.requests_for(_ORDER_PATH) == []
    finally:
        _close(runtime)


def test_the_proposal_after_max_uses_is_not_approved(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    """One use per declared slot here too — the SYNTHETIC arm shares the slot ledger."""
    _deployed(config_dir, custody_root, actions=[_entry_action()])
    runtime = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        assert _step4(_one_pass(runtime)).outcome is StageOutcome.ADMIT
        verdict = _step4(_one_pass(runtime))
        assert verdict.outcome is StageOutcome.UNKNOWN
        assert verdict.reason == (
            f"{_GENERIC_STEP4_UNKNOWN} · standing: uses_exhausted:OPEN-LONG-{fx.SIDE}"
        )
        assert len(_standing_uses(runtime)) == 1
    finally:
        _close(runtime)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"instrument": "005930"}, "instrument_mismatch"),
        ({"max_quantity": _FIXTURE_QTY - 1}, "quantity_exceeds_max"),
        ({"code_digest": "0" * 64}, "code_digest_mismatch"),
        ({"strategy_id": "astrat-" + "0" * 64}, "strategy_mismatch"),
    ],
    ids=["instrument", "quantity", "tree-release", "tree-strategy"],
)
def test_a_proposal_outside_any_bound_is_not_approved(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    tmp_path: Path,
    overrides: dict[str, Any],
    reason: str,
) -> None:
    """Every bound the MOCK arm binds binds here — a sibling tenant's document included."""
    _deployed(config_dir, custody_root, **overrides)
    runtime = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        verdict = _step4(_one_pass(runtime))
        assert verdict.outcome is StageOutcome.UNKNOWN
        assert verdict.reason == f"{_GENERIC_STEP4_UNKNOWN} · standing: {reason}"
        assert _standing_uses(runtime) == []
    finally:
        _close(runtime)


def _synthetic_scope_and_instance(config_dir: Path):
    scopes = load_broker_scopes(
        config_dir / "broker_scopes.yaml", environment_label=_ENV
    )
    instance = load_active_instance_document(scopes)
    assert is_synthetic_order_class(scopes.active_scope, instance) is True
    assert is_mock_order_class(scopes.active_scope, instance) is False
    return scopes.active_scope, instance


def _retuple(scope, **update):
    return dataclasses.replace(
        scope,
        capability_tuples=tuple(
            t.model_copy(update=update) for t in scope.capability_tuples
        ),
    )


@pytest.mark.parametrize(
    "mutation",
    ["real-order", "mock-order", "position-or-cash", "broker-environment"],
)
def test_no_scope_outside_the_two_named_classes_is_ever_approved(
    config_dir: Path, custody_root: Path, mutation: str
) -> None:
    """A REAL-like scope satisfies NEITHER predicate, and the source reads nothing for it."""
    scope, instance = _synthetic_scope_and_instance(config_dir)
    if mutation == "real-order":
        scope = _retuple(
            scope,
            authorization_class=AuthorizationClass.REAL_ORDER,
            economic_effect=EconomicEffect.POSITION_OR_CASH,
            environment=BrokerEnvironment.BROKER_PRODUCTION,
        )
    elif mutation == "mock-order":
        scope = _retuple(
            scope,
            authorization_class=AuthorizationClass.MOCK_ORDER,
            economic_effect=EconomicEffect.BROKER_RESOURCE_ONLY,
            environment=BrokerEnvironment.BROKER_SIMULATION,
        )
    elif mutation == "position-or-cash":
        scope = _retuple(scope, economic_effect=EconomicEffect.POSITION_OR_CASH)
    else:
        scope = _retuple(scope, environment=BrokerEnvironment.BROKER_SIMULATION)
    assert is_synthetic_order_class(scope, instance) is False
    assert is_mock_order_class(scope, instance) is False

    _write(custody_root, _synthetic_document(config_dir))
    reads: list[str] = []

    def _date() -> str | None:
        reads.append("date")
        return None

    def _construction() -> None:
        reads.append("construction")

    source = StandingApprovalSource(
        custody_root,
        environment_label=_ENV,
        code_digest=observe_runtime_artifact().source_tree_digest,
        uid=os.getuid(),
        mock_class=lambda: is_mock_order_class(scope, instance),
        synthetic_class=lambda: is_synthetic_order_class(scope, instance),
        trading_date_reader=_date,
        construction_reader=_construction,
        rcl_log=cast(SqliteCommitLog, object()),
        writer_epoch=0,
        evidence=None,
    )
    source.bind_at_boot()
    assert source.order_class() is None
    assert source.provide(object()) is None  # type: ignore[arg-type]
    assert reads == []


def test_a_scope_both_predicates_claim_grants_nothing(
    config_dir: Path, custody_root: Path
) -> None:
    """Ambiguity is not a grant — the union is named, not «anything that is not real»."""
    _write(custody_root, _synthetic_document(config_dir))
    source = StandingApprovalSource(
        custody_root,
        environment_label=_ENV,
        code_digest=observe_runtime_artifact().source_tree_digest,
        uid=os.getuid(),
        mock_class=lambda: True,
        synthetic_class=lambda: True,
        trading_date_reader=lambda: None,
        construction_reader=lambda: None,
        rcl_log=cast(SqliteCommitLog, object()),
        writer_epoch=0,
        evidence=None,
    )
    source.bind_at_boot()
    assert source.order_class() is None
    assert source.provide(object()) is None  # type: ignore[arg-type]


def test_a_leaf_recorded_before_the_opt_in_replays_identically_after_it(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    """The roll-day sequence on a PERSISTENT leaf: yesterday's step-4 halts must re-derive."""
    first = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        halted = _step4(_one_pass(first))
        assert halted.outcome is StageOutcome.UNKNOWN
        assert halted.reason == _GENERIC_STEP4_UNKNOWN
    finally:
        _close(first)
    digests = _recorded_outcome_digests(data_dir)
    assert digests and any(digests), digests

    control = _booted(tmp_path, config_dir, data_dir, custody_root)
    _close(control)
    assert _kind_count(data_dir, "REPLAY_DIVERGED") == 0

    _deployed(config_dir, custody_root)
    after = _booted(tmp_path, config_dir, data_dir, custody_root)
    try:
        # SAFETY: zero is the whole claim — one REPLAY_DIVERGED row is permanent and leaves the leaf un-bootable forever (2026-11-12, 1075 rows), so «the key may be added without a re-genesis» has to be measured, not argued
        assert _kind_count(data_dir, "REPLAY_DIVERGED") == 0
        assert _recorded_outcome_digests(data_dir)[: len(digests)] == digests
        assert _step4(_one_pass(after)).outcome is StageOutcome.ADMIT
    finally:
        _close(after)


def test_the_whole_cycle_on_the_standing_artifact_entry_close_and_a_fresh_entry(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The completion condition of 「선물 한 바퀴」, driven by the standing artifact alone."""
    monkeypatch.setattr(fx, "band_reversion_strategy_mapping", _entry_exit_mapping)
    config_dir = config_dir_with_risk_state
    turn_the_venue_ledger_on(config_dir)
    _opt_in(config_dir)
    _write(
        custody_root,
        _synthetic_document(
            config_dir,
            actions=[
                _entry_action(max_uses=_USES),
                {
                    "position_effect": "CLOSE",
                    "direction": "SHORT",
                    "side": "SELL",
                    "max_uses": 1,
                },
            ],
        ),
    )
    runtime = _boot_with_the_production_risk_service(config_dir, data_dir, custody_root)
    assert runtime.risk_state is not None
    try:
        _reach_trusted(runtime)
        (bound,) = _rows(runtime, "APPROVAL_STANDING_BOUND")
        assert bound["artifact_digest"]

        (entry,) = runtime.run_once((fx.crossing_event(seq=0),))
        assert _step4(entry).outcome is StageOutcome.ADMIT
        assert entry.flow is not None and entry.flow.handed_off is True
        for _ in range(3):
            runtime.run_once(())
        entry_rows = _reservations(runtime)
        assert [state for _id, state in entry_rows] == [CapacityState.POSITION_CONSUMED]
        entry_reservation_id = entry_rows[0][0]

        (exit_,) = runtime.run_once(
            (fx.crossing_event(seq=1, close=fx.UPPER_BAND + 1_000),)
        )
        assert exit_.pipeline is not None and exit_.pipeline.proposal is not None
        proposal = exit_.pipeline.proposal
        assert (proposal.position_effect, proposal.direction) == ("CLOSE", "SHORT")
        assert _step4(exit_).outcome is StageOutcome.ADMIT
        assert exit_.flow is not None and exit_.flow.handed_off is True
        for _ in range(3):
            runtime.run_once(())

        instrument_key = runtime.context_resolver.instrument_key
        witness = runtime.venue_ledger.witness
        assert witness is not None
        snapshot = witness.observe(
            WitnessScope(
                account=instrument_key.account, instrument_keys=(instrument_key,)
            )
        )
        assert snapshot.positions == ()
        assert snapshot.positions_complete is True

        after = dict(_reservations(runtime))
        assert set(after.values()) == {CapacityState.RELEASED}
        assert after[entry_reservation_id] is CapacityState.RELEASED
        scope_rows = SqliteReservationProjectionReader(
            runtime.rcl_log
        ).scope_reservations(instrument_key)
        assert outstanding_reservations(scope_rows) == ()

        (again,) = runtime.run_once((fx.crossing_event(seq=2),))
        assert _step4(again).outcome is StageOutcome.ADMIT
        assert again.flow is not None and again.flow.handed_off is True

        slots = sorted(
            row["slot"] for row in _rows(runtime, "APPROVAL_STANDING_CONSUMED")
        )
        assert slots == [1, 1, 2]
        assert len(_standing_uses(runtime)) == 3
    finally:
        _close_runtime(runtime)
