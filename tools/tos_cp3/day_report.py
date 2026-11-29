#!/usr/bin/env python3
"""`sts tos day` — tenant·날짜별 진입·청산·손익·보유·미해결을 한 표로(읽기 전용).

계획 ``docs/plans/2026-11-29-tos-full-loop-trial-plan.md`` §4 A3. 세는 규칙은 새로
만들지 않는다 — 체결·FIFO 손익·집계 밖은 :mod:`tools.tos_cp3.perf`, 부팅 결과와
포지션 값 부재는 :mod:`tools.tos_cp3.status_board`, 역할과 종목명은
``config/tos_stock_tenants/TENANTS.yaml``, 리비전은 세션의 ``finality.yaml``
(``source_revision``)이다. ``--json`` 은 ``tos-days/1`` 계약
(``docs/plans/2026-11-29-kimi-ux-briefs.md`` K1)이다.

읽기 전용이다. sqlite 는 ``perf``/``status_board`` 의 리더(``file:…?mode=ro``)로만
열고, 쓰는 것은 ``sts tos export-days`` 의 목적지 문서 하나뿐이다.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import (  # noqa: E402
    export_bars,
    export_symbols,
    perf,
    redact,
    status_board,  # noqa: E402
)
from tools.tos_cp3 import session_day as sd  # noqa: E402
from tools.tos_cp3 import session_inputs as si  # noqa: E402

__all__ = [
    "BOOT_NOT_RUN",
    "BOOT_OK",
    "BOOT_REFUSED",
    "DAYS_SCHEMA",
    "DAYS_SUBDIR",
    "DEFAULT_WINDOW_DAYS",
    "DOCUMENT_NAME",
    "PNL_BASIS_NOTE",
    "ROLE_CANARY",
    "ROLE_SIGNAL_ONLY",
    "ROLE_STRATEGY",
    "SESSION_REF_DEFAULT",
    "SESSION_REF_ENV",
    "TENANTS_FILE",
    "boot_result",
    "build_document",
    "clean_days",
    "day_report",
    "document_path",
    "export_days",
    "load_stock_roles",
    "main",
    "pin_revision",
    "render_text",
    "run",
    "tenant_block",
    "transport_of",
]

#: 화면 작업자와 같은 글을 본다 — K1 블록의 계약 이름.
DAYS_SCHEMA = "tos-days/1"

#: ``export_bars`` 가 정한 목적지 규약(``$TOS_OPERATOR_PROJECTION_DIR`` 아래 하위
#: 디렉터리 하나)을 그대로 쓴다. 파일 이름은 고정이라 route 에 경로 조각이 없다.
DAYS_SUBDIR = "days"
DOCUMENT_NAME = "window.json"

#: 손익에 늘 붙는 말. 증거에 수수료·세금·슬리피지가 없다(``perf`` 의 집계 규칙).
PNL_BASIS_NOTE = "수수료·세금·슬리피지 전"

ROLE_STRATEGY = "strategy"
ROLE_CANARY = "canary"
ROLE_SIGNAL_ONLY = "signal_only"

#: ``TENANTS.yaml::roles`` 의 역할 이름 중 판정 밖인 것. 그 밖의 주식 역할은
#: 전략이고, 주식이 아닌 트리는 주문을 내지 않으므로 «신호만» 이다.
CANARY_ROLE_NAME = "canary"

TENANTS_FILE = REPO_ROOT / "config" / "tos_stock_tenants" / "TENANTS.yaml"

BOOT_OK = "ok"
BOOT_REFUSED = "refused"
BOOT_NOT_RUN = "not_run"

BROKER_SCOPES_FILE = "broker_scopes.yaml"
CALENDAR_FILE = "calendar.yaml"
FINALITY_FILE = "finality.yaml"

#: 세션이 그날 렌더한 트리가 놓이는 자리 — ``finality.yaml::source_revision`` 이
#: 여기 있다(러너 로그가 같은 값을 적는다).
SESSION_RENDER_SUBDIR = "render"

#: ``broker_scopes.yaml`` 의 활성 scope 가 말하는 환경 → 계약의 transport 이름.
#: 모르는 환경은 그 토큰을 그대로 내보낸다 — 「모의」로 둘러대지 않는다.
TRANSPORT_BY_ENVIRONMENT: dict[str, str] = {
    "MOCK_VTS": "KIS_MOCK",
    "SYNTHETIC": "SYNTHETIC",
}

#: 운영 구간의 고정 리비전을 담은 호스트 파일. 경로는 환경변수로 덮을 수 있다.
SESSION_REF_ENV = "CP3_DAILY_SESSION_REF"
SESSION_REF_DEFAULT = "~/.config/kis-probes/tos-session-ref"

#: ``--from`` 을 주지 않았을 때 보는 달력일 수(거래일 다섯 날이 들어가는 창).
DEFAULT_WINDOW_DAYS = 7

ExportRefusal = export_bars.ExportRefusal


@dataclass(frozen=True)
class Note:
    """읽지 못한 것 하나. ``blocking`` 이면 그 수를 셀 수 없다는 뜻이다.

    둘을 가른다 — 체결을 읽지 못하면 그 tenant 의 손익·왕복이 **모르는 수**이므로
    종료코드로 올린다. 결정 기록만 읽지 못한 경우(규칙을 바꿔 **새로 연 잎**은 첫 봉
    전까지 스냅샷이 없어 결정 리더가 거부한다)는 체결 쪽 수가 그대로 참이므로
    사유만 적는다. 그것으로 매일 1 을 내면 구간 경계마다 종료코드를 못 쓴다.
    """

    text: str
    # SAFETY: 결정 기록만 못 읽은 잎을 blocking 으로 올리면 잎을 새로 여는 날마다 종료코드가 1 이 되어 아무도 그 코드를 보지 않게 된다 — blocking 은 체결을 못 읽은 경우만이다
    blocking: bool = False


@dataclass(frozen=True)
class _Leaf:
    """한 잎을 두 리더로 한 번씩 읽은 결과 — 체결 쪽과 결정 쪽."""

    path: Path
    report: perf.LeafReport
    facts: status_board.LeafFacts
    #: ``attempt_id`` → 그 주문의 ``SEND_SEALED`` evidence seq.
    sealed_seq: dict[str, int] = field(default_factory=dict)

    @property
    def records(self) -> list[dict[str, Any]]:
        return self.facts.records or []


def _num(value: str | None) -> int | float | None:
    """문자열 수량·금액을 JSON 수로. 정수면 정수로(화면이 소수점을 그리지 않게)."""
    if value is None:
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return int(parsed) if parsed == parsed.to_integral_value() else float(parsed)


def _int(value: str | None) -> int:
    parsed = _num(value)
    return 0 if parsed is None else int(parsed)


def load_stock_roles(path: Path = TENANTS_FILE) -> dict[str, dict[str, str]]:
    """``TENANTS.yaml`` 의 종목 → 이름·역할. 읽지 못하면 빈 매핑(줄은 그대로 난다)."""
    import yaml

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    tenants = raw.get("tenants") if isinstance(raw, dict) else None
    if not isinstance(tenants, list):
        return {}
    out: dict[str, dict[str, str]] = {}
    for entry in tenants:
        if not isinstance(entry, dict):
            continue
        symbol = entry.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            continue
        out[symbol] = {
            "name": str(entry["name"]) if isinstance(entry.get("name"), str) else "",
            "role": str(entry["role"]) if isinstance(entry.get("role"), str) else "",
        }
    return out


def _role_of(tenant: export_symbols.Tenant, roles: dict[str, dict[str, str]]) -> str:
    """계약의 역할 — 주식이 아닌 트리는 주문을 내지 않으므로 «신호만» 이다."""
    if tenant.market != export_symbols.KIND_STOCK:
        return ROLE_SIGNAL_ONLY
    declared = roles.get(tenant.symbol or "", {}).get("role")
    return ROLE_CANARY if declared == CANARY_ROLE_NAME else ROLE_STRATEGY


def _label_of(
    tenant: export_symbols.Tenant, roles: dict[str, dict[str, str]]
) -> str | None:
    """종목명. 선언한 곳이 없으면 ``None`` — 지어내지 않는다."""
    name = roles.get(tenant.symbol or "", {}).get("name")
    return name if name else None


def transport_of(tree_dir: Path) -> str | None:
    """그 트리의 활성 scope 가 말하는 전송 — ``KIS_MOCK`` 이거나 ``SYNTHETIC``.

    값은 코드가 아니라 ``broker_scopes.yaml`` 이 말한다(비협상 규칙
    «Configuration-driven only»). 읽지 못하면 ``None`` 이다.
    """
    import yaml

    try:
        raw = yaml.safe_load(
            (tree_dir / BROKER_SCOPES_FILE).read_text(encoding="utf-8")
        )
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(raw, dict):
        return None
    active = raw.get("active_scope")
    scopes = raw.get("scopes")
    if not isinstance(active, str) or not isinstance(scopes, list):
        return None
    for scope in scopes:
        if not isinstance(scope, dict) or scope.get("name") != active:
            continue
        profile = scope.get("profile_key")
        environment = profile.get("environment") if isinstance(profile, dict) else None
        if not isinstance(environment, str) or not environment:
            return None
        return TRANSPORT_BY_ENVIRONMENT.get(environment, environment)
    return None


def pin_revision(env: dict[str, str] | None = None) -> tuple[str | None, Path]:
    """운영 구간의 고정 리비전과 그 파일 자리. 파일이 없으면 ``(None, 자리)``."""
    source = os.environ if env is None else env
    raw = source.get(SESSION_REF_ENV, "").strip() or SESSION_REF_DEFAULT
    path = status_board.expand_path(raw)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None, path
    for line in text.splitlines():
        token = line.strip()
        if token and not token.startswith("#"):
            return token.split()[0], path
    return None, path


def session_revision(session: status_board.TenantSession) -> str | None:
    """그 세션이 돈 리비전 — 러너 로그가 적은 ``source_revision``, 없으면 렌더 파일."""
    if session.runner.source_revision:
        return session.runner.source_revision
    import yaml

    finality = session.path / SESSION_RENDER_SUBDIR / FINALITY_FILE
    try:
        raw = yaml.safe_load(finality.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    value = raw.get("source_revision") if isinstance(raw, dict) else None
    return value if isinstance(value, str) and value else None


def trading_days(
    tree_dir: Path, start: _dt.date, end: _dt.date
) -> tuple[list[_dt.date], str | None]:
    """구간 안에서 그 트리가 거래하는 날. 캘린더를 읽지 못하면 구간의 모든 날과 사유."""
    span = [
        start + _dt.timedelta(days=offset) for offset in range((end - start).days + 1)
    ]
    try:
        calendar = status_board.load_tree_calendar(tree_dir / CALENDAR_FILE)
    except (OSError, sd.SessionDayError) as exc:
        return span, f"{type(exc).__name__}: {exc}"
    return [day for day in span if sd.is_trading_day(day, calendar.holidays)], None


def boot_result(
    session: status_board.TenantSession | None, scfg: status_board.StreakConfig
) -> tuple[str, str | None]:
    """그날의 부팅 결과와 사유. 판정은 상태판의 :func:`status_board.day_clean` 것이다."""
    if session is None:
        return BOOT_NOT_RUN, None
    runner = session.runner
    if runner.aborts:
        return BOOT_REFUSED, runner.aborts[0]
    if runner.boot_at is None:
        return BOOT_REFUSED, f"부팅 전에 끝났다 — 세션 상태 {session.status}"
    why = status_board.day_clean(session, scfg)
    if why and session.status in status_board.SETTLED_STATUSES:
        return BOOT_REFUSED, why
    return BOOT_OK, (f"{why} (아직 끝나지 않았다)" if why else None)


def _read_leaf(path: Path, *, order: int) -> _Leaf:
    """한 잎 — ``perf`` 의 체결 리더와 상태판의 결정 리더를 각각 한 번."""
    report = perf.read_leaf(path, leaf_order=order)
    facts = status_board.read_leaf(path)
    sealed: dict[str, int] = {}
    for seq, kind, record in facts.extra_rows:
        if kind != status_board.SEND_SEALED_KIND:
            continue
        seal = record.get("send_seal")
        attempt = seal.get("attempt_id") if isinstance(seal, dict) else None
        if isinstance(attempt, str):
            sealed[attempt] = seq
    return _Leaf(path=path, report=report, facts=facts, sealed_seq=sealed)


def _day_of_seq(leaf: _Leaf, seq: int | None) -> str | None:
    """그 evidence seq 직전에 평가된 봉의 세션 날짜(``YYYYMMDD``).

    주문은 그 주문을 낸 결정 블록 **뒤**의 seq 로 적히므로 그 seq 이하의 마지막
    결정 기록이 그 주문의 봉이다 — ``export_symbols._bar_at_or_before`` 와 같은 도출.
    """
    bar = export_symbols._bar_at_or_before(leaf.records, seq)
    return None if bar is None else si.session_day_of(bar)


def _standing_absence(leaf: _Leaf) -> list[tuple[int, str]]:
    """``POSITION_CONTEXT_ABSENT`` 행을 ``(seq, 사유)`` 로, seq 순."""
    rows: list[tuple[int, str]] = []
    for seq, kind, record in leaf.facts.extra_rows:
        if kind != status_board.POSITION_CONTEXT_ABSENT_KIND:
            continue
        reason = record.get("reason")
        if isinstance(reason, str):
            rows.append((seq, reason))
    return sorted(rows)


def _absent_bars(leaf: _Leaf, day_key: str) -> Counter[str]:
    """그날 **포지션 값이 없는 채로** 결정이 돈 봉 수, 사유별.

    사유는 변할 때만 기록되므로(상태판 :func:`status_board.position_context_absence`
    의 SAFETY 줄) 행을 세지 않고, 봉마다 그때 서 있던 사유를 찾아 센다.
    """
    rows = _standing_absence(leaf)
    if not rows:
        return Counter()
    counts: Counter[str] = Counter()
    for record in leaf.records:
        if si.session_day_of(str(record["raw_event_id"])) != day_key:
            continue
        seq = int(record["evidence_seq"])
        standing = [reason for bound, reason in rows if bound <= seq]
        if not standing:
            continue
        reason = standing[-1]
        if reason != status_board.POSITION_PRESENT_REASON:
            counts[reason] += 1
    return counts


def _merge_day(into: dict[str, Any], row: dict[str, Any]) -> None:
    """같은 날의 다른 잎·종목 줄을 하나로. 손익은 모르는 줄이 하나라도 있으면 모름."""
    into["buy_fills"] += row["buy_fills"]
    into["sell_fills"] += row["sell_fills"]
    into["closed_round_trips"] += row["closed_round_trips"]
    into["wins"] += row["wins"]
    into["open_quantity_end"] = str(
        Decimal(into["open_quantity_end"]) + Decimal(row["open_quantity_end"])
    )
    if row["pnl_krw"] is None or into["pnl_krw"] is None:
        into["pnl_krw"] = None
    else:
        into["pnl_krw"] = str(Decimal(into["pnl_krw"]) + Decimal(row["pnl_krw"]))
    if row["pnl_basis"] is not None:
        into["bases"].add(row["pnl_basis"])


def _day_rows(symbols: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``perf`` 의 종목 문서들에서 날짜별 줄 하나씩."""
    rows: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        for row in symbol["days"]:
            current = rows.get(row["date"])
            if current is None:
                rows[row["date"]] = {
                    "buy_fills": row["buy_fills"],
                    "sell_fills": row["sell_fills"],
                    "closed_round_trips": row["closed_round_trips"],
                    "wins": row["wins"],
                    "pnl_krw": row["pnl_krw"],
                    "open_quantity_end": row["open_quantity_end"],
                    "bases": {
                        basis for basis in (row["pnl_basis"],) if basis is not None
                    },
                }
                continue
            _merge_day(current, row)
    return rows


