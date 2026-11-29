"""The committed CP-3 stock tenant trees are exactly what the declared symbol list renders.

Plan: ``docs/plans/2026-11-27-tos-p4-position-fields-plan.md`` §4 row S6. The gate is
`test_the_committed_stock_trees_are_byte_identical_to_the_render`; everything else below is
either a named failing input for it or the proof that a FOURTH symbol is one list line.

This file lives in ``tests/tools/test_tos_*`` on purpose: that battery runs in the required
``tos-firewall`` check with NO path gating, while the legacy ``test`` workflow ignores
``**.md`` — a hand edit to a generated tree's ``README.md`` alone would otherwise reach main
with no check having read it. It may not import ``tos``/``tos_runtime`` (reverse firewall),
so runtime facts are measured in a subprocess, as ``tests/unit/scripts`` already does.
Nothing is written outside ``tmp_path`` and no real account number appears.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT_DIR = _REPO_ROOT / "scripts" / "tos"
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import render_paper_config as rpc  # noqa: E402
import render_stock_tenant_trees as rst  # noqa: E402

_CONFIG_ROOT = _REPO_ROOT / "config" / "tos_runtime"
_LIST = _REPO_ROOT / rst.DEFAULT_LIST
_RUNNER = _REPO_ROOT / "tools" / "tos_cp3" / "runners" / "cp3_tenant_daily.sh"

#: The canary, which IS the base tree, and the experiment-a sibling the layer-edit and
#: hand-edit refusals below name.
_PRIMARY_SYMBOL = "005930"
_EXPERIMENT_A = "000660"

#: A symbol that is NOT deployed and is never written into the repository — the whole point
#: of the fourth-symbol tests is that nothing but a list line is needed, so no tree ships.
_FOURTH_SYMBOL = "000270"
_FOURTH_NAME = "기아"

#: Every shipped role, with the tenant a fourth tenant of that role must render like:
#: ``(role, that tenant's symbol, its name, the strategy file the role ships, whether the
#: role turns the position namespace on)``. One row per role is what keeps "a fourth symbol
#: is one list line" a claim about ROLES rather than about 000660 alone.
_FOURTH_CASES: tuple[tuple[str, str, str, str, bool], ...] = (
    ("experiment-a", _EXPERIMENT_A, "SK하이닉스", "setup_d_long.strategy.yaml", True),
    ("experiment-b", "005380", "현대차", "rsi_wr_reversion_long.strategy.yaml", False),
)

#: A well-formed, deliberately fictional account coordinate for the render-then-load proof.
_FAKE_ACCOUNT = "8888888888"

_CLI_BOOTSTRAP = (
    "import sys;from tos_runtime.compose.cli import main;sys.exit(main(sys.argv[1:]))"
)

_LOAD_TREE = """
import sys
from pathlib import Path

from tos.dsl.serialization import parse_strategy
from tos.engine.admission import strategy_admissible
from tos_runtime.compose._marketfeed_wiring import load_position_context_config
from tos_runtime.strategy.bindings import (
    STRATEGY_BINDINGS_FILE_NAME,
    load_strategy_bindings,
)
from tos_runtime.strategy.loader import load_strategies
from tos_runtime.strategy.resolve import (
    _refuse_unresolvable_position_refs,
    _resolve_bindings_or_refuse,
)

tree = Path(sys.argv[1])
loaded = load_strategies(
    tree / "strategies", parse=parse_strategy, admit=strategy_admissible
)
_resolve_bindings_or_refuse(
    loaded, load_strategy_bindings(tree / STRATEGY_BINDINGS_FILE_NAME)
)
declared = load_position_context_config(tree)
enabled = declared is not None and declared.enabled
_refuse_unresolvable_position_refs(loaded, position_context_enabled=enabled)
names = sorted(entry.path.name for entry in loaded.strategies)
print("strategies", *names, "position_context", enabled)
"""


def _files(root: Path) -> list[str]:
    return sorted(
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and not rst.is_host_tool_state(path.relative_to(root))
    )


def _raw_entries(root: Path) -> list[str]:
    """Every path under ``root``, tool state included — what the render must NOT emit."""
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _tool_state_entries(root: Path) -> list[str]:
    """Entries under ``root`` whose own name, at ANY depth, is a tool-state directory's."""
    return [
        rel
        for rel in _raw_entries(root)
        if any(rst.is_host_tool_state_dir(part) for part in Path(rel).parts)
    ]


