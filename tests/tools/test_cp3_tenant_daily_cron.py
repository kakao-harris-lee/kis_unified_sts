"""CP-3 tenant daily cron — the wrapper and its installer, end to end, hermetically."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
import yaml

from tools.tos_cp3 import session_day

_REPO_ROOT = Path(__file__).resolve().parents[2]
_RUNNERS = _REPO_ROOT / "tools" / "tos_cp3" / "runners"
_WRAPPER_REL = "tools/tos_cp3/runners/cp3_tenant_daily.sh"
_INSTALLER_REL = "tools/tos_cp3/runners/install_tenant_cron.sh"
_PIN_TOOL_REL = "tools/tos_cp3/ops/session_pin.sh"

_HOLIDAY = "2026-11-03"
_OPEN_DAY = "2026-10-26"
_OVERRIDE_DAY = "2026-12-03"


def _wrapper_default(name: str) -> int:
    """One ``VAR=${ENV:-<n>}`` default out of the wrapper — its value, not a copy."""
    match = re.search(
        rf"^\s*{name}=\$\{{CP3_DAILY_\w+:-(?:\$\{{\w+:-)?([0-9]+)",
        (_REPO_ROOT / _WRAPPER_REL).read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    assert match is not None, f"{name} default not found — did the wrapper move?"
    return int(match.group(1))


_CALENDAR = f"""calendar_version: "t"
holidays:
  - "{_HOLIDAY}"
sessions:
  krx-index-futures:
    - {{phase: CONTINUOUS, start: "08:45", end: "15:45", days: [MON,TUE,WED,THU,FRI], crosses_midnight: false}}
  krx-stock:
    - {{phase: PRE_OPEN,    start: "08:30", end: "08:40", days: [MON,TUE,WED,THU,FRI], crosses_midnight: false}}
    - {{phase: CONTINUOUS,  start: "09:00", end: "15:30", days: [MON,TUE,WED,THU,FRI], crosses_midnight: false}}
    - {{phase: AFTER_HOURS, start: "15:40", end: "16:00", days: [MON,TUE,WED,THU,FRI], crosses_midnight: false}}
session_overrides:
  "{_OVERRIDE_DAY}":
    reason: "test fixture — fictitious late open"
    sessions:
      krx-index-futures:
        - {{phase: CONTINUOUS, start: "09:45", end: "16:45", crosses_midnight: false}}
      krx-stock:
        - {{phase: CONTINUOUS, start: "10:00", end: "16:30", crosses_midnight: false}}
"""

_PRODUCER_CONFIG = """calendar_yaml: config/tos_runtime/cp3-setup-d-long/calendar.yaml
calendar_session_id: krx-index-futures
calendar_session_phase: CONTINUOUS
"""

_STOCK_PRODUCER_CONFIG = """calendar_yaml: config/tos_runtime/cp3-setup-d-stock-{symbol}/calendar.yaml
calendar_session_id: krx-stock
calendar_session_phase: CONTINUOUS
market: stock
"""

_STOCK_SYMBOLS: tuple[str, ...] = tuple(
    re.search(
        r'^STOCK_SYMBOLS="([^"]+)"',
        (_REPO_ROOT / "tools/tos_cp3/runners/cp3_tenant_daily.sh").read_text(
            encoding="utf-8"
        ),
        flags=re.MULTILINE,
    )
    .group(1)  # type: ignore[union-attr]
    .split()
)

_STOCK_LEGACY_SYMBOL = "005930"

#: 세션 종료 점검의 손잡이 기본값 — 래퍼가 정본이다(여기 복사해 두지 않는다).
_BOOT_OFFSET_S = _wrapper_default("BOOT_OFFSET_S")
_FLAT_TRIES = _wrapper_default("FLAT_CHECK_TRIES")
_FLAT_SLEEP_S = _wrapper_default("FLAT_CHECK_SLEEP_S")
_FLAT_CEILING_S = _wrapper_default("FLAT_CHECK_CEILING_S")
#: 끊긴 세션의 보유 읽기 상한 (#1359) — 래퍼가 정본이다.
_HOLDING_CEILING_S = _wrapper_default("HOLDING_READ_CEILING_S")

_SYMBOL_REF = re.search(
    r"^STOCK_ENV_INSTRUMENT_REF='([^']+)'",
    (_REPO_ROOT / "tools/tos_cp3/runners/cp3_tenant_daily.sh").read_text(
        encoding="utf-8"
    ),
    flags=re.MULTILINE,
).group(
    1
)  # type: ignore[union-attr]


def _stock_host_suffix(symbol: str) -> str:
    return "" if symbol == _STOCK_LEGACY_SYMBOL else f"-{symbol}"


def _stock_lc(symbol: str) -> str:
    return "stock" if symbol == _STOCK_LEGACY_SYMBOL else f"stock-{symbol}"


_STUB_RUNNER = """#!/bin/bash
# Test stub: record what the wrapper handed over, exit with the requested rc.
env | grep '^TENANT_' | sort
# A stock session: the wrapper waits for this line in TENANT_LOG before it writes
# today's standing approval. CP3_TEST_STUB_NO_RENDER=1 withholds it, and
# CP3_TEST_STUB_RENDER_AFTER_S delays it (the real render follows the open).
if [ -n "${TENANT_KIS_MOCK_TRANSPORT_CONFIG:-}" ] && [ -z "${CP3_TEST_STUB_NO_RENDER:-}" ]; then
  [ -n "${CP3_TEST_STUB_RENDER_AFTER_S:-}" ] && sleep "$CP3_TEST_STUB_RENDER_AFTER_S"
  echo "render ok -> ${TENANT_RENDER_OUT:-}" >>"$TENANT_LOG"
fi
[ -n "${CP3_TEST_STUB_SLEEP_S:-}" ] && sleep "$CP3_TEST_STUB_SLEEP_S"
exit "${CP3_TEST_STUB_RC:-0}"
"""

_STUB_EXPORT_BARS = """#!/usr/bin/env python3
import os
import pathlib
import sys
import time

pathlib.Path(os.environ["FAKE_EXPORT_ARGV"]).write_text(
    "\\n".join(sys.argv[1:]) + "\\n", encoding="utf-8"
)
if os.environ.get("FAKE_EXPORT_HANG_S"):
    time.sleep(float(os.environ["FAKE_EXPORT_HANG_S"]))
sys.exit(int(os.environ.get("FAKE_EXPORT_RC", "0")))
"""

_STUB_FLAT_CHECK = '''"""Test stub of the GET-only session-end flat check — it asks no broker."""

import os
import sys
import time


def _attempt(counter):
    """How many times this stub has run, so one test can script a retry."""
    try:
        with open(counter, encoding="utf-8") as fh:
            n = int(fh.read().strip())
    except (OSError, ValueError):
        n = 0
    n += 1
    with open(counter, "w", encoding="utf-8") as fh:
        fh.write(str(n))
    return n


def main():
    record = os.environ.get("FAKE_FLAT_ARGV")
    if record:
        # This module's own path first: that is what says WHICH tree ran it.
        with open(record, "a", encoding="utf-8") as fh:
            fh.write(" ".join([os.path.abspath(__file__), *sys.argv[1:]]) + "\\n")
    counter = os.environ.get("FAKE_FLAT_COUNTER")
    attempt = _attempt(counter) if counter else 1
    codes = [c for c in os.environ.get("FAKE_FLAT_RC", "0").split(",") if c]
    if os.environ.get("FAKE_FLAT_HANG_S"):
        time.sleep(float(os.environ["FAKE_FLAT_HANG_S"]))
    for line in os.environ.get("FAKE_FLAT_STDOUT", "").split("|"):
        if line:
            print(line)
    return int(codes[min(attempt, len(codes)) - 1])


if __name__ == "__main__":
    sys.exit(main())
'''

_STUB_CLOCK_CHECK = '''"""Test stub of the pre-boot clock check — it asks no NTP server."""

import json
import os
import sys
import time


def main():
    record = os.environ.get("FAKE_CLOCK_ARGV")
    if record:
        # This module's own path first: that is what says WHICH tree ran it.
        with open(record, "a", encoding="utf-8") as fh:
            fh.write(" ".join([os.path.abspath(__file__), *sys.argv[1:]]) + "\\n")
    if os.environ.get("FAKE_CLOCK_HANG_S"):
        time.sleep(float(os.environ["FAKE_CLOCK_HANG_S"]))
    if os.environ.get("FAKE_CLOCK_RAISE"):
        raise RuntimeError(os.environ["FAKE_CLOCK_RAISE"])
    session = sys.argv[sys.argv.index("--session-dir") + 1]
    with open(os.path.join(session, "clock_check.json"), "w", encoding="utf-8") as fh:
        json.dump({"schema": "tos-cp3-clock-check/1", "stub": True}, fh)
    print(os.environ.get("FAKE_CLOCK_STDOUT", "ok offset=+7ms (stub)"))
    return int(os.environ.get("FAKE_CLOCK_RC", "0"))


if __name__ == "__main__":
    sys.exit(main())
'''

_STUB_DAY_REPORT = """#!/usr/bin/env python3
import os
import pathlib
import sys

argv = sys.argv[1:]
if "--export" in argv:
    pathlib.Path(os.environ["FAKE_DAYS_ARGV"]).write_text(
        "\\n".join(argv) + "\\n", encoding="utf-8"
    )
    sys.exit(int(os.environ.get("FAKE_DAYS_RC", "0")))
pathlib.Path(os.environ["FAKE_DAYS_READ_ARGV"]).write_text(
    "\\n".join(argv) + "\\n", encoding="utf-8"
)
sys.stdout.write(os.environ.get("FAKE_DAYS_READ_STDOUT", ""))
sys.exit(int(os.environ.get("FAKE_DAYS_READ_RC", "0")))
"""

_FAKE_CRONTAB = """#!/bin/bash
# Test stub: `crontab -l` prints $FAKE_CRONTAB_FILE, `crontab FILE` replaces it.
# FAKE_CRONTAB_LIST_ERR makes -l fail with that stderr; every write is counted.
if [ "${1:-}" = "-l" ]; then
  if [ -n "${FAKE_CRONTAB_LIST_ERR:-}" ]; then echo "$FAKE_CRONTAB_LIST_ERR" >&2; exit 1; fi
  [ -f "$FAKE_CRONTAB_FILE" ] || { echo "no crontab for test" >&2; exit 1; }
  cat "$FAKE_CRONTAB_FILE"
else
  echo "$1" >>"$FAKE_CRONTAB_FILE.writes"
  cp "$1" "$FAKE_CRONTAB_FILE"
fi
"""

_FAKE_INSTALL = """#!/bin/bash
# Test stub: fail when FAKE_INSTALL_FAIL is set, otherwise the real install(1).
[ -n "${FAKE_INSTALL_FAIL:-}" ] && { echo "install: simulated failure" >&2; exit 1; }
exec /usr/bin/install "$@"
"""

_NO_YAML_PYTHON = """#!/bin/bash
echo "ModuleNotFoundError: No module named 'yaml'" >&2
exit 1
"""

_OTHER_LINES = """SHELL=/bin/bash
# TOS paper 상주 세션
CRON_TZ=Asia/Seoul
45 8  * * 1-5 /bin/bash /x/tos-paper-session.sh start >> /x/cron.log 2>&1 # tos-paper-session
0 18 * * 1-5 /x/cold-backup-nightly.sh >> /x/cold.log 2>&1 # cold-backup-nightly
"""

_LEGACY_LINES = """CRON_TZ=Asia/Seoul
38 8 * * 1-5 /usr/bin/flock -n /tmp/a.lock /bin/bash /x/run-cp3-tenant-daily.sh LONG >> /x/l.log 2>&1 # cp3-long-tenant-daily
40 8 * * 1-5 /usr/bin/flock -n /tmp/b.lock /bin/bash /x/run-cp3-tenant-daily.sh SHORT >> /x/s.log 2>&1 # cp3-short-tenant-daily
53 8 * * 1-5 /bin/bash /x/run-cp3-tenant-daily.sh STOCK >> /x/k.log 2>&1 # cp3-stock-tenant-daily
"""


def _canonical_transport_block() -> str:
    """The `mode: live` … `allow_plaintext…` block of the real setup script."""
    lines = (
        (_REPO_ROOT / "tools/tos_cp3/runners/setup_stock_mock_once.sh")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    start = next(i for i, ln in enumerate(lines) if ln.startswith("mode: live"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith("allow_plaintext"))
    return "\n".join(lines[start : end + 1]) + "\n"


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _write(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


class Env:
    """One hermetic world: origin, MAIN clone, HOME, STATE, fake crontab."""

    def __init__(self, tmp: Path, digest_world: Callable[..., None]) -> None:
        self.tmp = tmp
        seed = tmp / "seed"
        for rel in (_WRAPPER_REL, _INSTALLER_REL, _PIN_TOOL_REL):
            _write(seed / rel, (_REPO_ROOT / rel).read_text(encoding="utf-8"), 0o755)
        _write(
            seed / "tools/tos_cp3/runners/run_tenant_session.sh", _STUB_RUNNER, 0o755
        )
        _write(seed / "tools/tos_cp3/export_bars.py", _STUB_EXPORT_BARS, 0o755)
        # The step-6c check's tool and the day report (#1210), in the tree the
        # session boots from — the wrapper runs both from there, not from $MAIN's
        # working tree. A revision WITHOUT one of them is a test of its own.
        _write(seed / "tools/tos_cp3/ops/mock_flat_check.py", _STUB_FLAT_CHECK)
        # The step-5c clock check (#1341), stubbed for the same reason: these tests
        # are hermetic, and the real module would put a UDP query to three public
        # NTP servers in front of every session this file boots.
        _write(seed / "tools/tos_cp3/ops/clock_check.py", _STUB_CLOCK_CHECK)
        _write(seed / "tools/tos_cp3/day_report.py", _STUB_DAY_REPORT, 0o755)
        for tree in (
            "cp3-setup-d-long",
            "cp3-setup-d-short",
            *(f"cp3-setup-d-stock-{symbol}" for symbol in _STOCK_SYMBOLS),
        ):
            _write(seed / f"config/tos_runtime/{tree}/calendar.yaml", _CALENDAR)
        _write(seed / "config/tos_probes/cp3-live-producer.yaml", _PRODUCER_CONFIG)
        for symbol in _STOCK_SYMBOLS:
            _write(
                seed / f"config/tos_probes/cp3-live-producer-stock-{symbol}.yaml",
                _STOCK_PRODUCER_CONFIG.format(symbol=symbol),
            )
        for rel in (
            "tools/tos_cp3/runners/stock-mock-session.env.example",
            "tools/tos_cp3/runners/setup_stock_mock_once.sh",
        ):
            shutil.copy(_REPO_ROOT / rel, seed / rel)
        # What `session_pin.sh set` measures at the candidate revision: the two
        # source roots, a `print-digests` over their bytes, the pins, and that
        # revision's own `tools/tos_redigest.py`.
        digest_world(
            seed,
            trees=(
                "paper",
                "cp3-setup-d-long",
                "cp3-setup-d-short",
                *(f"cp3-setup-d-stock-{symbol}" for symbol in _STOCK_SYMBOLS),
            ),
        )
        # The gate's own modules, with their `__init__.py` files: `$MAIN` is on the
        # interpreter's path (editable install), so without them PEP 420 hands
        # `tools.tos_cp3` to the real checkout and the wrapper would not be reading
        # the tree it fetched.
        for rel in (
            "tools/tos_cp3/__init__.py",
            "tools/tos_cp3/ops/__init__.py",
            "tools/tos_cp3/session_day.py",
            "tools/tos_cp3/ops/market_open.py",
        ):
            _write(seed / rel, (_REPO_ROOT / rel).read_text(encoding="utf-8"))
        _write(seed / "shared/__init__.py", "")
        _write(seed / "shared/instruments/__init__.py", "")
        shutil.copy(
            _REPO_ROOT / "shared/instruments/futures.py",
            seed / "shared/instruments/futures.py",
        )
        _git("init", "-q", "-b", "main", cwd=seed)
        _git("add", "-A", cwd=seed)
        _git("commit", "-q", "-m", "seed", cwd=seed)
        self.origin = tmp / "origin.git"
        _git("clone", "-q", "--bare", str(seed), str(self.origin), cwd=tmp)
        self.main = tmp / "main"
        _git("clone", "-q", str(self.origin), str(self.main), cwd=tmp)
        (self.main / ".venv/bin").mkdir(parents=True)
        (self.main / ".venv/bin/python").symlink_to(sys.executable)

        self.home = tmp / "home"
        self.state = self.home / ".local/state/tos"
        self.state.mkdir(parents=True)
        self.dest_dir = self.home / ".config/kis-probes"
        self.locks = tmp / "locks"
        bindir = tmp / "bin"
        _write(bindir / "crontab", _FAKE_CRONTAB, 0o755)
        _write(bindir / "install", _FAKE_INSTALL, 0o755)
        self.crontab = tmp / "crontab.txt"
        self.approval_argv = tmp / "approval-argv.txt"
        self.export_argv = tmp / "export-argv.txt"
        self.days_argv = tmp / "days-argv.txt"
        self.days_read_argv = tmp / "days-read-argv.txt"
        self.flat_argv = tmp / "flat-argv.txt"
        self.flat_counter = tmp / "flat-attempts.txt"
        self.clock_argv = tmp / "clock-argv.txt"
        # $CP3_DAILY_FLAT_CHECK_TOKEN_CACHE's default, under this world's state
        # root: one directory for every stock tenant's session-end check.
        self.flat_token_cache = self.state / "flat-check-token"
        self.projection = tmp / "paper-projection"
        self.base_env = {
            "PATH": f"{bindir}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "TZ": "Asia/Seoul",
            "FAKE_CRONTAB_FILE": str(self.crontab),
            "FAKE_APPROVAL_OUT": str(self.approval_argv),
            "FAKE_EXPORT_ARGV": str(self.export_argv),
            "FAKE_DAYS_ARGV": str(self.days_argv),
            "FAKE_DAYS_READ_ARGV": str(self.days_read_argv),
            "FAKE_FLAT_ARGV": str(self.flat_argv),
            "FAKE_FLAT_COUNTER": str(self.flat_counter),
            "FAKE_CLOCK_ARGV": str(self.clock_argv),
            "CP3_DAILY_MAIN": str(self.main),
            "CP3_DAILY_STATE": str(self.state),
            "CP3_DAILY_LOCK_DIR": str(self.locks),
            "CP3_DAILY_NOTIFY": "0",
            "CP3_DAILY_APPROVAL_WAIT_TRIES": "3",
            "CP3_DAILY_APPROVAL_WAIT_SLEEP_S": "1",
            "CP3_DAILY_FLAT_CHECK_SLEEP_S": "0",
            # The stagger is DERIVED from the tenant's position, so it has to be
            # off by default here: two of the three tenants would otherwise sleep
            # out their real boot offset in every test that runs them.
            "CP3_DAILY_FLAT_CHECK_STAGGER_S": "0",
            "LANG": "C.UTF-8",
        }

    def run(
        self, rel: str, *args: str, **extra: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(self.main / rel), *args],
            env={**self.base_env, **extra},
            capture_output=True,
            text=True,
            timeout=120,
        )

    def daily(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return self.run(_WRAPPER_REL, *args, **extra)

    def install(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return self.run(_INSTALLER_REL, *args, **extra)

    def pin_tool(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return self.run(_PIN_TOOL_REL, *args, **extra)


@pytest.fixture
def env(tmp_path: Path, digest_world: Callable[..., None]) -> Env:
    return Env(tmp_path, digest_world)


def _data_parents(env: Env) -> None:
    for lc in ("long", "short"):
        (env.state / f"cp3-setup-d-{lc}-data").mkdir(mode=0o700)
    for symbol in _STOCK_SYMBOLS:
        _stock_host_state(env, symbol=symbol)


def _stock_host_state(
    env: Env, *, symbol: str = _STOCK_LEGACY_SYMBOL, transport: str | None = None
) -> Path:
    """One STOCK tenant's one-time host state (§7.2-f): durable parent, custody,"""
    suffix = _stock_host_suffix(symbol)
    for name in (
        f"cp3-setup-d-stock-{symbol}-data",
        f"cp3-setup-d-stock{suffix}-custody",
        f"cp3-setup-d-stock{suffix}-ops",
    ):
        (env.state / name).mkdir(mode=0o700, exist_ok=True)
    path = env.state / f"cp3-setup-d-stock{suffix}-ops/kis_mock_transport.yaml"
    path.write_text(
        _canonical_transport_block() if transport is None else transport,
        encoding="utf-8",
    )
    return path


_APPROVAL_REL = "cp3-setup-d-stock-custody/approvals/standing-session.yaml"
_ARCHIVE_REL = "cp3-setup-d-stock-custody/approvals-archive"


def _approval_doc(trading_date: str) -> str:
    """The shape ``write-standing-approval`` emits, trimmed to what the wrapper reads."""
    return (
        "schema: tos-standing-session-approval/1\n"
        "environment_label: paper\n"
        f"trading_date: '{trading_date}'\n"
        "instrument: '005930'\n"
        "max_quantity: 1\n"
    )


def _write_approval(env: Env, body: str) -> Path:
    path = env.state / _APPROVAL_REL
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def test_dry_run_is_the_default_and_writes_nothing(env: Env) -> None:
    env.crontab.write_text(_OTHER_LINES, encoding="utf-8")
    r = env.install()
    assert r.returncode == 0, r.stderr
    assert "DRY-RUN" in r.stdout
    assert env.crontab.read_text(encoding="utf-8") == _OTHER_LINES
    assert not env.dest_dir.exists()
    dest = env.dest_dir / "run-cp3-tenant-daily.sh"
    assert (
        f"+38 8 * * 1-5 /bin/bash {dest} LONG >> {env.state}/cp3-long-tenant-daily.cron.log 2>&1 # cp3-long-tenant-daily"
        in r.stdout
    )
    assert (
        f"+40 8 * * 1-5 /bin/bash {dest} SHORT >> {env.state}/cp3-short-tenant-daily.cron.log 2>&1 # cp3-short-tenant-daily"
        in r.stdout
    )
    for direction, lc, _sleep_s, at in _CATCHUP:
        hhmm = f"{int(at[3:])} {int(at[:2])}"
        assert (
            f"+{hhmm} * * 1-5 /bin/bash {dest} {direction} >>"
            f" {env.state}/cp3-{lc}-tenant-daily.cron.log 2>&1 # cp3-{lc}-tenant-daily"
            in r.stdout
        ), r.stdout
    assert "+CRON_TZ=Asia/Seoul" in r.stdout


def test_apply_replaces_hand_lines_keeps_the_rest_and_is_idempotent(env: Env) -> None:
    env.crontab.write_text(_OTHER_LINES + _LEGACY_LINES, encoding="utf-8")
    r = env.install("--apply")
    assert r.returncode == 0, r.stdout + r.stderr
    tab = env.crontab.read_text(encoding="utf-8")
    assert tab.startswith(_OTHER_LINES)
    assert "/usr/bin/flock -n /tmp/a.lock" not in tab
    assert "/x/k.log" not in tab
    assert tab.count("# cp3-long-tenant-daily") == 1
    assert tab.count("# cp3-short-tenant-daily") == 1
    assert tab.count("# cp3-stock-tenant-daily") == 1
    assert tab.count("# BEGIN CP3_TENANT_DAILY") == 1
    assert "CP3_DAILY_TODAY" not in tab

    dest = env.dest_dir / "run-cp3-tenant-daily.sh"
    assert dest.read_bytes() == (_REPO_ROOT / _WRAPPER_REL).read_bytes()
    assert stat.S_IMODE(dest.stat().st_mode) == 0o700
    assert list(env.dest_dir.glob("crontab.bak.*"))

    again = env.install("--apply")
    assert again.returncode == 0, again.stderr
    assert "crontab unchanged" in again.stdout
    assert "(no change)" in again.stdout
    assert env.crontab.read_text(encoding="utf-8") == tab


