"""P-R5-PRE (GET-only real-account preflight) and the P-R5 id, which only refuses."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import yaml

from tools.broker_probes import probes_order
from tools.broker_probes._tick_math import (
    corroborate_tick as _corroborate_tick,
)
from tools.broker_probes._tick_math import (
    decimal_field as _decimal_field,
)
from tools.broker_probes.common import (
    ENV_REAL,
    REAL_BASE_URL,
    REAL_HOST,
    ProbeError,
    ProbeRun,
    ReadOnlyCall,
    SafetyViolation,
    account_fingerprint,
    assert_no_live_futures_config,
    assert_read_only_call,
    build_auth_config,
    dry_run_banner,
    http_json,
    mask_account,
    probe_token_cache_dir,
    require_account,
    resolve_credentials,
    warn_shared_token_cache,
)
from tools.broker_probes.probes_order import (
    DEFAULT_PACE_S,
    Tick,
    TickPrice,
    _CallPacer,
    snap_to_tick,
)
from tools.broker_probes.registry import ProbeSpec, get

KST = ZoneInfo("Asia/Seoul")

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MARKET_SCHEDULE_CONFIG = _REPO_ROOT / "config" / "market_schedule.yaml"


_INQUIRE_PATH = "/uapi/domestic-futureoption/v1/trading/inquire-ccnl"

_PRICE_PATH = "/uapi/domestic-futureoption/v1/quotations/inquire-price"
_PRICE_TR = "FHMIF10000000"

_DEPOSIT_PATH = "/uapi/domestic-futureoption/v1/trading/inquire-deposit"
_DEPOSIT_TR = "CTRP6550R"

_BALANCE_PATH = "/uapi/domestic-futureoption/v1/trading/inquire-balance"
_BALANCE_TR = "CTFO6118R"

_PSBL_ORDER_PATH = "/uapi/domestic-futureoption/v1/trading/inquire-psbl-order"
_PSBL_ORDER_TR = "TTTO5105R"

_INQUIRE_TR_REAL = "TTTO5201R"

PREFLIGHT_ALLOWLIST: tuple[ReadOnlyCall, ...] = (
    ReadOnlyCall(
        _DEPOSIT_TR,
        _DEPOSIT_PATH,
        "선물옵션 총자산현황 — order-available cash/total. Read-only inquiry; "
        "the abort condition 'order-available amount is zero or unreadable' is "
        "derived from it.",
    ),
    ReadOnlyCall(
        _BALANCE_TR,
        _BALANCE_PATH,
        "선물옵션 잔고현황 — current positions. Read-only inquiry; the abort "
        "condition 'any position already exists' is derived from it.",
    ),
    ReadOnlyCall(
        _PSBL_ORDER_TR,
        _PSBL_ORDER_PATH,
        "선물옵션 주문가능 — order-available QUANTITY at the intended resting "
        "price. Read-only inquiry, requires a price but places nothing.",
    ),
    ReadOnlyCall(
        _PRICE_TR,
        _PRICE_PATH,
        "선물옵션 시세 — touch, daily price band (futs_mxpr/futs_llam) and "
        "circuit-breaker band. Quotations endpoint; no account fields.",
    ),
    ReadOnlyCall(
        _INQUIRE_TR_REAL,
        _INQUIRE_PATH,
        "선물옵션 주문체결내역조회 — pre-existing open orders on the account. "
        "A GET on a /trading/ path; reads only. Cross-checked against the "
        "audited SoT by assert_inquire_tr_matches_sot().",
    ),
)


def assert_inquire_tr_matches_sot() -> str:
    """Cross-check :data:`_INQUIRE_TR_REAL` against the audited TR-id SoT."""
    from shared.execution.tr_ids import get_tr_ids

    sot = get_tr_ids()["futures_inquire_day_real"]
    if sot != _INQUIRE_TR_REAL:
        raise SafetyViolation(
            f"the stage-1 allowlist carries inquire TR {_INQUIRE_TR_REAL!r} but "
            f"the audited SoT (shared/execution/tr_ids.py, overlaid by "
            f"config/kis/tr_ids.yaml) now says {sot!r}. Refusing to run with a "
            "stale allowlist — update the constant in a reviewed change."
        )
    return sot


DEFAULT_REAL_RESTING_OFFSET_PCT = 5.0

DEFAULT_MIN_TOUCH_DISTANCE_PCT = 3.0

DEFAULT_MIN_SESSION_REMAINING_S = 1800.0


VERDICT_PREFLIGHT_READY = "READY_FOR_STAGE_2"

ABORT_FINGERPRINT_MISMATCH = "ABORT_ACCOUNT_FINGERPRINT_MISMATCH"
ABORT_MARKET_CLOSED = "ABORT_MARKET_CLOSED"
ABORT_SESSION_TOO_SHORT = "ABORT_SESSION_REMAINING_TOO_SHORT"
ABORT_ORDER_AVAILABLE_ZERO = "ABORT_ORDER_AVAILABLE_ZERO_OR_UNREADABLE"
ABORT_POSITION_EXISTS = "ABORT_POSITION_ALREADY_EXISTS"
ABORT_OPEN_ORDERS_EXIST = "ABORT_PREEXISTING_OPEN_ORDERS"
ABORT_ACCOUNT_STATE_UNREADABLE = "ABORT_ACCOUNT_STATE_UNREADABLE"
ABORT_INSTRUMENT_UNRESOLVED = "ABORT_INSTRUMENT_OR_TICK_UNRESOLVED"
ABORT_NOT_SMALLEST_CONTRACT = "ABORT_NOT_SMALLEST_REGISTERED_CONTRACT"
ABORT_TOUCH_UNREADABLE = "ABORT_TOUCH_PRICE_UNREADABLE"
ABORT_PRICE_BAND_UNREADABLE = "ABORT_PRICE_BAND_UNREADABLE"
ABORT_PRICE_OUTSIDE_BAND = "ABORT_RESTING_PRICE_OUTSIDE_DAILY_BAND"
ABORT_PRICE_TOO_CLOSE = "ABORT_RESTING_PRICE_TOO_CLOSE_TO_TOUCH"
ABORT_PRICE_OFF_TICK = "ABORT_RESTING_PRICE_NOT_A_TICK_MULTIPLE"


class RealOrderAbort(ProbeError):
    """A guard stopped the run. The abort IS the result, so it gets an artifact."""

    def __init__(self, verdict: str, message: str) -> None:
        super().__init__(f"{verdict}: {message}")
        self.verdict = verdict
        self.detail = message


def assert_real_host(url: str) -> None:
    """Reject any URL that is not the KIS REAL (실전) REST host."""
    host = urlparse(url).hostname or ""
    if host != REAL_HOST:
        raise SafetyViolation(
            f"real-order probe refused: host {host!r} is not the real host "
            f"{REAL_HOST!r} (url={url!r}). This probe measures the REAL "
            "environment; a call to any other host would mislabel the result."
        )


def _int_field(container: Any, key: str) -> int | None:
    value = _decimal_field(container, key)
    if value is None:
        return None
    try:
        return int(value)
    except (ArithmeticError, ValueError):
        return None


def _rows(parsed: Any, key: str = "output1") -> list[dict[str, Any]]:
    rows = parsed.get(key) if isinstance(parsed, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _ok(parsed: Any) -> bool:
    """True only when the broker explicitly said ``rt_cd == "0"``."""
    return isinstance(parsed, dict) and str(parsed.get("rt_cd", "")).strip() == "0"


def _reject(parsed: Any) -> str:
    if not isinstance(parsed, dict):
        return "non-dict response"
    return (
        f"rt_cd={parsed.get('rt_cd')!r} msg_cd={parsed.get('msg_cd')!r} "
        f"msg1={str(parsed.get('msg1', ''))[:200]!r}"
    )


def assert_account_fingerprint(actual: str, expected: str) -> None:
    """Refuse unless the wired account is the one the operator named."""
    expected_clean = (expected or "").strip().lower()
    if not expected_clean:
        raise RealOrderAbort(
            ABORT_FINGERPRINT_MISMATCH,
            "--expect-account-fingerprint is required. Read the fingerprint off "
            "a prior artifact's credentials.account_fingerprint and pass it; the "
            "probe will not infer which account it is allowed to trade.",
        )
    if actual != expected_clean:
        raise RealOrderAbort(
            ABORT_FINGERPRINT_MISMATCH,
            f"wired account fingerprint {actual!r} != expected "
            f"{expected_clean!r}. The environment is pointing at a different "
            "account than the one authorised. Do not re-run with the observed "
            "value — fix the credential wiring.",
        )


def market_session_state(now: datetime) -> dict[str, Any]:
    """The futures day-session state, read from config (never hardcoded hours)."""
    state: dict[str, Any] = {
        "now_kst": now.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "config/market_schedule.yaml::market_schedule.futures.regular",
        "open": False,
        "reason": "",
        "seconds_remaining": None,
    }
    try:
        data = yaml.safe_load(_MARKET_SCHEDULE_CONFIG.read_text(encoding="utf-8")) or {}
        regular = data["market_schedule"]["futures"]["regular"]
        open_h, open_m = (int(p) for p in str(regular["open"]).split(":"))
        close_h, close_m = (int(p) for p in str(regular["close"]).split(":"))
        holidays = {str(d).strip() for d in (data.get("holidays") or [])}
    except Exception as exc:  # noqa: BLE001 — fail-closed, and say why
        state["reason"] = (
            f"could not read the session window: {type(exc).__name__}: {exc}"
        )
        return state

    opens = now.replace(hour=open_h, minute=open_m, second=0, microsecond=0)
    closes = now.replace(hour=close_h, minute=close_m, second=0, microsecond=0)
    state["window_kst"] = f"{regular['open']}-{regular['close']}"
    state["is_weekend"] = now.weekday() >= 5
    state["is_holiday"] = now.strftime("%Y-%m-%d") in holidays
    state["seconds_remaining"] = max(0.0, (closes - now).total_seconds())
    if state["is_weekend"]:
        state["reason"] = "KST date is a weekend"
    elif state["is_holiday"]:
        state["reason"] = "KST date is in config/market_schedule.yaml::holidays"
    elif not (opens <= now <= closes):
        state["reason"] = (
            f"local KST time {now:%H:%M} is outside the futures day session "
            f"{state['window_kst']}"
        )
    else:
        state["open"] = True
        state["reason"] = "inside the futures day session"
    return state


def assert_market_open(now: datetime, *, min_remaining_s: float) -> dict[str, Any]:
    """Refuse outside the futures day session, and refuse near the close."""
    state = market_session_state(now)
    if not state["open"]:
        raise RealOrderAbort(ABORT_MARKET_CLOSED, str(state["reason"]))
    remaining = float(state["seconds_remaining"] or 0.0)
    if remaining < float(min_remaining_s):
        raise RealOrderAbort(
            ABORT_SESSION_TOO_SHORT,
            f"only {remaining:.0f}s of the session remain, below the required "
            f"{min_remaining_s:.0f}s. A cancel is not accepted after the close, "
            "so the run is refused rather than started.",
        )
    return state


def assert_order_available(deposit_output: Any, parsed: Any) -> dict[str, Any]:
    """Refuse unless the broker reports a positive order-available amount."""
    if not _ok(parsed):
        raise RealOrderAbort(
            ABORT_ACCOUNT_STATE_UNREADABLE,
            f"{_DEPOSIT_TR} did not answer cleanly ({_reject(parsed)}); the "
            "order-available amount is unestablished, which is not the same as "
            "'sufficient'.",
        )
    cash = _decimal_field(deposit_output, "ord_psbl_cash")
    total = _decimal_field(deposit_output, "ord_psbl_tota")
    record = {
        "tr_id": _DEPOSIT_TR,
        "ord_psbl_cash": str(cash) if cash is not None else None,
        "ord_psbl_tota": str(total) if total is not None else None,
        "dnca_tota": str(_decimal_field(deposit_output, "dnca_tota") or ""),
        "unreadable_means_refused": (
            "A missing or unparseable field is recorded as null and refused. It "
            "is never folded into 0, and 0 is never read as 'probably fine'."
        ),
    }
    usable = total if total is not None else cash
    if usable is None or usable <= 0:
        raise RealOrderAbort(
            ABORT_ORDER_AVAILABLE_ZERO,
            f"order-available amount is zero or unreadable ({record}). Per operator policy the real futures account "
            "is deliberately never funded, so a true zero is a TERMINAL verdict "
            "(not a fundable state). Only if the amount is UNREADABLE (not a "
            "genuine zero) fix the wiring and re-run stage 1.",
        )
    record["order_available_krw"] = str(usable)
    return record


def assert_flat_account(parsed: Any) -> dict[str, Any]:
    """Refuse unless the account holds no futures position at all."""
    if not _ok(parsed):
        raise RealOrderAbort(
            ABORT_ACCOUNT_STATE_UNREADABLE,
            f"{_BALANCE_TR} did not answer cleanly ({_reject(parsed)}); the "
            "position state is unestablished. Refusing, because 'no rows "
            "returned' and 'query failed' look identical downstream.",
        )
    rows = _rows(parsed)
    held: list[dict[str, Any]] = []
    for row in rows:
        qty = _int_field(row, "cblc_qty")
        if qty is None or qty != 0:
            held.append(
                {
                    "shtn_pdno": str(row.get("shtn_pdno", "")).strip(),
                    "sll_buy_dvsn_name": str(row.get("sll_buy_dvsn_name", "")).strip(),
                    "cblc_qty": None if qty is None else qty,
                    "lqd_psbl_qty": _int_field(row, "lqd_psbl_qty"),
                }
            )
    record = {
        "tr_id": _BALANCE_TR,
        "row_count": len(rows),
        "held_rows": held,
        "empty_semantics": (
            "An empty output1 means 'no positions', not 'no such fields'. The "
            "row count is recorded explicitly so an empty response is never "
            "mistaken for an unanswered one."
        ),
    }
    if held:
        raise RealOrderAbort(
            ABORT_POSITION_EXISTS,
            f"the account already holds {len(held)} futures position row(s): "
            f"{held}. Flatten manually and re-run stage 1 — a fill on this "
            "account could not be attributed to the probe otherwise.",
        )
    return record


def assert_no_preexisting_open_orders(parsed: Any, symbol: str) -> dict[str, Any]:
    """Refuse if the account already has orders in today's order/fill listing."""
    if not _ok(parsed):
        raise RealOrderAbort(
            ABORT_ACCOUNT_STATE_UNREADABLE,
            f"the open-order listing did not answer cleanly ({_reject(parsed)}); "
            "pre-existing orders are unestablished.",
        )
    rows = _rows(parsed)
    record = {
        "row_count": len(rows),
        "symbol_queried": symbol,
        "sample_odnos": [str(r.get("odno", "")).strip() for r in rows[:5]],
        "predicate": (
            "presence of ANY row for today, not qty>0 — the campaign showed "
            "qty>0 does not mean cancellable (2026-07-31 semantics #2)."
        ),
    }
    if rows:
        raise RealOrderAbort(
            ABORT_OPEN_ORDERS_EXIST,
            f"today's order listing already has {len(rows)} row(s) for {symbol} "
            f"(odno sample {record['sample_odnos']}). Resolve them by hand: a "
            "second order source on this account makes fill attribution and the "
            "cancel verification unsound.",
        )
    return record


