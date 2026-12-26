"""연구용 tenant 트리를 출하 트리에서 렌더하고, 커밋본이 그 렌더와 같은지 검사한다.

`config/tos_research_tenants/TREES.yaml` 가 «어느 출하 트리를, 무엇만 다르게» 를 선언한다.
"""

from __future__ import annotations

import argparse
import difflib
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:  # direct-script invocation and test imports alike
    sys.path.insert(0, str(_SCRIPT_DIR))

from render_paper_config import (  # noqa: E402
    RenderError,
    is_host_tool_state,
    is_host_tool_state_dir,
)

DEFAULT_LIST = "config/tos_research_tenants/TREES.yaml"

RENDER_MANIFEST_NAME = "RENDER.yaml"

__all__ = [
    "DEFAULT_LIST",
    "RENDER_MANIFEST_NAME",
    "Edit",
    "Overlay",
    "RenderError",
    "ResearchTree",
    "ResearchTrees",
    "apply_edits",
    "base_tree",
    "check",
    # Re-exported from `render_paper_config`, where the predicate lives so both renderers run
    # the SAME one (#1209). `tests/tools/test_tos_research_tenant_render.py` reads them here.
    "is_host_tool_state",
    "is_host_tool_state_dir",
    "load_trees",
    "main",
    "relative_files",
    "render_all",
    "render_tree",
    "write",
]


class Overlay(BaseModel):
    """The one file the research copy adds to, and what it appends."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str = Field(min_length=1)
    append: str = Field(min_length=1)


class Edit(BaseModel):
    """One exact block a copy replaces — lines, so no block-scalar indentation to guess."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str = Field(min_length=1)
    find: tuple[str, ...] = Field(min_length=1)
    into: tuple[str, ...] = ()


class ResearchTree(BaseModel):
    """One research copy — its name, the shipped tree it is copied from, its edits."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^cp3-research-[a-z0-9-]+$")
    base: str = Field(min_length=1)
    edits: tuple[Edit, ...] = ()


class ResearchTrees(BaseModel):
    """``TREES.yaml`` — the whole declaration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_: Literal["tos-research-tenants/1"] = Field(alias="schema")
    omit: tuple[str, ...]
    overlay: Overlay
    trees: tuple[ResearchTree, ...] = Field(min_length=1)


def load_trees(path: Path, *, repo_root: Path = _REPO_ROOT) -> ResearchTrees:
    """Read and validate the declaration; every base tree must be a shipped tree."""
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RenderError(f"{path}: {exc}") from exc
    try:
        spec = ResearchTrees.model_validate(raw)
    except ValidationError as exc:
        raise RenderError(f"{path}: {exc}") from exc
    names = [tree.name for tree in spec.trees]
    if len(set(names)) != len(names):
        raise RenderError(f"{path}: a tree name is declared twice — {sorted(names)}")
    for tree in spec.trees:
        base = base_tree(spec, tree, repo_root=repo_root)
        if not base.is_dir():
            raise RenderError(f"{tree.name}: base tree not found: {base}")
        if not (base / spec.overlay.file).is_file():
            raise RenderError(
                f"{tree.name}: {base / spec.overlay.file} is not a file — the overlay has "
                "nothing to append to"
            )
        for edit in tree.edits:
            if edit.file in spec.omit or not (base / edit.file).is_file():
                raise RenderError(
                    f"{tree.name}: {base / edit.file} is not a copied file — an edit has "
                    "nothing to change"
                )
    return spec


def base_tree(
    spec: ResearchTrees, tree: ResearchTree, *, repo_root: Path = _REPO_ROOT
) -> Path:
    """The shipped tree ``tree`` is copied from, refused if it escapes the checkout."""
    resolved = (repo_root / tree.base).resolve()
    # SAFETY: `base` is data from the declaration — `../../..` would copy a directory outside
    # the checkout into a committed tree, and the render would publish whatever is there.
    if not resolved.is_relative_to(repo_root.resolve()):
        raise RenderError(f"{tree.name}: base escapes the checkout: {tree.base}")
    if resolved.is_relative_to((repo_root / Path(DEFAULT_LIST).parent).resolve()):
        raise RenderError(
            f"{tree.name}: base is itself a research tree ({tree.base}) — a copy of a copy "
            "stops tracking the shipped tree"
        )
    return resolved


