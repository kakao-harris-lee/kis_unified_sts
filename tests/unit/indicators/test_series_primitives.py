"""Contract tests for the engine's stateful quote trackers.

The P1-b2 series primitives this module also covered lived in
``shared/indicators/series.py``, deleted on 2026-12-26 with zero callers; the
trackers remain in ``shared.indicators.engine.stateful``.
"""

from __future__ import annotations

import pytest

from shared.indicators.engine.stateful import MinuteReturnTracker, SpikeHitWindow


def test_minute_return_tracker_read_and_commit() -> None:
    tracker = MinuteReturnTracker()
    assert tracker.return_pct("A", 100, 101.0) == 0.0
    tracker.commit("A", 100, 100.0)
    assert tracker.return_pct("A", 100, 101.0) == 0.0
    assert tracker.return_pct("A", 101, 101.0) == pytest.approx(1.0)
    assert tracker.return_pct("A", 101, 101.0) == pytest.approx(1.0)
    assert tracker.return_pct("B", 101, 101.0) == 0.0
    tracker.commit("A", 101, 0.0)
    assert tracker.return_pct("A", 102, 101.0) == 0.0
    tracker.reset("A")
    assert tracker.return_pct("A", 103, 101.0) == 0.0


def test_spike_hit_window_dedupes_minutes_and_prunes() -> None:
    window = SpikeHitWindow(lookback_minutes=3)
    assert window.record_and_count("A", 100, True) == 1
    assert window.record_and_count("A", 100, False) == 1
    assert window.record_and_count("A", 101, False) == 1
    assert window.record_and_count("A", 102, True) == 2
    assert window.record_and_count("A", 103, True) == 2
    assert window.record_and_count("B", 103, True) == 1
    window.reset()
    assert window.record_and_count("A", 104, False) == 0


def test_spike_hit_window_rejects_non_positive_lookback() -> None:
    with pytest.raises(ValueError):
        SpikeHitWindow(lookback_minutes=0)
