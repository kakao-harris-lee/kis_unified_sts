"""CP-3 ③ live field producer — plan §5's six test items, all hermetic."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from shared.collector.historical.ohlcv_parser import parse_ohlcv
from shared.indicators.fields import load_fields_file
from tools.tos_cp3 import quote_client
from tools.tos_cp3.live_producer import band_line as band_line_mod
from tools.tos_cp3.live_producer import band_probe
from tools.tos_cp3.live_producer import calendar as calendar_mod
from tools.tos_cp3.live_producer import config as config_mod
from tools.tos_cp3.live_producer import declaration as declaration_mod
from tools.tos_cp3.live_producer import frame as frame_mod
from tools.tos_cp3.live_producer import line as line_mod
from tools.tos_cp3.live_producer import producer as producer_mod
from tools.tos_cp3.live_producer import real_quotes as real_quotes_mod
from tools.tos_cp3.live_producer import sinks as sinks_mod
from tools.tos_cp3.live_producer.config import LiveProducerRefused
from tools.tos_cp3.minute_probe import frame as bars_to_frame
from tools.tos_cp3.produce_fields import (
    FIELD_ORDER,
    JOURNAL_REQUIRED_KEYS,
    ContractSpecRegistry,
    discover_input_files,
    produce_bars_declarative,
    resolve_contract_spec,
    resolve_open_anchor,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]

INSTRUMENT = "A05611"
BASE_PRICE = 400.0
SESSION_BARS = 420
OPEN_HM = (8, 45)

SEED_DAYS = [date(2026, 10, d) for d in (1, 2, 6, 7, 8, 12, 13, 14, 15, 16)]
TARGET = date(2026, 10, 19)

TENANT_TREE = _REPO_ROOT / "config" / "tos_runtime" / "cp3-setup-d-long"

TARGET_BARS = 36
TARGET_SESSION_END = "09:20"


def _seed_scale(index: int) -> float:
    return 4.00 - 0.30 * index


def _target_scale(bar_index: int) -> float:
    """Ramped so the target session's ATR sweeps ACROSS 0.9 x both percentiles."""
    return 1.50 + 0.022 * bar_index


def _zigzag(index: int, period: int = 7) -> float:
    phase = index % period
    half = period / 2
    return (phase / half) if phase < half else (2 - phase / half)


def _session_bars(day: date, scale, *, count: int = SESSION_BARS) -> list[tuple]:
    """``parse_ohlcv``-shaped bars for one synthetic session."""
    bars: list[tuple] = []
    previous = BASE_PRICE
    for index in range(count):
        width = scale(index)
        close = round(BASE_PRICE + width * (_zigzag(index) - 0.5) * 2, 2)
        stamp = datetime(day.year, day.month, day.day, *OPEN_HM) + timedelta(
            minutes=index
        )
        bars.append(
            (
                INSTRUMENT,
                stamp,
                previous,
                round(max(previous, close) + width * 0.2, 2),
                round(min(previous, close) - width * 0.2, 2),
                close,
                50 + index % 17,
            )
        )
        previous = close
    return bars


def _raw_row(bar: tuple, *, volume: int | None = None) -> dict:
    """One KIS ``output2`` row for a bar, in the shape PR-1 recorded."""
    return {
        "stck_bsop_date": bar[1].strftime("%Y%m%d"),
        "stck_cntg_hour": bar[1].strftime("%H%M%S"),
        "futs_oprc": f"{bar[2]:.2f}",
        "futs_hgpr": f"{bar[3]:.2f}",
        "futs_lwpr": f"{bar[4]:.2f}",
        "futs_prpr": f"{bar[5]:.2f}",
        "cntg_vol": str(bar[6] if volume is None else volume),
    }


@dataclass
class Market:
    """Every session's bars, and the raw rows a day's response would carry."""

    sessions: dict[date, list[tuple]]
    target_bars: list[tuple]

    def rows(self, day: date) -> list[dict]:
        bars = self.sessions.get(day, self.target_bars if day == TARGET else [])
        return [_raw_row(bar) for bar in bars]


@pytest.fixture(scope="module")
def market() -> Market:
    return Market(
        sessions={
            day: _session_bars(day, partial(_constant, _seed_scale(index)))
            for index, day in enumerate(SEED_DAYS)
        },
        target_bars=_session_bars(TARGET, _target_scale, count=TARGET_BARS),
    )


def _constant(value: float, _index: int) -> float:
    return value


@pytest.fixture(scope="module")
def inputs() -> dict[str, Any]:
    anchor = resolve_open_anchor(
        cli_value="auto", first_session=TARGET, last_session=TARGET
    )
    return {
        "document": declaration_mod.load_declaration(TENANT_TREE, anchor=anchor)[0],
        "anchor": anchor,
        "contract_spec": resolve_contract_spec(
            INSTRUMENT,
            ContractSpecRegistry.from_yaml(str(_REPO_ROOT / "config/execution.yaml")),
        ),
    }


def _full_day_frame(market: Market, seed_days: list[date]) -> Any:
    """``seed_days`` + the target session, parsed the way B1a's input was built."""
    bars: list[tuple] = []
    for day in [*seed_days, TARGET]:
        bars.extend(
            parse_ohlcv(
                INSTRUMENT, day.strftime("%Y%m%d"), {"output2": market.rows(day)}
            )
        )
    return bars_to_frame(bars)


def _offline_target_records(
    market: Market, inputs: dict, seed_days: list[date]
) -> dict:
    """The OFFLINE line over ``seed_days`` + the target; the target's rows only."""
    produced = produce_bars_declarative(
        _full_day_frame(market, seed_days),
        symbol=INSTRUMENT,
        document=inputs["document"],
    )
    return {
        record.raw_event_id: record.fields
        for record in produced.records
        if record.bar_kst.date() == TARGET
    }


ARRIVAL_LAG_S = 1.1


class FakeClock:
    """A clock that only moves when the producer sleeps."""

    def __init__(self, start: datetime):
        self.moment = start.replace(tzinfo=producer_mod.KST)

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.moment += timedelta(seconds=max(0.0, seconds))


BAND_UPPER, BAND_LOWER, BAND_BASIS = "1162.72", "990.48", "1076.60"


def _band_payload(
    *, upper: str = BAND_UPPER, lower: str = BAND_LOWER, basis: str = BAND_BASIS
) -> dict:
    """A ``FHMIF10000000`` body, shaped like the one the broker sends."""
    return {
        "rt_cd": "0",
        "msg_cd": "MCA00000",
        "output1": {
            "futs_prpr": "1076.60",
            "futs_prdy_clpr": "1076.60",
            "futs_sdpr": basis,
            "futs_mxpr": upper,
            "futs_llam": lower,
        },
    }


class FakeQuotes:
    """The fixture server. GET-only by construction: it has no other method."""

    def __init__(self, market: Market, clock: FakeClock, *, page_size: int = 120):
        self.market, self.clock, self.page_size = market, clock, page_size
        self.calls = 0
        self.history_calls = 0
        self.opens = 0
        self.http = None
        self.last_received_kst = clock.now()
        self.fail_next = 0
        self.fail_error = quote_client.TRANSPORT_ERROR
        self.hold_until: dict[datetime, float] = {}
        self.band_calls = 0
        self.band_fail_next = 0
        self.band_cost_s = 0.0
        self.band_payload: dict | None = None
        self.band_started: list[datetime] = []
        self.poll_started: list[datetime] = []

    def _arrival(self, minute: datetime) -> datetime:
        return minute + timedelta(seconds=self.hold_until.get(minute, ARRIVAL_LAG_S))

    def _visible(self, day: date) -> list[dict]:
        rows = self.market.rows(day)
        if day != TARGET:
            return rows
        now = self.clock.now().replace(tzinfo=None)
        return [
            row
            for row in rows
            if self._arrival(
                datetime.strptime(
                    row["stck_bsop_date"] + row["stck_cntg_hour"], "%Y%m%d%H%M%S"
                )
            )
            <= now
        ]

    def _receive(self) -> None:
        self.calls += 1
        self.clock.sleep(0.05)
        self.last_received_kst = self.clock.now()
        if self.fail_next:
            self.fail_next -= 1
            raise RuntimeError(self.fail_error)

    def page(self, symbol: str, day: date, cursor: str = "") -> list[dict]:
        self.poll_started.append(self.clock.now())
        self._receive()
        return self._visible(day)[-self.page_size :]

    def band(self, symbol: str) -> quote_client.BandRead:
        """One band attempt. Same contract as ``Quotes.band``: raise or return."""
        self.band_calls += 1
        self.band_started.append(self.clock.now())
        self.clock.sleep(self.band_cost_s)
        if self.band_fail_next:
            self.band_fail_next -= 1
            raise RuntimeError("band_auth_http_or_json_error")
        payload = (
            self.band_payload if self.band_payload is not None else _band_payload()
        )
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return quote_client.BandRead(
            payload=payload, raw_payload_digest=hashlib.sha256(raw).hexdigest()
        )

    def history(self, symbol: str, day: date) -> list[dict]:
        self.history_calls += 1
        self._receive()
        return self._visible(day)

    def handed_out(self) -> FakeQuotes:
        """What the factory answers, counted: a reopened transport is observable."""
        self.opens += 1
        return self


def _tenant_calendar():
    return calendar_mod.load_runtime_calendar(
        _REPO_ROOT / "config/tos_runtime/cp3-setup-d-long/calendar.yaml",
    )


def _write_calendar(tmp_path: Path, *, session_end: str = TARGET_SESSION_END) -> Path:
    """A tenant-shaped calendar whose target session is short, so the loop is fast."""
    source = yaml.safe_load(
        (_REPO_ROOT / "config/tos_runtime/cp3-setup-d-long/calendar.yaml").read_text(
            encoding="utf-8"
        )
    )
    source["sessions"] = {
        "krx-index-futures": [
            {"phase": "CONTINUOUS", "start": "08:45", "end": session_end}
        ]
    }
    source["session_overrides"] = {}
    path = tmp_path / "calendar.yaml"
    path.write_text(yaml.safe_dump(source, allow_unicode=True), encoding="utf-8")
    return path


def _write_config(tmp_path: Path, **overrides: Any) -> Path:
    """The shipped producer config with test paths swapped in."""
    data = yaml.safe_load(
        (_REPO_ROOT / "config/tos_probes/cp3-live-producer.yaml").read_text(
            encoding="utf-8"
        )
    )
    data["calendar_yaml"] = str(_write_calendar(tmp_path))
    data["env_file"] = str(tmp_path / "env")
    data["token_cache_dir"] = str(tmp_path / "token-cache")
    data.update(overrides)
    (tmp_path / "env").write_text(
        "KIS_FUTURES_APP_KEY=fake\nKIS_FUTURES_APP_SECRET=fake\n", encoding="utf-8"
    )
    path = tmp_path / "producer.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _build(tmp_path: Path, market: Market, **overrides: Any):
    """A producer wired to the fakes, plus the clock and transport it uses."""
    config = config_mod.load_config(
        _write_config(tmp_path, **overrides), repo_root=_REPO_ROOT
    )
    clock = FakeClock(datetime(TARGET.year, TARGET.month, TARGET.day, 8, 44, 30))
    quotes = FakeQuotes(market, clock)
    producer = producer_mod.LiveProducer(
        config=config,
        instrument=INSTRUMENT,
        target=TARGET,
        session_dir=tmp_path / "session",
        journal_path=tmp_path / "session" / "journal.jsonl",
        tenant_tree=TENANT_TREE,
        clock=producer_mod.Clock(now=clock.now, sleep=clock.sleep),
        quotes_factory=lambda _config, _log: quotes.handed_out(),
    )
    return producer, clock, quotes