def _inject_tool_state(tree: Path) -> None:
    """The ignored tool-state shapes a host checkout grows inside a tenant tree."""
    # `exist_ok`: the copied tree ALREADY carries this directory on the host the render
    # reported on, and a test that only runs where the problem is absent proves nothing.
    (tree / ".omc" / "state").mkdir(parents=True, exist_ok=True)
    (tree / ".omc" / "state" / "x.json").write_text("{}\n", encoding="utf-8")
    (tree / ".omc" / "a").mkdir(exist_ok=True)
    (tree / ".omc" / "a" / "b.jsonl").write_text("{}\n", encoding="utf-8")
    (tree / "__pycache__").mkdir(exist_ok=True)
    (tree / "__pycache__" / "x.pyc").write_bytes(b"")


def _leaves(node: Any, prefix: str = "") -> dict[str, Any]:
    """A parsed YAML document as ``dotted.key.path -> value``.

    The same flattening the sibling suite classifies differences with. It is re-implemented
    here rather than imported because the two suites cannot import each other — see
    `test_a_fourth_symbol_differs_from_the_base_exactly_where_its_role_sibling_does`.
    """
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


def _differing_leaf_paths(left: Path, right: Path) -> set[str]:
    """The YAML key paths whose values differ between two documents."""
    one = _leaves(yaml.safe_load(left.read_text(encoding="utf-8")))
    two = _leaves(yaml.safe_load(right.read_text(encoding="utf-8")))
    return {
        key
        for key in set(one) | set(two)
        if one.get(key, object()) != two.get(key, object())
    }


def _spec() -> rst.StockTenants:
    return rst.load_tenants(_LIST)


def _list_with(tmp_path: Path, *, replace: tuple[str, str]) -> Path:
    """The shipped list with one line swapped, written where nothing else reads it."""
    text = _LIST.read_text(encoding="utf-8")
    old, new = replace
    assert old in text, f"the list's line shape moved — update this test: {old!r}"
    listing = tmp_path / "TENANTS.yaml"
    listing.write_text(text.replace(old, new), encoding="utf-8")
    return listing


def _list_plus(tmp_path: Path, line: str) -> Path:
    """The shipped list with one tenant line appended."""
    listing = tmp_path / "TENANTS.yaml"
    listing.write_text(_LIST.read_text(encoding="utf-8") + line, encoding="utf-8")
    return listing


def _tmp_repo(tmp_path: Path) -> Path:
    """A throwaway checkout holding only what the generator reads and writes."""
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    shutil.copytree(
        _REPO_ROOT / "config" / "tos_stock_tenants",
        root / "config" / "tos_stock_tenants",
    )
    trees = root / "config" / "tos_runtime"
    trees.mkdir()
    for tree in sorted(_CONFIG_ROOT.glob("cp3-setup-d-stock-*")):
        shutil.copytree(tree, trees / tree.name)
    return root


def _check_tmp_repo(root: Path) -> list[str]:
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    return rst.check(spec, committed_root=root / "config" / "tos_runtime")


def _runtime(args: list[str]) -> subprocess.CompletedProcess[str]:
    """The tos runtime CLI/loaders in a subprocess — this file may not import them."""
    return subprocess.run(
        [sys.executable, "-B", *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(_REPO_ROOT),
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": f"{_REPO_ROOT / 'tos' / 'src'}:"
            f"{_REPO_ROOT / 'tos' / 'runtime' / 'src'}",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(Path.home()),
        },
    )


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


def test_the_committed_stock_trees_are_byte_identical_to_the_render() -> None:
    """Every shipped `cp3-setup-d-stock-*` file, byte for byte, in both directions."""
    assert rst.check(_spec(), committed_root=_CONFIG_ROOT) == []


def test_the_render_covers_every_committed_stock_tree_and_file() -> None:
    """The gate above is only worth its name if it reads the whole tree set."""
    spec = _spec()
    committed = sorted(
        path.name for path in _CONFIG_ROOT.glob("cp3-setup-d-stock-*") if path.is_dir()
    )
    assert committed == sorted(
        rst.tree_name(spec, tenant.symbol) for tenant in spec.tenants
    )
    assert len(committed) >= 3, committed
    for tenant in spec.tenants:
        tree = _CONFIG_ROOT / rst.tree_name(spec, tenant.symbol)
        assert len(_files(tree)) >= 28, tree


