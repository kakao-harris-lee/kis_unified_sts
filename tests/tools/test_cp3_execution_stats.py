"""체결 분류와 손절 집행 결과 및 가격 경로의 순수 계산 검증."""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from tools.tos_cp3.execution_stats import (
    classify_fill,
    fill_state_counts,
    price_path,
    same_side_retry_count_estimated,
    stop_execution,
)

D = Decimal


@pytest.mark.parametrize(
    ("ordered_qty", "filled_qty", "expected"),
    [
        (3, None, "UNKNOWN"),
        (3, 0, "UNFILLED"),
        (3, 1, "PARTIAL"),
        (3, 2, "PARTIAL"),
        (3, 3, "FULL"),
        (3, 4, "FULL"),
    ],
)
def test_classify_fill_branches(
    ordered_qty: int, filled_qty: int | None, expected: str
) -> None:
    assert classify_fill(ordered_qty, filled_qty) == expected


@pytest.mark.parametrize("ordered_qty", [0, -1])
def test_classify_fill_rejects_nonpositive_order(ordered_qty: int) -> None:
    with pytest.raises(ValueError):
        classify_fill(ordered_qty, 0)


def test_classify_fill_rejects_negative_fill() -> None:
    with pytest.raises(ValueError):
        classify_fill(3, -1)


@pytest.mark.parametrize(
    ("ordered_qty", "filled_qty"),
    [(True, 1), (False, 1), (1, True), (1, False)],
)
def test_classify_fill_rejects_bool_quantities(
    ordered_qty: int, filled_qty: int
) -> None:
    with pytest.raises(ValueError):
        classify_fill(ordered_qty, filled_qty)


def test_fill_state_counts_empty_has_all_keys_in_order() -> None:
    counts = fill_state_counts([])

    assert counts == {"full": 0, "partial": 0, "unfilled": 0, "unknown": 0}
    assert list(counts) == ["full", "partial", "unfilled", "unknown"]


def test_fill_state_counts_groups_every_state() -> None:
    fills = [(3, 3), (4, 2), (2, 0), (1, None), (2, 5), (5, 1)]

    assert fill_state_counts(fills) == {
        "full": 2,
        "partial": 2,
        "unfilled": 1,
        "unknown": 1,
    }


@pytest.mark.parametrize(
    ("sends", "expected"),
    [
        ([], 0),
        ([("BUY", 0), ("BUY", 0), ("BUY", 1)], 2),
        ([("BUY", 0), ("SELL", 0), ("BUY", 0)], 0),
        ([("BUY", None), ("BUY", 1)], 0),
        ([("SELL", 0), ("SELL", None), ("SELL", 2)], 1),
        ([("BUY", 2), ("BUY", 0)], 0),
    ],
)
def test_same_side_retry_count_estimated(
    sends: list[tuple[str, int | None]], expected: int
) -> None:
    assert same_side_retry_count_estimated(sends) == expected


@pytest.mark.parametrize("side", ["HOLD", "buy", ""])
def test_same_side_retry_count_estimated_rejects_unknown_side(side: str) -> None:
    with pytest.raises(ValueError):
        same_side_retry_count_estimated([("BUY", 0), (side, 0)])


@pytest.mark.parametrize(
    "sends",
    [
        [("BUY", True), ("BUY", 0)],
        [("BUY", 0), ("BUY", False)],
    ],
)
def test_same_side_retry_count_estimated_rejects_bool_fill(
    sends: list[tuple[str, int | None]],
) -> None:
    with pytest.raises(ValueError):
        same_side_retry_count_estimated(sends)


def test_seeded_synthetic_fill_states_match_simple_reference() -> None:
    rng = random.Random(6021)

    for _ in range(20):
        fills = [
            (ordered, rng.choice([None, 0, 1, ordered, ordered + 1]))
            for ordered in [rng.randint(1, 5) for _ in range(12)]
        ]
        expected = {"full": 0, "partial": 0, "unfilled": 0, "unknown": 0}
        for ordered, filled in fills:
            if filled is None:
                expected["unknown"] += 1
            elif filled == 0:
                expected["unfilled"] += 1
            elif filled < ordered:
                expected["partial"] += 1
            else:
                expected["full"] += 1
        assert fill_state_counts(fills) == expected


def test_stop_execution_without_stop_is_unobserved() -> None:
    assert (
        stop_execution(
            stop_fired=False,
            sent=True,
            ordered_qty=2,
            filled_qty=2,
            query_failed=True,
        )
        == "UNOBSERVED"
    )


def test_stop_execution_query_failure_precedes_fill_observation() -> None:
    assert (
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=2,
            filled_qty=2,
            query_failed=True,
        )
        == "QUERY_FAILED"
    )


def test_stop_execution_full_fill_is_observed() -> None:
    assert (
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=2,
            filled_qty=2,
            query_failed=False,
        )
        == "OBSERVED"
    )


def test_stop_execution_zero_fill_is_unfilled() -> None:
    assert (
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=2,
            filled_qty=0,
            query_failed=False,
        )
        == "UNFILLED"
    )


def test_stop_execution_zero_fill_without_order_is_unfilled() -> None:
    assert (
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=None,
            filled_qty=0,
            query_failed=False,
        )
        == "UNFILLED"
    )


