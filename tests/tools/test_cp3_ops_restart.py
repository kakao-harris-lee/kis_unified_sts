"""tools/tos_cp3/ops/restart_stock_tenant.sh — the gates that run before anything is touched."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[2] / "tools/tos_cp3/ops/restart_stock_tenant.sh"
)
_FP = "ee1bdb5f1ca2"


@pytest.fixture()
def host(tmp_path: Path) -> Path:
    """A state root with the session directory the script requires, nothing else."""
    (tmp_path / "state" / "cp3-sessions").mkdir(parents=True)
    (tmp_path / "main").mkdir()
    return tmp_path


def _run(
    host: Path, *args: str, fingerprint: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(host),
        "CP3_DAILY_MAIN": str(host / "main"),
        "CP3_DAILY_STATE": str(host / "state"),
    }
    if fingerprint is not None:
        env["CP3_EXPECT_ACCOUNT_FP"] = fingerprint
    return subprocess.run(
        ["bash", str(_SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _untouched(host: Path) -> bool:
    return list((host / "state").iterdir()) == [host / "state" / "cp3-sessions"] and (
        list((host / "state" / "cp3-sessions").iterdir()) == []
    )


def test_script_parses() -> None:
    result = subprocess.run(
        ["bash", "-n", str(_SCRIPT)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_missing_fingerprint_refuses_before_touching_anything(host: Path) -> None:
    result = _run(host, "005930")
    assert result.returncode == 2, result.stderr
    assert "CP3_EXPECT_ACCOUNT_FP" in result.stderr
    assert _untouched(host)


def test_empty_fingerprint_env_is_still_a_refusal(host: Path) -> None:
    result = _run(host, "005930", fingerprint="")
    assert result.returncode == 2, result.stderr
    assert "CP3_EXPECT_ACCOUNT_FP" in result.stderr
    assert _untouched(host)


def test_fingerprint_flag_is_accepted_and_the_next_gate_refuses(host: Path) -> None:
    result = _run(host, "005930", "--expect-account-fingerprint", _FP)
    assert result.returncode == 2, result.stderr
    assert ".venv/bin/python" in result.stdout + result.stderr
    assert _untouched(host)


def test_fingerprint_flag_without_a_value_is_a_usage_error(host: Path) -> None:
    result = _run(host, "005930", "--expect-account-fingerprint")
    assert result.returncode == 2, result.stderr
    assert _untouched(host)


@pytest.mark.parametrize("symbol", ["5930", "0059300", "00593a"])
def test_symbol_must_be_six_digits(host: Path, symbol: str) -> None:
    result = _run(host, symbol, fingerprint=_FP)
    assert result.returncode == 2, result.stderr
    assert "6자리" in result.stderr
    assert _untouched(host)


def test_symbol_must_be_one_of_the_runners_tenants(host: Path) -> None:
    result = _run(host, "999999", fingerprint=_FP)
    assert result.returncode == 2, result.stderr
    assert "STOCK_SYMBOLS" in result.stderr
    assert _untouched(host)


def test_tag_cannot_escape_the_archive_directory_name(host: Path) -> None:
    result = _run(host, "005930", "../../etc", fingerprint=_FP)
    assert result.returncode == 2, result.stderr
    assert _untouched(host)


def test_extra_positional_arguments_are_refused(host: Path) -> None:
    result = _run(host, "005930", "tag", "surplus", fingerprint=_FP)
    assert result.returncode == 2, result.stderr
    assert _untouched(host)


def test_help_exits_zero_without_touching_the_host(host: Path) -> None:
    result = _run(host, "--help")
    assert result.returncode == 0, result.stderr
    assert "restart_stock_tenant.sh" in result.stdout
    assert _untouched(host)


_REPO_ROOT = Path(__file__).resolve().parents[2]
_SESSION_RUNNER = _REPO_ROOT / "tools/tos_cp3/runners/run_tenant_session.sh"
_SYMBOL = "005930"

_FAKE_PYTHON = """#!/usr/bin/env bash
# Stands in for $MAIN/.venv/bin/python. Answers the two calls the script makes.
printf '%s\\n' "$*" >>"$FAKE_PY_LOG"
case "$*" in
*mock_flat_check*) exit "${FAKE_FLAT_RC:-0}" ;;
*write-standing-approval*)
  CFG=""; PREV=""
  for A in "$@"; do
    [ "$PREV" = "--config-dir" ] && CFG=$A
    PREV=$A
  done
  S=$(dirname "$CFG")
  if grep -q 'render ok' "$S/session.log" 2>/dev/null; then
    echo yes >"$S/approval-saw-render-ok"
  else
    echo no >"$S/approval-saw-render-ok"
  fi
  printf '%s\\n' "$*" >"$S/approval-args.txt"
  exit "${FAKE_APPROVAL_RC:-0}"
  ;;