def test_apply_backs_up_a_different_existing_wrapper(env: Env) -> None:
    env.dest_dir.mkdir(parents=True)
    old = env.dest_dir / "run-cp3-tenant-daily.sh"
    old.write_text("#!/bin/bash\necho hand-made\n", encoding="utf-8")
    r = env.install("--apply")
    assert r.returncode == 0, r.stderr
    assert [
        p.read_text(encoding="utf-8")
        for p in env.dest_dir.glob("run-cp3-tenant-daily.sh.bak.*")
    ] == ["#!/bin/bash\necho hand-made\n"]


def test_remove_drops_only_our_lines(env: Env) -> None:
    env.crontab.write_text(_OTHER_LINES + _LEGACY_LINES, encoding="utf-8")
    assert env.install("--apply").returncode == 0
    dry = env.install("--remove")
    assert dry.returncode == 0 and "DRY-RUN" in dry.stdout
    assert "# BEGIN CP3_TENANT_DAILY" in env.crontab.read_text(encoding="utf-8")
    r = env.install("--remove", "--apply")
    assert r.returncode == 0, r.stderr
    tab = env.crontab.read_text(encoding="utf-8")
    assert "tenant-daily" not in tab and "CP3_TENANT_DAILY" not in tab
    assert tab.startswith(_OTHER_LINES)


def test_apply_refuses_an_unmerged_installer(env: Env) -> None:
    inst = env.main / _INSTALLER_REL
    inst.write_text(
        inst.read_text(encoding="utf-8") + "# local edit\n", encoding="utf-8"
    )
    env.crontab.write_text(_OTHER_LINES, encoding="utf-8")
    r = env.install("--apply")
    assert r.returncode == 2
    assert "differs from origin/main" in r.stderr
    assert env.crontab.read_text(encoding="utf-8") == _OTHER_LINES


def test_apply_refuses_a_non_kst_host(env: Env) -> None:
    env.crontab.write_text(_OTHER_LINES, encoding="utf-8")
    r = env.install("--apply", TZ="UTC")
    assert r.returncode == 2
    assert "no working CRON_TZ" in r.stderr
    assert env.crontab.read_text(encoding="utf-8") == _OTHER_LINES


def test_1154_the_dry_run_names_a_projection_dir_set_outside_the_block(
    env: Env,
) -> None:
    """The hand-added 2026-11-22 line: named, kept, and not duplicated inside."""
    hand = "TOS_OPERATOR_PROJECTION_DIR=/home/deploy/.local/state/tos/paper-projection"
    env.crontab.write_text(f"{hand}\n{_OTHER_LINES}", encoding="utf-8")
    r = env.install()
    assert r.returncode == 0, r.stderr
    assert (
        "projection dir: the crontab sets it outside this block "
        "(/home/deploy/.local/state/tos/paper-projection)" in r.stdout
    )
    assert env.install("--apply").returncode == 0
    tab = env.crontab.read_text(encoding="utf-8")
    assert tab.count(hand) == 1 and tab.startswith(hand)


def test_1154_the_dry_run_says_where_the_projection_dir_comes_from_otherwise(
    env: Env,
) -> None:
    env.crontab.write_text(_OTHER_LINES, encoding="utf-8")
    r = env.install()
    assert r.returncode == 0, r.stderr
    assert "projection dir: not in the crontab" in r.stdout


def test_holiday_is_a_silent_skip(env: Env) -> None:
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_HOLIDAY)
    assert r.returncode == 0, r.stdout
    assert "SKIP" in r.stdout
    assert "notify-body" not in r.stdout
    assert not (env.state / "cp3-sessions").exists()
    assert not (env.state / f"measure/wt-cp3-long-{_HOLIDAY.replace('-', '')}").exists()


def test_weekend_and_extra_closed_dates_skip(env: Env) -> None:
    _data_parents(env)
    assert "SKIP" in env.daily("SHORT", CP3_DAILY_TODAY="2026-10-24").stdout
    r = env.daily(
        "SHORT", CP3_DAILY_TODAY="2026-12-30", CP3_DAILY_EXTRA_CLOSED="2026-12-30"
    )
    assert r.returncode == 0 and "SKIP" in r.stdout


def test_real_tenant_calendars_carry_the_krx_year_end_close() -> None:
    """The wrapper no longer defaults 2026-12-31 into the extra closed dates (#964):"""
    for tree in ("cp3-setup-d-long", "cp3-setup-d-short", "cp3-setup-d-stock-005930"):
        path = _REPO_ROOT / "config" / "tos_runtime" / tree / "calendar.yaml"
        holidays = {
            str(h) for h in yaml.safe_load(path.read_text(encoding="utf-8"))["holidays"]
        }
        assert "2026-12-31" in holidays, tree


def test_real_tenant_calendars_carry_the_exam_day_override() -> None:
    """#924: the wrapper derives the stop time from the tree's own calendar, so the"""
    for tree in ("cp3-setup-d-long", "cp3-setup-d-short", "cp3-setup-d-stock-005930"):
        path = _REPO_ROOT / "config" / "tos_runtime" / tree / "calendar.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        # 2027-11-18 = 2028학년도 수능(교육부 2025-06-01 발표 시행일), 2026-11-28 선반영
        assert sorted(str(k) for k in data["session_overrides"]) == [
            "2026-11-19",
            "2027-11-18",
        ], tree

    def _stop(producer_rel: str, day: str) -> str:
        session = session_day.load_producer_session(
            _REPO_ROOT / producer_rel, repo_root=_REPO_ROOT
        )
        return session.stop_at(date.fromisoformat(day), after_close_min=5)

    assert _stop("config/tos_probes/cp3-live-producer.yaml", "2026-11-19") == "16:50"
    assert _stop("config/tos_probes/cp3-live-producer.yaml", "2026-11-18") == "15:50"
    assert (
        _stop("config/tos_probes/cp3-live-producer-stock-005930.yaml", "2026-11-19")
        == "16:35"
    )
    assert (
        _stop("config/tos_probes/cp3-live-producer-stock-005930.yaml", "2026-11-18")
        == "15:35"
    )


def test_open_day_runs_the_runner_with_every_tenant_value(env: Env) -> None:
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    session = env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    out = (session / "runner.out").read_text(encoding="utf-8")
    wt = env.state / "measure" / f"wt-cp3-long-{_OPEN_DAY.replace('-', '')}"
    for expected in (
        "TENANT_DIRECTION=LONG",
        "TENANT_TREE=cp3-setup-d-long",
        f"TENANT_DATA_PARENT={env.state}/cp3-setup-d-long-data",
        f"TENANT_JOURNAL={session}/journal.jsonl",
        "TENANT_STOP_AT=15:50",
        f"TENANT_ENV_FILE={env.main}/.env.mock",
        "TENANT_ENVIRONMENT_LABEL=paper",
        f"TENANT_PRODUCER_CONFIG={wt}/config/tos_probes/cp3-live-producer.yaml",
    ):
        assert expected in out
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout
    assert _git("rev-parse", "HEAD", cwd=wt) == _git(
        "rev-parse", "origin/main", cwd=env.main
    )


def _runner_out(env: Env, lc: str, day: str) -> str:
    session = env.state / "cp3-sessions" / f"{lc}-{day.replace('-', '')}"
    return (session / "runner.out").read_text(encoding="utf-8")


def test_924_a_dated_override_moves_the_stop_time_with_the_close(env: Env) -> None:
    """#924: the stop comes from THAT day's close in the tree's calendar (16:45 + 5),"""
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OVERRIDE_DAY)
    assert r.returncode == 0, r.stdout
    assert "TENANT_STOP_AT=16:50" in _runner_out(env, "long", _OVERRIDE_DAY)
    assert "09:45-16:45 OVERRIDE" in r.stdout


def test_924_a_regular_day_keeps_15_50_and_the_knobs_still_work(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "SHORT", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_STOP_AFTER_CLOSE_MIN="7"
    )
    assert r.returncode == 0, r.stdout
    assert "TENANT_STOP_AT=15:52" in _runner_out(env, "short", _OPEN_DAY)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OVERRIDE_DAY, CP3_DAILY_STOP_AT="14:00")
    assert r.returncode == 0, r.stdout
    assert "TENANT_STOP_AT=14:00" in _runner_out(env, "long", _OVERRIDE_DAY)


def test_924_an_unreadable_session_window_is_a_failure_not_a_run(env: Env) -> None:
    _data_parents(env)
    cfg = env.main / "config/tos_probes/cp3-live-producer.yaml"
    cfg.write_text(_PRODUCER_CONFIG.replace("CONTINUOUS", "NOPE"), encoding="utf-8")
    _git("commit", "-qam", "break the phase", cwd=env.main)
    _git("push", "-q", "origin", "HEAD:main", cwd=env.main)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 2, r.stdout
    assert "stop time not derivable" in r.stdout
    assert not (
        env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    ).exists()


def test_924_preflight_shows_the_dated_window_and_stop(env: Env) -> None:
    r = env.daily("LONG", "--preflight", _OVERRIDE_DAY)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "09:45-16:45 OVERRIDE" in r.stdout and "stop_at=16:50" in r.stdout
    r = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert "08:45-15:45 regular" in r.stdout and "stop_at=15:50" in r.stdout


def test_normal_sigterm_end_is_not_a_failure(env: Env) -> None:
    _data_parents(env)
    r = env.daily("SHORT", CP3_DAILY_TODAY=_OPEN_DAY, CP3_TEST_STUB_RC="143")
    assert r.returncode == 143
    assert "정상" in r.stdout and "실패" not in r.stdout


@pytest.mark.parametrize("rc", ["3", "4", "5", "1"])
def test_runner_failure_alerts(env: Env, rc: str) -> None:
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY, CP3_TEST_STUB_RC=rc)
    assert r.returncode == int(rc)
    assert f"일일 세션 실패 ({_OPEN_DAY}) rc={rc}" in r.stdout


def test_one_session_per_day_and_old_worktrees_are_cleared(env: Env) -> None:
    _data_parents(env)
    assert env.daily("LONG", CP3_DAILY_TODAY="2026-10-23").returncode == 0
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "removed old worktree" in r.stdout
    assert not (env.state / "measure/wt-cp3-long-20261023").exists()
    again = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert again.returncode == 2
    assert "already exists" in again.stdout and "실패" in again.stdout


def test_missing_data_parent_is_refused_with_an_alert(env: Env) -> None:
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 2
    assert "data parent missing" in r.stdout and "notify-body" in r.stdout
    assert not (env.state / "cp3-sessions").exists()


def test_a_held_lock_is_a_failure_not_a_second_session(env: Env) -> None:
    _data_parents(env)
    env.locks.mkdir()
    with open(env.locks / "cp3-long-tenant-daily.wrapper.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 75
    assert "lock busy" in r.stdout and "실패" in r.stdout
    assert not (env.state / "cp3-sessions").exists()
    assert env.daily("SHORT", CP3_DAILY_TODAY=_OPEN_DAY).returncode == 0


def test_bad_arguments(env: Env) -> None:
    assert env.daily().returncode == 2
    assert env.daily("BOTH").returncode == 2
    assert env.daily("LONG", "--now").returncode == 2


def test_preflight_reports_the_roll_and_writes_nothing(env: Env) -> None:
    _data_parents(env)
    (env.state / "cp3-setup-d-long-data/A05611").mkdir()
    before = sorted(
        p.relative_to(env.tmp) for p in env.tmp.rglob("*") if ".git" not in p.parts
    )

    r11 = env.daily("LONG", "--preflight", "2026-11-12")
    assert r11.returncode == 0, r11.stdout + r11.stderr
    assert "market=OPEN" in r11.stdout and "instrument=A05611" in r11.stdout
    assert "present (continues)" in r11.stdout

    r13 = env.daily("LONG", "--preflight", "2026-11-13")
    assert "instrument=A05612" in r13.stdout
    assert "absent (first session genesis)" in r13.stdout

    closed = env.daily("SHORT", "--preflight", _HOLIDAY)
    assert "market=CLOSED" in closed.stdout

    after = sorted(
        p.relative_to(env.tmp) for p in env.tmp.rglob("*") if ".git" not in p.parts
    )
    assert after == before


def _assert_alerted_failure(r: subprocess.CompletedProcess[str], rc: int = 2) -> None:
    assert r.returncode == rc, r.stdout + r.stderr
    assert "SKIP" not in r.stdout
    assert "일일 세션 실패" in r.stdout and "notify-body" in r.stdout


def test_b1_a_python_that_cannot_import_yaml_is_a_failure_not_a_skip(env: Env) -> None:
    _data_parents(env)
    py = env.main / ".venv/bin/python"
    py.unlink()
    _write(py, _NO_YAML_PYTHON, 0o755)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    _assert_alerted_failure(r)
    assert "holiday check failed (rc=1)" in r.stdout
    # §7.2 좌표 규율: the gate's own output reaches the CRON LOG, never the telegram
    # body — an unexpected fault there can carry a broker error body with it.
    assert "market-open check output (rc=1): " in r.stdout
    assert "ModuleNotFoundError" in r.stdout
    assert "ModuleNotFoundError" not in r.stdout.split("notify-body: ", 1)[1]
    assert not (env.state / "cp3-sessions").exists()
    assert not (
        env.state / f"measure/wt-cp3-long-{_OPEN_DAY.replace('-', '')}"
    ).exists()
    pre = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert pre.returncode == 2 and "market=" not in pre.stdout


def test_b1_an_impossible_date_is_a_failure_not_a_skip(env: Env) -> None:
    _data_parents(env)
    _assert_alerted_failure(env.daily("SHORT", CP3_DAILY_TODAY="2026-02-30"))
    assert env.daily("SHORT", "--preflight", "2026-02-30").returncode == 2


def test_1143_a_calendar_without_this_years_holidays_runs_the_day(env: Env) -> None:
    """#1143: 2027-01-04 against 2026-only holidays used to be an ALERTED refusal, so"""
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY="2027-01-04")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "일일 세션 실패" not in r.stdout
    assert "market closed" not in r.stdout
    # No credential file is reachable from this hermetic tree, so the gate takes the
    # fallback the old refusal replaced: an unlisted weekday is a trading day.
    assert "market open on 2027-01-04" in r.stdout
    assert "calendar fallback" in r.stdout
    assert (env.state / "cp3-sessions/long-20270104").is_dir()
    pre = env.daily("LONG", "--preflight", "2027-01-04")
    assert pre.returncode == 0 and "market=OPEN" in pre.stdout


def test_1143_the_gate_asks_no_broker_on_a_weekend_or_a_listed_holiday(
    env: Env,
) -> None:
    """A closed day costs no KIS call and writes no answer file (KIS: 「1일 1회」)."""
    _data_parents(env)
    for day in (_HOLIDAY, "2026-10-24"):
        r = env.daily("SHORT", CP3_DAILY_TODAY=day)
        assert f"market closed on {day} (source=calendar · " in r.stdout
        assert "SKIP" in r.stdout
        # No telegram: the operator already knows about a weekend or a listed holiday.
        assert "notify-body" not in r.stdout
    assert not (env.state / "market-open").exists()


def _cache_closed(env: Env, day: str) -> Path:
    """Pre-seed the day's broker answer as `N`, so the gate takes it without a call."""
    cache = env.state / "market-open"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"{day.replace('-', '')}.json"
    path.write_text(
        json.dumps({"bass_dt": day.replace("-", ""), "opnd_yn": "N"}),
        encoding="utf-8",
    )
    return path


def test_1143_an_unlisted_broker_closure_telegrams_once_for_the_whole_host(
    env: Env,
) -> None:
    """A weekday KRX did not open and no calendar lists: every tenant SKIPs silently,"""
    _data_parents(env)
    _cache_closed(env, _OPEN_DAY)
    marker = env.state / f"market-open/{_OPEN_DAY.replace('-', '')}.notified"

    first = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert first.returncode == 0, first.stdout + first.stderr
    assert f"market closed on {_OPEN_DAY} (source=broker · " in first.stdout
    assert "opnd_yn=N" in first.stdout and "SKIP" in first.stdout
    assert "일일 세션 실패" not in first.stdout
    assert "KIS 휴장 응답, 달력에 없음" in first.stdout
    assert marker.is_file()
    assert not (env.state / "cp3-sessions").exists()

    # The second tenant of the day: same SKIP, no second message.
    second = env.daily("SHORT", CP3_DAILY_TODAY=_OPEN_DAY)
    assert second.returncode == 0, second.stdout + second.stderr
    assert f"market closed on {_OPEN_DAY} (source=broker · " in second.stdout
    assert "이미 보냈다" in second.stdout
    assert "notify-body" not in second.stdout

    # The body carries the date, the cache path and the recovery — no gate output.
    body = first.stdout.split("notify-body: ", 1)[1]
    assert _OPEN_DAY in body
    assert f"{env.state}/market-open/{_OPEN_DAY.replace('-', '')}.json" in body
    assert "opnd_yn 을 Y 로" in body and "--catch-up" in body

    # Read-only: `--preflight` reports CLOSED and spends no message of its own.
    marker.unlink()
    pre = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert pre.returncode == 0 and "market=CLOSED" in pre.stdout
    assert not marker.exists()
    assert "notify-body" not in pre.stdout


def test_n1_a_non_kst_host_zone_is_refused_at_run_time(env: Env) -> None:
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY, TZ="UTC")
    _assert_alerted_failure(r)
    assert "not +0900" in r.stdout
    assert not (env.state / "cp3-sessions").exists()


def test_n4_the_hand_lines_outer_lock_does_not_block_the_new_wrapper(env: Env) -> None:
    _data_parents(env)
    env.locks.mkdir()
    with open(env.locks / "cp3-long-tenant-daily.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout


def test_n4_a_failed_wrapper_install_rolls_the_crontab_back(env: Env) -> None:
    env.crontab.write_text(_OTHER_LINES + _LEGACY_LINES, encoding="utf-8")
    env.dest_dir.mkdir(parents=True)
    old = env.dest_dir / "run-cp3-tenant-daily.sh"
    old.write_text("#!/bin/bash\necho hand-made\n", encoding="utf-8")
    r = env.install("--apply", FAKE_INSTALL_FAIL="1")
    assert r.returncode == 2
    assert "rolled back crontab" in r.stderr
    assert env.crontab.read_text(encoding="utf-8") == _OTHER_LINES + _LEGACY_LINES
    assert old.read_text(encoding="utf-8") == "#!/bin/bash\necho hand-made\n"


def test_n5_missing_credentials_are_logged_as_a_failed_notify(env: Env) -> None:
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOTIFY="1")
    assert r.returncode == 2
    assert (
        "telegram notify FAILED: TELEGRAM_BRIEFING_BOT_TOKEN and TELEGRAM_BRIEFING_CHAT_ID missing"
        in r.stdout
    )


def test_n5_curl_treats_http_errors_as_failure() -> None:
    text = (_REPO_ROOT / _WRAPPER_REL).read_text(encoding="utf-8")
    assert "curl --fail " in text


@pytest.mark.parametrize("apply", [False, True])
def test_n6_a_crontab_read_error_aborts_instead_of_wiping(
    env: Env, apply: bool
) -> None:
    env.crontab.write_text(_OTHER_LINES, encoding="utf-8")
    args = ("--apply",) if apply else ()
    r = env.install(
        *args, FAKE_CRONTAB_LIST_ERR="crontab: cannot open spool: Permission denied"
    )
    assert r.returncode == 2
    assert "crontab -l failed" in r.stderr
    assert env.crontab.read_text(encoding="utf-8") == _OTHER_LINES
    assert not Path(f"{env.crontab}.writes").exists()


def test_n6_no_crontab_at_all_is_an_empty_crontab(env: Env) -> None:
    r = env.install("--apply")
    assert r.returncode == 0, r.stderr
    assert "# BEGIN CP3_TENANT_DAILY" in env.crontab.read_text(encoding="utf-8")


def _stock_session(
    env: Env, day: str, run: int = 1, *, symbol: str = _STOCK_LEGACY_SYMBOL
) -> Path:
    name = f"{_stock_lc(symbol)}-r{run}-{day.replace('-', '')}"
    return env.state / "cp3-sessions" / name


def _stock_wt(
    env: Env, day: str, run: int = 1, *, symbol: str = _STOCK_LEGACY_SYMBOL
) -> Path:
    name = f"wt-cp3-{_stock_lc(symbol)}-r{run}-{day.replace('-', '')}"
    return env.state / "measure" / name


def test_stock_open_day_hands_the_runner_the_env_examples_tenant_values(
    env: Env,
) -> None:
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    session = _stock_session(env, _OPEN_DAY)
    out = (session / "runner.out").read_text(encoding="utf-8")
    for expected in (
        "TENANT_TREE=cp3-setup-d-stock-005930",
        "TENANT_DIRECTION=LONG",
        "TENANT_INSTRUMENT=005930",
        "TENANT_ENVIRONMENT_LABEL=paper",
        "TENANT_STOP_AT=15:40",
        f"TENANT_DATA_PARENT={env.state}/cp3-setup-d-stock-005930-data",
        f"TENANT_CUSTODY_ROOT={env.state}/cp3-setup-d-stock-custody",
        f"TENANT_KIS_MOCK_TRANSPORT_CONFIG={env.state}/cp3-setup-d-stock-ops/kis_mock_transport.yaml",
        f"TENANT_ENV_FILE={env.main}/.env.mock",
        f"TENANT_LOG={session}/session.log",
        f"TENANT_RENDER_OUT={session}/render",
        f"TENANT_JOURNAL={session}/journal.jsonl",
        f"TENANT_PRODUCER_SESSION_DIR={session}/producer",
        f"TENANT_PRODUCER_CONFIG={_stock_wt(env, _OPEN_DAY)}"
        "/config/tos_probes/cp3-live-producer-stock-005930.yaml",
    ):
        assert expected in out, out
    assert (session / "runner.pid").read_text(encoding="utf-8").strip().isdigit()
    # No account fingerprint here, so step 6c ends «모름» — and #1359: the day's
    # last line carries that instead of «정상».
    assert "일일 세션 종료" in r.stdout
    assert "종료 점검: 잔고를 확인하지 못했다 (모름) rc=2" in r.stdout
    assert _git("rev-parse", "HEAD", cwd=_stock_wt(env, _OPEN_DAY)) == _git(
        "rev-parse", "origin/main", cwd=env.main
    )


def test_stock_the_standing_approval_is_written_after_render_ok(env: Env) -> None:
    """#955: without today's standing approval the flow stops at step 4 and the"""
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "write-standing-approval rc=0" in r.stdout
    session = _stock_session(env, _OPEN_DAY)
    assert env.approval_argv.read_text(encoding="utf-8").splitlines() == [
        "write-standing-approval",
        "--config-dir",
        f"{session}/render",
        "--custody-root",
        f"{env.state}/cp3-setup-d-stock-custody",
        "--environment-label",
        "paper",
        "--trading-date",
        _OPEN_DAY,
    ]
    assert (session / "approval.out").exists()


def test_stock_no_approval_when_the_session_ends_before_render_ok(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_TEST_STUB_NO_RENDER="1",
        CP3_TEST_STUB_RC="3",
    )
    assert r.returncode == 3, r.stdout
    assert not env.approval_argv.exists()
    assert "write-standing-approval rc=" not in r.stdout
    assert "render ok 전에 끝났다" in r.stdout
    assert f"일일 세션 실패 ({_OPEN_DAY}) rc=3" in r.stdout


