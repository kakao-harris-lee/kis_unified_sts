"""``GET /api/tos/days`` — the read-only multi-day trading journal."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.dashboard.routes import tos_days

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ROUTE_MODULE = _REPO_ROOT / "services" / "dashboard" / "routes" / "tos_days.py"
_REASONS_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "tos" / "days-reasons.json"

#: The ``tos-days/1`` shape of the UX briefs K1 block, with invented values
#: (round numbers near 100,000 — this is a public repository, so no real fill,
#: price or PnL may appear here). Two strategy tenants on DIFFERENT transports
#: (the page must never sum across them), one canary and two signal-only
#: tenants; five trading days; 12-08 carries the unresolved attempt and
#: 12-09 the refused boot.
_VALID_DOCUMENT: dict[str, Any] = {
    "schema": "tos-days/1",
    "generated_at": "2026-12-09T16:05:00+09:00",
    "window": {"from": "2026-12-03", "to": "2026-12-09"},
    "revision": {"sha": "0123abcd4567", "pinned": True},
    "pnl_basis_note": "수수료·세금·슬리피지 전",
    "tenants": [
        {
            "tenant": "cp3-setup-d-stock-000660",
            "symbol": "000660",
            "label": "SK하이닉스",
            "role": "strategy",
            "transport": "KIS_MOCK",
            "days": [
                {
                    "date": "2026-12-03",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": 1,
                    "wins": 1,
                    "pnl_krw": 1500,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 1,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-04",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": 1,
                    "wins": 0,
                    "pnl_krw": -2000,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 1,
                        "R6-EXIT-TAKE-PROFIT": 0,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-07",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 0,
                    "exits": 0,
                    "round_trips": 0,
                    "wins": 0,
                    "pnl_krw": 0,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 0,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    # The unresolved day: an order out, nothing closed, one
                    # share still held, and two bars whose position value the
                    # kernel could not read.
                    "date": "2026-12-08",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 0,
                    "round_trips": 0,
                    "wins": 0,
                    "pnl_krw": 0,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 0,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 1,
                    "unresolved": [
                        {
                            "side": "BUY",
                            "qty": 1,
                            "limit_price": 100000,
                            "reason": "접수 불명 — 브로커 응답 없음",
                        }
                    ],
                    "position_absent": [{"reason": "QUANTITY_UNSETTLED", "bars": 2}],
                },
                {
                    # The refused boot: no session, so every count is null —
                    # never zero — and the exporter's sentence says why.
                    "date": "2026-12-09",
                    "boot": "refused",
                    "boot_reason": "필드 digest 불일치 — 고정 리비전과 다름",
                    "entries": None,
                    "exits": None,
                    "round_trips": None,
                    "wins": None,
                    "pnl_krw": None,
                    "pnl_has_limit_price_fallback": None,
                    "exits_by_rule": None,
                    "holding_at_close": None,
                    "unresolved": [],
                    "position_absent": [],
                },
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
            "days": [
                {
                    "date": "2026-12-03",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 2,
                    "exits": 2,
                    "round_trips": 2,
                    "wins": 1,
                    "pnl_krw": 3200,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 1,
                        "R2-EXIT-VWAP-REVERT": 1,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-04",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 0,
                    "exits": 0,
                    "round_trips": 0,
                    "wins": 0,
                    "pnl_krw": 0,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 0,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-07",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": 1,
                    "wins": 1,
                    "pnl_krw": 800,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 1,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-08",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": 1,
                    "wins": 1,
                    "pnl_krw": 1500,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 1,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-09",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": 1,
                    "wins": 0,
                    "pnl_krw": -700,
                    "pnl_has_limit_price_fallback": True,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 1,
                        "R6-EXIT-TAKE-PROFIT": 0,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 0,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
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
            "tenant": "cp3-order-path-canary",
            "symbol": "005930",
            "label": "주문 경로 카나리아",
            "role": "canary",
            "transport": "KIS_MOCK",
            "days": [
                {
                    "date": "2026-12-03",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": 1,
                    "wins": 1,
                    "pnl_krw": 100,
                    "pnl_has_limit_price_fallback": False,
                    "exits_by_rule": {
                        "R5-EXIT-STOP-LOSS": 0,
                        "R6-EXIT-TAKE-PROFIT": 0,
                        "R2-EXIT-VWAP-REVERT": 0,
                        "R3-EXIT-EOD": 1,
                    },
                    "holding_at_close": 0,
                    "unresolved": [],
                    "position_absent": [],
                },
                *[
                    {
                        "date": date,
                        "boot": "ok",
                        "boot_reason": None,
                        "entries": 0,
                        "exits": 0,
                        "round_trips": 0,
                        "wins": 0,
                        "pnl_krw": 0,
                        "pnl_has_limit_price_fallback": False,
                        "exits_by_rule": {
                            "R5-EXIT-STOP-LOSS": 0,
                            "R6-EXIT-TAKE-PROFIT": 0,
                            "R2-EXIT-VWAP-REVERT": 0,
                            "R3-EXIT-EOD": 0,
                        },
                        "holding_at_close": 0,
                        "unresolved": [],
                        "position_absent": [],
                    }
                    for date in ("2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09")
                ],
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
            "days": [
                {
                    "date": "2026-12-03",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": None,
                    "wins": None,
                    "pnl_krw": None,
                    "pnl_has_limit_price_fallback": None,
                    "exits_by_rule": None,
                    "holding_at_close": None,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-04",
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
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-07",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 2,
                    "exits": 1,
                    "round_trips": None,
                    "wins": None,
                    "pnl_krw": None,
                    "pnl_has_limit_price_fallback": None,
                    "exits_by_rule": None,
                    "holding_at_close": None,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-08",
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
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    "date": "2026-12-09",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 1,
                    "round_trips": None,
                    "wins": None,
                    "pnl_krw": None,
                    "pnl_has_limit_price_fallback": None,
                    "exits_by_rule": None,
                    "holding_at_close": None,
                    "unresolved": [],
                    "position_absent": [],
                },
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
            "days": [
                {
                    "date": "2026-12-03",
                    "boot": "ok",
                    "boot_reason": None,
                    "entries": 1,
                    "exits": 0,
                    "round_trips": None,
                    "wins": None,
                    "pnl_krw": None,
                    "pnl_has_limit_price_fallback": None,
                    "exits_by_rule": None,
                    "holding_at_close": None,
                    "unresolved": [],
                    "position_absent": [],
                },
                {
                    # A day the tenant never ran — distinct from a day it ran
                    # and traded nothing.
                    "date": "2026-12-04",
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
                    "unresolved": [],
                    "position_absent": [],
                },
                *[
                    {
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
                        "unresolved": [],
                        "position_absent": [],
                    }
                    for date in ("2026-12-07", "2026-12-08", "2026-12-09")
                ],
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
    return directory / "days.json"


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
    assert served["revision"] == {"sha": "0123abcd4567", "pinned": True}
    assert served["pnl_basis_note"] == "수수료·세금·슬리피지 전"
    assert body["age_seconds"] is not None and body["age_seconds"] >= 0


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


def test_a_refused_boot_serves_nulls_not_zeros(
    client: TestClient, document: Path
) -> None:
    """부팅 거부일의 ``null`` 을 ``0`` 으로 복사하면 «거래하고 본전» 이라는 거짓말이 된다."""
    _write(document, _VALID_DOCUMENT)
    day = _get(client)["document"]["tenants"][0]["days"][4]
    assert day["boot"] == "refused"
    assert day["boot_reason"] == "필드 digest 불일치 — 고정 리비전과 다름"
    assert day["entries"] is None
    assert day["pnl_krw"] is None
    assert day["holding_at_close"] is None


def test_the_tenant_totals_reach_the_body(client: TestClient, document: Path) -> None:
    """합계는 납품업체가 계산한 값을 그대로 옮긴다 — 이 계층은 다시 세지 않는다."""
    _write(document, _VALID_DOCUMENT)
    tenants = _get(client)["document"]["tenants"]
    assert tenants[0]["totals"] == {
        "round_trips": 2,
        "wins": 1,
        "pnl_krw": -500,
        "days_clean": 3,
        "days_total": 5,
    }
    # A signal-only tenant has no round trip to sum — null, never zero.
    assert tenants[3]["totals"]["round_trips"] is None
    assert tenants[3]["totals"]["pnl_krw"] is None


def test_no_host_path_reaches_the_body(client: TestClient, document: Path) -> None:
    """The exporter emits none, and nothing here adds one back."""
    _write(document, _VALID_DOCUMENT)
    assert "/home/deploy" not in json.dumps(_get(client))
    assert str(document) not in json.dumps(_get(client))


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
    assert tos_days._document_path() == projection.parent / "days" / "days.json"