def test_the_list_and_the_runner_symbol_list_are_the_same_set() -> None:
    """Two lists, one fact: a rendered tree nobody runs (or the reverse) is a silent gap."""
    found = re.search(
        r'^STOCK_SYMBOLS="([^"]+)"', _RUNNER.read_text(encoding="utf-8"), re.MULTILINE
    )
    assert found is not None, _RUNNER
    assert set(found.group(1).split()) == {tenant.symbol for tenant in _spec().tenants}


# ---------------------------------------------------------------------------
# Named failing inputs for that gate
# ---------------------------------------------------------------------------


def test_a_hand_edit_of_a_generated_tree_is_reported(tmp_path: Path) -> None:
    root = _tmp_repo(tmp_path)
    edited = (
        root
        / "config/tos_runtime"
        / f"cp3-setup-d-stock-{_EXPERIMENT_A}"
        / "strategy_bindings.yaml"
    )
    edited.write_text(
        edited.read_text(encoding="utf-8").replace(
            "take_profit_bp: 150", "take_profit_bp: 900"
        ),
        encoding="utf-8",
    )
    problems = _check_tmp_repo(root)
    assert len(problems) == 1, problems
    assert "strategy_bindings.yaml" in problems[0]


def test_a_layer_edit_without_a_re_render_is_reported(tmp_path: Path) -> None:
    """The other direction: the declaration moved and the committed tree did not."""
    root = _tmp_repo(tmp_path)
    layer = root / "config/tos_stock_tenants/layers/experiment-a/strategy_bindings.yaml"
    layer.write_text(
        layer.read_text(encoding="utf-8").replace(
            "stop_loss_bp: -100", "stop_loss_bp: -250"
        ),
        encoding="utf-8",
    )
    problems = _check_tmp_repo(root)
    # Membership, not a count: a second tenant of this role would make the same one edit
    # report two problems, and this test is not about how many trees take the role.
    assert [
        problem
        for problem in problems
        if f"cp3-setup-d-stock-{_EXPERIMENT_A}/strategy_bindings.yaml" in problem
    ], problems
    assert all("strategy_bindings.yaml" in problem for problem in problems), problems


def test_a_committed_tree_the_list_does_not_declare_is_reported(tmp_path: Path) -> None:
    root = _tmp_repo(tmp_path)
    listing = root / rst.DEFAULT_LIST
    text = listing.read_text(encoding="utf-8")
    dropped = '  - {symbol: "005380", name: "현대차", role: "experiment-b"}\n'
    assert dropped in text, "the list's line shape moved — update this test"
    listing.write_text(text.replace(dropped, ""), encoding="utf-8")
    problems = _check_tmp_repo(root)
    assert any(
        "cp3-setup-d-stock-005380" in problem and "does not declare" in problem
        for problem in problems
    ), problems


def test_an_undeclared_symbol_occurrence_in_the_base_tree_is_refused(
    tmp_path: Path,
) -> None:
    """A base file that starts naming the canary's symbol must be declared or refused."""
    # SAFETY: without this scan the short occurrence table would be a claim rather than a
    # measurement, and the new occurrence would be COPIED into every sibling — a sibling
    # policy id, or a freshness declaration, silently carrying the canary's symbol.
    root = _tmp_repo(tmp_path)
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    undeclared = root / "config/tos_runtime/cp3-setup-d-stock-005930/authority.yaml"
    undeclared.write_text(
        undeclared.read_text(encoding="utf-8") + "# 005930 종목 주석\n",
        encoding="utf-8",
    )
    with pytest.raises(rst.RenderError, match="authority.yaml"):
        rst.render_all(spec, tmp_path / "out")


def test_an_unknown_token_in_a_layer_is_refused(tmp_path: Path) -> None:
    root = _tmp_repo(tmp_path)
    layer = root / "config/tos_stock_tenants/layers/experiment-a/strategy_bindings.yaml"
    layer.write_text(
        layer.read_text(encoding="utf-8") + "# {{SECTOR}}\n", encoding="utf-8"
    )
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    with pytest.raises(rst.RenderError, match="SECTOR"):
        rst.render_all(spec, tmp_path / "out")


def test_write_reproduces_the_committed_trees_in_a_throwaway_checkout(
    tmp_path: Path,
) -> None:
    """`write()` over an edited checkout puts every tree back to the render."""
    root = _tmp_repo(tmp_path)
    trees = root / "config" / "tos_runtime"
    edited = trees / f"cp3-setup-d-stock-{_EXPERIMENT_A}" / "README.md"
    edited.write_text(
        edited.read_text(encoding="utf-8") + "\n손으로 쓴 줄\n", encoding="utf-8"
    )
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    written = rst.write(spec, committed_root=trees)
    assert sorted(written) == sorted(
        rst.tree_name(spec, tenant.symbol) for tenant in spec.tenants
    )
    assert _check_tmp_repo(root) == []