def test_stock_a_session_that_never_renders_alerts_and_keeps_running(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_TEST_STUB_NO_RENDER="1",
        CP3_TEST_STUB_SLEEP_S="6",
    )
    assert r.returncode == 0, r.stdout
    assert not env.approval_argv.exists()
    assert "no 'render ok' within 3s" in r.stdout
    assert "상시 승인 못 씀" in r.stdout


def test_stock_a_failed_approval_write_alerts_but_does_not_kill_the_session(
    env: Env,
) -> None:
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY, FAKE_APPROVAL_RC="1")
    assert r.returncode == 0, r.stdout
    assert "write-standing-approval rc=1" in r.stdout
    assert "상시 승인 쓰기 실패" in r.stdout and "notify-body" in r.stdout
    # No account fingerprint here either: step 6c is «모름» and #1359 puts it on
    # the last line in place of «정상». The approval failure still does not fail
    # the session, which is what this test is about.
    assert "일일 세션 종료" in r.stdout
    assert "종료 점검: 잔고를 확인하지 못했다 (모름) rc=2" in r.stdout


def test_stock_a_transport_key_missing_from_the_operation_file_is_refused(
    env: Env,
) -> None:
    """The 10-30 r1 failure: #979 added `app_key_request_wait_budget_ms` on 10-28,"""
    _data_parents(env)
    path = env.state / "cp3-setup-d-stock-ops/kis_mock_transport.yaml"
    kept = [
        ln
        for ln in path.read_text(encoding="utf-8").splitlines()
        if not ln.startswith("app_key_request_wait_budget_ms:")
    ]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 2, r.stdout
    assert "운영 전송 설정 키가 정본" in r.stdout and "notify-body" in r.stdout
    assert "app_key_request_wait_budget_ms:" in r.stdout
    assert not _stock_session(env, _OPEN_DAY).exists()
    assert not _stock_wt(env, _OPEN_DAY).exists()
    assert not env.approval_argv.exists()


def test_stock_a_missing_transport_config_is_refused_not_skipped(env: Env) -> None:
    _data_parents(env)
    (env.state / "cp3-setup-d-stock-ops/kis_mock_transport.yaml").unlink()
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 2, r.stdout
    assert "SKIP" not in r.stdout
    assert (
        "전송 설정 키 대조 실패" in r.stdout and "transport config missing" in r.stdout
    )
    assert not _stock_wt(env, _OPEN_DAY).exists()


def test_stock_holiday_is_a_silent_skip(env: Env) -> None:
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_HOLIDAY)
    assert r.returncode == 0, r.stdout
    assert "SKIP" in r.stdout
    assert "notify-body" not in r.stdout
    assert not (env.state / "cp3-sessions").exists()
    assert not _stock_wt(env, _HOLIDAY).exists()
    assert not env.approval_argv.exists()


def test_stock_924_a_dated_override_moves_the_stop_with_the_stock_close(
    env: Env,
) -> None:
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OVERRIDE_DAY)
    assert r.returncode == 0, r.stdout
    out = (_stock_session(env, _OVERRIDE_DAY) / "runner.out").read_text(
        encoding="utf-8"
    )
    assert "TENANT_STOP_AT=16:40" in out
    assert "10:00-16:30 OVERRIDE" in r.stdout


def test_stock_924_the_approval_wait_grows_with_the_dated_open_delay(
    env: Env,
) -> None:
    """review-1021 r1 HIGH: `render ok` follows the OPEN — the runner's first-row"""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OVERRIDE_DAY,
        CP3_DAILY_APPROVAL_WAIT_TRIES="1",
        CP3_DAILY_APPROVAL_WAIT_SLEEP_S="1",
        CP3_TEST_STUB_RENDER_AFTER_S="3",
    )
    assert r.returncode == 0, r.stdout
    assert "개장이 정규보다 3600s 늦다" in r.stdout
    assert "상시 승인 대기를 3601s 로 늘린다" in r.stdout
    assert "no 'render ok' within" not in r.stdout
    assert "write-standing-approval rc=0" in r.stdout
    assert env.approval_argv.exists()


def test_stock_924_a_regular_day_keeps_the_fixed_approval_wait(env: Env) -> None:
    """The other half of the pair: a regular day's delay is 0, so the bound is the"""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_APPROVAL_WAIT_TRIES="1",
        CP3_DAILY_APPROVAL_WAIT_SLEEP_S="1",
        CP3_TEST_STUB_RENDER_AFTER_S="3",
    )
    assert r.returncode == 0, r.stdout
    assert "개장이 정규보다" not in r.stdout
    assert "no 'render ok' within 1s" in r.stdout
    assert not env.approval_argv.exists()


def test_1353_a_leading_zero_approval_wait_still_writes_the_approval(
    env: Env,
) -> None:
    """대기 횟수는 더해지고 곱해진다 — `08` 이면 래퍼가 승인을 쓰기 전에 끝나서, 세션은
    떴고 그날 승인은 없으며(송신 0) 그렇다는 알림조차 나가지 않는다.
    """
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OVERRIDE_DAY,
        CP3_DAILY_APPROVAL_WAIT_TRIES="08",
        CP3_DAILY_APPROVAL_WAIT_SLEEP_S="10",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "value too great for base" not in r.stdout + r.stderr
    # 8 + 3600/10 = 368 번 × 10s. 8 진수로 읽혔다면 이 줄에 닿기 전에 끝났다.
    assert "상시 승인 대기를 3680s 로 늘린다" in r.stdout
    assert "write-standing-approval rc=0" in r.stdout
    assert env.approval_argv.exists()


def test_stock_one_session_per_day_and_old_worktrees_are_cleared(env: Env) -> None:
    _data_parents(env)
    assert env.daily("STOCK", CP3_DAILY_TODAY="2026-10-23").returncode == 0
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "removed old worktree" in r.stdout
    assert not _stock_wt(env, "2026-10-23").exists()
    again = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert again.returncode == 2
    assert "already exists" in again.stdout and "실패" in again.stdout


def test_stock_holds_its_own_lock(env: Env) -> None:
    _data_parents(env)
    env.locks.mkdir(exist_ok=True)
    with open(env.locks / "cp3-stock-tenant-daily.wrapper.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
        assert env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY).returncode == 0
    assert r.returncode == 75
    assert "lock busy" in r.stdout and "실패" in r.stdout
    assert not _stock_session(env, _OPEN_DAY).exists()


_EXTRA_STOCK_SYMBOLS = tuple(
    symbol for symbol in _STOCK_SYMBOLS if symbol != _STOCK_LEGACY_SYMBOL
)


def test_the_runner_declares_more_than_one_stock_symbol() -> None:
    """The directive's own shape: three slots need three symbols, all distinct."""
    assert len(_STOCK_SYMBOLS) >= 3, _STOCK_SYMBOLS
    assert len(set(_STOCK_SYMBOLS)) == len(_STOCK_SYMBOLS), _STOCK_SYMBOLS
    assert _STOCK_LEGACY_SYMBOL in _STOCK_SYMBOLS, _STOCK_SYMBOLS
    assert all(re.fullmatch(r"[0-9]{6}", s) for s in _STOCK_SYMBOLS), _STOCK_SYMBOLS


@pytest.mark.parametrize("symbol", _EXTRA_STOCK_SYMBOLS)
def test_stock_symbol_runs_with_its_own_tree_producer_leaf_and_custody(
    env: Env, symbol: str
) -> None:
    """`STOCK:<symbol>` is a tenant of its own, down to the custody root."""
    _data_parents(env)
    r = env.daily(f"STOCK:{symbol}", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    session = _stock_session(env, _OPEN_DAY, symbol=symbol)
    out = (session / "runner.out").read_text(encoding="utf-8")
    suffix = _stock_host_suffix(symbol)
    for expected in (
        f"TENANT_TREE=cp3-setup-d-stock-{symbol}",
        f"TENANT_INSTRUMENT={symbol}",
        "TENANT_DIRECTION=LONG",
        "TENANT_STOP_AT=15:40",
        f"TENANT_DATA_PARENT={env.state}/cp3-setup-d-stock-{symbol}-data",
        f"TENANT_CUSTODY_ROOT={env.state}/cp3-setup-d-stock{suffix}-custody",
        f"TENANT_KIS_MOCK_TRANSPORT_CONFIG={env.state}"
        f"/cp3-setup-d-stock{suffix}-ops/kis_mock_transport.yaml",
        f"TENANT_LOG={session}/session.log",
        f"TENANT_PRODUCER_CONFIG={_stock_wt(env, _OPEN_DAY, symbol=symbol)}"
        f"/config/tos_probes/cp3-live-producer-stock-{symbol}.yaml",
    ):
        assert expected in out, out
    argv = env.approval_argv.read_text(encoding="utf-8").split("\n")
    assert (
        argv[argv.index("--custody-root") + 1]
        == f"{env.state}/cp3-setup-d-stock{suffix}-custody"
    ), argv
    assert argv[argv.index("--config-dir") + 1] == f"{session}/render", argv
    assert not _stock_session(env, _OPEN_DAY).exists()


def test_each_stock_tenant_gets_its_own_boot_stagger(env: Env) -> None:
    """One app key, one token a minute — so the BOOTS are spread, not the cron minutes."""
    _data_parents(env)
    offsets: dict[str, int] = {}
    for index, symbol in enumerate(_STOCK_SYMBOLS):
        argument = "STOCK" if symbol == _STOCK_LEGACY_SYMBOL else f"STOCK:{symbol}"
        r = env.daily(argument, CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_BOOT_OFFSET_S="7")
        assert r.returncode == 0, r.stdout
        out = (_stock_session(env, _OPEN_DAY, symbol=symbol) / "runner.out").read_text(
            encoding="utf-8"
        )
        (line,) = [
            ln for ln in out.splitlines() if ln.startswith("TENANT_BOOT_DELAY_S=")
        ]
        offsets[symbol] = int(line.split("=", 1)[1])
        assert f"boot_delay={offsets[symbol]}s" in r.stdout, r.stdout
        assert offsets[symbol] == index * 7, (symbol, index, offsets)
    assert offsets[_STOCK_SYMBOLS[0]] == 0, offsets
    assert len(set(offsets.values())) == len(offsets), offsets


def test_the_default_boot_offset_clears_the_kis_token_minute() -> None:
    """70 s = KIS's own one-token-per-minute window plus room to reach the first token use."""
    text = (_REPO_ROOT / "tools/tos_cp3/runners/cp3_tenant_daily.sh").read_text("utf-8")
    match = re.search(
        r"^\s*BOOT_OFFSET_S=\$\{CP3_DAILY_BOOT_OFFSET_S:-([0-9]+)\}", text, re.M
    )
    assert match is not None, "BOOT_OFFSET_S default not found — did the runner move?"
    assert int(match.group(1)) >= 60, match.group(1)


def test_1353_a_leading_zero_boot_offset_cannot_stop_the_morning(env: Env) -> None:
    """`$((1 * 08))` 은 «value too great for base» 이고 그 오류는 비대화형 bash 를 그
    자리에서 끝낸다 — tenant `case` 안이라 그 아침 세션이 **아예 뜨지 않는다**.
    """
    _data_parents(env)
    symbol = _STOCK_SYMBOLS[1]
    r = env.daily(
        f"STOCK:{symbol}",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_BOOT_OFFSET_S="08",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "value too great for base" not in r.stdout + r.stderr
    assert "boot_delay=8s" in r.stdout
    assert _stock_session(env, _OPEN_DAY, symbol=symbol).is_dir()


def test_bare_stock_and_the_legacy_symbol_are_ONE_tenant(env: Env) -> None:
    """Two spellings may never become two sessions on one trading day."""
    _data_parents(env)
    assert env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY).returncode == 0
    again = env.daily(f"STOCK:{_STOCK_LEGACY_SYMBOL}", CP3_DAILY_TODAY=_OPEN_DAY)
    assert again.returncode == 2, again.stdout
    assert "already exists — refusing (one session per day)" in again.stdout


@pytest.mark.parametrize("symbol", _EXTRA_STOCK_SYMBOLS)
def test_each_stock_tenant_holds_its_own_lock(env: Env, symbol: str) -> None:
    """One tenant's running session must not stop another symbol's from starting."""
    _data_parents(env)
    env.locks.mkdir(exist_ok=True)
    lock = env.locks / f"cp3-{_stock_lc(symbol)}-tenant-daily.wrapper.lock"
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = env.daily(f"STOCK:{symbol}", CP3_DAILY_TODAY=_OPEN_DAY)
        assert env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY).returncode == 0
    assert held.returncode == 75
    assert "lock busy" in held.stdout
    assert not _stock_session(env, _OPEN_DAY, symbol=symbol).exists()