def resolve_smallest_contract(symbol: str) -> tuple[Any, Tick, dict[str, Any]]:
    """Resolve ``symbol``'s contract spec and refuse anything but the smallest."""
    from shared.instruments.contract_spec import (
        ContractSpecRegistry,
        resolve_contract_spec,
    )

    config_path = probes_order._EXECUTION_CONFIG
    try:
        registry = ContractSpecRegistry.from_yaml(str(config_path))
        spec = resolve_contract_spec(symbol, registry)
    except Exception as exc:  # noqa: BLE001 — an unresolved instrument aborts
        raise RealOrderAbort(
            ABORT_INSTRUMENT_UNRESOLVED,
            f"no contract spec for --symbol {symbol} in {config_path}: {exc}. "
            "Register the prefix rather than hardcoding a multiplier or tick.",
        ) from exc

    multipliers = {
        name: int(s.multiplier_krw_per_point) for name, s in registry.specs.items()
    }
    smallest = min(multipliers.values()) if multipliers else 0
    largest = max(multipliers.values()) if multipliers else 0
    record = {
        "resolved_product": spec.name,
        "resolved_multiplier_krw_per_point": int(spec.multiplier_krw_per_point),
        "registered_multipliers": multipliers,
        "smallest_registered_multiplier": smallest,
        "multiplier_ratio_to_largest": (
            f"{int(spec.multiplier_krw_per_point)}/{largest}" if largest else None
        ),
        "tick_size_points": str(spec.tick_size_points),
        "source": (
            f"{config_path}::futures_contract_spec.{spec.name} "
            f"(matched symbol_prefix {spec.symbol_prefix!r})"
        ),
    }
    if int(spec.multiplier_krw_per_point) != smallest:
        raise RealOrderAbort(
            ABORT_NOT_SMALLEST_CONTRACT,
            f"--symbol {symbol} resolves to {spec.name} (multiplier "
            f"{spec.multiplier_krw_per_point}), which is not the smallest "
            f"registered contract (multiplier {smallest}). A real-money probe "
            f"takes the smallest available contract size. Registered: "
            f"{multipliers}.",
        )
    tick = Tick(size=Decimal(str(spec.tick_size_points)), source=str(record["source"]))
    if tick.size <= 0:
        raise RealOrderAbort(
            ABORT_INSTRUMENT_UNRESOLVED,
            f"tick_size_points for {spec.name} is {tick.size}; a non-positive "
            "tick cannot be snapped to.",
        )
    return spec, tick, record