esac
exit 0
"""

_FAKE_GIT = """#!/usr/bin/env bash
# Stands in for git: no clone, no fetch, no real worktree.
printf '%s\\n' "$*" >>"$FAKE_GIT_LOG"
case "$*" in
*"rev-parse --show-toplevel"*) echo "$FAKE_REPO_ROOT" ;;
*"rev-parse --short=12 HEAD"*) echo abcdef123456 ;;
*"worktree add"*)
  # `worktree add -q --detach <WT> <REVISION>`: the path is the second-to-last word.
  # Matching the literal `origin/main` instead would miss a 운영 구간 고정 sha.
  WT=""; LAST=""
  for A in "$@"; do WT=$LAST; LAST=$A; done
  printf '%s\n' "$LAST" >"$FAKE_WORKTREE_REV"
  mkdir -p "$WT/tools/tos_cp3/runners"
  cp "$FAKE_RUNNER_SRC" "$WT/tools/tos_cp3/runners/run_tenant_session.sh"
  cp "$FAKE_REPO_ROOT/tools/tos_cp3/runners/stock-mock-session.env.example" \\
    "$WT/tools/tos_cp3/runners/stock-mock-session.env.example"
  ;;
esac
exit 0
"""

_STUB_RUNNER = """#!/usr/bin/env bash
# Stands in for run_tenant_session.sh: records what custody looked like the
# moment it started, then says `render ok` and idles. The real runner stops on
# SIGTERM, so this one does too — `sleep &` + `wait`, because bash defers a
# signal until a FOREGROUND child returns.
trap 'exit 143' TERM
S=${TOS_STOCK_SESSION_ROOT:?}
ls "${TOS_STOCK_CUSTODY_ROOT:?}/approvals" >"$S/approvals-at-start.txt" 2>&1 || true
[ "${STUB_RUNNER_RENDER_OK:-1}" = 1 ] && echo 'render ok' >>"$S/session.log"
sleep "${STUB_RUNNER_SLEEP_S:-8}" &
wait
"""


def _write_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


class _Stage:
    """A scratch host the restart script can run end to end against."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.state = root / "state"
        self.main = root / "main"
        self.data_parent = self.state / f"cp3-setup-d-stock-{_SYMBOL}-data"
        self.leaf = self.data_parent / _SYMBOL
        self.custody = self.state / "cp3-setup-d-stock-custody"
        self.approval = self.custody / "approvals" / "standing-session.yaml"
        self.py_log = root / "python-calls.log"
        self.git_log = root / "git-calls.log"
        self.worktree_rev = root / "worktree-revision.txt"
        self.pin = root / ".config/kis-probes/tos-session-ref"
        self.date = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")

    def build(self) -> None:
        (self.state / "cp3-sessions").mkdir(parents=True)
        self.leaf.mkdir(parents=True)
        (self.leaf / "evidence.sqlite3").write_text("leaf", encoding="utf-8")
        self.approval.parent.mkdir(parents=True)
        self.approval.write_text("standing: yesterday\n", encoding="utf-8")
        _write_exec(self.main / ".venv/bin/python", _FAKE_PYTHON)
        (self.main / ".env.mock").write_text("KIS_STOCK_ACCOUNT_NO=x\n", "utf-8")
        _write_exec(self.root / "bin/git", _FAKE_GIT)
        _write_exec(self.root / "stub/run_tenant_session.sh", _STUB_RUNNER)

    def env(self, **extra: str) -> dict[str, str]:
        env = {
            "PATH": f"{self.root / 'bin'}:/usr/bin:/bin",
            "HOME": str(self.root),
            "CP3_DAILY_MAIN": str(self.main),
            "CP3_DAILY_STATE": str(self.state),
            "CP3_EXPECT_ACCOUNT_FP": _FP,
            "CP3_DAILY_STOP_AT": "15:40",
            "CP3_DAILY_APPROVAL_WAIT_TRIES": "30",
            "CP3_DAILY_APPROVAL_WAIT_SLEEP_S": "1",
            "TOS_ENV_MOCK": str(self.main / ".env.mock"),
            "FAKE_PY_LOG": str(self.py_log),
            "FAKE_GIT_LOG": str(self.git_log),
            "FAKE_WORKTREE_REV": str(self.worktree_rev),
            "FAKE_REPO_ROOT": str(_REPO_ROOT),
            "FAKE_RUNNER_SRC": str(self.root / "stub/run_tenant_session.sh"),
            "STUB_RUNNER_SLEEP_S": "8",
        }
        env.update(extra)
        return env

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(_SCRIPT), *(args or (_SYMBOL,))],
            env=self.env(**extra),
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )

    def sessions(self) -> list[Path]:
        return sorted((self.state / "cp3-sessions").iterdir())

    def archived(self) -> list[Path]:
        archive = self.data_parent / "archive"
        return sorted(archive.iterdir()) if archive.is_dir() else []


