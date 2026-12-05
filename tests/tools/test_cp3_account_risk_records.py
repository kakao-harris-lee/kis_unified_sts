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

FLAT = arr.BrokerFlat(True, "stock-r1-20261214 종료 점검 flat")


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
        "lots": [(D1, 1)],
        "broker_flat": FLAT,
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
        lots=((D1, 1),),
        reconciled=True,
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
