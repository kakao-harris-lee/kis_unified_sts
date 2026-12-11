"""``KisMockTransport`` tests — ACK/REJECT/UNKNOWN/TIMEOUT mapping, digest binding, pacing,"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import replace
from decimal import Decimal
from typing import Any, Literal, TypedDict, Unpack

import pytest
from tos.engine import EgressResultKind
from tos_runtime.transport.kis_mock.adapter import (
    CANCEL_ORGANISATION_FIELD,
    CancelOutcome,
    KisMockAdapterError,
    KisMockTransport,
    SendRefused,
    TokenStale,
)
from tos_runtime.transport.kis_mock.client import KisMockHttpClient
from tos_runtime.transport.kis_mock.codec import (
    KisOrderWireCodecError,
    encode_cancel_fields,
)
from tos_runtime.transport.kis_mock.config import KisMockTransportConfig
from tos_runtime.transport.kis_mock.credential_session import KisCredentialSession
from tos_runtime.transport.kis_mock.pacer import KisPacing

from ._fake_kis_server import FakeKisServer
from ._fakes import (
    FakeMonotonicSource,
    InMemoryCredentialCustody,
    RecordingEvidenceSink,
    make_seal_lookup,
)
from ._seal_fixtures import (
    ACCOUNT,
    DEFAULT_FIELD_MAP,
    DEFAULT_STATIC_BODY_FIELDS,
    build_seal,
)

ORDER_PATH = "/uapi/domestic-stock/v1/trading/order-cash"
TOKEN_PATH = "/oauth2/tokenP"
FIELD_MAP = DEFAULT_FIELD_MAP
STATIC_BODY_FIELDS = DEFAULT_STATIC_BODY_FIELDS
APP_KEY_SCOPE = "kis_mock.app_key"
APP_SECRET_SCOPE = "kis_mock.app_secret"


@pytest.fixture
def server() -> Iterator[FakeKisServer]:
    srv = FakeKisServer()
    srv.start()
    try:
        yield srv
    finally:
        srv.stop()


class _KisMockConfigKwargs(TypedDict):
    """1:1 with :class:`KisMockTransportConfig`'s dataclass fields (plan §1.1 A-rt) — a runtime"""

    mode: Literal["dry_run", "live"]
    endpoint_rest_base: str
    order_path: str
    token_path: str
    tr_id_buy: str
    tr_id_sell: str
    field_map: Mapping[str, str]
    static_body_fields: Mapping[str, str]
    price_scale: int
    min_send_interval_ms: int
    app_key_request_wait_budget_ms: int
    token_reissue_min_interval_s: int
    request_timeout_s: float
    allow_plaintext_for_tests: bool


class _KisMockConfigKwargsPartial(TypedDict, total=False):
    """Same fields as :class:`_KisMockConfigKwargs`, all optional — the override-kwargs shape"""

    mode: Literal["dry_run", "live"]
    endpoint_rest_base: str
    order_path: str
    token_path: str
    tr_id_buy: str
    tr_id_sell: str
    field_map: Mapping[str, str]
    static_body_fields: Mapping[str, str]
    price_scale: int
    min_send_interval_ms: int
    app_key_request_wait_budget_ms: int
    token_reissue_min_interval_s: int
    request_timeout_s: float
    allow_plaintext_for_tests: bool


def _config(
    server: FakeKisServer, **overrides: Unpack[_KisMockConfigKwargsPartial]
) -> KisMockTransportConfig:
    base: _KisMockConfigKwargs = {
        "mode": "live",
        "endpoint_rest_base": server.rest_base,
        "order_path": ORDER_PATH,
        "token_path": TOKEN_PATH,
        "tr_id_buy": "VTTC0012U",
        "tr_id_sell": "VTTC0011U",
        "field_map": FIELD_MAP,
        "price_scale": 1,
        "static_body_fields": STATIC_BODY_FIELDS,
        "min_send_interval_ms": 1000,
        "app_key_request_wait_budget_ms": 2000,
        "token_reissue_min_interval_s": 60,
        "request_timeout_s": 2.0,
        "allow_plaintext_for_tests": True,
    }
    base.update(overrides)
    return KisMockTransportConfig(**base)


