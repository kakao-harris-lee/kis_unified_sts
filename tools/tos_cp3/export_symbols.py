#!/usr/bin/env python3
"""tenant 마다 오늘 한 줄 — 매수 · 매도 · 보유 · 손익 · 마지막 차단 사유를 JSON 으로."""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import (  # noqa: E402
    export_bars,
    perf,
    redact,
    status_board,
)
from tools.tos_cp3 import session_inputs as si  # noqa: E402
from tools.tos_cp3.inspect_session import (  # noqa: E402
    TENANT_DATA_PARENT_SUFFIX,
)

__all__ = [
    "DOCUMENT_NAME",
    "ExportRefusal",
    "HOLDING_BASIS",
    "KIND_FUTURES",
    "KIND_STOCK",
    "ORDER_BAR_TIME_BASIS",
    "SYMBOLS_SCHEMA_VERSION",
    "SYMBOLS_SUBDIR",
    "TENANT_TREE_GLOB_ALL",
    "Tenant",
    "build_document",
    "default_out_dir",
    "discover_tenants",
    "document_path",
    "export_symbols",
    "main",
    "symbol_row",
]

SYMBOLS_SUBDIR = "symbols"

DOCUMENT_NAME = "today.json"

SYMBOLS_SCHEMA_VERSION = 1

RENDER_MANIFEST_NAME = "RENDER.yaml"

HOLDING_BASIS = "TOS_LEDGER_FIFO_OPEN_LOTS"

ORDER_BAR_TIME_BASIS = "ORDER_BAR"

TENANT_TREE_GLOB_ALL = "cp3-setup-d-*"

KIND_STOCK = "stock"
KIND_FUTURES = "futures"

ExportRefusal = export_bars.ExportRefusal

BUY, SELL = perf.BUY, perf.SELL

_EMPTY_SIDE: dict[str, Any] = {"fills": 0, "quantity": "0", "last": None}

_NO_SIDE: dict[str, Any] = {"fills": None, "quantity": None, "last": None}


@dataclass(frozen=True)
class Tenant:
    """한 tenant 트리가 선언한 자기 자신 — 트리 이름 · 시장 · 방향 · 종목."""

    tree_id: str
    symbol: str | None
    market: str
    direction: str | None


def default_out_dir() -> Path:
    """``export_bars`` 와 **같은** 목적지 규약 — 두 문서가 다른 mount 로 갈라지지 않게."""
    return export_bars.default_out_dir()


def document_path(out_dir: Path) -> Path:
    """문서가 놓일 자리."""
    return out_dir / SYMBOLS_SUBDIR / DOCUMENT_NAME


def discover_tenants(
    *, config_dir: Path, tree_glob: str = TENANT_TREE_GLOB_ALL
) -> list[Tenant]:
    """tenant 트리마다 ``(tree_id, 종목, 시장, 방향)``, 트리 이름 순."""
    import yaml

    tenants: list[Tenant] = []
    for tree in sorted(config_dir.glob(tree_glob)):
        if not tree.is_dir():
            continue
        manifest = tree / RENDER_MANIFEST_NAME
        try:
            raw = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise ExportRefusal(
                f"{manifest}: 렌더 매니페스트를 읽지 못했다 — {exc}"
            ) from exc
        if not isinstance(raw, dict):
            raise ExportRefusal(f"{manifest}: 최상위가 매핑이 아니다")
        tree_id = raw.get("tree_id")
        market = raw.get("market")
        instrument = raw.get("instrument")
        symbol = instrument.get("pattern") if isinstance(instrument, dict) else None
        direction = raw.get("direction")
        declared = direction.get("value") if isinstance(direction, dict) else None
        if not isinstance(tree_id, str) or not tree_id:
            raise ExportRefusal(f"{manifest}: 'tree_id' 가 없다")
        if not isinstance(market, str) or not market:
            raise ExportRefusal(f"{manifest}: 'market' 이 없다 — 줄의 종류를 모른다")
        if market == KIND_STOCK and (not isinstance(symbol, str) or not symbol):
            raise ExportRefusal(f"{manifest}: 'instrument.pattern' 이 없다")
        tenants.append(
            Tenant(
                tree_id=tree_id,
                symbol=symbol if isinstance(symbol, str) and symbol else None,
                market=market,
                direction=declared if isinstance(declared, str) and declared else None,
            )
        )
    return tenants


