"""보수 체결 시나리오의 체결 판정 — 계획 §4.3 의 미체결 · 부분 체결 · 불리한 가격."""

from __future__ import annotations

import json

import pytest

from ..conservative_fill import (
    LIMIT_PRICE_UNUSABLE,
    LIMIT_UNFILLED,
    PARTIAL_FILL_BELOW_ONE,
    ConservativeFillPlan,
    plan_from_json,
    resolve_fill,
)

_HIGH = "high_x100"

_LOW = "low_x100"

_LIMIT = 100_000

_PLAN = ConservativeFillPlan(
    bar_high_field=_HIGH,
    bar_low_field=_LOW,
    tick_units=2,
    limit_penetration_ticks=1,
    adverse_slippage_ticks=1,
    partial_fill_ratio=0.5,
    reprice_bars=1,
)


@pytest.mark.parametrize(
    ("buying", "values", "price"),
    [
        (True, {_LOW: _LIMIT - 2}, _LIMIT + 2),
        (False, {_HIGH: _LIMIT + 2}, _LIMIT - 2),
    ],
)
def test_a_penetrated_limit_fills_at_the_adverse_side_of_its_own_price(
    buying: bool, values: dict[str, int], price: int
) -> None:
    """관통한 봉에서 체결되고, 체결가는 지정가에서 불리한 쪽으로 밀린다."""
    outcome = resolve_fill(
        _PLAN, buying=buying, limit_price=_LIMIT, held_qty=10, values=values
    )

    assert outcome.price == price
    assert outcome.held_qty == 5
    assert outcome.reason is None


@pytest.mark.parametrize(
    ("buying", "values"),
    [
        (True, {_LOW: _LIMIT - 1}),
        (False, {_HIGH: _LIMIT + 1}),
    ],
)
def test_a_limit_the_bar_only_reached_does_not_fill(
    buying: bool, values: dict[str, int]
) -> None:
    """관통에 한 틱 모자라면 미체결이다 — 그 호가의 앞 순번이 먼저 채워진다."""
    outcome = resolve_fill(
        _PLAN, buying=buying, limit_price=_LIMIT, held_qty=10, values=values
    )

    assert outcome.price is None
    assert outcome.reason == LIMIT_UNFILLED


def test_a_bar_without_the_named_extreme_field_cannot_be_judged() -> None:
    """체결 여부를 정할 값이 없으면 체결로도 미체결로도 치지 않고 사유를 남긴다."""
    outcome = resolve_fill(
        _PLAN, buying=True, limit_price=_LIMIT, held_qty=10, values={_HIGH: _LIMIT}
    )

    assert outcome.price is None
    assert outcome.reason == LIMIT_PRICE_UNUSABLE


def test_a_fill_price_slippage_would_push_to_zero_is_refused() -> None:
    """불리한 쪽으로 민 체결가가 0 이하가 되면 체결이 아니다."""
    outcome = resolve_fill(
        _PLAN, buying=False, limit_price=1, held_qty=10, values={_HIGH: 3}
    )

    assert outcome.price is None
    assert outcome.reason == LIMIT_PRICE_UNUSABLE


def test_a_partial_fill_below_one_unit_is_not_a_fill() -> None:
    """한 계약에 못 미치는 부분 체결로 포지션을 열면 손익도 손절가도 0 인 유령이 선다."""
    outcome = resolve_fill(
        _PLAN, buying=True, limit_price=_LIMIT, held_qty=1, values={_LOW: _LIMIT - 2}
    )

    assert outcome.price is None
    assert outcome.reason == PARTIAL_FILL_BELOW_ONE


def test_an_exit_fills_its_whole_quantity() -> None:
    """청산은 쪼개지 않는다 — 남는 노출을 이 시뮬레이션이 표현하지 못한다."""
    outcome = resolve_fill(
        _PLAN,
        buying=False,
        limit_price=_LIMIT,
        held_qty=1,
        values={_HIGH: _LIMIT + 2},
        apply_partial=False,
    )

    assert outcome.held_qty == 1
    assert outcome.price == _LIMIT - 2


def test_the_published_note_carries_the_numbers_it_ran_with() -> None:
    """보고서가 싣는 문장은 이 판본의 가정 값을 담는다 — 모델 이름만으로는 복기되지 않는다."""
    note = _PLAN.note()

    assert str(_PLAN.limit_penetration_ticks) in note
    assert str(_PLAN.partial_fill_ratio) in note


@pytest.mark.parametrize(
    "document",
    [
        {**_PLAN.model_dump(), "unknown_key": 1},
        {**_PLAN.model_dump(), "tick_units": 0},
        {**_PLAN.model_dump(), "partial_fill_ratio": 0},
        {**_PLAN.model_dump(), "limit_penetration_ticks": "1"},
    ],
)
def test_assumptions_that_do_not_match_the_declaration_are_refused(
    document: dict[str, object],
) -> None:
    """선언과 다른 가정은 조용히 버려지지 않는다 — 오타 난 잎은 기본값이 아니라 거부다."""
    with pytest.raises(ValueError):
        plan_from_json(json.dumps(document))


def test_assumptions_that_are_not_json_are_refused() -> None:
    with pytest.raises(ValueError):
        plan_from_json("not json")


def test_the_declared_assumptions_round_trip_through_json() -> None:
    assert plan_from_json(json.dumps(_PLAN.model_dump())) == _PLAN