def _build_transport(
    server: FakeKisServer,
    *,
    config: KisMockTransportConfig | None = None,
    monotonic: FakeMonotonicSource | None = None,
    custody: InMemoryCredentialCustody | None = None,
    evidence: RecordingEvidenceSink | None = None,
    seals: dict[str, Any] | None = None,
    trading_date_now: Any = None,
) -> tuple[
    KisMockTransport,
    RecordingEvidenceSink,
    InMemoryCredentialCustody,
    FakeMonotonicSource,
]:
    cfg = config or _config(server)
    client = KisMockHttpClient(
        rest_base=cfg.endpoint_rest_base,
        request_timeout_s=cfg.request_timeout_s,
        allow_plaintext_for_tests=cfg.allow_plaintext_for_tests,
    )
    mono = monotonic or FakeMonotonicSource()
    cust = custody or InMemoryCredentialCustody(
        {
            APP_KEY_SCOPE: b"app-key-value",
            APP_SECRET_SCOPE: b"app-secret-value",
        }
    )
    ev = evidence or RecordingEvidenceSink()
    seal_map = seals if seals is not None else {}
    transport = KisMockTransport(
        config=cfg,
        client=client,
        credential_session=_session(cfg, client, cust, mono, ev),
        monotonic=mono,
        seal_lookup=make_seal_lookup(seal_map),
        evidence_sink=ev,
        trading_date_now=trading_date_now,
    )
    return transport, ev, cust, mono


def _session(
    cfg: KisMockTransportConfig,
    client: KisMockHttpClient,
    custody: InMemoryCredentialCustody,
    monotonic: FakeMonotonicSource,
    evidence: RecordingEvidenceSink,
) -> KisCredentialSession:
    """The app key's one session, as the compose root builds it — there is no other way in."""
    return KisCredentialSession(
        client=client,
        custody=custody,
        app_key_scope=APP_KEY_SCOPE,
        app_secret_scope=APP_SECRET_SCOPE,
        monotonic=monotonic,
        token_path=cfg.token_path,
        token_reissue_min_interval_s=cfg.token_reissue_min_interval_s,
        evidence_sink=evidence,
        pacing=KisPacing(
            min_interval_ms=cfg.min_send_interval_ms,
            wait_budget_ms=cfg.app_key_request_wait_budget_ms,
        ),
    )


def _attempt(attempt_id: str = "attempt-1"):
    from tos.canonical import EV_L1_PROVISIONAL_VERSION, get_scheme
    from tos.engine import build_attempt_request
    from tos.ordering import OrderingEvent

    scheme = get_scheme(EV_L1_PROVISIONAL_VERSION)
    return build_attempt_request(
        conformance_proof_digest=f"proof-{attempt_id}",
        action_flow_permit_identity=f"permit-{attempt_id}",
        reference=OrderingEvent(event_id=f"ev-{attempt_id}", quorum_commit_index=1),
        scheme=scheme,
    )


def _send(transport: KisMockTransport, attempt):
    """Call ``send_once`` with placeholder Protocol arguments — the adapter reads only the"""
    from tos.engine import InstrumentKey

    return transport.send_once(
        attempt,
        instrument_key=InstrumentKey(account="unused", instrument="unused"),
        coordinates=(),
        quantity=None,
        price=None,
        side=None,
    )


def test_a_missing_seal_raises_send_refused_with_zero_network(
    server: FakeKisServer,
) -> None:
    transport, evidence, _, _ = _build_transport(server, seals={})
    attempt = _attempt("no-seal")
    with pytest.raises(SendRefused):
        _send(transport, attempt)
    assert server.all_requests == []
    assert evidence.of_kind("TRANSPORT_SEND_REFUSED_NO_SEAL") == [
        {"attempt_id": attempt.attempt_id}
    ]


