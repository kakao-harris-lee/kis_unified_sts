"""Pins ``shared.indicators``' public surface against its lazy export table."""

import pytest

import shared.indicators as indicators

EXPECTED_ORIGIN = {
    "OrderBookAnalyzer": "shared.indicators.orderbook",
    "OrderBookImbalance": "shared.indicators.orderbook",
    "VolumeAccelerationCalculator": "shared.indicators.engine.stateful",
    "VolumeAcceleration": "shared.indicators.engine.stateful",
    "VWAPCalculator": "shared.indicators.engine.stateful",
    "VWAPData": "shared.indicators.engine.stateful",
    "TRIXCalculator": "shared.indicators.momentum",
    "CCICalculator": "shared.indicators.momentum",
    "MACDCalculator": "shared.indicators.momentum",
    "StochasticCalculator": "shared.indicators.momentum",
    "RSICalculator": "shared.indicators.momentum",
    "OBVDataFrameCalculator": "shared.indicators.momentum",
    "DivergenceDetector": "shared.indicators.momentum",
    "calculate_all_momentum": "shared.indicators.momentum",
    "IndicatorKind": "shared.indicators.contracts",
    "Timeframe": "shared.indicators.contracts",
    "IndicatorRequest": "shared.indicators.contracts",
    "IndicatorContract": "shared.indicators.contracts",
    "StreamingIndicatorResolver": "shared.indicators.resolver",
}


def test_all_is_the_pinned_name_set() -> None:
    assert sorted(indicators.__all__) == sorted(EXPECTED_ORIGIN)
    assert len(indicators.__all__) == len(set(indicators.__all__))


@pytest.mark.parametrize("name", sorted(EXPECTED_ORIGIN))
def test_public_name_resolves_to_its_defining_module(name: str) -> None:
    obj = getattr(indicators, name)
    assert obj.__module__ == EXPECTED_ORIGIN[name]
    assert name in dir(indicators)


def test_unknown_attribute_raises_attribute_error() -> None:
    with pytest.raises(AttributeError, match="has no attribute 'NotAnIndicator'"):
        indicators.NotAnIndicator  # noqa: B018
