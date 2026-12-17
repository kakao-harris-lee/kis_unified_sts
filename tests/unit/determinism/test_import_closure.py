"""Import-closure firewall test for the shared.determinism commons."""

import subprocess
import sys

import pytest

FORBIDDEN_MODULES = [
    "shared.execution",
    "shared.kis",
    "shared.streaming",
    "shared.llm",
    "shared.storage",
    "shared.backtest",
    "mlflow",
    "optuna",
]


@pytest.mark.parametrize(
    "imports",
    [
        pytest.param(("shared.determinism",), id="root"),
        pytest.param(
            ("shared.determinism.lookahead_guard", "shared.determinism.replay"),
            id="submodules",
        ),
    ],
)
def test_determinism_import_closure_is_clean(imports):
    forbidden_literal = repr(FORBIDDEN_MODULES)
    import_lines = "".join(f"import {module}  # noqa: F401\n" for module in imports)
    script = (
        "import sys\n"
        f"{import_lines}"
        f"forbidden = {forbidden_literal}\n"
        "present = sorted(m for m in forbidden if m in sys.modules)\n"
        "print(','.join(present))\n"
        "sys.exit(1 if present else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    leaked = result.stdout.strip()
    assert result.returncode == 0, (
        f"{imports} import closure leaked forbidden modules: "
        f"{leaked}\nstderr:\n{result.stderr}"
    )
