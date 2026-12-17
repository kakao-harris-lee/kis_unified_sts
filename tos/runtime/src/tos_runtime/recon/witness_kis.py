"""``KisStockBrokerWitness`` — the real KIS 모의투자 ``BrokerWitness`` (W3 lane,"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, runtime_checkable
from zoneinfo import ZoneInfo

from tos_runtime.recon.ports import (
    WitnessOrder,
    WitnessOrderState,
    WitnessScope,
    WitnessSnapshot,
    WitnessUnavailable,
)
from tos_runtime.recon.witness_kis_client import (
    KisWitnessClientError,
    KisWitnessHttpClient,
    RawGetResponse,
)
from tos_runtime.recon.witness_kis_config import KisWitnessConfig, refuse_futures_asset
from tos_runtime.transport.kis_mock.account import KisAccountError, split_kis_account

__all__ = [
    "CancelParents",
    "KisOrderRow",
    "KisStockBrokerWitness",
    "KisWitnessCredentialSession",
    "KisWitnessRequestCredentials",
    "KstDateSource",
    "TrustedKstDateSource",
    "confirmed_cancel_parents",
    "odno_key",
    "origin_claims",
]

CancelParents = frozenset[tuple[str, str | None, str | None]]

_TR_CONT_MORE_CODES = ("M", "F")

_YYYYMMDD = re.compile(r"[0-9]{8}")

_HHMMSS = re.compile(r"[0-9]{6}")

_TR_CONT_REQUEST_NEXT = "N"

_CANCELLED = "Y"

_CANCEL_CONFIRMED_QTY_KEYS = ("cncl_cfrm_qty", "cnc_cfrm_qty")


def _decimal_or_none(value: Any) -> Decimal | None:
    """Best-effort ``Decimal`` coercion for a JSON-decoded numeric/string field."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (str, int, float)):
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
    return None


def _finite_decimal_or_none(value: Any) -> Decimal | None:
    """:func:`_decimal_or_none`, but ``NaN``/``sNaN``/``Infinity`` is also ``None``."""
    # SAFETY: `Decimal("NaN") > 0` 는 False 가 아니라 InvalidOperation 이다 — 비유한 가격이 비교에 닿거나 FILL_OBSERVED 행에 가격인 양 적히면 안 된다
    parsed = _decimal_or_none(value)
    return parsed if parsed is not None and parsed.is_finite() else None


def odno_key(raw: str | None) -> str | None:
    """Canonical comparison key for a KIS ODNO: whitespace and leading zeros dropped (a single"""
    text = (raw or "").strip()
    if not text or not (text.isascii() and text.isdigit()):
        return None
    key = text.lstrip("0")
    return key or None


def _cancel_confirmed_qty(row: Mapping[str, Any]) -> Decimal | None:
    """취소확인수량 — what the broker says this cancel withdrew, under either wire spelling.

    The 모의 ``VTTC0081R`` row carries ``cncl_cfrm_qty`` (measured 2026-11-23, #948);
    ``cnc_cfrm_qty`` is the published example's spelling. Both are read so one wire
    rename cannot silently turn «withdrawn» into «not stated».
    """
    # SAFETY: reading only one spelling lets one wire rename silently turn «withdrawn» into «not stated» (the 모의 VTTC0081R row carries ``cncl_cfrm_qty``, measured 2026-11-23, #948; ``cnc_cfrm_qty`` is the published example's)
    for key in _CANCEL_CONFIRMED_QTY_KEYS:
        if key in row:
            return _decimal_or_none(row.get(key))
    return None


def _header_value(secret: bytes) -> str:
    """ASCII-decode one credential for its header. A non-ASCII credential is refused WITHOUT"""
    try:
        return secret.decode("ascii")
    except UnicodeDecodeError:
        pass
    raise ValueError("KIS credential is not ASCII — refusing to send it")


@runtime_checkable
class KisWitnessRequestCredentials(Protocol):
    """What one request needs, valid only inside the ``with`` block that produced it."""

    access_token: str

    def app_key(self) -> bytes:
        """The KIS app key bytes for the ``appkey`` header (raises once the block exits)."""
        ...

    def app_secret(self) -> bytes:
        """The KIS app secret bytes for the ``appsecret`` header (raises once the block"""
        ...


