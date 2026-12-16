"""DR-0007 E3 — the fill observer emits ``EXPIRED`` for a DAY order whose day ended (#1348)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from tos.engine.records import EgressResultPayload
from tos.engine.vocabulary import EgressResultKind, ResultDisposition
from tos_runtime.evidence.store import SqliteEvidenceStore
from tos_runtime.posttrade.fill_ack_date_recovery import (
    FILL_OBSERVER_ACK_DATE_RECOVERY_KIND,
    RECOVERED,
)
from tos_runtime.posttrade.fill_observer import (
    FILL_OBSERVED_KIND,
    FILL_OBSERVER_DAY_ORDER_NOT_VISIBLE_KIND,
    FillObserverConfig,
    KisMockFillObserver,
)
from tos_runtime.recon.ports import WitnessScope
from tos_runtime.recon.witness_kis import KisOrderRow
from tos_runtime.time.sources import ProcessMonotonicSource

from ..evidence.conftest import FixedKeyProvider

_ACCOUNT = "5000000001"
_INSTRUMENT = "005930"
_TODAY = "20261209"
_LAPSED_DAY = "20261207"
_ODNO = "0000004470"
_ATTEMPT = "attempt-expiry-1"
_QTY = Decimal(1)


def _config(*, day_order_expiry: bool) -> FillObserverConfig:
    return FillObserverConfig(
        witness_fields={},
        poll_interval_ms=1,
        overdue_after_ms=600_000,
        finality_retry_interval_ms=60_000,
        prior_day_poll_interval_ms=60_000,
        poll_deadline_ms=10_000,
        witness_request_timeout_s=2.0,
        release_snapshot_max_age_ms=60_000,
        ack_date_recovery_lookback_trading_days=5,
        day_order_expiry=day_order_expiry,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteEvidenceStore]:
    instance = SqliteEvidenceStore(
        tmp_path / "evidence.sqlite3", key_provider=FixedKeyProvider()
    )
    instance.append(
        {
            "attempt_id": _ATTEMPT,
            "instrument_key": {"account": _ACCOUNT, "instrument": _INSTRUMENT},
            "egress_result_kind": "ACK",
            "broker_execution_id": _ODNO,
            "trading_date": _LAPSED_DAY,
        },
        kind="EGRESS_RESULT_CONSUMED",
        record_class="EGRESS_RESULT_CONSUMED",
    )
    instance.append(
        {"send_seal": {"attempt_id": _ATTEMPT, "outbound_quantity": str(_QTY)}},
        kind="SEND_SEALED",
        record_class="SEND_SEALED",
    )
    yield instance
    instance.close()


def _unfilled_row(**overrides: object) -> KisOrderRow:
    """The measured prior-day shape: 주문 1 · 체결 0 · 잔여 1 · 거부 0 · 취소 아님."""
    row: dict[str, object] = {
        "ord_dt": _LAPSED_DAY,
        "odno": _ODNO,
        "orgn_odno": "0000000000",
        "pdno": _INSTRUMENT,
        "ord_qty": "1",
        "tot_ccld_qty": "0",
        "rmn_qty": "1",
        "rjct_qty": "0",
        "cncl_yn": "N",
    }
    row.update(overrides)
    return KisOrderRow.from_wire(row)


class _Broker:
    def __init__(self, rows: tuple[KisOrderRow, ...]) -> None:
        self._rows = rows

    def order_rows(
        self,
        scope: WitnessScope,
        *,
        inquiry_date: str | None = None,
        deadline_expired: Callable[[], bool] | None = None,
    ) -> tuple[str, tuple[KisOrderRow, ...]]:
        del scope, deadline_expired
        date = inquiry_date or _LAPSED_DAY
        return date, tuple(row for row in self._rows if row.ord_dt == date)


class _Engine:
    def __init__(self) -> None:
        self.payloads: list[EgressResultPayload] = []

    def __call__(self, payload: EgressResultPayload) -> ResultDisposition:
        self.payloads.append(payload)
        return ResultDisposition.APPLIED


def _observer(
    store: SqliteEvidenceStore,
    rows: tuple[KisOrderRow, ...],
    engine: _Engine,
    *,
    day_order_expiry: bool = True,
    today: str | None = _TODAY,
) -> KisMockFillObserver:
    return KisMockFillObserver(
        config=_config(day_order_expiry=day_order_expiry),
        orders=_Broker(rows),
        evidence_store=store,
        result_sink=engine,
        reproject=lambda _payload: True,
        release_committed=lambda _attempt: False,
        engine_holds=lambda _attempt: True,
        today=lambda: today,
        monotonic=ProcessMonotonicSource(),
        account=_ACCOUNT,
        instrument=_INSTRUMENT,
        trading_dates_back=lambda _count: (_LAPSED_DAY, _TODAY),
    )


def _rows_of_kind(store: SqliteEvidenceStore, kind: str) -> list[dict[str, Any]]:
    return [
        json.loads(payload_json)["payload"]
        for (payload_json,) in store.connection.execute(
            "SELECT payload_json FROM entries WHERE kind = ? ORDER BY seq ASC", (kind,)
        )
    ]


def test_a_prior_day_unfilled_order_is_emitted_as_expired_without_quantities(
    store: SqliteEvidenceStore,
) -> None:
    """The kernel refuses a fill magnitude on a non-execution kind; the kind carries the zero."""
    engine = _Engine()

    report = _observer(store, (_unfilled_row(),), engine).poll_once()

    assert [payload.kind for payload in engine.payloads] == [EgressResultKind.EXPIRED]
    assert engine.payloads[0].filled_quantity is None
    assert engine.payloads[0].remaining_quantity is None
    assert engine.payloads[0].trading_date == _LAPSED_DAY
    assert report.emitted == (
        (_ATTEMPT, EgressResultKind.EXPIRED, ResultDisposition.APPLIED),
    )
    observed = _rows_of_kind(store, FILL_OBSERVED_KIND)
    assert [row["kind"] for row in observed] == ["EXPIRED"]
    assert observed[0]["reason"] == "day_order_lapsed"


def test_the_same_row_on_its_own_trading_date_emits_nothing(
    store: SqliteEvidenceStore,
) -> None:
    engine = _Engine()

    _observer(store, (_unfilled_row(),), engine, today=_LAPSED_DAY).poll_once()

    assert engine.payloads == []


def test_an_attempt_whose_date_was_recovered_is_not_closed(
    tmp_path: Path,
) -> None:
    """#1096 recovery can land on somebody else's row — its «체결 0» is not about this order."""
    recovered = SqliteEvidenceStore(
        tmp_path / "recovered.sqlite3", key_provider=FixedKeyProvider()
    )
    recovered.append(
        {
            "attempt_id": _ATTEMPT,
            "instrument_key": {"account": _ACCOUNT, "instrument": _INSTRUMENT},
            "egress_result_kind": "ACK",
            "broker_execution_id": _ODNO,
        },
        kind="EGRESS_RESULT_CONSUMED",
        record_class="EGRESS_RESULT_CONSUMED",
    )
    recovered.append(
        {"send_seal": {"attempt_id": _ATTEMPT, "outbound_quantity": str(_QTY)}},
        kind="SEND_SEALED",
        record_class="SEND_SEALED",
    )
    recovered.append(
        {
            "attempt_id": _ATTEMPT,
            "trading_date": _LAPSED_DAY,
            "outcome": RECOVERED,
        },
        kind=FILL_OBSERVER_ACK_DATE_RECOVERY_KIND,
        record_class=FILL_OBSERVER_ACK_DATE_RECOVERY_KIND,
    )
    engine = _Engine()
    try:
        observer = _observer(recovered, (_unfilled_row(),), engine)
        observer.poll_once()
    finally:
        recovered.close()

    assert engine.payloads == []


