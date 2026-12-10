"""``GET /api/tos/days`` — the read-only multi-day trading journal."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.dashboard.routes import tos_days
from tests.tools import test_cp3_day_report as exporter_cases

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ROUTE_MODULE = _REPO_ROOT / "services" / "dashboard" / "routes" / "tos_days.py"
_REASONS_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "tos" / "days-reasons.json"

#: The exporter stamps ``generated_at`` in KST (``status_board.KST``); restated
#: here, because this suite must not import the host-side exporter for a zone.
_KST = timezone(timedelta(hours=9))

#: A quiet evening: the broker read agrees with TOS's own ledger (note ⑰).
_FLAT_CHECK: dict[str, Any] = {
    "outcome": "flat",
    "holding_qty": 0,
    "open_order_count": 0,
    "reason": None,
}

#: No proposal reached an order stage, because none was made (note ②).
_NO_DECISIONS: dict[str, Any] = {"proposals": 0, "sends": 0, "halt": None}


def _clean_day(date: str, **overrides: Any) -> dict[str, Any]:
    """A day the tenant ran, closed flat and left nothing open."""
    return {
        "date": date,
        "boot": "ok",
        "boot_reason": None,
        "entries": 0,
        "exits": 0,
        "round_trips": 0,
        "wins": 0,
        "pnl_krw": 0,
        "pnl_has_limit_price_fallback": False,
        "exits_by_rule": {},
        "holding_at_close": 0,
        "end_check": dict(_FLAT_CHECK),
        "unresolved": [],
        "position_absent": [],
        "decisions": dict(_NO_DECISIONS),
        "leaf_generation": "live",
        "leaf_generation_note": None,
        "clean": True,
        **overrides,
    }


def _not_run_day(date: str) -> dict[str, Any]:
    """A day no session existed: every count ``None`` — never ``0``."""
    return {
        "date": date,
        "boot": "not_run",
        "boot_reason": None,
        "entries": None,
        "exits": None,
        "round_trips": None,
        "wins": None,
        "pnl_krw": None,
        "pnl_has_limit_price_fallback": None,
        "exits_by_rule": None,
        "holding_at_close": None,
        "end_check": None,
        "unresolved": [],
        "position_absent": [],
        "decisions": None,
        "leaf_generation": None,
        "leaf_generation_note": None,
        "clean": False,
    }


def _signal_day(date: str, proposals: int) -> dict[str, Any]:
    """A signal-only tenant's day: proposals decided, nothing ordered, no PnL."""
    halt = {
        "reason": "STAGE_DENIED",
        "step": "INDEPENDENT_APPROVAL",
        "time_kst": "13:02",
    }
    return {
        "date": date,
        "boot": "ok",
        "boot_reason": None,
        "entries": 0,
        "exits": 0,
        "round_trips": None,
        "wins": None,
        "pnl_krw": None,
        "pnl_has_limit_price_fallback": None,
        "exits_by_rule": None,
        "holding_at_close": None,
        "end_check": None,
        "unresolved": [],
        "position_absent": [],
        "decisions": (
            {"proposals": proposals, "sends": 0, "halt": halt}
            if proposals
            else dict(_NO_DECISIONS)
        ),
        "leaf_generation": "live",
        "leaf_generation_note": None,
        "clean": True,
    }


def _generation(tag: str, start: str, end: str, **overrides: Any) -> dict[str, Any]:
    """One leaf generation the exporter found (note ⑯)."""
    return {
        "tag": tag,
        "from": start,
        "to": end,
        "days_in_window": 5,
        "fills": 0,
        "open_quantity_end": 0,
        "decisions_read": True,
        **overrides,
    }


#: The ``tos-days/1`` shape of the UX briefs K1 block — including its 2nd and
#: 3rd revisions (``clean``, ``running``, ``end_check``, ``generation_state`` /
#: ``taints``) — with invented values (round numbers near 100,000 — this is a
#: public repository, so no real fill, price or PnL may appear here). Two
#: strategy tenants on DIFFERENT transports (the page must never sum across
#: them), one canary and two signal-only tenants; five trading days; 12-08
#: carries the unresolved attempt and 12-09 the refused boot.
#:
#: Two shapes are pinned deliberately, because the first cut of this reader
#: assumed the opposite of each.
#:
#: * A refused boot's counts are the exporter's own ZEROS and `clean: False`
#:   is what makes the day a finding (note ①): the runner recorded «잎을 열지
#:   않았다», and that record is what the 0 rests on.
#: * ``exits_by_rule`` holds only the rules that FIRED — the exporter builds it
#:   from a ``Counter`` — so a day with no exported bars document carries ``{}``
#:   and its exits are «규칙 미상» (note ④).
_VALID_DOCUMENT: dict[str, Any] = {
    "schema": "tos-days/1",
    "generated_at": "2026-12-09T16:05:00+09:00",
    "window": {"from": "2026-12-03", "to": "2026-12-09"},
    "revision": {"sha": "0123abcd4567", "pinned": True, "unreadable_sessions": 0},
    "pnl_basis_note": "수수료·세금·슬리피지 전",
    "tenants": [
        {
            "tenant": "cp3-setup-d-stock-000660",
            "symbol": "000660",
            "label": "SK하이닉스",
            "role": "strategy",
            "transport": "KIS_MOCK",
            "source": "real",
            "error": None,
            "generations": [
                _generation(
                    "live", "2026-12-03", "2026-12-09", fills=4, open_quantity_end=1
                )
            ],
            "unresolved_outside_days": [],
            "unattributed_fills": [],
            "unmatched_sell_fills": [],
            "days": [
                _clean_day(
                    "2026-12-03",
                    entries=1,
                    exits=1,
                    round_trips=1,
                    wins=1,
                    pnl_krw=1500,
                    exits_by_rule={"R6-EXIT-TAKE-PROFIT": 1},
                    decisions={"proposals": 2, "sends": 2, "halt": None},
                ),
                _clean_day(
                    "2026-12-04",
                    entries=1,
                    exits=1,
                    round_trips=1,
                    pnl_krw=-2000,
                    exits_by_rule={"R5-EXIT-STOP-LOSS": 1},
                    decisions={"proposals": 2, "sends": 2, "halt": None},
                ),
                _clean_day("2026-12-07"),
                # The dirty day: an order out, one share still held, two bars
                # whose position value the kernel could not read — and the
                # evening's broker read agreeing the account is not flat.
                _clean_day(
                    "2026-12-08",
                    entries=1,
                    holding_at_close=1,
                    end_check={
                        "outcome": "not_flat",
                        "holding_qty": 1,
                        "open_order_count": 1,
                        "reason": None,
                    },
                    unresolved=[
                        {
                            "side": "BUY",
                            "qty": 1,
                            "limit_price": 100000,
                            "reason": "접수 불명 — 브로커 응답 없음",
                        }
                    ],
                    position_absent=[{"reason": "QUANTITY_UNSETTLED", "bars": 2}],
                    decisions={"proposals": 1, "sends": 1, "halt": None},
                    clean=False,
                ),
                _clean_day(
                    "2026-12-09",
                    boot="refused",
                    boot_reason="필드 digest 불일치 — 고정 리비전과 다름",
                    end_check=None,
                    decisions=None,
                    leaf_generation=None,
                    clean=False,
                ),
            ],
            "totals": {
                "round_trips": 2,
                "wins": 1,
                "pnl_krw": -500,
                "days_clean": 3,
                "days_total": 5,
            },
        },
        {
            "tenant": "cp3-setup-d-stock-005930",
            "symbol": "005930",
            "label": "삼성전자",
            "role": "strategy",
            "transport": "SYNTHETIC",
            "source": "synthetic",
            "error": None,
            "generations": [_generation("live", "2026-12-03", "2026-12-09", fills=10)],
            "unresolved_outside_days": [],
            "unattributed_fills": [],
            "unmatched_sell_fills": [],
            "days": [
                _clean_day(
                    "2026-12-03",
                    entries=2,
                    exits=2,
                    round_trips=2,
                    wins=1,
                    pnl_krw=3200,
                    exits_by_rule={
                        "R6-EXIT-TAKE-PROFIT": 1,
                        "R2-EXIT-VWAP-REVERTED": 1,
                    },
                    decisions={"proposals": 4, "sends": 4, "halt": None},
                ),
                _clean_day("2026-12-04"),
                _clean_day(
                    "2026-12-07",
                    entries=1,
                    exits=1,
                    round_trips=1,
                    wins=1,
                    pnl_krw=800,
                    exits_by_rule={"R6-EXIT-TAKE-PROFIT": 1},
                    decisions={"proposals": 2, "sends": 2, "halt": None},
                ),
                _clean_day(
                    "2026-12-08",
                    entries=1,
                    exits=1,
                    round_trips=1,
                    wins=1,
                    pnl_krw=1500,
                    # No bars document that day, so the rule that closed it is
                    # unknown — never «손절 0 · 목표 0».
                    exits_by_rule={},
                    decisions={"proposals": 2, "sends": 2, "halt": None},
                ),
                _clean_day(
                    "2026-12-09",
                    entries=1,
                    exits=1,
                    round_trips=1,
                    pnl_krw=-700,
                    pnl_has_limit_price_fallback=True,
                    exits_by_rule={"R5-EXIT-STOP-LOSS": 1},
                    decisions={"proposals": 2, "sends": 2, "halt": None},
                ),
            ],
            "totals": {
                "round_trips": 5,
                "wins": 3,
                "pnl_krw": 4800,
                "days_clean": 5,
                "days_total": 5,
            },
        },
        {
            # The canary carries the 2nd revision's real case: two unresolved
            # orders from an ARCHIVED leaf. They are on the list and they
            # dirty NO day in this window (`taints: false`) — treating them as
            # live is what pinned this tenant's clean days at zero for ever.
            "tenant": "cp3-order-path-canary",
            "symbol": "005930",
            "label": "주문 경로 카나리아",
            "role": "canary",
            "transport": "KIS_MOCK",
            "error": None,
            "generations": [
                _generation(
                    "r1",
                    "2026-11-05",
                    "2026-11-13",
                    days_in_window=0,
                    fills=2,
                    decisions_read=False,
                ),
                _generation("live", "2026-12-03", "2026-12-09", fills=2),
            ],
            "unresolved_outside_days": [
                {
                    "date": "2026-11-05",
                    "side": "BUY",
                    "qty": 1,
                    "limit_price": 100000,
                    "reason": "미접수(마지막 결과 UNKNOWN → 재조회로 확인)",
                    "why": "구간 이전부터 열려 있다",
                    "leaf_generation": "r1",
                    "generation_state": "archived",
                    "taints": False,
                },
                {
                    "date": "2026-11-13",
                    "side": "BUY",
                    "qty": 1,
                    "limit_price": 101000,
                    "reason": "미접수(마지막 결과 UNKNOWN → 재조회로 확인)",
                    "why": "구간 이전부터 열려 있다",
                    "leaf_generation": "r1",
                    "generation_state": "archived",
                    "taints": False,
                },
            ],
            "unattributed_fills": [],
            "unmatched_sell_fills": [],
            "days": [
                _clean_day(
                    "2026-12-03",
                    entries=1,
                    exits=1,
                    round_trips=1,
                    wins=1,
                    pnl_krw=100,
                    exits_by_rule={"R3-EXIT-EOD": 1},
                    decisions={"proposals": 2, "sends": 2, "halt": None},
                ),
                _clean_day("2026-12-04"),
                _clean_day("2026-12-07"),
                _clean_day("2026-12-08"),
                _clean_day("2026-12-09"),
            ],
            "totals": {
                "round_trips": 1,
                "wins": 1,
                "pnl_krw": 100,
                "days_clean": 5,
                "days_total": 5,
            },
        },
        {
            "tenant": "cp3-setup-d-long",
            "symbol": "A05612",
            "label": "코스피200 미니 LONG",
            "role": "signal_only",
            "transport": "SYNTHETIC",
            "error": None,
            "generations": [_generation("live", "2026-12-03", "2026-12-09")],
            "unresolved_outside_days": [],
            "unattributed_fills": [],
            "unmatched_sell_fills": [],
            "days": [
                _signal_day("2026-12-03", 12),
                _signal_day("2026-12-04", 0),
                _signal_day("2026-12-07", 8),
                _signal_day("2026-12-08", 0),
                _signal_day("2026-12-09", 3),
            ],
            "totals": {
                "round_trips": None,
                "wins": None,
                "pnl_krw": None,
                "days_clean": 5,
                "days_total": 5,
            },
        },
        {
            "tenant": "cp3-setup-d-short",
            "symbol": None,
            "label": "코스피200 미니 SHORT",
            "role": "signal_only",
            "transport": "SYNTHETIC",
            "error": None,
            "generations": [
                _generation("live", "2026-12-03", "2026-12-09", days_in_window=4)
            ],
            "unresolved_outside_days": [],
            "unattributed_fills": [],
            "unmatched_sell_fills": [],
            "days": [
                _signal_day("2026-12-03", 1),
                # A day the tenant never ran — distinct from a day it ran and
                # traded nothing.
                _not_run_day("2026-12-04"),
                _signal_day("2026-12-07", 0),
                _signal_day("2026-12-08", 0),
                _signal_day("2026-12-09", 0),
            ],
            "totals": {
                "round_trips": None,
                "wins": None,
                "pnl_krw": None,
                "days_clean": 4,
                "days_total": 5,
            },
        },
    ],
}


