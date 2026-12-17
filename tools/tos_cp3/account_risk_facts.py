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
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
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
from tools.tos_cp3.account_risk import (  # noqa: E402
    BAR_DOCUMENT_CONFLICT,
    BARS_ROOT_UNREADABLE,
    CALENDAR_DISAGREES,
    COLLECT_FAILED,
    COST_RATE_UNSET,
    DECISION_BAR_UNKNOWN,
    LEAF_UNREADABLE,
    LIVE_LEAF_UNRESOLVED,
    STATE_ROOT_UNREADABLE,
    TENANT_DATA_ABSENT,
    TENANT_TREE_UNREADABLE,
    UNATTRIBUTED_FILL,
    UNIT_VALUE_UNSET,
    UNMATCHED_SELL_FILL,
)

__all__ = [
    "HYPOTHETICAL",
    "REALIZED",
    "BarDay",
    "BarMark",
    "LeafFacts",
    "SessionFacts",
    "TenantFacts",
    "bar_mark",
    "collect",
    "collect_account",
    "discover_leaves",
    "previous_trading_day",
    "read_bar_days",
    "read_sessions",
    "read_tenant",
    "session_shift_s",
    "sessions_by_tenant",
]

LONG: Final = hypothetical_pnl.LONG

#: 설정의 ``pnl_basis`` 두 값(설계 §5) — 글자는 A1 이 가진다.
REALIZED: Final = account_risk_config.REALIZED
HYPOTHETICAL: Final = account_risk_config.HYPOTHETICAL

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
class SessionFacts:
    """그 tenant 의 세션 하나 — 이름 · 거래일 · 끝난 시각 · 브로커 종료 점검.

    ``name`` 은 세션 디렉터리 이름이고 **그 세션이 내보낸 봉 문서의 이름**이기도 하다
    (:func:`tools.tos_cp3.export_bars.document_path`) — 봉 문서를 그 tenant 것으로
    귀속시키는 유일한 끈이다. ``outcome`` 이 ``None`` 이면 종료 점검 **기록이 없다**
    (설계 §4.2 «없는 기록은 일치가 아니다»).
    """

    name: str
    trading_date: date
    #: ``=== END run`` 줄의 시각(KST). ``None`` 이면 아직 끝나지 않은 세션이다.
    ended_at: datetime | None = None
    #: END 줄은 있는데 그 시각을 읽지 못했다.
    ended_unknown: bool = False
    outcome: str | None = None
    holding_qty: int | None = None

    def ended_by(self, moment: datetime) -> bool:
        """그 판정 시각에 이 세션은 이미 끝났나."""
        # SAFETY: 끝난 시각을 읽지 못한 세션은 끝난 것으로 본다 — 안 끝난 것으로 보면 그 세션의 종료 점검을 아예 보지 않는다
        return self.ended_unknown or (
            self.ended_at is not None and self.ended_at <= moment
        )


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
    #: 그 tenant 의 두 문서가 다르게 적은 봉 id — 종가는 ``None`` 이 되고 사유가 붙는다.
    conflicts: tuple[str, ...] = ()


