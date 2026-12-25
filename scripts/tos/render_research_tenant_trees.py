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

DEFAULT_LIST = "config/tos_research_tenants/TREES.yaml"


class RenderError(RuntimeError):
    """The declaration, the base trees or the committed trees refuse the render."""


class Overlay(BaseModel):
    """The one file the research copy adds to, and what it appends."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str = Field(min_length=1)
    append: str = Field(min_length=1)


class ResearchTree(BaseModel):
    """One research copy — its name and the shipped tree it is copied from."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^cp3-research-[a-z0-9-]+$")
    base: str = Field(min_length=1)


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
    return tuple(
        sorted(
            str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()
        )
    )


def render_tree(
    spec: ResearchTrees, tree: ResearchTree, out_root: Path, *, repo_root: Path
) -> Path:
    """Copy one shipped tree, drop the omitted files, append the overlay."""
    base = base_tree(spec, tree, repo_root=repo_root)
    out = out_root / tree.name
    shutil.copytree(base, out)
    for name in spec.omit:
        (out / name).unlink(missing_ok=True)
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
    return out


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
