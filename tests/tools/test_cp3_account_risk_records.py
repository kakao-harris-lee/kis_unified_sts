"""운영자 기록 — 쓰기 · 읽기 · 판정 반영과 거부 경우(지시 §5 의 A4).

값은 모두 합성이고 파일은 ``tmp_path`` 안에만 쓴다. 계좌는 별칭으로만 부른다.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tools.tos_cp3 import account_risk as ar
from tools.tos_cp3 import account_risk_config as arc
from tools.tos_cp3 import account_risk_records as arr
from tools.tos_cp3 import status_board

D = Decimal

ALIAS = "stock-mock"
FUTURES_ALIAS = "futures-synthetic"
TREE = "cp3-setup-d-stock-005930"
INSTRUMENT = "005930"
EPOCH = date(2026, 12, 10)
D1 = date(2026, 12, 10)
D2 = date(2026, 12, 11)
D3 = date(2026, 12, 14)
D4 = date(2026, 12, 15)
D5 = date(2026, 12, 16)
LIMIT = D(3_000_000)
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=status_board.KST)
TODAY = NOW.date()

STOCK_LIMITS = arc.AccountLimits(
    alias=ALIAS,
    account_env_key="KIS_STOCK_ACCOUNT_NO",
    tenants=(TREE,),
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
FUTURES_LIMITS = replace(
    STOCK_LIMITS,
    alias=FUTURES_ALIAS,
    account_env_key="KIS_FUTURES_ACCOUNT_NO",
    tenants=("cp3-setup-d-long",),
    pnl_basis="HYPOTHETICAL",
    flat_by_deadline_daily=True,
)

#: D3(12-14) 세션이 평탄으로 끝났다는 증명 — 기록은 그 날까지만 닫을 수 있다.
FLAT = arr.BrokerFlat(True, "stock-r1-20261214 종료 점검 flat", trading_day=D3)


def _facts(**overrides: Any) -> ar.AccountFacts:
    base = ar.AccountFacts(
        alias=ALIAS,
        resolution=arc.ConfigResolution(
            alias=ALIAS,
            kind=arc.VALID,
            reason="",
            limits=STOCK_LIMITS,
            effective_from=EPOCH,
            mark_max_age_s=120,
        ),
        evaluated_day=D3,
        evaluated_at=time(10, 0),
        day_closed=False,
    )
    return replace(base, **overrides)


def _bar(day: date, at: str, cum: int, unrealized: int | None = 0) -> ar.BarPoint:
    return ar.BarPoint(
        day,
        time.fromisoformat(at),
        D(cum),
        None if unrealized is None else D(unrealized),
    )


def _codes(reasons: tuple[ar.Reason, ...]) -> list[str]:
    return [reason.code for reason in reasons]


def _written(tmp_path: Path, *records: ar.OperatorRecord) -> arr.RecordsRead:
    """줄을 실제 파일에 덧붙인 뒤 다시 읽는다 — 왕복을 거치지 않는 기대값은 없다."""
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    for record in records:
        arr.append(record, path=path)
    return arr.read(ALIAS, state_dir=tmp_path)


def _release(**overrides: Any) -> ar.MddRelease:
    kwargs: dict[str, Any] = {
        "limits": STOCK_LIMITS,
        "trading_date": D2,
        "reason": "운영자 확인 — 합성",
        "cumulative_realized_krw": D(0),
        "unrealized_krw": D(-3_100_000),
        "previous_peak_krw": D(0),
        "bar_time": time(9, 5),
        "now": NOW,
    }
    kwargs.update(overrides)
    return arr.build_mdd_release(**kwargs)


def _off_ledger(**overrides: Any) -> ar.OffLedgerClose:
    kwargs: dict[str, Any] = {
        "limits": STOCK_LIMITS,
        "trading_date": D3,
        "reason": "mock_flatten — 합성",
        "instrument": INSTRUMENT,
        # 청산의 순간 — 쓰는 순간(NOW 10:00) 전에 닫힌 봉이다(#1331 HIGH).
        "bar_time": time(9, 0),
        "lots": [(D1, 1)],
        "realized_krw": D(0),
        "broker_flat": FLAT,
        "today": TODAY,
        "now": NOW,
    }
    kwargs.update(overrides)
    return arr.build_off_ledger_close(**kwargs)


def _ack(**overrides: Any) -> ar.PastDayAck:
    kwargs: dict[str, Any] = {
        "limits": STOCK_LIMITS,
        "trading_date": D1,
        "reason": "손익을 손으로 셌다 — 합성",
        "flag_reason": ar.PNL_UNKNOWN_DAY,
        "realized_krw": D(-100),
        "today": TODAY,
        "now": NOW,
    }
    kwargs.update(overrides)
    return arr.build_past_day_ack(**kwargs)


# --- 왕복: 쓰기 → 읽기 → 판정 반영 -------------------------------------------


def test_mdd_release_round_trip_reseeds_the_peak(tmp_path: Path) -> None:
    """해제가 적은 다시 잡은 고점이 파일을 지나 판정에 그대로 쓰인다(지시 §4-3)."""
    bars = (_bar(D1, "15:20", 0), _bar(D2, "09:05", 0, -3_100_000))
    locked = ar.verdict(_facts(bars=bars))
    assert _codes(locked.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]

    found = _written(tmp_path, _release())

    assert found.faults == ()
    assert found.records == (
        ar.MddRelease(
            account_alias=ALIAS,
            trading_date=D2,
            reason="운영자 확인 — 합성",
            written_at=NOW.isoformat(timespec="seconds"),
            cumulative_realized_krw=D(0),
            unrealized_krw=D(-3_100_000),
            previous_peak_krw=D(0),
            reseed_peak_krw=D(-3_100_000),
            bar_time=time(9, 5),
        ),
    )
    result = ar.verdict(_facts(bars=bars, records=found.records))
    assert result.limit_reasons == ()
    assert result.numbers.peak == D(-3_100_000)
    assert result.numbers.mdd_release_count == 1
    assert result.numbers.peak_reseed_drift is None
    assert result.state == ar.OPEN_ALLOWED


def test_off_ledger_close_round_trip_closes_the_named_lot(tmp_path: Path) -> None:
    lot = (ar.OpenLot(INSTRUMENT, D1, 1),)
    facts = _facts(evaluated_day=D5, evaluated_at=time(15, 30), open_lots=lot)
    assert _codes(ar.verdict(facts).limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]

    found = _written(tmp_path, _off_ledger())

    assert found.records[0] == ar.OffLedgerClose(
        account_alias=ALIAS,
        trading_date=D3,
        reason="mock_flatten — 합성",
        written_at=NOW.isoformat(timespec="seconds"),
        instrument=INSTRUMENT,
        bar_time=time(9, 0),
        lots=((D1, 1),),
        reconciled=True,
        realized_krw=D(0),
    )
    result = ar.verdict(replace(facts, records=found.records))
    assert result.limit_reasons == ()
    assert result.numbers.oldest_open_lot_holding_days is None


def test_off_ledger_close_round_trip_leaves_an_unnamed_lot_open(
    tmp_path: Path,
) -> None:
    """같은 종목 · 다른 진입일의 lot 은 그 기록이 닫지 않는다(#1327)."""
    facts = _facts(
        evaluated_day=D5,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot(INSTRUMENT, D1, 1),),
    )

    found = _written(tmp_path, _off_ledger(lots=[(D2, 1)]))

    result = ar.verdict(replace(facts, records=found.records))
    assert _codes(result.limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]


