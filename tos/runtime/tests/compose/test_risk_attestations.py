"""``tos_runtime.compose._risk_attestations`` tests (re-review finding F4,"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from tos.are import RiskScopeKind
from tos.rcl import AppendRefusalReason
from tos_runtime.compose._risk_attestations import (
    RiskAttestationConfigError,
    RiskAttestations,
    load_risk_attestations,
    wrap_action_flow_inputs_provider,
    wrap_aggregate_risk_inputs_provider,
)
from tos_runtime.rcl.log import StaleEpochRead
from tos_runtime.risk.aggregate import AggregateRiskDecisionInputs
from tos_runtime.risk.flow import ActionFlowDecisionInputs

from . import _fixtures as fx

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")


def _valid_risk_attestations() -> dict:
    return {
        "numerically_safe": {"attested": True},
        "valuation_ok": {"attested": True},
        "all_fields_attributed": {"attested": True},
        "limit_source_is_injected_envelope": {"attested": True},
        "economic_commitment_exclusive": {"attested": True},
        "flow_commitment_exclusive": {"attested": True},
    }


def _write(path: Path, content: dict) -> None:
    path.write_text(yaml.safe_dump(content, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize(
    "field",
    [
        "numerically_safe",
        "valuation_ok",
        "all_fields_attributed",
        "limit_source_is_injected_envelope",
        "economic_commitment_exclusive",
        "flow_commitment_exclusive",
    ],
)
def test_a_still_null_field_refuses_to_load(tmp_path: Path, field: str) -> None:
    raw = _valid_risk_attestations()
    raw[field]["attested"] = None
    path = tmp_path / "risk_attestations.yaml"
    _write(path, raw)
    with pytest.raises(RiskAttestationConfigError):
        load_risk_attestations(path)


def test_missing_file_refuses_to_load(tmp_path: Path) -> None:
    with pytest.raises(RiskAttestationConfigError):
        load_risk_attestations(tmp_path / "does-not-exist.yaml")


def test_a_valid_file_loads(tmp_path: Path) -> None:
    path = tmp_path / "risk_attestations.yaml"
    _write(path, _valid_risk_attestations())
    attestations = load_risk_attestations(path)
    assert attestations == RiskAttestations(
        numerically_safe=True,
        valuation_ok=True,
        all_fields_attributed=True,
        limit_source_is_injected_envelope=True,
        economic_commitment_exclusive=True,
        flow_commitment_exclusive=True,
    )


def _aggregate_inputs_with(
    *,
    all_fields_attributed,
    numerically_safe,
    valuation_ok,
    limit_source_is_injected_envelope,
) -> AggregateRiskDecisionInputs:
    return AggregateRiskDecisionInputs(
        cells=fx.adverse_scenario_cells(),
        required_scenario_kinds=frozenset(
            {"ADVERSE_PRICE_SLIPPAGE_GAP_VOL_LIQ"}  # type: ignore[arg-type]
        ),
        applicable_risk_scopes=("ACCOUNT",),
        all_fields_attributed=all_fields_attributed,
        required_scopes=frozenset({RiskScopeKind.ACCOUNT}),
        numerically_safe=numerically_safe,
        valuation_ok=valuation_ok,
        injected_envelope_max=fx.aggregate_risk_effective_limit(),
        limit_source_is_injected_envelope=limit_source_is_injected_envelope,
        effective_limit=fx.aggregate_risk_effective_limit(),
    )


def _all_true_risk_attestations() -> RiskAttestations:
    return RiskAttestations(
        numerically_safe=True,
        valuation_ok=True,
        all_fields_attributed=True,
        limit_source_is_injected_envelope=True,
        economic_commitment_exclusive=True,
        flow_commitment_exclusive=True,
    )


def _all_false_risk_attestations() -> RiskAttestations:
    return RiskAttestations(
        numerically_safe=False,
        valuation_ok=False,
        all_fields_attributed=False,
        limit_source_is_injected_envelope=False,
        economic_commitment_exclusive=False,
        flow_commitment_exclusive=False,
    )


_AGGREGATE_ATTESTED_FIELDS = (
    "all_fields_attributed",
    "numerically_safe",
    "valuation_ok",
    "limit_source_is_injected_envelope",
)
_CALLER_NONE_ON_THE_TWO_NUMERIC_FIELDS = {
    "all_fields_attributed": True,
    "numerically_safe": None,
    "valuation_ok": None,
    "limit_source_is_injected_envelope": True,
}


@pytest.mark.parametrize(
    ("caller_values", "attestations", "expected_fields"),
    [
        # Caller ``None`` (possible on every field as of kernel round #1 §2.3)
        pytest.param(
            {
                "all_fields_attributed": None,
                "numerically_safe": True,
                "valuation_ok": True,
                "limit_source_is_injected_envelope": None,
            },
            _all_true_risk_attestations(),
            {
                "all_fields_attributed": True,
                "numerically_safe": True,
                "valuation_ok": True,
                "limit_source_is_injected_envelope": True,
            },
            id="defers_to_attestation_when_caller_has_no_opinion",
        ),
        # Kernel round #1 §2.3: ``numerically_safe``/``valuation_ok`` are now
        pytest.param(
            _CALLER_NONE_ON_THE_TWO_NUMERIC_FIELDS,
            _all_true_risk_attestations(),
            {"numerically_safe": True, "valuation_ok": True},
            id="defers_to_attestation_when_numerically_safe_is_none",
        ),
        # The other half of the same fix: ``None`` from the caller must not
        pytest.param(
            _CALLER_NONE_ON_THE_TWO_NUMERIC_FIELDS,
            _all_false_risk_attestations(),
            {"numerically_safe": False, "valuation_ok": False},
            id="none_never_masks_an_attested_restrictive_false",
        ),
        # A caller's own definite non-``True`` claim (``False`` here) is NEVER
        pytest.param(
            dict.fromkeys(_AGGREGATE_ATTESTED_FIELDS, False),
            _all_true_risk_attestations(),
            dict.fromkeys(_AGGREGATE_ATTESTED_FIELDS, False),
            id="never_overrides_the_callers_own_restrictive_claim",
        ),
        # An operator attestation of ``False`` is a real, authoritative fact —
        pytest.param(
            dict.fromkeys(_AGGREGATE_ATTESTED_FIELDS, True),
            _all_false_risk_attestations(),
            dict.fromkeys(_AGGREGATE_ATTESTED_FIELDS, False),
            id="attestation_downgrades_callers_naive_true",
        ),
    ],
)
def test_the_aggregate_wrapper_folds_caller_claims_with_attestations(
    caller_values: dict[str, bool | None],
    attestations: RiskAttestations,
    expected_fields: dict[str, bool],
) -> None:
    wrapped = wrap_aggregate_risk_inputs_provider(
        lambda _request: _aggregate_inputs_with(**caller_values),
        attestations,
    )
    result = wrapped(fx.stage_request())
    assert result is not None
    for field, expected in expected_fields.items():
        assert getattr(result, field) is expected


def test_aggregate_wrapper_passes_through_none() -> None:
    attestations = RiskAttestations(
        numerically_safe=True,
        valuation_ok=True,
        all_fields_attributed=True,
        limit_source_is_injected_envelope=True,
        economic_commitment_exclusive=True,
        flow_commitment_exclusive=True,
    )
    wrapped = wrap_aggregate_risk_inputs_provider(lambda _request: None, attestations)
    assert wrapped(fx.stage_request()) is None


def _action_flow_inputs_with(
    *,
    limit_source_is_injected_envelope,
    economic_commitment_exclusive,
    flow_commitment_exclusive,
    decision_generation: int = 5,
) -> ActionFlowDecisionInputs:
    return ActionFlowDecisionInputs(
        cause=None,
        snapshot=None,
        required_scopes=frozenset(),
        producer_self_declared_scope=False,
        observed_amplification=None,
        requested_limit=fx.action_flow_requested_limit(),
        injected_envelope_max=fx.action_flow_envelope_max(),
        limit_source_is_injected_envelope=limit_source_is_injected_envelope,
        economic_ref="economic-ref-test",
        flow_vector=fx.action_flow_requested_limit(),
        committed_flow_vectors=(),
        hard_limit=fx.action_flow_envelope_max(),
        runtime_limit=fx.action_flow_envelope_max(),
        economic_commitment_exclusive=economic_commitment_exclusive,
        flow_commitment_exclusive=flow_commitment_exclusive,
        generation_current=False,
        applicable_action_flow_scopes=("ACCOUNT",),
        decision_generation=decision_generation,
    )


@pytest.mark.parametrize(
    ("caller_value", "attestations", "expected"),
    [
        pytest.param(
            None,
            _all_true_risk_attestations(),
            True,
            id="defers_to_attestation_when_caller_has_no_opinion",
        ),
        # A caller's own ``False`` is NEVER overridden upward, even when the
        pytest.param(
            False,
            _all_true_risk_attestations(),
            False,
            id="never_overrides_the_callers_own_restrictive_claim",
        ),
        pytest.param(
            True,
            _all_false_risk_attestations(),
            False,
            id="attestation_downgrades_callers_naive_true",
        ),
    ],
)
def test_the_action_flow_wrapper_folds_caller_claims_with_attestations(
    caller_value: bool | None, attestations: RiskAttestations, expected: bool
) -> None:
    wrapped = wrap_action_flow_inputs_provider(
        lambda _request: _action_flow_inputs_with(
            limit_source_is_injected_envelope=caller_value,
            economic_commitment_exclusive=caller_value,
            flow_commitment_exclusive=caller_value,
        ),
        attestations,
        current_generation_provider=lambda _request: 5,
    )
    result = wrapped(fx.stage_request())
    assert result is not None
    assert result.limit_source_is_injected_envelope is expected
    assert result.economic_commitment_exclusive is expected
    assert result.flow_commitment_exclusive is expected


def test_action_flow_wrapper_derives_generation_current_false_on_mismatch() -> None:
    wrapped = wrap_action_flow_inputs_provider(
        lambda _request: _action_flow_inputs_with(
            limit_source_is_injected_envelope=True,
            economic_commitment_exclusive=True,
            flow_commitment_exclusive=True,
            decision_generation=5,
        ),
        _all_true_risk_attestations(),
        current_generation_provider=lambda _request: 9,
    )
    result = wrapped(fx.stage_request())
    assert result is not None
    assert result.generation_current is False


def test_action_flow_wrapper_derives_generation_current_true_on_match() -> None:
    wrapped = wrap_action_flow_inputs_provider(
        lambda _request: _action_flow_inputs_with(
            limit_source_is_injected_envelope=True,
            economic_commitment_exclusive=True,
            flow_commitment_exclusive=True,
            decision_generation=5,
        ),
        _all_true_risk_attestations(),
        current_generation_provider=lambda _request: 5,
    )
    result = wrapped(fx.stage_request())
    assert result is not None
    assert result.generation_current is True


def test_action_flow_wrapper_maps_stale_epoch_read_to_none() -> None:
    def _raise(_request: object) -> int:
        raise StaleEpochRead(AppendRefusalReason.STALE_EPOCH)

    wrapped = wrap_action_flow_inputs_provider(
        lambda _request: _action_flow_inputs_with(
            limit_source_is_injected_envelope=True,
            economic_commitment_exclusive=True,
            flow_commitment_exclusive=True,
        ),
        _all_true_risk_attestations(),
        current_generation_provider=_raise,
    )
    assert wrapped(fx.stage_request()) is None


def test_action_flow_wrapper_passes_through_none() -> None:
    wrapped = wrap_action_flow_inputs_provider(
        lambda _request: None,
        _all_true_risk_attestations(),
        current_generation_provider=lambda _request: 1,
    )
    assert wrapped(fx.stage_request()) is None
