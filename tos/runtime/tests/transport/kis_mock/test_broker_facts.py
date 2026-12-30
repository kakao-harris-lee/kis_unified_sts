"""``KisMockBrokerFacts`` — item 12's GET-only mock account / tradability source (PR-3a)."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs

import pytest
import yaml
from tos_runtime.compose._broker_facts_wiring import BrokerFactsWiring
from tos_runtime.transport.kis_mock.broker_facts import (
    BROKER_FACTS_OBSERVED_KIND,
    BrokerFactsConfigError,
    KisMockBrokerFacts,
    load_broker_facts_config,
)
from tos_runtime.transport.kis_mock.client import KisMockClientError, RawResponse
from tos_runtime.transport.kis_mock.token import TokenStale

_REPO_ROOT = Path(__file__).resolve().parents[5]
_SHIPPED = _REPO_ROOT / "config/tos_runtime/cp3-setup-d-stock-005930/broker_facts.yaml"
_ACCOUNT = "12345678-01"
_OK_BALANCE = {"rt_cd": "0", "msg1": "ok", "output1": [], "output2": [{}]}


def _quote(flag: object) -> dict[str, Any]:
    return {"rt_cd": "0", "output": {"temp_stop_yn": flag, "stck_prpr": "271500"}}


class _Client:
    """Answers by TR id from a scripted queue; records every GET. ``on_call`` runs per GET"""

    def __init__(self, on_call: Any = None, **by_tr: list[object]) -> None:
        self._by_tr = {k: list(v) for k, v in by_tr.items()}
        self.calls: list[dict[str, Any]] = []
        self.on_call = on_call

    def get_quote(
        self,
        tr_id: str,
        query: str,
        *,
        access_token: str,  # noqa: ARG002
        app_key: bytes,  # noqa: ARG002
        app_secret: bytes,  # noqa: ARG002
        path: str,
    ) -> RawResponse:
        self.calls.append({"tr_id": tr_id, "query": parse_qs(query), "path": path})
        if self.on_call is not None:
            self.on_call()
        nxt = self._by_tr[tr_id].pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        assert isinstance(nxt, dict)
        return RawResponse(status=200, json=nxt, text=json.dumps(nxt))


class _Credentials:
    def app_key(self) -> bytes:
        return b"key"

    def app_secret(self) -> bytes:
        return b"secret"


class _Session:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error

    def ensure_token_string(self) -> str:
        if self._error is not None:
            raise self._error
        return "token"

    @contextmanager
    def app_credentials(self) -> Iterator[_Credentials]:
        yield _Credentials()


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000

    def now_ms(self) -> int:
        return self.now


class _Sink:
    def __init__(self) -> None:
        self.rows: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, kind: str, fields: Mapping[str, Any]) -> None:
        self.rows.append((kind, dict(fields)))


def _facts(
    client: _Client,
    *,
    session: _Session | None = None,
    account: str = _ACCOUNT,
) -> tuple[KisMockBrokerFacts, _Clock, _Sink]:
    clock, sink = _Clock(), _Sink()
    facts = KisMockBrokerFacts(
        config=load_broker_facts_config(_SHIPPED),
        client=client,
        credential_session=session or _Session(),  # type: ignore[arg-type]
        monotonic=clock,
        evidence_sink=sink,
        account=account,
        instrument="005930",
    )
    return facts, clock, sink


def test_two_good_answers_make_all_three_facts_current() -> None:
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    assert facts.account_facts_current(opens_new_risk=False) is True
    assert facts.tradability_facts_current() is True
    assert facts.generation_current() is True
    assert [c["tr_id"] for c in client.calls] == ["VTTC8434R", "FHKST01010100"]
    assert [kind for kind, _ in sink.rows] == [BROKER_FACTS_OBSERVED_KIND]
    balance, quote = client.calls
    assert balance["query"]["CANO"] == ["12345678"]
    assert balance["query"]["ACNT_PRDT_CD"] == ["01"]
    assert balance["path"] == "/uapi/domestic-stock/v1/trading/inquire-balance"
    assert quote["query"] == {
        "FID_COND_MRKT_DIV_CODE": ["J"],
        "FID_INPUT_ISCD": ["005930"],
    }


def test_the_evidence_row_carries_no_account_number_or_secret() -> None:
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    facts.refresh()
    text = json.dumps(sink.rows)
    for secret in ("12345678", "token", "key", "secret"):
        assert secret not in text.replace("tradable", "").replace("quote_tr_id", "")


def test_a_halted_instrument_is_not_tradable() -> None:
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[_quote("Y")])
    facts, _, _ = _facts(client)
    assert facts.tradability_facts_current() is False
    assert facts.account_facts_current(opens_new_risk=False) is True


@pytest.mark.parametrize(
    ("balance", "quote", "account", "tradable", "generation"),
    [
        ({"rt_cd": "1", "msg1": "no"}, _quote("N"), False, True, False),
        (_OK_BALANCE, _quote(None), True, None, False),
        (_OK_BALANCE, {"rt_cd": "1"}, True, None, False),
        (KisMockClientError("down"), _quote("N"), False, None, False),
    ],
)
def test_a_failed_or_unparseable_answer_is_never_current(
    balance: object,
    quote: object,
    account: bool,
    tradable: bool | None,
    generation: bool,
) -> None:
    client = _Client(VTTC8434R=[balance], FHKST01010100=[quote])
    facts, _, _ = _facts(client)
    assert facts.account_facts_current(opens_new_risk=False) is account
    assert facts.tradability_facts_current() is tradable
    assert facts.generation_current() is generation


def test_a_stale_token_is_no_facts_at_all() -> None:
    facts, _, sink = _facts(_Client(), session=_Session(TokenStale("cooldown")))
    assert facts.account_facts_current(opens_new_risk=False) is False
    assert facts.tradability_facts_current() is None
    assert facts.generation_current() is False
    assert sink.rows[0][1]["reason"] == "TokenStale"


def test_an_unexpected_exception_is_no_facts_and_never_escapes() -> None:
    """#932 review LOW 3: an exception nobody listed (here from the token step) used to escape"""
    facts, _, sink = _facts(_Client(), session=_Session(RuntimeError("surprise")))
    assert facts.account_facts_current(opens_new_risk=False) is False
    assert facts.generation_current() is False
    assert sink.rows[0][1]["reason"] == "RuntimeError"


