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
    "AccountVerdict",
    "BARS_ROOT_UNREADABLE",
    "BAR_DOCUMENT_CONFLICT",
    "BarPoint",
    "CALENDAR_DISAGREES",
    "COLLECT_FAILED",
    "COST_RATE_UNSET",
    "ClosedTrade",
    "DECISION_BAR_UNKNOWN",
    "EpochReset",
    "Incompleteness",
    "LEAF_UNREADABLE",
    "LIVE_LEAF_UNRESOLVED",
    "MddRelease",
    "MeasurementGap",
    "NEW_RISK_DENIED",
    "NOT_CONFIGURED",
    "OFF_LEDGER_LOTS_UNMATCHED",
    "OPEN_ALLOWED",
    "OffLedgerClose",
    "OpenLot",
    "OperatorRecord",
    "PastDayAck",
    "Reason",
    "ReleaseAnchor",
    "STATES",
    "STATE_ROOT_UNREADABLE",
    "TENANT_DATA_ABSENT",
    "TENANT_TREE_UNREADABLE",
    "UNATTRIBUTED_FILL",
    "UNIT_VALUE_UNSET",
    "UNKNOWN",
    "UNMATCHED_SELL_FILL",
    "VerdictNumbers",
    "last_bar_time",
    "off_ledger_closed",
    "release_anchor",
    "still_open_lots",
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
ACCOUNT_LIMITS_ABSENT: Final = "ACCOUNT_LIMITS_ABSENT"
UNREALIZED_ABSENT: Final = "UNREALIZED_ABSENT"
DAILY_LOSS_BASIS_ABSENT: Final = "DAILY_LOSS_BASIS_ABSENT"
DAILY_LOSS_BARS_ABSENT: Final = "DAILY_LOSS_BARS_ABSENT"
DUPLICATE_BAR_KEY: Final = "DUPLICATE_BAR_KEY"
OPEN_LOT_AFTER_EVALUATED_DAY: Final = "OPEN_LOT_AFTER_EVALUATED_DAY"
LIQUIDATION_DEADLINE_UNMEASURABLE: Final = "LIQUIDATION_DEADLINE_UNMEASURABLE"
AMBIGUOUS_PAST_DAY_ACK: Final = "AMBIGUOUS_PAST_DAY_ACK"

#: 운영자 기록 파일의 줄을 읽지 못했다(``account_risk_records`` 가 낸 fault). A4 의
#: 읽는 쪽이 이것을 불완전 표지로 바꿔 그 계좌를 ``UNKNOWN`` 으로 만든다 — 못 읽은
#: 줄을 건너뛰면 해제 · 승인을 못 본 판정이 «한도 안» 으로 읽힌다.
OPERATOR_RECORD_UNREADABLE: Final = "OPERATOR_RECORD_UNREADABLE"

#: «원장 밖 청산» 이 이름 붙인 수량이 원장의 lot 을 통째로 닫지 못했다 — 손으로 고친
#: 줄이다. 금액은 세어 두고(원장 밖의 손실을 0 으로 읽지 않는다) 이 표지로 그 계좌를
#: ``UNKNOWN`` 에 둔다. ``PAST_DAY_ACK`` 로 지울 수 없다 — 줄을 고치는 것이 답이다.
OFF_LEDGER_LOTS_UNMATCHED: Final = "OFF_LEDGER_LOTS_UNMATCHED"

#: 미결 lot 이 있는데 마지막 봉이 ``mark_max_age_s`` 보다 오래됐을 때 **A3 가** 내는
#: 표지(지시 §3). A2 는 장이 열렸는지 모르므로 스스로 가르지 않고, 받으면 UNKNOWN 이다.
MARK_STALE: Final = "MARK_STALE"

PNL_UNKNOWN_DAY: Final = "PNL_UNKNOWN_DAY"
ARCHIVED_LEAF_UNRESOLVED: Final = "ARCHIVED_LEAF_UNRESOLVED"
SESSION_END_CHECK_MISSING: Final = "SESSION_END_CHECK_MISSING"

#: 아래 열넷은 **사실을 모으는 쪽**(:mod:`tools.tos_cp3.account_risk_facts`)이 내는
#: 사유다. 값은 여기 모아 둔다 — 운영 표면과 기록이 문자열을 한 자리에서 찾는다.
#: :data:`ACKNOWLEDGEABLE_REASONS` 에는 어느 것도 들어가지 않는다.

#: 잎 하나를 통째로 읽지 못했다(설계 §4.2 «읽지 못한 잎») — 그 tenant 의 손실과
#: 보유가 통째로 빠지므로 날에 묶이지 않는다.
LEAF_UNREADABLE: Final = "LEAF_UNREADABLE"

#: 살아 있는 잎의 결과가 정해지지 않은 전송 · 부분 체결. 브로커 미접수로 닫힌 것은
#: 빼고 센다(설계 §4.2). 보관된 잎의 같은 사실은
#: :data:`ARCHIVED_LEAF_UNRESOLVED` 다 — 그쪽만 ``PAST_DAY_ACK`` 로 지워진다.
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

#: 그 tenant 자신의 두 봉 문서가 같은 봉을 다르게 적는다(세션 재시작). 먼저 읽은
#: 문서를 고르면 파일 이름 순서가 손익을 정한다.
BAR_DOCUMENT_CONFLICT: Final = "BAR_DOCUMENT_CONFLICT"

#: 읽을 자리 자체가 없다 — 상태 뿌리 · 봉 뿌리 · tenant 트리 · tenant 의 잎 부모.
#: 비어 있는 것과 없는 것을 가르지 않으면 «손실 0 · 보유 없음» 으로 보인다.
STATE_ROOT_UNREADABLE: Final = "STATE_ROOT_UNREADABLE"
BARS_ROOT_UNREADABLE: Final = "BARS_ROOT_UNREADABLE"
TENANT_TREE_UNREADABLE: Final = "TENANT_TREE_UNREADABLE"
TENANT_DATA_ABSENT: Final = "TENANT_DATA_ABSENT"

#: «1 포인트가 몇 원인가» 를 설정에서 읽지 못했다 — 손익의 단위를 지어낼 수는 없다.
UNIT_VALUE_UNSET: Final = "UNIT_VALUE_UNSET"

