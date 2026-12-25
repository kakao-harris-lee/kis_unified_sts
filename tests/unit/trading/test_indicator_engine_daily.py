"""Tests for ``shared.indicators.daily.calculate_daily_indicators``."""

from __future__ import annotations

import pytest

from shared.indicators.daily import calculate_daily_indicators


class TestDailyIndicators:
    """Tests for calculate_daily_indicators() - SMA, EMA, RSI calculation."""

    def test_calculate_daily_indicators_without_lookahead_guard(self):
        """Runtime calls should not require optional lookahead guard arguments."""
        candles = [
            {
                "open": 100.0 + i,
                "high": 102.0 + i,
                "low": 98.0 + i,
                "close": 101.0 + i,
                "volume": 10000,
            }
            for i in range(60)
        ]

        indicators = calculate_daily_indicators(candles)

        assert "sma_20" in indicators
        assert "rsi_5" in indicators

    def test_calculate_daily_indicators_uses_optional_lookahead_guard(self):
        """Backtest callers can still pass a guard with timestamped candles."""

        class Guard:
            calls = []

            def check(self, values, timestamps, context_timestamp, context_info):
                self.calls.append((values, timestamps, context_timestamp, context_info))

        guard = Guard()
        candles = [
            {
                "timestamp": i,
                "open": 100.0 + i,
                "high": 102.0 + i,
                "low": 98.0 + i,
                "close": 101.0 + i,
                "volume": 10000,
            }
            for i in range(60)
        ]

        indicators = calculate_daily_indicators(
            candles,
            lookahead_guard=guard,
            context_timestamp=59,
            context_info="test:daily",
        )

        assert "sma_20" in indicators
        assert guard.calls
        values, timestamps, context_timestamp, context_info = guard.calls[0]
        assert values[-1] == 160.0
        assert timestamps[-1] == 59
        assert context_timestamp == 59
        assert context_info == "test:daily"


class TestDailySMAWarmup:
    """SMA must use a full window; under-warmed periods are omitted, not partial."""

    @staticmethod
    def _candles(closes: list[float]) -> list[dict]:
        return [
            {"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1000}
            for c in closes
        ]

    def test_underwarmed_sma_periods_are_omitted(self):
        """With 30 candles, sma_20 is present but sma_60 / sma_200 are omitted."""
        result = calculate_daily_indicators(
            self._candles([100.0 + i for i in range(30)]),
            sma_periods=[20, 60, 200],
            ema_periods=[5],
            rsi_period=5,
        )
        assert "sma_20" in result, "sma_20 has a full 20-window in 30 candles"
        assert "sma_60" not in result, "sma_60 must not be a partial-window mean"
        assert "sma_200" not in result, "sma_200 must not be a partial-window mean"

    def test_warmed_sma_uses_full_trailing_window(self):
        """A warmed SMA equals the mean of exactly the last `period` closes."""
        closes = [float(i) for i in range(1, 26)]
        result = calculate_daily_indicators(
            self._candles(closes),
            sma_periods=[20],
            ema_periods=[5],
            rsi_period=5,
        )
        assert result["sma_20"] == pytest.approx(sum(closes[-20:]) / 20.0)
