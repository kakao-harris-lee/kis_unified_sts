"""계좌 하나의 사실 → 상태 · 사유 — 순수 판정 함수(A2).

설계 ``docs/plans/2026-12-05-tos-account-risk-design.md`` §4, 작업 지시
``docs/plans/2026-12-05-tos-r2-3-briefs.md`` §3 · §4.

파일 · 시계 · 환경 · 네트워크를 읽지 않는다 — 판정 시각도 거래일 달력도 입력이다.
그래서 같은 입력은 언제 다시 계산해도 같은 출력을 낸다(설계 §4.2 «기록해 둔 상태가
필요 없다»). 측정값은 «지금» 이 아니라 **닫힌 봉의 경로 위 최대값**이므로 장중에
회복된 손실도 잠금을 풀지 않는다.

판정일보다 뒤의 봉 · 거래 · 운영자 기록은 버린다 — 지난 날을 다시 판정할 때 그 날의
판정이 그대로 나와야 한다.

Firewall: legacy side (``tools/``). ``tos`` / ``tos_runtime`` import 없음.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from typing import ClassVar, Final, Literal

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import account_risk_config, session_day  # noqa: E402

__all__ = [
    "ACKNOWLEDGEABLE_REASONS",
    "AccountFacts",
    "AccountRiskInputError",
    "AccountVerdict",
    "BarPoint",
    "ClosedTrade",
    "EpochReset",
    "Incompleteness",
    "MddRelease",
    "MeasurementGap",
    "NEW_RISK_DENIED",
    "NOT_CONFIGURED",
    "OPEN_ALLOWED",
    "OffLedgerClose",
    "OpenLot",
    "OperatorRecord",
    "PastDayAck",
    "Reason",
    "STATES",
    "UNKNOWN",
    "VerdictNumbers",
    "verdict",
]

OPEN_ALLOWED: Final = "OPEN_ALLOWED"
NEW_RISK_DENIED: Final = "NEW_RISK_DENIED"
UNKNOWN: Final = "UNKNOWN"
NOT_CONFIGURED: Final = "NOT_CONFIGURED"

VerdictState = Literal["OPEN_ALLOWED", "NEW_RISK_DENIED", "UNKNOWN", "NOT_CONFIGURED"]

STATES: tuple[VerdictState, ...] = (
    OPEN_ALLOWED,
    NEW_RISK_DENIED,
    UNKNOWN,
    NOT_CONFIGURED,
)

DAILY_LOSS_LIMIT: Final = "DAILY_LOSS_LIMIT_REACHED"
MAX_DRAWDOWN_LIMIT: Final = "MAX_DRAWDOWN_LIMIT_REACHED"
CONSECUTIVE_LOSS_LIMIT: Final = "CONSECUTIVE_LOSS_LIMIT_REACHED"
HOLDING_LIMIT_EXCEEDED: Final = "HOLDING_LIMIT_EXCEEDED"
LIQUIDATION_DEADLINE_EXCEEDED: Final = "LIQUIDATION_DEADLINE_EXCEEDED"

CONFIG_UNREADABLE: Final = "ACCOUNT_RISK_CONFIG_UNREADABLE"
UNREALIZED_ABSENT: Final = "UNREALIZED_ABSENT"
DAILY_LOSS_BASIS_ABSENT: Final = "DAILY_LOSS_BASIS_ABSENT"

PNL_UNKNOWN_DAY: Final = "PNL_UNKNOWN_DAY"
ARCHIVED_LEAF_UNRESOLVED: Final = "ARCHIVED_LEAF_UNRESOLVED"
SESSION_END_CHECK_MISSING: Final = "SESSION_END_CHECK_MISSING"

#: ``PAST_DAY_ACK`` 하나가 지울 수 있는 사유 — 지시 §4-1 의 셋뿐이다. 살아 있는 잎의
#: 미해결은 풀릴 때까지 남는다.
ACKNOWLEDGEABLE_REASONS: frozenset[str] = frozenset(
    {PNL_UNKNOWN_DAY, ARCHIVED_LEAF_UNRESOLVED, SESSION_END_CHECK_MISSING}
)

_ZERO = Decimal(0)


class AccountRiskInputError(ValueError):
    """입력이 그 자체로 모순이다 — 판정할 수 없고 조용히 넘기지도 않는다."""


@dataclass(frozen=True)
class ClosedTrade:
    """닫힌 거래 하나 = 청산 주문 하나(설계 §4.3 · §9-5)."""

    trading_date: date
    bar_time: time
    pnl_after_costs: Decimal


@dataclass(frozen=True)
class BarPoint:
    """닫힌 봉 하나 — 그 봉까지의 누적 실현과 그 봉의 미실현(낼 수 없으면 ``None``)."""

    trading_date: date
    bar_time: time
    cumulative_realized: Decimal
    unrealized: Decimal | None


@dataclass(frozen=True)
class OpenLot:
    """미결 lot — 진입 거래일과 수량, 그리고 «원장 밖 청산» 이 가리킬 종목."""

    instrument: str
    entry_trading_date: date
    quantity: int


@dataclass(frozen=True)
class Incompleteness:
    """설계 §4.2 의 불완전 사유 하나. ``trading_date`` 는 그 사유가 걸린 거래일."""

    reason: str
    trading_date: date | None = None
    detail: str = ""


@dataclass(frozen=True)
class MeasurementGap:
    """판정을 막지는 않지만 보고에 드러내는 측정 공백(설계 §4.2 마지막 줄)."""

    trading_date: date
    detail: str = ""


@dataclass(frozen=True)
class MddRelease:
    """운영자 MDD 해제 — 그때의 값을 스스로 가진다(지시 §4-3).

    금액은 :class:`AccountFacts` 의 ``bars`` 와 **같은 축**이다 — 즉 A3 가 넘긴 봉
    경로의 누적 실현과 같은 기준이고, ``EPOCH_RESET`` 의 재기준은 :func:`verdict` 가
    봉과 기록에 함께 적용한다. ``unrealized_krw`` 만 그 시점의 값이라 옮기지 않는다.
    """

    KIND: ClassVar[str] = "MDD_RELEASE"

    account_alias: str
    trading_date: date
    reason: str
    written_at: str
    cumulative_realized_krw: Decimal
    unrealized_krw: Decimal
    previous_peak_krw: Decimal
    reseed_peak_krw: Decimal
    bar_time: time | None = None


@dataclass(frozen=True)
class OffLedgerClose:
    """브로커는 평탄인데 원장에 남은 lot 을 계좌 판정에서 닫는다(설계 §4.4)."""

    KIND: ClassVar[str] = "OFF_LEDGER_CLOSE"

    account_alias: str
    trading_date: date
    reason: str
    written_at: str
    instrument: str


@dataclass(frozen=True)
class EpochReset:
    """계좌 초기화 — 누적 손익 · 고점 · 연속 손실을 그 날부터 0 에서 다시 센다."""

    KIND: ClassVar[str] = "EPOCH_RESET"

    account_alias: str
    trading_date: date
    reason: str
    written_at: str


@dataclass(frozen=True)
class PastDayAck:
    """지난 날의 불완전 사유 하나를 지우고 그 날에 쓸 실현 손익을 준다(지시 §4-1)."""

    KIND: ClassVar[str] = "PAST_DAY_ACK"

    account_alias: str
    trading_date: date
    reason: str
    written_at: str
    flag_reason: str
    realized_krw: Decimal


OperatorRecord = MddRelease | OffLedgerClose | EpochReset | PastDayAck


@dataclass(frozen=True)
class AccountFacts:
    """계좌 하나의 사실 묶음(지시 §3). 판정 시각과 달력도 여기 들어온다."""

    alias: str
    resolution: account_risk_config.ConfigResolution
    evaluated_day: date
    evaluated_at: time
    day_closed: bool
    holidays: frozenset[date] = frozenset()
    deadline_shift_s: int = 0
    closed_trades: Sequence[ClosedTrade] = ()
    bars: Sequence[BarPoint] = ()
    unrealized_at_day_start: Decimal | None = None
    open_lots: Sequence[OpenLot] = ()
    incompleteness: Sequence[Incompleteness] = ()
    measurement_gaps: Sequence[MeasurementGap] = ()
    records: Sequence[OperatorRecord] = ()


@dataclass(frozen=True)
class Reason:
    """사유 하나 — 측정값과 한도를 함께 싣는다(지시 §3)."""

    code: str
    measured: Decimal | int | None = None
    limit: Decimal | int | None = None
    detail: str = ""


@dataclass(frozen=True)
class VerdictNumbers:
    """표시용 수치(지시 §3). 판정이 없는 계좌는 빈 값이다."""

    daily_loss_path_max: Decimal | None = None
    drawdown_path_max: Decimal | None = None
    peak: Decimal | None = None
    consecutive_losses: int = 0
    oldest_open_lot_holding_days: int | None = None
    mdd_release_count: int = 0
    measurement_gaps: tuple[MeasurementGap, ...] = ()
    peak_reseed_drift: Decimal | None = None
    acknowledged_past_days: tuple[date, ...] = ()


NO_NUMBERS: Final = VerdictNumbers()


@dataclass(frozen=True)
class AccountVerdict:
    """계좌 하나의 판정 — 상태 · 사유 목록 · 표시용 수치."""

    alias: str
    state: VerdictState
    evaluated_day: date
    pnl_basis: str | None
    limit_reasons: tuple[Reason, ...] = ()
    incompleteness_reasons: tuple[Reason, ...] = ()
    numbers: VerdictNumbers = field(default_factory=VerdictNumbers)

    @property
    def exit_allowed(self) -> bool:
        """어느 상태에서도 참이다(설계 §4.1 · 지시 §1)."""
        # SAFETY: 거짓을 낼 길이 하나라도 생기면 한도에 걸린 계좌가 청산도 못 해 손실이 커진다
        return True


def verdict(facts: AccountFacts) -> AccountVerdict:
    """계좌의 사실에서 상태와 사유를 낸다. 파일 · 시계 · 환경을 읽지 않는다."""
    resolution = facts.resolution
    if resolution.kind == account_risk_config.UNREADABLE:
        return AccountVerdict(
            alias=facts.alias,
            state=UNKNOWN,
            evaluated_day=facts.evaluated_day,
            pnl_basis=None,
            incompleteness_reasons=(
                Reason(code=CONFIG_UNREADABLE, detail=resolution.reason),
            ),
            numbers=NO_NUMBERS,
        )
    if resolution.kind == account_risk_config.NOT_CONFIGURED:
        return AccountVerdict(
            alias=facts.alias,
            state=NOT_CONFIGURED,
            evaluated_day=facts.evaluated_day,
            pnl_basis=None,
            numbers=NO_NUMBERS,
        )

    limits, effective_from = resolution.limits, resolution.effective_from
    if limits is None or effective_from is None:
        raise AccountRiskInputError(
            f"{facts.alias}: 유효한 설정 항목에는 한도와 시작일이 함께 와야 한다"
        )

    records = tuple(
        record for record in facts.records if record.trading_date <= facts.evaluated_day
    )
    epoch_start = max(
        [
            effective_from,
            *(r.trading_date for r in records if isinstance(r, EpochReset)),
        ]
    )
    bars, baseline = _bar_path(facts.bars, epoch_start, facts.evaluated_day)
    release = _rebased(_last_release(records, epoch_start), baseline)

    daily_loss = _daily_loss_max(
        bars, facts.evaluated_day, facts.unrealized_at_day_start
    )
    peak, drawdown = _peak_and_drawdown(bars, release)
    consecutive = _consecutive_losses(
        facts.closed_trades, limits, epoch_start, facts.evaluated_day
    )
    oldest_days, holding_reasons = _holding(limits, facts, records)
    incompleteness, gaps, acknowledged = _incompleteness(facts, bars)

    limit_reasons = [
        reason
        for reason in (
            _reached(DAILY_LOSS_LIMIT, daily_loss, limits.daily_loss_limit_krw),
            _reached(MAX_DRAWDOWN_LIMIT, drawdown, limits.max_drawdown_limit_krw),
            _reached(
                CONSECUTIVE_LOSS_LIMIT, consecutive, limits.consecutive_loss_limit
            ),
            *holding_reasons,
        )
        if reason is not None
    ]

    return AccountVerdict(
        alias=facts.alias,
        state=_state(limit_reasons, incompleteness),
        evaluated_day=facts.evaluated_day,
        pnl_basis=limits.pnl_basis,
        limit_reasons=tuple(limit_reasons),
        incompleteness_reasons=incompleteness,
        numbers=VerdictNumbers(
            daily_loss_path_max=daily_loss,
            drawdown_path_max=drawdown,
            peak=peak,
            consecutive_losses=consecutive,
            oldest_open_lot_holding_days=oldest_days,
            mdd_release_count=sum(
                1
                for r in records
                if isinstance(r, MddRelease) and r.trading_date >= epoch_start
            ),
            measurement_gaps=gaps,
            peak_reseed_drift=_reseed_drift(bars, release),
            acknowledged_past_days=acknowledged,
        ),
    )


def _reached(
    code: str, measured: Decimal | int | None, limit: Decimal | int
) -> Reason | None:
    """«도달» 은 측정값 ≥ 한도 다 — 같으면 사유가 붙는다(설계 §4.1)."""
    if measured is None or measured < limit:
        return None
    return Reason(code=code, measured=measured, limit=limit)


def _state(
    limit_reasons: Sequence[Reason], incompleteness_reasons: Sequence[Reason]
) -> VerdictState:
    # SAFETY: 불완전이 한도 사유를 가리지 않게 둘을 함께 싣고 상태만 UNKNOWN 으로 올린다(지시 §3)
    if incompleteness_reasons:
        return UNKNOWN
    if limit_reasons:
        return NEW_RISK_DENIED
    return OPEN_ALLOWED


def _bar_key(bar: BarPoint) -> tuple[date, time]:
    return bar.trading_date, bar.bar_time


def _bar_path(
    bars: Iterable[BarPoint], epoch_start: date, evaluated_day: date
) -> tuple[tuple[BarPoint, ...], Decimal]:
    """시작일부터 판정일까지의 봉과, 누적 실현을 0 으로 옮긴 기준값."""
    ordered = sorted(
        (bar for bar in bars if bar.trading_date <= evaluated_day), key=_bar_key
    )
    before = [bar for bar in ordered if bar.trading_date < epoch_start]
    baseline = before[-1].cumulative_realized if before else _ZERO
    return (
        tuple(
            BarPoint(
                trading_date=bar.trading_date,
                bar_time=bar.bar_time,
                cumulative_realized=bar.cumulative_realized - baseline,
                unrealized=bar.unrealized,
            )
            for bar in ordered
            if bar.trading_date >= epoch_start
        ),
        baseline,
    )


def _rebased(release: MddRelease | None, baseline: Decimal) -> MddRelease | None:
    """해제 기록의 누적 실현 축을 :func:`_bar_path` 가 옮긴 만큼 함께 옮긴다."""
    if release is None or baseline == _ZERO:
        return release
    # SAFETY: 기록과 봉 경로의 축이 갈리면 초기화 전의 누적 실현만큼 낙폭이 틀린다
    return replace(
        release,
        cumulative_realized_krw=release.cumulative_realized_krw - baseline,
        previous_peak_krw=release.previous_peak_krw - baseline,
        reseed_peak_krw=release.reseed_peak_krw - baseline,
    )


def _release_key(release: MddRelease) -> tuple[date, time]:
    return release.trading_date, release.bar_time or time.min


def _last_release(
    records: Iterable[OperatorRecord], epoch_start: date
) -> MddRelease | None:
    releases = [
        record
        for record in records
        if isinstance(record, MddRelease) and record.trading_date >= epoch_start
    ]
    return max(releases, key=_release_key) if releases else None


def _daily_loss_max(
    bars: Sequence[BarPoint], day: date, unrealized_at_day_start: Decimal | None
) -> Decimal | None:
    """그날 닫힌 봉마다 −(그날 실현 + U − U₀) 의 최대값(설계 §4.2)."""
    if unrealized_at_day_start is None:
        return None
    before = [bar.cumulative_realized for bar in bars if bar.trading_date < day]
    opening = before[-1] if before else _ZERO
    worst: Decimal | None = None
    for bar in bars:
        if bar.trading_date != day or bar.unrealized is None:
            continue
        value = -(
            (bar.cumulative_realized - opening)
            + bar.unrealized
            - unrealized_at_day_start
        )
        worst = value if worst is None else max(worst, value)
    return None if worst is None else max(worst, _ZERO)


def _peak_and_drawdown(
    bars: Sequence[BarPoint], release: MddRelease | None
) -> tuple[Decimal, Decimal | None]:
    """고점은 누적 실현으로만 오르고, 낙폭은 마지막 해제 뒤의 봉에서만 다시 센다.

    해제가 있으면 고점은 기록된 «다시 잡은 고점» 에서 시작해 **해제 시점의 누적 실현
    대비 증가분**으로만 오른다(설계 §4.4 · 지시 §4-3).
    """
    if release is None:
        seed, origin = _ZERO, None
        path = bars
    else:
        seed, origin = release.reseed_peak_krw, release.cumulative_realized_krw
        path = tuple(bar for bar in bars if _bar_key(bar) > _release_key(release))
    peak, advance = seed, _ZERO
    worst: Decimal | None = None
    for bar in path:
        if origin is None:
            # SAFETY: 고점은 미실현으로 올리지 않는다 — 한 번의 급등이 기준을 영구히 올린다(설계 §3-4)
            peak = max(peak, bar.cumulative_realized)
        else:
            # SAFETY: 해제 뒤의 고점을 누적 실현과 max 로 잡으면 평가 손실을 든 채 푼 계좌가 다음 봉에서 곧바로 다시 걸린다
            advance = max(advance, bar.cumulative_realized - origin)
            peak = seed + advance
        if bar.unrealized is None:
            continue
        value = peak - (bar.cumulative_realized + bar.unrealized)
        worst = value if worst is None else max(worst, value)
    return peak, None if worst is None else max(worst, _ZERO)


def _reseed_drift(
    bars: Sequence[BarPoint], release: MddRelease | None
) -> Decimal | None:
    """기록된 다시 잡은 고점과, 지금의 봉으로 다시 계산한 값의 차이(지시 §4-3)."""
    if release is None:
        return None
    at_release = [bar for bar in bars if _bar_key(bar) <= _release_key(release)]
    if not at_release:
        return None
    bar = at_release[-1]
    unrealized = bar.unrealized
    if unrealized is None:
        return None
    recomputed = bar.cumulative_realized + min(unrealized, _ZERO)
    drift = release.reseed_peak_krw - recomputed
    return drift if drift != _ZERO else None


def _consecutive_losses(
    trades: Iterable[ClosedTrade],
    limits: account_risk_config.AccountLimits,
    epoch_start: date,
    evaluated_day: date,
) -> int:
    """판정일의 연속 손실 수 — 잠긴 날의 다음 거래일에 0 이다(설계 §4.3 · 지시 §4-4)."""
    kept = sorted(
        (
            trade
            for trade in trades
            if epoch_start <= trade.trading_date <= evaluated_day
        ),
        key=lambda trade: (trade.trading_date, trade.bar_time),
    )
    count = 0
    lock_day: date | None = None
    for day, day_trades in groupby(kept, key=lambda trade: trade.trading_date):
        if lock_day is not None:
            count, lock_day = 0, None
        for _, bar_trades in groupby(day_trades, key=lambda trade: trade.bar_time):
            # SAFETY: 같은 봉의 순서 모호성은 연속 손실이 가장 길게 나오는 쪽으로 — 손실을 먼저 센다(설계 §4.3)
            for trade in sorted(
                bar_trades, key=lambda trade: trade.pnl_after_costs >= _ZERO
            ):
                if trade.pnl_after_costs < _ZERO:
                    count += 1
                    if count >= limits.consecutive_loss_limit:
                        lock_day = day
                        break
                else:
                    count = 0
            if lock_day is not None:
                break
    # SAFETY: 지난 날에 잠긴 수를 그대로 두면 다음 거래일이 0 에서 다시 세는 규칙이 깨진다
    return 0 if lock_day is not None and lock_day < evaluated_day else count


def _shifted_deadline(deadline: time, shift_s: int, day: date) -> time:
    shifted = datetime.combine(day, deadline) + timedelta(seconds=shift_s)
    if shifted.date() != day:
        raise AccountRiskInputError(
            f"청산 마감 {deadline:%H:%M} 를 {shift_s} 초 밀면 {day} 를 벗어난다"
        )
    return shifted.time()


def _holding_trading_days(entry: date, day: date, holidays: frozenset[date]) -> int:
    if entry > day:
        raise AccountRiskInputError(f"진입 거래일 {entry} 가 판정일 {day} 보다 뒤다")
    count = sum(
        1
        for offset in range((day - entry).days + 1)
        if session_day.is_trading_day(entry + timedelta(days=offset), holidays)
    )
    # SAFETY: 진입 거래일을 1 로 센다(설계 §4.2) — 0 이 나오면 갓 산 lot 이 «나이 없음» 으로 읽힌다
    return max(count, 1)


def _holding(
    limits: account_risk_config.AccountLimits,
    facts: AccountFacts,
    records: Iterable[OperatorRecord],
) -> tuple[int | None, tuple[Reason, ...]]:
    """가장 오래된 미결 lot 의 보유 거래일과, 보유 기한 · 청산 마감 사유(설계 §4.5)."""
    closed_through: dict[str, date] = {}
    for record in records:
        if isinstance(record, OffLedgerClose):
            previous = closed_through.get(record.instrument)
            if previous is None or record.trading_date > previous:
                closed_through[record.instrument] = record.trading_date
    open_lots = [
        lot
        for lot in facts.open_lots
        if lot.entry_trading_date > closed_through.get(lot.instrument, date.min)
    ]
    if not open_lots:
        return None, ()

    oldest = max(
        _holding_trading_days(
            lot.entry_trading_date, facts.evaluated_day, facts.holidays
        )
        for lot in open_lots
    )
    deadline = _shifted_deadline(
        limits.liquidation_deadline, facts.deadline_shift_s, facts.evaluated_day
    )
    past_deadline = facts.day_closed or facts.evaluated_at >= deadline
    reasons: list[Reason] = []
    if oldest > limits.max_holding_trading_days or (
        oldest == limits.max_holding_trading_days and past_deadline
    ):
        reasons.append(
            Reason(
                code=HOLDING_LIMIT_EXCEEDED,
                measured=oldest,
                limit=limits.max_holding_trading_days,
                detail=f"청산 마감 {deadline:%H:%M}",
            )
        )
    if limits.flat_by_deadline_daily and past_deadline:
        reasons.append(
            Reason(
                code=LIQUIDATION_DEADLINE_EXCEEDED,
                measured=len(open_lots),
                limit=0,
                detail=f"청산 마감 {deadline:%H:%M}",
            )
        )
    return oldest, tuple(reasons)


def _incompleteness(
    facts: AccountFacts, bars: Sequence[BarPoint]
) -> tuple[tuple[Reason, ...], tuple[MeasurementGap, ...], tuple[date, ...]]:
    """불완전 사유 · 측정 공백 · 운영자가 확인한 지난 날(설계 §4.2 · 지시 §4-1)."""
    acked = {
        (record.flag_reason, record.trading_date)
        for record in facts.records
        if isinstance(record, PastDayAck)
        and record.trading_date < facts.evaluated_day
        and record.flag_reason in ACKNOWLEDGEABLE_REASONS
    }
    reasons: list[Reason] = []
    acknowledged: set[date] = set()
    for flag in facts.incompleteness:
        # SAFETY: 살아 있는 잎의 미해결은 이 길로 사라지지 않는다 — ACKNOWLEDGEABLE_REASONS 셋뿐이다
        if (flag.reason, flag.trading_date) in acked:
            if flag.trading_date is not None:
                acknowledged.add(flag.trading_date)
            continue
        reasons.append(Reason(code=flag.reason, detail=flag.detail))

    gaps = list(facts.measurement_gaps)
    absent_today = 0
    for bar in bars:
        if bar.unrealized is not None:
            continue
        if bar.trading_date == facts.evaluated_day:
            absent_today += 1
        else:
            gaps.append(
                MeasurementGap(
                    trading_date=bar.trading_date,
                    detail=f"{bar.bar_time:%H:%M} 봉의 미실현을 낼 수 없다",
                )
            )
    if absent_today:
        reasons.append(
            Reason(
                code=UNREALIZED_ABSENT,
                measured=absent_today,
                detail="판정일의 봉에서 미실현을 낼 수 없다",
            )
        )
    if facts.unrealized_at_day_start is None and any(
        bar.trading_date == facts.evaluated_day for bar in bars
    ):
        reasons.append(
            Reason(
                code=DAILY_LOSS_BASIS_ABSENT,
                detail="그날 시작의 미실현을 낼 직전 거래일 봉이 없다",
            )
        )
    reasons.sort(key=lambda reason: (reason.code, reason.detail))
    return (
        tuple(reasons),
        tuple(sorted(set(gaps), key=lambda gap: (gap.trading_date, gap.detail))),
        tuple(sorted(acknowledged)),
    )
