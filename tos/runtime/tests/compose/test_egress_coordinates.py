"""``tos_runtime.compose._egress_coordinates`` tests (TOS Phase 4 작업 6 §2.1,"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from tos.canonical import EV_L1_PROVISIONAL_VERSION, get_scheme
from tos.egress import EgressCoordinateSet
from tos_runtime.brokercap import BrokerScopeConfigError
from tos_runtime.compose._egress_coordinates import (
    EgressCoordinateConfigError,
    load_egress_coordinates,
)
from tos_runtime.compose._request_digest import CapsuleStandInDigest

from . import _fixtures as fx
from .conftest import approve_constructed_intent
from .test_compose_root import _compose, _reach_trusted

_SCHEME = get_scheme(EV_L1_PROVISIONAL_VERSION)

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")


def _valid_egress_coordinates() -> dict:
    return {
        "endpoint": {"value": "synthetic://paper/order"},
        "action": {"value": "NEW_ORDER"},
        "method": {"value": "SUBMIT"},
        "route_identity": {"value": "synthetic-route"},
        "credential_generation": {"value": 0},
        "broker_session_generation": {"value": 0},
        "egress_generation": {"value": 1},
        "active_principal": {"value": "egressgw-{environment_label}"},
        "capsule_terminus_fields": {"value": ["account", "instrument"]},
    }


def _write(path: Path, content: dict) -> None:
    path.write_text(yaml.safe_dump(content, sort_keys=False), encoding="utf-8")


def test_loader_happy_path_and_environment_label_substitution(tmp_path: Path) -> None:
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, _valid_egress_coordinates())

    loaded = load_egress_coordinates(path, environment_label="paper-env-7")

    assert loaded.endpoint == "synthetic://paper/order"
    assert loaded.action == "NEW_ORDER"
    assert loaded.method == "SUBMIT"
    assert loaded.route_identity == "synthetic-route"
    assert loaded.credential_generation == 0
    assert loaded.broker_session_generation == 0
    assert loaded.egress_generation == 1
    assert loaded.active_principal == "egressgw-paper-env-7"
    assert loaded.capsule_terminus_fields == ("account", "instrument")


def test_named_tbd_placeholder_endpoint_is_refused(tmp_path: Path) -> None:
    """W-A A-0: an operator typing the literal placeholder string ``"TBD"`` for"""
    raw = _valid_egress_coordinates()
    raw["endpoint"] = {"value": "TBD"}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, raw)
    with pytest.raises(EgressCoordinateConfigError, match="template placeholder"):
        load_egress_coordinates(path, environment_label="paper-env-7")


def test_active_principal_without_the_token_passes_through_unchanged(
    tmp_path: Path,
) -> None:
    raw = _valid_egress_coordinates()
    raw["active_principal"] = {"value": "fixed-principal-no-templating"}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, raw)

    loaded = load_egress_coordinates(path, environment_label="paper-env-7")

    assert loaded.active_principal == "fixed-principal-no-templating"


@pytest.mark.parametrize(
    "field",
    [
        "endpoint",
        "action",
        "method",
        "route_identity",
        "credential_generation",
        "broker_session_generation",
        "egress_generation",
        "active_principal",
        "capsule_terminus_fields",
    ],
)
def test_a_still_null_field_refuses_to_load(tmp_path: Path, field: str) -> None:
    raw = _valid_egress_coordinates()
    raw[field] = {"value": None}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, raw)

    with pytest.raises(EgressCoordinateConfigError, match=field):
        load_egress_coordinates(path, environment_label="paper-env-7")


def test_unknown_key_refuses_to_load(tmp_path: Path) -> None:
    """A key no coordinate reads is a misspelled leaf, not a comment — the document is closed."""
    content = _valid_egress_coordinates()
    content["route_identitiy"] = {"value": "synthetic-route"}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, content)
    with pytest.raises(EgressCoordinateConfigError, match="route_identitiy"):
        load_egress_coordinates(path, environment_label="paper")


def test_quoted_number_refuses_to_load(tmp_path: Path) -> None:
    """A quoted generation stays a string — the loader never widens a type to make a file load."""
    content = _valid_egress_coordinates()
    content["egress_generation"] = {"value": "1"}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, content)
    with pytest.raises(EgressCoordinateConfigError, match="egress_generation"):
        load_egress_coordinates(path, environment_label="paper")


def test_missing_file_refuses_to_load(tmp_path: Path) -> None:
    with pytest.raises(EgressCoordinateConfigError):
        load_egress_coordinates(
            tmp_path / "does-not-exist.yaml", environment_label="paper-env-7"
        )


def test_not_a_mapping_refuses_to_load(tmp_path: Path) -> None:
    path = tmp_path / "egress_coordinates.yaml"
    path.write_text(yaml.safe_dump(["not", "a", "mapping"]), encoding="utf-8")
    with pytest.raises(EgressCoordinateConfigError):
        load_egress_coordinates(path, environment_label="paper-env-7")


def test_unknown_capsule_terminus_field_refuses_to_load(tmp_path: Path) -> None:
    raw = _valid_egress_coordinates()
    raw["capsule_terminus_fields"] = {"value": ["account", "not_a_real_field"]}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, raw)

    with pytest.raises(EgressCoordinateConfigError, match="not_a_real_field"):
        load_egress_coordinates(path, environment_label="paper-env-7")


def test_empty_capsule_terminus_fields_refuses_to_load(tmp_path: Path) -> None:
    raw = _valid_egress_coordinates()
    raw["capsule_terminus_fields"] = {"value": []}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, raw)

    with pytest.raises(EgressCoordinateConfigError):
        load_egress_coordinates(path, environment_label="paper-env-7")


def test_non_list_capsule_terminus_fields_refuses_to_load(tmp_path: Path) -> None:
    raw = _valid_egress_coordinates()
    raw["capsule_terminus_fields"] = {"value": "account"}
    path = tmp_path / "egress_coordinates.yaml"
    _write(path, raw)

    with pytest.raises(EgressCoordinateConfigError):
        load_egress_coordinates(path, environment_label="paper-env-7")


def test_wired_coordinates_equal_the_configured_non_default_values(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    custom = {
        "endpoint": {"value": "synthetic://custom/endpoint"},
        "action": {"value": "CUSTOM_ACTION"},
        "method": {"value": "CUSTOM_METHOD"},
        "route_identity": {"value": "custom-route"},
        "credential_generation": {"value": 7},
        "broker_session_generation": {"value": 3},
        "egress_generation": {"value": 9},
        "active_principal": {"value": "custom-{environment_label}"},
        "capsule_terminus_fields": {"value": ["account", "instrument"]},
    }
    _write(config_dir / "egress_coordinates.yaml", custom)

    runtime = _compose(tmp_path, config_dir, data_dir, custody_root)
    resolved = runtime.context_resolver

    assert resolved.authorized_coordinates == EgressCoordinateSet(
        endpoint="synthetic://custom/endpoint",
        account=runtime.context_resolver.instrument_key.account,
        environment="non-live-test",
        action="CUSTOM_ACTION",
        method="CUSTOM_METHOD",
        route_identity="custom-route",
        credential_generation=7,
        broker_session_generation=3,
        egress_generation=9,
        active_principal="custom-non-live-test",
    )

    matching_inventory_principals = [
        entry.principal
        for entry in resolved.credential_route_inventory
        if entry.principal == resolved.principal
    ]
    assert matching_inventory_principals == [resolved.principal]

    assert isinstance(resolved.request_bytes_digest_source, CapsuleStandInDigest)
    assert resolved.request_bytes_digest_source.digest == _SCHEME.compute_digest(
        {
            "account": runtime.context_resolver.instrument_key.account,
            "instrument": runtime.context_resolver.instrument_key.instrument,
        }
    )

    _reach_trusted(runtime)
    event = fx.crossing_event()
    results = runtime.run_once((event,))
    proposal_digest = results[0].pipeline.proposal.canonical_digest
    approve_constructed_intent(
        runtime,
        custody_root,
        proposal_digest=proposal_digest,
    )
    runtime.run_once((event,))

    rows = runtime.evidence_store.connection.execute(
        "SELECT kind, payload_json FROM entries ORDER BY seq ASC"
    ).fetchall()
    halt_reasons = [
        json.loads(payload_json)["payload"].get("halt_reason")
        for kind, payload_json in rows
        if kind == "SEND_REFUSED"
    ]
    assert "SEND_SEAL_UNCONSTRUCTABLE" not in halt_reasons, halt_reasons
    assert len(runtime.transport.requests) == 1

    issued_contexts = [c for c in runtime.context_resolver.contexts if c is not None]
    assert issued_contexts, "expected at least one resolved SendBoundaryContext"
    qcc = issued_contexts[-1].quorum_commit_certificate
    assert qcc is not None
    assert qcc.egress_generation == 9

    runtime.rcl_log.close()
    runtime.evidence_store.close()


def test_active_principal_matching_the_transport_identity_refuses_to_compose(
    config_dir: Path, data_dir: Path, custody_root: Path, tmp_path: Path
) -> None:
    """(re-review residual R2, 2026-09-09) Finding #1's fix made the gateway"""
    degenerate = _valid_egress_coordinates()
    degenerate["active_principal"] = {"value": "synthetic-paper-{environment_label}"}
    _write(config_dir / "egress_coordinates.yaml", degenerate)

    with pytest.raises(BrokerScopeConfigError, match="synthetic-paper-non-live-test"):
        _compose(tmp_path, config_dir, data_dir, custody_root)


def test_no_authorized_coordinate_literal_remains_in_wiring_source() -> None:
    '"No literal" grep test (Part 1 test list) — the eight authorized-'
    import tos_runtime.compose._wiring as wiring_module

    source = Path(wiring_module.__file__).read_text(encoding="utf-8")
    for literal in (
        '"synthetic://paper/order"',
        '"synthetic-route"',
        "NEW_ORDER",
        "SUBMIT",
        "credential_generation=0",
        "egress_generation=1",
    ):
        assert literal not in source, f"literal {literal!r} still present in _wiring.py"
