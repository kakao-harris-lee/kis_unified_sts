"""Unit tests for P-5's stock arm (``tools/broker_probes``)."""

from __future__ import annotations

import argparse
import time
from decimal import Decimal
from typing import Any

import pytest

from tests.support.probe_auth import install_stub_auth
from tools.broker_probes import probes_order
from tools.broker_probes.common import ProbeError, ProbeRun, SafetyViolation
from tools.broker_probes.probes_order import (
    _CCLD_WALK_COMPLETE,
    _CCLD_WALK_INCOMPLETE,
    _CLEANUP_CANCELLED,
    _CLEANUP_NOT_SENDABLE,
    _CLEANUP_NOTHING_TO_CANCEL,
    _CLEANUP_STILL_LIVE,
    _FUT_INQUIRE_PATH,
    _P5_STOCK_CANDIDATE_KEY,
    _P5_STOCK_CENSOR_ABSENT,
    _P5_STOCK_CENSOR_FULL_WALK_ONLY,
    _P5_STOCK_CENSOR_TRUNCATED,
    _P5_STOCK_CONFIG_REL,
    _P5_SURFACE_KEY,
    _STOCK_CANCEL_TR_MOCK,
    _STOCK_DAILY_CCLD_PATH,
    _STOCK_DAILY_CCLD_TR_MOCK,
    load_min_price_offset_pct,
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

_END_OF_SET = "D"
_MORE_FOLLOWS = "M"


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
    ccld_tr_cont: str | None = None,
    ccld_rt_cd: str = "0",
    cancel_ok: bool = True,
    filled_after_cancel: bool = False,
    accept_orgno: str = _ACCEPT_ORGNO,
    accept_odno: str = _ACCEPT_ODNO,
    accept_rt_cd: str = "0",
    quote_exc: BaseException | None = None,
    submit_exc: BaseException | None = None,
    cancel_exc: BaseException | None = None,
    cancel_exc_on: int | None = None,
    ccld_exc: BaseException | None = None,
) -> list[dict[str, Any]]:
    """Serve a stock quote, order accepts, 주식일별주문체결조회 pages and cancels.

    The inquiry answers through ``http_json_with_headers``, because the walk's
    end-of-set rule is the broker's ``tr_cont`` RESPONSE header.
    """
    calls: list[dict[str, Any]] = []
    reads = {"newest_page": 0, "cancels": 0}

    def _page_index(params: dict[str, Any]) -> int:
        cursor = str(params.get("CTX_AREA_NK100") or "").strip()
        return int(cursor.rsplit("-", 1)[-1]) + 1 if cursor else 0

    def _ccld_payload(params: dict[str, Any]) -> tuple[dict[str, Any], str]:
        page = _page_index(params)
        if page == 0:
            reads["newest_page"] += 1
        visible = reads["newest_page"] >= visible_after_polls and page == row_on_page
        settled = filled_after_cancel and reads["cancels"]
        row = (
            _ccld_row(accept_odno, remaining="0", filled="1")
            if settled
            else _ccld_row(accept_odno)
        )
        payload: dict[str, Any] = {
            "rt_cd": ccld_rt_cd,
            "msg1": "정상처리",
            "output1": [row] if visible else [],
        }
        last_page = page + 1 >= pages_per_read
        if not last_page:
            payload["ctx_area_fk100"] = f"fk-{reads['newest_page']}-{page}"
            payload["ctx_area_nk100"] = f"nk-{reads['newest_page']}-{page}"
        header = _END_OF_SET if last_page else _MORE_FOLLOWS
        return payload, (ccld_tr_cont if ccld_tr_cont is not None else header)

    def _with_headers(
        _session: Any,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, dict[str, Any], float, str, dict[str, str]]:
        calls.append(
            {
                "url": url,
                "method": method,
                "body": json_body or {},
                "params": params or {},
                "tr_id": headers.get("tr_id", ""),
                "tr_cont_sent": headers.get("tr_cont", ""),
            }
        )
        if "trading/inquire-daily-ccld" not in url:  # pragma: no cover - test bug
            raise AssertionError(f"unexpected header-reading URL: {url}")
        if ccld_raises_after is not None and reads["newest_page"] >= ccld_raises_after:
            raise ccld_exc or RuntimeError("inquiry blew up mid-trial")
        payload, tr_cont = _ccld_payload(params or {})
        return 200, payload, 1.0, "{}", ({"tr_cont": tr_cont} if tr_cont else {})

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
                "tr_cont_sent": headers.get("tr_cont", ""),
            }
        )
        if "quotations/inquire-price" in url:
            if quote_exc is not None:
                raise quote_exc
            payload: dict[str, Any] = {
                "rt_cd": "0",
                "output": {
                    "stck_prpr": _STOCK_LAST_PRICE,
                    "aspr_unit": _STOCK_ASPR_UNIT,
                },
            }
        elif "trading/order-rvsecncl" in url:
            reads["cancels"] += 1
            if cancel_exc is not None and reads["cancels"] == cancel_exc_on:
                raise cancel_exc
            payload = (
                {"rt_cd": "0", "output": {"ODNO": "0000008687"}}
                if cancel_ok
                else {"rt_cd": "1", "msg1": "취소할 수량이 없습니다", "output": {}}
            )
        elif "trading/order-cash" in url:
            if submit_exc is not None:
                raise submit_exc
            output = {"ODNO": accept_odno, "KRX_FWDG_ORD_ORGNO": accept_orgno}
            payload = {"rt_cd": accept_rt_cd, "msg1": "정상처리", "output": output}
        else:  # pragma: no cover - an unexpected path is a test bug, not a pass
            raise AssertionError(f"unexpected probe URL: {url}")
        return 200, payload, 1.0, "{}"

    monkeypatch.setattr(probes_order, "http_json", _recorder)
    monkeypatch.setattr(probes_order, "http_json_with_headers", _with_headers)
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


