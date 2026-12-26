#!/usr/bin/env python3
"""판단 전용 tenant 의 «체결됐다면» 손익 — 결정 봉 종가로만, 실현 손익과 절대 안 섞인다."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from tools.tos_cp3.costs import CostAssumptions, load_cost_assumptions, round_trip_costs

__all__ = [
    "ASSUMPTIONS",
    "SLIPPAGE_IN_FILL_PRICE",
    "ENTRY_KIND",
    "EXIT_KINDS",
    "LONG",
    "SHORT",
    "SKIP_ENGINE_DISAGREES",
    "SKIP_NOT_ENGINE_COUNTED",
    "SKIP_PROBE_ENTRY",
    "Contract",
    "build_hypothetical_pnl",
]

ENTRY_KIND = "ACTION"

_EXECUTION_CONFIG = Path(__file__).resolve().parents[2] / "config" / "execution.yaml"

EXIT_KINDS = frozenset({"FLAT"})

# SAFETY: 참고 모델의 가정 목록이다 — 연구 모델은 점검이 제 목록을 싣는다(`fill_pnl_assumptions`). 여기에 고정해 두면 같은 리플레이의 포지션 줄이 «다음 봉 체결» 이라고 말하는 동안 손익 블록은 «결정 봉 종가 체결 · 슬리피지 없음» 이라고 적는다
ASSUMPTIONS = (
    "FILL_AT_DECISION_BAR_CLOSE",
    "FILL_ALWAYS_ASSUMED",
    "NO_FEES",
    "NO_SLIPPAGE",
    "ONE_CONTRACT",
    "ONE_POSITION_AT_A_TIME",
)

SLIPPAGE_IN_FILL_PRICE = "fill model (adverse ticks in the fill price)"

OPEN_MARK_BASIS = "OPEN_MARKED_TO_LAST_BAR"

FORCED_CLOSE_REASON = "LAST_BAR_FORCED_CLOSE"

EXCLUDE_SLIPPAGE_UNSET = "SLIPPAGE_UNSET"

SKIP_NOT_ENGINE_COUNTED = "NOT_ENGINE_COUNTED"
SKIP_ENGINE_DISAGREES = "ENGINE_DISAGREES"
SKIP_PROBE_ENTRY = "PROBE_ENTRY"

LONG, SHORT = "LONG", "SHORT"


@dataclass(frozen=True)
class Contract:
    """가상 손익이 딛고 선 계약 사실 — 전부 설정에서 읽은 값이다."""

    name: str | None
    multiplier_krw_per_point: int
    price_field: str
    price_scale: int


def _price(bar: Mapping[str, Any], contract: Contract) -> Decimal | None:
    """한 봉의 종가(지수 포인트). 읽히지 않으면 ``None`` — 지어내지 않는다."""
    for key in ("fields", "env_values"):
        values = bar.get(key)
        if not isinstance(values, Mapping) or contract.price_field not in values:
            continue
        raw = values[contract.price_field]
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            continue
        try:
            return Decimal(str(raw)) / Decimal(contract.price_scale)
        except (InvalidOperation, ArithmeticError):
            continue
    return None


def _num(value: Decimal) -> str:
    """``perf`` 와 같은 수 표기 — 지수 표기 없이, 꼬리 0 없이."""
    normalized = value.normalize()
    text = format(normalized, "f")
    return "0" if text in ("-0", "0E+0") else text


def _points(entry: Decimal, exit_price: Decimal, direction: str) -> Decimal:
    """방향을 지킨 손익(포인트). SHORT 는 부호가 뒤집힌다."""
    # SAFETY: 한쪽 부호를 빠뜨리면 SHORT tenant 의 성적이 정확히 뒤집혀 나온다(비협상 규칙 «Futures must preserve long/short symmetry»)
    return exit_price - entry if direction == LONG else entry - exit_price


def _note(bar: Mapping[str, Any], kind: Any, reason: str | None) -> dict[str, Any]:
    """합계에서 빠진 결정 봉 한 줄. ``reason`` 이 ``None`` 이면 사유 키를 달지 않는다."""
    note: dict[str, Any] = {
        "time_kst": bar.get("time_kst"),
        "decision_kind": kind,
        "rule_id": bar.get("decision_rule_id"),
    }
    if reason is not None:
        note["reason"] = reason
    return note


def _fill_bar(values: Mapping[str, Any], prefix: str) -> dict[str, Any]:
    """One side of a simulated fill, in the bar shape :func:`_trade` reads."""
    return {
        "time_kst": values.get(f"{prefix}_time_kst"),
        "decision_rule_id": values.get(f"{prefix}_rule_id"),
    }


def _held_qty(raw: Any) -> int:
    """A simulated fill's quantity. A fill that does not say holds one — never zero."""
    return raw if type(raw) is int and raw > 0 else 1