@pytest.fixture
def document(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The container-side document path, derived from the projection env var."""
    projection = tmp_path / "mount" / "operator_projection.json"
    projection.parent.mkdir(parents=True)
    monkeypatch.setenv("TOS_OPERATOR_PROJECTION_PATH", str(projection))
    directory = projection.parent / "days"
    directory.mkdir()
    # The exporter's own name — `tools/tos_cp3/day_report.py::DOCUMENT_NAME`.
    # It is a WINDOW of trading days, not one day, and a reader that opened
    # `days.json` found nothing on every evening the export had succeeded.
    return directory / "window.json"


def _write(path: Path, payload: object) -> Path:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def client() -> TestClient:
    """A client over just this router, so the test does not depend on auth wiring."""
    app = FastAPI()
    app.include_router(tos_days.router)
    return TestClient(app)


def _get(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/tos/days")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def test_a_valid_document_is_served_with_every_tenant(
    client: TestClient, document: Path
) -> None:
    """All five tenants reach the body — the K1 acceptance, at the wire."""
    _write(document, _VALID_DOCUMENT)
    body = _get(client)
    assert body["available"] is True
    assert body["reason"] is None
    assert body["redacted"] is False
    served = body["document"]
    assert [tenant["role"] for tenant in served["tenants"]] == [
        "strategy",
        "strategy",
        "canary",
        "signal_only",
        "signal_only",
    ]
    assert [tenant["transport"] for tenant in served["tenants"]] == [
        "KIS_MOCK",
        "SYNTHETIC",
        "KIS_MOCK",
        "SYNTHETIC",
        "SYNTHETIC",
    ]
    assert served["schema"] == "tos-days/1"
    assert served["window"] == {"from": "2026-12-03", "to": "2026-12-09"}
    assert served["revision"] == {
        "sha": "0123abcd4567",
        "pinned": True,
        "unreadable_sessions": 0,
    }
    assert served["pnl_basis_note"] == "수수료·세금·슬리피지 전"
    tenant = served["tenants"][0]
    assert served["cost_assumptions"] is None
    assert tenant["source"] == "real"
    # An optional key this fixture omits reads as «모름», never as a fact.
    assert tenant["cost_contract"] is None
    assert tenant["generations"][0]["risk"] is None
    day = tenant["days"][0]
    for key in (
        "commission_krw",
        "tax_krw",
        "pnl_after_costs_krw",
        "unresolved_waited_ms_max_lower_bound",
        "exit_evaluability",
        "risk_stage_proof",
        "price_paths",
        "fill_states",
        "stop_execution",
        "broker_flat_releases",
        "broker_flat_release_refusals",
    ):
        assert day[key] is None
    # The age is the document's own `generated_at`, not the file's mtime
    # (#1358) — this fixture was stamped on 12-09, so a file written just now
    # is not «방금 내보냄».
    assert body["age_seconds"] is not None and body["age_seconds"] >= 0


# Reuse the exporter's synthetic sessions, including real serialization of its
# fractional costs, price paths and stop firings.
report_world = exporter_cases.world


def test_exported_document_survives_the_route(
    client: TestClient,
    document: Path,
    report_world: exporter_cases.World,
    tmp_path: Path,
) -> None:
    bars = [
        replace(bar, waited_ms=0) if bar.send and bar.ack is None else bar
        for bar in exporter_cases.STRATEGY_BARS
    ]
    bars.append(
        replace(exporter_cases.RISK_STAGE_BARS[0], day="20261209", minute="1002")
    )
    exporter_cases.rewrite_strategy_leaf(report_world, bars)
    exported = exporter_cases._document(
        report_world,
        execution_config=exporter_cases.write_execution_config(
            tmp_path / "execution.yaml"
        ),
        stop_rules_config=exporter_cases.write_stop_rules(
            tmp_path / "rules.yaml", exporter_cases.STOP_RULE
        ),
    )
    _write(document, exported)
    body = _get(client)
    assert body["available"] is True
    # JSON distinguishes the exporter's integer, fractional and string forms.
    assert json.dumps(body["document"], sort_keys=True) == json.dumps(
        exported, sort_keys=True
    )


def test_a_window_whose_identifiers_collide_with_the_redaction_rules_is_served(
    client: TestClient,
    document: Path,
    report_world: exporter_cases.World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exporter's output for the collision Codex found still reaches the page.

    Input: an account value equal to the tenant's symbol — so the symbol is
    masked inside the tenant name AND inside its cost-contract name — and a pin
    path equal to the account placeholder's own word. The summary line's
    contract list used to be masked a second time (``..._<<경로>>``), this tier
    then refused the whole document, and the page said «아직 거래 일지가
    없습니다» on a window that had exported fine. ``redacted`` stays false:
    there is nothing left for this tier to strip, because the exporter masked
    every one of those values exactly once.
    """
    exported = exporter_cases.redaction_case(
        report_world,
        tmp_path,
        monkeypatch,
        alias=exporter_cases.STRATEGY_SYMBOL,
        session_ref="계좌",
    )
    _write(document, exported)
    body = _get(client)
    assert body["available"] is True
    assert body["reason"] is None
    assert body["redacted"] is False
    served = body["document"]
    masked = exporter_cases.symbol_named_contract(
        exporter_cases.redact.ACCOUNT_PLACEHOLDER
    )
    (line,) = served["strategy_summary"]["transports"]
    assert line["cost_contracts"] == [masked]
    assert [
        t["cost_contract"] for t in served["tenants"] if t["role"] == "strategy"
    ] == [masked]


def test_the_stop_verdicts_reach_the_body_verbatim(
    client: TestClient, document: Path
) -> None:
    """``NOT_SENT`` · ``PARTIAL`` 도 그대로 실린다 — 이 계층은 판정을 다시 가리지 않는다."""
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    firing = {
        "rule_id": "R5-EXIT-STOP-LOSS",
        "leaf_generation": "live",
        "decision_bar_id": "000660:1m:20261204T100000+0900",
        "decision_bar_precision": "bar_1m",
        "send_started_time": None,
        "send_started_time_precision": "second",
        "fill_observed_bar_id": None,
        "fill_observed_bar_precision": "bar_1m",
        "verdict": "NOT_SENT",
    }
    payload["tenants"][0]["days"][1]["stop_execution"] = {
        "rule_ids_declared": True,
        "stop_rule_in_tree": True,
        "decision_bars_covered": True,
        "verdict": "PARTIAL",
        "firings": [firing, {**firing, "verdict": "PARTIAL"}],
    }
    _write(document, payload)
    block = _get(client)["document"]["tenants"][0]["days"][1]["stop_execution"]
    assert block["verdict"] == "PARTIAL"
    assert [item["verdict"] for item in block["firings"]] == ["NOT_SENT", "PARTIAL"]


def test_a_traded_day_keeps_its_counts_rules_and_fallback_flag(
    client: TestClient, document: Path
) -> None:
    """The numbers an operator reads off the row survive the DTO verbatim."""
    _write(document, _VALID_DOCUMENT)
    day = _get(client)["document"]["tenants"][0]["days"][0]
    assert day["date"] == "2026-12-03"
    assert day["boot"] == "ok"
    assert (day["entries"], day["exits"], day["round_trips"], day["wins"]) == (
        1,
        1,
        1,
        1,
    )
    assert day["pnl_krw"] == 1500
    assert day["pnl_has_limit_price_fallback"] is False
    assert day["exits_by_rule"]["R6-EXIT-TAKE-PROFIT"] == 1
    assert day["holding_at_close"] == 0
    # The judgement is the exporter's own, and the page uses it rather than
    # inferring «깨끗» from a holding of zero (note ⑫).
    assert day["clean"] is True
    assert day["leaf_generation"] == "live"
    assert day["leaf_generation_note"] is None
    assert day["decisions"] == {"proposals": 2, "sends": 2, "halt": None}


def test_the_unresolved_day_keeps_its_attempt_and_absent_positions(
    client: TestClient, document: Path
) -> None:
    """미해결 주문과 포지션 값 없음은 그날의 행에 그대로 실린다."""
    _write(document, _VALID_DOCUMENT)
    day = _get(client)["document"]["tenants"][0]["days"][3]
    assert day["date"] == "2026-12-08"
    assert day["holding_at_close"] == 1
    (attempt,) = day["unresolved"]
    assert attempt == {
        "side": "BUY",
        "qty": 1,
        "limit_price": 100000,
        "reason": "접수 불명 — 브로커 응답 없음",
    }
    assert day["position_absent"] == [{"reason": "QUANTITY_UNSETTLED", "bars": 2}]
    assert day["clean"] is False


def test_the_days_judgement_and_its_evening_broker_read_reach_the_body(
    client: TestClient, document: Path
) -> None:
    """``clean`` 과 ``end_check`` 는 버려지면 안 된다 — 그 날이 조용해진다.

    실패 입력은 리뷰의 것이다: ``end_check: {"outcome": "not_flat",
    "holding_qty": 1}`` · ``holding_at_close: 0`` · ``clean: false`` 인 날.
    두 키를 DTO 에서 지우면 화면은 «보유 0 · 미해결 없음 · 경고색 없음» 으로
    그 저녁을 조용히 넘긴다.
    """
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    split = payload["tenants"][0]["days"][2]
    split["holding_at_close"] = 0
    split["end_check"] = {
        "outcome": "not_flat",
        "holding_qty": 1,
        "open_order_count": 0,
        "reason": None,
    }
    split["clean"] = False
    _write(document, payload)

    day = _get(client)["document"]["tenants"][0]["days"][2]
    assert day["clean"] is False
    assert day["end_check"] == {
        "outcome": "not_flat",
        "holding_qty": 1,
        "open_order_count": 0,
        "reason": None,
    }
    # A quiet evening keeps its own record, and a day before this check has
    # none at all — `None` is «기록이 없다», not «평탄».
    assert _get(client)["document"]["tenants"][0]["days"][0]["end_check"] == {
        "outcome": "flat",
        "holding_qty": 0,
        "open_order_count": 0,
        "reason": None,
    }
    assert _get(client)["document"]["tenants"][0]["days"][4]["end_check"] is None


def test_an_unreadable_end_check_keeps_unknown_as_unknown(
    client: TestClient, document: Path
) -> None:
    """``holding_qty: null`` 은 **모름**이다 — 0 으로 떨어뜨리면 보유가 사라진다."""
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["tenants"][0]["days"][2]["end_check"] = {
        "outcome": "unknown",
        "holding_qty": None,
        "open_order_count": None,
        "reason": "unreadable_record",
    }
    _write(document, payload)
    check = _get(client)["document"]["tenants"][0]["days"][2]["end_check"]
    assert check["outcome"] == "unknown"
    assert check["holding_qty"] is None
    assert check["open_order_count"] is None
    assert check["reason"] == "unreadable_record"


def test_a_running_day_is_served_as_running_and_unjudged(
    client: TestClient, document: Path
) -> None:
    """아직 끝나지 않은 날은 ``boot: "running"`` · ``clean: null`` 로 온다(⑫)."""
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    today = payload["tenants"][0]["days"][4]
    today["boot"] = "running"
    today["boot_reason"] = None
    today["pnl_krw"] = None
    today["holding_at_close"] = 1
    today["clean"] = None
    _write(document, payload)
    day = _get(client)["document"]["tenants"][0]["days"][4]
    assert day["boot"] == "running"
    assert day["clean"] is None
    assert day["holding_at_close"] == 1


def test_a_refused_boot_serves_the_exporters_own_zeros(
    client: TestClient, document: Path
) -> None:
    """부팅 거부일의 0 은 0 이다 — 러너가 «잎을 열지 않았다» 를 적었고 그것이 근거다.

    그 날이 발견인 것은 수가 아니라 ``clean: false`` 다(계약 주석 ①). 전에는
    고정본이 이 날을 전부 ``null`` 로 적어 내보내기의 실제 모양과 달랐다.
    """
    _write(document, _VALID_DOCUMENT)
    day = _get(client)["document"]["tenants"][0]["days"][4]
    assert day["boot"] == "refused"
    assert day["boot_reason"] == "필드 digest 불일치 — 고정 리비전과 다름"
    assert (day["entries"], day["exits"], day["round_trips"], day["wins"]) == (
        0,
        0,
        0,
        0,
    )
    assert day["pnl_krw"] == 0
    assert day["holding_at_close"] == 0
    assert day["clean"] is False


def test_a_day_the_tenant_never_ran_keeps_its_nulls(
    client: TestClient, document: Path
) -> None:
    """세션이 아예 없던 날은 수가 ``null`` 이다 — 거래 0 인 날과 다르다(①⑶)."""
    _write(document, _VALID_DOCUMENT)
    day = _get(client)["document"]["tenants"][4]["days"][1]
    assert day["boot"] == "not_run"
    assert day["entries"] is None
    assert day["pnl_krw"] is None
    assert day["clean"] is False


def test_a_fractional_figure_does_not_fail_the_whole_document(
    client: TestClient, document: Path
) -> None:
    """한 자리의 소수 하나가 문서 전체를 schema mismatch 로 떨구면 안 된다.

    내보내기는 이 수들을 ``_num`` 으로 적고, Decimal 에 소수부가 있으면 그대로
    남는다. ``int`` 만 받는 필드는 그 하루 때문에 구간 전체를 빈 화면으로 만든다.
    """
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["tenants"][0]["days"][0]["pnl_krw"] = 1500.5
    payload["tenants"][0]["days"][3]["unresolved"][0]["qty"] = 1.5
    payload["tenants"][0]["days"][3]["unresolved"][0]["limit_price"] = 100000.25
    payload["tenants"][0]["totals"]["pnl_krw"] = -499.5
    _write(document, payload)

    body = _get(client)
    assert body["available"] is True
    tenant = body["document"]["tenants"][0]
    assert tenant["days"][0]["pnl_krw"] == 1500.5
    assert tenant["days"][3]["unresolved"][0]["qty"] == 1.5
    assert tenant["days"][3]["unresolved"][0]["limit_price"] == 100000.25
    assert tenant["totals"]["pnl_krw"] == -499.5


def test_the_items_outside_the_day_rows_reach_the_body(
    client: TestClient, document: Path
) -> None:
    """날짜 행에 설 수 없는 미해결·집계 밖 체결·세대는 버려지면 안 된다(⑬⑮⑯).

    실패 입력: ``unresolved_outside_days`` 에 ``taints: true`` 항목이 있는
    tenant. 그 목록을 DTO 에서 지우면 구간 전부가 «미해결 0» 으로 읽힌다.
    """
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    tenant = payload["tenants"][0]
    tenant["unresolved_outside_days"] = [
        {
            "date": "2026-12-02",
            "side": "BUY",
            "qty": 1,
            "limit_price": 100000,
            "reason": "미접수(마지막 결과 UNKNOWN → 재조회로 확인)",
            "why": "구간 이전부터 열려 있다",
            "leaf_generation": "live",
            "generation_state": "live",
            "taints": True,
        }
    ]
    tenant["unattributed_fills"] = [
        {
            "date": None,
            "side": "BUY",
            "qty": 1,
            "reason": "집계 밖 — 진입 봉인을 찾지 못했다",
            "leaf_generation": "live",
            "generation_state": "live",
            "taints": True,
        }
    ]
    tenant["unmatched_sell_fills"] = [
        {
            "date": "2026-12-04",
            "side": "SELL",
            "qty": 1,
            "reason": "짝지을 매수가 없다",
            "leaf_generation": "live",
            "generation_state": "live",
            "taints": True,
        }
    ]
    _write(document, payload)

    served = _get(client)["document"]["tenants"][0]
    (outside,) = served["unresolved_outside_days"]
    assert outside["why"] == "구간 이전부터 열려 있다"
    assert (outside["generation_state"], outside["taints"]) == ("live", True)
    (unattributed,) = served["unattributed_fills"]
    assert unattributed["date"] is None and unattributed["taints"] is True
    (unmatched,) = served["unmatched_sell_fills"]
    assert unmatched["date"] == "2026-12-04"
    # …and the archived-generation items the canary carries stay FALSE, which
    # is what keeps its clean days from being pinned at zero (2차 개정).
    canary = _get(client)["document"]["tenants"][2]
    assert [item["taints"] for item in canary["unresolved_outside_days"]] == [
        False,
        False,
    ]
    assert [item["generation_state"] for item in canary["unresolved_outside_days"]] == [
        "archived",
        "archived",
    ]
    assert [generation["tag"] for generation in canary["generations"]] == ["r1", "live"]
    assert canary["generations"][0]["from"] == "2026-11-05"
    assert canary["generations"][0]["decisions_read"] is False


def test_the_broker_flat_releases_reach_the_body(
    client: TestClient, document: Path
) -> None:
    """잔고 평탄 해제는 버려지면 안 된다(DR-0006 §4-2 · §6-4).

    원장의 전이 원인은 체결로 증명된 해제와 **같은 값**(``FINAL_QUANTITY_PROOF``)
    이므로, 이 목록을 DTO 에서 지우면 화면에 그 해제를 가릴 것이 하나도 남지 않는다.
    """
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["tenants"][0]["days"][0]["broker_flat_releases"] = [
        {
            "reservation_id": "resv-1",
            "command_id": "broker-flat-release-resv-1",
            "trading_date": "20261203",
            "rcl_writer_epoch": 7,
            "rcl_last_seq": 42,
            "balance_reads_gap_ms": 600,
        }
    ]
    # A day the exporter read and found nothing on is an empty list — the
    # neighbouring lists' «none» value. Only a document from before this key
    # serves ``None``, which is what the row above the fixture shows.
    payload["tenants"][0]["days"][1]["broker_flat_releases"] = []
    _write(document, payload)

    days = _get(client)["document"]["tenants"][0]["days"]
    (release,) = days[0]["broker_flat_releases"]
    assert release == {
        "reservation_id": "resv-1",
        "command_id": "broker-flat-release-resv-1",
        "trading_date": "20261203",
        "rcl_writer_epoch": 7,
        "rcl_last_seq": 42,
        "balance_reads_gap_ms": 600,
    }
    assert days[1]["broker_flat_releases"] == []
    assert days[2]["broker_flat_releases"] is None


def test_a_refused_flat_release_reaches_the_body_as_its_own_list(
    client: TestClient, document: Path
) -> None:
    """원장이 거부한 해제는 해제 목록이 아니다 — 한도를 문 예약이고 사유가 붙는다.

    둘을 한 목록에 섞으면 `len()` 이 해제 건수가 아니게 되고, 화면이 다시 세야 한다.
    """
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["tenants"][0]["days"][0]["broker_flat_releases"] = []
    payload["tenants"][0]["days"][0]["broker_flat_release_refusals"] = [
        {
            "reservation_id": "resv-<계좌>-005930-p1",
            "command_id": "broker-flat-release-resv-<계좌>-005930-p1",
            "trading_date": "20261203",
            "detail": "RCL append failed: OSError: disk I/O error",
        }
    ]
    _write(document, payload)

    day = _get(client)["document"]["tenants"][0]["days"][0]
    assert day["broker_flat_releases"] == []
    (refusal,) = day["broker_flat_release_refusals"]
    assert refusal == {
        "reservation_id": "resv-<계좌>-005930-p1",
        "command_id": "broker-flat-release-resv-<계좌>-005930-p1",
        "trading_date": "20261203",
        "detail": "RCL append failed: OSError: disk I/O error",
    }


def test_a_day_with_a_refused_flat_release_is_served_as_the_dirty_day_it_is(
    client: TestClient, document: Path
) -> None:
    """거부가 있는 날은 내보내는 쪽이 ``clean: false`` 로 적는다(6차 개정 · 이슈 #1317).

    이 리더는 판정을 **다시 계산하지 않는다** — 그 값을 그대로 싣고, 요약이 그런 날을
    깨끗하다고 세면 문서를 통째로 거부한다. 거부 목록만 싣고 판정을 흘리면 화면이
    그 날을 «무사고» 로 그린다.
    """
    refusals = [
        {
            "reservation_id": "resv-<계좌>-005930-p1",
            "command_id": "broker-flat-release-resv-<계좌>-005930-p1",
            "trading_date": "20261203",
            "detail": "RCL append failed: OSError: disk I/O error",
        }
    ]
    payload = _one_dirty_day_document({"clean": 0, "total": 1, "pending": 0})
    payload["tenants"][0]["days"][0]["broker_flat_release_refusals"] = refusals
    _write(document, payload)

    day = _get(client)["document"]["tenants"][0]["days"][0]
    assert day["clean"] is False
    assert len(day["broker_flat_release_refusals"]) == 1

    # 같은 날을 깨끗하다고 세는 요약은 받지 않는다.
    payload = _one_dirty_day_document({"clean": 1, "total": 1, "pending": 0})
    payload["tenants"][0]["days"][0]["broker_flat_release_refusals"] = refusals
    _write(document, payload)
    _refused(client)


def test_a_tenant_whose_fills_could_not_be_read_says_so(
    client: TestClient, document: Path
) -> None:
    """``error`` 를 버리면 «셀 수 없는 구간» 이 «성과 0 · 무사고» 로 읽힌다(⑩)."""
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["tenants"][0]["error"] = "잎 디렉터리를 읽지 못했다 (PermissionError)"
    _write(document, payload)
    assert (
        _get(client)["document"]["tenants"][0]["error"]
        == "잎 디렉터리를 읽지 못했다 (PermissionError)"
    )


def test_the_unreadable_session_count_reaches_the_body(
    client: TestClient, document: Path
) -> None:
    """``pinned`` 혼자서는 «리비전을 읽지 못한 세션» 을 말하지 못한다(⑭)."""
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["revision"] = {
        "sha": "0123abcd4567",
        "pinned": False,
        "unreadable_sessions": 2,
    }
    _write(document, payload)
    assert _get(client)["document"]["revision"] == {
        "sha": "0123abcd4567",
        "pinned": False,
        "unreadable_sessions": 2,
    }


def test_the_tenant_totals_reach_the_body(client: TestClient, document: Path) -> None:
    """합계는 납품업체가 계산한 값을 그대로 옮긴다 — 이 계층은 다시 세지 않는다."""
    _write(document, _VALID_DOCUMENT)
    tenants = _get(client)["document"]["tenants"]
    # This fixture is a document written before the window cells existed: the
    # four of them read «모름», and the page shows «—» rather than counting.
    assert tenants[0]["totals"] == {
        "entries": None,
        "exits": None,
        "holding_at_close": None,
        "unresolved_count": None,
        "round_trips": 2,
        "wins": 1,
        "pnl_krw": -500,
        "days_clean": 3,
        "days_total": 5,
        "commission_krw": None,
        "tax_krw": None,
        "pnl_after_costs_krw": None,
        "days": None,
    }
    # A signal-only tenant has no round trip to sum — null, never zero.
    assert tenants[3]["totals"]["round_trips"] is None
    assert tenants[3]["totals"]["pnl_krw"] is None


#: The window cells ``_VALID_DOCUMENT``'s first tenant's rows actually add up
#: to: 12-03 and 12-04 entered and exited once each, 12-08 entered once and left
#: one attempt unresolved, and the LAST day (12-09, a refused boot) closed on
#: zero — not 12-08's one share.
_WINDOW_CELLS: dict[str, Any] = {
    "entries": 3,
    "exits": 2,
    "holding_at_close": 0,
    "unresolved_count": 1,
}


def _window_cells(**cells: Any) -> dict[str, Any]:
    """``_VALID_DOCUMENT`` with these window cells on its first tenant."""
    first, *rest = _VALID_DOCUMENT["tenants"]
    return {
        **_VALID_DOCUMENT,
        "tenants": [{**first, "totals": {**first["totals"], **cells}}, *rest],
    }


def _uncounted_tenant(**cells: Any) -> dict[str, Any]:
    """The same, on the tenant whose 12-04 no session ran: its counts are unknown."""
    *rest, last = _VALID_DOCUMENT["tenants"]
    return {
        **_VALID_DOCUMENT,
        "tenants": [*rest, {**last, "totals": {**last["totals"], **cells}}],
    }


def test_the_window_cells_reach_the_body(client: TestClient, document: Path) -> None:
    """#1358: 구간의 진입 · 청산 · 마감 보유 · 미해결 — 화면이 CLI 와 같은 칸을 읽는다."""
    _write(document, _window_cells(**_WINDOW_CELLS))
    totals = _get(client)["document"]["tenants"][0]["totals"]
    assert {key: totals[key] for key in _WINDOW_CELLS} == _WINDOW_CELLS


@pytest.mark.parametrize(
    ("key", "wrong"),
    [
        ("entries", 4),
        ("exits", 1),
        ("unresolved_count", 0),
        # 12-08 의 보유 1 주를 적은 문서 — 마감 보유는 **마지막** 날짜 행의 값이다.
        ("holding_at_close", 1),
    ],
)
def test_a_window_cell_that_is_not_the_rows_own_figure_is_refused(
    client: TestClient, document: Path, key: str, wrong: int
) -> None:
    """합계 행의 네 수는 그 아래 표에서 다시 나와야 한다 — 다르면 문서를 거부한다."""
    _write(document, _window_cells(**{**_WINDOW_CELLS, key: wrong}))
    _refused(client)


def test_a_window_total_over_a_day_nobody_counted_is_refused(
    client: TestClient, document: Path
) -> None:
    """날 하나의 건수를 모르는데 수를 적으면 모르는 날이 0 으로 합쳐진 것이다."""
    _write(document, _uncounted_tenant(entries=1))
    _refused(client)


def test_the_same_tenant_is_served_when_its_window_total_says_unknown(
    client: TestClient, document: Path
) -> None:
    """그 tenant 의 구간 합은 «모름» 이어야 하고, «모름» 은 그대로 실린다."""
    _write(document, _uncounted_tenant(entries=None))
    body = _get(client)
    assert body["available"] is True, body["reason"]
    assert body["document"]["tenants"][-1]["totals"]["entries"] is None


def test_a_document_before_the_summary_is_served_with_null_summary_fields(
    client: TestClient, document: Path
) -> None:
    assert "strategy_summary" not in _VALID_DOCUMENT
    _write(document, _VALID_DOCUMENT)
    body = _get(client)
    assert body["available"] is True
    assert body["document"]["strategy_summary"] is None
    assert all(t["totals"]["days"] is None for t in body["document"]["tenants"])


def test_the_strategy_summary_and_the_tenant_day_counts_reach_the_body(
    client: TestClient, document: Path
) -> None:
    summary = {
        "days": {"clean": 3, "total": 5, "pending": 0},
        "transports": [
            {
                "transport": "KIS_MOCK",
                "source": "real",
                "tenants": 1,
                "round_trips": 2,
                "wins": 1,
                "pnl_krw": -500,
                "commission_krw": None,
                "tax_krw": None,
                "pnl_after_costs_krw": None,
                "cost_contracts": [None],
                "days": {"clean": 3, "total": 5, "pending": 0},
            },
            # A tenant whose transport could not be read: «모름» is a key of its
            # own, never folded into a named transport's line.
            {
                "transport": None,
                "source": None,
                "tenants": 1,
                "round_trips": 5,
                "wins": 3,
                "pnl_krw": 4800,
                "commission_krw": None,
                "tax_krw": None,
                "pnl_after_costs_krw": None,
                "cost_contracts": [None],
                "days": {"clean": 5, "total": 5, "pending": 0},
            },
        ],
    }
    first, second, *rest = _VALID_DOCUMENT["tenants"]
    counted = {**first, "totals": {**first["totals"], "days": summary["days"]}}
    unknown_transport = {**second, "transport": None, "source": None}
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "strategy_summary": summary,
            "tenants": [counted, unknown_transport, *rest],
        },
    )
    body = _get(client)["document"]
    assert body["strategy_summary"] == summary
    assert body["tenants"][0]["totals"]["days"] == summary["days"]