@pytest.mark.parametrize(
    ("argument", "needle"),
    [
        ("STOCK:999999", "unknown stock symbol '999999'"),
        ("STOCK:", "unknown stock symbol ''"),
        ("STOCKfoo", "usage:"),
    ],
)
def test_a_stock_argument_that_names_no_tenant_is_refused_and_writes_nothing(
    env: Env, argument: str, needle: str
) -> None:
    _data_parents(env)
    before = sorted(
        p.relative_to(env.tmp) for p in env.tmp.rglob("*") if ".git" not in p.parts
    )
    r = env.daily(argument, CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 2, r.stdout
    assert needle in r.stderr, r.stderr
    after = sorted(
        p.relative_to(env.tmp) for p in env.tmp.rglob("*") if ".git" not in p.parts
    )
    assert after == before


@pytest.mark.parametrize("symbol", _EXTRA_STOCK_SYMBOLS)
def test_stock_symbol_preflight_names_its_own_leaf_and_transport(
    env: Env, symbol: str
) -> None:
    _data_parents(env)
    r = env.daily(f"STOCK:{symbol}", "--preflight", _OPEN_DAY)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"instrument={symbol}" in r.stdout
    assert f"{env.state}/cp3-setup-d-stock-{symbol}-data/{symbol}" in r.stdout
    suffix = _stock_host_suffix(symbol)
    assert f"cp3-setup-d-stock{suffix}-ops/kis_mock_transport.yaml" in r.stdout


def test_preflight_refuses_an_env_example_that_hardcodes_a_symbol(env: Env) -> None:
    """The symbol flows argument -> TOS_STOCK_SYMBOL -> TENANT_INSTRUMENT, once."""
    _data_parents(env)
    rel = "tools/tos_cp3/runners/stock-mock-session.env.example"
    path = env.main / rel
    before = path.read_text(encoding="utf-8")
    after = before.replace(
        f"TENANT_INSTRUMENT={_SYMBOL_REF}", "TENANT_INSTRUMENT=005930"
    )
    assert (
        after != before
    ), "the env example no longer sets TENANT_INSTRUMENT to the reference"
    path.write_text(after, encoding="utf-8")
    _git("commit", "-q", "-am", "pin a symbol", cwd=env.main)
    _git("push", "-q", "origin", "main", cwd=env.main)
    _git("fetch", "-q", "origin", cwd=env.main)
    r = env.daily("STOCK:000660", "--preflight", _OPEN_DAY)
    assert r.returncode == 2, r.stdout
    assert f"not {_SYMBOL_REF}" in r.stdout, r.stdout


def test_stock_preflight_reports_the_window_leaf_and_transport_keys(env: Env) -> None:
    _data_parents(env)
    before = sorted(
        p.relative_to(env.tmp) for p in env.tmp.rglob("*") if ".git" not in p.parts
    )
    r = env.daily("STOCK", "--preflight", _OPEN_DAY)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"krx-stock CONTINUOUS {_OPEN_DAY} 09:00-15:30 regular" in r.stdout
    assert "stop_at=15:40" in r.stdout
    assert "market=OPEN" in r.stdout and "instrument=005930" in r.stdout
    assert f"leaf {env.state}/cp3-setup-d-stock-005930-data/005930" in r.stdout
    assert "transport config keys = 정본" in r.stdout
    assert "standing approval slot free" in r.stdout
    assert f"session dir {_stock_session(env, _OPEN_DAY)}" in r.stdout
    assert f"worktree {_stock_wt(env, _OPEN_DAY)}" in r.stdout

    closed = env.daily("STOCK", "--preflight", _HOLIDAY)
    assert closed.returncode == 0 and "market=CLOSED" in closed.stdout

    override = env.daily("STOCK", "--preflight", _OVERRIDE_DAY)
    assert "10:00-16:30 OVERRIDE" in override.stdout
    assert "stop_at=16:40" in override.stdout

    after = sorted(
        p.relative_to(env.tmp) for p in env.tmp.rglob("*") if ".git" not in p.parts
    )
    assert after == before


def test_stock_preflight_names_a_transport_key_difference_without_refusing(
    env: Env,
) -> None:
    _data_parents(env)
    _stock_host_state(env, transport="mode: live\nonly_key: 1\n")
    r = env.daily("STOCK", "--preflight", _OPEN_DAY)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "keys DIFFER" in r.stdout and "a run would refuse" in r.stdout
    assert "only_key:" in r.stdout
    assert "market=OPEN" in r.stdout


def test_stock_1031_yesterdays_approval_is_archived_before_the_runner(
    env: Env,
) -> None:
    _data_parents(env)
    stale = _write_approval(env, _approval_doc("20261023"))
    stale_bytes = stale.read_bytes()
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "archived the 20261023 standing approval" in r.stdout
    assert not stale.exists()
    archived = env.state / _ARCHIVE_REL / "standing-session.20261023.yaml"
    assert archived.read_bytes() == stale_bytes
    assert not list((env.state / _APPROVAL_REL).parent.iterdir())
    assert "write-standing-approval rc=0" in r.stdout
    argv = env.approval_argv.read_text(encoding="utf-8").splitlines()
    assert argv[-2:] == ["--trading-date", _OPEN_DAY]
    assert "--replace" not in argv


def test_stock_1031_todays_approval_is_kept_and_not_rewritten(env: Env) -> None:
    """A manual RUN=2 restart: the slot already carries today, so it stays and the"""
    _data_parents(env)
    mine = _write_approval(env, _approval_doc(_OPEN_DAY.replace("-", "")))
    kept = mine.read_bytes()
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "already carries today" in r.stdout and "쓰지 않는다" in r.stdout
    assert mine.read_bytes() == kept
    assert not (env.state / _ARCHIVE_REL).exists()
    assert not env.approval_argv.exists()
    assert "write-standing-approval rc=" not in r.stdout


def test_stock_1031_an_archive_name_collision_gets_a_suffix(env: Env) -> None:
    _data_parents(env)
    archive = env.state / _ARCHIVE_REL
    archive.mkdir(mode=0o700, parents=True)
    taken = archive / "standing-session.20261023.yaml"
    taken.write_text("already archived under that name\n", encoding="utf-8")
    _write_approval(env, _approval_doc("20261023"))
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert taken.read_text(encoding="utf-8") == "already archived under that name\n"
    suffixed = archive / "standing-session.20261023.1.yaml"
    assert "trading_date: '20261023'" in suffixed.read_text(encoding="utf-8")
    assert f"-> {suffixed}" in r.stdout


@pytest.mark.parametrize(
    "body",
    [
        "trading_date: 2026-10-23\n",
        "schema: tos-standing-session-approval/1\n",
        "- not: a mapping\n",
        "trading_date: '20261023'\n  bad: indent\n",
        "",
    ],
)
def test_stock_1031_an_unreadable_approval_file_is_refused(env: Env, body: str) -> None:
    """Not guessed at, not moved: a file this wrapper cannot read exactly is a file"""
    _data_parents(env)
    path = _write_approval(env, body)
    before = path.read_bytes()
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 2, r.stdout
    assert "상시 승인 파일을 읽을 수 없다" in r.stdout and "notify-body" in r.stdout
    assert path.read_bytes() == before
    assert not (env.state / _ARCHIVE_REL).exists()
    assert not env.approval_argv.exists()
    assert not _stock_session(env, _OPEN_DAY).exists()
    assert not _stock_wt(env, _OPEN_DAY).exists()


def test_stock_1031_low1_a_holiday_skips_before_the_operation_file_checks(
    env: Env,
) -> None:
    """review-1031 LOW-1: a weekday holiday skips silently even when both operation"""
    _data_parents(env)
    _stock_host_state(env, transport="mode: live\nonly_key: 1\n")
    _write_approval(env, "nonsense: [\n")
    r = env.daily("STOCK", CP3_DAILY_TODAY=_HOLIDAY)
    assert r.returncode == 0, r.stdout
    assert "SKIP" in r.stdout
    assert "notify-body" not in r.stdout
    assert "keys" not in r.stdout and "approval" not in r.stdout
    assert not (env.state / _ARCHIVE_REL).exists()


def test_stock_1031_preflight_names_the_slot_without_moving_anything(
    env: Env,
) -> None:
    _data_parents(env)
    stale = _write_approval(env, _approval_doc("20261023"))
    before = stale.read_bytes()
    r = env.daily("STOCK", "--preflight", _OPEN_DAY)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "standing approval slot carries 20261023" in r.stdout
    assert f"{env.state}/{_ARCHIVE_REL}/standing-session.20261023.yaml" in r.stdout
    assert stale.read_bytes() == before
    assert not (env.state / _ARCHIVE_REL).exists()

    _write_approval(env, _approval_doc(_OPEN_DAY.replace("-", "")))
    mine = env.daily("STOCK", "--preflight", _OPEN_DAY)
    assert f"slot already carries {_OPEN_DAY.replace('-', '')}" in mine.stdout

    _write_approval(env, "- not: a mapping\n")
    bad = env.daily("STOCK", "--preflight", _OPEN_DAY)
    assert bad.returncode == 0
    assert "slot not readable" in bad.stdout and "a run would refuse" in bad.stdout


@pytest.mark.parametrize("apply", [False, True])
def test_n6_a_begin_without_end_aborts(env: Env, apply: bool) -> None:
    broken = (
        _OTHER_LINES
        + "# BEGIN CP3_TENANT_DAILY (half-edited)\nCRON_TZ=Asia/Seoul\n0 3 * * 0 /x/keep-me.sh\n"
    )
    env.crontab.write_text(broken, encoding="utf-8")
    args = ("--apply",) if apply else ()
    r = env.install(*args)
    assert r.returncode == 2
    assert "without a matching" in r.stderr
    assert env.crontab.read_text(encoding="utf-8") == broken
    assert not Path(f"{env.crontab}.writes").exists()


_CATCHUP = (
    ("LONG", "long", 90, "08:38"),
    ("SHORT", "short", 240, "08:40"),
    ("STOCK", "stock", 390, "08:53"),
    ("STOCK:000660", "stock-000660", 540, "08:55"),
    ("STOCK:005380", "stock-005380", 690, "08:57"),
)


def test_1038_dry_run_shows_the_three_reboot_lines(env: Env) -> None:
    env.crontab.write_text(_OTHER_LINES, encoding="utf-8")
    r = env.install()
    assert r.returncode == 0, r.stderr
    dest = env.dest_dir / "run-cp3-tenant-daily.sh"
    for direction, lc, sleep_s, at in _CATCHUP:
        assert (
            f"+@reboot sleep {sleep_s}; /bin/bash {dest} {direction} --catch-up {at}"
            f" >> {env.state}/cp3-{lc}-tenant-daily.cron.log 2>&1"
            f" # cp3-{lc}-tenant-catchup" in r.stdout
        ), r.stdout
    assert env.crontab.read_text(encoding="utf-8") == _OTHER_LINES


def test_1038_apply_writes_them_in_the_block_and_remove_takes_them_with_it(
    env: Env,
) -> None:
    env.crontab.write_text(_OTHER_LINES, encoding="utf-8")
    assert env.install("--apply").returncode == 0
    tab = env.crontab.read_text(encoding="utf-8")
    body = tab.split("# BEGIN CP3_TENANT_DAILY", 1)[1].split("# END", 1)[0]
    reboot = [ln for ln in body.splitlines() if ln.startswith("@reboot")]
    assert len(reboot) == len(_CATCHUP), tab
    assert [ln.split("--catch-up ", 1)[1].split()[0] for ln in reboot] == [
        at for _, _, _, at in _CATCHUP
    ]
    sleeps = [int(ln.split("sleep ", 1)[1].split(";", 1)[0]) for ln in reboot]
    assert all(b - a >= 120 for a, b in zip(sleeps, sleeps[1:], strict=False)), sleeps
    assert all("%" not in ln for ln in reboot), reboot

    again = env.install("--apply")
    assert again.returncode == 0 and "crontab unchanged" in again.stdout

    assert env.install("--remove", "--apply").returncode == 0
    after = env.crontab.read_text(encoding="utf-8")
    assert "@reboot" not in after and "catchup" not in after
    assert after.startswith(_OTHER_LINES)


def test_1038_a_hand_installed_catchup_line_outside_the_block_is_dropped(
    env: Env,
) -> None:
    """Same rule as the 10-22 hand `-tenant-daily` lines: one direction, one line."""
    env.crontab.write_text(
        _OTHER_LINES + "@reboot sleep 60; /bin/bash /x/run-cp3-tenant-daily.sh LONG"
        " --catch-up 08:38 >> /x/l.log 2>&1 # cp3-long-tenant-catchup\n",
        encoding="utf-8",
    )
    assert env.install("--apply").returncode == 0
    tab = env.crontab.read_text(encoding="utf-8")
    assert "/x/l.log" not in tab
    assert tab.count("# cp3-long-tenant-catchup") == 1
    assert tab.startswith(_OTHER_LINES)


def test_a_hand_installed_per_symbol_stock_line_outside_the_block_is_dropped(
    env: Env,
) -> None:
    """The tag filter has to reach `cp3-stock-<6 digits>-tenant-*` too."""
    env.crontab.write_text(
        _OTHER_LINES + "55 8 * * 1-5 /bin/bash /x/run-cp3-tenant-daily.sh STOCK:000660"
        " >> /x/hand.log 2>&1 # cp3-stock-000660-tenant-daily\n"
        "@reboot sleep 60; /bin/bash /x/run-cp3-tenant-daily.sh STOCK:005380"
        " --catch-up 08:57 >> /x/hand2.log 2>&1 # cp3-stock-005380-tenant-catchup\n",
        encoding="utf-8",
    )
    assert env.install("--apply").returncode == 0
    tab = env.crontab.read_text(encoding="utf-8")
    assert "/x/hand.log" not in tab and "/x/hand2.log" not in tab
    assert tab.count("# cp3-stock-000660-tenant-daily") == 1
    assert tab.count("# cp3-stock-005380-tenant-catchup") == 1
    assert tab.startswith(_OTHER_LINES)


def test_1038_catchup_runs_the_session_the_reboot_missed(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    assert "재부팅 catch-up 기동" in r.stdout
    assert "TENANT_STOP_AT=15:50" in _runner_out(env, "long", _OPEN_DAY)
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


def test_1038_b_a_boot_before_the_regular_minute_does_nothing(env: Env) -> None:
    """The regular line is still going to fire, so the catch-up must not race it —"""
    _data_parents(env)
    r = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="08:20"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout and "08:38" in r.stdout
    assert "notify-body" not in r.stdout
    assert not (env.state / "cp3-sessions").exists()
    assert not (env.state / "measure").exists()


def test_1038_a_a_holiday_takes_the_wrappers_existing_silent_skip(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "SHORT", "--catch-up", "08:40", CP3_DAILY_TODAY=_HOLIDAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    assert "SKIP" in r.stdout and "notify-body" not in r.stdout
    assert not (env.state / "cp3-sessions").exists()


def test_1038_c_a_boot_past_the_stop_time_starts_nothing(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="15:50"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout and "15:50" in r.stdout
    assert "notify-body" not in r.stdout
    assert not (env.state / "cp3-sessions").exists()
    assert not (
        env.state / f"measure/wt-cp3-long-{_OPEN_DAY.replace('-', '')}"
    ).exists()


def test_1038_c_the_stop_bound_is_the_run_paths_own_derivation(env: Env) -> None:
    """#924 × #1038: 16:00 is past a regular day's 15:50 and inside the override"""
    _data_parents(env)
    regular = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="16:00"
    )
    assert regular.returncode == 0 and "CATCH-UP SKIP" in regular.stdout
    late = env.daily(
        "LONG",
        "--catch-up",
        "08:38",
        CP3_DAILY_TODAY=_OVERRIDE_DAY,
        CP3_DAILY_NOW="16:00",
    )
    assert late.returncode == 0, late.stdout
    assert "TENANT_STOP_AT=16:50" in _runner_out(env, "long", _OVERRIDE_DAY)


def test_1038_d_a_session_cut_by_a_mid_day_reboot_is_not_restarted(env: Env) -> None:
    """A second session on one day stays the operator's RUN=2 decision (§7.2-f)."""
    _data_parents(env)
    session = env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    session.mkdir(parents=True)
    (session / "runner.out").write_text("cut by the reboot\n", encoding="utf-8")
    r = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout and "RUN=2" in r.stdout
    assert "notify-body" not in r.stdout
    assert (session / "runner.out").read_text(encoding="utf-8") == "cut by the reboot\n"


def test_1038_d_a_still_running_session_is_a_quiet_skip_not_a_lock_alert(
    env: Env,
) -> None:
    """A catch-up that fires while the regular line's call is still running finds"""
    _data_parents(env)
    (env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}").mkdir(
        parents=True
    )
    env.locks.mkdir()
    with open(env.locks / "cp3-long-tenant-daily.wrapper.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = env.daily(
            "LONG",
            "--catch-up",
            "08:38",
            CP3_DAILY_TODAY=_OPEN_DAY,
            CP3_DAILY_NOW="09:10",
        )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout
    assert "lock busy" not in r.stdout and "notify-body" not in r.stdout


def test_1039_low1_a_lock_held_by_the_regular_run_is_a_quiet_skip(env: Env) -> None:
    """review-1039 LOW-1: the two can overlap for real — a boot at 08:36:30-08:37"""
    _data_parents(env)
    env.locks.mkdir()
    with open(env.locks / "cp3-long-tenant-daily.wrapper.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = env.daily(
            "LONG",
            "--catch-up",
            "08:38",
            CP3_DAILY_TODAY=_OPEN_DAY,
            CP3_DAILY_NOW="08:38",
        )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout and "lock held by the regular run" in r.stdout
    assert "lock busy" not in r.stdout and "notify-body" not in r.stdout
    assert not (env.state / "cp3-sessions").exists()
    assert not (env.state / "measure").exists()


@pytest.mark.parametrize("extra", ["LONG", "--preflight", _OPEN_DAY, "0"])
def test_1039_low2_an_argument_after_the_time_is_refused(env: Env, extra: str) -> None:
    """review-1039 LOW-2: a 4th word in the cron line is a typo, and half-reading it"""
    _data_parents(env)
    r = env.daily(
        "LONG",
        "--catch-up",
        "08:38",
        extra,
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_NOW="09:10",
    )
    assert r.returncode == 2, r.stdout
    assert f"unexpected argument '{extra}'" in r.stderr
    assert "usage:" in r.stderr
    assert not (env.state / "cp3-sessions").exists()


@pytest.mark.parametrize(
    "bad", ["", "8:38", "0838", "25:00", "08:60", "08:3x", "08:38:00", "08:38 "]
)
def test_1038_a_time_the_wrapper_cannot_read_exactly_is_refused(
    env: Env, bad: str
) -> None:
    _data_parents(env)
    r = env.daily(
        "LONG", "--catch-up", bad, CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 2, r.stdout
    assert "want HH:MM" in r.stderr
    assert not (env.state / "cp3-sessions").exists()


def test_1038_an_unreadable_now_override_is_refused(env: Env) -> None:
    """The test-only clock knob gets the same strictness — a mis-typed one would"""
    r = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="9:10"
    )
    assert r.returncode == 2 and "want HH:MM" in r.stderr


def test_1038_stock_a_late_start_still_writes_the_standing_approval(env: Env) -> None:
    """11-06 by hand: the STOCK session started at 09:13 and `render ok` came ~60 s"""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        "--catch-up",
        "08:53",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_NOW="09:13",
        CP3_TEST_STUB_RENDER_AFTER_S="1",
    )
    assert r.returncode == 0, r.stdout
    assert "재부팅 catch-up 기동" in r.stdout
    assert "write-standing-approval rc=0" in r.stdout
    assert env.approval_argv.read_text(encoding="utf-8").splitlines()[-1] == _OPEN_DAY
    out = (_stock_session(env, _OPEN_DAY) / "runner.out").read_text(encoding="utf-8")
    assert "TENANT_STOP_AT=15:40" in out


def test_1038_stock_a_catchup_that_skips_does_not_touch_the_approval_slot(
    env: Env,
) -> None:
    """The stop-time gate decides BEFORE the STOCK pre-runner steps: a catch-up that"""
    _data_parents(env)
    stale = _write_approval(env, _approval_doc("20261023"))
    before = stale.read_bytes()
    r = env.daily(
        "STOCK", "--catch-up", "08:53", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="15:40"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout and "notify-body" not in r.stdout
    assert stale.read_bytes() == before
    assert not (env.state / _ARCHIVE_REL).exists()
    assert not _stock_session(env, _OPEN_DAY).exists()


_SESSION_DAY = _OPEN_DAY.replace("-", "")


def _long_session_dir(env: Env) -> Path:
    return env.state / "cp3-sessions" / f"long-{_SESSION_DAY}"


def _env_paper(env: Env, value: str, *, eol: str = "\n") -> None:
    """$MAIN/.env.paper — what docker compose reads for the dashboard's mount."""
    (env.main / ".env.paper").write_text(
        f"COMPOSE_PROJECT_NAME=kis_paper{eol}TOS_OPERATOR_PROJECTION_DIR={value}{eol}",
        encoding="utf-8",
        newline="",
    )


def test_the_export_hook_skips_loudly_when_no_projection_dir_is_set(env: Env) -> None:
    """Unset variable is a SKIP with a reason, never a guessed destination."""
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "BARS EXPORT SKIPPED — TOS_OPERATOR_PROJECTION_DIR is unset" in r.stdout
    assert f"{env.main}/.env.paper does not set it" in r.stdout
    assert not env.export_argv.exists()
    assert "일일 세션 종료" in r.stdout


def test_1154_the_export_hook_reads_the_projection_dir_from_env_paper(
    env: Env,
) -> None:
    """#1154: the tenant cron carries no such variable, so every session SKIPPED."""
    _data_parents(env)
    _env_paper(env, str(env.projection))
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert f"projection dir read from {env.main}/.env.paper" in r.stdout
    assert env.export_argv.read_text(encoding="utf-8").splitlines() == [
        str(_long_session_dir(env)),
        "--out-dir",
        str(env.projection),
        "--state-dir",
        str(env.state),
    ]


def test_1154_an_explicit_projection_dir_wins_over_env_paper(env: Env) -> None:
    """A crontab line still decides; the file is only consulted when it is absent."""
    _data_parents(env)
    _env_paper(env, str(env.tmp / "from-env-paper"))
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        TOS_OPERATOR_PROJECTION_DIR=str(env.projection),
    )
    assert r.returncode == 0, r.stdout
    assert "projection dir read from" not in r.stdout
    argv = env.export_argv.read_text(encoding="utf-8")
    assert str(env.projection) in argv and "from-env-paper" not in argv


def test_1154_a_relative_value_in_env_paper_is_refused_like_any_other(
    env: Env,
) -> None:
    """The derived value goes through the same absolute-path guard."""
    _data_parents(env)
    _env_paper(env, "./data/tos_runtime")
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "is not absolute" in r.stdout
    assert not env.export_argv.exists()


@pytest.mark.parametrize(
    ("written", "eol"),
    [
        ("{p}", "\r\n"),
        ("{p} # the dashboard mount", "\n"),
        ('"{p}" # the dashboard mount', "\n"),
        ("'{p}'", "\n"),
        ("  {p}  ", "\n"),
    ],
    ids=["crlf", "inline-comment", "quoted-and-commented", "single-quoted", "padded"],
)
def test_1154_env_file_spelling_does_not_reach_the_exporter(
    env: Env, written: str, eol: str
) -> None:
    """An absolute path keeps a leading `/` through a CR or a comment, so the"""
    _data_parents(env)
    _env_paper(env, written.format(p=env.projection), eol=eol)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert env.export_argv.read_text(encoding="utf-8").splitlines()[1:3] == [
        "--out-dir",
        str(env.projection),
    ]


def test_1154_a_value_that_is_not_a_path_is_refused_not_created(env: Env) -> None:
    """Whitespace left after normalisation means a mis-typed line, not a path."""
    _data_parents(env)
    _env_paper(env, f"{env.projection} and more")
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "holds whitespace, a quote or '#'" in r.stdout
    assert "BARS EXPORT SKIPPED" in r.stdout
    assert not env.export_argv.exists()


def test_the_export_hook_skips_a_relative_projection_dir(env: Env) -> None:
    """A relative path resolves against cron's cwd, not the dashboard mount."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        TOS_OPERATOR_PROJECTION_DIR="./data/tos_runtime",
    )
    assert r.returncode == 0, r.stdout
    assert "is not absolute" in r.stdout
    assert not env.export_argv.exists()


def test_a_zero_ceiling_does_not_disable_the_export_timeout(env: Env) -> None:
    """`timeout 0s` means no timeout, so 0 falls back to the default ceiling."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        TOS_OPERATOR_PROJECTION_DIR=str(env.projection),
        CP3_BARS_CEILING_S="0",
    )
    assert r.returncode == 0, r.stdout
    assert "ceiling 120s" in r.stdout


def test_the_export_hook_runs_after_the_runner_and_keeps_the_session_rc(
    env: Env,
) -> None:
    """Enabled: it runs after the runner, with the session dir and the state root."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        TOS_OPERATOR_PROJECTION_DIR=str(env.projection),
    )
    assert r.returncode == 0, r.stdout
    assert env.export_argv.read_text(encoding="utf-8").splitlines() == [
        str(_long_session_dir(env)),
        "--out-dir",
        str(env.projection),
        "--state-dir",
        str(env.state),
    ]
    lines = r.stdout.splitlines()
    runner_rc = next(i for i, line in enumerate(lines) if "runner rc=" in line)
    export = next(i for i, line in enumerate(lines) if "BARS EXPORT session=" in line)
    assert runner_rc < export
    assert "END BARS EXPORT rc=0" in r.stdout
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


def test_a_failing_export_does_not_change_the_sessions_verdict(env: Env) -> None:
    """The one property that matters: the export's rc is logged and discarded."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        TOS_OPERATOR_PROJECTION_DIR=str(env.projection),
        FAKE_EXPORT_RC="2",
    )
    assert r.returncode == 0, r.stdout
    assert "END BARS EXPORT rc=2" in r.stdout
    assert "this rc does NOT change the session's" in r.stdout
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


def test_a_succeeding_export_does_not_mask_a_failing_session(env: Env) -> None:
    """A session that failed keeps ITS code, not the export's."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_TEST_STUB_RC="3",
        TOS_OPERATOR_PROJECTION_DIR=str(env.projection),
    )
    assert r.returncode == 3, r.stdout
    assert "END BARS EXPORT rc=0" in r.stdout
    assert "ABORT" in r.stdout


def test_a_hanging_export_is_bounded_and_still_not_fatal(env: Env) -> None:
    """A wedged export must not hold the cron wrapper's flock past midnight."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        TOS_OPERATOR_PROJECTION_DIR=str(env.projection),
        CP3_BARS_CEILING_S="1",
        FAKE_EXPORT_HANG_S="30",
    )
    assert r.returncode == 0, r.stdout
    assert "END BARS EXPORT rc=124" in r.stdout
    assert "일일 세션 종료" in r.stdout


def test_the_hook_adds_nothing_to_the_state_tree(env: Env) -> None:
    """It READS the 0700 state tree; the only thing it writes is its own log."""
    _data_parents(env)
    before = {p.name for p in env.state.iterdir()}
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        TOS_OPERATOR_PROJECTION_DIR=str(env.projection),
    )
    assert r.returncode == 0, r.stdout
    # `market-open` is the gate's day-answer cache and its own token cache (#1143) —
    # one directory, shared by every tenant on the host, and nothing else is new.
    assert {p.name for p in env.state.iterdir()} - before <= {
        "cp3-sessions",
        "market-open",
        "measure",
    }
    assert (_long_session_dir(env) / "bars-export.out").exists()
    assert not (env.state / "cp3-setup-d-long-data" / "bars").exists()


# ---------------------------------------------------------- 운영 구간 고정 (§7.2-e) --
# ONE host file holds the revision every session on the host boots from. Absent is
# the behaviour that predates it; present, NO site may still resolve origin/main.

_PIN_REL = ".config/kis-probes/tos-session-ref"


def _pin_path(env: Env) -> Path:
    """The DEFAULT path, under this Env's HOME — never the real ~/.config."""
    return env.home / _PIN_REL


def _write_pin(env: Env, body: str) -> Path:
    path = _pin_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _sha(env: Env, ref: str = "HEAD") -> str:
    return _git("rev-parse", ref, cwd=env.main).strip()


def _sha_of(worktree: Path) -> str:
    return _git("rev-parse", "HEAD", cwd=worktree).strip()


def _advance_origin(env: Env, message: str) -> str:
    """Commit $MAIN's working tree and push it to origin/main; the new sha."""
    _git("commit", "-qam", message, cwd=env.main)
    _git("push", "-q", "origin", "HEAD:main", cwd=env.main)
    return _sha(env)


def _long_wt(env: Env, day: str) -> Path:
    return env.state / "measure" / f"wt-cp3-long-{day.replace('-', '')}"


def test_pin_absent_resolves_to_origin_main(env: Env) -> None:
    r = env.daily("--session-ref")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "origin/main"
    assert not _pin_path(env).exists()


def test_pin_resolves_to_the_sha_and_comment_lines_are_allowed(env: Env) -> None:
    sha = _sha(env, "origin/main")
    _write_pin(env, f"# 운영 구간 2026-11-30 ~ : 연속 거래일 확인\n\n{sha}\n")
    r = env.daily("--session-ref")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == sha


def test_the_pin_path_is_overridable(env: Env) -> None:
    sha = _sha(env, "origin/main")
    alt = env.tmp / "alt-session-ref"
    alt.write_text(f"{sha}\n", encoding="utf-8")
    r = env.daily("--session-ref", CP3_DAILY_SESSION_REF=str(alt))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == sha
    assert not _pin_path(env).exists()


def test_pin_decides_the_calendar_the_preflight_reads_and_the_worktree(
    env: Env,
) -> None:
    """Two revisions that disagree about one day, to prove there is no mixed read.

    The pin's calendar says `_OPEN_DAY` is a trading day; origin/main's says it is a
    holiday. A site left reading origin/main would make the preflight say CLOSED while
    the worktree is the pin's — the day would run on neither revision.
    """
    pinned = _sha(env, "origin/main")
    for tree in ("cp3-setup-d-long", "cp3-setup-d-short"):
        (env.main / f"config/tos_runtime/{tree}/calendar.yaml").write_text(
            _CALENDAR.replace(_HOLIDAY, _OPEN_DAY), encoding="utf-8"
        )
    newer = _advance_origin(env, "close the open day on main")
    assert newer != pinned

    unpinned = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert unpinned.returncode == 0, unpinned.stdout + unpinned.stderr
    assert "market=CLOSED" in unpinned.stdout
    assert f"origin/main={newer[:12]}" in unpinned.stdout

    _write_pin(env, f"{pinned}\n")
    r = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "market=OPEN" in r.stdout
    assert f"revision {pinned[:12]} (PINNED by {_pin_path(env)})" in r.stdout
    assert "origin/main is 1 commit(s) ahead of the pin" in r.stdout
    assert "origin/main=" not in r.stdout

    _data_parents(env)
    run = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert run.returncode == 0, run.stdout
    assert f"운영 구간 고정: {pinned[:12]}" in run.stdout
    assert "(detached pinned revision)" in run.stdout
    assert _sha_of(_long_wt(env, _OPEN_DAY)) == pinned
    assert (env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}").is_dir()


def test_pin_decides_the_env_example_the_stock_preflight_reads(env: Env) -> None:
    """The `git show` reads follow the pin too, not just the worktree."""
    pinned = _sha(env, "origin/main")
    example = env.main / "tools/tos_cp3/runners/stock-mock-session.env.example"
    example.write_text(
        re.sub(
            r"^TENANT_INSTRUMENT=.*$",
            "TENANT_INSTRUMENT=005930",
            example.read_text(encoding="utf-8"),
            flags=re.MULTILINE,
        ),
        encoding="utf-8",
    )
    _advance_origin(env, "hardcode the symbol on main")
    _stock_host_state(env)

    unpinned = env.daily("STOCK", "--preflight", _OPEN_DAY)
    assert unpinned.returncode == 2, unpinned.stdout + unpinned.stderr
    assert "TENANT_INSTRUMENT=005930" in unpinned.stdout

    _write_pin(env, f"{pinned}\n")
    r = env.daily("STOCK", "--preflight", _OPEN_DAY)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "TENANT_INSTRUMENT" not in r.stdout
    assert f"revision {pinned[:12]} (PINNED by" in r.stdout


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ("not-a-sha\n", "40자 hex"),
        ("", "40자 hex"),
        ("# 왜 고정했는지만 적고 sha 를 빠뜨렸다\n", "40자 hex"),
        ("0" * 39 + "\n", "40자가 아니다"),
        (f"{'0' * 40}\n{'0' * 40}\n", "40자 hex"),
        ("0" * 40 + "\n", "커밋이 아니다"),
    ],
)
def test_a_pin_the_host_cannot_honour_refuses_and_starts_nothing(
    env: Env, body: str, needle: str
) -> None:
    _data_parents(env)
    _write_pin(env, body)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    _assert_alerted_failure(r)
    assert needle in r.stdout
    # No silent fallback: the run never reached a worktree, on any revision.
    assert "detached" not in r.stdout
    assert not (
        env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    ).exists()
    assert not _long_wt(env, _OPEN_DAY).exists()


def test_a_pin_that_was_never_merged_is_refused(env: Env) -> None:
    """A pin is something origin/main carries — never an unreviewed commit."""
    _data_parents(env)
    (env.main / "UNMERGED").write_text("local only\n", encoding="utf-8")
    _git("add", "-A", cwd=env.main)
    _git("commit", "-qm", "local only, never pushed", cwd=env.main)
    _write_pin(env, f"{_sha(env)}\n")
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    _assert_alerted_failure(r)
    assert "조상이 아니다" in r.stdout
    assert not (
        env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    ).exists()
    assert not _long_wt(env, _OPEN_DAY).exists()


def test_the_preflight_refuses_a_broken_pin_rather_than_reporting_main(
    env: Env,
) -> None:
    _write_pin(env, "nope\n")
    r = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "PREFLIGHT" in r.stdout and "40자 hex" in r.stdout
    assert "market=" not in r.stdout


