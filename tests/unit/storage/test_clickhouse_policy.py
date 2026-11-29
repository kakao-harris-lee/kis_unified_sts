"""Policy tests for removed ClickHouse runtime dependency."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
RUNTIME_ROOTS = (
    "services",
    "cli",
    "shared/strategy/gates",
)
FORBIDDEN_DB_CLIENT_IMPORTS = {
    "ClickHouseClient",
    "AsyncClickHouseClient",
    "get_clickhouse_client",
}


def _runtime_python_files() -> list[Path]:
    files: list[Path] = []
    for root in RUNTIME_ROOTS:
        files.extend(
            path
            for path in (REPO_ROOT / root).rglob("*.py")
            if "__pycache__" not in path.parts
        )
    return sorted(files)


def test_runtime_code_does_not_import_clickhouse_clients_directly():
    """Runtime code should not import removed ClickHouse clients."""
    violations: list[str] = []
    for path in _runtime_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "clickhouse_driver":
                        violations.append(
                            f"{path.relative_to(REPO_ROOT)}:{node.lineno}"
                        )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == "clickhouse_driver":
                    violations.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
                elif module == "shared.db.client":
                    imported = {alias.name for alias in node.names}
                    if imported & FORBIDDEN_DB_CLIENT_IMPORTS:
                        violations.append(
                            f"{path.relative_to(REPO_ROOT)}:{node.lineno}"
                        )

    assert violations == []


# SAFETY: the deleted package's bytecode outlives it — an import from an older checkout leaves
# `shared/db/__pycache__/` behind, so a directory-exists assertion fails on that host alone; a
# real module reappearing under `shared/db` must still fail.
def _real_files(package: Path) -> list[str]:
    """Every real file under ``package`` — a stale ``__pycache__`` is not one."""
    return sorted(
        str(path.relative_to(package))
        for path in package.rglob("*")
        if path.is_file() and "__pycache__" not in path.relative_to(package).parts
    )


def test_shared_db_package_removed():
    """The ``shared/db`` ClickHouse compatibility tombstone was deleted outright."""
    assert _real_files(REPO_ROOT / "shared" / "db") == []


def test_a_stale_bytecode_cache_is_not_a_surviving_package(tmp_path: Path):
    """The clause above holds on a checkout where only the bytecode cache is left."""
    cache = tmp_path / "db" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "client.cpython-312.pyc").write_bytes(b"")
    assert _real_files(tmp_path / "db") == []


def test_a_module_reappearing_under_shared_db_still_fails(tmp_path: Path):
    """Not a loosened clause: a real file under the tombstone is still reported."""
    (tmp_path / "db" / "__pycache__").mkdir(parents=True)
    (tmp_path / "db" / "real.py").write_text("", encoding="utf-8")
    assert _real_files(tmp_path / "db") == ["real.py"]
