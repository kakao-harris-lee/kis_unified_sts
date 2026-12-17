#!/usr/bin/env python3
"""Merge ``origin/main`` into a PR branch and re-derive the digest pins — one command.

``config/tos_runtime/*/release.yaml``'s ``expected_code_digest`` folds the ``tos`` and
``tos_runtime`` ``*.py`` bytes, so two PRs touching those roots always conflict on that
one line. This does what the coordinator does by hand: merge, resolve only those lines,
re-derive, run both gate checks, commit, and show that the reviewed content did not move
(``git patch-id --verbatim`` — the default patch-id ignores whitespace, so a re-indent
would pass as "same content").

Either everything passed, or the branch is exactly as it was.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

MAIN_BRANCH = "main"
RELEASE_GLOB = "config/tos_runtime/*/release.yaml"

_CONTENT_PATHSPEC = (".", f":(exclude){RELEASE_GLOB}")
_EMPTY_DIFF = "<empty diff>"
_REDIGEST_MESSAGE = (
    "chore(tos): 코드 다이제스트 여섯을 다시 뽑는다 (tos_redigest --write)"
)


class MergeMainError(RuntimeError):
    """Something the command cannot do safely — fail closed, never half-finish."""


def _run(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, cwd=repo_root, capture_output=True, text=True, check=False
    )


def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(repo_root, "git", *args)


def _git_out(repo_root: Path, *args: str) -> str:
    proc = _git(repo_root, *args)
    if proc.returncode != 0:
        raise MergeMainError(
            f"`git {' '.join(args)}` exited {proc.returncode}: {proc.stderr.strip()}"
        )
    return proc.stdout.strip()


def _content_patch_id(repo_root: Path, base: str, head: str) -> str:
    """The ``--verbatim`` patch-id of everything between two revisions but the pins."""
    diff = _git(repo_root, "diff", base, head, "--", *_CONTENT_PATHSPEC)
    if diff.returncode != 0:
        raise MergeMainError(f"`git diff {base} {head}` failed: {diff.stderr.strip()}")
    if not diff.stdout:
        return _EMPTY_DIFF
    proc = subprocess.run(
        ["git", "patch-id", "--verbatim"],
        cwd=repo_root,
        input=diff.stdout,
        capture_output=True,
        text=True,
        check=False,
    )
    fields = proc.stdout.split()
    if proc.returncode != 0 or not fields:
        raise MergeMainError(
            f"`git patch-id --verbatim` answered nothing for {base}..{head} "
            f"(exit {proc.returncode}): {proc.stderr.strip()}"
        )
    return fields[0]


def _pin_paths(repo_root: Path) -> list[str]:
    return sorted(
        str(path.relative_to(repo_root)) for path in repo_root.glob(RELEASE_GLOB)
    )


def _restore(repo_root: Path, old_head: str) -> None:
    """Put the branch back where it started — the tree was verified clean first."""
    if _git(repo_root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
        _git(repo_root, "merge", "--abort")
        return
    _git(repo_root, "reset", "--hard", old_head)


def _checker(repo_root: Path, tool: str) -> subprocess.CompletedProcess[str]:
    """One gate check, from the branch's own tree — not this file's checkout."""
    return _run(repo_root, sys.executable, str(repo_root / "tools" / tool), "--check")


def _merge(repo_root: Path, main_ref: str, branch: str) -> int:
    """Merge without committing; resolve the pins, or abort and say what is left."""
    # --no-ff so a merge is always in progress afterwards: `git merge --abort` is then
    # the one way back, whatever the branch's position.
    merge = _git(repo_root, "merge", "--no-commit", "--no-ff", main_ref)
    unmerged = sorted(
        set(_git_out(repo_root, "diff", "--name-only", "--diff-filter=U").split("\n"))
        - {""}
    )
    outside = [path for path in unmerged if not fnmatch.fnmatch(path, RELEASE_GLOB)]
    if outside:
        _git(repo_root, "merge", "--abort")
        print(
            f"tos_merge_main: conflicts outside the digest pins — aborted, {branch} is "
            "exactly as it was. Resolve these by hand:",
            file=sys.stderr,
        )
        for path in outside:
            print(f"  {path}", file=sys.stderr)
        return 1
    if _git(repo_root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode != 0:
        raise MergeMainError(
            f"`git merge {main_ref}` exited {merge.returncode} leaving neither a "
            "conflict nor a merge in progress: "
            f"{merge.stderr.strip() or merge.stdout.strip()}"
        )
    if unmerged:
        # Either side will do: `tos_redigest.py --write` rewrites that line anyway.
        _git_out(repo_root, "checkout", "--ours", "--", *unmerged)
        print(f"tos_merge_main: resolved {len(unmerged)} digest pin conflict(s)")
    return 0


def _merge_main(repo_root: Path, *, remote: str, push: bool) -> int:
    branch = _git_out(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch == "HEAD":
        raise MergeMainError("detached HEAD — this command needs a PR branch")
    if branch == MAIN_BRANCH:
        raise MergeMainError(
            f"on {MAIN_BRANCH} — this merges {MAIN_BRANCH} INTO a PR branch and never "
            f"writes to {MAIN_BRANCH} itself"
        )
    dirty = _git_out(repo_root, "status", "--porcelain")
    if dirty:
        raise MergeMainError(
            "the working tree is not clean — commit first (never `git stash`: the "
            f"stash stack is shared with every other worktree):\n{dirty}"
        )

    old_head = _git_out(repo_root, "rev-parse", "HEAD")
    _git_out(repo_root, "fetch", remote)
    main_ref = f"{remote}/{MAIN_BRANCH}"
    merge_base = _git_out(repo_root, "merge-base", "HEAD", main_ref)
    reviewed = _content_patch_id(repo_root, merge_base, old_head)

    if merge_base == _git_out(repo_root, "rev-parse", main_ref):
        print(f"tos_merge_main: {main_ref} is already in {branch} — nothing to merge")
        merging = False
    else:
        rc = _merge(repo_root, main_ref, branch)
        if rc != 0:
            return rc
        merging = True

    # A clean merge leaves the six lines stale whenever main moved the kernel or the
    # runtime: there is no textual conflict, and the pins are still the branch's.
    write = _run(
        repo_root, sys.executable, str(repo_root / "tools/tos_redigest.py"), "--write"
    )
    print(write.stdout, end="")
    if write.returncode != 0:
        _restore(repo_root, old_head)
        print(f"tos_merge_main: re-derivation failed — {write.stderr}", file=sys.stderr)
        return 1
    _git_out(repo_root, "add", "--", *_pin_paths(repo_root))

    for tool in ("tos_redigest.py", "tos_size_budget.py"):
        check = _checker(repo_root, tool)
        print(check.stdout, end="")
        if check.returncode != 0:
            _restore(repo_root, old_head)
            print(
                f"tos_merge_main: {tool} --check failed — nothing was committed and "
                f"{branch} is exactly as it was.\n{check.stderr}",
                file=sys.stderr,
            )
            return 1

    if merging:
        commit = _git(repo_root, "commit", "--no-edit")
    elif _git_out(repo_root, "diff", "--cached", "--name-only"):
        commit = _git(repo_root, "commit", "-m", _REDIGEST_MESSAGE)
    else:
        commit = None
        print("tos_merge_main: pins already current — nothing to commit")
    if commit is not None and commit.returncode != 0:
        _restore(repo_root, old_head)
        raise MergeMainError(f"`git commit` failed: {commit.stderr.strip()}")

    new_head = _git_out(repo_root, "rev-parse", "HEAD")
    carried = _content_patch_id(repo_root, main_ref, new_head)
    print(f"tos_merge_main: {old_head[:12]} -> {new_head[:12]}")
    print(f"  reviewed content ({merge_base[:12]}..{old_head[:12]}): {reviewed}")
    print(f"  carried content  ({main_ref}..{new_head[:12]}): {carried}")
    if reviewed != carried:
        print(
            "tos_merge_main: the non-digest content CHANGED — the merge is committed, "
            "but what the reviewer saw is not what the branch now carries. Read the "
            "diff before pushing.",
            file=sys.stderr,
        )
        return 1
    print("  equal — the reviewed content is unchanged")

    if push:
        pushed = _git(repo_root, "push", remote, branch)
        if pushed.returncode != 0:
            raise MergeMainError(f"`git push` failed: {pushed.stderr.strip()}")
        print(f"tos_merge_main: pushed {branch} to {remote}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tools/tos_merge_main.py",
        description=(
            "Merge origin/main into this PR branch, re-derive release.yaml's "
            "expected_code_digest, run the gate checks, and prove the reviewed "
            "content did not change."
        ),
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="push the branch when everything passed (never forced)",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="the PR branch's checkout (default: this one)",
    )
    parser.add_argument(
        "--remote", default="origin", help="remote holding main (default: origin)"
    )
    args = parser.parse_args(argv)
    try:
        return _merge_main(args.repo_root.resolve(), remote=args.remote, push=args.push)
    except (MergeMainError, OSError) as error:
        print(f"tos_merge_main: ERROR — {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