def relative_files(root: Path) -> tuple[str, ...]:
    """Every tenant-content file of *root*, root-relative. Host tool state is not content."""
    return tuple(
        sorted(
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file() and not is_host_tool_state(path.relative_to(root))
        )
    )


def rename_in_manifest(out: Path, *, base_name: str, name: str) -> None:
    """Rewrite ``RENDER.yaml::tree_id`` from the shipped tree's name to this copy's name.

    # SAFETY: a line edit, not a YAML round-trip, so every comment and byte beside it stays.
    # The copy must name ITSELF: `tree_id` is what the replay prints and what
    # `tools/tos_cp3/inspect_session.py` joins the tenant's leaf-store directory from, so a
    # copy that keeps the shipped id reports research numbers under the shipped tenant's name
    # and points at the shipped tenant's leaf path (#1512).
    """
    manifest = out / RENDER_MANIFEST_NAME
    text = manifest.read_text(encoding="utf-8")
    line = f'tree_id: "{base_name}"'
    if text.count(line) != 1:
        raise RenderError(
            f"{name}: {RENDER_MANIFEST_NAME} holds {text.count(line)} {line!r} lines, "
            "expected exactly 1 — the render cannot tell which one names the tree"
        )
    manifest.write_text(text.replace(line, f'tree_id: "{name}"', 1), encoding="utf-8")


def render_tree(
    spec: ResearchTrees, tree: ResearchTree, out_root: Path, *, repo_root: Path
) -> Path:
    """Copy one shipped tree, drop the omitted files, rename it, append the overlay."""
    base = base_tree(spec, tree, repo_root=repo_root)
    out = out_root / tree.name
    content = relative_files(base)
    absent = sorted(set(spec.omit) - set(content))
    if absent:
        # SAFETY: an omit entry that matches nothing is a typo that silently SHIPS the file it
        # was meant to drop — `release.yaml` carrying a pin the copy cannot keep current.
        raise RenderError(f"{tree.name}: declared omit {absent} is not in {base}")
    for relative in content:
        if relative in spec.omit:
            continue
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(base / relative, target)
    rename_in_manifest(out, base_name=base.name, name=tree.name)
    target = out / spec.overlay.file
    before = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    added = yaml.safe_load(spec.overlay.append) or {}
    overlapping = sorted(set(before) & set(added))
    if overlapping:
        # SAFETY: appending a key the base file already declares leaves the same key twice in
        # one document — YAML keeps one of them silently, so the research copy would run on a
        # value nobody chose, or on the shipped tree's value while claiming the overlay's.
        raise RenderError(
            f"{tree.name}: {spec.overlay.file} already declares {overlapping} — the overlay "
            "would appear twice in one document"
        )
    text = target.read_text(encoding="utf-8").rstrip("\n")
    target.write_text(
        f"{text}\n\n{spec.overlay.append.strip(chr(10))}\n", encoding="utf-8"
    )
    rendered = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    missing = sorted(key for key in added if key not in rendered)
    if missing:
        raise RenderError(
            f"{tree.name}: {spec.overlay.file} lost {missing} in the render"
        )
    apply_edits(out, tree)
    return out


def apply_edits(out: Path, tree: ResearchTree) -> None:
    """Replace each declared block exactly once, so the copy keeps tracking its base.

    # SAFETY: the block must appear EXACTLY once. A copy that silently renders without its
    # edit is a baseline tree still carrying the filters it exists to drop, and the round
    # trips it counts would be the declared tree's. When the shipped rule moves, the anchor
    # stops matching and the render refuses instead of publishing a stale difference.
    """
    for edit in tree.edits:
        target = out / edit.file
        text = target.read_text(encoding="utf-8")
        find = "\n".join(edit.find) + "\n"
        found = text.count(find)
        if found != 1:
            raise RenderError(
                f"{tree.name}: {edit.file} holds the declared block {found} times, "
                "expected exactly 1 — re-derive the edit from the shipped file"
            )
        into = "\n".join(edit.into) + "\n" if edit.into else ""
        target.write_text(text.replace(find, into, 1), encoding="utf-8")


