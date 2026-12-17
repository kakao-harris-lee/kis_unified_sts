#!/usr/bin/env python3
"""Is this host's clock where the market is? — one SNTP read, never a boot refusal.

Issue #1341. The operating host's clock ran 9.1 s AHEAD of real time for days: the
Windows time service was stopped and WSL's clock follows the Windows one through
``PHC0``. The producer waits for a bar's successor and drops one that completes past
``missing_no_successor_timeout_s`` (10 s), so the skew turned straight into bars the
tenant never received — 005380 lost 14% of 12-07's bars and 46% of 12-08's. Nothing
on the session path measured the clock, so the only trace was a 지연 p50 that grew
by about 2 s a day, and it took a bar-loss count to notice.

This is the measurement that was missing. It runs in the wrapper's pre-boot steps
and ONLY measures: it cannot refuse a boot, and every way it can fail — no server
answers, a malformed reply, a timeout, a resolver that never returns, an exception
of its own — is the same ``unmeasured`` verdict, WRITTEN as a record. That «always
written» is what the thread in :func:`ask_bounded` buys: this process returns
inside its own ``--ceiling-s`` whatever the network does, so the wrapper's
``timeout`` is a backstop and not the thing that ends it (review of #1352: a
stalled resolver used to leave the status board no record at all). Standard
library only: an SNTP query is one UDP datagram, and a session boot is not where a
new dependency or a shell-out belongs.

Exit codes: 0 ok · 10 skewed (past the bound) · 11 unmeasured. The wrapper logs the
one line this prints, notifies on 10 only, and never lets the code stop the boot.

Firewall: legacy side (``tools/``). No ``tos`` / ``tos_runtime`` import.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import struct
import sys
import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

SCHEMA = "tos-cp3-clock-check/1"
RECORD_NAME = "clock_check.json"

OUTCOME_OK = "ok"
OUTCOME_SKEWED = "skewed"
OUTCOME_UNMEASURED = "unmeasured"

EXIT_OK = 0
EXIT_SKEWED = 10
EXIT_UNMEASURED = 11

OUTCOME_EXIT = {
    OUTCOME_OK: EXIT_OK,
    OUTCOME_SKEWED: EXIT_SKEWED,
    OUTCOME_UNMEASURED: EXIT_UNMEASURED,
}

# Three independent public sources, so one of them being unreachable still leaves a
# median. The wrapper carries the operating set ($CP3_DAILY_CLOCK_CHECK_SERVERS).
DEFAULT_SERVERS = ("time.google.com", "time.cloudflare.com", "pool.ntp.org")
DEFAULT_TIMEOUT_S = 2.0
DEFAULT_CEILING_S = 15.0
# SAFETY: 1000ms — 2026-12-08 조치 뒤 이 호스트는 수십 ms 안에 있고 Windows 시간 서비스가 약 4.6시간마다 다시 맞춘다(하루 약 2s 흐름이면 동기화 사이 0.4s 안쪽), 반면 #1341 의 사고는 9100ms 였다: 더 좁히면 정상 동기화의 흔들림이 매일 아침 알림이 되고, 더 넓히면 봉을 버리기 시작하는 구간을 놓친다
DEFAULT_WARN_ABS_OFFSET_MS = 1000

# A reason goes into the record and into a telegram line, so it is a short phrase —
# server names and exception TYPES, never a message that could run to a page.
REASON_MAX_CHARS = 200

# How much longer than its own timeout a query is waited for, so that a query which
# bounds ITSELF reports the real reason rather than «did not finish». Never added to
# the ceiling: the wait is always capped by what is left of it.
JOIN_GRACE_S = 0.25

NTP_PORT = 123
# Seconds between 1900-01-01 and 1970-01-01: NTP timestamps count from 1900.
NTP_EPOCH_DELTA = 2_208_988_800
NTP_PACKET_BYTES = 48
# LI=0 · VN=4 · Mode=3 (client). One byte is the whole query; the rest is zeros
# except the transmit timestamp the server has to echo back.
NTP_CLIENT_FIRST_BYTE = 0x23
NTP_TRANSMIT_OFFSET = 40
NTP_TIMESTAMPS_OFFSET = 24
NTP_MODE_SERVER = 4
NTP_LI_UNSYNCHRONISED = 3
NTP_MAX_STRATUM = 15
NTP_FRACTION = 1 << 32

Server = tuple[str, int]


class ClockUnreadable(RuntimeError):
    """This server did not answer with a timestamp this check may use."""


def to_ntp(unix_s: float) -> int:
    """*unix_s* as the 64-bit NTP timestamp that goes on the wire."""
    whole = int(unix_s)
    fraction = min(int((unix_s - whole) * NTP_FRACTION), NTP_FRACTION - 1)
    return ((whole + NTP_EPOCH_DELTA) << 32) | fraction


def from_ntp(raw: int) -> float:
    """A 64-bit NTP timestamp as unix seconds."""
    return (raw >> 32) - NTP_EPOCH_DELTA + (raw & 0xFFFFFFFF) / NTP_FRACTION


def offset_of(reply: bytes, *, sent_raw: int, t1: float, t4: float) -> float:
    """The reply's offset in seconds, after every check that says it IS our answer.

    ``((t1 - t2) + (t4 - t3)) / 2`` is the NTP offset with the sign turned round, so
    the number means «local clock minus server» — positive is this host AHEAD, which
    is the direction #1341 ran in.
    """
    if len(reply) != NTP_PACKET_BYTES:
        raise ClockUnreadable(f"reply is {len(reply)} bytes, not {NTP_PACKET_BYTES}")
    first = reply[0]
    if (first >> 6) == NTP_LI_UNSYNCHRONISED:
        raise ClockUnreadable("leap indicator 3 — the server is not synchronised")
    if (first & 0x07) != NTP_MODE_SERVER:
        raise ClockUnreadable(f"mode {first & 0x07} is not a server reply")
    stratum = reply[1]
    if stratum == 0 or stratum > NTP_MAX_STRATUM:
        # Stratum 0 is a kiss-of-death (RATE, DENY): a refusal, not a timestamp.
        # SAFETY: stratum 0 is a kiss-of-death (RATE, DENY) — a refusal, not a timestamp
        raise ClockUnreadable(f"stratum {stratum} carries no usable time")
    originate, receive, transmit = struct.unpack_from(
        "!3Q", reply, NTP_TIMESTAMPS_OFFSET
    )
    # SAFETY: 우리가 보낸 transmit 타임스탬프를 되돌려 주지 않은 패킷은 이 질의의 답이 아니다 — 늦게 도착한 옛 응답이나 위조 패킷을 시계 측정으로 읽으면 멀쩡한 아침에 skewed 알림이 가거나 어긋난 아침이 ok 로 적힌다
    if originate != sent_raw:
        raise ClockUnreadable("the reply does not echo this query's transmit timestamp")
    if transmit == 0:
        raise ClockUnreadable("the reply carries a zero transmit timestamp")
    return ((t1 - from_ntp(receive)) + (t4 - from_ntp(transmit))) / 2


def sntp_offset_s(server: Server, *, timeout_s: float) -> float:
    """Local clock minus *server*, in seconds — one datagram, one reply.

    ``connect`` so the kernel drops a datagram from any other address, and so the
    name is resolved before the send. ``getaddrinfo`` takes no timeout of its own
    and ``settimeout`` does not reach it, which is why :func:`ask_bounded` runs
    this in a thread it can abandon rather than relying on the socket's timeout.
    """
    host, port = server
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout_s)
        sock.connect((host, port))
        request = bytearray(NTP_PACKET_BYTES)
        request[0] = NTP_CLIENT_FIRST_BYTE
        t1 = time.time()
        sent_raw = to_ntp(t1)
        struct.pack_into("!Q", request, NTP_TRANSMIT_OFFSET, sent_raw)
        sock.send(bytes(request))
        # One byte more than a packet, so a too-LONG reply is seen as too long
        # instead of being silently truncated to 48 readable-looking bytes.
        reply = sock.recv(NTP_PACKET_BYTES + 1)
        t4 = time.time()
    return offset_of(reply, sent_raw=sent_raw, t1=t1, t4=t4)


def parse_servers(text: str) -> list[Server]:
    """``"time.google.com 127.0.0.1:8123"`` — the wrapper's space-separated value."""
    servers: list[Server] = []
    for word in text.split():
        host, _, port = word.rpartition(":")
        if host and port.isdigit():
            servers.append((host, int(port)))
        else:
            servers.append((word, NTP_PORT))
    return servers


