"""``load_release_config`` tests (design #40 §5 order 6, lane R item 4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tos_runtime.release.config import ReleaseAdmissionConfigError, load_release_config
from tos_runtime.release.verdict import AdmissionResult

_VALID = """
expected_code_digest: "digest-abc"
expected_dependency_set_digest: "dep-digest-abc"
admission_result: "ADMIT"
restriction_state_resolved: true
restriction_present: false
restriction:
  restriction_id: null
  restriction_generation: null
  trigger_class: null
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "release.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_refuses(tmp_path: Path) -> None:
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(tmp_path / "does-not-exist.yaml")


def test_valid_config_loads(tmp_path: Path) -> None:
    path = _write(tmp_path, _VALID)
    config = load_release_config(path)
    assert config.expected_code_digest == "digest-abc"
    assert config.expected_dependency_set_digest == "dep-digest-abc"
    assert config.admission_result is AdmissionResult.ADMIT
    assert config.restriction_state_resolved is True
    assert config.restriction_present is False
    assert config.restriction is None


def test_null_expected_code_digest_refuses(tmp_path: Path) -> None:
    text = _VALID.replace(
        'expected_code_digest: "digest-abc"', "expected_code_digest: null"
    )
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(path)


def test_null_expected_dependency_set_digest_refuses(tmp_path: Path) -> None:
    text = _VALID.replace(
        'expected_dependency_set_digest: "dep-digest-abc"',
        "expected_dependency_set_digest: null",
    )
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(path)


def test_named_tbd_placeholder_expected_code_digest_refuses(tmp_path: Path) -> None:
    """W-A A-0: an operator typing the literal placeholder string ``"TBD"`` in"""
    text = _VALID.replace(
        'expected_code_digest: "digest-abc"', 'expected_code_digest: "TBD"'
    )
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError, match="template placeholder"):
        load_release_config(path)


def test_named_tbd_placeholder_expected_dependency_set_digest_refuses(
    tmp_path: Path,
) -> None:
    text = _VALID.replace(
        'expected_dependency_set_digest: "dep-digest-abc"',
        'expected_dependency_set_digest: "TBD"',
    )
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError, match="template placeholder"):
        load_release_config(path)


def test_null_admission_result_refuses(tmp_path: Path) -> None:
    text = _VALID.replace('admission_result: "ADMIT"', "admission_result: null")
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(path)


def test_invalid_admission_result_string_refuses(tmp_path: Path) -> None:
    text = _VALID.replace(
        'admission_result: "ADMIT"', 'admission_result: "NOT_A_RESULT"'
    )
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(path)


def test_null_restriction_state_resolved_refuses(tmp_path: Path) -> None:
    text = _VALID.replace(
        "restriction_state_resolved: true", "restriction_state_resolved: null"
    )
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(path)


def test_null_restriction_present_refuses(tmp_path: Path) -> None:
    text = _VALID.replace("restriction_present: false", "restriction_present: null")
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(path)


def test_restriction_present_true_with_unfilled_restriction_refuses(
    tmp_path: Path,
) -> None:
    text = _VALID.replace("restriction_present: false", "restriction_present: true")
    path = _write(tmp_path, text)
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(path)


def test_restriction_present_true_with_filled_restriction_loads(tmp_path: Path) -> None:
    text = _VALID.replace("restriction_present: false", "restriction_present: true")
    text = text.replace("restriction_id: null", 'restriction_id: "r-1"')
    text = text.replace("restriction_generation: null", "restriction_generation: 1")
    path = _write(tmp_path, text)
    config = load_release_config(path)
    assert config.restriction_present is True
    assert config.restriction is not None
    assert config.restriction.restriction_id == "r-1"
    assert config.restriction.restriction_generation == 1


def test_example_file_is_all_named_tbd() -> None:
    """The shipped example file must itself refuse to load."""
    example = Path(__file__).resolve().parents[2] / "config" / "release.example.yaml"
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(example)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_VALID + "surprise_key: 1\n", id="top-level"),
        pytest.param(
            _VALID.replace("restriction_present: false", "restriction_present: true")
            .replace("restriction_id: null", 'restriction_id: "r-1"')
            .replace("restriction_generation: null", "restriction_generation: 1")
            .replace("  trigger_class: null", "  trigger_class: null\n  surprise: 1"),
            id="inside-restriction",
        ),
    ],
)
def test_unknown_key_refused(tmp_path: Path, text: str) -> None:
    """A key no rule reads is a misspelled leaf — booting past it activates a release the operator never signed."""
    with pytest.raises(ReleaseAdmissionConfigError, match="surprise"):
        load_release_config(_write(tmp_path, text))


def test_restriction_id_named_tbd_refuses_at_load(tmp_path: Path) -> None:
    """A placeholder `TBD` restriction id is refused at load, not later at admission."""
    text = _VALID.replace("restriction_present: false", "restriction_present: true")
    text = text.replace("restriction_id: null", 'restriction_id: "TBD"')
    text = text.replace("restriction_generation: null", "restriction_generation: 1")
    with pytest.raises(ReleaseAdmissionConfigError):
        load_release_config(_write(tmp_path, text))
