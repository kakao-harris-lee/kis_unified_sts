#!/usr/bin/env python3
"""Merge ``origin/main`` into a PR branch and re-derive the digest pins — one command."""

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
_PIN_FIELD = "expected_code_digest:"
_EMPTY_DIFF = "<empty diff>"
_REDIGEST_MESSAGE = "chore(tos): 코드 다이제스트를 다시 뽑는다 (tos_redigest --write)"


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


def _abort_merge(repo_root: Path, branch: str, reason: str, paths: list[str]) -> int:
    """Put the branch back and name what a person has to finish by hand."""
    _git(repo_root, "merge", "--abort")
    print(
        f"tos_merge_main: {reason} — aborted, {branch} is exactly as it was. "
        "Resolve these by hand:",
        file=sys.stderr,
    )
    for path in paths:
        print(f"  {path}", file=sys.stderr)
    return 1


def _pin_field_only(repo_root: Path, main_ref: str, path: str) -> bool:
    """True when the resolved pin differs from ``main_ref``'s in the digest line alone."""
    diff = _git_out(repo_root, "diff", main_ref, "--", path)
    # SAFETY: a `---` body line reads as `----`, so the file header goes by position and never by prefix -- a dropped YAML document marker would otherwise pass as a digest-line-only difference
    _, _, body = diff.partition("\n@@")
    return all(
        line[1:].startswith(_PIN_FIELD)
        for line in body.split("\n")
        if line.startswith(("+", "-"))
    )


def _merge(repo_root: Path, main_ref: str, branch: str) -> int:
    """Merge without committing; resolve the pins, or abort and say what is left."""
    # SAFETY: --no-ff keeps a merge in progress, so `--abort` can always put the branch back exactly as it was; a fast-forward would leave nothing to abort and a half-done chore on the branch
    merge = _git(repo_root, "merge", "--no-commit", "--no-ff", main_ref)
    unmerged = sorted(
        set(_git_out(repo_root, "diff", "--name-only", "--diff-filter=U").split("\n"))
        - {""}
    )
    outside = [path for path in unmerged if not fnmatch.fnmatch(path, RELEASE_GLOB)]
    if outside:
        return _abort_merge(
            repo_root, branch, "conflicts outside the digest pins", outside
        )
    if _git(repo_root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode != 0:
        raise MergeMainError(
            f"`git merge {main_ref}` exited {merge.returncode} leaving neither a "
            "conflict nor a merge in progress: "
            f"{merge.stderr.strip() or merge.stdout.strip()}"
        )
    if unmerged:
        taken = _git(repo_root, "checkout", "--ours", "--", *unmerged)
        if taken.returncode != 0:
            return _abort_merge(
                repo_root,
                branch,
                f"cannot take {branch}'s side of a conflicted digest pin "
                f"({taken.stderr.strip()})",
                unmerged,
            )
        # SAFETY: --ours takes the whole file, so a change main made to another field of that pin would be dropped without a trace -- the patch-id comparison excludes the pins and tos_redigest only reads the digest line
        lost = [
            path for path in unmerged if not _pin_field_only(repo_root, main_ref, path)
        ]
        if lost:
            return _abort_merge(
                repo_root,
                branch,
                f"{branch} and {main_ref} differ in a digest pin beyond its "
                f"{_PIN_FIELD} line",
                lost,
            )
        print(f"tos_merge_main: resolved {len(unmerged)} digest pin conflict(s)")
    return 0


def _merge_main(repo_root: Path, *, remote: str, push: bool) -> int:
    """Refuse a tree this must not commit on, then run the part that can be undone."""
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
    try:
        return _merge_and_carry(
            repo_root, branch=branch, old_head=old_head, remote=remote, push=push
        )
    except (MergeMainError, OSError, KeyboardInterrupt):
        # SAFETY: a failure or a Ctrl-C once the merge is under way would otherwise leave MERGE_HEAD and a half-merged tree on the branch for the next command to commit
        _restore(repo_root, old_head)
        raise


def _merge_and_carry(
    repo_root: Path, *, branch: str, old_head: str, remote: str, push: bool
) -> int:
    """Merge, re-derive the pins, check, commit, push — every exit puts the branch back."""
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
        raise MergeMainError(f"`git commit` failed: {commit.stderr.strip()}")

    new_head = _git_out(repo_root, "rev-parse", "HEAD")
    carried = _content_patch_id(repo_root, main_ref, new_head)
    print(f"tos_merge_main: {old_head[:12]} -> {new_head[:12]}")
    print(f"  reviewed content ({merge_base[:12]}..{old_head[:12]}): {reviewed}")
    print(f"  carried content  ({main_ref}..{new_head[:12]}): {carried}")
    if reviewed != carried:
        _restore(repo_root, old_head)
        print(
            "tos_merge_main: the non-digest content CHANGED — what the reviewer saw is "
            f"not what the merge carries, so {branch} was put back to {old_head[:12]}. "
            f"Read {new_head[:12]} (still in the reflog) before merging by hand.",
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