def _leaf_path(state_dir: Path, tenant: Tenant) -> Path | None:
    """세션이 없는 날의 잎 자리 — ``inspect_session.resolve_session`` 과 같은 도출."""
    # SAFETY: 잎 부모의 자식을 훑어 «하나뿐이면 그것» 으로 고르지 않는다 — 월물이 구르면 자식이 둘이 되고, 그때 고른 하나는 조용히 지난 월물일 수 있다
    if tenant.symbol is None:
        return None
    return state_dir / f"{tenant.tree_id}{TENANT_DATA_PARENT_SUFFIX}" / tenant.symbol


def _reduce_error(error: str) -> str:
    """잎을 읽지 못한 사유를, 호스트 경로 없이."""
    head = error.split(":", 1)[0].strip()
    if not head or not head.replace("_", "").isalnum():
        return "UNKNOWN"
    return head


def _kst_bar_start(raw_event_id: str | None) -> _dt.datetime | None:
    """봉 id 가 가리키는 KST 시작 시각. 읽히지 않으면 ``None`` — 지어내지 않는다."""
    if raw_event_id is None:
        return None
    try:
        stamp = raw_event_id.split(si._RAW_EVENT_ID_SEPARATOR, 1)[1]
        start = _dt.datetime.strptime(stamp, si._RAW_EVENT_ID_STAMP_FORMAT)
    except (IndexError, ValueError):
        return None
    return start.astimezone(status_board.KST)


def _kst_bar_time(raw_event_id: str | None) -> str | None:
    """봉 id 의 KST ``HH:MM``. 읽히지 않으면 ``None`` — 시각을 지어내지 않는다."""
    start = _kst_bar_start(raw_event_id)
    return None if start is None else start.strftime("%H:%M")


def _bar_at_or_before(records: Sequence[dict[str, Any]], seq: int | None) -> str | None:
    """``seq`` 직전에 마지막으로 평가된 봉의 id."""
    if seq is None:
        return None
    before = [r for r in records if int(r["evidence_seq"]) <= seq]
    return str(before[-1]["raw_event_id"]) if before else None


