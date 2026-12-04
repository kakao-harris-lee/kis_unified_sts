"""지표 시험이 공유하는 결정론적 64봉 OHLCV 입력."""

from __future__ import annotations

import math

import pandas as pd
import pytest

N_BARS = 64


def build_ohlcv() -> dict[str, list[float]]:
    """결정론적 OHLCV 딕셔너리 — 호출마다 새 리스트를 낸다."""
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []
    for i in range(N_BARS):
        close = 100.0 + 0.12 * i + 4.0 * math.sin(i / 4.0) + 1.5 * math.cos(i / 2.3)
        span = 0.8 + 0.5 * abs(math.sin(i / 3.0))
        high = close + span
        low = close - span * (0.7 + 0.3 * abs(math.cos(i / 5.0)))
        open_ = close - 0.4 * math.sin(i / 2.0)
        high = max(high, open_, close)
        low = min(low, open_, close)
        volume = 2000.0 + 900.0 * abs(math.sin(i / 2.5)) + 15.0 * i
        opens.append(open_)
        highs.append(high)
        lows.append(low)
        closes.append(close)
        volumes.append(volume)
    return {
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
    }


@pytest.fixture(scope="module")
def ohlcv() -> dict[str, list[float]]:
    """모듈 스코프 결정론적 OHLCV (읽기 전용으로만 사용)."""
    return build_ohlcv()


@pytest.fixture
def frame(ohlcv: dict[str, list[float]]) -> pd.DataFrame:
    """Fresh DataFrame per test (calculators mutate the input frame)."""
    return pd.DataFrame(ohlcv)