@dataclass(frozen=True)
class TenantFacts:
    """한 tenant 에서 읽은 것 전부. 읽지 못한 자리는 ``None`` 이다."""

    tenant: str
    leaves: tuple[LeafFacts, ...] = ()
    bar_days: tuple[BarDay, ...] = ()
    sessions: tuple[SessionFacts, ...] = ()
    assumptions: costs.CostAssumptions | None = None
    contract: hypothetical_pnl.Contract | None = None
    direction: str | None = None
    holidays: frozenset[date] | None = None
    deadline_shift_s: int | None = None
    #: 그 tenant 가 **돈** 거래일 — 잎의 결정 기록과 세션 디렉터리의 합집합이다.
    #: 「돌았는데 봉 문서가 없다」를 「그 날은 아무것도 돌지 않았다」와 가른다.
    session_days: frozenset[date] = frozenset()
    #: 자기 봉 문서를 **실제로 읽은** 세션의 이름. 날이 아니라 세션으로 센다 — 재시작한
    #: 날은 먼저 돈 세션의 문서가 뒤 세션의 없는 문서를 가린다(2차 리뷰 Q1).
    documented_sessions: frozenset[str] = frozenset()
    #: 주식 한 주의 «1 포인트» 가 몇 원인가(``execution.yaml``). 선물은 계약이 말한다.
    unit_value: Decimal | None = None
    #: 리더가 본 문제 — 트리를 읽지 못했다 · 잎 부모가 없다.
    flags: tuple[account_risk.Incompleteness, ...] = ()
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
    unit_value: Decimal | None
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
    bar_time = None if stamp is None else _quiet_hhmm(stamp)
    if iso is None or bar_time is None or close_ms is None or not instrument:
        return None
    return BarMark(
        instrument=instrument,
        trading_date=date.fromisoformat(iso),
        bar_time=bar_time,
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
    그 가운데 «원장 밖 청산» 만, 그것도 **측정 재고 한 벌에만** 적용한다
    (:func:`_off_ledger`). :attr:`account_risk.AccountFacts.open_lots` 는 원장 그대로
    나가고 그 기록을 세는 것은 :func:`account_risk.verdict` 한 자리다 — 나머지 기록도
    A2 가 판정할 때 읽는다.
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
    for tenant in tenants:
        flags.extend(tenant.flags)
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
        closes, lots = _realized(tenants, eval_key=eval_key, flags=flags)
    for tenant in tenants:
        marks.extend(
            mark
            for bar_day in tenant.bar_days
            for mark in bar_day.marks
            if mark.close_ms <= evaluated_ms
        )
        _unmeasured_days(
            tenant,
            evaluated_at=moment,
            evaluated_day=evaluated_day,
            effective_from=effective_from,
            flags=flags,
        )

    kept = [
        close for close in closes if (close.trading_date, close.bar_time) <= eval_key
    ]
    ledger_lots = list(lots)
    # SAFETY: «원장 밖 청산» 을 **측정 재고 한 벌에만** 적용한다 — 아래의 미실현 · MARK_STALE · 종료 점검의 원장 수량이 모두 이 재고를 읽으므로, 한 곳만 고치면 나머지가 유령 포지션을 들고 있다
    lots = _off_ledger(ledger_lots, records, eval_key=eval_key)
    by_key = _marks_by_bar(marks)
    # SAFETY: 시작일 직전 거래일의 봉은 남긴다(지시 5b) — U₀ 를 낼 봉이 그것뿐이고, A2 가 시작일 앞의 봉을 세는 대신 기준값으로만 쓴다
    bars, day_start = _bar_path(
        by_key,
        _closes_by_key(kept, effective_from),
        lots,
        from_day=min(effective_from, previous_trading_day(effective_from, holidays)),
        day_start_day=previous_trading_day(evaluated_day, holidays),
        mark_max_age_s=resolution.mark_max_age_s,
    )
    # SAFETY: A2 에 넘기는 미결 lot 은 «원장 밖 청산» 을 적용하지 **않은** 원장 그대로다 — 두 층이 각자 적용하면 (종목, 진입일) 이 같은 lot 이 둘일 때 서로 다른 lot 을 닫아 남은 lot 의 보유 기한이 사라진다(#1330)
    open_lots = [lot for lot in ledger_lots if lot.remaining(eval_key) > _ZERO]

    for tenant in tenants:
        _tenant_flags(
            tenant,
            limits=limits,
            lots=lots,
            evaluated_at=moment,
            evaluated_ms=evaluated_ms,
            mark_max_age_s=resolution.mark_max_age_s,
            eval_key=eval_key,
            flags=flags,
        )
    gaps.extend(
        _holding_gaps(
            lots,
            {key[0] for key in by_key},
            holidays,
            effective_from=effective_from,
            until=evaluated_day,
        )
    )
    gaps.extend(_before_start(flags, effective_from))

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
        unrealized_at_day_start=day_start,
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


def previous_trading_day(day: date, holidays: Collection[date]) -> date:
    """*day* 바로 앞의 거래일 — 주말과 선언된 휴장일을 건너뛴다."""
    found = date.fromordinal(day.toordinal() - 1)
    # SAFETY: 열흘이면 연휴를 넘는다. 끝없이 거슬러 가지 않고 멈추는 쪽이 낫다 — 그 날 봉이 없으면 U₀ 가 없고, A2 가 DAILY_LOSS_BASIS_ABSENT 로 UNKNOWN 을 낸다
    for _ in range(10):
        if session_day.is_trading_day(found, holidays):
            return found
        found = date.fromordinal(found.toordinal() - 1)
    return found


def _unmeasured_days(
    tenant: TenantFacts,
    *,
    evaluated_at: datetime,
    evaluated_day: date,
    effective_from: date,
    flags: list[account_risk.Incompleteness],
) -> None:
    """봉 문서를 읽지 못한 **세션** — 그 세션이 본 분들의 손익을 볼 길이 없다(설계 §4.2).

    날로 세면 재시작한 날 먼저 돈 세션의 문서가 뒤 세션의 없는 문서를 가린다(2차 리뷰
    Q1) — 그 세션이 본 종가는 어디에도 없는데 그 날은 «쟀다» 로 읽힌다. 아직 끝나지
    않은 세션은 묻지 않는다(문서는 세션이 끝날 때 나온다 — 묻는 것은 lookahead 다).
    """
    # SAFETY: 그 세션을 빼고 넘기면 그 사이 닫힌 손실이 사라지거나 다음 봉에 붙어 일 손실 한도를 비껴간다
    named: set[date] = set()
    for session in sorted(
        tenant.sessions, key=lambda entry: (entry.trading_date, entry.name)
    ):
        day = session.trading_date
        if not (effective_from <= day <= evaluated_day):
            continue
        if session.name in tenant.documented_sessions:
            continue
        if not session.ended_by(evaluated_at):
            continue
        named.add(day)
        flags.append(
            account_risk.Incompleteness(
                reason=account_risk.PNL_UNKNOWN_DAY,
                trading_date=day,
                detail=f"{tenant.tenant} 세션 {session.name}: 그 세션의 봉 문서를 읽지 못했다",
            )
        )
    documented = {bar_day.trading_date for bar_day in tenant.bar_days}
    for day in sorted(tenant.session_days - documented - named):
        if effective_from <= day <= evaluated_day:
            flags.append(
                account_risk.Incompleteness(
                    reason=account_risk.PNL_UNKNOWN_DAY,
                    trading_date=day,
                    detail=f"{tenant.tenant}: 세션은 돌았는데 봉 문서가 없다",
                )
            )


def _before_start(
    flags: list[account_risk.Incompleteness], effective_from: date
) -> list[account_risk.MeasurementGap]:
    """시작일 앞의 날에 묶인 사유를 측정 공백으로 옮긴다(지시 5a).

    세는 구간 밖의 날은 판정을 막지 못한다 — 승인 기록으로 지울 수 없는 사유가 그 날에
    묶이면 그 계좌는 영원히 UNKNOWN 이 된다. ``LIVE_LEAF_UNRESOLVED`` 는 **지금의
    상태**를 말하므로 날과 무관하게 남는다.
    """
    moved = [
        flag
        for flag in flags
        if flag.trading_date is not None
        and flag.trading_date < effective_from
        and flag.reason != LIVE_LEAF_UNRESOLVED
    ]
    for flag in moved:
        flags.remove(flag)
    return [
        account_risk.MeasurementGap(
            trading_date=flag.trading_date,
            detail=f"시작일 앞 — {flag.reason}: {flag.detail}",
        )
        for flag in moved
        if flag.trading_date is not None
    ]


@dataclass(frozen=True)
class _LotView(account_risk.OpenLot):
    """A2 의 짝 규칙에 넣는 lot 하나 — 자기가 재고의 몇 번째인지 들고 돌아온다."""

    index: int = -1


def _off_ledger(
    lots: Sequence[_Lot],
    records: Sequence[account_risk.OperatorRecord],
    *,
    eval_key: tuple[date, time],
) -> list[_Lot]:
    """«원장 밖 청산» 이 이름 붙인 lot 을 그 기록의 **순간 뒤**부터 없는 것으로 본다.

    돌려주는 것은 **측정 재고**뿐이다 — 미실현 · 낡은 봉 · 종료 점검의 원장 수량이 읽는
    재고다. :attr:`account_risk.AccountFacts.open_lots` 는 이 적용을 받지 않은 원장
    그대로 나가고, 그 기록으로 보유를 가르는 것은 A2 한 자리다(설계 §4.4).

    짝은 A2 와 **같은 함수**로 짓는다(:func:`account_risk.off_ledger_closed` ·
    :func:`account_risk.still_open_lots`) — 규칙이 두 벌이면 한쪽이 닫은 lot 을 다른
    쪽이 들고 있다고 말한다. 진입일이 틀린 기록과 수량을 다 덮지 못한 기록은 여기서도
    아무것도 닫지 않는다. 같은 (종목, 진입일) 의 lot 이 둘일 때 두 층이 각자 적용하면
    서로 다른 lot 을 닫으므로(#1330), 적용은 한 층뿐이어야 한다.

    청산은 기록의 ``(거래일, bar_time)`` **직후**에 둔다 — 그 봉까지는 브로커가 정말
    들고 있었으므로 그 평가 손실이 남아야 한다. 거래일 0 시에 두면 그 날 봉들의 미실현이
    통째로 사라져 그 날의 낙폭 · 일 손실 잠금이 해제 없이 풀린다(#1331 HIGH). 판정
    시각보다 뒤의 청산은 A2 와 **같은 키**로 잘라 아예 보지 않는다.

    **실현 손익은 A2 한 자리에서만 센다.** 금액은 봉의 누적 실현에 들어가는 값이고
    (``_with_record_realized``), 여기서 다시 넣으면 같은 손익이 두 번 세어진다.
    """
    # SAFETY: 짝은 A2 와 같은 함수로 짓고 적용은 한 층뿐이다 — 두 층이 각자 적용하면 (종목, 진입일) 이 같은 lot 이 둘일 때 서로 다른 lot 을 닫는다(#1330)
    # SAFETY: 청산은 기록의 ``(거래일, bar_time)`` 직후에 둔다 — 거래일 0 시에 두면 그 날 봉들의 미실현이 통째로 사라져 낙폭 · 일 손실 잠금이 해제 없이 풀린다(#1331 HIGH)
    # SAFETY: 실현 손익은 A2 한 자리에서만 센다 — 여기서 다시 넣으면 같은 손익이 두 번 세어진다
    written = [
        record
        for record in records
        if isinstance(record, account_risk.OffLedgerClose)
        and (record.trading_date, record.bar_time) <= eval_key
    ]
    closed = account_risk.off_ledger_closed(written, as_of=eval_key)
    if not closed:
        return list(lots)
    when: dict[tuple[str, date], tuple[date, time]] = {}
    for record in written:
        moment = _after(record.trading_date, record.bar_time)
        for entry_day, quantity in record.lots:
            if quantity <= 0 or entry_day > record.trading_date:
                continue
            key = (record.instrument, entry_day)
            # SAFETY: 한 lot 을 기록 여럿이 나눠 덮으면 다 덮인 순간에 닫는다 — 이른 순간을 쓰면 아직 덮이지 않은 동안의 미실현이 사라진다
            when[key] = max(when.get(key, moment), moment)
    open_now = [
        (index, lot)
        for index, lot in enumerate(lots)
        if lot.remaining(eval_key) > _ZERO
    ]
    views = [
        _LotView(
            instrument=lot.instrument,
            entry_trading_date=lot.entry_trading_date,
            quantity=int(lot.remaining(eval_key)),
            index=index,
        )
        for index, lot in open_now
    ]
    still = {
        view.index
        for view in account_risk.still_open_lots(views, closed)
        if isinstance(view, _LotView)
    }
    out = list(lots)
    for index, lot in open_now:
        if index in still:
            continue
        out[index] = replace(
            lot,
            exits=(
                *lot.exits,
                (
                    when[(lot.instrument, lot.entry_trading_date)],
                    lot.remaining(eval_key),
                ),
            ),
        )
    return out


def _after(day: date, moment: time) -> tuple[date, time]:
    """그 봉 **직후**의 키 — 1 분봉 하나는 그 봉까지 lot 을 든 채로 남는다(#1331).

    ``_Lot.remaining`` 은 ``exit_key <= key`` 를 닫힌 것으로 세므로 봉 자신을 남기려면
    1 초 뒤에 둔다. 봉 시각은 분 단위라 그 날의 다음 봉은 이 키보다 뒤다.
    """
    closed = datetime.combine(day, moment) + timedelta(seconds=1)
    return (day, closed.time()) if closed.date() == day else (day, time.max)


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
    tenants: Sequence[TenantFacts],
    *,
    eval_key: tuple[date, time],
    flags: list[account_risk.Incompleteness],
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
        # SAFETY: 판정 시각 뒤의 체결은 FIFO 에 **들어가기 전에** 자른다 — 뒤에서 걸러 내면 그 체결이 연 lot 과 그것이 만든 사유가 남는다
        kept_fills = [
            replace(fill, leaf_order=order)
            for fill in leaf.report.fills
            if _fill_within(fill, leaf.records, eval_key)
        ]
        reports.append(replace(leaf.report, fills=kept_fills))

    def assumptions_of(order: int) -> costs.CostAssumptions:
        tenant = by_name.get(tenant_by_order.get(order, ""))
        found = None if tenant is None else tenant.assumptions
        return found or costs.CostAssumptions(None, None, None, {})

    def owner(order: int) -> str:
        return tenant_by_order.get(order, "")

    def unit_of(order: int) -> Decimal | None:
        tenant = by_name.get(tenant_by_order.get(order, ""))
        return None if tenant is None else tenant.unit_value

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
                    unit_value=unit_of(buy.leaf_order),
                    direction=LONG,
                    exits=tuple(sorted(consumed.get(buy_key, []))),
                )
            )
        _fifo_flags(report, symbol=symbol, flags=flags)
    return closes, lots