def _last_fill_block(
    fill: perf.Fill, records: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """체결 한 건 — 가격 기준은 ``perf`` 의 것을 그대로, 시각은 주문 봉."""
    document = perf._fill_document(fill, fill.quantity)
    bar = _bar_at_or_before(records, fill.order_seq)
    time_kst = _kst_bar_time(bar)
    return {
        "quantity": document["quantity"],
        "order_price_krw": document["order_price_krw"],
        "execution_price_krw": document["execution_price_krw"],
        "price_basis": document["price_basis"],
        "broker_execution_id": document["broker_execution_id"],
        "time_kst": time_kst,
        "time_basis": None if time_kst is None else ORDER_BAR_TIME_BASIS,
    }


def _side_block(
    fills: Sequence[perf.Fill], side: str, records: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """한 방향의 오늘 체결 — 건수 · 수량 합 · 마지막 한 건."""
    mine = [fill for fill in fills if fill.side == side]
    if not mine:
        return dict(_EMPTY_SIDE)
    return {
        "fills": len(mine),
        "quantity": perf._num(sum((fill.quantity for fill in mine), Decimal(0))),
        "last": _last_fill_block(mine[-1], records),
    }


def _halt_block(
    records: Sequence[dict[str, Any]], day_key: str, error: str | None
) -> dict[str, Any]:
    """오늘 무엇이 막았나 — 마지막 흐름 정지와 마지막 보류, 그리고 사유 분포."""
    if error is not None:
        return {
            "error": error,
            "last_flow": None,
            "last_withheld": None,
            "flow_counts": {},
        }
    today = [
        record
        for record in records
        if si.session_day_of(str(record["raw_event_id"])) == day_key
    ]
    flow = [r for r in today if r.get("flow_halt_reason") is not None]
    withheld = [
        r
        for r in today
        if r["outcome_kind"] == si.NO_OUTCOME_KIND
        and r.get("pipeline_halt_reason") is not None
    ]
    counts = Counter(str(r["flow_halt_reason"]) for r in flow)
    return {
        "error": None,
        "last_flow": (
            None
            if not flow
            else {
                "reason": str(flow[-1]["flow_halt_reason"]),
                "step": (
                    None
                    if flow[-1].get("flow_halt_step") is None
                    else str(flow[-1]["flow_halt_step"])
                ),
                "time_kst": _kst_bar_time(str(flow[-1]["raw_event_id"])),
            }
        ),
        "last_withheld": (
            None
            if not withheld
            else {
                "reason": str(withheld[-1]["pipeline_halt_reason"]),
                "step": str(withheld[-1]["evidence_kind"]),
                "time_kst": _kst_bar_time(str(withheld[-1]["raw_event_id"])),
            }
        ),
        "flow_counts": dict(sorted(counts.items())),
    }


ATTEMPT_LABELS = {
    perf.STATUS_UNRESOLVED: "미해결",
    perf.STATUS_NO_FILL: "비체결 종료",
}

_EMPTY_DAY: dict[str, Any] = {
    "pnl_krw": "0",
    "pnl_basis": None,
    "closed_round_trips": 0,
    "wins": 0,
    "buy_fills": 0,
    "sell_fills": 0,
    "quantity_bought": "0",
    "quantity_sold": "0",
}


def _attempt_block(attempt: dict[str, Any]) -> dict[str, Any]:
    """집계 밖 attempt 한 건 — ``sts tos perf`` 의 «집계 밖» 줄과 같은 말로."""
    status = str(attempt["status"])
    return {
        "status": status,
        "status_label": ATTEMPT_LABELS.get(status, status),
        "side": attempt["side"],
        "quantity": attempt["quantity"],
        "order_price_krw": attempt["order_price_krw"],
        "broker_execution_id": attempt["broker_execution_id"],
        "trading_date": attempt["trading_date"],
        "reason": perf._attempt_cause(attempt),
        "observation": perf._attempt_observation(attempt),
    }


def _pnl_block(symbol_document: dict[str, Any] | None, day_key: str) -> dict[str, Any]:
    """한 종목의 손익 — 오늘과 **누적**, 그리고 집계 밖 주문."""
    block: dict[str, Any] = {
        "today": dict(_EMPTY_DAY),
        "cumulative": {**_EMPTY_DAY, "open_quantity": "0", "open_lots": 0},
        "unresolved": {"count": 0, "attempts": []},
    }
    if symbol_document is None:
        return block
    day = next((row for row in symbol_document["days"] if row["date"] == day_key), None)
    if day is not None:
        block["today"] = {key: day[key] for key in _EMPTY_DAY}
    totals = symbol_document["totals"]
    block["cumulative"] = {
        **{key: totals[key] for key in _EMPTY_DAY},
        "open_quantity": totals["open_quantity"],
        "open_lots": len(symbol_document["open_lots"]),
    }
    attempts = [_attempt_block(a) for a in symbol_document["unresolved_attempts"]]
    block["unresolved"] = {"count": len(attempts), "attempts": attempts}
    return block


def _session_block(session: status_board.TenantSession | None) -> dict[str, Any]:
    """오늘의 세션 — 없으면 ``status`` 가 ``None`` 이다(«오늘 시작 안 함»)."""
    if session is None:
        return {
            "name": None,
            "status": None,
            "boot_at": None,
            "end_at": None,
            "run_rc": None,
        }
    runner = session.runner
    return {
        "name": session.name,
        "status": session.status,
        "boot_at": status_board._hhmmss(runner.boot_at) if runner.boot_at else None,
        "end_at": status_board._hhmmss(runner.end_at) if runner.end_at else None,
        "run_rc": runner.run_rc,
    }


def symbol_row(
    tenant: Tenant,
    *,
    leaf_path: Path | None,
    session: status_board.TenantSession | None,
    day_key: str,
    symbol: str | None = None,
) -> dict[str, Any]:
    """한 tenant 의 줄. 잎을 읽지 못해도 줄은 난다 — 사유를 적고 나머지를 비운다."""
    # SAFETY: 판단 전용 tenant 의 체결 자리는 ``0`` 이 아니라 ``None`` 이다 — 0 으로 그리면 «오늘 아무것도 안 샀다» 로 읽힌다
    decision_only = tenant.market != KIND_STOCK
    row: dict[str, Any] = {
        "symbol": symbol if symbol is not None else tenant.symbol,
        "tree_id": tenant.tree_id,
        "kind": tenant.market,
        "direction": tenant.direction,
        "decision_only": decision_only,
        "session": _session_block(session),
        "buy": dict(_NO_SIDE if decision_only else _EMPTY_SIDE),
        "sell": dict(_NO_SIDE if decision_only else _EMPTY_SIDE),
        "holding": {"quantity": None, "lots": None, "basis": HOLDING_BASIS},
        # SAFETY: 읽기 전까지는 «모름» 이다 — 잎을 열지 못한 줄에 0 원을 적으면 «오늘 본전» 으로 읽힌다
        "pnl": None,
        "halt": {
            "error": None,
            "last_flow": None,
            "last_withheld": None,
            "flow_counts": {},
        },
        "ticks": None,
        "error": None,
    }
    if leaf_path is None:
        return row

    if not decision_only:
        leaf = perf.read_leaf(leaf_path)
        if leaf.error is not None:
            row["error"] = _reduce_error(leaf.error)
            row["halt"]["error"] = row["error"]
            return row

        document = perf.build_report([leaf])
        symbols = document["symbols"]
        measured = symbols[0] if symbols else None
        row["holding"]["quantity"] = (
            measured["totals"]["open_quantity"] if measured else "0"
        )
        row["holding"]["lots"] = len(measured["open_lots"]) if measured else 0
        row["pnl"] = _pnl_block(measured, day_key)
        today_fills = [fill for fill in leaf.fills if fill.trading_date == day_key]
    else:
        today_fills = []

    facts = status_board.read_leaf(leaf_path)
    records: list[dict[str, Any]] = []
    halt_error: str | None = None
    if facts.error is not None or facts.records is None:
        halt_error = _reduce_error(facts.error or "UNKNOWN")
    else:
        records = facts.records
        row["ticks"] = sum(
            1
            for record in records
            if si.session_day_of(str(record["raw_event_id"])) == day_key
        )

    if not decision_only:
        row["buy"] = _side_block(today_fills, BUY, records)
        row["sell"] = _side_block(today_fills, SELL, records)
    row["halt"] = _halt_block(records, day_key, halt_error)
    return row


def _sessions_by_tree(
    cfg: status_board.BoardConfig, day_key: str, *, proc_root: Path | None
) -> dict[str, status_board.TenantSession]:
    """그날 돈 tenant 세션을 트리별로 하나씩 — 같은 날 여러 번 돌았으면 마지막 것."""
    root = cfg.state_dir / cfg.tenant_sessions_subdir
    sessions: dict[str, status_board.TenantSession] = {}
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return sessions
    for path in entries:
        if not path.is_dir():
            continue
        matched = status_board._SESSION_DIR_RE.match(path.name)
        if matched is None or matched.group("day") != day_key:
            continue
        session = status_board.read_tenant_session(
            path, leaves={}, cfg=cfg, proc_root=proc_root, with_store=False
        )
        tree_id = session.runner.tree_id
        if tree_id is None:
            continue
        prior = sessions.get(tree_id)
        if prior is None or (session.runner.first_ts or "", session.name) > (
            prior.runner.first_ts or "",
            prior.name,
        ):
            sessions[tree_id] = session
    return sessions


def build_document(
    *,
    cfg: status_board.BoardConfig,
    day: _dt.date,
    today: _dt.date,
    config_dir: Path,
    proc_root: Path = Path("/proc"),
    tree_glob: str = TENANT_TREE_GLOB_ALL,
) -> dict[str, Any]:
    """tenant 줄 문서. pid 생존은 ``day == today`` 일 때만 본다(상태판과 같은 규칙)."""
    day_key = day.strftime("%Y%m%d")
    sessions = _sessions_by_tree(
        cfg, day_key, proc_root=proc_root if day == today else None
    )
    rows = []
    for tenant in discover_tenants(config_dir=config_dir, tree_glob=tree_glob):
        session = sessions.get(tenant.tree_id)
        leaf_path = (
            Path(session.runner.data_leaf)
            if session is not None and session.runner.data_leaf
            else _leaf_path(cfg.state_dir, tenant)
        )
        rows.append(
            symbol_row(
                tenant,
                leaf_path=leaf_path,
                session=session,
                day_key=day_key,
                symbol=(
                    tenant.symbol
                    if tenant.symbol is not None
                    else (None if session is None else session.runner.instrument)
                ),
            )
        )
    document = {
        "schema_version": SYMBOLS_SCHEMA_VERSION,
        "date": day.isoformat(),
        "generated_kst": _dt.datetime.now(status_board.KST).isoformat(
            timespec="seconds"
        ),
        "holding_basis": HOLDING_BASIS,
        "symbols": rows,
    }
    # SAFETY: 문서를 통째로 걸어 경로 · 계좌를 지운다 — 키를 고르는 방식은 필드가 하나 늘 때마다 조용히 새는 길을 만든다(#1179 리뷰에서 상태판이 실제로 그랬다)
    return redact.redact_mapping(
        document,
        account_values=redact.account_values_from_env(),
        extra_paths=[str(cfg.state_dir)],
    )


def export_symbols(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    out_dir: Path | None = None,
    state_dir: str | None = None,
    date: str | None = None,
    config_dir: Path | None = None,
    tree_glob: str = TENANT_TREE_GLOB_ALL,
    proc_root: Path = Path("/proc"),
) -> Path:
    """문서를 만들어 쓰고, 어디에 놓였는지 돌려준다."""
    destination_root = default_out_dir() if out_dir is None else out_dir
    cfg = status_board.load_config(config_path)
    if state_dir is not None:
        cfg = status_board.BoardConfig(
            **{**cfg.__dict__, "state_dir": status_board.expand_path(state_dir)}
        )
    today = status_board.today_kst()
    day = _dt.date.fromisoformat(date) if date else today
    document = build_document(
        cfg=cfg,
        day=day,
        today=today,
        config_dir=config_dir or (REPO_ROOT / "config" / "tos_runtime"),
        proc_root=proc_root,
        tree_glob=tree_glob,
    )
    path = document_path(destination_root)
    try:
        export_bars._write_atomically(
            path, json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n"
        )
    except OSError as exc:
        raise ExportRefusal(f"{path}: 종목 문서를 쓰지 못했다: {exc}") from exc
    return path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools.tos_cp3.export_symbols",
        description=(
            "종목마다 오늘의 매수 · 매도 · 보유 · 마지막 차단 사유를, 대시보드가 "
            "읽기 전용으로 bind-mount 한 디렉터리에 JSON 으로 내보낸다."
        ),
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help=f"대상 루트 (기본: ${export_bars.PROJECTION_DIR_ENV})",
    )
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (기본: 오늘 KST)")
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--config", type=Path, default=status_board.DEFAULT_CONFIG_PATH)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """종목 문서를 내보낸다. 성공 ``0``, 거부 ``2``."""
    args = _parser().parse_args(argv)
    try:
        path = export_symbols(
            config_path=args.config,
            out_dir=None if args.out_dir is None else Path(args.out_dir),
            state_dir=args.state_dir,
            date=args.date,
        )
    except (ExportRefusal, ValueError, OSError) as exc:
        print(f"export-symbols refused: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
