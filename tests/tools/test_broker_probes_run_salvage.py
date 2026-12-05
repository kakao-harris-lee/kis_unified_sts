"""What ``run.py`` leaves behind when a probe refuses after it has started."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tools.broker_probes import run as probe_run
from tools.broker_probes.common import ENV_MOCK, ProbeError, ProbeRun, SafetyViolation
from tools.broker_probes.registry import PROBES, ProbeSpec

_FAKE_ID = "P-FAKE"
_ENTRY = "tools.broker_probes.run:_fake_probe_for_tests"
_RESTING = "order 0000012345 may still be resting"

_SPEC = ProbeSpec(
    probe_id=_FAKE_ID,
    title="FAKE — exercises run.py's refusal branches",
    source="tests/tools/test_broker_probes_run_salvage.py",
    kind="ORDER",
    environment=ENV_MOCK,
    dimension="NONE",
    bounds_keys=(),
    instance_fields=(),
    statistic="none",
    risk="LOW",
    duration="~0",
    emits_orders=True,
    requires_confirm=True,
    entrypoint=_ENTRY,
)


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Register the fake probe and its entrypoint for one test."""
    monkeypatch.setitem(PROBES, _FAKE_ID, _SPEC)

    def _install(func: Any) -> None:
        monkeypatch.setattr(probe_run, "_fake_probe_for_tests", func, raising=False)

    ProbeRun.reset_salvage()
    yield _install
    ProbeRun.reset_salvage()


def _started_run(args: argparse.Namespace) -> ProbeRun:
    """A run the probe built and populated before anything went wrong."""
    run = ProbeRun(
        probe_id=_FAKE_ID,
        title=_SPEC.title,
        mode="live" if args.confirm else "dry-run",
        environment=_SPEC.environment,
        args=vars(args),
    )
    run.observe(submitted_odno="0000012345")
    run.error(f"CLEANUP REFUSED BY A SAFETY GATE for 0000012345: {_RESTING}")
    return run


def _only_artifact(out_dir: Path) -> dict[str, Any]:
    files = sorted(out_dir.glob("*.json"))
    assert len(files) == 1, files
    return json.loads(files[0].read_text(encoding="utf-8"))