def _refuse_all_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any socket at all is a failure for the refusal tests."""

    def _refuse(*_a: object, **_k: object) -> None:  # pragma: no cover - must not run
        raise AssertionError("nothing may be sent")

    monkeypatch.setattr(probes_order, "http_json", _refuse)
    monkeypatch.setattr(probes_order, "http_json_with_headers", _refuse)
    install_stub_auth(monkeypatch)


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


def _censored(run: Any) -> list[dict[str, Any]]:
    return [o for o in run.observations if o.get("censored")]


def _dispositions(run: Any) -> list[str]:
    return [o["disposition"] for o in run.observations if "cleanup_cancel" in o]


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


def test_the_inquiry_query_is_the_ops_tools_own_param_table(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """One copy of the tenants' query — not a second one that can drift."""
    calls = _install_stock_recorder(monkeypatch)

    probe_p5(_args())

    sent = _of_kind(calls, "ccld")[0]["params"]
    assert probes_order.ccld.ORDER_PARAMS.items() <= sent.items()
    assert sent["PDNO"] == _SYMBOL
    assert sent["INQR_STRT_DT"] == sent["INQR_END_DT"]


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
    assert candidate["censored_trials"] == 0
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

    candidate = run.measurements[_P5_STOCK_CANDIDATE_KEY]
    assert candidate["n"] == 0
    assert candidate["censored_trials"] == 1
    assert "LOWER bound" in candidate["censoring_note"]
    assert run.measurements["censored_trials"] == 1
    assert len(_censored(run)) == 1
    assert _censored(run)[0]["censor_reason"] == _P5_STOCK_CENSOR_ABSENT
    assert _censored(run)[0]["final_walk"]["outcome"] == _CCLD_WALK_COMPLETE
    assert "never appeared" in run.errors[0]