def test_a_failure_after_the_account_read_resets_the_account_fact_too() -> None:
    """The first GET succeeded, the second raised: both facts are dropped, not half kept."""
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[ValueError("bad body")])
    facts, _, sink = _facts(client)
    assert facts.account_facts_current(opens_new_risk=False) is False
    assert facts.tradability_facts_current() is None
    assert sink.rows[0][1]["reason"] == "ValueError"


_CANARY = "Bearer canary-0f3a91 CANO=88888888"


@pytest.mark.parametrize(
    ("balance", "quote", "reason"),
    [
        (
            {"rt_cd": {"authorization": _CANARY, "CANO": "88888888"}},
            _quote("N"),
            "balance_rt_cd_not_ok",
        ),
        (_OK_BALANCE, _quote(_CANARY), "temp_stop_yn_unrecognized"),
    ],
)
def test_no_response_value_reaches_the_evidence_reason(
    balance: object, quote: object, reason: str
) -> None:
    """#932 Codex r1 MEDIUM: reasons are fixed categories. Before, ``rt_cd`` and"""
    client = _Client(VTTC8434R=[balance], FHKST01010100=[quote])
    facts, _, sink = _facts(client)
    facts.refresh()
    row = json.dumps(sink.rows)
    assert sink.rows[0][1]["reason"] == reason
    assert "canary-0f3a91" not in row
    assert "authorization" not in row


