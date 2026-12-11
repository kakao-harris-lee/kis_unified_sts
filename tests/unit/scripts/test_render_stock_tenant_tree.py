"""The CP-3 STOCK tenant tree ``cp3-setup-d-stock-005930`` through the real renderer (M2).

Legacy side (``tests/``): this file may not import ``tos``/``tos_runtime``, so the runtime facts
are measured in a subprocess, as ``test_render_tenant_trees.py`` does. Nothing is written
outside ``tmp_path`` and no real account number appears.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT_DIR = _REPO_ROOT / "scripts" / "tos"
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import render_paper_config as rpc  # noqa: E402
import render_stock_tenant_trees as rst  # noqa: E402

_STOCK = _REPO_ROOT / "config" / "tos_runtime" / "cp3-setup-d-stock-005930"
_LONG = _REPO_ROOT / "config" / "tos_runtime" / "cp3-setup-d-long"
_FAKE_ACCOUNT = "8888888888"
_SYMBOL = "005930"

_LIST = _REPO_ROOT / rst.DEFAULT_LIST
#: The two declarations the layer-name tests rewrite — one role's layers, and the one symbol
#: line that declares its own (``roles.experiment-a`` and the ``000660`` line).
_ROLE_LAYERS = 'layers: ["derived", "experiment-a"]'
_SYMBOL_LAYERS = 'layers: ["tenant-000660"]'

_LOAD_STRATEGY = """
import json, sys
from pathlib import Path
from tos.dsl.serialization import parse_strategy
from tos.engine.admission import strategy_admissible
from tos_runtime.strategy.loader import load_strategies