@runtime_checkable
class KisWitnessCredentialSession(Protocol):
    """The injected credential owner this witness asks for one request's credentials"""

    def request_credentials(
        self,
    ) -> AbstractContextManager[KisWitnessRequestCredentials]:
        """Token + app key/secret for one request, inside the ``with`` block only."""
        ...


@runtime_checkable
class KstDateSource(Protocol):
    """Supplies "today" in KST as ``YYYYMMDD`` — the one ambient-time fact 주식일별"""

    def today(self) -> str:
        """Return today's KST calendar date as ``YYYYMMDD``."""
        ...


class _UnixMsReading(Protocol):
    @property
    def unix_ms(self) -> int: ...


class _WallClockLike(Protocol):
    """Structural stand-in for :class:`tos_runtime.calendar.ports.WallClockReference` — kept"""

    def read(self) -> _UnixMsReading | None: ...


class TrustedKstDateSource:
    """``today()`` from a :class:`~tos_runtime.calendar.ports.WallClockReference` — in production"""

    _KST = ZoneInfo("Asia/Seoul")

    def __init__(self, wall_clock: _WallClockLike) -> None:
        self._wall_clock = wall_clock

    def today(self) -> str:
        reading = self._wall_clock.read()
        if reading is None:
            raise WitnessUnavailable(
                "TrustedKstDateSource: no trusted wall-clock reading — refusing to guess the "
                "inquiry date"
            )
        return datetime.fromtimestamp(reading.unix_ms / 1000, tz=self._KST).strftime(
            "%Y%m%d"
        )


def _read_ctx_key(body: Mapping[str, Any], suffix: str, kind: str) -> str:
    name = f"ctx_area_{kind}{suffix}"
    return str(body.get(name) or "").strip()


_FAULT_FIELDS = ("msg_cd", "msg1", "rt_cd", "error_code", "error_description")
_FAULT_MAX_CHARS = 200


def _fault_hint(body: Mapping[str, Any] | None) -> str:
    """KIS's own words for a response this witness refuses to trust, or why there are none."""
    if body is None:
        return "body did not parse as a JSON object"
    named = {
        field: str(body[field])[:_FAULT_MAX_CHARS]
        for field in _FAULT_FIELDS
        if body.get(field) is not None
    }
    if not named:
        return f"body carried none of {list(_FAULT_FIELDS)}, keys={sorted(body)!r}"
    return ", ".join(f"{field}={value!r}" for field, value in named.items())


@dataclass(frozen=True)
class _WalkOutcome:
    """The rows and (for the balance walk only) the ``output2`` block accumulated across"""

    pages: tuple[list[dict[str, Any]] | None, ...]
    output2_first: dict[str, Any] | None

    @property
    def containers_wellformed(self) -> bool:
        """Whether every page carried a genuine ``output1`` list."""
        return all(rows is not None for rows in self.pages)


def _order_rows_or_refuse(
    outcome: _WalkOutcome, *, queried: str
) -> tuple[dict[str, Any], ...]:
    """Every row of a completed order walk, or refuse the whole read (issue #981)."""
    if not outcome.containers_wellformed:
        raise WitnessUnavailable(
            f"KisStockBrokerWitness: an order page for {queried or '(any)'!r} carried no "
            "output1 list (absent, null, or not a list) — a page that contributes no rows "
            "cannot be told from one that listed none, and a row it hid could be an orphan "
            "order; refusing to return a read missing it"
        )
    rows: list[dict[str, Any]] = []
    for page in outcome.pages:
        for row in page or ():
            if not isinstance(row, dict):
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: an order row for {queried or '(any)'!r} is "
                    f"{type(row).__name__}, not an object — a row this witness cannot read "
                    "could be an orphan order; refusing to drop it from the read"
                )
            rows.append(row)
    return tuple(rows)


