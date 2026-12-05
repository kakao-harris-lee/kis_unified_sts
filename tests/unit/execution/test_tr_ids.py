"""Tests for shared/execution/tr_ids.py — Phase 5 Gate-2 prep."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_REAL_FUTURES_SEND_KEY = re.compile(r"^futures_(?:order|cancel)_.+_real$")


@pytest.fixture(autouse=True)
def _clear_caches():
    from shared.config.loader import ConfigLoader
    from shared.execution.tr_ids import get_tr_ids

    ConfigLoader.clear_cache()
    get_tr_ids.cache_clear()
    yield
    ConfigLoader.clear_cache()
    get_tr_ids.cache_clear()


def test_defaults_match_documented_values():
    """Baked defaults must match the historical Field defaults so that"""
    from shared.execution.tr_ids import _DEFAULTS

    assert _DEFAULTS["stock_krx_buy_real"] == "TTTC0802U"
    assert _DEFAULTS["stock_krx_sell_real"] == "TTTC0801U"
    assert _DEFAULTS["stock_ats_buy_real"] == "TTTC0852U"
    assert _DEFAULTS["futures_order_day_mock"] == "VTTO1101U"
    assert _DEFAULTS["futures_cancel_day_mock"] == "VTTO1103U"
    assert _DEFAULTS["futures_inquire_day_real"] == "TTTO5201R"
    assert _DEFAULTS["futures_inquire_night_real"] == "STTN5201R"


def test_tr_id_loads_yaml_overrides(tmp_path, monkeypatch):
    """When YAML defines a key, tr_id() returns the YAML value."""
    from shared.execution.tr_ids import tr_id

    cfg_dir = tmp_path / "config"
    (cfg_dir / "kis").mkdir(parents=True)
    (cfg_dir / "kis" / "tr_ids.yaml").write_text(
        "kis_tr_ids:\n"
        "  futures:\n"
        "    order:\n"
        "      day_mock: 'VTTO9999U'\n"
        "    inquire:\n"
        "      night_real: 'STTN9999R'\n"
    )
    monkeypatch.setenv("KIS_CONFIG_DIR", str(cfg_dir))
    assert tr_id("futures_order_day_mock") == "VTTO9999U"
    assert tr_id("futures_inquire_night_real") == "STTN9999R"
    assert tr_id("stock_krx_buy_real") == "TTTC0802U"


def test_tr_id_falls_back_when_yaml_missing(tmp_path, monkeypatch):
    """No YAML → tr_id() returns baked default."""
    from shared.execution.tr_ids import tr_id

    cfg_dir = tmp_path / "empty_config"
    cfg_dir.mkdir()
    monkeypatch.setenv("KIS_CONFIG_DIR", str(cfg_dir))
    assert tr_id("futures_order_day_mock") == "VTTO1101U"


def test_tr_id_unknown_key_raises():
    from shared.execution.tr_ids import tr_id

    with pytest.raises(KeyError, match="unknown TR ID key"):
        tr_id("does_not_exist")


def test_table_carries_no_real_account_futures_order_or_cancel_key():
    """A futures_(order|cancel)_*_real key would make a real send constructible."""
    from shared.execution.tr_ids import _DEFAULTS, get_tr_ids

    assert [k for k in _DEFAULTS if _REAL_FUTURES_SEND_KEY.match(k)] == []
    assert [k for k in get_tr_ids() if _REAL_FUTURES_SEND_KEY.match(k)] == []

    shipped = yaml.safe_load(
        (_REPO_ROOT / "config" / "kis" / "tr_ids.yaml").read_text(encoding="utf-8")
    )
    futures = shipped["kis_tr_ids"]["futures"]
    assert [
        f"futures_{op}_{kind}"
        for op in ("order", "cancel")
        for kind in futures.get(op, {}) or {}
        if _REAL_FUTURES_SEND_KEY.match(f"futures_{op}_{kind}")
    ] == []


def test_stale_operator_yaml_cannot_resurrect_a_real_futures_order_key(
    tmp_path, monkeypatch
):
    """A removed key left in an operator YAML is dropped, not loaded."""
    from shared.execution.tr_ids import get_tr_ids, tr_id

    cfg_dir = tmp_path / "config"
    (cfg_dir / "kis").mkdir(parents=True)
    (cfg_dir / "kis" / "tr_ids.yaml").write_text(
        "kis_tr_ids:\n"
        "  futures:\n"
        "    order:\n"
        "      day_mock: 'VTTO1101U'\n"
        "      day_real: 'TTTO1101U'\n"
    )
    monkeypatch.setenv("KIS_CONFIG_DIR", str(cfg_dir))

    assert "futures_order_day_real" not in get_tr_ids()
    assert tr_id("futures_order_day_mock") == "VTTO1101U"
    with pytest.raises(KeyError, match="unknown TR ID key"):
        tr_id("futures_order_day_real")