def test_a_digest_mismatch_raises_send_refused_with_zero_network(
    server: FakeKisServer,
) -> None:
    attempt = _attempt("mismatch-1")
    seal = build_seal(attempt_id=attempt.attempt_id, request_bytes_digest="0" * 64)
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    with pytest.raises(SendRefused):
        _send(transport, attempt)
    assert server.all_requests == []
    (record,) = evidence.of_kind("TRANSPORT_BINDING_MISMATCH")
    assert record["sealed_request_bytes_digest"] == "0" * 64
    assert record["computed_request_bytes_digest"] != "0" * 64


def test_a_matching_digest_proceeds_to_dry_run(server: FakeKisServer) -> None:
    attempt = _attempt("match-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    cfg = _config(server, mode="dry_run")
    transport, evidence, _, _ = _build_transport(
        server, config=cfg, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.UNKNOWN
    assert server.all_requests == []
    assert len(evidence.of_kind("TRANSPORT_DRY_RUN")) == 1


def test_dry_run_never_touches_the_network(server: FakeKisServer) -> None:
    attempt = _attempt("dry-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    cfg = _config(server, mode="dry_run")
    transport, evidence, custody, _ = _build_transport(
        server, config=cfg, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.UNKNOWN
    assert result.broker_execution_id is None
    assert server.all_requests == []
    (record,) = evidence.of_kind("TRANSPORT_DRY_RUN")
    assert record["attempt_id"] == attempt.attempt_id
    assert record["tr_id"] == "VTTC0012U"
    assert custody.load_calls == []


def _live_ack_setup(server: FakeKisServer, *, side: str = "BUY"):
    attempt = _attempt(f"ack-{side}")
    seal = build_seal(attempt_id=attempt.attempt_id, side=side)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH,
        status=200,
        body={
            "rt_cd": "0",
            "msg_cd": "APBK0013",
            "msg1": "정상처리",
            "output": {"ODNO": "ODNO-1"},
        },
    )
    return attempt, seal


def test_ack_path(server: FakeKisServer) -> None:
    attempt, seal = _live_ack_setup(server)
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.ACK
    assert result.broker_execution_id == "ODNO-1"
    assert len(server.requests_for(ORDER_PATH)) == 1
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["kind"] == "ACK"
    assert record["seal_digest"] == seal.seal_digest


def test_the_date_is_captured_before_the_send_blocks_not_after_the_post(
    server: FakeKisServer,
) -> None:
    """Incident 2026-11-05 (CP-3 stock MOCK 005930, the first-ever MOCK order): the send blocked"""
    attempt, seal = _live_ack_setup(server)
    mono = FakeMonotonicSource()
    server.set_response(
        ORDER_PATH,
        status=200,
        body={
            "rt_cd": "0",
            "msg_cd": "APBK0013",
            "msg1": "정상처리",
            "output": {"ODNO": "ODNO-1"},
        },
        on_request=lambda: mono.advance(2_340),
    )
    freshness_age_ms = 1_000

    def trading_date_now() -> str | None:
        return "20261105" if mono.now_ms() <= freshness_age_ms else None

    transport, _, _, _ = _build_transport(
        server,
        seals={attempt.attempt_id: seal},
        monotonic=mono,
        trading_date_now=trading_date_now,
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.ACK
    assert result.broker_execution_id == "ODNO-1"
    assert result.trading_date == "20261105"


def test_a_raising_date_source_never_loses_the_acknowledged_result(
    server: FakeKisServer,
) -> None:
    """Review finding 2: the date is read after a real order was acknowledged — a failure there"""
    attempt, seal = _live_ack_setup(server)

    def broken() -> str | None:
        raise RuntimeError("calendar exploded")

    transport, _, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}, trading_date_now=broken
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.ACK
    assert result.broker_execution_id == "ODNO-1"
    assert result.trading_date is None


def test_a_result_the_broker_never_numbered_is_not_dated(server: FakeKisServer) -> None:
    attempt = _attempt("reject-dated")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH,
        status=200,
        body={"rt_cd": "1", "msg_cd": "APBK0919", "msg1": "주문가능금액 부족"},
    )
    transport, _, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}, trading_date_now=lambda: "20260805"
    )
    result = _send(transport, attempt)
    assert result.broker_execution_id is None
    assert result.trading_date is None