def test_reads_that_together_outlast_max_age_are_not_handed_out() -> None:
    """#932 Codex r1 MEDIUM: max_age_ms 30000, each GET 16000 ms. The observation is stamped"""
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[_quote("N")])
    facts, clock, _ = _facts(client)

    def _slow() -> None:
        clock.now += 16_000

    client.on_call = _slow
    assert facts.account_facts_current(opens_new_risk=False) is None
    assert [c["tr_id"] for c in client.calls] == ["VTTC8434R", "FHKST01010100"]


def test_reads_that_finish_inside_max_age_are_current() -> None:
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[_quote("N")])
    facts, clock, _ = _facts(client)

    def _slow() -> None:
        clock.now += 15_000

    client.on_call = _slow
    assert facts.account_facts_current(opens_new_risk=False) is True


def test_the_balance_read_uses_the_same_account_split_as_the_order() -> None:
    """#932 Codex r1 HIGH: one parser for both — an undashed 10-digit account splits the same."""
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[_quote("N")])
    facts, _, _ = _facts(client, account="8888888801")
    assert facts.account_facts_current(opens_new_risk=False) is True
    assert client.calls[0]["query"]["CANO"] == ["88888888"]
    assert client.calls[0]["query"]["ACNT_PRDT_CD"] == ["01"]


def test_an_account_that_is_not_ten_digits_is_refused_without_a_balance_get() -> None:
    client = _Client(FHKST01010100=[_quote("N")])
    facts, _, _ = _facts(client, account="1234")
    assert facts.account_facts_current(opens_new_risk=False) is False
    assert [c["tr_id"] for c in client.calls] == ["FHKST01010100"]


def test_an_observation_past_max_age_is_refreshed_before_use() -> None:
    client = _Client(
        VTTC8434R=[_OK_BALANCE, {"rt_cd": "1"}],
        FHKST01010100=[_quote("N"), _quote("N")],
    )
    facts, clock, _ = _facts(client)
    assert facts.account_facts_current(opens_new_risk=False) is True
    clock.now += 30_000
    assert facts.account_facts_current(opens_new_risk=False) is True
    assert len(client.calls) == 2
    clock.now += 1
    assert facts.account_facts_current(opens_new_risk=False) is False
    assert len(client.calls) == 4


def test_the_shipped_config_names_the_official_trs() -> None:
    config = load_broker_facts_config(_SHIPPED)
    assert (config.balance_tr_id, config.quote_tr_id) == ("VTTC8434R", "FHKST01010100")
    assert config.quote_market_div_code == "J"


@pytest.mark.parametrize(
    ("update", "why"),
    [
        ({"balance_tr_id": "TTTC8434R"}, "not a 모의"),
        ({"balance_path": "uapi/x"}, "must start with"),
        ({"max_age_ms": 0}, "positive int"),
        ({"balance_params": {"CANO": "1"}}, "CANO/ACNT_PRDT_CD"),
        ({"balance_params": {"X": 1}}, "strings to strings"),
        ({"extra": 1}, "exactly the keys"),
        ({"quote_tr_id": "TBD"}, "placeholder"),
        ({"balance_params": {"INQR_DVSN": "TBD"}}, "placeholder"),
    ],
)
def test_each_malformed_config_is_refused(
    tmp_path: Path, update: dict[str, Any], why: str
) -> None:
    raw = yaml.safe_load(_SHIPPED.read_text(encoding="utf-8"))
    raw.update(update)
    path = tmp_path / "broker_facts.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(BrokerFactsConfigError, match=why):
        load_broker_facts_config(path)


def test_an_absent_config_is_refused(tmp_path: Path) -> None:
    with pytest.raises(BrokerFactsConfigError, match="cannot be read"):
        load_broker_facts_config(tmp_path / "broker_facts.yaml")


_RATE_LIMITED = {
    "rt_cd": "1",
    "msg_cd": "EGW00201",
    "msg1": "초당 거래건수를 초과하였습니다.",
}


