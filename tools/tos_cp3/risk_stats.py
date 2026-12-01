"""일별 손익의 낙폭 통계와 방향을 반영한 불리한 가격 차이."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal


def drawdown_stats(
    daily_pnl: Sequence[Decimal | None],
) -> dict[str, Decimal | int | None]:
    """누적 손익의 최대 낙폭, 최악 일일손익, 최대 연속 손실 일수를 계산한다."""
    values = [pnl for pnl in daily_pnl if pnl is not None]
    if not values or len(values) != len(daily_pnl):
        return {"mdd": None, "worst_day": None, "max_loss_streak": None}

    cumulative = Decimal(0)
    peak = Decimal(0)
    mdd = Decimal(0)
    loss_streak = 0
    max_loss_streak = 0
    for pnl in values:
        cumulative += pnl
        peak = max(peak, cumulative)
        mdd = max(mdd, peak - cumulative)
        if pnl < 0:
            loss_streak += 1
            max_loss_streak = max(max_loss_streak, loss_streak)
        else:
            loss_streak = 0

    return {
        "mdd": mdd,
        "worst_day": min(values),
        "max_loss_streak": max_loss_streak,
    }


def adverse_diff(
    side: str, reference: Decimal, price: Decimal
) -> tuple[Decimal, Decimal]:
    """기준가 대비 불리한 쪽을 양수로 한 가격 차이를 원과 bp로 반환한다."""
    if side not in ("BUY", "SELL"):
        raise ValueError(f"unsupported side: {side!r}")
    if reference <= 0:
        raise ValueError("reference must be positive")

    difference = price - reference if side == "BUY" else reference - price
    return difference, difference / reference * Decimal(10_000)
