"""계좌 하나의 사실 수집 — 잎에서 계좌 합산(A3).

설계 ``docs/plans/2026-12-05-tos-account-risk-design.md`` §4.2 · §4.5, 작업 지시
``docs/plans/2026-12-05-tos-r2-3-briefs.md`` §2 · §3 · §4.

:func:`collect` 이 :class:`tools.tos_cp3.account_risk.AccountFacts` 를 만들고
:func:`verdict` 가 그것을 판정한다. 이 모듈은 값을 **지어내지 않는다** — 읽지 못한
것은 불완전 사유로 싣고, 그 계좌는 ``UNKNOWN`` 이 된다.

읽기는 이미 있는 리더만 쓴다: 체결과 잎을 넘는 FIFO 는 :mod:`tools.tos_cp3.perf`,
주문을 낸 봉은 :mod:`tools.tos_cp3.status_board` 의 결정 기록과
:func:`tools.tos_cp3.export_symbols._bar_at_or_before`, 봉 종가는 내보낸 봉 문서
(:mod:`tools.tos_cp3.export_bars`)를 :func:`tools.tos_cp3.day_report._bar_price` 와
같은 도출로, 가상 손익은 :func:`tools.tos_cp3.hypothetical_pnl.build_hypothetical_pnl`,
거래일 달력과 밀린 세션은 :mod:`tools.tos_cp3.session_day`, 브로커 종료 점검은
:func:`tools.tos_cp3.day_report.read_end_check` 다.

**판정 시각보다 뒤는 읽지 않는다.** 봉은 마감(시작 + 60s)이 판정 시각 이하인 것만,
체결은 그 주문의 결정 봉이 판정 시각 이하인 것만 센다. 뒤에 체결이나 봉이 더 쌓여도
같은 판정 시각의 사실 묶음은 바뀌지 않는다.

Firewall: legacy side (``tools/``). ``tos`` / ``tos_runtime`` import 없음.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import (  # noqa: E402
    account_risk,
    account_risk_config,
    costs,
    day_report,
    export_bars,
    export_symbols,
    hypothetical_pnl,
    perf,
    session_day,
    status_board,
)
from tools.tos_cp3 import session_inputs as si  # noqa: E402

__all__ = [
    "CALENDAR_DISAGREES",
    "COST_RATE_UNSET",
    "DECISION_BAR_UNKNOWN",
    "HYPOTHETICAL",
    "LEAF_UNREADABLE",
    "LIVE_LEAF_UNRESOLVED",
    "REALIZED",
    "UNATTRIBUTED_FILL",
    "UNMATCHED_SELL_FILL",
    "BarDay",
    "BarMark",
    "LeafFacts",
    "SessionEndCheck",
    "TenantFacts",
    "bar_mark",
    "collect",
    "collect_account",
    "discover_leaves",
    "read_bar_days",
    "read_end_checks",
    "read_tenant",
    "session_shift_s",
]

#: 잎 하나를 통째로 읽지 못했다(설계 §4.2 «읽지 못한 잎») — 그 tenant 의 손실과
#: 보유가 통째로 빠지므로 날에 묶이지 않는다.
LEAF_UNREADABLE: Final = "LEAF_UNREADABLE"

#: 살아 있는 잎의 결과가 정해지지 않은 전송 · 부분 체결. 브로커 미접수로 닫힌 것은
#: 빼고 센다(설계 §4.2). 보관된 잎의 같은 사실은
#: :data:`account_risk.ARCHIVED_LEAF_UNRESOLVED` 다 — 그쪽만 ``PAST_DAY_ACK`` 로 지워진다.
LIVE_LEAF_UNRESOLVED: Final = "LIVE_LEAF_UNRESOLVED"

UNMATCHED_SELL_FILL: Final = "UNMATCHED_SELL_FILL"
UNATTRIBUTED_FILL: Final = "UNATTRIBUTED_FILL"
COST_RATE_UNSET: Final = "COST_RATE_UNSET"

#: 주문이나 봉을 시간 위에 세울 수 없다 — 결정 기록이 없거나 봉 id 가 모양이 아니다.
#: 손익의 날은 체결 행이 말하지만 **봉 시각**은 결정 기록만 안다(연속 손실의 순서가
#: 그 시각이다 — 설계 §4.3).
DECISION_BAR_UNKNOWN: Final = "DECISION_BAR_UNKNOWN"

#: 한 계좌의 tenant 들이 서로 다른 거래일 달력을 선언한다 — 보유 거래일 수가 갈린다.
CALENDAR_DISAGREES: Final = "CALENDAR_DISAGREES"

LONG: Final = hypothetical_pnl.LONG

#: 설정의 ``pnl_basis`` 두 값(설계 §5). ``REALIZED`` 는 브로커 체결, ``HYPOTHETICAL``
#: 은 주문이 나가지 않는 tenant 의 «체결됐다면» 손익이다.
REALIZED: Final = "REALIZED"
HYPOTHETICAL: Final = "HYPOTHETICAL"

#: 주식 한 주의 «1 포인트» 는 1 원이다 — 선물만 계약 배수를 곱한다.
_STOCK_UNIT_VALUE = Decimal(1)

#: 봉 시각을 모르는 청산 · 진입을 세우는 자리 — 청산은 그 거래일의 끝, 진입은 시작이다.
#: 오늘의 청산이 끝으로 가면 판정 시각보다 뒤라 측정 경로에서 빠지고 그 포지션은 보유로
#: 남는다. :data:`DECISION_BAR_UNKNOWN` 이 그 계좌를 UNKNOWN 으로 두므로 빠진 손실이
#: 허용으로 읽히지는 않는다 — 반대로 앞에 두면 그 손실이 세어진 것처럼 보인다.
_UNKNOWN_CLOSE_TIME: Final = time.max
_UNKNOWN_ENTRY_TIME: Final = time.min

_ZERO = Decimal(0)


@dataclass(frozen=True)
class BarMark:
    """닫힌 봉 하나 — 종목 · 거래일 · 시각 · 마감(epoch ms) · 종가.

    ``close`` 가 ``None`` 이면 그 봉의 종가를 읽지 못했다는 뜻이다(지어내지 않는다).
    """

    instrument: str
    trading_date: date
    bar_time: time
    close_ms: int
    close: Decimal | None


@dataclass(frozen=True)
class SessionEndCheck:
    """끝난 세션 하나의 브로커 종료 점검(런북 §7.2-f-2).

    ``outcome`` 이 ``None`` 이면 **기록이 없다** — 설계 §4.2 의 «없는 기록은 일치가
    아니다» 다.
    """

    trading_date: date
    outcome: str | None = None
    holding_qty: int | None = None


@dataclass(frozen=True)
class LeafFacts:
    """한 잎 — ``perf`` 가 읽은 체결과, 그 주문의 봉을 찾는 결정 기록."""

    path: Path
    archived: bool
    report: perf.LeafReport
    records: tuple[dict[str, Any], ...] = ()
    #: 그 잎의 첫 봉 시각(ms). 잎들의 FIFO 순서가 이것으로 정해진다.
    started_ms: int | None = None


@dataclass(frozen=True)
class BarDay:
    """한 거래일의 봉 문서 — 봉 그대로(가상 손익이 읽는다)와 종가(미실현이 읽는다)."""

    trading_date: date
    bars: tuple[Mapping[str, Any], ...] = ()
    marks: tuple[BarMark, ...] = ()


@dataclass(frozen=True)
class TenantFacts:
    """한 tenant 에서 읽은 것 전부. 읽지 못한 자리는 ``None`` 이다."""

    tenant: str
    leaves: tuple[LeafFacts, ...] = ()
    bar_days: tuple[BarDay, ...] = ()
    end_checks: tuple[SessionEndCheck, ...] = ()
    assumptions: costs.CostAssumptions | None = None
    contract: hypothetical_pnl.Contract | None = None
    direction: str | None = None
    holidays: frozenset[date] | None = None
    deadline_shift_s: int | None = None
    #: 그 tenant 의 세션이 봉을 남긴 거래일 — 「세션이 돌았는데 봉 문서가 없다」를
    #: 「그 날은 아무것도 돌지 않았다」와 가르는 데 쓴다.
    session_days: frozenset[date] = frozenset()
    #: 비용률이 적힌 설정. 가상 손익이 그 비용을 **자기가** 다시 읽으므로 넘겨야 한다.
    execution_config: Path = day_report.EXECUTION_CONFIG


@dataclass(frozen=True)
class _Close:
    """청산 주문 하나 — 그 주문이 닫은 lot 조각 전부를 합친 것(설계 §4.3 · §9-5)."""

    trading_date: date
    bar_time: time
    pnl: Decimal | None


@dataclass(frozen=True)
class _Lot:
    """열렸던 lot 하나와 그것을 닫은 청산들 — 어느 봉에 얼마가 열려 있었나."""

    instrument: str
    entry_trading_date: date
    entry_bar_time: time
    quantity: Decimal
    entry_price: Decimal | None
    unit_value: Decimal
    direction: str
    exits: tuple[tuple[tuple[date, time], Decimal], ...] = ()

    def remaining(self, key: tuple[date, time]) -> Decimal:
        """``key`` 시점에 남아 있던 수량."""
        if (self.entry_trading_date, self.entry_bar_time) > key:
            return _ZERO
        closed = sum(
            (quantity for exit_key, quantity in self.exits if exit_key <= key), _ZERO
        )
        return max(self.quantity - closed, _ZERO)


def bar_mark(raw_event_id: str, close: Decimal | None) -> BarMark | None:
    """봉 id 하나를 :class:`BarMark` 로. 모양이 아니면 ``None`` — 시각을 지어내지 않는다."""
    day = si.session_day_of(raw_event_id)
    iso = day_report._iso(day)
    stamp = export_symbols._kst_bar_time(raw_event_id)
    close_ms = status_board.bar_close_ms(raw_event_id)
    instrument = raw_event_id.split(si._RAW_EVENT_ID_SEPARATOR, 1)[0]
    if iso is None or stamp is None or close_ms is None or not instrument:
        return None
    return BarMark(
        instrument=instrument,
        trading_date=date.fromisoformat(iso),
        bar_time=session_day.parse_hhmm(stamp, where=raw_event_id),
        close_ms=close_ms,
        close=close,
    )


def collect(
    alias: str,
    *,
    resolution: account_risk_config.ConfigResolution,
    evaluated_at: datetime,
    tenants: Sequence[TenantFacts] = (),
    records: Sequence[account_risk.OperatorRecord] = (),
    day_closed: bool = False,
) -> account_risk.AccountFacts:
    """읽어 온 tenant 사실들을 계좌 하나의 사실 묶음으로.

    파일을 읽지 않는다 — 같은 입력은 같은 출력이고, 디렉터리 순서에 기대지 않는다.
    *records* 는 A4 가 이미 파싱한 운영자 기록 그대로 지나간다(여기서 파일을 읽지 않는다).
    """
    moment = (
        evaluated_at.astimezone(status_board.KST)
        if evaluated_at.tzinfo is not None
        else evaluated_at.replace(tzinfo=status_board.KST)
    )
    evaluated_day, evaluated_time = moment.date(), moment.time()
    evaluated_ms = int(moment.timestamp() * 1000)
    limits = resolution.limits
    if resolution.kind != account_risk_config.VALID or limits is None:
        # SAFETY: 설정을 읽지 못한 계좌의 사실을 모으면 A1 이 가른 UNKNOWN 이 한도 없는 허용으로 보인다 — A2 가 resolution 만 보고 가르게 빈 묶음을 낸다
        return account_risk.AccountFacts(
            alias=alias,
            resolution=resolution,
            evaluated_day=evaluated_day,
            evaluated_at=evaluated_time,
            day_closed=day_closed,
        )

    eval_key = (evaluated_day, evaluated_time)
    effective_from = resolution.effective_from or date.min
    flags: list[account_risk.Incompleteness] = []
    gaps: list[account_risk.MeasurementGap] = []
    closes: list[_Close] = []
    lots: list[_Lot] = []
    marks: list[BarMark] = []

    holidays, shift_s = _calendar(tenants, flags)
    if limits.pnl_basis == HYPOTHETICAL:
        for tenant in tenants:
            tenant_closes, tenant_lots = _hypothetical(
                tenant,
                evaluated_day=evaluated_day,
                evaluated_ms=evaluated_ms,
                day_closed=day_closed,
                flags=flags,
            )
            closes.extend(tenant_closes)
            lots.extend(tenant_lots)
    else:
        # SAFETY: FIFO 는 계좌의 **모든** tenant 의 잎을 한 번에 맞춘다(설계 §4.2) — tenant 마다 따로 맞추면 한 종목을 두 tenant 가 다루는 날 한쪽의 청산이 짝을 찾지 못한다
        closes, lots = _realized(tenants, flags=flags)
    for tenant in tenants:
        marks.extend(
            mark
            for bar_day in tenant.bar_days
            for mark in bar_day.marks
            if mark.close_ms <= evaluated_ms
        )

    kept = [
        close for close in closes if (close.trading_date, close.bar_time) <= eval_key
    ]
    by_key = _marks_by_bar(marks)
    bars = _bar_path(by_key, _closes_by_key(kept, effective_from), lots, effective_from)
    open_lots = [lot for lot in lots if lot.remaining(eval_key) > _ZERO]

    for tenant in tenants:
        _tenant_flags(
            tenant,
            limits=limits,
            lots=lots,
            evaluated_day=evaluated_day,
            evaluated_ms=evaluated_ms,
            mark_max_age_s=resolution.mark_max_age_s,
            eval_key=eval_key,
            flags=flags,
        )
    gaps.extend(
        _holding_gaps(
            lots, by_key, holidays, effective_from=effective_from, until=evaluated_day
        )
    )

    return account_risk.AccountFacts(
        alias=alias,
        resolution=resolution,
        evaluated_day=evaluated_day,
        evaluated_at=evaluated_time,
        day_closed=day_closed,
        holidays=holidays,
        deadline_shift_s=shift_s,
        closed_trades=tuple(
            account_risk.ClosedTrade(
                trading_date=close.trading_date,
                bar_time=close.bar_time,
                pnl_after_costs=close.pnl,
            )
            # SAFETY: 손익을 모르는 청산은 닫힌 거래 목록에 넣지 않는다(지시 §4-1) — 넣으면 손실 아닌 거래로 세어져 연속 손실이 되돌아간다
            for close in sorted(kept, key=_close_order)
            if close.pnl is not None and close.trading_date >= effective_from
        ),
        bars=bars,
        unrealized_at_day_start=_day_start_unrealized(bars, evaluated_day),
        open_lots=tuple(
            account_risk.OpenLot(
                instrument=lot.instrument,
                entry_trading_date=lot.entry_trading_date,
                quantity=int(lot.remaining(eval_key)),
            )
            for lot in sorted(
                open_lots,
                key=lambda lot: (
                    lot.instrument,
                    lot.entry_trading_date,
                    lot.entry_bar_time,
                ),
            )
        ),
        incompleteness=tuple(sorted(set(flags), key=_flag_order)),
        measurement_gaps=tuple(
            sorted(set(gaps), key=lambda gap: (gap.trading_date, gap.detail))
        ),
        records=tuple(records),
    )


def _close_order(close: _Close) -> tuple[date, time, str]:
    # SAFETY: 손익까지 넣어 늘어세운다 — 같은 봉의 청산들이 입력 순서로 갈리면 같은 잎에서 다른 판정이 나온다
    return (close.trading_date, close.bar_time, format(close.pnl or _ZERO, "f"))


def _flag_order(flag: account_risk.Incompleteness) -> tuple[str, str, str]:
    stamp = "" if flag.trading_date is None else flag.trading_date.isoformat()
    return (flag.reason, stamp, flag.detail)


def _calendar(
    tenants: Sequence[TenantFacts], flags: list[account_risk.Incompleteness]
) -> tuple[frozenset[date], int]:
    """계좌의 거래일 달력과 민 마감 — tenant 들이 갈리면 보수적인 쪽을 쓴다."""
    declared = [tenant.holidays for tenant in tenants if tenant.holidays is not None]
    shifts = [
        tenant.deadline_shift_s
        for tenant in tenants
        if tenant.deadline_shift_s is not None
    ]
    if len(set(declared)) > 1 or len(set(shifts)) > 1:
        flags.append(
            account_risk.Incompleteness(
                reason=CALENDAR_DISAGREES,
                detail="한 계좌의 tenant 들이 다른 달력 · 다른 세션 시각을 선언한다",
            )
        )
    # SAFETY: 휴장일은 교집합, 밀린 초는 최솟값이다 — 합집합·최댓값을 쓰면 보유 거래일이 적게 세어지고 마감이 뒤로 가 둘 다 거부를 늦춘다
    holidays = frozenset(declared[0]) if declared else frozenset()
    for entry in declared[1:]:
        holidays &= entry
    return holidays, min(shifts) if shifts else 0


def _leaf_order_key(entry: tuple[str, LeafFacts]) -> tuple[bool, int, bool, str, str]:
    """잎들의 FIFO 순서 — 첫 봉 시각, 없으면 보관된 것 먼저, 그 다음 tenant · 이름."""
    tenant, leaf = entry
    return (
        leaf.started_ms is None,
        leaf.started_ms or 0,
        not leaf.archived,
        tenant,
        leaf.path.name,
    )


def _realized(
    tenants: Sequence[TenantFacts], *, flags: list[account_risk.Incompleteness]
) -> tuple[list[_Close], list[_Lot]]:
    """브로커 체결에서 — 종목마다 **잎과 tenant 를 넘어** 맞춘 FIFO(``perf.match_symbols``).

    잎의 순서는 여기서 다시 매긴다(:func:`_leaf_order_key`) — FIFO 가 그 순서로
    짝짓고, 읽은 순서에 기대면 디렉터리 순서가 손익을 정한다.
    """
    ordered = sorted(
        ((tenant.tenant, leaf) for tenant in tenants for leaf in tenant.leaves),
        key=_leaf_order_key,
    )
    by_name = {tenant.tenant: tenant for tenant in tenants}
    records_by_order: dict[int, tuple[dict[str, Any], ...]] = {}
    tenant_by_order: dict[int, str] = {}
    reports: list[perf.LeafReport] = []
    for order, (tenant_name, leaf) in enumerate(ordered):
        records_by_order[order] = leaf.records
        tenant_by_order[order] = tenant_name
        reports.append(
            replace(
                leaf.report,
                fills=[replace(fill, leaf_order=order) for fill in leaf.report.fills],
            )
        )

    def assumptions_of(order: int) -> costs.CostAssumptions:
        tenant = by_name.get(tenant_by_order.get(order, ""))
        found = None if tenant is None else tenant.assumptions
        return found or costs.CostAssumptions(None, None, None, {})

    def owner(order: int) -> str:
        return tenant_by_order.get(order, "")

    closes: list[_Close] = []
    lots: list[_Lot] = []
    for symbol, report in sorted(perf.match_symbols(reports).items()):
        by_sell: dict[tuple[int, int], list[perf.ClosedLot]] = {}
        for closed in report.closed_lots:
            by_sell.setdefault((closed.sell.leaf_order, closed.sell.seq), []).append(
                closed
            )
        consumed: dict[tuple[int, int], list[tuple[tuple[date, time], Decimal]]] = {}
        buys: dict[tuple[int, int], perf.Fill] = {}
        for group in [by_sell[key] for key in sorted(by_sell)]:
            sell = group[0].sell
            day = _fill_day(sell, flags=flags, tenant=owner(sell.leaf_order))
            bar_time = _fill_bar_time(
                sell, records_by_order, flags=flags, tenant=owner(sell.leaf_order)
            )
            if day is None:
                continue
            pnl = _after_costs(group, assumptions_of(sell.leaf_order))
            if pnl is None:
                # SAFETY: 손익을 모르는 날은 표지를 남긴다 — 0 으로 두고 넘기면 그 날의 손실이 조용히 사라진다(지시 §4-1)
                flags.append(
                    account_risk.Incompleteness(
                        reason=account_risk.PNL_UNKNOWN_DAY,
                        trading_date=day,
                        detail=f"{symbol}: 비용 후 손익을 낼 수 없는 청산이 있다",
                    )
                )
            closes.append(
                _Close(
                    trading_date=day,
                    bar_time=bar_time or _UNKNOWN_CLOSE_TIME,
                    pnl=pnl,
                )
            )
            for closed in group:
                buy_key = (closed.buy.leaf_order, closed.buy.seq)
                consumed.setdefault(buy_key, []).append(
                    ((day, bar_time or _UNKNOWN_CLOSE_TIME), closed.quantity)
                )
                buys[buy_key] = closed.buy
        for fill, _left in report.open_lot_fills:
            buys[(fill.leaf_order, fill.seq)] = fill
        for buy_key in sorted(buys):
            buy = buys[buy_key]
            entry_day = _fill_day(buy, flags=flags, tenant=owner(buy.leaf_order))
            if entry_day is None:
                continue
            entry_time = _fill_bar_time(
                buy, records_by_order, flags=flags, tenant=owner(buy.leaf_order)
            )
            lots.append(
                _Lot(
                    instrument=symbol,
                    entry_trading_date=entry_day,
                    entry_bar_time=entry_time or _UNKNOWN_ENTRY_TIME,
                    quantity=buy.quantity,
                    entry_price=buy.price,
                    unit_value=_STOCK_UNIT_VALUE,
                    direction=LONG,
                    exits=tuple(sorted(consumed.get(buy_key, []))),
                )
            )
        _fifo_flags(report, symbol=symbol, flags=flags)
    return closes, lots


def _fifo_flags(
    report: perf.SymbolReport,
    *,
    symbol: str,
    flags: list[account_risk.Incompleteness],
) -> None:
    """계좌 FIFO 가 남긴 것 — 짝 없는 매도와 손익을 알 수 없는 날(설계 §4.2)."""
    for stray in report.unmatched_sell_fills:
        flags.append(
            account_risk.Incompleteness(
                reason=UNMATCHED_SELL_FILL,
                trading_date=_quiet_day(str(stray.get("trading_date") or "")),
                detail=f"{symbol}: 짝 없는 매도 {stray.get('quantity')}",
            )
        )
    for day_key, row in sorted(report.days.items()):
        if row.pnl_known:
            continue
        flags.append(
            account_risk.Incompleteness(
                reason=account_risk.PNL_UNKNOWN_DAY,
                trading_date=_quiet_day(day_key),
                detail=f"{symbol}: 가격을 모르는 체결이 있다",
            )
        )


def _after_costs(
    group: Sequence[perf.ClosedLot], assumptions: costs.CostAssumptions
) -> Decimal | None:
    """청산 주문 하나의 비용 반영 손익. 가격이나 비용률을 모르면 ``None``."""
    gross = _ZERO
    buy_amount = _ZERO
    sell_amount = _ZERO
    for closed in group:
        if (
            closed.pnl is None
            or closed.buy_amount is None
            or closed.sell_amount is None
        ):
            return None
        gross += closed.pnl
        buy_amount += closed.buy_amount
        sell_amount += closed.sell_amount
    # SAFETY: 비용은 조각마다의 금액에 걸린다 — 율이 미설정이면 비용 후 손익은 모름이고 0 으로 떨어뜨리지 않는다(day_report._after_costs 와 같은 규칙)
    total = costs.round_trip_costs(buy_amount, sell_amount, assumptions)["total"]
    return None if total is None else gross - total


def _fill_day(
    fill: perf.Fill, *, flags: list[account_risk.Incompleteness], tenant: str
) -> date | None:
    iso = day_report._iso(fill.trading_date)
    if iso is None:
        flags.append(
            account_risk.Incompleteness(
                reason=UNATTRIBUTED_FILL,
                detail=f"{tenant}: 체결의 거래일이 YYYYMMDD 가 아니다",
            )
        )
        return None
    return date.fromisoformat(iso)


def _fill_bar_time(
    fill: perf.Fill,
    records_by_order: Mapping[int, Sequence[dict[str, Any]]],
    *,
    flags: list[account_risk.Incompleteness],
    tenant: str,
) -> time | None:
    """그 주문을 낸 결정 봉의 시각 — 증거에 체결 **시각**은 없다(``export_symbols``)."""
    records = records_by_order.get(fill.leaf_order) or []
    raw_event_id = export_symbols._bar_at_or_before(list(records), fill.order_seq)
    stamp = export_symbols._kst_bar_time(raw_event_id)
    if stamp is None:
        flags.append(
            account_risk.Incompleteness(
                reason=DECISION_BAR_UNKNOWN,
                trading_date=_quiet_day(fill.trading_date),
                detail=f"{tenant}: 주문 {fill.attempt_id} 를 낸 봉을 모른다",
            )
        )
        return None
    return session_day.parse_hhmm(stamp, where=str(raw_event_id))


def _quiet_day(day_key: str) -> date | None:
    iso = day_report._iso(day_key)
    return None if iso is None else date.fromisoformat(iso)


def _hypothetical(
    tenant: TenantFacts,
    *,
    evaluated_day: date,
    evaluated_ms: int,
    day_closed: bool,
    flags: list[account_risk.Incompleteness],
) -> tuple[list[_Close], list[_Lot]]:
    """가상 손익에서 — 결정 봉 종가로 짝지은 왕복(``hypothetical_pnl``)."""
    closes: list[_Close] = []
    lots: list[_Lot] = []
    documented = {bar_day.trading_date for bar_day in tenant.bar_days}
    for day in sorted(tenant.session_days - documented):
        if day <= evaluated_day:
            # SAFETY: 세션이 돌았는데 봉 문서가 없으면 그 날의 가상 손익을 볼 길이 없다 — 0 으로 두면 손실이 조용히 사라진다
            flags.append(
                account_risk.Incompleteness(
                    reason=account_risk.PNL_UNKNOWN_DAY,
                    trading_date=day,
                    detail=f"{tenant.tenant}: 세션은 돌았는데 봉 문서가 없다",
                )
            )
    for bar_day in sorted(tenant.bar_days, key=lambda entry: entry.trading_date):
        if bar_day.trading_date > evaluated_day:
            continue
        if tenant.contract is None or tenant.direction is None:
            flags.append(
                account_risk.Incompleteness(
                    reason=account_risk.PNL_UNKNOWN_DAY,
                    trading_date=bar_day.trading_date,
                    detail=f"{tenant.tenant}: 계약 · 방향을 읽지 못해 가상 손익을 낼 수 없다",
                )
            )
            continue
        bars = [bar for bar in bar_day.bars if _bar_closed(bar, evaluated_ms)]
        document = hypothetical_pnl.build_hypothetical_pnl(
            bars,
            direction=tenant.direction,
            contract=tenant.contract,
            session_ended=bar_day.trading_date < evaluated_day or day_closed,
            config_path=tenant.execution_config,
        )
        unit = Decimal(tenant.contract.multiplier_krw_per_point)
        instrument = _sole_instrument(bar_day.marks) or tenant.tenant
        for trade in document["trades"]:
            bar_time = _hhmm(trade.get("exit_time_kst"))
            if bar_time is None:
                flags.append(
                    account_risk.Incompleteness(
                        reason=DECISION_BAR_UNKNOWN,
                        trading_date=bar_day.trading_date,
                        detail=f"{tenant.tenant}: 가상 청산의 봉 시각을 모른다",
                    )
                )
            pnl = _decimal(trade.get("hypothetical_pnl_after_costs_krw"))
            if pnl is None:
                flags.append(
                    account_risk.Incompleteness(
                        reason=account_risk.PNL_UNKNOWN_DAY,
                        trading_date=bar_day.trading_date,
                        detail=f"{tenant.tenant}: 비용 후 가상 손익을 낼 수 없다",
                    )
                )
            closes.append(
                _Close(
                    trading_date=bar_day.trading_date,
                    bar_time=bar_time or _UNKNOWN_CLOSE_TIME,
                    pnl=pnl,
                )
            )
        held = document["open_position"]
        if isinstance(held, Mapping):
            entry_time = _hhmm(held.get("entry_time_kst"))
            lots.append(
                _Lot(
                    instrument=instrument,
                    entry_trading_date=bar_day.trading_date,
                    entry_bar_time=entry_time or _UNKNOWN_ENTRY_TIME,
                    quantity=Decimal(1),
                    entry_price=_decimal(held.get("entry_price_points")),
                    unit_value=unit,
                    direction=tenant.direction,
                )
            )
    return closes, lots


def _bar_closed(bar: Mapping[str, Any], evaluated_ms: int) -> bool:
    """그 봉이 판정 시각 **전에 마감했나**. 모양이 아닌 봉 id 는 세우지 못하므로 거짓이다."""
    raw_event_id = bar.get("raw_event_id")
    if not isinstance(raw_event_id, str):
        return False
    close_ms = status_board.bar_close_ms(raw_event_id)
    return close_ms is not None and close_ms <= evaluated_ms


def _sole_instrument(marks: Sequence[BarMark]) -> str | None:
    found = {mark.instrument for mark in marks}
    return found.pop() if len(found) == 1 else None


def _hhmm(value: Any) -> time | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return session_day.parse_hhmm(value, where="time_kst")
    except session_day.SessionDayError:
        return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _closes_by_key(
    closes: Sequence[_Close], effective_from: date
) -> list[tuple[tuple[date, time], Decimal]]:
    """시작일 뒤의 청산을 (봉 키, 손익) 으로 — 손익을 모르는 청산은 0 이다(지시 §4-1)."""
    return sorted(
        (
            ((close.trading_date, close.bar_time), close.pnl or _ZERO)
            for close in closes
            if close.trading_date >= effective_from
        ),
        key=lambda entry: entry[0],
    )


def _marks_by_bar(
    marks: Iterable[BarMark],
) -> dict[tuple[date, time], dict[str, Decimal | None]]:
    """봉 키마다 종목별 종가. 같은 키 · 종목에 값이 갈리면 ``None`` 이다."""
    seen: dict[tuple[date, time], dict[str, set[Decimal]]] = {}
    for mark in marks:
        key = (mark.trading_date, mark.bar_time)
        bucket = seen.setdefault(key, {}).setdefault(mark.instrument, set())
        if mark.close is not None:
            bucket.add(mark.close)
    # SAFETY: 한 봉의 종가가 둘로 갈리면 어느 쪽인지 모른다 — 하나를 고르면 디렉터리 순서가 미실현을 정한다
    return {
        key: {
            instrument: next(iter(values)) if len(values) == 1 else None
            for instrument, values in instruments.items()
        }
        for key, instruments in seen.items()
    }


def _bar_path(
    by_key: Mapping[tuple[date, time], Mapping[str, Decimal | None]],
    closes: Sequence[tuple[tuple[date, time], Decimal]],
    lots: Sequence[_Lot],
    effective_from: date,
) -> tuple[account_risk.BarPoint, ...]:
    """시작일부터의 닫힌 봉마다 (누적 실현, 미실현).

    판정 시각보다 뒤의 봉은 :func:`collect` 이 ``close_ms`` 로 이미 걸렀다 — 봉 키로
    한 번 더 거르면 두 경계가 생기고, 어긋났을 때 어느 쪽이 맞는지 알 수 없다.
    """
    out: list[account_risk.BarPoint] = []
    for key in sorted(by_key):
        if key[0] < effective_from:
            continue
        cumulative = sum((pnl for close_key, pnl in closes if close_key <= key), _ZERO)
        out.append(
            account_risk.BarPoint(
                trading_date=key[0],
                bar_time=key[1],
                cumulative_realized=cumulative,
                unrealized=_unrealized(lots, key, by_key[key]),
            )
        )
    return tuple(out)


def _unrealized(
    lots: Sequence[_Lot],
    key: tuple[date, time],
    closes: Mapping[str, Decimal | None],
) -> Decimal | None:
    """그 봉의 미실현 — 든 종목의 종가나 진입가를 모르면 ``None`` 이다(설계 §4.2)."""
    total = _ZERO
    for lot in lots:
        remaining = lot.remaining(key)
        if remaining <= _ZERO:
            continue
        close = closes.get(lot.instrument)
        if close is None or lot.entry_price is None:
            return None
        move = (
            close - lot.entry_price
            if lot.direction == LONG
            else lot.entry_price - close
        )
        total += move * remaining * lot.unit_value
    return total


def _day_start_unrealized(
    bars: Sequence[account_risk.BarPoint], evaluated_day: date
) -> Decimal | None:
    """직전 거래일 마지막 봉에서의 미실현 ``U₀``(설계 §4.2)."""
    before = [bar for bar in bars if bar.trading_date < evaluated_day]
    return before[-1].unrealized if before else None


def _holding_gaps(
    lots: Sequence[_Lot],
    by_key: Mapping[tuple[date, time], Mapping[str, Decimal | None]],
    holidays: frozenset[date],
    *,
    effective_from: date,
    until: date,
) -> list[account_risk.MeasurementGap]:
    """포지션을 든 채 **봉이 아예 없는** 거래일 — 판정을 막지 않는 측정 공백."""
    if not lots:
        return []
    days_with_bars = {key[0] for key in by_key}
    start = max(effective_from, min(lot.entry_trading_date for lot in lots))
    out: list[account_risk.MeasurementGap] = []
    day = start
    while day <= until:
        held = any(lot.remaining((day, time.max)) > _ZERO for lot in lots)
        if (
            held
            and day not in days_with_bars
            and session_day.is_trading_day(day, holidays)
        ):
            out.append(
                account_risk.MeasurementGap(
                    trading_date=day, detail="포지션을 든 거래일의 봉이 없다"
                )
            )
        day = date.fromordinal(day.toordinal() + 1)
    return out


def _tenant_flags(
    tenant: TenantFacts,
    *,
    limits: account_risk_config.AccountLimits,
    lots: Sequence[_Lot],
    evaluated_day: date,
    evaluated_ms: int,
    mark_max_age_s: int | None,
    eval_key: tuple[date, time],
    flags: list[account_risk.Incompleteness],
) -> None:
    """설계 §4.2 의 불완전 사유 가운데 **그 tenant 를 읽은 결과**에서 나오는 것들."""
    for leaf in tenant.leaves:
        if leaf.report.error is not None:
            flags.append(
                account_risk.Incompleteness(
                    reason=LEAF_UNREADABLE,
                    detail=(
                        f"{tenant.tenant} 잎 {leaf.path.name}: "
                        f"{export_symbols._reduce_error(leaf.report.error)}"
                    ),
                )
            )
            continue
        reason = (
            account_risk.ARCHIVED_LEAF_UNRESOLVED
            if leaf.archived
            else LIVE_LEAF_UNRESOLVED
        )
        for attempt in leaf.report.attempts:
            if not _unresolved(attempt):
                continue
            flags.append(
                account_risk.Incompleteness(
                    reason=reason,
                    trading_date=_quiet_day(str(attempt.get("trading_date") or "")),
                    detail=f"{tenant.tenant}: 주문 {attempt['attempt_id']} 의 결과가 정해지지 않았다",
                )
            )
        for stray in leaf.report.unattributed_fills:
            flags.append(
                account_risk.Incompleteness(
                    reason=UNATTRIBUTED_FILL,
                    trading_date=_quiet_day(str(stray.get("trading_date") or "")),
                    detail=f"{tenant.tenant}: 귀속되지 않은 체결 {stray.get('quantity')}",
                )
            )

    if limits.pnl_basis == REALIZED:
        _cost_flags(tenant, flags=flags)
        _end_check_flags(tenant, lots=lots, evaluated_day=evaluated_day, flags=flags)
    _mark_stale_flag(
        tenant,
        lots=lots,
        eval_key=eval_key,
        evaluated_ms=evaluated_ms,
        mark_max_age_s=mark_max_age_s,
        flags=flags,
    )


def _unresolved(attempt: dict[str, Any]) -> bool:
    """결과가 정해지지 않은 전송 · 부분 체결. 브로커 미접수로 닫힌 것은 뺀다(설계 §4.2)."""
    return (
        attempt["status"] == perf.STATUS_UNRESOLVED
        or attempt["partial_filled_quantity"] is not None
    ) and not perf._never_sent(attempt)


def _cost_flags(
    tenant: TenantFacts, *, flags: list[account_risk.Incompleteness]
) -> None:
    assumptions = tenant.assumptions
    unset = assumptions is None or assumptions.commission_rate is None
    if assumptions is not None and assumptions.sell_tax_applicable:
        unset = unset or assumptions.sell_tax_rate is None
    if unset:
        flags.append(
            account_risk.Incompleteness(
                reason=COST_RATE_UNSET,
                detail=f"{tenant.tenant}: 비용률이 설정에 없다",
            )
        )


def _end_check_flags(
    tenant: TenantFacts,
    *,
    lots: Sequence[_Lot],
    evaluated_day: date,
    flags: list[account_risk.Incompleteness],
) -> None:
    """마지막으로 끝난 세션의 종료 점검(설계 §4.2 · §9-7). 없는 기록은 일치가 아니다."""
    completed = [
        check for check in tenant.end_checks if check.trading_date <= evaluated_day
    ]
    if not completed:
        return
    last = max(completed, key=lambda check: check.trading_date)
    held = int(
        sum(
            (
                lot.remaining((last.trading_date, time.max))
                for lot in lots
                if lot.instrument in _instruments(tenant)
            ),
            _ZERO,
        )
    )
    if last.outcome is None:
        detail = "종료 점검 기록이 없다"
    elif last.outcome == day_report.END_CHECK_UNKNOWN:
        detail = "종료 점검이 모름이다"
    elif day_report._end_check_disagrees(
        day_report._end_check_record(last.outcome, holding_qty=last.holding_qty), held
    ):
        detail = f"종료 점검과 원장이 갈린다(원장 보유 {held})"
    else:
        return
    flags.append(
        account_risk.Incompleteness(
            reason=account_risk.SESSION_END_CHECK_MISSING,
            trading_date=last.trading_date,
            detail=f"{tenant.tenant}: {detail}",
        )
    )


def _instruments(tenant: TenantFacts) -> frozenset[str]:
    """그 tenant 의 잎들이 말하는 종목 — 월물이 구른 선물은 둘 이상이다."""
    found = {
        leaf.report.symbol for leaf in tenant.leaves if leaf.report.symbol is not None
    }
    found |= {leaf.path.name.split(".", 1)[0] for leaf in tenant.leaves}
    return frozenset(found)


def _mark_stale_flag(
    tenant: TenantFacts,
    *,
    lots: Sequence[_Lot],
    eval_key: tuple[date, time],
    evaluated_ms: int,
    mark_max_age_s: int | None,
    flags: list[account_risk.Incompleteness],
) -> None:
    """포지션을 든 tenant 의 마지막 봉이 ``mark_max_age_s`` 보다 낡았다(지시 §3)."""
    instruments = _instruments(tenant)
    if not any(
        lot.remaining(eval_key) > _ZERO for lot in lots if lot.instrument in instruments
    ):
        return
    fresh = [
        mark.close_ms
        for bar_day in tenant.bar_days
        for mark in bar_day.marks
        if mark.close_ms <= evaluated_ms
    ]
    if mark_max_age_s is None or not fresh:
        age: int | None = None
    else:
        age = (evaluated_ms - max(fresh)) // 1000
        if age <= mark_max_age_s:
            return
    flags.append(
        account_risk.Incompleteness(
            reason=account_risk.MARK_STALE,
            detail=(
                f"{tenant.tenant}: 포지션을 든 채 마지막 봉이 "
                f"{'없다' if age is None else f'{age} 초 낡았다'}"
            ),
        )
    )


def discover_leaves(tenant: str, *, state_dir: Path) -> list[tuple[Path, bool]]:
    """그 tenant 의 **살아 있는 잎과 보관된 잎 전부**, ``(경로, 보관됨)`` 으로.

    ``perf.discover_leaves`` 는 살아 있는 잎만 준다(보관은 ``--leaf`` 로만 읽는다) —
    계좌 합산은 보관된 잎의 손익도 세야 하므로(설계 §4.2) 보관 디렉터리를 같이 훑는다.
    잎이 아닌 자식도 버리지 않고 돌려준다 — 읽지 못한 잎은 사유로 드러나야 한다.
    """
    parent = state_dir / f"{tenant}{perf.TENANT_DATA_PARENT_SUFFIX}"
    out: list[tuple[Path, bool]] = []
    children = sorted(parent.iterdir()) if parent.is_dir() else []
    for child in children:
        if child.name != perf.ARCHIVE_DIRNAME and child.is_dir():
            out.append((child, False))
    archive = parent / perf.ARCHIVE_DIRNAME
    for child in sorted(archive.iterdir()) if archive.is_dir() else []:
        if child.is_dir():
            out.append((child, True))
    return out


def read_bar_days(
    bars_dir: Path | None,
    *,
    instruments: frozenset[str],
    price_field: str | None,
    price_scale: int | None,
) -> tuple[BarDay, ...]:
    """내보낸 봉 문서에서 거래일마다의 봉과 종가.

    같은 날을 두 문서가 담으면(세션 재시작) 봉 id 로 **중복을 지우고** 합친다 — 그러지
    않으면 겹친 분이 가상 손익에서 두 번 세어진다.
    """
    if bars_dir is None:
        return ()
    folder = bars_dir / export_bars.BARS_SUBDIR
    by_day: dict[date, dict[str, Mapping[str, Any]]] = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        bars = raw.get("bars") if isinstance(raw, dict) else None
        if not isinstance(bars, list):
            continue
        for bar in bars:
            if not isinstance(bar, dict):
                continue
            raw_event_id = bar.get("raw_event_id")
            if not isinstance(raw_event_id, str):
                continue
            mark = bar_mark(raw_event_id, None)
            if mark is None or mark.instrument not in instruments:
                continue
            by_day.setdefault(mark.trading_date, {}).setdefault(raw_event_id, bar)
    out: list[BarDay] = []
    for day, bars_by_id in sorted(by_day.items()):
        ordered = [bars_by_id[key] for key in sorted(bars_by_id)]
        marks = []
        for bar in ordered:
            price = day_report._bar_price(bar, price_field, price_scale)
            mark = bar_mark(str(bar["raw_event_id"]), price)
            if mark is not None:
                marks.append(mark)
        out.append(BarDay(trading_date=day, bars=tuple(ordered), marks=tuple(marks)))
    return tuple(out)


def read_end_checks(
    tenant: str, *, cfg: status_board.BoardConfig | None
) -> tuple[SessionEndCheck, ...]:
    """그 tenant 의 **끝난** 세션마다 종료 점검 — 기록이 없는 세션도 한 줄이다."""
    if cfg is None:
        return ()
    root = cfg.state_dir / cfg.tenant_sessions_subdir
    out: list[SessionEndCheck] = []
    for path in sorted(root.iterdir()) if root.is_dir() else []:
        matched = (
            status_board._SESSION_DIR_RE.match(path.name) if path.is_dir() else None
        )
        if matched is None:
            continue
        session = status_board.read_tenant_session(
            path, leaves={}, cfg=cfg, proc_root=None, with_store=False
        )
        if session.runner.tree_id != tenant or session.runner.end_at is None:
            continue
        iso = day_report._iso(matched.group("day"))
        if iso is None:
            continue
        record, _unused = day_report.read_end_check(session)
        out.append(
            SessionEndCheck(
                trading_date=date.fromisoformat(iso),
                outcome=None if record is None else str(record["outcome"]),
                holding_qty=None if record is None else record["holding_qty"],
            )
        )
    return tuple(out)


def session_shift_s(calendar: Mapping[str, Any], day: date) -> int:
    """그 날 세션 시작이 밀린 초 — 모든 세션 · 국면에서 **가장 작은** 값(설계 §9-6).

    SAFETY: 가장 큰 값을 쓰면 밀리지 않은 세션의 청산 마감이 뒤로 가 초과가 늦게 걸린다
    """
    sessions = calendar.get("sessions")
    if not isinstance(sessions, Mapping):
        return 0
    shifts: list[int] = []
    for session_id in sorted(str(key) for key in sessions):
        try:
            regular = {
                window.phase: window
                for window in session_day.windows_on(calendar, session_id, None)
            }
            for window in session_day.windows_on(calendar, session_id, day):
                base = regular.get(window.phase)
                if base is None:
                    continue
                moved = datetime.combine(day, window.start) - datetime.combine(
                    day, base.start
                )
                shifts.append(max(0, int(moved.total_seconds())))
        except session_day.SessionDayError:
            return 0
    return min(shifts) if shifts else 0


def read_tenant(
    tenant: str,
    *,
    state_dir: Path,
    evaluated_day: date,
    tree_dir: Path | None = None,
    bars_dir: Path | None = None,
    cfg: status_board.BoardConfig | None = None,
    execution_config: Path = day_report.EXECUTION_CONFIG,
) -> TenantFacts:
    """한 tenant 의 잎 · 봉 문서 · 종료 점검 · 비용 가정을 실제 리더로 읽는다."""
    leaves: list[LeafFacts] = []
    session_days: set[date] = set()
    for order, (path, archived) in enumerate(
        discover_leaves(tenant, state_dir=state_dir)
    ):
        report = perf.read_leaf(path, leaf_order=order)
        _days, started_ms = day_report._snapshot_facts(path)
        records = tuple(status_board.read_leaf(path).records or ())
        for record in records:
            day = _quiet_day(str(si.session_day_of(str(record["raw_event_id"])) or ""))
            if day is not None:
                session_days.add(day)
        leaves.append(
            LeafFacts(
                path=path,
                archived=archived,
                report=report,
                records=records,
                started_ms=started_ms,
            )
        )

    declared = _tree_facts(tenant, tree_dir)
    instruments = frozenset(
        {leaf.path.name.split(".", 1)[0] for leaf in leaves}
        | ({declared.symbol} if declared is not None and declared.symbol else set())
    )
    price_field, price_scale = (
        day_report._price_field_of(tree_dir) if tree_dir is not None else (None, None)
    )
    market = declared.market if declared is not None else None
    contract = _contract(
        instruments,
        market=market,
        price_field=price_field,
        price_scale=price_scale,
        execution_config=execution_config,
    )
    assumptions = (
        None
        if declared is None
        else day_report.load_assumptions(
            day_report.cost_contract(
                declared.symbol or _newest(instruments),
                market=declared.market,
                config_path=execution_config,
            ),
            execution_config,
        )
    )
    holidays, shift_s = _tree_calendar(tree_dir, evaluated_day)
    return TenantFacts(
        tenant=tenant,
        leaves=tuple(leaves),
        bar_days=read_bar_days(
            bars_dir,
            instruments=instruments,
            price_field=price_field,
            price_scale=price_scale,
        ),
        end_checks=read_end_checks(tenant, cfg=cfg),
        assumptions=assumptions,
        contract=contract,
        direction=declared.direction if declared is not None else None,
        holidays=holidays,
        deadline_shift_s=shift_s,
        session_days=frozenset(session_days),
        execution_config=execution_config,
    )


def _newest(instruments: frozenset[str]) -> str | None:
    return max(instruments) if instruments else None


def _tree_facts(tenant: str, tree_dir: Path | None) -> export_symbols.Tenant | None:
    """그 트리가 선언한 자기 자신 — ``export_symbols`` 의 매니페스트 리더 그대로."""
    if tree_dir is None:
        return None
    try:
        found = export_symbols.discover_tenants(
            config_dir=tree_dir.parent, tree_glob=tenant
        )
    except export_symbols.ExportRefusal:
        return None
    return found[0] if found else None


def _contract(
    instruments: frozenset[str],
    *,
    market: str | None,
    price_field: str | None,
    price_scale: int | None,
    execution_config: Path,
) -> hypothetical_pnl.Contract | None:
    """가상 손익이 딛는 계약 — 배수는 설정에서 읽는다(``export_bars.resolve_contract``)."""
    instrument = _newest(instruments)
    if (
        instrument is None
        or not price_field
        or not price_scale
        or market is None
        or market == export_symbols.KIND_STOCK
    ):
        # 주식 계좌의 손익은 체결에서 나온다 — 계약 배수를 쓰는 쪽은 가상 손익뿐이다.
        return None
    try:
        resolved: hypothetical_pnl.Contract = export_bars.resolve_contract(
            instrument,
            price_field=price_field,
            price_scale=price_scale,
            config_path=execution_config,
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError):
        return None
    return resolved


def _tree_calendar(
    tree_dir: Path | None, day: date
) -> tuple[frozenset[date] | None, int | None]:
    """그 트리의 ``calendar.yaml`` 이 말하는 휴장일과, 그 날 밀린 초."""
    if tree_dir is None:
        return None, None
    try:
        raw = yaml.safe_load(
            (tree_dir / day_report.CALENDAR_FILE).read_text(encoding="utf-8")
        )
    except (OSError, UnicodeError, yaml.YAMLError):
        return None, None
    if not isinstance(raw, Mapping):
        return None, None
    try:
        holidays = session_day.holidays_of(raw)
    except session_day.SessionDayError:
        return None, None
    return holidays, session_shift_s(raw, day)


def collect_account(
    alias: str,
    *,
    evaluated_at: datetime,
    state_dir: Path,
    config_dir: Path,
    bars_dir: Path | None = None,
    cfg: status_board.BoardConfig | None = None,
    config_path: Path | None = None,
    records: Sequence[account_risk.OperatorRecord] = (),
    day_closed: bool = False,
    execution_config: Path = day_report.EXECUTION_CONFIG,
) -> account_risk.AccountFacts:
    """설정을 읽어 그 계좌의 tenant 를 모두 읽고 :func:`collect` 로 — 얇은 배선."""
    load = account_risk_config.load(config_path, tenant_config_dir=config_dir)
    resolution = load.resolve(alias)
    limits = resolution.limits
    tenants: tuple[TenantFacts, ...] = ()
    if resolution.kind == account_risk_config.VALID and limits is not None:
        moment = (
            evaluated_at.astimezone(status_board.KST)
            if evaluated_at.tzinfo is not None
            else evaluated_at
        )
        tenants = tuple(
            read_tenant(
                tenant,
                state_dir=state_dir,
                evaluated_day=moment.date(),
                tree_dir=config_dir / tenant,
                bars_dir=bars_dir,
                cfg=cfg,
                execution_config=execution_config,
            )
            for tenant in limits.tenants
        )
    return collect(
        alias,
        resolution=resolution,
        evaluated_at=evaluated_at,
        tenants=tenants,
        records=records,
        day_closed=day_closed,
    )
