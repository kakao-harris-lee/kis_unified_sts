"""연구 가정 선언과 일별 비용 후 지표 — 계획 §4.3 · §8."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from tools.tos_cp3.research_config import (
    RESEARCH_CONFIG,
    ResearchConfigError,
    load_research_assumptions,
)
from tools.tos_cp3.research_metrics import (
    ALPHA_UNPROVEN,
    HALT_COSTS_UNSET,
    HALT_NO_DAILY_SAMPLE,
    block_bootstrap_totals,
    daily_after_cost_krw,
    research_metrics,
)

OPERATOR_PENDING = (
    "limit_penetration_ticks",
    "adverse_slippage_ticks",
    "partial_fill_ratio",
    "reprice_bars",
)

_MODEL = "next_bar_price"


def _trade(day: str, net: str | None) -> dict[str, object]:
    return {
        "entry_time_kst": f"{day} 09:31",
        "hypothetical_pnl_after_costs_krw": net,
    }


def test_an_unchosen_assumption_is_named_rather_than_defaulted(tmp_path: Path) -> None:
    """비어 있는 가정은 이름으로 불린다 — 기본값으로 채우면 아무도 정하지 않은 값으로 판정이 돈다."""
    document = yaml.safe_load(RESEARCH_CONFIG.read_text(encoding="utf-8"))
    for name in OPERATOR_PENDING:
        document["conservative_fill"][name] = None
    document["daily_metrics"]["block_days"] = None
    document["cost_assumptions"]["futures_slippage_ratio"] = None
    path = tmp_path / "tos_research.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    assumptions = load_research_assumptions(path)

    assert assumptions.conservative_fill.unset() == OPERATOR_PENDING
    assert assumptions.daily_metrics.block_days is None
    assert assumptions.cost_assumptions.futures_slippage_ratio is None


@pytest.mark.parametrize(
    ("block", "key", "value"),
    [
        ("conservative_fill", "limit_penetraton_ticks", 1),
        ("cost_assumptions", "futures_slippage_ratio", float("inf")),
    ],
    ids=["an-assumption-no-rule-reads", "a-ratio-that-is-not-finite"],
)
def test_an_assumption_the_rules_cannot_read_is_refused(
    tmp_path: Path, block: str, key: str, value: object
) -> None:
    """오타 난 잎도 수가 아닌 비율도 조용히 지나가지 않는다 — 아무도 정하지 않은 값으로 판정이 돈다."""
    document = yaml.safe_load(RESEARCH_CONFIG.read_text(encoding="utf-8"))
    document[block][key] = value
    path = tmp_path / "tos_research.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    with pytest.raises(ResearchConfigError):
        load_research_assumptions(path)


def test_a_missing_assumptions_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ResearchConfigError):
        load_research_assumptions(tmp_path / "absent.yaml")


_DAYS = ("2026-12-01", "2026-12-02", "2026-12-03")


def test_the_daily_series_sums_each_entry_days_after_cost_trades() -> None:
    """하루에 여러 왕복이면 그날의 표본은 그 합 하나다 — 거래마다 한 표본이 아니다."""
    pnl = {
        "trades": [
            _trade("2026-12-01", "100"),
            _trade("2026-12-01", "-40"),
            _trade("2026-12-03", "250"),
        ]
    }

    sample = daily_after_cost_krw(pnl, _DAYS)

    assert sample.daily == [
        ("2026-12-01", Decimal(60)),
        ("2026-12-02", Decimal(0)),
        ("2026-12-03", Decimal(250)),
    ]
    assert sample.halts == ()
    assert sample.trades == 3


def test_a_day_without_a_trade_is_a_zero_in_the_sample() -> None:
    """거래 없는 거래일을 빼면 √252 가 «거래한 날» 을 1년치로 세어 Sharpe 를 부풀린다."""
    pnl = {"trades": [_trade("2026-12-01", "100000"), _trade("2026-12-10", "50000")]}
    days = tuple(f"2026-12-{day:02d}" for day in range(1, 21))

    sample = daily_after_cost_krw(pnl, days)
    document = research_metrics(sample.daily, fill_model_id=_MODEL)

    assert document["days"] == 20
    assert document["sharpe_daily_annualized"] == "4.8659"


def test_a_forced_close_is_reported_apart_from_the_daily_sample() -> None:
    """구간 끝에 열려 있던 포지션은 체결이 아니라 평가다 — 그날의 실현 손익으로 서지 않는다."""
    pnl = {
        "trades": [
            _trade("2026-12-01", "100"),
            {**_trade("2026-12-03", "243"), "forced_close": True},
        ]
    }

    sample = daily_after_cost_krw(pnl, _DAYS)

    assert sample.daily == [
        ("2026-12-01", Decimal(100)),
        ("2026-12-02", Decimal(0)),
        ("2026-12-03", Decimal(0)),
    ]
    assert sample.forced_close_after_cost_krw == Decimal(243)
    assert sample.trades == 1


@pytest.mark.parametrize(
    "pnl",
    [
        {"trades": [_trade("2026-12-01", None)]},
        {"trades": [_trade("2026-12-01", "100")], "after_costs_excludes": ["X"]},
        {"trades": []},
    ],
)
def test_a_judgment_without_costs_or_a_sample_halts(pnl: dict[str, object]) -> None:
    """비용이나 표본이 없으면 수를 내지 않는다(계획 §8) — 비용 전 수가 성과로 읽힌다."""
    sample = daily_after_cost_krw(pnl, _DAYS)
    halts = sample.halts

    document = research_metrics(sample.daily, halts=halts, fill_model_id=_MODEL)

    assert halts
    assert document["verdict"] == ALPHA_UNPROVEN
    assert "sharpe_daily_annualized" not in document


def test_a_span_with_no_trade_at_all_names_the_missing_sample() -> None:
    """0 으로 깔린 날들은 표본이 아니라 빈 달력이다 — «변동 0» 을 안정으로 읽게 둘 수 없다."""
    sample = daily_after_cost_krw({"trades": []}, _DAYS)

    assert [value for _day, value in sample.daily] == [Decimal(0)] * 3
    assert HALT_NO_DAILY_SAMPLE in sample.halts
    assert HALT_COSTS_UNSET not in sample.halts


def test_the_sharpe_is_the_annualized_ratio_of_the_daily_series() -> None:
    """일별 손익의 평균/표준편차에 √252 — 거래별 포인트에 곱한 과거 방식이 아니다."""
    daily = [
        ("2026-12-01", Decimal(100)),
        ("2026-12-02", Decimal(-50)),
        ("2026-12-03", Decimal(150)),
    ]

    document = research_metrics(daily, fill_model_id=_MODEL)

    assert document["sharpe_daily_annualized"] == "10.1678"
    assert document["total_after_cost_krw"] == "200"
    assert document["days"] == 3


@pytest.mark.parametrize(
    "values",
    [
        [Decimal(100)],
        [Decimal(100), Decimal(100)],
    ],
)
def test_a_series_with_no_measurable_spread_has_no_sharpe(
    values: list[Decimal],
) -> None:
    """표본이 하루거나 변동이 0 이면 비율이 아니라 ``None`` 이다 — 0 으로 나누지 않는다."""
    daily = [(f"2026-12-0{index + 1}", value) for index, value in enumerate(values)]

    document = research_metrics(daily, fill_model_id=_MODEL)

    assert document["sharpe_daily_annualized"] is None


def test_one_block_as_long_as_the_series_resamples_the_same_total() -> None:
    """블록이 구간 전체면 어느 날에서 시작해도 모든 날이 정확히 한 번씩 들어간다."""
    values = [Decimal(10), Decimal(-4), Decimal(7), Decimal(1)]

    totals = block_bootstrap_totals(values, block_days=len(values), draws=16, seed=7)

    assert totals.tolist() == [14.0] * 16


def test_the_bootstrap_is_fixed_by_its_seed() -> None:
    """같은 seed 는 같은 재표본을 낸다 — 보고된 구간이 다시 돌리면 달라지면 안 된다."""
    values = [Decimal(10), Decimal(-4), Decimal(7), Decimal(1)]

    first = block_bootstrap_totals(values, block_days=2, draws=32, seed=11)
    again = block_bootstrap_totals(values, block_days=2, draws=32, seed=11)

    assert first.tolist() == again.tolist()


def test_an_empty_series_cannot_be_resampled() -> None:
    with pytest.raises(ValueError):
        block_bootstrap_totals([], block_days=1, draws=1, seed=0)
