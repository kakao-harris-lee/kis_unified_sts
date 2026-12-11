"""Order-capable probes — 모의투자 ONLY, dry-run unless ``--confirm``."""

from __future__ import annotations

import argparse
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from tools.broker_probes.common import (
    MOCK_BASE_URL,
    STATUS_TRANSIENT_TRANSPORT,
    Outcome,
    Pacer,
    ProbeError,
    ProbeRun,
    Retries,
    SafetyViolation,
    assert_mock_host,
    assert_mock_trading_tr,
    assert_no_live_futures_config,
    build_auth_config,
    call_evidence,
    classify_answer,
    dry_run_banner,
    http_json,
    http_json_with_headers,
    is_rate_limited,
    probe_token_cache_dir,
    record_retry,
    require_account,
    resolve_credentials,
    resolve_out_dir,
    retry_once,
    rt_cd_of,
    summarize_latencies,
    transport_excerpt,
    transport_transient_types,
    warn_shared_token_cache,
)
from tools.broker_probes.registry import ProbeSpec, get

# SAFETY: 이 계좌의 주식 주문 조회를 읽는 독법 셋 — 끝까지 걸었는가(walk_pages: 연속 요청마다 tr_cont='N', 끝은 응답 tr_cont 헤더가 정한다) · 이 행에 아직 체결될 수량이 있는가(row_has_working_quantity) · 조회 질의(ORDER_PARAMS) — 을 mock_flatten · mock_flat_check · P-SC 와 공유한다 (#948); 여기서 두 번째 사본을 만들면 한 도구가 «끝났다/닫혔다» 로 읽는 것을 다른 도구가 «더 있다/살아 있다» 로 읽어 호가창에 남은 프로브 주문의 경고가 조용히 사라진다
from tools.tos_cp3.ops import mock_flat_check as ccld

KST = ZoneInfo("Asia/Seoul")

_FUT_ORDER_PATH = "/uapi/domestic-futureoption/v1/trading/order"
_FUT_CANCEL_PATH = "/uapi/domestic-futureoption/v1/trading/order-rvsecncl"
_FUT_INQUIRE_PATH = "/uapi/domestic-futureoption/v1/trading/inquire-ccnl"
_STOCK_ORDER_PATH = "/uapi/domestic-stock/v1/trading/order-cash"
_STOCK_CANCEL_PATH = "/uapi/domestic-stock/v1/trading/order-rvsecncl"
_STOCK_BALANCE_PATH = "/uapi/domestic-stock/v1/trading/inquire-balance"
_STOCK_DAILY_CCLD_PATH = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld"
_FUT_PRICE_PATH = "/uapi/domestic-futureoption/v1/quotations/inquire-price"
_STOCK_PRICE_PATH = "/uapi/domestic-stock/v1/quotations/inquire-price"

_EXECUTION_CONFIG = Path(__file__).resolve().parents[2] / "config" / "execution.yaml"

_P5_STOCK_CONFIG_REL = "config/broker_probes/p5_stock_visibility.yaml"

_P5_STOCK_CONFIG = Path(__file__).resolve().parents[2] / _P5_STOCK_CONFIG_REL

_STOCK_QUOTE_UNIT_FIELD = "aspr_unit"

_STOCK_ORD_DVSN: dict[str, str] = {
    "limit": "00",
    "market": "01",
}

_STOCK_DAILY_CCLD_TR_MOCK = "VTTC0081R"

_STOCK_CANCEL_TR_MOCK = "VTTC0013U"

_STOCK_CANCEL_DVSN_CANCEL = "02"

_STOCK_CANCEL_QTY_ALL = "Y"

_STOCK_EXCG_KRX = "KRX"

_STOCK_ORD_UNPR_MARKET = "0"

_NMPR_ARMS: dict[str, tuple[str, str]] = {
    "explicit": ("01", "0"),
    "legacy_blank": ("", ""),
}

DEFAULT_PACE_S = 1.1


class _CallPacer(Pacer):
    """Minimum-interval gate in front of the probe client's only socket."""


def pace_interval_s(args: argparse.Namespace) -> float:
    """The pacing interval for this run, in seconds (``0`` disables pacing)."""
    return max(0.0, float(getattr(args, "pace_s", DEFAULT_PACE_S)))


def effective_interval_ms(requested_ms: float, args: argparse.Namespace) -> float:
    """A requested inter-call interval, floored by the pacer, in ms."""
    return max(float(requested_ms), pace_interval_s(args) * 1000.0)


_ODNO_ABSENT = "absent:no-odno"

_ODNO_FORMAT_KEY = "odno_wire_format"


def odno_key(raw: Any) -> str:
    """Canonical comparison key for a KIS order number (ODNO)."""
    text = str(raw if raw is not None else "").strip()
    if not text:
        return _ODNO_ABSENT
    if not (text.isascii() and text.isdigit()):
        raise ProbeError(
            f"ODNO {text!r} is not numeric. This harness will not guess at an "
            "identifier encoding: record the raw value and settle the format "
            "before treating it as an order number."
        )
    return text.lstrip("0") or "0"


def _odno_encoding(raw: str) -> dict[str, Any]:
    """One verbatim ODNO plus the padding shape that makes it non-comparable."""
    lead = raw[:1]
    encoding: dict[str, Any] = {
        "verbatim": raw,
        "length": len(raw),
        "leading_pad": ("space" if lead == " " else "zero" if lead == "0" else "none"),
    }
    try:
        encoding["canonical_key"] = odno_key(raw)
    except ProbeError as exc:
        encoding["canonical_key_error"] = str(exc)
    return encoding


_QUERY_ROW_FIELD_CCNL = "output1[].odno (inquire-ccnl row)"

_QUERY_ROW_FIELD_CCLD = "output1[].odno (inquire-daily-ccld row)"


def record_odno_wire_format(
    run: ProbeRun,
    submitted: list[str],
    rows: list[dict[str, Any]],
    *,
    query_row_field: str = _QUERY_ROW_FIELD_CCNL,
) -> None:
    """Record how each broker surface encoded an ODNO in THIS run."""
    existing = run.measurements.get(_ODNO_FORMAT_KEY)
    if isinstance(existing, dict) and existing.get("paired"):
        return
    submit_samples = [str(o) for o in submitted if str(o).strip()]
    row_samples = [
        str(r.get("odno", "")) for r in rows if str(r.get("odno", "")).strip()
    ]
    record: dict[str, Any] = {
        "paired": bool(submit_samples and row_samples),
        "submit_response_field": "output.ODNO (order accept response)",
        "query_row_field": query_row_field,
        "submit_response_samples": [_odno_encoding(s) for s in submit_samples[:3]],
        "query_row_samples": [_odno_encoding(s) for s in row_samples[:3]],
        "identity_matching": (
            "The two surfaces disagree on padding, so matching a submitted order "
            "against a query row must canonicalize BOTH sides (strip whitespace, "
            "then strip leading zeros). A raw strip-and-compare evaluates "
            "'762' == '0000000762' and never matches: artifact "
            "P-5-20260731T002112Z reported 1 CENSORED trial and n=0 for exactly "
            "that reason while the cleanup cancel of the same ODNO returned "
            "rt_cd=0, proving the order existed and the query had returned it."
        ),
        "reported_identifiers": (
            "Measurements that list ODNOs report canonical keys (leading zeros "
            "stripped). The verbatim wire forms are the samples above."
        ),
        "scope": (
            "One 모의투자 account, one session, mock environment. Recorded as the "
            "encoding observed here — not as a general KIS guarantee, and not "
            "extrapolated to 실전."
        ),
    }
    if not record["paired"]:
        record["incomplete"] = (
            "only one surface produced an ODNO in this run, so the two encodings "
            "were not observed side by side here. The paired sample is in artifact "
            "P-5-20260731T002112Z. Recorded rather than omitted."
        )
    run.measure(_ODNO_FORMAT_KEY, record)


@dataclass
class Placed:
    odno: str
    sent_at_monotonic: float
    body: dict[str, Any]
    krx_fwdg_ord_orgno: str = ""

    @property
    def key(self) -> str:
        """This order's canonical identity, for matching against a query row."""
        return odno_key(self.odno)


@dataclass(frozen=True)
class Tick:
    """A valid price increment plus the evidence that established it."""

    size: Decimal
    source: str


@dataclass(frozen=True)
class TickPrice:
    """A limit price snapped to a broker-valid tick."""

    value: float
    wire: str
    tick: Tick
    unrounded: float
    rounding: str

    def describe(self) -> dict[str, Any]:
        """The artifact record: the price, the tick, and where the tick came from."""
        return {
            "wire_value": self.wire,
            "unrounded": self.unrounded,
            "tick_size": str(self.tick.size),
            "tick_source": self.tick.source,
            "rounding": self.rounding,
            "rounding_rationale": (
                "away from the touch — a resting probe depends on the order NOT "
                "filling, so a snap must never move the price toward the touch; "
                "P-11's marketable order is the mirror case and snaps further in"
            ),
        }


def _tick_wire(value: Decimal) -> str:
    """A snapped price as the clean decimal string a request body will carry."""
    return format(value.normalize(), "f")


def snap_to_tick(price: float, tick: Tick, *, side: str, marketable: bool) -> TickPrice:
    """Snap ``price`` to a multiple of ``tick``, always AWAY from the touch."""
    if side not in ("BUY", "SELL"):
        raise ProbeError(f"unknown order side {side!r} (expected 'BUY' or 'SELL')")
    if tick.size <= 0:
        raise ProbeError(
            f"tick size must be positive, got {tick.size} from {tick.source}"
        )
    round_down = (side == "BUY") != marketable
    multiple = (Decimal(str(price)) / tick.size).to_integral_value(
        rounding=ROUND_FLOOR if round_down else ROUND_CEILING
    )
    snapped = multiple * tick.size
    if snapped <= 0 or snapped % tick.size != 0:
        raise ProbeError(
            f"snapped price {snapped} is not a positive multiple of tick "
            f"{tick.size} ({tick.source}); refusing to send it"
        )
    wire = _tick_wire(snapped)
    if Decimal(wire) != snapped:
        raise ProbeError(
            f"wire string {wire!r} does not represent snapped price {snapped} "
            "exactly; refusing to send a float artifact to the broker"
        )
    return TickPrice(
        value=float(snapped),
        wire=wire,
        tick=tick,
        unrounded=price,
        rounding="floor" if round_down else "ceiling",
    )