#: 사실을 모으는 중에 예상 못 한 예외가 났다. 호출자가 삼켜 «한도 없음 = 허용» 이
#: 되지 않도록 사유로 바꿔 싣는다(A1 의 :data:`CONFIG_UNREADABLE` 과 같은 방향).
COLLECT_FAILED: Final = "COLLECT_FAILED"

#: ``PAST_DAY_ACK`` 하나가 지울 수 있는 사유 — 지시 §4-1 의 셋뿐이다. 살아 있는 잎의
#: 미해결은 풀릴 때까지 남는다.
ACKNOWLEDGEABLE_REASONS: frozenset[str] = frozenset(
    {PNL_UNKNOWN_DAY, ARCHIVED_LEAF_UNRESOLVED, SESSION_END_CHECK_MISSING}
)

_ZERO = Decimal(0)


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
class ReleaseAnchor:
    """:func:`release_anchor` 가 잰 마지막 닫힌 봉 — ``MDD_RELEASE`` 가 적을 값.

    금액은 :class:`MddRelease` 와 같은 **절대 축**이다(``EPOCH_RESET`` 재기준 전).
    """

    trading_date: date
    bar_time: time
    cumulative_realized_krw: Decimal
    unrealized_krw: Decimal
    previous_peak_krw: Decimal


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
    """브로커는 평탄인데 원장에 남은 lot 을 계좌 판정에서 닫는다(설계 §4.4).

    ``lots`` 가 **자기가 닫는 lot 을 스스로 이름 붙인다**(진입 거래일, 수량 —
    지시 §4-6). 종목과 날짜만으로 가리면 기록 날짜에 다시 진입한 lot 의 보유 기한이
    사라진다(#1327). 비어 있는 ``lots`` 는 아무것도 닫지 않는다.

    ``reconciled`` 가 거짓이면 브로커 대조 없이 받은 기록이다(선물에는 물어볼 브로커가
    없다 — 지시 §4-6). 판정은 같고 화면이 «대조 없음» 으로 드러낸다.

    ``bar_time`` 은 그 청산의 **순간**이다 — 기록의 거래일에서 도구가 잰 마지막 닫힌 봉.
    lot 은 ``(거래일, bar_time)`` **뒤**의 봉에서만 없어지고 그 앞의 봉은 실제로 들고
    있던 미실현을 그대로 지닌다. 날짜만 가지면 그 날 0 시부터 없는 것이 되어, 브로커가
    정말 들고 있던 봉들의 평가 손실이 사라지고 그 날의 낙폭 · 일 손실 잠금이
    ``MDD_RELEASE`` 없이 풀린다(#1331 HIGH).

    ``realized_krw`` 는 그 청산이 원장 밖에서 실현한 손익이다(원 단위 정수). 금액도 같은
    키 **뒤**의 봉부터 누적 실현에 들어가고, 음수면 그 키에 닫힌 손실 거래 하나로 센다.
    그래서 **오늘 날짜의 기록은 그 뒤의 봉이 그려지는 대로 오늘의 일 손실에 들어가고**
    (그날 시작 누적에는 없다) 지난 날짜의 기록은 그날 시작 누적에도 들어가 상쇄되어
    낙폭 · 연속 손실에만 남는다 — ``PAST_DAY_ACK`` 와 같은 방향이고, 차이는 이 기록이
    **자기 날의 어느 순간**인지를 안다는 것이다. ``None`` 이면 ``REALIZED`` 계좌에서 그
    날은 :data:`PNL_UNKNOWN_DAY` 이고(``PAST_DAY_ACK`` 가 값을 주며 지운다),
    ``HYPOTHETICAL`` 계좌에서는 비워도 된다.
    """

    KIND: ClassVar[str] = "OFF_LEDGER_CLOSE"

    account_alias: str
    trading_date: date
    reason: str
    written_at: str
    instrument: str
    bar_time: time
    lots: tuple[tuple[date, int], ...] = ()
    reconciled: bool = True
    realized_krw: Decimal | None = None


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
    """지난 날의 불완전 사유 하나를 지우고 그 날에 쓸 실현 손익을 준다(지시 §4-1).

    ``realized_krw`` 는 A3 가 봉 경로에 넣지 못한 몫이다 — A3 는 손익을 모르는 거래를
    0 으로 둔다. :func:`verdict` 가 그 값을 **그 날 뒤**의 모든 봉의 누적 실현에 더하고
    (그 날의 봉은 그대로, 봉과 같은 절대 축에서, 고점 · 낙폭을 재기 전에), 값이 음수면
    그 날 마지막에 닫힌 손실 거래 하나로 연속 손실에 센다. 0 이상이면 연속 손실을
    되돌리지 않는다. 판정일의 **일 손실 경로에는 들어가지 않는다** — 지난 날의 손익이고,
    그래서 판정일의 시작 누적도 같은 몫을 품는다(:func:`_daily_loss_max`).
    같은 (거래일, ``flag_reason``) 에 기록이 둘 이상이면 어느 값인지
    모르므로 값을 쓰지 않고 표지도 남긴다 — 그 계좌는 ``UNKNOWN`` 이다. 같은 날의 다른
    사유에 붙은 기록은 각각 더한다. 시작일(``EPOCH_RESET`` · ``effective_from``) 앞의
    기록은 다른 시작일 앞 자료와 함께 버린다.
    """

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
    #: 직전 거래일 마지막 봉 **직후**의 재고로 잰 미실현(설계 §4.2 · A3 가 잰다). 그 봉의
    #: 미실현과 다른 점은 그 키에서 «원장 밖 청산» 이 닫은 lot 뿐이다 — 그 lot 은 그
    #: 봉까지는 정말 들고 있었지만 다음 날의 **시작** 재고에는 없다(#1331).
    unrealized_at_day_start: Decimal | None = None
    #: 원장이 말하는 미결 lot **그대로** — «원장 밖 청산» 기록은 적용되지 않았다.
    #: 그 적용은 :func:`verdict` 한 자리뿐이다(:func:`off_ledger_closed` ·
    #: :func:`still_open_lots`). 사실을 모으는 쪽은 자기 **측정 재고**(미실현 · 낡은 봉 ·
    #: 종료 점검의 원장 수량)에만 같은 규칙을 적용하고 이 목록은 손대지 않는다 — 두 층이
    #: 각자 적용하면 (종목, 진입일) 이 같은 lot 이 둘일 때 서로 **다른** lot 을 닫아
    #: 남은 lot 의 보유 기한이 사라진다(#1330).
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
    """계좌의 사실에서 상태와 사유를 낸다. 파일 · 시계 · 환경을 읽지 않는다.

    어떤 입력에도 예외를 올리지 않는다 — 잴 수 없는 사실은 불완전 사유로 싣고
    ``UNKNOWN`` 을 낸다(지시 §3).
    """
    resolution = facts.resolution
    if resolution.kind == account_risk_config.UNREADABLE:
        return _no_verdict(
            facts, UNKNOWN, Reason(code=CONFIG_UNREADABLE, detail=resolution.reason)
        )
    if resolution.kind == account_risk_config.NOT_CONFIGURED:
        return _no_verdict(facts, NOT_CONFIGURED, None)

    limits, effective_from = resolution.limits, resolution.effective_from
    if limits is None or effective_from is None:
        # SAFETY: 한도를 모르는 계좌를 예외로 올리면 호출자가 삼켜 «한도 없음 = 허용» 이 된다
        return _no_verdict(
            facts,
            UNKNOWN,
            Reason(
                code=ACCOUNT_LIMITS_ABSENT,
                detail="유효한 설정 항목에 한도 또는 시작일이 없다",
            ),
        )

    records, epoch_start = _records_and_epoch(facts, effective_from)
    acked, ambiguous = _acks(records, facts.evaluated_day)
    acks = _in_epoch_acks(acked, epoch_start)
    applied = acks + _off_ledger_realized(records, epoch_start)
    bars, baseline = _bar_path(
        _with_record_realized(facts.bars, applied),
        epoch_start,
        facts.evaluated_day,
    )
    release = _rebased(_last_release(records, epoch_start), baseline)
    deadline = _shifted_deadline(
        limits.liquidation_deadline, facts.deadline_shift_s, facts.evaluated_day
    )

    daily_loss = _daily_loss_max(
        bars, facts.evaluated_day, facts.unrealized_at_day_start, acks
    )
    peak, drawdown = _peak_and_drawdown(bars, release)
    consecutive = _consecutive_losses(
        facts.closed_trades,
        _record_losses(applied),
        limits,
        epoch_start,
        facts.evaluated_day,
    )
    oldest_days, holding_reasons = _holding(limits, facts, records, deadline)
    flags, gaps, acknowledged = _incompleteness(
        facts,
        bars,
        acked,
        (
            *_unpriced_closes(records, limits, epoch_start),
            *_unmatched_closes(records, facts, epoch_start),
        ),
    )
    incompleteness = tuple(
        sorted(
            (*flags, *_input_faults(facts, bars, ambiguous, deadline)),
            key=lambda reason: (reason.code, reason.detail),
        )
    )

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