@dataclass(frozen=True)
class KisOrderRow:
    """One 주식일별주문체결조회 (``VTTC0081R``) ``output1`` row, typed — the ONE parse of that row"""

    odno: str | None
    orgn_odno: str | None
    ord_dt: str | None
    pdno: str | None
    ord_qty: Decimal | None
    tot_ccld_qty: Decimal | None
    rmn_qty: Decimal | None
    rjct_qty: Decimal | None
    cancelled: bool
    avg_prvs: Decimal | None = None
    tot_ccld_amt: Decimal | None = None
    ord_tmd: str | None = None
    sll_buy_dvsn_cd: str | None = None
    cancel_confirmed_qty: Decimal | None = None

    def day_order_lapsed(
        self, *, today: str | None, origins: CancelParents = frozenset()
    ) -> bool:
        """DR-0007 E1: a DAY order whose trading day ended with nothing executed — the ONE"""
        # SAFETY: 만료된 행과 오늘 떠 있는 미체결 행은 주문일 말고는 모양이 같다 (모의 실측 2026-12-09 · 12-11) — today 를 모르면 살아 있는 주문을 만료로 읽고 그 예약을 푼다
        if today is None or self.ord_dt is None or self.ord_dt >= today:
            return False
        key = odno_key(self.odno)
        if key is None or self.cancelled:
            return False
        if self.ord_qty is None or self.ord_qty <= 0 or self.tot_ccld_qty != 0:
            return False
        if self.rjct_qty is None or self.rjct_qty != 0:
            return False
        # SAFETY: 정정이든 취소든 다른 행이 이 주문을 원주문으로 지목하면 결과를 말하는 것은 그 행이다 — 달력만 보고 닫으면 모의가 «별도 행» 으로 적는 취소(#1169)를 만료로 읽는다
        return (key, self.ord_dt, self.pdno) not in origins

    @property
    def cancel_withdrew_remainder(self) -> bool:
        """Whether this row's OWN quantities prove the cancel took the whole working remainder."""
        return self.cancelled and self.cancel_confirmed_covers_outstanding

    def unfilled_cancel_settled(self, cancel_parents: CancelParents) -> bool:
        """Whether a SEPARATE cancel row settles this unfilled order — the measured 모의 shape."""
        # SAFETY: BOTH halves are required — a 취소확인수량 on THIS row that covers everything
        # it did not execute, AND a cancel row of the same read naming it as 원주문. Either
        # half alone is a cancel KIS merely ACCEPTED, and releasing on it frees the capacity
        # of an order that can still fill (measured 2026-11-24 on the 모의 account, #1169:
        # the original row stays cncl_yn=N for ever and states the cancel only as
        # cncl_cfrm_qty, while the cancel itself is a row with its own ODNO).
        if self.cancelled or self.tot_ccld_qty != 0 or self.rmn_qty != 0:
            return False
        if not self.cancel_confirmed_covers_outstanding:
            return False
        key = odno_key(self.odno)
        return key is not None and (key, self.ord_dt, self.pdno) in cancel_parents

    @property
    def cancel_confirmed_covers_outstanding(self) -> bool:
        """Whether 취소확인수량 on this row covers every quantity of it that did not execute."""
        if self.rmn_qty is None or self.rmn_qty < 0:
            return False
        outstanding = self.rmn_qty
        if self.ord_qty is not None and self.tot_ccld_qty is not None:
            # SAFETY: `rmn_qty=0` alone is NOT the withdrawal — KIS may zero 잔량 when it
            # ACCEPTS the cancel, before the exchange confirms it (unmeasured as of
            # 2026-11-23). The quantity that must be proven withdrawn is therefore the
            # larger of the stated remainder and the 주문수량 − 총체결수량 shortfall
            # (#948 리뷰 MEDIUM 2).
            outstanding = max(outstanding, self.ord_qty - self.tot_ccld_qty)
        elif outstanding == 0:
            # SAFETY: a zero remainder whose ordered/filled quantities cannot be read proves
            # nothing — there may be a shortfall this row does not let us compute.
            return False
        if outstanding <= 0:
            return True
        # SAFETY: cncl_yn=Y is the cancel ACCEPTED, not the remainder withdrawn — a row with
        # quantity left can still fill, so only 취소확인수량 covering it closes the row.
        return (
            self.cancel_confirmed_qty is not None
            and self.cancel_confirmed_qty >= outstanding
        )

    @classmethod
    def from_wire(cls, row: Mapping[str, Any]) -> KisOrderRow:
        def _text(name: str) -> str | None:
            value = row.get(name)
            if not isinstance(value, str):
                return None
            return value.strip() or None

        ord_dt = str(row.get("ord_dt") or "").strip()
        ord_tmd = str(row.get("ord_tmd") or "").strip()
        return cls(
            odno=_text("odno"),
            orgn_odno=_text("orgn_odno"),
            ord_dt=ord_dt if _YYYYMMDD.fullmatch(ord_dt) is not None else None,
            ord_tmd=ord_tmd if _HHMMSS.fullmatch(ord_tmd) is not None else None,
            pdno=_text("pdno"),
            ord_qty=_decimal_or_none(row.get("ord_qty")),
            tot_ccld_qty=_decimal_or_none(row.get("tot_ccld_qty")),
            rmn_qty=_decimal_or_none(row.get("rmn_qty")),
            rjct_qty=_decimal_or_none(row.get("rjct_qty")),
            cancelled=str(row.get("cncl_yn") or "").strip() == _CANCELLED,
            avg_prvs=_finite_decimal_or_none(row.get("avg_prvs")),
            tot_ccld_amt=_finite_decimal_or_none(row.get("tot_ccld_amt")),
            sll_buy_dvsn_cd=_text("sll_buy_dvsn_cd"),
            cancel_confirmed_qty=_cancel_confirmed_qty(row),
        )