def _whole_summary() -> dict[str, Any]:
    """The summary the exporter writes for ``_VALID_DOCUMENT``'s two strategy
    tenants — one line per transport, each counting only its own tenant's rows.

    The KIS_MOCK tenant's 12-08 and 12-09 are dirty, the SYNTHETIC one's five
    days are clean, and the window as a whole is «3 / 5». Every cost cell is
    unknown because neither tenant's totals carry one, and every ``cost_contract``
    is ``None`` because neither tenant names one.
    """
    return {
        "days": {"clean": 3, "total": 5, "pending": 0},
        "transports": [
            {
                "transport": "KIS_MOCK",
                "source": "real",
                "tenants": 1,
                "round_trips": 2,
                "wins": 1,
                "pnl_krw": -500,
                "commission_krw": None,
                "tax_krw": None,
                "pnl_after_costs_krw": None,
                "cost_contracts": [None],
                "days": {"clean": 3, "total": 5, "pending": 0},
            },
            {
                "transport": "SYNTHETIC",
                "source": "synthetic",
                "tenants": 1,
                "round_trips": 5,
                "wins": 3,
                "pnl_krw": 4800,
                "commission_krw": None,
                "tax_krw": None,
                "pnl_after_costs_krw": None,
                "cost_contracts": [None],
                "days": {"clean": 5, "total": 5, "pending": 0},
            },
        ],
    }


