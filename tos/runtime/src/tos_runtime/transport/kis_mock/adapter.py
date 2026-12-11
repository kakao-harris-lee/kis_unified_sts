"""``KisMockTransport`` — the KIS 모의투자(paper) stock ``Transport`` implementation"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from tos.canonical import CanonicalDecimal
from tos.egressgw import SendSeal
from tos.engine import (
    AttemptRequest,
    EgressResultKind,
    EgressResultPayload,
    InstrumentKey,
)
from tos.ordering import OrderingEvent

from tos_runtime.time.sources import MonotonicSource
from tos_runtime.transport.kis_mock.client import (
    KisMockConnectionError,
    KisMockHttpClient,
    KisMockTimeoutError,
    RawResponse,
    kis_fault_fields,
)
from tos_runtime.transport.kis_mock.codec import KisOrderWireCodec
from tos_runtime.transport.kis_mock.config import KisMockTransportConfig
from tos_runtime.transport.kis_mock.credential_session import KisCredentialSession
from tos_runtime.transport.kis_mock.pacer import KisPacingRefused
from tos_runtime.transport.kis_mock.token import TokenStale

__all__ = [
    "CANCEL_ORGANISATION_FIELD",
    "CancelOutcome",
    "EvidenceRecorder",
    "KisMockAdapterError",
    "KisMockTransport",
    "SealLookup",
    "SendRefused",
    "SendStamp",
    "TokenStale",
]


def _server_fault(response: RawResponse) -> dict[str, Any]:
    """KIS's own fault code/message from a 5xx body, when that body parsed (issue #1155)."""
    extra: dict[str, Any] = {"reason": "server_error"}
    extra.update(kis_fault_fields(response.json))
    return extra


CANCEL_ORGANISATION_FIELD = "krx_fwdg_ord_orgno"


def _ack_organisation(output: Mapping[str, Any]) -> dict[str, Any]:
    """The ACK's 한국거래소전송주문조직번호, which a later cancel of this order needs (C1)."""
    # SAFETY: 없으면 칸을 쓰지 않는다 — 접수는 그대로 ACK 이고 그 주문만 «취소 불가» 가 된다; 여기서 거절하면 취소 때문에 접수 판정이 바뀐다 (설계 §3)
    organisation = output.get("KRX_FWDG_ORD_ORGNO")
    if not organisation:
        return {}
    return {CANCEL_ORGANISATION_FIELD: organisation}


@dataclass(frozen=True)
class CancelOutcome:
    """One cancel POST's answer — it releases no reservation (설계 §2 불변식 4: 해제는 재조회한 행만)."""

    status: Literal["accepted", "rejected", "unknown"]
    sent: bool
    cancel_order_number: str | None = None
    msg_cd: str | None = None
    msg1: str | None = None
    reason: str | None = None


def _map_cancel_response(response: RawResponse) -> CancelOutcome:
    """Classify one cancel response from ``rt_cd`` alone (design §4; measured 2026-12-03)."""
    body = response.json if isinstance(response.json, dict) else {}
    fault = kis_fault_fields(body)
    if response.status >= 500 or "rt_cd" not in body:
        # SAFETY: 접수 여부를 모르는 응답이다 — rejected 로 적으면 접수된 취소를 «보내지 않은 것» 으로 읽고 또 보낸다
        return CancelOutcome(
            status="unknown",
            sent=True,
            reason="server_error" if response.status >= 500 else "rt_cd_absent",
            msg_cd=fault.get("msg_cd"),
            msg1=fault.get("msg1"),
        )
    if body.get("rt_cd") == "0":
        output = body.get("output")
        odno = output.get("ODNO") if isinstance(output, dict) else None
        return CancelOutcome(
            status="accepted", sent=True, cancel_order_number=odno or None
        )
    return CancelOutcome(
        status="rejected",
        sent=True,
        msg_cd=fault.get("msg_cd"),
        msg1=fault.get("msg1"),
    )


@dataclass(frozen=True)
class SendStamp:
    """What a send is stamped with AT SEND START, before any network call (issue #1127)."""

    trading_date: str | None = None
    started_time: str | None = None


def _read_stamp(reader: Callable[[], str | None] | None) -> str | None:
    """One stamp reader's answer, or ``None``. Never raises: the ACK must reach the inbox."""
    if reader is None:
        return None
    try:
        return reader()
    except Exception:  # noqa: BLE001 - the ACK must reach the inbox regardless
        return None