def test_an_annotated_tags_object_sha_resolves_to_the_commit_it_points_at(
    env: Env,
) -> None:
    """A tag object's own sha is 40 hex too — logs must still say the commit."""
    commit = _sha(env, "origin/main")
    _git("tag", "-a", "-m", "운영 구간 2026-11-30", "ops-pin", commit, cwd=env.main)
    tag_object = _sha(env, "ops-pin^{tag}")
    assert tag_object != commit

    _write_pin(env, f"{tag_object}\n")
    r = env.daily("--session-ref")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == commit

    pre = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert pre.returncode == 0, pre.stdout + pre.stderr
    assert f"revision {commit[:12]} (PINNED by" in pre.stdout


def test_a_tree_sha_is_still_refused(env: Env) -> None:
    """Normalising to a commit must not widen what the pin accepts."""
    _data_parents(env)
    tree_sha = _git("rev-parse", "origin/main^{tree}", cwd=env.main).strip()
    _write_pin(env, f"{tree_sha}\n")
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    _assert_alerted_failure(r)
    assert "커밋이 아니다" in r.stdout
    assert not _long_wt(env, _OPEN_DAY).exists()


def test_uppercase_hex_is_the_same_pin_read_as_lowercase(env: Env) -> None:
    sha = _sha(env, "origin/main")
    _write_pin(env, f"{sha.upper()}\n")
    r = env.daily("--session-ref")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == sha


def _assert_pin_path_refused(env: Env, needle: str) -> None:
    """Something IS at the pin path and it cannot be read: refuse, start nothing.

    `absent` is the one state that means origin/main. A path that exists (or is a
    symlink) but is not a readable regular file would otherwise boot the day on
    origin/main while the operator believes the host is pinned.
    """
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    _assert_alerted_failure(r)
    assert needle in r.stdout, r.stdout
    assert "origin/main 으로 조용히" in r.stdout
    assert "detached" not in r.stdout
    assert not (
        env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    ).exists()
    assert not _long_wt(env, _OPEN_DAY).exists()
    # The read-only path says the same thing instead of reporting origin/main.
    pre = env.daily("LONG", "--preflight", _OPEN_DAY)
    assert pre.returncode == 2, pre.stdout + pre.stderr
    assert needle in pre.stdout
    assert "market=" not in pre.stdout


def test_a_directory_at_the_pin_path_is_refused_not_read_as_absent(env: Env) -> None:
    _pin_path(env).mkdir(parents=True)
    _assert_pin_path_refused(env, "디렉터리다")


def test_a_dangling_symlink_at_the_pin_path_is_refused(env: Env) -> None:
    path = _pin_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(env.tmp / "no-such-session-ref")
    assert not path.exists() and path.is_symlink()
    _assert_pin_path_refused(env, "끊어진 심볼릭 링크다")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file anyway")
def test_an_unreadable_pin_file_says_so_instead_of_blaming_its_contents(
    env: Env,
) -> None:
    _write_pin(env, f"{_sha(env, 'origin/main')}\n").chmod(0o000)
    _assert_pin_path_refused(env, "읽을 수 없다")


def test_session_pin_tool_shows_sets_and_clears_only_that_one_file(env: Env) -> None:
    sha = _sha(env, "origin/main")
    before = sorted(p.relative_to(env.tmp) for p in env.home.rglob("*"))
    assert "고정 없음" in env.pin_tool("show").stdout

    bad = env.pin_tool("set", "deadbeef")
    assert bad.returncode == 2, bad.stdout + bad.stderr
    assert not _pin_path(env).exists()

    ok = env.pin_tool("set", sha)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert _pin_path(env).read_text(encoding="utf-8").splitlines()[-1] == sha
    assert sha in env.pin_tool("show").stdout
    # One file, one answer: the wrapper now boots that revision.
    assert env.daily("--session-ref").stdout.strip() == sha
    # Nothing else under HOME changed — no crontab, no state, no render.
    after = sorted(p.relative_to(env.tmp) for p in env.home.rglob("*"))
    assert set(after) - set(before) == {
        Path("home/.config"),
        Path("home/.config/kis-probes"),
        Path("home") / _PIN_REL,
    }

    cleared = env.pin_tool("clear")
    assert cleared.returncode == 0, cleared.stdout + cleared.stderr
    assert not _pin_path(env).exists()
    assert env.daily("--session-ref").stdout.strip() == "origin/main"


def test_the_pin_tool_reads_absent_the_way_the_wrapper_does(env: Env) -> None:
    """A directory at the pin path is not «no pin» for the tool either."""
    _pin_path(env).mkdir(parents=True)
    r = env.pin_tool("show")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "고정이 쓸 수 없는 상태다" in r.stderr and "디렉터리다" in r.stderr
    assert "고정 없음" not in r.stdout


def test_setting_a_pin_replaces_it_whole_at_mode_600(env: Env) -> None:
    """The wrapper reads this file every morning — a half-written sha stops the day."""
    sha = _sha(env, "origin/main")
    path = _write_pin(env, "deadbeef\n")
    path.chmod(0o644)
    r = env.pin_tool("set", sha)
    assert r.returncode == 0, r.stdout + r.stderr
    assert path.read_text(encoding="utf-8").splitlines()[-1] == sha
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # The temp copy is MOVED, so nothing is left beside the pin.
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_clearing_says_what_moves_to_origin_main_and_how_to_read_it(env: Env) -> None:
    """Clearing a pin IS a move — the §7.2-f-1 leaf procedure can apply to it too."""
    sha = _sha(env, "origin/main")
    _write_pin(env, f"{sha}\n")
    r = env.pin_tool("clear")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not _pin_path(env).exists()
    assert "다음 세션부터 origin/main" in r.stdout
    assert "§7.2-f-1" in r.stdout
    assert (
        f"git -C {env.main} log --oneline {sha}..origin/main -- config/tos_runtime"
        in r.stdout
    )
    # `set` prints the same reminder; a clear with nothing to clear prints neither.
    assert "§7.2-f-1" in env.pin_tool("set", sha).stdout
    assert env.pin_tool("clear").returncode == 0
    empty = env.pin_tool("clear")
    assert empty.returncode == 0, empty.stdout + empty.stderr
    assert "지울 것이 없다" in empty.stdout and "§7.2-f-1" not in empty.stdout


def test_the_pin_tool_warns_while_the_installed_wrapper_cannot_read_the_pin(
    env: Env,
) -> None:
    """cron reads the INSTALLED copy — a pin it cannot parse is origin/main there.

    Warning only: the pin file is written, rc stays 0, and what has to be fixed is
    the installed wrapper (§7.2-e `--apply`).
    """
    sha = _sha(env, "origin/main")
    dest = env.dest_dir / "run-cp3-tenant-daily.sh"
    needle = "install_tenant_cron.sh --apply"

    # (1) nothing installed at all.
    nothing = env.pin_tool("set", sha)
    assert nothing.returncode == 0, nothing.stdout + nothing.stderr
    assert f"설치된 래퍼가 없다 ({dest})" in nothing.stdout
    assert needle in nothing.stdout and "restart_stock_tenant.sh" in nothing.stdout
    assert _pin_path(env).read_text(encoding="utf-8").splitlines()[-1] == sha

    # (2) installed, but a copy from before the pin existed.
    _write(dest, "#!/bin/bash\n# pre-pin wrapper\nexit 0\n", 0o700)
    old = env.pin_tool("show")
    assert old.returncode == 0, old.stdout + old.stderr
    assert f"설치된 래퍼가 옛 판이다 ({dest}" in old.stdout
    assert needle in old.stdout

    # (3) the installed copy understands `--session-ref` — no warning.
    assert env.install("--apply").returncode == 0
    for current in (env.pin_tool("show"), env.pin_tool("set", sha)):
        assert current.returncode == 0, current.stdout + current.stderr
        assert "⚠" not in current.stdout
        assert needle not in current.stdout


def test_session_pin_tool_refuses_what_the_wrapper_would_refuse(env: Env) -> None:
    (env.main / "UNMERGED").write_text("local only\n", encoding="utf-8")
    _git("add", "-A", cwd=env.main)
    _git("commit", "-qm", "local only, never pushed", cwd=env.main)
    r = env.pin_tool("set", _sha(env))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "조상이 아니다" in r.stderr
    assert not _pin_path(env).exists()


def _push_main(
    env: Env, rel: str, text: str, *, redigest: Callable[[Path], None] | None
) -> str:
    """One commit on origin/main, with the pins re-derived or not — its sha."""
    _write(env.main / rel, text)
    if redigest is not None:
        redigest(env.main)
    _git("add", "-A", cwd=env.main)
    _git("commit", "-qm", f"main: {rel}", cwd=env.main)
    _git("push", "-q", "origin", "main", cwd=env.main)
    return _sha(env)


def test_the_pin_tool_writes_a_revision_that_carries_its_own_code_digest(
    env: Env, redigest: Callable[[Path], None]
) -> None:
    """A main commit of the ordinary shape: runtime bytes moved, the pins with them."""
    sha = _push_main(
        env,
        "tos/runtime/src/tos_runtime/__init__.py",
        "MAIN = 1\n",
        redigest=redigest,
    )
    scratch = env.tmp / "pin-tmp"
    scratch.mkdir()

    r = env.pin_tool("set", sha, TMPDIR=str(scratch))

    assert r.returncode == 0, r.stdout + r.stderr
    assert _pin_path(env).read_text(encoding="utf-8").splitlines()[-1] == sha
    assert env.daily("--session-ref").stdout.strip() == sha
    # Measuring the candidate unpacks a copy of it; the run leaves nothing behind.
    assert list(scratch.iterdir()) == []


def test_the_pin_tool_refuses_a_revision_whose_committed_digest_is_stale(
    env: Env,
) -> None:
    """⛔ The failure this guard exists for: pinned, every tenant session would be

    refused at the next morning's boot, and that morning is when it would be found.
    """
    stale = _push_main(
        env, "tos/runtime/src/tos_runtime/__init__.py", "MAIN = 1\n", redigest=None
    )
    kept = _write_pin(env, f"{_sha(env, 'origin/main~1')}\n").read_text(
        encoding="utf-8"
    )

    r = env.pin_tool("set", stale)

    assert r.returncode == 2, r.stdout + r.stderr
    assert _pin_path(env).read_text(encoding="utf-8") == kept
    assert env.daily("--session-ref").stdout.strip() != stale


def test_the_pin_tool_refuses_a_revision_it_cannot_measure(env: Env) -> None:
    """Fail-closed: a revision with no re-derivation tool is not «digest ok»."""
    (env.main / "tools/tos_redigest.py").unlink()
    _git("commit", "-aqm", "main: without the re-derivation tool", cwd=env.main)
    _git("push", "-q", "origin", "main", cwd=env.main)

    r = env.pin_tool("set", _sha(env))

    assert r.returncode == 2, r.stdout + r.stderr
    assert not _pin_path(env).exists()


# ----------------------------------- 세션 종료 점검 (A4 · 런북 §7.2-f-2) --
# After the session stopped and the end-of-session exports ran: is THIS tenant's
# symbol flat on the 모의 account? GET only — no order, no cancel. `flat` is one
# log line and silence; a holding, a working order, or a read that did not
# succeed alerts, and nothing the check does may change the wrapper's exit code.

# A fake 12-hex account fingerprint. The real one is not a secret (the account
# number's sha256, first 12) but it is not this repo's business either.
_FP = "0123456789ab"

_FLAT_LINES = (
    "holdings {}",
    f"{_STOCK_LEGACY_SYMBOL} flat (no holding, no order working)",
)
_HELD_LINES = (f"holdings {{'{_STOCK_LEGACY_SYMBOL}': 1}}",)
_WORKING_LINES = (
    "holdings {}",
    f"{_STOCK_LEGACY_SYMBOL} open orders "
    "[{'odno': '0000001', 'rmn_qty': '1'}, {'odno': '0000002', 'rmn_qty': '2'}]",
)


def _flat_out(*lines: str) -> str:
    """$FAKE_FLAT_STDOUT — the stub prints these, one per `|`."""
    return "|".join(lines)


def _flat_argv(env: Env) -> list[list[str]]:
    """One row per attempt: [module path, *the wrapper's arguments]."""
    if not env.flat_argv.exists():
        return []
    return [
        line.split()
        for line in env.flat_argv.read_text(encoding="utf-8").splitlines()
        if line
    ]


def _end_check(
    env: Env, day: str = _OPEN_DAY, *, symbol: str = _STOCK_LEGACY_SYMBOL
) -> dict[str, object]:
    path = _stock_session(env, day, symbol=symbol) / "session_end_check.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _remove_from_origin(env: Env, rel: str) -> str:
    """Take a file off origin/main, so a pinned revision still carries it."""
    _git("rm", "-q", rel, cwd=env.main)
    return _advance_origin(env, f"remove {rel}")


def test_a4_a_flat_evening_is_one_log_line_and_no_telegram(env: Env) -> None:
    """Quiet when fine: the whole point is that a NOT-flat evening stands out."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    assert "세션 종료 점검" not in r.stdout
    doc = _end_check(env)
    assert doc["schema"] == "tos-cp3-session-end-check/1"
    assert doc["outcome"] == "flat" and doc["rc"] == 0
    assert doc["tenant"] == "STOCK" and doc["symbol"] == _STOCK_LEGACY_SYMBOL
    assert doc["trading_date"] == _OPEN_DAY
    assert doc["holding_qty"] == 0 and doc["open_order_count"] == 0


def test_a4_the_check_runs_the_session_trees_tool_with_the_sessions_inputs(
    env: Env,
) -> None:
    """Same account fingerprint, .env.mock and transport yaml the session had."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    attempts = _flat_argv(env)
    assert len(attempts) == 1, attempts
    wt = _stock_wt(env, _OPEN_DAY)
    assert attempts[0] == [
        str(wt / "tools/tos_cp3/ops/mock_flat_check.py"),
        _STOCK_LEGACY_SYMBOL,
        "--expect-account-fingerprint",
        _FP,
        "--env-file",
        f"{env.main}/.env.mock",
        "--transport-yaml",
        f"{env.state}/cp3-setup-d-stock-ops/kis_mock_transport.yaml",
        "--token-cache-dir",
        str(env.flat_token_cache),
    ]
    # Its own record beside the session's other outputs, and no `__pycache__`
    # the next day's `git worktree remove` would call untracked-dirty.
    assert (_stock_session(env, _OPEN_DAY) / "flat-check.out").exists()
    assert not list(wt.rglob("__pycache__"))


def test_a4_the_check_runs_after_the_existing_end_of_session_exports(
    env: Env,
) -> None:
    _data_parents(env)
    _env_paper(env, str(env.projection))
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    lines = r.stdout.splitlines()
    runner = next(i for i, line in enumerate(lines) if "runner rc=" in line)
    bars = next(i for i, line in enumerate(lines) if "END BARS EXPORT" in line)
    check = next(i for i, line in enumerate(lines) if "SESSION-END flat" in line)
    assert runner < bars < check


def test_a4_a_holding_alerts_with_the_quantity(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="3",
        FAKE_FLAT_STDOUT=_flat_out(*_HELD_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END NOT-FLAT {_STOCK_LEGACY_SYMBOL} — 보유 1주" in r.stdout
    assert "세션 종료 점검 — 평탄하지 않다" in r.stdout
    assert "다음 장중에 정리 — 런북 §7.2-f-1" in r.stdout
    doc = _end_check(env)
    assert doc["outcome"] == "not_flat" and doc["rc"] == 3
    assert doc["holding_qty"] == 1
    # The tool returns on the holding, so it never read the order book.
    assert doc["open_order_count"] is None


def test_a4_a_working_order_alerts_with_how_many(env: Env) -> None:
    """#948: a limit entry that only got an ACK leaves 보유 0 and an open order."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="3",
        FAKE_FLAT_STDOUT=_flat_out(*_WORKING_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END NOT-FLAT" in r.stdout
    assert "보유 0주 · 미체결 주문 2건" in r.stdout
    doc = _end_check(env)
    assert doc["outcome"] == "not_flat"
    assert doc["holding_qty"] == 0 and doc["open_order_count"] == 2


def test_a4_an_unreadable_balance_is_retried_and_then_reported_unknown(
    env: Env,
) -> None:
    """rc 1 is a broker read hiccup — one attempt plus at most two retries."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="1",
    )
    assert r.returncode == 0, r.stdout
    assert len(_flat_argv(env)) == 3
    assert f"SESSION-END UNKNOWN {_STOCK_LEGACY_SYMBOL} rc=1" in r.stdout
    assert "잔고를 확인하지 못했다 (모름)" in r.stdout
    assert "평탄으로 보지 않는다" in r.stdout
    assert "SESSION-END flat" not in r.stdout
    doc = _end_check(env)
    assert doc["outcome"] == "unknown" and doc["rc"] == 1


def test_a4_a_retry_that_succeeds_reports_that_answer(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="1,1,0",
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert len(_flat_argv(env)) == 3
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    assert _end_check(env)["outcome"] == "flat"


def test_a4_a_precondition_refusal_is_not_retried(env: Env) -> None:
    """rc 2 is 「어느 계좌를 읽어도 되는지 모른다」 — repeating it answers nothing."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="2",
    )
    assert r.returncode == 0, r.stdout
    assert len(_flat_argv(env)) == 1
    assert f"SESSION-END UNKNOWN {_STOCK_LEGACY_SYMBOL} rc=2" in r.stdout
    assert "잔고를 확인하지 못했다 (모름)" in r.stdout
    assert _end_check(env)["rc"] == 2


def test_a4_a_wedged_check_is_bounded_and_reported_unknown(env: Env) -> None:
    """A hung broker read must not hold this wrapper's flock past midnight."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_FLAT_CHECK_CEILING_S="1",
        FAKE_FLAT_HANG_S="30",
    )
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END UNKNOWN {_STOCK_LEGACY_SYMBOL} rc=124" in r.stdout
    assert "잔고를 확인하지 못했다 (모름)" in r.stdout
    assert _end_check(env)["rc"] == 124


#: #1233 의 상한·간격. 예산은 `$SECONDS` 로 재는 실제 시간이고 그 값은 **정수 초**다 —
#: 상한이 1s 였을 때는 `flat_started=$SECONDS` 와 첫 예산 계산 사이의 `mkdir` fork 하나를
#: 초 경계가 가로지르면 (이 호스트에서 4000번 중 7번 · 0.2%) 시도가 하나도 돌기 전에
#: 예산이 0 이 되어 「시도 1회」 가 0회로 갈렸다. 상한을 4s 로 넓혀 첫 시도에 3s 의 여유를
#: 주고, 간격을 상한보다 크게(5s) 두어 두 번째 시도가 예산 밖인 것은 그대로 보장한다.
_FLAT_BUDGET_TEST_CEILING_S = 4
_FLAT_BUDGET_TEST_SLEEP_S = 5


def test_a4_the_ceiling_covers_the_whole_check_not_each_attempt(env: Env) -> None:
    """Retries cannot multiply the cap: the budget left is what each attempt gets."""
    _data_parents(env)
    assert _FLAT_BUDGET_TEST_SLEEP_S > _FLAT_BUDGET_TEST_CEILING_S
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_FLAT_CHECK_CEILING_S=str(_FLAT_BUDGET_TEST_CEILING_S),
        CP3_DAILY_FLAT_CHECK_SLEEP_S=str(_FLAT_BUDGET_TEST_SLEEP_S),
        FAKE_FLAT_RC="1",
    )
    assert r.returncode == 0, r.stdout
    # One attempt, not three: the pause after it used the whole budget up.
    assert len(_flat_argv(env)) == 1
    assert (
        f"점검 예산 {_FLAT_BUDGET_TEST_CEILING_S}s 를 다 썼다 (시도 2 전)" in r.stdout
    )
    assert f"SESSION-END UNKNOWN {_STOCK_LEGACY_SYMBOL} rc=124" in r.stdout


def test_a4_a_zero_ceiling_does_not_disable_the_checks_timeout(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_FLAT_CHECK_CEILING_S="0",
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert f"남은 예산 {_FLAT_CEILING_S}s" in r.stdout
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout


def test_1353_a_leading_zero_ceiling_still_records_the_evening(env: Env) -> None:
    """상한은 남은 예산을 구할 때 **빼지는** 값이다 — `08` 이면 래퍼가 점검 도중 끝나서
    그 저녁의 기록 · 알림 · 일지 내보내기가 하나도 없다.
    """
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_FLAT_CHECK_CEILING_S="08",
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "value too great for base" not in r.stdout + r.stderr
    assert _end_check(env)["outcome"] == "flat"


def test_a4_a_synthetic_futures_tenant_has_no_broker_to_ask(env: Env) -> None:
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY, CP3_EXPECT_ACCOUNT_FP=_FP)
    assert r.returncode == 0, r.stdout
    assert "SESSION-END SKIPPED" in r.stdout
    assert "synthetic 선물 tenant" in r.stdout
    assert _flat_argv(env) == []
    assert not (_long_session_dir(env) / "session_end_check.json").exists()
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


@pytest.mark.parametrize("stub_rc", ["0", "3"])
def test_a4_the_check_never_changes_the_wrappers_exit_code(
    env: Env, stub_rc: str
) -> None:
    """A not-flat evening is an alert, not a failed session — and vice versa."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_TEST_STUB_RC=stub_rc,
        FAKE_FLAT_RC="3",
        FAKE_FLAT_STDOUT=_flat_out(*_HELD_LINES),
    )
    assert r.returncode == int(stub_rc), r.stdout
    assert "SESSION-END NOT-FLAT" in r.stdout
    assert _end_check(env)["outcome"] == "not_flat"


def test_a4_no_account_fingerprint_is_unknown_and_asks_no_broker(env: Env) -> None:
    """It never derives or guesses which account it may read (fail closed)."""
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END UNKNOWN {_STOCK_LEGACY_SYMBOL} rc=2" in r.stdout
    assert "계좌 지문이 없다" in r.stdout
    assert _flat_argv(env) == []
    doc = _end_check(env)
    assert doc["outcome"] == "unknown" and doc["rc"] == 2
    assert doc["holding_qty"] is None and doc["open_order_count"] is None


def test_a4_the_fingerprint_may_come_from_the_host_file(env: Env) -> None:
    """A cron line carries no shell exports, so one host file answers instead."""
    _data_parents(env)
    fp_file = env.tmp / "cp3-stock-account-fp"
    fp_file.write_text(f"# 모의 주식 계좌 (가짜 값)\n{_FP.upper()}\n", encoding="utf-8")
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_ACCOUNT_FP_FILE=str(fp_file),
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert f"지문 출처 {fp_file}" in r.stdout
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    # Uppercase hex is the same fingerprint, read as lowercase.
    assert _flat_argv(env)[0][3] == _FP


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ("not-hex\n", "hex 가 아니다"),
        ("# 왜 이 계좌인지만 적고 지문을 빠뜨렸다\n", "hex 가 아니다"),
        (f"{_FP}ab\n", "12자가 아니다"),
        (f"{_FP}\n{_FP}\n", "12자가 아니다"),
    ],
)
def test_a4_a_fingerprint_file_that_is_not_one_value_is_unknown(
    env: Env, body: str, needle: str
) -> None:
    _data_parents(env)
    fp_file = env.tmp / "cp3-stock-account-fp"
    fp_file.write_text(body, encoding="utf-8")
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_ACCOUNT_FP_FILE=str(fp_file),
    )
    assert r.returncode == 0, r.stdout
    assert needle in r.stdout
    assert f"SESSION-END UNKNOWN {_STOCK_LEGACY_SYMBOL} rc=2" in r.stdout
    assert _flat_argv(env) == []
    # The value never reaches the log, only where it came from.
    assert "not-hex" not in r.stdout


def test_a4_a_pinned_session_is_checked_by_the_pinned_trees_tool(env: Env) -> None:
    """Pin-consistent: the verdict comes from the code the session itself ran."""
    _data_parents(env)
    _env_paper(env, str(env.projection))
    pinned = _sha(env, "origin/main")
    # The pin is from before #1210; main moves on and takes the day report with it.
    _remove_from_origin(env, "tools/tos_cp3/day_report.py")
    _write_pin(env, f"{pinned}\n")
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    wt = _stock_wt(env, _OPEN_DAY)
    assert _sha_of(wt) == pinned
    assert _flat_argv(env)[0][0] == str(wt / "tools/tos_cp3/ops/mock_flat_check.py")
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    # The pin decides every hook, so the day report runs from the PINNED tree —
    # which still carries it, while origin/main no longer does.
    assert "END DAYS EXPORT rc=0" in r.stdout
    assert env.days_argv.exists()


def test_a4_a_revision_without_the_tool_is_unknown_not_silence(env: Env) -> None:
    """Named path AND an alert: an unchecked evening is never a quiet one."""
    _data_parents(env)
    (env.main / "tools/tos_cp3/ops/mock_flat_check.py").unlink()
    _git("rm", "-q", "tools/tos_cp3/ops/mock_flat_check.py", cwd=env.main)
    _advance_origin(env, "a revision older than the check")
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY, CP3_EXPECT_ACCOUNT_FP=_FP)
    assert r.returncode == 0, r.stdout
    assert "SESSION-END SKIPPED" in r.stdout
    assert "mock_flat_check.py 가 이 origin/main 리비전에 없다" in r.stdout
    assert _flat_argv(env) == []
    # review LOW-1: a log-only SKIP reads as «평탄» — the day went unchecked.
    assert "세션 종료 점검 — 돌리지 못했다 (모름)" in r.stdout
    assert "평탄으로 보지 않는다" in r.stdout
    doc = _end_check(env)
    assert doc["outcome"] == "unknown" and doc["reason"] == "tool_absent"
    assert doc["rc"] is None
    assert doc["holding_qty"] is None and doc["open_order_count"] is None


def test_a4_the_record_is_0600_and_written_atomically_in_the_session_dir(
    env: Env,
) -> None:
    """`sts tos day` reads it later; the leaf stays the runtime's alone."""
    _data_parents(env)
    leaf_parent = env.state / f"cp3-setup-d-stock-{_STOCK_LEGACY_SYMBOL}-data"
    before = {p.name for p in leaf_parent.iterdir()}
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    session = _stock_session(env, _OPEN_DAY)
    doc = session / "session_end_check.json"
    assert stat.S_IMODE(doc.stat().st_mode) == 0o600
    assert not list(session.glob(".session_end_check.json*"))
    assert {p.name for p in leaf_parent.iterdir()} == before