def _with_summary(summary: object) -> dict[str, Any]:
    return {**_VALID_DOCUMENT, "strategy_summary": summary}


def _refused(client: TestClient) -> None:
    body = _get(client)
    assert body["available"] is False
    assert body["reason"].startswith("schema mismatch")


def test_a_partial_summary_with_a_stringly_count_is_refused_whole(
    client: TestClient, document: Path
) -> None:
    _write(
        document,
        _with_summary({"days": {"clean": "5", "total": 5, "pending": 0}}),
    )
    _refused(client)


def test_a_whole_summary_is_served(client: TestClient, document: Path) -> None:
    _write(document, _with_summary(_whole_summary()))
    body = _get(client)
    assert body["available"] is True
    assert body["document"]["strategy_summary"]["days"]["clean"] == 3


@pytest.mark.parametrize("missing", ["days", "transports"])
def test_a_summary_missing_days_or_transports_is_refused(
    client: TestClient, document: Path, missing: str
) -> None:
    summary = _whole_summary()
    del summary[missing]
    _write(document, _with_summary(summary))
    _refused(client)


@pytest.mark.parametrize("bad", [-1, 5.0, True, "5", None])
@pytest.mark.parametrize("key", ["clean", "total", "pending"])
def test_a_summary_day_count_that_is_not_a_non_negative_int_is_refused(
    client: TestClient, document: Path, key: str, bad: object
) -> None:
    summary = _whole_summary()
    summary["days"][key] = bad
    _write(document, _with_summary(summary))
    _refused(client)