def _declaration_anchor() -> Any:
    """The 08:45 anchor :data:`TENANT_TREE`'s declaration counts from."""
    return resolve_open_anchor(
        cli_value=f"{OPEN_HM[0]:02d}:{OPEN_HM[1]:02d}",
        first_session=TARGET,
        last_session=TARGET,
    )


def _minute_of(raw_event_id: str) -> datetime:
    """The bar's naive-KST minute, back out of B1a's own join key."""
    return datetime.strptime(raw_event_id.split(":1m:")[1], "%Y%m%dT%H%M%S%z").replace(
        tzinfo=None
    )


def _event_id(bar_minute: datetime) -> str:
    stamp = bar_minute.replace(tzinfo=producer_mod.KST).strftime("%Y%m%dT%H%M%S%z")
    return f"{INSTRUMENT}:1m:{stamp}"


def _journal_rows(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.serial
def test_item1_live_lines_equal_b1a_over_a_ten_session_frame(
    tmp_path: Path, market: Market, inputs: dict
) -> None:
    """The real-time lines' fifteen fields == B1a's over a LONGER frame."""
    producer, _clock, quotes = _build(tmp_path, market)
    producer.boot()
    producer.run_session()
    producer.finish()

    assert producer.seed.capacity >= producer.seed.required
    assert len(producer.seed.days_used) == 4, producer.seed.days_used
    assert producer.seed.contracts_used == (INSTRUMENT,)

    rows = _journal_rows(producer.journal_path)
    assert rows, "the producer published nothing"
    reference = _offline_target_records(market, inputs, SEED_DAYS)
    live = {row["raw_event_id"]: row["fields"] for row in rows}
    assert set(live) <= set(reference)
    mismatched = {key for key in live if live[key] != reference[key]}
    assert not mismatched, sorted(mismatched)
    assert {reference[key]["hi_vol"] for key in live} == {True, False}


@pytest.mark.serial
def test_item1_red_a_three_session_seed_breaks_the_equivalence(
    market: Market, inputs: dict
) -> None:
    """The red proof §5 1 names: shrink the seed to three sessions and this fails."""
    reference = _offline_target_records(market, inputs, SEED_DAYS)
    short = _offline_target_records(market, inputs, SEED_DAYS[-3:])
    flipped = [
        key
        for key in reference
        if key in short and reference[key]["hi_vol"] != short[key]["hi_vol"]
    ]
    assert flipped, "a three-session seed must change hi_vol, or §5 1 is vacuous"
    assert _offline_target_records(market, inputs, SEED_DAYS[-4:]) == reference


def test_item1_the_window_fill_rule_counts_capacity_not_sessions(
    market: Market, inputs: dict
) -> None:
    """Four kept sessions, 993 capacity: (sessions - 1) x 331 in-window bars."""
    seed = inputs["document"].seed
    assert seed is not None
    required = seed.min_samples
    assert required == 780
    walked: list[date] = []

    def fetch(day: date, contract: str) -> list[dict]:
        walked.append(day)
        return market.rows(day)

    seed = frame_mod.build_seed(
        target=TARGET,
        calendar=_tenant_calendar(),
        document=inputs["document"],
        min_bars_per_day=330,
        max_calendar_days=90,
        fetch_day=fetch,
        assembler=partial(frame_mod.same_contract_seed, instrument=INSTRUMENT),
    )
    assert seed.capacity == 993
    assert len(seed.days_used) == 4
    assert walked == sorted(walked, reverse=True)


def _row(raw_event_id: str = "A05611:1m:20261019T090000+0900") -> dict:
    """A journal row as ``build_line`` returns it — with NO ``as_of_ms``."""
    return {
        "raw_event_id": raw_event_id,
        "source_id": line_mod.SOURCE_ID,
        "instrument": INSTRUMENT,
        "received_ms": 1_792_286_460_001,
        "fields": dict.fromkeys(FIELD_ORDER, 1),
    }


def _journal_at(path: Path, stamps: list[int]) -> sinks_mod.ObservationJournal:
    """A journal whose clock hands out *stamps* in order."""
    feed = iter(stamps)
    return sinks_mod.ObservationJournal(path, clock=lambda: next(feed))


def test_item2_as_of_ms_must_advance(tmp_path: Path) -> None:
    journal = _journal_at(tmp_path / "journal.jsonl", [1_000, 1_001])
    assert journal.append(_row()).written
    assert journal.append(_row()).written
    assert [row["as_of_ms"] for row in _journal_rows(journal.path)] == [1_000, 1_001]


@pytest.mark.parametrize("second", [1_000, 999])
def test_item2_red_a_non_advancing_stamp_is_refused(
    tmp_path: Path, second: int
) -> None:
    """Equal is refused as well as backwards — and the session goes ON."""
    journal = _journal_at(tmp_path / "journal.jsonl", [1_000, second, 1_002])
    assert journal.append(_row()).written

    refused = journal.append(_row())
    assert not refused.written
    assert refused.reason == "clock_regression"
    assert len(_journal_rows(journal.path)) == 1
    assert journal.append(_row()).written
    assert [row["as_of_ms"] for row in _journal_rows(journal.path)] == [1_000, 1_002]


@pytest.mark.serial
def test_item2_red_the_stamp_is_taken_after_produce_bars_not_before(
    tmp_path: Path, market: Market, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The B1 defect, as a clock that moves DURING the compute."""
    producer, clock, _quotes = _build(tmp_path, market)
    clock.moment = datetime(
        TARGET.year, TARGET.month, TARGET.day, 9, 10, 5, tzinfo=producer_mod.KST
    )
    real_produce = line_mod.produce_bars_declarative
    compute_cost_s = 5.0

    def slow_produce(*args, **kwargs):
        result = real_produce(*args, **kwargs)
        clock.sleep(compute_cost_s)
        return result

    monkeypatch.setattr(line_mod, "produce_bars_declarative", slow_produce)
    before = clock.now()
    producer.boot()
    producer.finish()

    rows = _journal_rows(producer.journal_path)
    assert len(rows) == 1
    stamped = rows[0]["as_of_ms"]
    assert stamped >= int((before.timestamp() + compute_cost_s) * 1000)
    assert stamped <= int(clock.now().timestamp() * 1000)


@pytest.mark.serial
def test_item2_one_line_per_write_and_catch_up_is_counted_not_batched(
    tmp_path: Path, market: Market
) -> None:
    """A late start freezes the whole morning but writes ONE line for it."""
    producer, clock, _quotes = _build(tmp_path, market)
    clock.moment = datetime(
        TARGET.year, TARGET.month, TARGET.day, 9, 10, 5, tzinfo=producer_mod.KST
    )
    producer.boot()
    rows = _journal_rows(producer.journal_path)
    assert len(rows) == 1
    assert producer.counters.pre_boot_lines == 1
    assert producer.counters.skipped_behind > 20
    assert len(producer.frozen) == producer.counters.skipped_behind + 1
    assert producer.counters.late_completed == 0
    producer.finish()


def _target_rows_through(market: Market, minute_index: int) -> list[dict]:
    return [_raw_row(bar) for bar in market.target_bars[: minute_index + 1]]


def test_item3_no_later_raw_row_means_no_publication(market: Market) -> None:
    rows = _target_rows_through(market, 5)
    step = frame_mod.freeze_step(
        rows,
        day=TARGET,
        symbol=INSTRUMENT,
        last_frozen_minute=market.target_bars[4][1],
        session_ended=False,
    )
    assert step.newly_frozen == ()
    assert step.deferred == (market.target_bars[5][1],)
    assert step.published is None


def test_item3_a_sub_threshold_successor_row_still_completes_the_bar(
    market: Market,
) -> None:
    """The reason completion is judged on raw rows and not on parsed bars."""
    rows = _target_rows_through(market, 4)
    rows.append(_raw_row(market.target_bars[5], volume=1))
    step = frame_mod.freeze_step(
        rows,
        day=TARGET,
        symbol=INSTRUMENT,
        last_frozen_minute=market.target_bars[3][1],
        session_ended=False,
    )
    assert [bar[1] for bar in step.newly_frozen] == [market.target_bars[4][1]]
    assert step.deferred == ()
    assert market.target_bars[5][1] not in [bar[1] for bar in step.newly_frozen]


def test_item3_the_closing_gap_bar_completes_on_a_later_row_not_m_plus_one(
    market: Market,
) -> None:
    """The measured 15:34 case (evidence §1.6 / §2.2), in miniature."""
    gap_bar = market.target_bars[20]
    final_bar = market.target_bars[30]
    rows = _target_rows_through(market, 20) + [_raw_row(final_bar)]
    step = frame_mod.freeze_step(
        rows,
        day=TARGET,
        symbol=INSTRUMENT,
        last_frozen_minute=market.target_bars[19][1],
        session_ended=False,
    )
    assert gap_bar[1] in [bar[1] for bar in step.newly_frozen]
    assert step.published is not None and step.published[1] == gap_bar[1]
    assert step.deferred == (final_bar[1],)


def test_item3_the_last_bar_of_the_day_completes_only_on_session_end(
    market: Market,
) -> None:
    """The measured 15:45 case: no later row can EVER exist (evidence §2.2)."""
    last = market.target_bars[-1]
    rows = [_raw_row(last)]
    kwargs = {
        "day": TARGET,
        "symbol": INSTRUMENT,
        "last_frozen_minute": market.target_bars[-2][1],
    }
    assert frame_mod.freeze_step(rows, session_ended=False, **kwargs).newly_frozen == ()
    ended = frame_mod.freeze_step(rows, session_ended=True, **kwargs)
    assert [bar[1] for bar in ended.newly_frozen] == [last[1]]


@pytest.mark.serial
def test_item3_a_full_run_freezes_the_gap_bar_and_publishes_the_session_end_bar(
    tmp_path: Path, market: Market
) -> None:
    """End to end, with a hole in the raw feed where 15:35-15:44 was."""
    withheld = market.target_bars[-2][1]
    thinned = Market(
        sessions=market.sessions,
        target_bars=[bar for bar in market.target_bars if bar[1] != withheld],
    )
    producer, _clock, _quotes = _build(tmp_path, thinned)
    producer.boot()
    producer.run_session()
    producer.finish()

    published = {row["raw_event_id"] for row in _journal_rows(producer.journal_path)}
    frozen = {bar[1] for bar in producer.frozen}
    gap_bar = market.target_bars[-3][1]
    last_bar = market.target_bars[-1][1]

    assert _event_id(last_bar) in published
    assert last_bar in frozen
    assert gap_bar in frozen
    assert _event_id(gap_bar) not in published
    assert producer.counters.late_completed >= 1
    assert withheld not in frozen
    assert producer.counters.no_raw_row_for_minute >= 1
    stored = len(list((producer.market_root).rglob("*.parquet")))
    assert stored >= len(producer.frozen)


@pytest.mark.serial
def test_item3_red_a_late_bar_does_not_steal_the_current_bars_publication(
    tmp_path: Path, market: Market
) -> None:
    """The measured M1 cascade: two late rows in a row."""
    starved = market.target_bars[25][1]
    successor = market.target_bars[26][1]
    producer, _clock, quotes = _build(tmp_path, market)
    quotes.hold_until = {successor: 12.0, market.target_bars[27][1]: 2.5}
    producer.boot()
    producer.run_session()
    producer.finish()

    published = [
        _minute_of(r["raw_event_id"]) for r in _journal_rows(producer.journal_path)
    ]
    frozen = {bar[1] for bar in producer.frozen}

    assert starved not in published
    assert producer.counters.missing_no_successor >= 1
    assert starved in frozen
    assert producer.counters.late_completed >= 1
    assert successor in published
    assert successor in frozen
    assert published == sorted(published)


@pytest.mark.serial
def test_item3_red_a_stalled_poll_publishes_the_newest_frozen_bar(
    tmp_path: Path, market: Market
) -> None:
    """One poll that returns past the NEXT boundary (review N1)."""
    stalled = market.target_bars[30][1]
    catch_up = market.target_bars[31][1]
    following = market.target_bars[32][1]
    producer, clock, quotes = _build(tmp_path, market)
    quotes.hold_until = {catch_up: 30.0}

    stall_at = catch_up + timedelta(seconds=8)
    inner_page, stalled_once = quotes.page, []

    def stalling_page(symbol: str, day: date, cursor: str = "") -> list[dict]:
        if not stalled_once and clock.now().replace(tzinfo=None) >= stall_at:
            stalled_once.append(clock.now())
            clock.sleep(58.0)
        return inner_page(symbol, day, cursor)

    quotes.page = stalling_page
    producer.boot()
    producer.run_session()
    producer.finish()

    assert stalled_once, "the repro never stalled — the poll pacing moved"
    published = [
        _minute_of(r["raw_event_id"]) for r in _journal_rows(producer.journal_path)
    ]
    frozen = {bar[1] for bar in producer.frozen}

    assert catch_up in published
    assert stalled in frozen
    assert stalled not in published
    assert producer.counters.skipped_behind >= 1
    assert producer.counters.omitted_unusable == 0
    assert producer.counters.missing_no_successor == 0
    assert producer.counters.already_published == 1
    assert following in published

    assert len(published) == len(set(published))
    assert published == sorted(published)
    assert set(published) <= frozen


@pytest.mark.serial
def test_red_i1_a_minute_that_never_existed_is_not_called_already_published(
    tmp_path: Path, market: Market
) -> None:
    """**PR #898 round-3 review I1.** The reviewer's exact repro."""
    m = market.target_bars[30][1]
    missing = market.target_bars[31][1]
    m2 = market.target_bars[32][1]
    producer, clock, quotes = _build(tmp_path, market)
    quotes.hold_until = {missing: 10_000.0}

    stall_at = missing + timedelta(seconds=1)
    inner_page, stalled_once = quotes.page, []

    def stalling_page(symbol: str, day: date, cursor: str = "") -> list[dict]:
        if not stalled_once and clock.now().replace(tzinfo=None) >= stall_at:
            stalled_once.append(clock.now())
            clock.sleep(120.0)
        return inner_page(symbol, day, cursor)

    quotes.page = stalling_page
    producer.boot()
    producer.run_session()
    producer.finish()

    assert stalled_once, "the repro never stalled — the poll pacing moved"
    events = [
        json.loads(line)
        for line in (producer.session_dir / "producer-log.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    published = [
        _minute_of(r["raw_event_id"]) for r in _journal_rows(producer.journal_path)
    ]
    frozen = {bar[1] for bar in producer.frozen}

    assert missing not in frozen
    assert m in frozen
    assert m2 in published
    missing_events = [e for e in events if e.get("bar") == str(missing)]
    assert [e["stage"] for e in missing_events] == ["no_raw_row_for_minute"]
    assert missing_events[0]["raw_event_id"] == _event_id(missing)
    assert producer.counters.already_published == 1
    assert [e["bar"] for e in events if e["stage"] == "already_published"] == [str(m2)]


@pytest.mark.serial
def test_red_i2_an_omitted_catch_up_does_not_count_as_published(
    tmp_path: Path, market: Market
) -> None:
    """**PR #898 round-3 review I2.** ``last_published_minute`` after the WRITE."""
    stalled = market.target_bars[30][1]
    catch_up = market.target_bars[31][1]
    producer, clock, quotes = _build(tmp_path, market)
    quotes.hold_until = {catch_up: 30.0}

    stall_at = catch_up + timedelta(seconds=8)
    inner_page, stalled_once = quotes.page, []

    def stalling_page(symbol: str, day: date, cursor: str = "") -> list[dict]:
        if not stalled_once and clock.now().replace(tzinfo=None) >= stall_at:
            stalled_once.append(clock.now())
            clock.sleep(58.0)
        return inner_page(symbol, day, cursor)

    quotes.page = stalling_page

    real_build_line = producer_mod.build_line

    def omit_the_catch_up(frame: Any, **kwargs: Any) -> Any:
        if kwargs["bar_minute"] == catch_up:
            return line_mod.LineOutcome(
                reason="omitted_unusable", raw_event_id=_event_id(catch_up)
            )
        return real_build_line(frame, **kwargs)

    producer_mod.build_line = omit_the_catch_up
    try:
        producer.boot()
        producer.run_session()
        producer.finish()
    finally:
        producer_mod.build_line = real_build_line

    assert stalled_once, "the repro never stalled — the poll pacing moved"
    events = [
        json.loads(line)
        for line in (producer.session_dir / "producer-log.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    journal_minutes = {
        _minute_of(r["raw_event_id"]) for r in _journal_rows(producer.journal_path)
    }

    assert catch_up in {bar[1] for bar in producer.frozen}
    assert producer.counters.omitted_unusable == 1
    assert catch_up not in journal_minutes
    assert producer.published_minutes == journal_minutes
    assert producer.last_published_minute == max(journal_minutes)
    assert catch_up not in producer.published_minutes
    assert producer.counters.already_published == 0
    assert producer.counters.missing_no_successor == 0
    assert [e["stage"] for e in events if e.get("bar") == str(catch_up)] == [
        "omitted_unusable",
        producer_mod.STAGE_ALREADY_FROZEN,
    ]
    assert stalled in {bar[1] for bar in producer.frozen}
    assert producer.counters.skipped_behind >= 1


def test_item4_a_response_that_would_move_an_earlier_bar_cannot(
    market: Market,
) -> None:
    """A frozen bar is never re-parsed, so a revised row for it is invisible."""
    frozen_bar = market.target_bars[5]
    revised = list(frozen_bar)
    revised[5] = revised[5] + 3.0
    rows = (
        _target_rows_through(market, 4)
        + [_raw_row(tuple(revised))]
        + [_raw_row(market.target_bars[6]), _raw_row(market.target_bars[7])]
    )
    step = frame_mod.freeze_step(
        rows,
        day=TARGET,
        symbol=INSTRUMENT,
        last_frozen_minute=frozen_bar[1],
        session_ended=False,
    )
    assert [bar[1] for bar in step.newly_frozen] == [market.target_bars[6][1]]
    assert frozen_bar[1] not in [bar[1] for bar in step.newly_frozen]

    unfrozen = frame_mod.freeze_step(
        rows,
        day=TARGET,
        symbol=INSTRUMENT,
        last_frozen_minute=None,
        session_ended=False,
    )
    moved = [bar for bar in unfrozen.newly_frozen if bar[1] == frozen_bar[1]]
    assert moved and moved[0][5] != frozen_bar[5]


@pytest.mark.serial
def test_item4_the_frozen_frame_is_append_only_across_a_whole_run(
    tmp_path: Path, market: Market
) -> None:
    """Every published bar's own ``fields`` stay as published, run-long."""
    producer, _clock, _quotes = _build(tmp_path, market)
    producer.boot()
    producer.run_session()
    producer.finish()

    by_minute = {bar[1]: bar for bar in producer.frozen}
    assert len(by_minute) == len(producer.frozen)
    for row in _journal_rows(producer.journal_path):
        bar = by_minute[_minute_of(row["raw_event_id"])]
        assert row["fields"]["close_x100"] == round(bar[5] * 100)
        assert row["fields"]["volume"] == bar[6]


def test_item5_a_half_written_journal_is_never_visible(tmp_path: Path) -> None:
    """Whole-file replacement: a reader only ever sees complete lines."""
    journal = _journal_at(tmp_path / "journal.jsonl", [1_000, 1_001])
    assert journal.append(_row()).written
    after_first = (tmp_path / "journal.jsonl").read_text(encoding="utf-8")
    seen: list[str] = []
    original = os.replace

    def spy(src, dst):
        seen.append((tmp_path / "journal.jsonl").read_text(encoding="utf-8"))
        return original(src, dst)

    sinks_mod.os.replace = spy
    try:
        assert journal.append(_row()).written
    finally:
        sinks_mod.os.replace = original
    assert seen == [after_first]
    assert len(_journal_rows(journal.path)) == 2
    assert list(tmp_path.glob("*.tmp")) == []
    assert list(tmp_path.glob(".*.tmp")) == []


def test_item5_a_crashed_parquet_write_is_not_picked_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The in-flight temp file must be invisible to both ``*.parquet`` globs."""
    market_root = tmp_path / "market"
    day = date(2026, 10, 19)
    seen: list[tuple[list[str], int]] = []
    original = os.replace

    def spy(src, dst):
        seen.append(
            (
                sorted(path.name for path in market_root.rglob("*.parquet")),
                len(
                    discover_input_files(
                        market_root,
                        asset_class="futures",
                        symbol=INSTRUMENT,
                        start=day,
                        end=day,
                    )
                ),
            )
        )
        return original(src, dst)

    monkeypatch.setattr(sinks_mod.os, "replace", spy)
    written = sinks_mod.append_bar_part(
        market_root,
        asset_class="futures",
        symbol=INSTRUMENT,
        bars=[(INSTRUMENT, datetime(2026, 10, 19, 9, 0), 1.0, 2.0, 0.5, 1.5, 11)],
    )
    monkeypatch.undo()

    assert seen == [([], 0)]
    assert [path.name for path in market_root.rglob("*.parquet")] == [written[0].name]
    assert written[0].name.startswith("part-") and not written[0].name.startswith(".")
    assert (
        len(
            discover_input_files(
                market_root,
                asset_class="futures",
                symbol=INSTRUMENT,
                start=day,
                end=day,
            )
        )
        == 1
    )


def _module_source(name: str, root: Path) -> Path | None:
    parts = name.split(".")
    for candidate in (
        root.joinpath(*parts).with_suffix(".py"),
        root.joinpath(*parts, "__init__.py"),
    ):
        if candidate.is_file():
            return candidate
    return None


def _import_closure(module_name: str, *, root: Path | None = None) -> set[str]:
    """Every module reachable by a static import walk from *module_name*."""
    base = _REPO_ROOT if root is None else root
    seen: set[str] = set()
    queue = [module_name]
    while queue:
        name = queue.pop()
        if not name or name in seen:
            continue
        seen.add(name)
        parts = name.split(".")
        queue.extend(".".join(parts[:depth]) for depth in range(1, len(parts)))
        source = _module_source(name, base)
        if source is None:
            continue
        package = name if source.name == "__init__.py" else ".".join(parts[:-1])
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                queue.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    owner = package.split(".")
                    climb = node.level - 1
                    if climb:
                        owner = owner[: len(owner) - climb]
                    target = ".".join(owner + ([node.module] if node.module else []))
                else:
                    target = node.module or ""
                if not target:
                    continue
                queue.append(target)
                queue.extend(f"{target}.{alias.name}" for alias in node.names)
    return seen


PURE_SHARED_EXECUTION: frozenset[str] = frozenset()

ORDER_EMITTING_MODULES = (
    "shared.execution.executor",
    "shared.execution.venue_router",
    "shared.execution.kis_futures_adapter",
    "shared.execution.paper_kis_futures_adapter",
    "shared.execution.live_exit_executor",
    "shared.execution.force_close",
    "shared.execution.passive_maker",
    "shared.execution.pseudo_oco",
    "shared.execution.mock_mirror",
    "tools.broker_probes.probes_real_order",
    "tools.broker_probes.probes_order",
    "tos",
    "tos_runtime",
)


@pytest.fixture(scope="module")
def producer_closure() -> set[str]:
    return _import_closure("tools.tos_cp3.live_producer.producer")


@pytest.mark.parametrize("forbidden", ORDER_EMITTING_MODULES)
def test_item5_the_producer_import_graph_has_no_order_path(
    forbidden: str, producer_closure: set[str]
) -> None:
    """No order-emitting module, and no ``tos``/``tos_runtime``, in the closure."""
    offending = sorted(
        name
        for name in producer_closure
        if name == forbidden or name.startswith(forbidden + ".")
    )
    assert not offending, offending
    assert "tools.tos_cp3.produce_fields" in producer_closure
    assert "tools.tos_cp3.quote_client" in producer_closure


@pytest.fixture(scope="module")
def band_probe_closure() -> set[str]:
    return _import_closure("tools.tos_cp3.live_producer.band_probe")


@pytest.mark.parametrize("forbidden", ORDER_EMITTING_MODULES)
def test_red_the_band_process_import_graph_has_no_order_path(
    forbidden: str, band_probe_closure: set[str]
) -> None:
    """⛔ The SAME pin as the producer's, for the SAME reason (band plan v3)."""
    offending = sorted(
        name
        for name in band_probe_closure
        if name == forbidden or name.startswith(forbidden + ".")
    )
    assert not offending, offending
    assert "tools.tos_cp3.quote_client" in band_probe_closure
    assert "tools.tos_cp3.live_producer.real_quotes" in band_probe_closure


def test_the_band_process_reaches_no_shared_execution_module_the_producer_does_not(
    band_probe_closure: set[str], producer_closure: set[str]
) -> None:
    """Equality with the producer's pure set, not containment."""

    def reached(closure: set[str]) -> set[str]:
        return {
            name
            for name in closure
            if (name == "shared.execution" or name.startswith("shared.execution."))
            and _module_source(name, _REPO_ROOT) is not None
        }

    assert (
        reached(band_probe_closure)
        == PURE_SHARED_EXECUTION
        == reached(producer_closure)
    )


def test_item5_the_reached_shared_execution_modules_are_exactly_the_pure_set(
    producer_closure: set[str],
) -> None:
    """Exact equality, so a newly reached module is red rather than tolerated."""
    reached = {
        name
        for name in producer_closure
        if (name == "shared.execution" or name.startswith("shared.execution."))
        and _module_source(name, _REPO_ROOT) is not None
    }
    assert reached == PURE_SHARED_EXECUTION

    order_calls = ("place_order", "order_cash", ".post(", "submit_order")
    for name in sorted(PURE_SHARED_EXECUTION):
        source = _module_source(name, _REPO_ROOT)
        assert source is not None
        text = source.read_text(encoding="utf-8")
        found = [call for call in order_calls if call in text]
        assert not found, f"{name} grew an order call: {found}"


def test_item5_the_transport_is_a_get_only_allowlist() -> None:
    """The positive half: one method, one TR, one path, and no POST code path."""
    from tools.broker_probes.common import SafetyViolation, assert_read_only_call
    from tools.tos_cp3 import quote_client

    source = (_REPO_ROOT / "tools/tos_cp3/quote_client.py").read_text("utf-8")
    assert ".post(" not in source and '"POST"' not in source
    for method, path, tr in (
        ("POST", quote_client.QUOTE_PATH, quote_client.TR),
        ("GET", "/uapi/domestic-futureoption/v1/trading/order", quote_client.TR),
        ("GET", quote_client.QUOTE_PATH, "TTTO1101U"),
    ):
        with pytest.raises(SafetyViolation):
            assert_read_only_call(
                method,
                quote_client.REAL_BASE_URL + path,
                tr,
                quote_client.ALLOWLIST,
            )


def test_item5_the_config_pins_reach_the_environment(tmp_path: Path) -> None:
    """The surviving half of the old pin test: every declared pin is applied."""
    config = config_mod.load_config(_write_config(tmp_path), repo_root=_REPO_ROOT)
    applied: dict[str, str] = {}
    config_mod.assert_env_pins(config, applied)
    assert applied == dict(config.parser_env)


@pytest.mark.serial
def test_item5_red_an_unfilled_seed_window_refuses_to_start(
    tmp_path: Path, market: Market
) -> None:
    """The post-roll blackout, as a startup refusal rather than a short seed."""
    thin = Market(
        sessions={day: market.sessions[day] for day in SEED_DAYS[-2:]},
        target_bars=market.target_bars,
    )
    producer, _clock, _quotes = _build(tmp_path, thin)
    with pytest.raises(LiveProducerRefused, match="seed window not filled"):
        producer.boot()
    assert not producer.journal_path.exists()
    producer.finish()


@pytest.mark.serial
def test_a_tenant_tree_with_no_declaration_refuses_to_start(
    tmp_path: Path, market: Market
) -> None:
    """P2-c: no ``fields.yaml``, no session — and no quote is fetched."""
    producer, _clock, _quotes = _build(tmp_path, market)
    producer.tenant_tree = tmp_path / "not-a-tree"
    with pytest.raises(LiveProducerRefused, match="not usable for this session"):
        producer.boot()
    assert not producer.journal_path.exists()
    producer.finish()


@pytest.mark.serial
def test_a_declaration_bound_to_another_open_refuses_to_start(
    tmp_path: Path, market: Market
) -> None:
    """The stock tree (09:00) under the futures producer config (08:45)."""
    producer, _clock, _quotes = _build(tmp_path, market)
    producer.tenant_tree = (
        _REPO_ROOT / "config" / "tos_runtime" / "cp3-setup-d-stock-005930"
    )
    with pytest.raises(LiveProducerRefused, match="counts minutes from 09:00"):
        producer.boot()
    assert not producer.journal_path.exists()
    producer.finish()


@pytest.mark.serial
def test_a_declaration_missing_a_required_param_is_refused_by_the_loader(
    tmp_path: Path, market: Market
) -> None:
    """A tree whose ``session.minutes_since_open`` lost ``open_hour`` refuses."""
    import shutil

    tree = tmp_path / "tree"
    shutil.copytree(TENANT_TREE, tree)
    fields_yaml = tree / "fields.yaml"
    raw = yaml.safe_load(fields_yaml.read_text(encoding="utf-8"))
    spec = next(
        entry for entry in raw["fields"] if entry["op"] == "session.minutes_since_open"
    )
    del spec["params"]["open_hour"]
    fields_yaml.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

    producer, _clock, _quotes = _build(tmp_path, market)
    producer.tenant_tree = tree
    with pytest.raises(LiveProducerRefused, match="open_hour"):
        producer.boot()
    assert not producer.journal_path.exists()
    producer.finish()


def test_a_bind_that_ends_in_a_bare_lookup_error_is_still_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#1068 review LOW 1, the fallback clause itself."""
    anchor = _declaration_anchor()

    def _raise(*_args: Any, **_kwargs: Any) -> None:
        raise KeyError("open_hour")

    monkeypatch.setattr(declaration_mod, "assert_declaration_binds_to_the_run", _raise)
    with pytest.raises(LiveProducerRefused, match="open_hour") as excinfo:
        declaration_mod.load_declaration(TENANT_TREE, anchor=anchor)
    assert str(TENANT_TREE / "fields.yaml") in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, KeyError)


def test_the_declaration_is_read_once_and_the_digest_is_those_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#1101 re-review LOW 1. The parse and the digest see the SAME read."""
    anchor = _declaration_anchor()
    real_read_bytes = Path.read_bytes
    reads: list[str] = []

    def _counting(self: Path) -> bytes:
        if self.name == "fields.yaml":
            reads.append(str(self))
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _counting)
    _document, _grids, record = declaration_mod.load_declaration(
        TENANT_TREE, anchor=anchor
    )

    assert reads == [str(TENANT_TREE / "fields.yaml")]
    monkeypatch.undo()
    assert (
        record["fields_yaml_sha256"]
        == hashlib.sha256((TENANT_TREE / "fields.yaml").read_bytes()).hexdigest()
    )


@pytest.mark.serial
def test_the_lineage_digest_is_the_declaration_the_bind_accepted(
    tmp_path: Path, market: Market, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1068 review LOW 2. One read of ``fields.yaml``, one digest."""
    import shutil

    tree = tmp_path / "tree"
    shutil.copytree(TENANT_TREE, tree)
    fields_yaml = tree / "fields.yaml"
    accepted = hashlib.sha256(fields_yaml.read_bytes()).hexdigest()

    real_build_seed = producer_mod.build_seed

    def _touch_then_build(*args: Any, **kwargs: Any):
        fields_yaml.write_text(
            fields_yaml.read_text(encoding="utf-8") + "\n# edited mid-boot\n",
            encoding="utf-8",
        )
        return real_build_seed(*args, **kwargs)

    monkeypatch.setattr(producer_mod, "build_seed", _touch_then_build)
    producer, _clock, _quotes = _build(tmp_path, market)
    producer.tenant_tree = tree
    producer.boot()
    producer.finish()

    assert hashlib.sha256(fields_yaml.read_bytes()).hexdigest() != accepted
    assert producer.fields_yaml_sha256 == accepted


@pytest.mark.serial
def test_a_publish_set_the_tenant_policy_does_not_declare_refuses_to_start(
    tmp_path: Path, market: Market
) -> None:
    """Review #1067 L2: the row is the declaration's publish list, so the set"""
    import shutil

    tree = tmp_path / "tree"
    shutil.copytree(_REPO_ROOT / "config" / "tos_runtime" / "cp3-setup-d-long", tree)
    fields_yaml = tree / "fields.yaml"
    raw = yaml.safe_load(fields_yaml.read_text(encoding="utf-8"))
    raw["publish"].append(
        {"field": "mso", "as": "mso_x1", "scale": {"mult": 1, "round": "half_up"}}
    )
    fields_yaml.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

    producer, _clock, _quotes = _build(tmp_path, market)
    producer.tenant_tree = tree
    with pytest.raises(LiveProducerRefused, match="mso_x1"):
        producer.boot()
    assert not producer.journal_path.exists()
    producer.finish()


@pytest.mark.serial
def test_item5_red_a_reused_session_directory_refuses_to_start(
    tmp_path: Path, market: Market
) -> None:
    """Append-only writes mean a second run into one directory loses the window."""
    producer, _clock, _quotes = _build(tmp_path, market)
    sinks_mod.append_bar_part(
        producer.market_root,
        asset_class="futures",
        symbol=INSTRUMENT,
        bars=[(INSTRUMENT, datetime(2026, 10, 19, 9, 0), 1.0, 2.0, 0.5, 1.5, 11)],
    )
    with pytest.raises(LiveProducerRefused, match="already holds"):
        producer.boot()
    producer.finish()


def test_item5_red_a_second_producer_on_one_session_is_refused(
    tmp_path: Path,
) -> None:
    """The lock is per SESSION, not per journal (review L5)."""
    market_root = tmp_path / "session" / "market"
    held = sinks_mod.acquire_session_lock(market_root)
    try:
        with pytest.raises(LiveProducerRefused, match="another producer holds"):
            sinks_mod.acquire_session_lock(market_root)
    finally:
        held.close()
    sinks_mod.acquire_session_lock(market_root).close()
    assert list(market_root.rglob("*.parquet")) == []


def test_item5_red_the_lock_is_held_while_the_refusals_run(
    tmp_path: Path, market: Market, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ORDERING, observed rather than assumed (review L5)."""
    observed: dict[str, bool] = {}
    real_refuse = producer_mod.refuse_if_partitions_exist

    def spy(market_root: Path, **kwargs):
        try:
            sinks_mod.acquire_session_lock(market_root).close()
            observed["locked_first"] = False
        except LiveProducerRefused:
            observed["locked_first"] = True
        return real_refuse(market_root, **kwargs)

    monkeypatch.setattr(producer_mod, "refuse_if_partitions_exist", spy)
    producer, _clock, _quotes = _build(tmp_path, market)
    producer.boot()
    producer.finish()

    assert observed == {"locked_first": True}


@pytest.mark.serial
def test_item5_red_a_second_producer_on_the_same_session_dir_is_refused(
    tmp_path: Path, market: Market
) -> None:
    """Two producers, one session dir, two DIFFERENT journals (review L5)."""
    first, _clock, _quotes = _build(tmp_path, market)
    first.boot()
    try:
        second = producer_mod.LiveProducer(
            config=first.config,
            instrument=INSTRUMENT,
            target=TARGET,
            session_dir=first.session_dir,
            journal_path=first.session_dir / "other-journal.jsonl",
            tenant_tree=TENANT_TREE,
            clock=first.clock,
            quotes_factory=lambda _c, _l: pytest.fail("got past the lock"),
        )
        with pytest.raises(LiveProducerRefused, match="session lock"):
            second.boot()
    finally:
        first.finish()


def test_item5_red_an_existing_journal_is_not_overwritten(tmp_path: Path) -> None:
    """A whole-file replace would destroy whatever is already there."""
    path = tmp_path / "journal.jsonl"
    path.write_text('{"source_id":"cp3-bootproof-synthetic:x"}\n', encoding="utf-8")
    with pytest.raises(LiveProducerRefused, match="already holds"):
        sinks_mod.refuse_if_journal_exists(path)
    path.write_text("", encoding="utf-8")
    sinks_mod.refuse_if_journal_exists(path)


def test_item5_red_an_unknown_or_missing_config_key_is_refused(
    tmp_path: Path,
) -> None:
    """A typo must not read as "the default was fine"."""
    with pytest.raises(LiveProducerRefused, match="unknown key"):
        config_mod.load_config(
            _write_config(tmp_path, missing_no_successor_timeout=10.0),
            repo_root=_REPO_ROOT,
        )
    data = yaml.safe_load(_write_config(tmp_path).read_text(encoding="utf-8"))
    del data["first_poll_delay_s"]
    path = tmp_path / "incomplete.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    with pytest.raises(LiveProducerRefused, match="missing key"):
        config_mod.load_config(path, repo_root=_REPO_ROOT)


def test_item5_the_shipped_config_carries_the_operator_confirmed_delta_and_g(
    tmp_path: Path,
) -> None:
    """δ and G live in YAML, not in code, and carry the confirmed values."""
    shipped = config_mod.load_config(
        _REPO_ROOT / "config/tos_probes/cp3-live-producer.yaml", repo_root=_REPO_ROOT
    )
    assert shipped.first_poll_delay_s == 1.8
    assert shipped.missing_no_successor_timeout_s == 10.0
    text = (_REPO_ROOT / "config/tos_probes/cp3-live-producer.yaml").read_text("utf-8")
    assert "운영자 결정 2026-10-14" in text
    assert "1.765964" in text and "5.345897" in text

    for module in ("producer.py", "frame.py", "sinks.py", "calendar.py"):
        tree = ast.parse(
            (_REPO_ROOT / "tools/tos_cp3/live_producer" / module).read_text("utf-8")
        )
        literals = {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, (int, float))
            and not isinstance(node.value, bool)
        }
        assert shipped.first_poll_delay_s not in literals, module
        assert shipped.missing_no_successor_timeout_s not in literals, module


@pytest.mark.serial
def test_item5_red_a_first_page_that_misses_the_open_escalates(
    tmp_path: Path, market: Market
) -> None:
    """With nothing frozen yet, the page must reach the session OPEN (review M2)."""
    producer, clock, quotes = _build(tmp_path, market)
    producer.boot()
    assert producer.frozen == [], "the premise is an empty frame at the first poll"

    clock.moment = datetime(
        TARGET.year, TARGET.month, TARGET.day, 9, 10, 5, tzinfo=producer_mod.KST
    )
    quotes.page_size = 2
    history_before = quotes.history_calls
    producer._handle_boundary(datetime(TARGET.year, TARGET.month, TARGET.day, 9, 11))
    producer.finish()

    assert quotes.history_calls > history_before, "never escalated to history()"
    assert producer.frozen, "froze nothing at all"
    assert producer.frozen[0][1] == datetime(
        TARGET.year, TARGET.month, TARGET.day, *OPEN_HM
    ), "today's frame did not start at the session open"
    minutes = [bar[1] for bar in producer.frozen]
    assert minutes == sorted(minutes)
    assert len(set(minutes)) == len(minutes)


def test_a_date_in_a_year_the_calendar_lists_no_holidays_for_still_runs() -> None:
    """The 2027 cliff, gone (operator directive 2026-11-20)."""
    cal = _tenant_calendar()
    assert cal.is_trading_day(date(2027, 1, 4)) is True
    assert cal.is_trading_day(date(2027, 1, 7)) is True
    assert cal.is_trading_day(date(2026, 12, 25)) is False
    assert cal.is_trading_day(date(2026, 12, 31)) is False
    assert cal.is_trading_day(date(2027, 1, 1)) is False
    assert cal.is_trading_day(date(2027, 1, 2)) is False

    assert list(cal.trading_days_before(date(2027, 1, 5), max_calendar_days=10)) == [
        date(2027, 1, 4),
        date(2026, 12, 30),
        date(2026, 12, 29),
        date(2026, 12, 28),
    ]


@pytest.mark.parametrize(
    "shipped",
    [
        "cp3-live-producer.yaml",
        "cp3-live-producer-stock-005930.yaml",
        "cp3-live-producer-stock-005380.yaml",
        "cp3-live-producer-stock-000660.yaml",
    ],
)
def test_no_shipped_producer_config_declares_a_calendar_range(shipped: str) -> None:
    """The key is gone from the loader, so a config still carrying it is refused."""
    path = _REPO_ROOT / "config/tos_probes" / shipped
    keys = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "calendar_covered_years" not in keys
    config = config_mod.load_config(path, repo_root=_REPO_ROOT)
    assert not hasattr(config, "calendar_covered_years")


def test_item5_the_token_cache_is_scoped_to_the_app_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cache path carries the app-key fingerprint (review L2)."""
    from tools.broker_probes.common import secret_fingerprint

    captured: dict[str, Any] = {}

    class FakeCreds:
        app_key = "app-key-under-test"
        app_secret = "app-secret-under-test"

    monkeypatch.setattr(
        real_quotes_mod, "resolve_credentials", lambda *a, **k: FakeCreds()
    )
    monkeypatch.setattr(
        real_quotes_mod,
        "Quotes",
        lambda *a, **k: captured.update(k) or SimpleNamespace(http=None),
    )
    config = config_mod.load_config(_write_config(tmp_path), repo_root=_REPO_ROOT)
    real_quotes_mod.real_quotes(config, producer_mod.EventLog(tmp_path / "log"))

    fingerprint = secret_fingerprint(FakeCreds.app_key)
    assert captured["token_cache"] == config.token_cache_dir / fingerprint
    assert fingerprint not in (FakeCreds.app_key, FakeCreds.app_secret)
    assert FakeCreds.app_key not in str(captured["token_cache"])


def test_an_unlisted_closed_weekday_is_skipped_by_the_seed_walk(inputs: dict) -> None:
    """The concrete input the dropped coverage declaration used to cover."""
    target = date(2027, 1, 8)
    open_days = [date(2026, 12, 30), date(2027, 1, 4), date(2027, 1, 5)]
    open_days.append(date(2027, 1, 6))
    market = Market(
        sessions={
            day: _session_bars(day, partial(_constant, _seed_scale(index)))
            for index, day in enumerate(open_days)
        },
        target_bars=[],
    )
    walked: list[date] = []

    def fetch(day: date, contract: str) -> list[dict]:
        walked.append(day)
        return market.rows(day)

    seed = frame_mod.build_seed(
        target=target,
        calendar=_tenant_calendar(),
        document=inputs["document"],
        min_bars_per_day=330,
        max_calendar_days=90,
        fetch_day=fetch,
        assembler=partial(frame_mod.same_contract_seed, instrument=INSTRUMENT),
    )

    assert date(2027, 1, 7) in walked, "an unlisted weekday is walked, not refused"
    assert date(2026, 12, 31) not in walked, "a listed holiday is never requested"
    assert date(2027, 1, 1) not in walked, "a listed 2027 holiday is never requested"
    assert seed.days_used == tuple(sorted(open_days))
    dropped = {s.day: s.drop_reason for s in seed.sessions if s.drop_reason}
    assert dropped == {date(2027, 1, 7): frame_mod.SEED_DROP_NO_RAW_ROWS}
    assert seed.capacity >= seed.required


def test_item5_the_session_window_comes_from_the_calendar(tmp_path: Path) -> None:
    """Not a literal 15:45: a moved close must move the completion rule."""
    tenant = _tenant_calendar()
    window = tenant.window("krx-index-futures", "CONTINUOUS")
    assert (window.start.hour, window.start.minute) == (8, 45)
    assert window.last_bar_minute(TARGET) == datetime(2026, 10, 19, 15, 45)
    assert window.end_boundary(TARGET) == datetime(2026, 10, 19, 15, 46)

    moved = calendar_mod.load_runtime_calendar(_write_calendar(tmp_path))
    assert moved.window("krx-index-futures", "CONTINUOUS").end_boundary(
        TARGET
    ) == datetime(2026, 10, 19, 9, 21)


def test_item5_the_allowlist_approves_this_producers_prefix() -> None:
    """``source_id`` must actually be the prefix the boot-proof guard approves."""
    from tools.tos_cp3 import bootproof_guard

    assert line_mod.SOURCE_PREFIX in (bootproof_guard.APPROVED_REAL_PRODUCER_PREFIXES)
    assert line_mod.SOURCE_ID.startswith(line_mod.SOURCE_PREFIX + "/")


@pytest.mark.serial
def test_item5_consecutive_produce_errors_stop_the_producer(
    tmp_path: Path, market: Market, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five in a row stops; four does not. Both halves, so the bound is real."""
    producer, _clock, _quotes = _build(
        tmp_path, market, max_consecutive_produce_errors=2
    )
    producer.boot()
    from tools.tos_cp3.produce_fields import ProduceFieldsError

    def always_fail(*_args, **_kwargs):
        raise ProduceFieldsError("non-finite close in the replayed bar stream")

    monkeypatch.setattr(producer_mod, "build_line", always_fail)
    with pytest.raises(LiveProducerRefused, match="consecutive produce_error"):
        producer.run_session()
    assert producer.counters.produce_error >= 2
    producer.finish()


def _dead_feed(producer: Any) -> None:
    """Every call to the transport raises, the way a revoked token does."""

    def boom(*_args, **_kwargs):
        raise RuntimeError("EGW00123 token expired")

    producer.quotes.page = boom
    producer.quotes.history = boom


@pytest.mark.serial
def test_red_a_feed_that_answers_nothing_all_day_stops_the_producer(
    tmp_path: Path, market: Market
) -> None:
    """**PR #904 review round 1 item A.1 — the give-up a dead FEED trips.**"""
    producer, _clock, _quotes = _build(
        tmp_path, market, max_consecutive_fetch_error_minutes=3
    )
    producer.boot()
    _dead_feed(producer)

    with pytest.raises(LiveProducerRefused, match="3 consecutive minute") as excinfo:
        producer.run_session()
    assert "NO poll succeeded" in str(excinfo.value)
    assert producer.counters.published == 0
    assert producer.counters.fetch_error > 0
    assert producer.finish()["stage"] == "finish"


@pytest.mark.serial
def test_red_a_feed_that_dies_mid_session_stops_the_producer(
    tmp_path: Path, market: Market
) -> None:
    """**The reviewer's second variant: the token dies at 10:00, not at open.**"""
    producer, clock, _quotes = _build(
        tmp_path, market, max_consecutive_fetch_error_minutes=3
    )
    producer.boot()
    real_poll = producer._poll
    killed_at = datetime(TARGET.year, TARGET.month, TARGET.day, 9, 0)

    def poll_until_ten():
        if clock.now().replace(tzinfo=None) >= killed_at:
            raise RuntimeError("EGW00123 token expired")
        return real_poll()

    producer._poll = poll_until_ten
    with pytest.raises(LiveProducerRefused, match="3 consecutive minute"):
        producer.run_session()
    assert producer.counters.published > 0


@pytest.mark.serial
def test_a_long_run_of_minutes_with_no_rows_does_not_stop_the_producer(
    tmp_path: Path, market: Market
) -> None:
    """**The input the fetch give-up must NOT trip on — and the reason it exists.**"""
    quiet = Market(sessions=market.sessions, target_bars=market.target_bars[:10])
    producer, _clock, _quotes = _build(
        tmp_path, quiet, max_consecutive_fetch_error_minutes=2
    )
    producer.boot()
    producer.run_session()
    summary = producer.finish()

    assert summary["counters"]["no_raw_row_for_minute"] > 2, summary["counters"]
    assert summary["counters"]["fetch_error"] == 0
    assert producer.consecutive_fetch_error_minutes == 0


@pytest.mark.serial
def test_red_a_boot_after_the_session_close_is_refused(
    tmp_path: Path, market: Market
) -> None:
    """**PR #904 review round 1 item A.2 — the other always-true path.**"""
    producer, clock, quotes = _build(tmp_path, market)
    clock.moment = clock.moment.replace(hour=16, minute=30)

    with pytest.raises(LiveProducerRefused, match="already past the session end"):
        producer.boot()
    assert quotes.history_calls == 0


@pytest.mark.serial
def test_red_a_seed_walk_that_crosses_the_close_refuses_before_the_loop(
    tmp_path: Path, market: Market
) -> None:
    """**Review round 2 LOW 3 — the boot-time check alone is not enough.**"""
    producer, clock, quotes = _build(tmp_path, market)
    clock.moment = clock.moment.replace(hour=9, minute=18, second=30)
    real_history = quotes.history

    def costly_history(*args: Any, **kwargs: Any):
        rows = real_history(*args, **kwargs)
        clock.sleep(90)
        return rows

    quotes.history = costly_history

    producer.boot()
    end = producer.window.end_boundary(TARGET)
    assert clock.now().replace(tzinfo=None) > end, "the walk must cross the close"

    with pytest.raises(LiveProducerRefused, match="already past the session end"):
        producer.run_session()
    assert producer.counters.published == producer.counters.pre_boot_lines


@pytest.mark.serial
def test_a_boot_inside_the_session_is_not_refused(
    tmp_path: Path, market: Market
) -> None:
    """The other side of the late-boot refusal, so it is not a constant."""
    producer, clock, _quotes = _build(tmp_path, market)
    clock.moment = clock.moment.replace(hour=9, minute=19)

    producer.boot()
    assert producer.window.end_boundary(TARGET) >= producer._first_boundary()


@pytest.mark.serial
def test_item5_a_transport_failure_is_counted_and_the_minute_continues(
    tmp_path: Path, market: Market
) -> None:
    """One failed fetch costs that poll, not the session."""
    producer, _clock, quotes = _build(tmp_path, market)
    producer.boot()
    quotes.fail_next = 1
    producer.run_session()
    producer.finish()
    assert producer.counters.fetch_error == 1
    assert producer.counters.published > 1


BOOT_RETRY_STAGE = "boot_seed_retry"


@pytest.mark.serial
def test_a_boot_whose_first_broker_contact_fails_waits_and_then_produces(
    tmp_path: Path, market: Market
) -> None:
    """#1540: the 2026-12-28 outage shape — the seed query fails, then succeeds."""
    retried_dir = tmp_path / "retried"
    retried_dir.mkdir()
    producer, _clock, quotes = _build(retried_dir, market)
    quotes.fail_next = 2

    producer.boot()
    producer.run_session()
    producer.finish()

    assert [e["attempt"] for e in _stage(producer, BOOT_RETRY_STAGE)] == [1, 2]
    assert _journal_rows(producer.journal_path), "the producer published nothing"
    assert quotes.opens == 3, "the transport was not reopened before each retry"

    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    clean, _clock2, _quotes2 = _build(clean_dir, market)
    clean.boot()
    assert (
        producer.manifest.sha256 == clean.manifest.sha256
    ), "the retried boot's seed differs from a boot that never retried"


def test_a_boot_whose_broker_never_returns_ends_with_the_same_error(
    tmp_path: Path, market: Market
) -> None:
    """Past the window the producer dies exactly as it did before (runner ABORT)."""
    producer, clock, quotes = _build(
        tmp_path, market, boot_retry_window_s=200.0, boot_retry_pause_s=65.0
    )
    quotes.fail_next = 99
    started = clock.moment

    with pytest.raises(RuntimeError) as caught:
        producer.boot()

    assert str(caught.value) == quote_client.TRANSPORT_ERROR
    assert not producer.journal_path.exists()
    assert [event["attempt"] for event in _stage(producer, BOOT_RETRY_STAGE)] == [
        1,
        2,
        3,
    ]
    assert (clock.moment - started).total_seconds() < 200.0


def test_a_broker_refusal_at_boot_is_not_waited_out(
    tmp_path: Path, market: Market
) -> None:
    """``rt_cd`` != 0 is a refusal: waiting cannot change it, so nothing waits."""
    producer, clock, quotes = _build(tmp_path, market)
    quotes.fail_next, quotes.fail_error = 1, "broker_response"
    started = clock.moment

    with pytest.raises(RuntimeError) as caught:
        producer.boot()

    assert str(caught.value) == "broker_response"
    assert _stage(producer, BOOT_RETRY_STAGE) == []
    assert (clock.moment - started).total_seconds() < producer.config.boot_retry_pause_s


@pytest.mark.serial
def test_item5_the_session_end_writes_a_digest_of_the_frozen_frame(
    tmp_path: Path, market: Market
) -> None:
    producer, _clock, _quotes = _build(tmp_path, market)
    producer.boot()
    producer.run_session()
    summary = producer.finish()
    digest = json.loads(
        (producer.market_root / "sha256.json").read_text(encoding="utf-8")
    )
    assert digest and digest == summary["market_sha256"]
    assert all(name.endswith(".parquet") for name in digest)
    assert summary["counters"]["published"] == len(_journal_rows(producer.journal_path))


def test_item5_the_dry_run_touches_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """No ``--confirm``, no transport: the same discipline PR-1's probe keeps."""
    config = _write_config(tmp_path)
    assert (
        producer_mod.main(
            [
                "--config",
                str(config),
                "--instrument",
                INSTRUMENT,
                "--session-dir",
                str(tmp_path / "session"),
                "--journal",
                str(tmp_path / "session" / "journal.jsonl"),
                "--tenant-tree",
                str(TENANT_TREE),
                "--date",
                TARGET.isoformat(),
            ]
        )
        == 0
    )
    printed = json.loads(capsys.readouterr().out)
    assert printed["mode"] == "DRY_RUN"
    assert printed["orders"] == 0
    assert printed["method"] == "GET"
    assert printed["source_id"] == line_mod.SOURCE_ID
    assert printed["tenant_tree"] == str(TENANT_TREE)
    assert printed["fields_yaml"] == str(TENANT_TREE / "fields.yaml")
    assert not (tmp_path / "session").exists()


def _log_events(producer: Any) -> list[dict]:
    return [
        json.loads(line)
        for line in (producer.session_dir / "producer-log.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]


def _stage(producer: Any, stage: str) -> list[dict]:
    return [event for event in _log_events(producer) if event.get("stage") == stage]


class _NoSocket:
    """An httpx stand-in whose use is the failure. Counts, never raises first."""

    def __init__(self) -> None:
        self.calls = 0

    def get(self, *_args: Any, **_kwargs: Any) -> Any:
        self.calls += 1
        raise AssertionError("a socket was opened for a call the gate must refuse")


class _Response:
    """Just enough of an ``httpx.Response`` for the band GET."""

    def __init__(
        self,
        content: bytes,
        status: int = 200,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.content, self.status_code = content, status
        self.headers = headers or {}

    def json(self) -> Any:
        return json.loads(self.content.decode("utf-8"))

    def raise_for_status(self) -> None:
        return None


class _Http:
    def __init__(self, response: Any) -> None:
        self.response, self.seen = response, []
        self.timeouts: list[Any] = []
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def get(
        self,
        url: str,
        headers: Any = None,
        params: Any = None,
        timeout: Any = None,
    ) -> Any:
        self.seen.append((url, headers, params))
        self.timeouts.append(timeout)
        return self.response


class _Recorder:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def event(self, value: dict) -> None:
        self.events.append(dict(value))


def _bare_quotes(recorder: Any, http: Any) -> Any:
    """A ``Quotes`` with no auth manager and no credential behind it."""
    quotes = object.__new__(quote_client.Quotes)
    quotes.cfg = {
        "pace_s": 0.0,
        "request_timeout_s": 1.0,
        "attempts": 1,
        "retry_pause_s": 0.0,
        "max_pages": 1,
    }
    quotes.last = 0.0
    quotes.calls = 0
    quotes.recorder = recorder
    quotes.http = http
    quotes.creds = SimpleNamespace(app_key="key", app_secret="secret")
    quotes.auth = SimpleNamespace(get_token=lambda: "token", invalidate=lambda: None)
    return quotes


def test_band_the_allowlist_is_four_paired_get_entries() -> None:
    """Futures minute + band, and the stock minute + band TRs (M2), each PAIRED to its path."""
    assert len(quote_client.ALLOWLIST) == 4
    assert {entry.tr_id for entry in quote_client.ALLOWLIST} == {
        quote_client.TR,
        quote_client.BAND_TR,
        quote_client.STOCK_TR,
        quote_client.STOCK_BAND_TR,
    }
    by_tr = {entry.tr_id: entry.path for entry in quote_client.ALLOWLIST}
    assert by_tr[quote_client.BAND_TR] == quote_client.BAND_PATH
    assert by_tr[quote_client.TR] == quote_client.QUOTE_PATH
    assert by_tr[quote_client.STOCK_TR] == quote_client.STOCK_QUOTE_PATH
    assert by_tr[quote_client.STOCK_BAND_TR] == quote_client.STOCK_BAND_PATH
    assert quote_client.BAND_PATH != quote_client.QUOTE_PATH
    source = (_REPO_ROOT / "tools/tos_cp3/quote_client.py").read_text("utf-8")
    assert ".post(" not in source and '"POST"' not in source


@pytest.mark.parametrize(
    "method,path,tr",
    [
        ("POST", quote_client.BAND_PATH, quote_client.BAND_TR),
        ("GET", "/uapi/domestic-futureoption/v1/trading/order", quote_client.BAND_TR),
        ("GET", quote_client.BAND_PATH, "TTTO1101U"),
        ("GET", quote_client.BAND_PATH, quote_client.TR),
        ("GET", quote_client.QUOTE_PATH, quote_client.BAND_TR),
    ],
)
def test_band_an_off_allowlist_call_is_refused(method: str, path: str, tr: str) -> None:
    from tools.broker_probes.common import SafetyViolation, assert_read_only_call

    with pytest.raises(SafetyViolation):
        assert_read_only_call(
            method, quote_client.REAL_BASE_URL + path, tr, quote_client.ALLOWLIST
        )


def test_red_a_refused_band_call_opens_no_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate runs BEFORE the transport, not around its result."""
    http = _NoSocket()
    quotes = _bare_quotes(_Recorder(), http)
    monkeypatch.setattr(quote_client, "ALLOWLIST", (quote_client.ALLOWLIST[0],))
    from tools.broker_probes.common import SafetyViolation

    with pytest.raises(SafetyViolation):
        quotes.band(INSTRUMENT)
    assert http.calls == 0


def test_band_logs_its_own_tr_id_and_hashes_the_raw_bytes() -> None:
    """Review LOW-2: a band attempt that logged ``TR`` would be INVISIBLE."""
    raw = json.dumps(_band_payload(), indent=2).encode("utf-8")
    recorder = _Recorder()
    http = _Http(_Response(raw))
    read = _bare_quotes(recorder, http).band(INSTRUMENT)

    assert read.raw_payload_digest == hashlib.sha256(raw).hexdigest()
    reserialised = json.dumps(read.payload, separators=(",", ":")).encode("utf-8")
    assert read.raw_payload_digest != hashlib.sha256(reserialised).hexdigest()

    (event,) = recorder.events
    assert event["stage"] == quote_client.BAND_FETCH_STAGE
    assert event["method"] == "GET"
    assert event["tr_id"] == quote_client.BAND_TR != quote_client.TR
    assert event["path"] == quote_client.BAND_PATH
    assert event["raw_payload_digest"] == read.raw_payload_digest
    assert event["rt_cd"] == "0"
    _url, headers, params = http.seen[0]
    assert headers["tr_id"] == quote_client.BAND_TR
    assert params == {"FID_COND_MRKT_DIV_CODE": "F", "FID_INPUT_ISCD": INSTRUMENT}


@pytest.mark.parametrize(
    "payload",
    [
        {"rt_cd": "1", "msg_cd": "EGW00123", "output1": {}},
        {"rt_cd": "0", "output1": {"futs_mxpr": "1162.72"}},
        {"rt_cd": "0"},
    ],
)
def test_band_a_refusal_or_a_short_body_is_a_failure_that_still_logs(
    payload: dict,
) -> None:
    """``rt_cd != 0`` and an absent field are both band FAILURES (§3.1)."""
    recorder = _Recorder()
    raw = json.dumps(payload).encode("utf-8")
    quotes = _bare_quotes(recorder, _Http(_Response(raw)))
    try:
        read = quotes.band(INSTRUMENT)
    except RuntimeError:
        pass
    else:
        with pytest.raises(band_line_mod.BandLineError):
            band_line_mod.band_values_from_payload(read.payload)
    (event,) = recorder.events
    assert event["tr_id"] == quote_client.BAND_TR
    assert event["path"] == quote_client.BAND_PATH


def _safety_violation() -> Any:
    from tools.broker_probes.common import SafetyViolation

    return SafetyViolation


def test_red_a_gate_refusal_on_the_price_poll_propagates_too(
    tmp_path: Path, market: Market, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**MEDIUM-1, the pre-existing half.** Same hole on the PRICE path."""
    violation = _safety_violation()
    producer, _clock, quotes = _build(tmp_path, market)
    producer.boot()

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise violation("real-token call is not on the read-only allowlist")

    monkeypatch.setattr(quotes, "page", refuse)
    with pytest.raises(violation):
        producer.run_session()
    assert producer.counters.fetch_error == 0
    assert _stage(producer, "fetch_error") == []


def _probe_quotes(*, fail: bool = False, body: bytes | None = None):
    """A ``Quotes`` stand-in for the probe: one ``band()``, no socket."""

    class _ProbeQuotes:
        def __init__(self) -> None:
            self.http = None
            self.calls = 0

        def band(self, _symbol: str) -> Any:
            self.calls += 1
            if fail:
                raise RuntimeError("band_auth_http_or_json_error")
            raw = body if body is not None else json.dumps(_band_payload()).encode()
            return quote_client.BandRead(
                payload=json.loads(raw.decode("utf-8")),
                raw_payload_digest=hashlib.sha256(raw).hexdigest(),
            )

    return _ProbeQuotes()


def _run_band_probe(
    config_path: Path,
    session: Path,
    *,
    fail: bool = False,
    at_hour: int = 9,
) -> int:
    """Drive ``band_probe.run`` with a fake transport and a pinned clock."""
    moment = datetime(
        TARGET.year, TARGET.month, TARGET.day, at_hour, 5, tzinfo=producer_mod.KST
    )
    return band_probe.run(
        config_path=config_path,
        instrument=INSTRUMENT,
        session_dir=session,
        target=TARGET,
        quotes_factory=lambda _config, _log: _probe_quotes(fail=fail),
        now=lambda: moment,
    )


def test_the_band_probe_writes_one_line_in_the_plans_schema(
    tmp_path: Path, market: Market
) -> None:
    """§3.2's line, written by the PROCESS that now owns the band GET (v3)."""
    config_path = _write_config(tmp_path)
    session = tmp_path / "probe"
    assert _run_band_probe(config_path, session) == band_probe.RC_OK

    (line,) = _journal_rows(band_probe.band_journal_path(session))
    assert list(line) == list(band_line_mod.BAND_KEY_ORDER)
    assert line["kind"] == "cp3-band/1"
    assert line["source_id"] == line_mod.SOURCE_ID
    assert line["instrument"] == INSTRUMENT
    assert line["trading_date"] == TARGET.strftime("%Y%m%d")
    assert line["tr_id"] == quote_client.BAND_TR
    assert (line["upper"], line["lower"], line["basis"]) == (
        BAND_UPPER,
        BAND_LOWER,
        BAND_BASIS,
    )
    assert all(isinstance(line[key], str) for key in ("upper", "lower", "basis"))
    log = session / band_probe.BAND_LOG_NAME
    events = [json.loads(entry) for entry in log.read_text().splitlines() if entry]
    assert any(event["stage"] == "band_published" for event in events)
    assert not (session / "producer-log.jsonl").exists()


_RUNTIME_BAND_FIXTURE = (
    _REPO_ROOT
    / "tos"
    / "runtime"
    / "tests"
    / "venue"
    / "fixtures"
    / "band_probe_line.jsonl"
)


def test_the_band_probes_output_still_has_the_runtime_fixtures_shape(
    tmp_path: Path, market: Market
) -> None:
    """**PR #907 review MEDIUM-3 — the half of the schema pin that was missing.**"""
    config_path = _write_config(tmp_path)
    session = tmp_path / "schema-pin"
    assert _run_band_probe(config_path, session) == band_probe.RC_OK
    (written,) = _journal_rows(band_probe.band_journal_path(session))

    fixture_lines = [
        line
        for line in _RUNTIME_BAND_FIXTURE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(fixture_lines) == 1, fixture_lines
    fixture = json.loads(fixture_lines[0])

    assert list(written) == list(fixture)
    assert written["kind"] == fixture["kind"]


def test_red_the_band_probe_refuses_before_the_open(
    tmp_path: Path, market: Market
) -> None:
    """⛔ No GET before the open — now the probe's own refusal as well."""
    config_path = _write_config(tmp_path)
    session = tmp_path / "probe"
    with pytest.raises(LiveProducerRefused, match="before the session open"):
        _run_band_probe(config_path, session, at_hour=8)
    assert not band_probe.band_journal_path(session).exists()


def test_red_the_band_probe_refuses_a_leftover_journal(
    tmp_path: Path, market: Market
) -> None:
    """A session directory is used once — the band file too (§3.2)."""
    config_path = _write_config(tmp_path)
    session = tmp_path / "probe"
    session.mkdir(parents=True)
    band_probe.band_journal_path(session).write_text(
        json.dumps({"kind": "cp3-band/1", "instrument": "A05610"}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(LiveProducerRefused, match="band.jsonl"):
        _run_band_probe(config_path, session)


def test_red_a_soft_band_failure_writes_no_line_and_exits_distinctly(
    tmp_path: Path, market: Market
) -> None:
    """A broker-answer failure: no line, a logged reason, and rc 3 — not rc 1."""
    config_path = _write_config(tmp_path)
    session = tmp_path / "probe"
    rc = _run_band_probe(config_path, session, fail=True)
    assert rc == band_probe.RC_SOFT_FAILURE
    assert rc not in (band_probe.RC_OK, 1)
    assert not band_probe.band_journal_path(session).exists()
    log = session / band_probe.BAND_LOG_NAME
    events = [json.loads(entry) for entry in log.read_text().splitlines() if entry]
    assert any(event["stage"] == "band_fetch_failed" for event in events)


def test_red_a_gate_refusal_in_the_probe_is_not_a_soft_failure(
    tmp_path: Path, market: Market
) -> None:
    """``SafetyViolation`` must propagate out of the probe, not read as rc 3."""
    violation = _safety_violation()
    config_path = _write_config(tmp_path)
    session = tmp_path / "probe"

    def refusing(_config: Any, _log: Any) -> Any:
        class _Q:
            http = None

            def band(self, _symbol: str) -> Any:
                raise violation("real-token call is not on the read-only allowlist")

        return _Q()

    moment = datetime(
        TARGET.year, TARGET.month, TARGET.day, 9, 5, tzinfo=producer_mod.KST
    )
    with pytest.raises(violation):
        band_probe.run(
            config_path=config_path,
            instrument=INSTRUMENT,
            session_dir=session,
            target=TARGET,
            quotes_factory=refusing,
            now=lambda: moment,
        )
    assert not band_probe.band_journal_path(session).exists()


def test_the_probe_dry_run_touches_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """No ``--confirm``, no transport — the same discipline as the producer."""
    config = _write_config(tmp_path)
    session = tmp_path / "probe"
    assert (
        band_probe.main(
            [
                "--config",
                str(config),
                "--instrument",
                INSTRUMENT,
                "--session-dir",
                str(session),
                "--date",
                TARGET.isoformat(),
            ]
        )
        == band_probe.RC_DRY_RUN
    )
    assert band_probe.RC_DRY_RUN != band_probe.RC_OK
    printed = json.loads(capsys.readouterr().out)
    assert printed["mode"] == "DRY_RUN"
    assert printed["orders"] == 0
    assert printed["method"] == "GET"
    assert printed["tr_id"] == quote_client.BAND_TR
    assert not session.exists()


def test_band_journal_keeps_the_price_journals_three_guarantees(
    tmp_path: Path,
) -> None:
    """Key order from the ARGUMENT, the stamp owned here, non-advancing refused."""
    path = tmp_path / band_line_mod.BAND_JOURNAL_NAME
    stamps = iter([1792286460000, 1792286460000, 1792286461000])
    journal = sinks_mod.ObservationJournal(
        path, clock=lambda: next(stamps), key_order=band_line_mod.BAND_KEY_ORDER
    )
    row = {
        "kind": band_line_mod.BAND_LINE_KIND,
        "source_id": line_mod.SOURCE_ID,
        "instrument": INSTRUMENT,
        "trading_date": "20261019",
        "tr_id": quote_client.BAND_TR,
        "upper": BAND_UPPER,
        "lower": BAND_LOWER,
        "basis": BAND_BASIS,
        "raw_payload_digest": "f" * 64,
        "producer_continuity_id": "c" * 32,
    }
    assert journal.append(dict(row)).written
    assert list(_journal_rows(path)[0]) == list(band_line_mod.BAND_KEY_ORDER)
    refused = journal.append(dict(row))
    assert not refused.written and refused.reason == "clock_regression"
    assert len(_journal_rows(path)) == 1
    assert journal.append(dict(row)).written
    assert len(_journal_rows(path)) == 2


def _good_line(**overrides: Any) -> dict:
    line = {
        "kind": band_line_mod.BAND_LINE_KIND,
        "source_id": line_mod.SOURCE_ID,
        "instrument": INSTRUMENT,
        "trading_date": "20261019",
        "tr_id": quote_client.BAND_TR,
        "upper": BAND_UPPER,
        "lower": BAND_LOWER,
        "basis": BAND_BASIS,
        "raw_payload_digest": "f" * 64,
        "producer_continuity_id": "c" * 32,
        "as_of_ms": 1792286460000,
    }
    line.update(overrides)
    return line


_OPEN_MS = 1792286460000 - 1000


@pytest.mark.parametrize(
    "overrides,fragment",
    [
        ({"trading_date": "20261016"}, "trading_date"),
        ({"instrument": "A05610"}, "instrument"),
        ({"as_of_ms": _OPEN_MS - 1}, "before the open"),
        ({"kind": "cp3-band/2"}, "kind"),
        ({"as_of_ms": "1792286460000"}, "not an integer"),
    ],
)
def test_red_the_read_side_rejects_a_band_line_clause_by_clause(
    overrides: dict, fragment: str
) -> None:
    """Each clause the runner checks, with the input that makes it fire."""
    reason = band_line_mod.reject_reason(
        _good_line(**overrides),
        instrument=INSTRUMENT,
        trading_date="20261019",
        open_ms=_OPEN_MS,
    )
    assert reason is not None and fragment in reason


@pytest.mark.serial
def test_the_read_side_accepts_the_line_the_band_probe_writes(
    tmp_path: Path, market: Market
) -> None:
    """The positive half, against a line the BAND PROBE actually wrote."""
    config_path = _write_config(tmp_path)
    session = tmp_path / "probe-session"
    assert _run_band_probe(config_path, session) == band_probe.RC_OK
    line = band_line_mod.read_last_band_line(band_probe.band_journal_path(session))
    open_ms, trading_date = band_line_mod.session_open_ms(
        config_path, repo_root=_REPO_ROOT, day=TARGET
    )
    assert (
        band_line_mod.reject_reason(
            line,
            instrument=INSTRUMENT,
            trading_date=trading_date,
            open_ms=open_ms,
        )
        is None
    )


def test_the_read_side_never_falls_back_to_an_earlier_line(tmp_path: Path) -> None:
    """The LAST line only (§3.3, LOW-1), and a broken tail is ``None``."""
    path = tmp_path / "band.jsonl"
    path.write_text(
        json.dumps(_good_line()) + "\n" + json.dumps(_good_line(upper="9999")) + "\n",
        encoding="utf-8",
    )
    assert band_line_mod.read_last_band_line(path)["upper"] == "9999"
    path.write_text(json.dumps(_good_line()) + "\n{not json", encoding="utf-8")
    assert band_line_mod.read_last_band_line(path) is None
    assert band_line_mod.read_last_band_line(tmp_path / "absent.jsonl") is None


def test_the_open_the_read_side_uses_is_the_tenant_calendars_own() -> None:
    """One source of truth for the session window, two readers of it."""
    shipped = _REPO_ROOT / "config/tos_probes/cp3-live-producer.yaml"
    config = config_mod.load_config(shipped, repo_root=_REPO_ROOT)
    window = calendar_mod.load_runtime_calendar(config.calendar_yaml).window(
        config.calendar_session_id, config.calendar_session_phase
    )
    expected = datetime.combine(TARGET, window.start, tzinfo=band_line_mod.KST)

    open_ms, trading_date = band_line_mod.session_open_ms(
        shipped, repo_root=_REPO_ROOT, day=TARGET
    )
    assert open_ms == int(expected.timestamp() * 1000)
    assert trading_date == TARGET.strftime("%Y%m%d")


_FIXTURE = (
    _REPO_ROOT
    / "tos"
    / "runtime"
    / "tests"
    / "fixtures"
    / "cp3-live-producer-row.jsonl"
)


def _fixture_frame(market: Market, seed_days: list[date]) -> Any:
    return _full_day_frame(market, seed_days)


@pytest.mark.serial
def test_item6_the_producer_reproduces_the_committed_fixture(
    market: Market, inputs: dict
) -> None:
    """The tools half of the hinge: the same bytes, through the real writer."""
    expected = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    outcome = producer_mod.build_line(
        _fixture_frame(market, SEED_DAYS[-4:]),
        symbol=INSTRUMENT,
        document=load_fields_file(TENANT_TREE / "fields.yaml"),
        bar_minute=market.target_bars[-1][1],
        received_ms=expected["received_ms"],
    )
    assert outcome.row is not None
    assert "as_of_ms" not in outcome.row

    with tempfile.TemporaryDirectory() as scratch:
        regenerated = Path(scratch) / _FIXTURE.name
        journal = sinks_mod.ObservationJournal(
            regenerated, clock=lambda: expected["as_of_ms"]
        )
        assert journal.append(outcome.row).written
        assert regenerated.read_bytes() == _FIXTURE.read_bytes()


def test_item6_the_fixture_carries_the_journals_required_shape() -> None:
    """What the runtime reader demands, restated on the tools side."""
    row = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert set(JOURNAL_REQUIRED_KEYS) <= row.keys()
    assert tuple(row["fields"]) == FIELD_ORDER
    assert row["source_id"] == line_mod.SOURCE_ID
    assert isinstance(row["as_of_ms"], int) and isinstance(row["received_ms"], int)
    assert all(
        isinstance(value, (bool, int, float, str)) for value in row["fields"].values()
    )
    label = _minute_of(row["raw_event_id"]).replace(tzinfo=producer_mod.KST)
    assert row["as_of_ms"] != int(label.timestamp() * 1000)


def test_item6_the_runtime_side_half_of_the_hinge_exists() -> None:
    """A fixture with only one consumer proves nothing about the real reader."""
    paired = (
        _REPO_ROOT
        / "tos"
        / "runtime"
        / "tests"
        / "marketfeed"
        / "test_journal_cp3_live_producer_row.py"
    )
    assert paired.is_file(), paired
    source = paired.read_text(encoding="utf-8")
    assert "JsonLinesObservationJournal" in source
    assert _FIXTURE.name in source


def _regenerate() -> None:  # pragma: no cover - a maintenance entry point
    """Rewrite the committed fixture. ``python -m pytest`` never calls this."""
    market = Market(
        sessions={
            day: _session_bars(day, partial(_constant, _seed_scale(index)))
            for index, day in enumerate(SEED_DAYS)
        },
        target_bars=_session_bars(TARGET, _target_scale, count=TARGET_BARS),
    )
    outcome = producer_mod.build_line(
        _fixture_frame(market, SEED_DAYS[-4:]),
        symbol=INSTRUMENT,
        document=load_fields_file(TENANT_TREE / "fields.yaml"),
        bar_minute=market.target_bars[-1][1],
        received_ms=1792286460001,
    )
    _FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    sinks_mod.ObservationJournal(_FIXTURE, clock=lambda: 1792286460123).append(
        outcome.row
    )


if __name__ == "__main__":  # pragma: no cover
    _regenerate()
    print(f"regenerated {_FIXTURE}", file=sys.stderr)