def _fill_within(
    fill: perf.Fill, records: Sequence[dict[str, Any]], eval_key: tuple[date, time]
) -> bool:
    """그 체결이 판정 시각까지의 것인가.

    봉 시각을 모르는 체결은 **남긴다** — 그 날의 것일 수 있고, 빼면 그 날 닫힌 손실이
    사라진다. 남으면 :data:`DECISION_BAR_UNKNOWN` 이 계좌를 UNKNOWN 으로 둔다.
    """
    # SAFETY: 봉 시각을 모르는 체결을 빼면 그 날 닫힌 손실이 사라진다 — 남기면 :data:`DECISION_BAR_UNKNOWN` 이 그 계좌를 UNKNOWN 으로 둔다
    iso = day_report._iso(fill.trading_date)
    if iso is None:
        return True
    day = date.fromisoformat(iso)
    if day > eval_key[0]:
        return False
    stamp = export_symbols._kst_bar_time(
        export_symbols._bar_at_or_before(list(records), fill.order_seq)
    )
    if stamp is None:
        return True
    return (day, _quiet_hhmm(stamp) or _UNKNOWN_ENTRY_TIME) <= eval_key


def _quiet_hhmm(stamp: str) -> time | None:
    try:
        return session_day.parse_hhmm(stamp, where="bar_time")
    except session_day.SessionDayError:
        return None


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
    return _quiet_hhmm(stamp)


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
    """가상 손익에서 — 결정 봉 종가로 짝지은 왕복(``hypothetical_pnl``).

    돌았는데 봉 문서가 없는 날은 :func:`_unmeasured_days` 가 두 기준 모두에 대해 센다.
    """
    closes: list[_Close] = []
    lots: list[_Lot] = []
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
) -> dict[tuple[date, time], dict[str, tuple[int, Decimal | None]]]:
    """봉 키마다 종목별 ``(마감 ms, 종가)``. 같은 키 · 종목에 값이 갈리면 ``None`` 이다."""
    seen: dict[tuple[date, time], dict[str, tuple[int, set[Decimal]]]] = {}
    for mark in marks:
        key = (mark.trading_date, mark.bar_time)
        close_ms, values = seen.setdefault(key, {}).setdefault(
            mark.instrument, (mark.close_ms, set())
        )
        if mark.close is not None:
            values.add(mark.close)
        seen[key][mark.instrument] = (min(close_ms, mark.close_ms), values)
    # SAFETY: 한 봉의 종가가 둘로 갈리면 어느 쪽인지 모른다 — 하나를 고르면 디렉터리 순서가 미실현을 정한다
    return {
        key: {
            instrument: (
                close_ms,
                next(iter(values)) if len(values) == 1 else None,
            )
            for instrument, (close_ms, values) in instruments.items()
        }
        for key, instruments in seen.items()
    }


