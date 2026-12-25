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


def test_the_committed_assumptions_leave_every_operator_value_unset() -> None:
    """저장소에 임의의 슬리피지·미체결 기본값이 들어 있지 않다 — 그 값은 운영자의 것이다."""
    assumptions = load_research_assumptions()

    assert assumptions.conservative_fill.unset() == OPERATOR_PENDING
    assert assumptions.daily_metrics.block_days is None


def test_an_assumption_no_rule_reads_is_refused(tmp_path: Path) -> None:
    """오타 난 잎은 조용히 버려지지 않는다 — 버려지면 아무도 정하지 않은 값으로 판정이 돈다."""
    document = yaml.safe_load(RESEARCH_CONFIG.read_text(encoding="utf-8"))
    document["conservative_fill"]["limit_penetraton_ticks"] = 1
    path = tmp_path / "tos_research.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    with pytest.raises(ResearchConfigError):
        load_research_assumptions(path)


def test_a_missing_assumptions_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ResearchConfigError):
        load_research_assumptions(tmp_path / "absent.yaml")


def test_the_daily_series_sums_each_entry_days_after_cost_trades() -> None:
    """하루에 여러 왕복이면 그날의 표본은 그 합 하나다 — 거래마다 한 표본이 아니다."""
    pnl = {
        "trades": [
            _trade("2026-12-01", "100"),
            _trade("2026-12-01", "-40"),
            _trade("2026-12-03", "250"),
        ]
    }

    daily, halts = daily_after_cost_krw(pnl)

    assert daily == [("2026-12-01", Decimal(60)), ("2026-12-03", Decimal(250))]
    assert halts == ()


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
    daily, halts = daily_after_cost_krw(pnl)

    document = research_metrics(daily, halts=halts, fill_model_id=_MODEL)

    assert halts
    assert document["verdict"] == ALPHA_UNPROVEN
    assert "sharpe_daily_annualized" not in document


def test_an_empty_series_names_the_missing_sample() -> None:
    daily, halts = daily_after_cost_krw({"trades": []})

    assert daily == []
    assert HALT_NO_DAILY_SAMPLE in halts
    assert HALT_COSTS_UNSET not in halts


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