@dataclass(frozen=True)
class RestingPlan:
    """One tick-valid, band-valid, cap-valid resting order, with its evidence."""

    symbol: str
    side: str
    quantity: int
    price: TickPrice
    touch: float
    band_low: Decimal
    band_high: Decimal
    min_distance_pct: float
    multiplier_krw_per_point: int
    notional_krw: Decimal

    def describe(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "quantity": self.quantity,
            "touch": self.touch,
            "resting_price": self.price.wire,
            "distance_pct_from_touch": round(
                (self.touch - self.price.value) / self.touch * 100.0, 4
            ),
            "min_distance_pct_required": self.min_distance_pct,
            "daily_band": [str(self.band_low), str(self.band_high)],
            "tick": self.price.describe(),
            "multiplier_krw_per_point": self.multiplier_krw_per_point,
            "notional_krw": str(self.notional_krw),
            "notional_arithmetic": (
                "max(touch, resting_price) x multiplier_krw_per_point x quantity "
                "— the touch is used when it is the greater of the two so the "
                "recorded exposure is never understated by the resting discount."
            ),
        }


def notional_krw(
    *, touch: float, price: TickPrice, multiplier: int, quantity: int
) -> Decimal:
    """Conservative KRW exposure of one order: the greater price leg is used."""
    reference = max(Decimal(str(touch)), Decimal(price.wire))
    return reference * Decimal(int(multiplier)) * Decimal(int(quantity))


