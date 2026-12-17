"""Fixtures shared by the tool tests in this directory."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]

#: The real CLI folds the ``.py`` bytes under both installed package roots; this stub
#: folds the same bytes, so a source change moves the digest the way it really does.
STUB_COMPOSE_CLI = '''"""Test stub of tos_runtime.compose.cli."""

import hashlib
import os
import pathlib


def main(argv):
    if list(argv) == ["print-digests"]:
        import tos
        import tos_runtime

        fold = hashlib.sha256()
        for module in (tos, tos_runtime):
            root = pathlib.Path(module.__file__).parent
            for path in sorted(root.rglob("*.py")):
                fold.update(path.read_bytes())
        print("expected_code_digest: " + fold.hexdigest())
        return 0
    out = os.environ.get("FAKE_APPROVAL_OUT")
    if out:
        pathlib.Path(out).write_text("\\n".join(argv) + "\\n", encoding="utf-8")
    return int(os.environ.get("FAKE_APPROVAL_RC", "0"))
'''

_SOURCE_PACKAGES = (
    "tos/src/tos/__init__.py",
    "tos/runtime/src/tos_runtime/__init__.py",
    "tos/runtime/src/tos_runtime/compose/__init__.py",
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_digest_world(root: Path, *, trees: tuple[str, ...]) -> None:
    """Everything ``tools/tos_redigest.py`` measures and pins, in a scratch tree.

    The two measured source roots, a ``print-digests`` that folds their bytes, the
    real re-derivation tool, and one ``release.yaml`` per tree — pins current.
    """
    # Measuring imports the two packages, so the interpreter drops bytecode beside
    # them; the real repo ignores it and the fold skips it.
    _write(root / ".gitignore", "__pycache__/\n")
    for rel in _SOURCE_PACKAGES:
        _write(root / rel, "")
    _write(root / "tos/runtime/src/tos_runtime/compose/cli.py", STUB_COMPOSE_CLI)
    tool = root / "tools/tos_redigest.py"
    tool.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_REPO_ROOT / "tools/tos_redigest.py", tool)
    for tree in trees:
        pin = root / "config/tos_runtime" / tree / "release.yaml"
        pin.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_REPO_ROOT / "config/tos_runtime/paper/release.yaml", pin)
    rederive_digest_pins(root)


def rederive_digest_pins(root: Path) -> None:
    """That tree's own ``--write``: the pins become what that tree measures."""
    subprocess.run(
        [sys.executable, str(root / "tools/tos_redigest.py"), "--write"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.fixture
def digest_world() -> Callable[..., None]:
    return _seed_digest_world


@pytest.fixture
def redigest() -> Callable[[Path], None]:
    return rederive_digest_pins
