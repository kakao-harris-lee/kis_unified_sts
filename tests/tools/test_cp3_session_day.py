"""#924 — the legacy-side reader of dated session overrides (tools/tos_cp3/session_day.py)."""

from __future__ import annotations

import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
import yaml

from tools.tos_cp3 import session_day
from tools.tos_cp3.live_producer import band_line
from tools.tos_cp3.live_producer.calendar import load_runtime_calendar
from tools.tos_cp3.live_producer.config import LiveProducerRefused

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SHIPPED = _REPO_ROOT / "config/tos_runtime/cp3-setup-d-long/calendar.yaml"
DAY = date(2026, 12, 3)
REGULAR = date(2026, 12, 4)


def _calendar(tmp_path: Path, overrides: dict | None = None) -> Path:
    data = yaml.safe_load(_SHIPPED.read_text(encoding="utf-8"))
    data["session_overrides"] = (
        {
            DAY.isoformat(): {
                "reason": "test fixture — fictitious late open",
                "sessions": {
                    "krx-index-futures": [
                        {
                            "phase": "CONTINUOUS",
                            "start": "09:45",
                            "end": "16:45",
                            "crosses_midnight": False,
                        }
                    ],
                },
            }
        }
        if overrides is None
        else overrides
    )
    path = tmp_path / "calendar.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _producer_config(tmp_path: Path, calendar: Path) -> Path:
    path = tmp_path / "producer.yaml"
    path.write_text(
        f"calendar_yaml: {calendar}\n"
        "calendar_session_id: krx-index-futures\n"
        "calendar_session_phase: CONTINUOUS\n",
        encoding="utf-8",
    )
    return path


def test_override_day_window_and_regular_fallback(tmp_path: Path) -> None:
    session = session_day.load_producer_session(
        _producer_config(tmp_path, _calendar(tmp_path)), repo_root=_REPO_ROOT
    )
    late = session.window(DAY)
    assert (late.start.isoformat(), late.end.isoformat(), late.overridden) == (
        "09:45:00",
        "16:45:00",
        True,
    )
    regular = session.window(REGULAR)
    assert (regular.start.isoformat(), regular.end.isoformat(), regular.overridden) == (
        "08:45:00",
        "15:45:00",
        False,
    )
    assert session.window(None) == regular
    assert session.open_delay_s(DAY) == 3600
    assert session.open_delay_s(REGULAR) == 0
    assert session.stop_at(DAY, after_close_min=5) == "16:50"
    assert session.stop_at(REGULAR, after_close_min=5) == "15:50"


SHIPPED_EXAM_DAY = date(2026, 11, 19)
SHIPPED_REGULAR_DAY = date(2026, 11, 18)
SHIPPED_EXAM_DAY_2027 = date(2027, 11, 18)
SHIPPED_NEW_YEAR_DAY_2027 = date(2027, 1, 4)

_EXAM_STOCK_WINDOWS = {
    "PRE_OPEN": ("09:30:00", "09:40:00"),
    "CONTINUOUS": ("10:00:00", "16:30:00"),
    "AFTER_HOURS": ("16:40:00", "17:00:00"),
}

_FUTURES_PRODUCER = "config/tos_probes/cp3-live-producer.yaml"
_STOCK_PRODUCER = "config/tos_probes/cp3-live-producer-stock-005930.yaml"


def _shipped(producer_rel: str) -> session_day.ProducerSession:
    return session_day.load_producer_session(
        _REPO_ROOT / producer_rel, repo_root=_REPO_ROOT
    )


def test_the_shipped_calendars_carry_every_dated_override_and_keep_regular_days() -> (
    None
):
    """The shipped producers read the dated overrides (#924) out of their tree's calendar."""
    futures = _shipped(_FUTURES_PRODUCER)
    assert sorted(str(k) for k in futures.calendar["session_overrides"]) == [
        SHIPPED_EXAM_DAY.isoformat(),
        SHIPPED_NEW_YEAR_DAY_2027.isoformat(),
        SHIPPED_EXAM_DAY_2027.isoformat(),
    ]
    regular = futures.window(SHIPPED_REGULAR_DAY)
    assert (regular.start.isoformat(), regular.end.isoformat(), regular.overridden) == (
        "08:45:00",
        "15:45:00",
        False,
    )
    assert futures.stop_at(SHIPPED_REGULAR_DAY, after_close_min=5) == "15:50"
    assert futures.open_delay_s(SHIPPED_REGULAR_DAY) == 0
    assert futures.stop_at(REGULAR, after_close_min=5) == "15:50"

    stock = _shipped(_STOCK_PRODUCER)
    assert stock.stop_at(SHIPPED_REGULAR_DAY, after_close_min=5) == "15:35"
    assert stock.open_delay_s(SHIPPED_REGULAR_DAY) == 0
    assert {
        w.phase: (w.start.isoformat(), w.end.isoformat())
        for w in session_day.windows_on(
            stock.calendar, "krx-stock", SHIPPED_REGULAR_DAY
        )
    } == {
        "PRE_OPEN": ("08:30:00", "08:40:00"),
        "CONTINUOUS": ("09:00:00", "15:30:00"),
        "AFTER_HOURS": ("15:40:00", "16:00:00"),
    }