def render_all(
    spec: ResearchTrees, out_root: Path, *, repo_root: Path = _REPO_ROOT
) -> dict[str, Path]:
    return {
        tree.name: render_tree(spec, tree, out_root, repo_root=repo_root)
        for tree in spec.trees
    }


def write(
    spec: ResearchTrees, *, committed_root: Path, repo_root: Path = _REPO_ROOT
) -> dict[str, Path]:
    """Render into a staging directory, then replace the committed trees."""
    written: dict[str, Path] = {}
    with tempfile.TemporaryDirectory(prefix="tos-research-tenants-") as temp:
        rendered = render_all(spec, Path(temp), repo_root=repo_root)
        for name, source in rendered.items():
            target = committed_root / name
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target)
            written[name] = target
    return written


def check(
    spec: ResearchTrees, *, committed_root: Path, repo_root: Path = _REPO_ROOT
) -> list[str]:
    """Problems between the render and the committed trees — empty means equal."""
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="tos-research-tenants-") as temp:
        try:
            rendered = render_all(spec, Path(temp), repo_root=repo_root)
        except RenderError as exc:
            return [str(exc)]
        committed = {
            path.name
            for path in sorted(committed_root.glob("cp3-research-*"))
            if path.is_dir()
        }
        for extra in sorted(committed - set(rendered)):
            problems.append(
                f"{extra}: a committed tree the list does not declare — add its line to "
                f"{DEFAULT_LIST} (or delete the tree)"
            )
        for name, source in rendered.items():
            target = committed_root / name
            if not target.is_dir():
                problems.append(f"{name}: declared but not committed — run --write")
                continue
            problems.extend(_diff_tree(name, source, target))
    return problems


def _diff_tree(name: str, rendered: Path, committed: Path) -> list[str]:
    want = set(relative_files(rendered))
    have = set(relative_files(committed))
    problems = [
        f"{name}/{rel}: rendered but not committed" for rel in sorted(want - have)
    ]
    problems += [
        f"{name}/{rel}: committed but not rendered" for rel in sorted(have - want)
    ]
    for rel in sorted(want & have):
        left = (rendered / rel).read_text(encoding="utf-8")
        right = (committed / rel).read_text(encoding="utf-8")
        if left == right:
            continue
        hunk = "".join(
            list(
                difflib.unified_diff(
                    left.splitlines(keepends=True),
                    right.splitlines(keepends=True),
                    fromfile=f"rendered/{rel}",
                    tofile=f"committed/{rel}",
                    n=0,
                )
            )[:12]
        )
        problems.append(f"{name}/{rel}: committed bytes differ from the render\n{hunk}")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__ and __doc__.splitlines()[0])
    parser.add_argument("--trees", type=Path, default=_REPO_ROOT / DEFAULT_LIST)
    parser.add_argument("--repo-root", type=Path, default=_REPO_ROOT)
    parser.add_argument(
        "--write",
        action="store_true",
        help="write the rendered trees over the committed ones (default: check only)",
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="render into this directory instead"
    )
    args = parser.parse_args(argv)

    try:
        spec = load_trees(args.trees, repo_root=args.repo_root)
        if args.out is not None:
            for name in sorted(render_all(spec, args.out, repo_root=args.repo_root)):
                print(f"rendered {args.out / name}")
            return 0
        committed_root = args.trees.parent
        if args.write:
            for name in sorted(
                write(spec, committed_root=committed_root, repo_root=args.repo_root)
            ):
                print(f"wrote {committed_root / name}")
            return 0
        problems = check(spec, committed_root=committed_root, repo_root=args.repo_root)
    except RenderError as exc:
        print(f"render-research-tenant-trees: refused — {exc}", file=sys.stderr)
        return 1
    if problems:
        print("render-research-tenant-trees: the committed trees are NOT the render:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(
        f"render-research-tenant-trees: {len(spec.trees)} committed research tenant tree(s) "
        "are byte-identical to the render"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