def _fill_price(raw: Any, contract: Contract) -> Decimal | None:
    """A simulated fill's integer price in index points, or ``None`` when unreadable."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        return Decimal(str(raw)) / Decimal(contract.price_scale)
    except (InvalidOperation, ArithmeticError):
        return None


def _last_priced(
    bars: Sequence[Mapping[str, Any]], contract: Contract
) -> tuple[Mapping[str, Any], Decimal] | None:
    """The last bar whose close is readable, for marking or forcing an open position."""
    found: tuple[Mapping[str, Any], Decimal] | None = None
    for bar in bars:
        price = _price(bar, contract)
        if price is not None:
            found = (bar, price)
    return found


def _simulated_pairs(
    fills: Mapping[str, Any],
    *,
    direction: str,
    contract: Contract,
    costs: CostAssumptions,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """``(trades, still-open entry)`` from the SIMULATION's own fills (plan P4 §4 S3)."""
    trades: list[dict[str, Any]] = []
    for trip in fills.get("round_trips") or []:
        entry_price = _fill_price(trip.get("entry_price"), contract)
        exit_price = _fill_price(trip.get("exit_price"), contract)
        if entry_price is None or exit_price is None:
            continue
        trades.append(
            _trade(
                {
                    "bar": _fill_bar(trip, "entry"),
                    "price": entry_price,
                    "held_qty": _held_qty(trip.get("held_qty")),
                },
                _fill_bar(trip, "exit"),
                exit_price,
                direction,
                contract,
                costs,
            )
        )
    raw_open = fills.get("open_entry")
    if not isinstance(raw_open, Mapping):
        return trades, None
    open_price = _fill_price(raw_open.get("entry_price"), contract)
    if open_price is None:
        return trades, None
    return trades, {
        "bar": _fill_bar(raw_open, "entry"),
        "price": open_price,
        "held_qty": _held_qty(raw_open.get("held_qty")),
    }


def _not_an_engine_decision(bar: Mapping[str, Any]) -> str | None:
    """이 봉의 결정을 엔진이 낸 것으로 볼 수 없는 사유, 볼 수 있으면 ``None``."""
    if bar.get("decision_disagrees") is True:
        return SKIP_ENGINE_DISAGREES
    if bar.get("counted") is not True:
        return SKIP_NOT_ENGINE_COUNTED
    return None


