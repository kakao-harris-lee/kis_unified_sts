"""``tools/tos_cp3/perf.py`` — `sts tos perf` (종목·날짜별 체결·손익)."""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tools.tos_cp3 import flat_release, perf
from tools.tos_cp3 import inspect_session as insp
from tools.tos_cp3 import session_inputs as si

EVIDENCE_COLUMNS_SQL = (
    "CREATE TABLE entries (seq INTEGER PRIMARY KEY, segment_id TEXT, kind TEXT NOT NULL,"
    " record_class TEXT NOT NULL, runtime_identity_json TEXT, payload_json TEXT NOT NULL,"
    " entry_digest TEXT NOT NULL, chain_digest TEXT NOT NULL,"
    " key_generation INTEGER NOT NULL, appended_at_monotonic_ns INTEGER NOT NULL)"
)

SYMBOL = "005930"
ACCOUNT = "5020591501"
PRICE_SCALE = 100


def _seal(attempt: str, side: str, price_krw: int, quantity: int = 1) -> dict[str, Any]:
    """하나의 ``SEND_SEALED`` — 실 잎이 적는 모양 그대로(지정가는 ×price_scale)."""
    return {
        "kind": "SEND_SEALED",
        "send_seal": {
            "attempt_id": attempt,
            "action": "NEW_ORDER",
            "outbound_side": side,
            "outbound_quantity": str(quantity),
            "outbound_price": str(price_krw * PRICE_SCALE),
            "instrument_key": {"account": ACCOUNT, "instrument": SYMBOL},
        },
    }


def _ack(attempt: str, odno: str, date: str | None) -> dict[str, Any]:
    return {
        "kind": "EGRESS_RESULT_CONSUMED",
        "attempt_id": attempt,
        "broker_execution_id": odno,
        "egress_result_kind": "ACK",
        "knowledge": "ACKNOWLEDGED",
        "trading_date": date,
    }


def _fill(
    attempt: str,
    odno: str,
    date: str,
    quantity: int = 1,
    *,
    executed_krw: int | None = None,
) -> dict[str, Any]:
    """하나의 ``FILL_OBSERVED``. ``executed_krw`` 를 빼면 그 필드가 생기기 전의 행 모양."""
    row = {
        "attempt_id": attempt,
        "broker_execution_id": odno,
        "trading_date": date,
        "kind": "FULL_FILL",
        "filled_quantity": str(quantity),
        "remaining_quantity": "0",
        "reason": "filled",
    }
    if executed_krw is not None:
        row["avg_execution_price"] = str(executed_krw)
        row["executed_amount"] = str(executed_krw * quantity)
    return row


def _transport_send(
    attempt: str,
    *,
    started_time: str | None = "091530",
    latency_ms: Any = 212,
    kind: str = "ACK",
    status: int | None = 200,
    sent: bool | None = None,
) -> dict[str, Any]:
    """하나의 ``TRANSPORT_SEND`` — KIS_MOCK 전송 어댑터만 적는 행
    (``tos/runtime/src/tos_runtime/transport/kis_mock/adapter.py`` ``_finish``).

    ``sent`` 키는 ``_finish`` 가 적지 않는다 — 페이서가 거절한 행에만
    ``_pacing_refused`` 의 extra 로 ``False`` 가 실린다. 그래서 기본은 «키 없음» 이다.
    """
    row = {
        "attempt_id": attempt,
        "seal_digest": f"seal-{attempt}",
        "kind": kind,
        "status": status,
        "latency_ms": latency_ms,
        "trading_date": "20261117",
        "send_started_time": started_time,
    }
    if sent is not None:
        row["sent"] = sent
    return row


def _partial(
    attempt: str,
    odno: str,
    date: str,
    *,
    filled: int,
    remaining: int,
    avg_krw: int | None = None,
    amount_krw: int | None = None,
) -> dict[str, Any]:
    """하나의 ``FILL_OBSERVED`` 부분 체결 — 수량·금액은 **그때까지의 누계**다
    (``filled_quantity``=``tot_ccld_qty`` · ``executed_amount``=``tot_ccld_amt``).
    """
    return {
        "attempt_id": attempt,
        "broker_execution_id": odno,
        "trading_date": date,
        "kind": "PARTIAL_FILL",
        "filled_quantity": str(filled),
        "remaining_quantity": str(remaining),
        "reason": "partially_filled",
        "avg_execution_price": None if avg_krw is None else str(avg_krw),
        "executed_amount": None if amount_krw is None else str(amount_krw),
    }


def _overdue(attempt: str, odno: str, date: str, waited_ms: Any) -> dict[str, Any]:
    """하나의 ``FILL_OBSERVER_OVERDUE``
    (``tos/runtime/src/tos_runtime/posttrade/fill_observer.py`` ``_check_overdue``).
    """
    return {
        "attempt_id": attempt,
        "broker_execution_id": odno,
        "trading_date": date,
        "waited_ms": waited_ms,
    }


def _write_leaf(leaf: Path, rows: list[tuple[str, dict[str, Any]]]) -> Path:
    """``rows`` 를 그 순서대로 담은 evidence 저장소 하나."""
    leaf.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(leaf / si.EVIDENCE_FILE_NAME)
    conn.execute(EVIDENCE_COLUMNS_SQL)
    conn.execute(f"PRAGMA user_version = {si.PINNED_EVIDENCE_SCHEMA_VERSION}")
    for seq, (kind, payload) in enumerate(rows, start=1):
        conn.execute(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                seq,
                "segment-1",
                kind,
                "ENGINE",
                None,
                json.dumps({"masked_keys": [], "payload": payload}),
                f"entry-{seq}",
                f"chain-{seq}",
                0,
                seq * 1000,
            ),
        )
    conn.commit()
    conn.close()
    return leaf


def _policy() -> tuple[str, dict[str, Any]]:
    return ("VENUE_POLICY_BOUND", {"price_scale": PRICE_SCALE})