def ask_bounded(
    server: Server, *, timeout_s: float, wait_s: float, query: Callable[..., float]
) -> tuple[float | None, str | None]:
    """``(offset_s, error)`` — one server, never blocking longer than *wait_s*.

    *timeout_s* is what the query is TOLD; *wait_s* is how long this waits for it.
    They differ by :data:`JOIN_GRACE_S` so a query that bounds itself (the socket's
    own ``settimeout`` firing) gets to report its real reason — ``TimeoutError``,
    ``ConnectionRefusedError`` — instead of this function's bare «did not finish».

    ``(None, None)`` means it did not finish in time; the caller decides whether
    that was this server's timeout or the whole check's ceiling.

    The work runs in a DAEMON thread that is ABANDONED rather than waited for.
    ``socket.settimeout`` bounds the receive but NOT ``getaddrinfo``, and no timer
    can rescue that either — Python runs signal handlers between bytecodes and a
    blocking C resolver call is not between bytecodes. An unreachable DNS server
    makes glibc retry for ~5-10 s per name, so without this the check would sail
    past its own ceiling and the wrapper's `timeout` would kill it before it could
    write «unmeasured», leaving the status board with no record at all.
    """
    # SAFETY: the work runs in a DAEMON thread that is ABANDONED rather than waited for — ``socket.settimeout`` does not bound ``getaddrinfo``, so an unreachable DNS server would make this sail past its own ceiling and the wrapper's `timeout` would kill it before it could write «unmeasured», leaving the status board with no record at all
    # SAFETY: 버려진 스레드는 이 함수 안에서만 쓰는 holder 에만 적는다 — 그 뒤에 늦게 끝나도 두 번째 기록을 쓰거나 이미 쓴 기록을 덮을 자리가 없다(기록은 main 스레드만 쓴다)
    holder: list[tuple[float | None, str | None]] = []

    def work() -> None:
        try:
            holder.append((query(server, timeout_s=timeout_s), None))
        # SAFETY: 어떤 예외도 여기서 멈춘다 — 이 점검이 가질 수 있는 최악은 「측정 못 했다」 이고, 세션 부팅을 막는 일은 아니다 (#1341: 측정이 없어서 못 본 사고이지, 측정이 부팅을 막아야 하는 사고가 아니다)
        except Exception as exc:
            holder.append((None, type(exc).__name__))

    worker = threading.Thread(target=work, daemon=True, name=f"clock-check-{server[0]}")
    worker.start()
    worker.join(wait_s)
    # `is_alive()` first: a thread that finished has already appended (join orders
    # that write before this read), and one still running must never be read.
    # SAFETY: `is_alive()` first — a thread still running must never be read; one that finished has already appended (join orders that write before this read)
    if worker.is_alive() or not holder:
        return None, None
    return holder[0]


