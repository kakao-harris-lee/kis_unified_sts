"""Unit tests for P-5's stock arm (``tools/broker_probes``)."""

from __future__ import annotations

import argparse
import time
from typing import Any

import pytest

from tests.support.probe_auth import install_stub_auth
from tools.broker_probes import probes_order
from tools.broker_probes.probes_order import (
    _CLEANUP_CANCELLED,
    _CLEANUP_NOTHING_TO_CANCEL,
    _CLEANUP_STILL_LIVE,
    _FUT_INQUIRE_PATH,
    _P5_STOCK_CANDIDATE_KEY,
    _P5_STOCK_CENSOR_ABSENT,
    _P5_STOCK_CENSOR_FULL_WALK_ONLY,
    _P5_STOCK_CENSOR_TRUNCATED,
    _P5_SURFACE_KEY,
    _STOCK_CANCEL_TR_MOCK,
    _STOCK_DAILY_CCLD_PATH,
    _STOCK_DAILY_CCLD_TR_MOCK,
    probe_p5,
)

_ACCOUNT = "1234567890"
_SYMBOL = "005930"
_FUTURES_SYMBOL = "A01609"

_STOCK_LAST_PRICE = "70200"
_STOCK_ASPR_UNIT = "100"
_FUTURES_LAST_PRICE = "905.20"

_ACCEPT_ODNO = "0000008686"
_ACCEPT_ORGNO = "06010"

_STOCK_BUY_TR_MOCK = "VTTC0802U"


@pytest.fixture
def stock_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Export exactly the env vars ``resolve_credentials`` reads for stock."""
    monkeypatch.setenv("KIS_STOCK_APP_KEY", "test-key")
    monkeypatch.setenv("KIS_STOCK_APP_SECRET", "test-secret")
    monkeypatch.setenv("KIS_STOCK_ACCOUNT_NO", _ACCOUNT)
    monkeypatch.delenv("KIS_TOKEN_CACHE_DIR", raising=False)


@pytest.fixture
def futures_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Export exactly the env vars ``resolve_credentials`` reads for futures."""
    monkeypatch.setenv("KIS_FUTURES_APP_KEY", "test-key")
    monkeypatch.setenv("KIS_FUTURES_APP_SECRET", "test-secret")
    monkeypatch.setenv("KIS_FUTURES_ACCOUNT_NO", _ACCOUNT)
    monkeypatch.delenv("KIS_TOKEN_CACHE_DIR", raising=False)


@pytest.fixture
def unpaced_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralise ``time.sleep`` so the poll cadence costs no wall clock."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)