def test_a_refused_balance_records_the_brokers_own_fault_code() -> None:
    """#1161: `balance_rt_cd_not_ok` alone cannot tell EGW00201 from any other refusal."""
    client = _Client(VTTC8434R=[_RATE_LIMITED], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    facts.refresh()
    row = sink.rows[0][1]
    assert row["reason"] == "balance_rt_cd_not_ok"
    assert row["balance_msg_cd"] == "EGW00201"
    assert row["balance_msg1"] == "초당 거래건수를 초과하였습니다."
    assert row["account_ok"] is False


_LEDGER_LIMITED = {
    "rt_cd": "1",
    "msg_cd": "EGW00215",
    "msg1": "원장에서 허용 가능한 초당 거래건수를 초과하였습니다.",
}


def test_egw00215_is_recorded_and_retried_exactly_like_egw00201() -> None:
    """#1169: EGW00215 is the mock ACCOUNT ledger's per-second limit, a bucket of its own —"""
    client = _Client(
        VTTC8434R=[_LEDGER_LIMITED, _OK_BALANCE],
        FHKST01010100=[_quote("N"), _quote("N")],
    )
    facts, _, sink = _facts(client)

    refused = facts.refresh()
    assert refused.account_ok is False
    row = sink.rows[0][1]
    assert row["reason"] == "balance_rt_cd_not_ok"
    assert row["balance_msg_cd"] == "EGW00215"

    assert facts.refresh().account_ok is True, "the next cycle simply asks again"


def test_a_refusal_the_broker_did_not_explain_records_only_the_reason() -> None:
    client = _Client(VTTC8434R=[{"rt_cd": "1"}], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    facts.refresh()
    row = sink.rows[0][1]
    assert row["reason"] == "balance_rt_cd_not_ok"
    assert "balance_msg_cd" not in row
    assert "balance_msg1" not in row


def test_an_accepted_balance_records_no_fault_fields() -> None:
    client = _Client(VTTC8434R=[_OK_BALANCE], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    facts.refresh()
    row = sink.rows[0][1]
    assert row["reason"] == "ok"
    assert "balance_msg_cd" not in row
    assert "balance_msg1" not in row


def test_a_long_fault_message_is_truncated_like_a_5xx_body_is() -> None:
    """#1155 set the 200-char bound for transport faults; a refusal uses the same one."""
    client = _Client(
        VTTC8434R=[{"rt_cd": "1", "msg_cd": "E" * 500, "msg1": "x" * 500}],
        FHKST01010100=[_quote("N")],
    )
    facts, _, sink = _facts(client)
    facts.refresh()
    row = sink.rows[0][1]
    assert len(row["balance_msg_cd"]) == 200
    assert len(row["balance_msg1"]) == 200


def _balance_holding(**row: Any) -> dict[str, Any]:
    return {"rt_cd": "0", "msg1": "ok", "output1": [row], "output2": [{}]}


def test_a_holding_this_ledger_does_not_know_refuses_the_open_but_not_the_close() -> (
    None
):
    """#1243: 11-17~11-19 005930 — the broker held more than the ledger's entry quantity."""
    client = _Client(
        VTTC8434R=[_balance_holding(pdno="005930", hldg_qty="1")],
        FHKST01010100=[_quote("N")],
    )
    facts, _, sink = _facts(client)
    assert facts.account_facts_current(opens_new_risk=True) is False
    assert facts.account_facts_current(opens_new_risk=False) is True
    assert sink.rows[0][1]["open_refusal"] == "balance_holds_unledgered_position"


@pytest.mark.parametrize(
    "row", [{"pdno": "005930"}, {"pdno": "005930", "hldg_qty": ""}]
)
def test_a_quantity_cell_that_is_not_a_quantity_refuses_the_open(
    row: dict[str, Any],
) -> None:
    client = _Client(VTTC8434R=[_balance_holding(**row)], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    assert facts.account_facts_current(opens_new_risk=True) is False
    assert sink.rows[0][1]["open_refusal"] == "balance_quantity_unreadable"


@pytest.mark.parametrize(
    "row", [{"pdno": "000660", "hldg_qty": "7"}, {"pdno": "005930", "hldg_qty": "0"}]
)
def test_another_symbol_and_a_zero_row_leave_the_open_admitted(
    row: dict[str, Any],
) -> None:
    client = _Client(VTTC8434R=[_balance_holding(**row)], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    assert facts.account_facts_current(opens_new_risk=True) is True
    assert sink.rows[0][1]["open_refusal"] is None


def test_an_unreadable_account_number_records_no_fault_fields() -> None:
    client = _Client(VTTC8434R=[], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client, account="not-a-kis-account")
    facts.refresh()
    row = sink.rows[0][1]
    assert row["reason"] == "account_not_kis_8_2"
    assert "balance_msg_cd" not in row


def _balance_gets(client: _Client) -> int:
    return [call["tr_id"] for call in client.calls].count("VTTC8434R")


def test_a_close_reads_the_refused_balance_once_more() -> None:
    """#1546: 12-29 10:21 005930 — one EGW00215 on the exit's balance read threw that bar's"""
    client = _Client(
        VTTC8434R=[_LEDGER_LIMITED, _OK_BALANCE],
        FHKST01010100=[_quote("N"), _quote("N")],
    )
    facts, _, sink = _facts(client)
    assert facts.generation_current(closes_position=True) is True
    assert (
        facts.account_facts_current(opens_new_risk=False, closes_position=True) is True
    )
    assert _balance_gets(client) == 2
    assert [row["reason"] for _, row in sink.rows] == [
        "balance_rt_cd_not_ok",
        "ok",
    ]


def test_a_close_refused_twice_stays_refused_without_a_third_read() -> None:
    client = _Client(
        VTTC8434R=[_LEDGER_LIMITED, _LEDGER_LIMITED],
        FHKST01010100=[_quote("N"), _quote("N")],
    )
    facts, _, sink = _facts(client)
    assert facts.generation_current(closes_position=True) is False
    assert (
        facts.account_facts_current(opens_new_risk=False, closes_position=True) is False
    )
    assert _balance_gets(client) == 2
    assert len(sink.rows) == 2


def test_an_entry_does_not_read_the_refused_balance_again() -> None:
    client = _Client(VTTC8434R=[_LEDGER_LIMITED], FHKST01010100=[_quote("N")])
    facts, _, sink = _facts(client)
    assert facts.account_facts_current(opens_new_risk=True) is False
    assert _balance_gets(client) == 1
    assert len(sink.rows) == 1


def test_a_close_whose_balance_read_raised_is_not_read_again() -> None:
    """Only a refusal the broker answered is read again — a transport fault is not (#1546)."""
    client = _Client(
        VTTC8434R=[KisMockClientError("down")], FHKST01010100=[_quote("N")]
    )
    facts, _, sink = _facts(client)
    assert facts.generation_current(closes_position=True) is False
    assert _balance_gets(client) == 1
    assert [row["reason"] for _, row in sink.rows] == ["KisMockClientError"]


@pytest.mark.parametrize(
    ("position_effect", "balance_gets"),
    [("CLOSE", 2), ("OPEN", 1), (None, 1)],
)
def test_the_generation_reader_read_first_asks_again_only_for_a_close(
    position_effect: str | None, balance_gets: int
) -> None:
    """``compose/context.py`` reads ``generation`` before the other two, so all three readers"""
    client = _Client(
        VTTC8434R=[_LEDGER_LIMITED, _OK_BALANCE],
        FHKST01010100=[_quote("N"), _quote("N")],
    )
    facts, _, _ = _facts(client)
    wiring = BrokerFactsWiring()
    wiring.enabled = True
    wiring.source = facts
    arm = (
        None
        if position_effect is None
        else SimpleNamespace(position_effect=position_effect)
    )
    stage = SimpleNamespace(attempt=arm)
    generation = wiring.generation(construction_stage=stage)  # type: ignore[arg-type]
    account = wiring.account(lambda: None, construction_stage=stage)  # type: ignore[arg-type]
    closes = position_effect == "CLOSE"
    assert generation() is closes
    assert account() is closes
    assert _balance_gets(client) == balance_gets
