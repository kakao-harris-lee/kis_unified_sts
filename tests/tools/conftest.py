"""Fixtures shared by the tool tests in this directory."""

from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STATUS_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "cp3_status_board"
_STATUS_LEAVES = {
    "long-A05611": "cp3-setup-d-long-data/A05611",
    "short-A05611": "cp3-setup-d-short-data/A05611",
}
_EVIDENCE_COLUMNS_SQL = (
    "CREATE TABLE entries (seq INTEGER PRIMARY KEY, segment_id TEXT, kind TEXT NOT NULL,"
    " record_class TEXT NOT NULL, runtime_identity_json TEXT, payload_json TEXT NOT NULL,"
    " entry_digest TEXT NOT NULL, chain_digest TEXT NOT NULL,"
    " key_generation INTEGER NOT NULL, appended_at_monotonic_ns INTEGER NOT NULL)"
)


def _materialize_status_state(tmp_path: Path, *, paper: bool = False) -> Path:
    state = tmp_path / "state"
    shutil.copytree(_STATUS_FIXTURE / "state", state)
    for path in state.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if "{STATE_DIR}" in text:
                path.write_text(
                    text.replace("{STATE_DIR}", str(state)), encoding="utf-8"
                )
    for name, leaf in _STATUS_LEAVES.items():
        dest = state / leaf
        dest.mkdir(parents=True)
        for store in ("evidence", "inbox", "marketfeed"):
            sql = gzip.decompress(
                (_STATUS_FIXTURE / "stores" / name / f"{store}.sql.gz").read_bytes()
            )
            conn = sqlite3.connect(dest / f"{store}.sqlite3")
            conn.executescript(sql.decode("utf-8"))
            conn.commit()
            conn.close()
    if paper:
        from tools.tos_cp3 import status_board as sb

        #: 상주 paper 잎의 빈 evidence 저장소(픽스처는 paper 잎을 담지 않는다 — 실 호스트엔 늘 있다).
        leaf = state / "paper-data/A05611"
        leaf.mkdir(parents=True)
        conn = sqlite3.connect(leaf / "evidence.sqlite3")
        conn.execute(_EVIDENCE_COLUMNS_SQL)
        conn.execute(f"PRAGMA user_version = {sb.si.PINNED_EVIDENCE_SCHEMA_VERSION}")
        conn.commit()
        conn.close()
    return state


@pytest.fixture
def status_state_materializer() -> Callable[..., Path]:
    return _materialize_status_state


def write_evidence_leaf(leaf: Path, rows: list[tuple[str, dict]]) -> Path:
    from tools.tos_cp3 import session_inputs as si

    leaf.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(leaf / si.EVIDENCE_FILE_NAME)
    conn.execute(_EVIDENCE_COLUMNS_SQL)
    conn.execute(f"PRAGMA user_version = {si.PINNED_EVIDENCE_SCHEMA_VERSION}")
    for seq, (kind, payload) in enumerate(rows, start=1):
        conn.execute(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                seq,
                "segment-1",
                kind,
                "ENGINE",
                None,
                json.dumps({"masked_keys": [], "payload": payload}),
                f"entry-{seq}",
                f"chain-{seq}",
                0,
                seq * 1000,
            ),
        )
    conn.commit()
    conn.close()
    return leaf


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
