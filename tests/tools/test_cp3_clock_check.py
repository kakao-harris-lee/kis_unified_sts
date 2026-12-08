"""The pre-boot clock check (#1341) — hermetic: a loopback responder, no real NTP."""

from __future__ import annotations

import json
import socket
import stat
import struct
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tools.tos_cp3.ops import clock_check

_TENANT = "STOCK:000660"
_DAY = "2026-12-09"

#: Loopback, short: every test here measures against a thread in this process.
_TIMEOUT_S = "0.4"
_CEILING_S = "2"


def _argv(session_dir: Path, *, servers: str, **extra: str) -> list[str]:
    argv = [
        "--session-dir",
        str(session_dir),
        "--tenant",
        _TENANT,
        "--trading-date",
        _DAY,
        "--servers",
        servers,
        "--timeout-s",
        _TIMEOUT_S,
        "--ceiling-s",
        _CEILING_S,
    ]
    for flag, value in extra.items():
        argv += [f"--{flag.replace('_', '-')}", value]
    return argv


def _record(session_dir: Path) -> dict[str, object]:
    return json.loads(
        (session_dir / clock_check.RECORD_NAME).read_text(encoding="utf-8")
    )


class _Responder:
    """A UDP server on loopback answering from a clock we choose.

    ``ahead_s`` is how far the LOCAL clock should look ahead of this server, so
    ``ahead_s=9.1`` is the 2026-12-08 host. ``mutate`` rewrites the reply (or
    returns ``None`` to answer nothing at all).
    """

    def __init__(
        self,
        *,
        ahead_s: float = 0.0,
        mutate: Callable[[bytes], bytes | None] | None = None,
    ) -> None:
        self.ahead_s = ahead_s
        self.mutate = mutate
        self.requests = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.port = int(self.sock.getsockname()[1])
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    def _reply_for(self, request: bytes) -> bytes | None:
        now = time.time() - self.ahead_s
        packet = bytearray(clock_check.NTP_PACKET_BYTES)
        # LI=0 · VN=4 · Mode=4 (server), stratum 2 — a plain good answer.
        packet[0] = 0x24
        packet[1] = 2
        echoed = int.from_bytes(request[40:48], "big")
        struct.pack_into("!3Q", packet, 24, echoed, *(clock_check.to_ntp(now),) * 2)
        reply = bytes(packet)
        return reply if self.mutate is None else self.mutate(reply)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                request, peer = self.sock.recvfrom(1024)
            except TimeoutError:
                continue
            except OSError:
                return
            self.requests += 1
            reply = self._reply_for(request)
            if reply is not None:
                self.sock.sendto(reply, peer)

    def __enter__(self) -> _Responder:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self.sock.close()


@pytest.fixture
def unused_port() -> Iterator[int]:
    """A port nothing listens on — a query there is refused, not answered."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    yield port


def test_a_reply_on_loopback_is_an_ok_measurement(tmp_path: Path) -> None:
    with _Responder() as server:
        rc = clock_check.main(_argv(tmp_path, servers=server.address))
        assert server.requests == 1
    assert rc == clock_check.EXIT_OK
    doc = _record(tmp_path)
    assert doc["outcome"] == "ok"
    assert isinstance(doc["offset_ms"], int)
    assert abs(doc["offset_ms"]) < 500, doc
    assert doc["servers_asked"] == 1 and doc["servers_answered"] == 1
    assert doc["reason"] is None


@pytest.mark.parametrize("ahead_s", [9.1, -9.1])
def test_a_clock_past_the_bound_is_skewed_in_the_sign_it_ran(
    tmp_path: Path, ahead_s: float
) -> None:
    """#1341 ran +9.1 s (host AHEAD). The other sign has to read as negative."""
    with _Responder(ahead_s=ahead_s) as server:
        rc = clock_check.main(_argv(tmp_path, servers=server.address))
    assert rc == clock_check.EXIT_SKEWED
    doc = _record(tmp_path)
    assert doc["outcome"] == "skewed"
    assert doc["offset_ms"] == pytest.approx(ahead_s * 1000, abs=400), doc
    assert (doc["offset_ms"] > 0) is (ahead_s > 0)
    assert doc["reason"] is None


def test_a_clock_just_inside_the_bound_is_ok(tmp_path: Path) -> None:
    """`skewed` is `abs(offset) > bound`, so the bound itself is still ok."""
    with _Responder(ahead_s=0.0) as server:
        rc = clock_check.main(
            _argv(tmp_path, servers=server.address, warn_abs_offset_ms="100000")
        )
    assert rc == clock_check.EXIT_OK
    assert _record(tmp_path)["warn_abs_offset_ms"] == 100000