def test_an_ignored_tool_state_directory_in_the_base_tree_is_neither_read_nor_written(
    tmp_path: Path,
) -> None:
    """A host's `.omc/` inside the base tree: same verdict, same bytes, nothing copied."""
    root = _tmp_repo(tmp_path)
    trees = root / "config" / "tos_runtime"
    base = trees / f"cp3-setup-d-stock-{_PRIMARY_SYMBOL}"
    clean = rst.render_all(
        rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root), tmp_path / "clean"
    )
    _inject_tool_state(base)
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    dirty = rst.render_all(spec, tmp_path / "dirty")
    assert sorted(dirty) == sorted(clean)
    for name, tree in dirty.items():
        assert _tool_state_entries(tree) == [], name
        assert _files(tree) == _files(clean[name])
        for rel in _files(tree):
            assert (tree / rel).read_bytes() == (clean[name] / rel).read_bytes()
    assert _files(base) == _files(clean[base.name])
    assert _check_tmp_repo(root) == []


def test_write_leaves_an_ignored_tool_state_directory_where_it_stands(
    tmp_path: Path,
) -> None:
    """`--write` renders past the host's tool state — it neither copies nor deletes it."""
    root = _tmp_repo(tmp_path)
    trees = root / "config" / "tos_runtime"
    base = trees / f"cp3-setup-d-stock-{_PRIMARY_SYMBOL}"
    _inject_tool_state(base)
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    rst.write(spec, committed_root=trees)
    assert (base / ".omc" / "state" / "x.json").read_text(encoding="utf-8") == "{}\n"
    assert (base / ".omc" / "a" / "b.jsonl").is_file()
    assert (base / "__pycache__" / "x.pyc").is_file()
    for tree in sorted(trees.iterdir()):
        if tree.name == base.name:
            continue
        assert not (tree / ".omc" / "state" / "x.json").exists(), tree
        assert not (tree / ".omc" / "a" / "b.jsonl").exists(), tree
        assert not (tree / "__pycache__" / "x.pyc").exists(), tree
    assert _check_tmp_repo(root) == []


#: Unknown leaves the enumeration must still read: a plain one, a dot file at the tree root,
#: and the one that makes the dot case load-bearing — a dot-prefixed YAML under
#: ``strategies/``, which `Path.suffix` reports as ``.yaml`` and the runtime loader LOADS.
_UNKNOWN_LEAVES: tuple[str, ...] = (
    "extra.yaml",
    ".tool-state.json",
    "strategies/.extra.strategy.yaml",
)

_LEAF_IDS = ["non-dot", "root-dot-file", "dot-strategy"]


@pytest.mark.parametrize("relative", _UNKNOWN_LEAVES, ids=_LEAF_IDS)
def test_an_unknown_file_in_the_base_tree_is_rendered_and_reported(
    tmp_path: Path, relative: str
) -> None:
    """The enumeration skips tool-state DIRECTORIES only — every leaf is rendered and red."""
    # SAFETY: `strategies/.extra.strategy.yaml` has suffix `.yaml`, so
    # `tos_runtime.strategy.loader` loads it as a strategy and `_refuse_stray_files` lets it
    # through (measured on the other side of the firewall, in
    # `tos/runtime/tests/compose/test_tenant_tree_stock.py`). Skipping dot LEAVES here would
    # leave a live strategy in a committed tree that no render check and no file-set guard
    # ever reads.
    root = _tmp_repo(tmp_path)
    base = root / "config" / "tos_runtime" / f"cp3-setup-d-stock-{_PRIMARY_SYMBOL}"
    (base / relative).write_text("extra: true\n", encoding="utf-8")
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    for name, tree in rst.render_all(spec, tmp_path / "out").items():
        assert (tree / relative).is_file(), name
    problems = _check_tmp_repo(root)
    assert [
        problem
        for problem in problems
        if relative in problem and "rendered but not committed" in problem
    ], problems