@pytest.fixture()
def stage(tmp_path: Path) -> Iterator[_Stage]:
    staged = _Stage(tmp_path)
    staged.build()
    yield staged
    for pid_file in tmp_path.glob("state/cp3-sessions/*/runner.pid"):
        with suppress(ValueError, OSError):
            os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)


def test_a_symbol_that_is_not_flat_keeps_the_leaf_and_the_approval(
    stage: _Stage,
) -> None:
    """flat check rc 3 (held, or an order still working) — nothing is touched."""
    result = stage.run(FAKE_FLAT_RC="3")
    assert result.returncode == 2, result.stdout + result.stderr
    assert stage.leaf.is_dir()
    assert stage.archived() == []
    assert stage.approval.is_file()
    assert stage.sessions() == []
    assert "worktree add" not in stage.git_log.read_text(encoding="utf-8")


def test_the_happy_path_archives_then_starts_then_writes_the_approval(
    stage: _Stage,
) -> None:
    result = stage.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not stage.leaf.exists()
    archived = stage.archived()
    assert len(archived) == 1 and archived[0].name.startswith(f"{_SYMBOL}.restart-")
    assert (archived[0] / "evidence.sqlite3").is_file()
    assert not stage.approval.exists()
    assert len(list((stage.custody / "approvals-archive").iterdir())) == 1
    session = stage.sessions()[0]
    assert session.name == f"stock-r1-{stage.date}"
    seen_at_start = (session / "approvals-at-start.txt").read_text(encoding="utf-8")
    assert "standing-session.yaml" not in seen_at_start
    assert (session / "approval-saw-render-ok").read_text(encoding="utf-8") == "yes\n"
    approval_args = (session / "approval-args.txt").read_text(encoding="utf-8")
    assert f"--custody-root {stage.custody}" in approval_args
    assert "--environment-label paper" in approval_args
    calls = stage.py_log.read_text(encoding="utf-8").splitlines()
    assert "mock_flat_check" in calls[0]
    assert "write-standing-approval" in calls[-1]


