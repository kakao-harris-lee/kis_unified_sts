"""계좌 위험 순수 판정 — 설계 §6 의 시험 목록과 작업 지시 §4 의 2 · 4.

값은 모두 합성이고 손으로 계산한 기대값을 못 박는다. 계좌는 별칭으로만 부른다.
"""

from __future__ import annotations

import random
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import date, time
from decimal import Decimal
from itertools import permutations, product
from typing import Any, TypeVar

import pytest

from tools.tos_cp3 import account_risk as ar
from tools.tos_cp3 import account_risk_config as arc

D = Decimal
T = TypeVar("T")

ALIAS = "stock-mock"
EPOCH = date(2026, 12, 10)
D1 = date(2026, 12, 10)
D2 = date(2026, 12, 11)
D3 = date(2026, 12, 14)
D4 = date(2026, 12, 15)
D5 = date(2026, 12, 16)
D6 = date(2026, 12, 17)
LIMIT = D(3_000_000)
WRITTEN_AT = "2026-12-14T10:00:00+09:00"

STOCK_LIMITS = arc.AccountLimits(
    alias=ALIAS,
    account_env_key="KIS_STOCK_ACCOUNT_NO",
    tenants=("cp3-setup-d-stock-005930",),
    pnl_basis="REALIZED",
    base_capital_krw=D(30_000_000),
    daily_loss_limit_pct=D(10),
    max_drawdown_pct=D(10),
    daily_loss_limit_krw=LIMIT,
    max_drawdown_limit_krw=LIMIT,
    consecutive_loss_limit=3,
    liquidation_deadline=time(15, 30),
    max_holding_trading_days=5,
    flat_by_deadline_daily=False,
)
FLAT_LIMITS = replace(STOCK_LIMITS, flat_by_deadline_daily=True)
FUTURES_LIMITS = replace(
    STOCK_LIMITS,
    alias="futures-synthetic",
    account_env_key="KIS_FUTURES_ACCOUNT_NO",
    tenants=("cp3-setup-d-long",),
    pnl_basis="HYPOTHETICAL",
    base_capital_krw=D(20_000_000),
    daily_loss_limit_krw=D(2_000_000),
    max_drawdown_limit_krw=D(2_000_000),
    max_holding_trading_days=2,
    flat_by_deadline_daily=True,
)

#: 설계 §4.2 가 세는 불완전 사유 — A2 는 글자를 해석하지 않고 그대로 싣는다.
INCOMPLETENESS_REASONS = (
    "LEAF_UNREADABLE",
    "LIVE_LEAF_UNRESOLVED_SEND",
    "LIVE_LEAF_PARTIAL_FILL_UNRESOLVED",
    "UNMATCHED_SELL_FILLS",
    "UNATTRIBUTED_FILLS",
    ar.PNL_UNKNOWN_DAY,
    "COST_RATE_MISSING",
    ar.MARK_STALE,
    "DAY_START_MARK_MISSING",
    ar.SESSION_END_CHECK_MISSING,
    "SESSION_END_CHECK_UNKNOWN",
    "SESSION_END_CHECK_QUANTITY_MISMATCH",
    ar.ARCHIVED_LEAF_UNRESOLVED,
)


def _resolution(**overrides: Any) -> arc.ConfigResolution:
    base = arc.ConfigResolution(
        alias=ALIAS,
        kind=arc.VALID,
        reason="",
        limits=STOCK_LIMITS,
        effective_from=EPOCH,
        mark_max_age_s=120,
    )
    return replace(base, **overrides)


def _facts(**overrides: Any) -> ar.AccountFacts:
    base = ar.AccountFacts(
        alias=ALIAS,
        resolution=_resolution(),
        evaluated_day=D2,
        evaluated_at=time(10, 0),
        day_closed=False,
        unrealized_at_day_start=D(0),
    )
    return replace(base, **overrides)


def _bar(
    day: date, at: str, cum: int, unrealized: Decimal | None = D(0)
) -> ar.BarPoint:
    return ar.BarPoint(day, time.fromisoformat(at), D(cum), unrealized)


def _trade(day: date, at: str, pnl: int) -> ar.ClosedTrade:
    return ar.ClosedTrade(day, time.fromisoformat(at), D(pnl))


def _losses(day: date, count: int) -> tuple[ar.ClosedTrade, ...]:
    return tuple(_trade(day, f"09:{5 * i + 5:02d}", -100) for i in range(count))


def _closing_bars(trades: Sequence[ar.ClosedTrade]) -> tuple[ar.BarPoint, ...]:
    """거래가 닫힌 날마다 마감 봉 하나 — 누적 실현은 그 날까지의 합이다."""
    bars: list[ar.BarPoint] = []
    cumulative = D(0)
    for day in sorted({trade.trading_date for trade in trades}):
        cumulative += sum(
            (t.pnl_after_costs for t in trades if t.trading_date == day), D(0)
        )
        bars.append(ar.BarPoint(day, time(15, 20), cumulative, D(0)))
    return tuple(bars)


def _release(
    day: date, at: str, *, cum: int, unrealized: int, reseed: int
) -> ar.MddRelease:
    return ar.MddRelease(
        account_alias=ALIAS,
        trading_date=day,
        reason="운영자 해제",
        written_at=WRITTEN_AT,
        cumulative_realized_krw=D(cum),
        unrealized_krw=D(unrealized),
        previous_peak_krw=D(3_000_000),
        reseed_peak_krw=D(reseed),
        bar_time=time.fromisoformat(at),
    )


def _ack(day: date, reason: str, krw: int = -12_300) -> ar.PastDayAck:
    return ar.PastDayAck(
        account_alias=ALIAS,
        trading_date=day,
        reason="운영자 확인",
        written_at=WRITTEN_AT,
        flag_reason=reason,
        realized_krw=D(krw),
    )


def _codes(reasons: Sequence[ar.Reason]) -> list[str]:
    return [reason.code for reason in reasons]


def _shuffled(rng: random.Random, values: Sequence[T]) -> tuple[T, ...]:
    out = list(values)
    rng.shuffle(out)
    return tuple(out)


def _giveback_bars() -> tuple[ar.BarPoint, ...]:
    return (
        _bar(D1, "15:20", 3_000_000),
        _bar(D2, "15:20", 0),
        _bar(D3, "09:05", 0),
    )


#: 해제 시점의 누적 실현 · 그때 든 평가 손실 · 그래서 다시 잡히는 고점(설계 §4.4).
RELEASE_CUM = -1_000_000
HELD_LOSS = -3_200_000
RESEED = RELEASE_CUM + HELD_LOSS


def _before_release_bars() -> tuple[ar.BarPoint, ...]:
    """고점 3,000,000 뒤 실현 −1,000,000, 그 뒤 한도보다 큰 평가 손실을 든 채 D4 를 맞는다."""
    return (
        _bar(D1, "15:20", 3_000_000),
        _bar(D2, "15:20", RELEASE_CUM),
        _bar(D3, "15:20", RELEASE_CUM, D(HELD_LOSS)),
        _bar(D4, "09:05", RELEASE_CUM, D(HELD_LOSS)),
    )


def _held_loss_facts(**overrides: Any) -> ar.AccountFacts:
    base = _facts(
        evaluated_day=D4,
        evaluated_at=time(11, 0),
        unrealized_at_day_start=D(HELD_LOSS),
        bars=_before_release_bars(),
        records=(
            _release(D4, "10:00", cum=RELEASE_CUM, unrealized=HELD_LOSS, reseed=RESEED),
        ),
    )
    return replace(base, **overrides)


@pytest.mark.parametrize(
    ("loss", "state"),
    [
        (2_999_999, ar.OPEN_ALLOWED),
        (3_000_000, ar.NEW_RISK_DENIED),
        (3_500_000, ar.NEW_RISK_DENIED),
    ],
    ids=["below", "at", "above"],
)
def test_daily_loss_below_at_and_above_the_limit(loss: int, state: str) -> None:
    carried = D(3_000_000)
    facts = _facts(
        unrealized_at_day_start=carried,
        bars=(_bar(D1, "15:20", 0, carried), _bar(D2, "09:05", 0, carried - D(loss))),
    )

    result = ar.verdict(facts)

    assert result.state == state
    assert result.numbers.daily_loss_path_max == D(loss)
    assert result.exit_allowed is True
    if state == ar.NEW_RISK_DENIED:
        assert _codes(result.limit_reasons) == [ar.DAILY_LOSS_LIMIT]
        assert result.limit_reasons[0].measured == D(loss)
        assert result.limit_reasons[0].limit == LIMIT
    else:
        assert result.limit_reasons == ()


@pytest.mark.parametrize(
    ("final_cum", "drawdown", "state"),
    [
        (1, D(2_999_999), ar.OPEN_ALLOWED),
        (0, D(3_000_000), ar.NEW_RISK_DENIED),
        (-500_000, D(3_500_000), ar.NEW_RISK_DENIED),
    ],
    ids=["below", "at", "above"],
)
def test_drawdown_below_at_and_above_the_limit(
    final_cum: int, drawdown: Decimal, state: str
) -> None:
    facts = _facts(
        evaluated_day=D3,
        bars=(
            _bar(D1, "15:20", 3_000_000),
            _bar(D2, "15:20", 1_500_000),
            _bar(D3, "09:05", final_cum),
        ),
    )

    result = ar.verdict(facts)

    assert result.state == state
    assert result.numbers.peak == D(3_000_000)
    assert result.numbers.drawdown_path_max == drawdown
    assert result.exit_allowed is True
    if state == ar.NEW_RISK_DENIED:
        assert _codes(result.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]
        assert result.limit_reasons[0].measured == drawdown
        assert result.limit_reasons[0].limit == LIMIT


