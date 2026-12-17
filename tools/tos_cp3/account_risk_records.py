"""운영자 기록을 쓰는 명령과 읽는 쪽, 그리고 판정 하나를 내는 자리 — A4.

설계 ``docs/plans/2026-12-05-tos-account-risk-design.md`` §4.4 · §6, 작업 지시
``docs/plans/2026-12-05-tos-r2-3-briefs.md`` §4-5 · §4-6.

:func:`evaluate` 이 **하나의 합성 자리**다 — 설정 · 기록 · 사실 · 판정을 한 번에 꿰어
``(AccountFacts, AccountVerdict, RecordsRead)`` 를 낸다. 표면(A5)과 ``verdict`` 명령이
그것을 부르고, 값을 재서 쓰는 기록(``MDD_RELEASE`` · ``OFF_LEDGER_CLOSE --from-ledger``)도
같은 판정에서 수치를 가져온다 — 운영자가 손으로 옮겨 적는 수치는 없다.

기록은 **추가 전용 JSON Lines** 다 — 계좌 별칭마다 한 파일, 기록마다 한 줄,
``O_APPEND`` 로 한 번에 쓴다. 지난 줄은 다시 쓰지 않는다: 판정은 과거의 기록을
그대로 읽어야 하고(지시 §4-3 «기록된 값을 쓴다»), 두 명령이 겹쳐도 줄이 섞이지
않아야 한다. 계좌 번호는 적지 않는다 — 별칭과 그때의 수치뿐이다.

읽는 쪽은 **줄을 조용히 건너뛰지 않는다**. 읽지 못한 줄 · 모르는 종류 · 다른 계좌의
줄 · 스키마 불일치는 모두 :class:`Fault` 로 나오고, 호출자가 그것을
:data:`account_risk.OPERATOR_RECORD_UNREADABLE` 표지로 바꿔 그 계좌를 ``UNKNOWN``
으로 만든다(:attr:`RecordsRead.incompleteness`). 파일이 없는 것은 fault 가 아니다 —
기록이 없는 계좌다.

쓰기는 기본 dry-run 이고 ``--write`` 로만 덧붙인다(``ingest-bars`` 와 같은 규약).
전제가 깨지면 쓰지 않고 :class:`RecordRefused` 로 사유를 말한다.

Firewall: legacy side (``tools/``). ``tos`` / ``tos_runtime`` import 없음.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import (  # noqa: E402
    account_risk,
    account_risk_config,
    session_day,
    status_board,
)

__all__ = [
    "BrokerFlat",
    "Fault",
    "KINDS",
    "RECORDS_SUBDIR",
    "RecordRefused",
    "RecordsRead",
    "SCHEMA",
    "VERDICT_EXIT_CODES",
    "VERDICT_SCHEMA",
    "append",
    "broker_flat_state",
    "build_epoch_reset",
    "build_mdd_release",
    "build_off_ledger_close",
    "build_past_day_ack",
    "close_moment",
    "evaluate",
    "ledger_lots",
    "main",
    "read",
    "records_path",
    "refuse_if_unreadable",
    "release_inputs",
    "to_line",
    "verdict_document",
    "write_record",
]

SCHEMA: Final = "tos-account-risk-records/1"

#: ``verdict`` 가 ``--json`` 으로 내는 문서의 스키마.
VERDICT_SCHEMA: Final = "tos-account-risk-verdict/1"

#: 상태마다의 종료 코드 — ``status`` 의 «막힘 → 1» 규약과 같은 방향이다
#: (``tools/tos_cp3/status_board.py`` 의 ``run``: ``1 if blocked else 0``).
#: 거부는 2 다(:func:`main`).
VERDICT_EXIT_CODES: Mapping[str, int] = {
    account_risk.OPEN_ALLOWED: 0,
    account_risk.NOT_CONFIGURED: 0,
    account_risk.NEW_RISK_DENIED: 1,
    account_risk.UNKNOWN: 1,
}

#: 상태 루트(``config/tos_status_board.yaml::state_dir``) 아래의 자리. 호스트 경로를
#: 코드에 박지 않는다 — 루트는 상태판 설정이 말하고 ``--state-dir`` 가 덮는다.
RECORDS_SUBDIR: Final = "account-risk"
RECORD_FILE_SUFFIX: Final = ".jsonl"

PRIVATE_DIR_MODE: Final = 0o700
PRIVATE_FILE_MODE: Final = 0o600

KINDS: tuple[str, ...] = (
    account_risk.MddRelease.KIND,
    account_risk.OffLedgerClose.KIND,
    account_risk.EpochReset.KIND,
    account_risk.PastDayAck.KIND,
)

#: 명령줄의 종류 이름 — ``record <이름>`` 과 :func:`_record` 의 분기가 같은 글자를 쓴다.
MDD_RELEASE_OPTION: Final = "mdd-release"
OFF_LEDGER_CLOSE_OPTION: Final = "off-ledger-close"
EPOCH_RESET_OPTION: Final = "epoch-reset"
PAST_DAY_ACK_OPTION: Final = "past-day-ack"

#: 별칭이 파일 이름이다 — 경로가 될 수 있는 글자를 받지 않는다.
_ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

_COMMON_KEYS: frozenset[str] = frozenset(
    {"schema", "kind", "account_alias", "trading_date", "reason", "written_at"}
)
_EXTRA_KEYS: Mapping[str, frozenset[str]] = {
    account_risk.MddRelease.KIND: frozenset(
        {
            "cumulative_realized_krw",
            "unrealized_krw",
            "previous_peak_krw",
            "reseed_peak_krw",
            "bar_time",
        }
    ),
    account_risk.OffLedgerClose.KIND: frozenset(
        {"instrument", "bar_time", "lots", "reconciled", "realized_krw"}
    ),
    account_risk.EpochReset.KIND: frozenset(),
    account_risk.PastDayAck.KIND: frozenset({"flag_reason", "realized_krw"}),
}

_LOT_KEYS: frozenset[str] = frozenset({"entry_trading_date", "quantity"})

_ZERO = Decimal(0)

#: ``PAST_DAY_ACK`` 을 쓸 때 늘 함께 적는 말 — 하루에 사유가 둘이면 값이 **더해진다**.
#: 한 사유에 붙은 승인 하나는 그 날의 **같은 사유 표지를 모두** 지운다(사실이 낸 것과
#: 기록에서 나온 것 모두) — 그래서 금액은 그 날 모르는 손익의 **합계**여야 한다.
MULTI_ACK_NOTE: Final = (
    "같은 날의 다른 사유에 붙은 승인은 각각 그 값을 더한다"
    "(같은 날 · 같은 사유에 둘이면 그 계좌는 UNKNOWN 이다)."
    " 사유 하나의 승인은 그 날 그 사유의 표지를 모두 지우므로"
    " — 사실이 낸 것과 «원장 밖 청산» 의 금액 없음이 같은 날에 겹치면 한 번에 —"
    " 금액은 그 날 모르는 손익의 **합계**를 적는다"
)


class RecordRefused(RuntimeError):
    """쓰기의 전제가 깨졌다 — 쓰지 않고 사유를 말한다."""


@dataclass(frozen=True)
class Fault:
    """읽지 못한 줄 하나. ``line_no`` 0 은 파일 자체를 열지 못한 것이다."""

    path: str
    line_no: int
    detail: str

    @property
    def text(self) -> str:
        return f"{self.path}:{self.line_no} {self.detail}"


@dataclass(frozen=True)
class RecordsRead:
    """한 계좌의 기록 — 읽은 것과, 읽지 못한 것."""

    path: str
    records: tuple[account_risk.OperatorRecord, ...] = ()
    faults: tuple[Fault, ...] = ()

    @property
    def incompleteness(self) -> tuple[account_risk.Incompleteness, ...]:
        """읽지 못한 줄마다 불완전 표지 하나 — 호출자가 ``AccountFacts`` 에 싣는다."""
        # SAFETY: 못 읽은 줄을 건너뛰면 해제 · 승인을 못 본 판정이 «한도 안» 으로 읽힌다
        return tuple(
            account_risk.Incompleteness(
                reason=account_risk.OPERATOR_RECORD_UNREADABLE, detail=fault.text
            )
            for fault in self.faults
        )


@dataclass(frozen=True)
class BrokerFlat:
    """그 종목의 마지막 종료 점검이 말하는 것(지시 §4-6). ``flat`` 이 아니면 거부한다.

    ``trading_day`` 는 **그 평탄을 증명한 세션의 거래일**이다. 기록은 그 날까지만
    증명된다 — 그 뒤에 진입한 lot 을 닫으면 그 lot 의 보유 기한이 사라진다.
    """

    flat: bool
    detail: str
    trading_day: date | None = None


def records_path(alias: str, *, state_dir: Path) -> Path:
    """계좌 별칭 하나의 기록 파일."""
    if not _ALIAS_RE.match(alias):
        raise RecordRefused(
            f"계좌 별칭 {alias!r} 가 [a-z0-9-] 모양이 아니다 — 별칭이 파일 이름이다"
        )
    return state_dir / RECORDS_SUBDIR / f"{alias}{RECORD_FILE_SUFFIX}"


def read(alias: str, *, state_dir: Path) -> RecordsRead:
    """그 계좌의 기록을 줄마다 읽는다. 파일이 없으면 기록이 없는 것이다(fault 아님)."""
    path = records_path(alias, state_dir=state_dir)
    try:
        is_link = path.is_symlink()
    except OSError as exc:
        return RecordsRead(
            path=str(path),
            faults=(Fault(str(path), 0, f"읽지 못했다: {exc.strerror}"),),
        )
    if is_link:
        # SAFETY: 쓰기는 O_NOFOLLOW 라 심링크를 따라가지 않는다 — 읽기만 따라가면 다른 파일의 기록을 이 계좌의 것으로 읽는다
        return RecordsRead(
            path=str(path),
            faults=(Fault(str(path), 0, "심링크다 — 기록 파일이 아니다"),),
        )
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return RecordsRead(path=str(path))
    # SAFETY: 열지 못한 파일을 «기록 없음» 으로 읽으면 MDD 잠금이 조용히 풀린다
    except (OSError, UnicodeDecodeError) as exc:
        return RecordsRead(
            path=str(path),
            faults=(Fault(str(path), 0, f"파일을 읽지 못했다 — {exc}"),),
        )
    records: list[account_risk.OperatorRecord] = []
    faults: list[Fault] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            faults.append(Fault(str(path), line_no, "빈 줄이다"))
            continue
        try:
            records.append(_parse_line(line, alias=alias))
        except RecordRefused as exc:
            faults.append(Fault(str(path), line_no, str(exc)))
    return RecordsRead(path=str(path), records=tuple(records), faults=tuple(faults))


def evaluate(
    alias: str,
    *,
    evaluated_at: datetime,
    state_dir: Path,
    config_dir: Path = account_risk_config.DEFAULT_TENANT_CONFIG_DIR,
    bars_dir: Path | None = None,
    cfg: status_board.BoardConfig | None = None,
    config_path: Path | None = None,
    day_closed: bool = False,
    execution_config: Path | None = None,
) -> tuple[account_risk.AccountFacts, account_risk.AccountVerdict, RecordsRead]:
    """계좌 하나의 판정을 **한 명령으로** 다시 낸다 — 설정 · 기록 · 사실 · 판정의 합성.

    순서는 설정 읽기 · 그 계좌 풀기(A1) → 운영자 기록 읽기(:func:`read`) → 그 기록을
    넘겨 사실 수집(A3 의 ``collect_account``, 설정은 그쪽이 같은 로더로 다시 읽는다) →
    :func:`account_risk.verdict`. **읽지 못한 줄은 불완전 표지로 사실에 실린다** —
    건너뛰면 해제 · 승인을 못 본 판정이 «한도 안» 으로 읽힌다.

    자료의 어떤 문제에도 예외를 올리지 않는다 — 읽지 못한 설정 · 못 읽은 잎 · 없는 봉
    뿌리는 모두 ``UNKNOWN`` 과 사유다(A1 의 ``ConfigLoad.unreadable`` · A3 의
    ``COLLECT_FAILED``). :class:`RecordRefused` 는 자료가 아닌 **부름의 잘못**(별칭이
    파일 이름 모양이 아니다)일 때만 나온다.

    A3 는 이 모듈을 import 하지 않는다(사실 수집은 운영자 기록 IO 와 무관하다). 그래서
    합성은 여기 한 방향으로만 서고, 수입은 부를 때 늦게 한다 — 기록을 읽기만 하는 쪽이
    일지 · 상태판 리더 전부를 끌지 않는다(:func:`broker_flat_state` 와 같은 규약).
    """
    from tools.tos_cp3 import account_risk_facts

    found = read(alias, state_dir=state_dir)
    optional: dict[str, Any] = {}
    if execution_config is not None:
        optional["execution_config"] = execution_config
    facts = account_risk_facts.collect_account(
        alias,
        evaluated_at=evaluated_at,
        state_dir=state_dir,
        config_dir=config_dir,
        bars_dir=bars_dir,
        cfg=cfg,
        config_path=config_path,
        records=found.records,
        day_closed=day_closed,
        **optional,
    )
    # SAFETY: 못 읽은 줄을 사유로 싣지 않으면 해제 · 승인을 못 본 판정이 «한도 안» 으로 읽힌다
    if found.faults:
        facts = replace(
            facts, incompleteness=(*facts.incompleteness, *found.incompleteness)
        )
    return facts, account_risk.verdict(facts), found


def verdict_document(
    verdict: account_risk.AccountVerdict,
    facts: account_risk.AccountFacts,
    found: RecordsRead,
) -> dict[str, Any]:
    """판정 하나를 JSON 문서로. 계좌 번호는 담지 않는다 — 별칭과 수치뿐이다."""
    numbers = verdict.numbers
    return {
        "schema": VERDICT_SCHEMA,
        "account_alias": verdict.alias,
        "state": verdict.state,
        "evaluated_day": verdict.evaluated_day.isoformat(),
        "evaluated_at": facts.evaluated_at.strftime("%H:%M"),
        "day_closed": facts.day_closed,
        "pnl_basis": verdict.pnl_basis,
        "exit_allowed": verdict.exit_allowed,
        "limit_reasons": [_reason_json(r) for r in verdict.limit_reasons],
        "incompleteness_reasons": [
            _reason_json(r) for r in verdict.incompleteness_reasons
        ],
        "numbers": {
            "daily_loss_path_max_krw": _amount_json(numbers.daily_loss_path_max),
            "drawdown_path_max_krw": _amount_json(numbers.drawdown_path_max),
            "peak_krw": _amount_json(numbers.peak),
            "consecutive_losses": numbers.consecutive_losses,
            "oldest_open_lot_holding_days": numbers.oldest_open_lot_holding_days,
            "mdd_release_count": numbers.mdd_release_count,
            "peak_reseed_drift_krw": _amount_json(numbers.peak_reseed_drift),
            "acknowledged_past_days": [
                day.isoformat() for day in numbers.acknowledged_past_days
            ],
        },
        "measurement_gaps": [
            {"trading_date": gap.trading_date.isoformat(), "detail": gap.detail}
            for gap in numbers.measurement_gaps
        ],
        "records": {
            "path": found.path,
            "count": len(found.records),
            "faults": [_fault_json(fault) for fault in found.faults],
        },
    }


def _reason_json(reason: account_risk.Reason) -> dict[str, Any]:
    return {
        "code": reason.code,
        "measured": _amount_json(reason.measured),
        "limit": _amount_json(reason.limit),
        "detail": reason.detail,
    }


def _amount_json(value: Decimal | int | None) -> str | int | None:
    """금액은 글자, 셈은 수, 없는 값은 ``null`` — 기록 줄과 같은 표현이다."""
    return str(value) if isinstance(value, Decimal) else value


def _fault_json(fault: Fault) -> dict[str, Any]:
    return {"path": fault.path, "line": fault.line_no, "detail": fault.detail}


def to_line(record: account_risk.OperatorRecord) -> str:
    """기록 하나를 줄 하나로. 키 순서를 고정한다 — 줄을 손으로 읽는 날이 온다."""
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "kind": record.KIND,
        "account_alias": record.account_alias,
        "trading_date": record.trading_date.isoformat(),
        "reason": record.reason,
        "written_at": record.written_at,
    }
    if isinstance(record, account_risk.MddRelease):
        payload["cumulative_realized_krw"] = str(record.cumulative_realized_krw)
        payload["unrealized_krw"] = str(record.unrealized_krw)
        payload["previous_peak_krw"] = str(record.previous_peak_krw)
        payload["reseed_peak_krw"] = str(record.reseed_peak_krw)
        payload["bar_time"] = (
            None if record.bar_time is None else record.bar_time.strftime("%H:%M")
        )
    elif isinstance(record, account_risk.OffLedgerClose):
        payload["instrument"] = record.instrument
        payload["bar_time"] = record.bar_time.strftime("%H:%M")
        payload["lots"] = [
            {"entry_trading_date": day.isoformat(), "quantity": quantity}
            for day, quantity in record.lots
        ]
        payload["reconciled"] = record.reconciled
        payload["realized_krw"] = (
            None if record.realized_krw is None else str(record.realized_krw)
        )
    elif isinstance(record, account_risk.PastDayAck):
        payload["flag_reason"] = record.flag_reason
        payload["realized_krw"] = str(record.realized_krw)
    return json.dumps(payload, ensure_ascii=False, sort_keys=False)


def append(record: account_risk.OperatorRecord, *, path: Path) -> None:
    """줄 하나를 ``O_APPEND`` 로 **한 번의 write** 로 덧붙인다."""
    line = (to_line(record) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    # SAFETY: 읽고-쓰기로 만들면 겹친 두 명령이 서로의 줄을 지운다 — O_APPEND 의 한 번 write 는 줄을 쪼개지 않는다
    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
        PRIVATE_FILE_MODE,
    )
    try:
        written = os.write(fd, line)
    finally:
        os.close(fd)
    if written != len(line):
        raise RecordRefused(f"{path}: {len(line)} 바이트 중 {written} 만 썼다")


def write_record(
    record: account_risk.OperatorRecord, *, path: Path, write: bool
) -> str:
    """기본은 dry-run — ``write`` 가 참일 때만 덧붙인다."""
    line = to_line(record)
    if not write:
        return f"dry-run — {path} 에 아래 한 줄을 덧붙인다(--write 로 쓴다):\n{line}\n"
    append(record, path=path)
    return f"{path} 에 덧붙였다:\n{line}\n"


def build_mdd_release(
    *,
    limits: account_risk_config.AccountLimits,
    trading_date: date,
    reason: str,
    cumulative_realized_krw: Decimal | None,
    unrealized_krw: Decimal | None,
    previous_peak_krw: Decimal | None,
    bar_time: time | None,
    drawdown_krw: Decimal | None = None,
    now: datetime | None = None,
) -> account_risk.MddRelease:
    """운영자 MDD 해제 — 그때의 수치와 다시 잡은 고점을 스스로 적는다(지시 §4-3).

    고점은 **그 시점의 누적 실현 + min(미실현, 0)** 으로 다시 잡는다(설계 §4.4).
    지금 잠겨 있지 않은 계좌는 풀 것이 없으므로 거부한다 — 해제 한 번은 기준 자본의
    10% 를 다시 여는 행위다(설계 §4.4 마지막 문단).

    ``bar_time`` 은 **필수**다. A2 는 해제 뒤의 봉에서만 낙폭을 다시 세므로, 시각이
    없으면 그 날 첫 봉부터 다시 세어 곧바로 다시 걸린다. 그리고 ``(거래일, 봉 시각)``
    은 그 봉이 **닫힌 뒤**여야 한다 — 아직 열린 분이나 앞선 시각을 적으면 그 사이의
    낙폭이 해제에 가려진다.

    금액은 **원 아래를 끊지 않는다**: 봉 경로의 누적 실현은 비용 율을 뺀 값이라 원 단위가
    아니고, 여기서 끊으면 기록의 축이 그 경로와 갈린다(운영자가 타이프하는
    ``PAST_DAY_ACK`` 금액은 그대로 원 단위 정수다).

    *drawdown_krw* 는 잠금을 가를 낙폭이다. 명령은 :func:`account_risk.verdict` 가 낸
    **봉 경로 최대값**을 준다 — 그러지 않으면 한 번 잠긴 계좌가 준 시점 값이 회복되는
    것만으로 «풀 것이 없다» 가 되어 영구히 잠긴다(#1330). 값을 주지 않으면 준 시점
    값(``고점 − (누적 + 미실현)``)으로만 재므로, 시험이 손으로 센 값을 그대로 쓸 수 있다.
    """
    # SAFETY: 낙폭은 A2 의 봉 경로 최대값이어야 한다 — 준 시점 값만 보면 한 번 잠긴 계좌가 그 값이 회복되는 것만으로 «풀 것이 없다» 가 되어 영구히 잠긴다(#1330)
    # SAFETY: ``bar_time`` 은 필수이고 그 봉이 닫힌 뒤여야 한다 — 아직 열린 분이나 앞선 시각을 적으면 그 사이의 낙폭이 해제에 가려진다
    cumulative = _measured(cumulative_realized_krw, where="cumulative_realized_krw")
    unrealized = _measured(unrealized_krw, where="unrealized_krw")
    previous_peak = _measured(previous_peak_krw, where="previous_peak_krw")
    if bar_time is None:
        # SAFETY: 시각 없는 해제는 그 날 첫 봉부터 낙폭을 다시 세어 해제가 곧바로 무효가 된다
        raise RecordRefused(
            "--bar-time 이 없다 — 어느 봉의 값인지 없이는 해제할 수 없다"
        )
    moment = _closed_bar(trading_date, bar_time, now)
    point = previous_peak - (cumulative + unrealized)
    drawdown = point if drawdown_krw is None else drawdown_krw
    limit = limits.max_drawdown_limit_krw
    if drawdown < limit:
        # SAFETY: 잠기지 않은 계좌에 해제를 쓰면 고점이 내려가 다음 낙폭 한도가 조용히 넓어진다
        measured = (
            f"준 시점 {moment:%Y-%m-%d %H:%M} 의 값으로만 쟀다 — A2 의 봉 경로"
            " 최대값이 아니다"
            if drawdown_krw is None
            else f"판정의 봉 경로 최대값이다 (준 시점 값 {point} 원)"
        )
        raise RecordRefused(
            f"낙폭 {drawdown} 원이 한도 {limit} 원에 닿지 않았다 — 풀 것이 없다"
            f" ({measured})"
        )
    return account_risk.MddRelease(
        account_alias=limits.alias,
        trading_date=trading_date,
        reason=_reason(reason),
        written_at=_written_at(now),
        cumulative_realized_krw=cumulative,
        unrealized_krw=unrealized,
        previous_peak_krw=previous_peak,
        reseed_peak_krw=cumulative + min(unrealized, _ZERO),
        bar_time=bar_time,
    )


def release_inputs(
    facts: account_risk.AccountFacts,
    judged: account_risk.AccountVerdict,
    *,
    trading_date: date,
) -> tuple[account_risk.ReleaseAnchor, Decimal]:
    """``MDD_RELEASE`` 가 적을 값과 잠금을 가를 낙폭 — 쓰기 전에 세 가지를 가른다(#1330).

    1. **불완전한 사실 위에는 쓰지 않는다.** 낙폭을 못 믿을 계좌의 해제는 기준 자본의
       10% 를 모르고 다시 여는 것이다. 사유 코드를 메시지에 적어 무엇을 고칠지 말한다.
    2. **판정이 낙폭 한도에 닿아 있어야 한다** — 그 판정은 A2 의 **봉 경로 최대값**이다.
       준 시점 값만 보면 한 번 잠긴 계좌가 그 값이 회복되는 것만으로 «풀 것이 없다» 가
       되어 영구히 잠긴다.
    3. **마지막 닫힌 봉이 판정일의 봉이어야 한다.** 그 날 봉이 없으면(휴일 · 첫 봉이
       닫히기 전) 해제가 딛을 자리가 없다 — 지난 날의 봉에 걸면 그 뒤의 낙폭이 가려진다.
       장 마감 뒤에는 그 날 **마지막 닫힌 봉**이 그 자리다(그 뒤로 봉이 없다).
    """
    # SAFETY: 불완전한 사실 위의 해제는 기준 자본의 10% 를 모르고 다시 여는 것이고, 준 시점 값만 보면 한 번 잠긴 계좌가 그 값이 회복되는 것만으로 영구히 잠기며, 지난 날의 봉에 걸면 그 뒤의 낙폭이 가려진다
    gaps = sorted({reason.code for reason in judged.incompleteness_reasons})
    if gaps:
        # SAFETY: 못 잰 사실 위의 해제는 낙폭을 모르는 채 기준 자본의 10% 를 다시 연다
        raise RecordRefused(
            "계좌의 사실이 불완전하다 — 해제는 완전한 측정 위에서만 쓴다"
            f" ({' · '.join(gaps)}) — 먼저 그 사유를 고치거나 PAST_DAY_ACK 로 확인한다"
        )
    drawdown = judged.numbers.drawdown_path_max
    reached = any(
        reason.code == account_risk.MAX_DRAWDOWN_LIMIT
        for reason in judged.limit_reasons
    )
    if not reached or drawdown is None:
        raise RecordRefused(
            f"판정 {judged.state} 의 한도 사유에"
            f" {account_risk.MAX_DRAWDOWN_LIMIT} 가 없다 — 풀 것이 없다"
            f" (봉 경로 최대 낙폭 {_text(drawdown)} 원)"
        )
    anchor = account_risk.release_anchor(facts)
    if anchor is None:
        raise RecordRefused(
            "적을 봉이 없다 — 시작일 뒤의 닫힌 봉이 없거나 그 봉의 미실현을 낼 수 없다"
        )
    if anchor.trading_date != facts.evaluated_day:
        raise RecordRefused(
            f"판정일 {facts.evaluated_day} 에 닫힌 봉이 없다"
            f" (마지막 닫힌 봉은 {anchor.trading_date} {anchor.bar_time:%H:%M})"
            " — 휴일이거나 그 날 첫 봉이 아직 닫히지 않았다"
        )
    if anchor.trading_date != trading_date:
        raise RecordRefused(
            f"--date {trading_date} 가 마지막 닫힌 봉의 거래일"
            f" {anchor.trading_date} 와 다르다"
        )
    return anchor, drawdown


def close_moment(facts: account_risk.AccountFacts, trading_date: date) -> time:
    """«원장 밖 청산» 이 적을 순간 — 그 거래일의 **마지막 닫힌 봉**(#1331 HIGH).

    그 날 봉이 없으면 거부한다: 딛을 자리가 없고, 0 시로 두면 그 날 봉들의 미실현이
    통째로 사라져 잠금이 해제 없이 풀린다. 휴일 · 첫 봉이 닫히기 전 · 시작일 앞의
    날짜가 그 경우다.
    """
    # SAFETY: 그 날 봉이 없으면 거부한다 — 0 시로 두면 그 날 봉들의 미실현이 통째로 사라져 잠금이 해제 없이 풀린다
    at = account_risk.last_bar_time(facts, trading_date)
    if at is None:
        raise RecordRefused(
            f"{trading_date} 에 닫힌 봉이 없다 — 청산의 순간을 잴 자리가 없다"
            f" (판정일은 {facts.evaluated_day} 다 — 앞날의 날짜 · 휴일 · 그 날 첫 봉이"
            " 닫히기 전이 그 경우다)"
        )
    return at


def build_off_ledger_close(
    *,
    limits: account_risk_config.AccountLimits,
    trading_date: date,
    reason: str,
    instrument: str,
    bar_time: time,
    lots: Sequence[tuple[date, int]],
    realized_krw: Decimal | None = None,
    ledger: Sequence[tuple[date, int]] | None = None,
    broker_flat: BrokerFlat | None = None,
    today: date | None = None,
    now: datetime | None = None,
) -> account_risk.OffLedgerClose:
    """브로커가 평탄할 때만 받는 «원장 밖 청산»(지시 §4-6).

    ``REALIZED`` 계좌는 그 종목의 마지막 종료 점검이 ``flat`` 이어야 하고, 기록은
    **그 증명 세션의 거래일까지만** 닫을 수 있다: 모든 lot 의 진입 거래일 ≤ 증명일
    ≤ 오늘. 증명 뒤에 열린 lot 을 닫으면 그 lot 의 보유 기한 · 청산 마감이 사라진다.
    브로커가 없는 ``HYPOTHETICAL`` 계좌는 받되 ``reconciled=False`` 로 적어
    화면이 «대조 없음» 을 드러내게 하고, 거래일 · 진입일이 오늘 뒤인 것만 막는다.

    ``bar_time`` 은 그 청산의 **순간**이다 — 명령은 기록 거래일의 마지막 닫힌 봉을
    판정의 사실에서 재서 준다(:func:`account_risk.last_bar_time`). 그 봉은 쓰는 순간
    전에 닫혀 있어야 한다(:func:`_closed_bar`): 날짜만 가진 기록은 그 날 0 시부터 lot 을
    지워 그 날의 낙폭 · 일 손실 잠금을 ``MDD_RELEASE`` 없이 푼다(#1331 HIGH).

    *ledger* 를 주면 이름 붙인 lot 이 모두 **원장에 그 수량만큼 열려 있어야** 하고,
    그 수량이 원장의 lot 을 **통째로** 닫아야 한다(:func:`ledger_lots` 가 그 목록을
    판정의 사실에서 lot 마다 한 줄로 읽는다). 명령은 늘 그것을 준다 — 원장에 없는 lot 을
    적으면 아무것도 닫지 않는 기록이 남고, 운영자는 닫혔다고 읽는다.

    *realized_krw* 는 그 청산이 원장 밖에서 실현한 손익(원 단위 정수)이다. ``REALIZED``
    계좌는 **필수**다 — 금액 없는 기록은 그 날을 ``PNL_UNKNOWN_DAY`` 로 두므로
    (``AccountVerdict`` 가 UNKNOWN 이 된다) 쓰는 자리에서 받는 쪽이 맞다. 손익을 정말
    모르면 그 사실을 운영자가 ``PAST_DAY_ACK`` 로 따로 말한다. ``HYPOTHETICAL`` 계좌는
    비워도 된다(가상 손익은 봉에서 다시 난다).
    """
    # SAFETY: 증명 뒤에 열린 lot 을 닫으면 그 lot 의 보유 기한 · 청산 마감이 사라진다
    # SAFETY: 날짜만 가진 기록은 그 날 0 시부터 lot 을 지워 그 날의 낙폭 · 일 손실 잠금을 ``MDD_RELEASE`` 없이 푼다(#1331 HIGH)
    if not instrument.strip():
        raise RecordRefused("종목이 비어 있다")
    day = _today(today, now)
    if trading_date > day:
        # SAFETY: 앞날의 기록은 아직 열리지도 않은 lot 을 미리 닫는다 — 그 lot 의 보유 기한이 사라진다
        raise RecordRefused(f"기록 날짜 {trading_date} 가 오늘({day}) 뒤다")
    named = _lots(lots)
    if not named:
        # SAFETY: lot 을 이름 붙이지 않은 기록은 아무것도 닫지 않는다(#1327) — 쓰면 운영자가 닫혔다고 읽는다
        raise RecordRefused(
            "닫는 lot 을 하나도 이름 붙이지 않았다 — 아무것도 닫지 않는다"
        )
    for entry_day, _ in named:
        if entry_day > trading_date:
            raise RecordRefused(
                f"진입 거래일 {entry_day} 가 기록 날짜 {trading_date} 보다 뒤다"
            )
    _closed_bar(trading_date, bar_time, now)
    if ledger is not None:
        _in_ledger(instrument, named, ledger)
        _whole_lots(instrument, named, ledger)
    reconciled = limits.pnl_basis == account_risk_config.REALIZED
    if reconciled:
        _proven(instrument, named, broker_flat, day)
        if realized_krw is None:
            # SAFETY: 금액을 비우면 그 날이 PNL_UNKNOWN_DAY 로 남아 계좌가 UNKNOWN 이다 — 쓰는 자리에서 받는다
            raise RecordRefused(
                f"--realized 가 없다 — {limits.pnl_basis} 계좌는 원장 밖 청산의 실현"
                " 손익(원)을 함께 적는다(정말 모르면 PAST_DAY_ACK 로 말한다)"
            )
    return account_risk.OffLedgerClose(
        account_alias=limits.alias,
        trading_date=trading_date,
        reason=_reason(reason),
        written_at=_written_at(now),
        instrument=instrument,
        bar_time=bar_time,
        lots=named,
        reconciled=reconciled,
        realized_krw=(
            None
            if realized_krw is None
            else _required(realized_krw, where="realized_krw")
        ),
    )


def ledger_lots(
    facts: account_risk.AccountFacts,
    records: Sequence[account_risk.OperatorRecord],
    *,
    instrument: str,
) -> tuple[tuple[date, int], ...]:
    """그 종목의 **지금 열려 있는** lot — (진입 거래일, 수량), **lot 마다 한 줄**.

    같은 날 진입한 lot 이 둘이면 두 줄이다 — :func:`account_risk.still_open_lots` 는
    lot 을 통째로만 닫으므로(#1327) 운영자가 그 경계를 봐야 한다(#1331 MEDIUM-2).
    사실의 ``open_lots`` 는 원장 그대로이므로 이미 쓰인 «원장 밖 청산» 을 A2 와 같은
    규칙 · 같은 창으로 뺀다(:func:`account_risk.off_ledger_closed`).
    """
    # SAFETY: 이미 닫은 lot 을 다시 이름 붙이면 아무것도 닫지 않는 기록이 남고 운영자는 닫혔다고 읽는다
    still = account_risk.still_open_lots(
        [lot for lot in facts.open_lots if lot.instrument == instrument],
        account_risk.off_ledger_closed(
            records, as_of=(facts.evaluated_day, facts.evaluated_at)
        ),
    )
    return tuple(sorted((lot.entry_trading_date, lot.quantity) for lot in still))


def _in_ledger(
    instrument: str,
    named: Sequence[tuple[date, int]],
    ledger: Sequence[tuple[date, int]],
) -> None:
    """이름 붙인 수량이 모두 원장에 열려 있는지(#1330) — 진입일마다 합쳐 센다."""
    held: dict[date, int] = {}
    for entry_day, quantity in ledger:
        held[entry_day] = held.get(entry_day, 0) + quantity
    for entry_day, quantity in named:
        available = held.get(entry_day, 0)
        if available < quantity:
            raise RecordRefused(
                f"{instrument} 의 {entry_day} 진입 lot 은 원장에 {available} 개뿐이다"
                f" — {quantity} 개를 닫을 수 없다 (원장: {_ledger_text(ledger)})"
            )


def _whole_lots(
    instrument: str,
    named: Sequence[tuple[date, int]],
    ledger: Sequence[tuple[date, int]],
) -> None:
    """이름 붙인 수량이 원장의 lot 을 **통째로** 닫는지(#1331 MEDIUM-2).

    A2 의 :func:`account_risk.still_open_lots` 는 수량을 다 덮지 못한 lot 을 열린 채
    둔다. 그런 기록은 아무 lot 도 닫지 않으면서 금액만 누적 실현에 넣어, 열린 lot 의
    미실현과 그 금액이 함께 세어진다 — 쓰기 전에 막는다.
    """
    # SAFETY: 통째로 닫지 못하는 수량을 받으면 그 lot 은 열린 채 남고 그 손익만 두 번 센다
    lots = [
        account_risk.OpenLot(
            instrument=instrument, entry_trading_date=day, quantity=quantity
        )
        for day, quantity in ledger
    ]
    closed: dict[tuple[str, date], int] = {}
    for entry_day, quantity in named:
        key = (instrument, entry_day)
        closed[key] = closed.get(key, 0) + quantity
    still = account_risk.still_open_lots(lots, closed)
    removed = sum(lot.quantity for lot in lots) - sum(lot.quantity for lot in still)
    asked = sum(quantity for _, quantity in named)
    if removed != asked:
        raise RecordRefused(
            f"{instrument} 의 이름 붙인 {asked} 개가 원장의 lot 을 통째로 닫지 않는다"
            f" — 닫히는 것은 {removed} 개뿐이고 나머지는 열린 채 남는다"
            f" (원장은 lot 마다 한 줄: {_ledger_text(ledger)})"
        )


def _ledger_text(ledger: Sequence[tuple[date, int]]) -> str:
    if not ledger:
        return "열린 lot 이 없다"
    return " · ".join(f"{day}:{quantity}" for day, quantity in ledger)


def build_epoch_reset(
    *,
    limits: account_risk_config.AccountLimits,
    trading_date: date,
    reason: str,
    today: date | None = None,
    now: datetime | None = None,
) -> account_risk.EpochReset:
    """계좌 초기화 — 누적 손익 · 고점 · 연속 손실을 그 날부터 0 에서 다시 센다."""
    day = _today(today, now)
    if trading_date > day:
        # SAFETY: 앞날의 초기화를 써 두면 그 날이 오는 순간 이력이 조용히 사라진다
        raise RecordRefused(f"거래일 {trading_date} 가 오늘({day}) 뒤다")
    return account_risk.EpochReset(
        account_alias=limits.alias,
        trading_date=trading_date,
        reason=_reason(reason),
        written_at=_written_at(now),
    )


def build_past_day_ack(
    *,
    limits: account_risk_config.AccountLimits,
    trading_date: date,
    reason: str,
    flag_reason: str,
    realized_krw: Decimal,
    existing: Sequence[account_risk.OperatorRecord] = (),
    today: date | None = None,
    now: datetime | None = None,
) -> account_risk.PastDayAck:
    """지난 날의 불완전 사유 하나를 지우고 그 날에 쓸 실현 손익을 준다(지시 §4-1)."""
    day = _today(today, now)
    if trading_date >= day:
        raise RecordRefused(
            f"거래일 {trading_date} 가 지난 날이 아니다(오늘 {day}) — "
            "오늘과 앞날의 사유는 승인으로 지우지 않는다"
        )
    if flag_reason not in account_risk.ACKNOWLEDGEABLE_REASONS:
        raise RecordRefused(
            f"flag_reason={flag_reason!r} 는 승인할 수 있는 사유가 아니다: "
            f"{sorted(account_risk.ACKNOWLEDGEABLE_REASONS)}"
        )
    if not realized_krw.is_finite() or realized_krw != realized_krw.to_integral_value():
        raise RecordRefused(f"realized_krw={realized_krw} 가 원 단위 정수가 아니다")
    for record in existing:
        if (
            isinstance(record, account_risk.PastDayAck)
            and record.trading_date == trading_date
            and record.flag_reason == flag_reason
        ):
            # SAFETY: 같은 날 · 같은 사유의 승인이 둘이면 A2 가 어느 값인지 몰라 그 계좌를 UNKNOWN 으로 둔다
            raise RecordRefused(
                f"{trading_date} {flag_reason} 의 승인이 이미 있다"
                f"(그때 적은 값 {record.realized_krw} 원) — 둘이면 UNKNOWN 이다"
            )
    return account_risk.PastDayAck(
        account_alias=limits.alias,
        trading_date=trading_date,
        reason=_reason(reason),
        written_at=_written_at(now),
        flag_reason=flag_reason,
        realized_krw=Decimal(int(realized_krw)),
    )


def broker_flat_state(
    instrument: str,
    *,
    limits: account_risk_config.AccountLimits,
    cfg: status_board.BoardConfig,
    config_dir: Path,
) -> BrokerFlat:
    """그 종목의 tenant 가 **마지막으로 연** 세션의 종료 점검(런북 §7.2-f-2).

    기록은 ``day_report.read_end_check`` 로 읽는다 — 상태판 · 일지와 같은 리더다.
    마지막 세션에 기록이 **없으면** 평탄이 아니다: 그 세션이 그 뒤에 샀을 수 있고,
    없는 기록은 일치가 아니다(설계 §4.2 · §9-7).
    """
    # 두 모듈은 이 한 길에서만 쓴다 — 읽는 쪽(A3 · A5)이 일지 전체를 끌지 않게 늦게 들인다.
    from tools.tos_cp3 import day_report, export_symbols

    trees = {
        tenant.tree_id
        for tenant in export_symbols.discover_tenants(config_dir=config_dir)
        if tenant.symbol == instrument and tenant.tree_id in limits.tenants
    }
    if not trees:
        raise RecordRefused(
            f"계좌 {limits.alias!r} 의 tenant 중 종목 {instrument!r} 를 선언한 트리가 없다"
        )
    root = cfg.state_dir / cfg.tenant_sessions_subdir
    best: tuple[tuple[str, str, int, str], Path] | None = None
    unattributed: list[tuple[str, str]] = []
    try:
        entries = sorted(root.iterdir())
    except OSError as exc:
        raise RecordRefused(f"{root}: 세션 루트를 읽지 못했다 — {exc}") from exc
    for path in entries:
        matched = status_board._SESSION_DIR_RE.match(path.name)
        if matched is None or not path.is_dir():
            continue
        day_key = matched.group("day")
        try:
            text = (path / "session.log").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            unattributed.append((day_key, f"{path.name}: {type(exc).__name__}"))
            continue
        runner = status_board.parse_runner_log(text)
        if runner.tree_id is None:
            unattributed.append((day_key, f"{path.name}: 어느 트리의 세션인지 모른다"))
            continue
        if runner.tree_id not in trees:
            continue
        # SAFETY: 이름만으로 고르면 `-r9` 가 `-r10` 보다 뒤로 읽혀 더 오래된 평탄이 증명이 된다
        key = (
            day_key,
            runner.first_ts or "",
            _run_index(matched.group("label")),
            path.name,
        )
        if best is None or key > best[0]:
            best = (key, path)
    if best is None:
        raise RecordRefused(
            f"{root}: 종목 {instrument!r} 의 tenant 세션이 없다 — 평탄을 증명할 기록이 없다"
        )
    # SAFETY: 증명 세션과 같은 날이나 그 뒤의 귀속 못 한 세션이 있으면 그 세션이 산 것을 모른다 — 더 오래된 평탄으로 떨어지면 거짓 증명이 된다
    blocking = sorted(detail for day, detail in unattributed if day >= best[0][0])
    if blocking:
        return BrokerFlat(
            False,
            f"{best[1].name} 이후의 세션을 귀속하지 못했다 — {' · '.join(blocking)}",
        )
    session = status_board.read_tenant_session(
        best[1], leaves={}, cfg=cfg, proc_root=None, with_store=False
    )
    proof_day = datetime.strptime(best[0][0], _SESSION_DAY_FORMAT).date()
    end_check, error = day_report.read_end_check(session)
    if end_check is None:
        return BrokerFlat(
            False, f"{session.name} 에 종료 점검 기록이 없다", trading_day=proof_day
        )
    outcome = str(end_check["outcome"])
    note = f" ({error})" if error else ""
    return BrokerFlat(
        outcome == day_report.END_CHECK_FLAT,
        f"{session.name} 종료 점검 {outcome}{note}",
        trading_day=proof_day,
    )


#: 세션 디렉터리 이름의 날짜 부분(``status_board._SESSION_DIR_RE`` 의 ``day``).
_SESSION_DAY_FORMAT: Final = "%Y%m%d"

#: 세션 이름표 끝의 재시작 번호(``stock-r10`` 의 10). 없으면 첫 판으로 센다.
_SESSION_RUN_RE: Final = re.compile(r"(?:^|-)r(?P<index>\d+)$")


def _run_index(label: str) -> int:
    matched = _SESSION_RUN_RE.search(label)
    return 0 if matched is None else int(matched.group("index"))


def _proven(
    instrument: str,
    named: Sequence[tuple[date, int]],
    broker_flat: BrokerFlat | None,
    today: date,
) -> None:
    """``REALIZED`` 계좌의 평탄 증명 — 그 증명일까지만 닫는다(리뷰 HIGH-1)."""
    if broker_flat is None or not broker_flat.flat:
        detail = (
            "종료 점검을 읽지 못했다" if broker_flat is None else broker_flat.detail
        )
        raise RecordRefused(
            f"{instrument} 의 마지막 종료 점검이 평탄이 아니다 — {detail}"
        )
    proof_day = broker_flat.trading_day
    if proof_day is None:
        raise RecordRefused(
            f"{instrument} 의 평탄 증명에 거래일이 없다 — 어디까지 증명됐는지 모른다"
        )
    if proof_day > today:
        raise RecordRefused(
            f"평탄 증명 세션의 거래일 {proof_day} 가 오늘({today}) 뒤다"
            f" — {broker_flat.detail}"
        )
    for entry_day, _ in named:
        # SAFETY: 증명 뒤에 열린 lot 을 닫으면 그 lot 의 보유 기한 · 청산 마감이 사라진다
        if entry_day > proof_day:
            raise RecordRefused(
                f"진입 거래일 {entry_day} 가 평탄 증명일 {proof_day} 보다 뒤다"
                f" — {broker_flat.detail}"
            )


def refuse_if_unreadable(found: RecordsRead, *, alias: str) -> None:
    """읽지 못한 줄이 있는 파일에는 아무 종류도 쓰지 않는다(리뷰 L)."""
    if not found.faults:
        return
    # SAFETY: fault 줄을 못 본 채 덧붙이면 같은 날·사유의 승인이 둘이 되는 것을 모르고 쓴다
    raise RecordRefused(
        f"{found.path} 에 읽지 못한 줄이 {len(found.faults)} 개 있다 — "
        f"`sts tos account-risk records --account {alias}` 로 먼저 보고 고친다"
        f" (첫 줄: {found.faults[0].text})"
    )


def _reason(value: str) -> str:
    text = value.strip()
    if not text:
        raise RecordRefused("사유가 비어 있다 — 기록마다 왜 썼는지를 적는다")
    return text


def _required(value: Decimal | None, *, where: str) -> Decimal:
    """운영자가 **타이프한** 금액 — 원 단위 정수만 받는다."""
    if value != (whole := _measured(value, where=where)).to_integral_value():
        raise RecordRefused(f"{where}={value} 가 원 단위 정수가 아니다")
    return Decimal(int(whole))


def _measured(value: Decimal | None, *, where: str) -> Decimal:
    """도구가 **재서 준** 금액 — 비용 율 때문에 원 아래가 남는다."""
    # SAFETY: 여기서 원 단위로 끊으면 기록의 축이 봉 경로와 갈려 해제 뒤의 낙폭이 그만큼 틀린다
    if value is None:
        raise RecordRefused(f"{where} 값이 없다 — 다시 재서 준다")
    if not value.is_finite():
        raise RecordRefused(f"{where}={value} 가 유한한 수가 아니다")
    return value


def _closed_bar(day: date, at: time, now: datetime | None) -> datetime:
    """``(거래일, 봉 시각)`` 의 1 분봉이 쓰는 순간 전에 **닫혔음**을 확인한다.

    봉은 시각 + 60 초에 닫힌다(``status_board.bar_close_ms`` 와 같은 규칙). 아직 열린
    분을 적으면 그 분의 나머지와 그 뒤의 낙폭이 해제에 가려진다 — 1 분이라도 열어
    두면 그 봉이 그려질 때의 값으로 적은 셈이 된다(#1330).
    """
    # SAFETY: 아직 열린 분을 적으면 그 분의 나머지와 그 뒤의 낙폭이 해제에 가려진다 — 1 분이라도 열어 두면 그 봉이 그려질 때의 값으로 적은 셈이다(#1330)
    moment = datetime.combine(day, at, tzinfo=status_board.KST)
    written = _now() if now is None else now
    if written.tzinfo is None:
        written = written.replace(tzinfo=status_board.KST)
    closed = moment + timedelta(seconds=60)
    if closed > written:
        # SAFETY: 앞선 시각 · 열린 분을 적으면 그 시각까지의 낙폭이 해제에 가려져 그동안 신규 진입이 열린다
        raise RecordRefused(
            f"{moment:%Y-%m-%d %H:%M} 봉은 쓰는 순간"
            f"({written:%Y-%m-%d %H:%M:%S}) 에 아직 닫히지 않았다"
            " — 그 뒤의 낙폭이 해제에 가려진다"
        )
    return moment


def _now() -> datetime:
    """쓰는 쪽의 시계 — KST 의 지금.

    **명령줄에는 이 시계를 미는 손잡이가 없다**(#1331 MEDIUM-3): ``--at`` 로 값을 재는
    시각을 고를 수 있으면 운영자가 그 날의 **이른 봉**이나 전날 종가에 해제 · 청산을
    걸어, 그 사이 회복된 평가 손실만큼 한도를 넓힐 수 있다. 시험은 Python 에서 이
    함수를 갈아 끼운다(``monkeypatch.setattr``) — 합성 호스트의 날짜로 가드를 지난다.
    """
    # SAFETY: 명령줄에 이 시계를 미는 손잡이를 두지 않는다 — 값을 재는 시각을 고를 수 있으면 운영자가 그 날의 이른 봉이나 전날 종가에 해제 · 청산을 걸어 그 사이 회복된 평가 손실만큼 한도를 넓힐 수 있다(#1331 MEDIUM-3)
    return datetime.now(status_board.KST)


def _written_at(now: datetime | None) -> str:
    moment = _now() if now is None else now
    return moment.isoformat(timespec="seconds")


def _today(today: date | None, now: datetime | None) -> date:
    if today is not None:
        return today
    return (_now() if now is None else now).date()


def _lots(lots: Sequence[tuple[date, int]]) -> tuple[tuple[date, int], ...]:
    seen: dict[date, int] = {}
    for entry_day, quantity in lots:
        if quantity < 1:
            raise RecordRefused(f"lot 수량 {quantity} 가 1 이상의 정수가 아니다")
        if entry_day in seen:
            raise RecordRefused(
                f"진입 거래일 {entry_day} 의 lot 이 두 번 있다 — 한 줄로 합쳐 적는다"
            )
        seen[entry_day] = quantity
    return tuple(sorted(seen.items()))


def _parse_line(line: str, *, alias: str) -> account_risk.OperatorRecord:
    raw: Any = None
    try:
        raw = json.loads(line)
    except json.JSONDecodeError as exc:
        raise RecordRefused(f"JSON 이 아니다 — {exc}") from exc
    if not isinstance(raw, dict):
        raise RecordRefused("JSON 객체가 아니다")
    if raw.get("schema") != SCHEMA:
        raise RecordRefused(f"schema 가 {SCHEMA!r} 가 아니다: {raw.get('schema')!r}")
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in _EXTRA_KEYS:
        raise RecordRefused(f"모르는 kind 다: {kind!r} — 아는 것은 {list(KINDS)}")
    if raw.get("account_alias") != alias:
        raise RecordRefused(
            f"계좌 별칭이 {alias!r} 가 아니다: {raw.get('account_alias')!r}"
        )
    unknown = sorted(
        str(key) for key in raw if str(key) not in _COMMON_KEYS | _EXTRA_KEYS[kind]
    )
    if unknown:
        raise RecordRefused(f"{kind} 에 모르는 키 {unknown} 가 있다")
    missing = sorted((_COMMON_KEYS | _EXTRA_KEYS[kind]) - {str(key) for key in raw})
    if missing:
        raise RecordRefused(f"{kind} 에 {missing} 가 없다")
    day = _as_date(raw["trading_date"], where="trading_date")
    reason = _as_text(raw["reason"], where="reason")
    stamp = _as_stamp(raw["written_at"])
    if kind == account_risk.MddRelease.KIND:
        return account_risk.MddRelease(
            account_alias=alias,
            trading_date=day,
            reason=reason,
            written_at=stamp,
            cumulative_realized_krw=_as_amount(
                raw["cumulative_realized_krw"], where="cumulative_realized_krw"
            ),
            unrealized_krw=_as_amount(raw["unrealized_krw"], where="unrealized_krw"),
            previous_peak_krw=_as_amount(
                raw["previous_peak_krw"], where="previous_peak_krw"
            ),
            reseed_peak_krw=_as_amount(raw["reseed_peak_krw"], where="reseed_peak_krw"),
            # SAFETY: 시각 없는 해제는 그 날 첫 봉부터 낙폭을 다시 세어 곧바로 다시 걸린다 — 쓰는 쪽이 늘 적으므로 비어 있으면 틀린 줄이다
            bar_time=_as_time(raw["bar_time"]),
        )
    if kind == account_risk.OffLedgerClose.KIND:
        return account_risk.OffLedgerClose(
            account_alias=alias,
            trading_date=day,
            reason=reason,
            written_at=stamp,
            instrument=_as_text(raw["instrument"], where="instrument"),
            # SAFETY: 순간 없는 청산은 그 날 0 시부터 lot 을 지워 그 날의 잠금을 해제 없이 푼다(#1331) — 쓰는 쪽이 늘 적으므로 비어 있으면 틀린 줄이다
            bar_time=_as_time(raw["bar_time"]),
            lots=_as_lots(raw["lots"]),
            reconciled=_as_bool(raw["reconciled"], where="reconciled"),
            # SAFETY: 비어 있는 값은 «0 원» 이 아니라 모름이다 — REALIZED 계좌에서 그 날은 PNL_UNKNOWN_DAY 가 된다
            realized_krw=(
                None
                if raw["realized_krw"] is None
                else _as_amount(raw["realized_krw"], where="realized_krw")
            ),
        )
    if kind == account_risk.EpochReset.KIND:
        return account_risk.EpochReset(
            account_alias=alias, trading_date=day, reason=reason, written_at=stamp
        )
    flag_reason = _as_text(raw["flag_reason"], where="flag_reason")
    if flag_reason not in account_risk.ACKNOWLEDGEABLE_REASONS:
        raise RecordRefused(f"승인할 수 있는 사유가 아니다: {flag_reason!r}")
    return account_risk.PastDayAck(
        account_alias=alias,
        trading_date=day,
        reason=reason,
        written_at=stamp,
        flag_reason=flag_reason,
        realized_krw=_as_amount(raw["realized_krw"], where="realized_krw"),
    )


def _as_text(value: Any, *, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RecordRefused(f"{where} 가 비어 있지 않은 문자열이 아니다: {value!r}")
    return value


def _as_date(value: Any, *, where: str) -> date:
    if not isinstance(value, str):
        raise RecordRefused(f"{where} 가 YYYY-MM-DD 문자열이 아니다: {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise RecordRefused(f"{where}={value!r} 가 YYYY-MM-DD 가 아니다") from exc


def _as_stamp(value: Any) -> str:
    text = _as_text(value, where="written_at")
    try:
        datetime.fromisoformat(text)
    # SAFETY: 해제가 둘일 때 나중에 쓴 것이 이기는 규칙(A2 _last_release)이 이 글자의 순서로 갈린다
    except ValueError as exc:
        raise RecordRefused(f"written_at={text!r} 가 ISO 시각이 아니다") from exc
    return text


def _as_amount(value: Any, *, where: str) -> Decimal:
    if not isinstance(value, str):
        raise RecordRefused(f"{where} 가 금액 문자열이 아니다: {value!r}")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise RecordRefused(f"{where}={value!r} 가 수가 아니다") from exc
    if not amount.is_finite():
        raise RecordRefused(f"{where}={value!r} 가 유한한 수가 아니다")
    return amount


def _as_bool(value: Any, *, where: str) -> bool:
    if not isinstance(value, bool):
        raise RecordRefused(f"{where} 가 참/거짓이 아니다: {value!r}")
    return value


def _as_time(value: Any) -> time:
    if value is None:
        raise RecordRefused("bar_time 이 비어 있다 — 어느 봉의 값인지 모른다")
    try:
        return session_day.parse_hhmm(value, where="bar_time")
    except session_day.SessionDayError as exc:
        raise RecordRefused(str(exc)) from exc


def _as_lots(value: Any) -> tuple[tuple[date, int], ...]:
    if not isinstance(value, list):
        raise RecordRefused(f"lots 가 목록이 아니다: {value!r}")
    out: list[tuple[date, int]] = []
    for entry in value:
        if not isinstance(entry, dict):
            raise RecordRefused(f"lots 의 항목이 매핑이 아니다: {entry!r}")
        unknown = sorted(str(key) for key in entry if str(key) not in _LOT_KEYS)
        if unknown or _LOT_KEYS - {str(key) for key in entry}:
            raise RecordRefused(f"lots 의 항목 키가 {sorted(_LOT_KEYS)} 가 아니다")
        quantity = entry["quantity"]
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise RecordRefused(
                f"lots 의 quantity={quantity!r} 가 1 이상의 정수가 아니다"
            )
        out.append(
            (
                _as_date(entry["entry_trading_date"], where="entry_trading_date"),
                quantity,
            )
        )
    return _lots(out)


def _limits(
    alias: str, *, config_path: Path | None, tenant_config_dir: Path | None
) -> account_risk_config.AccountLimits:
    load = account_risk_config.load(config_path, tenant_config_dir=tenant_config_dir)
    if load.unreadable:
        # SAFETY: 읽지 못한 설정으로 기록을 쓰면 한도를 모르는 계좌에 해제를 적는다
        raise RecordRefused(f"계좌 위험 설정을 읽지 못했다 — {load.unreadable}")
    limits = load.accounts.get(alias)
    if limits is None:
        raise RecordRefused(
            f"{load.source}: 계좌 {alias!r} 의 항목이 없다 — 별칭을 먼저 설정에 적는다"
        )
    return limits


def _lot_option(text: str) -> tuple[date, int]:
    head, _, tail = text.partition(":")
    if not tail:
        raise argparse.ArgumentTypeError(f"--lot {text!r} 가 YYYY-MM-DD:수량 이 아니다")
    try:
        return date.fromisoformat(head), int(tail)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"--lot {text!r} 가 YYYY-MM-DD:수량 이 아니다 — {exc}"
        ) from exc


def _decimal_option(text: str) -> Decimal:
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"{text!r} 가 수가 아니다") from exc


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--account", required=True, help="계좌 별칭")
    parser.add_argument("--date", required=True, help="거래일 YYYY-MM-DD (KST)")
    parser.add_argument("--reason", required=True, help="왜 쓰는가 — 비울 수 없다")
    parser.add_argument(
        "--write", action="store_true", help="실제로 한 줄을 덧붙인다 (기본 dry-run)"
    )
    _add_paths(parser)


def _add_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--state-dir",
        default=None,
        help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
    )
    parser.add_argument(
        "--account-risk-config",
        type=Path,
        default=None,
        help="계좌 위험 설정 YAML (기본: config/tos_account_risk.yaml)",
    )
    parser.add_argument(
        "--tenant-config-dir",
        type=Path,
        default=None,
        help="tenant 트리 디렉터리 (기본: config/tos_runtime)",
    )
    parser.add_argument(
        "--bars-dir",
        type=Path,
        default=None,
        help="내보낸 봉 문서 뿌리 (기본: $TOS_OPERATOR_PROJECTION_DIR)",
    )
    parser.add_argument(
        "--execution-config",
        type=Path,
        default=None,
        help="계약 규격 · 비용 설정 YAML (기본: config/execution.yaml)",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sts tos account-risk",
        description=(
            "계좌 위험 — 판정을 읽고(verdict · records) 운영자 기록 네 종류를 추가 전용 "
            "JSON Lines 로 쓴다. 쓰기는 기본 dry-run 이다."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("records", help="그 계좌의 기록을 줄마다 보인다")
    listing.add_argument("--account", required=True, help="계좌 별칭")
    listing.add_argument("--json", dest="as_json", action="store_true")
    listing.add_argument(
        "--faults",
        dest="faults_only",
        action="store_true",
        help="읽지 못한 줄만 — 파일 경로 · 줄 번호 · 사유(복구 절차는 런북 §7.12)",
    )
    listing.add_argument(
        "--state-dir",
        default=None,
        help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
    )

    judged = commands.add_parser("verdict", help="그 계좌의 지금 판정 (읽기 전용)")
    judged.add_argument("--account", required=True, help="계좌 별칭")
    judged.add_argument(
        "--at",
        default=None,
        help="판정 시각 ISO (시간대 없으면 KST · 기본: 지금 · 앞날은 거부)",
    )
    judged.add_argument("--json", dest="as_json", action="store_true")
    _add_paths(judged)

    record = commands.add_parser("record", help="기록 하나를 쓴다")
    kinds = record.add_subparsers(dest="kind", required=True)

    release = kinds.add_parser(
        MDD_RELEASE_OPTION,
        help="MDD 잠금을 운영자가 푼다 (수치는 도구가 마지막 닫힌 봉에서 읽는다)",
    )
    _add_common(release)

    off_ledger = kinds.add_parser(
        OFF_LEDGER_CLOSE_OPTION, help="브로커는 평탄인 lot 을 닫는다"
    )
    _add_common(off_ledger)
    off_ledger.add_argument("--instrument", required=True, help="종목 · 월물 코드")
    off_ledger.add_argument(
        "--lot",
        dest="lots",
        action="append",
        type=_lot_option,
        default=None,
        help="닫는 lot — YYYY-MM-DD:수량 (반복 가능 · 원장에 그만큼 열려 있어야 한다)",
    )
    off_ledger.add_argument(
        "--from-ledger",
        action="store_true",
        help="그 종목의 열린 lot 전부를 원장에서 읽어 이름 붙인다 (--lot 과 함께 쓰지 않는다)",
    )
    off_ledger.add_argument(
        "--realized",
        type=_decimal_option,
        default=None,
        help="원장 밖에서 실현한 손익(원) — REALIZED 계좌는 필수",
    )

    _add_common(
        kinds.add_parser(EPOCH_RESET_OPTION, help="계좌 초기화 — 그 날부터 0 에서")
    )

    ack = kinds.add_parser(
        PAST_DAY_ACK_OPTION, help="지난 날의 불완전 사유 하나를 확인한다"
    )
    _add_common(ack)
    ack.add_argument(
        "--flag-reason",
        required=True,
        choices=sorted(account_risk.ACKNOWLEDGEABLE_REASONS),
        help="지울 사유",
    )
    ack.add_argument(
        "--realized",
        type=_decimal_option,
        required=True,
        help="그 날에 쓸 실현 손익(원)",
    )
    return parser


def _board(state_dir: str | None) -> status_board.BoardConfig:
    """상태 루트는 상태판 설정이 말하고 ``--state-dir`` 가 덮는다 — ``perf`` 와 같은 규약."""
    cfg = status_board.load_config()
    if state_dir is None:
        return cfg
    return replace(cfg, state_dir=status_board.expand_path(state_dir))


def _listing(args: argparse.Namespace) -> tuple[str, int]:
    alias = str(args.account)
    found = read(alias, state_dir=_board(args.state_dir).state_dir)
    faults_only = bool(getattr(args, "faults_only", False))
    if args.as_json:
        document = {
            "schema": SCHEMA,
            "account_alias": alias,
            "path": found.path,
            "records": (
                []
                if faults_only
                else [json.loads(to_line(record)) for record in found.records]
            ),
            "faults": [_fault_json(fault) for fault in found.faults],
        }
        return json.dumps(document, ensure_ascii=False, indent=2) + "\n", _code(found)
    lines = [
        f"계좌 {alias} · {found.path} · 기록 {len(found.records)} 줄 · "
        f"읽지 못한 줄 {len(found.faults)}"
    ]
    if not faults_only:
        lines += [f"  {to_line(record)}" for record in found.records]
    lines += [f"  읽지 못한 줄 — {fault.text}" for fault in found.faults]
    if found.faults:
        lines.append(
            f"  → 이 계좌는 {account_risk.OPERATOR_RECORD_UNREADABLE} 로 UNKNOWN 이고 "
            "어느 종류도 쓰지 못한다 — 고치는 절차는 런북 §7.12"
        )
    return "\n".join(lines) + "\n", _code(found)


def _verdict(args: argparse.Namespace) -> tuple[str, int]:
    """그 계좌의 지금 판정 — 아무것도 쓰지 않는다."""
    alias = str(args.account)
    cfg = _board(args.state_dir)
    facts, judged, found = evaluate(
        alias,
        evaluated_at=_at(args.at),
        state_dir=cfg.state_dir,
        config_dir=args.tenant_config_dir
        or account_risk_config.DEFAULT_TENANT_CONFIG_DIR,
        bars_dir=args.bars_dir,
        cfg=cfg,
        config_path=args.account_risk_config,
        execution_config=args.execution_config,
    )
    code = VERDICT_EXIT_CODES[judged.state]
    if args.as_json:
        document = verdict_document(judged, facts, found)
        return json.dumps(document, ensure_ascii=False, indent=2) + "\n", code
    return _verdict_text(judged, facts, found), code


def _verdict_text(
    judged: account_risk.AccountVerdict,
    facts: account_risk.AccountFacts,
    found: RecordsRead,
) -> str:
    numbers = judged.numbers
    lines = [
        f"계좌 {judged.alias} · {judged.state} · 판정 {judged.evaluated_day} "
        f"{facts.evaluated_at:%H:%M} KST · 기준 {judged.pnl_basis or '없음'}"
    ]
    lines += [f"  한도 — {_reason_text(reason)}" for reason in judged.limit_reasons]
    lines += [
        f"  불완전 — {_reason_text(reason)}" for reason in judged.incompleteness_reasons
    ]
    lines.append(
        f"  수치 — 일 손실 {_text(numbers.daily_loss_path_max)}"
        f" · 낙폭 {_text(numbers.drawdown_path_max)}"
        f" · 고점 {_text(numbers.peak)}"
        f" · 연속 손실 {numbers.consecutive_losses}"
        f" · 가장 오래된 lot {_text(numbers.oldest_open_lot_holding_days)} 거래일"
        f" · MDD 해제 {numbers.mdd_release_count} 회"
        f" · 고점 드리프트 {_text(numbers.peak_reseed_drift)}"
    )
    lines += [
        f"  측정 공백 — {gap.trading_date} {gap.detail}"
        for gap in numbers.measurement_gaps
    ]
    if numbers.acknowledged_past_days:
        days = " · ".join(day.isoformat() for day in numbers.acknowledged_past_days)
        lines.append(f"  확인한 지난 날 — {days}")
    lines.append(
        f"  기록 — {found.path} · {len(found.records)} 줄 · "
        f"읽지 못한 줄 {len(found.faults)}"
    )
    lines += [f"    읽지 못한 줄 — {fault.text}" for fault in found.faults]
    return "\n".join(lines) + "\n"


def _reason_text(reason: account_risk.Reason) -> str:
    parts = [reason.code]
    if reason.measured is not None:
        parts.append(f"측정 {reason.measured}")
    if reason.limit is not None:
        parts.append(f"한도 {reason.limit}")
    if reason.detail:
        parts.append(reason.detail)
    return " · ".join(parts)


def _text(value: Decimal | int | None) -> str:
    return "없음" if value is None else str(value)


def _at(value: str | None) -> datetime:
    """``verdict`` 의 판정 시각 — 기본은 지금(KST), 지난 시각은 그때의 판정을 다시 낸다.

    읽기 전용 명령에만 있다. **앞날의 시각은 거부한다** — 아직 닫히지 않은 봉 · 오지
    않은 거래일의 판정은 «한도 안» 으로 보이고, 그것을 운영자가 근거로 삼는다.
    """
    now = _now()
    if value is None:
        return now
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise RecordRefused(f"--at {value!r} 가 ISO 시각이 아니다") from exc
    moment = (
        moment.replace(tzinfo=status_board.KST)
        if moment.tzinfo is None
        else moment.astimezone(status_board.KST)
    )
    if moment > now:
        # SAFETY: 앞날의 판정은 아직 없는 봉으로 «한도 안» 을 보인다 — 그 글자를 운영자가 근거로 읽는다
        raise RecordRefused(
            f"--at {moment:%Y-%m-%d %H:%M} 이 지금({now:%Y-%m-%d %H:%M}) 뒤다"
            " — 앞날의 판정은 없다"
        )
    return moment


def _code(found: RecordsRead) -> int:
    # SAFETY: 읽지 못한 줄을 0 으로 내면 그 계좌가 UNKNOWN 인 것을 아무도 보지 않는다
    return 1 if found.faults else 0


def _numbers(
    args: argparse.Namespace, cfg: status_board.BoardConfig
) -> tuple[account_risk.AccountFacts, account_risk.AccountVerdict, RecordsRead]:
    """값을 재서 쓰는 기록이 딛는 판정 — 수치를 읽는 시각은 **늘 지금**이다.

    쓰는 명령에는 시각 손잡이가 없다(#1331 MEDIUM-3): 지난 시각을 고를 수 있으면 그 날의
    이른 봉에 해제 · 청산을 걸어 그 사이 회복된 평가 손실만큼 한도를 넓힐 수 있다.
    날짜 가드와 ``written_at`` 도 같은 시계를 쓴다(:func:`_now`).
    """
    return evaluate(
        str(args.account),
        evaluated_at=_now(),
        state_dir=cfg.state_dir,
        config_dir=args.tenant_config_dir
        or account_risk_config.DEFAULT_TENANT_CONFIG_DIR,
        bars_dir=args.bars_dir,
        cfg=cfg,
        config_path=args.account_risk_config,
        execution_config=args.execution_config,
    )


def _named_lots(
    args: argparse.Namespace,
    instrument: str,
    ledger: Sequence[tuple[date, int]],
) -> list[tuple[date, int]]:
    """닫을 lot — ``--from-ledger`` 면 원장이 그대로 이름이 된다(#1330).

    기록의 ``lots`` 는 진입일마다 한 줄이고 원장은 lot 마다 한 줄이므로, 같은 날 진입한
    lot 이 둘이면 수량을 합쳐 한 줄로 적는다 — 그 수량이 두 lot 을 통째로 닫는다.
    """
    named = list(args.lots or ())
    if not args.from_ledger:
        return named
    if named:
        raise RecordRefused("--from-ledger 와 --lot 을 함께 줄 수 없다")
    if not ledger:
        raise RecordRefused(f"{instrument} 의 열린 lot 이 원장에 없다 — 닫을 것이 없다")
    merged: dict[date, int] = {}
    for entry_day, quantity in ledger:
        merged[entry_day] = merged.get(entry_day, 0) + quantity
    return sorted(merged.items())


def _record(args: argparse.Namespace) -> tuple[str, int]:
    alias = str(args.account)
    cfg = _board(args.state_dir)
    limits = _limits(
        alias,
        config_path=args.account_risk_config,
        tenant_config_dir=args.tenant_config_dir,
    )
    day = _as_date(args.date, where="--date")
    reason = str(args.reason)
    kind = str(args.kind)
    found = read(alias, state_dir=cfg.state_dir)
    refuse_if_unreadable(found, alias=alias)
    path = Path(found.path)
    note = ""
    built: account_risk.OperatorRecord
    if kind == MDD_RELEASE_OPTION:
        facts, judged, _again = _numbers(args, cfg)
        anchor, drawdown = release_inputs(facts, judged, trading_date=day)
        built = build_mdd_release(
            limits=limits,
            trading_date=day,
            reason=reason,
            cumulative_realized_krw=anchor.cumulative_realized_krw,
            unrealized_krw=anchor.unrealized_krw,
            previous_peak_krw=anchor.previous_peak_krw,
            bar_time=anchor.bar_time,
            drawdown_krw=drawdown,
        )
        note = (
            f"판정 {judged.state} · 봉 경로 최대 낙폭 {drawdown} 원"
            f" ≥ 한도 {limits.max_drawdown_limit_krw} 원\n"
            f"마지막 닫힌 봉 {anchor.trading_date} {anchor.bar_time:%H:%M} 의 값을"
            " 적는다 — 누적 실현"
            f" {anchor.cumulative_realized_krw} · 미실현 {anchor.unrealized_krw}\n"
        )
    elif kind == OFF_LEDGER_CLOSE_OPTION:
        instrument = str(args.instrument)
        flat = (
            broker_flat_state(
                instrument,
                limits=limits,
                cfg=cfg,
                config_dir=args.tenant_config_dir
                or account_risk_config.DEFAULT_TENANT_CONFIG_DIR,
            )
            if limits.pnl_basis == account_risk_config.REALIZED
            else None
        )
        facts, _judged, _again = _numbers(args, cfg)
        # 기록은 위에서 결함을 가른 그 읽기를 쓴다 — `found` 가 그 한 벌이다.
        ledger = ledger_lots(facts, found.records, instrument=instrument)
        bar_time = close_moment(facts, day)
        built = build_off_ledger_close(
            limits=limits,
            trading_date=day,
            reason=reason,
            instrument=instrument,
            bar_time=bar_time,
            lots=_named_lots(args, instrument, ledger),
            realized_krw=args.realized,
            ledger=ledger,
            broker_flat=flat,
        )
        note = (
            f"브로커 대조: {flat.detail}\n"
            if flat is not None
            else "브로커 대조 없음 — 화면이 «대조 없음» 으로 보인다\n"
        ) + (
            f"청산의 순간은 {day} {bar_time:%H:%M} — 그 봉까지의 미실현 · 낙폭은"
            " 그대로 남는다\n"
            f"원장의 열린 lot: {_ledger_text(ledger)}\n"
        )
    elif kind == EPOCH_RESET_OPTION:
        built = build_epoch_reset(limits=limits, trading_date=day, reason=reason)
    else:
        built = build_past_day_ack(
            limits=limits,
            trading_date=day,
            reason=reason,
            flag_reason=str(args.flag_reason),
            realized_krw=args.realized,
            existing=found.records,
        )
        note = f"{MULTI_ACK_NOTE}\n"
    return note + write_record(built, path=path, write=bool(args.write)), 0


def _dispatch(args: argparse.Namespace) -> tuple[str, int]:
    if args.command == "records":
        return _listing(args)
    if args.command == "verdict":
        return _verdict(args)
    return _record(args)


def main(argv: Sequence[str] | None = None) -> int:
    """성공 ``0``, 막힌 판정 · 읽지 못한 줄은 ``1``, 거부 ``2``.

    ``verdict`` 의 ``1`` 은 ``NEW_RISK_DENIED`` · ``UNKNOWN`` 이다
    (:data:`VERDICT_EXIT_CODES` — ``status`` 의 «막힘 → 1» 과 같은 방향).
    """
    args = _parser().parse_args(argv)
    try:
        text, code = _dispatch(args)
    except RecordRefused as exc:
        print(f"account-risk refused: {exc}", file=sys.stderr)
        return 2
    # SAFETY: 예상 못 한 예외가 1 로 나오면 «읽지 못한 줄» 과 구분되지 않고, 추적만 뱉으면 쓰지 않은 것을 쓴 것으로 읽는다
    except Exception as exc:
        print(f"account-risk refused: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
