"""일별 비용 후 손익의 연구 지표 — 계획 §4.3 의 Sharpe · MDD · 최악 일손실 · 연속 손실."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

import numpy as np

from tools.tos_cp3.risk_stats import drawdown_stats

__all__ = [
    "ALPHA_UNPROVEN",
    "HALT_COSTS_UNSET",
    "HALT_NO_DAILY_SAMPLE",
    "TRADING_DAYS_PER_YEAR",
    "block_bootstrap_totals",
    "daily_after_cost_krw",
    "research_metrics",
]

# SAFETY: 252 는 일별을 연율로 바꾸는 단위 환산이지 판정 임계가 아니다 — 설정 값으로 빼면 Sharpe 의 «정의» 가 설정마다 달라지고, 서로 다른 환산으로 낸 수가 한 표에 섞인다
TRADING_DAYS_PER_YEAR = 252

ALPHA_UNPROVEN = "STRATEGY_ALPHA_UNPROVEN"

HALT_COSTS_UNSET = "COSTS_UNSET"
HALT_NO_DAILY_SAMPLE = "NO_DAILY_SAMPLE"

_PERCENTILES = (5, 50, 95)


def _decimal(raw: Any) -> Decimal | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Decimal)):
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ArithmeticError):
        return None


def daily_after_cost_krw(
    pnl: Mapping[str, Any],
) -> tuple[list[tuple[str, Decimal]], tuple[str, ...]]:
    """``(날짜별 비용 후 손익, 성과 판정을 멈추는 사유)`` — 한 리플레이 문서 하나에서만."""
    halts: list[str] = list(pnl.get("after_costs_excludes") or [])
    totals: dict[str, Decimal] = {}
    for trade in pnl.get("trades") or []:
        if not isinstance(trade, Mapping):
            continue
        net = _decimal(trade.get("hypothetical_pnl_after_costs_krw"))
        if net is None:
            if HALT_COSTS_UNSET not in halts:
                halts.append(HALT_COSTS_UNSET)
            continue
        # SAFETY: 진입한 날에 올린다 — 날을 넘겨 청산된 거래를 청산일에 올리면 그날 포지션을 열지도 않은 세션의 줄에 손익이 서고, 일별 Sharpe 의 표본 하나가 통째로 엉뚱한 날짜에 선다
        day = str(trade.get("entry_time_kst") or "")[:10]
        if len(day) != 10:
            if HALT_COSTS_UNSET not in halts:
                halts.append(HALT_COSTS_UNSET)
            continue
        totals[day] = totals.get(day, Decimal(0)) + net
    if not totals:
        halts.append(HALT_NO_DAILY_SAMPLE)
    return [(day, totals[day]) for day in sorted(totals)], tuple(halts)


def block_bootstrap_totals(
    values: Sequence[Decimal], *, block_days: int, draws: int, seed: int
) -> np.ndarray:
    """일 단위 순환 블록 부트스트랩(계획 §5.2-5)으로 다시 뽑은 구간 합계들."""
    if block_days < 1 or draws < 1:
        raise ValueError("block_days and draws must be positive")
    series = np.array([float(value) for value in values], dtype=np.float64)
    count = series.size
    if count == 0:
        raise ValueError("an empty daily series has nothing to resample")
    # SAFETY: 날을 하나씩 섞지 않고 블록째 뽑는다 — 하루 단위 i.i.d. 재표본은 연속 손실과 낙폭의 자기상관을 지워 최악 구간을 실제보다 얕게 보이게 한다
    blocks = -(-count // block_days)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, count, size=(draws, blocks))
    offsets = np.arange(block_days)
    index = (starts[:, :, None] + offsets[None, None, :]) % count
    totals = series[index.reshape(draws, -1)[:, :count]].sum(axis=1)
    return np.asarray(totals, dtype=np.float64)


def research_metrics(
    daily: Sequence[tuple[str, Decimal]],
    *,
    halts: Sequence[str] = (),
    fill_model_id: str,
    block_days: int | None = None,
    draws: int = 2000,
    seed: int = 0,
) -> dict[str, Any]:
    """계획 §4.3 의 일별 지표 한 묶음. 판정을 멈출 사유가 있으면 수를 내지 않는다."""
    verdict = ALPHA_UNPROVEN if halts or not daily else None
    document: dict[str, Any] = {
        "fill_model_id": fill_model_id,
        "days": len(daily),
        "halts": list(halts),
        "verdict": verdict,
        "daily_after_cost_krw": [[day, str(value)] for day, value in daily],
    }
    if verdict is not None:
        return document

    values = [value for _day, value in daily]
    stats = drawdown_stats(values)
    total = sum(values, Decimal(0))
    document.update(
        {
            "total_after_cost_krw": str(total),
            "mean_daily_krw": str(total / Decimal(len(values))),
            "sharpe_daily_annualized": _sharpe(values),
            "mdd_krw": None if stats["mdd"] is None else str(stats["mdd"]),
            "worst_day_krw": (
                None if stats["worst_day"] is None else str(stats["worst_day"])
            ),
            "max_loss_streak_days": stats["max_loss_streak"],
        }
    )
    if block_days is not None:
        document["block_bootstrap"] = _bootstrap_summary(
            values, block_days=block_days, draws=draws, seed=seed
        )
    return document


def _sharpe(values: Sequence[Decimal]) -> str | None:
    """일별 손익의 연율화 Sharpe. 표본이 하루거나 변동이 0이면 ``None``."""
    # SAFETY: 거래별 포인트가 아니라 **일별** 손익에서만 잰다(계획 §4.3) — 거래당 수익에 √252 를 곱한 과거 방식은 하루 여러 번 거래하면 Sharpe 를 거래 빈도만큼 부풀린다
    if len(values) < 2:
        return None
    series = np.array([float(value) for value in values], dtype=np.float64)
    deviation = float(series.std(ddof=1))
    if deviation == 0.0:
        return None
    annualized = float(series.mean()) / deviation * np.sqrt(TRADING_DAYS_PER_YEAR)
    return f"{annualized:.4f}"


def _bootstrap_summary(
    values: Sequence[Decimal], *, block_days: int, draws: int, seed: int
) -> dict[str, Any]:
    totals = block_bootstrap_totals(
        values, block_days=block_days, draws=draws, seed=seed
    )
    percentiles = np.percentile(totals, _PERCENTILES)
    return {
        "block_days": block_days,
        "draws": draws,
        "seed": seed,
        "total_after_cost_krw": {
            f"p{point}": f"{value:.0f}"
            for point, value in zip(_PERCENTILES, percentiles, strict=True)
        },
        "loss_share": f"{float((totals < 0).mean()):.4f}",
    }