def test_epoch_reset_round_trip_restarts_the_drawdown(tmp_path: Path) -> None:
    bars = (_bar(D1, "15:20", 0), _bar(D2, "09:05", 0, -3_100_000))
    facts = _facts(bars=bars)
    assert _codes(ar.verdict(facts).limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]

    found = _written(
        tmp_path,
        arr.build_epoch_reset(
            limits=STOCK_LIMITS,
            trading_date=D3,
            reason="모의 계좌 초기화 — 합성",
            today=TODAY,
            now=NOW,
        ),
    )

    assert found.records == (
        ar.EpochReset(
            account_alias=ALIAS,
            trading_date=D3,
            reason="모의 계좌 초기화 — 합성",
            written_at=NOW.isoformat(timespec="seconds"),
        ),
    )
    result = ar.verdict(replace(facts, records=found.records))
    assert result.limit_reasons == ()
    assert result.state == ar.OPEN_ALLOWED


def test_past_day_ack_round_trip_clears_the_named_reason(tmp_path: Path) -> None:
    facts = _facts(incompleteness=(ar.Incompleteness(ar.PNL_UNKNOWN_DAY, D1),))
    assert ar.verdict(facts).state == ar.UNKNOWN

    found = _written(tmp_path, _ack())

    assert found.records == (
        ar.PastDayAck(
            account_alias=ALIAS,
            trading_date=D1,
            reason="손익을 손으로 셌다 — 합성",
            written_at=NOW.isoformat(timespec="seconds"),
            flag_reason=ar.PNL_UNKNOWN_DAY,
            realized_krw=D(-100),
        ),
    )
    result = ar.verdict(replace(facts, records=found.records))
    assert result.incompleteness_reasons == ()
    assert result.numbers.acknowledged_past_days == (D1,)
    assert result.state == ar.OPEN_ALLOWED


def test_all_four_kinds_survive_one_file(tmp_path: Path) -> None:
    found = _written(
        tmp_path,
        _release(),
        _off_ledger(),
        arr.build_epoch_reset(
            limits=STOCK_LIMITS, trading_date=D1, reason="합성", today=TODAY, now=NOW
        ),
        _ack(),
    )

    assert found.faults == ()
    assert [record.KIND for record in found.records] == list(arr.KINDS)


# --- 거부 -------------------------------------------------------------------


def test_a_missing_file_is_no_records_and_no_fault(tmp_path: Path) -> None:
    found = arr.read(ALIAS, state_dir=tmp_path)

    assert found.records == ()
    assert found.faults == ()
    assert found.incompleteness == ()


@pytest.mark.parametrize("alias", ["", "../escape", "Stock-Mock", "stock mock", "-x"])
def test_an_alias_that_is_not_a_plain_name_is_refused(alias: str) -> None:
    with pytest.raises(arr.RecordRefused, match="별칭"):
        arr.records_path(alias, state_dir=Path("/nowhere"))


def test_a_release_on_an_unlocked_account_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="풀 것이 없다"):
        _release(unrealized_krw=D(-2_999_999))


def test_a_release_at_the_limit_is_accepted() -> None:
    """«도달» 은 측정값 ≥ 한도 다 — 같으면 잠겨 있다(설계 §4.1)."""
    assert _release(unrealized_krw=-LIMIT).reseed_peak_krw == -LIMIT


@pytest.mark.parametrize(
    "field", ["cumulative_realized_krw", "unrealized_krw", "previous_peak_krw"]
)
def test_a_release_without_a_value_is_refused(field: str) -> None:
    with pytest.raises(arr.RecordRefused, match="값이 없다"):
        _release(**{field: None})


def test_a_release_with_a_non_finite_value_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="유한한 수가 아니다"):
        _release(unrealized_krw=D("-Infinity"))


def test_a_release_without_a_reason_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="사유가 비어 있다"):
        _release(reason="   ")


@pytest.mark.parametrize(
    ("flat", "expected"),
    [
        (None, "종료 점검을 읽지 못했다"),
        (arr.BrokerFlat(False, "stock-r1-20261214 종료 점검 not_flat"), "not_flat"),
        (arr.BrokerFlat(False, "stock-r1-20261214 에 종료 점검 기록이 없다"), "없다"),
    ],
    ids=["unreadable", "not-flat", "missing"],
)
def test_off_ledger_close_needs_a_flat_broker_on_a_realized_account(
    flat: arr.BrokerFlat | None, expected: str
) -> None:
    with pytest.raises(arr.RecordRefused, match=expected):
        _off_ledger(broker_flat=flat)


def test_off_ledger_close_on_a_hypothetical_account_is_unreconciled() -> None:
    """선물에는 물어볼 브로커가 없다 — 받되 «대조 없음» 으로 적는다(지시 §4-6)."""
    record = _off_ledger(limits=FUTURES_LIMITS, broker_flat=None)

    assert record.account_alias == FUTURES_ALIAS
    assert record.reconciled is False


def test_off_ledger_close_without_a_lot_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="아무것도 닫지 않는다"):
        _off_ledger(lots=[])


def test_off_ledger_close_with_a_lot_entered_after_the_record_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="보다 뒤다"):
        _off_ledger(lots=[(D4, 1)])


def test_off_ledger_close_with_the_same_entry_day_twice_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="두 번 있다"):
        _off_ledger(lots=[(D1, 1), (D1, 2)])


@pytest.mark.parametrize("quantity", [0, -1])
def test_off_ledger_close_with_a_non_positive_quantity_is_refused(
    quantity: int,
) -> None:
    with pytest.raises(arr.RecordRefused, match="1 이상의 정수가 아니다"):
        _off_ledger(lots=[(D1, quantity)])


def test_off_ledger_close_without_an_instrument_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="종목이 비어 있다"):
        _off_ledger(instrument=" ")


