"""``KisMockTransportConfig`` loader tests (plan §4 슬라이스 T1; review disposition F1/F3/F7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from tos_runtime.transport.kis_mock.codec import KIS_ORDER_CASH_WIRE_FIELDS
from tos_runtime.transport.kis_mock.config import (
    DEFAULT_SHARED_WINDOW_MARGIN_S,
    KisMockTransportConfigError,
    load_kis_mock_transport_config,
)

MOCK_REST_BASE = "https://openapivts.koreainvestment.com:29443"
REAL_REST_BASE = "https://openapi.koreainvestment.com:9443"

STATIC_BODY_FIELDS = {
    "ACNT_PRDT_CD": "01",
    "ORD_DVSN": "00",
    "EXCG_ID_DVSN_CD": "KRX",
    "SLL_TYPE": "",
    "CNDT_PRIC": "",
}


def _valid_raw() -> dict[str, Any]:
    return {
        "mode": "dry_run",
        "endpoint_rest_base": MOCK_REST_BASE,
        "order_path": "/uapi/domestic-stock/v1/trading/order-cash",
        "token_path": "/oauth2/tokenP",
        "tr_id_buy": "VTTC0012U",
        "tr_id_sell": "VTTC0011U",
        "field_map": {
            "account": "CANO",
            "instrument": "PDNO",
            "quantity": "ORD_QTY",
            "price": "ORD_UNPR",
        },
        "static_body_fields": dict(STATIC_BODY_FIELDS),
        "price_scale": 100,
        "min_send_interval_ms": 1100,
        "app_key_request_wait_budget_ms": 2200,
        "token_reissue_min_interval_s": 60,
        "request_timeout_s": 5.0,
        "allow_plaintext_for_tests": False,
    }


def _write(tmp_path: Path, raw: dict[str, Any]) -> Path:
    path = tmp_path / "kis_mock_transport.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _load(path: Path, **overrides: Any):
    kwargs: dict[str, Any] = {
        "instance_mock_rest_base": MOCK_REST_BASE,
        "instance_real_rest_base": REAL_REST_BASE,
    }
    kwargs.update(overrides)
    return load_kis_mock_transport_config(path, **kwargs)


def test_a_fully_valued_config_loads(tmp_path: Path) -> None:
    path = _write(tmp_path, _valid_raw())
    config = _load(path)
    assert config.mode == "dry_run"
    assert config.endpoint_rest_base == MOCK_REST_BASE
    assert config.tr_id_buy == "VTTC0012U"
    assert config.field_map == _valid_raw()["field_map"]
    assert config.static_body_fields == STATIC_BODY_FIELDS
    combined = set(config.field_map.values()) | set(config.static_body_fields.keys())
    assert combined == KIS_ORDER_CASH_WIRE_FIELDS


def test_missing_file_refuses(tmp_path: Path) -> None:
    with pytest.raises(KisMockTransportConfigError, match="not found"):
        _load(tmp_path / "absent.yaml")


def test_not_a_mapping_refuses(tmp_path: Path) -> None:
    path = tmp_path / "kis_mock_transport.yaml"
    path.write_text("- 1\n- 2\n", encoding="utf-8")
    with pytest.raises(KisMockTransportConfigError, match="top-level mapping"):
        _load(path)


def test_a_null_named_tbd_field_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["endpoint_rest_base"] = None
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="named-TBD"):
        _load(path)


def test_an_absent_field_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    del raw["endpoint_rest_base"]
    path = _write(tmp_path, raw)
    with pytest.raises(
        KisMockTransportConfigError, match=r"endpoint_rest_base: Field required"
    ):
        _load(path)


def test_mode_outside_the_two_valid_values_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["mode"] = "live_fire"
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="mode"):
        _load(path)


def test_endpoint_not_matching_the_mock_instance_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["endpoint_rest_base"] = "https://not-the-mock-host.example:1234"
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="does not byte-exact match"):
        _load(path)


def test_endpoint_matching_the_real_instance_refuses_even_if_named_mock(
    tmp_path: Path,
) -> None:
    raw = _valid_raw()
    raw["endpoint_rest_base"] = REAL_REST_BASE
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="REAL_PROD"):
        _load(path, instance_mock_rest_base="https://a-third-host.example:1")


def test_instance_real_rest_base_none_refuses(tmp_path: Path) -> None:
    """(review F3) ``instance_real_rest_base`` is now REQUIRED — ``None`` must not vacuously"""
    path = _write(tmp_path, _valid_raw())
    with pytest.raises(
        KisMockTransportConfigError, match="REAL rest_base must be known"
    ):
        _load(path, instance_real_rest_base=None)


def test_instance_mock_and_real_rest_base_must_differ(tmp_path: Path) -> None:
    """(review F3) A caller passing the same value for both instance facts can never be"""
    path = _write(tmp_path, _valid_raw())
    with pytest.raises(KisMockTransportConfigError, match="must differ"):
        _load(
            path,
            instance_mock_rest_base=MOCK_REST_BASE,
            instance_real_rest_base=MOCK_REST_BASE,
        )


def test_http_scheme_without_plaintext_flag_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["endpoint_rest_base"] = "http://127.0.0.1:8443"
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="allow_plaintext_for_tests"):
        _load(
            path,
            instance_mock_rest_base="http://127.0.0.1:8443",
            instance_real_rest_base=REAL_REST_BASE,
        )


def test_http_scheme_with_plaintext_flag_loads(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["endpoint_rest_base"] = "http://127.0.0.1:8443"
    raw["allow_plaintext_for_tests"] = True
    path = _write(tmp_path, raw)
    config = _load(
        path,
        instance_mock_rest_base="http://127.0.0.1:8443",
        instance_real_rest_base=REAL_REST_BASE,
    )
    assert config.allow_plaintext_for_tests is True


def test_unsupported_scheme_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["endpoint_rest_base"] = "ftp://127.0.0.1:21"
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="unsupported scheme"):
        _load(
            path,
            instance_mock_rest_base="ftp://127.0.0.1:21",
            instance_real_rest_base=REAL_REST_BASE,
        )


@pytest.mark.parametrize("field", ["tr_id_buy", "tr_id_sell"])
@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("TTTC0012U", "real-order"),
        ("STTN1101U", "real-order"),
        ("CTFO6118R", "real-order"),
        ("XTTC0012U", "TR id shape"),
        ("VTTTC0012U", "TR id shape"),
        ("VTC0012U", "TR id shape"),
        ("VTTC00012U", "TR id shape"),
        ("VTTC00121", "TR id shape"),
        ("vttc0012u", "TR id shape"),
    ],
)
def test_a_malformed_tr_id_refuses(
    tmp_path: Path, field: str, value: str, match: str
) -> None:
    raw = _valid_raw()
    raw[field] = value
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match=match):
        _load(path)


def test_a_well_formed_v_prefixed_tr_id_loads(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["tr_id_buy"] = "VTTC0012U"
    raw["tr_id_sell"] = "VTTC0011U"
    path = _write(tmp_path, raw)
    config = _load(path)
    assert config.tr_id_buy == "VTTC0012U"
    assert config.tr_id_sell == "VTTC0011U"


def test_field_map_naming_an_unrecognized_source_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["field_map"] = {"side": "SLL_BUY_DVSN_CD"}
    path = _write(tmp_path, raw)
    with pytest.raises(
        KisMockTransportConfigError, match="unrecognized dynamic source"
    ):
        _load(path)


def test_field_map_with_a_null_value_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["field_map"] = {"account": None}
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="named-TBD"):
        _load(path)


def test_named_tbd_placeholder_order_path_refuses(tmp_path: Path) -> None:
    """W-A A-0 round 2 (kernel round #4 재심 BLOCKER): this file's own stdlib-only"""
    raw = _valid_raw()
    raw["order_path"] = "TBD"
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="template placeholder"):
        _load(path)