def measure(
    servers: Sequence[Server],
    *,
    timeout_s: float,
    ceiling_s: float,
    query: Callable[..., float] | None = None,
) -> tuple[int | None, int, str | None]:
    """``(offset_ms, servers_answered, reason)`` — the median of what answered.

    ``offset_ms`` is ``None`` with a reason when nothing did. The servers are asked
    one after another and the ceiling covers the whole walk, not each query: the
    per-server timeouts can never add up past it, and neither can a query that
    never returns (see :func:`ask_bounded`). So this returns inside *ceiling_s*
    whatever the network does, which is what lets the caller always write a record.
    """
    # Resolved here, not as a default argument: a default binds at definition time,
    # which would make this seam unreachable to a caller that replaces the module's
    # own `sntp_offset_s` (and silently send a test to the real network).
    asker = query if query is not None else sntp_offset_s
    deadline = time.monotonic() + ceiling_s
    offsets: list[float] = []
    failed: list[str] = []
    for server in servers:
        left = deadline - time.monotonic()
        if left <= 0:
            failed.append(f"{server[0]}: ceiling {ceiling_s:g}s passed")
            continue
        wait_s = min(timeout_s + JOIN_GRACE_S, left)
        offset_s, error = ask_bounded(
            server, timeout_s=min(timeout_s, left), wait_s=wait_s, query=asker
        )
        if offset_s is not None:
            offsets.append(offset_s)
        elif error is not None:
            failed.append(f"{server[0]}: {error}")
        elif wait_s < timeout_s + JOIN_GRACE_S:
            # The ceiling, not this server's timeout, is what cut the wait short.
            failed.append(f"{server[0]}: ceiling {ceiling_s:g}s passed")
        else:
            failed.append(f"{server[0]}: no answer within {timeout_s:g}s")
    if not offsets:
        return None, 0, "; ".join(failed) or "no server configured"
    return round(statistics.median(offsets) * 1000), len(offsets), None


