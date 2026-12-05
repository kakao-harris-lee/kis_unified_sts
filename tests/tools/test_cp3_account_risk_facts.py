"""``tools/tos_cp3/account_risk_facts.py`` — 계좌 하나의 사실 수집(A3).

설계 ``docs/plans/2026-12-05-tos-account-risk-design.md`` §4.2 · §4.5, 작업 지시
``docs/plans/2026-12-05-tos-r2-3-briefs.md`` §3 · §4 · §5.

입력은 전부 **합성**이다 — tmp_path 에 손으로 쓴 잎(세 저장소) · 내보낸 봉 문서 ·
세션 로그 · 지어낸 트리 선언 · 합성 비용 설정이다. 잎 · 트리 · 세션 · 봉 문서를 쓰는
것은 :mod:`tests.tools.test_cp3_day_report` 의 builder 를 그대로 쓴다(한 저장소 모양을
두 벌로 두지 않는다). 종목 코드 · 가격 · 수량은 실제 시세와 무관한 둥근 값이고, 실
상태 디렉터리는 읽지 않는다.

재현(지시 §5): ``PYTHONPATH=.:tos/src:tos/runtime/src python -m pytest
tests/tools/test_cp3_account_risk_facts.py -q``
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.tools.test_cp3_day_report import (
    PRICE_FIELD,
    PRICE_SCALE,
    Bar,
    TreeSpec,
    write_bars_document,
    write_leaf,
    write_session,
    write_tree,
)
from tools.tos_cp3 import account_risk as ar
from tools.tos_cp3 import account_risk_config as arc
from tools.tos_cp3 import account_risk_facts as arf
from tools.tos_cp3 import day_report as dr
from tools.tos_cp3 import export_bars, hypothetical_pnl
from tools.tos_cp3 import status_board as sb

SYMBOL = "000001"
TENANT = f"cp3-setup-d-stock-{SYMBOL}"
CANARY_TENANT = f"cp3-setup-d-stock-{SYMBOL}-canary"
FUTURES_TENANT = "cp3-setup-d-long"
FUTURES_INSTRUMENT = "A00001"

STOCK_KEY = "SYNTHETIC_STOCK_ACCOUNT_NO"
FUTURES_KEY = "SYNTHETIC_FUTURES_ACCOUNT_NO"
ALIAS = "stock-mock"

EFFECTIVE_FROM = dt.date(2026, 12, 7)
D4, D8, D9 = "20261204", "20261208", "20261209"
DAY8, DAY9 = dt.date(2026, 12, 8), dt.date(2026, 12, 9)
#: 12-09 14:00 KST — 10:00 봉은 닫혔고 13:59 봉은 방금 닫혔다(마감 14:00:00).
EVALUATED = dt.datetime(2026, 12, 9, 14, 0)

ENTRY_KRW = 100_000
EXIT_KRW = 101_000
LOSS_KRW = 99_000

#: 합성 비용 설정. 율이 0 이면 «미설정» 이 아니라 «뺄 비용이 없다» 다 — 손으로 센
#: 손익이 비용 전과 같아서 다른 시험이 읽기 쉬워진다. 비용이 실제로 빠지는지는
#: :func:`test_the_closing_orders_costs_are_subtracted` 가 율을 주고 본다.
EXECUTION_YAML = """\
stock_contract_spec:
  synthetic_stock:
    multiplier_krw_per_point: 1
    tick_size_points: 1
    tick_value_krw: 1
    commission_rate: {commission}
    symbol_prefix: "0000"
futures_contract_spec:
  synthetic_futures:
    multiplier_krw_per_point: 50000
    tick_size_points: 0.02
    tick_value_krw: 1000
    commission_rate: 0.0
    symbol_prefix: "A0"
"""

COST_ASSUMPTIONS_YAML = """\
cost_assumptions:
  stock_sell_tax_rate: {tax}
  hypothetical_slippage: 0.0