@pytest.mark.parametrize("relative", _UNKNOWN_LEAVES, ids=_LEAF_IDS)
def test_an_unknown_file_committed_in_a_generated_tree_is_reported(
    tmp_path: Path, relative: str
) -> None:
    """The other direction: a leaf nobody rendered is `committed but not rendered`."""
    root = _tmp_repo(tmp_path)
    tree = root / "config" / "tos_runtime" / f"cp3-setup-d-stock-{_EXPERIMENT_A}"
    (tree / relative).write_text("extra: true\n", encoding="utf-8")
    problems = _check_tmp_repo(root)
    assert [
        problem
        for problem in problems
        if relative in problem and "committed but not rendered" in problem
    ], problems


def test_a_dot_file_in_a_layer_is_rendered_like_any_other_layer_file(
    tmp_path: Path,
) -> None:
    """A layer's dot leaf is not dropped either — it lands in that role's tree and goes red."""
    root = _tmp_repo(tmp_path)
    layer = root / "config" / "tos_stock_tenants" / "layers" / "experiment-a"
    (layer / ".extra.yaml").write_text("extra: true\n", encoding="utf-8")
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    assert ".extra.yaml" in spec.layers["experiment-a"].files
    rendered = rst.render_all(spec, tmp_path / "out")
    assert (rendered[f"cp3-setup-d-stock-{_EXPERIMENT_A}"] / ".extra.yaml").is_file()
    assert not (
        rendered[f"cp3-setup-d-stock-{_PRIMARY_SYMBOL}"] / ".extra.yaml"
    ).exists()
    problems = _check_tmp_repo(root)
    assert [problem for problem in problems if ".extra.yaml" in problem], problems


def test_write_clears_a_dot_file_the_render_does_not_produce(tmp_path: Path) -> None:
    """A dot FILE in a target tree is ordinary content: `--write` clears it, `.omc/` stays."""
    root = _tmp_repo(tmp_path)
    trees = root / "config" / "tos_runtime"
    tree = trees / f"cp3-setup-d-stock-{_EXPERIMENT_A}"
    _inject_tool_state(tree)
    (tree / ".tool-state.json").write_text("{}\n", encoding="utf-8")
    (tree / "strategies" / ".extra.strategy.yaml").write_text(
        "x: 1\n", encoding="utf-8"
    )
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    rst.write(spec, committed_root=trees)
    assert not (tree / ".tool-state.json").exists()
    assert not (tree / "strategies" / ".extra.strategy.yaml").exists()
    assert (tree / ".omc" / "state" / "x.json").read_text(encoding="utf-8") == "{}\n"
    assert (tree / "__pycache__" / "x.pyc").is_file()
    assert _check_tmp_repo(root) == []


@pytest.mark.parametrize(
    "relative",
    [
        f"config/tos_runtime/cp3-setup-d-stock-{_PRIMARY_SYMBOL}/.smuggled.yaml",
        f"config/tos_runtime/cp3-setup-d-stock-{_PRIMARY_SYMBOL}"
        "/strategies/.smuggled.strategy.yaml",
        "config/tos_stock_tenants/layers/experiment-a/.smuggled.yaml",
    ],
    ids=["base-tree-root", "base-tree-strategies", "layer"],
)
def test_a_symlinked_dot_file_in_the_base_tree_or_a_layer_is_refused(
    tmp_path: Path, relative: str
) -> None:
    """The refusal skips tool-state DIRECTORIES only, so it still reaches a dot LEAF."""
    # SAFETY: a dot leaf is READ like any other file, so a link named
    # `.smuggled.strategy.yaml` under `strategies/` would be read through into every
    # committed tree AND then loaded by the runtime as a strategy.
    root = _tmp_repo(tmp_path)
    outside = tmp_path / "outside.yaml"
    outside.write_text("smuggled: true\n", encoding="utf-8")
    (root / relative).symlink_to(outside)
    with pytest.raises(rst.RenderError, match="symlink"):
        rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)


def test_a_symlink_inside_an_ignored_tool_state_directory_is_not_refused(
    tmp_path: Path,
) -> None:
    """The symlink refusal reaches exactly what the render reads, and `.omc/` is not read."""
    # SAFETY: the refusal and the enumeration share one predicate on purpose — a link under a
    # path the render never opens cannot smuggle content in, and widening one alone would
    # either refuse every host carrying tool state or read through a link inside it.
    root = _tmp_repo(tmp_path)
    base = root / "config" / "tos_runtime" / f"cp3-setup-d-stock-{_PRIMARY_SYMBOL}"
    outside = tmp_path / "outside.yaml"
    outside.write_text("smuggled: true\n", encoding="utf-8")
    (base / ".omc").mkdir(exist_ok=True)
    (base / ".omc" / "link.yaml").symlink_to(outside)
    assert _check_tmp_repo(root) == []