def test_off_ledger_close_on_a_realized_account_needs_the_realized_amount() -> None:
    """금액 없는 기록은 그 날을 PNL_UNKNOWN_DAY 로 두므로 쓰는 자리에서 받는다(#1330)."""
    with pytest.raises(arr.RecordRefused, match="--realized 가 없다"):
        _off_ledger(realized_krw=None)


def test_off_ledger_close_on_a_hypothetical_account_may_omit_the_amount() -> None:
    record = _off_ledger(limits=FUTURES_LIMITS, broker_flat=None, realized_krw=None)

    assert record.realized_krw is None


@pytest.mark.parametrize("value", [D("0.5"), D("-1.5")])
def test_off_ledger_close_amount_that_is_not_whole_won_is_refused(
    value: Decimal,
) -> None:
    with pytest.raises(arr.RecordRefused, match="원 단위 정수가 아니다"):
        _off_ledger(realized_krw=value)


def test_a_lot_the_ledger_does_not_hold_is_refused() -> None:
    """원장에 없는 lot 은 아무것도 닫지 않는다 — 운영자는 닫혔다고 읽는다(#1330)."""
    with pytest.raises(arr.RecordRefused, match="원장에 0 개뿐이다"):
        _off_ledger(ledger=[(D2, 1)])


def test_a_lot_the_ledger_holds_fewer_of_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="원장에 1 개뿐이다"):
        _off_ledger(lots=[(D1, 2)], ledger=[(D1, 1)])


def test_a_lot_the_ledger_holds_whole_is_accepted() -> None:
    """원장의 lot 을 통째로 닫는 수량만 받는다 — 2 주 lot 은 2 로 이름 붙인다."""
    record = _off_ledger(lots=[(D1, 2)], ledger=[(D1, 2), (D2, 1)])

    assert record.lots == ((D1, 2),)


def test_two_lots_of_the_same_entry_day_are_closed_by_one_merged_row() -> None:
    """원장은 lot 마다 한 줄이고 기록은 진입일마다 한 줄 — 합친 수량이 둘을 통째로 닫는다."""
    record = _off_ledger(lots=[(D1, 2)], ledger=[(D1, 1), (D1, 1)])

    assert record.lots == ((D1, 2),)


def test_a_partial_lot_is_refused_even_though_the_ledger_holds_enough() -> None:
    """#1331 MEDIUM-2 — 수량이 lot 을 통째로 덮지 못하면 닫히는 것은 0 개다.

    그런 기록은 ``still_open_lots`` 가 그 lot 을 열린 채 두므로(#1327) 아무것도 닫지
    않으면서 금액만 누적 실현에 들어간다 — 열린 lot 의 미실현과 그 손익이 함께 세어진다.
    이전 라운드까지는 «원장에 2 개 있으니 1 개는 닫을 수 있다» 로 받아들였다.
    """
    with pytest.raises(arr.RecordRefused, match="통째로 닫지 않는다") as refused:
        _off_ledger(lots=[(D1, 1)], realized_krw=D(-5_000), ledger=[(D1, 2), (D2, 1)])

    assert "닫히는 것은 0 개뿐이고" in str(refused.value)
    assert "2026-12-10:2 · 2026-12-11:1" in str(refused.value)


def test_a_stored_partial_lot_leaves_the_account_unknown() -> None:
    """손으로 고친 줄 — 금액은 세어 두고 그 계좌를 ``UNKNOWN`` 에 둔다(MEDIUM-2 읽기 쪽).

    쓰기를 막아도 파일은 손으로 고칠 수 있다. lot 이 열린 채 남는데 −5,000 이 조용히
    세어지면 한도가 그만큼 틀어진 채 판정이 통과한다.
    """
    partial = ar.OffLedgerClose(
        account_alias=ALIAS,
        trading_date=D1,
        reason="손으로 고친 줄 — 합성",
        written_at=NOW.isoformat(timespec="seconds"),
        instrument=INSTRUMENT,
        bar_time=time(15, 20),
        lots=((D1, 1),),
        realized_krw=D(-5_000),
    )
    facts = _facts(
        bars=(_bar(D1, "15:20", 0), _bar(D3, "09:05", 0)),
        unrealized_at_day_start=D(0),
        open_lots=(ar.OpenLot(INSTRUMENT, D1, 2),),
        records=(partial,),
    )

    verdict = ar.verdict(facts)

    assert _codes(verdict.incompleteness_reasons) == [ar.OFF_LEDGER_LOTS_UNMATCHED]
    assert "005930 2026-12-10 진입" in verdict.incompleteness_reasons[0].detail
    # 금액은 지우지 않는다 — 원장 밖의 손실을 0 으로 읽지 않는다.
    assert verdict.numbers.drawdown_path_max == D(5_000)
    assert verdict.numbers.oldest_open_lot_holding_days == 3
    assert verdict.state == ar.UNKNOWN


def test_a_stored_close_of_a_lot_the_ledger_no_longer_holds_is_not_a_flag() -> None:
    """원장이 뒤늦게 같은 lot 을 닫은 기록은 틀린 줄이 아니라 지난 줄이다."""
    facts = _facts(
        bars=(_bar(D1, "15:20", 0), _bar(D3, "09:05", 0)),
        unrealized_at_day_start=D(0),
        open_lots=(),
        records=(_off_ledger(lots=[(D1, 1)]),),
    )

    assert ar.verdict(facts).incompleteness_reasons == ()


def test_the_ledger_lots_drop_what_an_earlier_record_already_closed() -> None:
    """``--from-ledger`` 가 읽는 목록 — 이미 쓴 기록을 A2 와 같은 규칙으로 뺀다.

    lot 마다 한 줄이다(#1331 MEDIUM-2): 같은 날 진입한 lot 이 둘이면 운영자가 그 경계를
    봐야 한다. 판정 시각보다 뒤의 청산은 아직 일어나지 않았으므로 빼지 않는다.
    """
    facts = _facts(
        open_lots=(
            ar.OpenLot(INSTRUMENT, D1, 2),
            ar.OpenLot(INSTRUMENT, D2, 1),
            ar.OpenLot("000660", D1, 5),
        )
    )

    assert arr.ledger_lots(facts, (), instrument=INSTRUMENT) == ((D1, 2), (D2, 1))
    assert arr.ledger_lots(
        facts, (_off_ledger(lots=[(D1, 2)]),), instrument=INSTRUMENT
    ) == ((D2, 1),)
    later = replace(_off_ledger(lots=[(D1, 2)]), bar_time=time(11, 0))
    assert arr.ledger_lots(facts, (later,), instrument=INSTRUMENT) == (
        (D1, 2),
        (D2, 1),
    )
    assert arr.ledger_lots(facts, (), instrument="000660") == ((D1, 5),)