def _unresolved_by_day(
    leaves: Sequence[_Leaf], symbols: Sequence[dict[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    """집계 밖 attempt 를 날짜별로 — 거래일이 없는 것은 그 주문을 낸 봉의 날로."""
    seq_by_attempt: dict[str, tuple[_Leaf, int]] = {}
    for leaf in leaves:
        for attempt_id, seq in leaf.sealed_seq.items():
            seq_by_attempt[attempt_id] = (leaf, seq)
    out: dict[str, list[dict[str, Any]]] = {}
    for symbol in symbols:
        for attempt in symbol["unresolved_attempts"]:
            day_key = attempt["trading_date"]
            if not isinstance(day_key, str) or not day_key:
                found = seq_by_attempt.get(str(attempt["attempt_id"]))
                day_key = None if found is None else _day_of_seq(found[0], found[1])
            if not isinstance(day_key, str) or not day_key:
                continue
            out.setdefault(day_key, []).append(
                {
                    "side": attempt["side"],
                    "qty": _num(attempt["quantity"]),
                    "limit_price": _num(attempt["order_price_krw"]),
                    "reason": (
                        f"{perf._attempt_cause(attempt)} · "
                        f"{perf._attempt_observation(attempt)}"
                    ),
                }
            )
    return out


def _rule_by_bar(bars_dir: Path | None, session_name: str | None) -> dict[str, str]:
    """내보낸 봉 문서의 봉 → 그 봉이 발화한 규칙 id.

    규칙 id 는 durable evidence 에 **없다**(``session_inputs.build_live_lineage``
    의 ``rule_id``: always null) — 유일하게 그것을 아는 기록이 이 문서다. 없으면
    빈 매핑이고, 그때 청산은 규칙별로 갈리지 않는다(지어내지 않는다).
    """
    if bars_dir is None or not session_name:
        return {}
    try:
        raw = json.loads(
            (bars_dir / export_bars.BARS_SUBDIR / f"{session_name}.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    bars = raw.get("bars") if isinstance(raw, dict) else None
    if not isinstance(bars, list):
        return {}
    out: dict[str, str] = {}
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        event_id, rule_id = bar.get("raw_event_id"), bar.get("decision_rule_id")
        if isinstance(event_id, str) and isinstance(rule_id, str) and rule_id:
            out[event_id] = rule_id
    return out


def _exits_by_rule(
    leaves: Sequence[_Leaf],
    *,
    day_key: str,
    exit_side: str,
    rule_by_bar: dict[str, str],
) -> dict[str, int]:
    """그날 닫힌 체결을 **닫은 규칙**별로. 규칙을 모르는 체결은 세지 않는다."""
    if not rule_by_bar:
        return {}
    counts: Counter[str] = Counter()
    for leaf in leaves:
        for fill in leaf.report.fills:
            if fill.trading_date != day_key or fill.side != exit_side:
                continue
            bar = export_symbols._bar_at_or_before(leaf.records, fill.order_seq)
            rule_id = None if bar is None else rule_by_bar.get(bar)
            if rule_id is not None:
                counts[rule_id] += 1
    return dict(sorted(counts.items()))


def _decisions(leaves: Sequence[_Leaf], day_key: str) -> dict[str, Any]:
    """그날 **결정된 제안**과 **봉인된 주문**의 수, 그리고 마지막 흐름 정지.

    둘을 따로 낸다 — 제안이 있고 전송이 0 인 tenant(선물 두 트리)는 «거래가 없었다»
    가 아니라 «주문에 이르지 못했다» 이고, 한 수로 합치면 그 사실이 사라진다.
    """
    proposals = 0
    sends = 0
    halt: dict[str, Any] | None = None
    for leaf in leaves:
        today = [
            record
            for record in leaf.records
            if si.session_day_of(str(record["raw_event_id"])) == day_key
        ]
        proposals += sum(
            1 for record in today if record["outcome_kind"] == si.PROPOSAL_KIND
        )
        sends += sum(
            1 for seq in leaf.sealed_seq.values() if _day_of_seq(leaf, seq) == day_key
        )
        block = export_symbols._halt_block(leaf.records, day_key, None)
        if block["last_flow"] is not None:
            halt = block["last_flow"]
    return {"proposals": proposals, "sends": sends, "halt": halt}


def _pnl_cells(row: dict[str, Any] | None, *, can_trade: bool) -> dict[str, Any]:
    """손익과 그 기준 — 체결 자리가 없는 tenant 의 손익은 0 이 아니라 ``None`` 이다."""
    if not can_trade:
        return {"pnl_krw": None, "pnl_has_limit_price_fallback": False}
    if row is None:
        return {"pnl_krw": 0, "pnl_has_limit_price_fallback": False}
    bases = row["bases"]
    return {
        "pnl_krw": _num(row["pnl_krw"]),
        "pnl_has_limit_price_fallback": bool(
            bases & {perf.BASIS_ORDER_PRICE, perf.BASIS_MIXED}
        ),
    }


def tenant_block(
    *,
    tenant: export_symbols.Tenant,
    roles: dict[str, dict[str, str]],
    tree_dir: Path,
    sessions: dict[str, status_board.TenantSession],
    days: Sequence[_dt.date],
    state_dir: Path,
    scfg: status_board.StreakConfig,
    bars_dir: Path | None,
) -> tuple[dict[str, Any], list[Note]]:
    """한 tenant 의 날짜 행과 합계, 그리고 잎을 읽지 못한 사유들."""
    role = _role_of(tenant, roles)
    can_trade = tenant.market == export_symbols.KIND_STOCK
    paths: list[Path] = []
    for day in days:
        session = sessions.get(day.strftime("%Y%m%d"))
        if session is not None and session.runner.data_leaf:
            candidate = Path(session.runner.data_leaf)
            if candidate not in paths:
                paths.append(candidate)
    fallback = export_symbols._leaf_path(state_dir, tenant)
    if fallback is not None and fallback not in paths and fallback.is_dir():
        paths.append(fallback)
    leaves = [_read_leaf(path, order=index) for index, path in enumerate(paths)]
    errors: list[Note] = []
    unreadable: str | None = None
    for leaf in leaves:
        if leaf.report.error is not None:
            gone = not (leaf.path / si.EVIDENCE_FILE_NAME).is_file()
            hint = (
                " (보관으로 옮겨진 잎일 수 있다 — `sts tos perf --leaf <보관 잎>` 로 읽는다)"
                if gone
                else ""
            )
            errors.append(
                Note(
                    f"{tenant.tree_id} 잎 {leaf.path.name}: 체결을 읽지 못했다 — "
                    f"{leaf.report.error}{hint}",
                    blocking=True,
                )
            )
            # SAFETY: 읽지 못한 tenant 의 손익을 0 으로, 그 날들을 «깨끗» 으로 적으면 운영자가 셀 수 없는 구간을 성과 0 과 무사고로 읽는다
            unreadable = (
                f"체결을 읽지 못했다({export_symbols._reduce_error(leaf.report.error)})"
                " — 이 tenant 의 손익과 깨끗한 날은 셀 수 없다"
            )
        elif leaf.facts.error is not None:
            errors.append(
                Note(
                    f"{tenant.tree_id} 잎 {leaf.path.name}: 결정 기록을 읽지 못했다 "
                    f"(결정·전송·포지션 사유가 비었다) — {leaf.facts.error}"
                )
            )
    document = perf.build_report([leaf.report for leaf in leaves])
    rows = _day_rows(document["symbols"])
    unresolved = _unresolved_by_day(leaves, document["symbols"])
    holding = _holding_by_day(rows, days)
    entry_side, exit_side = (
        (perf.SELL, perf.BUY) if tenant.direction == "SHORT" else (perf.BUY, perf.SELL)
    )
    # 선물 트리는 계약 코드를 선언하지 않는다(월물이 구른다) — 그날 돈 세션이 말한
    # 월물을 쓰고, 세션이 없으면 비운다(``export_symbols`` 와 같은 규칙).
    symbol = tenant.symbol
    for day in days:
        session = sessions.get(day.strftime("%Y%m%d"))
        if symbol is None and session is not None and session.runner.instrument:
            symbol = session.runner.instrument

    day_blocks: list[dict[str, Any]] = []
    for day in days:
        day_key = day.strftime("%Y%m%d")
        session = sessions.get(day_key)
        row = rows.get(day_key)
        boot, boot_reason = boot_result(session, scfg)
        fills = {perf.BUY: 0, perf.SELL: 0}
        if row is not None:
            fills = {perf.BUY: row["buy_fills"], perf.SELL: row["sell_fills"]}
        day_unresolved = unresolved.get(day_key, [])
        block = {
            "date": day.isoformat(),
            "boot": boot,
            "boot_reason": boot_reason,
            "entries": fills[entry_side],
            "exits": fills[exit_side],
            "round_trips": 0 if row is None else row["closed_round_trips"],
            "wins": 0 if row is None else row["wins"],
            **_pnl_cells(row, can_trade=can_trade and unreadable is None),
            "exits_by_rule": _exits_by_rule(
                leaves,
                day_key=day_key,
                exit_side=exit_side,
                rule_by_bar=_rule_by_bar(
                    bars_dir, None if session is None else session.name
                ),
            ),
            "holding_at_close": holding[day_key],
            "unresolved": day_unresolved,
            "position_absent": [
                {"reason": reason, "bars": bars}
                for reason, bars in sorted(_absent_bars_for(leaves, day_key).items())
            ],
            "decisions": _decisions(leaves, day_key),
        }
        day_blocks.append(block)

    clean = (
        []
        if unreadable is not None
        else [
            day
            for day in day_blocks
            if day["boot"] == BOOT_OK
            and day["holding_at_close"] == 0
            and not day["unresolved"]
        ]
    )
    known = [day["pnl_krw"] for day in day_blocks if day["pnl_krw"] is not None]
    return (
        {
            "tenant": tenant.tree_id,
            "symbol": symbol,
            "label": _label_of(tenant, roles),
            "role": role,
            "transport": transport_of(tree_dir),
            "error": unreadable,
            "days": day_blocks,
            "totals": {
                "round_trips": sum(day["round_trips"] for day in day_blocks),
                "wins": sum(day["wins"] for day in day_blocks),
                "pnl_krw": (
                    _num(str(sum((Decimal(str(v)) for v in known), Decimal(0))))
                    if can_trade and len(known) == len(day_blocks)
                    else None
                ),
                "days_clean": len(clean),
                "days_total": len(day_blocks),
            },
        },
        errors,
    )


def _holding_by_day(
    rows: dict[str, dict[str, Any]], days: Sequence[_dt.date]
) -> dict[str, int]:
    """그날 마감에 TOS 원장이 아는 미청산 수량.

    체결이 없는 날에는 ``perf`` 의 날짜 줄이 없다 — 그 날의 보유는 0 이 아니라 **직전
    체결 뒤 남아 있던 수량**이다. 0 으로 적으면 익일 보유가 조용히 사라진다.
    """
    ordered = sorted(rows.items())
    out: dict[str, int] = {}
    for day in days:
        day_key = day.strftime("%Y%m%d")
        prior = [row for date, row in ordered if date <= day_key]
        out[day_key] = _int(prior[-1]["open_quantity_end"]) if prior else 0
    return out


def _absent_bars_for(leaves: Sequence[_Leaf], day_key: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for leaf in leaves:
        counts += _absent_bars(leaf, day_key)
    return counts


def _sessions_by_tenant(
    *,
    cfg: status_board.BoardConfig,
    days: Sequence[_dt.date],
    today: _dt.date,
    proc_root: Path,
) -> dict[str, dict[str, status_board.TenantSession]]:
    """트리마다 ``{YYYYMMDD: 그날의 세션}`` — 상태판·종목 문서와 같은 고르기."""
    out: dict[str, dict[str, status_board.TenantSession]] = {}
    for day in days:
        day_key = day.strftime("%Y%m%d")
        found = export_symbols._sessions_by_tree(
            cfg, day_key, proc_root=proc_root if day == today else None
        )
        for tree_id, session in found.items():
            out.setdefault(tree_id, {})[day_key] = session
    return out


def build_document(
    *,
    cfg: status_board.BoardConfig,
    start: _dt.date,
    end: _dt.date,
    today: _dt.date,
    config_dir: Path,
    bars_dir: Path | None,
    roles_path: Path = TENANTS_FILE,
    env: dict[str, str] | None = None,
    proc_root: Path = Path("/proc"),
    tree_glob: str = export_symbols.TENANT_TREE_GLOB_ALL,
) -> tuple[dict[str, Any], list[Note]]:
    """``tos-days/1`` 문서와, 읽지 못한 잎의 사유들."""
    span = [
        start + _dt.timedelta(days=offset) for offset in range((end - start).days + 1)
    ]
    sessions = _sessions_by_tenant(cfg=cfg, days=span, today=today, proc_root=proc_root)
    roles = load_stock_roles(roles_path)
    pinned_sha, pin_path = pin_revision(env)

    tenants: list[dict[str, Any]] = []
    errors: list[Note] = []
    calendar_notes: list[Note] = []
    revisions: set[str] = set()
    for tenant in export_symbols.discover_tenants(
        config_dir=config_dir, tree_glob=tree_glob
    ):
        tree_dir = config_dir / tenant.tree_id
        days, calendar_error = trading_days(tree_dir, start, end)
        if calendar_error is not None:
            calendar_notes.append(
                Note(
                    f"{tenant.tree_id}: 캘린더를 읽지 못해 구간의 모든 날을 행으로 냈다"
                    f" — {calendar_error}"
                )
            )
        mine = sessions.get(tenant.tree_id, {})
        revisions |= {
            revision
            for revision in (session_revision(s) for s in mine.values())
            if revision is not None
        }
        block, leaf_errors = tenant_block(
            tenant=tenant,
            roles=roles,
            tree_dir=tree_dir,
            sessions=mine,
            days=days,
            state_dir=cfg.state_dir,
            scfg=cfg.clean_streak,
            bars_dir=bars_dir,
        )
        tenants.append(block)
        errors.extend(leaf_errors)

    sha = pinned_sha
    if sha is None and len(revisions) == 1:
        sha = next(iter(revisions))
    document: dict[str, Any] = {
        "schema": DAYS_SCHEMA,
        "generated_at": _dt.datetime.now(status_board.KST).isoformat(
            timespec="seconds"
        ),
        "window": {"from": start.isoformat(), "to": end.isoformat()},
        "revision": {
            "sha": sha,
            "pinned": pinned_sha is not None and not (revisions - {pinned_sha}),
        },
        "pnl_basis_note": PNL_BASIS_NOTE,
        "tenants": tenants,
    }
    # 마지막에 문서를 통째로 걸어 경로·계좌를 지운다 — 집계 밖 사유와 부팅 거부 사유는
    # 런타임·러너가 적은 자유 텍스트라 언제든 호스트 경로를 물고 올 수 있고, 이 문서는
    # 대시보드가 그대로 브라우저에 보낸다(``export_symbols`` 의 같은 이유).
    redacted = redact.redact_mapping(
        document,
        account_values=redact.account_values_from_env(),
        extra_paths=[str(cfg.state_dir), str(pin_path)],
    )
    return redacted, errors + calendar_notes


_HEADERS: tuple[tuple[str, int], ...] = (
    ("날짜", 10),
    ("부팅", 8),
    ("진입", 5),
    ("청산", 5),
    ("왕복", 5),
    ("승", 4),
    ("손익", 13),
    ("보유", 5),
    ("미해결", 7),
)


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _row(cells: Sequence[str]) -> str:
    out = []
    for index, (cell, (_, width)) in enumerate(zip(cells, _HEADERS, strict=True)):
        pad = " " * max(0, width - _width(cell))
        out.append(cell + pad if index < 2 else pad + cell)
    return "  ".join(out)


def _money(value: Any) -> str:
    if value is None:
        return "—"
    return f"{value:,}"


ROLE_LABELS = {
    ROLE_STRATEGY: "전략",
    ROLE_CANARY: "카나리아",
    ROLE_SIGNAL_ONLY: "신호만",
}


def _day_notes(day: dict[str, Any], *, role: str, transport: str | None) -> list[str]:
    """한 날 아래 펼치는 문장들 — 수로는 보이지 않는 것만."""
    lines: list[str] = []
    date = day["date"]
    if day["boot"] == BOOT_REFUSED:
        lines.append(f"    {date} 부팅 거부 — {day['boot_reason']}")
    elif day["boot"] == BOOT_NOT_RUN:
        lines.append(f"    {date} 세션이 돌지 않았다")
    elif day["boot_reason"]:
        lines.append(f"    {date} {day['boot_reason']}")
    rules = day["exits_by_rule"]
    if rules:
        counted = sum(rules.values())
        unknown = day["exits"] - counted
        tail = f" · 규칙 미상 {unknown}" if unknown > 0 else ""
        body = " · ".join(f"{rule} {count}" for rule, count in rules.items())
        lines.append(f"    {date} 청산 규칙: {body}{tail}")
    elif day["exits"]:
        lines.append(
            f"    {date} 청산 {day['exits']}건의 규칙 미상 — 내보낸 봉 문서가 없다"
            "(규칙 id 는 증거에 없다)"
        )
    decisions = day["decisions"]
    if decisions["proposals"] and not decisions["sends"]:
        halt = decisions["halt"]
        why = "" if halt is None else f" — {halt['reason']} ({halt['step']})"
        lines.append(
            f"    {date} 결정(제안) {decisions['proposals']} · 전송 0{why}"
            f" · 전송 {transport or '모름'} · 역할 {ROLE_LABELS.get(role, role)}"
        )
    for item in day["unresolved"]:
        lines.append(
            f"    {date} 미해결 {item['side']} {item['qty']}주 "
            f"@지정가 {_money(item['limit_price'])} — {item['reason']}"
        )
    for absent in day["position_absent"]:
        lines.append(
            f"    {date} 포지션 값 없음 {absent['reason']} {absent['bars']}봉 — "
            "그 동안 포지션을 읽는 규칙은 전부 거짓이다"
        )
    return lines


def clean_days(document: dict[str, Any]) -> tuple[int, int]:
    """«깨끗한 날 n / m» — 판정 대상(전략 tenant)의 행이 **모두** 깨끗한 날만 센다.

    tenant 마다의 수를 더하면 세 tenant 가 도는 날이 세 날로 세어진다. 판정은 구간의
    **날**에 대한 것이므로(계획 §0-1), 그 날의 전략 tenant 행이 전부 깨끗해야 한다.
    """
    by_date: dict[str, list[bool]] = {}
    for tenant in document["tenants"]:
        if tenant["role"] != ROLE_STRATEGY:
            continue
        for day in tenant["days"]:
            by_date.setdefault(day["date"], []).append(
                tenant["error"] is None
                and day["boot"] == BOOT_OK
                and day["holding_at_close"] == 0
                and not day["unresolved"]
            )
    return sum(1 for marks in by_date.values() if all(marks)), len(by_date)


def render_text(document: dict[str, Any], *, notes: Sequence[Note] = ()) -> str:
    """사람이 읽는 표 — 맨 위에 리비전 · 구간 · 깨끗한 날."""
    window = document["window"]
    revision = document["revision"]
    clean, total = clean_days(document)
    lines = [
        "sts tos day — tenant·날짜별 진입·청산·손익 (읽기 전용)",
        "",
        f"리비전: {revision['sha'] or '모름'}"
        f" ({'고정됨' if revision['pinned'] else '고정 안 됨'})",
        f"구간: {window['from']} ~ {window['to']} · 깨끗한 날 {clean} / {total}"
        " (전략 tenant 의 날)",
        f"손익: {document['pnl_basis_note']} · 서로 다른 전송의 손익은 더하지 않는다",
        "",
    ]
    for tenant in document["tenants"]:
        role = tenant["role"]
        lines.append(
            f"[{ROLE_LABELS.get(role, role)}] {tenant['tenant']}"
            f" · {tenant['symbol'] or '종목 모름'}"
            f"{' ' + tenant['label'] if tenant['label'] else ''}"
            f" · {tenant['transport'] or '전송 모름'}"
        )
        if tenant["error"]:
            lines.append(f"  ⚠ {tenant['error']}")
        lines.append(_row([name for name, _ in _HEADERS]))
        notes_lines: list[str] = []
        for day in tenant["days"]:
            lines.append(
                _row(
                    [
                        day["date"],
                        day["boot"],
                        str(day["entries"]),
                        str(day["exits"]),
                        str(day["round_trips"]),
                        str(day["wins"]),
                        _money(day["pnl_krw"])
                        + ("*" if day["pnl_has_limit_price_fallback"] else ""),
                        str(day["holding_at_close"]),
                        str(len(day["unresolved"])),
                    ]
                )
            )
            notes_lines.extend(
                _day_notes(day, role=role, transport=tenant["transport"])
            )
        totals = tenant["totals"]
        last = tenant["days"][-1] if tenant["days"] else None
        lines.append(
            _row(
                [
                    "합계",
                    f"깨끗 {totals['days_clean']}/{totals['days_total']}",
                    str(sum(day["entries"] for day in tenant["days"])),
                    str(sum(day["exits"] for day in tenant["days"])),
                    str(totals["round_trips"]),
                    str(totals["wins"]),
                    _money(totals["pnl_krw"]),
                    "0" if last is None else str(last["holding_at_close"]),
                    str(sum(len(day["unresolved"]) for day in tenant["days"])),
                ]
            )
        )
        lines.extend(notes_lines)
        lines.append("")
    lines.extend(_strategy_total_lines(document))
    if notes:
        lines.append("")
        lines.append("읽지 못한 것:")
        lines.extend(f"  {'✗' if note.blocking else '·'} {note.text}" for note in notes)
    return "\n".join(lines) + "\n"


def _strategy_total_lines(document: dict[str, Any]) -> list[str]:
    """전략 tenant 만의 합계 — 카나리아 · 신호만은 빼고, 전송별로 따로 더한다."""
    by_transport: dict[str, dict[str, Any]] = {}
    for tenant in document["tenants"]:
        if tenant["role"] != ROLE_STRATEGY:
            continue
        transport = tenant["transport"] or "전송 모름"
        bucket = by_transport.setdefault(
            transport,
            {
                "round_trips": 0,
                "wins": 0,
                "pnl": Decimal(0),
                "known": True,
                "clean": 0,
                "days": 0,
            },
        )
        totals = tenant["totals"]
        bucket["round_trips"] += totals["round_trips"]
        bucket["wins"] += totals["wins"]
        bucket["clean"] += totals["days_clean"]
        bucket["days"] += totals["days_total"]
        if totals["pnl_krw"] is None:
            bucket["known"] = False
        else:
            bucket["pnl"] += Decimal(str(totals["pnl_krw"]))
    if not by_transport:
        return ["전략 tenant 합계: (없음)"]
    lines = []
    for transport, bucket in sorted(by_transport.items()):
        pnl = _money(_num(str(bucket["pnl"]))) if bucket["known"] else "모름"
        lines.append(
            f"전략 합계 ({transport}): 왕복 {bucket['round_trips']} · 승 "
            f"{bucket['wins']} · 손익 {pnl} · 깨끗한 날 {bucket['clean']}"
            f" / {bucket['days']}"
        )
    lines.append("  (카나리아 · 신호만 tenant 는 이 합계에서 뺀다)")
    return lines


def _window(
    date_from: str | None, date_to: str | None, today: _dt.date
) -> tuple[_dt.date, _dt.date]:
    end = _dt.date.fromisoformat(date_to) if date_to else today
    start = (
        _dt.date.fromisoformat(date_from)
        if date_from
        else end - _dt.timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    )
    if start > end:
        raise ValueError(f"--from {start} 가 --to {end} 보다 늦다")
    return start, end


def day_report(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    state_dir: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    config_dir: Path | None = None,
    bars_dir: Path | None = None,
    roles_path: Path = TENANTS_FILE,
    proc_root: Path = Path("/proc"),
    tree_glob: str = export_symbols.TENANT_TREE_GLOB_ALL,
) -> tuple[dict[str, Any], list[Note]]:
    """설정을 읽어 문서를 만든다 — ``run`` 과 ``export_days`` 가 같은 길을 쓴다."""
    cfg = status_board.load_config(config_path)
    if state_dir is not None:
        cfg = status_board.BoardConfig(
            **{**cfg.__dict__, "state_dir": status_board.expand_path(state_dir)}
        )
    today = status_board.today_kst()
    start, end = _window(date_from, date_to, today)
    resolved_bars = bars_dir
    if resolved_bars is None:
        try:
            resolved_bars = export_bars.default_out_dir()
        except ExportRefusal:
            resolved_bars = None
    return build_document(
        cfg=cfg,
        start=start,
        end=end,
        today=today,
        config_dir=config_dir or (REPO_ROOT / "config" / "tos_runtime"),
        bars_dir=resolved_bars,
        roles_path=roles_path,
        proc_root=proc_root,
        tree_glob=tree_glob,
    )


def run(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    state_dir: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    config_dir: Path | None = None,
    bars_dir: Path | None = None,
    as_json: bool = False,
) -> tuple[str, int]:
    """(출력, 종료코드). **체결을** 읽지 못한 잎이 있으면 1 — 판정이 아니라 읽기 결과다."""
    document, notes = day_report(
        config_path=config_path,
        state_dir=state_dir,
        date_from=date_from,
        date_to=date_to,
        config_dir=config_dir,
        bars_dir=bars_dir,
    )
    text = (
        json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        if as_json
        else render_text(document, notes=notes)
    )
    return text, (1 if any(note.blocking for note in notes) else 0)


def document_path(out_dir: Path) -> Path:
    """문서가 놓일 자리."""
    return out_dir / DAYS_SUBDIR / DOCUMENT_NAME


def export_days(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    out_dir: Path | None = None,
    state_dir: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    config_dir: Path | None = None,
    bars_dir: Path | None = None,
) -> Path:
    """문서를 만들어 ``export-symbols`` 와 같은 디렉터리에 쓰고, 그 자리를 돌려준다."""
    destination = export_bars.default_out_dir() if out_dir is None else out_dir
    document, _ = day_report(
        config_path=config_path,
        state_dir=state_dir,
        date_from=date_from,
        date_to=date_to,
        config_dir=config_dir,
        bars_dir=bars_dir,
    )
    path = document_path(destination)
    try:
        export_bars._write_atomically(
            path, json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n"
        )
    except OSError as exc:
        raise ExportRefusal(f"{path}: 거래 일지 문서를 쓰지 못했다: {exc}") from exc
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools.tos_cp3.day_report",
        description="tenant·날짜별 진입·청산·손익·보유·미해결을 한 표로(읽기 전용).",
    )
    parser.add_argument("--config", type=Path, default=status_board.DEFAULT_CONFIG_PATH)
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--from", dest="date_from", default=None, help="YYYY-MM-DD")
    parser.add_argument("--to", dest="date_to", default=None, help="YYYY-MM-DD")
    parser.add_argument(
        "--bars-dir",
        default=None,
        help=f"내보낸 봉 문서 루트 (기본: ${export_bars.PROJECTION_DIR_ENV})",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--export",
        action="store_true",
        help="표 대신 문서를 내보내기 디렉터리에 쓴다(sts tos export-days)",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help=f"--export 의 대상 루트 (기본: ${export_bars.PROJECTION_DIR_ENV})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    bars_dir = None if args.bars_dir is None else Path(args.bars_dir)
    try:
        if args.export:
            path = export_days(
                config_path=args.config,
                out_dir=None if args.out_dir is None else Path(args.out_dir),
                state_dir=args.state_dir,
                date_from=args.date_from,
                date_to=args.date_to,
                bars_dir=bars_dir,
            )
            print(f"wrote {path}")
            return 0
        text, code = run(
            config_path=args.config,
            state_dir=args.state_dir,
            date_from=args.date_from,
            date_to=args.date_to,
            bars_dir=bars_dir,
            as_json=args.json,
        )
    except (ExportRefusal, ValueError, OSError) as exc:
        print(f"day refused: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