def plan_resting_order(
    *,
    symbol: str,
    touch: float,
    band_low: Decimal | None,
    band_high: Decimal | None,
    tick: Tick,
    multiplier: int,
    quantity: int,
    offset_pct: float,
    min_distance_pct: float,
) -> RestingPlan:
    """Compute a resting BUY limit and assert every property before it can be sent."""
    side = "BUY"
    if touch <= 0:
        raise RealOrderAbort(
            ABORT_TOUCH_UNREADABLE,
            f"touch price for {symbol} is {touch!r}; a resting price cannot be "
            "derived from it.",
        )
    if band_low is None or band_high is None or band_low <= 0 or band_high <= band_low:
        raise RealOrderAbort(
            ABORT_PRICE_BAND_UNREADABLE,
            f"the daily price band for {symbol} is unreadable "
            f"(futs_llam={band_low!r}, futs_mxpr={band_high!r}). Report this "
            "rather than lowering the guard: a limit outside the band is "
            "rejected and the order is spent without a measurement.",
        )

    raw = touch * (1.0 - float(offset_pct) / 100.0)
    if raw <= 0:
        raise RealOrderAbort(
            ABORT_PRICE_TOO_CLOSE,
            f"computed resting price {raw!r} is non-positive; check "
            f"--price-offset-pct={offset_pct}.",
        )
    try:
        price = snap_to_tick(raw, tick, side=side, marketable=False)
    except ProbeError as exc:
        raise RealOrderAbort(ABORT_PRICE_OFF_TICK, str(exc)) from exc

    assert_resting_plan_price(
        price=price,
        touch=touch,
        tick=tick,
        band_low=band_low,
        band_high=band_high,
        min_distance_pct=min_distance_pct,
    )
    return RestingPlan(
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
        touch=touch,
        band_low=band_low,
        band_high=band_high,
        min_distance_pct=float(min_distance_pct),
        multiplier_krw_per_point=int(multiplier),
        notional_krw=notional_krw(
            touch=touch, price=price, multiplier=multiplier, quantity=quantity
        ),
    )


