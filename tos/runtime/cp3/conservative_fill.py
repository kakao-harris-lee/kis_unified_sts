"""보수 체결 시나리오 — 지정가가 관통된 봉에서만, 불리한 가격으로, 일부만 체결된다."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from tos.dsl import ScalarValue

__all__ = [
    "CONSERVATIVE_FILL_MODEL",
    "FILL_MODEL_CONSERVATIVE",
    "LIMIT_PRICE_UNUSABLE",
    "LIMIT_UNFILLED",
    "PARTIAL_FILL_BELOW_ONE",
    "UNFILLED_REASONS",
    "ConservativeFillPlan",
    "FillOutcome",
    "plan_from_json",
    "resolve_fill",
]

FILL_MODEL_CONSERVATIVE = "conservative_limit"

LIMIT_UNFILLED = "limit_unfilled"

PARTIAL_FILL_BELOW_ONE = "partial_fill_below_one"

LIMIT_PRICE_UNUSABLE = "limit_price_unusable"

UNFILLED_REASONS = (LIMIT_UNFILLED, PARTIAL_FILL_BELOW_ONE, LIMIT_PRICE_UNUSABLE)

CONSERVATIVE_FILL_MODEL = (
    "보수 체결 모델(계획 §4.3): 봉 t 의 결정은 그 봉의 price_field_key 값을 지정가로 "
    "삼아 다음 봉들에 걸리고 — 이것은 리플레이가 두는 가정이지 라이브가 내는 주문 "
    "가격이 아니다 — 그 봉이 지정가를 {penetration} 틱 관통했을 때만 체결된다 "
    "— 매수는 저가가 지정가 아래로, 매도는 고가가 지정가 위로 가야 한다. 체결가는 "
    "지정가에서 불리한 쪽으로 {slippage} 틱 민 값이고(틱 {tick} 단위), 수량은 결정 봉에서 "
    "도출한 수량의 {ratio} 만 체결된다. 관통하지 않은 봉에서는 다음 봉 가격으로 최대 "
    "{reprice} 번 다시 내고, 그 뒤에도 안 되면 그 결정은 체결되지 않은 채 센다 — 갭은 "
    "정확한 손절가가 아니라 그 봉의 불리한 가격으로 처리된다. 틱 격자 맞춤과 호가 잔량은 "
    "보지 않으므로 체결가는 격자 위가 아닐 수 있고, 체결 여부는 체결량이 아니라 가격 "
    "관통만으로 정한다. 부분 체결은 진입에만 걸린다 — 청산을 쪼개면 남는 노출을 이 "
    "시뮬레이션이 표현하지 못하므로, 청산 수량 쪽에서 이 모델은 보수적이지 않다 — "
    "미체결 판정은 반대로 라이브보다 비관적이다."
)


class ConservativeFillPlan(BaseModel):
    """이 시나리오가 딛고 선 가정 전부 — 전부 설정에서 읽어 넘어온 값이다."""

    # SAFETY: strict 는 실수로 적은 따옴표 친 숫자를 바꿔 받지 않고 거부하고, extra='forbid' 는 아무 규칙도 읽지 않는 키를 거부한다 — 오타 난 가정은 그러지 않으면 조용히 버려지고 아무도 정하지 않은 값으로 체결이 돈다
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    bar_high_field: str = Field(min_length=1)
    bar_low_field: str = Field(min_length=1)
    tick_units: int = Field(ge=1)
    limit_penetration_ticks: int = Field(ge=0)
    adverse_slippage_ticks: int = Field(ge=0)
    partial_fill_ratio: float = Field(gt=0.0, le=1.0)
    reprice_bars: int = Field(ge=0)

    def note(self) -> str:
        """이 가정들로 채운 모델 설명 — 보고서는 수치가 든 이 문장을 싣는다."""
        return CONSERVATIVE_FILL_MODEL.format(
            penetration=self.limit_penetration_ticks,
            slippage=self.adverse_slippage_ticks,
            tick=self.tick_units,
            ratio=self.partial_fill_ratio,
            reprice=self.reprice_bars,
        )


@dataclass(frozen=True)
class FillOutcome:
    """한 봉에서 지정가가 어떻게 됐는지 — 체결, 아니면 왜 아닌지."""

    price: int | None
    held_qty: int | None
    reason: str | None

    @property
    def filled(self) -> bool:
        return self.price is not None


def plan_from_json(raw: str) -> ConservativeFillPlan:
    """CLI 로 넘어온 가정을 선언된 모양으로 읽는다."""
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"보수 체결 가정이 JSON 이 아니다 — {exc}") from exc
    try:
        return ConservativeFillPlan.model_validate(document)
    except ValidationError as exc:
        raise ValueError(f"보수 체결 가정의 모양이 선언과 다르다 — {exc}") from exc


def _exact_positive_int(value: object) -> int | None:
    if type(value) is not int or value <= 0:
        return None
    return value


def resolve_fill(
    plan: ConservativeFillPlan,
    *,
    buying: bool,
    limit_price: int,
    held_qty: int,
    values: Mapping[str, ScalarValue],
    apply_partial: bool = True,
) -> FillOutcome:
    """이 봉에서 ``limit_price`` 지정가가 체결되는가, 된다면 얼마에 몇 개인가."""
    field_key = plan.bar_low_field if buying else plan.bar_high_field
    extreme = _exact_positive_int(values.get(field_key))
    if extreme is None:
        return FillOutcome(None, None, LIMIT_PRICE_UNUSABLE)

    penetration = plan.limit_penetration_ticks * plan.tick_units
    # SAFETY: 관통을 요구한다 — 저가가 지정가와 «같기만» 해도 체결로 치면 그 가격에 줄 서 있던 주문이 전부 체결됐다고 가정하는 것이고, 실제로는 그 호가에서 앞 순번이 먼저 채워져 미체결로 남는다
    touched = (
        extreme <= limit_price - penetration
        if buying
        else extreme >= limit_price + penetration
    )
    if not touched:
        return FillOutcome(None, None, LIMIT_UNFILLED)

    slippage = plan.adverse_slippage_ticks * plan.tick_units
    # SAFETY: 슬리피지는 언제나 불리한 쪽이다 — 매수는 더 비싸게, 매도는 더 싸게. 부호를 한쪽만 맞추면 SHORT tenant 의 성적이 슬리피지만큼 유리하게 나온다
    price = limit_price + slippage if buying else limit_price - slippage
    if price <= 0:
        return FillOutcome(None, None, LIMIT_PRICE_UNUSABLE)

    if not apply_partial:
        # SAFETY: 부분 체결은 진입에만 건다 — 청산을 쪼개면 남은 수량의 포지션이 계속 열려 있어야 하는데 이 시뮬레이션은 한 포지션을 통째로만 닫으므로, 쪼갠 수량으로 닫으면 남은 노출이 사라진 채 왕복이 적힌다. 그래서 청산 쪽은 이 모델이 낙관적이다
        return FillOutcome(price, held_qty, None)
    quantity = int(held_qty * plan.partial_fill_ratio)
    if quantity < 1:
        # SAFETY: 한 계약에 못 미치는 부분 체결은 체결이 아니다 — 0 수량으로 포지션을 열면 손절가도 왕복 손익도 0 인 유령 포지션이 서고, 다음 단계가 그것을 거래 수에 센다
        return FillOutcome(None, None, PARTIAL_FILL_BELOW_ONE)
    return FillOutcome(price, quantity, None)