def build_stock_order_body(
    cano: str,
    acnt_prdt_cd: str,
    symbol: str,
    qty: int,
    price: TickPrice | None = None,
    *,
    order_type: str = "limit",
) -> dict[str, str]:
    """The ``order-cash`` request body — 지정가 or 시장가."""
    ord_dvsn = _STOCK_ORD_DVSN.get(order_type)
    if ord_dvsn is None:
        raise ProbeError(
            f"unknown stock order type {order_type!r} "
            f"(expected one of {sorted(_STOCK_ORD_DVSN)})"
        )
    if order_type == "limit" and price is None:
        raise ProbeError("a 지정가 (limit) stock order needs a tick-snapped price")
    if order_type == "market" and price is not None:
        raise ProbeError(
            "a 시장가 (market) stock order must not carry a limit price "
            f"(got {price.wire!r}); ORD_UNPR is {_STOCK_ORD_UNPR_MARKET!r} by spec"
        )
    return {
        "CANO": cano,
        "ACNT_PRDT_CD": acnt_prdt_cd,
        "PDNO": symbol,
        "ORD_DVSN": ord_dvsn,
        "ORD_QTY": str(qty),
        "ORD_UNPR": _STOCK_ORD_UNPR_MARKET if price is None else price.wire,
    }


def build_stock_cancel_body(
    cano: str,
    acnt_prdt_cd: str,
    *,
    orgn_odno: str,
    krx_fwdg_ord_orgno: str,
    remaining_qty: int,
) -> dict[str, str]:
    """The ``order-rvsecncl`` 취소 request body for a stock order."""
    if not str(orgn_odno).strip():
        raise ProbeError(
            "a stock cancel needs the 원주문번호 (ORGN_ODNO) from the accept "
            "response; refusing to send an empty one"
        )
    if not str(krx_fwdg_ord_orgno).strip():
        raise ProbeError(
            "a stock cancel needs the 거래소코드 (KRX_FWDG_ORD_ORGNO) from the "
            "accept response — order_rvsecncl declares it [필수] and refuses an "
            "empty value, so an empty one here would surface as a broker rejection"
        )
    if remaining_qty <= 0:
        raise ProbeError(
            f"a stock cancel needs a positive 잔여수량 (got {remaining_qty}); "
            "nothing is resting, so there is nothing to cancel"
        )
    return {
        "CANO": cano,
        "ACNT_PRDT_CD": acnt_prdt_cd,
        "KRX_FWDG_ORD_ORGNO": str(krx_fwdg_ord_orgno),
        "ORGN_ODNO": str(orgn_odno),
        "ORD_DVSN": _STOCK_ORD_DVSN["limit"],
        "RVSE_CNCL_DVSN_CD": _STOCK_CANCEL_DVSN_CANCEL,
        "ORD_QTY": str(remaining_qty),
        "ORD_UNPR": _STOCK_ORD_UNPR_MARKET,
        "QTY_ALL_ORD_YN": _STOCK_CANCEL_QTY_ALL,
        "EXCG_ID_DVSN_CD": _STOCK_EXCG_KRX,
    }


def _futures_tick(symbol: str) -> Tick:
    """The tick for a futures ``symbol``, from the repo's contract-spec registry."""
    from shared.instruments.contract_spec import (
        ContractSpecRegistry,
        resolve_contract_spec,
    )

    registry = ContractSpecRegistry.from_yaml(str(_EXECUTION_CONFIG))
    try:
        spec = resolve_contract_spec(symbol, registry)
    except ValueError as exc:
        raise ProbeError(
            f"no contract spec for --symbol {symbol}: {exc}. Register the prefix in "
            "config/execution.yaml::futures_contract_spec rather than hardcoding a "
            "tick in the probe."
        ) from exc
    return Tick(
        size=Decimal(str(spec.tick_size_points)),
        source=(
            f"config/execution.yaml::futures_contract_spec.{spec.name}"
            f".tick_size_points (matched symbol_prefix {spec.symbol_prefix!r})"
        ),
    )


def _stock_tick(output: dict[str, Any], symbol: str) -> Tick:
    """The 호가단위 the broker itself reported for a stock ``symbol``."""
    raw = output.get(_STOCK_QUOTE_UNIT_FIELD)
    try:
        size = Decimal(str(raw).strip())
    except (ArithmeticError, ValueError):
        size = Decimal(0)
    if size <= 0 or size != size.to_integral_value():
        raise ProbeError(
            f"could not establish a 호가단위 (quote unit) for {symbol}: TR "
            f"FHKST01010100 returned {_STOCK_QUOTE_UNIT_FIELD}={raw!r}. This repo "
            "holds no KRX price-band table and will not guess one, and ORD_UNPR is "
            "int-truncated on the wire (Q-WIRE-1) so a fractional unit is "
            "unrepresentable. Report this as a BLOCKED precondition — do not "
            "re-run with a hand-picked price."
        )
    return Tick(
        size=size,
        source=(
            f"broker-reported 호가단위: TR FHKST01010100 (v1_국내주식-008, "
            f"/uapi/domestic-stock/v1/quotations/inquire-price) "
            f"output.{_STOCK_QUOTE_UNIT_FIELD}={raw!r}"
        ),
    )


