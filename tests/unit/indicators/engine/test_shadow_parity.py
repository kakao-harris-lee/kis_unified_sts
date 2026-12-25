"""Engine bar adapter and ``ShadowDelta`` semantics.

Until 2026-12-26 this module was the shadow-parity harness comparing the engine
against the streaming runtime's ``_calc_*`` methods. With that runtime deleted
only the engine-side pins remain.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from shared.indicators.engine.adapters import window_from_bars
from shared.indicators.engine.shadow import ShadowDelta


@pytest.fixture(scope="module")
def bars() -> list[SimpleNamespace]:
    rng = np.random.default_rng(7)
    n = 120
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.8, n))
    high = close + rng.uniform(0.05, 1.0, n)
    low = close - rng.uniform(0.05, 1.0, n)
    open_ = close + rng.normal(0.0, 0.3, n)
    vol = rng.uniform(1_000.0, 5_000.0, n)
    return [
        SimpleNamespace(
            open=float(open_[i]),
            high=float(high[i]),
            low=float(low[i]),
            close=float(close[i]),
            volume=float(vol[i]),
        )
        for i in range(n)
    ]


def test_window_from_bars_matches_input_bars(bars: list[SimpleNamespace]) -> None:
    window = window_from_bars(bars)
    assert len(window) == len(bars)
    assert window.close[-1] == pytest.approx(bars[-1].close)
    assert window.high[0] == pytest.approx(bars[0].high)


def test_shadow_delta_semantics() -> None:
    d = ShadowDelta("x", 10.0, 9.0)
    assert d.abs_delta == pytest.approx(1.0)
    assert d.rel_delta == pytest.approx(1.0 / 9.0)
    assert d.within(abs_tol=1.0)
    assert d.within(rel_tol=0.2)
    assert not d.within(abs_tol=0.5, rel_tol=0.01)
    z = ShadowDelta("y", 0.001, 0.0)
    assert z.rel_delta == float("inf")
    assert z.within(abs_tol=0.01)
