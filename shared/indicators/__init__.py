"""공통 지표 계산기 모듈.

Usage:
    from shared.indicators import (
        OrderBookAnalyzer,
        VolumeAccelerationCalculator,
        VWAPCalculator,
    )

    # 호가 불균형
    ob = OrderBookAnalyzer()
    imbalance = ob.calculate(bid_prices, ask_prices, bid_volumes, ask_volumes)

이 이름들은 PEP 562 로 접근 시점에 해석된다. 패키지 초기화가 reference·
streaming·TA-Lib backend까지 끌어오면 선언형 필드 평가기(``.fields``)만 쓰는
CP-3 생산자도 그 비용을 내기 때문이다.
"""

from __future__ import annotations

from typing import Any

_LAZY_ATTRS = {
    "OrderBookAnalyzer": "shared.indicators.orderbook",
    "OrderBookImbalance": "shared.indicators.orderbook",
    "VolumeAccelerationCalculator": "shared.indicators.volume",
    "VolumeAcceleration": "shared.indicators.volume",
    "VWAPCalculator": "shared.indicators.volume",
    "VWAPData": "shared.indicators.volume",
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

_LAZY_MACHINERY = frozenset(
    {
        "annotations",
        "Any",
        "_LAZY_ATTRS",
        "_LAZY_MACHINERY",
        "__getattr__",
        "__dir__",
    }
)

__all__ = [
    # OrderBook
    "OrderBookAnalyzer",
    "OrderBookImbalance",
    # Volume
    "VolumeAccelerationCalculator",
    "VolumeAcceleration",
    "VWAPCalculator",
    "VWAPData",
    # Momentum
    "TRIXCalculator",
    "CCICalculator",
    "MACDCalculator",
    "StochasticCalculator",
    "RSICalculator",
    "OBVDataFrameCalculator",
    "DivergenceDetector",
    "calculate_all_momentum",
    # Contracts / resolver
    "IndicatorKind",
    "Timeframe",
    "IndicatorRequest",
    "IndicatorContract",
    "StreamingIndicatorResolver",
]


def __getattr__(name: str) -> Any:
    """Resolve a public name from its defining module on first access."""
    module_name = _LAZY_ATTRS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """Report the same surface the eager re-exports did, lazy table hidden."""
    return sorted((set(globals()) | set(_LAZY_ATTRS)) - _LAZY_MACHINERY)