def test_an_incomplete_read_is_not_recorded_as_an_absent_row(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """An unseen row on a walk that hit our page cap is not «not visible»."""
    _install_stock_recorder(monkeypatch, visible_after_polls=10**9, pages_per_read=5)

    run = probe_p5(_args(visibility_timeout_s=0.05, max_pages=2))

    walk = _censored(run)[0]["final_walk"]
    assert _censored(run)[0]["censor_reason"] == _P5_STOCK_CENSOR_TRUNCATED
    assert walk["complete"] is False
    assert walk["outcome"] == _CCLD_WALK_INCOMPLETE
    assert "page cap" in walk["not_readable_because"]
    assert run.measurements["censored_trials"] == 1


def test_a_page_without_a_tr_cont_header_never_establishes_absence(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """Without the header, «the broker ended the set» cannot be told from «more»."""
    _install_stock_recorder(monkeypatch, visible_after_polls=10**9, ccld_tr_cont="")

    run = probe_p5(_args(visibility_timeout_s=0.05))

    walk = _censored(run)[0]["final_walk"]
    assert _censored(run)[0]["censor_reason"] == _P5_STOCK_CENSOR_TRUNCATED
    assert walk["complete"] is False
    assert "tr_cont" in walk["not_readable_because"]


def test_the_walk_asks_for_continuations_the_way_the_ops_tools_do(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """``tr_cont='N'`` on every continuation, and the response header ends the set."""
    calls = _install_stock_recorder(
        monkeypatch, visible_after_polls=10**9, pages_per_read=3
    )

    run = probe_p5(_args(visibility_timeout_s=0.05, max_pages=5))

    walk_requests = _of_kind(calls, "ccld")[-3:]
    assert [c["tr_cont_sent"] for c in walk_requests] == [
        "",
        probes_order.ccld.TR_CONT_REQUEST_NEXT,
        probes_order.ccld.TR_CONT_REQUEST_NEXT,
    ]
    walk = _censored(run)[0]["final_walk"]
    assert walk["complete"] is True
    assert walk["pages_requested"] == 3


def test_the_set_ends_on_the_header_even_when_a_continuation_key_is_present(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """A page can carry ctx keys and still be the last — only the header decides."""
    calls = _install_stock_recorder(
        monkeypatch,
        visible_after_polls=10**9,
        pages_per_read=2,
        ccld_tr_cont=_END_OF_SET,
    )

    run = probe_p5(_args(visibility_timeout_s=0.05, max_pages=5))

    walk = _censored(run)[0]["final_walk"]
    assert walk["complete"] is True
    assert walk["pages_requested"] == 1
    assert _of_kind(calls, "ccld")[-1]["params"]["CTX_AREA_NK100"] == ""


@pytest.mark.parametrize(("pages_per_read", "more_pending"), [(1, False), (4, True)])
def test_the_poll_records_the_brokers_own_more_pending_answer(
    monkeypatch: pytest.MonkeyPatch,
    stock_env: None,
    unpaced_clock: None,
    pages_per_read: int,
    more_pending: bool,
) -> None:
    """«page 1 was the whole set» must be the broker's statement, not ours."""
    _install_stock_recorder(
        monkeypatch, visible_after_polls=3, pages_per_read=pages_per_read
    )

    run = probe_p5(_args(max_pages=6))

    sample = [o for o in run.observations if "page_reads" in o][0]
    reads = sample["page_reads"]
    assert [r["poll"] for r in reads] == [1, 2]
    assert [r["more_pending"] for r in reads] == [more_pending, more_pending]
    assert all(r["answered"] is True for r in reads)


def test_a_row_only_the_full_walk_finds_is_censored_not_timed(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """The polled page missed it, so when it became visible is unknown — no sample."""
    calls = _install_stock_recorder(monkeypatch, pages_per_read=2, row_on_page=1)

    run = probe_p5(_args(visibility_timeout_s=0.05, max_pages=5))

    assert _censored(run)[0]["censor_reason"] == _P5_STOCK_CENSOR_FULL_WALK_ONLY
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
    assert _dispositions(run) == [_CLEANUP_CANCELLED, _CLEANUP_CANCELLED]
    assert "series_stopped" not in run.measurements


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


def test_an_uncleared_cancel_stops_the_series_before_the_next_order(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """Otherwise --samples 100 piles 100 uncancellable orders on a shared account."""
    calls = _install_stock_recorder(monkeypatch, cancel_ok=False)

    run = probe_p5(_args(samples=3))

    assert len(_of_kind(calls, "submit-stock")) == 1
    stopped = run.measurements["series_stopped"]
    assert stopped["trial"] == 0
    assert stopped["trials_requested"] == 3
    assert stopped["trials_attempted"] == 1
    assert stopped["cancel_disposition"] == _CLEANUP_STILL_LIVE
    assert any("may still be resting" in e for e in run.errors)


def test_an_accept_without_the_exchange_code_stops_the_series_loudly(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """No KRX_FWDG_ORD_ORGNO means this harness cannot cancel its own order at all."""
    calls = _install_stock_recorder(monkeypatch, accept_orgno="")

    run = probe_p5(_args(samples=4))

    assert len(_of_kind(calls, "submit-stock")) == 1
    assert _of_kind(calls, "cancel") == []
    assert _dispositions(run) == [_CLEANUP_NOT_SENDABLE, _CLEANUP_NOT_SENDABLE]
    assert run.measurements["series_stopped"]["cancel_disposition"] == (
        _CLEANUP_NOT_SENDABLE
    )
    assert any("cannot" in e and "cancel" in e for e in run.errors)


def test_a_rejected_cancel_on_a_still_working_row_stays_loud(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """A probe order left on a shared mock account's book is an incident."""
    _install_stock_recorder(monkeypatch, cancel_ok=False)

    run = probe_p5(_args())

    assert _dispositions(run)[-1] == _CLEANUP_STILL_LIVE
    assert any("may still be resting" in e for e in run.errors)
    liveness = [o for o in run.observations if "liveness_evidence" in o][-1]
    assert liveness["liveness_evidence"]["complete"] is True


def test_a_vanished_resting_order_reports_the_possible_fill(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """«Nothing to cancel» on a non-marketable order may mean shares are held."""
    _install_stock_recorder(monkeypatch, cancel_ok=False, filled_after_cancel=True)

    run = probe_p5(_args(samples=2))

    assert _dispositions(run) == [_CLEANUP_NOTHING_TO_CANCEL]
    assert any("may have FILLED" in e for e in run.errors)
    assert run.measurements["series_stopped"]["cancel_disposition"] == (
        _CLEANUP_NOTHING_TO_CANCEL
    )
    assert "cleanup_dispositions" not in run.measurements


def test_a_submit_that_got_no_answer_says_an_order_may_be_resting(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """An unanswered POST is not a non-send; its ODNO is unknown and uncancellable."""
    _install_stock_recorder(
        monkeypatch, submit_exc=ProbeError("the order POST got no answer")
    )

    run = probe_p5(_args(samples=2))

    assert any("may be RESTING" in e for e in run.errors)
    assert any("by hand" in e for e in run.errors)
    assert run.measurements[_P5_STOCK_CANDIDATE_KEY]["n"] == 0


def test_rt_cd_zero_without_an_odno_is_not_called_a_rejection(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """A positive answer with no order number may be a LIVE order we cannot name."""
    _install_stock_recorder(monkeypatch, accept_odno="")

    run = probe_p5(_args())

    assert any("may be LIVE" in e for e in run.errors)
    assert not any("rejected" in e for e in run.errors)


def test_a_rejected_submit_is_still_called_a_rejection(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """The ordinary refusal must not be reworded into an unknown-state warning."""
    _install_stock_recorder(monkeypatch, accept_rt_cd="1", accept_odno="")

    run = probe_p5(_args())

    assert any("rejected" in e for e in run.errors)
    assert not any("may be LIVE" in e for e in run.errors)


@pytest.mark.parametrize("offset", [0.0, -5.0, 4.9])
def test_an_offset_that_would_not_rest_is_refused_before_anything_is_sent(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, offset: float
) -> None:
    """At or above the touch the order FILLS — that buys shares, it measures nothing."""
    _refuse_all_transport(monkeypatch)

    with pytest.raises(ProbeError, match="floor"):
        probe_p5(_args(price_offset_pct=offset))


def _spy_close(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every ``client.close()``; a probe that raises must still close."""
    closed: list[str] = []
    original = probes_order.MockTradingClient.close

    def close(self: Any) -> None:
        closed.append("closed")
        original(self)

    monkeypatch.setattr(probes_order.MockTradingClient, "close", close)
    return closed


def test_a_safety_gate_refusal_on_submit_is_not_reported_as_a_lost_order(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """An interlock refusal sent nothing; calling it «may be RESTING» inverts it."""
    _install_stock_recorder(
        monkeypatch, submit_exc=SafetyViolation("non-mock host refused")
    )
    closed = _spy_close(monkeypatch)
    ProbeRun.reset_salvage()

    with pytest.raises(SafetyViolation, match="non-mock host refused"):
        probe_p5(_args(samples=2))

    assert closed == ["closed"]
    run = ProbeRun.salvage("P-5")
    assert run is not None
    assert not [e for e in run.errors if "RESTING" in e or "may be LIVE" in e]


@pytest.mark.parametrize("surface", ["quote", "submit", "inquiry", "cancel"])
def test_a_safety_gate_refusal_at_any_surface_reaches_the_runner(
    monkeypatch: pytest.MonkeyPatch,
    stock_env: None,
    unpaced_clock: None,
    surface: str,
) -> None:
    """No ``except`` in the stock arm may turn an interlock refusal into a soft error.

    `SafetyViolation` subclasses `ProbeError`, so every clause that catches the
    parent — and the two that catch `Exception` — would otherwise swallow it and
    exit 0 on a run the gates refused.
    """
    refusal = SafetyViolation(f"{surface} gate refused this call")
    _install_stock_recorder(
        monkeypatch,
        visible_after_polls=10**9 if surface == "inquiry" else 1,
        quote_exc=refusal if surface == "quote" else None,
        submit_exc=refusal if surface == "submit" else None,
        ccld_raises_after=1 if surface == "inquiry" else None,
        ccld_exc=refusal if surface == "inquiry" else None,
        cancel_exc=refusal if surface == "cancel" else None,
        cancel_exc_on=1 if surface == "cancel" else None,
    )
    closed = _spy_close(monkeypatch)

    with pytest.raises(SafetyViolation, match=f"{surface} gate refused"):
        probe_p5(_args(samples=2))

    assert closed == ["closed"]


def test_a_safety_gate_refusal_on_a_trial_cancel_cleans_up_then_propagates(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """The refusal must reach exit 3, but not before the resting order is cancelled."""
    calls = _install_stock_recorder(
        monkeypatch,
        cancel_exc=SafetyViolation("cancel host refused"),
        cancel_exc_on=1,
    )
    closed = _spy_close(monkeypatch)

    with pytest.raises(SafetyViolation, match="cancel host refused"):
        probe_p5(_args(samples=2))

    cancels = _of_kind(calls, "cancel")
    assert len(cancels) == 2  # the refused trial cancel, then the cleanup's retry
    assert cancels[1]["body"]["ORGN_ODNO"] == _ACCEPT_ODNO
    assert closed == ["closed"]


def test_a_safety_gate_refusal_during_cleanup_still_cancels_the_rest(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """One refused cancel must not strand the other orders this probe placed."""
    calls = _install_stock_recorder(
        monkeypatch,
        cancel_exc=SafetyViolation("cancel host refused"),
        cancel_exc_on=1,
    )
    run, client = probes_order._setup(probes_order.get("P-5"), _args())
    assert client is not None
    resting = [
        probes_order.Placed("0000008686", 0.0, {}, _ACCEPT_ORGNO),
        probes_order.Placed("0000008688", 0.0, {}, _ACCEPT_ORGNO),
    ]

    with pytest.raises(SafetyViolation, match="cancel host refused"):
        probes_order._cleanup_stock(
            client, run, resting, 1, symbol=_SYMBOL, max_pages=2
        )

    cancelled = [c["body"]["ORGN_ODNO"] for c in _of_kind(calls, "cancel")]
    assert "0000008688" in cancelled
    dispositions = run.measurements["cleanup_dispositions"]
    assert dispositions["0000008686"] == probes_order._CLEANUP_SAFETY_REFUSED
    assert dispositions["0000008688"] == _CLEANUP_CANCELLED
    client.close()


def test_the_offset_floor_comes_from_config_not_from_code(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """The floor lives beside the value it bounds; there is no code default."""
    assert load_min_price_offset_pct() == 5.0
    assert _P5_STOCK_CONFIG_REL.endswith(".yaml")

    missing = tmp_path / "absent.yaml"
    with pytest.raises(ProbeError, match=_P5_STOCK_CONFIG_REL):
        load_min_price_offset_pct(missing)

    empty = tmp_path / "empty.yaml"
    empty.write_text("resting_buy: {}\n", encoding="utf-8")
    with pytest.raises(ProbeError, match="positive finite number"):
        load_min_price_offset_pct(empty)


@pytest.mark.parametrize("literal", [".nan", ".inf", "-.inf"])
def test_a_non_finite_floor_is_refused(tmp_path: Any, literal: str) -> None:
    """NaN compares false against everything, so it would wave every offset through."""
    target = tmp_path / "nonfinite.yaml"
    target.write_text(
        f"resting_buy:\n  min_price_offset_pct: {literal}\n", encoding="utf-8"
    )

    with pytest.raises(ProbeError, match="finite"):
        load_min_price_offset_pct(target)


@pytest.mark.parametrize("offset", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_offset_is_refused_before_anything_is_sent(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, offset: float
) -> None:
    """``nan < floor`` is False, so NaN would otherwise pass the floor check."""
    _refuse_all_transport(monkeypatch)

    with pytest.raises(ProbeError, match="finite"):
        probe_p5(_args(price_offset_pct=offset))


def test_the_sent_limit_price_is_below_the_quoted_last_price(
    monkeypatch: pytest.MonkeyPatch, stock_env: None, unpaced_clock: None
) -> None:
    """The one property that makes this a resting order rather than a purchase."""
    calls = _install_stock_recorder(monkeypatch)

    run = probe_p5(_args())

    sent = Decimal(_of_kind(calls, "submit-stock")[0]["body"]["ORD_UNPR"])
    last = Decimal(_STOCK_LAST_PRICE)
    assert sent < last
    assert sent % Decimal(_STOCK_ASPR_UNIT) == 0
    record = run.measurements["limit_price_tick"]
    assert record["quoted_last_price"] == float(last)
    assert record["below_touch"] is True
    assert record["min_price_offset_pct"] == 5.0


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
    _refuse_all_transport(monkeypatch)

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


def test_the_futures_arm_keeps_its_offset_untouched_by_the_stock_floor(
    monkeypatch: pytest.MonkeyPatch, futures_env: None, unpaced_clock: None
) -> None:
    """The floor is the stock arm's; the futures arm must not inherit it."""
    calls = _install_futures_recorder(monkeypatch)

    run = probe_p5(_args(asset="futures", symbol=_FUTURES_SYMBOL, price_offset_pct=1.0))

    assert _of_kind(calls, "submit-futures")
    assert run.measurements["B_broker_query_consistency_candidate"]["n"] == 1


def test_the_futures_dry_run_text_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, futures_env: None
) -> None:
    """The futures record is pinned verbatim, dry-run included."""
    _refuse_all_transport(monkeypatch)

    run = probe_p5(_args(asset="futures", symbol=_FUTURES_SYMBOL, confirm=False))

    assert run.observations == [
        {"would_send": ("1 resting orders, polling inquire-ccnl every 1.0ms")}
    ]