def assert_resting_plan_price(
    *,
    price: TickPrice,
    touch: float,
    tick: Tick,
    band_low: Decimal,
    band_high: Decimal,
    min_distance_pct: float,
) -> None:
    """The three price assertions, factored out so the send path can re-take them."""
    exact = Decimal(price.wire)
    if exact % tick.size != 0:
        raise RealOrderAbort(
            ABORT_PRICE_OFF_TICK,
            f"resting price {price.wire} is not a multiple of tick {tick.size} "
            f"({tick.source}); refusing to send it.",
        )
    floor_price = Decimal(str(touch)) * (
        Decimal(1) - Decimal(str(min_distance_pct)) / Decimal(100)
    )
    if exact > floor_price:
        raise RealOrderAbort(
            ABORT_PRICE_TOO_CLOSE,
            f"resting BUY {price.wire} is closer to the touch {touch} than the "
            f"required {min_distance_pct}% (floor {floor_price}). A resting "
            "probe depends on the order NOT filling; refusing to send it.",
        )
    if not (band_low <= exact <= band_high):
        raise RealOrderAbort(
            ABORT_PRICE_OUTSIDE_BAND,
            f"resting price {price.wire} is outside the broker-reported daily "
            f"band [{band_low}, {band_high}]; the order would be rejected.",
        )


class PreflightClient:
    """Stage 1's transport. GET-only, allowlisted, paced. No order path exists."""

    def __init__(self, creds: Any, auth_manager: Any, *, pace_s: float) -> None:
        import requests

        self.creds = creds
        self.auth = auth_manager
        self.session = requests.Session()
        self.pacer = _CallPacer(pace_s)

    def close(self) -> None:
        self.session.close()

    def get(
        self, path: str, tr_id: str, params: dict[str, Any]
    ) -> tuple[int, dict[str, Any], str]:
        url = f"{REAL_BASE_URL}{path}"
        assert_real_host(url)
        assert_read_only_call("GET", url, tr_id, PREFLIGHT_ALLOWLIST)
        headers = dict(self.auth.get_auth_headers())
        headers["tr_id"] = tr_id
        headers["custtype"] = "P"
        self.pacer.wait()
        status, parsed, _ms, text = http_json(
            self.session, "GET", url, headers=headers, params=params, timeout=20.0
        )
        return status, parsed, text


