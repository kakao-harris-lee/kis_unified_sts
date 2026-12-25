"""`shared.indicators.momentum` 특성화(characterization) 스냅샷.

스트리밍 런타임 경로가 2026-12-26 에 지워지기 전까지 이 모듈은 두 경로의 parity
하네스였다. 남은 것은 shared 경로의 커밋된 기대값뿐이다.
"""

import pandas as pd
import pytest

from shared.indicators.momentum import RSICalculator, StochasticCalculator

pytestmark = pytest.mark.unit


_RSI_SHARED_WILDER = 47.099143

_STOCH_K_SHARED = 56.017756
_STOCH_D_SHARED = 77.266641

_SNAPSHOT_ABS_TOL = 5e-3


def test_rsi_shared_uses_wilder_ema_smoothing(frame: pd.DataFrame) -> None:
    """shared RSI 는 Wilder EMA(alpha=1/period) 방식임을 스냅샷으로 고정."""
    rsi_shared = float(RSICalculator(period=14).calculate(frame)["rsi"].iloc[-1])
    assert rsi_shared == pytest.approx(_RSI_SHARED_WILDER, abs=_SNAPSHOT_ABS_TOL)


def test_stochastic_shared_values_snapshotted(frame: pd.DataFrame) -> None:
    """shared Stochastic 의 ``sto_k``/``sto_d`` 현재 값 스냅샷."""
    shared_df = StochasticCalculator().calculate(frame)
    sto_k = float(shared_df["sto_k"].iloc[-1])
    sto_d = float(shared_df["sto_d"].iloc[-1])

    assert sto_k == pytest.approx(_STOCH_K_SHARED, abs=_SNAPSHOT_ABS_TOL)
    assert sto_d == pytest.approx(_STOCH_D_SHARED, abs=_SNAPSHOT_ABS_TOL)
