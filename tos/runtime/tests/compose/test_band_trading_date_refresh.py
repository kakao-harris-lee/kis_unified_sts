"""The band's own trading-date reads, on the real trusted-time stack (issue #1367)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tos.time import HealthState
from tos.venue import InstrumentRouteFields
from tos.workload import RuntimeIdentity
from tos_runtime.calendar.config import load_calendar_config
from tos_runtime.compose._session_wiring import (
    build_refreshing_trading_date_reader,
    build_session_facts_owner,
)
from tos_runtime.evidence.store import SqliteEvidenceStore
from tos_runtime.time.service import TrustworthyTimeService
from tos_runtime.venue.band_journal import (
    ProducerJournalBandReader,
    ProducerJournalBandSource,
)
from tos_runtime.venue.config import load_venue_constraint_policy
from tos_runtime.venue.service import VenueConstraintService

from ..venue._documents import (
    PVL_A05610_BASIS,
    PVL_A05610_LOWER,
    PVL_A05610_UPPER,
    SCHEME,
    producer_journal_band_source_runtime_extra,
    venue_policy_yaml,
    write_fixture_venue_policy,
)
from .test_egress_trading_date import (
    _CALENDAR_YAML,
    _FRESHNESS_AGE_MS,
    _MONDAY_10_00_KST_UNIX_MS,
    _STOCK_CLASS,
    _TRADING_DATE,
    _CountingEvidence,
    _FakeMonotonic,
    _key_provider,
    _time_config,
    _TrackingReferenceReader,
)

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_INSTRUMENT = "005380"
_LOWER, _UPPER = 98_746, 115_918

_BOOT_AGE_MS = 1158
"""The 2026-12-10 005380 measurement from issue #1367: the snapshot's age at the boot read."""


