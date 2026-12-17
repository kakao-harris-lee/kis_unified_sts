#!/usr/bin/env python3
"""상태판 한 장을 ``/tos`` 가 읽는 JSON 으로 — 지금 괜찮은가, 무엇이 막혔나."""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import export_bars, redact, status_board  # noqa: E402

__all__ = [
    "DOCUMENT_NAME",
    "ExportRefusal",
    "STATUS_SCHEMA_VERSION",
    "STATUS_SUBDIR",
    "build_document",
    "default_out_dir",
    "document_path",
    "export_status",
    "main",
]

STATUS_SUBDIR = "status"

DOCUMENT_NAME = "board.json"

STATUS_SCHEMA_VERSION = 1

ExportRefusal = export_bars.ExportRefusal

BOOTPROOF_OK = status_board.BOOTPROOF_OK

_PAPER_REPORT_KEYS = (
    "verdict",
    "exit_code",
    "stop_reason",
    "started_kst",
    "ended_kst",
    "events_consumed",
    "stale_withheld",
    "stale_ratio",
)


def default_out_dir() -> Path:
    """``export_bars`` 와 **같은** 목적지 규약 — 세 문서가 다른 mount 로 갈라지지 않게."""
    return export_bars.default_out_dir()


def document_path(out_dir: Path) -> Path:
    """문서가 놓일 자리."""
    return out_dir / STATUS_SUBDIR / DOCUMENT_NAME


def _boot_ok(bootproof: Any) -> bool | None:
    """boot proof 한 줄의 판정만 — 문장은 커밋 revision 을 담으므로 싣지 않는다."""
    # SAFETY: 줄이 없으면 ``None`` 이다 — ``False``(줄은 있는데 OK 가 아니다)와 같게 그리면 «아직 안 떴다» 와 «뜨다 실패했다» 가 한 칸이 된다
    if not isinstance(bootproof, str) or not bootproof:
        return None
    return BOOTPROOF_OK in bootproof


def _clock(stamp: Any) -> str | None:
    """로그 스탬프의 ``HH:MM:SS``, 없으면 ``None``."""
    # SAFETY: ``status_board._hhmmss`` 를 쓰지 않는다 — 그 표 렌더러의 «—» 가 문서에 실리면 페이지가 그것을 시각 문자열로 받는다(세션이 뜨지 못한 날이 정확히 이 경우다)
    if not isinstance(stamp, str) or not stamp:
        return None
    rendered = status_board._hhmmss(stamp)
    return None if rendered == status_board._hhmmss(None) else rendered


def _tenant_row(session: Any) -> dict[str, Any]:
    """한 tenant 세션 — 화면이 그리는 것만. digest · 커밋 · 계수 블록은 뺀다."""
    store = session.get("store") or {}
    return {
        "name": session.get("name"),
        "label": session.get("label"),
        "tree_id": session.get("tree_id"),
        "market": session.get("market"),
        "direction": session.get("direction"),
        "instrument": session.get("instrument"),
        "status": session.get("status"),
        "run_alive": session.get("run_alive"),
        "producer_alive": session.get("producer_alive"),
        "boot_at": _clock(session.get("boot_at")),
        "end_at": _clock(session.get("end_at")),
        "run_rc": session.get("run_rc"),
        "producer_rc": session.get("producer_rc"),
        "ticks": store.get("ticks") if isinstance(store, dict) else None,
        "exit_evaluability": (
            store.get("exit_evaluability") if isinstance(store, dict) else None
        ),
        "risk_stage_proof": (
            store.get("risk_stage_proof") if isinstance(store, dict) else None
        ),
        "broker_flat_release": (
            store.get("broker_flat_release") if isinstance(store, dict) else None
        ),
        "issues": list(session.get("issues") or []),
    }


def _streak_row(streak: Any) -> dict[str, Any]:
    """깨끗한 날 누적 한 트리 — ``calendar`` 는 호스트 경로라 빼고 판 이름만 남긴다."""
    return {
        "label": streak.get("label"),
        "days": streak.get("days"),
        "target_days": streak.get("target_days"),
        "window_days": streak.get("window_days"),
        "met": streak.get("met"),
        "start": streak.get("start"),
        "window_start": streak.get("window_start"),
        "pending": streak.get("pending"),
        "broke_on": streak.get("broke_on"),
        "broke_reason": streak.get("broke_reason"),
        "calendar_version": streak.get("calendar_version"),
        "error": streak.get("error"),
    }