def _preflight_setup(
    spec: ProbeSpec, args: argparse.Namespace
) -> tuple[ProbeRun, PreflightClient | None, Any]:
    run = ProbeRun(
        probe_id=spec.probe_id,
        title=spec.title,
        mode="live" if args.confirm else "dry-run",
        environment=spec.environment,
        args=vars(args),
    )
    assert_no_live_futures_config()
    warn_shared_token_cache()
    creds = resolve_credentials("futures", is_real=True)
    require_account(creds)
    run.credentials = creds.describe()
    run.observe(
        read_only_attestation=(
            "Stage 1 can issue GET requests only, against "
            "tools/broker_probes/probes_real_order.py::PREFLIGHT_ALLOWLIST. It "
            "never constructs an order body: this module holds no order-body "
            "builder and no order path."
        ),
        allowlist=[{"tr_id": e.tr_id, "path": e.path} for e in PREFLIGHT_ALLOWLIST],
    )
    if not args.confirm:
        dry_run_banner(spec)
        return run, None, creds
    from shared.kis.auth import KISAuthManager

    cfg = build_auth_config(creds, probe_token_cache_dir(args.token_cache_dir))
    client = PreflightClient(
        creds,
        KISAuthManager(cfg, use_singleton=False),
        pace_s=probes_order.pace_interval_s(args),
    )
    return run, client, creds


def _preflight_market_and_instrument(
    run: ProbeRun, args: argparse.Namespace
) -> tuple[int, Tick]:
    session = assert_market_open(
        datetime.now(KST), min_remaining_s=float(args.min_session_remaining_s)
    )
    run.measure("market_session", session)
    contract, tick, contract_record = resolve_smallest_contract(args.symbol)
    run.measure("contract", contract_record)
    run.measure(
        "tick_provenance",
        {
            "tick_size_points": str(tick.size),
            "source": tick.source,
            "why_not_broker_reported": (
                "The futures 시세 TR FHMIF10000000 reports no 호가단위 field — "
                "its documented response has none (official wrapper "
                "chk_inquire_price.py COLUMN_MAPPING, read 2026-07-31). Unlike "
                "the stock path, which snaps to the broker's own aspr_unit, the "
                "futures tick can only come from the contract registry. It is "
                "therefore CORROBORATED against the broker's own quoted values "
                "instead: see tick_corroboration."
            ),
        },
    )
    return int(contract.multiplier_krw_per_point), tick


def probe_real_preflight(args: argparse.Namespace) -> ProbeRun:
    """P-R5-PRE — GET-only preflight for the real-money order probe. ZERO risk."""
    spec = get("P-R5-PRE")
    if not args.symbol:
        raise ProbeError("--symbol is required (e.g. A05609 for the mini contract)")
    run, client, creds = _preflight_setup(spec, args)
    try:
        if client is None:
            run.observe(
                would_send=(
                    f"GET x5: {_DEPOSIT_TR}, {_BALANCE_TR}, {_PRICE_TR}, "
                    f"{_PSBL_ORDER_TR}, futures_inquire_day_real. No POST exists."
                )
            )
            return run
        assert_account_fingerprint(
            str(run.credentials.get("account_fingerprint", "")),
            args.expect_account_fingerprint,
        )
        run.measure(
            "account_identity",
            {
                "account_masked": mask_account(creds.account_no),
                "account_fingerprint": account_fingerprint(creds.account_no),
                "expected_fingerprint": args.expect_account_fingerprint.strip().lower(),
                "matched": True,
                "raw_account_never_recorded": True,
            },
        )
        multiplier, tick = _preflight_market_and_instrument(run, args)
        _preflight_broker_state(run, args, client, tick, multiplier)
        run.measure("preflight_verdict", VERDICT_PREFLIGHT_READY)
        run.measure(
            "stage_2_authorisation",
            "Stage 2 is permanently refused (root CLAUDE.md non-negotiable "
            "rule), so this artifact authorises nothing. It records the "
            "GET-only account state observed at this instant.",
        )
    except RealOrderAbort as abort:
        run.error(str(abort))
        run.measure("preflight_verdict", abort.verdict)
        run.measure(
            "abort_is_a_result",
            "Stage 1 stopped and recorded why. Stage 2 is permanently refused, "
            "so this verdict is terminal and not a state to wait out.",
        )
    finally:
        if client is not None:
            client.close()
        _record_scope(run)
    return run