def test_the_realized_amount_survives_the_round_trip(tmp_path: Path) -> None:
    found = _written(tmp_path, _off_ledger(realized_krw=D(-12_345)))

    assert found.faults == ()
    stored = found.records[0]
    assert isinstance(stored, ar.OffLedgerClose)
    assert stored.realized_krw == D(-12_345)


def test_an_off_ledger_line_without_the_amount_key_is_a_fault(tmp_path: Path) -> None:
    """옛 모양(``realized_krw`` 키가 없는 줄)은 조용히 0 이 되지 않는다 — 결함이다."""
    payload: dict[str, Any] = json.loads(arr.to_line(_off_ledger()))
    del payload["realized_krw"]
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert found.records == ()
    assert "realized_krw" in found.faults[0].detail
    assert [flag.reason for flag in found.incompleteness] == [
        ar.OPERATOR_RECORD_UNREADABLE
    ]


def test_an_epoch_reset_in_the_future_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="뒤다"):
        arr.build_epoch_reset(
            limits=STOCK_LIMITS,
            trading_date=D5,
            reason="합성",
            today=D3,
            now=NOW,
        )


@pytest.mark.parametrize("day", [TODAY, D5], ids=["today", "future"])
def test_an_ack_for_today_or_later_is_refused(day: date) -> None:
    with pytest.raises(arr.RecordRefused, match="지난 날이 아니다"):
        _ack(trading_date=day)


def test_an_ack_for_a_reason_outside_the_set_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="승인할 수 있는 사유가 아니다"):
        _ack(flag_reason="LIVE_LEAF_UNRESOLVED_SEND")


@pytest.mark.parametrize("value", [D("-100.5"), D("NaN")])
def test_an_ack_whose_value_is_not_whole_won_is_refused(value: Decimal) -> None:
    with pytest.raises(arr.RecordRefused, match="원 단위 정수가 아니다"):
        _ack(realized_krw=value)


def test_a_second_ack_for_the_same_day_and_reason_is_refused(tmp_path: Path) -> None:
    """A2 는 둘을 모호함으로 읽어 그 계좌를 UNKNOWN 으로 둔다 — 쓰기에서 막는다."""
    found = _written(tmp_path, _ack())

    with pytest.raises(arr.RecordRefused, match="이미 있다"):
        _ack(existing=found.records)


def test_an_ack_for_another_reason_on_the_same_day_is_accepted(tmp_path: Path) -> None:
    found = _written(tmp_path, _ack())

    record = _ack(existing=found.records, flag_reason=ar.SESSION_END_CHECK_MISSING)

    assert record.flag_reason == ar.SESSION_END_CHECK_MISSING


# --- 읽지 못한 줄 → 불완전 표지 → UNKNOWN -----------------------------------


def _line(**overrides: Any) -> str:
    payload: dict[str, Any] = json.loads(arr.to_line(_ack()))
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("{not json", "JSON 이 아니다"),
        ("[]", "JSON 객체가 아니다"),
        ("   ", "빈 줄이다"),
        (_line(schema="tos-account-risk-records/2"), "schema 가"),
        (_line(kind="MDD_RELEAS"), "모르는 kind"),
        (_line(account_alias="futures-synthetic"), "계좌 별칭이"),
        (_line(surprise=1), "모르는 키"),
        (_line(reason=""), "reason 가 비어"),
        (_line(trading_date="2026-13-01"), "YYYY-MM-DD"),
        (_line(written_at="어제"), "ISO 시각이 아니다"),
        (_line(realized_krw=-100), "금액 문자열이 아니다"),
        (_line(realized_krw="x"), "수가 아니다"),
        (_line(flag_reason="NOPE"), "승인할 수 있는 사유가 아니다"),
    ],
)
def test_an_unreadable_line_is_a_fault_not_a_skip(
    tmp_path: Path, line: str, expected: str
) -> None:
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(line + "\n", encoding="utf-8")

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert found.records == ()
    assert len(found.faults) == 1
    assert expected in found.faults[0].detail
    assert found.faults[0].line_no == 1


def test_a_missing_kind_specific_key_is_a_fault(tmp_path: Path) -> None:
    payload: dict[str, Any] = json.loads(arr.to_line(_ack()))
    del payload["realized_krw"]
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert "['realized_krw'] 가 없다" in found.faults[0].detail


def test_a_fault_becomes_incompleteness_and_the_account_is_unknown(
    tmp_path: Path,
) -> None:
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    arr.append(_ack(), path=path)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{broken\n")

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert len(found.records) == 1
    result = ar.verdict(
        _facts(records=found.records, incompleteness=found.incompleteness)
    )
    assert _codes(result.incompleteness_reasons) == [ar.OPERATOR_RECORD_UNREADABLE]
    assert str(path) in result.incompleteness_reasons[0].detail
    assert result.state == ar.UNKNOWN
    assert result.exit_allowed is True


def test_a_bad_lot_entry_is_a_fault(tmp_path: Path) -> None:
    payload: dict[str, Any] = json.loads(arr.to_line(_off_ledger()))
    payload["lots"] = [{"entry_trading_date": "2026-12-10"}]
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert "lots 의 항목 키가" in found.faults[0].detail


def test_an_unreadable_file_is_a_fault(tmp_path: Path) -> None:
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.mkdir()

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert found.faults[0].line_no == 0
    assert "파일을 읽지 못했다" in found.faults[0].detail


# --- 추가 전용 · dry-run ----------------------------------------------------


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    path = arr.records_path(ALIAS, state_dir=tmp_path)

    text = arr.write_record(_ack(), path=path, write=False)

    assert "dry-run" in text
    assert not path.exists()
    assert not path.parent.exists()


def test_the_write_flag_appends_the_same_line_the_dry_run_showed(
    tmp_path: Path,
) -> None:
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    record = _ack()
    planned = arr.write_record(record, path=path, write=False)

    arr.write_record(record, path=path, write=True)

    assert arr.to_line(record) in planned
    assert path.read_text(encoding="utf-8") == arr.to_line(record) + "\n"


def test_appending_never_rewrites_the_earlier_bytes(tmp_path: Path) -> None:
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    arr.append(_ack(), path=path)
    before = path.read_bytes()

    arr.append(_release(), path=path)
    arr.append(_off_ledger(), path=path)

    after = path.read_bytes()
    assert after.startswith(before)
    assert after.count(b"\n") == 3
    assert arr.read(ALIAS, state_dir=tmp_path).faults == ()


def test_one_record_is_one_o_append_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """겹친 두 명령이 서로의 줄을 자르지 않는 조건 — O_APPEND 의 write 한 번이다."""
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    real_open, real_write = os.open, os.write
    opened: list[int] = []
    written: list[bytes] = []

    def spy_open(target: Any, flags: int, *rest: Any) -> int:
        if target == path:
            opened.append(flags)
        return real_open(target, flags, *rest)

    def spy_write(fd: int, data: bytes) -> int:
        written.append(data)
        return real_write(fd, data)

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "write", spy_write)
    arr.append(_ack(), path=path)

    assert len(opened) == 1
    assert opened[0] & os.O_APPEND
    assert written == [(arr.to_line(_ack()) + "\n").encode("utf-8")]


