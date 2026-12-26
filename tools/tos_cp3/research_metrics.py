"""일별 비용 후 손익의 연구 지표 — 계획 §4.3 의 Sharpe · MDD · 최악 일손실 · 연속 손실."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import numpy as np

from tools.tos_cp3.risk_stats import drawdown_stats

__all__ = [
    "ALPHA_UNPROVEN",
    "HALT_COSTS_UNSET",
    "HALT_NO_DAILY_SAMPLE",
    "TRADING_DAYS_PER_YEAR",
    "DailySample",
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
    pnl: Mapping[str, Any], session_days: Sequence[str]
) -> DailySample:
    """``session_days`` 의 **모든** 거래일에 대한 비용 후 손익 — 거래 없는 날은 0 이다."""
    halts: list[str] = list(pnl.get("after_costs_excludes") or [])
    # SAFETY: 재생된 거래일 전부를 0 으로 깔고 시작한다 — 거래가 있던 날만 표본에 넣으면 √252 연율화가 «거래한 날» 을 1년치로 세어 Sharpe 를 거래 빈도만큼 부풀리고(20거래일 중 2일 거래에서 33.67 대 4.87), 블록 부트스트랩의 블록도 달력의 연속이 아니게 된다
    totals: dict[str, Decimal] = dict.fromkeys(session_days, Decimal(0))
    traded = 0
    forced: dict[str, Decimal] = {}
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
        if trade.get("forced_close"):
            # SAFETY: 마지막 봉에서 강제 청산된 거래는 체결이 아니라 평가다 — 일별 표본에 넣으면 구간 끝에 열려 있던 포지션의 미실현 손익이 그날의 «실현» 손익으로 서고, 보수 모델에서는 관통도 불리한 틱도 없이 종가에 체결된 셈이 된다(계획 §4.3 «보유 중 평가손익과 미청산은 별도 보고»)
            forced[day] = forced.get(day, Decimal(0)) + net
            continue
        totals[day] = totals.get(day, Decimal(0)) + net
        traded += 1
    if not traded:
        # SAFETY: 거래가 한 건도 없으면 0 으로 깔린 날들은 표본이 아니라 빈 달력이다 — 그대로 지표를 내면 «변동 0» 이 안정적인 전략으로 읽힌다
        halts.append(HALT_NO_DAILY_SAMPLE)
    return DailySample(
        daily=[(day, totals[day]) for day in sorted(totals)],
        halts=tuple(halts),
        trades=traded,
        forced_close_by_day=tuple((day, forced[day]) for day in sorted(forced)),
    )


@dataclass(frozen=True)
class DailySample:
    """일별 표본과 그 표본에 넣지 않은 것 — 계획 §4.3 의 «별도 보고» 가 여기서 갈린다."""

    daily: list[tuple[str, Decimal]]
    halts: tuple[str, ...]
    trades: int
    #: 강제 종결된 거래의 진입일별 금액 — 구간을 잘라 보고하려면 날이 있어야 한다.
    forced_close_by_day: tuple[tuple[str, Decimal], ...]

    @property
    def forced_close_after_cost_krw(self) -> Decimal:
        return sum((value for _day, value in self.forced_close_by_day), Decimal(0))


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
    trades: int = 0,
    forced_close_after_cost_krw: Decimal = Decimal(0),
    block_days: int | None = None,
    draws: int = 2000,
    seed: int = 0,
) -> dict[str, Any]:
    """계획 §4.3 의 일별 지표 한 묶음. 판정을 멈출 사유가 있으면 수를 내지 않는다."""
    verdict = ALPHA_UNPROVEN if halts or not daily else None
    document: dict[str, Any] = {
        "fill_model_id": fill_model_id,
        "days": len(daily),
        "trades": trades,
        "halts": list(halts),
        "verdict": verdict,
        "daily_after_cost_krw": [[day, str(value)] for day, value in daily],
        "forced_close_after_cost_krw": str(forced_close_after_cost_krw),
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