def test_a4_the_day_report_runs_after_the_check(env: Env) -> None:
    """`sts tos export-days` (#1210) as the cron can run it: the module itself."""
    _data_parents(env)
    _env_paper(env, str(env.projection))
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert env.days_argv.read_text(encoding="utf-8").splitlines() == [
        "--export",
        "--out-dir",
        str(env.projection),
        "--bars-dir",
        str(env.projection),
        "--state-dir",
        str(env.state),
    ]
    # After the check, so the document can carry this evening's verdict.
    lines = r.stdout.splitlines()
    check = next(i for i, line in enumerate(lines) if "SESSION-END flat" in line)
    days = next(i for i, line in enumerate(lines) if "END DAYS EXPORT" in line)
    assert check < days
    assert "END DAYS EXPORT rc=0" in r.stdout


def test_a4_a_revision_without_the_day_report_skips_loudly(env: Env) -> None:
    """A revision from before #1210 says so by name instead of failing."""
    _data_parents(env)
    _env_paper(env, str(env.projection))
    _remove_from_origin(env, "tools/tos_cp3/day_report.py")
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "DAYS EXPORT SKIPPED" in r.stdout
    assert "day_report.py is absent at this origin/main revision" in r.stdout
    assert not env.days_argv.exists()
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


def test_a4_a_failing_day_report_does_not_change_the_sessions_verdict(
    env: Env,
) -> None:
    _data_parents(env)
    _env_paper(env, str(env.projection))
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_DAYS_RC="2",
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "END DAYS EXPORT rc=2" in r.stdout
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


def test_a4_no_day_report_without_a_projection_dir(env: Env) -> None:
    """No destination is the bars export's own SKIP; the day hook adds none."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "BARS EXPORT SKIPPED" in r.stdout
    assert "DAYS EXPORT" not in r.stdout
    assert not env.days_argv.exists()


# ------------------------- 점검 없이 끊긴 세션 (리뷰 M1 · 런북 §7.2-f-2) --
# A session the host reboot or a kill cut takes the whole tail of the wrapper with
# it — exports, check, day report. Nothing else ever asks whether that symbol was
# flat, so the two paths that CAN notice say it once: `--catch-up` gate d, and the
# next regular run of that tenant. Neither asks the broker, neither restarts.


def _dead_pid() -> str:
    """A pid that has certainly exited — what `runner.pid` holds after a cut."""
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait()
    return str(proc.pid)


def _live_pid(*argv: str) -> subprocess.Popen[bytes]:
    """A process that outlives the call under test; the caller kills it.

    ``argv`` 는 /proc 의 cmdline 에 실리는 꼬리다 — `runner_alive` 가 거기서
    러너의 신원을 확인하므로, 「러너가 살아 있다」는
    ``_live_pid("run_tenant_session.sh")`` 이고 「남의 pid」는 ``_live_pid()`` 다.
    """
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)", *argv]
    )


def _cut_stock_session(
    env: Env,
    day: str,
    *,
    symbol: str = _STOCK_LEGACY_SYMBOL,
    pid: str | None = None,
    checked: bool = False,
    marker: bool = True,
    run: int = 1,
) -> Path:
    """A session directory left behind by a cut: no end-check record, dead pid.

    ``pid`` 는 그 세션이 적은 러너 pid 다. 기본은 확실히 죽은 pid 이고,
    ``""`` 는 pid 를 적기 전에 끊긴 것, 살아 있는 pid 는 호출자가 넘긴다.

    ``marker`` 는 `.end_check_expected` — 「이 세션은 종료 점검을 돌릴 래퍼가
    시작했다」는 지문이다. ``False`` 는 이 기능 전의 세션, 즉 보고되지 않아야
    하는 것들이다(#1214 부터 `restart_stock_tenant.sh` 도 지문을 쓴다).
    """
    if pid is None:
        pid = _dead_pid()
    session = _stock_session(env, day, run=run, symbol=symbol)
    session.mkdir(parents=True)
    (session / "runner.out").write_text("cut by the reboot\n", encoding="utf-8")
    if pid:
        (session / "runner.pid").write_text(f"{pid}\n", encoding="utf-8")
    if marker:
        (session / ".end_check_expected").touch()
    if checked:
        (session / "session_end_check.json").write_text(
            json.dumps(
                {
                    "schema": "tos-cp3-session-end-check/1",
                    "outcome": "flat",
                    "rc": 0,
                }
            ),
            encoding="utf-8",
        )
    return session


def test_m1_a_catchup_reports_the_session_the_reboot_cut(env: Env) -> None:
    """Gate d still refuses to restart it — and now says it went unchecked."""
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    r = env.daily(
        "STOCK", "--catch-up", "08:53", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    # The existing refusal line is unchanged; the report is additional.
    assert "CATCH-UP SKIP" in r.stdout and "RUN=2" in r.stdout
    assert f"SESSION-END INTERRUPTED {_STOCK_LEGACY_SYMBOL} {_OPEN_DAY}" in r.stdout
    assert "세션이 끊겼다 — 종료 점검이 돌지 않았다" in r.stdout
    assert "런북 §7.2-f-2" in r.stdout
    doc = json.loads((session / "session_end_check.json").read_text(encoding="utf-8"))
    assert doc["outcome"] == "unknown" and doc["reason"] == "interrupted"
    assert doc["trading_date"] == _OPEN_DAY
    assert doc["holding_qty"] is None and doc["open_order_count"] is None
    # No broker was asked, and no session was started.
    assert _flat_argv(env) == []
    assert not (env.state / "measure").exists()


def test_m1_the_report_is_written_once(env: Env) -> None:
    """The record's presence is the dedupe — a second catch-up stays quiet."""
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY)
    first = env.daily(
        "STOCK", "--catch-up", "08:53", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert "SESSION-END INTERRUPTED" in first.stdout
    second = env.daily(
        "STOCK", "--catch-up", "08:53", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:20"
    )
    assert second.returncode == 0, second.stdout
    assert "CATCH-UP SKIP" in second.stdout
    assert "SESSION-END INTERRUPTED" not in second.stdout
    assert "notify-body" not in second.stdout


def test_m1_a_session_whose_runner_is_alive_is_not_reported(env: Env) -> None:
    """The regular line's call is still running it — this is not a cut session."""
    _data_parents(env)
    proc = _live_pid("run_tenant_session.sh")
    try:
        _cut_stock_session(env, _OPEN_DAY, pid=str(proc.pid))
        r = env.daily(
            "STOCK",
            "--catch-up",
            "08:53",
            CP3_DAILY_TODAY=_OPEN_DAY,
            CP3_DAILY_NOW="09:10",
        )
    finally:
        proc.kill()
        proc.wait()
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert "notify-body" not in r.stdout


def test_low5_a_reused_pid_is_not_this_sessions_runner(env: Env) -> None:
    """pid 는 재사용된다 — 살아 있는 남의 pid 를 러너로 읽으면 그 저녁은 조용하다.

    `kill -0` 만 보면 이 세션은 「아직 돈다」로 보인다. /proc 의 cmdline 이
    run_tenant_session.sh 가 아니면 이 세션의 러너가 아니고, 끊긴 것이다.
    """
    _data_parents(env)
    proc = _live_pid()
    try:
        session = _cut_stock_session(env, _OPEN_DAY, pid=str(proc.pid))
        r = env.daily(
            "STOCK",
            "--catch-up",
            "08:53",
            CP3_DAILY_TODAY=_OPEN_DAY,
            CP3_DAILY_NOW="09:10",
        )
    finally:
        proc.kill()
        proc.wait()
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END INTERRUPTED {_STOCK_LEGACY_SYMBOL} {_OPEN_DAY}" in r.stdout
    doc = json.loads((session / "session_end_check.json").read_text(encoding="utf-8"))
    assert doc["outcome"] == "unknown" and doc["reason"] == "interrupted"


def test_m1_a_session_being_started_right_now_is_not_reported(env: Env) -> None:
    """`runner.pid` lands a few ms after the session dir, so the LOCK answers."""
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY, pid="")
    env.locks.mkdir(exist_ok=True)
    lock = (
        env.locks / f"cp3-{_stock_lc(_STOCK_LEGACY_SYMBOL)}-tenant-daily.wrapper.lock"
    )
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = env.daily(
            "STOCK",
            "--catch-up",
            "08:53",
            CP3_DAILY_TODAY=_OPEN_DAY,
            CP3_DAILY_NOW="09:10",
        )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert "notify-body" not in r.stdout


def test_m1_an_already_checked_session_is_not_reported(env: Env) -> None:
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY, checked=True)
    r = env.daily(
        "STOCK", "--catch-up", "08:53", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert "notify-body" not in r.stdout


def test_m1_a_catchup_on_a_futures_tenant_reports_nothing(env: Env) -> None:
    """Synthetic venue: there is no broker holding to carry into the next day."""
    _data_parents(env)
    session = env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    session.mkdir(parents=True)
    (session / "runner.pid").write_text("2\n", encoding="utf-8")
    r = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert "notify-body" not in r.stdout
    assert not (session / "session_end_check.json").exists()


def test_m1_the_next_regular_run_reports_an_unchecked_previous_session(
    env: Env,
) -> None:
    """The host that never came back before midnight: nothing swept that day."""
    _data_parents(env)
    cut = _cut_stock_session(env, "2026-10-23")
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END INTERRUPTED {_STOCK_LEGACY_SYMBOL} 2026-10-23" in r.stdout
    assert "세션이 끊겼다 — 종료 점검이 돌지 않았다 (2026-10-23)" in r.stdout
    doc = json.loads((cut / "session_end_check.json").read_text(encoding="utf-8"))
    assert doc["outcome"] == "unknown" and doc["reason"] == "interrupted"
    assert doc["trading_date"] == "2026-10-23"
    # TODAY's own session ran and was checked as usual — one broker read, today's.
    assert len(_flat_argv(env)) == 1
    assert _end_check(env)["outcome"] == "flat"


def test_m1_the_regular_run_takes_the_newest_previous_session_by_date(
    env: Env,
) -> None:
    """Ordered by trading date, not by name: a plain name sort puts the older
    `…-r2-20261022` after the newer `…-r1-20261023` and would report the wrong one."""
    _data_parents(env)
    older = _cut_stock_session(env, "2026-10-22", run=2)
    newer = _cut_stock_session(env, "2026-10-23")
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END INTERRUPTED" in r.stdout
    assert (newer / "session_end_check.json").exists()
    assert not (older / "session_end_check.json").exists()


def test_low6_the_run_number_within_a_day_is_compared_as_a_number(env: Env) -> None:
    """r10 은 r2 보다 뒤의 run 이다 — 글자로 비교하면 r2 가 가장 최근이 된다."""
    _data_parents(env)
    older = _cut_stock_session(env, "2026-10-23", run=2)
    newer = _cut_stock_session(env, "2026-10-23", run=10)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END INTERRUPTED" in r.stdout
    assert (newer / "session_end_check.json").exists()
    assert not (older / "session_end_check.json").exists()


def test_m1_a_checked_previous_session_keeps_the_regular_run_quiet(env: Env) -> None:
    _data_parents(env)
    _cut_stock_session(env, "2026-10-23", checked=True)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout


def test_m1_another_tenants_session_is_not_this_tenants_business(env: Env) -> None:
    """`stock-r*` must not reach `stock-000660-r1-…` (the $WT_OLD_GLOB reading)."""
    _data_parents(env)
    other = _cut_stock_session(env, "2026-10-23", symbol=_STOCK_SYMBOLS[1])
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert not (other / "session_end_check.json").exists()


def test_m1_a_futures_regular_run_sweeps_nothing(env: Env) -> None:
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert "SESSION-END SKIPPED" in r.stdout


# --- 지문이 없는 세션은 이 기능의 것이 아니다 (리뷰 라운드 2 HIGH · 런북 §7.2-f-2) --
# 「끊겼다」의 시험은 「점검 기록이 없고 러너 pid 가 죽었다」가 아니다. 이 기능 전의
# 세션에는 **점검을 돌릴 래퍼가 없었다** — 보고하면 거짓이고, 그 세션 디렉터리에 쓴
# `unknown` 기록은 이미 지난 그 날을 `sts tos day` 에서 깨끗한 날에서 뺀다. 세션
# 디렉터리를 만들 때 쓰는 `.end_check_expected` 가 그 둘을 가른다 — #1214 부터
# `restart_stock_tenant.sh` 도 그 지문을 쓰고 대기자를 남기므로, 지문이 없는 것은
# 이 기능 전의 세션뿐이다.


def test_m1b_a_session_without_the_marker_is_not_reported_by_the_catchup(
    env: Env,
) -> None:
    """이 기능 전의 세션: 러너는 죽었고 기록은 없지만 점검할 래퍼가 없었다."""
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY, marker=False)
    r = env.daily(
        "STOCK", "--catch-up", "08:53", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert "notify-body" not in r.stdout
    assert not (session / "session_end_check.json").exists()


def test_m1b_a_previous_session_without_the_marker_keeps_the_regular_run_quiet(
    env: Env,
) -> None:
    """이 기능 전의 r2 세션(지문 없음): 그 날은 `end_check: null` 로 남는다."""
    _data_parents(env)
    old = _cut_stock_session(env, "2026-10-23", run=2, marker=False)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END INTERRUPTED" not in r.stdout
    assert "세션이 끊겼다" not in r.stdout
    assert not (old / "session_end_check.json").exists()
    # 오늘 세션은 평소대로 돌고 점검됐다.
    assert _end_check(env)["outcome"] == "flat"


def test_m1b_the_regular_stock_run_marks_the_session_it_will_check(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert (_stock_session(env, _OPEN_DAY) / ".end_check_expected").exists()


def test_m1b_a_futures_session_is_not_marked(env: Env) -> None:
    """선물 tenant 는 종료 점검을 돌리지 않는다 — 끊긴 세션 보고의 대상도 아니다."""
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert not (_long_session_dir(env) / ".end_check_expected").exists()


# --- 끊긴 세션의 알림에 보유를 싣는다 (#1359 ① · 런북 §7.2-f-2) ---------------
# 2026-12-04: 호스트가 장중에 멎고 재부팅됐다. 알림은 「세션이 끊겼다 — 종료 점검이
# 돌지 않았다」뿐이어서 1주씩 남은 보유를 아무도 듣지 못했고, 그 보유는 주말을 넘었다.
# 끊긴 세션은 자동으로 다시 뜨지 않으므로(`CATCH-UP SKIP`) 그 알림이 운영자가 손으로
# 정리할 유일한 계기다. 보유는 디스크의 증거에서 읽는다 — 리더는 세션 꼬리가 돌리는
# 하루 보고서(`day_report.py --json` 의 `holding_at_close`)이고 브로커에 묻지 않는다.

_READ_TENANT = f"cp3-setup-d-stock-{_STOCK_LEGACY_SYMBOL}"

#: 잎의 evidence 를 열지 못한 tenant 가 실제로 싣는 `error` (day_report.py:1532 의 꼴).
_UNREADABLE_LEAF = "체결을 읽지 못했다(SessionInputsError) — 이 tenant 의 손익과 깨끗한 날은 셀 수 없다"

#: 보관된 이전 잎 세대가 돈 날 — `_OPEN_DAY`(2026-10-26) 보다 앞이다.
_CARRIED_LEAF_FIRST_DAY = "2026-10-22"
_CARRIED_LEAF_LAST_DAY = "2026-10-23"


def _days_document(
    *,
    day: str,
    holding: int,
    tenant: str = _READ_TENANT,
    error: str | None = None,
    standing_from: str | None = "",
    unresolved: int = 0,
    carried: int | None = None,
    carried_to: str = _CARRIED_LEAF_LAST_DAY,
) -> str:
    """`day_report.py --json` 문서에서 래퍼가 읽는 칸만, 실제 문서와 같은 꼴로.

    `standing_from` 은 그 날에 선 세대의 `from` 이다 — `None` 은 세대가 하나도 없는
    문서(잎을 못 읽었거나 잎이 아예 없는 tenant), 기본값은 그 거래일 자신이다.
    실측으로 고정한 세 경우는 아래 시험들의 주석에 있다.

    `carried` 는 이전 잎 세대의 `open_quantity_end`, `carried_to` 는 그 세대의 마지막 날이다
    (#1368). 기본값은 그 날 **앞에서** 끝난 잎 — 그 미청산은 그 날 행의 `holding_at_close`
    에 들어 있지 않다. `carried_to=day` 는 장중 재시작의 모양이고, 그때 그 수량은 이미
    그 날 행에 들어 있다.
    """
    generations = (
        []
        if standing_from is None
        else [
            {
                "tag": "live",
                "from": day if standing_from == "" else standing_from,
                "to": day,
                "fills": 1,
                "open_quantity_end": holding,
            }
        ]
    )
    if carried is not None:
        generations.insert(
            0,
            {
                "tag": "pre-rules-20261205",
                "from": _CARRIED_LEAF_FIRST_DAY,
                "to": carried_to,
                "fills": 1,
                "open_quantity_end": carried,
            },
        )
    return json.dumps(
        {
            "schema": "tos-days/1",
            "window": {"from": day, "to": day},
            "tenants": [
                {
                    "tenant": tenant,
                    "symbol": _STOCK_LEGACY_SYMBOL,
                    "error": error,
                    "generations": generations,
                    "days": [
                        {
                            "date": day,
                            "holding_at_close": holding,
                            "unresolved": [
                                {"side": "BUY", "qty": 1} for _ in range(unresolved)
                            ],
                        }
                    ],
                }
            ],
        },
        ensure_ascii=False,
    )


def _session_tree(env: Env, session: Path) -> Path:
    """그 세션이 돈 워크트리 — 래퍼는 하루 보고서를 거기서 돌린다(세션 리비전)."""
    tree = env.state / "measure" / f"wt-cp3-{session.name}"
    _write(tree / "tools/tos_cp3/day_report.py", _STUB_DAY_REPORT, 0o755)
    return tree


def _catchup_cut(env: Env, **extra: str) -> subprocess.CompletedProcess[str]:
    return env.daily(
        "STOCK",
        "--catch-up",
        "08:53",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_NOW="09:10",
        **extra,
    )


def test_1359_a_cut_sessions_telegram_carries_the_last_known_holding(
    env: Env,
) -> None:
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    tree = _session_tree(env, session)
    r = _catchup_cut(
        env, FAKE_DAYS_READ_STDOUT=_days_document(day=_OPEN_DAY, holding=1)
    )
    assert r.returncode == 0, r.stdout
    assert "세션이 끊겼다 — 종료 점검이 돌지 않았다" in r.stdout
    assert (
        f"{_STOCK_LEGACY_SYMBOL} 마지막으로 아는 보유 1주"
        " (세션이 끊기기 전 기록 · 브로커 조회가 아니다)" in r.stdout
    )
    assert f"상한 {_HOLDING_CEILING_S}s · 코드 {tree}" in r.stdout
    assert env.days_read_argv.read_text(encoding="utf-8").splitlines() == [
        "--json",
        "--from",
        _OPEN_DAY,
        "--to",
        _OPEN_DAY,
        "--state-dir",
        str(env.state),
    ]
    assert _flat_argv(env) == []
    # 기록의 `holding_qty` 는 브로커의 답이다 — 증거의 수를 거기에 적지 않는다.
    doc = json.loads((session / "session_end_check.json").read_text(encoding="utf-8"))
    assert doc["outcome"] == "unknown" and doc["reason"] == "interrupted"
    assert doc["holding_qty"] is None and doc["open_order_count"] is None


def test_1359_a_holding_of_zero_is_still_said(env: Env) -> None:
    """경우 ① 읽었고 0 이다 — 답이다. 그래도 「평탄」이라고는 하지 않는다.

    실측(실제 `day_report.build_document`, 합성 state): 읽히는 잎 →
    `error: null` · 그 날에 선 세대 1개 · `holding_at_close: 0`.
    """
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env, FAKE_DAYS_READ_STDOUT=_days_document(day=_OPEN_DAY, holding=0)
    )
    assert r.returncode == 0, r.stdout
    assert "마지막으로 아는 보유 0주" in r.stdout
    assert "평탄한지 알 수 없다" in r.stdout


def test_1359_an_unreadable_leaf_is_not_a_holding_of_zero(env: Env) -> None:
    """경우 ② 잎의 evidence 를 열지 못했다 — 「보유 0주」로 적으면 거짓 보고다.

    실측(실제 `day_report.build_document`, evidence.sqlite3 에 쓰레기 바이트):
    tenant `error` 가 차고 `generations` 는 **빈 목록**이 되고, 읽은 세대만 더하는
    `_holding` 이 `holding_at_close: 0` 을 답한다(문서 rc 는 1).
    """
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_RC="1",
        FAKE_DAYS_READ_STDOUT=_days_document(
            day=_OPEN_DAY, holding=0, error=_UNREADABLE_LEAF, standing_from=None
        ),
    )
    assert r.returncode == 0, r.stdout
    assert "보유 0주" not in r.stdout
    assert f"{_STOCK_LEGACY_SYMBOL} 보유를 읽지 못했다 — 계좌를 직접 확인" in r.stdout
    # 사유는 기록에 남는다 — 운영자가 왜 모르는지 알아야 한다.
    assert "체결을 읽지 못했다(SessionInputsError)" in r.stdout


