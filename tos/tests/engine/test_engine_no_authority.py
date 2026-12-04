"""§7.2-6 — the Execution Coordinator holds no authority (design #31 §4.3)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError
from tos.engine import (
    COORDINATOR_SHALL_NOT_FLAGS,
    AllFalseCoordinatorAuthority,
    AttemptRequest,
    CommitmentStep,
    EngineEvidenceRecord,
    EvidenceKind,
    ProvisionalReservation,
    StageAuthorityClass,
    StageOutcome,
    StageVerdict,
)

from ._engine_fixtures import (
    PERMIT_IDENTITY,
    PROOF_DIGEST,
    RecordingTransmit,
    build_core,
    decision_tick,
)

_ENGINE_SRC = Path(__file__).resolve().parents[2] / "src" / "tos" / "engine"

_FORBIDDEN_CALLS = frozenset(
    {
        "apply_committed",
        "apply_benefit",
        "claim_capability",
        "fold_commands",
        "available_headroom",
        "credible_union_capacity",
        "compile_command",
        "risk_decision",
        "action_flow_decision",
        "vector_complete",
        "permit_single_use",
    }
)


def test_the_authority_block_names_exactly_the_shall_not_flags() -> None:
    """(§4.3) The named SHALL NOT list and the model's fields are one set, with no duplicates.

    The flag NAMES are pinned, not their number: dropping one from the tuple drops it
    from ``AllFalseCoordinatorAuthority`` too, so the set equality below stays true and
    the Coordinator silently gains the authority that flag denied it.
    """
    # SAFETY: each name is a thing the Execution Coordinator must never do; a name
    # that disappears from this set is an authority nobody is forcing to false.
    assert set(COORDINATOR_SHALL_NOT_FLAGS) == {
        "originates_approves_or_widens_authority",
        "mutates_risk_capacity_ledger",
        "constructs_broker_command",
        "issues_or_reuses_transmission_capability",
        "bypasses_currentness",
        "treats_timeout_as_rejection",
        "creates_aggregate_exposure_via_retry",
        "exceeds_action_flow_budget",
        "asserts_venue_or_session_state",
        "self_classifies_protective",
        "treats_tca_as_authority",
    }
    assert len(set(COORDINATOR_SHALL_NOT_FLAGS)) == len(COORDINATOR_SHALL_NOT_FLAGS)
    fields = set(AllFalseCoordinatorAuthority.model_fields)
    assert fields == set(
        COORDINATOR_SHALL_NOT_FLAGS
    ), "the model's fields and the named SHALL NOT list must not drift apart — they are one set"


def test_every_flag_defaults_to_false() -> None:
    """(§4.3) The Coordinator's default posture is "no authority at all"."""
    authority = AllFalseCoordinatorAuthority()
    for name in COORDINATOR_SHALL_NOT_FLAGS:
        assert getattr(authority, name) is False


@pytest.mark.parametrize("flag", list(COORDINATOR_SHALL_NOT_FLAGS))
def test_any_true_flag_makes_the_block_unconstructable(flag) -> None:
    """(§4.3) Each of the eleven is enforced individually — none is decorative."""
    with pytest.raises(ValidationError, match="must be false"):
        AllFalseCoordinatorAuthority(**{flag: True})


@pytest.mark.parametrize(
    "model",
    [AttemptRequest, EngineEvidenceRecord, ProvisionalReservation, StageVerdict],
)
def test_every_engine_record_carries_the_all_false_authority_block(model) -> None:
    """(§4.3) The authority block is on the record type, not remembered by convention."""
    assert "authority" in model.model_fields
    assert model.model_fields["authority"].annotation is AllFalseCoordinatorAuthority


def test_an_engine_record_cannot_be_built_with_authority() -> None:
    """(§4.3) A record claiming authority is unconstructable, not merely discouraged."""
    with pytest.raises(ValidationError, match="must be false"):
        StageVerdict(
            step=CommitmentStep.ATOMIC_COMMIT,
            outcome=StageOutcome.ADMIT,
            authority_class=StageAuthorityClass.NON_AUTHORITATIVE_PROVISIONAL,
            authority=cast(
                AllFalseCoordinatorAuthority, {"mutates_risk_capacity_ledger": True}
            ),
        )


def _called_names(path: Path) -> set[str]:
    """Every simple / attribute call name in one source file."""
    names: set[str] = set()
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                names.add(func.id)
            elif isinstance(func, ast.Attribute):
                names.add(func.attr)
    return names


def test_no_engine_source_calls_a_mutation_construction_or_capability_function() -> (
    None
):
    """(§7.2-6 AST canary) The sequencer requests; it never performs another actor's act."""
    offenders: list[str] = []
    for path in sorted(_ENGINE_SRC.rglob("*.py")):
        for name in sorted(_called_names(path) & _FORBIDDEN_CALLS):
            offenders.append(f"{path.name}: {name}()")
    assert offenders == [], (
        "the Execution Coordinator SHALL NOT mutate capacity (RFC-002 §9.1:557), construct broker "
        "commands (§10.7:724), issue or reuse a Transmission Capability (RFC-005 §12:358), or "
        f"produce another authority's decision — found: {offenders}"
    )


def test_the_ast_call_canary_detects_a_planted_call(tmp_path: Path) -> None:
    """The canary really catches what it claims to — "green" is not an artefact of a broken scan."""
    planted = tmp_path / "planted.py"
    planted.write_text(
        "def go(ledger, rcl):\n"
        "    rcl.apply_committed(x)\n"
        "    compile_command(intent=None)\n"
        "    return claim_capability(y)\n",
        encoding="utf-8",
    )
    found = _called_names(planted) & _FORBIDDEN_CALLS
    assert {"apply_committed", "compile_command", "claim_capability"} <= found


def test_no_authoritative_stage_class_exists() -> None:
    """(§4.4 over-realization seal) A stand-in cannot be promoted — the member does not exist."""
    members = {member.name for member in StageAuthorityClass}
    assert members == {
        "AVAILABLE_PURE_PREDICATE",
        "NON_AUTHORITATIVE_PROVISIONAL",
        "DEFERRED_SEND_BOUNDARY",
    }
    assert "AUTHORITATIVE" not in members


def test_provisional_stand_ins_label_themselves_non_authoritative() -> None:
    """(§4.4) Every stand-in verdict is labelled NON_AUTHORITATIVE_PROVISIONAL in the run."""
    core, sink = build_core(transmit=RecordingTransmit())
    core.handle(decision_tick(sequence=1))
    admitted = [r for r in sink.records if r.kind is EvidenceKind.FLOW_STEP_ADMITTED]
    assert admitted
    assert all(
        r.authority_class is StageAuthorityClass.NON_AUTHORITATIVE_PROVISIONAL
        for r in admitted
    )
    assert all("NON-AUTHORITATIVE PROVISIONAL" in (r.detail or "") for r in admitted)


def test_the_attempt_request_binds_but_grants_nothing() -> None:
    """(§4.3) The Coordinator's one artifact is a binding, not a permission."""
    core, _ = build_core(transmit=RecordingTransmit())
    result = core.handle(decision_tick(sequence=1))
    assert result.flow is not None and result.flow.attempt is not None
    attempt = result.flow.attempt
    assert attempt.conformance_proof_digest == PROOF_DIGEST
    assert attempt.action_flow_permit_identity == PERMIT_IDENTITY
    for name in COORDINATOR_SHALL_NOT_FLAGS:
        assert getattr(attempt.authority, name) is False