@pytest.mark.parametrize("bad", [-1, 2.0, True, "2", None])
@pytest.mark.parametrize("key", ["tenants", "round_trips", "wins"])
def test_a_transport_count_that_is_not_a_non_negative_int_is_refused(
    client: TestClient, document: Path, key: str, bad: object
) -> None:
    summary = _whole_summary()
    summary["transports"][0][key] = bad
    _write(document, _with_summary(summary))
    _refused(client)


@pytest.mark.parametrize(
    "key", ["pnl_krw", "commission_krw", "tax_krw", "pnl_after_costs_krw"]
)
def test_a_transport_amount_given_as_a_string_is_refused(
    client: TestClient, document: Path, key: str
) -> None:
    summary = _whole_summary()
    summary["transports"][0][key] = "12.5"
    _write(document, _with_summary(summary))
    _refused(client)


@pytest.mark.parametrize("missing", ["days", "cost_contracts", "tenants", "pnl_krw"])
def test_a_transport_summary_missing_a_field_is_refused(
    client: TestClient, document: Path, missing: str
) -> None:
    summary = _whole_summary()
    del summary["transports"][0][missing]
    _write(document, _with_summary(summary))
    _refused(client)


def test_a_tenant_day_count_that_is_not_whole_is_refused(
    client: TestClient, document: Path
) -> None:
    first, *rest = _VALID_DOCUMENT["tenants"]
    broken = {
        **first,
        "totals": {**first["totals"], "days": {"clean": "1", "total": 1, "pending": 0}},
    }
    _write(document, {**_VALID_DOCUMENT, "tenants": [broken, *rest]})
    _refused(client)