def test_stop_execution_fired_without_send_is_not_sent() -> None:
    assert (
        stop_execution(
            stop_fired=True,
            sent=False,
            ordered_qty=2,
            filled_qty=0,
            query_failed=False,
        )
        == "NOT_SENT"
    )


def test_stop_execution_without_a_send_cannot_have_failed_a_query() -> None:
    """보내지 않은 주문에는 조회 실패가 없다 — 미전송이 조회 실패보다 앞선다."""
    assert (
        stop_execution(
            stop_fired=True,
            sent=False,
            ordered_qty=2,
            filled_qty=None,
            query_failed=True,
        )
        == "NOT_SENT"
    )


def test_stop_execution_partial_fill_is_partial() -> None:
    assert (
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=2,
            filled_qty=1,
            query_failed=False,
        )
        == "PARTIAL"
    )


def test_stop_execution_partial_without_an_order_quantity_is_not_invented() -> None:
    """주문 수량을 모르면 부분과 전량을 가를 수 없다 — PARTIAL 을 지어내지 않는다."""
    assert (
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=None,
            filled_qty=1,
            query_failed=False,
        )
        is None
    )


@pytest.mark.parametrize("stop_fired", [False, True])
@pytest.mark.parametrize(
    ("ordered_qty", "filled_qty"), [(0, 0), (-1, 0), (2, -1)]
)
def test_stop_execution_rejects_invalid_quantities_before_stop_check(
    stop_fired: bool, ordered_qty: int | None, filled_qty: int | None
) -> None:
    with pytest.raises(ValueError):
        stop_execution(
            stop_fired=stop_fired,
            sent=True,
            ordered_qty=ordered_qty,
            filled_qty=filled_qty,
            query_failed=False,
        )


@pytest.mark.parametrize(
    ("ordered_qty", "filled_qty"),
    [(True, 1), (False, 1), (1, True), (1, False)],
)
def test_stop_execution_rejects_bool_quantities(
    ordered_qty: int | None, filled_qty: int | None
) -> None:
    with pytest.raises(ValueError):
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=ordered_qty,
            filled_qty=filled_qty,
            query_failed=False,
        )


@pytest.mark.parametrize(
    ("ordered_qty", "filled_qty"), [(2, None), (None, None), (None, 1)]
)
def test_stop_execution_unknown_quantity_is_not_invented(
    ordered_qty: int | None, filled_qty: int | None
) -> None:
    assert (
        stop_execution(
            stop_fired=True,
            sent=True,
            ordered_qty=ordered_qty,
            filled_qty=filled_qty,
            query_failed=False,
        )
        is None
    )


def test_price_path_buy_above_decision_has_positive_decision_to_send() -> None:
    path = price_path("BUY", D(100), D(102), D(101))

    assert path == {
        "decision_to_send_krw": D(2),
        "decision_to_send_bp": D(200),
        "send_to_fill_krw": D(-1),
        "send_to_fill_bp": D(-10_000) / D(102),
    }
    assert list(path) == [
        "decision_to_send_krw",
        "decision_to_send_bp",
        "send_to_fill_krw",
        "send_to_fill_bp",
    ]


def test_price_path_sell_below_send_has_positive_send_to_fill() -> None:
    path = price_path("SELL", D(100), D(99), D(98))

    assert path == {
        "decision_to_send_krw": D(1),
        "decision_to_send_bp": D(100),
        "send_to_fill_krw": D(1),
        "send_to_fill_bp": D(10_000) / D(99),
    }


def test_price_path_missing_fill_only_clears_send_to_fill() -> None:
    assert price_path("BUY", D(100), D(102), None) == {
        "decision_to_send_krw": D(2),
        "decision_to_send_bp": D(200),
        "send_to_fill_krw": None,
        "send_to_fill_bp": None,
    }


@pytest.mark.parametrize(
    ("decision_price", "sent_price", "fill_price", "expected"),
    [
        (
            None,
            D(102),
            D(101),
            {
                "decision_to_send_krw": None,
                "decision_to_send_bp": None,
                "send_to_fill_krw": D(-1),
                "send_to_fill_bp": D(-10_000) / D(102),
            },
        ),
        (
            D(100),
            None,
            D(101),
            {
                "decision_to_send_krw": None,
                "decision_to_send_bp": None,
                "send_to_fill_krw": None,
                "send_to_fill_bp": None,
            },
        ),
    ],
)
def test_price_path_missing_segment_endpoint_clears_that_segment(
    decision_price: Decimal | None,
    sent_price: Decimal | None,
    fill_price: Decimal | None,
    expected: dict[str, Decimal | None],
) -> None:
    assert price_path("BUY", decision_price, sent_price, fill_price) == expected


@pytest.mark.parametrize(
    ("side", "decision_price", "sent_price", "fill_price"),
    [
        ("HOLD", D(100), D(101), D(102)),
        ("BUY", D(0), D(101), D(102)),
        ("BUY", D(100), D(0), D(102)),
    ],
)
def test_price_path_propagates_adverse_diff_errors(
    side: str,
    decision_price: Decimal,
    sent_price: Decimal,
    fill_price: Decimal,
) -> None:
    with pytest.raises(ValueError):
        price_path(side, decision_price, sent_price, fill_price)