@pytest.mark.parametrize(
    ("losses", "count", "state"),
    [(2, 2, ar.OPEN_ALLOWED), (3, 3, ar.NEW_RISK_DENIED), (4, 3, ar.NEW_RISK_DENIED)],
    ids=["below", "at", "above"],
)
def test_consecutive_losses_below_at_and_above_the_limit(
    losses: int, count: int, state: str
) -> None:
    trades = _losses(D2, losses)
    facts = _facts(closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.state == state
    assert result.numbers.consecutive_losses == count
    assert result.exit_allowed is True
    if state == ar.NEW_RISK_DENIED:
        assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
        assert result.limit_reasons[0].measured == 3
        assert result.limit_reasons[0].limit == 3


def test_daily_loss_lock_holds_after_the_value_recovers_within_the_day() -> None:
    carried = D(3_000_000)
    facts = _facts(
        evaluated_at=time(14, 0),
        unrealized_at_day_start=carried,
        bars=(
            _bar(D1, "15:20", 0, carried),
            _bar(D2, "09:05", 0, D(0)),
            _bar(D2, "09:10", 0, D(2_900_000)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max == D(3_000_000)
    assert _codes(result.limit_reasons) == [ar.DAILY_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_daily_loss_lock_is_gone_the_next_trading_day() -> None:
    carried = D(3_000_000)
    facts = _facts(
        evaluated_day=D3,
        unrealized_at_day_start=D(2_900_000),
        bars=(
            _bar(D1, "15:20", 0, carried),
            _bar(D2, "09:05", 0, D(0)),
            _bar(D2, "09:10", 0, D(2_900_000)),
            _bar(D3, "09:05", 0, D(2_900_000)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max == D(0)
    assert result.state == ar.OPEN_ALLOWED


def test_drawdown_lock_holds_until_a_release_record() -> None:
    facts = _facts(evaluated_day=D3, bars=_giveback_bars())

    assert _codes(ar.verdict(facts).limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]

    released = replace(
        facts,
        bars=(*_giveback_bars(), _bar(D3, "10:05", 0)),
        records=(_release(D3, "10:00", cum=0, unrealized=0, reseed=0),),
    )
    result = ar.verdict(released)

    assert result.state == ar.OPEN_ALLOWED
    assert result.numbers.peak == D(0)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.numbers.mdd_release_count == 1


def test_release_while_holding_a_loss_larger_than_the_limit_does_not_relock() -> None:
    bars = (*_before_release_bars(), _bar(D4, "10:05", RELEASE_CUM, D(HELD_LOSS)))
    without = replace(_held_loss_facts(bars=bars), records=())

    assert ar.verdict(without).state == ar.NEW_RISK_DENIED
    assert ar.verdict(without).numbers.drawdown_path_max == D(7_200_000)

    result = ar.verdict(_held_loss_facts(bars=bars))

    assert result.numbers.peak == D(RESEED)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


@pytest.mark.parametrize(
    ("final_unrealized", "drawdown", "daily_loss", "state"),
    [
        (-6_199_999, D(2_999_999), D(1_499_999), ar.OPEN_ALLOWED),
        (-6_200_000, D(3_000_000), D(1_500_000), ar.NEW_RISK_DENIED),
    ],
    ids=["below", "at"],
)
def test_loss_deepening_after_a_release_reaches_the_limit_again(
    final_unrealized: int, drawdown: Decimal, daily_loss: Decimal, state: str
) -> None:
    facts = _held_loss_facts(
        evaluated_day=D6,
        unrealized_at_day_start=D(-4_700_000),
        bars=(
            *_before_release_bars(),
            _bar(D4, "10:05", RELEASE_CUM, D(HELD_LOSS)),
            _bar(D5, "15:20", RELEASE_CUM, D(-4_700_000)),
            _bar(D6, "09:05", RELEASE_CUM, D(final_unrealized)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(RESEED)
    assert result.numbers.drawdown_path_max == drawdown
    assert result.numbers.daily_loss_path_max == daily_loss
    assert result.state == state


def test_closing_the_held_loss_after_a_release_is_not_a_new_drawdown() -> None:
    facts = _held_loss_facts(
        evaluated_day=D5,
        bars=(
            *_before_release_bars(),
            _bar(D4, "10:05", RELEASE_CUM, D(HELD_LOSS)),
            _bar(D5, "09:05", RESEED, D(0)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(RESEED)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.numbers.daily_loss_path_max == D(0)
    assert result.state == ar.OPEN_ALLOWED


def test_realized_gain_after_a_release_raises_the_peak() -> None:
    facts = _facts(
        evaluated_day=D3,
        bars=(
            _bar(D2, "09:05", 0),
            _bar(D2, "10:05", 500_000),
            _bar(D3, "09:05", 0),
        ),
        records=(_release(D2, "10:00", cum=0, unrealized=0, reseed=0),),
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(500_000)
    assert result.numbers.drawdown_path_max == D(500_000)
    assert result.state == ar.OPEN_ALLOWED


def test_release_with_an_unrealized_gain_does_not_read_it_as_drawdown() -> None:
    facts = _facts(
        evaluated_at=time(11, 0),
        bars=(_bar(D2, "09:05", 0, D(2_000_000)), _bar(D2, "10:05", 0, D(0))),
        records=(_release(D2, "10:00", cum=0, unrealized=2_000_000, reseed=0),),
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(0)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.state == ar.OPEN_ALLOWED


def test_the_second_release_governs_from_its_own_point() -> None:
    facts = _facts(
        evaluated_at=time(12, 0),
        bars=(
            _bar(D2, "09:05", 0, D(-1_000_000)),
            _bar(D2, "10:05", 0, D(-2_000_000)),
            _bar(D2, "11:05", 0, D(-2_000_000)),
        ),
        records=(
            _release(D2, "10:00", cum=0, unrealized=-1_000_000, reseed=-1_000_000),
            _release(D2, "11:00", cum=0, unrealized=-2_000_000, reseed=-2_000_000),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(-2_000_000)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.numbers.mdd_release_count == 2


def test_release_after_an_epoch_reset_uses_the_rebased_cumulative_scale() -> None:
    facts = _facts(
        evaluated_day=D3,
        evaluated_at=time(11, 0),
        unrealized_at_day_start=D(HELD_LOSS),
        bars=(
            _bar(D1, "15:20", 10_000_000, D(HELD_LOSS)),
            _bar(D3, "09:05", 10_000_000, D(HELD_LOSS)),
            _bar(D3, "10:05", 10_000_000, D(HELD_LOSS)),
        ),
        records=(
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=D3,
                reason="계좌 초기화",
                written_at=WRITTEN_AT,
            ),
            _release(
                D3, "10:00", cum=10_000_000, unrealized=HELD_LOSS, reseed=6_800_000
            ),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(HELD_LOSS)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.numbers.daily_loss_path_max == D(0)
    assert result.state == ar.OPEN_ALLOWED


def test_a_release_before_the_epoch_start_is_ignored() -> None:
    facts = _facts(
        evaluated_day=D3,
        bars=(
            _bar(D1, "15:20", 3_000_000),
            _bar(D2, "15:20", 3_000_000),
            _bar(D3, "09:05", 0),
        ),
        records=(
            _release(D2, "10:00", cum=3_000_000, unrealized=0, reseed=99_999_999),
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=D3,
                reason="계좌 초기화",
                written_at=WRITTEN_AT,
            ),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.mdd_release_count == 0
    assert result.numbers.peak == D(0)
    assert result.numbers.peak_reseed_drift is None
    assert ar.MAX_DRAWDOWN_LIMIT in _codes(result.limit_reasons)


def test_release_mid_day_leaves_the_daily_loss_lock_alone() -> None:
    carried = D(3_000_000)
    bars = (
        _bar(D1, "15:20", 4_000_000, carried),
        _bar(D2, "09:05", 1_000_000, D(0)),
        _bar(D2, "10:05", 1_000_000, D(0)),
    )
    before = _facts(
        evaluated_at=time(11, 0), unrealized_at_day_start=carried, bars=bars
    )

    assert _codes(ar.verdict(before).limit_reasons) == [
        ar.DAILY_LOSS_LIMIT,
        ar.MAX_DRAWDOWN_LIMIT,
    ]

    released = replace(
        before,
        records=(_release(D2, "10:00", cum=1_000_000, unrealized=0, reseed=1_000_000),),
    )
    result = ar.verdict(released)

    assert _codes(result.limit_reasons) == [ar.DAILY_LOSS_LIMIT]
    assert result.numbers.daily_loss_path_max == D(6_000_000)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.state == ar.NEW_RISK_DENIED


def test_recomputed_reseed_that_differs_from_the_record_shows_the_drift() -> None:
    bars = (_bar(D2, "09:05", 900_000), _bar(D2, "10:05", 900_000))
    facts = _facts(
        evaluated_at=time(11, 0),
        bars=bars,
        records=(_release(D2, "10:00", cum=1_000_000, unrealized=0, reseed=1_000_000),),
    )

    assert ar.verdict(facts).numbers.peak_reseed_drift == D(100_000)

    agreeing = replace(
        facts,
        records=(_release(D2, "10:00", cum=900_000, unrealized=0, reseed=900_000),),
    )
    assert ar.verdict(agreeing).numbers.peak_reseed_drift is None


def test_intraday_realized_gain_given_back_registers_as_drawdown() -> None:
    facts = _facts(bars=(_bar(D2, "09:05", 3_000_000), _bar(D2, "09:10", 0)))

    result = ar.verdict(facts)

    assert result.numbers.peak == D(3_000_000)
    assert result.numbers.drawdown_path_max == D(3_000_000)
    assert result.numbers.daily_loss_path_max == D(0)
    assert _codes(result.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]


def test_unrealized_spike_does_not_raise_the_peak() -> None:
    facts = _facts(
        bars=(_bar(D2, "09:05", 0, D(5_000_000)), _bar(D2, "09:10", 0, D(0)))
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(0)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.state == ar.OPEN_ALLOWED


def test_same_bar_ordering_is_resolved_to_the_longest_streak() -> None:
    trades = (
        _trade(D2, "09:05", -100),
        _trade(D2, "09:10", 500),
        _trade(D2, "09:10", -100),
        _trade(D2, "09:10", -100),
    )
    facts = _facts(closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert result.state == ar.NEW_RISK_DENIED


def test_a_winning_close_in_a_mixed_bar_does_not_cut_the_incoming_streak() -> None:
    """들어온 수 0 · 손실 1 · 이익 1 인 봉은 1 을 넘긴다 — 뒤의 두 손실로 3 이 된다(지시 §4-3)."""
    trades = (
        _trade(D2, "10:00", -100),
        _trade(D2, "10:00", 100),
        _trade(D2, "10:05", -100),
        _trade(D2, "10:10", -100),
    )
    facts = _facts(closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_a_mixed_bar_carry_crosses_into_the_next_trading_day() -> None:
    """섞인 봉이 그 날의 마지막이면 1 을 넘기고, 다음 날의 두 손실이 잠근다(지시 §4-3 · §4-4)."""
    trades = (
        _trade(D1, "15:20", -100),
        _trade(D1, "15:20", 100),
        *_losses(D2, 2),
    )
    facts = _facts(closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_zero_pnl_trade_resets_the_count() -> None:
    trades = (
        _trade(D2, "09:05", -100),
        _trade(D2, "09:10", -100),
        _trade(D2, "09:15", 0),
        _trade(D2, "09:20", -100),
    )
    facts = _facts(closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 1
    assert result.state == ar.OPEN_ALLOWED


def test_consecutive_loss_lock_holds_after_a_later_winning_close_the_same_day() -> None:
    trades = (*_losses(D2, 3), _trade(D2, "10:00", 500))
    facts = _facts(closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_consecutive_loss_count_restarts_on_the_next_trading_day_after_a_lock() -> None:
    trades = (*_losses(D2, 3), _trade(D3, "09:05", -100))
    facts = _facts(evaluated_day=D3, closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 1
    assert result.state == ar.OPEN_ALLOWED


def test_consecutive_loss_count_carries_across_days_without_a_lock() -> None:
    trades = (*_losses(D2, 2), _trade(D3, "09:05", -100))
    facts = _facts(evaluated_day=D3, closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_a_record_loss_is_placed_at_the_worst_spot_of_its_own_day() -> None:
    """기록이 적은 손실은 그 날 **언제인지 모른다** — 이익 앞에 놓일 수 있으면 잠근다.

    원장이 10:00 · 10:30 에 손실 둘, 13:00 에 이익 하나를 적었고, 운영자가 14:00 에
    «원장 밖 청산» 을 써서 도구가 키를 13:59 로 잡았다. 실제 평탄화는 11:00 에 났을 수
    있으므로 그 손실을 이익 앞에 두면 L L L 로 세 번이고 잠긴다. 키를 그대로 순서로
    읽으면 L L W L 이 되어 1 로 읽혔다(#1331 MEDIUM).
    """
    trades = (
        _trade(D2, "10:00", -100),
        _trade(D2, "10:30", -100),
        _trade(D2, "13:00", 50),
    )
    facts = _facts(
        closed_trades=trades,
        evaluated_at=time(14, 1),
        bars=_closing_bars(trades),
        records=(
            _off_ledger("005930", D2, ((D1, 1),), at="13:59", realized_krw=D(-100)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_two_record_losses_move_to_their_own_keys_not_one_block() -> None:
    """한 날의 기록 손실 둘은 **각자의 키**까지 따로 움직인다(#1331 셋째 HIGH).

    키는 10:00 과 14:00 이고 원장은 이익 11:00 · 손실 13:00 · 손실 13:30 이다. 두 손실을
    한 덩이로 묶어 이른 키(10:00) 앞에만 두면 L(기록) W L L = 2 로 통과했다. 따로 두면
    앞의 것은 이익 앞, 뒤의 것은 13:30 뒤에 놓여 W 뒤로 L L L = 3 이 되어 잠긴다.
    """
    trades = (
        _trade(D2, "11:00", 50),
        _trade(D2, "13:00", -100),
        _trade(D2, "13:30", -100),
    )
    facts = _facts(
        closed_trades=trades,
        evaluated_at=time(14, 1),
        bars=_closing_bars(trades),
        records=(
            _off_ledger("005930", D2, ((D1, 1),), at="10:00", realized_krw=D(-10)),
            _off_ledger("005930", D2, ((D1, 1),), at="14:00", realized_krw=D(-10)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_a_locked_day_still_carries_what_the_other_order_would_have_carried() -> None:
    """잠길 수 있는 날이 **넘길 수 있는 수**를 지우지 않는다(#1331 넷째 HIGH).

    12-11 의 원장은 L(10:00) L(10:30) W(14:00) L(14:30) 이고 기록 손실의 키는 15:00 이다.
    그 손실을 맨 앞에 두면 L L L 로 그 날이 잠기고(수 3) 다음 거래일은 0 에서 센다. 맨
    뒤에 두면 L L W L R 로 잠기지 않고 2 를 넘기므로 12-14 의 손실 하나가 3 이 된다.
    «잠근다» 하나만 남기던 때는 그 2 가 사라져 다음 날이 1 로 통과했다.
    """
    trades = (
        _trade(D2, "10:00", -100),
        _trade(D2, "10:30", -100),
        _trade(D2, "14:00", 50),
        _trade(D2, "14:30", -100),
        _trade(D3, "09:30", -100),
    )
    facts = _facts(
        evaluated_day=D3,
        evaluated_at=time(9, 31),
        closed_trades=trades,
        bars=_closing_bars(trades),
        records=(
            _off_ledger("005930", D2, ((D1, 1),), at="15:00", realized_krw=D(-100)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_a_mixed_bar_carries_its_loss_when_the_locking_order_is_not_the_only_one() -> (
    None
):
    """같은 봉의 순서에도 같은 구멍이 있었다 — 잠그는 순서만 남기면 넘길 손실이 사라진다.

    12-11 은 L(10:00) L(10:30) 로 2 를 들고 14:00 봉에서 손실과 이익이 **같은 봉**에
    닫혔다. L W 순서면 2 + 1 = 3 으로 그 날이 잠기고 다음 날은 0 이지만, W L 순서면
    잠기지 않고 1 을 넘긴다. 12-14 의 손실 둘은 그 1 위에서 3 이 되어 잠근다.
    """
    trades = (
        _trade(D2, "10:00", -100),
        _trade(D2, "10:30", -100),
        _trade(D2, "14:00", -100),
        _trade(D2, "14:00", 50),
        _trade(D3, "09:30", -100),
        _trade(D3, "09:40", -100),
    )
    facts = _facts(
        evaluated_day=D3,
        evaluated_at=time(9, 41),
        closed_trades=trades,
        bars=_closing_bars(trades),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_a_possible_lock_on_a_past_day_does_not_deny_today() -> None:
    """지난 날이 잠길 수 있었다는 것만으로 오늘을 거부하지 않는다 — 넘기는 수만 쓴다.

    12-11 은 L(10:00) L(10:30) W(11:00) 이고 기록 손실의 키는 11:00 이다. 이익 앞의 어느
    자리든 L L L 로 그 날을 잠그고, 맨 뒤에 두면 이익 뒤로 1 을 넘긴다. 12-14 의 손실
    하나는 그 1 위에서 2 이고 한도 3 에 닿지 않는다 — 가장 큰 수 2 를 보인다.
    """
    trades = (
        _trade(D2, "10:00", -100),
        _trade(D2, "10:30", -100),
        _trade(D2, "11:00", 50),
        _trade(D3, "09:30", -100),
    )
    facts = _facts(
        evaluated_day=D3,
        evaluated_at=time(9, 31),
        closed_trades=trades,
        bars=_closing_bars(trades),
        records=(
            _off_ledger("005930", D2, ((D1, 1),), at="11:00", realized_krw=D(-100)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 2
    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_the_carried_set_keeps_both_outcomes_of_two_ambiguous_days() -> None:
    """사흘 사슬 — 두 날이 각자 두 수를 넘기고 셋째 날이 그 가운데 가장 나쁜 수로 잠근다.

    첫 날(L · L · 손실+이익 한 봉)은 잠글 수도(3) 1 을 넘길 수도 있어 {0, 1} 을 넘기고,
    둘째 날(손실+이익 한 봉)도 어느 쪽에서 와도 {0, 1} 이다. 셋째 날의 손실 둘은 1 에서
    오면 3 으로 잠기고 0 에서 오면 2 로 남는다.
    """
    first = ar._day_streak(frozenset({0}), [(1, 0), (1, 0), (1, 1)], (), STOCK_LIMITS)
    second = ar._day_streak(first[1], [(1, 1)], (), STOCK_LIMITS)
    third = ar._day_streak(second[1], [(1, 0), (1, 0)], (), STOCK_LIMITS)

    assert first == (3, frozenset({0, 1}))
    assert second == (None, frozenset({0, 1}))
    assert third == (3, frozenset({0, 2}))


def test_shuffled_order_does_not_change_the_carried_counts() -> None:
    """같은 사실을 섞어 넣어도 판정이 같다 — 집합으로 이어도 결정적이다(#1331)."""
    trades = (
        _trade(D2, "10:00", -100),
        _trade(D2, "10:30", -100),
        _trade(D2, "14:00", 50),
        _trade(D2, "14:00", -100),
        _trade(D3, "09:30", -100),
    )
    records = (
        _off_ledger("005930", D2, ((D1, 1),), at="15:00", realized_krw=D(-100)),
        _off_ledger("005930", D3, ((D1, 1),), at="09:30", realized_krw=D(-100)),
    )
    facts = _facts(
        evaluated_day=D3,
        evaluated_at=time(9, 31),
        closed_trades=trades,
        bars=_closing_bars(trades),
        records=records,
    )
    expected = ar.verdict(facts)
    rng = random.Random(20261206)

    assert expected.numbers.consecutive_losses == 3
    for _ in range(25):
        shuffled = replace(
            facts,
            closed_trades=_shuffled(rng, trades),
            records=_shuffled(rng, records),
        )
        assert ar.verdict(shuffled) == expected


def _orderings(
    groups: Sequence[tuple[int, int]], windows: Sequence[int]
) -> Iterator[tuple[tuple[bool, ...], ...]]:
    """그 날 사실과 어긋나지 않는 모든 순서 — 봉 안의 순서 × 기록 손실의 자리."""
    inside = [
        sorted(set(permutations((True,) * losses + (False,) * non_losses)))
        for losses, non_losses in groups
    ]
    for spots in product(*(range(last + 1) for last in windows)):
        for arrangement in product(*inside):
            blocks: list[tuple[bool, ...]] = []
            for index in range(len(groups) + 1):
                placed = sum(1 for spot in spots if spot == index)
                if placed:
                    blocks.append((True,) * placed)
                if index < len(groups):
                    blocks.append(tuple(arrangement[index]))
            yield tuple(blocks)


def _brute_chain(
    carried: frozenset[int],
    days: Sequence[tuple[Sequence[tuple[int, int]], Sequence[int]]],
    limits: arc.AccountLimits,
) -> list[tuple[int | None, frozenset[int]]]:
    """시험만의 기준자 — 날마다 가능한 순서를 하나씩 모두 걸어 보고 결과를 모은다."""
    outcomes: list[tuple[int | None, frozenset[int]]] = []
    incoming = carried
    for groups, windows in days:
        locks: list[int] = []
        ends: set[int] = set()
        for start in sorted(incoming):
            for blocks in _orderings(groups, windows):
                count, locked = start, False
                for block in blocks:
                    highest = count
                    for loss in block:
                        count = count + 1 if loss else 0
                        highest = max(highest, count)
                    if highest >= limits.consecutive_loss_limit:
                        locks.append(highest)
                        locked = True
                        break
                if not locked:
                    ends.add(count)
        outgoing = set(ends)
        if locks:
            outgoing.add(0)
        outcomes.append((max(locks) if locks else None, frozenset(outgoing)))
        incoming = frozenset(outgoing)
    return outcomes


@pytest.mark.parametrize("limit", [2, 3, 4])
def test_the_carried_counts_match_a_brute_force_over_every_ordering(limit: int) -> None:
    """작은 사슬을 하나씩 모두 걸어 본 값과 같다 — 잠금도, 넘기는 집합도(#1331)."""
    limits = replace(STOCK_LIMITS, consecutive_loss_limit=limit)
    rng = random.Random(20261206 + limit)
    checked = 0

    for _ in range(120):
        days: list[tuple[list[tuple[int, int]], list[int]]] = []
        for _ in range(rng.randint(1, 3)):
            groups = [
                (rng.randint(0, 2), rng.randint(0, 1)) for _ in range(rng.randint(0, 2))
            ]
            windows = [rng.randint(0, len(groups)) for _ in range(rng.randint(0, 2))]
            days.append((groups, windows))
        carried = frozenset(rng.sample(range(limit), k=rng.randint(1, min(2, limit))))

        incoming = carried
        for (groups, windows), expected in zip(
            days, _brute_chain(carried, days, limits), strict=True
        ):
            got = ar._day_streak(incoming, groups, windows, limits)
            assert got == expected, (limit, carried, days)
            incoming = got[1]
        checked += 1

    assert checked == 120


def test_a_record_loss_does_not_invent_a_lock_when_no_spot_reaches_it() -> None:
    """가장 나쁜 자리를 골라도 한도에 못 미치면 잠그지 않는다 — 수만 가장 크게 센다.

    10:00 이익 · 10:30 손실에 기록 손실 하나(키 13:59): 이익 앞이면 L W L 로 1 이고,
    뒤면 W L L 로 2 다. 어느 자리도 3 에 닿지 않으므로 2 를 넘긴다.
    """
    trades = (_trade(D2, "10:00", 50), _trade(D2, "10:30", -100))
    facts = _facts(
        closed_trades=trades,
        evaluated_at=time(14, 1),
        bars=_closing_bars(trades),
        records=(
            _off_ledger("005930", D2, ((D1, 1),), at="13:59", realized_krw=D(-100)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 2
    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_a_record_loss_cannot_be_placed_after_its_own_key() -> None:
    """키 **뒤**의 이익은 그 손실이 넘을 수 없는 벽이다 — 그 날은 0 을 넘긴다.

    D2 는 10:00 손실 · 14:00 이익이고 기록 손실의 키는 10:15 다. 어느 자리든 14:00 의
    이익이 뒤에 오므로 그 날이 넘기는 수는 0 이고, D3 의 손실 하나로 1 이 된다. 키를
    무시하고 이익 뒤에도 놓을 수 있게 하면 D2 가 1 을 넘겨 D3 가 2 로 읽힌다.
    """
    trades = (_trade(D2, "10:00", -100), _trade(D2, "14:00", 50))
    facts = _facts(
        evaluated_day=D3,
        closed_trades=(*trades, _trade(D3, "09:05", -100)),
        bars=(*_closing_bars(trades), _bar(D3, "09:05", 0)),
        records=(
            _off_ledger("005930", D2, ((D1, 1),), at="10:15", realized_krw=D(-100)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 1
    assert result.state == ar.OPEN_ALLOWED


def test_a_past_days_lock_does_not_deny_the_evaluated_day() -> None:
    trades = _losses(D2, 3)
    facts = _facts(evaluated_day=D3, closed_trades=trades, bars=_closing_bars(trades))

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 0
    assert result.state == ar.OPEN_ALLOWED


@pytest.mark.parametrize("reason", INCOMPLETENESS_REASONS)
def test_every_incompleteness_reason_yields_unknown(reason: str) -> None:
    facts = _facts(
        incompleteness=(
            ar.Incompleteness(reason=reason, trading_date=D2, detail="합성"),
        )
    )

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.incompleteness_reasons) == [reason]
    assert result.incompleteness_reasons[0].detail == "합성"
    assert result.exit_allowed is True


def test_incompleteness_does_not_hide_a_limit_reason() -> None:
    trades = _losses(D2, 3)
    facts = _facts(
        closed_trades=trades,
        bars=_closing_bars(trades),
        incompleteness=(ar.Incompleteness(reason="LEAF_UNREADABLE", trading_date=D2),),
    )

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert _codes(result.incompleteness_reasons) == ["LEAF_UNREADABLE"]


def test_absent_unrealized_today_is_incompleteness_and_a_past_day_is_a_gap() -> None:
    """지난 날의 빈 표지는 공백이고, 그 봉이 기준 봉이면 일 손실의 기준도 없다(#1331)."""
    facts = _facts(
        evaluated_day=D3,
        bars=(_bar(D2, "09:05", 0, None), _bar(D3, "09:05", 0, None)),
    )

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.incompleteness_reasons) == [
        ar.DAILY_LOSS_BASIS_ABSENT,
        ar.UNREALIZED_ABSENT,
    ]
    assert result.numbers.measurement_gaps == (
        ar.MeasurementGap(D2, "09:05 봉의 미실현을 낼 수 없다"),
    )
    assert result.numbers.daily_loss_path_max is None


def test_missing_day_start_unrealized_is_incompleteness() -> None:
    facts = _facts(unrealized_at_day_start=None, bars=(_bar(D2, "09:05", 0),))

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.incompleteness_reasons) == [ar.DAILY_LOSS_BASIS_ABSENT]
    assert result.numbers.daily_loss_path_max is None


def test_an_unreadable_mark_on_the_reference_bar_leaves_no_daily_loss_basis() -> None:
    """기준 봉의 표지를 못 읽으면 기준은 **없다** — 사실의 ``U₀`` 로 떨어지지 않는다.

    12-14 15:20(직전 거래일의 마지막 봉)의 미실현을 낼 수 없고, 그 키에 «원장 밖 청산»
    +500,000 이 있다. 사실의 ``U₀``(그 봉 **직후**의 재고)는 0 이므로 그것을 기준으로
    삼으면 금액만 다음 날 누적에 들어와 −((−3,200,000 + 500,000) − 0 + 0 − 0) =
    2,700,000 으로 읽혀 320 만의 손실이 그 금액만큼 작아진다(#1331 넷째 MEDIUM).
    """
    facts = _facts(
        evaluated_day=D4,
        evaluated_at=time(10, 1),
        bars=(
            _bar(D2, "15:20", 0),
            _bar(D3, "15:20", 0, None),
            _bar(D4, "10:00", -3_200_000),
        ),
        records=(
            _off_ledger("005930", D3, ((D2, 1),), at="15:20", realized_krw=D(500_000)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max is None
    assert ar.DAILY_LOSS_BASIS_ABSENT in _codes(result.incompleteness_reasons)
    assert result.state == ar.UNKNOWN


def test_unreadable_config_makes_the_account_unknown() -> None:
    facts = _facts(
        resolution=_resolution(
            kind=arc.UNREADABLE,
            reason="config/tos_account_risk.yaml: 파일이 없다",
            limits=None,
            effective_from=None,
        )
    )

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.incompleteness_reasons) == [ar.CONFIG_UNREADABLE]
    assert "파일이 없다" in result.incompleteness_reasons[0].detail
    assert result.numbers == ar.VerdictNumbers()
    assert result.exit_allowed is True


def test_account_without_a_config_entry_is_not_configured() -> None:
    facts = _facts(resolution=_resolution(kind=arc.NOT_CONFIGURED, limits=None))

    result = ar.verdict(facts)

    assert result.state == ar.NOT_CONFIGURED
    assert result.limit_reasons == ()
    assert result.incompleteness_reasons == ()
    assert result.numbers == ar.VerdictNumbers()
    assert result.exit_allowed is True


@pytest.mark.parametrize(
    ("day", "at", "day_closed", "held_days", "expected"),
    [
        (D5, time(15, 29), False, 5, []),
        (D5, time(15, 30), False, 5, [ar.HOLDING_LIMIT_EXCEEDED]),
        (D5, time(10, 0), True, 5, [ar.HOLDING_LIMIT_EXCEEDED]),
        (D6, time(9, 0), False, 6, [ar.HOLDING_LIMIT_EXCEEDED]),
    ],
    ids=["fifth-day-before", "fifth-day-at-deadline", "fifth-day-closed", "sixth-day"],
)
def test_stock_holding_limit_bites_on_the_last_day_at_the_deadline(
    day: date, at: time, day_closed: bool, held_days: int, expected: list[str]
) -> None:
    facts = _facts(
        evaluated_day=day,
        evaluated_at=at,
        day_closed=day_closed,
        open_lots=(ar.OpenLot("005930", D1, 1),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == expected
    assert result.numbers.oldest_open_lot_holding_days == held_days
    assert result.exit_allowed is True


def test_flat_by_deadline_account_denies_any_open_position_at_the_deadline() -> None:
    facts = _facts(
        resolution=_resolution(limits=FUTURES_LIMITS),
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("101W12", D2, 1),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.LIQUIDATION_DEADLINE_EXCEEDED]
    assert result.limit_reasons[0].measured == 1
    assert result.limit_reasons[0].limit == 0
    assert result.pnl_basis == "HYPOTHETICAL"
    assert (
        ar.verdict(replace(facts, evaluated_at=time(15, 29))).state == ar.OPEN_ALLOWED
    )


def test_flat_by_deadline_account_denies_a_lot_held_past_yesterdays_deadline() -> None:
    """전 거래일에 진입한 lot 은 오늘 마감 전에도 이미 마감을 넘긴 것이다(지시 §4-6)."""
    facts = _facts(
        resolution=_resolution(limits=FUTURES_LIMITS),
        evaluated_at=time(10, 0),
        day_closed=False,
        open_lots=(ar.OpenLot("101W12", D1, 1),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.LIQUIDATION_DEADLINE_EXCEEDED]
    assert result.limit_reasons[0].measured == 1
    assert result.limit_reasons[0].limit == 0
    assert result.numbers.oldest_open_lot_holding_days == 2
    assert result.state == ar.NEW_RISK_DENIED


def _off_ledger(
    instrument: str,
    day: date,
    lots: tuple[tuple[date, int], ...],
    *,
    at: str = "09:05",
    reconciled: bool = True,
    realized_krw: Decimal | None = D(0),
) -> ar.OffLedgerClose:
    """실현 손익은 **0 원이 기본**이다 — 보유 · 마감만 보는 시험의 수치를 흔들지 않는다.

    ``None`` 은 «모름» 이고 그 자체가 ``REALIZED`` 계좌를 UNKNOWN 으로 만든다
    (:func:`test_an_off_ledger_close_without_a_realized_amount_is_pnl_unknown`).

    *at* 은 그 청산의 순간 — 기본은 판정 시각(10:00)보다 앞선 09:05 다. lot 과 금액은
    ``(day, at)`` **뒤**의 봉에서만 움직인다(#1331 HIGH).
    """
    return ar.OffLedgerClose(
        account_alias=ALIAS,
        trading_date=day,
        reason="브로커 평탄",
        written_at=WRITTEN_AT,
        instrument=instrument,
        bar_time=time.fromisoformat(at),
        lots=lots,
        reconciled=reconciled,
        realized_krw=realized_krw,
    )


def test_off_ledger_close_clears_the_overnight_deadline_reason() -> None:
    facts = _facts(
        resolution=_resolution(limits=FUTURES_LIMITS),
        evaluated_at=time(10, 0),
        open_lots=(ar.OpenLot("101W12", D1, 1),),
        records=(_off_ledger("101W12", D1, ((D1, 1),), reconciled=False),),
    )

    result = ar.verdict(facts)

    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_a_stock_account_keeps_an_overnight_lot_without_a_deadline_reason() -> None:
    facts = _facts(evaluated_at=time(10, 0), open_lots=(ar.OpenLot("005930", D1, 1),))

    result = ar.verdict(facts)

    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_flat_by_deadline_account_lists_the_holding_cap_too() -> None:
    facts = _facts(
        resolution=_resolution(limits=FUTURES_LIMITS),
        evaluated_day=D4,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("101W12", D1, 1),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [
        ar.HOLDING_LIMIT_EXCEEDED,
        ar.LIQUIDATION_DEADLINE_EXCEEDED,
    ]
    assert result.numbers.oldest_open_lot_holding_days == 4


def test_session_override_shift_moves_the_liquidation_deadline() -> None:
    facts = _facts(
        evaluated_day=D5,
        evaluated_at=time(15, 35),
        deadline_shift_s=3600,
        open_lots=(ar.OpenLot("005930", D1, 1),),
    )

    assert ar.verdict(facts).limit_reasons == ()

    shifted = ar.verdict(replace(facts, evaluated_at=time(16, 30)))
    assert _codes(shifted.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]
    assert shifted.limit_reasons[0].detail == "청산 마감 16:30"


def test_a_deadline_shift_that_leaves_the_day_is_unknown_not_an_exception() -> None:
    facts = _facts(
        evaluated_day=D5,
        deadline_shift_s=9 * 3600,
        open_lots=(ar.OpenLot("005930", D1, 1),),
    )

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.incompleteness_reasons) == [
        ar.LIQUIDATION_DEADLINE_UNMEASURABLE
    ]
    # SAFETY: 마감을 잴 수 없으면 넘긴 것으로 본다 — 모르는 쪽으로 열어 주지 않는다
    assert _codes(result.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]
    assert result.exit_allowed is True


def test_off_ledger_close_record_clears_the_holding_reason() -> None:
    facts = _facts(evaluated_day=D6, open_lots=(ar.OpenLot("005930", D1, 1),))

    assert _codes(ar.verdict(facts).limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]

    closed = replace(facts, records=(_off_ledger("005930", D6, ((D1, 1),)),))
    result = ar.verdict(closed)

    assert result.limit_reasons == ()
    assert result.numbers.oldest_open_lot_holding_days is None
    assert result.state == ar.OPEN_ALLOWED


def test_off_ledger_close_does_not_cover_a_lot_entered_after_it() -> None:
    facts = _facts(
        evaluated_day=D6,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("005930", D2, 1),),
        records=(_off_ledger("005930", D1, ((D1, 1),)),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]
    assert result.numbers.oldest_open_lot_holding_days == 5


def test_off_ledger_close_without_lots_covers_nothing() -> None:
    """#1327 의 입력 — 종목과 날짜만 가리키는 기록은 그 날 다시 진입한 lot 을 숨겼다.

    기록이 lot 을 이름 붙이지 않으면 아무것도 닫지 않는다(지시 §4-6).
    """
    facts = _facts(
        evaluated_day=D5,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("005930", D1, 1),),
        records=(_off_ledger("005930", D1, ()),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]
    assert result.limit_reasons[0].measured == 5
    assert result.numbers.oldest_open_lot_holding_days == 5
    assert result.state == ar.NEW_RISK_DENIED


def test_off_ledger_close_without_lots_keeps_a_futures_overnight_lot() -> None:
    """같은 구멍이 선물의 이월 lot 도 숨겼다(#1327)."""
    facts = _facts(
        resolution=_resolution(limits=FUTURES_LIMITS),
        evaluated_at=time(10, 0),
        open_lots=(ar.OpenLot("101W12", D1, 1),),
        records=(_off_ledger("101W12", D1, (), reconciled=False),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.LIQUIDATION_DEADLINE_EXCEEDED]
    assert result.state == ar.NEW_RISK_DENIED


def test_off_ledger_close_covers_one_of_two_identical_lots() -> None:
    """기록은 그때 원장에 있던 수량만 덮는다 — 그 뒤 다시 진입한 lot 은 열린 채다."""
    facts = _facts(
        evaluated_day=D5,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("005930", D1, 1), ar.OpenLot("005930", D1, 1)),
        records=(_off_ledger("005930", D1, ((D1, 1),)),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]
    assert result.numbers.oldest_open_lot_holding_days == 5


def test_a_partially_covered_lot_stays_open() -> None:
    facts = _facts(
        evaluated_day=D5,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("005930", D1, 3),),
        records=(_off_ledger("005930", D1, ((D1, 2),)),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]
    assert result.numbers.oldest_open_lot_holding_days == 5


def test_off_ledger_close_lots_of_another_entry_day_cover_nothing() -> None:
    facts = _facts(
        evaluated_day=D5,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("005930", D1, 1),),
        records=(_off_ledger("005930", D2, ((D2, 1),)),),
    )

    result = ar.verdict(facts)

    assert _codes(result.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]
    assert result.numbers.oldest_open_lot_holding_days == 5


def _off_ledger_facts(day: date, amount: Decimal | None, **overrides: Any) -> Any:
    """판정일 D2 · 세 날의 봉(누적 0 · 미실현 0)에 원장 밖 청산 하나(#1330).

    기록의 순간은 그 거래일의 마지막 닫힌 봉이다 — D1 이면 15:20, D2 면 09:05.
    금액은 그 **뒤**의 봉부터 누적에 들어가므로(#1331 HIGH) D2 09:10 봉을 함께 둔다:
    장중에 쓴 기록이 그 뒤의 봉에서 보이는 그대로다.
    """
    at = "15:20" if day == D1 else "09:05"
    return _facts(
        bars=(_bar(D1, "15:20", 0), _bar(D2, "09:05", 0), _bar(D2, "09:10", 0)),
        records=(_off_ledger("005930", day, ((D1, 1),), at=at, realized_krw=amount),),
        **overrides,
    )


def test_an_off_ledger_close_realized_today_counts_in_todays_daily_loss() -> None:
    """판정일 날짜의 기록은 그 **순간 뒤**의 봉부터 누적에 들고 시작 누적에는 없다(§4.4).

    09:05 에 쓴 기록이 09:10 봉에 들어간다: 그날 손실 = −((−1,000,000 − 0) + 0 − 0) =
    1,000,000. 낙폭은 고점 0 에서 같은 값이고, 음수이므로 09:05 에 닫힌 손실 거래 하나다.
    """
    result = ar.verdict(_off_ledger_facts(D2, D(-1_000_000)))

    assert result.numbers.daily_loss_path_max == D(1_000_000)
    assert result.numbers.drawdown_path_max == D(1_000_000)
    assert result.numbers.peak == D(0)
    assert result.numbers.consecutive_losses == 1
    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_an_off_ledger_close_realized_today_can_reach_the_daily_limit() -> None:
    result = ar.verdict(_off_ledger_facts(D2, -LIMIT))

    assert _codes(result.limit_reasons) == [ar.DAILY_LOSS_LIMIT, ar.MAX_DRAWDOWN_LIMIT]
    assert result.limit_reasons[0].measured == LIMIT
    assert result.state == ar.NEW_RISK_DENIED


def test_a_past_dated_close_leaves_the_slippage_in_todays_daily_loss() -> None:
    """지난 날짜의 기록이 다음 날에 남기는 것은 **금액 − 키 시점 미실현**이다.

    여기서 그 lot 의 미실현은 D1 15:20 에 0 이었다(봉이 그렇게 적혀 있다) — 즉 그 날의
    봉들은 이 손실을 하나도 보지 못했다. 그래서 −1,000,000 전부가 그 키 뒤의 첫 봉
    (D2 09:05)에 들어와 **오늘의 일 손실**이 된다. 금액을 그날 시작 누적에 함께 넣으면
    이 손실이 어느 날에도 보이지 않는다(#1331 둘째 HIGH).
    """
    result = ar.verdict(_off_ledger_facts(D1, D(-1_000_000)))

    assert result.numbers.daily_loss_path_max == D(1_000_000)
    assert result.numbers.drawdown_path_max == D(1_000_000)
    assert result.numbers.consecutive_losses == 1
    assert result.state == ar.OPEN_ALLOWED


def _slippage_facts(mark: int, amount: int) -> ar.AccountFacts:
    """D1 의 마지막 봉(15:20)에 키를 둔 청산 — 그 봉의 미실현이 *mark* 다.

    그 봉까지는 lot 을 들고 있었으므로 봉의 미실현은 *mark* 이고, A3 가 그 봉 **직후**의
    재고로 재는 U₀ 에는 그 lot 이 없다(0). 금액은 그 키 **뒤**의 봉부터 누적에 들어가니,
    기준 봉의 누적 + 미실현에서 보면 D2 에 남는 것은 실제 차이(금액 − mark)뿐이다
    (#1331 둘째 · 셋째 HIGH).
    """
    return _facts(
        unrealized_at_day_start=D(0),
        bars=(
            _bar(D1, "15:20", 0, D(mark)),
            _bar(D2, "09:05", 0),
            _bar(D2, "09:10", 0),
        ),
        records=(
            _off_ledger("005930", D1, ((D1, 1),), at="15:20", realized_krw=D(amount)),
        ),
    )


def test_a_close_that_matches_the_last_mark_leaves_the_next_day_at_zero() -> None:
    """키 시점 미실현 −1,000,000 을 그대로 적은 청산 — 다음 날의 일 손실은 0 이다.

    낙폭은 그 미실현이 이미 보인 1,000,000 에서 더 깊어지지 않는다(고점 0 · 누적
    −1,000,000 · 미실현 0).
    """
    result = ar.verdict(_slippage_facts(-1_000_000, -1_000_000))

    assert result.numbers.daily_loss_path_max == D(0)
    assert result.numbers.drawdown_path_max == D(1_000_000)
    assert result.state == ar.OPEN_ALLOWED


def test_a_close_worse_than_the_last_mark_shows_only_the_difference() -> None:
    """미실현 −1,000,000 을 −1,000,500 으로 닫았다 — 다음 날에 남는 것은 500 이다."""
    result = ar.verdict(_slippage_facts(-1_000_000, -1_000_500))

    assert result.numbers.daily_loss_path_max == D(500)
    assert result.numbers.drawdown_path_max == D(1_000_500)
    assert result.state == ar.OPEN_ALLOWED


def test_the_days_whole_loss_is_still_measured_after_a_release_and_a_close() -> None:
    """해제한 날의 마지막 봉에 키를 둔 청산 뒤에도 다음 날의 일 손실은 온전하다.

    D3 10:00 에 −3,100,000 으로 낙폭 잠금을 풀고, 그 날 15:20 봉의 미실현 −2,000 을
    −2,000 으로 닫았다. D4 10:00 에 원장이 −3,000,500 을 실현한다 —
    −((−3,000,500 − 2,000) − 0) + 0 − (−2,000)) = 3,000,500 으로 한도(3,000,000)를
    넘는다. 금액을 시작 누적에 함께 넣으면 2,998,500 으로 읽혀 **통과**했다
    (#1331 둘째 HIGH).
    """
    facts = _facts(
        evaluated_day=D4,
        evaluated_at=time(10, 1),
        # 그 lot 은 D3 15:20 봉까지 들고 있었고(봉의 미실현 −2,000) 그 키에서 닫혔다 —
        # 그래서 그 봉 직후의 재고로 재는 U₀ 는 0 이다(A3).
        unrealized_at_day_start=D(0),
        bars=(
            _bar(D2, "15:20", 0),
            _bar(D3, "10:00", 0, D(-3_100_000)),
            _bar(D3, "15:20", 0, D(-2_000)),
            _bar(D4, "10:00", -3_000_500),
        ),
        closed_trades=(_trade(D4, "10:00", -3_000_500),),
        open_lots=(ar.OpenLot("005930", D2, 1),),
        records=(
            _release(D3, "10:00", cum=0, unrealized=-3_100_000, reseed=-3_100_000),
            _off_ledger("005930", D3, ((D2, 1),), at="15:20", realized_krw=D(-2_000)),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max == D(3_000_500)
    assert _codes(result.limit_reasons) == [ar.DAILY_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_the_first_day_counts_the_overnight_gap_of_a_carried_lot() -> None:
    """시작일에도 이월 포지션의 밤새 낙차를 센다(#1331 셋째 HIGH).

    시작일 직전 거래일(12-09)의 마지막 봉에서 미실현이 +1,000,000 이던 lot 이 시작일
    첫 봉에 −2,100,000 이 되면 그 날의 손실은 3,100,000 이다. 시작일을 그 날 첫 봉에서
    세면 이 낙차가 0 으로 읽혔다 — 구간의 첫 날이라고 해서 U₀ 가 없는 것은 아니다
    (A3 가 시작일 직전 봉을 남기는 이유다).
    """
    before_start = date(2026, 12, 9)
    facts = _facts(
        evaluated_day=D1,
        evaluated_at=time(10, 1),
        unrealized_at_day_start=D(1_000_000),
        bars=(
            _bar(before_start, "15:20", 0, D(1_000_000)),
            _bar(D1, "09:01", 0, D(-2_100_000)),
        ),
        open_lots=(ar.OpenLot("005930", before_start, 1),),
    )

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max == D(3_100_000)
    assert _codes(result.limit_reasons) == [ar.DAILY_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_a_midday_close_lands_on_its_own_day_and_not_again_tomorrow() -> None:
    """장중 키의 청산은 **그 날**의 일 손실에 들고(차이까지), 다음 날에는 0 이다.

    D2 09:05 에 미실현 −1,000 인 lot 을 −1,500 으로 닫았다. 그 날의 09:10 봉이 금액을
    받으므로 D2 의 일 손실은 1,500 이고(미실현 1,000 + 차이 500), D3 의 시작 누적은
    그 금액을 이미 품어 D3 의 일 손실은 0 이다.
    """
    facts = _facts(
        bars=(
            _bar(D1, "15:20", 0),
            _bar(D2, "09:05", 0, D(-1_000)),
            _bar(D2, "09:10", 0),
            _bar(D3, "09:05", 0),
        ),
        records=(
            _off_ledger("005930", D2, ((D1, 1),), at="09:05", realized_krw=D(-1_500)),
        ),
    )

    today = ar.verdict(replace(facts, evaluated_at=time(10, 0)))
    tomorrow = ar.verdict(replace(facts, evaluated_day=D3, evaluated_at=time(10, 0)))

    assert today.numbers.daily_loss_path_max == D(1_500)
    assert tomorrow.numbers.daily_loss_path_max == D(0)
    assert tomorrow.numbers.drawdown_path_max == D(1_500)


def test_a_positive_off_ledger_amount_is_not_a_losing_trade() -> None:
    result = ar.verdict(_off_ledger_facts(D2, D(1_000_000)))

    assert result.numbers.daily_loss_path_max == D(0)
    assert result.numbers.peak == D(1_000_000)
    assert result.numbers.consecutive_losses == 0
    assert result.state == ar.OPEN_ALLOWED


def test_an_off_ledger_close_without_an_amount_is_pnl_unknown() -> None:
    """``REALIZED`` 계좌에서 금액 없는 기록은 그 날을 모름으로 둔다 — 0 으로 읽지 않는다."""
    facts = _off_ledger_facts(D1, None)

    result = ar.verdict(facts)

    assert _codes(result.incompleteness_reasons) == [ar.PNL_UNKNOWN_DAY]
    assert "005930" in result.incompleteness_reasons[0].detail
    assert result.numbers.daily_loss_path_max == D(0)
    assert result.state == ar.UNKNOWN


def test_a_past_day_ack_supplies_the_missing_off_ledger_amount() -> None:
    """금액 없는 기록의 사유는 승인으로 지워지고 그 값이 뒤의 봉에 들어간다(지시 §4-1)."""
    facts = _off_ledger_facts(D1, None)
    acked = replace(
        facts,
        records=(
            *facts.records,
            ar.PastDayAck(
                account_alias=ALIAS,
                trading_date=D1,
                reason="원장 밖 청산의 손익을 손으로 셌다",
                written_at=WRITTEN_AT,
                flag_reason=ar.PNL_UNKNOWN_DAY,
                realized_krw=D(-100),
            ),
        ),
    )

    result = ar.verdict(acked)

    assert result.incompleteness_reasons == ()
    assert result.numbers.acknowledged_past_days == (D1,)
    assert result.numbers.daily_loss_path_max == D(0)
    assert result.numbers.drawdown_path_max == D(100)
    assert result.numbers.consecutive_losses == 1
    assert result.state == ar.OPEN_ALLOWED


def test_a_hypothetical_account_takes_an_off_ledger_close_without_an_amount() -> None:
    """선물 계좌의 손익은 봉에서 다시 난다 — 금액은 적어도 되고 없어도 된다(설계 §4.4)."""
    result = ar.verdict(
        _off_ledger_facts(D1, None, resolution=_resolution(limits=FUTURES_LIMITS))
    )

    assert result.incompleteness_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def _reset_day_facts(close_day: date, at: str, mark: int = 0) -> ar.AccountFacts:
    """12-15 초기화 장면 — 그 앞뒤에 «원장 밖 청산» 하나(#1331 MEDIUM-1).

    봉은 D3 15:20 · D4 09:01 · D4 09:59 이고 누적은 모두 0 이다. *mark* 는 초기화
    **앞** 구간 마지막 봉(D3 15:20)의 미실현이다. 그 봉의 키에서 청산이 일어난 경우
    (``close_day`` 가 D3)에는 A3 가 그 봉 **직후**의 재고로 재므로 U₀ 는 0 이고, 청산이
    초기화 날짜면 그 lot 을 아직 든 채이므로 U₀ 는 *mark* 다.
    """
    closed_at_day_start = (close_day, time.fromisoformat(at)) == (D3, time(15, 20))
    return _facts(
        evaluated_day=D4,
        unrealized_at_day_start=D(0) if closed_at_day_start else D(mark),
        bars=(
            _bar(D3, "15:20", 0, D(mark)),
            _bar(D4, "09:01", 0),
            _bar(D4, "09:59", 0),
        ),
        records=(
            _off_ledger(
                "005930", close_day, ((D1, 1),), at=at, realized_krw=D(-1_000_000)
            ),
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=D4,
                reason="모의 계좌 초기화",
                written_at=WRITTEN_AT,
            ),
        ),
    )


def test_a_close_dated_the_reset_day_counts_in_the_new_epoch() -> None:
    """초기화 **날짜의** 청산은 새 구간의 손익이다 — 0 에서 시작하지 않는다.

    런북의 12-15 순서가 이 때문에 «reset 직전 거래일에 쓴다» 다: 같은 날 쓰면 쓰는
    순서와 무관하게 1,000,000 이 새 구간의 일 손실 · 낙폭 · 연속 손실로 남는다.
    """
    result = ar.verdict(_reset_day_facts(D4, "09:01"))

    assert result.numbers.daily_loss_path_max == D(1_000_000)
    assert result.numbers.drawdown_path_max == D(1_000_000)
    assert result.numbers.consecutive_losses == 1


def test_a_close_dated_the_day_before_the_reset_starts_from_zero() -> None:
    """초기화 앞 날짜의 청산은 새 구간에 없다 — 0 · 0 · 0 이다(설계 §9-4)."""
    result = ar.verdict(_reset_day_facts(D3, "15:20"))

    assert result.numbers.daily_loss_path_max == D(0)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.numbers.consecutive_losses == 0
    assert result.state == ar.OPEN_ALLOWED


@pytest.mark.parametrize("mark", [-2_000, 2_000])
def test_the_reset_day_does_not_carry_the_closed_lots_unrealized(mark: int) -> None:
    """초기화 날은 앞 구간의 것을 아무것도 지니고 오지 않는다 — 표지가 어느 쪽이든 0 이다.

    평탄화한 날의 마지막 봉에는 lot 이 아직 있으므로(그 키 뒤에야 사라진다) 그 봉의
    미실현은 ±2,000 일 수 있다. 그 봉 **직후**의 재고로 재는 U₀ 에는 그 lot 이 없고
    (A3), 금액은 구간 잘림으로 빠진다. 유령을 지니고 오면 표지가 손실이면 실제 손실을
    가리고 이익이면 없던 2,000 손실을 만든다(#1331 셋째 HIGH).
    """
    result = ar.verdict(_reset_day_facts(D3, "15:20", mark=mark))

    assert result.numbers.daily_loss_path_max == D(0)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.state == ar.OPEN_ALLOWED


def test_the_reset_day_counts_a_lot_that_is_really_carried_over() -> None:
    """정말 이월한 lot 의 밤새 움직임은 초기화 날에 온전히 센다(#1331 셋째 HIGH).

    12-14 마지막 봉의 미실현이 +1,000,000 인 lot 을 그대로 들고 12-15 를 맞아 첫 봉에서
    −2,100,000 이 되면, 그 날의 손실은 3,100,000 으로 한도(3,000,000)를 넘는다. 초기화
    날을 그 날 첫 봉에서 세면 이 낙차가 사라졌다.
    """
    facts = _facts(
        evaluated_day=D4,
        evaluated_at=time(9, 5),
        unrealized_at_day_start=D(1_000_000),
        bars=(_bar(D3, "15:20", 0, D(1_000_000)), _bar(D4, "09:01", 0, D(-2_100_000))),
        open_lots=(ar.OpenLot("005930", D2, 1),),
        records=(
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=D4,
                reason="모의 계좌 초기화",
                written_at=WRITTEN_AT,
            ),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max == D(3_100_000)
    assert _codes(result.limit_reasons) == [ar.DAILY_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_one_ack_clears_both_unknown_flags_of_that_day() -> None:
    """같은 날 · 같은 사유의 표지가 둘이면 승인 하나가 둘을 지운다(#1331 LOW-a).

    사실이 낸 ``PNL_UNKNOWN_DAY`` 와 금액 없는 «원장 밖 청산» 이 낸 같은 사유가 D1 에
    겹친다. 승인 금액은 그 날 모르는 손익의 **합계**로 한 번만 들어간다(−100).
    """
    facts = _facts(
        bars=(_bar(D1, "15:20", 0), _bar(D2, "09:05", 0)),
        incompleteness=(
            ar.Incompleteness(
                reason=ar.PNL_UNKNOWN_DAY, trading_date=D1, detail="잎의 손익을 모른다"
            ),
        ),
        records=(
            _off_ledger("005930", D1, ((D1, 1),), at="15:20", realized_krw=None),
            _ack(D1, ar.PNL_UNKNOWN_DAY, -100),
        ),
    )

    result = ar.verdict(facts)

    assert result.incompleteness_reasons == ()
    assert result.numbers.acknowledged_past_days == (D1,)
    assert result.numbers.drawdown_path_max == D(100)
    assert result.numbers.consecutive_losses == 1
    assert result.state == ar.OPEN_ALLOWED


def test_an_epoch_reset_drops_an_earlier_off_ledger_amount() -> None:
    """초기화 앞의 금액은 누적에서 빠진다 — 그 날부터 0 에서 다시 센다(지시 §4-5)."""
    facts = _off_ledger_facts(D1, D(-1_000_000))
    reset = replace(
        facts,
        records=(
            *facts.records,
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=D2,
                reason="계좌 초기화",
                written_at=WRITTEN_AT,
            ),
        ),
    )

    result = ar.verdict(reset)

    assert result.numbers.drawdown_path_max == D(0)
    assert result.numbers.consecutive_losses == 0
    assert result.state == ar.OPEN_ALLOWED


def test_two_records_add_their_lot_quantities() -> None:
    facts = _facts(
        evaluated_day=D5,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot("005930", D1, 2),),
        records=(
            _off_ledger("005930", D1, ((D1, 1),)),
            _off_ledger("005930", D2, ((D1, 1),)),
        ),
    )

    result = ar.verdict(facts)

    assert result.limit_reasons == ()
    assert result.numbers.oldest_open_lot_holding_days is None


@pytest.mark.parametrize(
    ("entry", "holidays", "expected"),
    [(D2, frozenset(), 2), (D1, frozenset({D2}), 2), (D3, frozenset(), 1)],
    ids=["weekend-between", "holiday-between", "entered-today"],
)
def test_holding_days_count_only_trading_days(
    entry: date, holidays: frozenset[date], expected: int
) -> None:
    facts = _facts(
        evaluated_day=D3, holidays=holidays, open_lots=(ar.OpenLot("005930", entry, 1),)
    )

    assert ar.verdict(facts).numbers.oldest_open_lot_holding_days == expected


def test_epoch_reset_restarts_cumulative_peak_and_consecutive_count() -> None:
    facts = _facts(
        evaluated_day=D3,
        bars=_giveback_bars(),
        closed_trades=(*_losses(D1, 2), _trade(D3, "09:05", -100)),
    )

    assert _codes(ar.verdict(facts).limit_reasons) == [
        ar.MAX_DRAWDOWN_LIMIT,
        ar.CONSECUTIVE_LOSS_LIMIT,
    ]

    reset = replace(
        facts,
        records=(
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=D3,
                reason="계좌 초기화",
                written_at=WRITTEN_AT,
            ),
        ),
    )
    result = ar.verdict(reset)

    assert result.state == ar.OPEN_ALLOWED
    assert result.numbers.peak == D(0)
    assert result.numbers.drawdown_path_max == D(0)
    assert result.numbers.consecutive_losses == 1


def test_past_day_ack_removes_the_named_past_day_reason() -> None:
    facts = _facts(
        incompleteness=(ar.Incompleteness(reason=ar.PNL_UNKNOWN_DAY, trading_date=D1),)
    )

    assert ar.verdict(facts).state == ar.UNKNOWN

    acked = replace(facts, records=(_ack(D1, ar.PNL_UNKNOWN_DAY),))
    result = ar.verdict(acked)

    assert result.state == ar.OPEN_ALLOWED
    assert result.incompleteness_reasons == ()
    assert result.numbers.acknowledged_past_days == (D1,)


def test_past_day_ack_does_not_remove_a_live_leaf_reason() -> None:
    facts = _facts(
        incompleteness=(
            ar.Incompleteness(reason="LIVE_LEAF_UNRESOLVED_SEND", trading_date=D1),
        ),
        records=(_ack(D1, "LIVE_LEAF_UNRESOLVED_SEND"),),
    )

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.incompleteness_reasons) == ["LIVE_LEAF_UNRESOLVED_SEND"]


def test_past_day_ack_does_not_remove_the_evaluated_days_reason() -> None:
    facts = _facts(
        incompleteness=(ar.Incompleteness(reason=ar.PNL_UNKNOWN_DAY, trading_date=D2),),
        records=(_ack(D2, ar.PNL_UNKNOWN_DAY),),
    )

    result = ar.verdict(facts)

    assert result.state == ar.UNKNOWN
    assert _codes(result.incompleteness_reasons) == [ar.PNL_UNKNOWN_DAY]


def _acked_day_facts(krw: int, **overrides: Any) -> ar.AccountFacts:
    """승인 하나로 D1 의 손익을 채운 계좌 — D1 의 봉은 0, D2 의 봉이 그 값을 받는다."""
    base = _facts(
        bars=(_bar(D1, "15:20", 0), _bar(D2, "10:00", 0)),
        incompleteness=(ar.Incompleteness(reason=ar.PNL_UNKNOWN_DAY, trading_date=D1),),
        records=(_ack(D1, ar.PNL_UNKNOWN_DAY, krw),),
    )
    return replace(base, **overrides)


def test_past_day_ack_realized_loss_lands_in_the_drawdown() -> None:
    """승인 값은 그 날 뒤의 누적 실현에 들어간다 — 그 날의 봉은 그대로다(지시 §4-1).

    D2 의 누적 실현이 −3,000,000 으로 내려가 낙폭이 한도에 닿는다. 그 손실은 D1 의
    것이므로 D2 의 일 손실 경로에는 들어가지 않는다.
    """
    result = ar.verdict(_acked_day_facts(-3_000_000))

    assert result.numbers.drawdown_path_max == D(3_000_000)
    assert result.numbers.daily_loss_path_max == D(0)
    assert _codes(result.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]
    assert result.incompleteness_reasons == ()
    assert result.state == ar.NEW_RISK_DENIED


@pytest.mark.parametrize(
    ("day", "bars"),
    [
        (D2, (_bar(D2, "10:00", 0),)),
        (D3, (_bar(D2, "15:20", 0), _bar(D3, "10:00", 0))),
        (D3, (_bar(D3, "10:00", 0),)),
    ],
    ids=["no-bar-on-the-acked-day", "acked-day-is-days-back", "neither-day-has-bars"],
)
def test_an_acked_loss_never_enters_a_later_days_daily_loss_path(
    day: date, bars: tuple[ar.BarPoint, ...]
) -> None:
    facts = _acked_day_facts(-3_000_000, evaluated_day=day, bars=bars)

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max == D(0)
    assert result.numbers.drawdown_path_max == D(3_000_000)
    assert _codes(result.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_a_loss_realized_today_still_fills_the_daily_loss_path_beside_an_ack() -> None:
    """승인은 시작 누적에만 들어간다 — 오늘 실현한 손실은 그대로 일 손실이다."""
    facts = _acked_day_facts(
        -1_000_000,
        bars=(_bar(D1, "15:20", 0), _bar(D2, "10:00", -3_000_000)),
    )

    result = ar.verdict(facts)

    assert result.numbers.daily_loss_path_max == D(3_000_000)
    assert ar.DAILY_LOSS_LIMIT in _codes(result.limit_reasons)
    assert result.state == ar.NEW_RISK_DENIED


def test_past_day_ack_one_won_below_the_limit_does_not_deny() -> None:
    result = ar.verdict(_acked_day_facts(-2_999_999))

    assert result.numbers.drawdown_path_max == D(2_999_999)
    assert result.numbers.daily_loss_path_max == D(0)
    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_each_ack_on_the_same_day_adds_its_own_value() -> None:
    facts = _acked_day_facts(
        -1_500_000,
        incompleteness=(
            ar.Incompleteness(reason=ar.PNL_UNKNOWN_DAY, trading_date=D1),
            ar.Incompleteness(reason=ar.SESSION_END_CHECK_MISSING, trading_date=D1),
        ),
        records=(
            _ack(D1, ar.PNL_UNKNOWN_DAY, -1_500_000),
            _ack(D1, ar.SESSION_END_CHECK_MISSING, -1_500_000),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.drawdown_path_max == D(3_000_000)
    assert result.numbers.daily_loss_path_max == D(0)
    assert _codes(result.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]
    assert result.incompleteness_reasons == ()
    assert result.state == ar.NEW_RISK_DENIED


def test_two_acks_for_the_same_day_and_reason_stay_unknown() -> None:
    facts = _acked_day_facts(
        -3_000_000,
        records=(
            _ack(D1, ar.PNL_UNKNOWN_DAY, -3_000_000),
            _ack(D1, ar.PNL_UNKNOWN_DAY, -100),
        ),
    )

    result = ar.verdict(facts)

    assert _codes(result.incompleteness_reasons) == [
        ar.AMBIGUOUS_PAST_DAY_ACK,
        ar.PNL_UNKNOWN_DAY,
    ]
    # SAFETY: 어느 값인지 모르는 채로 한쪽을 쓰면 낙폭이 틀린다 — 값을 쓰지 않는다
    assert result.limit_reasons == ()
    assert result.numbers.drawdown_path_max == D(0)
    assert result.state == ar.UNKNOWN


def test_a_negative_ack_counts_as_the_last_losing_trade_of_that_day() -> None:
    trades = _losses(D1, 2)
    facts = _facts(
        bars=(_bar(D1, "15:20", -200), _bar(D2, "09:05", -200)),
        closed_trades=trades,
        incompleteness=(ar.Incompleteness(reason=ar.PNL_UNKNOWN_DAY, trading_date=D1),),
        records=(_ack(D1, ar.PNL_UNKNOWN_DAY, -100),),
    )

    result = ar.verdict(facts)

    # SAFETY: 승인 값이 D1 의 세 번째 손실이 되어 D1 이 잠기고, 그래서 D2 는 0 에서 다시 센다
    assert result.numbers.consecutive_losses == 0
    assert result.state == ar.OPEN_ALLOWED
    assert ar.verdict(replace(facts, records=())).numbers.consecutive_losses == 2


def test_a_positive_ack_does_not_reset_the_streak() -> None:
    facts = _facts(
        bars=(_bar(D1, "15:20", -200), _bar(D2, "15:20", -300)),
        closed_trades=(*_losses(D1, 2), _trade(D2, "09:05", -100)),
        incompleteness=(ar.Incompleteness(reason=ar.PNL_UNKNOWN_DAY, trading_date=D1),),
        records=(_ack(D1, ar.PNL_UNKNOWN_DAY, 500),),
    )

    result = ar.verdict(facts)

    assert result.numbers.consecutive_losses == 3
    assert _codes(result.limit_reasons) == [ar.CONSECUTIVE_LOSS_LIMIT]
    assert result.state == ar.NEW_RISK_DENIED


def test_an_ack_before_the_epoch_start_is_dropped_but_still_clears_its_flag() -> None:
    facts = _acked_day_facts(
        -3_000_000,
        evaluated_day=D3,
        bars=(_bar(D1, "15:20", 0), _bar(D2, "10:00", 0), _bar(D3, "10:00", 0)),
        records=(
            _ack(D1, ar.PNL_UNKNOWN_DAY, -3_000_000),
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=D2,
                reason="계좌 초기화",
                written_at=WRITTEN_AT,
            ),
        ),
    )

    result = ar.verdict(facts)

    assert result.numbers.drawdown_path_max == D(0)
    assert result.incompleteness_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_hypothetical_account_is_labelled_and_judged_by_the_same_rules() -> None:
    facts = _facts(
        resolution=_resolution(limits=FUTURES_LIMITS),
        bars=(_bar(D2, "09:05", 0, D(-2_000_000)),),
    )

    result = ar.verdict(facts)

    assert result.pnl_basis == "HYPOTHETICAL"
    assert _codes(result.limit_reasons) == [
        ar.DAILY_LOSS_LIMIT,
        ar.MAX_DRAWDOWN_LIMIT,
    ]
    assert result.limit_reasons[0].limit == D(2_000_000)


def test_records_after_the_evaluated_day_are_not_read() -> None:
    facts = _facts(
        evaluated_day=D2,
        bars=_giveback_bars(),
        records=(_release(D3, "10:00", cum=0, unrealized=0, reseed=0),),
    )

    result = ar.verdict(facts)

    assert result.numbers.mdd_release_count == 0
    assert result.numbers.drawdown_path_max == D(3_000_000)
    assert result.state == ar.NEW_RISK_DENIED


def test_a_trade_closed_today_without_a_bar_today_is_unknown() -> None:
    """그날의 봉이 없으면 일 손실을 잴 수 없다 — 거래가 닫혔는데 0 으로 읽지 않는다."""
    facts = _facts(
        bars=(_bar(D1, "15:20", 0),),
        closed_trades=(_trade(D2, "09:05", -3_100_000),),
    )

    result = ar.verdict(facts)

    assert _codes(result.incompleteness_reasons) == [ar.DAILY_LOSS_BARS_ABSENT]
    assert result.incompleteness_reasons[0].measured == 1
    assert result.numbers.daily_loss_path_max is None
    assert result.state == ar.UNKNOWN


def test_two_bars_with_the_same_day_and_time_are_unknown() -> None:
    bars = (
        _bar(D2, "09:05", 0),
        _bar(D2, "09:05", -1_000_000),
        _bar(D2, "15:20", -1_000_000),
    )
    facts = _facts(bars=bars)

    result = ar.verdict(facts)

    assert _codes(result.incompleteness_reasons) == [ar.DUPLICATE_BAR_KEY]
    assert result.incompleteness_reasons[0].measured == 1
    assert result.state == ar.UNKNOWN
    assert ar.verdict(replace(facts, bars=tuple(reversed(bars)))) == result


def test_an_open_lot_entered_after_the_evaluated_day_is_unknown() -> None:
    facts = _facts(open_lots=(ar.OpenLot("005930", D3, 1),))

    result = ar.verdict(facts)

    # SAFETY: 조용히 버리면 지난 날을 다시 판정할 때 보유가 없는 것처럼 읽힌다
    assert _codes(result.incompleteness_reasons) == [ar.OPEN_LOT_AFTER_EVALUATED_DAY]
    assert result.numbers.oldest_open_lot_holding_days is None
    assert result.state == ar.UNKNOWN


def test_a_valid_resolution_without_limits_is_unknown_not_an_exception() -> None:
    facts = _facts(resolution=_resolution(limits=None))

    result = ar.verdict(facts)

    assert _codes(result.incompleteness_reasons) == [ar.ACCOUNT_LIMITS_ABSENT]
    assert result.pnl_basis is None
    assert result.state == ar.UNKNOWN


def test_two_releases_at_the_same_point_let_the_later_record_win() -> None:
    early = replace(
        _release(D2, "10:00", cum=0, unrealized=0, reseed=0),
        written_at="2026-12-11T10:00:01+09:00",
    )
    late = replace(
        _release(D2, "10:00", cum=0, unrealized=0, reseed=-1_000_000),
        written_at="2026-12-11T10:00:02+09:00",
    )
    facts = _facts(
        bars=(_bar(D1, "15:20", 0), _bar(D2, "10:00", 0), _bar(D2, "15:20", 0)),
        records=(early, late),
    )

    result = ar.verdict(facts)

    assert result.numbers.peak == D(-1_000_000)
    assert ar.verdict(replace(facts, records=(late, early))) == result


def _rich_facts() -> ar.AccountFacts:
    return _facts(
        evaluated_day=D3,
        evaluated_at=time(15, 30),
        bars=(
            _bar(D1, "15:20", 3_000_000),
            _bar(D2, "09:05", 1_000_000),
            _bar(D2, "09:05", 900_000),
            _bar(D2, "15:20", 1_000_000, None),
            _bar(D3, "09:05", 500_000),
        ),
        closed_trades=(
            _trade(D2, "09:05", -100),
            _trade(D2, "09:05", 10),
            _trade(D3, "09:05", -100),
        ),
        open_lots=(ar.OpenLot("005930", D1, 1), ar.OpenLot("000660", D2, 1)),
        incompleteness=(
            ar.Incompleteness("MARK_STALE", D3, "합성"),
            ar.Incompleteness(ar.PNL_UNKNOWN_DAY, D1),
        ),
        measurement_gaps=(ar.MeasurementGap(D1, "합성 공백"),),
        records=(
            _ack(D1, ar.PNL_UNKNOWN_DAY),
            replace(
                _release(D2, "10:00", cum=1_000_000, unrealized=0, reseed=900_000),
                written_at="2026-12-14T09:00:00+09:00",
            ),
            _release(D2, "10:00", cum=1_000_000, unrealized=0, reseed=1_000_000),
        ),
    )


def test_same_input_gives_an_identical_verdict() -> None:
    facts = _rich_facts()

    assert ar.verdict(facts) == ar.verdict(facts)


def test_shuffled_input_order_gives_an_identical_verdict() -> None:
    facts = _rich_facts()
    expected = ar.verdict(facts)
    rng = random.Random(20261205)

    for _ in range(25):
        shuffled = replace(
            facts,
            bars=_shuffled(rng, facts.bars),
            closed_trades=_shuffled(rng, facts.closed_trades),
            open_lots=_shuffled(rng, facts.open_lots),
            incompleteness=_shuffled(rng, facts.incompleteness),
            measurement_gaps=_shuffled(rng, facts.measurement_gaps),
            records=_shuffled(rng, facts.records),
        )
        assert ar.verdict(shuffled) == expected


def test_exit_is_allowed_in_every_state_and_reason_combination() -> None:
    rng = random.Random(20261205)
    seen_states: set[str] = set()
    cases = 0

    for daily, drawdown, streak, incomplete, position in product(
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        ("none", "holding", "deadline", "both"),
    ):
        at_deadline = position in ("deadline", "both")
        lots = {
            "none": (),
            "holding": (ar.OpenLot("005930", D1, 1),),
            "deadline": (ar.OpenLot("005930", D6, 1),),
            "both": (ar.OpenLot("005930", D1, 1),),
        }[position]
        facts = _facts(
            resolution=_resolution(limits=FLAT_LIMITS if at_deadline else STOCK_LIMITS),
            evaluated_day=D6,
            evaluated_at=time(15, 30) if at_deadline else time(10, 0),
            unrealized_at_day_start=D(3_000_000) if daily else D(0),
            bars=_shuffled(
                rng,
                (
                    _bar(D4, "15:20", 3_000_000 if drawdown else 0),
                    # U₀ 는 직전 거래일 마지막 봉의 미실현이다(설계 §4.2) — 그 봉과
                    # 어긋난 값을 주면 사실이 아니다.
                    _bar(D5, "15:20", 0, D(3_000_000) if daily else D(0)),
                    _bar(D6, "09:05", 0),
                ),
            ),
            closed_trades=_shuffled(rng, _losses(D6, 3) if streak else ()),
            open_lots=lots,
            incompleteness=(
                (ar.Incompleteness("MARK_STALE", D6),) if incomplete else ()
            ),
        )

        result = ar.verdict(facts)
        expected_codes = set()
        if daily:
            expected_codes.add(ar.DAILY_LOSS_LIMIT)
        if drawdown:
            expected_codes.add(ar.MAX_DRAWDOWN_LIMIT)
        if streak:
            expected_codes.add(ar.CONSECUTIVE_LOSS_LIMIT)
        if position in ("holding", "both"):
            expected_codes.add(ar.HOLDING_LIMIT_EXCEEDED)
        if at_deadline:
            expected_codes.add(ar.LIQUIDATION_DEADLINE_EXCEEDED)

        assert result.exit_allowed is True
        assert set(_codes(result.limit_reasons)) == expected_codes
        if incomplete:
            assert result.state == ar.UNKNOWN
        elif expected_codes:
            assert result.state == ar.NEW_RISK_DENIED
        else:
            assert result.state == ar.OPEN_ALLOWED
        seen_states.add(result.state)
        cases += 1

    for kind in (arc.NOT_CONFIGURED, arc.UNREADABLE):
        result = ar.verdict(
            _facts(resolution=_resolution(kind=kind, limits=None, effective_from=None))
        )
        assert result.exit_allowed is True
        seen_states.add(result.state)
        cases += 1

    assert cases == 66
    assert seen_states == set(ar.STATES)
