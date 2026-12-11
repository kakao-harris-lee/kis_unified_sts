"""Safety-envelope tests for the REAL-MONEY order probe id (``P-R5``)."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
from typing import Any

import pytest

from tools.broker_probes import common, probes_order
from tools.broker_probes import probes_real_order as pro
from tools.broker_probes.common import ENV_REAL, SafetyViolation
from tools.broker_probes.registry import PROBES, get

_ACCOUNT = "1234567890"
_MINI_SYMBOL = "A05609"


@pytest.fixture
def real_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIS_FUTURES_APP_KEY", "k")
    monkeypatch.setenv("KIS_FUTURES_APP_SECRET", "s")
    monkeypatch.setenv("KIS_FUTURES_ACCOUNT_NO", _ACCOUNT)
    monkeypatch.delenv("KIS_TOKEN_CACHE_DIR", raising=False)


def _args(**overrides: Any) -> argparse.Namespace:
    """A namespace matching ``add_common_args``."""
    base: dict[str, Any] = {
        "probe_id": "P-R5",
        "confirm": True,
        "asset": "futures",
        "symbol": _MINI_SYMBOL,
        "quantity": 1,
        "samples": 1,
        "margin_pct": 50.0,
        "token_cache_dir": None,
        "out_dir": None,
        "note": "",
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _module_ast(module: Any) -> ast.Module:
    return ast.parse(Path(module.__file__).read_text(encoding="utf-8"))


def test_real_order_module_does_not_import_the_mock_trading_client() -> None:
    """Reusing pure helpers from ``probes_order`` is fine; its client is not."""
    imported_names: set[str] = set()
    for node in ast.walk(_module_ast(pro)):
        if isinstance(node, ast.ImportFrom):
            imported_names |= {a.name for a in node.names}
    assert "MockTradingClient" not in imported_names


def test_no_module_in_the_package_references_a_real_futures_order_tr() -> None:
    """Grep-level canary: nothing in the package may name a real futures order TR."""
    needles = [
        "futures_order_day_real",
        "futures_cancel_day_real",
        "futures_order_night_real",
        "futures_cancel_night_real",
        "TTTO1101U",
        "TTTO1103U",
        "STTN1101U",
        "STTN1103U",
    ]
    package = Path(pro.__file__).parent
    offenders = []
    for path in sorted(package.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        offenders.extend((path.name, n) for n in needles if n in source)
    assert (
        offenders == []
    ), f"a real futures order TR appeared in the package: {offenders}"


def test_the_order_stage_declares_that_it_is_refused_and_emits_nothing() -> None:
    spec = get("P-R5")
    assert spec.kind == "ORDER"
    assert spec.environment == ENV_REAL
    assert spec.emits_orders is False
    assert spec.requires_confirm is False
    assert spec.risk == "HIGH"
    assert spec.entrypoint == "tools.broker_probes.probes_real_order:probe_real_order"


def test_no_probe_is_registered_as_emitting_real_orders() -> None:
    """If one ever appears, this test forces a deliberate decision."""
    real_order_probes = sorted(
        spec.probe_id
        for spec in PROBES.values()
        if spec.emits_orders and spec.environment == ENV_REAL
    )
    assert real_order_probes == []


def test_the_order_stage_prerequisites_open_with_the_permanent_refusal() -> None:
    prerequisites = get("P-R5").prerequisites
    assert prerequisites[0].startswith("PERMANENTLY REFUSED")
    assert "P-5" in " ".join(prerequisites)
    assert "--confirm" not in " ".join(prerequisites)


def _futures_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    """Point the interlock at a scratch ``config/futures_live.yaml`` holding ``body``."""
    config = tmp_path / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "futures_live.yaml").write_text(body, encoding="utf-8")
    monkeypatch.setattr(common, "_REPO_ROOT", tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        "enabled: true\n",
        "enabled: True\n",
        "enabled: yes\n",
        "enabled: 1\n",
        "enabled:   true\n",
        "enabled: true   # armed for the trial\n",
        "enabled: TRUE\n",
        "enabled: on\n",
        "enabled: On\n",
        "enabled: ON\n",
        "enabled: YES\n",
        "futures:\n  enabled: true\n",
    ],
)
def test_an_armed_live_futures_config_refuses_the_order_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    _futures_live(tmp_path, monkeypatch, body)
    with pytest.raises(common.SafetyViolation, match="refusing to run an"):
        common.assert_no_live_futures_config()


@pytest.mark.parametrize(
    "body",
    [
        "enabled: false\n",
        "# enabled: true\n",
        "enabled: true_ish\n",
        "disabled: true\n",
        "",
    ],
)
def test_a_disarmed_live_futures_config_admits_the_order_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    """A commented-out, non-boolean, or differently-named key is not an armed path."""
    _futures_live(tmp_path, monkeypatch, body)
    common.assert_no_live_futures_config()


def test_an_absent_live_futures_config_admits_the_order_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common, "_REPO_ROOT", tmp_path)
    common.assert_no_live_futures_config()


def test_the_futures_order_capable_module_calls_the_interlock() -> None:
    """The refusal is reachable from the module that can send, not just common.py."""
    source = Path(probes_order.__file__).read_text(encoding="utf-8")
    assert source.count("assert_no_live_futures_config()") >= 1


def _forbid_every_downstream_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config_body: str | None
) -> list[str]:
    touched: list[str] = []

    def _bomb(name: str) -> Any:
        def _call(*_a: Any, **_k: Any) -> Any:
            touched.append(name)
            raise AssertionError(f"{name} ran after the unconditional refusal")

        return _call

    monkeypatch.setattr(common, "resolve_credentials", _bomb("resolve_credentials"))
    monkeypatch.setattr(common, "build_auth_config", _bomb("build_auth_config"))
    monkeypatch.setattr(common, "http_json", _bomb("http_json"))
    monkeypatch.setattr(common, "warn_shared_token_cache", _bomb("token_cache"))
    import shared.kis.auth as kis_auth

    monkeypatch.setattr(kis_auth, "KISAuthManager", _bomb("KISAuthManager"))
    monkeypatch.setattr(common, "_REPO_ROOT", tmp_path)
    if config_body is not None:
        config = tmp_path / "config"
        config.mkdir(parents=True, exist_ok=True)
        (config / "futures_live.yaml").write_text(config_body, encoding="utf-8")
    return touched


@pytest.mark.parametrize("confirm", [True, False])
@pytest.mark.parametrize("symbol", [_MINI_SYMBOL, ""])
def test_the_real_order_probe_refuses_under_every_flag_combination(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_env: None,
    confirm: bool,
    symbol: str,
) -> None:
    touched = _forbid_every_downstream_step(monkeypatch, tmp_path, None)

    with pytest.raises(SafetyViolation, match="permanently refused"):
        pro.probe_real_order(_args(confirm=confirm, symbol=symbol))

    assert touched == []


@pytest.mark.parametrize(
    "config_body",
    ["enabled: false\n", "enabled: true\n", None],
    ids=["off", "on", "absent"],
)
def test_the_real_order_refusal_does_not_depend_on_the_live_futures_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_env: None,
    config_body: str | None,
) -> None:
    touched = _forbid_every_downstream_step(monkeypatch, tmp_path, config_body)

    with pytest.raises(SafetyViolation, match="permanently refused"):
        pro.probe_real_order(_args())

    assert touched == []


def test_the_real_order_refusal_cannot_be_lifted_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, real_env: None
) -> None:
    touched = _forbid_every_downstream_step(monkeypatch, tmp_path, "enabled: false\n")
    for name in ("KIS_REAL_TRADING", "KIS_ALLOW_REAL_ORDERS", "P_R5_ENABLE", "CI"):
        monkeypatch.setenv(name, "true")

    with pytest.raises(SafetyViolation, match="permanently refused"):
        pro.probe_real_order(_args())

    assert touched == []


def test_the_refusal_names_the_prohibition_its_source_and_the_mock_alternative(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _forbid_every_downstream_step(monkeypatch, tmp_path, None)

    with pytest.raises(SafetyViolation) as excinfo:
        pro.probe_real_order(_args())

    message = str(excinfo.value)
    assert "real futures order" in message
    assert "CLAUDE.md" in message
    assert "P-5" in message


def test_running_p_r5_through_the_cli_exits_non_zero_and_leaves_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_env: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from tools.broker_probes import run as probe_run

    touched = _forbid_every_downstream_step(monkeypatch, tmp_path, "enabled: false\n")
    out_dir = tmp_path / "out"

    code = probe_run.main(
        ["P-R5", "--confirm", "--symbol", _MINI_SYMBOL, "--out-dir", str(out_dir)]
    )

    captured = capsys.readouterr()
    assert code == 3
    assert "permanently refused" in captured.err
    assert touched == []
    assert not out_dir.exists() or list(out_dir.rglob("*")) == []


@pytest.mark.parametrize(
    "retired_args",
    [
        ["--i-understand-this-places-real-orders"],
        ["--stage1-artifact", "x.json"],
        ["--max-notional-krw", "20000000"],
        ["--expect-account-fingerprint", "deadbeefcafe"],
    ],
    ids=["confirm-flag", "stage1-artifact", "max-notional", "preflight-fingerprint"],
)
def test_the_retired_stage_2_arguments_end_in_an_argparse_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_env: None,
    capsys: pytest.CaptureFixture[str],
    retired_args: list[str],
) -> None:
    from tools.broker_probes import run as probe_run

    touched = _forbid_every_downstream_step(monkeypatch, tmp_path, "enabled: false\n")

    with pytest.raises(SystemExit) as excinfo:
        probe_run.main(["P-R5", "--confirm", *retired_args])

    assert excinfo.value.code != 0
    assert "unrecognized arguments" in capsys.readouterr().err
    assert touched == []