def test_sell_side_selects_the_sell_tr_id(server: FakeKisServer) -> None:
    attempt, seal = _live_ack_setup(server, side="SELL")
    transport, _, _, _ = _build_transport(server, seals={attempt.attempt_id: seal})
    _send(transport, attempt)
    (request,) = server.requests_for(ORDER_PATH)
    assert request.headers["tr_id"] == "VTTC0011U"


def test_an_unrecognized_side_raises_adapter_error(server: FakeKisServer) -> None:
    attempt = _attempt("bad-side")
    seal = build_seal(attempt_id=attempt.attempt_id, side="HOLD")
    transport, _, _, _ = _build_transport(server, seals={attempt.attempt_id: seal})
    with pytest.raises(KisMockAdapterError):
        _send(transport, attempt)
    assert server.all_requests == []


def test_reject_path_with_msg_cd(server: FakeKisServer) -> None:
    attempt = _attempt("reject-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH,
        status=200,
        body={"rt_cd": "1", "msg_cd": "APBK0919", "msg1": "주문가능금액 부족"},
    )
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.REJECT
    assert result.broker_execution_id is None
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["kind"] == "REJECT"
    assert record["msg_cd"] == "APBK0919"


def test_throttle_reject_carries_a_throttled_reason(server: FakeKisServer) -> None:
    attempt = _attempt("throttle-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH,
        status=200,
        body={"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "초당 거래건수를 초과"},
    )
    transport, evidence, _, _ = _build_transport(
        server,
        config=_config(server, min_send_interval_ms=1),
        seals={attempt.attempt_id: seal},
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.REJECT
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["reason"] == "throttled"


def test_5xx_maps_to_unknown_never_reject(server: FakeKisServer) -> None:
    attempt = _attempt("5xx-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(ORDER_PATH, status=503, body={"msg1": "internal error"})
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.UNKNOWN
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["status"] == 503


def test_a_5xx_body_is_recorded_without_changing_the_kind(
    server: FakeKisServer,
) -> None:
    """#1155: a 500 whose body is EGW00201 stays UNKNOWN, but says so in the evidence."""
    attempt = _attempt("5xx-egw")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH,
        status=500,
        body={
            "rt_cd": "1",
            "msg_cd": "EGW00201",
            "msg1": "초당 거래건수를 초과하였습니다.",
        },
    )
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.UNKNOWN
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["reason"] == "server_error"
    assert record["msg_cd"] == "EGW00201"
    assert record["msg1"] == "초당 거래건수를 초과하였습니다."


def test_connection_reset_maps_to_unknown(server: FakeKisServer) -> None:
    attempt = _attempt("reset-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(ORDER_PATH, status=200, body=None, reset=True)
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.UNKNOWN
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["reason"] == "connection_error"


def test_socket_timeout_maps_to_timeout(server: FakeKisServer) -> None:
    attempt = _attempt("timeout-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(ORDER_PATH, status=200, body={"rt_cd": "0"}, delay_s=0.3)
    cfg = _config(server, request_timeout_s=0.05)
    transport, evidence, _, _ = _build_transport(
        server, config=cfg, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.TIMEOUT
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["kind"] == "TIMEOUT"


def test_malformed_json_maps_to_unknown(server: FakeKisServer) -> None:
    attempt = _attempt("malformed-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(ORDER_PATH, status=200, body=None)
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.UNKNOWN
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["reason"] == "malformed_json"


def test_rt_cd_absent_maps_to_unknown_never_reject(server: FakeKisServer) -> None:
    """(review F4) A 200 response whose JSON body is a well-formed dict but carries no"""
    attempt = _attempt("no-rtcd-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(ORDER_PATH, status=200, body={"some_other_field": "x"})
    transport, evidence, _, _ = _build_transport(
        server, seals={attempt.attempt_id: seal}
    )
    result = _send(transport, attempt)
    assert result.kind is EgressResultKind.UNKNOWN
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record["reason"] == "rt_cd_absent"


def test_account_field_is_sourced_from_the_seal_never_custody(
    server: FakeKisServer,
) -> None:
    attempt, seal = _live_ack_setup(server)
    assert seal.account == ACCOUNT
    custody = InMemoryCredentialCustody(
        {
            APP_KEY_SCOPE: b"app-key-value",
            APP_SECRET_SCOPE: b"app-secret-value",
        }
    )
    transport, _, cust, _ = _build_transport(
        server, custody=custody, seals={attempt.attempt_id: seal}
    )
    _send(transport, attempt)
    (request,) = server.requests_for(ORDER_PATH)
    import json as _json

    body = _json.loads(request.body)
    assert f"{body['CANO']}-{body['ACNT_PRDT_CD']}" == seal.account
    assert set(cust.load_calls) == {APP_KEY_SCOPE, APP_SECRET_SCOPE}


@pytest.fixture(autouse=True)
def _no_real_pacer_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake clock does not advance on its own, so the app key pacer (issue #970) would"""
    import tos_runtime.transport.kis_mock.pacer as pacer_module

    monkeypatch.setattr(pacer_module, "sleep", lambda _seconds: None)


def _clock_driving_sleep(
    monkeypatch: pytest.MonkeyPatch, mono: FakeMonotonicSource
) -> list[float]:
    """Patch the pacer's sleep to record and to advance ``mono`` by the slept time."""
    import tos_runtime.transport.kis_mock.pacer as pacer_module

    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        mono.advance(int(seconds * 1000))

    monkeypatch.setattr(pacer_module, "sleep", fake_sleep)
    return sleeps


def test_pacing_waits_before_the_second_send_and_t0_is_taken_after_the_wait(
    server: FakeKisServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decision 6, now on the app key's pacer (issue #970). The first send's token POST takes a"""
    mono = FakeMonotonicSource(start_ms=0)
    sleeps = _clock_driving_sleep(monkeypatch, mono)

    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )

    cfg = _config(server, min_send_interval_ms=1000)
    transport, evidence, _, _ = _build_transport(server, config=cfg, monotonic=mono)

    attempt1 = _attempt("pace-1")
    seal1 = build_seal(attempt_id=attempt1.attempt_id)
    transport._seal_lookup = make_seal_lookup({attempt1.attempt_id: seal1})
    _send(transport, attempt1)
    assert sleeps == [pytest.approx(1.0, abs=0.01)]

    mono.advance(200)

    attempt2 = _attempt("pace-2")
    seal2 = build_seal(attempt_id=attempt2.attempt_id)
    transport._seal_lookup = make_seal_lookup({attempt2.attempt_id: seal2})
    before_second_send_wall = mono.now_ms()
    _send(transport, attempt2)

    assert sleeps[1:] == [pytest.approx(0.8, abs=0.01)]
    assert mono.now_ms() >= before_second_send_wall + 800
    sends = [f for kind, f in evidence.records if kind == "TRANSPORT_SEND"]
    assert [f["latency_ms"] for f in sends] == [0, 0]
    assert len(server.requests_for(ORDER_PATH)) == 2


def test_no_pacing_wait_when_the_interval_has_already_elapsed(
    server: FakeKisServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    mono = FakeMonotonicSource(start_ms=0)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    cfg = _config(server, min_send_interval_ms=1000)
    transport, _, _, _ = _build_transport(server, config=cfg, monotonic=mono)

    attempt1 = _attempt("nopace-1")
    transport._seal_lookup = make_seal_lookup(
        {attempt1.attempt_id: build_seal(attempt_id=attempt1.attempt_id)}
    )
    _send(transport, attempt1)

    mono.advance(1500)
    sleeps = _clock_driving_sleep(monkeypatch, mono)

    attempt2 = _attempt("nopace-2")
    transport._seal_lookup = make_seal_lookup(
        {attempt2.attempt_id: build_seal(attempt_id=attempt2.attempt_id)}
    )
    _send(transport, attempt2)

    assert sleeps == []


def test_an_order_whose_slot_is_beyond_the_wait_budget_is_rejected_unsent(
    server: FakeKisServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #970: waiting longer than ``app_key_request_wait_budget_ms`` fails closed the"""
    mono = FakeMonotonicSource(start_ms=0)
    sleeps = _clock_driving_sleep(monkeypatch, mono)
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    cfg = _config(server, min_send_interval_ms=1000, app_key_request_wait_budget_ms=500)
    transport, evidence, _, _ = _build_transport(server, config=cfg, monotonic=mono)
    attempt = _attempt("over-budget")
    transport._seal_lookup = make_seal_lookup(
        {attempt.attempt_id: build_seal(attempt_id=attempt.attempt_id)}
    )

    result = _send(transport, attempt)

    assert result.kind is EgressResultKind.REJECT
    assert result.broker_execution_id is None
    assert server.requests_for(ORDER_PATH) == []
    assert len(server.requests_for(TOKEN_PATH)) == 1
    assert sleeps == []
    (send_row,) = [f for kind, f in evidence.records if kind == "TRANSPORT_SEND"]
    assert send_row["reason"] == "throttled"
    assert send_row["throttle_source"] == "app_key_pacer"
    assert send_row["sent"] is False
    assert send_row["status"] is None


def test_an_order_behind_another_threads_token_issue_is_rejected_unsent(
    server: FakeKisServer,
) -> None:
    """review-979 r1 MEDIUM, at the order: another thread holds the token lock (its issue in"""
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    cfg = _config(server, app_key_request_wait_budget_ms=150)
    transport, evidence, _, _ = _build_transport(server, config=cfg)
    attempt = _attempt("behind-token")
    transport._seal_lookup = make_seal_lookup(
        {attempt.attempt_id: build_seal(attempt_id=attempt.attempt_id)}
    )
    held = transport._credential_session._lifecycle._lock
    assert held.acquire(timeout=1.0)
    try:
        result = _send(transport, attempt)
    finally:
        held.release()

    assert result.kind is EgressResultKind.REJECT
    assert server.requests_for(ORDER_PATH) == []
    assert server.requests_for(TOKEN_PATH) == []
    (row,) = [f for kind, f in evidence.records if kind == "TRANSPORT_SEND"]
    assert (row["reason"], row["sent"]) == ("throttled", False)


def test_token_is_issued_once_and_reused_while_fresh(server: FakeKisServer) -> None:
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    mono = FakeMonotonicSource()
    transport, _, _, _ = _build_transport(
        server, config=_config(server, min_send_interval_ms=1), monotonic=mono
    )
    for i in range(2):
        attempt = _attempt(f"reuse-{i}")
        transport._seal_lookup = make_seal_lookup(
            {attempt.attempt_id: build_seal(attempt_id=attempt.attempt_id)}
        )
        mono.advance(10)
        _send(transport, attempt)
    assert len(server.requests_for(TOKEN_PATH)) == 1
    assert len(server.requests_for(ORDER_PATH)) == 2


def test_an_expired_token_within_the_reissue_cooldown_raises_token_stale_with_zero_requests(
    server: FakeKisServer,
) -> None:
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 1}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    mono = FakeMonotonicSource()
    cfg = _config(server, min_send_interval_ms=1, token_reissue_min_interval_s=300)
    transport, evidence, _, _ = _build_transport(server, config=cfg, monotonic=mono)

    attempt1 = _attempt("stale-1")
    transport._seal_lookup = make_seal_lookup(
        {attempt1.attempt_id: build_seal(attempt_id=attempt1.attempt_id)}
    )
    _send(transport, attempt1)
    assert len(server.requests_for(TOKEN_PATH)) == 1
    assert len(server.requests_for(ORDER_PATH)) == 1

    mono.advance(2000)

    attempt2 = _attempt("stale-2")
    transport._seal_lookup = make_seal_lookup(
        {attempt2.attempt_id: build_seal(attempt_id=attempt2.attempt_id)}
    )
    with pytest.raises(TokenStale):
        _send(transport, attempt2)

    assert len(server.requests_for(TOKEN_PATH)) == 1
    assert len(server.requests_for(ORDER_PATH)) == 1
    (stale_record,) = evidence.of_kind("TRANSPORT_TOKEN_STALE")
    assert stale_record["cooldown_remaining_ms"] > 0
    assert stale_record["cooldown_remaining_ms"] == (
        cfg.token_reissue_min_interval_s * 1000 - stale_record["elapsed_ms"]
    )


def test_a_later_attempt_after_the_cooldown_reissues_the_token(
    server: FakeKisServer,
) -> None:
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 1}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    mono = FakeMonotonicSource()
    cfg = _config(server, min_send_interval_ms=1, token_reissue_min_interval_s=1)
    transport, _, _, _ = _build_transport(server, config=cfg, monotonic=mono)

    attempt1 = _attempt("recover-1")
    transport._seal_lookup = make_seal_lookup(
        {attempt1.attempt_id: build_seal(attempt_id=attempt1.attempt_id)}
    )
    _send(transport, attempt1)

    mono.advance(5000)

    attempt2 = _attempt("recover-2")
    transport._seal_lookup = make_seal_lookup(
        {attempt2.attempt_id: build_seal(attempt_id=attempt2.attempt_id)}
    )
    result = _send(transport, attempt2)
    assert result.kind is EgressResultKind.ACK
    assert len(server.requests_for(TOKEN_PATH)) == 2


def test_the_app_secret_never_appears_in_any_evidence_record(
    server: FakeKisServer,
) -> None:
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    custody = InMemoryCredentialCustody(
        {
            APP_KEY_SCOPE: b"app-key-value",
            APP_SECRET_SCOPE: b"unmistakable-secret-marker",
        }
    )
    transport, evidence, _, _ = _build_transport(server, custody=custody)
    attempt = _attempt("secret-1")
    transport._seal_lookup = make_seal_lookup(
        {attempt.attempt_id: build_seal(attempt_id=attempt.attempt_id)}
    )
    _send(transport, attempt)
    dump = repr(evidence.records)
    assert "unmistakable-secret-marker" not in dump
    assert "tok-1" not in dump


def test_the_adapter_holds_no_persistent_raw_credential_attribute(
    server: FakeKisServer,
) -> None:
    """(review F5) After a live send, the adapter instance itself must not be holding any raw"""
    attempt, seal = _live_ack_setup(server)
    transport, _, _, _ = _build_transport(server, seals={attempt.attempt_id: seal})
    _send(transport, attempt)
    for name, value in vars(transport).items():
        assert not isinstance(
            value, (bytes, bytearray)
        ), f"adapter holds a raw bytes-shaped attribute {name!r} after send_once returned"


def test_the_seal_digest_never_appears_on_the_wire(server: FakeKisServer) -> None:
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        ORDER_PATH, status=200, body={"rt_cd": "0", "output": {"ODNO": "1"}}
    )
    attempt = _attempt("wire-1")
    seal = build_seal(attempt_id=attempt.attempt_id)
    transport, _, _, _ = _build_transport(server, seals={attempt.attempt_id: seal})
    _send(transport, attempt)
    for request in server.all_requests:
        assert seal.seal_digest.encode() not in request.body
        assert all(seal.seal_digest not in v for v in request.headers.values())


CANCEL_PATH = "/uapi/domestic-stock/v1/trading/order-rvsecncl"
CANCEL_TR_ID = "VTTC0013U"


def _cancel_config(server: FakeKisServer) -> KisMockTransportConfig:
    """The same config the order tests use, plus the pair that turns the cancel on."""
    base = _config(server)
    return replace(base, cancel_path=CANCEL_PATH, tr_id_cancel=CANCEL_TR_ID)


def _cancel_body() -> bytes:
    return encode_cancel_fields(
        account=ACCOUNT,
        original_order_number="ODNO-1",
        organisation_number="00950",
        quantity=Decimal("10"),
        ord_dvsn=STATIC_BODY_FIELDS["ORD_DVSN"],
        excg_id_dvsn_cd=STATIC_BODY_FIELDS["EXCG_ID_DVSN_CD"],
    )


def test_a_cancel_sends_the_official_order_rvsecncl_body_tr_and_headers(
    server: FakeKisServer,
) -> None:
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        CANCEL_PATH,
        status=200,
        body={
            "rt_cd": "0",
            "msg_cd": "40630000",
            "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": "ODNO-CXL"},
        },
    )
    transport, _, _, _ = _build_transport(server, config=_cancel_config(server))
    outcome = transport.cancel_once(_cancel_body())
    assert outcome == CancelOutcome(
        status="accepted", sent=True, cancel_order_number="ODNO-CXL"
    )
    (request,) = server.requests_for(CANCEL_PATH)
    assert request.method == "POST"
    assert request.headers["tr_id"] == CANCEL_TR_ID
    assert request.headers["authorization"] == "Bearer tok-1"
    assert json.loads(request.body) == {
        "CANO": "11111111",
        "ACNT_PRDT_CD": "01",
        "KRX_FWDG_ORD_ORGNO": "00950",
        "ORGN_ODNO": "ODNO-1",
        "ORD_DVSN": "00",
        "RVSE_CNCL_DVSN_CD": "02",
        "ORD_QTY": "10",
        "ORD_UNPR": "0",
        "QTY_ALL_ORD_YN": "Y",
        "EXCG_ID_DVSN_CD": "KRX",
    }


def test_an_ack_records_the_organisation_number_and_one_without_it_still_acks(
    server: FakeKisServer,
) -> None:
    attempt, seal = _live_ack_setup(server)
    server.set_response(
        ORDER_PATH,
        status=200,
        body={
            "rt_cd": "0",
            "output": {"ODNO": "ODNO-1", "KRX_FWDG_ORD_ORGNO": "00950"},
        },
    )
    transport, evidence, _, _ = _build_transport(
        server, config=_cancel_config(server), seals={attempt.attempt_id: seal}
    )
    assert _send(transport, attempt).kind is EgressResultKind.ACK
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert record[CANCEL_ORGANISATION_FIELD] == "00950"

    other, other_seal = _live_ack_setup(server, side="SELL")
    transport, evidence, _, _ = _build_transport(
        server, config=_cancel_config(server), seals={other.attempt_id: other_seal}
    )
    assert _send(transport, other).kind is EgressResultKind.ACK
    (record,) = evidence.of_kind("TRANSPORT_SEND")
    assert CANCEL_ORGANISATION_FIELD not in record
    with pytest.raises(KisOrderWireCodecError, match="KRX_FWDG_ORD_ORGNO"):
        encode_cancel_fields(
            account=ACCOUNT,
            original_order_number="ODNO-1",
            organisation_number="",
            quantity=Decimal("10"),
            ord_dvsn=STATIC_BODY_FIELDS["ORD_DVSN"],
            excg_id_dvsn_cd=STATIC_BODY_FIELDS["EXCG_ID_DVSN_CD"],
        )


def test_a_cancel_leaves_only_when_the_config_declares_the_pair_and_mode_is_live(
    server: FakeKisServer,
) -> None:
    transport, _, _, _ = _build_transport(server)
    with pytest.raises(SendRefused, match="cancel is off"):
        transport.cancel_once(_cancel_body())
    dry_run = replace(_cancel_config(server), mode="dry_run")
    transport, _, _, _ = _build_transport(server, config=dry_run)
    with pytest.raises(SendRefused, match="not 'live'"):
        transport.cancel_once(_cancel_body())
    assert server.all_requests == []


def test_a_cancel_rt_cd_not_zero_is_rejected_carrying_the_broker_code(
    server: FakeKisServer,
) -> None:
    server.set_response(
        TOKEN_PATH, status=200, body={"access_token": "tok-1", "expires_in": 86400}
    )
    server.set_response(
        CANCEL_PATH,
        status=200,
        body={
            "rt_cd": "1",
            "msg_cd": "40330000",
            "msg1": "정정/취소할 수량이 없습니다.",
            "output": {"KRX_FWDG_ORD_ORGNO": "", "ODNO": ""},
        },
    )
    transport, _, _, _ = _build_transport(server, config=_cancel_config(server))
    outcome = transport.cancel_once(_cancel_body())
    assert outcome.status == "rejected"
    assert outcome.sent is True
    assert outcome.msg_cd == "40330000"
    assert outcome.cancel_order_number is None