def test_the_file_and_its_directory_are_private(tmp_path: Path) -> None:
    path = arr.records_path(ALIAS, state_dir=tmp_path)

    arr.append(_ack(), path=path)

    assert path.stat().st_mode & 0o777 == arr.PRIVATE_FILE_MODE
    assert path.parent.stat().st_mode & 0o777 == arr.PRIVATE_DIR_MODE


def test_no_record_line_carries_an_account_number(tmp_path: Path) -> None:
    """SAFETY: 계좌 번호가 줄에 섞이면 공개 저장소 · 화면으로 흐른다"""
    found = _written(tmp_path, _release(), _off_ledger(), _ack())
    text = Path(found.path).read_text(encoding="utf-8")

    assert "account_no" not in text
    assert STOCK_LIMITS.account_env_key not in text
    assert all(line.count('"account_alias"') == 1 for line in text.splitlines())


# --- 브로커 평탄 게이트 -----------------------------------------------------


def _tenant_tree(tmp_path: Path) -> Path:
    config_dir = tmp_path / "tos_runtime"
    tree = config_dir / TREE
    tree.mkdir(parents=True)
    (tree / "RENDER.yaml").write_text(
        f'tree_id: "{TREE}"\nmarket: "stock"\ninstrument:\n  pattern: "{INSTRUMENT}"\n',
        encoding="utf-8",
    )
    return config_dir


def _session(
    state_dir: Path, *, name: str, tree_id: str, outcome: str | None, stamp: str
) -> Path:
    session = state_dir / "cp3-sessions" / name
    session.mkdir(parents=True)
    (session / "session.log").write_text(
        f"{stamp} === RENDER tree={tree_id} direction=LONG\n", encoding="utf-8"
    )
    if outcome is not None:
        (session / "session_end_check.json").write_text(
            json.dumps({"schema": "tos-cp3-session-end-check/1", "outcome": outcome}),
            encoding="utf-8",
        )
    return session


def _cfg(state_dir: Path) -> status_board.BoardConfig:
    return replace(status_board.load_config(), state_dir=state_dir)


def _flat_state(tmp_path: Path, **session: Any) -> arr.BrokerFlat:
    state_dir = tmp_path / "state"
    _session(state_dir, **session)
    return arr.broker_flat_state(
        INSTRUMENT,
        limits=STOCK_LIMITS,
        cfg=_cfg(state_dir),
        config_dir=_tenant_tree(tmp_path),
    )


@pytest.mark.parametrize(
    ("outcome", "flat"),
    [("flat", True), ("not_flat", False), ("unknown", False)],
)
def test_the_flat_gate_reads_the_last_sessions_end_check(
    tmp_path: Path, outcome: str, flat: bool
) -> None:
    state = _flat_state(
        tmp_path,
        name="stock-r1-20261214",
        tree_id=TREE,
        outcome=outcome,
        stamp="2026-12-14 08:53:05",
    )

    assert state.flat is flat
    assert outcome in state.detail


def test_a_last_session_without_an_end_check_is_not_flat(tmp_path: Path) -> None:
    """없는 기록은 일치가 아니다 — 그 세션이 그 뒤에 샀을 수 있다(설계 §9-7)."""
    state = _flat_state(
        tmp_path,
        name="stock-r1-20261214",
        tree_id=TREE,
        outcome=None,
        stamp="2026-12-14 08:53:05",
    )

    assert state.flat is False
    assert "종료 점검 기록이 없다" in state.detail