def test_rendering_over_the_base_tree_itself_is_refused(tmp_path: Path) -> None:
    """Writing into the base tree would delete the source this render reads."""
    # SAFETY: `write()` stages in a temp directory and swaps; rendering straight into
    # `config/tos_runtime` would rmtree the canary's committed tree — which IS the base —
    # and then render the remaining tenants from the hole it left.
    root = _tmp_repo(tmp_path)
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    with pytest.raises(rst.RenderError, match="over the base tree itself"):
        rst.render_all(spec, root / "config" / "tos_runtime")
    assert _check_tmp_repo(root) == []


def test_rendering_into_a_directory_inside_the_base_tree_is_refused(
    tmp_path: Path,
) -> None:
    """Not only `--out <the base tree>`: anything BENEATH it is the same hole."""
    root = _tmp_repo(tmp_path)
    spec = rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)
    inside = root / "config/tos_runtime/cp3-setup-d-stock-005930" / "out"
    with pytest.raises(rst.RenderError, match="inside the base tree"):
        rst.render_all(spec, inside)
    assert _check_tmp_repo(root) == []


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ('  - {symbol: "000660", name: "중복", role: "canary"}\n', "declared twice"),
        ('  - {symbol: "00066", name: "다섯자리", role: "canary"}\n', "six digits"),
        (
            '  - {symbol: "123456", name: "역할없음", role: "experiment-c"}\n',
            "role refused",
        ),
    ],
)
def test_a_malformed_list_line_is_refused(tmp_path: Path, line: str, why: str) -> None:
    with pytest.raises(rst.RenderError, match=why):
        rst.load_tenants(_list_plus(tmp_path, line))


def test_an_unknown_key_on_a_list_line_is_refused(tmp_path: Path) -> None:
    """A misspelled `layers` would otherwise be silently ignored."""
    line = (
        f'  - {{symbol: "{_FOURTH_SYMBOL}", name: "{_FOURTH_NAME}", '
        'role: "canary", layer: ["tenant-000270"]}\n'
    )
    with pytest.raises(rst.RenderError, match="unknown key"):
        rst.load_tenants(_list_plus(tmp_path, line))


@pytest.mark.parametrize(
    "bad", ['따"옴표', "백\\슬래시", "줄\n바꿈", "제어\x01문자"], ids=range(4)
)
def test_a_tenant_name_that_would_break_a_quoted_yaml_string_is_refused(
    tmp_path: Path, bad: str
) -> None:
    """A name is substituted into DOUBLE-QUOTED YAML strings, so its character set is closed."""
    # SAFETY: `layers/derived/LAYER.yaml::approved-by` carries `{{SYMBOL_NAME}}` inside a
    # double-quoted scalar. A quote or a backslash there ends or re-escapes the string and a
    # newline breaks the document: the render would commit an approval line that parses to
    # something else, or a venue policy that no longer loads at all.
    line = (
        f'  - {{symbol: "{_FOURTH_SYMBOL}", '
        f"name: {json.dumps(bad, ensure_ascii=False)}, "
        'role: "canary"}\n'
    )
    with pytest.raises(rst.RenderError, match="name refused"):
        rst.load_tenants(_list_plus(tmp_path, line))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            '  tree: "config/tos_runtime/cp3-setup-d-stock-005930"',
            '  tree: "config/../../tos_runtime/cp3-setup-d-stock-005930"',
        ),
        (
            'layers_root: "config/tos_stock_tenants/layers"',
            'layers_root: "../layers"',
        ),
        (
            '    layers: ["derived", "experiment-b"]',
            '    layers: ["derived", "../../tos_runtime"]',
        ),
        (
            '    strategy_file: "strategies/rsi_wr_reversion_long.strategy.yaml"',
            '    strategy_file: "../../../etc/passwd"',
        ),
    ],
    ids=["base.tree", "layers_root", "layer-name", "role.strategy_file"],
)
def test_a_declared_path_that_escapes_its_root_is_refused(
    tmp_path: Path, old: str, new: str
) -> None:
    """Every path in the list is DATA — a `../` one would read and write outside the checkout."""
    with pytest.raises(rst.RenderError, match="resolves outside"):
        rst.load_tenants(_list_with(tmp_path, replace=(old, new)))