def test_named_tbd_placeholder_static_body_field_value_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["static_body_fields"] = dict(STATIC_BODY_FIELDS, ACNT_PRDT_CD="TBD")
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="template placeholder"):
        _load(path)


def test_static_body_fields_with_a_null_value_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["static_body_fields"] = dict(STATIC_BODY_FIELDS)
    raw["static_body_fields"]["ORD_DVSN"] = None
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="named-TBD"):
        _load(path)


def test_static_body_fields_missing_a_required_kis_field_refuses(
    tmp_path: Path,
) -> None:
    """(review F1) The combined field_map + static_body_fields coverage must equal exactly the"""
    raw = _valid_raw()
    incomplete = dict(STATIC_BODY_FIELDS)
    del incomplete["CNDT_PRIC"]
    raw["static_body_fields"] = incomplete
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="missing"):
        _load(path)


def test_static_body_fields_with_an_unexpected_kis_field_refuses(
    tmp_path: Path,
) -> None:
    raw = _valid_raw()
    extra = dict(STATIC_BODY_FIELDS)
    extra["NOT_A_REAL_FIELD"] = "x"
    raw["static_body_fields"] = extra
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="unexpected"):
        _load(path)


def test_static_body_fields_colliding_with_field_map_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    collide = dict(STATIC_BODY_FIELDS)
    del collide["ACNT_PRDT_CD"]
    collide["CANO"] = "should-not-duplicate-field_map"
    raw["static_body_fields"] = collide
    path = _write(tmp_path, raw)
    with pytest.raises(KisMockTransportConfigError, match="same KIS wire field name"):
        _load(path)