def test_the_newest_session_wins_over_an_older_flat_one(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    _session(
        state_dir,
        name="stock-r1-20261211",
        tree_id=TREE,
        outcome="flat",
        stamp="2026-12-11 08:53:05",
    )
    _session(
        state_dir,
        name="stock-r1-20261214",
        tree_id=TREE,
        outcome="not_flat",
        stamp="2026-12-14 08:53:05",
    )

    state = arr.broker_flat_state(
        INSTRUMENT,
        limits=STOCK_LIMITS,
        cfg=_cfg(state_dir),
        config_dir=_tenant_tree(tmp_path),
    )

    assert state.flat is False
    assert "20261214" in state.detail


def test_the_tenth_restart_wins_over_the_ninth(tmp_path: Path) -> None:
    """같은 날 · 같은 시작 시각이면 재시작 번호로 센다 — 이름순이면 r9 가 r10 을 이긴다."""
    state_dir = tmp_path / "state"
    for name, outcome in (
        ("stock-r9-20261214", "flat"),
        ("stock-r10-20261214", "not_flat"),
    ):
        _session(
            state_dir,
            name=name,
            tree_id=TREE,
            outcome=outcome,
            stamp="2026-12-14 08:53:05",
        )

    state = arr.broker_flat_state(
        INSTRUMENT,
        limits=STOCK_LIMITS,
        cfg=_cfg(state_dir),
        config_dir=_tenant_tree(tmp_path),
    )

    assert state.flat is False
    assert "stock-r10-20261214" in state.detail


def test_another_tenants_session_is_not_this_instruments_evidence(
    tmp_path: Path,
) -> None:
    with pytest.raises(arr.RecordRefused, match="tenant 세션이 없다"):
        _flat_state(
            tmp_path,
            name="long-20261214",
            tree_id="cp3-setup-d-long",
            outcome="flat",
            stamp="2026-12-14 08:53:05",
        )


def test_an_instrument_no_tenant_of_the_account_declares_is_refused(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    (state_dir / "cp3-sessions").mkdir(parents=True)

    with pytest.raises(arr.RecordRefused, match="선언한 트리가 없다"):
        arr.broker_flat_state(
            "000660",
            limits=STOCK_LIMITS,
            cfg=_cfg(state_dir),
            config_dir=_tenant_tree(tmp_path),
        )


def test_an_unreadable_sessions_root_is_refused(tmp_path: Path) -> None:
    with pytest.raises(arr.RecordRefused, match="세션 루트를 읽지 못했다"):
        arr.broker_flat_state(
            INSTRUMENT,
            limits=STOCK_LIMITS,
            cfg=_cfg(tmp_path / "absent"),
            config_dir=_tenant_tree(tmp_path),
        )


# --- CLI --------------------------------------------------------------------


def test_the_cli_lists_an_empty_account(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from cli.main import cli

    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "account-risk",
            "records",
            "--account",
            ALIAS,
            "--state-dir",
            str(tmp_path),
            "--json",
        ],
    )

    assert result.exit_code == 0, result.output
    document = json.loads(result.output)
    assert document["schema"] == arr.SCHEMA
    assert document["records"] == []
    assert document["faults"] == []


def test_the_cli_lists_a_written_record_and_reports_a_fault(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from cli.main import cli

    path = arr.records_path(ALIAS, state_dir=tmp_path)
    arr.append(_ack(), path=path)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{broken\n")

    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "account-risk",
            "records",
            "--account",
            ALIAS,
            "--state-dir",
            str(tmp_path),
        ],
    )

    # SAFETY: 읽지 못한 줄이 0 으로 나오면 그 계좌가 UNKNOWN 인 것을 아무도 보지 않는다
    assert result.exit_code == 1, result.output
    assert ar.PNL_UNKNOWN_DAY in result.output
    assert ar.OPERATOR_RECORD_UNREADABLE in result.output


def test_the_cli_record_command_is_dry_run_by_default(tmp_path: Path) -> None:
    """출하 설정의 `stock-mock` 으로 한 번 지난다 — 쓰지는 않는다."""
    from click.testing import CliRunner

    from cli.main import cli

    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "account-risk",
            "record",
            "epoch-reset",
            "--account",
            ALIAS,
            "--date",
            "2026-12-01",
            "--reason",
            "합성 시험 — 쓰지 않는다",
            "--state-dir",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "dry-run" in result.output
    assert not arr.records_path(ALIAS, state_dir=tmp_path).exists()


def test_the_cli_refuses_an_account_the_config_does_not_name(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from cli.main import cli

    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "account-risk",
            "record",
            "epoch-reset",
            "--account",
            "no-such-account",
            "--date",
            "2026-12-01",
            "--reason",
            "합성",
            "--state-dir",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 2, result.output
    assert "항목이 없다" in result.output


def test_the_cli_past_day_ack_prints_the_multi_reason_note(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from cli.main import cli

    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "account-risk",
            "record",
            "past-day-ack",
            "--account",
            ALIAS,
            "--date",
            "2026-12-01",
            "--reason",
            "합성",
            "--flag-reason",
            ar.PNL_UNKNOWN_DAY,
            "--realized",
            "-100",
            "--state-dir",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0, result.output
    assert arr.MULTI_ACK_NOTE in result.output


# --- 1차 리뷰(PR #1328) 회귀 -------------------------------------------------


def test_off_ledger_close_dated_after_today_is_refused() -> None:
    """HIGH-1 입력 A — 아직 열리지도 않은 lot 을 미리 닫는 기록(오늘 12-14)."""
    with pytest.raises(arr.RecordRefused, match=r"오늘\(2026-12-14\) 뒤다"):
        _off_ledger(trading_date=date(2026, 12, 28), lots=[(date(2026, 12, 16), 10)])


def test_a_future_dated_record_would_have_hidden_the_later_lot() -> None:
    """거부가 막는 것 — 그 기록이 있으면 12-28 마감 뒤에도 보유 기한이 보이지 않는다."""
    entry, day = date(2026, 12, 16), date(2026, 12, 28)
    facts = _facts(
        evaluated_day=day,
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot(INSTRUMENT, entry, 10),),
    )
    assert _codes(ar.verdict(facts).limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]

    hidden = ar.OffLedgerClose(
        account_alias=ALIAS,
        trading_date=day,
        reason="앞날에 쓴 기록 — 합성",
        written_at=NOW.isoformat(timespec="seconds"),
        instrument=INSTRUMENT,
        bar_time=time(15, 30),
        lots=((entry, 10),),
        realized_krw=D(0),
    )

    assert ar.verdict(replace(facts, records=(hidden,))).state == ar.OPEN_ALLOWED


def test_off_ledger_close_cannot_close_a_lot_opened_after_the_flat_proof() -> None:
    """HIGH-1 입력 B — 마지막 평탄은 12-11 인데 12-14 에 진입한 lot 을 닫으려 한다."""
    proof = arr.BrokerFlat(True, "stock-r1-20261211 종료 점검 flat", trading_day=D2)

    with pytest.raises(arr.RecordRefused, match=r"평탄 증명일 2026-12-11 보다 뒤다"):
        _off_ledger(trading_date=D3, lots=[(D3, 10), (D2, 5)], broker_flat=proof)


def test_a_lot_opened_after_the_proof_would_have_hidden_the_holding_limit() -> None:
    """거부가 막는 것 — 그 세션이 산 10 주가 보유 기한에서 사라진다."""
    facts = _facts(
        evaluated_day=date(2026, 12, 18),
        evaluated_at=time(15, 30),
        open_lots=(ar.OpenLot(INSTRUMENT, D3, 10),),
    )
    assert _codes(ar.verdict(facts).limit_reasons) == [ar.HOLDING_LIMIT_EXCEEDED]

    hidden = ar.OffLedgerClose(
        account_alias=ALIAS,
        trading_date=D3,
        reason="증명 뒤의 lot 을 닫는 기록 — 합성",
        written_at=NOW.isoformat(timespec="seconds"),
        instrument=INSTRUMENT,
        bar_time=time(15, 30),
        lots=((D3, 10), (D2, 5)),
        realized_krw=D(0),
    )

    assert ar.verdict(replace(facts, records=(hidden,))).state == ar.OPEN_ALLOWED


def test_a_flat_proof_without_a_trading_day_is_refused() -> None:
    with pytest.raises(arr.RecordRefused, match="어디까지 증명됐는지 모른다"):
        _off_ledger(broker_flat=arr.BrokerFlat(True, "거래일 없는 증명"))


def test_a_flat_proof_dated_after_today_is_refused() -> None:
    proof = arr.BrokerFlat(True, "앞날의 세션", trading_day=D5)

    with pytest.raises(arr.RecordRefused, match=r"거래일 2026-12-16 가 오늘"):
        _off_ledger(trading_date=D3, lots=[(D1, 1)], broker_flat=proof)


def test_a_hypothetical_account_still_refuses_a_future_date() -> None:
    with pytest.raises(arr.RecordRefused, match="오늘"):
        _off_ledger(
            limits=FUTURES_LIMITS,
            broker_flat=None,
            trading_date=D5,
            lots=[(D5, 1)],
        )


def test_the_cli_refuses_a_future_dated_off_ledger_close(tmp_path: Path) -> None:
    """HIGH-1 의 CLI 경로 — futures-synthetic 은 대조가 없어도 날짜로 막힌다.

    #1331 뒤로는 «청산의 순간» 을 재는 자리가 먼저 거부한다(앞날에는 닫힌 봉이 없다).
    막는 것은 같다 — 그 날짜의 기록은 쓰이지 않는다.
    """
    from click.testing import CliRunner

    from cli.main import cli

    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "account-risk",
            "record",
            "off-ledger-close",
            "--account",
            FUTURES_ALIAS,
            "--date",
            "2027-03-01",
            "--reason",
            "합성",
            "--instrument",
            "101W12",
            "--lot",
            "2027-02-20:1",
            "--state-dir",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 2, result.output
    assert "2027-03-01 에 닫힌 봉이 없다" in result.output
    assert not arr.records_path(FUTURES_ALIAS, state_dir=tmp_path).exists()


def test_a_release_without_a_bar_time_is_refused() -> None:
    """HIGH-2 / M2 — 시각 없는 해제는 그 날 첫 봉부터 다시 세어 곧바로 무효다."""
    with pytest.raises(arr.RecordRefused, match="--bar-time"):
        _release(bar_time=None)


@pytest.mark.parametrize(
    ("trading_date", "bar_time"),
    [(D3, time(15, 30)), (date(2027, 1, 5), time(9, 5))],
    ids=["later-bar-today", "future-day"],
)
def test_a_release_after_the_moment_of_writing_is_refused(
    trading_date: date, bar_time: time
) -> None:
    with pytest.raises(arr.RecordRefused, match="쓰는 순간"):
        _release(trading_date=trading_date, bar_time=bar_time)


@pytest.mark.parametrize(
    ("bar_time", "now", "closed"),
    [
        (time(9, 59), NOW, True),
        (time(10, 0), NOW, False),
        (time(10, 0), NOW.replace(second=30), False),
        (time(10, 0), NOW.replace(minute=1), True),
    ],
    ids=["closed-minute", "open-minute", "mid-minute", "just-closed"],
)
def test_a_release_on_a_minute_that_is_still_open_is_refused(
    bar_time: time, now: datetime, closed: bool
) -> None:
    """1 분봉은 시각 + 60 초에 닫힌다 — 열린 분의 값으로는 해제하지 않는다(#1330 5 번)."""
    if closed:
        assert (
            _release(trading_date=D3, bar_time=bar_time, now=now).bar_time == bar_time
        )
        return
    with pytest.raises(arr.RecordRefused, match="아직 닫히지 않았다"):
        _release(trading_date=D3, bar_time=bar_time, now=now)


def test_a_release_takes_the_path_maximum_not_the_recovered_point_value() -> None:
    """#1330 2 번: 준 시점 값이 회복돼도 한 번 잠긴 계좌는 풀 수 있다.

    12-14 09:05 에 미실현 −3,100,000(낙폭 3,100,000 ≥ 한도 3,000,000)으로 잠겼고 15:20
    봉에서 평가가 0 으로 돌아왔다. 준 시점 값만 보면 «풀 것이 없다» 가 되어 그 계좌는
    영구히 잠긴다 — :func:`release_inputs` 가 판정의 봉 경로 최대값을 준다.
    """
    facts = _facts(
        evaluated_at=time(15, 30),
        # 그날 시작부터 들고 있던 평가 손실이다 — 그 날 손실은 0 이고 낙폭만 남는다.
        unrealized_at_day_start=D(-3_100_000),
        bars=(_bar(D3, "09:05", 0, -3_100_000), _bar(D3, "15:20", 0, 0)),
    )
    judged = ar.verdict(facts)
    assert _codes(judged.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]

    anchor, drawdown = arr.release_inputs(judged=judged, facts=facts, trading_date=D3)

    assert (anchor.trading_date, anchor.bar_time) == (D3, time(15, 20))
    assert anchor.cumulative_realized_krw == D(0)
    assert anchor.unrealized_krw == D(0)
    assert anchor.previous_peak_krw == D(0)
    assert drawdown == D(3_100_000)

    written = NOW.replace(hour=15, minute=30)
    record = _release(
        trading_date=anchor.trading_date,
        bar_time=anchor.bar_time,
        cumulative_realized_krw=anchor.cumulative_realized_krw,
        unrealized_krw=anchor.unrealized_krw,
        previous_peak_krw=anchor.previous_peak_krw,
        drawdown_krw=drawdown,
        now=written,
    )
    assert record.reseed_peak_krw == D(0)
    # 같은 값을 준 시점 값으로만 재면 거부다 — 그것이 영구 잠금이었다.
    with pytest.raises(arr.RecordRefused, match="풀 것이 없다"):
        _release(
            trading_date=anchor.trading_date,
            bar_time=anchor.bar_time,
            cumulative_realized_krw=anchor.cumulative_realized_krw,
            unrealized_krw=anchor.unrealized_krw,
            previous_peak_krw=anchor.previous_peak_krw,
            now=written,
        )


def test_a_release_on_facts_with_a_gap_is_refused() -> None:
    """못 잰 사실 위의 해제는 낙폭을 모르는 채 기준 자본의 10% 를 다시 연다."""
    facts = _facts(
        evaluated_at=time(15, 30),
        unrealized_at_day_start=D(0),
        bars=(_bar(D3, "09:05", 0, -3_100_000), _bar(D3, "15:20", 0, None)),
        incompleteness=(ar.Incompleteness(reason=ar.MARK_STALE, trading_date=D3),),
    )

    with pytest.raises(arr.RecordRefused, match="사실이 불완전하다"):
        arr.release_inputs(facts=facts, judged=ar.verdict(facts), trading_date=D3)


def test_a_release_timed_after_the_write_would_have_hidden_the_drawdown() -> None:
    """HIGH-2 거부가 막는 것 — 11:30 에 쓰고 15:30 을 적으면 11:00 의 낙폭이 가려진다."""
    bars = (
        # U₀ 는 직전 거래일 마지막 봉의 미실현이다(설계 §4.2) — 어제 이미 −7,000,000 을
        # 들고 있었으므로 그 날의 일 손실은 0 이고 이 시험은 낙폭만 본다.
        _bar(D2, "15:20", 0, -7_000_000),
        _bar(D3, "10:00", 0, -3_100_000),
        _bar(D3, "11:00", 0, -7_000_000),
    )
    facts = _facts(bars=bars, unrealized_at_day_start=D(-7_000_000))
    honest = _release(
        trading_date=D3, bar_time=time(10, 0), now=NOW.replace(hour=11, minute=30)
    )
    hidden = replace(honest, bar_time=time(15, 30))

    denied = ar.verdict(replace(facts, records=(honest,)))
    assert _codes(denied.limit_reasons) == [ar.MAX_DRAWDOWN_LIMIT]
    assert denied.limit_reasons[0].measured == D(3_900_000)

    assert ar.verdict(replace(facts, records=(hidden,))).state == ar.OPEN_ALLOWED


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("cumulative_realized_krw", D("-0.5")),
        ("unrealized_krw", D("-3100000.5")),
        ("previous_peak_krw", D("0.5")),
    ],
)
def test_a_release_amount_keeps_what_is_under_one_won(
    field: str, value: Decimal
) -> None:
    """#1330 2 번으로 **바뀐 기대값**: 해제 금액은 도구가 재서 준다.

    봉 경로의 누적 실현은 비용 율을 뺀 값이라 원 단위가 아니다(예: −2,156.7). 여기서
    원 단위로 끊으면 기록의 축이 그 경로와 갈려 해제 뒤의 낙폭이 그만큼 틀린다. 운영자가
    타이프하는 금액(``PAST_DAY_ACK --realized``)은 그대로 원 단위 정수다 —
    :func:`test_an_ack_whose_value_is_not_whole_won_is_refused`.
    """
    record = _release(**{field: value})

    assert getattr(record, field) == value


