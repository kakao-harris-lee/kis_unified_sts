#!/usr/bin/env python3
"""잔고 평탄 해제 증거 행을 **결과**로 가르는 한 자리 — 일지와 상태판이 같은 수를 말하게.

런타임(``tos/runtime/src/tos_runtime/posttrade/broker_flat_release.py``
``_release``)은 해제 행을 원장 전이 **앞에** 적는다. 그래서 행 하나는 «시도» 일 뿐이고,
풀린 예약과 거부로 남은 예약을 가르려면 두 종류를 ``(거래일, command_id)`` 로 짝지어야
한다(:func:`outcomes`). 그 가르기가 두 군데 있으면 같은 날을 일지와 상태판이 다르게 센다.

이 가르기가 ``perf`` 가 아니라 따로 있는 이유는 import 방향 하나다: ``perf`` 가 설정
로더 때문에 ``status_board`` 를 import 하므로, 상태판이 ``perf`` 에서 이것을 가져오면
두 모듈이 서로를 import 한다. 두 쪽이 함께 쓰는 것은 이 가르기와 그 낱말뿐이라 그만
떼어 둔다.

Firewall: legacy side (``tools/``). ``tos`` / ``tos_runtime`` import 없음 — 종류 이름은
런타임이 적는 상수와 **같은 글자**이고 그 출처를 아래에 적는다.
"""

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

#: 잔고 평탄 해제를 **시도한** 한 건당 한 줄
#: (``tos/runtime/src/tos_runtime/posttrade/broker_flat_release.py`` ``_release``).
#:
#: 커널은 ``RELEASED`` 로 가는 전이를 ``FINAL_QUANTITY_PROOF`` 하나로만 받으므로
#: 원장 행만 읽으면 이 해제가 주문별 체결 증명으로 읽힌다. 그것이 아니라 «인식된
#: 비거래 변화» 라는 사실은 이 행에만 있다(결정 기록 DR-0006 —
#: ``docs/plans/2026-12-04-tos-reservation-release-amendment.md`` §4-2).
#:
#: **시도이지 결과가 아니다.** ``_release`` 는 이 행을 **원장 전이 앞에** 적는다.
#: 전이가 거부되면 예약은 ``POSITION_CONSUMED`` 로 남고 런타임이
#: :data:`BROKER_FLAT_RELEASE_HELD_KIND` 에 ``RCL_REFUSED`` 를 적는다. 그래서 이
#: 행만 세면 풀리지 않은 예약이 해제로, 거부 뒤 재시도가 해제 두 건으로 읽힌다 —
#: :func:`outcomes` 가 두 종류를 ``(거래일, command_id)`` 로 짝지어 가른다.
# SAFETY: 두 종류를 함께 읽는다 — 시도 행만 세면 풀리지 않은 예약이 해제로, 거부 뒤 재시도가 해제 두 건으로 읽힌다
BROKER_FLAT_RELEASE_KIND = "BROKER_FLAT_RELEASE"

#: 해제가 **일어나지 않은** 평가의 판정 한 줄. 두 부류가 섞여 있다.
#:
#: ``RCL_REFUSED`` 는 ``_release`` 의 실패 분기가 적는다 — 해제 행은 이미 적혔고
#: 원장이 받지 않았다는 뜻이며, ``reservation_id`` · ``command_id`` · ``detail`` 을
#: 담는다. ``__call__`` 이 이 판정을 ``_note`` 로 보내지 **않으므로** 거부마다 한
#: 줄씩 난다(프로세스당 한 번이 아니다 — 그 중복 제거는 다른 판정에만 걸린다).
#: 이 행에도 ``trading_date`` 는 없다 — 날은 같은 명령의 바로 앞 해제 행이 말한다.
#:
#: 나머지 판정(``NOT_ELIGIBLE`` · ``NOT_FLAT`` · ``SETTLING`` …)은 **풀 예약이
#: 없었거나 아직 조건이 아니었던** 평가이고 ``trading_date`` 칸이 없다. 그래서
#: 날짜 행에 세울 근거가 없고, 지배적인 판정이 「풀 예약이 없다」 라서 일지에 실으면
#: 거의 모든 날에 아무 뜻 없는 줄이 난다. 이 모듈은 ``RCL_REFUSED`` 만 쓴다.
BROKER_FLAT_RELEASE_HELD_KIND = "BROKER_FLAT_RELEASE_HELD"

#: :func:`outcomes` 가 함께 봐야 하는 두 종류. 한쪽만 읽으면 가르지 못한다.
KINDS = (BROKER_FLAT_RELEASE_KIND, BROKER_FLAT_RELEASE_HELD_KIND)

#: 원장이 그 해제를 받지 않았다는 판정 값
#: (``broker_flat_release.py`` ``BrokerFlatVerdict.RCL_REFUSED``).
RCL_REFUSED_VERDICT = "RCL_REFUSED"