def _records_and_epoch(
    facts: AccountFacts, effective_from: date
) -> tuple[tuple[OperatorRecord, ...], date]:
    """판정일까지의 기록과 이 판정이 세기 시작하는 날(설계 §4.4 · 지시 §4-5).

    «원장 밖 청산» 만 ``(거래일, bar_time)`` 으로 자른다 — 그 청산은 순간을 가지므로
    그보다 이른 판정은 그 lot 을 **아직 들고 있는 것으로** 본다(#1331 HIGH). 그 창을
    여기 한 번만 재므로 아래의 금액 · 보유 · 모름 표지가 모두 같은 창을 쓴다.
    """
    moment = (facts.evaluated_day, facts.evaluated_at)
    records = tuple(
        record
        for record in facts.records
        if (
            _close_key(record) <= moment
            if isinstance(record, OffLedgerClose)
            else record.trading_date <= facts.evaluated_day
        )
    )
    return records, max(
        [
            effective_from,
            *(r.trading_date for r in records if isinstance(r, EpochReset)),
        ]
    )


def release_anchor(facts: AccountFacts) -> ReleaseAnchor | None:
    """다음 ``MDD_RELEASE`` 가 적을 값 — 사실의 **마지막 닫힌 봉**에서 잰다(#1330).

    쓰는 쪽(A4)이 누적 실현을 스스로 세면 봉 경로와 축이 갈린다: 승인 · 원장 밖 청산이
    더한 실현 손익과 ``EPOCH_RESET`` 의 재기준이 모두 여기서 일어난다. 그래서 기록이
    딛는 값은 :func:`verdict` 가 쓰는 것과 **같은 봉 경로**에서 내고, 기록이 남을
    **절대 축**(재기준 전)으로 되돌려 돌려준다 — :func:`_rebased` 가 나중에 같은 만큼
    다시 옮긴다.

    ``None`` 은 «적을 봉이 없다» 다: 한도를 모르는 계좌 · 시작일 뒤의 봉이 없는 계좌 ·
    마지막 닫힌 봉의 미실현을 낼 수 없는 계좌다(미실현 없이 다시 잡은 고점을 세면
    평가 손실을 든 채 푼 계좌가 다음 봉에서 곧바로 다시 걸린다).
    """
    resolution = facts.resolution
    limits, effective_from = resolution.limits, resolution.effective_from
    if (
        resolution.kind != account_risk_config.VALID
        or limits is None
        or effective_from is None
    ):
        return None
    records, epoch_start = _records_and_epoch(facts, effective_from)
    acked, _ambiguous = _acks(records, facts.evaluated_day)
    bars, baseline = _bar_path(
        _with_record_realized(
            facts.bars,
            _in_epoch_acks(acked, epoch_start)
            + _off_ledger_realized(records, epoch_start),
        ),
        epoch_start,
        facts.evaluated_day,
    )
    if not bars:
        return None
    last = bars[-1]
    if last.unrealized is None:
        return None
    peak, _drawdown = _peak_and_drawdown(
        bars, _rebased(_last_release(records, epoch_start), baseline)
    )
    return ReleaseAnchor(
        trading_date=last.trading_date,
        bar_time=last.bar_time,
        cumulative_realized_krw=last.cumulative_realized + baseline,
        unrealized_krw=last.unrealized,
        previous_peak_krw=peak + baseline,
    )


def last_bar_time(facts: AccountFacts, day: date) -> time | None:
    """그 거래일의 **마지막 닫힌 봉** 시각 — 없으면 ``None``(#1331 HIGH).

    쓰는 쪽(A4)이 «원장 밖 청산» 의 순간으로 적는 값이다. 사실의 봉은 판정 시각까지
    닫힌 것뿐이므로(A3 가 ``close_ms`` 로 자른다) 오늘이면 지금까지 닫힌 마지막 봉,
    지난 날이면 그 날의 마지막 봉이 나온다. 그 날 봉이 없으면 딛을 자리가 없다.
    """
    times = [bar.bar_time for bar in facts.bars if bar.trading_date == day]
    return max(times) if times else None