def test_the_release_refusal_says_it_used_the_supplied_point_values() -> None:
    """M1 · M4 는 A3 통합으로 미룬다 — 거부 문구가 무엇으로 쟀는지 말한다."""
    with pytest.raises(arr.RecordRefused, match="준 시점 2026-12-11 09:05 의 값으로만"):
        _release(unrealized_krw=D(-1))


@pytest.mark.parametrize("broken", ["non-utf8", "empty", "no-tree-id"])
def test_an_unattributable_session_from_the_proof_day_on_is_not_flat(
    tmp_path: Path, broken: str
) -> None:
    """M3 — 증명일 이후의 귀속 못 한 세션이 있으면 더 오래된 평탄으로 떨어지지 않는다."""
    state_dir = tmp_path / "state"
    _session(
        state_dir,
        name="stock-r1-20261211",
        tree_id=TREE,
        outcome="flat",
        stamp="2026-12-11 08:53:05",
    )
    log = state_dir / "cp3-sessions" / "stock-r1-20261214" / "session.log"
    log.parent.mkdir(parents=True)
    if broken == "non-utf8":
        log.write_bytes(b"\xff\xfe 2026-12-14 08:53:05 === RENDER\n")
    elif broken == "empty":
        log.write_text("", encoding="utf-8")
    else:
        log.write_text("2026-12-14 08:53:05 booting\n", encoding="utf-8")

    state = arr.broker_flat_state(
        INSTRUMENT,
        limits=STOCK_LIMITS,
        cfg=_cfg(state_dir),
        config_dir=_tenant_tree(tmp_path),
    )

    assert state.flat is False
    assert "귀속하지 못했다" in state.detail
    assert "stock-r1-20261214" in state.detail