def verdict(offset_ms: int | None, *, warn_abs_offset_ms: int) -> str:
    """``ok`` · ``skewed`` · ``unmeasured`` — the bound is config, not a constant here."""
    if offset_ms is None:
        return OUTCOME_UNMEASURED
    if abs(offset_ms) > warn_abs_offset_ms:
        return OUTCOME_SKEWED
    return OUTCOME_OK


def _private(path: str, flags: int) -> int:
    """``open`` opener: the record is created 0600, never wider."""
    return os.open(path, flags, 0o600)


def write_record(session_dir: Path, body: dict[str, Any]) -> str | None:
    """The record, atomically and 0600, in *session_dir*. Why it failed, or ``None``.

    ``os.replace`` because the status board reads this file without a lock — a
    half-written document must never be a readable verdict.
    """
    staging = session_dir / f".{RECORD_NAME}.tmp"
    try:
        with open(staging, "w", encoding="utf-8", opener=_private) as handle:
            json.dump(body, handle, ensure_ascii=False)
            handle.write("\n")
        os.replace(staging, session_dir / RECORD_NAME)
    except OSError as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def short_reason(reason: str | None) -> str | None:
    """A reason the record and a telegram line can carry whole."""
    if reason is None:
        return None
    text = " ".join(reason.split())
    return text if len(text) <= REASON_MAX_CHARS else text[: REASON_MAX_CHARS - 1] + "…"


def summary(
    *,
    outcome: str,
    offset_ms: int | None,
    warn_abs_offset_ms: int,
    asked: int,
    answered: int,
    reason: str | None,
    record_error: str | None,
) -> str:
    """The ONE line the wrapper logs — no credential, no broker body, no path."""
    offset = "?" if offset_ms is None else f"{offset_ms:+d}ms"
    line = (
        f"{outcome} offset={offset} (bound {warn_abs_offset_ms}ms · "
        f"서버 {asked} 중 {answered} 응답)"
    )
    if reason:
        line += f" — {reason}"
    if record_error:
        line += f" · {RECORD_NAME} 기록 실패: {record_error}"
    return line


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools/tos_cp3/ops/clock_check.py",
        description=(__doc__ or "").splitlines()[0],
    )
    parser.add_argument("--session-dir", type=Path, required=True)
    parser.add_argument("--tenant", required=True, help="LONG | SHORT | STOCK:<symbol>")
    parser.add_argument("--trading-date", required=True, metavar="YYYY-MM-DD")
    parser.add_argument(
        "--servers",
        default=" ".join(DEFAULT_SERVERS),
        help="space-separated NTP servers, each host or host:port",
    )
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument(
        "--ceiling-s",
        type=float,
        default=DEFAULT_CEILING_S,
        help="the whole check's own bound, inside the wrapper's `timeout`",
    )
    parser.add_argument(
        "--warn-abs-offset-ms", type=int, default=DEFAULT_WARN_ABS_OFFSET_MS
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """stdout: ONE line. Exit 0 ok · 10 skewed · 11 unmeasured, and nothing else."""
    args = build_parser().parse_args(argv)
    servers = parse_servers(args.servers)
    try:
        offset_ms, answered, reason = measure(
            servers, timeout_s=args.timeout_s, ceiling_s=args.ceiling_s
        )
    # SAFETY: 여기서 예외가 빠져나가면 기록도 없고 로그엔 트레이스백뿐이다 — 측정하지 못한 아침도 「측정 못 했다」로 적는다
    except Exception as exc:
        offset_ms, answered, reason = None, 0, f"{type(exc).__name__}: {exc}"
    outcome = verdict(offset_ms, warn_abs_offset_ms=args.warn_abs_offset_ms)
    reason = short_reason(reason)
    record_error = write_record(
        args.session_dir,
        {
            "schema": SCHEMA,
            "tenant": args.tenant,
            "trading_date": args.trading_date,
            "checked_at": datetime.now(KST).isoformat(timespec="seconds"),
            "outcome": outcome,
            "offset_ms": offset_ms,
            "warn_abs_offset_ms": args.warn_abs_offset_ms,
            "servers_asked": len(servers),
            "servers_answered": answered,
            "reason": reason,
        },
    )
    print(
        summary(
            outcome=outcome,
            offset_ms=offset_ms,
            warn_abs_offset_ms=args.warn_abs_offset_ms,
            asked=len(servers),
            answered=answered,
            reason=reason,
            record_error=record_error,
        )
    )
    return OUTCOME_EXIT[outcome]


if __name__ == "__main__":  # pragma: no cover - CLI
    sys.exit(main())
