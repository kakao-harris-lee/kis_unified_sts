#!/usr/bin/env python3
"""잔고 평탄 해제 증거 행을 **결과**로 가르는 한 자리 — 일지와 상태판이 같은 수를 말하게."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import redact  # noqa: E402

__all__ = [
    "ACCOUNT_IN_ID_PLACEHOLDER",
    "BROKER_FLAT_RELEASE_HELD_KIND",
    "BROKER_FLAT_RELEASE_KIND",
    "FLAT_RELEASE_NOTE",
    "FLAT_RELEASE_SUPERSEDED_DETAIL",
    "KINDS",
    "RCL_REFUSED_VERDICT",
    "outcomes",
]

# SAFETY: 두 종류를 함께 읽는다 — 시도 행만 세면 풀리지 않은 예약이 해제로, 거부 뒤 재시도가 해제 두 건으로 읽힌다
BROKER_FLAT_RELEASE_KIND = "BROKER_FLAT_RELEASE"

BROKER_FLAT_RELEASE_HELD_KIND = "BROKER_FLAT_RELEASE_HELD"

KINDS = (BROKER_FLAT_RELEASE_KIND, BROKER_FLAT_RELEASE_HELD_KIND)

RCL_REFUSED_VERDICT = "RCL_REFUSED"

ACCOUNT_IN_ID_PLACEHOLDER = redact.ACCOUNT_PLACEHOLDER

FLAT_RELEASE_NOTE = (
    "체결 증명이 아니라 인식된 비거래 변화다"
    f"(증거 행 {BROKER_FLAT_RELEASE_KIND} · 원장 원인은 FINAL_QUANTITY_PROOF)"
)

FLAT_RELEASE_SUPERSEDED_DETAIL = (
    "거부 줄 없이 끝난 시도 — 같은 명령의 뒤 시도가 있어 이 날에는 풀리지 않았다"
)


def outcomes(
    rows: list[tuple[str, dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """해제 **시도** 행들을 결과로 가른다 — 풀린 예약과 거부로 남은 예약."""
    attempt: dict[tuple[str | None, str], dict[str, Any]] = {}
    refusal: dict[tuple[str | None, str], str | None] = {}
    last: dict[str, tuple[str | None, str]] = {}
    order: list[tuple[str | None, str]] = []
    for kind, record in rows:
        command = _text(record.get("command_id"))
        if command is None:
            continue
        if kind == BROKER_FLAT_RELEASE_KIND:
            item = _broker_flat_release(record)
            # SAFETY: 날을 키에 넣지 않으면 D 에 거부되고 D+1 에 풀린 예약이 D+1 의 해제 한 건으로만 남아, 거부로 끝난 D 가 아무 일 없던 깨끗한 날로 읽힌다
            key = (item["trading_date"], command)
            earlier = last.get(command)
            # SAFETY: 런타임은 아직 풀리지 않은 예약만 다시 시도한다 — 다른 날의 뒤 시도가 있는데 앞 시도를 해제로 두면 두 쓰기 사이에서 멈춘 날이 일어나지 않은 해제 한 건으로 깨끗하게 읽힌다
            if earlier is not None and earlier != key:
                refusal.setdefault(earlier, FLAT_RELEASE_SUPERSEDED_DETAIL)
            if key not in attempt:
                order.append(key)
            attempt[key] = item
            refusal.pop(key, None)
            last[command] = key
        elif record.get("verdict") == RCL_REFUSED_VERDICT and command in last:
            # SAFETY: 원장의 거부 사유는 예약 식별자를 그대로 인용한다(``rcl/gates.py`` 의 «reservation 'resv-{계좌}-…' is actually held at …») — 식별자만 가리면 계좌가 사유 문장으로 문서에 실린다
            refusal[last[command]] = _without_account(
                record.get("detail"), _text(record.get("account"))
            )
    releases: list[dict[str, Any]] = []
    refusals: list[dict[str, Any]] = []
    for key in order:
        item = attempt[key]
        if key not in refusal:
            releases.append(item)
            continue
        refusals.append(
            {
                "reservation_id": item["reservation_id"],
                "command_id": item["command_id"],
                "trading_date": item["trading_date"],
                "detail": refusal[key],
            }
        )
    return releases, refusals


def _broker_flat_release(record: dict[str, Any]) -> dict[str, Any]:
    """해제 시도 하나 — 그 행에 **있는** 것만."""
    first = _whole(record.get("first_balance_read_started_ms"))
    confirmation = _whole(record.get("confirmation_balance_read_started_ms"))
    account = _text(record.get("account"))
    return {
        "reservation_id": _without_account(record.get("reservation_id"), account),
        "command_id": _without_account(record.get("command_id"), account),
        "trading_date": _text(record.get("trading_date")),
        "rcl_writer_epoch": _whole(record.get("rcl_writer_epoch")),
        "rcl_last_seq": _whole(record.get("rcl_last_seq")),
        # SAFETY: 읽기 하나가 없으면 간격은 0 이 아니라 모름이다 — 0 으로 적으면 두 번 읽지 않은 해제가 「두 읽기가 같은 순간」으로 읽힌다
        "balance_reads_gap_ms": (
            None if first is None or confirmation is None else confirmation - first
        ),
    }


def _without_account(value: Any, account: str | None) -> str | None:
    """런타임 식별자에서 계좌 번호를 뺀다 — 그 행이 적은 값 그대로."""
    # SAFETY: 문서를 걷는 redactor 는 이름표 없는 8자리 계좌를 패턴으로 가리지 못하고 값 규칙은 그 과정의 ``*ACCOUNT*`` 환경변수에 기댄다 — 읽는 자리에서 빼지 않으면 공개 저장소·외부 접속 화면에 계좌 번호가 그대로 실린다
    text = _text(value)
    if text is None or account is None:
        return text
    return text.replace(account, ACCOUNT_IN_ID_PLACEHOLDER)


def _text(value: Any) -> str | None:
    """런타임이 문자열로 적는 식별자 — 문자열이 아니거나 비면 지어내지 않고 ``None``."""
    return value if isinstance(value, str) and value else None


def _whole(value: Any) -> int | None:
    """런타임이 정수로 적는 밀리초 — 정수가 아닌 것은 지어내지 않고 ``None``."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None