def test_a_patch_file_that_escapes_the_tree_is_refused(tmp_path: Path) -> None:
    """`patch.file` is joined onto the rendered tree, so it is bounded the same way."""
    root = _tmp_repo(tmp_path)
    manifest = root / "config/tos_stock_tenants/layers/experiment-b/LAYER.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + '  - file: "../../../escape.yaml"\n'
        '    key: "escape"\n'
        '    anchor: "x"\n'
        '    replacement: "y"\n',
        encoding="utf-8",
    )
    with pytest.raises(rst.RenderError, match="resolves outside"):
        rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)


@pytest.mark.parametrize(
    "relative",
    [
        "config/tos_runtime/cp3-setup-d-stock-005930/smuggled.yaml",
        "config/tos_stock_tenants/layers/experiment-a/smuggled.yaml",
    ],
    ids=["base-tree", "layer"],
)
def test_a_symlink_in_the_base_tree_or_a_layer_is_refused(
    tmp_path: Path, relative: str
) -> None:
    """A link passes `is_file()`, so without this it would be READ THROUGH."""
    # SAFETY: `_relative_files` admits a symlink as an ordinary file and every containment
    # check sees only the link's own path, so a link in the base tree or a layer copies
    # content from outside the checkout into a committed tenant tree.
    root = _tmp_repo(tmp_path)
    outside = tmp_path / "outside.yaml"
    outside.write_text("smuggled: true\n", encoding="utf-8")
    (root / relative).symlink_to(outside)
    with pytest.raises(rst.RenderError, match="symlink"):
        rst.load_tenants(root / rst.DEFAULT_LIST, repo_root=root)


# ---------------------------------------------------------------------------
# A fourth symbol is one list line
# ---------------------------------------------------------------------------


class _Fourth(NamedTuple):
    """One rendered fourth tenant beside the trees it is classified against."""

    spec: rst.StockTenants
    tree: Path
    #: The shipped tenant of the same ROLE, rendered from the same list.
    sibling: Path
    #: The rendered canary — the base tree every difference is measured from.
    base: Path
    sibling_symbol: str
    sibling_name: str
    strategy_file: str
    position_context: bool
    #: Relative paths the SIBLING's own per-tenant layers write. The one thing a new symbol
    #: of the same role does not inherit, by construction.
    per_tenant: frozenset[str]


def _per_tenant_files(spec: rst.StockTenants, symbol: str) -> frozenset[str]:
    """Every file the tenant's OWN layers (not its role's) overwrite or patch."""
    tenant = next(item for item in spec.tenants if item.symbol == symbol)
    touched: set[str] = set()
    for name in tenant.layers:
        layer = spec.layers[name]
        touched.update(layer.files)
        touched.update(patch.file for patch in layer.patches)
    return frozenset(touched)


@pytest.fixture(params=_FOURTH_CASES, ids=[case[0] for case in _FOURTH_CASES])
def fourth(request: pytest.FixtureRequest, tmp_path: Path) -> _Fourth:
    """One extra LINE appended to the shipped list, rendered into ``tmp_path``."""
    role, sibling_symbol, sibling_name, strategy_file, position_context = request.param
    listing = _list_plus(
        tmp_path,
        f'  - {{symbol: "{_FOURTH_SYMBOL}", name: "{_FOURTH_NAME}", role: "{role}"}}\n',
    )
    spec = rst.load_tenants(listing)
    rendered = rst.render_all(spec, tmp_path / "trees")
    return _Fourth(
        spec=spec,
        tree=rendered[f"cp3-setup-d-stock-{_FOURTH_SYMBOL}"],
        sibling=rendered[f"cp3-setup-d-stock-{sibling_symbol}"],
        base=rendered[f"cp3-setup-d-stock-{_PRIMARY_SYMBOL}"],
        sibling_symbol=sibling_symbol,
        sibling_name=sibling_name,
        strategy_file=strategy_file,
        position_context=position_context,
        per_tenant=_per_tenant_files(spec, sibling_symbol),
    )


def test_a_fourth_symbol_renders_the_whole_tree_from_one_line(fourth: _Fourth) -> None:
    """Same file set as its role sibling, and every file is that sibling's with the symbol
    moved — except the files that sibling's OWN per-tenant layer writes, which are the one
    thing a new symbol does not inherit. That is what "adding a symbol is one line" means.
    """
    assert _files(fourth.tree) == _files(fourth.sibling)
    for rel in _files(fourth.tree):
        want = (
            (fourth.sibling / rel)
            .read_text(encoding="utf-8")
            .replace(fourth.sibling_symbol, _FOURTH_SYMBOL)
            .replace(fourth.sibling_name, _FOURTH_NAME)
        )
        got = (fourth.tree / rel).read_text(encoding="utf-8")
        if rel in fourth.per_tenant:
            assert got != want, f"{rel}: declared per-tenant but inherited anyway"
            continue
        assert got == want, rel
    assert (fourth.tree / "strategies" / fourth.strategy_file).is_file()