def _one_dirty_day_document(summary_days: dict[str, int]) -> dict[str, Any]:
    tenant = {
        **_VALID_DOCUMENT["tenants"][0],
        "days": [_clean_day("2026-12-03", clean=False)],
        "totals": None,
    }
    summary = {
        "days": dict(summary_days),
        "transports": [
            {
                **_whole_summary()["transports"][0],
                "tenants": 1,
                # This tenant carries no totals at all, so the line's own sums
                # are unknown and the day counts are the only claim left.
                "pnl_krw": None,
                "days": dict(summary_days),
            }
        ],
    }
    return {**_VALID_DOCUMENT, "tenants": [tenant], "strategy_summary": summary}


def test_a_consistent_summary_that_calls_a_dirty_day_clean_is_refused(
    client: TestClient, document: Path
) -> None:
    _write(document, _one_dirty_day_document({"clean": 5, "total": 5, "pending": 0}))
    _refused(client)


def _contradiction_clean_above_total(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["days"] = {"clean": 6, "total": 5, "pending": 0}


def _contradiction_transport_clean_above_total(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["transports"][0]["days"] = {
        "clean": 6,
        "total": 5,
        "pending": 0,
    }


def _contradiction_more_days_than_exist(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["days"] = {"clean": 3, "total": 6, "pending": 0}


def _contradiction_pending_beyond_the_days(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["days"] = {"clean": 3, "total": 5, "pending": 1}


def _contradiction_dirty_days_all_clean(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["days"] = {"clean": 5, "total": 5, "pending": 0}


def _contradiction_transport_tenants_differ(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["transports"][0]["tenants"] = 2


def _contradiction_a_clean_day_left_out(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["days"] = {"clean": 2, "total": 4, "pending": 0}


def _contradiction_transport_leaves_a_clean_day_out(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["transports"][0]["days"] = {
        "clean": 2,
        "total": 4,
        "pending": 0,
    }


def _contradiction_a_transport_line_left_out(doc: dict[str, Any]) -> None:
    del doc["strategy_summary"]["transports"][1]


def _contradiction_transport_days_beyond_the_days(doc: dict[str, Any]) -> None:
    doc["strategy_summary"]["transports"][0]["days"] = {
        "clean": 0,
        "total": 6,
        "pending": 0,
    }


def _contradiction_tenant_counts_more_days_than_rows(doc: dict[str, Any]) -> None:
    doc["tenants"][0]["totals"]["days"] = {"clean": 3, "total": 6, "pending": 0}


def _contradiction_tenant_calls_dirty_days_clean(doc: dict[str, Any]) -> None:
    doc["tenants"][0]["totals"]["days"] = {"clean": 5, "total": 5, "pending": 0}


@pytest.mark.parametrize(
    "contradict",
    [
        _contradiction_clean_above_total,
        _contradiction_transport_clean_above_total,
        _contradiction_more_days_than_exist,
        _contradiction_pending_beyond_the_days,
        _contradiction_dirty_days_all_clean,
        _contradiction_transport_tenants_differ,
        _contradiction_a_clean_day_left_out,
        _contradiction_transport_leaves_a_clean_day_out,
        _contradiction_a_transport_line_left_out,
        _contradiction_transport_days_beyond_the_days,
        _contradiction_tenant_counts_more_days_than_rows,
        _contradiction_tenant_calls_dirty_days_clean,
    ],
)
def test_a_summary_that_contradicts_the_tenant_rows_is_refused_whole(
    client: TestClient, document: Path, contradict: Any
) -> None:
    doc = json.loads(json.dumps(_with_summary(_whole_summary())))
    doc["tenants"][0]["totals"]["days"] = {"clean": 3, "total": 5, "pending": 0}
    contradict(doc)
    _write(document, doc)
    _refused(client)


#: One trading day, judged clean — the counts the exporter writes for a window
#: whose every row is that one day.
_ONE_DAY: dict[str, int] = {"clean": 1, "total": 1, "pending": 0}


def _transport_line(
    transport: str | None, source: str | None, **overrides: Any
) -> dict[str, Any]:
    """One transport's summary line, every amount unknown until a test says so."""
    return {
        "transport": transport,
        "source": source,
        "tenants": 1,
        "round_trips": 0,
        "wins": 0,
        "pnl_krw": None,
        "commission_krw": None,
        "tax_krw": None,
        "pnl_after_costs_krw": None,
        "cost_contracts": [None],
        "days": dict(_ONE_DAY),
        **overrides,
    }


def _one_day_tenant(name: str, transport: str, pnl_krw: int) -> dict[str, Any]:
    """A strategy tenant whose whole window is one clean day (invented figures).

    ``source`` follows the transport, as the exporter's own ``source_of`` does:
    the summary line's source is its members' source, never a name of its own.
    """
    mock = _VALID_DOCUMENT["tenants"][0]
    return {
        **mock,
        "tenant": name,
        "transport": transport,
        "source": {"KIS_MOCK": "real", "SYNTHETIC": "synthetic"}.get(transport),
        "days": [_clean_day("2026-12-09", pnl_krw=pnl_krw)],
        "totals": {
            **mock["totals"],
            "round_trips": 0,
            "wins": 0,
            "pnl_krw": pnl_krw,
            "days": dict(_ONE_DAY),
        },
    }


def _running_day_document(counts: dict[str, int]) -> dict[str, Any]:
    """One strategy tenant, one day, still running — so the day is PENDING.

    Its PnL is unknown rather than zero, as the exporter's own total is while
    one of the window's days has no figure yet.
    """
    tenant = {
        **_VALID_DOCUMENT["tenants"][0],
        "days": [_clean_day("2026-12-09", clean=None, end_check=None, pnl_krw=None)],
        "totals": {
            **_VALID_DOCUMENT["tenants"][0]["totals"],
            "round_trips": 0,
            "wins": 0,
            "pnl_krw": None,
            "days": dict(counts),
        },
    }
    return {
        **_VALID_DOCUMENT,
        "tenants": [tenant],
        "strategy_summary": {
            "days": dict(counts),
            "transports": [_transport_line("KIS_MOCK", "real", days=dict(counts))],
        },
    }


def test_a_day_still_running_counted_as_a_clean_day_is_refused(
    client: TestClient, document: Path
) -> None:
    """진행 중인 하루를 «깨끗한 날 1 / 1» 로 받으면 운영자가 구간을 하루 앞질러 읽는다."""
    _write(document, _running_day_document({"clean": 1, "total": 1, "pending": 0}))
    _refused(client)


def test_the_exporters_own_counts_for_a_day_still_running_are_served(
    client: TestClient, document: Path
) -> None:
    _write(document, _running_day_document({"clean": 0, "total": 0, "pending": 1}))
    assert _get(client)["available"] is True


def _two_transports_one_day() -> list[dict[str, Any]]:
    return [
        _one_day_tenant("cp3-mock-tenant", "KIS_MOCK", 100),
        _one_day_tenant("cp3-synthetic-tenant", "SYNTHETIC", -90),
    ]


def test_a_second_transports_tenant_folded_into_one_line_is_refused(
    client: TestClient, document: Path
) -> None:
    """합성 전송의 손익이 KIS 모의 줄의 수가 되면 거부한다 — 출처가 다른 수는 한 합계가 아니다."""
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": _two_transports_one_day(),
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line("KIS_MOCK", "real", tenants=2, pnl_krw=10)
                ],
            },
        },
    )
    _refused(client)


def test_the_same_day_summarized_once_per_transport_is_served(
    client: TestClient, document: Path
) -> None:
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": _two_transports_one_day(),
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line("KIS_MOCK", "real", pnl_krw=100),
                    _transport_line("SYNTHETIC", "synthetic", pnl_krw=-90),
                ],
            },
        },
    )
    assert _get(client)["available"] is True


def test_a_transport_summarized_twice_is_refused(
    client: TestClient, document: Path
) -> None:
    """한 전송이 두 줄이면 거부한다 — tenant 수의 총합은 맞아도 그 전송이 두 번 읽힌다."""
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": [
                _one_day_tenant("cp3-mock-a", "KIS_MOCK", 100),
                _one_day_tenant("cp3-mock-b", "KIS_MOCK", -90),
            ],
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line("KIS_MOCK", "real", pnl_krw=100),
                    _transport_line("KIS_MOCK", "real", pnl_krw=-90),
                ],
            },
        },
    )
    _refused(client)


def test_a_transport_total_is_unknown_when_one_of_its_tenants_is(
    client: TestClient, document: Path
) -> None:
    """구성원 하나가 «모름» 인데 줄이 숫자면 모르는 돈이 0 으로 합쳐진 것이다."""
    mock, synthetic = _two_transports_one_day()
    unknown = {**mock, "totals": {**mock["totals"], "pnl_krw": None}}
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": [unknown, synthetic],
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line("KIS_MOCK", "real", pnl_krw=100),
                    _transport_line("SYNTHETIC", "synthetic", pnl_krw=-90),
                ],
            },
        },
    )
    _refused(client)


