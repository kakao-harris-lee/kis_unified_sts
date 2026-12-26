"""Fixtures shared by the tool tests in this directory."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import date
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
    """Everything ``tools/tos_redigest.py`` measures and pins, in a scratch tree."""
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


#: 합성 수집본이 적는 커밋 토큰 — 실제 리비전이 아니다.
SYNTHETIC_COMMIT = "a" * 40

_SYNTHETIC_PRICE = 420.00

_SYNTHETIC_TICK = 0.02

_SYNTHETIC_OPEN_HOUR = 9


def _synthetic_minute_rows(bsop: str, *, minutes: int) -> list[dict[str, str]]:
    """합성 원문 행 — 실제 시세는 호스트에만 있고 공개 저장소에 두지 않는다."""
    rows = []
    for index in range(minutes):
        price = f"{_SYNTHETIC_PRICE + index * _SYNTHETIC_TICK:.2f}"
        hour = _SYNTHETIC_OPEN_HOUR + index // 60
        rows.append(
            {
                "stck_bsop_date": bsop,
                "stck_cntg_hour": f"{hour:02d}{index % 60:02d}00",
                "futs_oprc": price,
                "futs_hgpr": price,
                "futs_lwpr": price,
                "futs_prpr": price,
                "cntg_vol": "1",
                "acml_tr_pbmn": "1",
            }
        )
    return rows


def _synthetic_page(
    capture: Path, name: str, body: dict[str, object]
) -> tuple[str, int]:
    """쪽 하나를 쓰고 ``(그 바이트의 digest, 행 수)``."""
    path = capture / name
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    path.write_bytes(payload)
    rows = body.get("output2")
    return hashlib.sha256(payload).hexdigest(), len(
        rows if isinstance(rows, list) else []
    )


def _synthetic_capture(
    root: Path, pages: Sequence[tuple[str, date, list[dict[str, str]]]]
) -> Path:
    """``HEADER.json`` · ``manifest.jsonl`` · ``raw/`` 를 갖춘 합성 수집 디렉터리."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "HEADER.json").write_text(
        json.dumps({"purpose": "synthetic", "repo_commit": SYNTHETIC_COMMIT}),
        encoding="utf-8",
    )
    lines = []
    for index, (code, requested, rows) in enumerate(pages, start=1):
        name = f"raw/{code}/{requested.strftime('%Y%m%d')}/page-{index}.json"
        digest, count = _synthetic_page(
            root, name, {"output1": {}, "output2": rows, "rt_cd": "0"}
        )
        lines.append(
            json.dumps(
                {
                    "code": code,
                    "day": requested.isoformat(),
                    "page": index,
                    "file": name,
                    "row_count": count,
                    "raw_payload_digest": digest,
                    "rt_cd": "0",
                    "msg_cd": "MCA00000",
                }
            )
        )
    (root / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


@pytest.fixture
def synthetic_commit() -> str:
    return SYNTHETIC_COMMIT


@pytest.fixture
def kis_minute_rows() -> Callable[..., list[dict[str, str]]]:
    return _synthetic_minute_rows


@pytest.fixture
def kis_page() -> Callable[..., tuple[str, int]]:
    return _synthetic_page


@pytest.fixture
def kis_capture() -> Callable[..., Path]:
    return _synthetic_capture