def _bar_path(
    by_key: Mapping[tuple[date, time], Mapping[str, tuple[int, Decimal | None]]],
    closes: Sequence[tuple[tuple[date, time], Decimal]],
    lots: Sequence[_Lot],
    *,
    from_day: date,
    day_start_day: date | None,
    mark_max_age_s: int | None,
) -> tuple[tuple[account_risk.BarPoint, ...], Decimal | None]:
    """*from_day* 부터의 닫힌 봉마다 (누적 실현, 미실현), 그리고 ``U₀``.

    판정 시각보다 뒤의 봉은 :func:`collect` 이 ``close_ms`` 로 이미 걸렀다 — 봉 키로
    한 번 더 거르면 두 경계가 생기고, 어긋났을 때 어느 쪽이 맞는지 알 수 없다.

    한 종목의 그 분 봉만 없을 때는 **마지막으로 아는 종가를 끌고 온다**(지시 5c) —
    ``mark_max_age_s`` 안의 것만. 그보다 낡으면 그 봉의 미실현은 ``None`` 이고,
    오늘이면 A2 가 `UNREALIZED_ABSENT`, 지난 날이면 측정 공백이 된다.

    ``U₀`` 는 *day_start_day* 의 마지막 봉 **직후**의 재고로 잰다(설계 §4.2 · #1331).
    그 봉의 미실현은 그 키에서 «원장 밖 청산» 이 닫은 lot 을 아직 세지만(그 봉까지는
    정말 들고 있었다) 다음 날의 **시작** 미실현에는 그 lot 이 없다 — 유령을 지니고 오면
    그 몫이 다음 날의 일 손실에서 빠지거나(손실 표지) 없던 손실로 더해진다(이익 표지).
    """
    # SAFETY: ``U₀`` 는 그 날 마지막 봉 직후의 재고로 잰다 — 그 봉의 미실현(«원장 밖 청산» 이 닫은 lot 을 아직 센다)을 그대로 지니고 오면 그 몫이 다음 날의 일 손실에서 빠지거나 없던 손실로 더해진다(#1331)
    carried: Decimal | None = None
    out: list[account_risk.BarPoint] = []
    last: dict[str, tuple[int, Decimal]] = {}
    for key in sorted(by_key):
        quotes: dict[str, Decimal | None] = {}
        for instrument, (close_ms, close) in by_key[key].items():
            if close is not None:
                last[instrument] = (close_ms, close)
            quotes[instrument] = close
        bar_ms = max(close_ms for close_ms, _ in by_key[key].values())
        for instrument, (seen_ms, close) in last.items():
            if quotes.get(instrument) is not None:
                continue
            if mark_max_age_s is not None and bar_ms - seen_ms <= mark_max_age_s * 1000:
                quotes[instrument] = close
        if key[0] < from_day:
            continue
        if key[0] == day_start_day:
            carried = _unrealized(lots, _after(key[0], key[1]), quotes)
        cumulative = sum((pnl for close_key, pnl in closes if close_key <= key), _ZERO)
        out.append(
            account_risk.BarPoint(
                trading_date=key[0],
                bar_time=key[1],
                cumulative_realized=cumulative,
                unrealized=_unrealized(lots, key, quotes),
            )
        )
    return tuple(out), carried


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
        if close is None or lot.entry_price is None or lot.unit_value is None:
            return None
        move = (
            close - lot.entry_price
            if lot.direction == LONG
            else lot.entry_price - close
        )
        total += move * remaining * lot.unit_value
    return total