def test_two_transports_with_their_amounts_swapped_are_refused(
    client: TestClient, document: Path
) -> None:
    """전송 줄 · 인원을 그대로 두고 금액만 맞바꾼 요약 — 합성의 손실이 KIS 모의의 수가 된다."""
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": _two_transports_one_day(),
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line("KIS_MOCK", "real", pnl_krw=-90),
                    _transport_line("SYNTHETIC", "synthetic", pnl_krw=100),
                ],
            },
        },
    )
    _refused(client)


def test_a_transport_line_naming_a_cost_contract_its_tenants_do_not_is_refused(
    client: TestClient, document: Path
) -> None:
    """비용 계약 목록이 구성원의 것과 다르면 그 줄의 비용 후 손익은 다른 율로 깎인 수다."""
    mock, synthetic = _two_transports_one_day()
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": [{**mock, "cost_contract": "kr-stock"}, synthetic],
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line(
                        "KIS_MOCK", "real", pnl_krw=100, cost_contracts=["kr-futures"]
                    ),
                    _transport_line("SYNTHETIC", "synthetic", pnl_krw=-90),
                ],
            },
        },
    )
    _refused(client)


def test_a_transport_line_counting_round_trips_its_tenants_did_not_is_refused(
    client: TestClient, document: Path
) -> None:
    """왕복·승도 구성원의 합이다 — 줄에서 부풀리면 승률이 다른 표본의 것이 된다."""
    mock, synthetic = _two_transports_one_day()
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": [mock, synthetic],
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line("KIS_MOCK", "real", pnl_krw=100, round_trips=9),
                    _transport_line("SYNTHETIC", "synthetic", pnl_krw=-90),
                ],
            },
        },
    )
    _refused(client)


def test_amounts_summed_over_an_unknown_source_are_refused(
    client: TestClient, document: Path
) -> None:
    """출처를 확인할 수 없는 두 손익이 수 하나로 실리면 거부한다 — 생산자는 ``null`` 로 낸다."""
    mock, synthetic = _two_transports_one_day()
    _write(
        document,
        {
            **_VALID_DOCUMENT,
            "tenants": [
                {**mock, "transport": None, "source": None},
                {**synthetic, "transport": None, "source": None},
            ],
            "strategy_summary": {
                "days": dict(_ONE_DAY),
                "transports": [
                    _transport_line(
                        None, None, tenants=2, pnl_krw=10, cost_contracts=[None, None]
                    )
                ],
            },
        },
    )
    _refused(client)


def _produced(*tenants: dict[str, Any]) -> dict[str, Any]:
    blocks = [
        {
            **tenant,
            "totals": {
                **tenant["totals"],
                "days": exporter_cases.dr.count_days(tenant["days"]),
            },
        }
        for tenant in tenants
    ]
    return {
        **_VALID_DOCUMENT,
        "tenants": blocks,
        "strategy_summary": exporter_cases.dr.strategy_summary(blocks),
    }


_PRODUCED_SHAPES: dict[str, Any] = {
    "a_day_in_progress": lambda t: [t("a", [True, True, True, True, None])],
    "dirty_and_pending_on_one_day": lambda t: [
        t("a", [True, True, True, True, False]),
        t("b", [True, True, True, True, None], transport="SYNTHETIC"),
    ],
    "no_strategy_tenant": lambda t: [t("c", [True] * 5, role="canary")],
    "canary_beside_a_strategy": lambda t: [
        t("a", [True, False, True, True, True]),
        t("c", [True] * 5, role="canary"),
    ],
    "two_transports": lambda t: [
        t("a", [True, False, None, True, True]),
        t("b", [True, True, True, True, None], transport="SYNTHETIC"),
        t("d", [False] * 5, transport="SYNTHETIC"),
    ],
    # The exporter's own «출처 모름» shapes: alone its one tenant's amounts are
    # that tenant's, in pairs they are not summed at all.
    "one_tenant_of_an_unknown_source": lambda t: [
        t("u", [True] * 5, transport=None, pnl_krw=100)
    ],
    "two_tenants_of_an_unknown_source": lambda t: [
        t("u", [True] * 5, transport=None, pnl_krw=100),
        t("v", [True] * 5, transport=None, pnl_krw=-90),
    ],
    "a_tenant_whose_amount_is_unknown": lambda t: [
        t("a", [True] * 5, pnl_krw=None),
        t("b", [True] * 5, pnl_krw=250),
    ],
    # Fractional costs: the line is the exporter's exact Decimal sum, and this
    # tier must read it back as such rather than as its own float arithmetic.
    "fractional_costs_on_one_transport": lambda t: [
        t("a", [True] * 5, commission_krw=100.005),
        t("b", [True] * 5, commission_krw=100.02),
    ],
}


@pytest.mark.parametrize("shape", sorted(_PRODUCED_SHAPES))
def test_documents_the_exporter_produces_are_never_refused(
    client: TestClient, document: Path, shape: str
) -> None:
    _write(document, _produced(*_PRODUCED_SHAPES[shape](exporter_cases._totals_tenant)))
    body = _get(client)
    assert body["available"] is True, body["reason"]


def test_no_host_path_reaches_the_body(client: TestClient, document: Path) -> None:
    """The exporter emits none, and nothing here adds one back."""
    _write(document, _VALID_DOCUMENT)
    assert "/home/deploy" not in json.dumps(_get(client))
    assert str(document) not in json.dumps(_get(client))


def _stamped(generated_at: object) -> dict[str, Any]:
    return {**_VALID_DOCUMENT, "generated_at": generated_at}


def test_the_age_follows_the_documents_stamp_and_not_the_files_time(
    client: TestClient, document: Path
) -> None:
    """#1358: 오래된 export 를 복사하면 파일 시각은 새로워지지만 문서는 그대로다.

    두 방향을 함께 본다 — 방금 쓴 파일의 옛 문서는 «6일 전» 이고, 옛 파일의 방금
    문서는 «방금» 이다. 파일 수정 시각을 보던 동안 앞의 것이 «0초 전 내보냄» 이었다.
    """
    old = datetime.now(_KST) - timedelta(days=6)
    _write(document, _stamped(old.isoformat(timespec="seconds")))
    assert _get(client)["age_seconds"] == pytest.approx(6 * 86400, abs=600)

    _write(document, _stamped(datetime.now(_KST).isoformat(timespec="seconds")))
    backdated = (datetime.now(_KST) - timedelta(days=6)).timestamp()
    os.utime(document, (backdated, backdated))
    assert _get(client)["age_seconds"] == pytest.approx(0, abs=600)


@pytest.mark.parametrize(
    "stamp",
    [None, "", "어제 저녁", "2026-12-09T16:05:00"],
    ids=["absent", "empty", "not-a-timestamp", "no-timezone"],
)
def test_a_document_whose_generation_time_is_unknown_reports_no_age(
    client: TestClient, document: Path, stamp: object
) -> None:
    """시각을 모르면 경과도 «모름» 이다 — 시간대 없는 값은 어느 순간도 가리키지 않는다."""
    _write(document, _stamped(stamp))
    body = _get(client)
    assert body["available"] is True, body["reason"]
    assert body["age_seconds"] is None


def test_a_document_stamped_in_the_future_reports_no_age(
    client: TestClient, document: Path
) -> None:
    """호스트 시계가 앞서 간 적이 있다 — 음수 경과를 «0초 전» 으로 내지 않는다."""
    ahead = datetime.now(_KST) + timedelta(hours=3)
    _write(document, _stamped(ahead.isoformat(timespec="seconds")))
    body = _get(client)
    assert body["available"] is True, body["reason"]
    assert body["age_seconds"] is None


def test_an_unreadable_document_reports_no_age_at_all(
    client: TestClient, document: Path
) -> None:
    """읽지 못한 문서에는 내세울 생성 시각이 없다 — 파일 시각을 그 이름으로 내지 않는다."""
    _write(document, "{not json")
    body = _get(client)
    assert (body["available"], body["age_seconds"]) == (False, None)


def test_a_missing_document_is_absent(client: TestClient, document: Path) -> None:
    """Before the first export there is no document, and that is a 200."""
    body = _get(client)
    assert (body["available"], body["document"]) == (False, None)
    assert body["reason"].startswith("days document absent")


def test_an_unreadable_document_names_permissions_not_the_data(
    client: TestClient, document: Path
) -> None:
    """A directory where a file belongs is the mount/uid hazard, not bad JSON."""
    document.mkdir()
    body = _get(client)
    assert body["available"] is False
    assert body["reason"].startswith("cannot read days document")


def test_invalid_json_is_reported_by_type(client: TestClient, document: Path) -> None:
    """The exception type, never the offending bytes."""
    _write(document, "{not json")
    body = _get(client)
    assert body["available"] is False
    assert body["reason"].startswith("invalid json")
    assert "not json" not in body["reason"]


def test_a_non_object_document_is_invalid_json(
    client: TestClient, document: Path
) -> None:
    """A JSON array parses but is not a document."""
    _write(document, [1, 2, 3])
    body = _get(client)
    assert body["available"] is False
    assert body["reason"] == "invalid json: top-level value is not an object"