def _preflight_broker_state(
    run: ProbeRun,
    args: argparse.Namespace,
    client: PreflightClient,
    tick: Tick,
    multiplier: int,
) -> None:
    """The five GET legs, in cheapest-refusal-first order."""
    _status, deposit, _text = client.get(
        _DEPOSIT_PATH,
        _DEPOSIT_TR,
        {"CANO": client.creds.cano, "ACNT_PRDT_CD": client.creds.acnt_prdt_cd},
    )
    run.measure(
        "order_available", assert_order_available(deposit.get("output"), deposit)
    )
    run.measure(
        "trading_tr_reachable",
        {
            "tr_id": _DEPOSIT_TR,
            "rt_cd": deposit.get("rt_cd"),
            "msg_cd": deposit.get("msg_cd"),
            "meaning": (
                "A clean answer on a real TRADING TR is what establishes that "
                "this credential is a REAL trading credential. Quote-TR success "
                "does not: the campaign observed the real domain answering mock "
                "app-keys on FHPPG04600001/FHKST03030200/FHMIF10000000 while "
                "rejecting CTFN6118R with EGW02004."
            ),
        },
    )

    _status, balance, _text = client.get(
        _BALANCE_PATH,
        _BALANCE_TR,
        {
            "CANO": client.creds.cano,
            "ACNT_PRDT_CD": client.creds.acnt_prdt_cd,
            "MGNA_DVSN": "01",
            "EXCC_STAT_CD": "1",
            "CTX_AREA_FK200": "",
            "CTX_AREA_NK200": "",
        },
    )
    run.measure("positions", assert_flat_account(balance))
    _preflight_instrument_state(run, args, client, tick, multiplier)


def _preflight_instrument_state(
    run: ProbeRun,
    args: argparse.Namespace,
    client: PreflightClient,
    tick: Tick,
    multiplier: int,
) -> None:
    """The instrument legs: touch + band + plan, order-available qty, open orders."""
    _status, quote, _text = client.get(
        _PRICE_PATH,
        _PRICE_TR,
        {"FID_COND_MRKT_DIV_CODE": "F", "FID_INPUT_ISCD": args.symbol},
    )
    plan = _plan_from_quote(run, args, quote, tick, multiplier)
    run.measure("resting_plan", plan.describe())
    run.measure(
        "tick_corroboration",
        _corroborate_tick(
            quote.get("output1") or {},
            tick,
            ("futs_prpr", "futs_prdy_clpr", "futs_mxpr", "futs_llam", "futs_sdpr"),
        ),
    )

    _status, psbl, _text = client.get(
        _PSBL_ORDER_PATH,
        _PSBL_ORDER_TR,
        {
            "CANO": client.creds.cano,
            "ACNT_PRDT_CD": client.creds.acnt_prdt_cd,
            "PDNO": args.symbol,
            "SLL_BUY_DVSN_CD": "02",
            "UNIT_PRICE": plan.price.wire,
            "ORD_DVSN_CD": "01",
        },
    )
    psbl_out = psbl.get("output") if isinstance(psbl.get("output"), dict) else {}
    run.measure(
        "order_available_quantity",
        {
            "tr_id": _PSBL_ORDER_TR,
            "rt_cd": psbl.get("rt_cd"),
            "at_price": plan.price.wire,
            "ord_psbl_qty": _int_field(psbl_out, "ord_psbl_qty"),
            "tot_psbl_qty": _int_field(psbl_out, "tot_psbl_qty"),
            "lqd_psbl_qty1": _int_field(psbl_out, "lqd_psbl_qty1"),
            "bass_idx": str(_decimal_field(psbl_out, "bass_idx") or ""),
            "interpretation": (
                "A quantity of 0 here would mean the account cannot send even "
                "one contract at this price. It is recorded rather than made an "
                "abort condition on its own: the funded-ness refusal already "
                "comes from the order-available AMOUNT, and this leg's own "
                "parameters (price, side, order type) could produce a 0 for "
                "reasons that are about the parameters and not the account."
            ),
        },
    )

    inquire_tr = assert_inquire_tr_matches_sot()
    day = datetime.now(KST).date().strftime("%Y%m%d")
    _status, listing, _text = client.get(
        _INQUIRE_PATH,
        inquire_tr,
        {
            "CANO": client.creds.cano,
            "ACNT_PRDT_CD": client.creds.acnt_prdt_cd,
            "STRT_ORD_DT": day,
            "END_ORD_DT": day,
            "SLL_BUY_DVSN_CD": "00",
            "CCLD_NCCS_DVSN": "00",
            "SORT_SQN": "DS",
            "STRT_ODNO": "",
            "PDNO": args.symbol,
            "MKET_ID_CD": "",
            "CTX_AREA_FK200": "",
            "CTX_AREA_NK200": "",
        },
    )
    run.measure(
        "preexisting_open_orders",
        assert_no_preexisting_open_orders(listing, args.symbol),
    )