def test_a_safety_refusal_after_the_probe_started_leaves_its_record(
    install: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#1313: the one record of which order may be resting must not be dropped."""

    def _probe(args: argparse.Namespace) -> ProbeRun:
        _started_run(args)
        raise SafetyViolation("the cancel TR is not a 모의 TR")

    install(_probe)
    out_dir = tmp_path / "out"

    code = probe_run.main([_FAKE_ID, "--confirm", "--out-dir", str(out_dir)])

    assert code == 3
    payload = _only_artifact(out_dir)
    assert payload["observations"] == [{"submitted_odno": "0000012345"}]
    assert any(_RESTING in message for message in payload["errors"])
    assert "SafetyViolation: the cancel TR is not a 모의 TR" in payload["errors"]
    assert payload["provenance_class"] == "NOT_MEASURED"
    err = capsys.readouterr().err
    assert "SAFETY VIOLATION — refused: the cancel TR is not a 모의 TR" in err
    assert str(out_dir) in err
    assert "may still be resting" in err


def test_a_precondition_refusal_after_the_probe_started_leaves_its_record(
    install: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry-run is still the probe's own record, and never a measurement."""

    def _probe(args: argparse.Namespace) -> ProbeRun:
        _started_run(args)
        raise ProbeError("the open-order query never answered")

    install(_probe)
    out_dir = tmp_path / "out"

    code = probe_run.main([_FAKE_ID, "--out-dir", str(out_dir)])

    assert code == 4
    payload = _only_artifact(out_dir)
    assert payload["mode"] == "dry-run"
    assert any(_RESTING in message for message in payload["errors"])
    assert "ProbeError: the open-order query never answered" in payload["errors"]
    assert payload["provenance_class"] == "NOT_MEASURED"
    err = capsys.readouterr().err
    assert "PRECONDITION NOT MET: the open-order query never answered" in err
    assert str(out_dir) in err
    # SAFETY: dry-run 거부에 «쉬고 있을 수 있다» 가 찍히면 브로커에 닿지 않은 실행이 계좌 점검 사유로 읽힌다
    assert "resting" not in err.replace(_RESTING, "")


@pytest.mark.parametrize(
    ("exc", "code", "line"),
    [
        (
            SafetyViolation("KIS_STOCK_MARKET is not mock"),
            3,
            "\nSAFETY VIOLATION — refused: KIS_STOCK_MARKET is not mock\n",
        ),
        (
            ProbeError("--price-offset-pct 0.1 is below the floor"),
            4,
            "\nPRECONDITION NOT MET: --price-offset-pct 0.1 is below the floor\n",
        ),
    ],
    ids=["safety", "precondition"],
)
def test_a_refusal_before_the_probe_builds_a_run_leaves_no_artifact(
    install: Any,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    exc: ProbeError,
    code: int,
    line: str,
) -> None:
    """The ordinary precondition case: nothing was observed, so nothing is written."""

    def _probe(args: argparse.Namespace) -> ProbeRun:
        raise exc

    install(_probe)
    out_dir = tmp_path / "out"

    assert probe_run.main([_FAKE_ID, "--confirm", "--out-dir", str(out_dir)]) == code
    assert not out_dir.exists() or list(out_dir.rglob("*")) == []
    assert capsys.readouterr().err == line


def test_a_run_left_by_an_earlier_invocation_is_never_adopted(
    install: Any, tmp_path: Path
) -> None:
    """``reset_salvage`` keeps one process's probe out of the next one's artifact."""
    stale = ProbeRun(
        probe_id=_FAKE_ID,
        title="an earlier invocation in this process",
        mode="live",
        environment=ENV_MOCK,
    )
    stale.observe(stale_marker=True)

    def _probe(args: argparse.Namespace) -> ProbeRun:
        raise SafetyViolation("refused before this invocation built anything")

    install(_probe)
    out_dir = tmp_path / "out"

    assert probe_run.main([_FAKE_ID, "--confirm", "--out-dir", str(out_dir)]) == 3
    assert not out_dir.exists() or list(out_dir.rglob("*")) == []


def test_a_failed_artifact_write_does_not_hide_the_refusal(
    install: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The exit code and the refusal are the point; the artifact is the extra."""

    def _probe(args: argparse.Namespace) -> ProbeRun:
        _started_run(args)
        raise SafetyViolation("the cleanup cancel was refused")

    def _explode(self: ProbeRun, spec: Any = None, out_dir: Path | None = None) -> Path:
        raise OSError("read-only file system")

    install(_probe)
    monkeypatch.setattr(ProbeRun, "write", _explode)
    out_dir = tmp_path / "out"

    assert probe_run.main([_FAKE_ID, "--confirm", "--out-dir", str(out_dir)]) == 3
    err = capsys.readouterr().err
    assert "SAFETY VIOLATION — refused: the cleanup cancel was refused" in err
    assert "read-only file system" in err


def test_the_generic_failure_path_still_writes_and_exits_5(
    install: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unchanged by #1313: any other exception salvages and exits 5."""

    def _probe(args: argparse.Namespace) -> ProbeRun:
        _started_run(args)
        raise ValueError("a bug in the probe")

    install(_probe)
    out_dir = tmp_path / "out"

    assert probe_run.main([_FAKE_ID, "--confirm", "--out-dir", str(out_dir)]) == 5
    payload = _only_artifact(out_dir)
    assert "ValueError: a bug in the probe" in payload["errors"]
    assert any(_RESTING in message for message in payload["errors"])
    assert "PROBE FAILED: ValueError: a bug in the probe" in capsys.readouterr().err


def test_the_generic_failure_path_fabricates_a_run_when_none_was_built(
    install: Any, tmp_path: Path
) -> None:
    """Also unchanged: exit 5 always leaves a file, even with nothing to salvage."""

    def _probe(args: argparse.Namespace) -> ProbeRun:
        raise ValueError("died before building a run")

    install(_probe)
    out_dir = tmp_path / "out"

    assert probe_run.main([_FAKE_ID, "--confirm", "--out-dir", str(out_dir)]) == 5
    payload = _only_artifact(out_dir)
    assert payload["errors"] == ["ValueError: died before building a run"]
