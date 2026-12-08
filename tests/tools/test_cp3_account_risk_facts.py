"""``tools/tos_cp3/account_risk_facts.py`` — 계좌 하나의 사실 수집(A3).

설계 ``docs/plans/2026-12-05-tos-account-risk-design.md`` §4.2 · §4.5, 작업 지시
``docs/plans/2026-12-05-tos-r2-3-briefs.md`` §3 · §4 · §5, 그리고 PR #1329 1차 리뷰의
네 HIGH · 세 MEDIUM 재현 장면.

입력은 전부 **합성**이다 — tmp_path 에 손으로 쓴 잎(세 저장소) · 세션 로그 · 내보낸 봉
문서 · 지어낸 트리 선언 · 합성 비용 설정이다. 잎 · 트리 · 세션 · 봉 문서를 쓰는 것은
:mod:`tests.tools.test_cp3_day_report` 의 builder 를 그대로 쓴다(한 저장소 모양을 두
벌로 두지 않는다). 종목 코드 · 가격 · 수량은 실제 시세와 무관한 둥근 값이고, 실 상태
디렉터리는 읽지 않는다.

봉 문서는 **세션 이름으로만** 그 tenant 것이 된다(:func:`write_day`) — 세션 없이 문서만
두는 모양은 실제 저장소에 없다.

재현(지시 §5): ``PYTHONPATH=.:tos/src:tos/runtime/src python -m pytest
tests/tools/test_cp3_account_risk_facts.py -q``
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, replace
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
    append_decision,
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
OTHER_SYMBOL = "000002"
TENANT = f"cp3-setup-d-stock-{SYMBOL}"
CANARY_TENANT = f"cp3-setup-d-stock-{OTHER_SYMBOL}"
FUTURES_TENANT = "cp3-setup-d-long"
SHORT_TENANT = "cp3-setup-d-short"
FUTURES_INSTRUMENT = "A00001"

STOCK_KEY = "SYNTHETIC_STOCK_ACCOUNT_NO"
FUTURES_KEY = "SYNTHETIC_FUTURES_ACCOUNT_NO"
ALIAS = "stock-mock"

SESSION = "stock-r1"
RESTART_SESSION = "stock-r2"
CANARY_SESSION = "stock-c1"
LONG_SESSION = "long"
SHORT_SESSION = "short"

EFFECTIVE_FROM = dt.date(2026, 12, 7)
D4, D7, D8, D9 = "20261204", "20261207", "20261208", "20261209"
DAY4, DAY7, DAY8, DAY9 = (
    dt.date(2026, 12, 4),
    dt.date(2026, 12, 7),
    dt.date(2026, 12, 8),
    dt.date(2026, 12, 9),
)
#: 12-09 14:00 KST — 10:00 봉은 닫혔고 13:59 봉은 방금 닫혔다(마감 14:00:00).
#: 그 날의 세션은 15:50 에 끝나므로 **아직 끝나지 않았다**.
EVALUATED = dt.datetime(2026, 12, 9, 14, 0)

ENTRY_KRW = 100_000
EXIT_KRW = 101_000
LOSS_KRW = 99_000

#: 종료 점검 기록 — 평탄(보유 0) · 안 평탄(보유 n) · 기록 없음.
FLAT = (dr.END_CHECK_FLAT, 0)
NO_RECORD: tuple[str, int | None] | None = None


def HOLDING(quantity: int = 1) -> tuple[str, int | None]:
    return (dr.END_CHECK_NOT_FLAT, quantity)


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
    symbol_prefix: "{prefix}"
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
    (out.bars_dir / export_bars.BARS_SUBDIR).mkdir(parents=True)
    out.sessions.mkdir(parents=True)
    write_execution(out)
    return out


def write_execution(
    world: World,
    *,
    commission: str = "0.0",
    tax: str | None = "0.0",
    prefix: str = "0000",
) -> None:
    """합성 ``execution.yaml``. ``tax=None`` 이면 비용 가정 블록이 아예 없다(미설정)."""
    text = EXECUTION_YAML.format(commission=commission, prefix=prefix)
    if tax is not None:
        text += COST_ASSUMPTIONS_YAML.format(tax=tax)
    world.execution.write_text(text, encoding="utf-8")


def spec_of(
    tenant: str = TENANT,
    *,
    symbol: str | None = SYMBOL,
    market: str = "stock",
    direction: str = "LONG",
) -> TreeSpec:
    return TreeSpec(
        tree_id=tenant,
        market=market,
        symbol=symbol,
        environment="MOCK_VTS" if market == "stock" else "SYNTHETIC",
        direction=direction,
    )


def write_tenant_tree(
    world: World, *, spec: TreeSpec | None = None, env_key: str = STOCK_KEY
) -> Path:
    """트리 하나 — ``write_tree`` 가 쓴 선언에 계좌 env 키만 더한다."""
    tree = write_tree(world.trees, spec or spec_of())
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
    document: dict[str, Any] = {
        "schema": arc.SCHEMA,
        "effective_from": EFFECTIVE_FROM.isoformat(),
        "mark_max_age_s": 120,
        "accounts": {ALIAS: account},
    }
    document.update(overrides.pop("document", {}))
    world.config.write_text(
        yaml.safe_dump(document, allow_unicode=True), encoding="utf-8"
    )
    return world.config


def write_config_document(world: World, **document: Any) -> Path:
    """문서 수준 값(``effective_from`` · ``mark_max_age_s``)을 바꿔 다시 쓴다."""
    raw = yaml.safe_load(world.config.read_text(encoding="utf-8"))
    raw.update(document)
    world.config.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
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


def write_day(
    world: World,
    *,
    day: str,
    label: str = SESSION,
    spec: TreeSpec | None = None,
    tag: str | None = None,
    end_check: tuple[str, int | None] | None = FLAT,
) -> str:
    """그 날 끝난 세션 하나 — 이름을 돌려준다(그 세션이 내보낸 봉 문서의 이름이다).

    실제 저장소에서 봉 문서는 세션이 낸다. 그래서 시험도 세션을 먼저 만든다 — 그러지
    않으면 리더가 그 문서를 남의 것으로 보고 읽지 않는다(1차 리뷰 HIGH-2).
    """
    resolved = spec or spec_of()
    session = write_session(
        world.sessions,
        label=label,
        day=day,
        spec=resolved,
        leaf=leaf_path(
            world,
            tenant=resolved.tree_id,
            instrument=resolved.symbol or FUTURES_INSTRUMENT,
            tag=tag,
        ),
        outcome="ended",
    )
    if end_check is not None:
        write_end_check(session, end_check[0], end_check[1])
    return session.name


def write_marks(
    world: World,
    *,
    session: str,
    day: str,
    bars: list[Bar],
    prices: dict[str, int],
    instrument: str = SYMBOL,
) -> Path:
    """그 세션이 내보낸 봉 문서 — 종가는 ``prices`` 에 적은 분만 실린다."""
    return write_bars_document(
        world.bars_dir,
        session,
        instrument,
        [bar for bar in bars if bar.day == day],
        {},
        prices,
    )


def write_decision_marks(
    world: World,
    *,
    session: str,
    day: str,
    entries: list[tuple[str, str | None, int | None]],
    instrument: str = FUTURES_INSTRUMENT,
) -> Path:
    """결정 종류까지 적은 봉 문서 — 가상 손익(``hypothetical_pnl``)이 읽는 모양.

    ``write_bars_document`` 는 ``decision_kind`` · ``counted`` · ``time_kst`` 를 적지
    않는다(일지는 그 키를 쓰지 않는다). 가상 손익은 그 셋으로 진입·청산을 가르므로
    여기서만 그 모양을 쓴다.
    """
    path = export_bars.document_path(world.bars_dir, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "session": session,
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
    state_dir: Path | None = None,
    bars_dir: Path | None = None,
) -> ar.AccountFacts:
    return arf.collect_account(
        ALIAS,
        evaluated_at=evaluated_at,
        state_dir=world.state if state_dir is None else state_dir,
        config_dir=world.trees,
        bars_dir=world.bars_dir if bars_dir is None else bars_dir,
        cfg=cfg,
        config_path=world.config if config_path is None else config_path,
        records=records,
        day_closed=day_closed,
        execution_config=world.execution,
    )


def codes(verdict: ar.AccountVerdict) -> list[str]:
    return [reason.code for reason in verdict.incompleteness_reasons]


def reasons(found: ar.AccountFacts) -> set[tuple[str, dt.date | None]]:
    return {(flag.reason, flag.trading_date) for flag in found.incompleteness}


# --------------------------------------------------------------------------- #
# 기준 장면 — 12-08 은 거래 없이 봉만, 12-09 에 왕복 하나
# --------------------------------------------------------------------------- #

QUIET_BARS = [Bar(D8, "0900"), Bar(D8, "1500")]
ROUND_TRIP_BARS = [
    Bar(D9, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
    Bar(D9, "1000", send=("a-sell", "SELL", EXIT_KRW), ack="2", fill_krw=EXIT_KRW),
]


def round_trip_world(world: World, *, exit_krw: int = EXIT_KRW, **config: Any) -> World:
    """기준 장면 하나 — 트리 · 잎 · 두 날의 세션과 봉 문서 · 설정."""
    bars = QUIET_BARS + [
        Bar(D9, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D9, "1000", send=("a-sell", "SELL", exit_krw), ack="2", fill_krw=exit_krw),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": exit_krw},
    )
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
    assert arf.LEAF_UNREADABLE in codes(verdict)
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
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=archived + live,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=live,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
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
    canary = spec_of(CANARY_TENANT, symbol=SYMBOL)
    write_tenant_tree(world)
    write_tenant_tree(world, spec=canary)
    write_tenant_leaf(world, bought)
    write_tenant_leaf(world, sold, tenant=CANARY_TENANT)
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bought,
        prices={"0900": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(
            world, day=D8, label=CANARY_SESSION, spec=canary, end_check=HOLDING()
        ),
        day=D8,
        bars=sold,
        prices={"1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9, label=CANARY_SESSION, spec=canary),
        day=D9,
        bars=sold,
        prices={"1000": EXIT_KRW},
    )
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
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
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
    assert (ar.PNL_UNKNOWN_DAY, DAY9) in reasons(found)
    assert (arf.COST_RATE_UNSET, None) in reasons(found)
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
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW},
    )
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    assert arf.LIVE_LEAF_UNRESOLVED in codes(verdict)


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
        session=write_day(world, day=D8),
        day=D8,
        bars=archived + live,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=live,
        prices={"0900": ENTRY_KRW},
    )
    write_account_config(world)

    found = facts(world)

    assert (ar.ARCHIVED_LEAF_UNRESOLVED, DAY8) in reasons(found)
    assert ar.ARCHIVED_LEAF_UNRESOLVED in ar.ACKNOWLEDGEABLE_REASONS
    assert arf.LIVE_LEAF_UNRESOLVED not in ar.ACKNOWLEDGEABLE_REASONS


def never_accepted_world(world: World, **retraction: Any) -> World:
    """불명이었다가 «브로커가 받지 않았다» 로 닫힌 전송 하나 — 체결은 없다.

    ``retraction`` 은 런타임 포지션 리더가 그 판정을 **거두는** 자리다
    (:func:`perf._never_sent_retraction` 가 보는 것과 같다).
    """
    fields: dict[str, Any] = {
        "send": ("a-never", "BUY", ENTRY_KRW),
        "ack": "1",
        # 주문번호 없이 돌아온 전송 — 재조회 판정이 근거로 삼은 그 결과다.
        "egress_kind": "UNKNOWN",
        "reconciled": "never_accepted",
        **retraction,
    }
    bars = QUIET_BARS + [Bar(D9, "0900", **fields)]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW},
    )
    write_account_config(world)
    return world


def test_a_never_accepted_send_that_stands_is_not_an_incompleteness(
    world: World,
) -> None:
    """설계 §4.2 의 «브로커 미접수로 닫힌 것은 뺀다» — 판정이 서 있으면 그대로 뺀다."""
    verdict = ar.verdict(facts(never_accepted_world(world)))

    assert arf.LIVE_LEAF_UNRESOLVED not in codes(verdict)
    assert verdict.state == ar.OPEN_ALLOWED


#: 런타임이 «브로커가 받지 않았다» 판정을 **거두는** 네 자리 — 뒤늦은 접수 · 늦은 후보
#: 행 · DUPLICATE 가 아닌 ``RESULT_UNMATCHED`` 행 · 관측된 부분 체결. ``perf`` 와 일지는
#: #1347 부터 이 넷을 미해결로 읽는다.
RETRACTING: dict[str, dict[str, Any]] = {
    "late_ack": {"egress_kind": "ACK"},
    "late_candidate": {"late_candidate": True},
    "unmatched_reopened": {"unmatched_disposition": "ORPHAN_NO_RESERVATION"},
    "partial_fill": {"qty": 2, "partial_qty": "1"},
}


@pytest.mark.parametrize("shape", sorted(RETRACTING))
def test_a_never_accepted_verdict_the_runtime_retracted_is_unknown(
    world: World, shape: str
) -> None:
    """거둬진 판정은 «닫힌 주문» 이 아니다 — 원장은 평탄인데 브로커는 체결했을 수 있다.

    설계 §4.2 가 빼라고 적은 것은 **서 있는** 미접수 판정이다. 런타임 자신이 그것을
    거둔 주문까지 빼면, `perf` 와 일지가 미해결로 읽는 수량을 계좌 위험만 «정해졌다»
    로 읽어 그 계좌가 `UNKNOWN` 으로 서지 않는다.
    """
    verdict = ar.verdict(facts(never_accepted_world(world, **RETRACTING[shape])))

    assert arf.LIVE_LEAF_UNRESOLVED in codes(verdict)
    assert verdict.state == ar.UNKNOWN
    # 1단계는 표시 전용이다 — 어느 상태에서도 청산을 막지 않는다(설계 §4.1).
    assert verdict.exit_allowed is True


def held_world(
    world: World,
    *,
    today_prices: dict[str, int] | None = None,
    today: bool = True,
) -> World:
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
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    if today:
        write_marks(
            world,
            session=write_day(world, day=D9),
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
    """든 종목의 오늘 봉에 종가가 없으면 미실현을 낼 수 없다 — 그 계좌는 UNKNOWN 이다.

    09:00 종가는 ``mark_max_age_s``(120초)보다 훨씬 낡아 13:59 봉으로 끌고 올 수 없다.
    """
    verdict = ar.verdict(facts(held_world(world, today_prices={"0900": ENTRY_KRW})))

    assert verdict.state == ar.UNKNOWN
    assert ar.UNREALIZED_ABSENT in codes(verdict)


def test_a_minute_without_a_price_carries_the_last_close_forward(world: World) -> None:
    """바로 앞 분의 종가는 끌고 온다 — 한 분 빠진 것으로 그 날이 막히지 않는다(지시 5c)."""
    bars = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D8, "1500"),
        Bar(D9, "1358"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        # 13:59 봉은 문서에 있는데 종가가 없다 — 13:58 의 100,500 을 끌고 온다.
        prices={"1358": 100_500},
    )
    write_account_config(world)

    found = facts(world)

    assert found.bars[-2:] == (
        ar.BarPoint(DAY9, dt.time(13, 58), Decimal(0), Decimal(500)),
        ar.BarPoint(DAY9, dt.time(13, 59), Decimal(0), Decimal(500)),
    )
    assert ar.verdict(found).state == ar.OPEN_ALLOWED


def test_a_bar_without_a_price_on_a_past_day_is_a_gap_not_a_refusal(
    world: World,
) -> None:
    """지난 날의 빈 미실현은 측정 공백이다 — 판정을 막지 않는다(설계 §4.2 마지막 줄)."""
    bars = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D8, "1130"),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    # 12-08 11:30 봉은 문서에 있는데 종가가 없고, 09:00 종가는 끌고 올 만큼 가깝지 않다.
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1359": ENTRY_KRW},
    )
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
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW},
    )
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
    found = facts(held_world(world, today=False))
    verdict = ar.verdict(found)

    assert verdict.state == ar.UNKNOWN
    assert DAY9 in {gap.trading_date for gap in found.measurement_gaps}


def test_a_completed_session_without_an_end_check_is_unknown(world: World) -> None:
    """마지막으로 끝난 주식 세션에 종료 점검 기록이 없다 — 없는 기록은 일치가 아니다(§9-7)."""
    bars = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=NO_RECORD),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    assert ar.SESSION_END_CHECK_MISSING in codes(verdict)


def test_an_end_check_that_agrees_with_the_ledger_raises_nothing(world: World) -> None:
    """기록이 «평탄» 이고 원장도 평탄이면 사유가 붙지 않는다."""
    assert ar.verdict(facts(round_trip_world(world))).state == ar.OPEN_ALLOWED


def test_a_session_that_ends_after_the_evaluated_moment_is_not_checked(
    world: World,
) -> None:
    """오늘 15:50 에 끝나는 세션은 14:00 판정에서 아직 끝나지 않았다 — 기록을 묻지 않는다."""
    bars = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9, end_check=NO_RECORD),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.OPEN_ALLOWED
    assert ar.SESSION_END_CHECK_MISSING not in codes(verdict)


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
    (later.bars_dir / export_bars.BARS_SUBDIR).mkdir(parents=True)
    later.sessions.mkdir(parents=True)
    write_execution(later)
    bars = (
        QUIET_BARS
        + ROUND_TRIP_BARS
        # 판정 시각 뒤의 체결과 봉. 읽으면 짝 없는 매도가 사유를 만들고(14:00 에는 닫을
        # lot 이 없다) 뒤이은 매수가 미결 lot 과 봉을 하나씩 늘린다.
        + [
            Bar(
                D9,
                "1500",
                send=("a-late-sell", "SELL", EXIT_KRW),
                ack="8",
                fill_krw=EXIT_KRW,
            ),
            Bar(
                D9,
                "1530",
                send=("a-late-buy", "BUY", ENTRY_KRW),
                ack="9",
                fill_krw=ENTRY_KRW,
            ),
        ]
    )
    write_tenant_tree(later)
    write_tenant_leaf(later, bars)
    write_marks(
        later,
        session=write_day(later, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        later,
        session=write_day(later, day=D9),
        day=D9,
        bars=bars,
        prices={
            "0900": ENTRY_KRW,
            "1000": EXIT_KRW,
            "1500": EXIT_KRW,
            "1530": ENTRY_KRW,
        },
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
    write_marks(
        world,
        session=write_day(world, day=D4, end_check=HOLDING()),
        day=D4,
        bars=bars,
        prices={"0900": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bars,
        prices={"1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1359": ENTRY_KRW},
    )
    write_account_config(world)

    found = facts(world)

    assert found.closed_trades == ()
    # 12-04 봉은 시작일 직전 거래일이라 U₀ 용으로 남지만(지시 5b) 누적 실현은 0 이다.
    assert {bar.trading_date for bar in found.bars} == {DAY4, DAY8, DAY9}
    assert {bar.cumulative_realized for bar in found.bars} == {Decimal(0)}
    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY4, quantity=1),
    )


def test_the_facts_do_not_depend_on_the_tenant_order(world: World) -> None:
    """같은 입력은 같은 출력이다 — tenant 를 어느 순서로 읽어도 묶음이 같다."""
    canary = spec_of(CANARY_TENANT, symbol=SYMBOL)
    bought = [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW)
    ]
    sold = [
        Bar(D8, "1500"),
        Bar(D9, "1000", send=("b-sell", "SELL", EXIT_KRW), ack="2", fill_krw=EXIT_KRW),
    ]
    write_tenant_tree(world)
    write_tenant_tree(world, spec=canary)
    write_tenant_leaf(world, bought)
    write_tenant_leaf(world, sold, tenant=CANARY_TENANT)
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bought,
        prices={"0900": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(
            world, day=D8, label=CANARY_SESSION, spec=canary, end_check=HOLDING()
        ),
        day=D8,
        bars=sold,
        prices={"1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9, label=CANARY_SESSION, spec=canary),
        day=D9,
        bars=sold,
        prices={"1000": EXIT_KRW},
    )
    write_account_config(world, tenants=[TENANT, CANARY_TENANT])
    resolution = arc.load(world.config, tenant_config_dir=world.trees).resolve(ALIAS)
    read = [
        arf.read_tenant(
            tenant,
            state_dir=world.state,
            evaluated_day=DAY9,
            tree_dir=world.trees / tenant,
            bars_dir=world.bars_dir,
            cfg=board_config(world),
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
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"1000": EXIT_KRW},
    )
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
    assert arf.DECISION_BAR_UNKNOWN in codes(verdict)


def test_tenants_that_declare_different_calendars_are_flagged(world: World) -> None:
    """한 계좌의 두 tenant 가 다른 달력을 선언하면 휴장일은 교집합이고 사유가 붙는다."""
    canary = spec_of(CANARY_TENANT, symbol=OTHER_SYMBOL)
    bars = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_tree(world)
    other = write_tenant_tree(world, spec=canary)
    (other / dr.CALENDAR_FILE).write_text(
        'calendar_version: "synthetic-2"\n'
        'holidays:\n  - "2026-12-25"\n  - "2026-12-31"\n'
        "session_overrides: {}\n",
        encoding="utf-8",
    )
    write_tenant_leaf(world, bars)
    write_tenant_leaf(
        world, [Bar(D9, "0900")], tenant=CANARY_TENANT, instrument=OTHER_SYMBOL
    )
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9, label=CANARY_SESSION, spec=canary),
        day=D9,
        bars=[Bar(D9, "0900")],
        prices={"0900": ENTRY_KRW},
        instrument=OTHER_SYMBOL,
    )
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
    assert codes(verdict) == [ar.CONFIG_UNREADABLE]


def futures_world(
    world: World, *, tenants: list[str], documents: list[str], **config: Any
) -> World:
    """선물 가상 손익 장면 — LONG · SHORT 가 같은 월물을 다룬다.

    *documents* 에 적은 tenant 만 자기 봉 문서를 낸다(문서가 없는 tenant 의 날은
    측정되지 않은 날이다).
    """
    bars = [Bar(D8, "0900"), Bar(D8, "1500"), Bar(D9, "0900"), Bar(D9, "1000")]
    exit_kind = sorted(hypothetical_pnl.EXIT_KINDS)[0]
    plan = {
        FUTURES_TENANT: (
            LONG_SESSION,
            "LONG",
            [("0900", None, 400), ("1000", None, 400)],
        ),
        SHORT_TENANT: (
            SHORT_SESSION,
            "SHORT",
            [
                ("0900", hypothetical_pnl.ENTRY_KIND, 400),
                ("1000", exit_kind, 402),
            ],
        ),
    }
    for tenant in tenants:
        label, direction, today = plan[tenant]
        spec = spec_of(tenant, symbol=None, market="futures", direction=direction)
        write_tenant_tree(world, spec=spec, env_key=FUTURES_KEY)
        write_tenant_leaf(world, bars, tenant=tenant, instrument=FUTURES_INSTRUMENT)
        yesterday = write_day(world, day=D8, label=label, spec=spec)
        session = write_day(world, day=D9, label=label, spec=spec)
        if tenant in documents:
            write_decision_marks(
                world,
                session=yesterday,
                day=D8,
                entries=[("0900", None, 400), ("1500", None, 400)],
            )
            write_decision_marks(world, session=session, day=D9, entries=today)
    write_account_config(
        world,
        account_env_key=FUTURES_KEY,
        tenants=tenants,
        pnl_basis=arf.HYPOTHETICAL,
        **config,
    )
    return world


def test_a_hypothetical_futures_account_counts_the_simulated_round_trip(
    world: World,
) -> None:
    """선물 계좌는 가상 손익으로 같은 규칙을 계산하고 ``HYPOTHETICAL`` 로 표시한다."""
    found = facts(
        futures_world(world, tenants=[SHORT_TENANT], documents=[SHORT_TENANT])
    )
    verdict = ar.verdict(found)

    # SHORT 가 400 에 들어가 402 에 닫았다 — 2 포인트 × 50,000원/포인트 손실, 비용률 0.
    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(-100_000)),
    )
    assert verdict.pnl_basis == arf.HYPOTHETICAL
    assert verdict.state == ar.OPEN_ALLOWED


def test_each_tenant_reads_only_its_own_bar_documents(world: World) -> None:
    """같은 월물을 다루는 LONG · SHORT 가 서로의 문서를 읽지 않는다(1차 리뷰 HIGH-2).

    문서를 종목만으로 고르면 SHORT 의 −100,000 이 LONG 의 +100,000 과 지워져 손실이
    사라지거나(두 문서가 다 있을 때) 없던 이익이 생긴다(SHORT 문서만 있을 때).
    """
    found = facts(
        futures_world(
            world,
            tenants=[FUTURES_TENANT, SHORT_TENANT],
            documents=[FUTURES_TENANT, SHORT_TENANT],
            base_capital_krw=1_000_000,
        )
    )
    verdict = ar.verdict(found)

    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(-100_000)),
    )
    assert verdict.numbers.daily_loss_path_max == Decimal(100_000)
    assert verdict.state == ar.NEW_RISK_DENIED
    assert ar.DAILY_LOSS_LIMIT in [reason.code for reason in verdict.limit_reasons]


def test_a_tenant_without_its_own_document_is_an_unmeasured_day(world: World) -> None:
    """세션은 돌았는데 자기 봉 문서가 없는 날 — 남의 문서로 손익을 지어내지 않는다."""
    found = facts(
        futures_world(
            world,
            tenants=[FUTURES_TENANT, SHORT_TENANT],
            documents=[SHORT_TENANT],
        )
    )

    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(-100_000)),
    )
    assert (ar.PNL_UNKNOWN_DAY, DAY9) in reasons(found)
    assert ar.verdict(found).state == ar.UNKNOWN


def test_two_documents_of_one_tenant_that_disagree_are_flagged(world: World) -> None:
    """장중 재시작으로 같은 봉을 두 문서가 다르게 적었다 — 하나를 고르지 않는다."""
    bars = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    first = write_day(world, day=D9)
    restart = write_day(world, day=D9, label=RESTART_SESSION)
    write_marks(
        world,
        session=first,
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_marks(
        world,
        session=restart,
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW + 3_000, "1000": EXIT_KRW},
    )
    write_account_config(world)

    found = facts(world)

    assert (arf.BAR_DOCUMENT_CONFLICT, DAY9) in reasons(found)
    assert ar.verdict(found).state == ar.UNKNOWN


# --------------------------------------------------------------------------- #
# 1차 리뷰 — 네 HIGH 의 재현 장면
# --------------------------------------------------------------------------- #


def test_u_zero_comes_only_from_the_previous_trading_day(world: World) -> None:
    """U₀ 는 **직전 거래일** 봉에서만 나온다(1차 리뷰 HIGH-1).

    12-07 에 산 1 주를 들고 있고 12-08 은 세션이 돌았는데 봉 문서가 없다. 더 앞(12-07)
    봉의 미실현을 U₀ 로 쓰면 그 사이 움직인 평가손익이 그날의 손실에서 빠진다 —
    기준 자본 20,000(한도 2,000)에서 실제 일 손실 3,000 이 1,000 으로 보였다.
    """
    bars = [
        Bar(D7, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D7, "1500"),
        Bar(D8, "0900"),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D7, end_check=HOLDING()),
        day=D7,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    # 12-08 은 세션만 있고 봉 문서가 없다 — 그 날의 종가(103,000)를 볼 길이 없다.
    write_day(world, day=D8, end_check=HOLDING())
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": LOSS_KRW, "1359": LOSS_KRW},
    )
    write_account_config(world, base_capital_krw=20_000)

    found = facts(world)
    verdict = ar.verdict(found)

    assert found.unrealized_at_day_start is None
    assert (ar.PNL_UNKNOWN_DAY, DAY8) in reasons(found)
    assert verdict.state == ar.UNKNOWN
    assert ar.DAILY_LOSS_BASIS_ABSENT in codes(verdict)


def test_every_ended_session_of_the_last_day_needs_a_record(world: World) -> None:
    """장중 재시작한 날은 **끝난 세션 모두**에 종료 점검이 있어야 한다(1차 리뷰 HIGH-3).

    하나만 보면 이름 순서가 어느 세션을 볼지 정하고, 기록 없는 재시작 세션이 조용히
    지나간다.
    """
    bars = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_day(world, day=D8, label=RESTART_SESSION, end_check=NO_RECORD)
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    missing = [
        reason
        for reason in verdict.incompleteness_reasons
        if reason.code == ar.SESSION_END_CHECK_MISSING
    ]
    assert RESTART_SESSION in missing[0].detail


def test_the_end_check_is_read_even_without_an_injected_board_config(
    world: World,
) -> None:
    """``cfg`` 를 주지 않으면 설정에서 찾는다 — 건너뛰는 모드는 없다(1차 리뷰 HIGH-4a)."""
    bars = QUIET_BARS + [
        Bar(D8, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    # 원장은 1 주를 들고 있는데 기록은 «평탄» 이라고 말한다.
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=FLAT),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"1359": ENTRY_KRW},
    )
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    assert ar.SESSION_END_CHECK_MISSING in codes(verdict)


def loss_world(world: World) -> World:
    """어제 −10,000 을 실현하고 오늘은 평탄 — 기준 자본 50,000 이면 낙폭 한도 초과."""
    bars = [
        Bar(D8, "0900"),
        Bar(D8, "1000", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D8, "1100", send=("a-sell", "SELL", 90_000), ack="2", fill_krw=90_000),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": ENTRY_KRW, "1100": 90_000, "1500": 90_000},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": 90_000},
    )
    write_account_config(world, base_capital_krw=50_000, consecutive_loss_limit=5)
    return world


def test_a_bars_root_that_cannot_be_resolved_is_unknown_not_a_flat_path(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """봉 뿌리를 찾지 못하면 빈 봉 경로가 아니라 사유다(1차 리뷰 HIGH-4b)."""
    loss_world(world)
    monkeypatch.delenv(export_bars.PROJECTION_DIR_ENV, raising=False)

    with_bars = ar.verdict(facts(world))
    without = ar.verdict(
        arf.collect_account(
            ALIAS,
            evaluated_at=EVALUATED,
            state_dir=world.state,
            config_dir=world.trees,
            config_path=world.config,
            execution_config=world.execution,
        )
    )

    assert with_bars.state == ar.NEW_RISK_DENIED
    assert [reason.code for reason in with_bars.limit_reasons] == [
        ar.MAX_DRAWDOWN_LIMIT
    ]
    assert without.state == ar.UNKNOWN
    assert codes(without) == [arf.BARS_ROOT_UNREADABLE]


def test_a_state_root_that_is_not_there_is_unknown(world: World) -> None:
    """상태 뿌리가 없으면 «거래가 없었다» 가 아니다(1차 리뷰 HIGH-4c)."""
    loss_world(world)

    verdict = ar.verdict(facts(world, state_dir=world.state / "nope"))

    assert verdict.state == ar.UNKNOWN
    assert arf.STATE_ROOT_UNREADABLE in codes(verdict)


def test_a_listed_tenant_with_no_data_directory_is_unknown_unless_it_never_ran(
    world: World,
) -> None:
    """세션은 돌았는데 잎 부모가 없으면 사유다. 한 번도 돈 적 없으면 아니다(HIGH-4d)."""
    canary = spec_of(CANARY_TENANT, symbol=OTHER_SYMBOL)
    round_trip_world(world, tenants=[TENANT, CANARY_TENANT])
    write_tenant_tree(world, spec=canary)

    never_ran = ar.verdict(facts(world))

    write_day(world, day=D8, label=CANARY_SESSION, spec=canary)

    ran_once = ar.verdict(facts(world))

    assert never_ran.state == ar.OPEN_ALLOWED
    assert ran_once.state == ar.UNKNOWN
    assert arf.TENANT_DATA_ABSENT in codes(ran_once)


def test_an_unexpected_failure_while_reading_is_unknown(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """데이터 탓 예외는 호출자에게 올라가지 않는다 — 사유로 바뀐다(지시 LOW)."""
    round_trip_world(world)

    def boom(*_args: Any, **_kwargs: Any) -> arf.TenantFacts:
        raise RuntimeError("합성 — 읽다 멈췄다")

    monkeypatch.setattr(arf, "read_tenant", boom)
    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    assert codes(verdict) == [arf.COLLECT_FAILED]


def test_a_malformed_bar_id_does_not_escape_as_an_exception(world: World) -> None:
    """모양이 아닌 봉 id 는 그 봉을 세우지 못할 뿐 예외가 되지 않는다."""
    round_trip_world(world)
    document = export_bars.document_path(world.bars_dir, f"{SESSION}-{D9}")
    raw = json.loads(document.read_text(encoding="utf-8"))
    raw["bars"].append({"raw_event_id": f"{SYMBOL}:1m:{D9}T9999xx+0900", "fields": {}})
    document.write_text(json.dumps(raw), encoding="utf-8")

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.OPEN_ALLOWED


# --------------------------------------------------------------------------- #
# 1차 리뷰 — MEDIUM 셋
# --------------------------------------------------------------------------- #


def test_a_dated_flag_before_the_effective_date_becomes_a_gap(world: World) -> None:
    """세는 구간 앞의 날에 묶인 사유는 측정 공백이다(지시 5a).

    승인 기록으로 지울 수 없는 사유가 그 날에 묶이면 그 계좌는 영원히 UNKNOWN 이 된다.
    """
    archived = [
        Bar(D4, "0900", send=("p-1", "BUY", ENTRY_KRW), ack="1", qty=2, partial_qty="1")
    ]
    live = QUIET_BARS + ROUND_TRIP_BARS
    write_tenant_tree(world)
    write_tenant_leaf(world, archived, tag="r1")
    write_tenant_leaf(world, live)
    write_marks(
        world,
        session=write_day(world, day=D4, tag="r1"),
        day=D4,
        bars=archived,
        prices={"0900": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=live,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=live,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_account_config(world)

    found = facts(world)

    assert found.incompleteness == ()
    assert DAY4 in {gap.trading_date for gap in found.measurement_gaps}
    assert ar.verdict(found).state == ar.OPEN_ALLOWED


def test_a_live_leaf_unresolved_send_stays_a_flag_before_the_effective_date(
    world: World,
) -> None:
    """``LIVE_LEAF_UNRESOLVED`` 는 **지금의 상태**다 — 날이 앞이어도 남는다(지시 5a)."""
    bars = [
        Bar(
            D4, "0900", send=("p-1", "BUY", ENTRY_KRW), ack="1", qty=2, partial_qty="1"
        ),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D4),
        day=D4,
        bars=bars,
        prices={"0900": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW},
    )
    write_account_config(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    assert arf.LIVE_LEAF_UNRESOLVED in codes(verdict)


def test_a_lot_carried_into_the_first_counted_day_still_has_a_basis(
    world: World,
) -> None:
    """시작일 직전 거래일의 봉은 남겨 U₀ 를 낸다 — 그 앞의 실현은 세지 않는다(지시 5b)."""
    bars = [
        Bar(
            D8,
            "0900",
            send=("a-buy", "BUY", ENTRY_KRW),
            ack="1",
            fill_krw=ENTRY_KRW,
            qty=2,
        ),
        Bar(D8, "1000", send=("a-sell", "SELL", EXIT_KRW), ack="2", fill_krw=EXIT_KRW),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW, "1500": ENTRY_KRW + 500},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW + 500, "1359": ENTRY_KRW + 500},
    )
    write_account_config(world)
    write_config_document(world, effective_from=DAY9.isoformat())

    found = facts(world)
    verdict = ar.verdict(found)

    # 12-08 의 왕복(+1,000)은 시작일 앞이라 세지 않지만, 그 날 마지막 봉의 미실현은 U₀ 다.
    assert found.closed_trades == ()
    assert found.unrealized_at_day_start == Decimal(500)
    assert {bar.cumulative_realized for bar in found.bars} == {Decimal(0)}
    assert verdict.numbers.drawdown_path_max == Decimal(0)
    assert verdict.state == ar.OPEN_ALLOWED


def test_the_stock_unit_value_comes_from_the_execution_config(world: World) -> None:
    """«1 포인트가 몇 원인가» 는 설정이 말한다 — 읽지 못하면 지어내지 않는다(지시 LOW)."""
    write_execution(world, prefix="999")
    held_world(world)

    verdict = ar.verdict(facts(world))

    assert verdict.state == ar.UNKNOWN
    assert arf.UNIT_VALUE_UNSET in codes(verdict)


# --------------------------------------------------------------------------- #
# 2차 리뷰 — 세션마다의 봉 문서(Q1) · 원장 밖 청산(Q9)
# --------------------------------------------------------------------------- #

#: 12-09 16:00 KST — 그 날 세션이 15:50 에 끝난 뒤다(``day_closed``).
AFTER_CLOSE = dt.datetime(2026, 12, 9, 16, 0)

#: 원장 밖 청산 장면의 12-09 종가 — 들고 있으면 1 주당 5,000 의 평가 손실이다.
FLATTEN_CLOSE_KRW = 95_000


def restart_world(world: World) -> str:
    """12-08 에 장중 재시작한 장면 — 먼저 돈 세션만 자기 봉 문서를 냈다.

    12-07 에 산 1 주를 들고 있고, ``stock-r1`` 은 12-08 09:00 봉(100,000)까지만 내보내고
    끝났다. 재시작한 ``stock-r2`` 가 본 15:00 종가는 103,000 이었지만 그 문서는 없다 —
    그 값을 볼 길이 어디에도 없다. 재시작 세션의 이름을 돌려준다.
    """
    bars = [
        Bar(D7, "0900", send=("a-buy", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D7, "1500"),
        Bar(D8, "0900"),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D7, end_check=HOLDING()),
        day=D7,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D8, end_check=HOLDING()),
        day=D8,
        bars=[Bar(D8, "0900")],
        prices={"0900": ENTRY_KRW},
    )
    restart = write_day(world, day=D8, label=RESTART_SESSION, end_check=HOLDING())
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": LOSS_KRW, "1359": LOSS_KRW},
    )
    write_account_config(world, base_capital_krw=20_000)
    return restart


def test_a_restart_session_without_its_own_document_is_unmeasured(world: World) -> None:
    """봉 문서는 **세션마다** 센다 — 먼저 돈 세션의 문서가 뒤 세션을 가리지 않는다(2차 Q1).

    날로 세면 12-08 은 r1 의 문서가 있어 «쟀다» 가 된다. 그러면 U₀ 가 0 으로 읽혀
    일 손실이 1,000 으로 보이고, 기준 자본 20,000(한도 2,000)에서 허용이 났다 —
    r2 의 15:00 종가 103,000 을 알았다면 U₀ 는 3,000, 일 손실은 4,000 으로 한도를 넘는다.
    """
    restart = restart_world(world)

    found = facts(world)
    verdict = ar.verdict(found)

    missing = [
        flag for flag in found.incompleteness if flag.reason == ar.PNL_UNKNOWN_DAY
    ]
    assert [flag.trading_date for flag in missing] == [DAY8]
    assert restart in missing[0].detail
    # 코드가 낼 수 있는 값은 여전히 1,000 이다 — 그래서 «허용» 이 아니라 UNKNOWN 이어야 한다.
    assert found.unrealized_at_day_start == Decimal(0)
    assert verdict.numbers.daily_loss_path_max == Decimal(1_000)
    assert verdict.limit_reasons == ()
    assert verdict.state == ar.UNKNOWN
    assert codes(verdict) == [ar.PNL_UNKNOWN_DAY]


def test_a_session_document_that_cannot_be_read_names_that_session(
    world: World,
) -> None:
    """문서가 있어도 읽히지 않으면 없는 것과 같다 — 조용히 건너뛰지 않는다(2차 Q1)."""
    restart = restart_world(world)
    export_bars.document_path(world.bars_dir, restart).write_text(
        "{ 문서가 아니다", encoding="utf-8"
    )

    found = facts(world)

    missing = [
        flag for flag in found.incompleteness if flag.reason == ar.PNL_UNKNOWN_DAY
    ]
    assert [flag.trading_date for flag in missing] == [DAY8]
    assert restart in missing[0].detail
    assert ar.verdict(found).state == ar.UNKNOWN


def test_a_document_with_no_bars_of_this_tenant_is_not_a_measured_session(
    world: World,
) -> None:
    """그 tenant 의 종목이 한 봉도 없는 문서는 그 세션을 재지 못했다(2차 Q1).

    트리 선언을 읽지 못해 종목을 모르는 날과 같은 자리다 — 문서 파일이 있다는 것만으로
    «쟀다» 로 세면 그 세션이 본 종가가 어디에도 없는데 그 날이 열린다.
    """
    restart = restart_world(world)
    write_marks(
        world,
        session=restart,
        day=D8,
        bars=[Bar(D8, "1500")],
        prices={"1500": 103_000},
        instrument=OTHER_SYMBOL,
    )

    found = facts(world)

    assert (ar.PNL_UNKNOWN_DAY, DAY8) in reasons(found)
    assert ar.verdict(found).state == ar.UNKNOWN


def flatten(
    *,
    trading_date: dt.date = DAY8,
    bar_time: dt.time = dt.time(15, 0),
    lots: tuple[tuple[dt.date, int], ...] = ((DAY8, 1),),
    instrument: str = SYMBOL,
    realized_krw: Decimal | None = Decimal(0),
) -> ar.OffLedgerClose:
    """운영자가 쓴 «원장 밖 청산» 기록 하나(모의 계좌 평탄화).

    *bar_time* 은 그 청산의 순간이고 기본은 12-08 의 마지막 봉 15:00 이다 — lot 은 그
    봉 **뒤**부터 측정 재고에서 사라진다(#1331 HIGH). 12-09 날짜의 기록은 그 날의
    마지막 봉 13:59 를 준다.

    실현 손익은 0 원이 기본이다 — 재고가 어떻게 바뀌는지만 보는 시험의 누적 실현을
    흔들지 않는다. 금액이 하는 일은 A2 의 시험이 손으로 센다.
    """
    return ar.OffLedgerClose(
        account_alias=ALIAS,
        trading_date=trading_date,
        reason="mock_flatten",
        written_at="2026-12-08T16:00:00+09:00",
        instrument=instrument,
        bar_time=bar_time,
        lots=lots,
        realized_krw=realized_krw,
    )


def off_ledger_world(world: World, *, quantity: int = 1) -> World:
    """브로커는 평탄인데 원장에 lot 이 남은 장면 — 12-08 에 산 주식을 12-09 까지 든다.

    두 날의 종료 점검은 «평탄» 이다(평탄화 · 초기화로 포지션이 원장 밖에서 사라졌다).
    12-08 마지막 봉은 +500, 12-09 종가는 1 주당 −5,000 이라 lot 을 그대로 세면 기준 자본
    20,000 의 일 손실 한도 2,000 을 넘는다.
    """
    bars = [
        Bar(
            D8,
            "0900",
            send=("a-buy", "BUY", ENTRY_KRW),
            ack="1",
            fill_krw=ENTRY_KRW,
            qty=quantity,
        ),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW + 500},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": FLATTEN_CLOSE_KRW, "1359": FLATTEN_CLOSE_KRW},
    )
    write_account_config(world, base_capital_krw=20_000)
    return world


def test_a_correct_off_ledger_close_releases_the_account(world: World) -> None:
    """수량까지 이름 붙은 «원장 밖 청산» 은 그 lot 을 계좌 판정에서 지운다(설계 §4.4).

    기록이 없으면 원장 1 주 vs 브로커 평탄으로 갈리고(UNKNOWN), 유령 포지션의 평가
    손실 5,500 이 한도 2,000 을 넘긴다. 기록이 있으면 그 lot 은 기록 날짜부터 측정
    재고에서 없다 — 미실현 · 원장 수량 · 낡은 봉 어디에도 남지 않는다. ``open_lots``
    에는 **원장 그대로** 남고(#1330) 보유를 가르는 것은 A2 한 자리다.

    **손익은 지어내지 않는다.** 설계 §4.4 는 그 기록이 그 lot 을 «계좌 판정에서
    닫는다» 고만 말하고, 초기화의 누적 손익 · 고점 재기준은 §9-4 가 ``EPOCH_RESET`` 에
    둔다 — 그래서 닫힌 거래도, 그 날의 ``PNL_UNKNOWN_DAY`` 도 생기지 않는다(그 사유를
    붙이면 §4.4 가 약속한 해제가 영원히 오지 않는다).

    기록의 순간은 12-08 15:00 이므로 **그 봉은 평가 이익 500 을 그대로 지닌다**
    (#1331 HIGH). 그래서 12-09 의 일 손실은 0 이 아니라 500 이다: 그 종이 이익이 원장
    밖에서 사라졌고 이 시험의 기록은 금액을 0 으로 적었다. 실제 절차는 그 자리에서
    실현 손익을 함께 적어(런북 §7.12) 그 몫이 상쇄된다.
    """
    off_ledger_world(world)

    without = ar.verdict(facts(world, evaluated_at=AFTER_CLOSE, day_closed=True))
    assert without.state == ar.UNKNOWN
    assert ar.SESSION_END_CHECK_MISSING in codes(without)
    assert without.numbers.daily_loss_path_max == Decimal(5_500)
    assert ar.DAILY_LOSS_LIMIT in [reason.code for reason in without.limit_reasons]

    found = facts(
        world, evaluated_at=AFTER_CLOSE, day_closed=True, records=(flatten(),)
    )
    verdict = ar.verdict(found)

    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY8, quantity=1),
    )
    assert {bar.unrealized for bar in found.bars} == {Decimal(0), Decimal(500)}
    assert found.closed_trades == ()
    assert {bar.cumulative_realized for bar in found.bars} == {Decimal(0)}
    assert found.incompleteness == ()
    assert verdict.numbers.daily_loss_path_max == Decimal(500)
    assert verdict.numbers.oldest_open_lot_holding_days is None
    assert verdict.limit_reasons == ()
    assert verdict.state == ar.OPEN_ALLOWED


def test_an_off_ledger_close_starts_after_its_own_bar(world: World) -> None:
    """기록의 **순간 앞**의 봉은 그 lot 을 그대로 든다 — 그 뒤부터 없다(#1331 HIGH).

    12-09 09:00 에 평탄화한 기록이다. 그 봉까지는 브로커가 정말 들고 있었으므로 1 주당
    −5,000 이 남고, 13:59 봉에만 포지션이 없다. 날짜만 가지던 때는 09:00 봉의 평가 손실도
    사라져 그 날의 일 손실 잠금이 해제 없이 풀렸다.
    """
    off_ledger_world(world)

    found = facts(
        world,
        evaluated_at=AFTER_CLOSE,
        day_closed=True,
        records=(flatten(trading_date=DAY9, bar_time=dt.time(9, 0)),),
    )
    unrealized = {
        (bar.trading_date, bar.bar_time): bar.unrealized for bar in found.bars
    }

    assert unrealized[(DAY8, dt.time(15, 0))] == Decimal(500)
    assert unrealized[(DAY9, dt.time(9, 0))] == Decimal(-5_000)
    assert unrealized[(DAY9, dt.time(13, 59))] == Decimal(0)
    assert found.unrealized_at_day_start == Decimal(500)
    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY8, quantity=1),
    )
    verdict = ar.verdict(found)
    assert verdict.numbers.oldest_open_lot_holding_days is None
    # 09:00 봉의 평가 손실은 남으므로 그 날의 잠금 둘이 그대로 남는다.
    assert verdict.numbers.daily_loss_path_max == Decimal(5_500)
    assert verdict.numbers.drawdown_path_max == Decimal(5_000)
    assert [reason.code for reason in verdict.limit_reasons] == [
        ar.DAILY_LOSS_LIMIT,
        ar.MAX_DRAWDOWN_LIMIT,
    ]
    assert verdict.state == ar.NEW_RISK_DENIED


def test_the_day_start_unrealized_equals_the_reference_bars_mark(world: World) -> None:
    """청산 기록이 없으면 ``U₀`` 는 기준 봉의 표지와 **같다** — 두 층이 어긋날 자리가 없다.

    12-08 15:00 봉 **직후**의 재고는 그 봉의 재고와 같다(그 키에서 닫힌 lot 이 없다).
    그래서 12-09 의 일 손실은 그 봉의 (누적 + 미실현)에서 떨어진 만큼이다: 0 + 500 에서
    0 + (−5,000) 으로 5,500 (#1331).
    """
    off_ledger_world(world)

    found = facts(world, evaluated_at=AFTER_CLOSE, day_closed=True)
    reference = [bar for bar in found.bars if bar.trading_date == DAY8][-1]

    assert (reference.trading_date, reference.bar_time) == (DAY8, dt.time(15, 0))
    assert found.unrealized_at_day_start == reference.unrealized == Decimal(500)
    assert ar.verdict(found).numbers.daily_loss_path_max == Decimal(5_500)


def test_the_day_start_unrealized_drops_a_lot_closed_at_that_bar(
    world: World,
) -> None:
    """``U₀`` 는 직전 거래일 마지막 봉 **직후**의 재고로 잰다(#1331 셋째 HIGH).

    12-08 15:00 봉의 미실현은 +500 이다(그 봉까지는 정말 들고 있었다). 그 봉의 키에
    청산을 적으면 12-09 의 **시작** 재고에는 그 lot 이 없으므로 ``U₀`` 는 0 이다. 그
    유령을 지니고 오면 그 다음 날의 일 손실이 ±500 만큼 틀린다.

    12-09 의 일 손실은 기준 봉(12-08 15:00)의 누적 + 미실현에서 센다: 금액 +500 은
    그 봉의 표지와 같으므로 0 이고, 금액 0 이면 500 이다.
    """
    off_ledger_world(world)
    at_the_bar = flatten(trading_date=DAY8, bar_time=dt.time(15, 0))

    found = facts(
        world,
        evaluated_at=AFTER_CLOSE,
        day_closed=True,
        records=(replace(at_the_bar, realized_krw=Decimal(500)),),
    )
    short = facts(
        world,
        evaluated_at=AFTER_CLOSE,
        day_closed=True,
        records=(replace(at_the_bar, realized_krw=Decimal(0)),),
    )

    assert found.unrealized_at_day_start == Decimal(0)
    assert found.bars[1].unrealized == Decimal(500)
    assert ar.verdict(found).numbers.daily_loss_path_max == Decimal(0)
    assert ar.verdict(short).numbers.daily_loss_path_max == Decimal(500)


def test_a_reset_after_a_day_before_close_starts_from_zero(world: World) -> None:
    """초기화 날은 0 · 0 · 0 이다 — 앞 구간의 금액도 표지도 넘어오지 않는다(#1331).

    12-08 15:00(그 날 마지막 봉, 미실현 **+500**)에 −1,000 으로 닫고 12-09 를 초기화
    날짜로 적었다. 금액은 구간 잘림으로, 표지는 ``U₀`` 에서 빠지므로 12-09 는 아무것도
    지니고 오지 않는다. 유령이 남으면 이익 표지가 없던 500 손실로 읽혔다.
    """
    off_ledger_world(world)

    found = facts(
        world,
        evaluated_at=AFTER_CLOSE,
        day_closed=True,
        records=(
            replace(
                flatten(trading_date=DAY8, bar_time=dt.time(15, 0)),
                realized_krw=Decimal(-1_000),
            ),
            ar.EpochReset(
                account_alias=ALIAS,
                trading_date=DAY9,
                reason="모의 계좌 초기화 — 합성",
                written_at="2026-12-09T08:00:00+09:00",
            ),
        ),
    )
    verdict = ar.verdict(found)

    assert found.unrealized_at_day_start == Decimal(0)
    assert verdict.numbers.daily_loss_path_max == Decimal(0)
    assert verdict.numbers.drawdown_path_max == Decimal(0)
    assert verdict.numbers.consecutive_losses == 0
    assert verdict.state == ar.OPEN_ALLOWED


@pytest.mark.parametrize(
    "record",
    [
        pytest.param(flatten(lots=((DAY7, 1),)), id="entry-day"),
        pytest.param(flatten(trading_date=DAY7), id="before-the-lot"),
        pytest.param(flatten(lots=()), id="no-lot-named"),
        pytest.param(flatten(instrument=OTHER_SYMBOL), id="other-instrument"),
        pytest.param(
            flatten(trading_date=dt.date(2026, 12, 10)), id="after-the-evaluated-day"
        ),
    ],
)
def test_an_off_ledger_close_that_does_not_name_the_lot_closes_nothing(
    world: World, record: ar.OffLedgerClose
) -> None:
    """진입일 · 종목 · 날짜가 어긋난 기록은 아무것도 닫지 않는다 — A2 와 같은 규칙이다."""
    off_ledger_world(world)

    found = facts(world, evaluated_at=AFTER_CLOSE, day_closed=True, records=(record,))
    verdict = ar.verdict(found)

    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY8, quantity=1),
    )
    assert verdict.numbers.daily_loss_path_max == Decimal(5_500)
    assert ar.SESSION_END_CHECK_MISSING in codes(verdict)
    assert verdict.state == ar.UNKNOWN


def test_an_off_ledger_close_that_covers_part_of_a_lot_closes_nothing(
    world: World,
) -> None:
    """수량을 다 덮지 못한 기록은 그 lot 을 열린 채 둔다(#1327 · A2 와 같은 규칙)."""
    off_ledger_world(world, quantity=2)

    found = facts(
        world,
        evaluated_at=AFTER_CLOSE,
        day_closed=True,
        records=(flatten(lots=((DAY8, 1),)),),
    )
    verdict = ar.verdict(found)

    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY8, quantity=2),
    )
    assert verdict.numbers.daily_loss_path_max == Decimal(11_000)
    assert verdict.state == ar.UNKNOWN


def two_lot_world(world: World) -> World:
    """12-04 에 1 주씩 **두 번** 사고 팔지 않았다 — 브로커는 평탄화로 1 주만 남겼다.

    보유 상한은 2 거래일이고 12-09 에 판정한다 — 12-04 · 07 · 08 · 09 네 거래일이다.
    12-09 종가는 진입가보다 1,000 낮아, 재고에 몇 주가 남았는지가 미실현에 드러난다.
    """
    bars = [
        Bar(D4, "0900", send=("a-1", "BUY", ENTRY_KRW), ack="1", fill_krw=ENTRY_KRW),
        Bar(D4, "0930", send=("a-2", "BUY", ENTRY_KRW), ack="2", fill_krw=ENTRY_KRW),
        Bar(D8, "1500"),
        Bar(D9, "0900"),
        Bar(D9, "1359"),
    ]
    write_tenant_tree(world)
    write_tenant_leaf(world, bars)
    for day, prices in (
        (D4, {"0900": ENTRY_KRW, "0930": ENTRY_KRW}),
        (D8, {"1500": ENTRY_KRW}),
        (D9, {"0900": ENTRY_KRW - 1_000, "1359": ENTRY_KRW - 1_000}),
    ):
        write_marks(
            world,
            session=write_day(world, day=day, end_check=HOLDING(2)),
            day=day,
            bars=bars,
            prices=prices,
        )
    write_account_config(world, max_holding_trading_days=2)
    return world


def test_an_off_ledger_close_of_one_of_two_identical_lots_is_applied_once(
    world: World,
) -> None:
    """#1330 — 두 층이 각자 적용하면 서로 다른 lot 을 닫아 보유 기한이 사라졌다.

    (종목, 진입일) 이 같은 lot 이 둘인데 기록은 1 주만 이름 붙였다. 사실 쪽은 자기
    측정 재고에서 한 주를 닫고(09:00 에 평탄화했으므로 마지막 봉의 미실현이 2,000 이
    아니라 1,000), ``open_lots`` 는 원장 그대로 둘을 넘긴다. A2 가 그 기록을 **한 번**
    적용해 한 주가 남고, 그 주의 보유 기한 4 거래일이 상한 2 를 넘는다.
    """
    two_lot_world(world)

    found = facts(
        world,
        records=(
            flatten(trading_date=DAY9, bar_time=dt.time(9, 0), lots=((DAY4, 1),)),
        ),
    )
    verdict = ar.verdict(found)

    assert found.bars[-1].unrealized == Decimal(-1_000)
    assert found.open_lots == (
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY4, quantity=1),
        ar.OpenLot(instrument=SYMBOL, entry_trading_date=DAY4, quantity=1),
    )
    assert [reason.code for reason in verdict.limit_reasons] == [
        ar.HOLDING_LIMIT_EXCEEDED
    ]
    assert verdict.numbers.oldest_open_lot_holding_days == 4
    assert verdict.state == ar.NEW_RISK_DENIED


def test_a_close_after_the_evaluated_moment_is_cut_in_both_layers(
    world: World,
) -> None:
    """판정 시각보다 뒤의 청산은 두 층이 **같은 키**로 자른다(#1331 LOW-c).

    (종목, 진입일) 이 같은 lot 이 둘이고 각 lot 을 닫는 기록이 12-08 15:00 과 12-09
    13:59 에 있다. 12-09 09:01 의 판정에서는 앞의 하나만 일어났다 — 측정 재고는 1 주라
    마지막 봉의 미실현이 −1,000 이고, A2 도 열린 lot 하나로 보유 기한 4 거래일을 센다.
    사실 쪽이 기록 전부를 보면 lot 이 닫히는 순간을 **나중 기록의 것**으로 잡아
    (한 lot 을 여럿이 나눠 덮는 규칙) 재고가 2 주로 남고, A2 의 1 주와 갈린다.
    """
    two_lot_world(world)
    records = (
        flatten(trading_date=DAY8, bar_time=dt.time(15, 0), lots=((DAY4, 1),)),
        flatten(trading_date=DAY9, bar_time=dt.time(13, 59), lots=((DAY4, 1),)),
    )

    found = facts(world, evaluated_at=dt.datetime(2026, 12, 9, 9, 1), records=records)
    verdict = ar.verdict(found)

    assert found.bars[-1].unrealized == Decimal(-1_000)
    assert [lot.quantity for lot in found.open_lots] == [1, 1]
    assert verdict.numbers.oldest_open_lot_holding_days == 4
    assert [reason.code for reason in verdict.limit_reasons] == [
        ar.HOLDING_LIMIT_EXCEEDED
    ]


def test_the_injected_board_config_is_rooted_at_this_state_dir(world: World) -> None:
    """``cfg`` 와 ``state_dir`` 이 갈리면 ``state_dir`` 을 쓴다 — 조용히 한쪽을 고르지 않는다."""
    round_trip_world(world)
    elsewhere = sb.BoardConfig(
        **{**sb.load_config().__dict__, "state_dir": world.state.parent / "nowhere"}
    )

    found = facts(world, cfg=elsewhere)

    assert found.closed_trades == facts(world).closed_trades
    assert ar.verdict(found).state == ar.OPEN_ALLOWED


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
    write_marks(
        world,
        session=write_day(world, day=D8),
        day=D8,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1500": ENTRY_KRW},
    )
    write_marks(
        world,
        session=write_day(world, day=D9),
        day=D9,
        bars=bars,
        prices={"0900": ENTRY_KRW, "1000": EXIT_KRW},
    )
    write_account_config(world)

    found = facts(world)

    assert found.deadline_shift_s == 3_600
    assert ar.verdict(found).state == ar.OPEN_ALLOWED


# --------------------------------------------------------------------------- #
# 읽는 횟수 — 수집 한 번은 같은 자리를 두 번 읽지 않는다(#1333)
# --------------------------------------------------------------------------- #


def _counting(module: Any, name: str, seen: list[str]) -> Any:
    """그 리더가 어느 경로로 불렸는지 적는 감시자 — 읽기 자체는 그대로 한다."""
    original = getattr(module, name)

    def wrapped(path: Path, *args: Any, **kwargs: Any) -> Any:
        seen.append(str(path))
        return original(path, *args, **kwargs)

    return wrapped


def test_one_collection_reads_each_session_dir_and_each_leaf_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """수집 한 번에 세션 디렉터리도 잎의 시세 저장소도 **한 번씩**이다(#1333).

    tenant 마다 세션 뿌리를 다시 훑고 잎마다 저장소를 세 번 열면 비용이 (거래일 수 ×
    tenant 수) 로 늘어, 세션 종료 내보내기가 제 제한시간에 잘린다 — 잘리면 낡은 문서가
    자기 ``evaluated_at`` 을 단 채 남아 운영자에게 지금의 판정으로 보인다.
    """
    canary = spec_of(CANARY_TENANT, symbol=OTHER_SYMBOL)
    round_trip_world(world, tenants=[TENANT, CANARY_TENANT])
    write_tenant_tree(world, spec=canary)
    write_tenant_leaf(
        world, [Bar(D9, "0900")], tenant=CANARY_TENANT, instrument=OTHER_SYMBOL
    )
    write_marks(
        world,
        session=write_day(world, day=D9, label=CANARY_SESSION, spec=canary),
        day=D9,
        bars=[Bar(D9, "0900")],
        prices={"0900": ENTRY_KRW},
        instrument=OTHER_SYMBOL,
    )
    sessions: list[str] = []
    snapshots: list[str] = []
    records: list[str] = []
    monkeypatch.setattr(
        sb, "read_tenant_session", _counting(sb, "read_tenant_session", sessions)
    )
    monkeypatch.setattr(
        arf.si, "read_snapshots", _counting(arf.si, "read_snapshots", snapshots)
    )
    monkeypatch.setattr(
        arf.si, "live_decisions", _counting(arf.si, "live_decisions", records)
    )

    found = facts(world)

    assert ar.verdict(found).state == ar.OPEN_ALLOWED
    assert len(sessions) == 3 and sorted(set(sessions)) == sorted(sessions)
    leaves = [
        str(leaf_path(world, tenant=TENANT, instrument=SYMBOL, tag=None)),
        str(leaf_path(world, tenant=CANARY_TENANT, instrument=OTHER_SYMBOL, tag=None)),
    ]
    assert sorted(snapshots) == sorted(leaves)
    assert sorted(records) == sorted(leaves)


# --------------------------------------------------------------------------- #
# 읽는 순서 — 살아 있는 잎은 읽는 동안에도 자란다(#1334 리뷰)
# --------------------------------------------------------------------------- #


def _grow_on_first_read(
    monkeypatch: pytest.MonkeyPatch, world: World, *, index: int
) -> None:
    """세 리더 가운데 **맨 먼저** 도는 것이 끝나자마자 결정 하나를 덧붙인다.

    실제 잎에서 리더 사이에 난 결정 하나를 그대로 재현한다. 결정 · 틱 · 스냅숏 차례로
    읽으면 나중 것이 앞 것의 상위집합이라 아무 일도 없고, 스냅숏을 먼저 읽으면 그 사이
    admit 된 틱이 가진 스냅숏이 없어 그 잎이 통째로 «결정 0건» 이 된다.
    """
    leaf = leaf_path(world, tenant=TENANT, instrument=SYMBOL, tag=None)
    grown = {"done": False}

    def grow() -> None:
        if grown["done"]:
            return
        grown["done"] = True
        append_decision(leaf, SYMBOL, Bar(D9, "1100"), index=index)

    for name in ("read_decision_blocks", "read_decision_ticks", "read_snapshots"):
        original = getattr(arf.si, name)

        def wrapped(
            path: Path, *args: Any, _call: Any = original, **kwargs: Any
        ) -> Any:
            found = _call(path, *args, **kwargs)
            if path == leaf:
                grow()
            return found

        monkeypatch.setattr(arf.si, name, wrapped)


def test_a_decision_landing_between_the_leaf_readers_does_not_blank_the_leaf(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """리더 사이에 난 결정 하나가 그 잎의 기록을 통째로 지우지 않는다(#1334 리뷰 ①).

    런타임은 스냅숏을 쓰고 그 다음 그 틱을 admit 한다. 그래서 결정 · 틱 · 스냅숏 차례로
    읽어야 스냅숏이 모든 틱의 상위집합이다. 거꾸로 읽으면 그 사이의 틱이 가리키는
    스냅숏이 없어 리더가 거부하고, 삼켜진 그 거부가 모든 체결을 `DECISION_BAR_UNKNOWN`
    으로 만들어 계좌가 UNKNOWN 이 된다.
    """
    quiet = facts(round_trip_world(world))
    _grow_on_first_read(monkeypatch, world, index=len(QUIET_BARS + ROUND_TRIP_BARS) + 1)

    found = facts(world)

    assert found == quiet
    assert ar.verdict(found).state == ar.OPEN_ALLOWED
    assert found.closed_trades == (
        ar.ClosedTrade(DAY9, dt.time(10, 0), Decimal(EXIT_KRW - ENTRY_KRW)),
    )


def test_the_fills_are_read_before_the_decision_records(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """잎마다 체결이 **먼저**, 결정 기록이 그 다음이다(#1334 리뷰 ②).

    거꾸로면 그 사이 난 체결의 ``order_seq`` 가 기록의 끝을 넘어
    ``_bar_at_or_before`` 가 조용히 한 칸 앞 결정의 봉을 돌려준다.
    """
    round_trip_world(world)
    order: list[str] = []
    read_fills, read_records = arf.perf.read_leaf, arf.si.live_decisions

    def spy_fills(path: Path, **kwargs: Any) -> Any:
        order.append(f"fills:{path.name}")
        return read_fills(path, **kwargs)

    def spy_records(path: Path) -> Any:
        order.append(f"records:{path.name}")
        return read_records(path)

    monkeypatch.setattr(arf.perf, "read_leaf", spy_fills)
    monkeypatch.setattr(arf.si, "live_decisions", spy_records)

    facts(world)

    assert order == [f"fills:{SYMBOL}", f"records:{SYMBOL}"]


def test_an_account_with_no_tenants_does_not_open_the_sessions_root(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """읽을 tenant 가 없는 계좌는 세션 뿌리를 아예 열지 않는다(#1334 리뷰 ③).

    열면 그 뿌리의 읽기 실패 하나가, tenant 를 하나도 읽지 않은 계좌를
    ``COLLECT_FAILED`` 로 만든다 — 전에는 그 읽기가 tenant 마다 안에 있었다.
    """
    round_trip_world(world)
    load = arc.load(world.config, tenant_config_dir=world.trees)
    empty = replace(load.accounts[ALIAS], tenants=())
    monkeypatch.setattr(
        arc, "load", lambda *a, **k: replace(load, accounts={ALIAS: empty})
    )

    def refuse(cfg: sb.BoardConfig) -> dict[str, tuple[arf.SessionFacts, ...]]:
        raise OSError("세션 뿌리를 읽지 못했다")

    monkeypatch.setattr(arf, "sessions_by_tenant", refuse)

    found = facts(world)

    assert arf.COLLECT_FAILED not in {flag.reason for flag in found.incompleteness}