def confirmed_cancel_parents(rows: Iterable[KisOrderRow]) -> CancelParents:
    """Every ``(원주문 key, 주문일, 종목)`` a SEPARATE cancel row of the same read confirms."""
    # SAFETY: 종목까지 키에 넣는다 — observe() 는 종목별 walk 를 이어 붙이므로, 한 종목의 취소 행이 다른 종목의 같은 ODNO 를 가진 행을 거둬 간 것으로 읽히면 안 된다 (#1172 리뷰 LOW)
    return frozenset(
        (parent, row.ord_dt, row.pdno)
        for row in rows
        if row.cancelled
        and row.tot_ccld_qty == 0
        and (parent := odno_key(row.orgn_odno)) is not None
    )


def origin_claims(rows: Iterable[KisOrderRow]) -> CancelParents:
    """Every ``(원주문 key, 주문일, 종목)`` ANY row of this read names as its 원주문 (정정 · 취소)."""
    return frozenset(
        (parent, row.ord_dt, row.pdno)
        for row in rows
        if (parent := odno_key(row.orgn_odno)) is not None
    )


class KisStockBrokerWitness:
    """A :class:`~tos_runtime.recon.ports.BrokerWitness` over the real KIS 모의투자 stock"""

    def __init__(
        self,
        *,
        config: KisWitnessConfig,
        client: KisWitnessHttpClient,
        credential_session: KisWitnessCredentialSession,
        date_source: KstDateSource,
        asset: str = "stock",
        date_header_sink: Callable[[str | None], None] | None = None,
        day_order_expiry: bool = False,
    ) -> None:
        """Wire this witness's dependencies (all injected — no ambient state beyond the"""
        refuse_futures_asset(asset)
        self._config = config
        self._client = client
        self._credential_session = credential_session
        self._date_source = date_source
        self._date_header_sink = date_header_sink
        self._day_order_expiry = day_order_expiry

    def observe(
        self,
        scope: WitnessScope,
        *,
        today: str | None = None,
        deadline_expired: Callable[[], bool] | None = None,
        before_balance: Callable[[], None] | None = None,
    ) -> WitnessSnapshot:
        """Observe this account's stock positions/cash and today's stock order fills."""
        try:
            cano, acnt_prdt_cd = self._split_account(scope.account)
            today = today or self._date_source.today()
            older_dates = sorted(set(scope.order_dates) - {today})
            dates = (today, *older_dates)
            rows: tuple[KisOrderRow, ...] = ()
            for date in older_dates:
                rows += self._read_order_rows(
                    cano, acnt_prdt_cd, scope, date, deadline_expired=deadline_expired
                )
            if before_balance is not None:
                before_balance()
            positions, cash, positions_complete = self._read_balance(
                cano, acnt_prdt_cd, scope, deadline_expired=deadline_expired
            )
            rows = (
                self._read_order_rows(
                    cano, acnt_prdt_cd, scope, today, deadline_expired=deadline_expired
                )
                + rows
            )
        except WitnessUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - the port's own two-outcome contract
            raise WitnessUnavailable(
                f"KisStockBrokerWitness.observe: could not complete — {type(exc).__name__}"
            ) from exc

        cancel_parents = confirmed_cancel_parents(rows)
        origins = origin_claims(rows)
        return WitnessSnapshot(
            observed_at_generation=scope.as_of_generation,
            orders=tuple(
                self._order_from_row(
                    row,
                    cancel_parents=cancel_parents,
                    origins=origins,
                    today=today,
                    day_order_expiry=self._day_order_expiry,
                )
                for row in rows
            ),
            positions=positions,
            positions_complete=positions_complete,
            cash=cash,
            provenance="kis-mock-stock",
            independent_of_evidence_store=True,
            order_inquiry_date=today if len(dates) == 1 else None,
        )

    def order_rows(
        self,
        scope: WitnessScope,
        *,
        inquiry_date: str | None = None,
        deadline_expired: Callable[[], bool] | None = None,
    ) -> tuple[str, tuple[KisOrderRow, ...]]:
        """One date's 주식일별주문체결조회 rows — no balance read (the post-ACK fill observer's"""
        try:
            cano, acnt_prdt_cd = self._split_account(scope.account)
            date = inquiry_date or self._date_source.today()
            return date, self._read_order_rows(
                cano, acnt_prdt_cd, scope, date, deadline_expired=deadline_expired
            )
        except WitnessUnavailable:
            raise
        except (
            Exception
        ) as exc:  # noqa: BLE001 - same two-outcome contract as observe()
            raise WitnessUnavailable(
                f"KisStockBrokerWitness.order_rows: could not complete — {type(exc).__name__}"
            ) from exc

    @staticmethod
    def _split_account(account: str) -> tuple[str, str]:
        """Split ``scope.account`` into KIS's ``(CANO, ACNT_PRDT_CD)`` pair."""
        try:
            parsed = split_kis_account(account)
        except KisAccountError as exc:
            raise WitnessUnavailable(
                f"KisStockBrokerWitness: scope.account is not a KIS 8-2 account ({exc}) — this "
                "witness cannot answer for a non-KIS-shaped account identifier."
            ) from None
        return parsed.cano, parsed.acnt_prdt_cd

    @staticmethod
    def _headers(
        credentials: KisWitnessRequestCredentials, *, tr_id: str, tr_cont: str
    ) -> dict[str, str]:
        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {credentials.access_token}",
            "appkey": _header_value(credentials.app_key()),
            "appsecret": _header_value(credentials.app_secret()),
            "tr_id": tr_id,
            "custtype": "P",
        }
        if tr_cont:
            headers["tr_cont"] = tr_cont
        return headers

    def _get_page(
        self, *, path: str, tr_id: str, params: Mapping[str, str], tr_cont: str
    ) -> RawGetResponse:
        with self._credential_session.request_credentials() as credentials:
            try:
                response = self._client.get(
                    path,
                    headers=self._headers(credentials, tr_id=tr_id, tr_cont=tr_cont),
                    params=params,
                )
                self._observe_date_header(response)
                return response
            except KisWitnessClientError as exc:
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: transport failure on {path} — "
                    f"{type(exc).__name__}"
                ) from exc

    def _observe_date_header(self, response: RawGetResponse) -> None:
        """Hand this response's ``Date`` to the skew meter, if one is wired (issue #1138)."""
        # SAFETY: 측정 실패가 읽기를 깨면 안 된다 — 이 훅은 판정 입력일 뿐 증인의 답이 아니다
        if self._date_header_sink is None:
            return
        try:
            self._date_header_sink(response.headers.get("date"))
        except Exception:  # noqa: BLE001 - a failed measurement is not a failed read
            return

    def _walk_continuation(
        self,
        *,
        path: str,
        tr_id: str,
        build_params: Any,
        deadline_expired: Callable[[], bool] | None = None,
    ) -> _WalkOutcome:
        """Walk ``CTX_AREA_FK100``/``NK100`` to completion, or raise."""
        pages: list[list[dict[str, Any]] | None] = []
        output2_first: dict[str, Any] | None = None
        fk = nk = ""
        for index in range(self._config.max_pages):
            if deadline_expired is not None and deadline_expired():
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: {tr_id} walk stopped by the caller's deadline "
                    f"before page {index} — refusing to return a partial order/holdings "
                    "list (the same answer our own max_pages cap gives)"
                )
            tr_cont = "" if index == 0 else _TR_CONT_REQUEST_NEXT
            response = self._get_page(
                path=path, tr_id=tr_id, params=build_params(fk, nk), tr_cont=tr_cont
            )
            if response.status != 200:
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: page {index} of {tr_id} returned HTTP "
                    f"{response.status} (expected 200) — refusing to trust its body "
                    f"[{_fault_hint(response.json)}]"
                )
            if response.json is None:
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: page {index} of {tr_id} did not parse as "
                    "JSON"
                )
            body = response.json
            rt_cd = str(body.get("rt_cd") or "").strip()
            if rt_cd != "0":
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: page {index} of {tr_id} rejected "
                    f"[{_fault_hint(body)}]"
                )
            rows = body.get("output1")
            pages.append(rows if isinstance(rows, list) else None)
            if output2_first is None:
                out2 = body.get("output2")
                if isinstance(out2, list) and out2 and isinstance(out2[0], dict):
                    output2_first = out2[0]

            next_fk = _read_ctx_key(body, "100", "fk")
            next_nk = _read_ctx_key(body, "100", "nk")
            tr_cont_out = str(response.headers.get("tr_cont") or "").strip()
            more = tr_cont_out in _TR_CONT_MORE_CODES

            if not more:
                return _WalkOutcome(tuple(pages), output2_first)

            # SAFETY: 커서가 없거나 제자리면 1 페이지를 다시 청하게 되고, 그 재요청에 브로커가 tr_cont=F 로 답하면 걸음은 1 페이지만 두 번 담은 «완전한» 목록으로 끝난다 — 나머지 페이지의 주문이 빠진 채 orphan 점검이 완전하다고 믿는다
            if not next_fk and not next_nk:
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: page {index} of {tr_id} answered "
                    f"tr_cont={tr_cont_out!r} (more follows) but returned no "
                    "continuation key — cannot walk further, refusing to return a "
                    "partial result"
                )
            if (next_fk, next_nk) == (fk, nk):
                raise WitnessUnavailable(
                    f"KisStockBrokerWitness: continuation keys did not advance on page "
                    f"{index} of {tr_id} while tr_cont={tr_cont_out!r} still signalled "
                    "more — a further request would repeat this page; refusing to loop "
                    "or return a partial result"
                )
            fk, nk = next_fk, next_nk
        raise WitnessUnavailable(
            f"KisStockBrokerWitness: {tr_id} walk stopped at max_pages="
            f"{self._config.max_pages} while the broker was still signalling more — "
            "this is OUR cap, not the broker's end-of-set; refusing to return a "
            "partial holdings/order list (contrast tools/broker_probes/probes_balance.py, "
            "which is allowed to report a lower bound — a WitnessSnapshot may not)"
        )

    def _read_balance(
        self,
        cano: str,
        acnt_prdt_cd: str,
        scope: WitnessScope,
        *,
        deadline_expired: Callable[[], bool] | None = None,
    ) -> tuple[tuple[tuple[str, Decimal], ...], Decimal | None, bool]:
        """주식 잔고조회 — mirrors ``tools/broker_probes/probes_balance.py``'s own"""

        def build_params(fk: str, nk: str) -> dict[str, str]:
            return {
                "CANO": cano,
                "ACNT_PRDT_CD": acnt_prdt_cd,
                "AFHR_FLPR_YN": "N",
                "OFL_YN": "",
                "INQR_DVSN": "02",
                "UNPR_DVSN": "01",
                "FUND_STTL_ICLD_YN": "N",
                "FNCG_AMT_AUTO_RDPT_YN": "N",
                "PRCS_DVSN": "01",
                "CTX_AREA_FK100": fk,
                "CTX_AREA_NK100": nk,
            }

        outcome = self._walk_continuation(
            path=self._config.balance_path,
            tr_id=self._config.balance_tr_id,
            build_params=build_params,
            deadline_expired=deadline_expired,
        )

        instruments = {key.instrument for key in scope.instrument_keys}
        positions: list[tuple[str, Decimal]] = []
        complete = outcome.containers_wellformed
        for rows in outcome.pages:
            for row in rows if rows is not None else ():
                if not isinstance(row, dict):
                    complete = False
                    continue
                raw_symbol = row.get("pdno")
                symbol = raw_symbol.strip() if isinstance(raw_symbol, str) else ""
                qty = _decimal_or_none(row.get("hldg_qty"))
                if not symbol or qty is None:
                    complete = False
                    continue
                if qty <= 0:
                    continue
                if instruments and symbol not in instruments:
                    continue
                positions.append((symbol, qty))

        cash = (
            _decimal_or_none(outcome.output2_first.get("dnca_tot_amt"))
            if outcome.output2_first is not None
            else None
        )
        return tuple(positions), cash, complete

    def _read_order_rows(
        self,
        cano: str,
        acnt_prdt_cd: str,
        scope: WitnessScope,
        today: str,
        *,
        deadline_expired: Callable[[], bool] | None = None,
    ) -> tuple[KisOrderRow, ...]:
        """주식일별주문체결조회 — mirrors ``tools/broker_probes/probes_order.py``'s own"""
        symbols = [key.instrument for key in scope.instrument_keys] or [""]

        orders: list[KisOrderRow] = []
        for symbol in symbols:

            def build_params(
                fk: str, nk: str, *, symbol: str = symbol
            ) -> dict[str, str]:
                return {
                    "CANO": cano,
                    "ACNT_PRDT_CD": acnt_prdt_cd,
                    "INQR_STRT_DT": today,
                    "INQR_END_DT": today,
                    "SLL_BUY_DVSN_CD": "00",
                    "PDNO": symbol,
                    "CCLD_DVSN": "00",
                    "INQR_DVSN": "00",
                    "INQR_DVSN_3": "00",
                    "ORD_GNO_BRNO": "",
                    "ODNO": "",
                    "INQR_DVSN_1": "",
                    "CTX_AREA_FK100": fk,
                    "CTX_AREA_NK100": nk,
                    "EXCG_ID_DVSN_CD": "KRX",
                }

            outcome = self._walk_continuation(
                path=self._config.order_inquiry_path,
                tr_id=self._config.order_inquiry_tr_id,
                build_params=build_params,
                deadline_expired=deadline_expired,
            )
            for row in _order_rows_or_refuse(outcome, queried=symbol):
                orders.append(KisOrderRow.from_wire(row))
        return tuple(orders)

    @staticmethod
    def _order_from_row(
        row: KisOrderRow,
        *,
        cancel_parents: CancelParents = frozenset(),
        origins: CancelParents = frozenset(),
        today: str | None = None,
        day_order_expiry: bool = False,
    ) -> WitnessOrder:
        filled_qty = row.tot_ccld_qty
        remaining_qty = row.rmn_qty

        if row.cancelled:
            if row.cancel_withdrew_remainder:
                # SAFETY: a remainder the broker confirmed it withdrew can never fill again,
                # so the REMAINING EXECUTABLE quantity is zero; reading rmn_qty here instead
                # would hold the reservation of every such cancel for ever (#948).
                remaining_qty = Decimal("0")
            state = WitnessOrderState.CANCELLED
        elif row.unfilled_cancel_settled(cancel_parents):
            # SAFETY: the measured 모의 cancel leaves cncl_yn=N on the ORIGINAL row (#1169) —
            # read as merely ACKED it reports an order that can never fill again as live, and
            # the reservation behind it is held for ever.
            state = WitnessOrderState.CANCELLED
        elif filled_qty is not None and filled_qty > 0:
            state = (
                WitnessOrderState.FILLED
                if remaining_qty is not None and remaining_qty <= 0
                else WitnessOrderState.PARTIAL
            )
        elif filled_qty is not None and filled_qty == 0:
            if day_order_expiry and row.day_order_lapsed(today=today, origins=origins):
                # SAFETY: 브로커는 만료를 표시하지 않고 잔여 칸에 주문 수량을 그대로 둔다 (모의 실측 2026-12-09) — 그 값을 옮기면 영수증의 «남은 실행 가능 수량 0» 과 어긋나 해제가 영원히 보류된다 (DR-0007 E2)
                remaining_qty = Decimal("0")
                state = WitnessOrderState.EXPIRED
            else:
                state = WitnessOrderState.ACKED
        else:
            state = WitnessOrderState.UNKNOWN

        return WitnessOrder(
            attempt_id=None,
            broker_execution_id=row.odno,
            quantity=filled_qty,
            remaining=remaining_qty,
            state=state,
            order_date=row.ord_dt,
            order_time=row.ord_tmd,
            origin_execution_id=(
                row.orgn_odno if odno_key(row.orgn_odno) is not None else None
            ),
        )