def test_1359_no_leaf_at_all_is_not_a_holding_of_zero(env: Env) -> None:
    """경우 ③ 잎이 아예 없다(빈 state·data 디렉터리) — 문서 rc 는 0 이고 보유는 0 이다.

    실측: `error: null` · `generations: []` · `holding_at_close: 0` · rc 0. 읽은
    것이 없으니 0 은 수가 아니다.
    """
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_STDOUT=_days_document(
            day=_OPEN_DAY, holding=0, standing_from=None
        ),
    )
    assert r.returncode == 0, r.stdout
    assert "보유 0주" not in r.stdout
    assert "보유를 읽지 못했다 — 계좌를 직접 확인" in r.stdout
    assert "그 거래일에 선 잎 세대가 문서에 없다" in r.stdout


def test_1359_a_generation_that_starts_after_that_day_is_not_its_holding(
    env: Env,
) -> None:
    """그 날 **뒤에** 열린 잎은 그 날의 장부가 아니다 — 새 잎은 빈 장부로 시작한다."""
    _data_parents(env)
    session = _cut_stock_session(env, "2026-10-23")
    _session_tree(env, session)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
        FAKE_DAYS_READ_STDOUT=_days_document(
            day="2026-10-23", holding=0, standing_from=_OPEN_DAY
        ),
    )
    assert r.returncode == 0, r.stdout
    assert "보유 0주" not in r.stdout
    assert "보유를 읽지 못했다 — 계좌를 직접 확인" in r.stdout


def test_1359_the_line_says_how_many_attempts_are_unresolved(env: Env) -> None:
    """보유는 아무도 관측하지 못한 체결을 빼고 센다 — 미해결이 있으면 그 수도 말한다."""
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_STDOUT=_days_document(day=_OPEN_DAY, holding=1, unresolved=2),
    )
    assert r.returncode == 0, r.stdout
    assert (
        f"{_STOCK_LEGACY_SYMBOL} 마지막으로 아는 보유 1주 · 미해결 2건"
        " (세션이 끊기기 전 기록 · 브로커 조회가 아니다)" in r.stdout
    )


def test_1359_no_unresolved_attempts_add_nothing_to_the_line(env: Env) -> None:
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env, FAKE_DAYS_READ_STDOUT=_days_document(day=_OPEN_DAY, holding=1)
    )
    assert r.returncode == 0, r.stdout
    assert "미해결" not in r.stdout.split("notify-body", 1)[1]


def test_1368_a_previous_leafs_open_quantity_is_named_too(env: Env) -> None:
    """잎을 바꾼 날 끊긴 세션 — 새 잎의 「보유 0주」 가 이전 잎의 미청산을 덮지 않는다.

    실측(실제 `day_report.build_document`, 합성 state, `test_cp3_day_report.py::
    test_holding_and_fifo_do_not_cross_a_generation_boundary` 의 세대 교체):
    `generations=[{to 2026-12-04, open_quantity_end 1}, {live from 2026-12-07}]` ·
    2026-12-07 행 `holding_at_close` 0. 그 1 은 그 날 행에도 새 잎 장부에도 없다.
    """
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_STDOUT=_days_document(day=_OPEN_DAY, holding=0, carried=1),
    )
    assert r.returncode == 0, r.stdout
    assert (
        f"{_STOCK_LEGACY_SYMBOL} 마지막으로 아는 보유 0주 · 이전 잎 미청산 1주"
        " (세션이 끊기기 전 기록 · 브로커 조회가 아니다)" in r.stdout
    )


def test_1368_an_intraday_restarts_leftover_is_not_counted_twice(env: Env) -> None:
    """같은 날 재시작이면 이전 세대의 미청산은 **이미** 그 날 행에 들어 있다.

    `day_report._holding` 은 그 날 기록을 가진 세대를 모두 더한다(`_attributed`).
    실측(같은 리더, 한 날 두 세대): `generations=[{from·to 2026-12-03, 1},
    {live from·to 2026-12-03, 1}]` · 2026-12-03 행 `holding_at_close` 2 — 여기에
    1 을 더해 말하면 원장에 없는 수량을 운영자가 찾으러 간다.
    """
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_STDOUT=_days_document(
            day=_OPEN_DAY, holding=2, carried=1, carried_to=_OPEN_DAY
        ),
    )
    assert r.returncode == 0, r.stdout
    assert "마지막으로 아는 보유 2주" in r.stdout
    assert "이전 잎 미청산" not in r.stdout.split("notify-body", 1)[1]


def test_1368_a_day_after_the_swap_does_not_repeat_the_leftover(env: Env) -> None:
    """잎을 바꾼 **그 날** 의 줄이다 — 보관된 옛 세대의 미청산이 그 뒤로 끊긴 날마다
    다시 붙으면, 정작 그 날 생긴 미청산이 그 소음에 묻힌다.
    """
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_STDOUT=_days_document(
            day=_OPEN_DAY, holding=0, carried=1, standing_from="2026-10-24"
        ),
    )
    assert r.returncode == 0, r.stdout
    assert "마지막으로 아는 보유 0주" in r.stdout
    assert "이전 잎 미청산" not in r.stdout.split("notify-body", 1)[1]


def test_1359_a_holding_it_could_not_read_is_said_out_loud(env: Env) -> None:
    """읽지 못한 보유를 줄에서 **빼지** 않는다 — 침묵은 「보유 없음」으로 읽힌다."""
    _data_parents(env)
    # 그 세션의 워크트리가 이미 없다(지워졌다 · 이 보고 전의 리비전).
    _cut_stock_session(env, _OPEN_DAY)
    r = _catchup_cut(env)
    assert r.returncode == 0, r.stdout
    assert "세션이 끊겼다 — 종료 점검이 돌지 않았다" in r.stdout
    assert f"{_STOCK_LEGACY_SYMBOL} 보유를 읽지 못했다 — 계좌를 직접 확인" in r.stdout
    assert not env.days_read_argv.exists()


def test_1359_a_refused_read_is_not_a_quantity(env: Env) -> None:
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(env, FAKE_DAYS_READ_RC="2")
    assert r.returncode == 0, r.stdout
    assert "보유를 읽지 못했다 — 계좌를 직접 확인" in r.stdout
    assert "하루 보고서 rc=2" in r.stdout


def test_1359_another_tenants_row_is_not_this_tenants_holding(env: Env) -> None:
    """한 문서에 다섯 tenant 가 있다 — 남의 행을 이 tenant 의 보유로 읽지 않는다."""
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_STDOUT=_days_document(
            day=_OPEN_DAY, holding=7, tenant=f"cp3-setup-d-stock-{_STOCK_SYMBOLS[1]}"
        ),
    )
    assert r.returncode == 0, r.stdout
    assert "7주" not in r.stdout
    assert "보유를 읽지 못했다 — 계좌를 직접 확인" in r.stdout


def test_1359_rc_1_with_read_evidence_is_still_an_answer(env: Env) -> None:
    """rc 1 은 문서 전체에 「셀 수 없는 것이 하나 있다」다 — 게이트가 아니다.

    남의 tenant 의 날이나 종료 점검 불일치만으로도 1 이 된다. 그래서 이 tenant 의
    칸(`error` 없음 · 그 날에 선 세대 있음)이 판정하고, rc 는 기록에만 남는다.
    경우 ②③(rc 와 무관하게 읽히지 않은 0)은 위의 두 시험이 막는다.
    """
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        FAKE_DAYS_READ_RC="1",
        FAKE_DAYS_READ_STDOUT=_days_document(day=_OPEN_DAY, holding=2),
    )
    assert r.returncode == 0, r.stdout
    assert "마지막으로 아는 보유 2주" in r.stdout


@pytest.mark.parametrize(
    ("knob", "ceiling"),
    [
        ("08", "8"),
        ("0", str(_HOLDING_CEILING_S)),
        ("00", str(_HOLDING_CEILING_S)),
        ("", str(_HOLDING_CEILING_S)),
        ("abc", str(_HOLDING_CEILING_S)),
        ("30", "30"),
    ],
)
def test_1359_a_ceiling_knob_the_wrapper_cannot_use_cannot_stop_the_report(
    env: Env, knob: str, ceiling: str
) -> None:
    """`timeout 0s` 는 상한을 아예 없애고 `08` 은 8진수 산술로 셸을 중단시킨다."""
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY)
    _session_tree(env, session)
    r = _catchup_cut(
        env,
        CP3_DAILY_HOLDING_READ_CEILING_S=knob,
        FAKE_DAYS_READ_STDOUT=_days_document(day=_OPEN_DAY, holding=1),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "value too great for base" not in r.stdout + r.stderr
    assert f"상한 {ceiling}s" in r.stdout
    assert "마지막으로 아는 보유 1주" in r.stdout


def test_1359_the_regular_runs_sweep_reads_the_previous_sessions_day(
    env: Env,
) -> None:
    """두 번째 자리도 같은 리더를 쓴다 — 읽는 날은 **그 세션의** 거래일이다."""
    _data_parents(env)
    cut = _cut_stock_session(env, "2026-10-23")
    _session_tree(env, cut)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
        FAKE_DAYS_READ_STDOUT=_days_document(day="2026-10-23", holding=3),
    )
    assert r.returncode == 0, r.stdout
    assert "마지막으로 아는 보유 3주" in r.stdout
    assert env.days_read_argv.read_text(encoding="utf-8").splitlines()[1:5] == [
        "--from",
        "2026-10-23",
        "--to",
        "2026-10-23",
    ]
    # 오늘 세션은 평소대로 돌고 점검됐다 — 브로커 조회는 오늘 것 하나뿐이다.
    assert len(_flat_argv(env)) == 1
    assert _end_check(env)["outcome"] == "flat"


def test_1359_a_futures_catchup_reads_no_holding(env: Env) -> None:
    """synthetic venue: 다음 거래일로 넘어갈 브로커 보유가 없다."""
    _data_parents(env)
    session = env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    session.mkdir(parents=True)
    (session / "runner.pid").write_text("2\n", encoding="utf-8")
    _session_tree(env, session)
    r = env.daily(
        "LONG", "--catch-up", "08:38", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_NOW="09:10"
    )
    assert r.returncode == 0, r.stdout
    assert "CATCH-UP SKIP" in r.stdout
    assert "보유" not in r.stdout
    assert not env.days_read_argv.exists()


# --- 어긋나는 두 알림이 이어 나가지 않는다 (#1359 ② · 래퍼 step 7) ------------
# 2026-12-07: 15:42:00 에 「세션 종료 점검 — 평탄하지 않다」 가 나가고 12초 뒤 「일일
# 세션 종료 rc=0 — 정상」 이 나갔다 — 뒤의 것이 앞의 것을 덮어 읽힌다. 종료 코드는
# 그대로다(미평탄 저녁은 실패한 세션이 아니다); 바뀌는 것은 그 줄의 문구뿐이다.


def test_1359_a_not_flat_evening_does_not_end_the_day_as_normal(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="3",
        FAKE_FLAT_STDOUT=_flat_out(*_HELD_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "세션 종료 점검 — 평탄하지 않다" in r.stdout
    assert "일일 세션 종료" in r.stdout
    assert "종료 점검: 평탄하지 않다 (보유 1주)" in r.stdout
    assert "rc=0 — 정상" not in r.stdout


def test_1359_a_flat_evening_still_ends_the_day_as_normal(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    assert "rc=0 — 정상" in r.stdout
    assert "종료 점검:" not in r.stdout


def test_1359_an_inherited_verdict_does_not_reach_a_flat_evenings_line(
    env: Env,
) -> None:
    """cron 환경이 실어 보낸 값 하나로 평탄한 저녁이 「평탄하지 않다」로 나가면 안 된다."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        END_CHECK_SUMMARY="평탄하지 않다 (보유 9주)",
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "9주" not in r.stdout
    assert "rc=0 — 정상" in r.stdout


def test_1359_a_tool_absent_evening_carries_that_verdict_too(env: Env) -> None:
    _data_parents(env)
    _remove_from_origin(env, "tools/tos_cp3/ops/mock_flat_check.py")
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY, CP3_EXPECT_ACCOUNT_FP=_FP)
    assert r.returncode == 0, r.stdout
    assert "SESSION-END SKIPPED" in r.stdout
    assert "종료 점검: 돌리지 못했다 (모름)" in r.stdout
    assert "rc=0 — 정상" not in r.stdout


def test_1359_a_failed_session_keeps_its_failure_line(env: Env) -> None:
    """미평탄 저녁은 실패한 세션이 아니고, 실패한 세션의 줄은 그대로 실패 줄이다."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_TEST_STUB_RC="3",
        FAKE_FLAT_RC="3",
        FAKE_FLAT_STDOUT=_flat_out(*_HELD_LINES),
    )
    assert r.returncode == 3, r.stdout
    assert "일일 세션 실패" in r.stdout and "rc=3" in r.stdout
    assert "일일 세션 종료" not in r.stdout


def test_low2_a_holding_quantity_it_could_not_read_is_not_zero(env: Env) -> None:
    """review LOW-2: «보유 0주» is a report that the account is empty."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="3",
        FAKE_FLAT_STDOUT=_flat_out(f"holdings {{'{_STOCK_LEGACY_SYMBOL}': -3}}"),
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END NOT-FLAT" in r.stdout
    assert "보유 수량을 읽지 못했다" in r.stdout
    assert "보유 0주" not in r.stdout
    doc = _end_check(env)
    assert doc["outcome"] == "not_flat" and doc["holding_qty"] is None


def test_low2_a_symbol_with_no_holdings_row_is_still_zero(env: Env) -> None:
    """The row's ABSENCE is what means zero — that reading is unchanged."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_RC="3",
        FAKE_FLAT_STDOUT=_flat_out(*_WORKING_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "보유 0주 · 미체결 주문 2건" in r.stdout
    assert _end_check(env)["holding_qty"] == 0


def test_low3_an_inherited_projection_flag_does_not_export_a_day_report(
    env: Env,
) -> None:
    """review LOW-3: the flag is this script's, not the environment's."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        PROJECTION_OK="1",
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "BARS EXPORT SKIPPED" in r.stdout
    assert "DAYS EXPORT" not in r.stdout
    assert not env.days_argv.exists()


# ------------- 점검의 토큰은 앱 키의 것이다 (리뷰 M2 · #1125 와 같은 읽기) --
# The three stock tenants stop at the same minute and share ONE 모의 app key, and
# KIS issues at most one token per minute per app key. Without a shared cache each
# evening's check issued its own, two of three failed, and the retries at +20s/+40s
# were still inside that minute — so every evening carried two false «모름» alerts.


def test_m2_the_check_shares_one_host_token_cache(env: Env) -> None:
    """One directory for the app key, created 0700 by the wrapper, never a session
    directory and never the repo — the token it holds is a credential."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert _flat_argv(env)[0][-2:] == ["--token-cache-dir", str(env.flat_token_cache)]
    assert env.flat_token_cache.is_dir()
    assert stat.S_IMODE(env.flat_token_cache.stat().st_mode) == 0o700
    # Outside the session directory and outside $MAIN (the checkout).
    session = _stock_session(env, _OPEN_DAY)
    assert env.flat_token_cache not in session.parents
    assert env.main not in env.flat_token_cache.parents
    # The wrapper only MAKES the directory — the tool is the one thing that opens
    # it, so no token value can reach this wrapper or its log.
    assert list(env.flat_token_cache.iterdir()) == []


def test_m2_every_stock_tenant_names_the_same_cache(env: Env) -> None:
    """Per-tenant caches would be three tokens a minute for one app key again."""
    _data_parents(env)
    named: set[str] = set()
    for symbol in _STOCK_SYMBOLS:
        argument = "STOCK" if symbol == _STOCK_LEGACY_SYMBOL else f"STOCK:{symbol}"
        r = env.daily(
            argument,
            CP3_DAILY_TODAY=_OPEN_DAY,
            CP3_EXPECT_ACCOUNT_FP=_FP,
            FAKE_FLAT_STDOUT=_flat_out("holdings {}", f"{symbol} flat (no holding)"),
        )
        assert r.returncode == 0, r.stdout
        argv = _flat_argv(env)[-1]
        named.add(argv[argv.index("--token-cache-dir") + 1])
    assert named == {str(env.flat_token_cache)}


def test_m2_an_uncreatable_cache_still_checks_and_says_so(env: Env) -> None:
    """A cache this host cannot make is one extra token, not a skipped check."""
    _data_parents(env)
    blocked = env.tmp / "blocked"
    blocked.write_text("not a directory\n", encoding="utf-8")
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_FLAT_CHECK_TOKEN_CACHE=str(blocked / "token"),
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert "공용 토큰 캐시를 만들지 못했다" in r.stdout
    assert "--token-cache-dir" not in _flat_argv(env)[0]
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout


def test_m2_the_first_attempt_is_staggered_by_the_tenants_boot_position(
    env: Env,
) -> None:
    """The SAME ×offset stagger the boots use — one constant, not a second one."""
    _data_parents(env)
    for index, symbol in enumerate(_STOCK_SYMBOLS):
        argument = "STOCK" if symbol == _STOCK_LEGACY_SYMBOL else f"STOCK:{symbol}"
        r = env.daily(
            argument,
            CP3_DAILY_TODAY=_OPEN_DAY,
            CP3_EXPECT_ACCOUNT_FP=_FP,
            CP3_DAILY_BOOT_OFFSET_S="1",
            CP3_DAILY_FLAT_CHECK_STAGGER_S="",
            FAKE_FLAT_STDOUT=_flat_out("holdings {}", f"{symbol} flat (no holding)"),
        )
        assert r.returncode == 0, r.stdout
        if index == 0:
            assert "SESSION-END 시차" not in r.stdout
        else:
            assert f"SESSION-END 시차 {index}s" in r.stdout
            assert f"STOCK_SYMBOLS 의 {index}번째" in r.stdout
        assert f"SESSION-END flat {symbol}" in r.stdout


def test_m2_the_stagger_is_inside_the_whole_checks_budget(env: Env) -> None:
    """Otherwise the cap would be «stagger + 600s», per tenant, on the flock."""
    _data_parents(env)
    r = env.daily(
        f"STOCK:{_STOCK_SYMBOLS[1]}",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_BOOT_OFFSET_S="1",
        CP3_DAILY_FLAT_CHECK_STAGGER_S="",
        CP3_DAILY_FLAT_CHECK_CEILING_S="1",
        FAKE_FLAT_RC="1",
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END 시차 1s" in r.stdout
    assert "점검 예산 1s 를 다 썼다" in r.stdout
    assert _flat_argv(env) == []


def test_m2_the_retry_pause_outlasts_the_kis_token_minute() -> None:
    """+20s/+40s landed inside the very minute that made the read fail."""
    assert _FLAT_SLEEP_S >= 65, _FLAT_SLEEP_S
    assert _FLAT_SLEEP_S == _BOOT_OFFSET_S, (_FLAT_SLEEP_S, _BOOT_OFFSET_S)


def test_m2_the_ceiling_still_covers_the_whole_check() -> None:
    """Stagger + every retry pause must leave the ATTEMPTS at least the 240 s the
    whole check used to get — a cap that cannot fit its own retries is a cap that
    reports «모름» on a working broker."""
    worst_stagger = (len(_STOCK_SYMBOLS) - 1) * _BOOT_OFFSET_S
    pauses = (_FLAT_TRIES - 1) * _FLAT_SLEEP_S
    assert _FLAT_CEILING_S - worst_stagger - pauses >= 240, (
        _FLAT_CEILING_S,
        worst_stagger,
        pauses,
    )


# ------------------------------- 부팅 전 시계 점검 (5c · #1341) --
# The host clock ran 9.1 s ahead for days, the producer dropped every bar that
# completed past its 10 s successor timeout, and 005380 lost 46% of 2026-12-08's
# bars. Nothing on the session path measured the clock. This step measures it
# before the runner starts — and may never refuse, delay or fail a boot.

_CLOCK_DEFAULT_SERVERS = "time.google.com time.cloudflare.com pool.ntp.org"
_CLOCK_WARN_MS = _wrapper_default("CLOCK_CHECK_WARN_MS")
_CLOCK_CEILING_S = _wrapper_default("CLOCK_CHECK_CEILING_S")
_CLOCK_TIMEOUT_S = _wrapper_default("CLOCK_CHECK_TIMEOUT_S")
#: 백스톱은 손잡이가 아니라 고정 여유다 — 래퍼에서 읽는다.
_CLOCK_BACKSTOP_MARGIN_S = int(
    re.search(
        r"^CLOCK_CHECK_BACKSTOP_S=\$\(\(CLOCK_CHECK_CEILING_S \+ ([0-9]+)\)\)",
        (_REPO_ROOT / _WRAPPER_REL).read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    ).group(
        1
    )  # type: ignore[union-attr]
)

_CLOCK_SKEWED_LINE = "skewed offset=+9102ms (bound 1000ms · 서버 3 중 3 응답)"
_CLOCK_UNMEASURED_LINE = "unmeasured offset=? (bound 1000ms · 서버 3 중 0 응답) — 모름"


def _clock_argv(env: Env) -> list[list[str]]:
    """One row per call: [module path, *the wrapper's arguments]."""
    if not env.clock_argv.exists():
        return []
    return [
        line.split()
        for line in env.clock_argv.read_text(encoding="utf-8").splitlines()
        if line
    ]


def _line_index(stdout: str, needle: str) -> int:
    return next(i for i, line in enumerate(stdout.splitlines()) if needle in line)


def test_1341_the_clock_check_runs_from_the_session_tree_with_the_days_inputs(
    env: Env,
) -> None:
    """The session's own worktree and session directory, and the wrapper's knobs."""
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY, CP3_EXPECT_ACCOUNT_FP=_FP)
    assert r.returncode == 0, r.stdout
    calls = _clock_argv(env)
    assert len(calls) == 1, calls
    assert calls[0] == [
        str(_stock_wt(env, _OPEN_DAY) / "tools/tos_cp3/ops/clock_check.py"),
        "--session-dir",
        str(_stock_session(env, _OPEN_DAY)),
        "--tenant",
        "STOCK",
        "--trading-date",
        _OPEN_DAY,
        "--servers",
        *_CLOCK_DEFAULT_SERVERS.split(),
        "--timeout-s",
        str(_CLOCK_TIMEOUT_S),
        "--ceiling-s",
        str(_CLOCK_CEILING_S),
        "--warn-abs-offset-ms",
        str(_CLOCK_WARN_MS),
    ]
    # The record the status board reads lands in the session directory, which
    # therefore existed before the module ran.
    assert (_stock_session(env, _OPEN_DAY) / "clock_check.json").is_file()
    assert not list(_stock_wt(env, _OPEN_DAY).rglob("__pycache__"))


def test_1341_the_check_is_before_the_runner_is_started(env: Env) -> None:
    """A clock measured after the boot would be a measurement of nothing."""
    _data_parents(env)
    r = env.daily("STOCK", CP3_DAILY_TODAY=_OPEN_DAY, CP3_EXPECT_ACCOUNT_FP=_FP)
    assert r.returncode == 0, r.stdout
    assert _line_index(r.stdout, "CLOCK rc=") < _line_index(r.stdout, "runner pid=")
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert _line_index(r.stdout, "CLOCK rc=") < _line_index(r.stdout, "runner rc=")


@pytest.mark.parametrize("tenant", ["LONG", "SHORT", "STOCK", *_EXTRA_STOCK_SYMBOLS])
def test_1341_every_tenant_kind_measures_the_clock(env: Env, tenant: str) -> None:
    """The clock is the host's, not a tenant's — all five producers lost bars."""
    _data_parents(env)
    argument = tenant if tenant in ("LONG", "SHORT", "STOCK") else f"STOCK:{tenant}"
    r = env.daily(argument, CP3_DAILY_TODAY=_OPEN_DAY, CP3_EXPECT_ACCOUNT_FP=_FP)
    assert r.returncode == 0, r.stdout
    calls = _clock_argv(env)
    assert len(calls) == 1, calls
    assert calls[0][calls[0].index("--tenant") + 1] == argument


def test_1341_an_ok_clock_is_one_log_line_and_no_telegram(env: Env) -> None:
    """Quiet when fine: the whole point is that a skewed morning stands out."""
    _data_parents(env)
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    clock_lines = [ln for ln in r.stdout.splitlines() if "CLOCK" in ln]
    assert len(clock_lines) == 1, clock_lines
    assert "rc=0 ok offset=+7ms (stub)" in clock_lines[0]
    assert "호스트 시계가 어긋났다" not in r.stdout


def test_1341_a_skewed_clock_sends_one_telegram_and_still_boots(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        FAKE_CLOCK_RC="10",
        FAKE_CLOCK_STDOUT=_CLOCK_SKEWED_LINE,
    )
    assert r.returncode == 0, r.stdout
    assert f"CLOCK rc=10 {_CLOCK_SKEWED_LINE}" in r.stdout
    assert "호스트 시계가 어긋났다" in r.stdout
    assert _CLOCK_SKEWED_LINE in r.stdout
    assert "Windows 시간 서비스(w32time)" in r.stdout
    assert r.stdout.count("호스트 시계가 어긋났다") == 1
    # The session ran anyway, and its own end telegram is the normal one.
    assert "TENANT_DIRECTION=LONG" in _runner_out(env, "long", _OPEN_DAY)
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


def test_1341_an_unmeasured_clock_is_a_log_line_and_no_telegram(env: Env) -> None:
    """«측정 못 했다» is not an incident — the bars are the incident."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        FAKE_CLOCK_RC="11",
        FAKE_CLOCK_STDOUT=_CLOCK_UNMEASURED_LINE,
    )
    assert r.returncode == 0, r.stdout
    assert f"CLOCK rc=11 {_CLOCK_UNMEASURED_LINE}" in r.stdout
    assert "호스트 시계가 어긋났다" not in r.stdout
    assert "TENANT_DIRECTION=LONG" in _runner_out(env, "long", _OPEN_DAY)


def test_1341_a_module_that_cannot_even_bound_itself_hits_the_backstop(
    env: Env,
) -> None:
    """The `timeout` is the backstop: the MODULE bounds itself and writes its
    record inside its own ceiling (tests/tools/test_cp3_clock_check.py), so this
    only catches one that cannot run at all. A wedged step still boots the day."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_CLOCK_CHECK_CEILING_S="1",
        FAKE_CLOCK_HANG_S="60",
    )
    assert r.returncode == 0, r.stdout
    assert "CLOCK rc=124" in r.stdout
    assert f"백스톱 {1 + _CLOCK_BACKSTOP_MARGIN_S}s 에 끊겼다" in r.stdout
    assert "모듈이 자기 상한 1s 안에 돌지도 못했다" in r.stdout
    assert "호스트 시계가 어긋났다" not in r.stdout
    assert "TENANT_DIRECTION=LONG" in _runner_out(env, "long", _OPEN_DAY)
    assert not (_long_session_dir(env) / "clock_check.json").exists()


def test_1341_a_zero_ceiling_does_not_disable_the_checks_timeout(env: Env) -> None:
    _data_parents(env)
    r = env.daily(
        "LONG", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_CLOCK_CHECK_CEILING_S="0"
    )
    assert r.returncode == 0, r.stdout
    call = _clock_argv(env)[0]
    assert call[call.index("--ceiling-s") + 1] == str(_CLOCK_CEILING_S)


@pytest.mark.parametrize("stub_rc", ["0", "3"])
def test_1341_a_check_that_crashes_never_changes_the_wrappers_exit(
    env: Env, stub_rc: str
) -> None:
    """Its rc is read only to decide the telegram — never to judge the session."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_TEST_STUB_RC=stub_rc,
        FAKE_CLOCK_RAISE="the resolver exploded",
    )
    assert r.returncode == int(stub_rc), r.stdout
    assert "CLOCK rc=1 " in r.stdout
    assert "RuntimeError" in r.stdout
    assert "호스트 시계가 어긋났다" not in r.stdout
    assert "TENANT_DIRECTION=LONG" in _runner_out(env, "long", _OPEN_DAY)


def test_1341_a_revision_without_the_module_skips_loudly(env: Env) -> None:
    """A 운영 구간 pinned before this step says so by name and boots as before."""
    _data_parents(env)
    _remove_from_origin(env, "tools/tos_cp3/ops/clock_check.py")
    r = env.daily("LONG", CP3_DAILY_TODAY=_OPEN_DAY)
    assert r.returncode == 0, r.stdout
    assert "CLOCK SKIPPED" in r.stdout
    assert "clock_check.py 가 이 origin/main 리비전에 없다" in r.stdout
    assert _clock_argv(env) == []
    # No record, no telegram: an unmeasured clock is not an incident.
    assert not (_long_session_dir(env) / "clock_check.json").exists()
    assert "호스트 시계가 어긋났다" not in r.stdout
    assert "TENANT_DIRECTION=LONG" in _runner_out(env, "long", _OPEN_DAY)


def test_1341_the_stock_end_check_marker_survives_a_wedged_clock_check(
    env: Env,
) -> None:
    """The marker is written in the same breath as the directory, before this step:
    a host cut down during the clock check still leaves a session that gets
    reported as interrupted (§7.2-f-2)."""
    _data_parents(env)
    r = env.daily(
        "STOCK",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_CLOCK_CHECK_CEILING_S="1",
        FAKE_CLOCK_HANG_S="60",
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    assert (_stock_session(env, _OPEN_DAY) / ".end_check_expected").exists()
    assert _line_index(r.stdout, "CLOCK rc=") < _line_index(r.stdout, "runner pid=")


def test_1341_the_knobs_reach_the_module(env: Env) -> None:
    """Servers, the per-server timeout, the ceiling and the bound are config."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_CLOCK_CHECK_SERVERS="127.0.0.1:8123 ntp.example",
        CP3_DAILY_CLOCK_CHECK_TIMEOUT_S="4",
        CP3_DAILY_CLOCK_CHECK_CEILING_S="9",
        CP3_DAILY_CLOCK_CHECK_WARN_MS="250",
    )
    assert r.returncode == 0, r.stdout
    call = _clock_argv(env)[0]
    assert call[call.index("--servers") + 1 : call.index("--timeout-s")] == [
        "127.0.0.1:8123",
        "ntp.example",
    ]
    assert call[call.index("--timeout-s") + 1] == "4"
    assert call[call.index("--ceiling-s") + 1] == "9"
    assert call[call.index("--warn-abs-offset-ms") + 1] == "250"


def test_1341_the_default_bound_sits_between_a_synced_host_and_the_incident() -> None:
    """After the 12-08 fix the host sits within tens of ms and w32time re-syncs about
    every 4.6 h against ~2 s/day of drift (≤ 0.4 s); the incident was 9100 ms."""
    assert 400 < _CLOCK_WARN_MS < 9100, _CLOCK_WARN_MS


def test_1341_the_default_servers_are_three_independent_sources() -> None:
    """One unreachable source still leaves a median of two."""
    body = (_REPO_ROOT / _WRAPPER_REL).read_text(encoding="utf-8")
    match = re.search(
        r'^CLOCK_CHECK_SERVERS=\$\{CP3_DAILY_CLOCK_CHECK_SERVERS:-"([^"]+)"\}',
        body,
        flags=re.MULTILINE,
    )
    assert match is not None
    servers = match.group(1).split()
    assert len(servers) == 3 and len(set(servers)) == 3, servers
    assert servers == _CLOCK_DEFAULT_SERVERS.split()


def test_1341_the_whole_check_cannot_outlast_the_wrappers_own_ceiling() -> None:
    """Three servers at the per-server timeout must still fit inside the ceiling —
    otherwise the ceiling, not the servers, would decide every morning."""
    assert _CLOCK_TIMEOUT_S * 3 < _CLOCK_CEILING_S, (
        _CLOCK_TIMEOUT_S,
        _CLOCK_CEILING_S,
    )


def test_1341_the_backstop_timeout_is_wider_than_the_modules_own_ceiling() -> None:
    """#1352 review MEDIUM: the two were the same 15 s, so a module about to write
    «unmeasured» could be killed first and the status board got no record at all.
    The margin is slack for interpreter startup and that write."""
    body = (_REPO_ROOT / _WRAPPER_REL).read_text(encoding="utf-8")
    assert (
        f"CLOCK_CHECK_BACKSTOP_S=$((CLOCK_CHECK_CEILING_S + {_CLOCK_BACKSTOP_MARGIN_S}))"
        in body
    )
    assert '"${CLOCK_CHECK_BACKSTOP_S}s" \\' in body, "the timeout must use it"
    assert _CLOCK_BACKSTOP_MARGIN_S > 0


# ---------------- 재시작 세션의 종료 점검 (--session-end-check · #1214) --
# `restart_stock_tenant.sh` starts its session in the BACKGROUND and returns, so
# the wrapper's tail never ran for an r2… session: nobody asked whether that
# symbol was flat that evening and `sts tos day` left the day at
# `end_check: null`. This mode is step 6c's own block, run on a session this call
# did not start, by the waiter that script now leaves behind.

_RESTART_DAY = "2026-10-27"


def _stock_worktree(
    env: Env, day: str, run: int, *, symbol: str = _STOCK_LEGACY_SYMBOL
) -> Path:
    """The worktree a restart made for that session — the tree the check runs from."""
    wt = _stock_wt(env, day, run=run, symbol=symbol)
    wt.parent.mkdir(parents=True, exist_ok=True)
    _git("worktree", "add", "-q", "--detach", str(wt), "origin/main", cwd=env.main)
    return wt


def _restart_record(env: Env, day: str, run: int) -> dict[str, object]:
    path = _stock_session(env, day, run=run) / "session_end_check.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _end_check_run(
    env: Env, *, run: int = 2, day: str = _OPEN_DAY, **extra: str
) -> subprocess.CompletedProcess[str]:
    return env.daily(
        "STOCK",
        "--session-end-check",
        str(run),
        day,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_END_CHECK_WAIT_POLL_S="1",
        **extra,
    )