def test_a_foreign_schema_is_unsupported(client: TestClient, document: Path) -> None:
    """A schema string this reader does not understand is refused."""
    _write(document, {**_VALID_DOCUMENT, "schema": "tos-days/2"})
    body = _get(client)
    assert body["available"] is False
    assert body["reason"].startswith("unsupported schema")
    assert "tos-days/2" not in body["reason"]


def test_a_missing_schema_key_is_unsupported_not_a_mismatch(
    client: TestClient, document: Path
) -> None:
    """No ``schema`` key at all is the same refusal, by type name only."""
    payload = {key: value for key, value in _VALID_DOCUMENT.items() if key != "schema"}
    _write(document, payload)
    body = _get(client)
    assert body["available"] is False
    assert body["reason"].startswith("unsupported schema")
    assert "NoneType" in body["reason"]


def test_a_non_string_schema_is_unsupported_by_type(
    client: TestClient, document: Path
) -> None:
    """``1 == True``-style traps do not apply to strings, but types still rule."""
    _write(document, {**_VALID_DOCUMENT, "schema": 1})
    body = _get(client)
    assert body["available"] is False
    assert body["reason"].startswith("unsupported schema")
    assert "int" in body["reason"]


def test_a_schema_mismatch_reports_only_the_exception_type(
    client: TestClient, document: Path
) -> None:
    """Pydantic's own message embeds the offending slice; this one must not."""
    _write(document, {**_VALID_DOCUMENT, "tenants": {"not": "a list"}})
    body = _get(client)
    assert body["available"] is False
    assert body["reason"].startswith("schema mismatch")
    assert "not" not in body["reason"]
    assert "a list" not in body["reason"]


def test_an_unknown_extra_key_is_ignored_not_rejected(
    client: TestClient, document: Path
) -> None:
    """An exporter-side field addition must not blank the page."""
    payload = {
        **_VALID_DOCUMENT,
        "a_future_key": {"x": 1},
        "tenants": [
            {**_VALID_DOCUMENT["tenants"][0], "a_future_tenant_key": 7},
            *_VALID_DOCUMENT["tenants"][1:],
        ],
    }
    _write(document, payload)
    body = _get(client)
    assert body["available"] is True
    assert "a_future_key" not in body["document"]
    assert "a_future_tenant_key" not in body["document"]["tenants"][0]
    assert body["document"]["tenants"][0]["tenant"] == "cp3-setup-d-stock-000660"


def test_an_account_shaped_value_in_a_free_text_field_is_redacted(
    client: TestClient, document: Path
) -> None:
    """``boot_reason`` 과 미해결 ``reason`` 은 런타임이 쓴 **자유 텍스트**다.

    언제든 계좌·경로를 물고 올 수 있으므로(#1179 에서 자매 라우트가 그렇게 샜다)
    읽는 쪽이 한 번 더 가린다.
    """
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["tenants"][0]["days"][4][
        "boot_reason"
    ] = "부팅 거부 — cannot open /home/deploy/.local/state/tos/tenant/evidence.sqlite3"
    attempt = payload["tenants"][0]["days"][3]["unresolved"][0]
    attempt["reason"] = "접수 불명 — 계좌 12345678 확인 필요, 주문 1234567890"
    _write(document, payload)

    body = _get(client)
    assert body["available"] is True
    assert body["redacted"] is True
    rendered = json.dumps(body, ensure_ascii=False)
    for needle in ("/home", "state/tos", "12345678", "1234567890"):
        assert needle not in rendered, needle
    # 사유의 뼈대는 남는다.
    assert "부팅 거부" in rendered
    assert "접수 불명" in rendered


def test_a_pinned_sha_with_a_ten_digit_run_reaches_the_body_whole(
    client: TestClient, document: Path
) -> None:
    """#1217: 16진 sha 안의 10자리 숫자열이 계좌로 읽혀 ``a<계좌>bcdef…`` 가 됐다.

    그 구간에서 머리 줄의 고정 리비전 표기가 깨지고, 문서는 멀쩡한데
    ``redacted=true`` 경고가 떠 운영자가 그 신호를 읽지 않게 된다.
    """
    sha = "a1234567890bcdef0123456789abcdef01234567"
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["revision"] = {"sha": sha, "pinned": True, "unreadable_sessions": 0}
    _write(document, payload)

    body = _get(client)
    assert body["document"]["revision"]["sha"] == sha
    assert body["redacted"] is False


def test_an_account_shaped_revision_sha_is_still_masked(
    client: TestClient, document: Path
) -> None:
    """면제는 키 이름이 아니라 **값이 sha 모양일 때**다.

    ``revision.sha`` 는 고정 리비전 파일과 러너 로그에서 그대로 읽은 값이다. 키만
    보고 면제하면 그 자리에 든 것이 공개 표면으로 나간다.
    """
    payload = json.loads(json.dumps(_VALID_DOCUMENT))
    payload["revision"] = {
        "sha": "5020591501",
        "pinned": True,
        "unreadable_sessions": 0,
    }
    _write(document, payload)

    body = _get(client)
    assert body["document"]["revision"]["sha"] == "<계좌>"
    assert body["redacted"] is True


def test_every_emitted_reason_prefix_is_in_the_shared_fixture() -> None:
    """The UI matcher asserts the same file, so an unlisted prefix fails there too."""
    listed = {
        entry["prefix"]
        for entry in json.loads(_REASONS_FIXTURE.read_text(encoding="utf-8"))["reasons"]
    }
    source = _ROUTE_MODULE.read_text(encoding="utf-8")
    emitted = {
        '"days document absent"',
        'f"cannot read days document',
        'f"invalid json',
        '"invalid json: top-level value is not an object"',
        'f"unsupported schema',
        'f"schema mismatch',
    }
    for literal in emitted:
        assert literal in source, f"reason literal vanished from the route: {literal}"
    assert listed == {
        "days document absent",
        "cannot read days document",
        "invalid json",
        "schema mismatch",
        "unsupported schema",
    }


def test_the_route_imports_nothing_from_tos() -> None:
    """The reverse firewall, restated where a reader of this suite sees it."""
    for line in _ROUTE_MODULE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        assert not stripped.startswith(("import tos", "from tos ")), line
        assert not stripped.startswith(("import tos_runtime", "from tos_runtime")), line
        assert not stripped.startswith("from tos."), line


def test_the_web_tier_never_reaches_a_broker() -> None:
    """No KIS call from the web tier — the journal is the exporter's document."""
    source = _ROUTE_MODULE.read_text(encoding="utf-8").lower()
    for forbidden in ("shared.kis", "import requests", "import httpx", "aiohttp"):
        assert forbidden not in source, forbidden


def test_an_absent_document_logs_at_info_and_a_fault_at_warning(
    client: TestClient, document: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """No export yet is normal; an unreadable document is not."""
    with caplog.at_level(logging.INFO, logger=tos_days.logger.name):
        _get(client)
    assert [record.levelno for record in caplog.records] == [logging.INFO]

    caplog.clear()
    _write(document, "{not json")
    with caplog.at_level(logging.INFO, logger=tos_days.logger.name):
        _get(client)
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


def test_the_route_is_registered_on_the_app() -> None:
    """A router nobody includes is a read model nobody can read."""
    from services.dashboard.app import create_app

    paths = {route.path for route in create_app().routes}  # type: ignore[attr-defined]
    assert "/api/tos/days" in paths
    assert "/api/tos/symbols/today" in paths
    assert "/api/tos/projection" in paths


def test_the_document_lives_beside_the_symbols_export(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Both readers derive from one env var, so they cannot land on two mounts."""
    from services.dashboard.routes import tos_symbols

    projection = tmp_path / "mount" / "operator_projection.json"
    monkeypatch.setenv("TOS_OPERATOR_PROJECTION_PATH", str(projection))
    assert (
        tos_days._document_path().parent.parent
        == tos_symbols._document_path().parent.parent
    )
    assert tos_days._document_path() == projection.parent / "days" / "window.json"


def test_the_document_name_is_the_one_the_exporter_writes() -> None:
    """이 이름이 어긋나면 **정상 종료한 저녁**에 일지가 영원히 비고 정상으로 보인다.

    실패 입력: ``sts tos export-days`` 가 끝까지 돈 저녁. 내보내기는
    ``<projection>/days/window.json`` 을 쓰는데 이 라우트가
    ``days.json`` 을 열면 ``available: false`` 를 돌려주고, 화면은 «아직 거래
    일지가 없습니다» 로 그린다 — 유일하게 정상 상태와 똑같이 보이는 고장이다.

    내보내기 도구는 컨테이너에 없으므로 **문자열로** 대조한다. `tools/` 의
    상수를 import 하면 이 계층이 그 트리에 의존하게 된다.
    """
    exporter = (_REPO_ROOT / "tools" / "tos_cp3" / "day_report.py").read_text(
        encoding="utf-8"
    )
    assert f'DOCUMENT_NAME = "{tos_days._DOCUMENT_NAME}"' in exporter
    assert f'DAYS_SUBDIR = "{tos_days._DAYS_SUBDIR}"' in exporter