loaded = load_strategies(
    Path(sys.argv[1]) / "strategies", parse=parse_strategy, admit=strategy_admissible
)
print(json.dumps([str(item.path.name) for item in loaded.strategies]))
"""


def _journal(tmp_path: Path) -> Path:
    path = tmp_path / "upstream_journal.jsonl"
    path.write_text('{"raw_event_id": "placeholder"}\n', encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def rendered(
    tmp_path_factory: pytest.TempPathFactory, requires_repo_checkout: None
) -> Path:
    """One render of the REAL stock tree, shared by the tests below that read it.

    ``requires_repo_checkout`` (``tests/conftest.py``) is the precondition — the same one
    the mock-boot file states at length: the stock manifest binds
    ``docs/broker-profiles/…-draft.yaml`` from THIS checkout and
    :func:`rpc.broker_profile_pin` reads it as a committed ``HEAD`` blob (#958), which the
    ``Dockerfile.test`` image has no git metadata for (#835, #895). Skips there and only
    there; everywhere a repository is expected a missing one still fails loudly.
    """
    base = tmp_path_factory.mktemp("stock-render")
    out = base / "out"
    rpc.render(
        _STOCK,
        out,
        account=_FAKE_ACCOUNT,
        instrument=_SYMBOL,
        revision="0" * 40,
        direction="LONG",
        journal_path=_journal(base),
        # PR-3a: the stock tree declares the LONG tree's producer_journal band source, so the
        # band journal the probe writes is a mandatory render input here too.
        band_journal_path=base / "band.jsonl",
    )
    return out


def test_the_stock_manifest_reads_the_stock_account_key() -> None:
    assert rpc.load_manifest(_STOCK).account_env_key == "KIS_STOCK_ACCOUNT_NO"
    # Absent `account` keeps the futures key — the three futures trees are unchanged.
    assert rpc.load_manifest(_LONG).account_env_key == rpc.ACCOUNT_ENV_KEY
    assert rpc.ACCOUNT_ENV_KEY == "KIS_FUTURES_ACCOUNT_NO"


def test_an_unlisted_account_key_is_refused(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    import shutil

    shutil.copytree(_STOCK, tree)
    manifest = tree / rpc.RENDER_MANIFEST_NAME
    text = manifest.read_text(encoding="utf-8").replace(
        'env_key: "KIS_STOCK_ACCOUNT_NO"', 'env_key: "KIS_FUTURES_APP_KEY"'
    )
    manifest.write_text(text, encoding="utf-8")
    with pytest.raises(rpc.RenderError, match="account.env_key refused"):
        rpc.load_manifest(tree)


def test_the_account_parser_reads_only_the_named_key(tmp_path: Path) -> None:
    env = tmp_path / ".env.mock"
    env.write_text(
        "KIS_FUTURES_ACCOUNT_NO=11111111-01\nKIS_STOCK_ACCOUNT_NO=22222222-01\n",
        encoding="utf-8",
    )
    assert rpc.parse_account_from_env_file(env) == "11111111-01"
    assert (
        rpc.parse_account_from_env_file(env, key="KIS_STOCK_ACCOUNT_NO")
        == "22222222-01"
    )
    env.write_text("KIS_FUTURES_ACCOUNT_NO=11111111-01\n", encoding="utf-8")
    with pytest.raises(rpc.RenderError, match="KIS_STOCK_ACCOUNT_NO is not set"):
        rpc.parse_account_from_env_file(env, key="KIS_STOCK_ACCOUNT_NO")


def test_the_cli_refuses_a_stock_tree_without_an_explicit_instrument(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The renderer's default instrument is the mini FUTURES front month — never a stock."""
    env = tmp_path / ".env.mock"
    env.write_text("KIS_STOCK_ACCOUNT_NO=22222222-01\n", encoding="utf-8")
    rc = rpc.main(
        [
            "--source",
            str(_STOCK),
            "--out",
            str(tmp_path / "out"),
            "--env-file",
            str(env),
            "--direction",
            "LONG",
            "--journal-path",
            str(_journal(tmp_path)),
        ]
    )
    assert rc == 1
    assert "must be given --instrument" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "instrument",
    [
        "A05612",  # a mini KOSPI200 futures code — the concrete wrong input
        "05930",  # five digits
        "0059300",  # seven digits: a prefix match would accept it
        "000660",  # another six-digit stock: this tree is single-symbol (#936 review MEDIUM)
        "005930 ",  # trailing space
    ],
)
def test_a_stock_tree_refuses_an_instrument_that_is_not_a_stock_code(
    tmp_path: Path, instrument: str
) -> None:
    """#926 review LOW: the stock manifest's ``instrument.pattern`` is matched in FULL, and a
    refusal writes nothing."""
    out = tmp_path / "out"
    with pytest.raises(rpc.RenderError, match="instrument coordinate refused"):
        rpc.render(
            _STOCK,
            out,
            account=_FAKE_ACCOUNT,
            instrument=instrument,
            revision="0" * 40,
            direction="LONG",
            journal_path=_journal(tmp_path),
        )
    assert not out.exists()


def test_the_stock_manifest_declares_its_one_symbol_and_market() -> None:
    """#936 review MEDIUM: the stock tree is single-symbol — the pattern is 005930 itself."""
    assert rpc.load_manifest(_STOCK).instrument_pattern == "005930"
    assert rpc.load_manifest(_STOCK).market == "stock"
    assert rpc.load_manifest(_LONG).market == "futures"
    # The futures trees declare none: their code is checked elsewhere (front month).
    assert rpc.load_manifest(_LONG).instrument_pattern is None


def test_an_unknown_market_is_refused(tmp_path: Path) -> None:
    import shutil

    tree = tmp_path / "tree"
    shutil.copytree(_STOCK, tree)
    manifest = tree / rpc.RENDER_MANIFEST_NAME
    text = manifest.read_text(encoding="utf-8").replace(
        'market: "stock"', 'market: "bond"'
    )
    manifest.write_text(text, encoding="utf-8")
    with pytest.raises(rpc.RenderError, match="market refused"):
        rpc.load_manifest(tree)


@pytest.mark.parametrize(
    ("block", "why"),
    [
        ("instrument: '[0-9]{6}'\n", "must be a mapping"),
        ("instrument:\n  pattern: ''\n", "must be a mapping"),
        ("instrument:\n  pattern: '[0-9'\n", "does not compile"),
    ],
)
def test_a_malformed_instrument_block_is_refused(
    tmp_path: Path, block: str, why: str
) -> None:
    import shutil

    tree = tmp_path / "tree"
    shutil.copytree(_STOCK, tree)
    manifest = tree / rpc.RENDER_MANIFEST_NAME
    text = manifest.read_text(encoding="utf-8")
    start = text.index("instrument:\n  pattern:")
    end = text.index("\n", text.index("pattern:", start)) + 1
    manifest.write_text(text[:start] + block + text[end:], encoding="utf-8")
    with pytest.raises(rpc.RenderError, match=why):
        rpc.load_manifest(tree)


def test_the_stock_render_prints_five_policy_kinds(rendered: Path) -> None:
    payload = json.loads((rendered / rpc.RENDERED_NAME).read_text(encoding="utf-8"))
    assert {entry["kind"] for entry in payload["policy_digests"]} == {
        "VENUE_CONSTRAINT_POLICY",
        "ORDER_CONSTRUCTION_POLICY",
        "AGGREGATE_RISK_POLICY",
        "ACTION_FLOW_POLICY",
        "CRITICAL_INPUT_POLICY",
    }
    assert payload["tree_id"] == "cp3-setup-d-stock-005930"
    assert payload["instrument"] == _SYMBOL
    assert _FAKE_ACCOUNT not in (rendered / rpc.RENDERED_NAME).read_text("utf-8")
    assert rpc.check(_STOCK, rendered) == []


def test_every_instrument_slot_carries_the_symbol(rendered: Path) -> None:
    for name, keys in (
        ("construction.yaml", ("instrument",)),
        ("marketfeed.yaml", ("instruments",)),
    ):
        document = yaml.safe_load((rendered / name).read_text(encoding="utf-8"))
        for key in keys:
            value = document[key]
            assert value in (_SYMBOL, [_SYMBOL]), (name, key, value)
    vcp = yaml.safe_load(
        (rendered / "venue_constraint_policy.yaml").read_text(encoding="utf-8")
    )
    assert vcp["scope"]["instruments"] == [_SYMBOL]
    # PR-3a: the band source carries the symbol and the rendered band journal path.
    band = vcp["_runtime"]["band_source"]
    assert band["instrument"] == _SYMBOL
    assert band["kind"] == "producer_journal"
    assert band["band_journal_path"].endswith("band.jsonl")


def test_the_rendered_stock_strategy_loads_through_the_production_loader(
    rendered: Path,
) -> None:
    completed = subprocess.run(
        [sys.executable, "-B", "-c", _LOAD_STRATEGY, str(rendered)],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(_REPO_ROOT),
        env=rpc._subprocess_env(),
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == ["setup_d_long.strategy.yaml"]


# ---------------------------------------------------------------------------
# The stock tree GENERATOR's layer declarations (#1201)
# ---------------------------------------------------------------------------


def _list_with(tmp_path: Path, old: str, new: str) -> Path:
    """The shipped tenant list with one declaration swapped, written where nothing reads it.

    Only the list moves: ``base.tree`` and ``layers_root`` stay ``_REPO_ROOT``-relative, so
    these tests read the committed trees and layers and write nothing into the checkout.
    """
    text = _LIST.read_text(encoding="utf-8")
    assert old in text, f"the list's line shape moved — update this test: {old!r}"
    listing = tmp_path / "TENANTS.yaml"
    listing.write_text(text.replace(old, new, 1), encoding="utf-8")
    return listing


@pytest.mark.parametrize(
    "name",
    [
        "",  # joins to layers_root ITSELF
        ".",  # the same directory, spelled as a path
        "Derived",  # the committed directories are lower-case
        "-derived",  # a leading dash is not the shape of a layer directory
        "derived/nested",  # a layer is ONE directory under layers_root
    ],
    ids=["empty", "dot", "upper", "leading-dash", "nested"],
)
@pytest.mark.parametrize("line", [_ROLE_LAYERS, _SYMBOL_LAYERS], ids=["role", "symbol"])
def test_a_layer_name_that_names_no_layer_directory_is_refused(
    tmp_path: Path, line: str, name: str
) -> None:
    """#1201 item 1: ``""`` and ``"."`` resolved to ``layers_root`` itself and PASSED the
    containment check, so the "layer" was every file under every layer at once. Both the role
    layers and a symbol line's own layers go through the same loader, so both are pinned.
    """
    listing = _list_with(tmp_path, line, f'layers: ["{name}"]')
    with pytest.raises(rst.RenderError, match="layer name refused"):
        rst.load_tenants(listing)


def test_every_committed_layer_name_is_accepted() -> None:
    """The other half: the regex must not reject a name this repo ships today."""
    spec = rst.load_tenants(_LIST)
    declared = {name for role in spec.roles.values() for name in role.layers} | {
        name for tenant in spec.tenants for name in tenant.layers
    }
    assert declared == {
        path.name
        for path in (_REPO_ROOT / "config" / "tos_stock_tenants" / "layers").iterdir()
        if path.is_dir()
    }
    assert declared == {"derived", "experiment-a", "experiment-b", "tenant-000660"}


def test_a_symbol_line_that_repeats_a_layer_its_role_applies_is_refused(
    tmp_path: Path,
) -> None:
    """#1201 item 2: ``render_tenant`` applies ``(*role.layers, *tenant.layers)`` in order, so
    a repeat re-applies that layer's patches to a tree already patched — the render died later
    on an anchor-count error naming the PATCH, not the repeated layer.
    """
    listing = _list_with(tmp_path, _SYMBOL_LAYERS, 'layers: ["derived"]')
    with pytest.raises(rst.RenderError, match="중복 레이어") as refusal:
        rst.load_tenants(listing)
    assert "'derived'" in str(refusal.value)
    assert "experiment-a" in str(refusal.value)


def test_a_role_that_declares_one_layer_twice_is_refused(tmp_path: Path) -> None:
    """The same wrong outcome from the other declaration — the check is on the APPLIED
    sequence, so it holds wherever the repeat is written."""
    listing = _list_with(tmp_path, _ROLE_LAYERS, 'layers: ["derived", "derived"]')
    with pytest.raises(rst.RenderError, match="중복 레이어"):
        rst.load_tenants(listing)