def _round_trip_rows(*, executed: bool = True) -> list[tuple[str, dict[str, Any]]]:
    """2026-11-17 왕복 한 번 — 지정가 193,400 에 내서 **193,300 에 체결**, 192,200 에 매도."""
    buy_fill = 193_300 if executed else None
    sell_fill = 192_200 if executed else None
    return [
        _policy(),
        ("SEND_SEALED", _seal("attempt-buy", "BUY", 193_400)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-buy", "0000008082", "20261117")),
        (
            "FILL_OBSERVED",
            _fill("attempt-buy", "0000008082", "20261117", executed_krw=buy_fill),
        ),
        ("SEND_SEALED", _seal("attempt-sell", "SELL", 192_200)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-sell", "0000010650", "20261117")),
        (
            "FILL_OBSERVED",
            _fill("attempt-sell", "0000010650", "20261117", executed_krw=sell_fill),
        ),
    ]


@pytest.fixture
def round_trip_leaf(tmp_path: Path) -> Path:
    return _write_leaf(tmp_path / "leaf" / SYMBOL, _round_trip_rows())


GOLDEN_ROUND_TRIP = """\
sts tos perf — 종목·날짜별 체결·손익 (읽기 전용)

가격 기준: EXECUTION_PRICE_WITH_SEALED_FALLBACK
  체결가는 FILL_OBSERVED 의 avg_execution_price — 브로커의 평균 체결가다
    (tos/runtime/src/tos_runtime/posttrade/fill_observer.py::_emit).
  그 값은 브로커가 찍은 원 단위 정수다 — price_scale 로 나누지 않는다.
  그 키가 없는 체결은 SEND_SEALED 의 send_seal.outbound_price —
    보낸 주문의 지정가(ORD_UNPR × price_scale) — 로 떨어진다.
  손익에 «*» 가 붙은 줄은 그 지정가가 섞여 있다는 뜻이다.

집계 규칙:
  손익은 수수료·세금·슬리피지 전이다 — 증거에 그 값이 없다.
  왕복·승은 FIFO 로 닫힌 lot 조각마다 센다 — 매수 둘을 한 번에 턴 매도는 왕복 2 다.

읽은 잎:
  005930   {leaf}  (price_scale=100, 체결 2건)

종목      날짜         매수   매도   매수량   매도량   보유   왕복    승            손익
005930    20261117        1      1        1        1      0      1     0          -1,100
005930    합계            1      1        1        1      0      1     0          -1,100
"""


def test_round_trip_renders_the_golden_table(round_trip_leaf: Path) -> None:
    """한 왕복의 표 전체 — 칸·정렬·가격 기준 문단까지 고정한다."""
    text, code = perf.run(leaf_paths=(str(round_trip_leaf),))

    assert text == GOLDEN_ROUND_TRIP.format(leaf=round_trip_leaf)
    assert code == 0


def test_round_trip_json_counts_the_loss_at_the_execution_price(
    round_trip_leaf: Path,
) -> None:
    """손익은 체결가 기준(−1,100)이고, JSON 이 그 기준을 이름으로 말한다."""
    text, _ = perf.run(leaf_paths=(str(round_trip_leaf),), as_json=True)
    document = json.loads(text)

    assert document["price_basis"]["basis"] == perf.PRICE_BASIS
    assert document["price_basis"]["execution_price_in_evidence"] is True
    (symbol,) = document["symbols"]
    assert symbol["days"] == [
        {
            "date": "20261117",
            "buy_fills": 1,
            "sell_fills": 1,
            "quantity_bought": "1",
            "quantity_sold": "1",
            "closed_round_trips": 1,
            "wins": 0,
            "pnl_krw": "-1100",
            "pnl_basis": perf.BASIS_EXECUTION,
            "open_quantity_end": "0",
        }
    ]
    assert symbol["totals"]["pnl_krw"] == "-1100"
    assert symbol["totals"]["pnl_basis"] == perf.BASIS_EXECUTION
    assert symbol["totals"]["open_quantity"] == "0"
    assert symbol["open_lots"] == []
    assert symbol["unresolved_attempts"] == []


def test_a_leaf_without_the_price_keys_falls_back_to_the_sealed_order_price(
    tmp_path: Path,
) -> None:
    """체결가가 생기기 전에 기록된 잎 — 같은 왕복이 지정가 기준 −1,200 이고, 그렇다고 말한다."""
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, _round_trip_rows(executed=False))

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    assert document["price_basis"]["execution_price_in_evidence"] is False
    (symbol,) = document["symbols"]
    assert symbol["days"][0]["pnl_krw"] == "-1200"
    assert symbol["days"][0]["pnl_basis"] == perf.BASIS_ORDER_PRICE
    assert symbol["totals"]["pnl_basis"] == perf.BASIS_ORDER_PRICE
    assert f"-1,200{perf.FALLBACK_MARK}" in text


@pytest.mark.parametrize(
    "value",
    ["NaN", "sNaN", "Infinity", "-Infinity", "0", "-1"],
    ids=["nan", "snan", "infinity", "negative-infinity", "zero", "negative"],
)
def test_an_uncomparable_or_nonpositive_execution_price_falls_back(
    tmp_path: Path, value: str
) -> None:
    """``Decimal("NaN") > 0`` 은 ``False`` 가 아니라 ``InvalidOperation`` 을 던진다."""
    rows = _round_trip_rows()
    rows[3][1]["avg_execution_price"] = value

    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, code = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    assert code == 0
    (symbol,) = document["symbols"]
    assert symbol["days"][0]["pnl_krw"] == "-1200"
    assert symbol["days"][0]["pnl_basis"] == perf.BASIS_MIXED
    assert f"-1,200{perf.FALLBACK_MARK}" in text


def test_a_round_trip_that_mixes_both_prices_says_mixed(tmp_path: Path) -> None:
    """한 다리만 체결가가 있으면 그 날의 기준은 «섞임» 이고 표에 표시가 붙는다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-buy", "BUY", 193_400)),
        (
            "FILL_OBSERVED",
            _fill("attempt-buy", "0000008082", "20261117", executed_krw=193_300),
        ),
        ("SEND_SEALED", _seal("attempt-sell", "SELL", 192_200)),
        ("FILL_OBSERVED", _fill("attempt-sell", "0000010650", "20261117")),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["days"][0]["pnl_krw"] == "-1100"
    assert symbol["days"][0]["pnl_basis"] == perf.BASIS_MIXED
    assert f"-1,100{perf.FALLBACK_MARK}" in text


def test_a_profitable_round_trip_counts_a_win(tmp_path: Path) -> None:
    """이긴 왕복은 승 1 — 지는 쪽만 세고 있지 않다는 것을 고정한다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-buy", "BUY", 100_000)),
        ("FILL_OBSERVED", _fill("attempt-buy", "0000000001", "20261118")),
        ("SEND_SEALED", _seal("attempt-sell", "SELL", 101_500)),
        ("FILL_OBSERVED", _fill("attempt-sell", "0000000002", "20261118")),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),), as_json=True)

    (symbol,) = json.loads(text)["symbols"]
    assert symbol["totals"]["wins"] == 1
    assert symbol["totals"]["pnl_krw"] == "1500"
    assert symbol["totals"]["pnl_basis"] == perf.BASIS_ORDER_PRICE