def _args(**overrides: object) -> argparse.Namespace:
    """P-5 arguments with the clocks wound down and pacing disabled."""
    base: dict[str, object] = {
        "probe_id": "P-5",
        "symbol": _SYMBOL,
        "asset": "stock",
        "confirm": True,
        "quantity": 1,
        "price_offset_pct": 25.0,
        "samples": 1,
        "margin_pct": 50.0,
        "poll_ms": 1.0,
        "gap_ms": 0.0,
        "inter_trial_s": 0.0,
        "settle_seconds": 0.0,
        "visibility_timeout_s": 2.0,
        "balance_timeout_s": 2.0,
        "late_window_s": 0.05,
        "max_pages": 10,
        "allow_fill": False,
        "stock_order_type": "market",
        "pace_s": 0.0,
        "token_cache_dir": None,
        "out_dir": None,
        "note": None,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _ccld_row(odno: str, *, remaining: str = "1", filled: str = "0") -> dict[str, Any]:
    """One 주식일별주문체결조회 row for a resting BUY, per the official mapping."""
    return {
        "ord_dt": "20261204",
        "odno": odno,
        "orgn_odno": "",
        "ord_dvsn_name": "지정가",
        "sll_buy_dvsn_cd": "02",
        "pdno": _SYMBOL,
        "prdt_name": "삼성전자",
        "ord_qty": "1",
        "ord_unpr": "52600",
        "ord_tmd": "101530",
        "tot_ccld_qty": filled,
        "rmn_qty": remaining,
        "cncl_yn": "N",
        "rjct_qty": "0",
    }


def _install_stock_recorder(
    monkeypatch: pytest.MonkeyPatch,
    *,
    visible_after_polls: int = 1,
    pages_per_read: int = 1,
    row_on_page: int = 0,
    ccld_raises_after: int | None = None,
    cancel_ok: bool = True,
    filled_after_cancel: bool = False,
) -> list[dict[str, Any]]:
    """Serve a stock quote, an order accept, 주식일별주문체결조회 reads and a cancel."""
    calls: list[dict[str, Any]] = []
    reads = {"count": 0, "cancels": 0}

    def _ccld_payload(params: dict[str, Any]) -> dict[str, Any]:
        cursor = str(params.get("CTX_AREA_NK100") or "").strip()
        page = int(cursor.rsplit("-", 1)[-1]) + 1 if cursor else 0
        if page == 0:
            reads["count"] += 1
        visible = reads["count"] >= visible_after_polls and page == row_on_page
        settled = filled_after_cancel and reads["cancels"]
        row = (
            _ccld_row(_ACCEPT_ODNO, remaining="0", filled="1")
            if settled
            else _ccld_row(_ACCEPT_ODNO)
        )
        rows = [row] if visible else []
        payload: dict[str, Any] = {"rt_cd": "0", "msg1": "정상처리", "output1": rows}
        if page + 1 < pages_per_read:
            payload["ctx_area_fk100"] = f"fk-{reads['count']}-{page}"
            payload["ctx_area_nk100"] = f"nk-{reads['count']}-{page}"
        return payload

    def _recorder(
        _session: Any,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, dict[str, Any], float, str]:
        calls.append(
            {
                "url": url,
                "method": method,
                "body": json_body or {},
                "params": params or {},
                "tr_id": headers.get("tr_id", ""),
            }
        )
        if "quotations/inquire-price" in url:
            payload: dict[str, Any] = {
                "rt_cd": "0",
                "output": {
                    "stck_prpr": _STOCK_LAST_PRICE,
                    "aspr_unit": _STOCK_ASPR_UNIT,
                },
            }
        elif "trading/inquire-daily-ccld" in url:
            if ccld_raises_after is not None and reads["count"] >= ccld_raises_after:
                raise RuntimeError("inquiry blew up mid-trial")
            payload = _ccld_payload(params or {})
        elif "trading/order-rvsecncl" in url:
            reads["cancels"] += 1
            payload = (
                {"rt_cd": "0", "output": {"ODNO": "0000008687"}}
                if cancel_ok
                else {"rt_cd": "1", "msg1": "취소할 수량이 없습니다", "output": {}}
            )
        elif "trading/order-cash" in url:
            payload = {
                "rt_cd": "0",
                "output": {
                    "ODNO": _ACCEPT_ODNO,
                    "KRX_FWDG_ORD_ORGNO": _ACCEPT_ORGNO,
                },
            }
        else:  # pragma: no cover - an unexpected path is a test bug, not a pass
            raise AssertionError(f"unexpected probe URL: {url}")
        return 200, payload, 1.0, "{}"

    monkeypatch.setattr(probes_order, "http_json", _recorder)
    install_stub_auth(monkeypatch)
    return calls


def _install_futures_recorder(
    monkeypatch: pytest.MonkeyPatch,
) -> list[dict[str, Any]]:
    """The futures arm's surfaces: a quote, an accept, inquire-ccnl rows, a cancel."""
    calls: list[dict[str, Any]] = []

    def _recorder(
        _session: Any,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, dict[str, Any], float, str]:
        calls.append(
            {
                "url": url,
                "method": method,
                "body": json_body or {},
                "params": params or {},
                "tr_id": headers.get("tr_id", ""),
            }
        )
        if "quotations/inquire-price" in url:
            payload: dict[str, Any] = {
                "rt_cd": "0",
                "output1": {"futs_prpr": _FUTURES_LAST_PRICE},
            }
        elif "trading/inquire-ccnl" in url:
            payload = {
                "rt_cd": "0",
                "output1": [
                    {
                        "odno": _ACCEPT_ODNO.lstrip("0").rjust(11),
                        "pdno": _FUTURES_SYMBOL,
                        "ord_qty": "1",
                        "qty": "1",
                    }
                ],
            }
        elif "trading/order-rvsecncl" in url:
            payload = {"rt_cd": "0", "output": {"ODNO": "0000008687"}}
        elif url.endswith("trading/order"):
            payload = {"rt_cd": "0", "output": {"ODNO": _ACCEPT_ODNO}}
        else:  # pragma: no cover - an unexpected path is a test bug, not a pass
            raise AssertionError(f"unexpected probe URL: {url}")
        return 200, payload, 1.0, "{}"

    monkeypatch.setattr(probes_order, "http_json", _recorder)
    install_stub_auth(monkeypatch)
    return calls


def _kinds(calls: list[dict[str, Any]]) -> list[str]:
    """The call sequence as short kind names, for ordering assertions."""
    kinds = []
    for call in calls:
        url = call["url"]
        if "quotations/inquire-price" in url:
            kinds.append("quote")
        elif "trading/inquire-daily-ccld" in url:
            kinds.append("ccld")
        elif "trading/inquire-ccnl" in url:
            kinds.append("inquire-ccnl")
        elif "trading/order-rvsecncl" in url:
            kinds.append("cancel")
        elif "trading/order-cash" in url:
            kinds.append("submit-stock")
        elif url.endswith("trading/order"):
            kinds.append("submit-futures")
        else:  # pragma: no cover - see the recorders
            kinds.append("other")
    return kinds


def _of_kind(calls: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [c for c, k in zip(calls, _kinds(calls), strict=True) if k == kind]


def test_the_stock_arm_submits_to_the_stock_path_and_polls_the_daily_ccld(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """The arm must measure the surface the stock tenants actually read."""
    calls = _install_stock_recorder(monkeypatch)

    run = probe_p5(_args())

    submits = _of_kind(calls, "submit-stock")
    assert len(submits) == 1
    assert submits[0]["tr_id"] == _STOCK_BUY_TR_MOCK
    assert submits[0]["body"]["PDNO"] == _SYMBOL
    assert submits[0]["body"]["ORD_DVSN"] == "00"
    assert submits[0]["body"]["ORD_QTY"] == "1"
    inquiries = _of_kind(calls, "ccld")
    assert inquiries
    assert {c["tr_id"] for c in inquiries} == {_STOCK_DAILY_CCLD_TR_MOCK}
    assert all(_STOCK_DAILY_CCLD_PATH in c["url"] for c in inquiries)
    assert run.measurements[_P5_SURFACE_KEY]["inquiry_tr_id"] == (
        _STOCK_DAILY_CCLD_TR_MOCK
    )


def test_the_stock_arm_never_touches_a_futures_path_or_tr(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """One stray futures call would make the measurement unattributable."""
    calls = _install_stock_recorder(monkeypatch)

    probe_p5(_args())

    assert not [c for c in calls if "domestic-futureoption" in c["url"]]
    assert _FUT_INQUIRE_PATH not in {c["url"] for c in calls}
    assert all(
        c["tr_id"].startswith("VTT") or c["tr_id"].startswith("FHK") for c in calls
    )


def test_a_row_that_appears_on_the_third_poll_yields_one_sample(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """The sample this probe exists to take is taken, not censored."""
    _install_stock_recorder(monkeypatch, visible_after_polls=3)

    run = probe_p5(_args())

    candidate = run.measurements[_P5_STOCK_CANDIDATE_KEY]
    assert candidate["n"] == 1
    assert candidate["max_ms"] > 0
    assert run.measurements["censored_trials"] == 0
    assert run.errors == []
    polls = [o["polls"] for o in run.observations if "polls" in o]
    assert polls == [3]


def test_a_row_that_never_appears_is_censored_and_counted(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """A censored trial is recorded, never dropped — it bounds the maximum."""
    _install_stock_recorder(monkeypatch, visible_after_polls=10**9)

    run = probe_p5(_args(visibility_timeout_s=0.05))

    assert run.measurements[_P5_STOCK_CANDIDATE_KEY]["n"] == 0
    assert run.measurements["censored_trials"] == 1
    censored = [o for o in run.observations if o.get("censored")]
    assert len(censored) == 1
    assert censored[0]["censor_reason"] == _P5_STOCK_CENSOR_ABSENT
    assert "never appeared" in run.errors[0]


def test_a_truncated_read_is_not_recorded_as_an_absent_row(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """An unseen row on a walk that hit the page budget is not «not visible»."""
    _install_stock_recorder(monkeypatch, visible_after_polls=10**9, pages_per_read=5)

    run = probe_p5(_args(visibility_timeout_s=0.05, max_pages=2))

    censored = [o for o in run.observations if o.get("censored")]
    assert censored[0]["censor_reason"] == _P5_STOCK_CENSOR_TRUNCATED
    assert censored[0]["final_walk"]["complete"] is False
    assert run.measurements["censored_trials"] == 1


def test_a_row_only_the_full_walk_finds_is_censored_not_timed(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """Page 1 missed it, so when it became visible is unknown — no sample."""
    calls = _install_stock_recorder(monkeypatch, pages_per_read=2, row_on_page=1)

    run = probe_p5(_args(visibility_timeout_s=0.05, max_pages=5))

    censored = [o for o in run.observations if o.get("censored")]
    assert censored[0]["censor_reason"] == _P5_STOCK_CENSOR_FULL_WALK_ONLY
    assert run.measurements[_P5_STOCK_CANDIDATE_KEY]["n"] == 0
    assert _of_kind(calls, "cancel")


def test_every_placed_order_is_cancelled_with_the_accept_responses_fields(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """A resting probe order left on the book is an incident, not a measurement."""
    calls = _install_stock_recorder(monkeypatch, visible_after_polls=1)

    run = probe_p5(_args(samples=2))

    cancels = _of_kind(calls, "cancel")
    assert len(cancels) == 2
    assert {c["tr_id"] for c in cancels} == {_STOCK_CANCEL_TR_MOCK}
    for cancel in cancels:
        assert cancel["body"]["ORGN_ODNO"] == _ACCEPT_ODNO
        assert cancel["body"]["KRX_FWDG_ORD_ORGNO"] == _ACCEPT_ORGNO
        assert cancel["body"]["RVSE_CNCL_DVSN_CD"] == "02"
    dispositions = [o["disposition"] for o in run.observations if "cleanup_cancel" in o]
    assert dispositions == [_CLEANUP_CANCELLED, _CLEANUP_CANCELLED]


def test_an_exception_mid_trial_still_cancels_the_resting_order(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """``finally`` cleanup is the only thing between a crash and a live order."""
    calls = _install_stock_recorder(
        monkeypatch, visible_after_polls=10**9, ccld_raises_after=1
    )

    with pytest.raises(RuntimeError, match="blew up mid-trial"):
        probe_p5(_args())

    cancels = _of_kind(calls, "cancel")
    assert len(cancels) == 1
    assert cancels[0]["body"]["ORGN_ODNO"] == _ACCEPT_ODNO


def test_a_rejected_cancel_on_a_still_working_row_stays_loud(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """A probe order left on a shared mock account's book is an incident."""
    _install_stock_recorder(monkeypatch, cancel_ok=False)

    run = probe_p5(_args())

    dispositions = [o["disposition"] for o in run.observations if "cleanup_cancel" in o]
    assert dispositions[-1] == _CLEANUP_STILL_LIVE
    assert any("may still be resting" in e for e in run.errors)
    liveness = [o for o in run.observations if "liveness_evidence" in o][-1]
    assert liveness["liveness_evidence"]["complete"] is True


def test_a_vanished_resting_order_reports_the_possible_fill(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """«Nothing to cancel» on a non-marketable order may mean shares are held."""
    _install_stock_recorder(monkeypatch, cancel_ok=False, filled_after_cancel=True)

    run = probe_p5(_args())

    dispositions = [o["disposition"] for o in run.observations if "cleanup_cancel" in o]
    assert dispositions == [_CLEANUP_NOTHING_TO_CANCEL]
    assert any("may have FILLED" in e for e in run.errors)
    assert "cleanup_dispositions" not in run.measurements


def test_the_stock_arm_does_not_write_the_futures_bound_candidate(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """A stock number under the futures key would be read as a futures result."""
    _install_stock_recorder(monkeypatch)

    run = probe_p5(_args())

    assert "B_broker_query_consistency_candidate" not in run.measurements
    surface = run.measurements[_P5_SURFACE_KEY]
    assert surface["asset"] == "stock"
    assert surface["inquiry_path"] == _STOCK_DAILY_CCLD_PATH
    assert surface["order_tr_id"] == _STOCK_BUY_TR_MOCK


def test_the_stock_arm_sends_nothing_without_confirm(
    monkeypatch: pytest.MonkeyPatch, stock_env: None
) -> None:
    """Dry-run opens no socket: the tenants share this account."""

    def _refuse(*_a: object, **_k: object) -> None:  # pragma: no cover - must not run
        raise AssertionError("dry-run must not reach the transport")

    monkeypatch.setattr(probes_order, "http_json", _refuse)
    install_stub_auth(monkeypatch)

    run = probe_p5(_args(confirm=False))

    assert run.mode == "dry-run"
    assert run.measurements == {}
    assert "inquire-daily-ccld" in run.observations[0]["would_send"]


def test_the_futures_arm_request_sequence_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, futures_env: None, unpaced_clock: None
) -> None:
    """The default arm must send and record exactly what it sent before."""
    calls = _install_futures_recorder(monkeypatch)

    run = probe_p5(
        _args(asset="futures", symbol=_FUTURES_SYMBOL, price_offset_pct=10.0)
    )

    assert _kinds(calls) == ["quote", "submit-futures", "inquire-ccnl", "cancel"]
    assert run.measurements["B_broker_query_consistency_candidate"]["n"] == 1
    assert (
        run.measurements["B_broker_query_consistency_candidate"]["label"]
        == "accept_to_visible_ms"
    )
    assert _P5_STOCK_CANDIDATE_KEY not in run.measurements
    assert _P5_SURFACE_KEY not in run.measurements
    assert run.observations[0].keys() != {"would_send"}


def test_the_futures_dry_run_text_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, futures_env: None
) -> None:
    """The futures record is pinned verbatim, dry-run included."""

    def _refuse(*_a: object, **_k: object) -> None:  # pragma: no cover - must not run
        raise AssertionError("dry-run must not reach the transport")

    monkeypatch.setattr(probes_order, "http_json", _refuse)
    install_stub_auth(monkeypatch)

    run = probe_p5(_args(asset="futures", symbol=_FUTURES_SYMBOL, confirm=False))

    assert run.observations == [
        {"would_send": ("1 resting orders, polling inquire-ccnl every 1.0ms")}
    ]