def test_a_non_positive_numeric_field_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["min_send_interval_ms"] = 0
    path = _write(tmp_path, raw)
    with pytest.raises(
        KisMockTransportConfigError,
        match=r"min_send_interval_ms: Input should be greater than 0",
    ):
        _load(path)


def test_a_non_int_min_send_interval_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["min_send_interval_ms"] = 1100.5
    path = _write(tmp_path, raw)
    with pytest.raises(
        KisMockTransportConfigError,
        match=r"min_send_interval_ms: Input should be a valid integer",
    ):
        _load(path)


def test_a_non_bool_allow_plaintext_refuses(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["allow_plaintext_for_tests"] = "false"
    path = _write(tmp_path, raw)
    with pytest.raises(
        KisMockTransportConfigError,
        match=r"allow_plaintext_for_tests: Input should be a valid boolean",
    ):
        _load(path)


def test_the_example_config_file_matches_this_loaders_shape() -> None:
    """The shipped example config (deliverable B) must parse with every field present and"""
    example_path = (
        Path(__file__).resolve().parents[3]
        / "config"
        / "kis_mock_transport.example.yaml"
    )
    raw = yaml.safe_load(example_path.read_text(encoding="utf-8"))
    assert raw["mode"] == "dry_run"
    assert raw["allow_plaintext_for_tests"] is False
    assert raw["endpoint_rest_base"] is None
    assert raw["order_path"] is None
    assert raw["token_path"] is None
    assert raw["tr_id_buy"] is None
    assert raw["tr_id_sell"] is None
    assert raw["min_send_interval_ms"] is None
    assert raw["app_key_request_wait_budget_ms"] is None
    assert raw["token_reissue_min_interval_s"] is None
    assert raw["request_timeout_s"] is None
    assert isinstance(raw["field_map"], dict) and raw["field_map"]
    assert all(value is None for value in raw["field_map"].values())
    assert isinstance(raw["static_body_fields"], dict) and raw["static_body_fields"]
    assert all(value is None for value in raw["static_body_fields"].values())
    assert set(raw["field_map"]) == {"account", "instrument", "quantity", "price"}
    assert set(raw["static_body_fields"]) == {
        "ACNT_PRDT_CD",
        "ORD_DVSN",
        "EXCG_ID_DVSN_CD",
        "SLL_TYPE",
        "CNDT_PRIC",
    }
    with pytest.raises(KisMockTransportConfigError, match="named-TBD"):
        load_kis_mock_transport_config(
            example_path,
            instance_mock_rest_base=MOCK_REST_BASE,
            instance_real_rest_base=REAL_REST_BASE,
        )


def test_a_non_positive_price_scale_refuses(tmp_path: Path) -> None:
    scale = 0
    raw = _valid_raw()
    raw["price_scale"] = scale
    with pytest.raises(
        KisMockTransportConfigError,
        match=r"price_scale: Input should be greater than 0",
    ):
        _load(_write(tmp_path, raw))


def test_price_scale_is_loaded(tmp_path: Path) -> None:
    assert _load(_write(tmp_path, _valid_raw())).price_scale == 100


def test_a_config_without_a_token_cache_shares_nothing(tmp_path: Path) -> None:
    """#1125: the key pair is optional, and absent means the pre-11-20 per-process token."""
    config = _load(_write(tmp_path, _valid_raw()))
    assert config.token_cache_path is None
    assert config.token_cache_refresh_margin_s is None


def test_a_token_cache_path_and_margin_load(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["token_cache_path"] = "/var/lib/tos/kis-mock-token/stock-mock.json"
    raw["token_cache_refresh_margin_s"] = 600
    config = _load(_write(tmp_path, raw))
    assert config.token_cache_path == "/var/lib/tos/kis-mock-token/stock-mock.json"
    assert config.token_cache_refresh_margin_s == 600


def test_a_relative_token_cache_path_refuses(tmp_path: Path) -> None:
    """A relative path names a different file per working directory — the one thing a"""
    raw = _valid_raw()
    raw["token_cache_path"] = "state/stock-mock.json"
    raw["token_cache_refresh_margin_s"] = 600
    with pytest.raises(KisMockTransportConfigError, match="not absolute"):
        _load(_write(tmp_path, raw))


@pytest.mark.parametrize(
    "present", ["token_cache_path", "token_cache_refresh_margin_s"]
)
def test_half_a_token_cache_setting_refuses(tmp_path: Path, present: str) -> None:
    raw = _valid_raw()
    raw[present] = (
        600 if present == "token_cache_refresh_margin_s" else "/var/lib/t.json"
    )
    with pytest.raises(KisMockTransportConfigError, match="one setting"):
        _load(_write(tmp_path, raw))


def test_a_non_positive_refresh_margin_refuses(tmp_path: Path) -> None:
    margin = 0
    raw = _valid_raw()
    raw["token_cache_path"] = "/var/lib/tos/stock-mock.json"
    raw["token_cache_refresh_margin_s"] = margin
    with pytest.raises(
        KisMockTransportConfigError,
        match=r"token_cache_refresh_margin_s: Input should be greater than 0",
    ):
        _load(_write(tmp_path, raw))


def test_a_config_without_a_shared_pacer_paces_only_itself(tmp_path: Path) -> None:
    """#1125: absent means the pre-11-20 per-process pacing, which is what let three"""
    config = _load(_write(tmp_path, _valid_raw()))
    assert config.shared_pacer_path is None
    assert config.shared_max_rps is None


def test_a_shared_pacer_path_and_rate_load(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["shared_pacer_path"] = "/var/lib/tos/kis-mock-token/stock-mock.pace"
    raw["shared_max_rps"] = 2.0
    config = _load(_write(tmp_path, raw))
    assert config.shared_pacer_path == "/var/lib/tos/kis-mock-token/stock-mock.pace"
    assert config.shared_max_rps == 2.0


def test_an_absent_window_margin_takes_the_default(tmp_path: Path) -> None:
    """#1155: the live tenants' rendered YAML predates the key — boot must not need an edit."""
    config = _load(_write(tmp_path, _valid_raw()))
    assert config.shared_window_margin_s == DEFAULT_SHARED_WINDOW_MARGIN_S
    assert DEFAULT_SHARED_WINDOW_MARGIN_S == 0.25


def test_a_declared_window_margin_loads(tmp_path: Path) -> None:
    raw = _valid_raw()
    raw["shared_window_margin_s"] = 0.4
    assert _load(_write(tmp_path, raw)).shared_window_margin_s == 0.4


@pytest.mark.parametrize("present", ["shared_pacer_path", "shared_max_rps"])
def test_half_a_shared_pacer_setting_refuses(tmp_path: Path, present: str) -> None:
    raw = _valid_raw()
    raw[present] = 2.0 if present == "shared_max_rps" else "/var/lib/tos/p.pace"
    with pytest.raises(KisMockTransportConfigError, match="one setting"):
        _load(_write(tmp_path, raw))


def test_a_non_positive_shared_rate_refuses(tmp_path: Path) -> None:
    rate = 0
    raw = _valid_raw()
    raw["shared_pacer_path"] = "/var/lib/tos/stock-mock.pace"
    raw["shared_max_rps"] = rate
    with pytest.raises(
        KisMockTransportConfigError,
        match=r"shared_max_rps: Input should be greater than 0",
    ):
        _load(_write(tmp_path, raw))


def test_a_real_cancel_tr_id_refuses(tmp_path: Path) -> None:
    """The 실전 cancel TR is refused exactly as the 실전 order TRs are (design §2 불변식 3)."""
    raw = _valid_raw()
    raw["cancel_path"] = "/uapi/domestic-stock/v1/trading/order-rvsecncl"
    raw["tr_id_cancel"] = "TTTC0013U"
    with pytest.raises(KisMockTransportConfigError, match="real-order"):
        _load(_write(tmp_path, raw))
    raw["tr_id_cancel"] = "VTTC0013U"
    config = _load(_write(tmp_path, raw))
    assert config.tr_id_cancel == "VTTC0013U"
    assert config.cancel_path == raw["cancel_path"]


def test_an_unknown_top_level_key_refuses(tmp_path: Path) -> None:
    """A misspelled key was silently dropped before #1478 — the leaf the operator meant to set stayed at this loader's own default."""
    raw = _valid_raw()
    raw["tr_id_BUY"] = "VTTC0012U"
    with pytest.raises(
        KisMockTransportConfigError, match="Extra inputs are not permitted"
    ):
        _load(_write(tmp_path, raw))


@pytest.mark.parametrize(
    ("field", "value"), [("request_timeout_s", 10), ("shared_window_margin_s", 1)]
)
def test_an_int_for_a_second_valued_field_loads_as_a_float(
    tmp_path: Path, field: str, value: int
) -> None:
    """Every live stock tenant writes `request_timeout_s: 10` (setup_stock_mock_once.sh), so an int for a float leaf must stay admissible."""
    raw = _valid_raw()
    raw[field] = value
    assert getattr(_load(_write(tmp_path, raw)), field) == float(value)


@pytest.mark.parametrize(
    ("declared", "declared_value", "nulled"),
    [
        ("token_cache_refresh_margin_s", 600, "token_cache_path"),
        ("shared_max_rps", 2.0, "shared_pacer_path"),
        (
            "cancel_path",
            "/uapi/domestic-stock/v1/trading/order-rvsecncl",
            "tr_id_cancel",
        ),
    ],
)
def test_an_explicitly_null_optional_half_is_named_tbd_not_off(
    tmp_path: Path, declared: str, declared_value: Any, nulled: str
) -> None:
    """A null half is an operator decision nobody made, never "this setting is off" — absence is the only way to turn one off."""
    raw = _valid_raw()
    raw[declared] = declared_value
    raw[nulled] = None
    with pytest.raises(KisMockTransportConfigError, match="named-TBD"):
        _load(_write(tmp_path, raw))