def build_hypothetical_pnl(
    bars: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    contract: Contract,
    instrument: str | None = None,
    probe_rule_ids: frozenset[str] = frozenset(),
    session_ended: bool = True,
    fills: Mapping[str, Any] | None = None,
    fill_assumptions: Sequence[str] | None = None,
    fill_price_includes_slippage: bool = False,
    slippage_override: tuple[Decimal, str] | None = None,
    config_path: Path = _EXECUTION_CONFIG,
) -> dict[str, Any]:
    """진입 판단 봉과 다음 청산 판단 봉을 짝지어 «체결됐다면» 손익을 센다.

    ``slippage_override`` 는 ``(비율, 출처)`` — 연구 리플레이가 공용 키 대신 쓰는 값이다.
    """
    trades: list[dict[str, Any]] = []
    unpriced: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    open_entry: dict[str, Any] | None = None
    last_priced: tuple[Mapping[str, Any], Decimal] | None = None

    costs = CostAssumptions(None, None, None, {})
    if contract.name is not None:
        try:
            costs = load_cost_assumptions(config_path, contract.name)
        except (ValueError, OSError, ArithmeticError):
            # SAFETY: 등록 전 계약·읽을 수 없는 파일·숫자가 아닌 비용률 모두 기존 비용 전 손익을 유지하고 비용 후 값만 미설정으로 낸다 — 여기서 예외가 올라가면 바 문서 내보내기 전체가 멈춘다
            pass

    if slippage_override is not None:
        # SAFETY: 연구 전용 비율은 여기서만 공용 키를 덮는다 — 그 비율을 `config/execution.yaml::cost_assumptions.hypothetical_slippage` 에 넣으면 같은 수가 대시보드 «가정 손익» 과 계좌 위험 사실의 주식 계약까지 바꾼다
        ratio, source = slippage_override
        costs = replace(
            costs, slippage=ratio, sources={**costs.sources, "slippage": source}
        )

    if fill_price_includes_slippage and costs.slippage is not None:
        # SAFETY: 보수 시나리오의 체결가에는 이미 `adverse_slippage_ticks` 가 들어 있다 — 비용 쪽 슬리피지를 또 빼면 같은 비용을 두 번 세고(46,738.5원이 44,736.92원이 된다), 어느 쪽이 모델의 가정인지 읽는 사람이 알 수 없게 된다
        costs = replace(
            costs,
            slippage=Decimal(0),
            sources={**costs.sources, "slippage": SLIPPAGE_IN_FILL_PRICE},
        )

    if fills is not None:
        # SAFETY: 시뮬레이션이 낸 체결만 센다 — 같은 봉들을 여기서 다시 짝지으면 체결 모델이 둘이 되고, 리플레이가 보여 준 손절 봉과 합계의 거래가 서로 다른 것을 말한다
        trades, open_entry = _simulated_pairs(
            fills, direction=direction, contract=contract, costs=costs
        )
        return _document(
            trades,
            open_entry=open_entry,
            last_priced=_last_priced(bars, contract),
            unpriced=unpriced,
            skipped=skipped,
            direction=direction,
            contract=contract,
            instrument=instrument,
            session_ended=session_ended,
            costs=costs,
            fill_assumptions=fill_assumptions,
        )

    for bar in bars:
        price = _price(bar, contract)
        # SAFETY: 마지막 봉 표시는 **모든** 봉의 종가를 후보로 본다 — 종가는 생산자가 발행한 시장 사실이라 결정이 엔진 것이 아니어도 참이고, 결정 봉만 보면 미청산 포지션이 마지막 «결정» 에서 닫혀 그날 결과가 조용히 틀린다
        if price is not None:
            last_priced = (bar, price)

        kind = bar.get("decision_kind")
        if kind not in (ENTRY_KIND, *EXIT_KINDS):
            continue

        not_engine = _not_an_engine_decision(bar)
        if not_engine is not None:
            skipped.append(_note(bar, kind, not_engine))
            continue
        if kind == ENTRY_KIND and bar.get("decision_rule_id") in probe_rule_ids:
            skipped.append(_note(bar, kind, SKIP_PROBE_ENTRY))
            continue
        if price is None:
            unpriced.append(_note(bar, kind, None))
            continue

        if kind == ENTRY_KIND:
            if open_entry is None:
                open_entry = {"bar": bar, "price": price}
            continue
        if open_entry is not None:
            trades.append(_trade(open_entry, bar, price, direction, contract, costs))
            open_entry = None

    return _document(
        trades,
        open_entry=open_entry,
        last_priced=last_priced,
        unpriced=unpriced,
        skipped=skipped,
        direction=direction,
        contract=contract,
        instrument=instrument,
        session_ended=session_ended,
        costs=costs,
        fill_assumptions=fill_assumptions,
    )


def _document(
    trades: list[dict[str, Any]],
    *,
    open_entry: dict[str, Any] | None,
    last_priced: tuple[Mapping[str, Any], Decimal] | None,
    unpriced: list[dict[str, Any]],
    skipped: list[dict[str, Any]],
    direction: str,
    contract: Contract,
    instrument: str | None,
    session_ended: bool,
    costs: CostAssumptions,
    fill_assumptions: Sequence[str] | None = None,
) -> dict[str, Any]:
    """미청산 포지션 처리와 합계 — 결정 짝짓기와 시뮬레이션 체결이 공유하는 꼬리."""
    open_position: dict[str, Any] | None = None
    if open_entry is not None and last_priced is not None:
        bar, price = last_priced
        if session_ended:
            trades.append(
                _trade(open_entry, bar, price, direction, contract, costs, forced=True)
            )
        else:
            open_position = _open_position(open_entry, bar, price, direction, contract)

    total_points = sum((Decimal(t["points"]) for t in trades), Decimal(0))
    total_krw = sum((Decimal(t["hypothetical_pnl_krw"]) for t in trades), Decimal(0))
    net_values = [t["hypothetical_pnl_after_costs_krw"] for t in trades]
    net_total = None
    # SAFETY: 비용 후 합계의 None 은 «비용률을 모른다» 만 뜻한다 — 거래 없는 날까지 None 으로 내면 화면이 «뺄 비용이 없다» 와 «비용을 못 읽었다» 를 구분하지 못한다
    if None not in net_values:
        net_total = _num(sum((Decimal(value) for value in net_values), Decimal(0)))
    return {
        "hypothetical": True,
        "direction": direction,
        "instrument": instrument,
        "contract": contract.name,
        "multiplier_krw_per_point": contract.multiplier_krw_per_point,
        "price_field": contract.price_field,
        "price_scale": contract.price_scale,
        "assumptions": list(
            ASSUMPTIONS if fill_assumptions is None else fill_assumptions
        ),
        "cost_assumptions": {
            "commission_rate": (
                None if costs.commission_rate is None else _num(costs.commission_rate)
            ),
            "sell_tax_rate": (
                None if costs.sell_tax_rate is None else _num(costs.sell_tax_rate)
            ),
            "slippage": None if costs.slippage is None else _num(costs.slippage),
            "sources": costs.sources,
        },
        "after_costs_excludes": (
            [] if costs.slippage is not None else [EXCLUDE_SLIPPAGE_UNSET]
        ),
        "session_ended": session_ended,
        "trades": trades,
        "totals": {
            "trades": len(trades),
            "wins": sum(1 for t in trades if Decimal(t["points"]) > 0),
            "points": _num(total_points) if trades else None,
            "hypothetical_pnl_krw": _num(total_krw) if trades else None,
            "forced_closes": sum(1 for t in trades if t["forced_close"]),
        },
        "open_position": open_position,
        "skipped_decisions": skipped,
        "unpriced_decisions": unpriced,
        "hypothetical_pnl_after_costs_krw": net_total,
    }