"""


@dataclass
class World:
    """합성 호스트 하나 — 상태 디렉터리 · 트리 · 봉 문서 · 설정."""

    state: Path
    trees: Path
    bars_dir: Path
    execution: Path
    config: Path

    @property
    def sessions(self) -> Path:
        return self.state / sb.load_config().tenant_sessions_subdir


@pytest.fixture
def world(tmp_path: Path) -> World:
    out = World(
        state=tmp_path / "state",
        trees=tmp_path / "trees",
        bars_dir=tmp_path / "projection",
        execution=tmp_path / "execution.yaml",
        config=tmp_path / "tos_account_risk.yaml",
    )
    out.state.mkdir(parents=True)
    out.trees.mkdir(parents=True)
    write_execution(out)
    return out


def write_execution(
    world: World, *, commission: str = "0.0", tax: str | None = "0.0"
) -> None:
    """합성 ``execution.yaml``. ``tax=None`` 이면 비용 가정 블록이 아예 없다(미설정)."""
    text = EXECUTION_YAML.format(commission=commission)
    if tax is not None:
        text += COST_ASSUMPTIONS_YAML.format(tax=tax)
    world.execution.write_text(text, encoding="utf-8")


def write_tenant_tree(
    world: World,
    *,
    tenant: str = TENANT,
    symbol: str | None = SYMBOL,
    market: str = "stock",
    env_key: str = STOCK_KEY,
    direction: str = "LONG",
) -> Path:
    """트리 하나 — ``write_tree`` 가 쓴 선언에 계좌 env 키만 더한다."""
    tree = write_tree(
        world.trees,
        TreeSpec(
            tree_id=tenant,
            market=market,
            symbol=symbol,
            environment="MOCK_VTS" if market == "stock" else "SYNTHETIC",
            direction=direction,
        ),
    )
    manifest = tree / "RENDER.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + f'account:\n  env_key: "{env_key}"\n',
        encoding="utf-8",
    )
    return tree


def write_account_config(world: World, **overrides: Any) -> Path:
    """``config/tos_account_risk.yaml`` 모양의 합성 문서 하나."""
    account: dict[str, Any] = {
        "account_env_key": STOCK_KEY,
        "tenants": [TENANT],
        "pnl_basis": arf.REALIZED,
        "base_capital_krw": 10_000_000,
        "daily_loss_limit_pct": 10,
        "max_drawdown_pct": 10,
        "consecutive_loss_limit": 3,
        "liquidation_deadline": "15:30",
        "max_holding_trading_days": 5,
    }
    account.update(overrides)
    world.config.write_text(
        yaml.safe_dump(
            {
                "schema": arc.SCHEMA,
                "effective_from": EFFECTIVE_FROM.isoformat(),
                "mark_max_age_s": 120,
                "accounts": {ALIAS: account},
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    return world.config


def leaf_path(world: World, *, tenant: str, instrument: str, tag: str | None) -> Path:
    """잎 자리 — ``tag`` 가 있으면 보관된 세대다(``<종목>.<꼬리표>``)."""
    parent = world.state / f"{tenant}-data"
    if tag is None:
        return parent / instrument
    return parent / "archive" / f"{instrument}.{tag}"


def write_tenant_leaf(
    world: World,
    bars: list[Bar],
    *,
    tenant: str = TENANT,
    instrument: str = SYMBOL,
    tag: str | None = None,
) -> Path:
    return write_leaf(
        leaf_path(world, tenant=tenant, instrument=instrument, tag=tag),
        instrument,
        bars,
    )


def write_marks(
    world: World,
    *,
    day: str,
    bars: list[Bar],
    prices: dict[str, int],
    instrument: str = SYMBOL,
    label: str = "synthetic",
) -> Path:
    """그 날의 내보낸 봉 문서 — 종가는 ``prices`` 에 적은 분만 실린다."""
    return write_bars_document(
        world.bars_dir,
        f"{label}-{day}",
        instrument,
        [bar for bar in bars if bar.day == day],
        {},
        prices,
    )


def write_decision_marks(
    world: World,
    *,
    day: str,
    entries: list[tuple[str, str | None, int | None]],
    instrument: str = FUTURES_INSTRUMENT,
    label: str = "long",
) -> Path:
    """결정 종류까지 적은 봉 문서 — 가상 손익(``hypothetical_pnl``)이 읽는 모양.

    ``write_bars_document`` 는 ``decision_kind`` · ``counted`` · ``time_kst`` 를 적지
    않는다(일지는 그 키를 쓰지 않는다). 가상 손익은 그 셋으로 진입·청산을 가르므로
    여기서만 그 모양을 쓴다.
    """
    path = world.bars_dir / export_bars.BARS_SUBDIR / f"{label}-{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "session": f"{label}-{day}",
                "bars": [
                    {
                        "raw_event_id": f"{instrument}:1m:{day}T{minute}00+0900",
                        "decision_kind": kind,
                        "decision_rule_id": None,
                        "counted": True,
                        "time_kst": f"{minute[:2]}:{minute[2:]}",
                        "fields": (
                            {} if price is None else {PRICE_FIELD: price * PRICE_SCALE}
                        ),
                    }
                    for minute, kind, price in entries
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def write_end_check(
    session: Path, outcome: str, holding_qty: int | None = None
) -> None:
    (session / dr.END_CHECK_FILE).write_text(
        json.dumps(
            {
                "schema": dr.END_CHECK_SCHEMA,
                "outcome": outcome,
                "holding_qty": holding_qty,
                "open_order_count": 0,
            }
        ),
        encoding="utf-8",
    )


def board_config(world: World) -> sb.BoardConfig:
    config = sb.load_config()
    return sb.BoardConfig(**{**config.__dict__, "state_dir": world.state})


def facts(
    world: World,
    *,
    evaluated_at: dt.datetime = EVALUATED,
    cfg: sb.BoardConfig | None = None,
    records: tuple[ar.OperatorRecord, ...] = (),
    day_closed: bool = False,
    config_path: Path | None = None,
) -> ar.AccountFacts:
    return arf.collect_account(
        ALIAS,
        evaluated_at=evaluated_at,
        state_dir=world.state,
        config_dir=world.trees,
        bars_dir=world.bars_dir,
        cfg=cfg,
        config_path=world.config if config_path is None else config_path,
        records=records,
        day_closed=day_closed,
        execution_config=world.execution,
    )


# --------------------------------------------------------------------------- #
# 기준 장면 — 12-08 은 거래 없이 봉만, 12-09 에 왕복 하나
# --------------------------------------------------------------------------- #

QUIET_BARS = [Bar(D8, "0900"), Bar(D8, "1500")]
ROUND_TRIP_BARS = [
    Bar(D9, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
    Bar(D9, "1000", send=("a-sell", "SELL", EXIT_KRW), ack="2", fill_krw=EXIT_KRW),
]


def round_trip_world(world: World, *, exit_krw: int = EXIT_KRW, **config: Any) -> World:
    """기준 장면 하나 — 트리 · 잎 · 두 날의 봉 문서 · 설정."""
    bars = QUIET_BARS + [
        Bar(D9, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D9, "1000", send=("a-sell", "SELL", exit_krw), ack="2", fill_krw=exit_krw),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"0900": ENTRY_KRW, "1000": exit_krw})
    write_account_config(world, **config)
    return world


def test_a_single_tenant_round_trip_is_one_closed_trade_on_the_bar_path(
    world: World,
) -> None:
    """닫힌 거래 하나 · 봉마다의 누적 실현과 미실현 — 손으로 센 값 그대로."""
    found = facts(round_trip_world(world))

    assert found.closed_trades == (
        ar.ClosedTrade(
            trading_date=DAY9,
            bar_time=dt.time(10, 0),
            pnl_after_costs=Decimal(EXIT_KRW - ENTRY_KRW),
        ),
    )
    assert found.bars == (
        ar.BarPoint(DAY8, dt.time(9, 0), Decimal(0), Decimal(0)),
        ar.BarPoint(DAY8, dt.time(15, 0), Decimal(0), Decimal(0)),
        ar.BarPoint(DAY9, dt.time(9, 0), Decimal(0), Decimal(0)),
        ar.BarPoint(DAY9, dt.time(10, 0), Decimal(1_000), Decimal(0)),
    )
    assert found.unrealized_at_day_start == Decimal(0)
    assert found.open_lots == ()
    assert found.incompleteness == ()
    assert found.holidays == frozenset({dt.date(2026, 12, 25)})
    assert found.deadline_shift_s == 0


def test_the_round_trip_verdict_is_open_allowed(world: World) -> None:
    """collect → verdict 왕복: 한도 안이고 모든 값을 읽었다."""
    verdict = ar.verdict(facts(round_trip_world(world)))

    assert verdict.state == ar.OPEN_ALLOWED
    assert verdict.incompleteness_reasons == ()
    assert verdict.numbers.daily_loss_path_max == Decimal(0)
    assert verdict.numbers.peak == Decimal(1_000)


def test_a_losing_round_trip_denies_new_risk(world: World) -> None:
    """연속 손실 한도 1 에 손실 거래 하나 — 거부이고, 사유에 측정값이 실린다."""
    verdict = ar.verdict(
        facts(round_trip_world(world, exit_krw=LOSS_KRW, consecutive_loss_limit=1))
    )

    assert verdict.state == ar.NEW_RISK_DENIED
    assert [reason.code for reason in verdict.limit_reasons] == [
        ar.CONSECUTIVE_LOSS_LIMIT
    ]
    assert verdict.numbers.daily_loss_path_max == Decimal(1_000)
    assert verdict.exit_allowed is True


def test_an_unreadable_leaf_is_unknown_not_a_missing_tenant(world: World) -> None:
    """읽지 못한 잎은 조용히 빠지지 않는다 — 사유가 붙고 그 계좌는 UNKNOWN 이다."""
    round_trip_world(world)
    (world.state / f"{TENANT}-data" / "000009").mkdir(parents=True)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    codes = [reason.code for reason in verdict.incompleteness_reasons]
    assert arf.LEAF_UNREADABLE in codes
    assert "000009" in "".join(
        reason.detail for reason in verdict.incompleteness_reasons
    )


def test_an_archived_leaf_closes_a_lot_the_live_leaf_sells(world: World) -> None:
    """보관된 잎에서 산 lot 을 살아 있는 잎의 매도가 닫는다(설계 §4.2)."""
    archived = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW)
    ]
    live = [
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1000", send=("b-sell", "SELL", EXIT_KRW), ack="2", fill_krw=EXIT_KRW),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, archived, tag="r1")
    write_tenant_leaf(world, live)
    write_marks(
        world,
        day=D8,
        bars=archived + live,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(world, day=D9, bars=live, prices={"0900": ENTRY_KRW, "1000": EXIT_KRW})
    write_account_config(world)

    found = facts(world)

    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(1_000)),
    )
    assert found.open_lots == ()
    assert found.incompleteness == ()


def test_a_close_in_one_tenant_closes_a_lot_opened_in_another(world: World) -> None:
    """같은 종목을 두 tenant 가 다루면 FIFO 는 tenant 를 넘어 맞춘다(설계 §4.2 canary)."""
    bought = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW)
    ]
    sold = [
        Bar(D8, "1500"),
        Bar(D9, "1000", send=("b-sell", "SELL", EXIT_KRW), ack="2", fill_krw=EXIT_KRW),
    ]
    write_tenant_tree(world)
    write_tenant_tree(world, tenant=CANARY_TENANT)
    write_tenant_leaf(world, bought)
    write_tenant_leaf(world, sold, tenant=CANARY_TENANT)
    write_marks(
        world, day=D8, bars=bought + sold, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW}
    )
    write_marks(world, day=D9, bars=sold, prices={"1000": EXIT_KRW})
    write_account_config(world, tenants=[TENANT, CANARY_TENANT])

    found = facts(world)

    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(1_000)),
    )
    assert found.open_lots == ()
    assert ar.verdict(found).state == ar.OPEN_ALLOWED


def test_two_lots_closed_by_one_sell_are_one_trade(world: World) -> None:
    """거래 하나 = 청산 주문 하나 — ``perf`` 가 왕복 둘로 세는 매도가 거래 하나다(§9-5)."""
    bars = QUIET_BARS + [
        Bar(D9, "0900", send=("a-1", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(
            D9,
            "0930",
            send=("a-2", "BUY", ENTRY_KRW + 500),
            ack="2",
            fill_krw=ENTRY_KRW + 500,
        ),
        Bar(
            D9,
            "1000",
            send=("a-3", "SELL", EXIT_KRW),
            ack="3",
            fill_krw=EXIT_KRW,
            qty=2,
        ),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(
        world,
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "0930": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_account_config(world)

    found = facts(world)

    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(1_500)),
    )


def test_the_closing_orders_costs_are_subtracted(world: World) -> None:
    """비용은 그 청산이 닫은 조각의 매수·매도 금액에 걸린다(``costs.round_trip_costs``)."""
    write_execution(world, commission="0.001", tax="0.002")
    found = facts(round_trip_world(world))

    # 수수료 (100,000 + 101,000) × 0.001 = 201 · 거래세 101,000 × 0.002 = 202
    assert found.closed_trades[0].pnl_after_costs == Decimal(1_000 - 201 - 202)


def test_a_close_whose_cost_rate_is_unset_counts_zero_and_is_not_a_trade(
    world: World,
) -> None:
    """손익을 모르는 청산은 누적에 0 · 닫힌 거래 목록에 없음 · 그 날에 표지(지시 §4-1)."""
    write_execution(world, tax=None)
    found = facts(round_trip_world(world))

    assert found.closed_trades == ()
    assert found.bars[-1].cumulative_realized == Decimal(0)
    reasons = {(flag.reason, flag.trading_date) for flag in found.incompleteness}
    assert (ar.PNL_UNKNOWN_DAY, DAY9) in reasons
    assert (arf.COST_RATE_UNSET, None) in reasons
    assert ar.verdict(found).state == ar.UNKNOWN


def test_a_partial_fill_in_a_live_leaf_is_unknown(world: World) -> None:
    """살아 있는 잎의 결과가 정해지지 않은 전송 — 원장은 평탄인데 브로커는 체결했을 수 있다."""
    bars = QUIET_BARS + [
        Bar(
            D9,
            "0900",
            send=("a-buy", "BUY", ENTRY_KRW),
            ack="1",
            qty=2,
            partial_qty="1",
        )
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"0900": ENTRY_KRW})
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    assert arf.LIVE_LEAF_UNRESOLVED in [
        reason.code for reason in verdict.incompleteness_reasons
    ]


def test_the_same_unresolved_send_in_an_archived_leaf_is_acknowledgeable(
    world: World,
) -> None:
    """보관된 잎의 미해결만 ``PAST_DAY_ACK`` 가 지울 수 있는 사유다(지시 §4-1)."""
    archived = [
        Bar(
            D8,
            "0900",
            send=("a-buy", "BUY", ENTRY_KRW),
            ack="1",
            qty=2,
            partial_qty="1",
        )
    ]
    live = [Bar(D8, "1500"), Bar(D9, "0900")]
    write_tenant_tree(world)
    write_tenant_leaf(world, archived, tag="r1")
    write_tenant_leaf(world, live)
    write_marks(
        world,
        day=D8,
        bars=archived + live,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(world, day=D9, bars=live, prices={"0900": ENTRY_KRW})
    write_account_config(world)

    found = facts(world)

    assert ar.ARCHIVED_LEAF_UNRESOLVED in {flag.reason for flag in found.incompleteness}
    assert ar.ARCHIVED_LEAF_UNRESOLVED in ar.ACKNOWLEDGEABLE_REASONS
    assert arf.LIVE_LEAF_UNRESOLVED not in ar.ACKNOWLEDGEABLE_REASONS


def held_world(world: World, *, today_prices: dict[str, int] | None = None) -> World:
    """12-08 에 산 lot 을 아직 들고 있는 장면 — 오늘의 종가를 시험이 고른다."""
    bars = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D8, "1000"),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        day=D9,
        bars=bars,
        prices=(
            {"0900": ENTRY_KRW, "1359": ENTRY_KRW}
            if today_prices is None
            else today_prices
        ),
    )
    write_account_config(world)
    return world


def test_a_held_lot_is_marked_to_every_closed_bar(world: World) -> None:
    """미결 lot 은 봉마다 그 봉 종가로 평가된다 — 진입일과 수량이 함께 나온다."""
    found = facts(held_world(world, today_prices={"0900": ENTRY_KRW, "1359": 100_500}))

    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY8, quantity=1),
    )
    assert found.bars[-1] == ar.BarPoint(
        DAY9, dt.time(13, 59), Decimal(0), Decimal(500)
    )
    assert ar.verdict(found).state == ar.OPEN_ALLOWED


def test_a_bar_without_a_price_today_is_unknown(world: World) -> None:
    """든 종목의 오늘 봉에 종가가 없으면 미실현을 낼 수 없다 — 그 계좌는 UNKNOWN 이다."""
    verdict = ar.verdict(facts(held_world(world, today_prices={"0900": ENTRY_KRW})))

    assert verdict.state == ar.UNKNOWN
    assert ar.UNREALIZED_ABSENT in [
        reason.code for reason in verdict.incompleteness_reasons
    ]


def test_a_bar_without_a_price_on_a_past_day_is_a_gap_not_a_refusal(
    world: World,
) -> None:
    """지난 날의 빈 미실현은 측정 공백이다 — 판정을 막지 않는다(설계 §4.2 마지막 줄)."""
    bars = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D8, "1000"),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    # 12-08 10:00 봉은 문서에 있는데 종가가 없다.
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"0900": ENTRY_KRW, "1359": ENTRY_KRW})
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.OPEN_ALLOWED
    assert [gap.trading_date for gap in verdict.numbers.measurement_gaps] == [DAY8]


def test_a_stale_mark_while_holding_is_unknown(world: World) -> None:
    """포지션을 든 채 마지막 봉이 ``mark_max_age_s`` 보다 낡았다(지시 §3)."""
    bars = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"0900": ENTRY_KRW})
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    stale = [
        reason
        for reason in verdict.incompleteness_reasons
        if reason.code == ar.MARK_STALE
    ]
    assert TENANT in stale[0].detail


def test_an_open_lot_with_no_bar_today_is_not_open_allowed(world: World) -> None:
    """오늘 봉이 아예 없는 날 든 포지션은 허용으로 나오지 않는다 — 공백도 함께 보인다."""
    bars = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D8, "1500"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_account_config(world)

    found = facts(world)
    verdict = ar.verdict(found)

    assert verdict.state == ar.UNKNOWN
    assert DAY9 in {gap.trading_date for gap in found.measurement_gaps}


def test_a_completed_session_without_an_end_check_is_unknown(world: World) -> None:
    """마지막으로 끝난 주식 세션에 종료 점검 기록이 없다 — 없는 기록은 일치가 아니다(§9-7)."""
    round_trip_world(world)
    world.sessions.mkdir(parents=True)
    write_session(
        world.sessions,
        label="stock-r1",
        day=D8,
        spec=TreeSpec(
            tree_id=TENANT, market="stock", symbol=SYMBOL, environment="MOCK_VTS"
        ),
        leaf=leaf_path(world, tenant=TENANT, instrument=SYMBOL, tag=None),
        outcome="ended",
    )

    verdict = ar.verdict(facts(world, cfg=board_config(world)))

    assert verdict.state == ar.UNKNOWN
    assert ar.SESSION_END_CHECK_MISSING in [
        reason.code for reason in verdict.incompleteness_reasons
    ]


def test_an_end_check_that_agrees_with_the_ledger_raises_nothing(world: World) -> None:
    """기록이 «평탄» 이고 원장도 평탄이면 사유가 붙지 않는다."""
    round_trip_world(world)
    world.sessions.mkdir(parents=True)
    session = write_session(
        world.sessions,
        label="stock-r1",
        day=D8,
        spec=TreeSpec(
            tree_id=TENANT, market="stock", symbol=SYMBOL, environment="MOCK_VTS"
        ),
        leaf=leaf_path(world, tenant=TENANT, instrument=SYMBOL, tag=None),
        outcome="ended",
    )
    write_end_check(session, dr.END_CHECK_FLAT, holding_qty=0)

    assert ar.verdict(facts(world, cfg=board_config(world))).state == ar.OPEN_ALLOWED


def test_nothing_after_the_evaluated_moment_is_read(
    world: World, tmp_path: Path
) -> None:
    """뒤에 체결과 봉이 더 쌓여도 같은 판정 시각의 사실 묶음은 그대로다(LookaheadGuard)."""
    base = facts(round_trip_world(world))

    later = World(
        state=tmp_path / "later-state",
        trees=tmp_path / "later-trees",
        bars_dir=tmp_path / "later-projection",
        execution=tmp_path / "later-execution.yaml",
        config=tmp_path / "later-config.yaml",
    )
    later.state.mkdir(parents=True)
    later.trees.mkdir(parents=True)
    write_execution(later)
    bars = (
        QUIET_BARS
        + ROUND_TRIP_BARS
        + [
            # 판정 시각 뒤의 매수와 봉 — 읽으면 미결 lot 과 봉이 하나씩 늘어난다.
            Bar(
                D9,
                "1500",
                send=("a-late", "BUY", ENTRY_KRW),
                ack="9",
                fill_krw=ENTRY_KRW,
            )
        ]
    )
    write_tenant_tree(later)
    write_tenant_leaf(later, bars)
    write_marks(later, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(
        later,
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW, "1500": ENTRY_KRW},
    )
    write_account_config(later)

    found = arf.collect_account(
        ALIAS,
        evaluated_at=EVALUATED,
        state_dir=later.state,
        config_dir=later.trees,
        bars_dir=later.bars_dir,
        config_path=later.config,
        execution_config=later.execution,
    )

    assert found.closed_trades == base.closed_trades
    assert found.bars == base.bars
    assert found.open_lots == base.open_lots == ()
    assert found.incompleteness == base.incompleteness == ()


def test_data_before_the_effective_date_only_seeds_open_lots(world: World) -> None:
    """시작일 앞의 왕복은 세지 않고, 그 앞에 산 lot 은 보유로 남는다(§9-4)."""
    bars = [
        Bar(D4, "0900", send=("p-1", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D4, "1000", send=("p-2", "BUY", ENTRY_KRW), ack="2", fill_krw=ENTRY_KRW),
        Bar(D4, "1100", send=("p-3", "SELL", LOSS_KRW), ack="3", fill_krw=LOSS_KRW),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(world, day=D4, bars=bars, prices={"0900": ENTRY_KRW})
    write_marks(world, day=D8, bars=bars, prices={"1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"0900": ENTRY_KRW, "1359": ENTRY_KRW})
    write_account_config(world)

    found = facts(world)

    assert found.closed_trades == ()
    assert {bar.trading_date for bar in found.bars} == {DAY8, DAY9}
    assert found.open_lots == (
        ar.OpenLot(
            instrument=SYMBOL, entry_trading_date=dt.date(2026, 12, 4), quantity=1
        ),
    )


def test_the_facts_do_not_depend_on_the_tenant_order(world: World) -> None:
    """같은 입력은 같은 출력이다 — tenant 를 어느 순서로 읽어도 묶음이 같다."""
    bought = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW)
    ]
    sold = [
        Bar(D8, "1500"),
        Bar(D9, "1000", send=("b-sell", "SELL", EXIT_KRW), ack="2", fill_krw=EXIT_KRW),
    ]
    write_tenant_tree(world)
    write_tenant_tree(world, tenant=CANARY_TENANT)
    write_tenant_leaf(world, bought)
    write_tenant_leaf(world, sold, tenant=CANARY_TENANT)
    write_marks(
        world, day=D8, bars=bought + sold, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW}
    )
    write_marks(world, day=D9, bars=sold, prices={"1000": EXIT_KRW})
    write_account_config(world, tenants=[TENANT, CANARY_TENANT])
    load = arc.load(world.config, tenant_config_dir=world.trees)
    resolution = load.resolve(ALIAS)
    read = [
        arf.read_tenant(
            tenant,
            state_dir=world.state,
            evaluated_day=DAY9,
            tree_dir=world.trees / tenant,
            bars_dir=world.bars_dir,
            execution_config=world.execution,
        )
        for tenant in (TENANT, CANARY_TENANT)
    ]

    forward = arf.collect(
        ALIAS, resolution=resolution, evaluated_at=EVALUATED, tenants=read
    )
    backward = arf.collect(
        ALIAS, resolution=resolution, evaluated_at=EVALUATED, tenants=read[::-1]
    )

    assert forward == backward
    assert forward.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(1_000)),
    )


def test_a_sell_with_no_lot_to_close_is_unknown(world: World) -> None:
    """살 것을 본 적 없는 매도 — 원장이 그 포지션을 모른다는 뜻이다(``perf`` 의 짝 없는 매도)."""
    bars = QUIET_BARS + [
        Bar(D9, "1000", send=("a-sell", "SELL", EXIT_KRW), ack="1", fill_krw=EXIT_KRW)
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"1000": EXIT_KRW})
    write_account_config(world)

    found = facts(world)

    assert found.closed_trades == ()
    assert arf.UNMATCHED_SELL_FILL in {flag.reason for flag in found.incompleteness}
    assert ar.verdict(found).state == ar.UNKNOWN


def test_an_order_whose_decision_bar_is_unknown_is_unknown(world: World) -> None:
    """체결 행에는 시각이 없다 — 결정 기록을 잃으면 그 주문을 시간 위에 세울 수 없다.

    봉 시각을 모르는 오늘의 청산은 측정 경로에서 빠지고 그 포지션은 보유로 남는다
    (:data:`arf.DECISION_BAR_UNKNOWN` 의 보수적 읽기).
    """
    round_trip_world(world)
    (
        leaf_path(world, tenant=TENANT, instrument=SYMBOL, tag=None)
        / "marketfeed.sqlite3"
    ).unlink()

    found = facts(world)
    verdict = ar.verdict(found)

    assert found.closed_trades == ()
    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY9, quantity=1),
    )
    assert verdict.state == ar.UNKNOWN
    assert arf.DECISION_BAR_UNKNOWN in [
        reason.code for reason in verdict.incompleteness_reasons
    ]


def test_tenants_that_declare_different_calendars_are_flagged(world: World) -> None:
    """한 계좌의 두 tenant 가 다른 달력을 선언하면 휴장일은 교집합이고 사유가 붙는다."""
    bars = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_tree(world)
    other = write_tenant_tree(world, tenant=CANARY_TENANT)
    (other / dr.CALENDAR_FILE).write_text(
        'calendar_version: "synthetic-2"\n'
        'holidays:\n  - "2026-12-25"\n  - "2026-12-31"\n'
        "session_overrides: {}\n",
        encoding="utf-8",
    )
    write_tenant_leaf(world, bars)
    write_tenant_leaf(world, [Bar(D9, "0900")], tenant=CANARY_TENANT)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"0900": ENTRY_KRW, "1000": EXIT_KRW})
    write_account_config(world, tenants=[TENANT, CANARY_TENANT])

    found = facts(world)

    assert found.holidays == frozenset({dt.date(2026, 12, 25)})
    assert arf.CALENDAR_DISAGREES in {flag.reason for flag in found.incompleteness}
    assert ar.verdict(found).state == ar.UNKNOWN


def test_the_operator_records_pass_through(world: World) -> None:
    """운영자 기록은 A4 가 파싱한 그대로 지나간다 — 이 모듈은 기록 파일을 읽지 않는다."""
    release = ar.MddRelease(
        account_alias=ALIAS,
        trading_date=DAY8,
        reason="합성",
        written_at="2026-12-08T16:00:00+09:00",
        cumulative_realized_krw=Decimal(0),
        unrealized_krw=Decimal(0),
        previous_peak_krw=Decimal(0),
        reseed_peak_krw=Decimal(0),
    )

    found = facts(round_trip_world(world), records=(release,))

    assert found.records == (release,)
    assert ar.verdict(found).numbers.mdd_release_count == 1


def test_a_config_that_cannot_be_read_makes_the_account_unknown(world: World) -> None:
    """설정을 읽지 못하면 사실을 모으지 않고 A1 의 UNKNOWN 을 그대로 낸다(설계 §4.1)."""
    round_trip_world(world)

    found = facts(world, config_path=world.config.parent / "missing.yaml")
    verdict = ar.verdict(found)

    assert found.bars == () and found.closed_trades == ()
    assert verdict.state == ar.UNKNOWN
    assert [reason.code for reason in verdict.incompleteness_reasons] == [
        ar.CONFIG_UNREADABLE
    ]


def test_a_hypothetical_futures_account_counts_the_simulated_round_trip(
    world: World,
) -> None:
    """선물 계좌는 가상 손익으로 같은 규칙을 계산하고 ``HYPOTHETICAL`` 로 표시한다."""
    bars = [
        Bar(D8, "0900"),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1000"),
    ]
    write_tenant_tree(
        world,
        tenant=FUTURES_TENANT,
        symbol=None,
        market="futures",
        env_key=FUTURES_KEY,
    )
    write_tenant_leaf(world, bars, tenant=FUTURES_TENANT, instrument=FUTURES_INSTRUMENT)
    write_decision_marks(
        world, day=D8, entries=[("0900", None, 400), ("1500", None, 400)]
    )
    write_decision_marks(
        world,
        day=D9,
        entries=[
            ("0900", hypothetical_pnl.ENTRY_KIND, 400),
            ("1000", sorted(hypothetical_pnl.EXIT_KINDS)[0], 401),
        ],
    )
    write_account_config(
        world,
        account_env_key=FUTURES_KEY,
        tenants=[FUTURES_TENANT],
        pnl_basis=arf.HYPOTHETICAL,
    )

    found = facts(world)
    verdict = ar.verdict(found)

    # 1 포인트 × 50,000원/포인트, 비용률 0.
    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(50_000)),
    )
    assert verdict.pnl_basis == arf.HYPOTHETICAL
    assert verdict.state == ar.OPEN_ALLOWED


def test_a_dated_session_override_shifts_the_liquidation_deadline(world: World) -> None:
    """세션 시각이 밀리는 날에는 청산 마감도 같은 만큼 민다(설계 §4.5 · §9-6)."""
    tree = write_tenant_tree(world)
    (tree / dr.CALENDAR_FILE).write_text(
        'calendar_version: "synthetic-1"\n'
        'holidays:\n  - "2026-12-25"\n'
        "sessions:\n"
        "  regular:\n"
        '    - {phase: "CONTINUOUS", start: "09:00", end: "15:20", crosses_midnight: false}\n'
        "session_overrides:\n"
        "  2026-12-09:\n"
        '    reason: "합성 — 한 시간 늦게 연다"\n'
        "    sessions:\n"
        "      regular:\n"
        '        - {phase: "CONTINUOUS", start: "10:00", end: "16:20", crosses_midnight: false}\n',
        encoding="utf-8",
    )
    bars = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_leaf(world, bars)
    write_marks(world, day=D8, bars=bars, prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW})
    write_marks(world, day=D9, bars=bars, prices={"0900": ENTRY_KRW, "1000": EXIT_KRW})
    write_account_config(world)

    found = facts(world)

    assert found.deadline_shift_s == 3_600
    assert ar.verdict(found).state == ar.OPEN_ALLOWED