def _holding_gaps(
    lots: Sequence[_Lot],
    days_with_bars: Collection[date],
    holidays: frozenset[date],
    *,
    effective_from: date,
    until: date,
) -> list[account_risk.MeasurementGap]:
    """포지션을 든 채 **봉이 아예 없는** 거래일 — 판정을 막지 않는 측정 공백."""
    if not lots:
        return []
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
    evaluated_at: datetime,
    evaluated_ms: int,
    mark_max_age_s: int | None,
    eval_key: tuple[date, time],
    flags: list[account_risk.Incompleteness],
) -> None:
    """설계 §4.2 의 불완전 사유 가운데 **그 tenant 를 읽은 결과**에서 나오는 것들."""
    for bar_day in tenant.bar_days:
        for raw_event_id in bar_day.conflicts:
            flags.append(
                account_risk.Incompleteness(
                    reason=BAR_DOCUMENT_CONFLICT,
                    trading_date=bar_day.trading_date,
                    detail=f"{tenant.tenant}: 두 봉 문서가 {raw_event_id} 를 다르게 적는다",
                )
            )
    if tenant.unit_value is None and limits.pnl_basis == REALIZED:
        flags.append(
            account_risk.Incompleteness(
                reason=UNIT_VALUE_UNSET,
                detail=f"{tenant.tenant}: 1 포인트의 원화 가치를 설정에서 읽지 못했다",
            )
        )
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
        _end_check_flags(tenant, lots=lots, evaluated_at=evaluated_at, flags=flags)
    _mark_stale_flag(
        tenant,
        lots=lots,
        eval_key=eval_key,
        evaluated_ms=evaluated_ms,
        mark_max_age_s=mark_max_age_s,
        flags=flags,
    )