def test_1214_the_mode_checks_a_session_this_call_did_not_start(env: Env) -> None:
    """Same block, same record, same inputs as the cron evening's step 6c."""
    _data_parents(env)
    session = _cut_stock_session(env, _OPEN_DAY, run=2, pid="")
    wt = _stock_worktree(env, _OPEN_DAY, 2)
    r = _end_check_run(env, FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES))
    assert r.returncode == 0, r.stdout
    attempts = _flat_argv(env)
    assert len(attempts) == 1, attempts
    assert attempts[0] == [
        str(wt / "tools/tos_cp3/ops/mock_flat_check.py"),
        _STOCK_LEGACY_SYMBOL,
        "--expect-account-fingerprint",
        _FP,
        "--env-file",
        f"{env.main}/.env.mock",
        "--transport-yaml",
        f"{env.state}/cp3-setup-d-stock-ops/kis_mock_transport.yaml",
        "--token-cache-dir",
        str(env.flat_token_cache),
    ]
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    doc = json.loads((session / "session_end_check.json").read_text(encoding="utf-8"))
    assert doc["outcome"] == "flat" and doc["rc"] == 0
    assert doc["tenant"] == "STOCK" and doc["trading_date"] == _OPEN_DAY


def test_1214_a_not_flat_restart_evening_alerts_exactly_like_a_cron_one(
    env: Env,
) -> None:
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY, run=2, pid="")
    _stock_worktree(env, _OPEN_DAY, 2)
    r = _end_check_run(env, FAKE_FLAT_RC="3", FAKE_FLAT_STDOUT=_flat_out(*_HELD_LINES))
    assert r.returncode == 0, r.stdout
    assert f"SESSION-END NOT-FLAT {_STOCK_LEGACY_SYMBOL} — 보유 1주" in r.stdout
    assert "세션 종료 점검 — 평탄하지 않다" in r.stdout
    assert _restart_record(env, _OPEN_DAY, 2)["outcome"] == "not_flat"


def test_1214_it_waits_for_that_sessions_runner_to_finish_first(env: Env) -> None:
    """Checking a running session would read a book that is still moving."""
    _data_parents(env)
    _stock_worktree(env, _OPEN_DAY, 2)
    runner = _live_pid("run_tenant_session.sh")
    try:
        _cut_stock_session(env, _OPEN_DAY, run=2, pid=str(runner.pid))
        with subprocess.Popen(
            [
                "/bin/bash",
                str(env.main / _WRAPPER_REL),
                "STOCK",
                "--session-end-check",
                "2",
                _OPEN_DAY,
            ],
            env={
                **env.base_env,
                "CP3_EXPECT_ACCOUNT_FP": _FP,
                "CP3_DAILY_END_CHECK_WAIT_POLL_S": "1",
                "FAKE_FLAT_STDOUT": _flat_out(*_FLAT_LINES),
            },
            stdout=subprocess.PIPE,
            text=True,
        ) as waiter:
            # Still waiting while the runner lives: nothing asked the broker yet.
            time.sleep(2)
            assert _flat_argv(env) == []
            runner.terminate()
            runner.wait(timeout=10)
            out = waiter.communicate(timeout=60)[0]
    finally:
        runner.kill()
    assert waiter.returncode == 0, out
    assert "END-CHECK 대기" in out
    assert "END-CHECK 러너가 끝났다" in out
    assert len(_flat_argv(env)) == 1
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in out


def test_1214_the_wait_has_a_ceiling_and_gives_up_without_checking(env: Env) -> None:
    """A runner that never dies must not leave a waiter polling for ever."""
    _data_parents(env)
    _stock_worktree(env, _OPEN_DAY, 2)
    runner = _live_pid("run_tenant_session.sh")
    try:
        _cut_stock_session(env, _OPEN_DAY, run=2, pid=str(runner.pid))
        r = _end_check_run(env, CP3_DAILY_END_CHECK_WAIT_CEILING_S="1")
    finally:
        runner.kill()
        runner.wait(timeout=10)
    assert r.returncode == 0, r.stdout
    assert "END-CHECK 포기" in r.stdout
    assert "점검하지 않았다" in r.stdout
    assert _flat_argv(env) == []
    assert not (
        _stock_session(env, _OPEN_DAY, run=2) / "session_end_check.json"
    ).exists()


def test_1214_a_session_that_is_already_checked_is_left_alone(env: Env) -> None:
    """The record's presence is the idempotence: no second broker read, no second
    telegram, whatever starts a second waiter."""
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY, run=2, pid="", checked=True)
    _stock_worktree(env, _OPEN_DAY, 2)
    r = _end_check_run(env)
    assert r.returncode == 0, r.stdout
    assert "END-CHECK SKIP" in r.stdout
    assert "이미 점검 기록이 있다" in r.stdout
    assert _flat_argv(env) == []
    assert "세션 종료 점검" not in r.stdout


def test_1214_a_session_directory_that_is_not_there_is_a_quiet_skip(env: Env) -> None:
    _data_parents(env)
    r = _end_check_run(env, run=7)
    assert r.returncode == 0, r.stdout
    assert "END-CHECK SKIP" in r.stdout
    assert "그 세션 디렉터리가 없다" in r.stdout
    assert _flat_argv(env) == []


def test_1214_the_date_is_the_sessions_own_not_this_calls_clock(env: Env) -> None:
    """The waiter starts in the morning and returns after the close — «today» at
    that point is not reliably the session's trading date."""
    _data_parents(env)
    session = _cut_stock_session(env, _RESTART_DAY, run=3, pid="")
    _stock_worktree(env, _RESTART_DAY, 3)
    r = _end_check_run(
        env,
        run=3,
        day=_RESTART_DAY,
        CP3_DAILY_TODAY=_OPEN_DAY,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout
    doc = json.loads((session / "session_end_check.json").read_text(encoding="utf-8"))
    assert doc["trading_date"] == _RESTART_DAY
    assert _flat_argv(env)[0][0].startswith(str(_stock_wt(env, _RESTART_DAY, 3)))


def test_1214_the_mode_starts_no_session_and_takes_no_lock(env: Env) -> None:
    """It waits out a whole session; the flock belongs to the morning's own run."""
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY, run=2, pid="")
    _stock_worktree(env, _OPEN_DAY, 2)
    env.locks.mkdir(exist_ok=True)
    with open(env.locks / "cp3-stock-tenant-daily.wrapper.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = _end_check_run(env, FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES))
    assert r.returncode == 0, r.stdout
    assert "lock busy" not in r.stdout
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    # No session of its own, and no clock check either: it boots nothing.
    assert not _stock_session(env, _OPEN_DAY, run=1).exists()
    assert "runner pid=" not in r.stdout
    assert _clock_argv(env) == []


@pytest.mark.parametrize("run", ["", "0", "-1", "two", "1x"])
def test_1214_a_run_number_the_mode_cannot_read_is_refused(env: Env, run: str) -> None:
    """A number read loosely would name another session's directory."""
    _data_parents(env)
    r = env.daily("STOCK", "--session-end-check", run, CP3_EXPECT_ACCOUNT_FP=_FP)
    assert r.returncode == 2, r.stdout
    assert "bad --session-end-check run number" in r.stderr
    assert _flat_argv(env) == []


def test_1214_an_argument_after_the_date_is_refused(env: Env) -> None:
    r = env.daily("STOCK", "--session-end-check", "2", _OPEN_DAY, "0")
    assert r.returncode == 2, r.stdout
    assert "unexpected argument '0'" in r.stderr


def test_1214_a_revision_without_the_tool_is_unknown_not_silence(env: Env) -> None:
    """Same fail-closed reading as the cron evening: a tree that is gone by then —
    or pinned before the check — is 모름, loud, never «평탄»."""
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY, run=2, pid="")
    wt = _stock_worktree(env, _OPEN_DAY, 2)
    (wt / "tools/tos_cp3/ops/mock_flat_check.py").unlink()
    r = _end_check_run(env)
    assert r.returncode == 0, r.stdout
    assert "SESSION-END SKIPPED" in r.stdout
    assert "세션 종료 점검 — 돌리지 못했다 (모름)" in r.stdout
    doc = _restart_record(env, _OPEN_DAY, 2)
    assert doc["outcome"] == "unknown" and doc["reason"] == "tool_absent"


def test_1214_a_futures_tenant_has_no_broker_to_ask_here_either(env: Env) -> None:
    _data_parents(env)
    session = env.state / "cp3-sessions" / f"long-{_OPEN_DAY.replace('-', '')}"
    session.mkdir(parents=True)
    r = env.daily(
        "LONG",
        "--session-end-check",
        "1",
        _OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_END_CHECK_WAIT_POLL_S="1",
    )
    assert r.returncode == 0, r.stdout
    assert "SESSION-END SKIPPED" in r.stdout
    assert "synthetic 선물 tenant" in r.stdout
    assert not (session / "session_end_check.json").exists()


# -------- 손잡이 하나가 부팅을 멈추지 못한다 (#1352 리뷰 2라운드) --
# `$((08 + 5))` 는 bash 에서 «value too great for base» 이고, 그 오류는 비대화형 셸을 그
# 자리에서 중단시킨다. 백스톱 산술이 들어오면서 시계 점검의 상한 손잡이가 처음으로 그런
# 자리를 갖게 됐다 — 부팅 **전** 단계라 그것은 그 아침 다섯 세션이 아예 뜨지 않는 것이다.

_CLOCK_DEFAULTED = str(_CLOCK_CEILING_S)


@pytest.mark.parametrize(
    ("knob", "ceiling"),
    [
        ("08", "8"),
        ("09", "9"),
        ("018", "18"),
        ("00", _CLOCK_DEFAULTED),
        ("0", _CLOCK_DEFAULTED),
        ("", _CLOCK_DEFAULTED),
        ("abc", _CLOCK_DEFAULTED),
        ("15", "15"),
    ],
)
def test_1341_a_leading_zero_ceiling_cannot_stop_the_boot(
    env: Env, knob: str, ceiling: str
) -> None:
    """Whatever is in that knob, the day boots and the module gets a base-10 value."""
    _data_parents(env)
    r = env.daily(
        "LONG", CP3_DAILY_TODAY=_OPEN_DAY, CP3_DAILY_CLOCK_CHECK_CEILING_S=knob
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "value too great for base" not in r.stdout + r.stderr
    call = _clock_argv(env)[0]
    assert call[call.index("--ceiling-s") + 1] == ceiling
    # The boot itself, and the wrapper's own end line, are untouched.
    assert "TENANT_DIRECTION=LONG" in _runner_out(env, "long", _OPEN_DAY)
    assert "일일 세션 종료" in r.stdout and "정상" in r.stdout


def test_1341_the_backstop_is_computed_from_the_normalised_ceiling(env: Env) -> None:
    """`01` is ceiling 1, so the backstop is 1 + the margin — not an octal abort."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_CLOCK_CHECK_CEILING_S="01",
        FAKE_CLOCK_HANG_S="60",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    call = _clock_argv(env)[0]
    assert call[call.index("--ceiling-s") + 1] == "1"
    assert f"백스톱 {1 + _CLOCK_BACKSTOP_MARGIN_S}s 에 끊겼다" in r.stdout
    assert "모듈이 자기 상한 1s 안에 돌지도 못했다" in r.stdout
    assert "TENANT_DIRECTION=LONG" in _runner_out(env, "long", _OPEN_DAY)


@pytest.mark.parametrize("knob", ["08", "00", "abc", ""])
def test_1341_the_other_two_clock_knobs_are_read_the_same_way(
    env: Env, knob: str
) -> None:
    """They only reach the module as strings today — one reading of the knobs, so a
    later line that does arithmetic on them cannot reintroduce the abort."""
    _data_parents(env)
    r = env.daily(
        "LONG",
        CP3_DAILY_TODAY=_OPEN_DAY,
        CP3_DAILY_CLOCK_CHECK_TIMEOUT_S=knob,
        CP3_DAILY_CLOCK_CHECK_WARN_MS=knob,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    call = _clock_argv(env)[0]
    expected_timeout = "8" if knob == "08" else str(_CLOCK_TIMEOUT_S)
    expected_warn = "8" if knob == "08" else str(_CLOCK_WARN_MS)
    assert call[call.index("--timeout-s") + 1] == expected_timeout
    assert call[call.index("--warn-abs-offset-ms") + 1] == expected_warn


@pytest.mark.parametrize("knob", ["08", "00", "abc"])
def test_1214_a_leading_zero_poll_cannot_abort_the_waiter(env: Env, knob: str) -> None:
    """The poll is added up each round, so `08` used to abort the waiter mid-wait
    and that session's evening would never be checked."""
    _data_parents(env)
    _cut_stock_session(env, _OPEN_DAY, run=2, pid="")
    _stock_worktree(env, _OPEN_DAY, 2)
    r = env.daily(
        "STOCK",
        "--session-end-check",
        "2",
        _OPEN_DAY,
        CP3_EXPECT_ACCOUNT_FP=_FP,
        CP3_DAILY_END_CHECK_WAIT_POLL_S=knob,
        FAKE_FLAT_STDOUT=_flat_out(*_FLAT_LINES),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "value too great for base" not in r.stdout + r.stderr
    assert f"SESSION-END flat {_STOCK_LEGACY_SYMBOL}" in r.stdout
    assert _restart_record(env, _OPEN_DAY, 2)["outcome"] == "flat"