#: 런타임 식별자 안의 계좌 번호가 있던 자리. 문서를 걷는 redactor 와 같은 표식을
#: 쓴다 — 화면이 두 가지 «가려진 계좌» 를 보이지 않게(``redact.ACCOUNT_PLACEHOLDER``).
ACCOUNT_IN_ID_PLACEHOLDER = redact.ACCOUNT_PLACEHOLDER

#: 해제를 적는 줄의 머리. «왜 이것이 체결 증명이 아닌가» 를 매번 적는다 — 원장을 따로
#: 읽은 사람이 같은 행을 주문별 증명으로 읽지 않게. 일지와 상태판이 같은 문장을 쓴다.
FLAT_RELEASE_NOTE = (
    "체결 증명이 아니라 인식된 비거래 변화다"
    f"(증거 행 {BROKER_FLAT_RELEASE_KIND} · 원장 원인은 FINAL_QUANTITY_PROOF)"
)

#: 거부 줄 없이 끝났지만 다른 날의 뒤 시도가 «풀리지 않았다» 를 말해 주는 시도의 사유.
FLAT_RELEASE_SUPERSEDED_DETAIL = (
    "거부 줄 없이 끝난 시도 — 같은 명령의 뒤 시도가 있어 이 날에는 풀리지 않았다"
)


def outcomes(
    rows: list[tuple[str, dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """해제 **시도** 행들을 결과로 가른다 — 풀린 예약과 거부로 남은 예약.

    ``_release`` 가 증거 행을 원장 전이 **앞에** 적으므로 해제 행 하나는 시도일
    뿐이다. 그 뒤에 같은 ``command_id`` 의 ``RCL_REFUSED`` 가 오면 그 시도는
    풀지 못했고, 예약은 ``POSITION_CONSUMED`` 로 남아 다음 폴이 다시 적는다.

    가르는 단위는 ``(거래일, command_id)`` 다. 거부 행에는 ``trading_date`` 칸이
    없고 ``_release`` 가 자기 해제 행 **바로 뒤에** 적으므로, 거부의 날은 같은 명령의
    마지막 해제 행이 적은 거래일이다. 한 날 안에서는 기록된 순서대로 그 날의
    **마지막 시도**만 본다: 거부 줄이 붙지 않은 시도면 풀린 예약, 붙었으면 그 날을
    거부로 끝낸 예약이다. 어느 쪽이든 거래일·예약 하나는 항목 하나다.

    ``rows`` 는 ``(종류, 행)`` 을 **기록된 seq 순서로** 받는다 — 순서가 섞이면 거부가
    엉뚱한 날의 시도에 붙는다.

    짝지을 해제 행이 없는 거부는 버린다 — 거래일은 해제 행에만 있어 날짜 행에
    세울 근거가 없고, 런타임이 해제 행을 먼저 적으므로 읽은 범위 밖이라는 뜻이다.

    거부 줄이 없어도 **다른 날의 뒤 시도**가 있으면 앞 시도는 풀지 못한 것이다 —
    런타임은 ``POSITION_CONSUMED`` 로 남은 예약만 다시 시도한다. 그 앞 시도는
    :data:`FLAT_RELEASE_SUPERSEDED_DETAIL` 을 사유로 풀리지 않은 쪽에 선다.

    남는 불확실: 두 쓰기 사이에서 프로세스가 멈추고 **뒤 시도도 없으면** 해제 행만
    남는다. 증거만으로는 그것과 성공을 가를 수 없다 — 이 도구는 ``rcl.sqlite3`` 를
    열지 않는다(``session_inputs`` 는 marketfeed · evidence · inbox 셋만 읽는다).
    """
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
    """해제 시도 하나 — 그 행에 **있는** 것만.

    행에는 수량도, 관측된 브로커 수량도 **없다**. 시각도 없다: 두 잔고 읽기의
    ``*_balance_read_started_ms`` 는 프로세스-로컬 단조 시계의 값이라 시각이 아니고,
    뺀 **간격**만 뜻을 갖는다(그 해제를 낸 폴의 잔고 두 읽기 사이).
    ``instrument`` 는 그 tenant 의 종목이라 문서가 이미 머리에 적는다.

    계좌 번호는 ``account`` 칸에만 있는 것이 아니라 두 식별자 **안에** 들어 있다
    (``resv-{계좌}-{종목}-{permit}`` — 런타임의 ``permit_reservation_id``). 그 칸은
    싣지 않고, 식별자에서는 그 행이 적은 계좌 값을 그대로 지운다.
    """
    first = _whole(record.get("first_balance_read_started_ms"))
    confirmation = _whole(record.get("confirmation_balance_read_started_ms"))
    account = _text(record.get("account"))
    return {
        "reservation_id": _without_account(record.get("reservation_id"), account),
        # DR-0006 §4-2 가 이름을 지정한 자리. 계좌를 가린 뒤라 원장 행과 글자
        # 그대로 같지는 않다 — permit 과 종목이 어느 예약인지를 말한다.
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