@pytest.mark.parametrize(
    ("day", "close", "stop"),
    [
        (SHIPPED_EXAM_DAY, "16:45:00", "16:50"),
        (SHIPPED_EXAM_DAY_2027, "16:45:00", "16:50"),
        (SHIPPED_NEW_YEAR_DAY_2027, "15:45:00", "15:50"),
    ],
)
def test_a_shipped_override_opens_the_futures_session_an_hour_late(
    day: date, close: str, stop: str
) -> None:
    """Every shipped override moves the futures open to 09:45; only the exam days move the close."""
    session = _shipped(_FUTURES_PRODUCER)
    window = session.window(day)
    assert (window.start.isoformat(), window.end.isoformat(), window.overridden) == (
        "09:45:00",
        close,
        True,
    )
    assert session.stop_at(day, after_close_min=5) == stop
    assert session.open_delay_s(day) == 3600


@pytest.mark.parametrize(
    ("day", "windows", "stop"),
    [
        (SHIPPED_EXAM_DAY, _EXAM_STOCK_WINDOWS, "16:35"),
        (SHIPPED_EXAM_DAY_2027, _EXAM_STOCK_WINDOWS, "16:35"),
        (
            SHIPPED_NEW_YEAR_DAY_2027,
            {
                "PRE_OPEN": ("09:30:00", "09:40:00"),
                "CONTINUOUS": ("10:00:00", "15:30:00"),
                "AFTER_HOURS": ("15:40:00", "16:00:00"),
            },
            "15:35",
        ),
    ],
)
def test_a_shipped_override_moves_every_stock_phase(
    day: date, windows: dict[str, tuple[str, str]], stop: str
) -> None:
    """Read through the STOCK producer config: all three stock phases come from that day's entry."""
    session = _shipped(_STOCK_PRODUCER)
    assert {
        w.phase: (w.start.isoformat(), w.end.isoformat())
        for w in session_day.windows_on(session.calendar, "krx-stock", day)
    } == windows
    assert session.stop_at(day, after_close_min=5) == stop
    assert session.open_delay_s(day) == 3600


def test_band_open_follows_the_override(tmp_path: Path) -> None:
    config = _producer_config(tmp_path, _calendar(tmp_path))
    open_ms, stamp = band_line.session_open_ms(config, repo_root=_REPO_ROOT, day=DAY)
    assert stamp == "20261203"
    assert open_ms == int(
        datetime(2026, 12, 3, 9, 45, tzinfo=band_line.KST).timestamp() * 1000
    )


def test_producer_calendar_window_by_day(tmp_path: Path) -> None:
    cal = load_runtime_calendar(_calendar(tmp_path))
    assert (
        cal.window("krx-index-futures", "CONTINUOUS", DAY).end.isoformat() == "16:45:00"
    )
    assert (
        cal.window("krx-index-futures", "CONTINUOUS", REGULAR).end.isoformat()
        == "15:45:00"
    )
    assert cal.window("krx-index-futures", "CONTINUOUS").start.isoformat() == "08:45:00"


@pytest.mark.parametrize(
    "overrides",
    [
        {DAY.isoformat(): {"reason": "x"}},
        {DAY.isoformat(): {"reason": "x", "sessions": {"krx-index-futures": []}}},
        {
            DAY.isoformat(): {
                "reason": "x",
                "sessions": {
                    "krx-index-futures": [
                        {"phase": "CONTINUOUS", "start": "9h", "end": "16:45"}
                    ]
                },
            }
        },
        {"2026-12-25": {"reason": "x", "sessions": {}}},
    ],
)
def test_producer_calendar_refuses_a_malformed_override_at_load(
    tmp_path: Path, overrides: dict
) -> None:
    with pytest.raises(LiveProducerRefused):
        load_runtime_calendar(_calendar(tmp_path, overrides))


def test_cli_prints_one_value(tmp_path: Path) -> None:
    config = _producer_config(tmp_path, _calendar(tmp_path))

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-P",
                "-m",
                "tools.tos_cp3.session_day",
                *args,
                "--producer-config",
                str(config),
                "--repo-root",
                str(_REPO_ROOT),
            ],
            cwd=tmp_path,
            env={"PYTHONPATH": str(_REPO_ROOT)},
            capture_output=True,
            text=True,
            check=False,
        )

    assert (
        run("stop-at", "--date", "2026-12-03", "--after-close-min", "5").stdout
        == "16:50\n"
    )
    assert run("open-delay", "--date", "2026-12-03").stdout == "3600\n"
    assert run("open-delay", "--date", "2026-12-04").stdout == "0\n"
    shown = run("show", "--date", "2026-12-03").stdout
    assert (
        shown.strip() == "krx-index-futures CONTINUOUS 2026-12-03 09:45-16:45 OVERRIDE"
    )
    bad = run("stop-at", "--date", "2026-12-03")
    assert bad.returncode == 2 and "after-close-min" in bad.stderr