def _open_position(
    entry: Mapping[str, Any],
    as_of_bar: Mapping[str, Any],
    as_of_price: Decimal,
    direction: str,
    contract: Contract,
) -> dict[str, Any]:
    """아직 닫히지 않은 포지션을 마지막 봉 종가로 **평가**한 것."""
    entry_bar = entry["bar"]
    entry_price: Decimal = entry["price"]
    points = _points(entry_price, as_of_price, direction)
    return {
        "entry_time_kst": entry_bar.get("time_kst"),
        "entry_rule_id": entry_bar.get("decision_rule_id"),
        "entry_price_points": _num(entry_price),
        "as_of_time_kst": as_of_bar.get("time_kst"),
        "as_of_price_points": _num(as_of_price),
        "points": _num(points),
        "unrealized_pnl_krw": _num(
            points
            * Decimal(contract.multiplier_krw_per_point)
            * Decimal(_held_qty(entry.get("held_qty")))
        ),
        "basis": OPEN_MARK_BASIS,
    }


def _trade(
    entry: Mapping[str, Any],
    exit_bar: Mapping[str, Any],
    exit_price: Decimal,
    direction: str,
    contract: Contract,
    costs: CostAssumptions,
    *,
    forced: bool = False,
) -> dict[str, Any]:
    """가상 거래 한 건."""
    entry_bar = entry["bar"]
    entry_price: Decimal = entry["price"]
    points = _points(entry_price, exit_price, direction)
    multiplier = Decimal(contract.multiplier_krw_per_point)
    quantity = _held_qty(entry.get("held_qty"))
    units = multiplier * quantity
    buy_price, sell_price = (
        (entry_price, exit_price) if direction == LONG else (exit_price, entry_price)
    )
    buy_amount, sell_amount = buy_price * units, sell_price * units
    gross = points * multiplier * quantity
    cost = round_trip_costs(buy_amount, sell_amount, costs)["total"]
    net = None if cost is None else gross - cost
    if net is not None and costs.slippage is not None:
        # SAFETY: 슬리피지는 편도 거래대금 비율로 매수와 매도 양쪽에 한 번씩 적용한다.
        net -= (buy_amount + sell_amount) * costs.slippage
    return {
        "entry_time_kst": entry_bar.get("time_kst"),
        "entry_rule_id": entry_bar.get("decision_rule_id"),
        "entry_price_points": _num(entry_price),
        "exit_time_kst": exit_bar.get("time_kst"),
        "exit_rule_id": None if forced else exit_bar.get("decision_rule_id"),
        "exit_price_points": _num(exit_price),
        "points": _num(points),
        # SAFETY: 보유 수량을 곱한다 — 10주 왕복을 1주 손익으로 적으면 화면의 가상 손익이 실제 규모의 1/10 로 보이고, 다음 단계가 그 수에서 손절·목표 임계를 고른다
        "hypothetical_pnl_krw": _num(gross),
        "forced_close": forced,
        "forced_close_reason": FORCED_CLOSE_REASON if forced else None,
        "hypothetical_pnl_after_costs_krw": None if net is None else _num(net),
    }