def test_the_record_carries_exactly_the_contract_and_is_0600(tmp_path: Path) -> None:
    """Another lane's status board reads this document: the shape is fixed."""
    with _Responder() as server:
        clock_check.main(_argv(tmp_path, servers=server.address))
    path = tmp_path / clock_check.RECORD_NAME
    assert list(_record(tmp_path)) == [
        "schema",
        "tenant",
        "trading_date",
        "checked_at",
        "outcome",
        "offset_ms",
        "warn_abs_offset_ms",
        "servers_asked",
        "servers_answered",
        "reason",
    ]
    doc = _record(tmp_path)
    assert doc["schema"] == "tos-cp3-clock-check/1"
    assert doc["tenant"] == _TENANT and doc["trading_date"] == _DAY
    assert str(doc["checked_at"]).endswith("+09:00")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # Written by rename: no staging file left for the board to trip over.
    assert [p.name for p in tmp_path.iterdir()] == [clock_check.RECORD_NAME]


def test_no_server_answers_is_unmeasured_with_a_reason(
    tmp_path: Path, unused_port: int
) -> None:
    rc = clock_check.main(_argv(tmp_path, servers=f"127.0.0.1:{unused_port}"))
    assert rc == clock_check.EXIT_UNMEASURED
    doc = _record(tmp_path)
    assert doc["outcome"] == "unmeasured"
    assert doc["offset_ms"] is None
    assert doc["servers_asked"] == 1 and doc["servers_answered"] == 0
    assert "127.0.0.1" in str(doc["reason"])


def test_a_server_that_says_nothing_at_all_is_bounded_by_the_timeout(
    tmp_path: Path,
) -> None:
    """A silent server costs the per-server timeout, not the boot."""
    started = time.monotonic()
    with _Responder(mutate=lambda _reply: None) as server:
        rc = clock_check.main(_argv(tmp_path, servers=server.address))
        assert server.requests == 1
    assert rc == clock_check.EXIT_UNMEASURED
    assert time.monotonic() - started < float(_CEILING_S) + 1
    assert "TimeoutError" in str(_record(tmp_path)["reason"])


def _truncated(reply: bytes) -> bytes:
    return reply[:40]


def _client_mode(reply: bytes) -> bytes:
    return bytes([0x23]) + reply[1:]


def _unsynchronised(reply: bytes) -> bytes:
    return bytes([reply[0] | 0xC0]) + reply[1:]


def _kiss_of_death(reply: bytes) -> bytes:
    return reply[:1] + b"\x00" + reply[2:]


def _another_query(reply: bytes) -> bytes:
    body = bytearray(reply)
    struct.pack_into("!Q", body, 24, 0)
    return bytes(body)


def _zero_transmit(reply: bytes) -> bytes:
    body = bytearray(reply)
    struct.pack_into("!Q", body, 40, 0)
    return bytes(body)


@pytest.mark.parametrize(
    "mutate",
    [
        _truncated,
        _client_mode,
        _unsynchronised,
        _kiss_of_death,
        _another_query,
        _zero_transmit,
    ],
    ids=lambda fn: fn.__name__.strip("_"),
)
def test_a_reply_that_is_not_an_answer_is_not_a_measurement(
    tmp_path: Path, mutate: Callable[[bytes], bytes]
) -> None:
    """A packet this check cannot read is `unmeasured`, never a guessed offset."""
    with _Responder(mutate=mutate) as server:
        rc = clock_check.main(_argv(tmp_path, servers=server.address))
    assert rc == clock_check.EXIT_UNMEASURED
    doc = _record(tmp_path)
    assert doc["outcome"] == "unmeasured" and doc["offset_ms"] is None
    assert doc["servers_answered"] == 0


def test_the_offset_is_local_minus_server(tmp_path: Path) -> None:
    """Positive = this host AHEAD, the direction #1341 ran in. Unit arithmetic."""
    t1, t4 = 1000.0, 1000.2
    server_time = 995.0
    packet = bytearray(clock_check.NTP_PACKET_BYTES)
    packet[0] = 0x24
    packet[1] = 2
    sent = clock_check.to_ntp(t1)
    struct.pack_into("!3Q", packet, 24, sent, *(clock_check.to_ntp(server_time),) * 2)
    offset = clock_check.offset_of(bytes(packet), sent_raw=sent, t1=t1, t4=t4)
    assert offset == pytest.approx(5.1, abs=0.001)