def _raw_calendar(tmp_path: Path, overrides_yaml: str) -> Path:
    """The shipped calendar with its own ``session_overrides`` block swapped for"""
    lines = _SHIPPED.read_text(encoding="utf-8").splitlines(keepends=True)
    start = next(
        i for i, line in enumerate(lines) if line.startswith("session_overrides:")
    )
    end = next(
        i
        for i, line in enumerate(lines)
        if i > start and line.startswith("futures_expiry:")
    )
    path = tmp_path / "calendar.yaml"
    path.write_text(
        "".join(lines[:start]) + overrides_yaml + "".join(lines[end:]), encoding="utf-8"
    )
    return path


_WIN = '[{phase: CONTINUOUS, start: "%s", end: "%s", crosses_midnight: false}]'


@pytest.mark.parametrize("second_key", ["2026-12-03", '"2026-12-03"'])
def test_a_repeated_override_date_is_refused_by_both_tools_loaders(
    tmp_path: Path, second_key: str
) -> None:
    """Review #963 MEDIUM, the exact input: a quoted and an unquoted (or a repeated)"""
    calendar = _raw_calendar(
        tmp_path,
        "session_overrides:\n"
        '  "2026-12-03":\n    reason: a\n    sessions:\n      krx-index-futures: '
        + _WIN % ("09:45", "16:45")
        + f"\n  {second_key}:\n    reason: b\n    sessions:\n      krx-index-futures: "
        + _WIN % ("10:45", "17:45")
        + "\n",
    )
    with pytest.raises(LiveProducerRefused, match="repeats date"):
        load_runtime_calendar(calendar)
    with pytest.raises(session_day.SessionDayError, match="repeats date"):
        session_day.load_producer_session(
            _producer_config(tmp_path, calendar), repo_root=_REPO_ROOT
        )


@pytest.mark.parametrize(
    ("body", "match"),
    [
        (
            "    sessions:\n      krx-index-futures: " + _WIN % ("09:45", "16:45"),
            "reason",
        ),
        (
            "    reason: x\n    sessions:\n      krx-bond: "
            + _WIN % ("09:45", "16:45"),
            "do not declare",
        ),
        (
            "    reason: x\n    sessions:\n      krx-index-futures: "
            '[{phase: AUCTION, start: "09:45", end: "16:45", crosses_midnight: false}]',
            "not one of",
        ),
        (
            "    reason: x\n    sessions:\n      krx-index-futures: "
            '[{phase: CONTINUOUS, start: "09:45", end: "16:45", days: [THU], crosses_midnight: false}]',
            "days",
        ),
        (
            "    reason: x\n    sessions:\n      krx-index-futures: "
            '[{phase: CONTINUOUS, start: "18:00", end: "05:00", crosses_midnight: true}]',
            "crosses_midnight",
        ),
    ],
)
def test_tools_refuses_what_the_runtime_refuses(
    tmp_path: Path, body: str, match: str
) -> None:
    calendar = _raw_calendar(
        tmp_path, '"session_overrides":\n  "2026-12-03":\n' + body + "\n"
    )
    with pytest.raises(session_day.SessionDayError, match=match):
        session_day.load_producer_session(
            _producer_config(tmp_path, calendar), repo_root=_REPO_ROOT
        )
    with pytest.raises(LiveProducerRefused, match=match):
        load_runtime_calendar(calendar)


def test_a_datetime_holiday_entry_is_refused_by_both_readers(tmp_path: Path) -> None:
    """review-1003 MEDIUM, the exact input: an unquoted ``2026-01-01 00:00:00``."""
    calendar = _raw_calendar(tmp_path, "session_overrides: {}\n")
    text = calendar.read_text(encoding="utf-8").replace(
        '  - "2026-01-01"', "  - 2026-01-01 00:00:00"
    )
    calendar.write_text(text, encoding="utf-8")
    loaded = yaml.safe_load(text)["holidays"][0]
    assert isinstance(loaded, datetime)

    with pytest.raises(session_day.SessionDayError, match="2026-01-01 00:00:00"):
        session_day.holidays_of({"holidays": [loaded]})
    with pytest.raises(LiveProducerRefused, match="2026-01-01 00:00:00"):
        load_runtime_calendar(calendar)


def test_a_plain_date_holiday_entry_is_still_accepted() -> None:
    holidays = session_day.holidays_of({"holidays": [date(2026, 1, 1), "2026-03-01"]})
    assert holidays == frozenset({date(2026, 1, 1), date(2026, 3, 1)})
    assert session_day.is_trading_day(date(2026, 1, 1), holidays) is False


def test_the_trading_day_rule_is_known_holidays_only_in_every_year() -> None:
    """2026-11-20 운영자 지시 — 달력 유지가 리스크가 되지 않게."""
    holidays = session_day.holidays_of({"holidays": ["2026-12-31", "2027-11-19"]})
    assert session_day.is_trading_day(date(2027, 1, 4), holidays) is True
    assert session_day.is_trading_day(date(2027, 11, 19), holidays) is False
    assert session_day.is_trading_day(date(2026, 12, 31), holidays) is False
    assert session_day.is_trading_day(date(2027, 1, 2), holidays) is False
    assert not hasattr(session_day, "assert_covers")
