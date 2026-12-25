"""Tests for the CP-3 shared indicator producer (``tools/tos_cp3``)."""

from __future__ import annotations

import dataclasses
import json
import math
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from shared.indicators.fields import load_fields_file
from tools.tos_cp3 import produce_fields
from tools.tos_cp3 import replay as rp
from tools.tos_cp3.live_producer.declaration import tenant_grids
from tools.tos_cp3.produce_fields import produce_bars_declarative

SYMBOL = "101S6000"
SESSIONS = (date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4), date(2026, 3, 5))
BARS_PER_SESSION = 421
SHORT_SESSION = date(2026, 3, 6)
SHORT_SESSION_BARS = 200
SEED = 20261008
BURST_SESSION_INDEX = 2


def _synthetic_bars() -> pd.DataFrame:
    """Four KST futures sessions of 1-minute bars, seeded and deterministic."""
    rng = np.random.default_rng(SEED)
    rows: list[dict[str, object]] = []
    price = 400.0
    period = 53
    impulse = 0.9
    for session_idx, day in enumerate(SESSIONS):
        base = datetime.combine(day, time(8, 45))
        price += float(rng.normal(0.0, 0.5))
        for minute in range(BARS_PER_SESSION):
            phase = minute % period
            vol = 0.30 if phase < 12 else 0.03
            sign = 1.0 if (minute // period + session_idx) % 2 == 0 else -1.0
            step = float(rng.normal(0.0, vol))
            if phase == 4:
                step += impulse * sign
            if phase == 5:
                step += impulse * 0.8 * sign
            if phase in (7, 8, 9):
                step -= impulse * 0.45 * sign
            if session_idx == BURST_SESSION_INDEX and 200 <= minute <= 230:
                step *= 3.0
            open_ = price
            price = price + step
            high = max(open_, price) + abs(float(rng.normal(0.0, vol))) * 0.6
            low = min(open_, price) - abs(float(rng.normal(0.0, vol))) * 0.6
            rows.append(
                {
                    "code": SYMBOL,
                    "timestamp": base + timedelta(minutes=minute),
                    "open": round(open_, 2),
                    "high": round(high, 2),
                    "low": round(low, 2),
                    "close": round(price, 2),
                    "volume": int(50 + abs(step) * 400),
                }
            )
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def bars() -> pd.DataFrame:
    return _synthetic_bars()


@pytest.fixture(scope="module")
def anchor() -> produce_fields.OpenAnchor:
    """The open anchor the producer resolves for this window — the era rule."""
    return produce_fields.resolve_open_anchor(
        cli_value="auto", first_session=SESSIONS[0], last_session=SESSIONS[-1]
    )


@pytest.fixture(scope="module")
def document() -> Any:
    """The shipped futures declaration — the producer's only field source."""
    return load_fields_file(
        produce_fields.REPO_ROOT
        / "config"
        / "tos_runtime"
        / "cp3-setup-d-long"
        / "fields.yaml"
    )


def _produce(df: pd.DataFrame, document: Any) -> list[produce_fields.FieldRecord]:
    return produce_bars_declarative(
        df.reset_index(drop=True), symbol=SYMBOL, document=document
    ).records


def _write_parquet_tree(df: pd.DataFrame, root: Path) -> Path:
    """Write *df* in the ``ParquetMarketDataStore`` partition layout."""
    for day, chunk in df.groupby(df["timestamp"].dt.date):
        part = (
            root
            / "futures"
            / "minute"
            / f"code={SYMBOL}"
            / f"year={day.year}"
            / f"month={day.month:02d}"
            / f"day={day.isoformat()}"
        )
        part.mkdir(parents=True, exist_ok=True)
        chunk.rename(columns={"timestamp": "datetime"}).reset_index(
            drop=True
        ).to_parquet(part / "part-0.parquet", index=False)
    return root


JOURNAL_REQUIRED_KEYS_MIRROR = frozenset(
    {"raw_event_id", "instrument", "as_of_ms", "fields", "source_id"}
)

BAR_NON_OPTIONAL_FIELDS = (
    "bar_index",
    "timestamp_coordinate",
    "open_price",
    "high_price",
    "low_price",
    "close_price",
    "volume",
    "session_token",
)

BAR_FIELD_SOURCE: dict[str, tuple[str, str]] = {
    "bar_index": ("", "runner"),
    "timestamp_coordinate": ("as_of_ms", "line"),
    "open_price": ("open_x100", "fields"),
    "high_price": ("high_x100", "fields"),
    "low_price": ("low_x100", "fields"),
    "close_price": ("close_x100", "fields"),
    "volume": ("volume", "fields"),
    "session_token": ("session_token", "fields"),
}


def test_line_shape_matches_journal_required_keys(
    bars: pd.DataFrame,
    document: Any,
) -> None:
    records = _produce(bars, document)
    for record in (records[0], records[len(records) // 2], records[-1]):
        payload = json.loads(record.to_json_line())
        assert set(payload) == JOURNAL_REQUIRED_KEYS_MIRROR
        assert payload["source_id"] == produce_fields.SOURCE_ID
        assert payload["source_id"].startswith("tos-cp3-b1a/")
        assert payload["instrument"] == SYMBOL
        assert isinstance(payload["as_of_ms"], int)
        assert isinstance(payload["fields"], dict)
    assert set(produce_fields.JOURNAL_REQUIRED_KEYS) == JOURNAL_REQUIRED_KEYS_MIRROR


def test_fields_carry_the_bar_so_b1b_needs_no_second_parquet_path(
    bars: pd.DataFrame,
    document: Any,
) -> None:
    """Every ``Bar`` input is present, and the invariants ``Bar`` enforces hold."""
    records = _produce(bars, document)
    by_stamp = {
        pd.Timestamp(row.timestamp): row for row in bars.itertuples(index=False)
    }

    assert set(BAR_FIELD_SOURCE) == set(BAR_NON_OPTIONAL_FIELDS)
    for bar_field, (source, where) in BAR_FIELD_SOURCE.items():
        if where == "fields":
            assert source in produce_fields.FIELD_ORDER, bar_field
        elif where == "line":
            assert source in produce_fields.JOURNAL_REQUIRED_KEYS, bar_field
        else:
            assert where == "runner" and source == "", bar_field

    for record in records:
        fields = record.fields
        low = fields["low_x100"]
        high = fields["high_x100"]
        assert isinstance(low, int) and isinstance(high, int)
        assert low > 0 and high > 0
        assert high >= low
        for edge in ("open_x100", "close_x100"):
            assert low <= fields[edge] <= high, (edge, record.raw_event_id)
        assert isinstance(fields["volume"], int) and fields["volume"] >= 0
        assert isinstance(fields["session_token"], str)
        assert fields["session_token"].strip()
        assert fields["session_token"] == record.bar_kst.date().isoformat()

        row = by_stamp[pd.Timestamp(record.bar_kst).tz_localize(None)]
        assert fields["open_x100"] == produce_fields.scaled_int_half_up(
            row.open, produce_fields.PRICE_SCALE
        )
        assert fields["high_x100"] == produce_fields.scaled_int_half_up(
            row.high, produce_fields.PRICE_SCALE
        )
        assert fields["low_x100"] == produce_fields.scaled_int_half_up(
            row.low, produce_fields.PRICE_SCALE
        )
        assert fields["volume"] == int(row.volume)


PREFIX_N = BARS_PER_SESSION * 2 + 100
PREFIX_K = BARS_PER_SESSION


def test_prefix_of_longer_run_equals_shorter_run(
    bars: pd.DataFrame,
    document: Any,
) -> None:
    short = _produce(bars.iloc[:PREFIX_N], document)
    long = _produce(bars.iloc[: PREFIX_N + PREFIX_K], document)

    assert 0 < len(short) < len(long)
    short_lines = [record.to_json_line() for record in short]
    long_lines = [record.to_json_line() for record in long]
    assert long_lines[: len(short_lines)] == short_lines


def test_no_float_in_any_field(
    bars: pd.DataFrame,
    document: Any,
) -> None:
    records = _produce(bars, document)
    assert records
    for record in records:
        assert set(record.fields) == set(produce_fields.FIELD_ORDER)
        for key, value in record.fields.items():
            assert not isinstance(value, float), (key, value)
            assert isinstance(value, (bool, int, str)), (key, type(value))
        reloaded = json.loads(record.to_json_line())["fields"]
        for key, value in reloaded.items():
            assert not isinstance(value, float), (key, value)


def test_float_field_is_refused() -> None:
    """The no-float guard names a concrete failing input, not a hope."""
    with pytest.raises(produce_fields.ProduceFieldsError, match="not int/bool/str"):
        produce_fields._assert_scalar_fields(
            {"close_x100": 559.45},  # type: ignore[dict-item]
            "probe",
        )


def test_z_quantization_is_symmetric_and_conservative(document: Any) -> None:
    """``z_x1000`` truncates toward zero; prices round half-up (D8)."""
    z_publish = next(entry for entry in document.publish if entry.name == "z_x1000")
    assert z_publish.scale is not None
    assert z_publish.scale.rounding == "toward_zero"
    scale = z_publish.scale.mult
    assert produce_fields.scaled_int_toward_zero(1.7995, scale) == 1799
    assert produce_fields.scaled_int_toward_zero(-1.7995, scale) == -1799
    assert produce_fields.scaled_int_half_up(1.7995, scale) == 1800

    threshold = produce_fields.scaled_int_toward_zero(1.8, scale)
    assert threshold == 1800
    for z in (1.7, 1.7995, 1.79999, -1.7995, 1.8, -1.8, 2.5, -2.5):
        integer_fires = (
            abs(produce_fields.scaled_int_toward_zero(z, scale)) >= threshold
        )
        real_fires = abs(z) >= 1.8
        assert not (integer_fires and not real_fires), z

    assert (
        produce_fields.scaled_int_half_up(559.45, produce_fields.PRICE_SCALE) == 55945
    )
    assert (
        produce_fields.scaled_int_half_up(559.455, produce_fields.PRICE_SCALE) == 55946
    )
    low, high = 100.0049, 100.0051
    assert produce_fields.scaled_int_half_up(
        high, produce_fields.PRICE_SCALE
    ) >= produce_fields.scaled_int_half_up(low, produce_fields.PRICE_SCALE)


def test_non_finite_input_aborts_rather_than_being_omitted() -> None:
    """NaN is a corrupt dataset, not a quiet bar — it must not become a count."""
    with pytest.raises(produce_fields.ProduceFieldsError, match="non-finite"):
        produce_fields._inputs_unusable(math.nan, 400.0, 0.5)
    with pytest.raises(produce_fields.ProduceFieldsError, match="non-finite"):
        produce_fields._inputs_unusable(400.0, 400.0, math.inf)
    assert produce_fields._inputs_unusable(400.0, 400.0, 0.0) is not None
    assert produce_fields._inputs_unusable(400.0, 400.0, 0.5) is None


def test_open_anchor_era_rule() -> None:
    """Pre-cutover data gets 09:00; a straddling window is refused."""
    pre = produce_fields.resolve_open_anchor(
        cli_value="auto",
        first_session=date(2025, 12, 1),
        last_session=date(2026, 4, 30),
    )
    assert (pre.hour, pre.minute, pre.source) == (9, 0, "era-rule")

    post = produce_fields.resolve_open_anchor(
        cli_value="auto", first_session=date(2026, 7, 1), last_session=date(2026, 8, 1)
    )
    assert post.source == "config"

    override = produce_fields.resolve_open_anchor(
        cli_value="08:45",
        first_session=date(2025, 12, 1),
        last_session=date(2026, 4, 30),
    )
    assert (override.hour, override.minute, override.source) == (8, 45, "cli")

    with pytest.raises(produce_fields.ProduceFieldsError, match="straddles"):
        produce_fields.resolve_open_anchor(
            cli_value="auto",
            first_session=date(2026, 6, 1),
            last_session=date(2026, 7, 1),
        )
    with pytest.raises(produce_fields.ProduceFieldsError, match="HH:MM"):
        produce_fields.resolve_open_anchor(
            cli_value="nine",
            first_session=date(2026, 7, 1),
            last_session=date(2026, 8, 1),
        )


def _bars_with_flat_run() -> pd.DataFrame:
    """Two sessions whose second session holds a perfectly flat 41-bar run."""
    rows: list[dict[str, object]] = []
    price = 400.0
    for session_idx, day in enumerate(SESSIONS[:2]):
        base = datetime.combine(day, time(8, 45))
        for minute in range(BARS_PER_SESSION):
            if session_idx == 1 and 100 <= minute <= 140:
                open_ = high = low = close = 400.0
            else:
                price += 0.05 if minute % 2 else -0.03
                open_ = close = price
                high, low = price + 0.05, price - 0.05
            rows.append(
                {
                    "code": SYMBOL,
                    "timestamp": base + timedelta(minutes=minute),
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": 10,
                }
            )
    return pd.DataFrame(rows)


def test_zero_atr_bars_are_omitted_not_filled(document: Any) -> None:
    produced = produce_bars_declarative(
        _bars_with_flat_run(), symbol=SYMBOL, document=document
    )

    assert produced.omitted, "the flat run must produce unusable-ATR bars"
    assert {reason for _, reason in produced.omitted} == {
        "atr_14 <= 0 (z is undefined)"
    }
    assert len(produced.records) + len(produced.omitted) == produced.bars_replayed

    omitted_ids = {raw_event_id for raw_event_id, _ in produced.omitted}
    assert not (omitted_ids & {record.raw_event_id for record in produced.records})
    for record in produced.records:
        assert record.fields["atr14_x100"] > 0


def _bars_with_a_short_session(bars: pd.DataFrame) -> pd.DataFrame:
    """The usual series plus one session too thin to clear the 330 default."""
    base = datetime.combine(SHORT_SESSION, time(8, 45))
    price = 400.0
    rows: list[dict[str, object]] = []
    for minute in range(SHORT_SESSION_BARS):
        price += 0.05 if minute % 2 else -0.03
        rows.append(
            {
                "code": SYMBOL,
                "timestamp": base + timedelta(minutes=minute),
                "open": price,
                "high": price + 0.05,
                "low": price - 0.05,
                "close": price,
                "volume": 10,
            }
        )
    return pd.concat([bars, pd.DataFrame(rows)], ignore_index=True)


def test_min_bars_per_day_gate_drops_a_thin_session(
    bars: pd.DataFrame, tmp_path: Path, document: Any
) -> None:
    """The density gate is a real knob, defaulted to the walk-forward's 330."""
    assert produce_fields.DEFAULT_MIN_BARS_PER_DAY == 330
    assert SHORT_SESSION_BARS < produce_fields.DEFAULT_MIN_BARS_PER_DAY
    widened = _bars_with_a_short_session(bars)
    data_root = _write_parquet_tree(widened, tmp_path / "market")

    def one(min_bars_per_day: int) -> pd.DataFrame:
        frame, _loaded = produce_fields.load_bars(
            data_root,
            asset_class="futures",
            symbol=SYMBOL,
            start=SESSIONS[0],
            end=SHORT_SESSION,
            min_bars_per_day=min_bars_per_day,
        )
        return frame

    off = one(0)
    gated = one(produce_fields.DEFAULT_MIN_BARS_PER_DAY)

    assert len(off) == len(widened)
    assert len(gated) == len(widened) - SHORT_SESSION_BARS
    assert SHORT_SESSION in set(off["timestamp"].dt.date)
    assert SHORT_SESSION not in set(gated["timestamp"].dt.date)

    off_bytes = produce_fields.render_jsonl(_produce(off, document))
    gated_bytes = produce_fields.render_jsonl(_produce(gated, document))
    assert off_bytes != gated_bytes
    assert len(off_bytes) > len(gated_bytes)

    with pytest.raises(produce_fields.ProduceFieldsError, match="density gate dropped"):
        one(500)


_STOCK_TREE = "cp3-setup-d-stock-005930"
_STOCK_SYMBOL = "005930"


def test_the_stock_declaration_adds_only_the_snapped_price_to_the_published_set() -> (
    None
):
    """The shipped stock tree over the committed synthetic frame: the snap entry adds"""
    tree = produce_fields.REPO_ROOT / "config" / "tos_runtime" / _STOCK_TREE
    document = load_fields_file(tree / "fields.yaml")
    grids = tenant_grids(tree, document)
    frame = rp.load_bars_csv(
        rp.load_golden_config()[0].bars_path.parent / f"{_STOCK_SYMBOL}.csv.gz"
    )
    unsnapped = dataclasses.replace(
        document,
        publish=tuple(entry for entry in document.publish if entry.snap is None),
    )

    snapped = produce_bars_declarative(
        frame, symbol=_STOCK_SYMBOL, document=document, grids=grids
    ).records
    baseline = produce_bars_declarative(
        frame, symbol=_STOCK_SYMBOL, document=unsnapped
    ).records

    assert [record.raw_event_id for record in snapped] == [
        record.raw_event_id for record in baseline
    ]
    for record, before in zip(snapped, baseline):
        assert set(record.fields) - set(before.fields) == {"close_tick_x100"}
        assert {
            name: value
            for name, value in record.fields.items()
            if name != "close_tick_x100"
        } == before.fields


def test_the_producer_publishes_a_snap_walked_off_the_close() -> None:
    """``offset_ticks`` reaches the journal through the live producer's own grid.

    The committed 005930 frame stays inside the 100원 rung (64,700~73,600원), so
    five rungs down is exactly 500원 — no boundary is crossed and the expected
    value does not restate the walk.
    """
    tree = produce_fields.REPO_ROOT / "config" / "tos_runtime" / _STOCK_TREE
    document = load_fields_file(tree / "fields.yaml")
    snapped = next(entry for entry in document.publish if entry.snap is not None)
    snap = snapped.snap
    assert snap is not None
    walked = dataclasses.replace(
        document,
        publish=document.publish
        + (
            dataclasses.replace(
                snapped,
                name="exit_sell_price_x100",
                snap=dataclasses.replace(snap, offset_ticks=-5),
            ),
        ),
    )
    frame = rp.load_bars_csv(
        rp.load_golden_config()[0].bars_path.parent / f"{_STOCK_SYMBOL}.csv.gz"
    )

    records = produce_bars_declarative(
        frame, symbol=_STOCK_SYMBOL, document=walked, grids=tenant_grids(tree, walked)
    ).records

    assert records
    for record in records:
        assert (
            record.fields["exit_sell_price_x100"]
            == record.fields["close_tick_x100"] - 5 * 10_000
        )
