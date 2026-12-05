"""계좌 판정의 **합성 자리** — ``evaluate`` 와 ``sts tos account-risk verdict``.

[#1330](https://github.com/kakao-harris-lee/kis_unified_sts/issues/1330) 1 번: 설정 ·
운영자 기록 · 사실 · 판정을 한 번에 꿰는 자리 하나와 그것을 보이는 명령.

합성 호스트(잎 · 세션 · 봉 문서 · 트리 · 설정)는 :mod:`tests.tools.test_cp3_account_risk_facts`
의 builder 를 그대로 쓴다 — 한 저장소 모양을 두 벌로 두지 않는다. 명령에는 네 경로와
계약 규격 설정을 모두 못 박으므로(:func:`paths_of`) 출하 설정 · 실 상태 디렉터리 · 실제
시세는 읽지 않는다. 종목은 모의 tenant 의 것(005930)을 쓴다.

재현: ``PYTHONPATH=.:tos/src:tos/runtime/src python -m pytest
tests/tools/test_cp3_account_risk_evaluate.py -q``
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest

import tests.tools.test_cp3_account_risk_facts as leaves
from tools.tos_cp3 import account_risk as ar
from tools.tos_cp3 import account_risk_records as arr

ALIAS = leaves.ALIAS
EVALUATED = leaves.EVALUATED
AT = EVALUATED.isoformat()

#: 모의 주식 tenant 하나의 종목 — 합성 계약 규격을 그 앞자리로 쓴다.
MOCK_SYMBOL = "005930"
MOCK_TENANT = f"cp3-setup-d-stock-{MOCK_SYMBOL}"
MOCK_PRICE = 70_000

#: 실제 오늘보다 앞선 두 거래일(목 · 금) — 쓰는 쪽 시험이 실제 시계 가드를 지난다.
PAST_D3, PAST_D4 = "20261203", "20261204"
PAST_DAY3, PAST_DAY4 = dt.date(2026, 12, 3), dt.date(2026, 12, 4)
PAST_EVALUATED = dt.datetime(2026, 12, 4, 14, 0)

world = leaves.world


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[dt.datetime], dt.datetime]:
    """이 모듈의 시계 — 명령줄에는 시계를 미는 손잡이가 없다(#1331 MEDIUM-3).

    쓰는 명령은 수치를 늘 지금 재고 ``verdict --at`` 는 앞날을 거부한다. 합성 호스트의
    날짜는 실제 오늘과 무관하므로 시험이 ``_now`` 를 Python 에서 갈아 끼운다 — 기본은
    공유 호스트의 판정 시각(12-09 14:00)이고, 지난 날짜의 호스트를 쓰는 시험은
    ``clock(PAST_EVALUATED)`` 로 그 날로 옮긴다. 날짜 가드는 그대로 이 시계를 본다.
    """

    def _set(moment: dt.datetime) -> dt.datetime:
        fixed = moment if moment.tzinfo else moment.replace(tzinfo=leaves.sb.KST)
        monkeypatch.setattr(arr, "_now", lambda: fixed)
        return fixed

    _set(EVALUATED)
    return _set


def quiet_world(world: leaves.World) -> leaves.World:
    """거래 없이 봉만 있는 두 날 — 한도에 닿을 것이 없다."""
    bars = [
        leaves.Bar(leaves.D8, "1500"),
        leaves.Bar(leaves.D9, "0900"),
        leaves.Bar(leaves.D9, "1359"),
    ]
    leaves.write_tenant_tree(world)
    leaves.write_tenant_leaf(world, bars)
    for day, minutes in ((leaves.D8, ["1500"]), (leaves.D9, ["0900", "1359"])):
        leaves.write_marks(
            world,
            session=leaves.write_day(world, day=day),
            day=day,
            bars=bars,
            prices=dict.fromkeys(minutes, leaves.ENTRY_KRW),
        )
    leaves.write_account_config(world)
    return world


def shipped_world(world: leaves.World) -> leaves.World:
    """같은 장면을 모의 tenant 의 종목으로 — 명령이 읽는 트리 · 설정과 짝이 맞는다."""
    spec = leaves.spec_of(MOCK_TENANT, symbol=MOCK_SYMBOL)
    bars = [
        leaves.Bar(leaves.D8, "1500"),
        leaves.Bar(leaves.D9, "0900"),
        leaves.Bar(leaves.D9, "1359"),
    ]
    leaves.write_tenant_tree(world, spec=spec)
    leaves.write_tenant_leaf(world, bars, tenant=MOCK_TENANT, instrument=MOCK_SYMBOL)
    for day, minutes in ((leaves.D8, ["1500"]), (leaves.D9, ["0900", "1359"])):
        leaves.write_marks(
            world,
            session=leaves.write_day(world, day=day, spec=spec),
            day=day,
            bars=bars,
            prices=dict.fromkeys(minutes, MOCK_PRICE),
            instrument=MOCK_SYMBOL,
        )
    leaves.write_account_config(world, tenants=[MOCK_TENANT])
    leaves.write_execution(world, prefix=MOCK_SYMBOL[:3])
    return world


def held_shipped_world(world: leaves.World) -> leaves.World:
    """같은 종목을 12-08 에 사서 12-09 까지 든다 — 보유 상한 1 거래일에 걸린다."""
    spec = leaves.spec_of(MOCK_TENANT, symbol=MOCK_SYMBOL)
    bars = [
        leaves.Bar(
            leaves.D8,
            "0900",
            send=("a-buy", "BUY", MOCK_PRICE),
            ack="1",
            fill_krw=MOCK_PRICE,
        ),
        leaves.Bar(leaves.D8, "1500"),
        leaves.Bar(leaves.D9, "0900"),
        leaves.Bar(leaves.D9, "1359"),
    ]
    leaves.write_tenant_tree(world, spec=spec)
    leaves.write_tenant_leaf(world, bars, tenant=MOCK_TENANT, instrument=MOCK_SYMBOL)
    for day, minutes in (
        (leaves.D8, ["0900", "1500"]),
        (leaves.D9, ["0900", "1359"]),
    ):
        leaves.write_marks(
            world,
            session=leaves.write_day(
                world, day=day, spec=spec, end_check=leaves.HOLDING(1)
            ),
            day=day,
            bars=bars,
            prices=dict.fromkeys(minutes, MOCK_PRICE),
            instrument=MOCK_SYMBOL,
        )
    leaves.write_account_config(
        world, tenants=[MOCK_TENANT], max_holding_trading_days=1
    )
    leaves.write_execution(world, prefix=MOCK_SYMBOL[:3])
    return world


def judged(
    world: leaves.World,
    *,
    alias: str = ALIAS,
    evaluated_at: dt.datetime = EVALUATED,
    config_path: Path | None = None,
) -> tuple[ar.AccountFacts, ar.AccountVerdict, arr.RecordsRead]:
    return arr.evaluate(
        alias,
        evaluated_at=evaluated_at,
        state_dir=world.state,
        config_dir=world.trees,
        bars_dir=world.bars_dir,
        config_path=world.config if config_path is None else config_path,
        execution_config=world.execution,
    )


def invoke(*args: str) -> object:
    from click.testing import CliRunner

    from cli.main import cli

    return CliRunner().invoke(cli, ["tos", "account-risk", *args])


def paths_of(world: leaves.World) -> list[str]:
    return [
        "--state-dir",
        str(world.state),
        "--account-risk-config",
        str(world.config),
        "--tenant-config-dir",
        str(world.trees),
        "--bars-dir",
        str(world.bars_dir),
        "--execution-config",
        str(world.execution),
    ]


# --- evaluate — 상태 넷 -----------------------------------------------------


def test_evaluate_reaches_open_allowed_over_synthetic_leaves(
    world: leaves.World,
) -> None:
    """합성 잎에서 설정 · 기록 · 사실 · 판정이 한 번에 꿰인다."""
    quiet_world(world)

    facts, verdict, found = judged(world)

    assert facts.evaluated_day == leaves.DAY9
    assert facts.incompleteness == ()
    assert found.records == ()
    assert found.faults == ()
    assert verdict.state == ar.OPEN_ALLOWED
    assert verdict.limit_reasons == ()
    # 같은 사실에서 A2 를 직접 불러도 같은 판정이다 — 합성이 더 세는 것은 없다.
    assert ar.verdict(facts) == verdict


def test_evaluate_reaches_new_risk_denied_on_the_daily_loss(
    world: leaves.World,
) -> None:
    """손실 왕복 하나가 한도에 닿는 계좌 — 기준 자본 10,000 원의 10% = 1,000 원."""
    leaves.round_trip_world(
        world, exit_krw=leaves.ENTRY_KRW - 2_000, base_capital_krw=10_000
    )

    facts, verdict, _found = judged(world)

    assert facts.closed_trades == (
        ar.ClosedTrade(leaves.DAY9, dt.time(10, 0), Decimal(-2_000)),
    )
    assert [reason.code for reason in verdict.limit_reasons] == [
        ar.DAILY_LOSS_LIMIT,
        ar.MAX_DRAWDOWN_LIMIT,
    ]
    assert verdict.numbers.daily_loss_path_max == Decimal(2_000)
    assert verdict.state == ar.NEW_RISK_DENIED


def test_a_record_fault_is_unknown_through_evaluate(world: leaves.World) -> None:
    """읽지 못한 줄은 사실의 불완전 표지가 된다 — 건너뛰면 해제를 못 본 판정이 «허용» 이다."""
    quiet_world(world)
    path = arr.records_path(ALIAS, state_dir=world.state)
    path.parent.mkdir(parents=True)
    path.write_text("{broken\n", encoding="utf-8")

    facts, verdict, found = judged(world)

    assert [fault.line_no for fault in found.faults] == [1]
    assert [flag.reason for flag in facts.incompleteness] == [
        ar.OPERATOR_RECORD_UNREADABLE
    ]
    assert [reason.code for reason in verdict.incompleteness_reasons] == [
        ar.OPERATOR_RECORD_UNREADABLE
    ]
    assert str(path) in verdict.incompleteness_reasons[0].detail
    assert verdict.state == ar.UNKNOWN


def test_evaluate_reaches_not_configured_for_an_unlisted_account(
    world: leaves.World,
) -> None:
    quiet_world(world)

    _facts, verdict, found = judged(world, alias="futures-synthetic")

    assert verdict.state == ar.NOT_CONFIGURED
    assert verdict.limit_reasons == ()
    assert verdict.incompleteness_reasons == ()
    assert found.records == ()


def test_a_config_that_cannot_be_read_is_unknown_not_an_exception(
    world: leaves.World,
) -> None:
    quiet_world(world)

    _facts, verdict, _found = judged(world, config_path=world.state / "absent.yaml")

    assert verdict.state == ar.UNKNOWN
    assert [reason.code for reason in verdict.incompleteness_reasons] == [
        ar.CONFIG_UNREADABLE
    ]


def test_evaluate_passes_the_records_it_read_into_the_verdict(
    world: leaves.World,
) -> None:
    """파일의 기록이 판정에 닿는다 — 원장 밖 청산 한 줄이 유령 포지션을 지운다."""
    leaves.off_ledger_world(world)
    before = judged(world, evaluated_at=leaves.AFTER_CLOSE)[1]
    assert before.state == ar.UNKNOWN

    arr.append(leaves.flatten(), path=arr.records_path(ALIAS, state_dir=world.state))

    facts, verdict, found = judged(world, evaluated_at=leaves.AFTER_CLOSE)

    assert len(found.records) == 1
    assert facts.records == found.records
    assert verdict.limit_reasons == ()
    assert verdict.state == ar.OPEN_ALLOWED


def test_an_alias_that_is_not_a_plain_name_is_a_refusal_not_a_verdict(
    world: leaves.World,
) -> None:
    """부름의 잘못은 ``UNKNOWN`` 이 아니라 거부다 — 별칭이 파일 이름이다."""
    quiet_world(world)

    with pytest.raises(arr.RecordRefused, match="별칭"):
        judged(world, alias="../escape")


# --- record off-ledger-close — 원장이 lot 을 말한다 -------------------------


def past_world(world: leaves.World, *, held: bool = True) -> leaves.World:
    """12-03 에 사서 12-04 를 넘긴(또는 아무것도 없는) **지난 날짜**의 합성 호스트.

    쓰는 명령의 날짜 가드 · ``written_at`` · 수치를 재는 시각은 모두 한 시계를 본다
    (:func:`account_risk_records._now`). 그래서 쓰는 쪽 시험은 그 시계를
    ``clock(PAST_EVALUATED)`` 로 12-04 14:00 에 세우고 호스트도 그 두 날로 세운다.
    """
    bought = [
        leaves.Bar(
            PAST_D3,
            "0900",
            send=("a-buy", "BUY", MOCK_PRICE),
            ack="1",
            fill_krw=MOCK_PRICE,
        )
    ]
    return past_host(
        world,
        [
            *(bought if held else []),
            leaves.Bar(PAST_D3, "1500"),
            leaves.Bar(PAST_D4, "0900"),
            leaves.Bar(PAST_D4, "1359"),
        ],
        prices={
            PAST_D3: {"0900": MOCK_PRICE, "1500": MOCK_PRICE},
            PAST_D4: {"0900": MOCK_PRICE, "1359": MOCK_PRICE},
        },
    )


def past_host(
    world: leaves.World,
    bars: list[leaves.Bar],
    *,
    prices: dict[str, dict[str, int]],
    end_checks: dict[str, tuple[str, int | None] | None] | None = None,
    **config: object,
) -> leaves.World:
    """지난 두 날의 합성 호스트 — 트리 · 잎 · 날마다의 세션과 봉 문서 · 설정.

    *end_checks* 는 날마다의 종료 점검이다(기본은 평탄). 포지션을 든 날은
    ``leaves.HOLDING(n)`` 을 줘야 원장과 갈리지 않는다.
    """
    spec = leaves.spec_of(MOCK_TENANT, symbol=MOCK_SYMBOL)
    leaves.write_tenant_tree(world, spec=spec)
    leaves.write_tenant_leaf(world, bars, tenant=MOCK_TENANT, instrument=MOCK_SYMBOL)
    for day, at in prices.items():
        leaves.write_marks(
            world,
            session=leaves.write_day(
                world,
                day=day,
                spec=spec,
                end_check=(leaves.FLAT if end_checks is None else end_checks[day]),
            ),
            day=day,
            bars=bars,
            prices=at,
            instrument=MOCK_SYMBOL,
        )
    leaves.write_account_config(world, tenants=[MOCK_TENANT], **config)
    leaves.write_config_document(world, effective_from="2026-12-01")
    # 합성 계약 규격도 이 종목을 알아야 한다 — 명령은 출하 설정, `judged` 는 이 파일을 읽는다.
    leaves.write_execution(world, prefix=MOCK_SYMBOL[:3])
    return world


def past_locked_world(world: leaves.World) -> leaves.World:
    """12-03 에 2,000 원 손실로 왕복하고 12-04 를 평탄하게 지난 장면.

    기준 자본 10,000 원 → 낙폭 한도 1,000 원이라 12-04 판정은 **낙폭만으로** 잠긴다
    (그 날 손실은 0 이고 연속 손실은 1 뿐이다).
    """
    return past_host(
        world,
        [
            leaves.Bar(
                PAST_D3,
                "0900",
                send=("a-buy", "BUY", MOCK_PRICE),
                ack="1",
                fill_krw=MOCK_PRICE,
            ),
            leaves.Bar(
                PAST_D3,
                "1000",
                send=("a-sell", "SELL", MOCK_PRICE - 2_000),
                ack="2",
                fill_krw=MOCK_PRICE - 2_000,
            ),
            leaves.Bar(PAST_D3, "1500"),
            leaves.Bar(PAST_D4, "0900"),
            leaves.Bar(PAST_D4, "1359"),
        ],
        prices={
            PAST_D3: {
                "0900": MOCK_PRICE,
                "1000": MOCK_PRICE - 2_000,
                "1500": MOCK_PRICE,
            },
            PAST_D4: {"0900": MOCK_PRICE, "1359": MOCK_PRICE},
        },
        base_capital_krw=10_000,
    )


def close_args(
    world: leaves.World, *args: str, date: str = PAST_DAY4.isoformat()
) -> list[str]:
    return [
        "record",
        "off-ledger-close",
        "--account",
        ALIAS,
        "--date",
        date,
        "--reason",
        "모의 평탄화 — 합성",
        "--instrument",
        MOCK_SYMBOL,
        *args,
        *paths_of(world),
    ]


def test_from_ledger_names_the_open_lots_the_facts_hold(
    world: leaves.World, clock: Callable[[dt.datetime], dt.datetime]
) -> None:
    """운영자가 lot 을 손으로 적지 않는다 — 원장이 말한다(#1330 3 번)."""
    clock(PAST_EVALUATED)
    past_world(world)

    result = invoke(*close_args(world, "--from-ledger", "--realized", "-5000"))

    assert result.exit_code == 0, result.output
    assert f"원장의 열린 lot: {PAST_DAY3}:1" in result.output
    assert f'"entry_trading_date": "{PAST_DAY3}"' in result.output
    assert '"quantity": 1' in result.output
    assert '"realized_krw": "-5000"' in result.output
    # SAFETY: --write 없이 파일이 생기면 운영자가 보기만 한 것이 기록으로 남는다
    assert not arr.records_path(ALIAS, state_dir=world.state).exists()


def test_from_ledger_and_lot_together_are_refused(
    world: leaves.World, clock: Callable[[dt.datetime], dt.datetime]
) -> None:
    clock(PAST_EVALUATED)
    past_world(world)

    result = invoke(
        *close_args(
            world, "--from-ledger", "--lot", f"{PAST_DAY3}:1", "--realized", "0"
        )
    )

    assert result.exit_code == 2, result.output
    assert "함께 줄 수 없다" in result.output


def test_a_named_lot_the_ledger_does_not_hold_is_refused(
    world: leaves.World, clock: Callable[[dt.datetime], dt.datetime]
) -> None:
    """원장에 없는 lot 은 아무것도 닫지 않는다 — 쓰기 전에 막는다."""
    clock(PAST_EVALUATED)
    past_world(world)

    result = invoke(*close_args(world, "--lot", f"{PAST_DAY4}:1", "--realized", "0"))

    assert result.exit_code == 2, result.output
    assert "원장에 0 개뿐이다" in result.output
    assert f"원장: {PAST_DAY3}:1" in result.output


def test_from_ledger_with_nothing_open_is_refused(
    world: leaves.World, clock: Callable[[dt.datetime], dt.datetime]
) -> None:
    clock(PAST_EVALUATED)
    past_world(world, held=False)

    result = invoke(*close_args(world, "--from-ledger", "--realized", "0"))

    assert result.exit_code == 2, result.output
    assert "닫을 것이 없다" in result.output


def test_the_realized_amount_is_required_on_a_realized_account(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    clock(PAST_EVALUATED)
    past_world(world)

    result = invoke(*close_args(world, "--from-ledger"))

    assert result.exit_code == 2, result.output
    assert "--realized 가 없다" in result.output


def test_a_written_off_ledger_close_lands_in_the_next_verdict(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    """쓴 줄이 그 계좌의 다음 판정에 닿는다 — 유령 포지션이 사라지고 손익이 들어간다.

    09:30 에 쓴다: 그때의 마지막 닫힌 봉이 09:00 이므로 기록의 순간은 12-04 09:00 이고
    −5,000 은 그 **뒤**의 봉(13:59)부터 누적에 들어간다(#1331 HIGH). 그래서 14:00 의
    판정에서 그 날의 일 손실이 5,000 이다.
    """
    clock(PAST_EVALUATED.replace(hour=9, minute=30))
    past_world(world)
    before = judged(world, evaluated_at=PAST_EVALUATED)[0]
    assert [lot.quantity for lot in before.open_lots] == [1]

    result = invoke(
        *close_args(world, "--from-ledger", "--realized", "-5000", "--write")
    )
    assert result.exit_code == 0, result.output
    assert f"청산의 순간은 {PAST_DAY4} 09:00" in result.output

    facts, verdict, found = judged(world, evaluated_at=PAST_EVALUATED)
    stored = found.records[0]

    assert isinstance(stored, ar.OffLedgerClose)
    assert (stored.trading_date, stored.bar_time) == (PAST_DAY4, dt.time(9, 0))
    # A3 가 A2 에 넘기는 목록은 원장 그대로이고, 닫는 것은 A2 한 자리뿐이다(#1330).
    assert [lot.quantity for lot in facts.open_lots] == [1]
    assert verdict.numbers.oldest_open_lot_holding_days is None
    assert verdict.limit_reasons == ()
    # 기록의 순간 뒤의 봉부터 그 손익이 **오늘의 일 손실**에 들어간다(설계 §4.4).
    assert verdict.numbers.daily_loss_path_max == Decimal(5_000)


def held_over_world(world: leaves.World) -> leaves.World:
    """12-03 에 사서 12-04 를 넘긴 장면 — 12-04 09:00 에 2,000 원 평가 손실.

    기준 자본 10,000 원 → 한도는 둘 다 1,000 원이다. 12-04 13:59 에 값이 돌아와도
    경로 최대값(일 손실 2,000 · 낙폭 2,000)은 남으므로 14:00 판정은 두 사유로 잠긴다.
    종료 점검은 12-03 보유 1 · 12-04 평탄이다 — 브로커가 원장 밖에서 평탄해졌다.
    """
    return past_host(
        world,
        [
            leaves.Bar(
                PAST_D3,
                "0900",
                send=("a-buy", "BUY", MOCK_PRICE),
                ack="1",
                fill_krw=MOCK_PRICE,
            ),
            leaves.Bar(PAST_D3, "1500"),
            leaves.Bar(PAST_D4, "0900"),
            leaves.Bar(PAST_D4, "1359"),
        ],
        prices={
            PAST_D3: {"0900": MOCK_PRICE, "1500": MOCK_PRICE},
            PAST_D4: {"0900": MOCK_PRICE - 2_000, "1359": MOCK_PRICE},
        },
        end_checks={PAST_D3: leaves.HOLDING(1), PAST_D4: leaves.FLAT},
        base_capital_krw=10_000,
    )


def test_an_off_ledger_close_keeps_the_days_locks(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    """#1331 HIGH — 평탄화 날짜의 기록이 그 날의 잠금 둘을 지우지 않는다.

    리뷰어의 재현: 12-04 09:00 에 2,000 원 평가 손실로 두 한도에 닿은 계좌에
    ``--date 2026-12-04 --from-ledger --realized 0`` 을 쓴다. 날짜만 가지던 때는 그 날
    0 시부터 lot 이 사라져 09:00 봉의 평가 손실이 함께 지워지고, 판정이
    ``MDD_RELEASE`` 없이 ``OPEN_ALLOWED`` 로 바뀌었다. 이제 기록의 순간은 13:59 이고
    그 앞의 봉은 그대로다 — 잠금을 푸는 길은 해제 하나뿐이다.
    """
    clock(PAST_EVALUATED)
    held_over_world(world)
    before = judged(world, evaluated_at=PAST_EVALUATED)[1]
    assert [reason.code for reason in before.limit_reasons] == [
        ar.DAILY_LOSS_LIMIT,
        ar.MAX_DRAWDOWN_LIMIT,
    ]
    assert (before.numbers.daily_loss_path_max, before.numbers.drawdown_path_max) == (
        Decimal(2_000),
        Decimal(2_000),
    )

    result = invoke(*close_args(world, "--from-ledger", "--realized", "0", "--write"))
    assert result.exit_code == 0, result.output

    facts, verdict, found = judged(world, evaluated_at=PAST_EVALUATED)
    stored = found.records[0]

    assert isinstance(stored, ar.OffLedgerClose)
    assert (stored.trading_date, stored.bar_time) == (PAST_DAY4, dt.time(13, 59))
    assert [reason.code for reason in verdict.limit_reasons] == [
        ar.DAILY_LOSS_LIMIT,
        ar.MAX_DRAWDOWN_LIMIT,
    ]
    assert verdict.numbers.daily_loss_path_max == Decimal(2_000)
    assert verdict.numbers.drawdown_path_max == Decimal(2_000)
    assert verdict.numbers.mdd_release_count == 0
    assert verdict.state == ar.NEW_RISK_DENIED
    # 유령 포지션은 사라졌다 — 보유 기한은 그 순간 뒤로 세지 않는다.
    assert verdict.numbers.oldest_open_lot_holding_days is None
    assert [lot.quantity for lot in facts.open_lots] == [1]


def test_an_off_ledger_close_dated_the_entry_day_keeps_that_days_loss(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    """진입일 날짜의 기록도 그 날 봉의 평가 손실을 지우지 않는다(#1331 HIGH).

    12-03 15:00 에 평탄화한 것으로 적는다. 12-03 10:00 봉의 −2,000 은 남고
    (그 뒤의 12-04 봉에는 포지션이 없다) 그 날의 낙폭 잠금도 남는다.
    """
    clock(PAST_EVALUATED.replace(day=3, hour=15, minute=30))
    past_host(
        world,
        [
            leaves.Bar(
                PAST_D3,
                "0900",
                send=("a-buy", "BUY", MOCK_PRICE),
                ack="1",
                fill_krw=MOCK_PRICE,
            ),
            leaves.Bar(PAST_D3, "1000"),
            leaves.Bar(PAST_D3, "1500"),
        ],
        prices={
            PAST_D3: {
                "0900": MOCK_PRICE,
                "1000": MOCK_PRICE - 2_000,
                "1500": MOCK_PRICE,
            }
        },
        end_checks={PAST_D3: leaves.FLAT},
        base_capital_krw=10_000,
    )

    result = invoke(
        *close_args(
            world,
            "--from-ledger",
            "--realized",
            "0",
            "--write",
            date=PAST_DAY3.isoformat(),
        )
    )
    assert result.exit_code == 0, result.output
    assert f"청산의 순간은 {PAST_DAY3} 15:00" in result.output

    _facts, verdict, _found = judged(
        world, evaluated_at=PAST_EVALUATED.replace(day=3, hour=15, minute=30)
    )

    # 12-03 은 시작일 뒤 첫 날이라 U₀ 를 낼 직전 봉이 없다 — 일 손실은 못 재고
    # 낙폭은 경로 최대값으로 남는다. 지우면 안 되는 것이 그 낙폭이다.
    assert verdict.numbers.drawdown_path_max == Decimal(2_000)
    assert [reason.code for reason in verdict.limit_reasons] == [ar.MAX_DRAWDOWN_LIMIT]


def test_the_next_day_is_clean_of_the_closed_lot(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    """기록의 순간 뒤에는 그 lot 이 없다 — 다음 날의 봉도, 보유 기한도(#1331 HIGH)."""
    clock(PAST_EVALUATED)
    held_over_world(world)
    assert (
        invoke(
            *close_args(world, "--from-ledger", "--realized", "0", "--write")
        ).exit_code
        == 0
    )

    facts, verdict, _found = judged(world, evaluated_at=PAST_EVALUATED)
    last = facts.bars[-1]

    assert (last.trading_date, last.bar_time) == (PAST_DAY4, dt.time(13, 59))
    assert last.unrealized == Decimal(0)
    assert verdict.numbers.oldest_open_lot_holding_days is None


@pytest.mark.parametrize(
    ("amount", "daily", "drawdown"),
    [
        pytest.param("-2000", Decimal(0), Decimal(2_000), id="마지막-표지와-같다"),
        pytest.param("-2500", Decimal(500), Decimal(2_500), id="500-더-나쁘다"),
    ],
)
def test_a_close_written_after_the_bell_leaves_only_its_difference(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
    amount: str,
    daily: Decimal,
    drawdown: Decimal,
) -> None:
    """장 끝난 뒤 지난 날짜로 쓴 청산 — 다음 날에 남는 것은 표지와의 **차이**뿐이다.

    12-03 15:00 봉의 평가 손실이 −2,000 이고 그 봉에 키가 놓인다. 그 봉까지는 lot 을
    들고 있었으므로 봉의 미실현은 −2,000 이고, A3 가 그 봉 **직후**의 재고로 재는 U₀ 는
    0 이다(유령이 없다). 금액은 그 키 뒤의 봉부터 누적에 들어가고 기준은 그 봉의 누적 +
    미실현이므로, 금액이 표지와 같으면 12-04 의 일 손실은 0, 500 더 나쁘면 500 이다.
    금액을 시작 누적에 함께 넣던 때는 둘 다 0 으로 읽혀 차이가 어느 날에도 보이지
    않았다(#1331 둘째 HIGH).
    """
    clock(dt.datetime(2026, 12, 4, 8, 0))
    past_host(
        world,
        [
            leaves.Bar(
                PAST_D3,
                "0900",
                send=("a-buy", "BUY", MOCK_PRICE),
                ack="1",
                fill_krw=MOCK_PRICE,
            ),
            leaves.Bar(PAST_D3, "1500"),
            leaves.Bar(PAST_D4, "0900"),
            leaves.Bar(PAST_D4, "1359"),
        ],
        prices={
            PAST_D3: {"0900": MOCK_PRICE, "1500": MOCK_PRICE - 2_000},
            PAST_D4: {"0900": MOCK_PRICE, "1359": MOCK_PRICE},
        },
        end_checks={PAST_D3: leaves.FLAT, PAST_D4: leaves.FLAT},
        base_capital_krw=10_000,
    )

    result = invoke(
        *close_args(
            world,
            "--from-ledger",
            "--realized",
            amount,
            "--write",
            date=PAST_DAY3.isoformat(),
        )
    )
    assert result.exit_code == 0, result.output
    assert f"청산의 순간은 {PAST_DAY3} 15:00" in result.output

    clock(PAST_EVALUATED)
    facts, verdict, _found = judged(world, evaluated_at=PAST_EVALUATED)

    assert facts.unrealized_at_day_start == Decimal(0)
    assert facts.bars[1].unrealized == Decimal(-2_000)
    assert verdict.numbers.daily_loss_path_max == daily
    assert verdict.numbers.drawdown_path_max == drawdown


# --- record mdd-release — 값을 도구가 잰다 ----------------------------------


def release_args(world: leaves.World, *args: str) -> list[str]:
    return [
        "record",
        "mdd-release",
        "--account",
        ALIAS,
        "--date",
        PAST_DAY4.isoformat(),
        "--reason",
        "운영자 확인 — 합성",
        *args,
        *paths_of(world),
    ]


def test_a_tool_computed_release_unlocks_the_account(
    world: leaves.World, clock: Callable[[dt.datetime], dt.datetime]
) -> None:
    """왕복: 잠긴 계좌 → `record mdd-release --write` → 그 사유가 사라진다(#1330 2 번).

    마지막 닫힌 봉(12-04 13:59)의 누적 실현 −2,000 · 미실현 0 · 직전 고점 0 이므로 다시
    잡은 고점은 −2,000 이다. 그 뒤로 봉이 없으니 낙폭은 다시 셀 것이 없고, 고점은 기록한
    재seed 그대로이며 드리프트는 없다.
    """
    clock(PAST_EVALUATED)
    past_locked_world(world)
    before = judged(world, evaluated_at=PAST_EVALUATED)[1]
    assert [reason.code for reason in before.limit_reasons] == [ar.MAX_DRAWDOWN_LIMIT]
    assert before.numbers.drawdown_path_max == Decimal(2_000)

    result = invoke(*release_args(world, "--write"))

    assert result.exit_code == 0, result.output
    assert "봉 경로 최대 낙폭 2000.0 원 ≥ 한도 1000 원" in result.output
    assert f"마지막 닫힌 봉 {PAST_DAY4} 13:59" in result.output

    _facts, verdict, found = judged(world, evaluated_at=PAST_EVALUATED)
    stored = found.records[0]
    assert isinstance(stored, ar.MddRelease)
    assert (stored.trading_date, stored.bar_time) == (PAST_DAY4, dt.time(13, 59))
    assert stored.cumulative_realized_krw == Decimal(-2_000)
    assert stored.unrealized_krw == Decimal(0)
    assert stored.previous_peak_krw == Decimal(0)
    assert stored.reseed_peak_krw == Decimal(-2_000)
    assert verdict.limit_reasons == ()
    assert verdict.numbers.peak == stored.reseed_peak_krw
    assert verdict.numbers.peak_reseed_drift is None
    assert verdict.numbers.mdd_release_count == 1
    assert verdict.state == ar.OPEN_ALLOWED


def test_a_release_on_an_account_that_is_not_locked_is_refused(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    clock(PAST_EVALUATED)
    past_world(world, held=False)

    result = invoke(*release_args(world))

    assert result.exit_code == 2, result.output
    assert f"한도 사유에 {ar.MAX_DRAWDOWN_LIMIT} 가 없다" in result.output
    assert not arr.records_path(ALIAS, state_dir=world.state).exists()


def test_a_release_on_incomplete_facts_is_refused(
    world: leaves.World, clock: Callable[[dt.datetime], dt.datetime]
) -> None:
    """못 잰 사실 위의 해제는 낙폭을 모르는 채 기준 자본의 10% 를 다시 연다."""
    clock(PAST_EVALUATED)
    past_world(world, held=True)

    result = invoke(*release_args(world))

    assert result.exit_code == 2, result.output
    assert "계좌의 사실이 불완전하다" in result.output
    assert ar.SESSION_END_CHECK_MISSING in result.output


def test_a_release_whose_date_is_not_the_last_closed_bars_day_is_refused(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    clock(PAST_EVALUATED)
    past_locked_world(world)

    result = invoke(
        "record",
        "mdd-release",
        "--account",
        ALIAS,
        "--date",
        PAST_DAY3.isoformat(),
        "--reason",
        "운영자 확인 — 합성",
        *paths_of(world),
    )

    assert result.exit_code == 2, result.output
    assert f"--date {PAST_DAY3} 가 마지막 닫힌 봉의 거래일 {PAST_DAY4} 와 다르다" in (
        result.output
    )


def test_a_release_with_no_bar_on_the_evaluated_day_is_refused(
    world: leaves.World,
    clock: Callable[[dt.datetime], dt.datetime],
) -> None:
    """휴일 · 첫 봉이 닫히기 전에는 해제가 딛을 자리가 없다 — 지난 날의 봉에 걸지 않는다."""
    clock(dt.datetime(2026, 12, 5, 10, 0))
    past_locked_world(world)

    result = invoke(*release_args(world))

    assert result.exit_code == 2, result.output
    assert "판정일 2026-12-05 에 닫힌 봉이 없다" in result.output
    assert f"마지막 닫힌 봉은 {PAST_DAY4} 13:59" in result.output


# --- verdict 명령 -----------------------------------------------------------


def test_the_verdict_command_prints_the_state_and_the_numbers(
    world: leaves.World,
) -> None:
    shipped_world(world)

    result = invoke("verdict", "--account", ALIAS, "--at", AT, *paths_of(world))

    assert result.exit_code == 0, result.output
    assert f"계좌 {ALIAS} · {ar.OPEN_ALLOWED}" in result.output
    assert "판정 2026-12-09 14:00 KST · 기준 REALIZED" in result.output
    assert "수치 — 일 손실 0 · 낙폭 0 · 고점 0 · 연속 손실 0" in result.output
    assert "가장 오래된 lot 없음 거래일 · MDD 해제 0 회" in result.output
    assert "기록 — " in result.output and "0 줄" in result.output


def test_the_verdict_command_json_carries_every_shown_value(
    world: leaves.World,
) -> None:
    shipped_world(world)

    result = invoke(
        "verdict", "--account", ALIAS, "--at", AT, "--json", *paths_of(world)
    )

    assert result.exit_code == 0, result.output
    document = json.loads(result.output)
    assert document["schema"] == arr.VERDICT_SCHEMA
    assert document["account_alias"] == ALIAS
    assert document["state"] == ar.OPEN_ALLOWED
    assert document["evaluated_day"] == "2026-12-09"
    assert document["evaluated_at"] == "14:00"
    assert document["exit_allowed"] is True
    assert document["limit_reasons"] == []
    assert document["incompleteness_reasons"] == []
    assert document["numbers"]["daily_loss_path_max_krw"] == "0"
    assert document["numbers"]["drawdown_path_max_krw"] == "0"
    assert document["numbers"]["oldest_open_lot_holding_days"] is None
    assert document["measurement_gaps"] == []
    assert document["records"] == {
        "path": str(arr.records_path(ALIAS, state_dir=world.state)),
        "count": 0,
        "faults": [],
    }
    # SAFETY: 계좌 번호가 문서에 섞이면 공개 저장소 · 화면으로 흐른다
    assert "account_no" not in result.output


def test_the_verdict_command_exits_one_when_new_risk_is_denied(
    world: leaves.World,
) -> None:
    """`status` 의 «막힘 → 1» 과 같은 방향(`status_board.run`)."""
    held_shipped_world(world)

    result = invoke("verdict", "--account", ALIAS, "--at", AT, *paths_of(world))

    assert result.exit_code == 1, result.output
    assert ar.NEW_RISK_DENIED in result.output
    assert f"한도 — {ar.HOLDING_LIMIT_EXCEEDED} · 측정 2 · 한도 1" in result.output


def test_the_verdict_command_exits_one_on_unknown_and_names_the_fault(
    world: leaves.World,
) -> None:
    shipped_world(world)
    path = arr.records_path(ALIAS, state_dir=world.state)
    path.parent.mkdir(parents=True)
    path.write_text("{broken\n", encoding="utf-8")

    result = invoke("verdict", "--account", ALIAS, "--at", AT, *paths_of(world))

    assert result.exit_code == 1, result.output
    assert ar.UNKNOWN in result.output
    assert f"{path}:1" in result.output


def test_the_verdict_command_exits_zero_for_an_unconfigured_account(
    world: leaves.World,
) -> None:
    shipped_world(world)

    result = invoke(
        "verdict", "--account", "futures-synthetic", "--at", AT, *paths_of(world)
    )

    assert result.exit_code == 0, result.output
    assert ar.NOT_CONFIGURED in result.output


def test_a_verdict_at_an_unreadable_moment_is_refused(world: leaves.World) -> None:
    shipped_world(world)

    result = invoke("verdict", "--account", ALIAS, "--at", "어제", *paths_of(world))

    assert result.exit_code == 2, result.output
    assert "ISO 시각이 아니다" in result.output


def test_a_verdict_after_now_is_refused(world: leaves.World) -> None:
    """#1331 MEDIUM-3 — 앞날의 판정은 아직 없는 봉으로 «한도 안» 을 보인다."""
    shipped_world(world)

    result = invoke(
        "verdict", "--account", ALIAS, "--at", "2026-12-09T14:01", *paths_of(world)
    )

    assert result.exit_code == 2, result.output
    assert "앞날의 판정은 없다" in result.output


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(
            ["record", "mdd-release", "--date", PAST_DAY4.isoformat()],
            id="mdd-release",
        ),
        pytest.param(
            [
                "record",
                "off-ledger-close",
                "--date",
                PAST_DAY4.isoformat(),
                "--instrument",
                MOCK_SYMBOL,
                "--from-ledger",
            ],
            id="off-ledger-close",
        ),
    ],
)
def test_the_writers_have_no_moment_handle(
    world: leaves.World, argv: list[str]
) -> None:
    """#1331 MEDIUM-3 — 쓰는 명령에는 ``--at`` 가 없다.

    시각을 고를 수 있으면 운영자가 그 날의 이른 봉이나 전날 종가에 값을 걸어, 그 사이
    회복된 평가 손실만큼 한도를 넓힐 수 있다. 수치를 재는 시각은 늘 지금이다.
    """
    past_world(world)

    result = invoke(
        *argv,
        "--account",
        ALIAS,
        "--reason",
        "합성",
        "--at",
        PAST_EVALUATED.isoformat(),
        *paths_of(world),
    )

    assert result.exit_code == 2, result.output
    assert "unrecognized arguments: --at" in result.output


def test_the_verdict_command_writes_nothing(world: leaves.World) -> None:
    """읽기 전용이다 — 기록 파일도 디렉터리도 만들지 않는다."""
    shipped_world(world)

    result = invoke("verdict", "--account", ALIAS, "--at", AT, *paths_of(world))

    assert result.exit_code == 0, result.output
    assert not arr.records_path(ALIAS, state_dir=world.state).parent.exists()


# --- records --faults (복구 경로) -------------------------------------------


def test_the_records_faults_listing_names_the_path_line_and_reason(
    world: leaves.World, tmp_path: Path
) -> None:
    """고칠 줄만 보인다 — 파일 경로 · 줄 번호 · 사유(런북 §7.12)."""
    path = arr.records_path(ALIAS, state_dir=world.state)
    path.parent.mkdir(parents=True)
    good = ar.EpochReset(
        account_alias=ALIAS,
        trading_date=leaves.DAY8,
        reason="합성",
        written_at="2026-12-08T16:00:00+09:00",
    )
    path.write_text(f"{arr.to_line(good)}\n{{broken\n", encoding="utf-8")

    result = invoke(
        "records", "--account", ALIAS, "--faults", "--state-dir", str(world.state)
    )

    assert result.exit_code == 1, result.output
    assert f"{path}:2 JSON 이 아니다" in result.output
    assert arr.KINDS[2] not in result.output
    assert "런북 §7.12" in result.output


def test_the_records_faults_json_lists_faults_without_the_records(
    world: leaves.World,
) -> None:
    path = arr.records_path(ALIAS, state_dir=world.state)
    path.parent.mkdir(parents=True)
    path.write_text("{broken\n", encoding="utf-8")

    result = invoke(
        "records",
        "--account",
        ALIAS,
        "--faults",
        "--json",
        "--state-dir",
        str(world.state),
    )

    assert result.exit_code == 1, result.output
    document = json.loads(result.output)
    assert document["records"] == []
    assert document["faults"][0]["path"] == str(path)
    assert document["faults"][0]["line"] == 1