def _unresolved(attempt: dict[str, Any]) -> bool:
    """결과가 정해지지 않은 전송 · 부분 체결. 브로커 미접수로 닫힌 것은 뺀다(설계 §4.2).

    설계가 빼라고 적은 것은 **서 있는** 미접수 판정이다 — 런타임 자신이 그것을 거둔
    주문은(:func:`day_report._still_open`) 원장이 평탄해도 브로커에 살아 있을 수 있어
    여기서도 미해결이다. `perf` 의 ``status`` 와 일지의 깨끗한 날 판정이 읽는 것과
    같은 함수다.
    """
    # SAFETY: 거둬진 판정까지 빼면 perf 와 일지가 미해결로 읽는 수량을 계좌 위험만 «정해졌다» 로 읽어, 브로커에 남았을 수 있는 주문을 가진 계좌가 UNKNOWN 으로 서지 않는다
    return (
        attempt["status"] == perf.STATUS_UNRESOLVED
        or attempt["partial_filled_quantity"] is not None
    ) and day_report._still_open(attempt)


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
    evaluated_at: datetime,
    flags: list[account_risk.Incompleteness],
) -> None:
    """마지막으로 끝난 거래일의 종료 점검(설계 §4.2 · §9-7). 없는 기록은 일치가 아니다.

    그 날 끝난 세션이 둘이면(장중 재시작) **모두** 기록이 있어야 한다 — 하나만 보면
    이름 순서가 어느 세션을 볼지 정하고, 기록 없는 재시작 세션이 조용히 지나간다.
    판정 시각 뒤에 끝나는 세션은 보지 않는다(아직 끝나지 않았다).
    """
    completed = [
        session for session in tenant.sessions if session.ended_by(evaluated_at)
    ]
    if not completed:
        return
    last_day = max(session.trading_date for session in completed)
    instruments = _instruments(tenant)
    held = int(
        sum(
            (
                lot.remaining((last_day, time.max))
                for lot in lots
                if lot.instrument in instruments
            ),
            _ZERO,
        )
    )
    for session in sorted(
        (entry for entry in completed if entry.trading_date == last_day),
        key=lambda entry: entry.name,
    ):
        if session.outcome is None:
            detail = "종료 점검 기록이 없다"
        elif session.outcome == day_report.END_CHECK_UNKNOWN:
            detail = "종료 점검이 모름이다"
        elif day_report._end_check_disagrees(
            day_report._end_check_record(
                session.outcome, holding_qty=session.holding_qty
            ),
            held,
        ):
            detail = f"종료 점검과 원장이 갈린다(원장 보유 {held})"
        else:
            continue
        flags.append(
            account_risk.Incompleteness(
                reason=account_risk.SESSION_END_CHECK_MISSING,
                trading_date=last_day,
                detail=f"{tenant.tenant} 세션 {session.name}: {detail}",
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
    bars_dir: Path,
    *,
    sessions: frozenset[str],
    instruments: frozenset[str],
    price_field: str | None,
    price_scale: int | None,
) -> tuple[tuple[BarDay, ...], frozenset[str]]:
    """그 tenant **자신의 세션**이 내보낸 봉 문서에서 거래일마다의 봉과 종가.

    한 봉 뿌리에는 계좌의 다른 tenant 와 다른 계좌의 문서가 함께 있다. 종목만으로
    고르면 같은 월물을 다루는 LONG · SHORT tenant 가 서로의 문서를 읽어 한쪽의 손실이
    다른 쪽의 이익으로 뒤집힌다 — 그래서 *sessions* (세션 디렉터리 이름 = 문서 이름)로
    귀속시킨다. 같은 날을 자기 문서 둘이 담으면(장중 재시작) 봉 id 로 합치고, 같은 id 를
    다르게 적으면 :data:`BAR_DOCUMENT_CONFLICT` 로 드러낸다.

    함께 내는 두 번째 값은 **봉을 하나라도 읽은 세션의 이름**이다. 없는 문서 · 깨진
    문서 · 그 tenant 의 종목이 아닌 문서(트리 선언을 읽지 못해 종목을 모르는 경우)가
    모두 그 집합에서 빠지므로, 호출자는 세션마다 «이 날을 쟀는가» 를 물을 수 있다.
    """
    by_day: dict[date, dict[str, Mapping[str, Any]]] = {}
    clashes: dict[date, set[str]] = {}
    documented: set[str] = set()
    seen_marks: dict[str, BarMark] = {}
    for name in sorted(sessions):
        path = export_bars.document_path(bars_dir, name)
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
            mark = seen_marks.get(raw_event_id) or bar_mark(raw_event_id, None)
            if mark is None or mark.instrument not in instruments:
                continue
            seen_marks[raw_event_id] = mark
            documented.add(name)
            seen = by_day.setdefault(mark.trading_date, {}).setdefault(
                raw_event_id, bar
            )
            if seen is not bar and seen != bar:
                clashes.setdefault(mark.trading_date, set()).add(raw_event_id)
    out: list[BarDay] = []
    for day, bars_by_id in sorted(by_day.items()):
        ordered = [bars_by_id[key] for key in sorted(bars_by_id)]
        conflicts = clashes.get(day, set())
        marks: list[BarMark] = []
        for bar in ordered:
            raw_event_id = str(bar["raw_event_id"])
            price = day_report._bar_price(bar, price_field, price_scale)
            known = seen_marks.get(raw_event_id)
            if known is not None:
                marks.append(
                    replace(known, close=None if raw_event_id in conflicts else price)
                )
        out.append(
            BarDay(
                trading_date=day,
                bars=tuple(ordered),
                marks=tuple(marks),
                conflicts=tuple(sorted(conflicts)),
            )
        )
    return tuple(out), frozenset(documented)


def sessions_by_tenant(
    cfg: status_board.BoardConfig,
) -> dict[str, tuple[SessionFacts, ...]]:
    """세션 뿌리를 **한 번** 훑어 tenant 마다의 세션 사실로 가른다."""
    # SAFETY: 계좌의 tenant 마다 이 뿌리를 다시 훑으면 읽기가 (세션 디렉터리 수 × tenant 수) 가 되어 세션 종료 내보내기가 자기 제한시간에 잘린다 — 잘리면 낡은 문서가 자기 ``evaluated_at`` 을 단 채 남는다(#1333)
    root = cfg.state_dir / cfg.tenant_sessions_subdir
    out: dict[str, list[SessionFacts]] = {}
    for path in sorted(root.iterdir()) if root.is_dir() else []:
        matched = (
            status_board._SESSION_DIR_RE.match(path.name) if path.is_dir() else None
        )
        if matched is None:
            continue
        iso = day_report._iso(matched.group("day"))
        if iso is None:
            continue
        session = status_board.read_tenant_session(
            path, leaves={}, cfg=cfg, proc_root=None, with_store=False
        )
        if session.runner.tree_id is None:
            continue
        record, _unused = day_report.read_end_check(session)
        end_at = session.runner.end_at
        out.setdefault(session.runner.tree_id, []).append(
            SessionFacts(
                name=path.name,
                trading_date=date.fromisoformat(iso),
                ended_at=None if end_at is None else _kst_stamp(end_at),
                ended_unknown=end_at is not None and _kst_stamp(end_at) is None,
                outcome=None if record is None else str(record["outcome"]),
                holding_qty=None if record is None else record["holding_qty"],
            )
        )
    return {tenant: tuple(found) for tenant, found in out.items()}


def read_sessions(
    tenant: str,
    *,
    cfg: status_board.BoardConfig,
    memo: Mapping[str, tuple[SessionFacts, ...]] | None = None,
) -> tuple[SessionFacts, ...]:
    """그 tenant 의 세션 전부 — 이름 · 거래일 · 끝난 시각 · 종료 점검 기록.

    *memo* 는 :func:`sessions_by_tenant` 가 한 번에 읽어 둔 것이다(판정 한 번에 하나,
    모듈에 남지 않는다). 주지 않으면 여기서 그 뿌리를 읽는다.
    """
    found = sessions_by_tenant(cfg) if memo is None else memo
    return found.get(tenant, ())


def _kst_stamp(value: str) -> datetime | None:
    """``session.log`` 의 ``YYYY-MM-DD HH:MM:SS`` 를 KST 시각으로. 모양이 아니면 ``None``."""
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return (
        parsed.replace(tzinfo=status_board.KST)
        if parsed.tzinfo is None
        else parsed.astimezone(status_board.KST)
    )


def session_shift_s(calendar: Mapping[str, Any], day: date) -> int:
    """그 날 세션 시작이 밀린 초 — 모든 세션 · 국면에서 **가장 작은** 값(설계 §9-6)."""
    # SAFETY: 가장 큰 값을 쓰면 밀리지 않은 세션의 청산 마감이 뒤로 가 초과가 늦게 걸린다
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


def _started_ms(snapshots: Sequence[si.Snapshot] | None) -> int | None:
    """그 잎의 첫 봉 시각(ms) — 읽지 못했으면 ``None``(``_snapshot_facts`` 와 같다)."""
    return (
        None
        if snapshots is None
        else min((snapshot.as_of_ms for snapshot in snapshots), default=None)
    )


def _leaf_reads(path: Path) -> tuple[int | None, tuple[dict[str, Any], ...]]:
    """그 잎의 첫 봉 시각(ms)과 결정 기록 — 잎 하나의 저장소를 **한 벌만** 읽는다.

    :func:`session_inputs.live_decisions` 가 결정 · 틱 · 스냅숏을 **그 순서로** 한 번씩
    읽어 두 질문에 모두 답한다 — 전에는 ``_snapshot_facts`` · ``read_leaf`` ·
    ``live_decision_records`` 가 같은 저장소를 세 번 열었다(#1333).

    상태판이 자기 판을 세우며 읽어 둔 잎은 **쓰지 않는다**. 그 읽기는 체결을 읽기
    한참 전이고, 그 사이에 난 결정의 체결은 ``order_seq`` 가 그때의 마지막 기록보다
    뒤라 ``export_symbols._bar_at_or_before`` 가 아무 표지 없이 **직전 결정의 봉**을
    돌려준다. 「그 묶음이 지금 다시 읽은 것과 같다」를 값싸게 증명할 길이 지금 리더에는
    없다 — 체결의 ``order_seq``(``SEND_SEALED``)는 결정 종류가 아니라서 기록의 seq 와
    견줄 수 없다(#1334 리뷰 ②).

    읽지 못한 자리는 ``(None, ())`` 이고, 그 사유는 ``perf.read_leaf`` 의 보고와
    :func:`_tenant_flags` 의 표지가 말한다 — ``status_board.read_leaf`` 와 같은 폭으로
    삼킨다(상태판은 잎 하나에 죽지 않는다). 결정을 읽지 못해도 스냅숏은 따로 읽는다 —
    잎들의 FIFO 순서가 그 시각으로 정해지고, 그것을 잃으면 읽기 순서가 손익을 정한다.
    """
    # SAFETY: 상태판이 자기 판을 세우며 읽어 둔 잎은 쓰지 않는다 — 그 읽기 뒤에 난 결정의 체결은 ``export_symbols._bar_at_or_before`` 가 아무 표지 없이 직전 결정의 봉을 돌려준다(#1334 리뷰 ②)
    # SAFETY: 결정을 읽지 못해도 스냅숏은 따로 읽는다 — 잎들의 FIFO 순서가 그 시각으로 정해지고, 그것을 잃으면 읽기 순서가 손익을 정한다
    try:
        records, snapshots = si.live_decisions(path)
    except Exception:  # noqa: BLE001 — 상태판의 read_leaf 와 같은 폭으로 삼킨다
        return _started_ms(_quiet_snapshots(path)), ()
    return _started_ms(snapshots), tuple(records)


def _quiet_snapshots(path: Path) -> tuple[si.Snapshot, ...] | None:
    try:
        return si.read_snapshots(path)
    except Exception:  # noqa: BLE001 — 사유는 결정 리더가 이미 삼킨 그것이다
        return None


def read_tenant(
    tenant: str,
    *,
    state_dir: Path,
    evaluated_day: date,
    tree_dir: Path,
    bars_dir: Path,
    cfg: status_board.BoardConfig,
    execution_config: Path = day_report.EXECUTION_CONFIG,
    sessions_memo: Mapping[str, tuple[SessionFacts, ...]] | None = None,
) -> TenantFacts:
    """한 tenant 의 잎 · 봉 문서 · 세션 · 비용 가정을 실제 리더로 읽는다.

    읽을 자리가 없으면 «거래가 없었다» 가 아니라 사유다 — 그 tenant 의 손실과 보유가
    통째로 빠진 채 계좌가 허용으로 보이는 것이 설계 §4.2 가 막는 그것이다.

    *sessions_memo* 는 :func:`collect_account` 이 이 판정을 위해 한 번 읽어 둔 세션
    사실이다. 주지 않으면 전과 같이 여기서 읽는다.
    """
    flags: list[account_risk.Incompleteness] = []
    sessions = read_sessions(tenant, cfg=cfg, memo=sessions_memo)
    leaves: list[LeafFacts] = []
    session_days: set[date] = {session.trading_date for session in sessions}
    parent = state_dir / f"{tenant}{perf.TENANT_DATA_PARENT_SUFFIX}"
    if not parent.is_dir() and sessions:
        # SAFETY: 세션이 한 번이라도 돈 tenant 의 잎 부모가 없으면 그 잎을 읽지 못한 것이다 — 세션 디렉터리가 아예 없을 때만 «아직 돈 적 없다» 로 본다
        flags.append(
            account_risk.Incompleteness(
                reason=TENANT_DATA_ABSENT,
                detail=f"{tenant}: 세션은 돌았는데 잎 부모 {parent.name} 가 없다",
            )
        )
    if not tree_dir.is_dir():
        flags.append(
            account_risk.Incompleteness(
                reason=TENANT_TREE_UNREADABLE,
                detail=f"{tenant}: 트리 디렉터리가 없다 — {tree_dir}",
            )
        )
    for order, (path, archived) in enumerate(
        discover_leaves(tenant, state_dir=state_dir)
    ):
        # SAFETY: 체결을 결정 기록보다 **먼저** 읽는다 — 거꾸로면 그 사이 난 체결의 order_seq 가 기록의 끝을 넘어 그 봉이 한 칸 앞 결정의 것으로 적힌다
        report = perf.read_leaf(path, leaf_order=order)
        started_ms, records = _leaf_reads(path)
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
    if declared is None and tree_dir.is_dir():
        flags.append(
            account_risk.Incompleteness(
                reason=TENANT_TREE_UNREADABLE,
                detail=f"{tenant}: 트리 선언(RENDER.yaml)을 읽지 못했다",
            )
        )
    instruments = frozenset(
        {leaf.path.name.split(".", 1)[0] for leaf in leaves}
        | ({declared.symbol} if declared is not None and declared.symbol else set())
    )
    price_field, price_scale = day_report._price_field_of(tree_dir)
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
    if holidays is None:
        flags.append(
            account_risk.Incompleteness(
                reason=TENANT_TREE_UNREADABLE,
                detail=f"{tenant}: 달력({day_report.CALENDAR_FILE})을 읽지 못했다",
            )
        )
    bar_days, documented = read_bar_days(
        bars_dir,
        sessions=frozenset(session.name for session in sessions),
        instruments=instruments,
        price_field=price_field,
        price_scale=price_scale,
    )
    return TenantFacts(
        tenant=tenant,
        leaves=tuple(leaves),
        bar_days=bar_days,
        sessions=sessions,
        assumptions=assumptions,
        contract=contract,
        direction=declared.direction if declared is not None else None,
        holidays=holidays,
        deadline_shift_s=shift_s,
        session_days=frozenset(session_days),
        documented_sessions=documented,
        unit_value=_unit_value(
            (declared.symbol if declared is not None else None) or _newest(instruments),
            market=market,
            execution_config=execution_config,
        ),
        flags=tuple(flags),
        execution_config=execution_config,
    )


def _unit_value(
    symbol: str | None, *, market: str | None, execution_config: Path
) -> Decimal | None:
    """그 종목의 «1 포인트» 가 몇 원인가 — 설정의 계약 규격만이 말한다(지시 LOW).

    주식은 1 주 1 원이 보통이지만 그것도 ``execution.yaml`` 에 적힌 값이다. 읽지 못하면
    ``None`` 이고, 그러면 미실현을 낼 수 없다(:data:`UNIT_VALUE_UNSET`).
    """
    if not symbol or market is None:
        return None
    from shared.instruments.contract_spec import (
        ContractSpecRegistry,
        resolve_contract_spec,
    )

    block = (
        "stock_contract_spec"
        if market == export_symbols.KIND_STOCK
        else "futures_contract_spec"
    )
    try:
        registry = ContractSpecRegistry.from_yaml(str(execution_config), block=block)
        found: int = resolve_contract_spec(symbol, registry).multiplier_krw_per_point
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return None
    return Decimal(found)


def _newest(instruments: frozenset[str]) -> str | None:
    return max(instruments) if instruments else None


def _tree_facts(tenant: str, tree_dir: Path) -> export_symbols.Tenant | None:
    """그 트리가 선언한 자기 자신 — ``export_symbols`` 의 매니페스트 리더 그대로."""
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
    tree_dir: Path, day: date
) -> tuple[frozenset[date] | None, int | None]:
    """그 트리의 ``calendar.yaml`` 이 말하는 휴장일과, 그 날 밀린 초."""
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
    board_config: Path = status_board.DEFAULT_CONFIG_PATH,
    execution_config: Path = day_report.EXECUTION_CONFIG,
) -> account_risk.AccountFacts:
    """설정을 읽어 그 계좌의 tenant 를 모두 읽고 :func:`collect` 로 — 얇은 배선.

    *cfg* 와 *bars_dir* 를 주지 않으면 **설정에서 찾는다**. 읽을 자리를 찾지 못하면
    그 자리를 건너뛰는 «모드» 는 없다 — 사유를 싣고 그 계좌는 UNKNOWN 이 된다.

    세션 뿌리는 여기서 **한 번** 읽어 tenant 들이 나눈다.
    """
    load = account_risk_config.load(config_path, tenant_config_dir=config_dir)
    resolution = load.resolve(alias)
    limits = resolution.limits
    tenants: tuple[TenantFacts, ...] = ()
    roots: list[account_risk.Incompleteness] = []
    if resolution.kind == account_risk_config.VALID and limits is not None:
        moment = (
            evaluated_at.astimezone(status_board.KST)
            if evaluated_at.tzinfo is not None
            else evaluated_at
        )
        try:
            bars_root = bars_dir or export_bars.default_out_dir()
        # SAFETY: 봉 뿌리를 모르면 미실현도 봉 경로도 없다 — 빈 봉 경로는 «움직이지 않았다» 로 보이고 그 계좌가 허용으로 읽힌다
        except export_bars.ExportRefusal as exc:
            return _refused(
                alias,
                resolution,
                moment,
                day_closed,
                records,
                BARS_ROOT_UNREADABLE,
                str(exc),
            )
        try:
            board = (
                _board(state_dir, board_config)
                if cfg is None
                else _rooted(cfg, state_dir)
            )
            if not state_dir.is_dir():
                roots.append(
                    account_risk.Incompleteness(
                        reason=STATE_ROOT_UNREADABLE,
                        detail=f"상태 뿌리가 없다 — {state_dir}",
                    )
                )
            if not (bars_root / export_bars.BARS_SUBDIR).is_dir():
                roots.append(
                    account_risk.Incompleteness(
                        reason=BARS_ROOT_UNREADABLE,
                        detail=f"봉 문서 뿌리가 없다 — {bars_root}",
                    )
                )
            # SAFETY: tenant 가 없는 계좌에서는 세션 뿌리를 **열지 않는다** — 읽을 tenant 가 하나도 없는데 그 뿌리의 읽기 실패가 그 계좌를 COLLECT_FAILED 로 만든다
            sessions_memo = sessions_by_tenant(board) if limits.tenants else {}
            tenants = tuple(
                read_tenant(
                    tenant,
                    state_dir=state_dir,
                    evaluated_day=moment.date(),
                    tree_dir=config_dir / tenant,
                    bars_dir=bars_root,
                    cfg=board,
                    execution_config=execution_config,
                    sessions_memo=sessions_memo,
                )
                for tenant in limits.tenants
            )
        # SAFETY: 데이터 탓 예외가 호출자에게 올라가면 그 계좌는 «판정이 없는 것» 이 되고, 운영 표면에서 한도 없는 허용과 구별되지 않는다 — A1 의 CONFIG_UNREADABLE 과 같은 방향으로 사유로 바꾼다
        except Exception as exc:
            return _refused(
                alias,
                resolution,
                moment,
                day_closed,
                records,
                COLLECT_FAILED,
                f"{type(exc).__name__}: {exc}",
            )
    facts = collect(
        alias,
        resolution=resolution,
        evaluated_at=evaluated_at,
        tenants=tenants,
        records=records,
        day_closed=day_closed,
    )
    if not roots:
        return facts
    return replace(
        facts,
        incompleteness=tuple(
            sorted(set(facts.incompleteness) | set(roots), key=_flag_order)
        ),
    )