class KisMockAdapterError(Exception):
    """A structural fault in this adapter's own configuration/wiring (e.g. an unrecognized"""


class SendRefused(Exception):
    """This attempt is refused before any network call — either no sealed outbound exists for"""


@runtime_checkable
class SealLookup(Protocol):
    """Resolves one attempt's :class:`~tos.egressgw.SendSeal` (built by the gateway before the"""

    def __call__(self, attempt_id: str) -> SendSeal | None:
        """Return the sealed outbound for ``attempt_id``, or ``None`` if none exists."""
        ...


@runtime_checkable
class EvidenceRecorder(Protocol):
    """Records one evidence entry. The compose root adapts this to the real evidence store in"""

    def __call__(self, kind: str, fields: Mapping[str, Any]) -> None:
        """Durably (from the caller's perspective) record one evidence entry."""
        ...


class KisMockTransport:
    """The KIS 모의투자 stock-order ``Transport`` (see module docstring for the full contract)."""

    def __init__(
        self,
        *,
        config: KisMockTransportConfig,
        client: KisMockHttpClient,
        monotonic: MonotonicSource,
        seal_lookup: SealLookup,
        evidence_sink: EvidenceRecorder,
        credential_session: KisCredentialSession,
        trading_date_now: Callable[[], str | None] | None = None,
        send_time_now: Callable[[], str | None] | None = None,
    ) -> None:
        """Wire this transport's dependencies (all injected — no ambient state)."""
        # SAFETY: 이 자리에 custody 로 개인 세션을 짓는 가지가 있으면 그 세션은 SharedAppKeyGate 를 갖지 않는다 — 배선 실수가 조용히 앱 키 한도를 비껴간다 (#1161)
        self._config = config
        self._client = client
        self._monotonic = monotonic
        self._seal_lookup = seal_lookup
        self._evidence = evidence_sink
        self._trading_date_now = trading_date_now
        self._send_time_now = send_time_now
        self._credential_session = credential_session

    def send_once(
        self,
        attempt: AttemptRequest,
        *,
        instrument_key: InstrumentKey,  # noqa: ARG002
        coordinates: tuple[tuple[str, str | None], ...],  # noqa: ARG002
        quantity: CanonicalDecimal | None = None,  # noqa: ARG002
        price: CanonicalDecimal | None = None,  # noqa: ARG002
        side: str | None = None,  # noqa: ARG002
        reference: OrderingEvent = OrderingEvent(),  # noqa: ARG002
        seal_digest: str | None = None,  # noqa: ARG002
    ) -> EgressResultPayload:
        """Transmit ``attempt`` exactly once (or refuse before ever reaching the network)."""
        seal, tr_id, body_bytes = self._prepare_send(attempt)
        if self._config.mode == "dry_run":
            return self._dry_run_result(attempt.attempt_id, seal, tr_id, body_bytes)
        return self._perform_live_send(
            attempt.attempt_id, seal, tr_id, body_bytes, stamp=self._stamp_send()
        )

    def cancel_once(self, body: bytes) -> CancelOutcome:
        """POST one 전량취소 (``order_rvsecncl``) for an order this leaf already placed."""
        tr_id, path = self._cancel_route()
        try:
            access_token = self._ensure_token_string()
            with self._credential_session.app_credentials() as credentials:
                response = self._client.post_order(
                    tr_id,
                    body,
                    access_token=access_token,
                    app_key=credentials.app_key(),
                    app_secret=credentials.app_secret(),
                    path=path,
                )
        except KisPacingRefused:
            # SAFETY: 페이서가 슬롯을 주지 않으면 아무것도 나가지 않았다 — sent=True 로 적으면 호출자가 보낸 적 없는 취소를 시도 횟수에 센다
            return CancelOutcome(status="rejected", sent=False, reason="throttled")
        except KisMockTimeoutError:
            return CancelOutcome(status="unknown", sent=True, reason="socket_timeout")
        except KisMockConnectionError:
            return CancelOutcome(status="unknown", sent=True, reason="connection_error")
        return _map_cancel_response(response)

    def _cancel_route(self) -> tuple[str, str]:
        """The configured cancel TR id + path, or refuse before any network call."""
        tr_id, path = self._config.tr_id_cancel, self._config.cancel_path
        if tr_id is None or path is None:
            raise SendRefused(
                "KisMockTransport.cancel_once: cancel is off — this config declares no "
                "tr_id_cancel/cancel_path pair; zero network"
            )
        if self._config.mode != "live":
            # SAFETY: dry_run 은 «아무 주문성 POST 도 나가지 않는다» 는 약속이다 — 취소만 진짜로 나가면 그 약속이 거짓이 된다
            raise SendRefused(
                f"KisMockTransport.cancel_once: mode is {self._config.mode!r}, not 'live' "
                "— zero network"
            )
        return tr_id, path

    def _prepare_send(self, attempt: AttemptRequest) -> tuple[SendSeal, str, bytes]:
        """Resolve the seal, pick the TR id, and verify the digest binding (decision 3)."""
        seal = self._seal_lookup(attempt.attempt_id)
        if seal is None:
            self._evidence(
                "TRANSPORT_SEND_REFUSED_NO_SEAL", {"attempt_id": attempt.attempt_id}
            )
            raise SendRefused(
                f"KisMockTransport.send_once: no SendSeal available for attempt "
                f"{attempt.attempt_id!r} — zero network"
            )

        tr_id = self._tr_id_for_side(seal.outbound_side)
        body_bytes = KisOrderWireCodec.encode(
            seal,
            field_map=self._config.field_map,
            static_body_fields=self._config.static_body_fields,
            price_scale=self._config.price_scale,
        )
        computed_digest = KisOrderWireCodec.digest(body_bytes)

        if computed_digest != seal.request_bytes_digest:
            self._evidence(
                "TRANSPORT_BINDING_MISMATCH",
                {
                    "attempt_id": attempt.attempt_id,
                    "seal_digest": seal.seal_digest,
                    "computed_request_bytes_digest": computed_digest,
                    "sealed_request_bytes_digest": seal.request_bytes_digest,
                },
            )
            raise SendRefused(
                f"KisMockTransport.send_once: request_bytes_digest mismatch for attempt "
                f"{attempt.attempt_id!r} — zero network (decision 3)"
            )
        return seal, tr_id, body_bytes

    def _dry_run_result(
        self, attempt_id: str, seal: SendSeal, tr_id: str, body_bytes: bytes
    ) -> EgressResultPayload:
        """decision 9 — zero network; the request bytes were already built and digest-verified"""
        self._evidence(
            "TRANSPORT_DRY_RUN",
            {
                "attempt_id": attempt_id,
                "seal_digest": seal.seal_digest,
                "request_bytes_digest": KisOrderWireCodec.digest(body_bytes),
                "tr_id": tr_id,
            },
        )
        return EgressResultPayload(
            instrument_key=seal.instrument_key,
            attempt_id=attempt_id,
            kind=EgressResultKind.UNKNOWN,
            broker_execution_id=None,
            reference=seal.reference,
        )

    def _perform_live_send(
        self,
        attempt_id: str,
        seal: SendSeal,
        tr_id: str,
        body_bytes: bytes,
        *,
        stamp: SendStamp,
    ) -> EgressResultPayload:
        """decision 2/6 — exactly one POST, paced by the app key's pacer, with typed-fault"""
        try:
            access_token = self._ensure_token_string()
        except KisPacingRefused as exc:
            return self._pacing_refused(attempt_id, seal, exc, stamp=stamp)
        try:
            with self._credential_session.app_credentials() as credentials:
                t0 = self._monotonic.now_ms()
                response = self._client.post_order(
                    tr_id,
                    body_bytes,
                    access_token=access_token,
                    app_key=credentials.app_key(),
                    app_secret=credentials.app_secret(),
                    path=self._config.order_path,
                )
        except KisPacingRefused as exc:
            return self._pacing_refused(attempt_id, seal, exc, stamp=stamp)
        except KisMockTimeoutError:
            return self._finish(
                attempt_id=attempt_id,
                seal=seal,
                kind=EgressResultKind.TIMEOUT,
                broker_execution_id=None,
                t0=t0,
                extra={"reason": "socket_timeout"},
                status=None,
                stamp=stamp,
            )
        except KisMockConnectionError:
            return self._finish(
                attempt_id=attempt_id,
                seal=seal,
                kind=EgressResultKind.UNKNOWN,
                broker_execution_id=None,
                t0=t0,
                extra={"reason": "connection_error"},
                status=None,
                stamp=stamp,
            )
        kind, broker_execution_id, extra = self._map_response(response)
        return self._finish(
            attempt_id=attempt_id,
            seal=seal,
            kind=kind,
            broker_execution_id=broker_execution_id,
            t0=t0,
            extra=extra,
            status=response.status,
            stamp=stamp,
        )

    def _pacing_refused(
        self,
        attempt_id: str,
        seal: SendSeal,
        exc: KisPacingRefused,
        *,
        stamp: SendStamp,
    ) -> EgressResultPayload:
        """The app key's pacer refused this attempt's slot: nothing was sent, so ``REJECT``"""
        return self._finish(
            attempt_id=attempt_id,
            seal=seal,
            kind=EgressResultKind.REJECT,
            broker_execution_id=None,
            t0=self._monotonic.now_ms(),
            extra={
                "reason": "throttled",
                "throttle_source": "app_key_pacer",
                "sent": False,
                "detail": str(exc),
            },
            status=None,
            stamp=stamp,
        )

    def _tr_id_for_side(self, side: str) -> str:
        if side == "BUY":
            return self._config.tr_id_buy
        if side == "SELL":
            return self._config.tr_id_sell
        raise KisMockAdapterError(
            f"KisMockTransport: unrecognized side {side!r} — expected 'BUY' or 'SELL'"
        )

    def _ensure_token_string(self) -> str:
        """Return the bearer access token string for the send about to happen."""
        return self._credential_session.ensure_token_string()

    def _map_response(
        self, response: RawResponse
    ) -> tuple[EgressResultKind, str | None, dict[str, Any]]:
        """Map one KIS HTTP response to ``(kind, broker_execution_id, evidence_extra)``."""
        if response.status >= 500:
            # SAFETY: 500 은 본문이 EGW00201(한도)이어도 UNKNOWN 이다 — 접수 여부를 모르므로 재조회가 판정한다; REJECT 로 바꾸면 접수된 주문을 미접수로 적는다
            return EgressResultKind.UNKNOWN, None, _server_fault(response)
        if response.json is None:
            return EgressResultKind.UNKNOWN, None, {"reason": "malformed_json"}
        if "rt_cd" not in response.json:
            return EgressResultKind.UNKNOWN, None, {"reason": "rt_cd_absent"}
        rt_cd = response.json.get("rt_cd")
        if rt_cd == "0":
            raw_output = response.json.get("output")
            output: dict[str, Any] = raw_output if isinstance(raw_output, dict) else {}
            odno = output.get("ODNO")
            if not odno:
                return EgressResultKind.UNKNOWN, None, {"reason": "ack_missing_odno"}
            return EgressResultKind.ACK, odno, _ack_organisation(output)
        msg_cd = response.json.get("msg_cd")
        extra: dict[str, Any] = {"msg_cd": msg_cd, "msg1": response.json.get("msg1")}
        if msg_cd == "EGW00201":
            extra["reason"] = "throttled"
        return EgressResultKind.REJECT, None, extra

    def _finish(
        self,
        *,
        attempt_id: str,
        seal: SendSeal,
        kind: EgressResultKind,
        broker_execution_id: str | None,
        t0: int,
        extra: Mapping[str, Any],
        status: int | None,
        stamp: SendStamp,
    ) -> EgressResultPayload:
        latency_ms = self._monotonic.now_ms() - t0
        self._evidence(
            "TRANSPORT_SEND",
            {
                "attempt_id": attempt_id,
                "seal_digest": seal.seal_digest,
                "kind": kind.value,
                "status": status,
                "latency_ms": latency_ms,
                "trading_date": stamp.trading_date,
                "send_started_time": stamp.started_time,
                **extra,
            },
        )
        return EgressResultPayload(
            instrument_key=seal.instrument_key,
            attempt_id=attempt_id,
            kind=kind,
            broker_execution_id=broker_execution_id,
            reference=seal.reference,
            trading_date=(
                stamp.trading_date if broker_execution_id is not None else None
            ),
        )

    def _stamp_send(self) -> SendStamp:
        """The injected date and local time at send start, each ``None`` when unreadable."""
        return SendStamp(
            trading_date=_read_stamp(self._trading_date_now),
            started_time=_read_stamp(self._send_time_now),
        )