class _BandSink:
    """The ``EvidenceRecorder`` the band reader writes its ``VENUE_BAND_OBSERVED`` rows to."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, kind: str, fields: Any) -> None:
        self.rows.append((kind, dict(fields)))

    def only(self) -> dict[str, Any]:
        assert len(self.rows) == 1, self.rows
        kind, fields = self.rows[0]
        assert kind == "VENUE_BAND_OBSERVED"
        return fields

    def outcomes(self) -> list[tuple[str, Any]]:
        return [(fields["outcome"], fields.get("reason")) for _, fields in self.rows]


def _journal_line(*, trading_date: str = _TRADING_DATE) -> bytes:
    """One ``cp3-band/1`` line carrying the P-VL ``A05610`` measurement."""
    return (
        json.dumps(
            {
                "kind": "cp3-band/1",
                "source_id": "tos-cp3-live/0.1.0",
                "instrument": _INSTRUMENT,
                "trading_date": trading_date,
                "tr_id": "FHKST01010100",
                "upper": PVL_A05610_UPPER,
                "lower": PVL_A05610_LOWER,
                "basis": PVL_A05610_BASIS,
                "raw_payload_digest": "c" * 64,
                "producer_continuity_id": "band-probe/1",
                "as_of_ms": 1_760_577_960_000,
            }
        ).encode("utf-8")
        + b"\n"
    )


class _Stack:
    """One boot's worth of the real objects the band's trading-date read is composed from."""

    def __init__(self, tmp_path: Path) -> None:
        (tmp_path / "calendar.yaml").write_text(_CALENDAR_YAML, encoding="utf-8")
        calendar = load_calendar_config(tmp_path / "calendar.yaml")
        self.tmp_path = tmp_path
        self.monotonic = _FakeMonotonic()
        self.reference = _TrackingReferenceReader(
            self.monotonic, _MONDAY_10_00_KST_UNIX_MS
        )
        self.time_evidence = _CountingEvidence()
        self.time_service = TrustworthyTimeService(
            monotonic=self.monotonic,
            references=(self.reference,),
            config=_time_config(),
            identity=RuntimeIdentity(
                cell_id="cell-band-date",
                runtime_generation=0,
                process_nonce="nonce-band-date",
                code_digest="digest-band-date",
            ),
            evidence=self.time_evidence,
        )
        self.time_service.start()
        self.time_service.evaluate()
        self.monotonic.advance(1)
        self.time_service.evaluate()
        assert self.time_service.health_state is HealthState.TRUSTED

        self.store = SqliteEvidenceStore(
            tmp_path / "evidence.sqlite3", key_provider=_key_provider()
        )
        owner = build_session_facts_owner(
            config_dir=tmp_path,
            calendar=calendar,
            wall_clock=None,
            evidence_store=self.store,
            time_config=_time_config(),
            time_service=self.time_service,
            tick_generation_reader=lambda: 1,
        )
        self.plain_reader = lambda: owner.trading_date_now(_STOCK_CLASS)
        self.band_reader_date = build_refreshing_trading_date_reader(
            self.plain_reader, time_service=self.time_service
        )

    def venue(self, date_reader: Any) -> tuple[VenueConstraintService, _BandSink]:
        """Construct the governed service over a REAL producer-journal reader — the boot read"""
        journal = self.tmp_path / "band.jsonl"
        journal.write_bytes(_journal_line())
        path = write_fixture_venue_policy(
            self.tmp_path,
            venue_policy_yaml(
                instrument=_INSTRUMENT,
                instrument_class=_STOCK_CLASS,
                price_min="null",
                price_max="null",
                tick_size="2",
                min_quantity="1",
                max_quantity="10",
                runtime_extra=producer_journal_band_source_runtime_extra(
                    instrument=_INSTRUMENT, band_journal_path=str(journal)
                ),
            ),
        )
        loaded = load_venue_constraint_policy(path, scheme=SCHEME)
        assert isinstance(loaded.band_source, ProducerJournalBandSource)
        sink = _BandSink()
        reader = ProducerJournalBandReader(
            band_source=loaded.band_source,
            monotonic=self.monotonic,
            evidence_sink=sink,
            trading_date_reader=date_reader,
            tick_size=loaded.policy.shape_constraints.tick_size,
        )
        service = VenueConstraintService(
            loaded_policy=loaded,
            scheme=SCHEME,
            session_phase_reader=lambda: "CONTINUOUS",
            tick_generation_reader=lambda: 1,
            evidence_store=self.store,
            environment_label="test-env",
            route_fields=InstrumentRouteFields(),
            broker_capability_profile_version=None,
            broker_capability_profile_digest=None,
            activated_member_digest="fixture-activation-digest",
            band_reader=reader.read,
            trading_date_reader=date_reader,
        )
        return service, sink

    def close(self) -> None:
        self.store.close()


@pytest.fixture
def stack(tmp_path: Path):
    """Boot the real stack exactly as compose does: ``start()`` + the two boot evaluations."""
    built = _Stack(tmp_path)
    yield built
    built.close()


def test_the_boot_reads_margin_is_the_only_thing_that_was_ever_in_question(
    stack: _Stack,
) -> None:
    """The baseline: inside the freshness bound both readers date the boot read."""
    stack.monotonic.advance(_FRESHNESS_AGE_MS - 100)
    service, sink = stack.venue(stack.plain_reader)

    assert sink.only()["outcome"] == "OBSERVED"
    assert service.shape_constraints.price_max == _UPPER


def test_a_plain_reader_refuses_the_boot_read_once_the_snapshot_ages_out(
    stack: _Stack,
) -> None:
    """The 2026-12-10 defect, characterised — a HEALTHY clock, a snapshot 1158 ms old."""
    stack.monotonic.advance(_BOOT_AGE_MS)
    assert _BOOT_AGE_MS > _FRESHNESS_AGE_MS
    assert stack.plain_reader() is None

    service, sink = stack.venue(stack.plain_reader)

    assert sink.outcomes() == [("REFUSED", "trading_date_unavailable")]
    assert service.shape_constraints.price_max is None
    assert stack.time_service.health_state is HealthState.TRUSTED


def test_the_refreshing_reader_dates_the_same_boot_read_and_observes_the_band(
    stack: _Stack,
) -> None:
    """The fix: one fresh evaluation at the read, the 1000 ms bound itself unchanged."""
    stack.monotonic.advance(_BOOT_AGE_MS)
    before = stack.time_service.current_snapshot().snapshot_id

    service, sink = stack.venue(stack.band_reader_date)

    row = sink.only()
    assert row["outcome"] == "OBSERVED"
    assert (row["price_min"], row["price_max"]) == (_LOWER, _UPPER)
    assert row["trading_date"] == _TRADING_DATE
    assert service.shape_constraints.price_max == _UPPER
    assert stack.time_service.current_snapshot().snapshot_id != before
    assert stack.time_service.health_state is HealthState.TRUSTED


def test_an_untrusted_clock_still_refuses_the_boot_read(stack: _Stack) -> None:
    """The guard is NOT loosened: with no reachable reference the band stays absent."""
    stack.monotonic.advance(_BOOT_AGE_MS)
    stack.reference.reachable = False

    service, sink = stack.venue(stack.band_reader_date)

    assert sink.outcomes() == [("REFUSED", "trading_date_unavailable")]
    assert service.shape_constraints.price_max is None
    assert stack.time_service.health_state is not HealthState.TRUSTED


def test_the_held_band_survives_a_snapshot_whose_reading_aged_out(
    stack: _Stack,
) -> None:
    """The latent second path of #1367: the trading-date bond re-confirms instead of dropping."""
    service, sink = stack.venue(stack.band_reader_date)
    assert sink.only()["outcome"] == "OBSERVED"
    first = service.snapshot()
    assert first.max_age == f"trading_date_kst:{_TRADING_DATE}"

    stack.monotonic.advance(_FRESHNESS_AGE_MS + 1)
    assert stack.plain_reader() is None

    second = service.snapshot()

    assert service.shape_constraints.price_max == _UPPER
    assert second.max_age == f"trading_date_kst:{_TRADING_DATE}"
    assert second.constraint_generation == first.constraint_generation
    assert len(sink.rows) == 1