def test_a_fourth_symbol_differs_from_the_base_exactly_where_its_role_sibling_does(
    fourth: _Fourth,
) -> None:
    """The per-file difference classification the sibling suite declares BY ROLE, re-derived.

    `tos/runtime/tests/compose/test_tenant_tree_stock_siblings.py` declares, per ROLE, which
    files may differ from the 005930 tree and in which YAML key paths. Neither suite can
    import the other: that one imports `tos`, which this battery may not (module docstring),
    and it may not import this renderer, which is not on the tos import firewall's allowlist.
    So the equivalence is MEASURED here instead — a fourth tenant of a role differs from the
    base tree in exactly the same files, and in exactly the same YAML key paths, as the
    shipped tenant of that role. One role row therefore covers both, and the fourth symbol
    needs no row of its own. A per-tenant layer that moved a YAML VALUE (rather than a
    comment, which is all they do today) would land here, where it belongs: that tenant
    would then need its own row over there.
    """
    assert _files(fourth.tree) == _files(fourth.sibling)
    for rel in _files(fourth.tree):
        base = fourth.base / rel
        if not base.is_file():  # a file only this role ships
            continue
        assert ((fourth.tree / rel).read_bytes() == base.read_bytes()) == (
            (fourth.sibling / rel).read_bytes() == base.read_bytes()
        ), f"{rel}: byte-copy-of-the-base classification differs from the role sibling's"
        if not rel.endswith(".yaml"):
            continue
        assert _differing_leaf_paths(fourth.tree / rel, base) == _differing_leaf_paths(
            fourth.sibling / rel, base
        ), f"{rel}: differing key paths are not the role sibling's"


def test_a_fourth_symbol_changes_no_other_tree(fourth: _Fourth) -> None:
    """The list line is additive: the three shipped trees render byte-identically beside it."""
    assert rst.check(fourth.spec, committed_root=_CONFIG_ROOT) == [
        f"cp3-setup-d-stock-{_FOURTH_SYMBOL}: declared but not committed — run --write"
    ]


def test_a_fourth_symbols_tree_loads_through_the_real_loaders(
    fourth: _Fourth, tmp_path: Path
) -> None:
    """The generated tree, coordinate-rendered, through the deployment's own loaders.

    Two reads, both in a subprocess: ``print-policy-digests`` loads the five governed policy
    documents (so the generated policy ids, scopes and field declarations are the loaders'
    verdict, not this test's), and the strategy/bindings/position-context path is the boot
    check that a role's knobs and its rules agree.
    """
    filled = tmp_path / "filled"
    shutil.copytree(fourth.tree, filled)
    rpc.apply_rules(
        filled,
        rpc._slot_rules(
            rpc.load_manifest(fourth.tree),
            account=_FAKE_ACCOUNT,
            instrument=_FOURTH_SYMBOL,
            revision="0" * 40,
            direction="LONG",
            journal_path=tmp_path / "journal.jsonl",
            band_journal_path=tmp_path / "band.jsonl",
            broker_profile_instance_path=rpc.resolve_broker_profile_instance_path(
                _CONFIG_ROOT / f"cp3-setup-d-stock-{_PRIMARY_SYMBOL}"
            ),
        ),
    )

    digests = _runtime(
        ["-c", _CLI_BOOTSTRAP, "print-policy-digests", "--config-dir", str(filled)]
    )
    assert digests.returncode == 0, digests.stderr
    printed = {line.split()[0] for line in digests.stdout.splitlines() if line.strip()}
    assert set(rpc.MANDATORY_POLICY_KINDS) <= printed, digests.stdout
    assert f"cp3-setup-d-stock-{_FOURTH_SYMBOL}" in digests.stdout

    loaded = _runtime(["-c", _LOAD_TREE, str(filled)])
    assert loaded.returncode == 0, loaded.stderr
    assert loaded.stdout.strip() == (
        f"strategies {fourth.strategy_file} "
        f"position_context {fourth.position_context}"
    )