def test_an_acked_order_with_no_fill_observation_is_reported_unresolved(
    tmp_path: Path,
) -> None:
    """ACK 만 받고 체결 관측이 없는 주문은 체결로도 0 으로도 세지 않는다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-orphan", "BUY", 215_500)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-orphan", "0000007012", None)),
        (
            "FILL_OBSERVER_ACK_UNTRACKABLE",
            {
                "attempt_id": "attempt-orphan",
                "broker_execution_id": "0000007012",
                "reason": "no_trading_date",
            },
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, code = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["days"] == []
    assert symbol["totals"]["buy_fills"] == 0
    (unresolved,) = symbol["unresolved_attempts"]
    assert unresolved["status"] == perf.STATUS_UNRESOLVED
    assert unresolved["broker_execution_id"] == "0000007012"
    assert unresolved["ack_untrackable_reason"] == "no_trading_date"
    assert unresolved["order_price_krw"] == "215500"
    assert "미해결 BUY 1주" in text
    assert "odno=0000007012" in text
    assert code == 0


def test_a_cancelled_order_that_partially_filled_says_so(tmp_path: Path) -> None:
    """#1120 MEDIUM-1: BUY 2 · 부분 체결 1 · 취소 — 계좌에는 1주가 남는다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-partial", "BUY", 193_400, quantity=2)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-partial", "0000008200", "20261118")),
        (
            "FILL_OBSERVED",
            {
                "attempt_id": "attempt-partial",
                "broker_execution_id": "0000008200",
                "trading_date": "20261118",
                "kind": "PARTIAL_FILL",
                "filled_quantity": "1",
                "remaining_quantity": "1",
                "reason": "partially_filled",
            },
        ),
        (
            "EGRESS_RESULT_CONSUMED",
            {
                "attempt_id": "attempt-partial",
                "broker_execution_id": "0000008200",
                "egress_result_kind": "CANCEL_ACK",
                "trading_date": "20261118",
            },
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, code = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    assert code == 0
    (symbol,) = document["symbols"]
    assert symbol["days"] == []
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["status"] == perf.STATUS_NO_FILL
    assert attempt["partial_filled_quantity"] == "1"
    assert "비체결 종료 BUY 2주" in text
    assert "부분 체결 1주 관측" in text
    assert "체결 관측 없음" not in text


def test_a_broker_fill_the_engine_did_not_hold_is_named_as_such(tmp_path: Path) -> None:
    """#1120 MEDIUM-2: ENGINE_RESERVATION_ABSENT{FULL_FILL} 은 «체결 관측 없음» 이 아니다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-absent", "BUY", 193_400)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-absent", "0000008300", "20261118")),
        (
            "FILL_OBSERVER_ENGINE_RESERVATION_ABSENT",
            {
                "attempt_id": "attempt-absent",
                "broker_execution_id": "0000008300",
                "trading_date": "20261118",
                "kind": "FULL_FILL",
                "filled_quantity": "1",
                "remaining_quantity": "0",
                "reason": "filled",
            },
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["engine_reservation_absent"]["kind"] == "FULL_FILL"
    assert "브로커 체결 관측 · 엔진 미보유(FULL_FILL 1주)" in text
    assert "체결 관측 없음" not in text


def test_a_cancel_hold_is_named_as_the_cause(tmp_path: Path) -> None:
    """#1120 MEDIUM-2: FILL_OBSERVER_CANCEL_UNSUPPORTED 도 사유로 읽힌다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-cancel", "BUY", 193_400)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-cancel", "0000008400", "20261118")),
        (
            "FILL_OBSERVER_CANCEL_UNSUPPORTED",
            {
                "attempt_id": "attempt-cancel",
                "broker_execution_id": "0000008400",
                "trading_date": "20261118",
                "reason": "cancelled_at_broker",
                "observed_rows": [],
            },
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["cancel_unsupported_reason"] == "cancelled_at_broker"
    assert attempt["trading_date"] == "20261118"
    assert "사유 취소 보류(cancelled_at_broker)" in text


def test_the_same_leaf_twice_is_counted_once(round_trip_leaf: Path) -> None:
    """#1120 LOW: 같은 잎을 두 번 주면 체결이 두 번 집계됐다 — resolve 한 경로로 지운다."""
    once = json.loads(perf.run(leaf_paths=(str(round_trip_leaf),), as_json=True)[0])
    twice = json.loads(
        perf.run(
            leaf_paths=(str(round_trip_leaf), str(round_trip_leaf) + "/."),
            as_json=True,
        )[0]
    )

    assert len(twice["leaves"]) == 1
    assert twice["symbols"] == once["symbols"]
    assert twice["symbols"][0]["totals"]["pnl_krw"] == "-1100"


def test_a_leaf_whose_symbol_is_unknown_is_not_named_after_its_directory(
    tmp_path: Path,
) -> None:
    """#1120 LOW: 보관된 잎의 디렉터리 이름은 운영자 라벨이지 종목이 아니다."""
    rows = [
        _policy(),
        ("FILL_OBSERVED", _fill("attempt-orphan-fill", "0000011111", "20261118")),
    ]
    leaf = _write_leaf(tmp_path / "005930.stuck-20261105" / "005930.pre-r4", rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["symbol"] == perf.UNKNOWN_SYMBOL
    assert "005930.pre-r4 집계 못 한 체결" not in text
    assert f"{perf.UNKNOWN_SYMBOL} 집계 못 한 체결 1주" in text


def test_the_data_parent_suffix_is_the_inspect_sessions_own(tmp_path: Path) -> None:
    """#1120 LOW: 규약은 한 곳에만 있다 — 두 도구가 다른 디렉터리를 보면 둘 다 조용히 빈다."""
    assert perf.TENANT_DATA_PARENT_SUFFIX is insp.TENANT_DATA_PARENT_SUFFIX


def test_a_rejected_order_is_not_unresolved(tmp_path: Path) -> None:
    """거부로 끝난 주문은 «모름» 이 아니다 — 안 채워진 것을 안다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-reject", "BUY", 193_400)),
        (
            "EGRESS_RESULT_CONSUMED",
            {
                "attempt_id": "attempt-reject",
                "broker_execution_id": "0000009999",
                "egress_result_kind": "REJECT",
                "trading_date": "20261117",
            },
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["unresolved_attempts"] == []
    assert symbol["days"] == []


def _uncertain(attempt: str, side: str) -> tuple[str, dict[str, Any]]:
    """HTTP 500 으로 주문번호 없이 돌아온 전송의 ``EGRESS_RESULT_CONSUMED``."""
    return (
        "EGRESS_RESULT_CONSUMED",
        {
            "attempt_id": attempt,
            "egress_result_kind": "UNKNOWN",
            "knowledge": "UNKNOWN",
            "trading_date": "20261123",
            "sealed_side": side,
        },
    )


def _reconciled(
    attempt: str,
    outcome: str,
    *,
    odno: str | None = None,
    candidates: tuple[str, ...] = (),
) -> tuple[str, dict[str, Any]]:
    """하나의 ``UNCERTAIN_SEND_RECONCILED`` — 런타임이 적는 모양 그대로."""
    return (
        "UNCERTAIN_SEND_RECONCILED",
        {
            "attempt_id": attempt,
            "outcome": outcome,
            "broker_execution_id": odno,
            "trading_date": "20261123",
            "sealed_side": "BUY",
            "sealed_quantity": "1",
            "candidate_order_ids": list(candidates),
            "candidate_order_times": [],
            "discarded_order_ids": [],
            "discarded_order_times": [],
            "settle_ms": 30000,
            "send_started_time": "102007",
            "ord_tmd_tolerance_s": 5,
            "foreign_min_age_s": 120,
        },
    )


def _discarded_unsent(attempt: str, reason: str) -> tuple[str, dict[str, Any]]:
    return (
        "RESERVATION_DISCARDED_UNSENT",
        {"attempt_id": attempt, "proposal_id": "prop-1", "reason": reason},
    )


def test_a_send_the_broker_never_accepted_is_not_unresolved(tmp_path: Path) -> None:
    """2026-11-23 세 잎 그대로 — KIS 500 → 재조회가 «미접수» 로 닫은 전송은 «미해결» 이 아니다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-500", "BUY", 175_800)),
        _uncertain("attempt-500", "BUY"),
        _reconciled("attempt-500", "never_accepted"),
        _discarded_unsent("attempt-500", "UNCERTAIN_SEND_NEVER_ACCEPTED"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, code = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    assert code == 0
    (symbol,) = document["symbols"]
    assert symbol["days"] == []
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["status"] == perf.STATUS_NO_FILL
    assert attempt["uncertain_send_outcome"] == perf.RECONCILED_NEVER_ACCEPTED
    assert attempt["discarded_unsent_reason"] == "UNCERTAIN_SEND_NEVER_ACCEPTED"
    assert "비체결 종료 BUY 1주" in text
    assert "미접수(마지막 결과 UNKNOWN → 재조회로 확인)" in text
    assert "전송되지 않음(체결 없음)" in text
    assert "미해결" not in text
    assert "체결 관측 없음" not in text


#: 런타임 포지션 리더가 «브로커가 받지 않았다» 판정을 거두는 세 자리 — 늦은 후보 행 ·
#: 뒤늦은 접수 · 다시 연 결과 행(#1237 의 2차, :func:`day_report._still_open`).
RETRACTING_ROWS: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "late_candidate": [
        (
            perf.UNCERTAIN_SEND_LATE_CANDIDATE_KIND,
            {"attempt_id": "attempt-500", "broker_execution_id": "0000008082"},
        )
    ],
    "late_ack": [
        (perf.EGRESS_RESULT_CONSUMED_KIND, _ack("attempt-500", "0000008082", None))
    ],
    "unmatched_reopened": [
        (
            perf.RESULT_UNMATCHED_KIND,
            {
                "attempt_id": "attempt-500",
                "egress_result_kind": "FULL_FILL",
                "filled_quantity": "1",
                "remaining_quantity": "0",
                "broker_execution_id": "0000008082",
            },
        )
    ],
}


@pytest.mark.parametrize("shape", sorted(RETRACTING_ROWS))
def test_a_never_accepted_verdict_the_runtime_retracted_is_not_terminal(
    tmp_path: Path, shape: str
) -> None:
    """#1238 의 1: 거둬진 «미접수» 판정은 «비체결 종료» 가 아니라 미해결이다.

    일지의 깨끗한 날 판정은 #1237 에서 이 셋을 이미 본다. perf 의 ``status`` 와 그
    라벨만 남아 있었다 — 브로커에 살아 있을 수 있는 수량이 «전송되지 않음» 으로 읽힌다.
    """
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-500", "BUY", 175_800)),
        _uncertain("attempt-500", "BUY"),
        _reconciled("attempt-500", "never_accepted"),
        _discarded_unsent("attempt-500", "UNCERTAIN_SEND_NEVER_ACCEPTED"),
        *RETRACTING_ROWS[shape],
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    (attempt,) = symbol["unresolved_attempts"]
    # 런타임이 적은 판정 자체는 그대로 실린다 — 지운 것이 아니라 거둬진 것이다.
    assert attempt["uncertain_send_outcome"] == perf.RECONCILED_NEVER_ACCEPTED
    assert attempt["status"] == perf.STATUS_UNRESOLVED
    assert "미해결 BUY 1주" in text
    assert "비체결 종료" not in text
    assert "전송되지 않음(체결 없음)" not in text


def test_a_discard_without_a_verdict_is_still_terminal(tmp_path: Path) -> None:
    """재조회 행 없이 ``RESERVATION_DISCARDED_UNSENT`` 만 있어도 보내지 못한 주문이다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-refused", "SELL", 245_500)),
        _uncertain("attempt-refused", "SELL"),
        _discarded_unsent("attempt-refused", "SEND_REFUSED_BEFORE_TRANSPORT"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["status"] == perf.STATUS_NO_FILL
    assert attempt["uncertain_send_outcome"] is None
    assert "미전송 종료(SEND_REFUSED_BEFORE_TRANSPORT)" in text
    assert "미해결" not in text


def test_a_bound_uncertain_send_resolves_to_the_matched_order_id(
    tmp_path: Path,
) -> None:
    """``bound`` 는 주문이 브로커에 **있다**는 판정이다 — 미해결로 두되 그 주문번호를 적는다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-bound", "BUY", 175_800)),
        _uncertain("attempt-bound", "BUY"),
        _reconciled("attempt-bound", "bound", odno="0000008082"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["status"] == perf.STATUS_UNRESOLVED
    assert attempt["uncertain_send_outcome"] == perf.RECONCILED_BOUND
    assert attempt["broker_execution_id"] == "0000008082"
    assert attempt["trading_date"] == "20261123"
    assert "미해결 BUY 1주" in text
    assert "odno=0000008082" in text


@pytest.mark.parametrize("outcome", ["ambiguous", "unprovable_time"])
def test_an_undecided_reconciliation_stays_unresolved(
    tmp_path: Path, outcome: str
) -> None:
    """주문을 짚지 못한 판정은 아무것도 닫지 않는다 — 브로커에 살아 있을 수 있다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-open", "BUY", 175_800)),
        _uncertain("attempt-open", "BUY"),
        _reconciled("attempt-open", outcome, candidates=("0000008082", "0000008083")),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["status"] == perf.STATUS_UNRESOLVED
    assert attempt["broker_execution_id"] is None
    assert "미해결 BUY 1주" in text
    assert "사유 마지막 결과 UNKNOWN" in text
    assert "체결 관측 없음(채워졌는지 모른다)" in text


def test_a_later_verdict_supersedes_the_earlier_one(tmp_path: Path) -> None:
    """런타임은 attempt 마다 **마지막** 판정을 본다 — 보류 뒤에 온 미접수가 이긴다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-late", "BUY", 175_800)),
        _uncertain("attempt-late", "BUY"),
        _reconciled("attempt-late", "unprovable_time"),
        _reconciled("attempt-late", "never_accepted"),
        _discarded_unsent("attempt-late", "UNCERTAIN_SEND_NEVER_ACCEPTED"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    (attempt,) = symbol["unresolved_attempts"]
    assert attempt["uncertain_send_outcome"] == perf.RECONCILED_NEVER_ACCEPTED
    assert attempt["status"] == perf.STATUS_NO_FILL
    assert "미해결" not in text


def test_a_filled_attempt_that_was_also_discarded_still_counts(tmp_path: Path) -> None:
    """체결이 관측된 주문은 판정 행이 뒤에 붙어도 집계에 남는다 — 돈이 움직인 쪽이 이긴다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-filled", "BUY", 175_800)),
        ("FILL_OBSERVED", _fill("attempt-filled", "0000008082", "20261123")),
        _discarded_unsent("attempt-filled", "UNCERTAIN_SEND_NEVER_ACCEPTED"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["days"][0]["buy_fills"] == 1
    assert symbol["unresolved_attempts"] == []


def test_an_unclosed_buy_is_left_as_open_quantity(tmp_path: Path) -> None:
    """TOS 가 닫지 않은 매수는 보유 수량으로 남고, 그 사실이 표에 나온다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-buy", "BUY", 193_400)),
        ("FILL_OBSERVED", _fill("attempt-buy", "0000008082", "20261113")),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["days"][0]["open_quantity_end"] == "1"
    assert symbol["totals"]["open_quantity"] == "1"
    assert symbol["open_lots"] == [
        {
            "trading_date": "20261113",
            "side": "BUY",
            "quantity": "1",
            "order_price_krw": "193400",
            "execution_price_krw": None,
            "price_basis": perf.BASIS_ORDER_PRICE,
            "broker_execution_id": "0000008082",
            "attempt_id": "attempt-buy",
        }
    ]
    assert "보유 1주" in text


def test_a_sell_with_no_open_lot_is_reported_unmatched(tmp_path: Path) -> None:
    """대응 매수 체결이 없는 매도는 승패로 세지 않고 따로 적는다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-sell", "SELL", 192_200)),
        ("FILL_OBSERVED", _fill("attempt-sell", "0000010650", "20261118")),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["totals"]["closed_round_trips"] == 0
    assert symbol["totals"]["wins"] == 0
    assert symbol["days"][0]["open_quantity_end"] == "0"
    assert symbol["totals"]["open_quantity"] == "0"
    assert symbol["unmatched_sell_fills"] == [
        {
            "trading_date": "20261118",
            "side": "SELL",
            "quantity": "1",
            "order_price_krw": "192200",
            "execution_price_krw": None,
            "price_basis": perf.BASIS_ORDER_PRICE,
            "broker_execution_id": "0000010650",
            "attempt_id": "attempt-sell",
        }
    ]
    assert "짝 없는 매도 1주" in text


def test_a_fill_with_no_sealed_order_is_not_counted_silently(tmp_path: Path) -> None:
    """방향을 모르는 체결은 0 으로 사라지지 않고 사유와 함께 따로 나온다."""
    rows = [
        _policy(),
        ("FILL_OBSERVED", _fill("attempt-orphan-fill", "0000011111", "20261118")),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    text, _ = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    (symbol,) = document["symbols"]
    assert symbol["days"] == []
    (stray,) = symbol["unattributed_fills"]
    assert stray["broker_execution_id"] == "0000011111"
    assert stray["reason"] == "주문 방향 모름(SEND_SEALED 없음)"
    assert "집계 못 한 체결 1주" in text


def test_fills_from_two_leaves_fold_into_one_symbol(tmp_path: Path) -> None:
    """보관된 잎과 살아 있는 잎을 함께 주면 한 종목의 한 FIFO 로 접힌다."""
    first = _write_leaf(
        tmp_path / "a" / SYMBOL,
        [
            _policy(),
            ("SEND_SEALED", _seal("attempt-buy", "BUY", 193_400)),
            ("FILL_OBSERVED", _fill("attempt-buy", "0000008082", "20261117")),
        ],
    )
    second = _write_leaf(
        tmp_path / "b" / SYMBOL,
        [
            _policy(),
            ("SEND_SEALED", _seal("attempt-sell", "SELL", 192_200)),
            ("FILL_OBSERVED", _fill("attempt-sell", "0000010650", "20261118")),
        ],
    )

    document = json.loads(
        perf.run(leaf_paths=(str(first), str(second)), as_json=True)[0]
    )

    (symbol,) = document["symbols"]
    assert [day["date"] for day in symbol["days"]] == ["20261117", "20261118"]
    assert symbol["days"][1]["pnl_krw"] == "-1200"
    assert symbol["totals"]["open_quantity"] == "0"


def test_a_leaf_with_no_order_makes_no_symbol_row(tmp_path: Path) -> None:
    """주문이 없는 잎은 종목 이름을 디렉터리에서 추측하지 않는다 — 잎 줄로만 남는다."""
    leaf = _write_leaf(tmp_path / "005930.pre-r4-poisoned" / SYMBOL, [_policy()])

    text, code = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    assert document["symbols"] == []
    assert document["leaves"][0]["symbol"] is None
    assert "(관측된 체결 없음)" in text
    assert code == 0


def test_discovery_finds_the_live_leaf_and_skips_the_archive(tmp_path: Path) -> None:
    """기본 탐색은 tenant 트리 → 데이터 부모의 살아 있는 잎만 본다."""
    config_dir = tmp_path / "config" / "tos_runtime"
    (config_dir / f"cp3-setup-d-stock-{SYMBOL}").mkdir(parents=True)
    (config_dir / "cp3-setup-d-long").mkdir()
    state = tmp_path / "state"
    parent = state / f"cp3-setup-d-stock-{SYMBOL}-data"
    live = _write_leaf(parent / SYMBOL, _round_trip_rows())
    _write_leaf(parent / "archive" / f"{SYMBOL}.stuck", _round_trip_rows())

    found = perf.discover_leaves(state_dir=state, config_dir=config_dir)

    assert found == [live]


def test_discovery_takes_the_futures_leaves_too(tmp_path: Path) -> None:
    """주식만 훑으면 선물 두 트리가 보고서에 아예 없다 — «체결 0» 과 구분되지 않는다."""
    config_dir = tmp_path / "config" / "tos_runtime"
    (config_dir / f"cp3-setup-d-stock-{SYMBOL}").mkdir(parents=True)
    (config_dir / "cp3-setup-d-long").mkdir()
    state = tmp_path / "state"
    stock = _write_leaf(
        state / f"cp3-setup-d-stock-{SYMBOL}-data" / SYMBOL, _round_trip_rows()
    )
    futures = _write_leaf(state / "cp3-setup-d-long-data" / "A05611", [_policy()])

    found = perf.discover_leaves(state_dir=state, config_dir=config_dir)

    assert found == [futures, stock]


def test_a_leaf_without_a_fill_is_marked_signals_only(tmp_path: Path) -> None:
    """체결이 없는 잎은 «신호만» 이다 — 손익을 지어내지 않는다."""
    leaf = _write_leaf(tmp_path / "leaf" / "A05611", [_policy()])

    text, code = perf.run(leaf_paths=(str(leaf),))
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])

    assert document["leaves"][0]["signals_only"] is True
    assert perf.SIGNALS_ONLY_NOTE in text
    assert document["symbols"] == []
    assert code == 0


def test_a_leaf_with_a_fill_is_not_marked_signals_only(round_trip_leaf: Path) -> None:
    """체결이 있는 잎에는 그 표시가 붙지 않는다(표의 잎 줄이 그대로다)."""
    document = json.loads(perf.run(leaf_paths=(str(round_trip_leaf),), as_json=True)[0])

    assert document["leaves"][0]["signals_only"] is False
    assert perf.SIGNALS_ONLY_NOTE not in perf.run(leaf_paths=(str(round_trip_leaf),))[0]


def test_reading_a_leaf_writes_nothing(round_trip_leaf: Path) -> None:
    """읽기 전용 — 보고서를 내도 잎의 파일 목록과 내용이 그대로다."""
    store = round_trip_leaf / si.EVIDENCE_FILE_NAME
    before = (sorted(p.name for p in round_trip_leaf.iterdir()), store.read_bytes())

    perf.run(leaf_paths=(str(round_trip_leaf),))

    assert (
        sorted(p.name for p in round_trip_leaf.iterdir()),
        store.read_bytes(),
    ) == before


def test_an_unreadable_leaf_is_named_and_exits_one(tmp_path: Path) -> None:
    """읽히지 않는 잎은 조용히 0 건이 되지 않는다 — 사유와 함께 종료코드 1."""
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, _round_trip_rows())
    conn = sqlite3.connect(leaf / si.EVIDENCE_FILE_NAME)
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()

    text, code = perf.run(leaf_paths=(str(leaf),))

    assert code == 1
    assert "user_version=99" in text


def test_every_attempt_carries_the_four_added_keys(round_trip_leaf: Path) -> None:
    """전송 행·부분 체결·미해결 행이 없는 잎에서도 네 키가 빠지지 않는다(null · [])."""
    attempts = perf.read_leaf(round_trip_leaf).attempts

    assert [attempt["attempt_id"] for attempt in attempts] == [
        "attempt-buy",
        "attempt-sell",
    ]
    for attempt in attempts:
        assert attempt["send_started_time"] is None
        assert attempt["send_latency_ms"] is None
        assert attempt["partial_fills"] == []
        assert attempt["unresolved_waited_ms"] is None


def test_a_kis_mock_send_carries_its_start_time_and_latency(tmp_path: Path) -> None:
    """전송 시각(초 단위)과 지연은 그 주문의 ``TRANSPORT_SEND`` 행에서 온다."""
    rows = _round_trip_rows()
    rows.insert(2, ("TRANSPORT_SEND", _transport_send("attempt-buy")))
    rows.insert(
        6,
        (
            "TRANSPORT_SEND",
            _transport_send("attempt-sell", started_time="100412", latency_ms=98),
        ),
    )
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    buy, sell = perf.read_leaf(leaf).attempts

    assert (buy["send_started_time"], buy["send_latency_ms"]) == ("091530", 212)
    assert (sell["send_started_time"], sell["send_latency_ms"]) == ("100412", 98)


def test_an_unstamped_send_leaves_both_values_null(tmp_path: Path) -> None:
    """시계를 읽지 못한 전송(#1127)과 정수가 아닌 지연은 0 이 아니라 null 이다."""
    rows = _round_trip_rows()
    rows.insert(
        2,
        (
            "TRANSPORT_SEND",
            _transport_send("attempt-buy", started_time=None, latency_ms="212"),
        ),
    )
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    buy, _sell = perf.read_leaf(leaf).attempts

    assert buy["send_started_time"] is None
    assert buy["send_latency_ms"] is None


def test_the_send_time_and_latency_come_from_the_same_row(tmp_path: Path) -> None:
    """한 attempt 에 전송 행이 둘이면 두 값은 **마지막 한 행**에서 함께 온다.

    시각을 앞 행(``090000``)에서, 지연을 뒤 행(800ms)에서 가져오면 있지도 않은
    «090000 에 시작해 800ms 걸린 전송» 이 생긴다.
    """
    rows = _round_trip_rows()
    rows.insert(
        2,
        (
            "TRANSPORT_SEND",
            _transport_send("attempt-buy", started_time="090000", latency_ms=5),
        ),
    )
    rows.insert(
        3,
        (
            "TRANSPORT_SEND",
            _transport_send("attempt-buy", started_time=None, latency_ms=800),
        ),
    )
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    buy, _sell = perf.read_leaf(leaf).attempts

    assert (buy["send_started_time"], buy["send_latency_ms"]) == (None, 800)


def test_a_pacer_refusal_carries_no_send_time_or_latency(tmp_path: Path) -> None:
    """나가지 않은 전송(``sent`` 가 False)은 «0ms 에 끝난 전송» 으로 보이지 않는다.

    ``_pacing_refused`` 는 ``t0`` 를 바로 직전에 찍으므로 그 행의 ``latency_ms`` 는
    0 에 가깝다. 아무것도 보내지 않았으니 시각도 지연도 없다.
    """
    rows = _round_trip_rows()
    rows.insert(
        2,
        (
            "TRANSPORT_SEND",
            {
                **_transport_send(
                    "attempt-buy",
                    latency_ms=0,
                    kind="REJECT",
                    status=None,
                    sent=False,
                ),
                "reason": "throttled",
                "throttle_source": "app_key_pacer",
            },
        ),
    )
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    buy, _sell = perf.read_leaf(leaf).attempts

    assert buy["send_started_time"] is None
    assert buy["send_latency_ms"] is None


def test_a_nonfinite_partial_fill_price_or_amount_is_null(tmp_path: Path) -> None:
    """``sNaN`` · ``Infinity`` 는 금액·가격이 아니다 — 보고서를 죽이지 않고 null 로 낸다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-partial", "BUY", 1_000, quantity=2)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-partial", "0000000004", "20261117")),
        (
            "FILL_OBSERVED",
            {
                **_partial(
                    "attempt-partial",
                    "0000000004",
                    "20261117",
                    filled=1,
                    remaining=1,
                ),
                "avg_execution_price": "Infinity",
                "executed_amount": "sNaN",
            },
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    (attempt,) = perf.read_leaf(leaf).attempts

    assert attempt["partial_fills"] == [
        {"quantity": "1", "avg_price": None, "amount": None}
    ]


def test_a_synthetic_leaf_has_no_send_start_time(tmp_path: Path) -> None:
    """SYNTHETIC 전송은 ``TRANSPORT_SEND`` 를 적지 않는다 — 전송 시각은 null 이다.

    그 행을 적는 곳은 KIS_MOCK 어댑터 하나뿐이고, SYNTHETIC 은 ``send_once`` 가 그
    자리에서 결과를 돌려주므로 잎에는 ``SEND_SEALED`` 와 ``EGRESS_RESULT_CONSUMED``
    만 남는다.
    """
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-synthetic", "BUY", 1_000)),
        (
            "EGRESS_RESULT_CONSUMED",
            {
                "attempt_id": "attempt-synthetic",
                "broker_execution_id": "SYNTH-FULL_FILL",
                "egress_result_kind": "FULL_FILL",
                "filled_quantity": "1",
                "trading_date": "20261117",
            },
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    (attempt,) = perf.read_leaf(leaf).attempts

    assert attempt["send_started_time"] is None
    assert attempt["send_latency_ms"] is None


def test_two_partial_fills_keep_their_prices_and_amounts(tmp_path: Path) -> None:
    """부분 체결 두 번 뒤 전량 체결 — 두 줄이 관측 순서대로 남고 가격·금액을 버리지 않는다.

    세 값은 그 행까지의 **누계**이므로 줄끼리 더하지 않는다. 줄마다 성립하는 관계는
    평균가 × 수량 = 금액이고, 마지막 전량 체결이 그 주문의 전부다.
    """
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-partial", "BUY", 1_000, quantity=3)),
        ("TRANSPORT_SEND", _transport_send("attempt-partial")),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-partial", "0000000001", "20261117")),
        (
            "FILL_OBSERVED",
            _partial(
                "attempt-partial",
                "0000000001",
                "20261117",
                filled=1,
                remaining=2,
                avg_krw=1_000,
                amount_krw=1_000,
            ),
        ),
        (
            "FILL_OBSERVED",
            _partial(
                "attempt-partial",
                "0000000001",
                "20261117",
                filled=2,
                remaining=1,
                avg_krw=1_010,
                amount_krw=2_020,
            ),
        ),
        (
            "FILL_OBSERVED",
            _fill(
                "attempt-partial",
                "0000000001",
                "20261117",
                quantity=3,
                executed_krw=1_020,
            ),
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    (attempt,) = perf.read_leaf(leaf).attempts

    assert attempt["status"] == perf.STATUS_FILLED
    assert attempt["partial_filled_quantity"] == "2"
    assert attempt["partial_fills"] == [
        {"quantity": "1", "avg_price": "1000", "amount": "1000"},
        {"quantity": "2", "avg_price": "1010", "amount": "2020"},
    ]
    for row in attempt["partial_fills"]:
        assert Decimal(str(row["avg_price"])) * Decimal(
            str(row["quantity"])
        ) == Decimal(str(row["amount"]))


def test_a_partial_fill_without_the_price_keys_is_null_not_zero(
    tmp_path: Path,
) -> None:
    """가격 필드가 생기기 전의 부분 체결 행은 수량만 있고 가격·금액이 null 이다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-partial", "BUY", 1_000, quantity=2)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-partial", "0000000003", "20261117")),
        (
            "FILL_OBSERVED",
            _partial(
                "attempt-partial", "0000000003", "20261117", filled=1, remaining=1
            ),
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    (attempt,) = perf.read_leaf(leaf).attempts

    assert attempt["partial_fills"] == [
        {"quantity": "1", "avg_price": None, "amount": None}
    ]


def test_the_unresolved_wait_is_the_largest_one_recorded(tmp_path: Path) -> None:
    """미해결 대기는 그 시도의 ``FILL_OBSERVER_OVERDUE`` 중 가장 큰 값이다(마지막 값이 아니다)."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-open", "BUY", 1_000)),
        ("TRANSPORT_SEND", _transport_send("attempt-open")),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-open", "0000000002", "20261117")),
        (
            "FILL_OBSERVER_OVERDUE",
            _overdue("attempt-open", "0000000002", "20261117", 125_000),
        ),
        (
            "FILL_OBSERVER_OVERDUE",
            _overdue("attempt-open", "0000000002", "20261117", 61_000),
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    (attempt,) = perf.read_leaf(leaf).attempts
    document = json.loads(perf.run(leaf_paths=(str(leaf),), as_json=True)[0])
    (symbol,) = document["symbols"]
    (unresolved,) = symbol["unresolved_attempts"]

    assert attempt["status"] == perf.STATUS_UNRESOLVED
    assert attempt["unresolved_waited_ms"] == 125_000
    assert unresolved["unresolved_waited_ms"] == 125_000
    assert unresolved["send_started_time"] == "091530"
    assert unresolved["send_latency_ms"] == 212


def test_an_unparseable_wait_is_null(tmp_path: Path) -> None:
    """정수가 아닌 ``waited_ms`` 는 0 으로 바뀌지 않는다 — 모른다고 적는다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-open", "BUY", 1_000)),
        ("EGRESS_RESULT_CONSUMED", _ack("attempt-open", "0000000002", "20261117")),
        (
            "FILL_OBSERVER_OVERDUE",
            _overdue("attempt-open", "0000000002", "20261117", "61000"),
        ),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    (attempt,) = perf.read_leaf(leaf).attempts

    assert attempt["unresolved_waited_ms"] is None


def test_the_same_leaf_twice_is_byte_identical(tmp_path: Path) -> None:
    """네 키가 다 찬 잎을 두 번 내보낸 JSON 이 바이트 동일하다."""
    rows = _round_trip_rows()
    rows.insert(2, ("TRANSPORT_SEND", _transport_send("attempt-buy")))
    rows.insert(
        3,
        (
            "FILL_OBSERVED",
            _partial(
                "attempt-buy",
                "0000008082",
                "20261117",
                filled=1,
                remaining=1,
                avg_krw=1_000,
                amount_krw=1_000,
            ),
        ),
    )
    rows.append(
        (
            "FILL_OBSERVER_OVERDUE",
            _overdue("attempt-buy", "0000008082", "20261117", 61_000),
        )
    )
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    first, first_code = perf.run(leaf_paths=(str(leaf),), as_json=True)
    second, second_code = perf.run(leaf_paths=(str(leaf),), as_json=True)

    assert first.encode("utf-8") == second.encode("utf-8")
    assert (first_code, second_code) == (0, 0)


def test_no_leaf_at_all_exits_one(tmp_path: Path) -> None:
    """읽을 잎이 없으면 «체결 0건» 이 아니라 거부다."""
    config_dir = tmp_path / "config" / "tos_runtime"
    config_dir.mkdir(parents=True)

    text, code = perf.run(
        state_dir=str(tmp_path / "state"), config_dir=config_dir, as_json=False
    )

    assert code == 1
    assert "(없음)" in text


# --------------------------------------------------------------------------- #
# 잔고 평탄 해제 — 결정 기록 DR-0006
# (``docs/plans/2026-12-04-tos-reservation-release-amendment.md`` §4)
# --------------------------------------------------------------------------- #

#: 런타임이 짓는 예약 id 모양 — ``resv-{계좌}-{종목}-{permit}``
#: (``tos/runtime/src/tos_runtime/rcl/reservation_identity.py``
#: ``permit_reservation_id``). **계좌 번호가 식별자 안에 들어 있다.**
RESERVATION = f"resv-{ACCOUNT}-{SYMBOL}-p1"
COMMAND = f"broker-flat-release-{RESERVATION}"
#: 같은 두 식별자에서 계좌만 빠진 모양 — 도구가 싣는 값.
MASKED_RESERVATION = f"resv-{flat_release.ACCOUNT_IN_ID_PLACEHOLDER}-{SYMBOL}-p1"
MASKED_COMMAND = f"broker-flat-release-{MASKED_RESERVATION}"


def _flat_release(
    reservation: str = RESERVATION,
    *,
    trading_date: str = "20261123",
    first_ms: int = 1_000,
    confirmation_ms: int = 1_600,
) -> tuple[str, dict[str, Any]]:
    """하나의 ``BROKER_FLAT_RELEASE`` — 런타임이 적는 칸 그대로.

    출처는 ``tos/runtime/src/tos_runtime/posttrade/broker_flat_release.py``
    ``_release`` 다. 수량도, 관측된 브로커 수량도 **없다** — 그 행에 그런 칸이 없다.
    이 행은 원장 전이 **앞에** 적힌다.
    """
    return (
        "BROKER_FLAT_RELEASE",
        {
            "reservation_id": reservation,
            "account": ACCOUNT,
            "instrument": SYMBOL,
            "reason": "BROKER_FLAT_RELEASE",
            "command_id": f"broker-flat-release-{reservation}",
            "trading_date": trading_date,
            "rcl_writer_epoch": 7,
            "rcl_last_seq": 42,
            "first_balance_read_started_ms": first_ms,
            "confirmation_balance_read_started_ms": confirmation_ms,
        },
    )


def _rcl_refused(
    reservation: str = RESERVATION, *, detail: str = "disk I/O error"
) -> tuple[str, dict[str, Any]]:
    """원장이 그 해제를 거부한 ``BROKER_FLAT_RELEASE_HELD``(``_release`` 의 실패 분기).

    이 행이 있으면 앞의 ``BROKER_FLAT_RELEASE`` 는 **풀리지 않았다** — 예약은
    ``POSITION_CONSUMED`` 로 남는다. ``__call__`` 이 ``RCL_REFUSED`` 를 ``_note`` 로
    보내지 않으므로 거부마다 한 줄씩 난다(프로세스당 한 번이 아니다).
    """
    return (
        "BROKER_FLAT_RELEASE_HELD",
        {
            "account": ACCOUNT,
            "instrument": SYMBOL,
            "verdict": "RCL_REFUSED",
            "reservation_id": reservation,
            "command_id": f"broker-flat-release-{reservation}",
            "detail": detail,
        },
    )


def _held(verdict: str) -> tuple[str, dict[str, Any]]:
    """풀 예약이 없던 평가의 ``BROKER_FLAT_RELEASE_HELD`` — 거래일 칸이 없다."""
    return (
        "BROKER_FLAT_RELEASE_HELD",
        {
            "account": ACCOUNT,
            "instrument": SYMBOL,
            "verdict": verdict,
            "settle_ms": 30_000,
            "confirm_interval_ms": 5_000,
        },
    )


def test_a_broker_flat_release_row_is_read_with_what_it_carries(
    tmp_path: Path,
) -> None:
    """원장 원인은 ``FINAL_QUANTITY_PROOF`` 뿐이라 이 해제의 사실은 이 행에만 있다."""
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, [_policy(), _flat_release()])

    report = perf.read_leaf(leaf)

    assert report.broker_flat_release_refusals == []
    assert report.broker_flat_releases == [
        {
            "reservation_id": MASKED_RESERVATION,
            "command_id": MASKED_COMMAND,
            "trading_date": "20261123",
            "rcl_writer_epoch": 7,
            "rcl_last_seq": 42,
            "balance_reads_gap_ms": 600,
        }
    ]


def test_the_identifiers_drop_the_account_number_they_embed(tmp_path: Path) -> None:
    """예약 id 는 ``resv-{계좌}-{종목}-{permit}`` 다 — 계좌를 그 행의 값으로 지운다.

    redactor 의 패턴 규칙은 이름표 없는 8자리 계좌를 가리지 않고, 값 규칙은 그 과정에
    ``*ACCOUNT*`` 환경변수가 있어야 한다. 그래서 식별자를 **읽는 자리에서** 뺀다 —
    문서가 그 번호를 아예 담지 않게.
    """
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, [_policy(), _flat_release()])

    (release,) = perf.read_leaf(leaf).broker_flat_releases

    assert ACCOUNT not in json.dumps(release)
    assert "account" not in release
    # permit 과 종목은 남는다 — 그것이 어느 예약인지를 말하는 부분이다.
    assert release["reservation_id"].endswith(f"-{SYMBOL}-p1")


def test_a_release_the_ledger_refused_is_not_a_release(tmp_path: Path) -> None:
    """증거 행은 원장 전이 **앞에** 적힌다 — 거부된 시도를 해제로 세면 안 된다.

    런타임 시험
    ``tos/runtime/tests/posttrade/test_broker_flat_release.py::test_an_rcl_error_holds_and_records_instead_of_raising``
    가 바로 이 모양을 낸다: ``BROKER_FLAT_RELEASE`` 뒤에 ``RCL_REFUSED`` 가 오고
    예약은 ``POSITION_CONSUMED`` 로 남는다.
    """
    rows = [_policy(), _flat_release(), _rcl_refused()]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert report.broker_flat_releases == []
    assert report.broker_flat_release_refusals == [
        {
            "reservation_id": MASKED_RESERVATION,
            "command_id": MASKED_COMMAND,
            "trading_date": "20261123",
            "detail": "disk I/O error",
        }
    ]


def test_a_refusal_detail_quoting_the_reservation_drops_the_account(
    tmp_path: Path,
) -> None:
    """원장의 from-state 거부는 사유 문장 안에 예약 식별자(= 계좌)를 인용한다."""
    detail = f"reservation {RESERVATION!r} is actually held at RELEASED"
    rows = [_policy(), _flat_release(), _rcl_refused(detail=detail)]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert ACCOUNT in detail
    [refusal] = report.broker_flat_release_refusals
    assert refusal["detail"] == (
        f"reservation {MASKED_RESERVATION!r} is actually held at RELEASED"
    )
    assert ACCOUNT not in json.dumps(report.broker_flat_release_refusals)


def test_a_refused_release_retried_and_taken_is_one_release(tmp_path: Path) -> None:
    """거부 뒤 다음 폴이 다시 적는다 — 예약 하나가 해제 두 건으로 세어지면 안 된다."""
    rows = [_policy(), _flat_release(), _rcl_refused(), _flat_release()]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert len(report.broker_flat_releases) == 1
    assert report.broker_flat_releases[0]["command_id"] == MASKED_COMMAND
    # 거부는 끝난 일이다 — 뒤의 성공이 그 예약을 풀었다.
    assert report.broker_flat_release_refusals == []


def test_a_refusal_on_one_day_is_not_erased_by_a_release_on_the_next(
    tmp_path: Path,
) -> None:
    """가르는 단위는 ``(거래일, command_id)`` 다 — D 의 거부가 D+1 의 해제에 가려지면 안 된다.

    명령 하나의 마지막 시도만 보면 D 는 아무 일 없던 날이 되고, 그래서 일지에서
    «무사고» 로 세어진다. 같은 예약이 D 에 거부로 끝났고 D+1 에 풀린 것이 사실이다.
    """
    rows = [
        _policy(),
        _flat_release(trading_date="20261123"),
        _rcl_refused(),
        _flat_release(trading_date="20261124"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert [item["trading_date"] for item in report.broker_flat_releases] == [
        "20261124"
    ]
    assert [
        (item["trading_date"], item["detail"])
        for item in report.broker_flat_release_refusals
    ] == [("20261123", "disk I/O error")]


def test_a_refusal_lands_on_the_day_of_the_attempt_it_follows(tmp_path: Path) -> None:
    """거부 행에는 ``trading_date`` 가 없다 — 날은 바로 앞 해제 행이 말한다.

    ``_release`` 가 두 줄을 잇따라 적으므로, 거부가 보일 때 그 명령의 마지막 해제
    행이 곧 그 시도다. 앞선 날의 시도도 풀지 못했다 — 런타임은 풀리지 않은 예약만
    다시 시도한다.
    """
    rows = [
        _policy(),
        _flat_release(trading_date="20261123"),
        _flat_release(trading_date="20261124"),
        _rcl_refused(detail="expected_seq mismatch"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert report.broker_flat_releases == []
    assert [
        (item["trading_date"], item["detail"])
        for item in report.broker_flat_release_refusals
    ] == [
        ("20261123", flat_release.FLAT_RELEASE_SUPERSEDED_DETAIL),
        ("20261124", "expected_seq mismatch"),
    ]


def test_an_attempt_with_no_refusal_row_did_not_release_when_a_later_day_retries(
    tmp_path: Path,
) -> None:
    """두 쓰기 사이에서 멈춘 날 — 거부 줄은 없지만 다음 날의 재시도가 미해제를 말한다."""
    rows = [
        _policy(),
        _flat_release(trading_date="20261123"),
        _flat_release(trading_date="20261124"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert [item["trading_date"] for item in report.broker_flat_releases] == [
        "20261124"
    ]
    (refusal,) = report.broker_flat_release_refusals
    assert refusal["trading_date"] == "20261123"
    assert refusal["detail"] == flat_release.FLAT_RELEASE_SUPERSEDED_DETAIL


def test_a_refusal_for_another_reservation_does_not_cancel_this_release(
    tmp_path: Path,
) -> None:
    """짝은 ``command_id`` 로 맞춘다 — 다른 예약의 거부가 이 해제를 지우지 않는다."""
    other = f"resv-{ACCOUNT}-{SYMBOL}-p2"
    rows = [
        _policy(),
        _flat_release(),
        _flat_release(other),
        _rcl_refused(other, detail="expected_seq mismatch"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert [item["reservation_id"] for item in report.broker_flat_releases] == [
        MASKED_RESERVATION
    ]
    (refusal,) = report.broker_flat_release_refusals
    assert refusal["reservation_id"].endswith("-p2")
    assert refusal["detail"] == "expected_seq mismatch"


def test_every_refusal_of_the_same_reservation_is_one_stuck_item(
    tmp_path: Path,
) -> None:
    """``RCL_REFUSED`` 는 거부마다 난다 — 한 예약은 한 항목이다."""
    rows = [
        _policy(),
        _flat_release(),
        _rcl_refused(),
        _flat_release(),
        _rcl_refused(detail="두 번째 거부"),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert report.broker_flat_releases == []
    (refusal,) = report.broker_flat_release_refusals
    assert refusal["detail"] == "두 번째 거부"


def test_a_leaf_without_a_flat_release_has_empty_lists(tmp_path: Path) -> None:
    """해제가 없는 잎은 «모름» 이 아니라 빈 목록이다 — 읽었고 한 건도 없었다."""
    rows = [_policy(), ("SEND_SEALED", _seal("attempt-buy", "BUY", 175_800))]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert report.broker_flat_releases == []
    assert report.broker_flat_release_refusals == []


def test_a_broker_flat_release_is_not_a_fill_nor_an_attempt(tmp_path: Path) -> None:
    """예약 해제는 체결도 전송도 아니다 — attempt 쪽 수를 하나도 건드리지 않는다."""
    rows = [
        _policy(),
        ("SEND_SEALED", _seal("attempt-buy", "BUY", 175_800)),
        ("FILL_OBSERVED", _fill("attempt-buy", "0000008082", "20261123")),
        _flat_release(),
    ]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert len(report.fills) == 1
    assert len(report.attempts) == 1
    assert report.attempts[0]["status"] == perf.STATUS_FILLED
    assert not perf._never_sent(report.attempts[0])
    assert len(report.broker_flat_releases) == 1


def test_a_release_with_one_unreadable_balance_read_leaves_the_gap_unknown(
    tmp_path: Path,
) -> None:
    """두 읽기 중 하나가 없으면 간격은 0 이 아니라 ``None`` 이다."""
    kind, payload = _flat_release()
    payload["confirmation_balance_read_started_ms"] = None
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, [_policy(), (kind, payload)])

    (release,) = perf.read_leaf(leaf).broker_flat_releases

    assert release["balance_reads_gap_ms"] is None
    assert release["reservation_id"] == MASKED_RESERVATION


def test_the_other_held_verdicts_are_neither_release_nor_refusal(
    tmp_path: Path,
) -> None:
    """``RCL_REFUSED`` 가 아닌 판정은 **풀 예약이 없던** 평가다 — 둘 중 어디에도 없다.

    그 행들은 ``trading_date`` 칸이 없어 날짜 행에 세울 근거도 없다.
    """
    rows = [_policy(), _held("NOT_ELIGIBLE"), _held("NOT_FLAT"), _held("SETTLING")]
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, rows)

    report = perf.read_leaf(leaf)

    assert report.broker_flat_releases == []
    assert report.broker_flat_release_refusals == []


def test_a_refusal_with_no_release_row_to_pair_is_ignored(tmp_path: Path) -> None:
    """짝지을 ``BROKER_FLAT_RELEASE`` 가 없는 거부는 날을 알 수 없다 — 세우지 않는다.

    런타임은 해제 행을 먼저 적으므로(``_release``) 이 모양은 그 행이 읽은 범위 밖에
    있을 때만 난다. 거래일은 해제 행에만 있다.
    """
    leaf = _write_leaf(tmp_path / "leaf" / SYMBOL, [_policy(), _rcl_refused()])

    report = perf.read_leaf(leaf)

    assert report.broker_flat_releases == []
    assert report.broker_flat_release_refusals == []