def test_a_failed_approval_write_prints_the_command_that_recovers_it(
    stage: _Stage,
) -> None:
    result = stage.run(FAKE_APPROVAL_RC="1")
    assert result.returncode == 1, result.stdout + result.stderr
    session = stage.sessions()[0]
    assert "write-standing-approval" in result.stdout
    assert f"--config-dir {session}/render" in result.stdout
    assert f"--custody-root {stage.custody}" in result.stdout
    assert "--replace" in result.stdout


def test_a_pid_that_is_not_the_runner_is_skipped_not_signalled(
    stage: _Stage,
) -> None:
    """runner.pid outlives its session; the number can belong to anyone."""
    session = stage.state / "cp3-sessions" / f"stock-r1-{stage.date}"
    session.mkdir(parents=True)
    bystander = subprocess.Popen(
        ["sleep", "60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        (session / "runner.pid").write_text(f"{bystander.pid}\n", encoding="utf-8")
        result = stage.run(FAKE_FLAT_RC="3")
        assert result.returncode == 2, result.stdout + result.stderr
        assert "skip" in result.stdout
        assert bystander.poll() is None, "a bystander process was signalled"
    finally:
        bystander.kill()
        bystander.wait(timeout=10)


def _start_impostor(stage: _Stage, session_root: str) -> subprocess.Popen[bytes]:
    """A live process whose cmdline IS the session runner, at ``session_root``."""
    proc = subprocess.Popen(
        ["bash", str(stage.root / "stub/run_tenant_session.sh")],
        env={
            "PATH": "/usr/bin:/bin",
            "TOS_STOCK_SESSION_ROOT": session_root,
            "TOS_STOCK_CUSTODY_ROOT": str(stage.custody),
            "STUB_RUNNER_SLEEP_S": "60",
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    threading.Thread(target=proc.wait, daemon=True).start()
    return proc


def test_a_runner_living_at_another_session_root_is_refused_not_skipped(
    stage: _Stage,
) -> None:
    """Round-1 MEDIUM: "not my session root" is not "not my process"."""
    elsewhere = stage.root / "elsewhere"
    elsewhere.mkdir()
    session = stage.state / "cp3-sessions" / f"stock-r1-{stage.date}"
    session.mkdir(parents=True)
    impostor = _start_impostor(stage, str(elsewhere))
    try:
        (session / "runner.pid").write_text(f"{impostor.pid}\n", encoding="utf-8")
        result = stage.run(FAKE_FLAT_RC="0")
        assert result.returncode == 2, result.stdout + result.stderr
        assert "TOS_STOCK_SESSION_ROOT" in result.stdout + result.stderr
        assert impostor.poll() is None, "a live runner was signalled anyway"
        assert stage.leaf.is_dir() and stage.archived() == []
    finally:
        impostor.kill()
        impostor.wait(timeout=10)


def test_a_trailing_slash_is_the_same_session_root(stage: _Stage) -> None:
    """`CP3_DAILY_STATE=…/` must not look like a runner living somewhere else."""
    session = stage.state / "cp3-sessions" / f"stock-r1-{stage.date}"
    session.mkdir(parents=True)
    impostor = _start_impostor(stage, f"{session}/")
    try:
        (session / "runner.pid").write_text(f"{impostor.pid}\n", encoding="utf-8")
        result = stage.run(FAKE_FLAT_RC="3")
        assert result.returncode == 2, result.stdout + result.stderr
        assert "stop sent" in result.stdout, "the trailing slash was read as a mismatch"
        assert impostor.wait(timeout=20) == 143
    finally:
        if impostor.poll() is None:
            impostor.kill()
            impostor.wait(timeout=10)


def test_the_stop_bound_is_read_from_the_session_runner(stage: _Stage) -> None:
    """Not a second copy of 120: the wait is the runner's own stop constants."""
    runner_text = _SESSION_RUNNER.read_text(encoding="utf-8")

    def const(name: str) -> int:
        match = re.search(rf"^{name}=(\d+)$", runner_text, re.MULTILINE)
        assert match is not None, f"{name} is not a plain constant any more"
        return int(match.group(1))

    expected = (
        const("SIGKILL_AFTER_S")
        + const("PRODUCER_SIGKILL_AFTER_S")
        + const("BAND_PROCESS_KILL_AFTER_S")
        + 5
    )
    session = stage.state / "cp3-sessions" / f"stock-r1-{stage.date}"
    session.mkdir(parents=True)
    impostor = _start_impostor(stage, str(session))
    try:
        (session / "runner.pid").write_text(f"{impostor.pid}\n", encoding="utf-8")
        result = stage.run(FAKE_FLAT_RC="3")
        assert result.returncode == 2, result.stdout + result.stderr
        assert "stop sent" in result.stdout
        assert f"상한 {expected}s" in result.stdout
        assert impostor.wait(timeout=20) == 143, "the runner was not stopped"
    finally:
        if impostor.poll() is None:
            impostor.kill()
            impostor.wait(timeout=10)


def test_the_worktree_comes_from_origin_main_when_nothing_is_pinned(
    stage: _Stage,
) -> None:
    result = stage.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert stage.worktree_rev.read_text(encoding="utf-8").strip() == "origin/main"
    assert "(detached origin/main)" in result.stdout


def test_a_pinned_revision_is_what_the_restart_boots(stage: _Stage) -> None:
    """운영 구간 고정 (§7.2-e-1): the restart asks the wrapper, so one file decides both."""
    pinned = "a" * 40
    stage.pin.parent.mkdir(parents=True)
    stage.pin.write_text(f"# 운영 구간\n{pinned}\n", encoding="utf-8")
    result = stage.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert stage.worktree_rev.read_text(encoding="utf-8").strip() == pinned
    assert f"(detached {pinned})" in result.stdout


def test_a_pin_the_wrapper_refuses_stops_the_restart_before_the_worktree(
    stage: _Stage,
) -> None:
    stage.pin.parent.mkdir(parents=True)
    stage.pin.write_text("not-a-sha\n", encoding="utf-8")
    result = stage.run()
    assert result.returncode == 1, result.stdout + result.stderr
    assert "40자 hex" in result.stdout
    assert not stage.worktree_rev.exists()
    assert stage.sessions() == []
    # The gate is in step 1: nothing was stopped, archived or moved.
    assert stage.leaf.is_dir()
    assert stage.archived() == []
    assert stage.approval.is_file()


# ------------------- 재시작 세션의 종료 점검 대기자 (#1214) --
# This script starts its session in the BACKGROUND and returns, so the wrapper's
# tail — the §7.2-f-2 end-of-session check — never ran for an r2… session: nobody
# asked whether that symbol was flat that evening and `sts tos day` left the day
# at `end_check: null`. It now leaves a waiter behind that runs the wrapper's own
# block, so the verdict has ONE author.


def _wait_for(path: Path, *, carries: str | None = None, seconds: float = 60.0) -> Path:
    """그 파일이 생기기를 기다린다 — `carries` 를 주면 그 글이 **적히기까지** 기다린다.

    대기자의 로그에는 「있다」가 「읽을 것이 있다」가 아니다: 그 파일은
    `restart_stock_tenant.sh` 의 `>>` 리다이렉션이 러너를 exec 하기 전에 만들고, 안의
    래퍼는 bash 기동 · 인자 해석 · `resolve_session_ref` 를 지나 첫 줄을 나중에 쓴다.
    생긴 것만 기다리면 그 사이에 빈 파일을 읽는다 (#1404 CI · 실측은 PR 본문).
    `session_end_check.json` 에는 그 경합이 없다 — `write_session_end_check` 가 `.tmp`
    에 쓰고 `mv -f` 로 옮기므로 그 이름이 보이면 내용은 다 있다.

    찾는 것은 바이트다: 쓰이는 중인 UTF-8 로그를 디코드하면 잘린 멀티바이트에서
    터진다. 덜 쓰인 글은 다음 폴링으로 넘어간다.
    """
    needle = None if carries is None else carries.encode("utf-8")
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists() and (needle is None or needle in path.read_bytes()):
            return path
        time.sleep(0.2)
    raise AssertionError(
        f"{path} never appeared"
        if carries is None
        else f"{path} never carried {carries!r}"
    )


def test_1214_the_restart_marks_the_session_it_will_have_checked(
    stage: _Stage,
) -> None:
    """`.end_check_expected` — «a wrapper will check this session» (§7.2-f-2). Without
    it a restart cut down by a reboot would stay unreported, as it was before."""
    result = stage.run(STUB_RUNNER_SLEEP_S="1")
    assert result.returncode == 0, result.stdout + result.stderr
    session = stage.sessions()[0]
    assert (session / ".end_check_expected").is_file()
    assert "종료 점검 대기자 pid" in result.stdout


def test_1214_the_waiter_runs_the_wrappers_own_check_when_the_session_ends(
    stage: _Stage,
) -> None:
    """The record is the wrapper's: same schema, same fail-closed 모름 when the
    session worktree carries no check tool (this stage's fake git makes none)."""
    result = stage.run(
        STUB_RUNNER_SLEEP_S="1",
        CP3_DAILY_END_CHECK_WAIT_POLL_S="1",
        CP3_DAILY_END_CHECK_WAIT_CEILING_S="30",
        CP3_DAILY_NOTIFY="0",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    session = stage.sessions()[0]
    # 대기자가 마지막으로 쓰는 줄까지 기다린다 — 추가만 되는 로그라, 그 줄이 있으면
    # 그 앞의 두 줄도 있다.
    log = _wait_for(
        session / "session-end-check.log",
        carries="세션 종료 점검 — 돌리지 못했다 (모름)",
    )
    record = json.loads(
        _wait_for(session / "session_end_check.json").read_text(encoding="utf-8")
    )
    assert record["schema"] == "tos-cp3-session-end-check/1"
    assert record["tenant"] == "STOCK" and record["symbol"] == _SYMBOL
    assert record["trading_date"] == datetime.now(ZoneInfo("Asia/Seoul")).strftime(
        "%Y-%m-%d"
    )
    # 모름, not «평탄»: no tool in that tree is exactly the case that must alert.
    assert record["outcome"] == "unknown" and record["reason"] == "tool_absent"
    body = log.read_text(encoding="utf-8")
    assert "END-CHECK 대기" in body
    assert "END-CHECK 러너가 끝났다" in body
    assert "세션 종료 점검 — 돌리지 못했다 (모름)" in body


def test_1214_the_waiter_is_told_this_sessions_run_number_and_date(
    stage: _Stage,
) -> None:
    """A second restart is r2: the waiter must check ITS session, not r1's."""
    first = stage.state / "cp3-sessions" / f"stock-r1-{stage.date}"
    first.mkdir(parents=True)
    result = stage.run(
        STUB_RUNNER_SLEEP_S="1",
        CP3_DAILY_END_CHECK_WAIT_POLL_S="1",
        CP3_DAILY_END_CHECK_WAIT_CEILING_S="30",
        CP3_DAILY_NOTIFY="0",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    second = stage.state / "cp3-sessions" / f"stock-r2-{stage.date}"
    assert second.is_dir()
    _wait_for(second / "session_end_check.json")
    assert not (first / "session_end_check.json").exists()


def test_1214_the_waiter_waits_for_the_runner_pid_to_exec_first(
    stage: _Stage,
) -> None:
    """`$!` is the forked child before `nohup` execs into the runner. A waiter whose
    first look landed in that window would read «already finished», run the flat
    check mid-session and write the record that suppresses the evening one."""
    result = stage.run(
        STUB_RUNNER_SLEEP_S="1",
        CP3_DAILY_END_CHECK_WAIT_POLL_S="1",
        CP3_DAILY_END_CHECK_WAIT_CEILING_S="30",
        CP3_DAILY_NOTIFY="0",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    started = next(i for i, ln in enumerate(lines) if "시작: stock r1" in ln)
    waiter = next(i for i, ln in enumerate(lines) if "종료 점검 대기자 pid" in ln)
    assert started < waiter
    # The confirmation is what the waiter line follows, so the check it runs is
    # the end-of-session one and not a mid-session read.
    session = stage.sessions()[0]
    body = _wait_for(
        session / "session-end-check.log", carries="END-CHECK 대기"
    ).read_text(encoding="utf-8")
    assert "END-CHECK 대기" in body
    _wait_for(session / "session_end_check.json")


def test_1214_no_waiter_when_the_runner_pid_is_never_confirmed(
    stage: _Stage,
) -> None:
    """Bound 0 = no confirmation, so nothing is confirmed and no waiter is left.

    Fail-closed on purpose: a waiter that cannot tell the exec window from «the
    session ended» would write the record that hides the evening's verdict. The
    session still carries `.end_check_expected`, so the next regular run reports
    it as interrupted (§7.2-f-2)."""
    result = stage.run(
        STUB_RUNNER_SLEEP_S="1",
        CP3_DAILY_END_CHECK_EXEC_WAIT_S="0",
        CP3_DAILY_NOTIFY="0",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "종료 점검 대기자를 띄우지 않았다" in result.stdout
    assert "다음 정규 실행이 「끊겼다」로 알린다" in result.stdout
    assert "종료 점검 대기자 pid" not in result.stdout
    session = stage.sessions()[0]
    assert (session / ".end_check_expected").is_file()
    assert not (session / "session-end-check.log").exists()
    assert not (session / "session_end_check.json").exists()


@pytest.mark.parametrize("knob", ["08", "018", "abc"])
def test_1214_a_leading_zero_exec_wait_cannot_abort_the_restart(
    stage: _Stage, knob: str
) -> None:
    """`$((08 * 5))` is «value too great for base», which aborts this script — with
    the runner already up and no waiter left behind (#1352 review round 2)."""
    result = stage.run(
        STUB_RUNNER_SLEEP_S="1",
        CP3_DAILY_END_CHECK_EXEC_WAIT_S=knob,
        CP3_DAILY_END_CHECK_WAIT_POLL_S="1",
        CP3_DAILY_END_CHECK_WAIT_CEILING_S="30",
        CP3_DAILY_NOTIFY="0",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "value too great for base" not in result.stdout + result.stderr
    assert "종료 점검 대기자 pid" in result.stdout
    _wait_for(stage.sessions()[0] / "session_end_check.json")


def test_1353_a_leading_zero_approval_wait_still_ends_as_rc_4(stage: _Stage) -> None:
    """rc 4 는 «세션은 떴고 승인이 없다 = 송신 0» 이다 — `$((08 * 10))` 의 중단은 그 rc 와
    복구 한 줄을 셸 오류로 바꾼다. 러너는 살아 있고 승인은 없는 채로 남는다 (#1353).
    """
    result = stage.run(
        STUB_RUNNER_RENDER_OK="0",
        STUB_RUNNER_SLEEP_S="30",
        CP3_DAILY_APPROVAL_WAIT_TRIES="08",
        CP3_DAILY_APPROVAL_WAIT_SLEEP_S="1",
        CP3_DAILY_END_CHECK_EXEC_WAIT_S="0",
        CP3_DAILY_NOTIFY="0",
    )
    assert result.returncode == 4, result.stdout + result.stderr
    assert "value too great for base" not in result.stdout + result.stderr
    # 8 진수로 읽혔다면 이 메시지를 짓다가 셸이 끝났다 — rc 는 4 가 아니고 복구 줄도 없다.
    assert "8s 안에 'render ok' 가 없다" in result.stdout
    assert "write-standing-approval" not in stage.py_log.read_text(encoding="utf-8")