def _board(state_dir: Path, board_config: Path) -> status_board.BoardConfig:
    """상태판 설정에 이 호출의 상태 뿌리를 끼운다(``day_report.run`` 과 같은 방법)."""
    return _rooted(status_board.load_config(board_config), state_dir)


def _rooted(cfg: status_board.BoardConfig, state_dir: Path) -> status_board.BoardConfig:
    """주어진 상태판 설정의 상태 뿌리를 이 호출의 것으로 바꾼다(기록 쪽과 같은 방법)."""
    # SAFETY: 주어진 설정의 다른 뿌리를 그대로 쓰면 잎을 읽는 자리와 세션 · 종료 점검을 찾는 자리가 갈린다 — 한쪽이 비어 있어도 그 계좌는 «거래가 없었다» 로 보인다
    return replace(cfg, state_dir=state_dir)


def _refused(
    alias: str,
    resolution: account_risk_config.ConfigResolution,
    moment: datetime,
    day_closed: bool,
    records: Sequence[account_risk.OperatorRecord],
    reason: str,
    detail: str,
) -> account_risk.AccountFacts:
    """사실을 모으다 멈췄다 — 빈 묶음에 사유만 실어 UNKNOWN 으로 만든다."""
    return account_risk.AccountFacts(
        alias=alias,
        resolution=resolution,
        evaluated_day=moment.date(),
        evaluated_at=moment.time(),
        day_closed=day_closed,
        incompleteness=(account_risk.Incompleteness(reason=reason, detail=detail),),
        records=tuple(records),
    )
