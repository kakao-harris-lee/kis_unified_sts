"""`tools/tos_merge_main.py` — merge main, re-derive the pins, carry the review."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL = _REPO_ROOT / "tools" / "tos_merge_main.py"
_TREES = ("paper", "cp3-setup-d-long", "cp3-setup-d-short")
_BRANCH = "feature/branch"
_PIN_REL = "config/tos_runtime/paper/release.yaml"

_STUB_SIZE_BUDGET = """#!/usr/bin/env python3
\"\"\"Test stub of tools/tos_size_budget.py — the real one needs the kernel tree.\"\"\"

import sys

sys.exit(0 if "--check" in sys.argv[1:] else 2)
"""


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class World:
    """An origin and a clone sitting on a PR branch, both measurable by the tool."""

    def __init__(
        self,
        tmp: Path,
        digest_world: Callable[..., None],
        redigest: Callable[[Path], None],
    ) -> None:
        self.redigest = redigest
        seed = tmp / "seed"
        digest_world(seed, trees=_TREES)
        _write(seed / "tools/tos_size_budget.py", _STUB_SIZE_BUDGET)
        _write(seed / "docs/shared.md", "one\ntwo\nthree\n")
        _git("init", "-q", "-b", "main", cwd=seed)
        _git("add", "-A", cwd=seed)
        _git("commit", "-q", "-m", "seed", cwd=seed)
        self.origin = tmp / "origin.git"
        _git("clone", "-q", "--bare", str(seed), str(self.origin), cwd=tmp)
        self.repo = tmp / "repo"
        _git("clone", "-q", str(self.origin), str(self.repo), cwd=tmp)
        _git("config", "user.name", "t", cwd=self.repo)
        _git("config", "user.email", "t@t", cwd=self.repo)
        _git("switch", "-q", "-c", _BRANCH, cwd=self.repo)
        # A second clone is where `origin/main` is moved from: the branch's own
        # checkout must learn about it the way the tool does, by fetching.
        self.upstream = tmp / "upstream"
        _git("clone", "-q", str(self.origin), str(self.upstream), cwd=tmp)
        _git("config", "user.name", "t", cwd=self.upstream)
        _git("config", "user.email", "t@t", cwd=self.upstream)

    def sha(self, ref: str = "HEAD", *, repo: Path | None = None) -> str:
        return _git("rev-parse", ref, cwd=repo or self.repo).strip()

    def commit_on_main(self, rel: str, text: str, *, rederive: bool) -> None:
        _write(self.upstream / rel, text)
        if rederive:
            self.redigest(self.upstream)
        _git("add", "-A", cwd=self.upstream)
        _git("commit", "-q", "-m", f"main: {rel}", cwd=self.upstream)
        _git("push", "-q", "origin", "main", cwd=self.upstream)

    def commit_on_branch(self, rel: str, text: str, *, rederive: bool) -> None:
        _write(self.repo / rel, text)
        if rederive:
            self.redigest(self.repo)
        _git("add", "-A", cwd=self.repo)
        _git("commit", "-q", "-m", f"branch: {rel}", cwd=self.repo)

    def merge_main(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(_TOOL), "--repo-root", str(self.repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def pins_are_current(self) -> bool:
        return (
            subprocess.run(
                [sys.executable, str(self.repo / "tools/tos_redigest.py"), "--check"],
                cwd=self.repo,
                capture_output=True,
                text=True,
                check=False,
            ).returncode
            == 0
        )


@pytest.fixture
def world(
    tmp_path: Path,
    digest_world: Callable[..., None],
    redigest: Callable[[Path], None],
) -> World:
    return World(tmp_path, digest_world, redigest)


def test_a_clean_merge_rederives_the_pins_main_made_stale(world: World) -> None:
    """The branch forgot `--write`; main then moved the runtime. No line conflicts,

    and the six pins are stale all the same — the case a conflict never announces.
    """
    world.commit_on_branch("tos/src/tos/__init__.py", "BRANCH = 1\n", rederive=False)
    old_head = world.sha()
    world.commit_on_main(
        "tos/runtime/src/tos_runtime/__init__.py", "MAIN = 1\n", rederive=True
    )
    assert not world.pins_are_current()

    done = world.merge_main()

    assert done.returncode == 0, done.stdout + done.stderr
    assert world.pins_are_current()
    assert _git("rev-list", "--count", "HEAD", cwd=world.repo).strip() == "4"
    assert world.sha("HEAD^1") == old_head
    assert world.sha("HEAD^2") == world.sha("origin/main")
    assert "equal" in done.stdout


def test_a_conflict_in_the_pins_alone_is_resolved_and_committed(world: World) -> None:
    """Both sides re-derived, so both rewrote that one line — the daily chore."""
    world.commit_on_branch("tos/src/tos/__init__.py", "BRANCH = 1\n", rederive=True)
    old_head = world.sha()
    world.commit_on_main(
        "tos/runtime/src/tos_runtime/__init__.py", "MAIN = 1\n", rederive=True
    )
    assert world.sha(f"HEAD:{_PIN_REL}", repo=world.upstream) != world.sha(
        f"HEAD:{_PIN_REL}"
    )

    done = world.merge_main()

    assert done.returncode == 0, done.stdout + done.stderr
    assert world.pins_are_current()
    assert world.sha("HEAD^1") == old_head
    assert not _git("status", "--porcelain", cwd=world.repo).strip()
    assert "equal" in done.stdout


def test_a_conflict_outside_the_pins_aborts_and_leaves_the_branch_alone(
    world: World,
) -> None:
    """Fail-closed: a content conflict is the reviewer's business, not a script's."""
    world.commit_on_branch("docs/shared.md", "one\nbranch\nthree\n", rederive=False)
    old_head = world.sha()
    world.commit_on_main("docs/shared.md", "one\nmain\nthree\n", rederive=False)

    refused = world.merge_main()

    assert refused.returncode != 0
    assert "docs/shared.md" in refused.stderr
    assert world.sha() == old_head
    assert not _git("status", "--porcelain", cwd=world.repo).strip()
    assert not (world.repo / ".git/MERGE_HEAD").exists()


@pytest.mark.parametrize("where", ["dirty", "main", "detached"])
def test_the_command_refuses_a_tree_it_must_not_commit_on(
    world: World, where: str
) -> None:
    world.commit_on_branch("tos/src/tos/__init__.py", "BRANCH = 1\n", rederive=False)
    old_head = world.sha()
    if where == "dirty":
        (world.repo / "docs/shared.md").write_text("edited\n", encoding="utf-8")
    else:
        _git(
            "switch",
            "-q",
            "--detach" if where == "detached" else "main",
            cwd=world.repo,
        )
    world.commit_on_main(
        "tos/runtime/src/tos_runtime/__init__.py", "MAIN = 1\n", rederive=True
    )

    refused = world.merge_main()

    assert refused.returncode == 2, refused.stdout + refused.stderr
    assert world.sha(_BRANCH) == old_head