def _no_verdict(
    facts: AccountFacts, state: VerdictState, reason: Reason | None
) -> AccountVerdict:
    """한도를 모르는 계좌의 판정 — 표시용 수치는 비운다."""
    return AccountVerdict(
        alias=facts.alias,
        state=state,
        evaluated_day=facts.evaluated_day,
        pnl_basis=None,
        incompleteness_reasons=() if reason is None else (reason,),
        numbers=NO_NUMBERS,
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


def _bar_sort_key(bar: BarPoint) -> tuple[date, time, Decimal, int, Decimal]:
    # SAFETY: 거래일 · 시각만으로 세우면 같은 키의 봉이 둘일 때 입력 순서가 결과를 바꾼다
    return (
        *_bar_key(bar),
        bar.cumulative_realized,
        0 if bar.unrealized is None else 1,
        bar.unrealized if bar.unrealized is not None else _ZERO,
    )


def _acks(
    records: Iterable[OperatorRecord], evaluated_day: date
) -> tuple[dict[tuple[date, str], Decimal], frozenset[tuple[date, str]]]:
    """(거래일, 사유) 마다 받은 승인 하나와, 둘 이상이라 받지 않은 것(지시 §4-1)."""
    written: dict[tuple[date, str], list[Decimal]] = {}
    for record in records:
        if not isinstance(record, PastDayAck):
            continue
        if (
            record.trading_date >= evaluated_day
            or record.flag_reason not in ACKNOWLEDGEABLE_REASONS
        ):
            continue
        written.setdefault((record.trading_date, record.flag_reason), []).append(
            record.realized_krw
        )
    # SAFETY: 같은 날 · 사유에 값이 둘이면 어느 쪽인지 모른다 — 둘 다 쓰지 않고 표지를 남긴다
    return (
        {key: values[0] for key, values in written.items() if len(values) == 1},
        frozenset(key for key, values in written.items() if len(values) > 1),
    )


def _in_epoch_acks(
    acked: dict[tuple[date, str], Decimal], epoch_start: date
) -> tuple[tuple[tuple[date, time], Decimal], ...]:
    """시작일 뒤의 승인만 ((거래일, 그 날 끝), 금액) 으로 — 앞의 것은 함께 버린다.

    승인은 그 날 **어느 봉**에서 난 손익인지 모른다. 그래서 키를 그 날의 끝
    (:attr:`datetime.time.max`)에 두어 «그 날 뒤의 봉부터» 가 키 비교 하나로 나온다.
    """
    return tuple(
        ((day, time.max), value)
        for (day, _), value in sorted(acked.items())
        if day >= epoch_start
    )


def _close_key(record: OffLedgerClose) -> tuple[date, time]:
    """그 청산의 순간 — 이 키 **뒤**의 봉에서만 lot 과 금액이 움직인다(#1331 HIGH)."""
    return record.trading_date, record.bar_time


def _off_ledger_realized(
    records: Iterable[OperatorRecord], epoch_start: date
) -> tuple[tuple[tuple[date, time], Decimal], ...]:
    """«원장 밖 청산» 이 적은 실현 손익을 (순간, 금액) 으로 — 시작일 뒤의 것만."""
    return tuple(
        sorted(
            (_close_key(record), record.realized_krw)
            for record in records
            if isinstance(record, OffLedgerClose)
            and record.realized_krw is not None
            and record.trading_date >= epoch_start
        )
    )


def _with_record_realized(
    bars: Iterable[BarPoint],
    applied: Sequence[tuple[tuple[date, time], Decimal]],
) -> tuple[BarPoint, ...]:
    """기록이 가진 실현 손익을 그 **순간 뒤**의 봉의 누적 실현에 더한다(설계 §4.4).

    두 종류가 같은 규칙을 쓴다: 승인(``PAST_DAY_ACK``)의 키는 그 날의 끝이라 그 날
    **뒤**의 봉부터 더해지고, «원장 밖 청산» 의 키는 그 청산을 잰 봉이라 그 봉 **뒤**부터
    더해진다. 청산의 lot 도 같은 자리에서 측정 재고를 떠나므로(A3) 누적 + U 는 그 키를
    지나며 이어진다 — :func:`_daily_loss_max` 는 그래서 청산 금액을 시작 누적에 따로
    넣지 않고, 승인 금액만 넣는다.
    """
    if not applied:
        return tuple(bars)
    return tuple(
        replace(
            bar,
            cumulative_realized=bar.cumulative_realized
            + sum(
                (value for key, value in applied if key < _bar_key(bar)),
                _ZERO,
            ),
        )
        for bar in bars
    )


def _record_losses(
    applied: Sequence[tuple[tuple[date, time], Decimal]],
) -> tuple[ClosedTrade, ...]:
    """음수인 기록 금액마다 그 순간에 닫힌 손실 거래 하나(지시 §4-1 · 설계 §4.4)."""
    return tuple(
        ClosedTrade(trading_date=day, bar_time=at, pnl_after_costs=value)
        for (day, at), value in applied
        if value < _ZERO
    )


def _unmatched_closes(
    records: Iterable[OperatorRecord],
    facts: AccountFacts,
    epoch_start: date,
) -> tuple[Incompleteness, ...]:
    """원장의 lot 을 통째로 닫지 못한 «원장 밖 청산» — 그 계좌는 ``UNKNOWN`` 이다.

    :func:`still_open_lots` 는 수량을 다 덮지 못한 lot 을 열린 채 둔다(#1327). 그러면
    기록이 이름 붙인 수량 가운데 **아무 lot 도 닫지 않은 몫**이 생기는데, 금액은 그대로
    누적 실현에 들어간다 — 손으로 고친 파일에서 열린 lot 의 미실현과 그 금액이 함께
    세어진다. 금액은 지우지 않고(원장 밖의 손실을 0 으로 읽지 않는다) 표지를 남겨
    운영자가 그 줄을 고치게 한다. 쓰는 자리도 같은 모양을 미리 막는다(A4).

    그 lot 이 원장에서 이미 사라진 경우(``still`` 이 0)는 표지가 아니다 — 원장이 뒤늦게
    같은 lot 을 닫은 기록은 틀린 줄이 아니라 지난 줄이다.
    """
    # SAFETY: 열린 채 남은 lot 의 금액을 조용히 세면 한도가 그만큼 틀어진 채 판정이 통과한다
    named: dict[tuple[str, date], int] = {}
    for record in records:
        if not isinstance(record, OffLedgerClose) or record.trading_date < epoch_start:
            continue
        for entry_day, quantity in record.lots:
            if quantity <= 0 or entry_day > record.trading_date:
                continue
            key = (record.instrument, entry_day)
            named[key] = named.get(key, 0) + quantity
    if not named:
        return ()
    held = _by_lot_key(facts.open_lots)
    still = _by_lot_key(
        still_open_lots(
            facts.open_lots,
            off_ledger_closed(records, as_of=(facts.evaluated_day, facts.evaluated_at)),
        )
    )
    flags: list[Incompleteness] = []
    for (instrument, entry_day), quantity in sorted(named.items()):
        key = (instrument, entry_day)
        if key not in still or quantity <= held.get(key, 0) - still[key]:
            continue
        flags.append(
            Incompleteness(
                reason=OFF_LEDGER_LOTS_UNMATCHED,
                detail=(
                    f"{instrument} {entry_day} 진입: 기록이 이름 붙인 {quantity} 개가"
                    f" 원장의 lot(남은 수량 {still[key]})을 통째로 덮지 않는다"
                ),
            )
        )
    return tuple(flags)


def _by_lot_key(lots: Iterable[OpenLot]) -> dict[tuple[str, date], int]:
    counted: dict[tuple[str, date], int] = {}
    for lot in lots:
        key = (lot.instrument, lot.entry_trading_date)
        counted[key] = counted.get(key, 0) + lot.quantity
    return counted


def _unpriced_closes(
    records: Iterable[OperatorRecord],
    limits: account_risk_config.AccountLimits,
    epoch_start: date,
) -> tuple[Incompleteness, ...]:
    """실현 손익을 적지 않은 «원장 밖 청산» — ``REALIZED`` 계좌에서 그 날은 모름이다."""
    # SAFETY: 금액 없는 기록을 0 으로 읽으면 원장 밖에서 난 손실이 사라져 한도가 조용히 넓어진다
    if limits.pnl_basis != account_risk_config.REALIZED:
        return ()
    return tuple(
        Incompleteness(
            reason=PNL_UNKNOWN_DAY,
            trading_date=record.trading_date,
            detail=(
                f"{record.instrument}: 원장 밖 청산 기록에 실현 손익이 없다"
                " — PAST_DAY_ACK 가 그 값을 준다"
            ),
        )
        for record in records
        if isinstance(record, OffLedgerClose)
        and record.realized_krw is None
        and record.trading_date >= epoch_start
    )


def _bar_path(
    bars: Iterable[BarPoint], epoch_start: date, evaluated_day: date
) -> tuple[tuple[BarPoint, ...], Decimal]:
    """시작일부터 판정일까지의 봉과, 누적 실현을 0 으로 옮긴 기준값."""
    ordered = sorted(
        (bar for bar in bars if bar.trading_date <= evaluated_day), key=_bar_sort_key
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
    # SAFETY: 같은 거래일 · 시각의 해제가 둘이면 나중에 쓴 것이 이긴다 — 입력 순서로 갈리면 판정이 흔들린다
    return (
        max(releases, key=lambda r: (_release_key(r), r.written_at))
        if releases
        else None
    )


def _daily_loss_basis(
    bars: Sequence[BarPoint], day: date, unrealized_at_day_start: Decimal | None
) -> tuple[Decimal, Decimal] | None:
    """일 손실의 기준 (시작 누적 실현, 시작 미실현) — 낼 수 없으면 ``None``(설계 §4.2).

    기준은 **직전 거래일의 마지막 봉** 하나다: 누적 실현과 미실현을 **같은 봉**에서
    가져온다. 둘을 다른 봉에서 가져오면 그 차이가 그대로 그날의 손실로 읽히므로, 그 봉이
    이 구간에 있는데 표지를 못 읽었으면 기준은 **없다**(``UNKNOWN``) — 사실의 ``U₀`` 로
    떨어지면 그 봉의 키에서 «원장 밖 청산» 이 닫은 금액이 상쇄 없이 오늘의 손실로
    들어온다(#1331).

    그 봉이 구간 밖인 날(구간이 시작하는 날)만 누적 0 과 사실의 ``U₀`` 로 센다 — 그
    ``U₀`` 는 그 봉 **직후**의 재고로 재므로(A3) 초기화 전에 닫힌 lot 은 들어 있지 않고,
    정말 이월한 lot 의 밤새 움직임은 온전히 들어 있다.
    """
    # SAFETY: 그 봉이 구간 안인데 표지를 못 읽었으면 기준은 UNKNOWN 이다 — 사실의 ``U₀`` 로 떨어지면 그 봉의 키에서 «원장 밖 청산» 이 닫은 금액이 상쇄 없이 오늘의 손실로 들어온다(#1331)
    if unrealized_at_day_start is None:
        # SAFETY: A3 가 직전 거래일의 재고를 재지 못했다(그 날 봉이 없다) — 더 앞의 봉으로 세면 빠진 날의 손익이 오늘의 일 손실로 들어온다
        return None
    before = [bar for bar in bars if bar.trading_date < day]
    if not before:
        return _ZERO, unrealized_at_day_start
    start = before[-1].unrealized
    # SAFETY: 기준 봉의 표지를 못 읽으면 기준이 없다 — U₀ 로 떨어지면 그 키에서 닫힌 lot 의 금액만큼 오늘의 손실이 작아진다
    return None if start is None else (before[-1].cumulative_realized, start)


def _daily_loss_max(
    bars: Sequence[BarPoint],
    day: date,
    unrealized_at_day_start: Decimal | None,
    acks: Sequence[tuple[tuple[date, time], Decimal]] = (),
) -> Decimal | None:
    """그날 닫힌 봉마다 −(그날 실현 + U − U₀) 의 최대값(설계 §4.2).

    기준은 :func:`_daily_loss_basis` 가 낸 한 쌍이고, 그날의 손실은 «그 기준 봉부터 지금
    봉까지 줄어든 (누적 + 미실현)» 이다.

    승인(``PAST_DAY_ACK``)은 그 날 **어느 봉인지 모르는** 손익이라 키가 그 날의 끝이다 —
    기준 봉은 그 금액을 품지 못하므로 그 봉의 키부터 오늘 0 시 사이의 승인 금액을 여기서
    더한다. 그 봉이 없거나 며칠 앞이어도 같다.

    «원장 밖 청산» 금액은 **여기서 더하지 않는다**. 그 금액은 그 키 **뒤**의 첫 봉부터
    누적에 들고 그 lot 의 미실현은 그 키의 봉까지 남으므로, 기준 봉이 그 키의 봉이면
    둘이 맞물려 다음 날에 남는 것은 실제 차이(금액 − 그 키의 미실현)뿐이다. 시작 누적에
    금액까지 넣으면 그 미실현만큼 다음 날의 일 손실이 **작게** 나온다(#1331).
    """
    # SAFETY: «원장 밖 청산» 금액을 시작 누적에 더하면 그 키의 미실현만큼 다음 날의 일 손실이 작게 나온다(#1331)
    basis = _daily_loss_basis(bars, day, unrealized_at_day_start)
    if basis is None:
        return None
    opening, start = basis
    before = [bar for bar in bars if bar.trading_date < day]
    # SAFETY: 지난 날에 끝난 승인 손익이 시작 누적에 빠지면 다른 날의 손실로 오늘을 거부한다
    since = _bar_key(before[-1]) if before else (date.min, time.min)
    opening += sum(
        (value for key, value in acks if since <= key and key[0] < day), _ZERO
    )
    worst: Decimal | None = None
    for bar in bars:
        if bar.trading_date != day or bar.unrealized is None:
            continue
        value = -((bar.cumulative_realized - opening) + bar.unrealized - start)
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
    record_losses: Iterable[ClosedTrade],
    limits: account_risk_config.AccountLimits,
    epoch_start: date,
    evaluated_day: date,
) -> int:
    """판정일의 연속 손실 수 — 잠긴 날의 다음 거래일에 0 이다(설계 §4.3 · 지시 §4-4).

    순서를 모르는 자리가 둘이다: 같은 봉에서 닫힌 거래끼리(체결 행에 시각이 없다)와,
    기록이 적은 손실(«원장 밖 청산» 의 음수 금액 · 음수 승인 — 도구가 쓴 키는 쓴 시각까지
    잰 자리일 뿐, 평탄화가 일어난 시각이 아니다). 그래서 날을 넘겨 이어 가는 것은 하나의
    수가 아니라 **넘길 수 있는 수들의 집합**이다: 어떤 순서는 그 날을 잠그고(다음 거래일은
    0 에서 다시 센다) 어떤 순서는 잠그지 않고 수를 넘긴다. 하나로 줄이면 «오늘 잠긴다» 가
    그 수를 지워, 잠긴 날의 다음 날이 조용히 통과한다(#1331). 집합은 한도보다 작은 수만
    담으므로 원소가 한도 개를 넘지 않는다.
    """
    # SAFETY: 넘길 수 있는 수를 하나로 줄이면 «오늘 잠긴다» 가 그 수를 지워 잠긴 날의 다음 날이 조용히 통과한다(#1331)
    kept = sorted(
        (
            trade
            for trade in trades
            if epoch_start <= trade.trading_date <= evaluated_day
        ),
        key=lambda trade: (trade.trading_date, trade.bar_time),
    )
    keys: dict[date, list[time]] = {}
    for loss in record_losses:
        if not epoch_start <= loss.trading_date <= evaluated_day:
            continue
        keys.setdefault(loss.trading_date, []).append(loss.bar_time)
    counts = frozenset({0})
    days = sorted({*(t.trading_date for t in kept), *keys})
    for day in days:
        groups = [
            _bar_group(bar_trades)
            for _, bar_trades in groupby(
                (t for t in kept if t.trading_date == day),
                key=lambda trade: trade.bar_time,
            )
        ]
        bar_times = sorted({t.bar_time for t in kept if t.trading_date == day})
        windows = [sum(1 for at in bar_times if at <= key) for key in keys.get(day, ())]
        lock, counts = _day_streak(counts, groups, windows, limits)
        # SAFETY: 지난 날의 잠김은 오늘을 거부하지 않는다 — 그 날은 0 을 함께 넘기고 오늘은 자기 순서로 다시 센다
        if lock is not None and day == evaluated_day:
            return lock
    return max(counts)


def _bar_group(trades: Iterable[ClosedTrade]) -> tuple[int, int]:
    """한 봉의 (손실 수, 손실 아닌 수)."""
    losses = non_losses = 0
    for trade in trades:
        if trade.pnl_after_costs < _ZERO:
            losses += 1
        else:
            non_losses += 1
    return losses, non_losses


def _day_streak(
    carried: frozenset[int],
    groups: Sequence[tuple[int, int]],
    windows: Sequence[int],
    limits: account_risk_config.AccountLimits,
) -> tuple[int | None, frozenset[int]]:
    """그 날의 (잠근 수 | ``None``, 다음 거래일로 넘기는 수들) — 모든 순서를 훑는다.

    *carried* 는 들어오는 수들, *groups* 는 봉마다의 (손실 수, 손실 아닌 수), *windows*
    는 기록 손실마다 «놓일 수 있는 마지막 자리» 다 — 그 키보다 늦지 않은 봉의 수(승인은
    그 날 전체라 봉 수 그대로). 들어오는 수마다 사실과 어긋나지 않는 **모든 순서**를 보고,
    한 번이라도 한도에 닿으면 잠그고(닿을 수 있는 가장 큰 수를 적는다) 잠그지 않는
    순서의 끝 수는 **모두** 넘긴다. 잠글 수 있는 순서가 있으면 0 도 함께 넘긴다 — 잠긴
    날의 다음 거래일은 0 에서 다시 세기 때문이다(설계 §4.3).

    손실끼리는 구분이 없으므로 기록 손실은 **자리마다 몇 개를 놓는지**만 고르면 되고, 그
    벡터가 실제 배치로 풀리는 조건은 «자리 *g* 까지 놓은 수가 창이 *g* 에서 끝나는 손실
    수보다 적지 않다» 하나다(창이 짧은 것부터 쓰면 되므로 충분하고, 그 손실은 *g* 뒤에
    놓을 수 없으므로 필요하다). 그래서 (놓은 수, 지금 수)를 상태로 자리 순서대로 훑으면
    **가능한 모든 배치**를 정확히 세고(상태 수 ≤ 손실 수 × 한도), 걸음이 상태만의
    함수이므로 그 가운데 가장 나쁜 결과가 최대값이다.
    """
    total = len(windows)
    due = [sum(1 for last in windows if last <= g) for g in range(len(groups) + 1)]
    lock: int | None = None
    states = {(0, count) for count in carried}
    for position in range(len(groups) + 1):
        moved: set[tuple[int, int]] = set()
        for placed, count in states:
            for add in range(total - placed + 1):
                # SAFETY: 창이 이 자리에서 끝나는 손실을 넘기면 키 뒤의 자리를 허용한 것이 된다
                if placed + add < due[position]:
                    continue
                run = count + add
                if run >= limits.consecutive_loss_limit:
                    lock = run if lock is None else max(lock, run)
                    continue
                if position == len(groups):
                    moved.add((placed + add, run))
                    continue
                losses, non_losses = groups[position]
                hit, ends = _bar_outcomes(
                    run, losses, non_losses, limits.consecutive_loss_limit
                )
                if hit is not None:
                    lock = hit if lock is None else max(lock, hit)
                moved.update((placed + add, end) for end in ends)
        states = moved
    outgoing = {count for placed, count in states if placed == total}
    if lock is not None:
        outgoing.add(0)
    return lock, frozenset(outgoing)


def _bar_outcomes(
    count: int, losses: int, non_losses: int, limit: int
) -> tuple[int | None, frozenset[int]]:
    """한 봉의 (잠근 수 | ``None``, 잠기지 않고 끝나는 수들) — 봉 안의 순서는 모른다.

    닿을 수 있는 가장 큰 수는 손실을 먼저 몰아 넣은 *count* + *losses* 이므로 그 값이
    한도에 닿으면 잠근다. 잠그는 순서가 있어도 **잠그지 않는 순서를 버리지 않는다** —
    이익을 먼저 둔 순서는 잠그지 않고 그 뒤의 손실을 다음 날로 넘기므로, 잠금만 남기면
    그 수가 사라진다(#1331). 끝 수는 (남은 손실, 남은 이익, 지금 수)를 훑어 모두 센다.
    """
    # SAFETY: 잠그는 순서가 있어도 잠그지 않는 순서를 버리지 않는다 — 잠금만 남기면 이익을 먼저 둔 순서가 넘기는 그 수가 사라진다(#1331)
    lock = count + losses if count + losses >= limit else None
    ends: set[int] = set()
    frontier = {(losses, non_losses, count)}
    while frontier:
        following: set[tuple[int, int, int]] = set()
        for left, wins, run in frontier:
            if not left and not wins:
                ends.add(run)
            if left and run + 1 < limit:
                following.add((left - 1, wins, run + 1))
            if wins:
                # SAFETY: 이익은 수를 0 으로 되돌린다(설계 §4.3) — 그 뒤의 손실만 다음 날로 넘어간다
                following.add((left, wins - 1, 0))
        frontier = following
    return lock, frozenset(ends)


def _shifted_deadline(deadline: time, shift_s: int, day: date) -> time | None:
    """민 청산 마감 시각 — 판정일을 벗어나면 ``None`` 이고 잴 수 없다."""
    shifted = datetime.combine(day, deadline) + timedelta(seconds=shift_s)
    return shifted.time() if shifted.date() == day else None


def _deadline_text(deadline: time | None) -> str:
    return "잴 수 없다" if deadline is None else f"{deadline:%H:%M}"


def _holding_trading_days(entry: date, day: date, holidays: frozenset[date]) -> int:
    count = sum(
        1
        for offset in range((day - entry).days + 1)
        if session_day.is_trading_day(entry + timedelta(days=offset), holidays)
    )
    # SAFETY: 진입 거래일을 1 로 센다(설계 §4.2) — 0 이 나오면 갓 산 lot 이 «나이 없음» 으로 읽힌다
    return max(count, 1)


def off_ledger_closed(
    records: Iterable[OperatorRecord],
    *,
    as_of: tuple[date, time],
) -> dict[tuple[str, date], int]:
    """«원장 밖 청산» 기록들이 이름 붙인 (종목, 진입 거래일) → 수량(지시 §4-6).

    *as_of* ``(거래일, 시각)`` 보다 **뒤**의 청산은 아직 일어나지 않았다 — 그 순간의
    재고는 그 lot 을 들고 있다. 창을 함수가 받는 것은 부르는 쪽이 잊을 수 없게 하기
    위해서다(#1331 HIGH 는 날짜만 보던 적용에서 났다).

    사실을 모으는 쪽도 **이 함수로** 같은 짝을 짓는다(A3 의 ``_off_ledger``) — 규칙이
    두 벌이면 한쪽이 닫은 lot 을 다른 쪽이 들고 있다고 말한다. 그쪽은 자기 측정
    재고에만 적용하고 :attr:`AccountFacts.open_lots` 는 원장 그대로 넘긴다.
    """
    # SAFETY: 창을 함수가 받아 부르는 쪽이 잊을 수 없게 한다 — #1331 HIGH 는 날짜만 보던 적용에서 났고, 규칙이 두 벌이면 한쪽이 닫은 lot 을 다른 쪽이 들고 있다고 말한다
    closed: dict[tuple[str, date], int] = {}
    for record in records:
        if not isinstance(record, OffLedgerClose) or _close_key(record) > as_of:
            continue
        for entry_day, quantity in record.lots:
            # SAFETY: 기록보다 뒤에 진입한 lot 은 그 평탄화가 닫은 것일 수 없다 — 받으면 그 lot 의 보유 기한이 사라진다(#1327)
            if quantity <= 0 or entry_day > record.trading_date:
                continue
            key = (record.instrument, entry_day)
            closed[key] = closed.get(key, 0) + quantity
    return closed


def still_open_lots(
    lots: Sequence[OpenLot], closed: dict[tuple[str, date], int]
) -> list[OpenLot]:
    """수량까지 다 이름 붙은 lot 만 닫는다 — 부분만 덮인 lot 은 열린 채 남는다(#1327)."""
    remaining = dict(closed)
    out: list[OpenLot] = []
    for lot in sorted(
        lots, key=lambda item: (item.instrument, item.entry_trading_date, item.quantity)
    ):
        key = (lot.instrument, lot.entry_trading_date)
        available = remaining.get(key, 0)
        if available >= lot.quantity:
            remaining[key] = available - lot.quantity
            continue
        # SAFETY: 남은 수량을 다음 lot 에 넘기면 운영자가 이름 붙이지 않은 lot 이 닫힌다
        remaining[key] = 0
        out.append(lot)
    return out


def _holding(
    limits: account_risk_config.AccountLimits,
    facts: AccountFacts,
    records: Iterable[OperatorRecord],
    deadline: time | None,
) -> tuple[int | None, tuple[Reason, ...]]:
    """가장 오래된 미결 lot 의 보유 거래일과, 보유 기한 · 청산 마감 사유(설계 §4.5)."""
    open_lots = still_open_lots(
        facts.open_lots,
        off_ledger_closed(records, as_of=(facts.evaluated_day, facts.evaluated_at)),
    )
    if not open_lots:
        return None, ()

    ages = [
        _holding_trading_days(
            lot.entry_trading_date, facts.evaluated_day, facts.holidays
        )
        for lot in open_lots
        if lot.entry_trading_date <= facts.evaluated_day
    ]
    oldest = max(ages) if ages else None
    # SAFETY: 마감 시각을 잴 수 없으면 이미 넘긴 것으로 본다 — 모르는 쪽으로 열어 주지 않는다
    past_deadline = (
        facts.day_closed or deadline is None or facts.evaluated_at >= deadline
    )
    overnight = [
        lot for lot in open_lots if lot.entry_trading_date < facts.evaluated_day
    ]
    reasons: list[Reason] = []
    if oldest is not None and (
        oldest > limits.max_holding_trading_days
        or (oldest == limits.max_holding_trading_days and past_deadline)
    ):
        reasons.append(
            Reason(
                code=HOLDING_LIMIT_EXCEEDED,
                measured=oldest,
                limit=limits.max_holding_trading_days,
                detail=f"청산 마감 {_deadline_text(deadline)}",
            )
        )
    if limits.flat_by_deadline_daily and (past_deadline or overnight):
        # SAFETY: 전 거래일 이전에 진입한 lot 은 그 날의 마감을 이미 넘겼다 — 오늘 마감을 기다리면 하루를 더 든다
        reasons.append(
            Reason(
                code=LIQUIDATION_DEADLINE_EXCEEDED,
                measured=len(open_lots),
                limit=0,
                detail=(
                    f"청산 마감 {_deadline_text(deadline)}"
                    if past_deadline
                    else f"전 거래일 진입 lot {len(overnight)} 개"
                ),
            )
        )
    return oldest, tuple(reasons)


def _input_faults(
    facts: AccountFacts,
    bars: Sequence[BarPoint],
    ambiguous: frozenset[tuple[date, str]],
    deadline: time | None,
) -> tuple[Reason, ...]:
    """사실 자체가 판정을 못 내게 하는 것들 — 예외가 아니라 UNKNOWN 사유로 낸다."""
    reasons: list[Reason] = []
    seen: set[tuple[date, time]] = set()
    duplicates = 0
    for bar in bars:
        key = _bar_key(bar)
        if key in seen:
            duplicates += 1
        seen.add(key)
    if duplicates:
        reasons.append(
            Reason(
                code=DUPLICATE_BAR_KEY,
                measured=duplicates,
                detail="같은 거래일 · 시각의 봉이 둘 이상이다",
            )
        )
    future_lots = sum(
        1 for lot in facts.open_lots if lot.entry_trading_date > facts.evaluated_day
    )
    if future_lots:
        # SAFETY: 판정일 뒤에 진입한 lot 을 조용히 버리면 지난 날을 다시 판정할 때 보유가 없는 것처럼 읽힌다
        reasons.append(
            Reason(
                code=OPEN_LOT_AFTER_EVALUATED_DAY,
                measured=future_lots,
                detail="판정일 뒤에 진입한 미결 lot 이 있다",
            )
        )
    if deadline is None:
        reasons.append(
            Reason(
                code=LIQUIDATION_DEADLINE_UNMEASURABLE,
                detail=f"청산 마감을 {facts.deadline_shift_s} 초 밀면 판정일을 벗어난다",
            )
        )
    traded_today = sum(
        1 for trade in facts.closed_trades if trade.trading_date == facts.evaluated_day
    )
    if traded_today and not any(
        bar.trading_date == facts.evaluated_day for bar in bars
    ):
        reasons.append(
            Reason(
                code=DAILY_LOSS_BARS_ABSENT,
                measured=traded_today,
                detail="판정일에 닫힌 거래가 있는데 그 날의 봉이 없다",
            )
        )
    reasons.extend(
        Reason(code=AMBIGUOUS_PAST_DAY_ACK, detail=f"{day} {flag_reason}")
        for day, flag_reason in sorted(ambiguous)
    )
    return tuple(reasons)


def _incompleteness(
    facts: AccountFacts,
    bars: Sequence[BarPoint],
    acked: dict[tuple[date, str], Decimal],
    derived: Sequence[Incompleteness] = (),
) -> tuple[tuple[Reason, ...], tuple[MeasurementGap, ...], tuple[date, ...]]:
    """불완전 사유 · 측정 공백 · 운영자가 확인한 지난 날(설계 §4.2 · 지시 §4-1).

    *derived* 는 사실이 아니라 **기록에서** 나온 사유다 — 승인이 지울 수 있어야 하므로
    사실의 표지와 같은 길을 지난다.
    """
    reasons: list[Reason] = []
    acknowledged: set[date] = set()
    for flag in (*facts.incompleteness, *derived):
        # SAFETY: 살아 있는 잎의 미해결은 이 길로 사라지지 않는다 — ACKNOWLEDGEABLE_REASONS 셋뿐이다
        if (flag.trading_date, flag.reason) in acked:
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
    basis_absent = (
        _daily_loss_basis(bars, facts.evaluated_day, facts.unrealized_at_day_start)
        is None
    )
    if basis_absent and any(bar.trading_date == facts.evaluated_day for bar in bars):
        reasons.append(
            Reason(
                code=DAILY_LOSS_BASIS_ABSENT,
                detail="직전 거래일 마지막 봉의 (누적 + 미실현) 을 낼 수 없다",
            )
        )
    return (
        tuple(reasons),
        tuple(sorted(set(gaps), key=lambda gap: (gap.trading_date, gap.detail))),
        tuple(sorted(acknowledged)),
    )