def test_without_a_trusted_trading_date_nothing_is_closed(
    store: SqliteEvidenceStore,
) -> None:
    engine = _Engine()

    _observer(store, (_unfilled_row(),), engine, today=None).poll_once()

    assert engine.payloads == []


def test_with_the_key_off_the_observer_behaves_as_it_does_today(
    store: SqliteEvidenceStore,
) -> None:
    engine = _Engine()

    _observer(store, (_unfilled_row(),), engine, day_order_expiry=False).poll_once()

    assert engine.payloads == []
    assert _rows_of_kind(store, FILL_OBSERVER_DAY_ORDER_NOT_VISIBLE_KIND) == []


def test_a_recorded_expiry_is_not_emitted_again_after_a_restart(
    store: SqliteEvidenceStore,
) -> None:
    """A second ``EXPIRED`` would be a second inbox event, so the leaf would replay differently."""
    engine = _Engine()
    _observer(store, (_unfilled_row(),), engine).poll_once()
    assert [payload.kind for payload in engine.payloads] == [EgressResultKind.EXPIRED]
    store.append(
        {
            "attempt_id": _ATTEMPT,
            "instrument_key": {"account": _ACCOUNT, "instrument": _INSTRUMENT},
            "egress_result_kind": "EXPIRED",
            "broker_execution_id": _ODNO,
            "trading_date": _LAPSED_DAY,
        },
        kind="EGRESS_RESULT_CONSUMED",
        record_class="EGRESS_RESULT_CONSUMED",
    )

    _observer(store, (_unfilled_row(),), engine).poll_once()

    assert [payload.kind for payload in engine.payloads] == [EgressResultKind.EXPIRED]


def test_a_complete_prior_day_read_with_no_row_records_why_it_could_not_close(
    store: SqliteEvidenceStore,
) -> None:
    """#1348: 89 successful reads left no trace, so «미체결» and «행 없음» could not be told"""
    engine = _Engine()

    _observer(store, (), engine).poll_once()
    _observer(store, (), engine).poll_once()

    assert engine.payloads == []
    assert _rows_of_kind(store, FILL_OBSERVER_DAY_ORDER_NOT_VISIBLE_KIND) == [
        {
            "attempt_id": _ATTEMPT,
            "broker_execution_id": _ODNO,
            "trading_date": _LAPSED_DAY,
        }
    ]