def test_an_unattributable_session_before_the_proof_day_does_not_block(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    _session(
        state_dir,
        name="stock-r1-20261211",
        tree_id=TREE,
        outcome="flat",
        stamp="2026-12-11 08:53:05",
    )
    log = state_dir / "cp3-sessions" / "stock-r1-20261210" / "session.log"
    log.parent.mkdir(parents=True)
    log.write_text("", encoding="utf-8")

    state = arr.broker_flat_state(
        INSTRUMENT,
        limits=STOCK_LIMITS,
        cfg=_cfg(state_dir),
        config_dir=_tenant_tree(tmp_path),
    )

    assert state.flat is True
    assert state.trading_day == D2


def test_the_flat_proof_carries_the_sessions_trading_day(tmp_path: Path) -> None:
    state = _flat_state(
        tmp_path,
        name="stock-r1-20261214",
        tree_id=TREE,
        outcome="flat",
        stamp="2026-12-14 08:53:05",
    )

    assert state.trading_day == D3


def test_a_file_with_faults_refuses_every_write(tmp_path: Path) -> None:
    """L — fault 줄을 못 본 채 덧붙이면 중복 승인 검사가 그 줄을 보지 못한다."""
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{broken\n", encoding="utf-8")

    with pytest.raises(arr.RecordRefused, match="account-risk records --account"):
        arr.refuse_if_unreadable(arr.read(ALIAS, state_dir=tmp_path), alias=ALIAS)


def test_the_cli_refuses_to_write_while_the_file_has_faults(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from cli.main import cli

    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{broken\n", encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        [
            "tos",
            "account-risk",
            "record",
            "epoch-reset",
            "--account",
            ALIAS,
            "--date",
            "2026-12-01",
            "--reason",
            "합성",
            "--state-dir",
            str(tmp_path),
            "--write",
        ],
    )

    assert result.exit_code == 2, result.output
    assert "account-risk records --account stock-mock" in result.output
    assert path.read_text(encoding="utf-8") == "{broken\n"


@pytest.mark.parametrize("dangling", [False, True])
def test_a_symlink_in_place_of_the_records_file_is_a_fault(
    tmp_path: Path, dangling: bool
) -> None:
    """L — 쓰기가 ``O_NOFOLLOW`` 라면 읽기도 심링크를 기록으로 받지 않는다."""
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    target = tmp_path / "elsewhere.jsonl"
    if not dangling:
        target.write_text(arr.to_line(_ack()) + "\n", encoding="utf-8")
    path.symlink_to(target)

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert found.records == ()
    assert found.faults == (arr.Fault(str(path), 0, "심링크다 — 기록 파일이 아니다"),)


def test_an_unreadable_records_directory_is_a_fault_not_an_exception(
    tmp_path: Path,
) -> None:
    """디렉터리를 들여다볼 수 없으면 «기록 없음» 도 예외도 아니고 fault 다."""
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.parent.chmod(0o000)
    try:
        found = arr.read(ALIAS, state_dir=tmp_path)
    finally:
        path.parent.chmod(0o700)

    assert found.records == ()
    assert len(found.faults) == 1
    assert found.incompleteness != ()


def test_an_unexpected_failure_exits_two_not_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """L — 1 은 «읽지 못한 줄» 의 코드다. 예상 못 한 예외가 그 자리를 쓰면 안 된다."""

    def boom(*_args: Any, **_kwargs: Any) -> arr.RecordsRead:
        raise RuntimeError("합성 고장")

    monkeypatch.setattr(arr, "read", boom)

    code = arr.main(
        ["records", "--account", ALIAS, "--state-dir", str(tmp_path), "--json"]
    )

    assert code == 2
    assert "account-risk refused: RuntimeError: 합성 고장" in capsys.readouterr().err


def test_a_null_bar_time_in_a_stored_line_is_a_fault(tmp_path: Path) -> None:
    payload: dict[str, Any] = json.loads(arr.to_line(_release()))
    payload["bar_time"] = None
    path = arr.records_path(ALIAS, state_dir=tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")

    found = arr.read(ALIAS, state_dir=tmp_path)

    assert found.records == ()
    assert "bar_time 이 비어 있다" in found.faults[0].detail