def _paper_block(paper: Any) -> dict[str, Any]:
    """상주 paper 세션 — 살아 있나, 어떻게 끝났나, 그리고 그 자신의 이슈."""
    report = paper.get("report")
    return {
        "session": paper.get("session"),
        "live_check": paper.get("live_check"),
        "runtime_alive": paper.get("runtime_alive"),
        "driver_alive": paper.get("driver_alive"),
        "boot_ok": _boot_ok(paper.get("bootproof")),
        "report": (
            None
            if not isinstance(report, dict)
            else {key: report.get(key) for key in _PAPER_REPORT_KEYS}
        ),
        "issues": [
            {"level": level, "text": text} for level, text in paper.get("issues") or []
        ],
    }


def build_document(
    board: dict[str, Any],
    *,
    state_dir: str | None = None,
    account_values: Iterable[str] | None = None,
) -> dict[str, Any]:
    """상태판 JSON 에서 화면이 읽을 것만, **경로와 계좌를 지워서**."""
    # SAFETY: 마지막 줄이 :func:`redact.redact_document` 다 — 위에서 고른 키 목록이 아니라 문서 전체가 지워지므로, 나중에 필드를 더하는 사람이 지우는 것을 잊어도 새지 않는다
    issues = [dict(issue) for issue in board.get("issues") or []]
    document = _select(board, issues)
    return redact.redact_mapping(
        document,
        account_values=(
            redact.account_values_from_env()
            if account_values is None
            else account_values
        ),
        extra_paths=[state_dir] if state_dir else [],
    )


def _select(board: dict[str, Any], issues: list[dict[str, Any]]) -> dict[str, Any]:
    """화면이 읽는 키만 고른 문서(아직 지우기 전)."""
    return {
        "schema_version": STATUS_SCHEMA_VERSION,
        "date": board.get("date"),
        "generated_kst": board.get("generated_kst"),
        "tenants": [_tenant_row(s) for s in board.get("tenant_sessions") or []],
        "clean_streak": [_streak_row(t) for t in board.get("clean_streak") or []],
        "paper": _paper_block(board.get("paper") or {}),
        "account_risk": board.get("account_risk"),
        "issues": issues,
        "blocked": sum(1 for i in issues if i.get("level") == status_board.BLOCK),
        "checks": sum(1 for i in issues if i.get("level") == status_board.WARN),
        "levels": {"blocked": status_board.BLOCK, "check": status_board.WARN},
    }


def export_status(
    *,
    config_path: Path = status_board.DEFAULT_CONFIG_PATH,
    out_dir: Path | None = None,
    state_dir: str | None = None,
    date: str | None = None,
    proc_root: Path = Path("/proc"),
) -> Path:
    """상태판을 읽어 문서를 쓰고, 어디에 놓였는지 돌려준다."""
    destination_root = default_out_dir() if out_dir is None else out_dir
    cfg = status_board.load_config(config_path)
    if state_dir is not None:
        cfg = status_board.BoardConfig(
            **{**cfg.__dict__, "state_dir": status_board.expand_path(state_dir)}
        )
    today = status_board.today_kst()
    day = _dt.date.fromisoformat(date) if date else today
    board = status_board.build_board(
        cfg,
        day=day,
        today=today,
        proc_root=proc_root,
        account_risk=status_board.AccountRiskPaths(),
    )
    document = build_document(board, state_dir=str(cfg.state_dir))
    path = document_path(destination_root)
    try:
        export_bars._write_atomically(
            path, json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n"
        )
    except OSError as exc:
        raise ExportRefusal(f"{path}: 상태판 문서를 쓰지 못했다: {exc}") from exc
    return path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools.tos_cp3.export_status",
        description=(
            "한 장 상태판(tenant 세션 상태 · 이슈 · 깨끗한 날 누적 · 상주 paper)을, "
            "대시보드가 읽기 전용으로 bind-mount 한 디렉터리에 JSON 으로 내보낸다."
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
    """상태판 문서를 내보낸다. 성공 ``0``, 거부 ``2``."""
    args = _parser().parse_args(argv)
    try:
        path = export_status(
            config_path=args.config,
            out_dir=None if args.out_dir is None else Path(args.out_dir),
            state_dir=args.state_dir,
            date=args.date,
        )
    except (ExportRefusal, ValueError, OSError) as exc:
        print(f"export-status refused: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