def _plan_from_quote(
    run: ProbeRun,
    args: argparse.Namespace,
    quote: Any,
    tick: Tick,
    multiplier: int,
) -> RestingPlan:
    """Build the resting plan from a 시세 response, aborting on anything missing."""
    if not _ok(quote):
        raise RealOrderAbort(
            ABORT_TOUCH_UNREADABLE,
            f"{_PRICE_TR} did not answer cleanly ({_reject(quote)}).",
        )
    out = quote.get("output1") if isinstance(quote.get("output1"), dict) else {}
    touch = None
    for key in ("futs_prpr", "futs_prdy_clpr", "futs_sdpr"):
        candidate = _decimal_field(out, key)
        if candidate is not None and candidate > 0:
            touch = float(candidate)
            run.measure("touch_field_used", key)
            break
    if touch is None:
        raise RealOrderAbort(
            ABORT_TOUCH_UNREADABLE,
            f"no positive price in {_PRICE_TR}.output1 "
            "(futs_prpr/futs_prdy_clpr/futs_sdpr all absent or zero).",
        )
    return plan_resting_order(
        symbol=args.symbol,
        touch=touch,
        band_low=_decimal_field(out, "futs_llam"),
        band_high=_decimal_field(out, "futs_mxpr"),
        tick=tick,
        multiplier=int(multiplier),
        quantity=int(args.quantity),
        offset_pct=float(args.price_offset_pct),
        min_distance_pct=float(args.min_touch_distance_pct),
    )


def probe_real_order(args: argparse.Namespace) -> ProbeRun:
    # SAFETY: keeps the P-R5 id from being wired back to a real-account futures order path
    raise SafetyViolation(
        "P-R5 stage 2 is permanently refused: it would submit a real futures order "
        "to the real account, which the non-negotiable rule in the root CLAUDE.md "
        "forbids (never fund the real futures account or emit real futures "
        "orders). No flag, config value or environment variable lifts this. For "
        "order-latency and page-size bounds use the mock probe P-5 and its derived "
        "ceiling; P-R5-PRE remains available as a GET-only read."
    )


def _record_scope(run: ProbeRun) -> None:
    """The scope note every artifact from this module carries."""
    run.measure(
        "scope_and_transfer",
        {
            "environment": ENV_REAL,
            "account_scope": "ONE real futures account, ONE session",
            "does_not_transfer_to_mock": (
                "These values are REAL_PROD observations. They must not be "
                "written into a 모의투자 (MOCK_VTS) declaration, and the mock "
                "campaign's numbers must not be written here. The inheritance "
                "prohibition runs both ways."
            ),
            "approval": (
                "approval_status is UNAPPROVED_CANDIDATE. Sample adequacy is the "
                "Bounds-Approver's judgement, not this probe's."
            ),
        },
    )


def add_real_order_args(parser: argparse.ArgumentParser) -> None:
    """Flags for P-R5-PRE."""
    parser.allow_abbrev = False
    parser.set_defaults(price_offset_pct=DEFAULT_REAL_RESTING_OFFSET_PCT)
    parser.add_argument(
        "--expect-account-fingerprint",
        default="",
        help=(
            "REQUIRED for a P-R5-PRE live GET run. The SHA-256 fingerprint of "
            "the account the preflight is expected to read (12 hex chars, as "
            "printed in any prior artifact's credentials.account_fingerprint). "
            "A mismatch aborts, so a mis-wired credential cannot read an "
            "unintended account."
        ),
    )
    parser.add_argument(
        "--min-touch-distance-pct",
        type=float,
        default=DEFAULT_MIN_TOUCH_DISTANCE_PCT,
        help=(
            "Independent floor on how far the computed resting price must sit "
            f"from the touch (default {DEFAULT_MIN_TOUCH_DISTANCE_PCT}%%). "
            "Deliberately a different number from --price-offset-pct: lowering "
            "the offset does not lower this assertion."
        ),
    )
    parser.add_argument(
        "--min-session-remaining-s",
        type=float,
        default=DEFAULT_MIN_SESSION_REMAINING_S,
        help=(
            "Refuse to start with less than this much session left (default "
            f"{DEFAULT_MIN_SESSION_REMAINING_S:.0f} s). A cancel is not accepted "
            "after the close."
        ),
    )
    parser.add_argument(
        "--pace-s",
        type=float,
        default=DEFAULT_PACE_S,
        help=(
            f"Minimum interval between any two P-R5-PRE GET calls (default "
            f"{DEFAULT_PACE_S}s). Same measured basis as the mock harness "
            "(P-13 bracketed the query class at clean 1.0 rps / throttled "
            "2.0 rps)."
        ),
    )