class MockTradingClient:
    """Minimal, safety-gated KIS 모의투자 trading client for probes."""

    def __init__(
        self,
        creds: Any,
        auth_manager: Any,
        run: ProbeRun,
        timeout: float = 15.0,
        pace_s: float = DEFAULT_PACE_S,
    ):
        import requests

        self.creds = creds
        self.auth = auth_manager
        self.run = run
        self.session = requests.Session()
        self.timeout = timeout
        self.tr_ids = self._load_tr_ids()
        self.pacer = _CallPacer(pace_s)
        self._last_send_monotonic: float | None = None

    @staticmethod
    def _load_tr_ids() -> dict[str, str]:
        from shared.execution.tr_ids import get_tr_ids

        return get_tr_ids()

    def close(self) -> None:
        self.session.close()

    def _headers(self, tr_id: str) -> dict[str, str]:
        headers = dict(self.auth.get_auth_headers())
        headers["tr_id"] = tr_id
        headers["custtype"] = "P"
        return headers

    def _request(
        self,
        method: str,
        url: str,
        tr_id: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any], float, str]:
        """The one place this client opens a socket — and so the one paced site."""
        assert_mock_host(url)
        headers = self._headers(tr_id)
        self._last_send_monotonic = self.pacer.wait()
        return http_json(
            self.session,
            method,
            url,
            headers=headers,
            params=params,
            json_body=body,
            timeout=self.timeout,
        )

    def last_send_instant(self) -> float:
        """Monotonic instant the most recent request was released to the wire."""
        if self._last_send_monotonic is None:
            raise ProbeError(
                "last_send_instant() called before any request was issued — "
                "there is no send to timestamp"
            )
        return self._last_send_monotonic

    def trading_call(
        self,
        method: str,
        path: str,
        tr_id: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any], float, str]:
        """Any call that touches ``/trading/`` — double-gated (host + TR)."""
        url = f"{MOCK_BASE_URL}{path}"
        assert_mock_host(url)
        assert_mock_trading_tr(tr_id)
        return self._request(method, url, tr_id, params=params, body=body)

    def trading_get_with_headers(
        self,
        path: str,
        tr_id: str,
        *,
        params: dict[str, Any] | None = None,
        tr_cont: str = "",
    ) -> tuple[int, dict[str, Any], float, str, Mapping[str, str]]:
        """:meth:`trading_call` for a GET whose answer is in the RESPONSE headers."""
        url = f"{MOCK_BASE_URL}{path}"
        assert_mock_host(url)
        assert_mock_trading_tr(tr_id)
        headers = self._headers(tr_id)
        if tr_cont:
            headers["tr_cont"] = tr_cont
        self._last_send_monotonic = self.pacer.wait()
        return http_json_with_headers(
            self.session,
            "GET",
            url,
            headers=headers,
            params=params,
            timeout=self.timeout,
        )

    def quote_call(
        self, path: str, tr_id: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Read-only quotations call (host-gated; TR prefix rule does not apply)."""
        url = f"{MOCK_BASE_URL}{path}"
        assert_mock_host(url)
        _status, parsed, _ms, _text = self._request("GET", url, tr_id, params=params)
        return parsed

    def futures_last_price(self, symbol: str) -> float:
        data = self.quote_call(
            _FUT_PRICE_PATH,
            "FHMIF10000000",
            {"FID_COND_MRKT_DIV_CODE": "F", "FID_INPUT_ISCD": symbol},
        )
        out = data.get("output1") or {}
        for key in ("futs_prpr", "futs_prdy_clpr", "stck_prpr"):
            value = out.get(key)
            if value not in (None, "", "0"):
                return float(value)
        raise ProbeError(
            f"could not read a futures price for {symbol}: rt_cd={data.get('rt_cd')}"
        )

    def stock_quote(self, symbol: str) -> tuple[float, Tick]:
        """Last price AND the broker's own 호가단위, from one inquire-price call."""
        data = self.quote_call(
            _STOCK_PRICE_PATH,
            "FHKST01010100",
            {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol},
        )
        out = data.get("output") or {}
        value = out.get("stck_prpr")
        if value in (None, "", "0"):
            raise ProbeError(
                f"could not read a stock price for {symbol}: rt_cd={data.get('rt_cd')}"
            )
        return float(value), _stock_tick(out, symbol)

    def futures_order_body(
        self,
        symbol: str,
        qty: int,
        price: TickPrice,
        side: str,
        *,
        required_fields: str = "explicit",
    ) -> dict[str, str]:
        """Mirror of ``executor.py:458-471`` (futures order body)."""
        codes = _NMPR_ARMS.get(required_fields)
        if codes is None:
            raise ProbeError(
                f"unknown required_fields mode {required_fields!r} "
                f"(expected one of {sorted(_NMPR_ARMS)})"
            )
        nmpr_type_cd, krx_nmpr_cndt_cd = codes
        return {
            "ORD_PRCS_DVSN_CD": "02",
            "CANO": self.creds.cano,
            "ACNT_PRDT_CD": self.creds.acnt_prdt_cd,
            "SLL_BUY_DVSN_CD": "02" if side == "BUY" else "01",
            "SHTN_PDNO": symbol,
            "ORD_QTY": str(qty),
            "UNIT_PRICE": price.wire,
            "NMPR_TYPE_CD": nmpr_type_cd,
            "KRX_NMPR_CNDT_CD": krx_nmpr_cndt_cd,
            "CTAC_TLNO": "",
            "FUOP_ITEM_DVSN_CD": "",
            "ORD_DVSN_CD": "01",
        }

    def stock_order_body(
        self,
        symbol: str,
        qty: int,
        price: TickPrice | None = None,
        *,
        order_type: str = "limit",
    ) -> dict[str, str]:
        """This session's account bound to :func:`build_stock_order_body`."""
        return build_stock_order_body(
            self.creds.cano,
            self.creds.acnt_prdt_cd,
            symbol,
            qty,
            price,
            order_type=order_type,
        )

    def stock_cancel_body(
        self, *, orgn_odno: str, krx_fwdg_ord_orgno: str, remaining_qty: int
    ) -> dict[str, str]:
        """This session's account bound to :func:`build_stock_cancel_body`."""
        return build_stock_cancel_body(
            self.creds.cano,
            self.creds.acnt_prdt_cd,
            orgn_odno=orgn_odno,
            krx_fwdg_ord_orgno=krx_fwdg_ord_orgno,
            remaining_qty=remaining_qty,
        )

    def submit_stock_verbose(
        self, body: dict[str, str], *, side: str
    ) -> tuple[Placed | None, int, dict[str, Any], str, float]:
        """POST ``order-cash`` and keep the HTTP status and the raw body."""
        tr_key = {"BUY": "stock_krx_buy_mock", "SELL": "stock_krx_sell_mock"}.get(side)
        if tr_key is None:
            raise ProbeError(f"unknown stock order side {side!r} (expected BUY/SELL)")
        status, parsed, ms, text = self.trading_call(
            "POST", _STOCK_ORDER_PATH, self.tr_ids[tr_key], body=body
        )
        sent = self.last_send_instant()
        output = parsed.get("output") or {}
        odno = str(output.get("ODNO") or "").strip()
        placed = (
            Placed(
                odno=odno,
                sent_at_monotonic=sent,
                body=dict(body),
                krx_fwdg_ord_orgno=str(output.get("KRX_FWDG_ORD_ORGNO") or "").strip(),
            )
            if status == 200 and rt_cd_of(parsed) == "0" and odno
            else None
        )
        return placed, status, parsed, text, ms

    def cancel_stock_verbose(
        self, *, orgn_odno: str, krx_fwdg_ord_orgno: str, remaining_qty: int
    ) -> tuple[int, dict[str, Any], str, float, dict[str, str]]:
        """POST the stock 취소 (``VTTC0013U``), keeping status, body and request."""
        body = self.stock_cancel_body(
            orgn_odno=orgn_odno,
            krx_fwdg_ord_orgno=krx_fwdg_ord_orgno,
            remaining_qty=remaining_qty,
        )
        assert_mock_trading_tr(_STOCK_CANCEL_TR_MOCK)
        status, parsed, ms, text = self.trading_call(
            "POST", _STOCK_CANCEL_PATH, _STOCK_CANCEL_TR_MOCK, body=body
        )
        return status, parsed, text, ms, body

    def submit_futures(
        self, body: dict[str, str]
    ) -> tuple[Placed | None, dict[str, Any], float]:
        """The parsed submit. Status and raw text are dropped — see"""
        placed, _status, parsed, _text, ms = self.submit_futures_verbose(body)
        return placed, parsed, ms

    def submit_futures_verbose(
        self, body: dict[str, str]
    ) -> tuple[Placed | None, int, dict[str, Any], str, float]:
        """:meth:`submit_futures` plus the HTTP status and the raw body."""
        tr_id = self.tr_ids["futures_order_day_mock"]
        status, parsed, ms, text = self.trading_call(
            "POST", _FUT_ORDER_PATH, tr_id, body=body
        )
        sent = self.last_send_instant()
        odno = str((parsed.get("output") or {}).get("ODNO") or "").strip()
        placed = (
            Placed(odno, sent, body)
            if status == 200 and parsed.get("rt_cd") == "0" and odno
            else None
        )
        return placed, status, parsed, text, ms

    def cancel_futures(self, odno: str, qty: int) -> dict[str, Any]:
        """Cancel — ``RVSE_CNCL_DVSN_CD='02'`` (executor.py:689)."""
        return self._rvsecncl(odno, qty, dvsn="02", price=None)[1]

    def cancel_futures_verbose(
        self, odno: str, qty: int
    ) -> tuple[int, dict[str, Any], str]:
        """Cancel, keeping the HTTP status and raw body."""
        return self._rvsecncl(odno, qty, dvsn="02", price=None)

    def replace_futures(self, odno: str, qty: int, price: TickPrice) -> dict[str, Any]:
        """Amend — ``RVSE_CNCL_DVSN_CD='01'``. Never exercised by the runtime"""
        return self.replace_futures_verbose(odno, qty, price)[1]

    def replace_futures_verbose(
        self, odno: str, qty: int, price: TickPrice
    ) -> tuple[int, dict[str, Any], str]:
        """:meth:`replace_futures` plus the HTTP status and the raw body, for"""
        return self._rvsecncl(odno, qty, dvsn="01", price=price)

    def _rvsecncl(
        self, odno: str, qty: int, *, dvsn: str, price: TickPrice | None
    ) -> tuple[int, dict[str, Any], str]:
        if dvsn == "01" and price is None:
            raise ProbeError(
                "an amend (RVSE_CNCL_DVSN_CD='01') needs a tick-snapped price"
            )
        tr_id = self.tr_ids["futures_cancel_day_mock"]
        body = {
            "ORD_PRCS_DVSN_CD": "02",
            "CANO": self.creds.cano,
            "ACNT_PRDT_CD": self.creds.acnt_prdt_cd,
            "RVSE_CNCL_DVSN_CD": dvsn,
            "ORGN_ODNO": odno,
            "ORD_QTY": str(qty),
            "UNIT_PRICE": price.wire if price is not None else "0",
            "NMPR_TYPE_CD": "01",
            "KRX_NMPR_CNDT_CD": "0",
            "RMN_QTY_YN": "Y",
            "CTAC_TLNO": "",
            "FUOP_ITEM_DVSN_CD": "",
            "ORD_DVSN_CD": "01",
        }
        status, parsed, _ms, text = self.trading_call(
            "POST", _FUT_CANCEL_PATH, tr_id, body=body
        )
        return status, parsed, text

    def _inquire_futures_call(
        self,
        symbol: str,
        *,
        odno: str = "",
        day_offset: int = 0,
        fk200: str = "",
        nk200: str = "",
    ) -> tuple[int, dict[str, Any], str]:
        """Mirror of ``executor.py:623-636`` but with usable continuation keys."""
        tr_id = self.tr_ids["futures_inquire_day_mock"]
        day = (datetime.now(KST) - timedelta(days=day_offset)).date().strftime("%Y%m%d")
        params = {
            "CANO": self.creds.cano,
            "ACNT_PRDT_CD": self.creds.acnt_prdt_cd,
            "STRT_ORD_DT": day,
            "END_ORD_DT": day,
            "SLL_BUY_DVSN_CD": "00",
            "CCLD_NCCS_DVSN": "00",
            "SORT_SQN": "DS",
            "STRT_ODNO": odno,
            "PDNO": symbol,
            "MKET_ID_CD": "",
            "CTX_AREA_FK200": fk200,
            "CTX_AREA_NK200": nk200,
        }
        status, parsed, _ms, text = self.trading_call(
            "GET", _FUT_INQUIRE_PATH, tr_id, params=params
        )
        return status, parsed, text

    def inquire_futures(
        self,
        symbol: str,
        *,
        odno: str = "",
        day_offset: int = 0,
        fk200: str = "",
        nk200: str = "",
    ) -> dict[str, Any]:
        """The parsed open-order listing. Raises on a transport failure."""
        _status, parsed, _text = self._inquire_futures_call(
            symbol, odno=odno, day_offset=day_offset, fk200=fk200, nk200=nk200
        )
        return parsed

    def inquire_futures_classified(
        self,
        symbol: str,
        *,
        odno: str = "",
        day_offset: int = 0,
        fk200: str = "",
        nk200: str = "",
    ) -> Outcome:
        """:meth:`inquire_futures`, classified instead of raising."""
        try:
            status, parsed, text = self._inquire_futures_call(
                symbol, odno=odno, day_offset=day_offset, fk200=fk200, nk200=nk200
            )
        except transport_transient_types() as exc:
            return Outcome(
                kind=STATUS_TRANSIENT_TRANSPORT,
                http_status=0,
                parsed={},
                text=transport_excerpt(exc),
                payload=[],
            )
        rows = parsed.get("output1")
        return Outcome(
            kind=classify_answer(status, parsed, text),
            http_status=status,
            parsed=parsed,
            text=text,
            payload=rows if isinstance(rows, list) else [],
        )

    def stock_balance(self, *, fk: str = "", nk: str = "") -> dict[str, Any]:
        """The parsed balance page. See :meth:`stock_balance_verbose`."""
        return self.stock_balance_verbose(fk=fk, nk=nk)[1]

    def stock_balance_verbose(
        self, *, fk: str = "", nk: str = ""
    ) -> tuple[int, dict[str, Any], str, float]:
        """Mirror of ``shared/kis/client.py:920-933`` params, mock TR.

        That module was removed 2026-11-13; see git history for the mirrored
        params.
        """
        tr_id = "VTTC8434R"
        assert_mock_trading_tr(tr_id)
        params = {
            "CANO": self.creds.cano,
            "ACNT_PRDT_CD": self.creds.acnt_prdt_cd,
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
        status, parsed, ms, text = self.trading_call(
            "GET", _STOCK_BALANCE_PATH, tr_id, params=params
        )
        return status, parsed, text, ms

    def stock_daily_ccld(
        self,
        symbol: str,
        *,
        odno: str = "",
        day_offset: int = 0,
        fk: str = "",
        nk: str = "",
    ) -> dict[str, Any]:
        """The parsed inquiry page. See :meth:`stock_daily_ccld_verbose`."""
        return self.stock_daily_ccld_verbose(
            symbol, odno=odno, day_offset=day_offset, fk=fk, nk=nk
        )[1]

    def stock_daily_ccld_verbose(
        self,
        symbol: str,
        *,
        odno: str = "",
        day_offset: int = 0,
        fk: str = "",
        nk: str = "",
    ) -> tuple[int, dict[str, Any], str, float]:
        """주식일별주문체결조회 — read-only execution inquiry (mock ``VTTC0081R``)."""
        tr_id = _STOCK_DAILY_CCLD_TR_MOCK
        assert_mock_trading_tr(tr_id)
        day = (datetime.now(KST) - timedelta(days=day_offset)).date().strftime("%Y%m%d")
        params = {
            "CANO": self.creds.cano,
            "ACNT_PRDT_CD": self.creds.acnt_prdt_cd,
            "INQR_STRT_DT": day,
            "INQR_END_DT": day,
            "SLL_BUY_DVSN_CD": "00",
            "PDNO": symbol,
            "CCLD_DVSN": "00",
            "INQR_DVSN": "00",
            "INQR_DVSN_3": "00",
            "ORD_GNO_BRNO": "",
            "ODNO": odno,
            "INQR_DVSN_1": "",
            "CTX_AREA_FK100": fk,
            "CTX_AREA_NK100": nk,
            "EXCG_ID_DVSN_CD": "KRX",
        }
        status, parsed, ms, text = self.trading_call(
            "GET", _STOCK_DAILY_CCLD_PATH, tr_id, params=params
        )
        return status, parsed, text, ms


def _setup(
    spec: ProbeSpec, args: argparse.Namespace
) -> tuple[ProbeRun, MockTradingClient | None]:
    run = ProbeRun(
        probe_id=spec.probe_id,
        title=spec.title,
        mode="live" if args.confirm else "dry-run",
        environment=spec.environment,
        args=vars(args),
    )
    assert_no_live_futures_config()
    warn_shared_token_cache()
    creds = resolve_credentials(args.asset, is_real=False)
    require_account(creds)
    run.credentials = creds.describe()
    if not args.confirm:
        dry_run_banner(spec)
        return run, None
    from shared.kis.auth import KISAuthManager

    cfg = build_auth_config(creds, probe_token_cache_dir(args.token_cache_dir))
    auth = KISAuthManager(cfg, use_singleton=False)
    return run, MockTradingClient(creds, auth, run, pace_s=pace_interval_s(args))


def _resting_price(
    client: MockTradingClient, args: argparse.Namespace
) -> tuple[TickPrice, str]:
    """A tick-valid limit price far enough from the touch that it will not fill."""
    side = "BUY"
    if args.asset == "futures":
        last = client.futures_last_price(args.symbol)
        tick = _futures_tick(args.symbol)
    else:
        last, tick = client.stock_quote(args.symbol)
    price = last * (1.0 - args.price_offset_pct / 100.0)
    if price <= 0:
        raise ProbeError("computed resting price <= 0; check --price-offset-pct")
    return snap_to_tick(price, tick, side=side, marketable=False), side


_CLEANUP_CANCELLED = "CANCELLED"
_CLEANUP_NOTHING_TO_CANCEL = "NOTHING_TO_CANCEL_NO_LIVE_ROW"
_CLEANUP_STILL_LIVE = "REJECTED_AND_STILL_LIVE"
_CLEANUP_LIVENESS_UNKNOWN = "REJECTED_LIVENESS_UNDETERMINED"
_CLEANUP_THROTTLED = "REJECTED_THROTTLE_NOT_CLEARED"
_CLEANUP_EXCEPTION = "CANCEL_CALL_RAISED"

_CLEANUP_LIVENESS_NOTE = (
    "Cleanup consumes the qty>0 liveness predicate with the OPPOSITE polarity to "
    "coexistence_ms. Here a missing live row silences an error, so a surface that "
    "under-reports liveness is fail-OPEN, and the 2026-08-01 'the bias is the safe "
    "one' argument does NOT carry over. That is why this lookup requires rt_cd=0, "
    "walks the continuation keys to the end of the book (P-5b measured this same "
    "surface at 15 rows/page with continuation), refuses to answer on a truncated "
    "or unreadable walk, and is never consulted at all for a throttled cancel."
)

_CLEANUP_ATTEMPTS = 3

_CLEANUP_RETRY_S = 1.5


def _transient_recorder(
    run: ProbeRun | None, retries: Retries | None
) -> Callable[[dict[str, Any], str], None]:
    """Where a transient goes. Built ONCE per walk, never per page."""
    if run is None:
        return lambda _evidence, _kind: None
    if retries is not None:
        return record_retry(run, retries)

    def _observe(evidence: dict[str, Any], _kind: str) -> None:
        run.observe(retry_evidence=evidence)

    return _observe


def _live_odno_keys(
    client: MockTradingClient,
    symbol: str,
    max_pages: int,
    *,
    run: ProbeRun | None = None,
    retries: Retries | None = None,
) -> tuple[dict[str, dict[str, Any]] | None, dict[str, Any]]:
    """Every order the open-order surface shows with ``qty > 0``."""
    live: dict[str, dict[str, Any]] = {}
    evidence: dict[str, Any] = {"pages_walked": 0, "rows_seen": 0}
    cursor = {"fk": "", "nk": ""}
    on_transient = _transient_recorder(run, retries)

    def _page_call() -> Outcome:
        return client.inquire_futures_classified(
            symbol, fk200=cursor["fk"], nk200=cursor["nk"]
        )

    for page in range(max(int(max_pages), 1)):
        try:
            outcome, _attempts, _retried = retry_once(
                _page_call,
                on_transient,
                client.pacer,
                wait_s=client.pacer.interval_s,
                phase="cleanup_liveness",
            )
        except Exception as exc:  # noqa: BLE001 - a transport failure is not an answer
            evidence["outcome"] = f"QUERY_RAISED: {type(exc).__name__}"
            return None, evidence
        if outcome.kind is not None:
            evidence["outcome"] = "QUERY_NOT_AN_ANSWER"
            evidence["status_kind"] = outcome.kind
            evidence["rt_cd"] = outcome.parsed.get("rt_cd")
            evidence["msg_cd"] = outcome.parsed.get("msg_cd")
            evidence["msg1"] = outcome.parsed.get("msg1")
            evidence["http_status"] = outcome.http_status
            return None, evidence
        listing = outcome.parsed
        if not isinstance(listing, dict):
            evidence["outcome"] = "MALFORMED_RESPONSE"
            return None, evidence
        evidence["pages_walked"] = page + 1
        rt_cd = rt_cd_of(listing)
        if rt_cd != "0":
            evidence["outcome"] = "NOT_A_POSITIVE_ANSWER"
            evidence["rt_cd"] = rt_cd
            evidence["msg_cd"] = listing.get("msg_cd")
            evidence["msg1"] = listing.get("msg1")
            return None, evidence
        rows = listing.get("output1")
        if not isinstance(rows, list):
            evidence["outcome"] = "OUTPUT1_NOT_A_LIST"
            return None, evidence
        for row in rows:
            if not isinstance(row, dict):
                evidence["outcome"] = "UNREADABLE_ROW"
                return None, evidence
            try:
                key = odno_key(row.get("odno"))
                qty = int(float(row.get("qty") or 0))
            except (ProbeError, TypeError, ValueError):
                evidence["outcome"] = "UNREADABLE_ROW"
                return None, evidence
            if qty > 0:
                live[key] = row
        evidence["rows_seen"] += len(rows)
        next_fk = str(listing.get("ctx_area_fk200") or "").strip()
        next_nk = str(listing.get("ctx_area_nk200") or "").strip()
        if not next_fk and not next_nk:
            evidence["outcome"] = "COMPLETE_WALK"
            return live, evidence
        if not rows:
            evidence["outcome"] = "EMPTY_PAGE_WITH_CONTINUATION_KEY"
            return None, evidence
        if (next_fk, next_nk) == (cursor["fk"], cursor["nk"]):
            evidence["outcome"] = "CONTINUATION_KEYS_DID_NOT_ADVANCE"
            return None, evidence
        cursor["fk"], cursor["nk"] = next_fk, next_nk
    evidence["outcome"] = "PAGE_BUDGET_EXHAUSTED_BOOK_INCOMPLETE"
    return None, evidence


def _cancel_one(
    client: MockTradingClient,
    run: ProbeRun,
    odno: str,
    qty: int,
    symbol: str | None,
    max_pages: int,
    retries: Retries | None = None,
) -> str:
    """Cancel one probe-created order and return its ``_CLEANUP_*`` disposition."""
    try:
        key: str | None = odno_key(odno)
    except ProbeError:
        key = None
    live_keys: dict[str, dict[str, Any]] | None = None
    liveness: dict[str, Any] = {}
    throttled = False
    result: dict[str, Any] = {}
    for attempt in range(1, _CLEANUP_ATTEMPTS + 1):
        try:
            status, result, text = client.cancel_futures_verbose(odno, qty)
        except Exception as exc:  # noqa: BLE001 - cleanup must never mask results
            run.error(f"CLEANUP EXCEPTION for {odno}: {type(exc).__name__}: {exc}")
            return _CLEANUP_EXCEPTION
        if result.get("rt_cd") == "0":
            run.observe(
                cleanup_cancel=odno,
                ok=True,
                msg=result.get("msg1"),
                disposition=_CLEANUP_CANCELLED,
                attempt=attempt,
            )
            return _CLEANUP_CANCELLED
        throttled = is_rate_limited(status, result, text)
        if not throttled:
            live_keys, liveness = (
                _live_odno_keys(client, symbol, max_pages, run=run, retries=retries)
                if symbol
                else (None, {"outcome": "NO_SYMBOL_TO_QUERY"})
            )
            if live_keys is not None and key is not None and key not in live_keys:
                run.observe(
                    cleanup_cancel=odno,
                    ok=False,
                    msg=result.get("msg1"),
                    disposition=_CLEANUP_NOTHING_TO_CANCEL,
                    attempt=attempt,
                    liveness_evidence=liveness,
                    liveness_source=(
                        "inquire-ccnl answered rt_cd=0 for the whole book and showed "
                        "no row with qty>0 for this ODNO — nothing was left to cancel"
                    ),
                )
                return _CLEANUP_NOTHING_TO_CANCEL
        if attempt < _CLEANUP_ATTEMPTS:
            time.sleep(_CLEANUP_RETRY_S * attempt)
            continue
        if throttled:
            disposition = _CLEANUP_THROTTLED
        elif live_keys is not None:
            disposition = _CLEANUP_STILL_LIVE
        else:
            disposition = _CLEANUP_LIVENESS_UNKNOWN
        run.observe(
            cleanup_cancel=odno,
            ok=False,
            msg=result.get("msg1"),
            disposition=disposition,
            attempt=attempt,
            liveness_evidence=liveness or {"outcome": "NOT_CONSULTED_THROTTLED"},
        )
        run.error(
            f"CLEANUP FAILED — order {odno} may still be resting. "
            f"Cancel it manually: {result.get('msg1')}"
        )
        return disposition
    return _CLEANUP_LIVENESS_UNKNOWN  # pragma: no cover - loop always returns


def _cleanup(
    client: MockTradingClient | None,
    run: ProbeRun,
    odnos: list[str],
    qty: int,
    *,
    symbol: str | None = None,
    max_pages: int = 10,
    retries: Retries | None = None,
) -> dict[str, str]:
    """Cancel every order the probe created and classify each outcome."""
    dispositions: dict[str, str] = {}
    if client is None:
        return dispositions
    seen: list[str] = []
    for odno in odnos:
        if odno and odno not in seen:
            seen.append(odno)
    if len(seen) < len([o for o in odnos if o]):
        run.observe(
            cleanup_duplicate_odnos_collapsed=len([o for o in odnos if o]) - len(seen),
            reading="the probe recorded one ODNO more than once — an amend that "
            "rests under the same number does this — and it is cancelled once",
        )
    for odno in seen:
        dispositions[odno] = _cancel_one(
            client, run, odno, qty, symbol, max_pages, retries
        )
    if dispositions:
        run.measure("cleanup_liveness_note", _CLEANUP_LIVENESS_NOTE)
    return dispositions


_CCLD_WALK_COMPLETE = "COMPLETE_WALK"
_CCLD_WALK_INCOMPLETE = "READ_DID_NOT_COMPLETE"

_CCLD_SURFACE = (
    f"주식일별주문체결조회 {_STOCK_DAILY_CCLD_TR_MOCK} "
    f"({_STOCK_DAILY_CCLD_PATH}), CCLD_DVSN=00 전체, INQR_DVSN=00 역순"
)

_CCLD_END_OF_SET_RULE = (
    "tools/tos_cp3/ops/mock_flat_check.py::walk_pages — tr_cont='N' on every "
    "continuation request and the broker's RESPONSE tr_cont header decides the end "
    "of the set. A page without that header, a page that claims more without a "
    "continuation key, keys that do not advance, rt_cd!=0 and our own page cap are "
    "all 'the set did not end here', never 'the set ended'. This is the same reading "
    "mock_flat_check and mock_flatten apply to this account (#948), not a second copy."
)

_CCLD_ODNO_NOT_COMPARABLE = "ODNO_NOT_COMPARABLE"


def _today_kst() -> str:
    """Today's trading date in KST, as the inquiry spells it."""
    return datetime.now(KST).strftime("%Y%m%d")


def _stock_ccld_params(
    client: MockTradingClient, symbol: str, day: str, *, fk: str = "", nk: str = ""
) -> dict[str, Any]:
    """The tenants' own 주식일별주문체결조회 query, from their own param table."""
    return {
        "CANO": client.creds.cano,
        "ACNT_PRDT_CD": client.creds.acnt_prdt_cd,
        "INQR_STRT_DT": day,
        "INQR_END_DT": day,
        "PDNO": symbol,
        **ccld.ORDER_PARAMS,
        "CTX_AREA_FK100": fk,
        "CTX_AREA_NK100": nk,
    }


def _stock_ccld_walk(
    client: MockTradingClient, symbol: str, *, max_pages: int
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Today's 주식일별주문체결조회 rows for ``symbol``, ended where the BROKER ends it.

    ``evidence["complete"]`` is the only licence to read an absent row as absent;
    anything else leaves the question unanswered, with the shared reader's verbatim
    reason in ``not_readable_because``.
    """
    budget = max(int(max_pages), 1)
    day = _today_kst()
    requested: list[str] = []

    def _build_params(fk: str, nk: str) -> dict[str, Any]:
        requested.append(nk)
        return _stock_ccld_params(client, symbol, day, fk=fk, nk=nk)

    evidence: dict[str, Any] = {
        "surface": _CCLD_SURFACE,
        "end_of_set_rule": _CCLD_END_OF_SET_RULE,
        "page_budget": budget,
        "complete": False,
    }
    try:
        rows = ccld.walk_pages(
            client,
            path=_STOCK_DAILY_CCLD_PATH,
            tr_id=_STOCK_DAILY_CCLD_TR_MOCK,
            build_params=_build_params,
            what=f"{symbol} daily-ccld orders",
            max_pages=budget,
        )
    except SafetyViolation:
        # SAFETY: 인터록 위반은 읽기 실패로 바꾸지 않는다 — SafetyViolation 은 ProbeError 의 하위라 아래 절이 삼키고, 그러면 exit 3 이 「못 읽었다」로 둔갑한다
        raise
    except (ccld.BalanceUnreadable, *ccld.broker_transport_errors()) as exc:
        evidence["outcome"] = _CCLD_WALK_INCOMPLETE
        evidence["pages_requested"] = len(requested)
        evidence["not_readable_because"] = transport_excerpt(exc)
        return [], evidence
    evidence["outcome"] = _CCLD_WALK_COMPLETE
    evidence["complete"] = True
    evidence["pages_requested"] = len(requested)
    evidence["rows_seen"] = len(rows)
    return rows, evidence


def _stock_ccld_page(
    client: MockTradingClient, symbol: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The newest page alone (역순) — the cheap read the latency poll takes."""
    try:
        status, parsed, _ms, text, headers = client.trading_get_with_headers(
            _STOCK_DAILY_CCLD_PATH,
            _STOCK_DAILY_CCLD_TR_MOCK,
            params=_stock_ccld_params(client, symbol, _today_kst()),
        )
    except SafetyViolation:
        # SAFETY: 아래 절이 ProbeError 를 삼키므로 그 하위인 인터록 위반도 「답을 못 받았다」가 되어 폴링이 조용히 계속된다
        raise
    except ccld.broker_transport_errors() as exc:
        return [], {"answered": False, "not_answered_because": transport_excerpt(exc)}
    kind = classify_answer(status, parsed, text)
    if kind is not None or status != 200 or rt_cd_of(parsed) != "0":
        return [], {
            "answered": False,
            "not_answered_because": call_evidence(
                status_kind=kind or "NOT_A_POSITIVE_ANSWER",
                http_status=status,
                parsed=parsed,
                text=text,
            ),
        }
    page = parsed.get("output1")
    rows = (
        [row for row in page if isinstance(row, dict)] if isinstance(page, list) else []
    )
    return rows, {
        "answered": True,
        "rows_returned": len(rows),
        "more_pending": ccld.header_value(headers, "tr_cont")
        in ccld.TR_CONT_MORE_CODES,
    }


def _ccld_row_key(row: dict[str, Any]) -> str | None:
    """A ccld row's ODNO as a canonical key, or ``None`` when it is not numeric."""
    try:
        return odno_key(row.get("odno"))
    except ProbeError:
        return None


def _ccld_int(row: dict[str, Any], field: str) -> int | None:
    """One 수량 field of a ccld row as an int, or ``None`` if it is not one."""
    raw = row.get(field)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(float(str(raw).strip()))
    except ValueError:
        return None


def _stock_holding_qty(rows: list[dict[str, Any]], symbol: str) -> int:
    """Total 보유수량 for ``symbol`` across the balance rows."""
    return sum(
        int(float(r.get("hldg_qty") or 0))
        for r in rows
        if str(r.get("pdno", "")).strip() == symbol
    )


def _comparable_key(placed: Placed) -> str | None:
    """``placed``'s ODNO as a row key, or ``None`` when it is not comparable at all.

    An accept whose ODNO cannot be canonicalised leaves an unanswerable question,
    not a failure: the caller must still cancel what it placed and close its client.
    """
    try:
        return placed.key
    except SafetyViolation:
        # SAFETY: 인터록 위반은 「비교 불가」로 적지 않는다 — ProbeError 하위라 아래 절이 삼키면 거부가 조용한 UNDETERMINED 가 된다
        raise
    except ProbeError:
        return None


def _stock_row_present(rows: list[dict[str, Any]], key: str) -> bool:
    """Does any row of this read carry ``key`` as its ODNO?"""
    return any(_ccld_row_key(row) == key for row in rows)


def _stock_order_still_live(
    client: MockTradingClient, symbol: str, key: str | None, *, max_pages: int
) -> tuple[bool | None, dict[str, Any]]:
    """Does ``key`` still have working quantity? ``None`` when the read did not answer."""
    if key is None:
        return None, {
            "outcome": _CCLD_ODNO_NOT_COMPARABLE,
            "reading": "the accept response's ODNO is not a comparable order "
            "number, so no row can be matched to it — liveness is UNDETERMINED",
        }
    rows, evidence = _stock_ccld_walk(client, symbol, max_pages=max_pages)
    if not evidence.get("complete"):
        return None, evidence
    parents = ccld.cancel_parent_odnos(rows)
    mine = [row for row in rows if _ccld_row_key(row) == key]
    evidence["matched_rows"] = len(mine)
    return (
        any(ccld.row_has_working_quantity(row, cancel_parents=parents) for row in mine),
        evidence,
    )


_CLEANUP_NOT_SENDABLE = "CANCEL_NOT_SENDABLE"

_CLEANUP_SAFETY_REFUSED = "CANCEL_REFUSED_BY_SAFETY_GATE"

_CLEANUP_STOCK_LIVENESS_NOTE = (
    "The stock arm's liveness lookup runs on 주식일별주문체결조회, and cleanup "
    "consumes it fail-OPEN: a surface that under-reports a working order silences "
    "the error that says a probe order is still resting on a shared mock account. "
    "So this lookup walks the set to the end under mock_flat_check.walk_pages (the "
    "broker's tr_cont header decides the end), refuses to answer on any incomplete "
    "or unreadable walk (REJECTED_LIVENESS_UNDETERMINED rather than "
    "NOTHING_TO_CANCEL_NO_LIVE_ROW), is never consulted for a throttled cancel, and "
    "reads «still working» only through mock_flat_check.row_has_working_quantity — "
    "the same readings mock_flatten and P-SC use, so a cancel cannot be closed by "
    "one tool and live for another (#948)."
)


def _cancel_stock_one(
    client: MockTradingClient,
    run: ProbeRun,
    placed: Placed,
    qty: int,
    *,
    symbol: str,
    max_pages: int,
    phase: str,
) -> str:
    """Cancel one stock order this probe placed; same dispositions as :func:`_cancel_one`."""
    live: bool | None = None
    liveness: dict[str, Any] = {}
    throttled = False
    result: dict[str, Any] = {}
    key = _comparable_key(placed)
    for attempt in range(1, _CLEANUP_ATTEMPTS + 1):
        try:
            status, result, text, _ms, _body = client.cancel_stock_verbose(
                orgn_odno=placed.odno,
                krx_fwdg_ord_orgno=placed.krx_fwdg_ord_orgno,
                remaining_qty=qty,
            )
        except SafetyViolation:
            # SAFETY: 인터록 위반을 「보낼 수 없는 취소」로 적으면 소프트 에러로 끝나 exit 0 이 된다 — 거부는 그대로 올리고 남은 정리는 호출자의 finally 가 한다
            raise
        except ProbeError as exc:
            run.observe(
                cleanup_cancel=placed.odno,
                phase=phase,
                ok=False,
                disposition=_CLEANUP_NOT_SENDABLE,
                not_sendable_because=str(exc),
                krx_fwdg_ord_orgno_present=bool(placed.krx_fwdg_ord_orgno.strip()),
            )
            run.error(
                f"CLEANUP NOT SENDABLE for {placed.odno}: {exc} — this probe cannot "
                "cancel its own order through this harness. Cancel it by hand."
            )
            return _CLEANUP_NOT_SENDABLE
        except Exception as exc:  # noqa: BLE001 - cleanup must never mask results
            run.error(
                f"CLEANUP EXCEPTION for {placed.odno}: {type(exc).__name__}: {exc}"
            )
            return _CLEANUP_EXCEPTION
        if rt_cd_of(result) == "0":
            run.observe(
                cleanup_cancel=placed.odno,
                phase=phase,
                ok=True,
                msg=result.get("msg1"),
                disposition=_CLEANUP_CANCELLED,
                attempt=attempt,
            )
            return _CLEANUP_CANCELLED
        throttled = is_rate_limited(status, result, text)
        if not throttled:
            live, liveness = _stock_order_still_live(
                client, symbol, key, max_pages=max_pages
            )
            if live is False:
                run.observe(
                    cleanup_cancel=placed.odno,
                    phase=phase,
                    ok=False,
                    msg=result.get("msg1"),
                    disposition=_CLEANUP_NOTHING_TO_CANCEL,
                    attempt=attempt,
                    liveness_evidence=liveness,
                    liveness_source=(
                        "the daily-ccld walk answered rt_cd=0 to the end of the set "
                        "and no row for this ODNO still had working quantity — "
                        "nothing was left to cancel"
                    ),
                )
                return _CLEANUP_NOTHING_TO_CANCEL
        if attempt < _CLEANUP_ATTEMPTS:
            time.sleep(_CLEANUP_RETRY_S * attempt)
            continue
        if throttled:
            disposition = _CLEANUP_THROTTLED
        elif live:
            disposition = _CLEANUP_STILL_LIVE
        else:
            disposition = _CLEANUP_LIVENESS_UNKNOWN
        run.observe(
            cleanup_cancel=placed.odno,
            phase=phase,
            ok=False,
            msg=result.get("msg1"),
            disposition=disposition,
            attempt=attempt,
            liveness_evidence=liveness or {"outcome": "NOT_CONSULTED_THROTTLED"},
        )
        run.error(
            f"CLEANUP FAILED — stock order {placed.odno} may still be resting. "
            f"Cancel it manually: {result.get('msg1')}"
        )
        return disposition
    return _CLEANUP_LIVENESS_UNKNOWN  # pragma: no cover - loop always returns


def _cleanup_stock(
    client: MockTradingClient | None,
    run: ProbeRun,
    placed: list[Placed],
    qty: int,
    *,
    symbol: str,
    max_pages: int,
) -> dict[str, str]:
    """Cancel every stock order the probe still has resting, one entry per ODNO."""
    dispositions: dict[str, str] = {}
    if client is None or not placed:
        return dispositions
    pending: dict[str, Placed] = {}
    for item in placed:
        if item.odno and item.odno not in pending:
            pending[item.odno] = item
    refused: SafetyViolation | None = None
    for odno, item in pending.items():
        try:
            dispositions[odno] = _cancel_stock_one(
                client,
                run,
                item,
                qty,
                symbol=symbol,
                max_pages=max_pages,
                phase="cleanup",
            )
        except SafetyViolation as exc:
            # SAFETY: 인터록 위반을 여기서 삼키면 exit 3 이 소프트 에러가 된다 — 남은 주문은 계속 취소하고(그 호출은 막힌 것이 아닐 수 있다) 루프가 끝난 뒤 올린다
            dispositions[odno] = _CLEANUP_SAFETY_REFUSED
            run.error(
                f"CLEANUP REFUSED BY A SAFETY GATE for {odno}: {exc} — it may still "
                "be resting. Cancel it by hand."
            )
            refused = refused or exc
        except Exception as exc:  # noqa: BLE001 - one order must not skip the rest
            # SAFETY: 한 주문의 실패가 루프를 끝내면 그 뒤의 쉬는 주문들이 취소 시도조차 없이 호가창에 남는다
            dispositions[odno] = _CLEANUP_EXCEPTION
            run.error(
                f"CLEANUP EXCEPTION for {odno}: {type(exc).__name__}: {exc} — it may "
                "still be resting. Cancel it by hand."
            )
    run.measure("cleanup_liveness_note", _CLEANUP_STOCK_LIVENESS_NOTE)
    run.measure("cleanup_dispositions", dispositions)
    if refused is not None:
        raise refused
    return dispositions


def _require_symbol(args: argparse.Namespace) -> None:
    if not args.symbol:
        raise ProbeError("--symbol is required (e.g. 101S6000 futures, 005930 stock)")


_P5_SURFACE_KEY = "measured_surface"

_P5_STOCK_CANDIDATE_KEY = "stock_accept_to_visible_candidate"

_P5_STOCK_CENSOR_ABSENT = "ABSENT_AFTER_COMPLETE_WALK"
_P5_STOCK_CENSOR_TRUNCATED = "ABSENT_BUT_READ_TRUNCATED"
_P5_STOCK_CENSOR_FULL_WALK_ONLY = "VISIBLE_ONLY_ON_THE_FULL_WALK"

_P5_STOCK_GRANULARITY_NOTE = (
    "Each sample carries up to one poll interval of additive error, so a derived "
    "bound must exceed max_observed + poll_granularity_ms. poll_granularity_ms is "
    "the EFFECTIVE interval max(--poll-ms, --pace-s): the pacer floors polling, so a "
    "smaller --poll-ms did not happen and recording it would understate the error "
    "and therefore the bound (runbook §8.3)."
)

_P5_STOCK_PAGINATION_NOTE = (
    "Each visibility poll reads ONE page in 역순 (INQR_DVSN=00), where an order "
    "seconds old sits, and records that page's row count plus more_pending — the "
    "broker's own tr_cont header, so 'page 1 was the whole set' is the broker's "
    "statement, not an assumption. Before any trial is called censored the set is "
    "walked to the end within --max-pages under the SHARED end-of-set rule "
    "(mock_flat_check.walk_pages; see any censored trial's final_walk.end_of_set_rule). "
    f"An absent row is reported as {_P5_STOCK_CENSOR_ABSENT} only when that walk "
    f"completed, as {_P5_STOCK_CENSOR_TRUNCATED} when it did not — with the shared "
    "reader's verbatim not_readable_because — because a row unseen on an incomplete "
    "read is NOT a row that is not visible (ADR-002-004 BC-INV-004), and as "
    f"{_P5_STOCK_CENSOR_FULL_WALK_ONLY} when the full walk found what the polled "
    "page missed: visible, but at an unknown time, so no sample is taken."
)

_P5_STOCK_SCOPE_NOTE = (
    "KIS 모의투자 stock only (CLASS-D, Non-Live). This number is the accept → "
    "주식일별주문체결조회 exposure delay the CP-3 stock tenants' "
    "uncertain_send_settle_ms is derived from "
    "(docs/plans/2026-12-04-tos-reservation-release-amendment.md §5). It is NOT a "
    "futures measurement: the futures arm reads inquire-ccnl, a different surface "
    "under a different TR, and reports B_broker_query_consistency_candidate. Do not "
    "write this value into the futures dimension of the capability profile, and do "
    "not read a mock number as a 실전 capability (BC-INV-009)."
)


def load_min_price_offset_pct(path: Path | None = None) -> float:
    """The floor below which a stock ``--price-offset-pct`` is not a resting order."""
    target = path or _P5_STOCK_CONFIG
    try:
        raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProbeError(
            f"P-5's stock arm needs {_P5_STOCK_CONFIG_REL}: {exc}"
        ) from exc
    block = raw.get("resting_buy") if isinstance(raw, dict) else None
    value = block.get("min_price_offset_pct") if isinstance(block, dict) else None
    # SAFETY: .nan 은 어떤 비교에도 False 를 내므로 하한으로 두면 아래의 «오프셋 < 하한» 검사가 모든 오프셋을 통과시킨다 — 체결되는 지정가가 조용히 나간다
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ProbeError(
            f"{_P5_STOCK_CONFIG_REL}::resting_buy.min_price_offset_pct must be a "
            f"positive finite number (got {value!r}). There is no code default — "
            "the floor lives beside the value it bounds."
        )
    return float(value)


def _require_resting_offset(args: argparse.Namespace) -> float:
    """Refuse a stock offset that would place a fillable BUY. Nothing is sent."""
    floor_pct = load_min_price_offset_pct()
    offset = float(args.price_offset_pct)
    # SAFETY: nan < floor 은 False 라 하한 검사를 그대로 통과한다 — 뒤의 가격 계산도 nan 이 되어 호가단위 스냅까지 흘러간다
    if not math.isfinite(offset):
        raise ProbeError(
            f"--price-offset-pct {args.price_offset_pct} is not a finite number, so "
            "no resting price can be derived from it and no comparison against the "
            f"{_P5_STOCK_CONFIG_REL}::resting_buy.min_price_offset_pct floor means "
            "anything. Nothing was sent."
        )
    if offset < floor_pct:
        raise ProbeError(
            f"--price-offset-pct {args.price_offset_pct} is below the {floor_pct} "
            f"floor {_P5_STOCK_CONFIG_REL}::resting_buy.min_price_offset_pct sets "
            "for a resting stock BUY. At or above the touch the order FILLS, which "
            "buys shares on an account the CP-3 stock tenants share instead of "
            "measuring a resting order's visibility. Nothing was sent."
        )
    return floor_pct


def _stock_resting_price(
    client: MockTradingClient, args: argparse.Namespace
) -> tuple[TickPrice, float]:
    """A tick-valid BUY limit proven to sit BELOW the touch, or a refusal."""
    last, tick = client.stock_quote(args.symbol)
    target = last * (1.0 - float(args.price_offset_pct) / 100.0)
    if target <= 0:
        raise ProbeError(
            f"a BUY {args.price_offset_pct}% below {last} is not a positive price "
            f"for {args.symbol}; check --price-offset-pct"
        )
    price = snap_to_tick(target, tick, side="BUY", marketable=False)
    # SAFETY: 스냅 뒤에도 터치 아래라는 것을 보내기 전에 확인한다 — 거친 호가단위에서 올라붙으면 즉시 체결돼 측정이 아니라 매수가 된다
    if not price.value < last:
        raise ProbeError(
            f"the tick-snapped resting price {price.wire} is not strictly below the "
            f"quoted last price {last} for {args.symbol} (tick {tick.size} — "
            f"{tick.source}), so it could fill. Nothing was sent; raise "
            "--price-offset-pct."
        )
    return price, last


def _p5_dry_run_plan(args: argparse.Namespace) -> str:
    """What P-5 would send, per arm, without contacting the broker."""
    if args.asset == "stock":
        return (
            f"{args.samples} resting stock LIMIT BUY orders of {args.quantity} "
            f"({_STOCK_ORDER_PATH}), polling inquire-daily-ccld "
            f"({_STOCK_DAILY_CCLD_TR_MOCK}) every "
            f"{effective_interval_ms(args.poll_ms, args)}ms, cancelling each"
        )
    return (
        f"{args.samples} resting orders, polling inquire-ccnl every "
        f"{effective_interval_ms(args.poll_ms, args)}ms"
    )


def _p5_stock_surface(client: MockTradingClient) -> dict[str, Any]:
    """Which account surfaces the stock arm's t0 and t1 were read from."""
    return {
        "asset": "stock",
        "order_path": _STOCK_ORDER_PATH,
        "order_tr_id": client.tr_ids["stock_krx_buy_mock"],
        "inquiry_path": _STOCK_DAILY_CCLD_PATH,
        "inquiry_tr_id": _STOCK_DAILY_CCLD_TR_MOCK,
        "cancel_path": _STOCK_CANCEL_PATH,
        "cancel_tr_id": _STOCK_CANCEL_TR_MOCK,
        "tenant_inquiry_ref": (
            "config/tos_runtime/cp3-setup-d-stock-*/fill_observer.yaml::"
            "order_inquiry_tr_id — the same TR and path the stock tenants read, so "
            "t1 is measured on the surface the consumer actually polls"
        ),
        "inquiry_query_ref": (
            "tools/tos_cp3/ops/mock_flat_check.py::ORDER_PARAMS — the query is the "
            "ops tools' own, not a second copy"
        ),
        "end_of_set_rule": _CCLD_END_OF_SET_RULE,
    }


def _probe_p5_stock(
    run: ProbeRun,
    client: MockTradingClient,
    args: argparse.Namespace,
    *,
    floor_pct: float,
) -> ProbeRun:
    """P-5's stock arm — accept (ODNO) to first appearance on 주식일별주문체결조회."""
    resting: list[Placed] = []
    samples: list[float] = []
    run.measure(_P5_SURFACE_KEY, _p5_stock_surface(client))
    run.measure("scope", _P5_STOCK_SCOPE_NOTE)
    try:
        price, last = _stock_resting_price(client, args)
        run.measure(
            "limit_price_tick",
            price.describe()
            | {
                "quoted_last_price": last,
                "below_touch": True,
                "min_price_offset_pct": floor_pct,
                "min_price_offset_source": (
                    f"{_P5_STOCK_CONFIG_REL}::resting_buy.min_price_offset_pct"
                ),
            },
        )
        for trial in range(args.samples):
            body = client.stock_order_body(
                args.symbol, args.quantity, price, order_type="limit"
            )
            try:
                placed, status, raw, _text, _ms = client.submit_stock_verbose(
                    body, side="BUY"
                )
            except SafetyViolation:
                # SAFETY: 인터록 거부는 「보냈는지 모른다」가 아니라 「보내지 않았다」다 — ProbeError 하위라 아래 절이 삼키면 exit 3 이 exit 0 의 소프트 에러가 되고, 쉬는 주문이 있다고 거짓 경고한다
                raise
            except ccld.broker_transport_errors() as exc:
                run.error(
                    f"trial {trial}: the stock order POST got no answer "
                    f"({transport_excerpt(exc)}). This probe does NOT know whether "
                    "the broker accepted it, so an order with an ODNO it never saw "
                    "may be RESTING on this account — it cannot be cancelled from "
                    "here. Check 주식일별주문체결조회 by hand before anything else "
                    "runs on this account."
                )
                break
            if placed is None:
                _record_stock_submit_not_placed(run, trial, status, raw)
                break
            resting.append(placed)
            seen_at, polls, page_reads = _poll_for_stock_row(run, client, placed, args)
            if seen_at is None:
                _record_stock_censor(
                    run, client, placed, args, trial=trial, polls=polls
                )
            else:
                latency_ms = (seen_at - placed.sent_at_monotonic) * 1000.0
                samples.append(latency_ms)
                run.observe(
                    trial=trial,
                    odno=placed.odno,
                    latency_ms=round(latency_ms, 2),
                    polls=polls,
                    page_reads=page_reads,
                )
            disposition = _cancel_stock_one(
                client,
                run,
                placed,
                args.quantity,
                symbol=args.symbol,
                max_pages=args.max_pages,
                phase="trial",
            )
            if disposition in (_CLEANUP_CANCELLED, _CLEANUP_NOTHING_TO_CANCEL):
                resting.remove(placed)
            if disposition == _CLEANUP_NOTHING_TO_CANCEL:
                run.error(
                    f"trial {trial}: ODNO {placed.odno} was gone before this probe "
                    "cancelled it — a resting order placed --price-offset-pct away "
                    "from the touch should not vanish, so it may have FILLED and "
                    f"left {args.quantity} share(s) held on this shared mock "
                    "account. Check the holding by hand before the next run."
                )
            if disposition != _CLEANUP_CANCELLED:
                # SAFETY: 취소가 확인되지 않은 채 다음 시행을 보내면 --samples 만큼의 쉬는 주문이나 매수가 공유 모의 계좌에 쌓인다 — 한 번이라도 못 치웠으면 거기서 멎는다
                run.measure(
                    "series_stopped",
                    {
                        "trial": trial,
                        "odno": placed.odno,
                        "cancel_disposition": disposition,
                        "trials_requested": args.samples,
                        "trials_attempted": trial + 1,
                        "reading": (
                            "this trial's cancel was not confirmed, so the series "
                            "stopped rather than placing another order on an "
                            "account that may already carry an uncancelled one. "
                            "Whatever is still resting is cancelled by the cleanup "
                            "below; read cleanup_dispositions."
                        ),
                    },
                )
                break
            time.sleep(args.inter_trial_s)
        censored = len([o for o in run.observations if o.get("censored")])
        run.measure(
            _P5_STOCK_CANDIDATE_KEY,
            summarize_latencies(
                samples,
                margin_pct=args.margin_pct,
                label="stock_accept_to_visible_ms",
            )
            | {
                "censored_trials": censored,
                "censoring_note": (
                    "n counts UNCENSORED samples only. With censored_trials > 0 the "
                    "maximum here is a LOWER bound on the true maximum — each "
                    "censored trial is an exposure delay longer than "
                    "--visibility-timeout-s, or one this read could not establish. "
                    "Do not derive a bound while censored_trials > 0."
                ),
            },
        )
        run.measure("poll_granularity_ms", effective_interval_ms(args.poll_ms, args))
        run.measure("granularity_note", _P5_STOCK_GRANULARITY_NOTE)
        run.measure("pagination_note", _P5_STOCK_PAGINATION_NOTE)
        run.measure("censored_trials", censored)
    finally:
        try:
            _cleanup_stock(
                client,
                run,
                resting,
                args.quantity,
                symbol=args.symbol,
                max_pages=args.max_pages,
            )
        finally:
            client.close()
    return run


def _record_stock_submit_not_placed(
    run: ProbeRun, trial: int, status: int, raw: dict[str, Any]
) -> None:
    """A submit that produced no usable ODNO — a rejection, or something worse."""
    if rt_cd_of(raw) == "0":
        run.error(
            f"trial {trial}: the broker answered rt_cd=0 (http={status}, "
            f"msg={raw.get('msg1')!r}) but the response carried no ODNO. This is "
            "NOT a rejection: the order may be LIVE under a number this probe "
            "never saw and cannot cancel. Check 주식일별주문체결조회 by hand."
        )
        return
    run.error(
        f"trial {trial}: stock submit rejected http={status} "
        f"rt_cd={raw.get('rt_cd')} msg={raw.get('msg1')}"
    )


def _poll_for_stock_row(
    run: ProbeRun,
    client: MockTradingClient,
    placed: Placed,
    args: argparse.Namespace,
) -> tuple[float | None, int, list[dict[str, Any]]]:
    """Poll the newest page of the inquiry until ``placed`` appears or time runs out."""
    deadline = time.monotonic() + args.visibility_timeout_s
    page_reads: list[dict[str, Any]] = []
    polls = 0
    key = _comparable_key(placed)
    while time.monotonic() < deadline:
        polls += 1
        rows, evidence = _stock_ccld_page(client, args.symbol)
        record_odno_wire_format(
            run, [placed.odno], rows, query_row_field=_QUERY_ROW_FIELD_CCLD
        )
        if key is not None and _stock_row_present(rows, key):
            return time.monotonic(), polls, page_reads
        page_reads.append({"poll": polls} | evidence)
        time.sleep(args.poll_ms / 1000.0)
    return None, polls, page_reads


def _record_stock_censor(
    run: ProbeRun,
    client: MockTradingClient,
    placed: Placed,
    args: argparse.Namespace,
    *,
    trial: int,
    polls: int,
) -> None:
    """Classify and record a trial whose row the polled page never showed. Never dropped."""
    key = _comparable_key(placed)
    rows, walk = _stock_ccld_walk(client, args.symbol, max_pages=args.max_pages)
    if key is not None and _stock_row_present(rows, key):
        reason = _P5_STOCK_CENSOR_FULL_WALK_ONLY
    elif key is None:
        reason = _CCLD_ODNO_NOT_COMPARABLE
    elif walk.get("complete"):
        reason = _P5_STOCK_CENSOR_ABSENT
    else:
        reason = _P5_STOCK_CENSOR_TRUNCATED
    run.observe(
        trial=trial,
        censored=True,
        odno=placed.odno,
        polls=polls,
        censor_reason=reason,
        final_walk=walk,
    )
    run.error(
        f"trial {trial}: ODNO {placed.odno} never appeared on the polled page within "
        f"{args.visibility_timeout_s}s ({reason}) — this is a CENSORED sample and "
        "must not be dropped when computing the maximum"
    )


def probe_p5(args: argparse.Namespace) -> ProbeRun:
    """P-5 OPEN_ORDER_QUERY — order-accept to query-visible convergence latency."""
    spec = get("P-5")
    _require_symbol(args)
    floor_pct = _require_resting_offset(args) if args.asset == "stock" else 0.0
    run, client = _setup(spec, args)
    if client is None:
        run.observe(would_send=_p5_dry_run_plan(args))
        return run
    if args.asset == "stock":
        return _probe_p5_stock(run, client, args, floor_pct=floor_pct)
    odnos: list[str] = []
    samples: list[float] = []
    try:
        price, side = _resting_price(client, args)
        run.measure("limit_price_tick", price.describe())
        for trial in range(args.samples):
            body = client.futures_order_body(args.symbol, args.quantity, price, side)
            placed, raw, _ms = client.submit_futures(body)
            if placed is None:
                run.error(
                    f"trial {trial}: submit rejected rt_cd={raw.get('rt_cd')} msg={raw.get('msg1')}"
                )
                break
            odnos.append(placed.odno)
            deadline = time.monotonic() + args.visibility_timeout_s
            seen_at: float | None = None
            polls = 0
            while time.monotonic() < deadline:
                polls += 1
                listing = client.inquire_futures(args.symbol, odno=placed.odno)
                rows = (
                    listing.get("output1")
                    if isinstance(listing.get("output1"), list)
                    else []
                )
                record_odno_wire_format(run, [placed.odno], rows)
                if any(odno_key(r.get("odno")) == placed.key for r in rows):
                    seen_at = time.monotonic()
                    break
                time.sleep(args.poll_ms / 1000.0)
            if seen_at is None:
                run.error(
                    f"trial {trial}: ODNO {placed.odno} never appeared within "
                    f"{args.visibility_timeout_s}s — this is a CENSORED sample and "
                    "must not be dropped when computing the maximum"
                )
                run.observe(trial=trial, censored=True, polls=polls)
                continue
            latency_ms = (seen_at - placed.sent_at_monotonic) * 1000.0
            samples.append(latency_ms)
            run.observe(
                trial=trial,
                odno=placed.odno,
                latency_ms=round(latency_ms, 2),
                polls=polls,
            )
            client.cancel_futures(placed.odno, args.quantity)
            odnos.remove(placed.odno)
            time.sleep(args.inter_trial_s)
        run.measure(
            "B_broker_query_consistency_candidate",
            summarize_latencies(
                samples, margin_pct=args.margin_pct, label="accept_to_visible_ms"
            ),
        )
        run.measure("poll_granularity_ms", effective_interval_ms(args.poll_ms, args))
        run.measure(
            "granularity_note",
            "Each sample carries up to one poll interval of additive error. The "
            "approved bound must exceed max_observed + poll_granularity_ms, not just "
            "max_observed. poll_granularity_ms is the EFFECTIVE interval "
            "max(--poll-ms, --pace-s): the pacer floors polling, so a smaller "
            "--poll-ms did not happen and recording it would understate the additive "
            "error — and therefore the bound (runbook §8.3).",
        )
        run.measure(
            "censored_trials", len([o for o in run.observations if o.get("censored")])
        )
    finally:
        _cleanup(client, run, odnos, args.quantity, symbol=args.symbol)
        client.close()
    return run


def probe_p5b(args: argparse.Namespace) -> ProbeRun:
    """P-5b OPEN_ORDER_QUERY — continuation-key (CTX_AREA_FK200/NK200) behaviour."""
    spec = get("P-5b")
    _require_symbol(args)
    run, client = _setup(spec, args)
    if client is None:
        run.observe(
            would_send="paged inquire-ccnl walk using response continuation keys"
        )
        return run
    try:
        pages: list[dict[str, Any]] = []
        fk200 = nk200 = ""
        for page in range(args.max_pages):
            listing = client.inquire_futures(args.symbol, fk200=fk200, nk200=nk200)
            rows = (
                listing.get("output1")
                if isinstance(listing.get("output1"), list)
                else []
            )
            next_fk = str(listing.get("ctx_area_fk200") or "").strip()
            next_nk = str(listing.get("ctx_area_nk200") or "").strip()
            pages.append(
                {
                    "page": page,
                    "rows": len(rows),
                    "rt_cd": listing.get("rt_cd"),
                    "next_fk200_present": bool(next_fk),
                    "next_nk200_present": bool(next_nk),
                    "first_odno": str(rows[0].get("odno", "")).strip() if rows else "",
                    "last_odno": str(rows[-1].get("odno", "")).strip() if rows else "",
                }
            )
            run.observe(**pages[-1])
            if not rows or (not next_fk and not next_nk):
                break
            if (next_fk, next_nk) == (fk200, nk200):
                run.error(
                    "continuation keys did not advance — possible infinite page loop; stopping"
                )
                break
            fk200, nk200 = next_fk, next_nk
            time.sleep(args.inter_trial_s)
        run.measure("pages_walked", len(pages))
        run.measure("page_size_observed", max((p["rows"] for p in pages), default=0))
        run.measure(
            "continuation_supported",
            any(p["next_fk200_present"] or p["next_nk200_present"] for p in pages),
        )
        run.measure(
            "completeness_note",
            "If total rows across pages exceeds page 1, the runtime's single-page "
            "read (executor.py:562-563, 575-579) is structurally incomplete and "
            "open_order_query.completeness must NOT be declared complete.",
        )
        if len(pages) == 1 and pages[0]["rows"] == 0:
            run.skip(
                "pagination determination",
                "no rows in the query window — inconclusive, not 'single page'. "
                "Re-run after P-5 has generated history.",
            )
    finally:
        client.close()
    return run


def add_order_args(parser: argparse.ArgumentParser) -> None:
    """Extra flags used by the order-capable probes."""
    parser.add_argument(
        "--gap-ms", type=float, default=200.0, help="P-2: gap between the twin sends."
    )
    parser.add_argument(
        "--settle-seconds",
        type=float,
        default=2.0,
        help="P-2: wait before counting ODNOs.",
    )
    parser.add_argument(
        "--poll-ms",
        type=float,
        default=200.0,
        help="Polling interval for convergence probes.",
    )
    parser.add_argument(
        "--inter-trial-s",
        type=float,
        default=1.0,
        help="Pause between trials (broker courtesy).",
    )
    parser.add_argument(
        "--pace-s",
        type=float,
        default=DEFAULT_PACE_S,
        help=(
            f"Minimum interval between ANY two broker calls (default {DEFAULT_PACE_S}s) "
            "— quote, submit, cancel and inquire alike. The default is measured, not "
            "chosen: P-13 bracketed this mock account's query class at clean 1.0 rps / "
            "throttled 2.0 rps (EGW00201, artifact P-13-20260729T063120Z), so "
            f"{DEFAULT_PACE_S}s sits just above the measured clean rate. A --poll-ms or "
            "--gap-ms below this interval is floored to it and the probe records the "
            "floored value. Lowering it re-opens the throttling failure that produced "
            "P-5-20260729T235001Z (n=0, NOT_MEASURED)."
        ),
    )
    parser.add_argument(
        "--visibility-timeout-s",
        type=float,
        default=30.0,
        help="Give up on a trial after this.",
    )
    parser.add_argument(
        "--late-window-s",
        type=float,
        default=120.0,
        help="P-FQP: post-cancel observation window.",
    )
    parser.add_argument(
        "--max-pages", type=int, default=10, help="P-5b: pagination walk cap."
    )
    parser.add_argument(
        "--cancel-unaccounted",
        action="store_true",
        help=(
            "P-8 only: after a lost submit or amend, CANCEL live rows that "
            "match this trial's order body but that the probe never saw "
            "placed. Off by default: the 모의 account is shared by the whole "
            "campaign, so a row the probe cannot account for may belong to "
            "another probe or to the operator, and cancelling it destroys "
            "that measurement. Without this flag such rows are recorded in "
            "measurements.unaccounted_live_orders as FOUND_NOT_CANCELLED and "
            "the series stops so a human can look. Rows that do NOT match the "
            "order body are never cancelled, flag or no flag."
        ),
    )
    parser.add_argument(
        "--allow-fill",
        action="store_true",
        help="P-11 only: authorise a marketable order that is expected to FILL.",
    )
    parser.add_argument(
        "--stock-order-type",
        choices=tuple(_STOCK_ORD_DVSN),
        default="market",
        help=(
            "P-11 only: 주문구분 for the fill order. Default 'market' "
            f"(ORD_DVSN={_STOCK_ORD_DVSN['market']}, 시장가) because a marketable "
            "LIMIT did not fill on 모의투자 — artifact P-11-20260730T002715Z was "
            "accepted at a correctly tick-snapped price 10% above the touch and the "
            "holding never moved, censoring the measurement. 'limit' "
            f"(ORD_DVSN={_STOCK_ORD_DVSN['limit']}, 지정가) restores that shape for "
            "comparison and is the only mode that uses --price-offset-pct or needs "
            "a broker-reported 호가단위."
        ),
    )
    parser.add_argument(
        "--balance-timeout-s",
        type=float,
        default=120.0,
        help=(
            "P-11 only: how long to poll inquire-balance for the fill to appear. "
            "Separate from --visibility-timeout-s because that default (30s) is "
            "shared with probes that poll a cheap order listing, while the pacer "
            "floors polling at --pace-s — 30s is only ~27 balance polls, short "
            "enough to censor a slow-but-real update. Expiry stays CENSORED; it is "
            "never converted into a measurement."
        ),
    )


def write(run: ProbeRun, spec: ProbeSpec, args: argparse.Namespace) -> None:
    run.write(spec, resolve_out_dir(args))