def test_one_of_three_answering_is_still_a_measurement() -> None:
    asked: list[str] = []

    def query(server: tuple[str, int], *, timeout_s: float) -> float:
        asked.append(server[0])
        if server[0] != "b":
            raise OSError("unreachable")
        return 0.25

    offset_ms, answered, reason = clock_check.measure(
        [("a", 123), ("b", 123), ("c", 123)],
        timeout_s=1.0,
        ceiling_s=5.0,
        query=query,
    )
    assert asked == ["a", "b", "c"]
    assert (offset_ms, answered, reason) == (250, 1, None)


def test_the_median_is_the_middle_of_what_answered() -> None:
    """One server 9 s out must not drag the verdict with it."""
    offsets = iter([0.01, 9.0, 0.03])

    def query(server: tuple[str, int], *, timeout_s: float) -> float:
        return next(offsets)

    offset_ms, answered, reason = clock_check.measure(
        [("a", 123), ("b", 123), ("c", 123)],
        timeout_s=1.0,
        ceiling_s=5.0,
        query=query,
    )
    assert (offset_ms, answered, reason) == (30, 3, None)


def test_the_ceiling_stops_the_walk_instead_of_adding_the_timeouts_up() -> None:
    asked: list[str] = []

    def query(server: tuple[str, int], *, timeout_s: float) -> float:
        asked.append(server[0])
        time.sleep(0.3)
        raise OSError("unreachable")

    started = time.monotonic()
    offset_ms, answered, reason = clock_check.measure(
        [("a", 123), ("b", 123), ("c", 123), ("d", 123)],
        timeout_s=0.3,
        ceiling_s=0.5,
        query=query,
    )
    assert time.monotonic() - started < 1.5
    assert len(asked) < 4, asked
    assert (offset_ms, answered) == (None, 0)
    assert "ceiling" in str(reason)


@pytest.mark.parametrize(
    "error", [ValueError("odd"), OSError("down"), struct.error("short")]
)
def test_measure_never_lets_a_query_exception_out(error: Exception) -> None:
    """Whatever the query raises, the caller gets a verdict (#1341: never the boot)."""

    def query(server: tuple[str, int], *, timeout_s: float) -> float:
        raise error

    offset_ms, answered, reason = clock_check.measure(
        [("a", 123)], timeout_s=1.0, ceiling_s=5.0, query=query
    )
    assert (offset_ms, answered) == (None, 0)
    assert str(reason) == f"a: {type(error).__name__}"


def test_main_writes_unmeasured_when_the_measurement_itself_breaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No traceback out of `main`: a broken measurement is still a record."""

    def boom(*_args: object, **_kwargs: object) -> tuple[int | None, int, str | None]:
        raise RuntimeError("the resolver exploded")

    monkeypatch.setattr(clock_check, "measure", boom)
    rc = clock_check.main(_argv(tmp_path, servers="time.invalid"))
    assert rc == clock_check.EXIT_UNMEASURED
    doc = _record(tmp_path)
    assert doc["outcome"] == "unmeasured"
    assert "RuntimeError" in str(doc["reason"])


def test_a_session_dir_it_cannot_write_is_said_out_loud_not_raised(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], unused_port: int
) -> None:
    missing = tmp_path / "gone"
    rc = clock_check.main(_argv(missing, servers=f"127.0.0.1:{unused_port}"))
    assert rc == clock_check.EXIT_UNMEASURED
    assert "기록 실패" in capsys.readouterr().out
    assert not missing.exists()


def test_the_printed_line_is_one_line_with_the_outcome_and_the_offset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The wrapper logs this line verbatim, so it stays one line."""
    with _Responder(ahead_s=9.1) as server:
        clock_check.main(_argv(tmp_path, servers=server.address))
    out = capsys.readouterr().out.strip()
    assert out.splitlines() == [out]
    assert out.startswith("skewed offset=+9")
    assert "bound 1000ms" in out and "서버 1 중 1 응답" in out


def test_servers_are_read_as_host_or_host_port() -> None:
    assert clock_check.parse_servers("time.google.com 127.0.0.1:8123 a.b:x") == [
        ("time.google.com", 123),
        ("127.0.0.1", 8123),
        ("a.b:x", 123),
    ]


def test_a_long_reason_is_cut_to_something_a_record_can_carry() -> None:
    assert clock_check.short_reason(None) is None
    long = "x" * (clock_check.REASON_MAX_CHARS + 50)
    assert len(str(clock_check.short_reason(long))) == clock_check.REASON_MAX_CHARS
