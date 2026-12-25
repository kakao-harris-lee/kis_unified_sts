"""ScheduledEvent dataclass, its YAML loader, and the futures session-time reader."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScheduledEvent:
    """A macro calendar event that may influence trading decisions."""

    event_id: str
    event_type: str
    scheduled_at: datetime  # tz-aware
    impact_tier: int  # 1 = top tier, 3 = minor


def load_scheduled_events(path: str) -> list[ScheduledEvent]:
    """Parse a ``scheduled_events.yaml`` file and return a list of ScheduledEvent.

    Each event's ``scheduled_at`` is an ISO 8601 string converted to a
    tz-aware ``datetime`` with UTC tzinfo.
    """
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    raw_events = data.get("events", [])
    events: list[ScheduledEvent] = []
    for item in raw_events:
        scheduled_at_str: str = item["scheduled_at"]
        # Parse ISO 8601; Python 3.11+ fromisoformat handles Z suffix
        dt = datetime.fromisoformat(scheduled_at_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        events.append(
            ScheduledEvent(
                event_id=item["event_id"],
                event_type=item["event_type"],
                scheduled_at=dt,
                impact_tier=int(item["impact_tier"]),
            )
        )
    return events


#: (config_path, "open"|"close") -> (hour, minute).
_FUTURES_OPEN_CACHE: dict[tuple[str, str], tuple[int, int]] = {}
# Fallbacks only — config/market_schedule.yaml is the source of truth. Used
# (with a WARNING) when the file or the key cannot be read.
_FUTURES_REGULAR_DEFAULTS: dict[str, tuple[int, int]] = {
    "open": (8, 45),
    "close": (15, 45),
}


def load_futures_open_from_config(
    config_path: str = "config/market_schedule.yaml",
) -> tuple[int, int]:
    """Read ``market_schedule.futures.regular.open`` as ``(hour, minute)`` KST.

    Cached per *config_path* so a per-bar caller (``tools/tos_cp3``'s field
    producer is the one left) pays the I/O cost once per process.
    Never raises: an unreadable file, a missing key, or an unparseable value
    logs one WARNING and returns 08:45.
    """
    return _load_futures_regular_time("open", config_path)


def load_futures_close_from_config(
    config_path: str = "config/market_schedule.yaml",
) -> tuple[int, int]:
    """Read ``market_schedule.futures.regular.close`` as ``(hour, minute)`` KST.

    Same caching and fallback contract as :func:`load_futures_open_from_config`
    (fallback 15:45).
    """
    return _load_futures_regular_time("close", config_path)


def _load_futures_regular_time(field: str, config_path: str) -> tuple[int, int]:
    cache_key = (config_path, field)
    if cache_key in _FUTURES_OPEN_CACHE:
        return _FUTURES_OPEN_CACHE[cache_key]
    try:
        data = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
        raw = data["market_schedule"]["futures"]["regular"][field]
        hour_text, minute_text = str(raw).strip().split(":")[:2]
        result = (int(hour_text), int(minute_text))
        if not (0 <= result[0] < 24 and 0 <= result[1] < 60):
            raise ValueError(f"{raw!r} is not a valid HH:MM")
    except Exception as e:  # noqa: BLE001 - never raise into a per-tick caller
        result = _FUTURES_REGULAR_DEFAULTS[field]
        logger.warning(
            "%s::market_schedule.futures.regular.%s unreadable (%r); using %02d:%02d",
            config_path,
            field,
            e,
            *result,
        )
    # The fallback is cached too, so a missing file warns once, not per tick.
    _FUTURES_OPEN_CACHE[cache_key] = result
    return result


def _reset_futures_open_cache() -> None:
    """Clear the cached futures open/close lookups.

    Intended for test isolation: an autouse fixture clears this between tests so
    a value cached by one test (e.g. via a temp config path) cannot leak into
    another, especially under pytest-xdist where module-level state is shared
    within a worker process.
    """
    _FUTURES_OPEN_CACHE.clear()
