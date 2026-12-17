#!/usr/bin/env python3
"""CP-3 B1a — shared indicator producer: Parquet minute bars → per-bar field JSONL."""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.decision.context import load_futures_open_from_config  # noqa: E402
from shared.determinism.replay import DEFAULT_WARMUP_BARS  # noqa: E402
from shared.indicators.fields import (  # noqa: E402
    FieldBar,
    FieldEvalError,
    FieldEvaluator,
    FieldsDocument,
    PriceGrid,
)
from shared.indicators.fields.scaling import (  # noqa: E402, F401
    scaled_int_half_up,
    scaled_int_toward_zero,
)
from shared.instruments.contract_spec import (  # noqa: E402
    ContractSpec,
    ContractSpecRegistry,
    resolve_contract_spec,
)
from shared.storage.market_data_store import (  # noqa: E402
    AssetClass,
    ParquetMarketDataStore,
)
from tools.tos_cp3 import TOS_CP3_VERSION  # noqa: E402
from tools.tos_cp3.stitch import (  # noqa: E402
    STITCH_FILENAME,
    StitchJunction,
    StitchManifest,
    assert_recomputed,
    derive_junction,
    load_manifest,
    segment_offsets_x100,
    shift_price_x100,
)

SOURCE_ID = f"tos-cp3-b1a/{TOS_CP3_VERSION}"

JOURNAL_REQUIRED_KEYS = (
    "raw_event_id",
    "source_id",
    "instrument",
    "as_of_ms",
    "fields",
)

PRICE_SCALE = 100
OPEN_ANCHOR_CUTOVER = date(2026, 6, 28)
PRE_CUTOVER_OPEN = (9, 0)

DEFAULT_MIN_BARS_PER_DAY = 330


class ProduceFieldsError(RuntimeError):
    """Raised when inputs cannot be turned into a trustworthy field stream."""


def _asset_class(raw: object) -> AssetClass:
    """Narrow the YAML's ``asset_class`` to the two values the store accepts."""
    value = str(raw or "futures")
    if value == "stock":
        return "stock"
    if value == "futures":
        return "futures"
    raise ProduceFieldsError(
        f"strategy.asset_class must be 'stock' or 'futures', got {value!r}"
    )


def derive_raw_event_id(symbol: str, bar_kst: datetime) -> str:
    """The join key for one replayed bar."""
    return f"{symbol}:1m:{bar_kst.strftime('%Y%m%dT%H%M%S%z')}"


def derive_as_of_ms(bar_kst: datetime) -> int:
    """Epoch milliseconds of the bar's LABELLED minute."""
    return int(bar_kst.timestamp() * 1000)


def contract_spec_for(
    symbol: str, *, asset_class: AssetClass, execution_yaml: Path
) -> ContractSpec:
    """Resolve *symbol*'s contract spec from the block its asset class names."""
    block = (
        "futures_contract_spec" if asset_class == "futures" else "stock_contract_spec"
    )
    registry = ContractSpecRegistry.from_yaml(str(execution_yaml), block=block)
    return resolve_contract_spec(symbol, registry)


@dataclass(frozen=True)
class OpenAnchor:
    """The futures open the replay stamps on every context, and where it came from."""

    hour: int
    minute: int
    source: str

    @property
    def kst(self) -> str:
        return f"{self.hour:02d}:{self.minute:02d}"


def resolve_open_anchor(
    *, cli_value: str, first_session: date, last_session: date
) -> OpenAnchor:
    """Resolve the open anchor from ``--market-open`` or the era rule."""
    if cli_value != "auto":
        try:
            parsed = datetime.strptime(cli_value, "%H:%M").time()
        except ValueError as exc:
            raise ProduceFieldsError(
                f"--market-open must be HH:MM or 'auto' (got {cli_value!r})"
            ) from exc
        return OpenAnchor(parsed.hour, parsed.minute, "cli")

    if last_session < OPEN_ANCHOR_CUTOVER:
        return OpenAnchor(PRE_CUTOVER_OPEN[0], PRE_CUTOVER_OPEN[1], "era-rule")
    if first_session >= OPEN_ANCHOR_CUTOVER:
        hour, minute = load_futures_open_from_config(
            str(REPO_ROOT / "config" / "market_schedule.yaml")
        )
        return OpenAnchor(hour, minute, "config")
    raise ProduceFieldsError(
        f"the window {first_session}..{last_session} straddles the "
        f"{OPEN_ANCHOR_CUTOVER} open-anchor cutover, and one anchor cannot be "
        "right for both eras (every minutes_since_open on one side would be "
        "shifted 15 minutes). Split the run, or pass --market-open explicitly."
    )


def _apply_density_gate(df: Any, *, min_bars_per_day: int, loaded: int) -> Any:
    """Drop whole sessions thinner than *min_bars_per_day*. ONE body."""
    if min_bars_per_day <= 0:
        return df
    bars_per_day = df.groupby(df["timestamp"].dt.date).size()
    healthy = set(bars_per_day[bars_per_day >= min_bars_per_day].index)
    gated = df[df["timestamp"].dt.date.map(lambda d: d in healthy)].reset_index(
        drop=True
    )
    if gated.empty:
        raise ProduceFieldsError(
            f"the --min-bars-per-day {min_bars_per_day} density gate dropped "
            f"every one of the {loaded} loaded bars"
        )
    return gated


def load_bars(
    data_root: Path,
    *,
    asset_class: AssetClass,
    symbol: str,
    start: date,
    end: date,
    min_bars_per_day: int,
) -> tuple[Any, int]:
    """Load minute bars through the project's Parquet store."""
    store = ParquetMarketDataStore(root=data_root, asset_class=asset_class)
    df = store.get_minute_bars(symbol, start=start, end=end)
    if df.empty:
        raise ProduceFieldsError(
            f"no {symbol} minute bars in {start}..{end} under {data_root}"
        )
    df = (
        df.rename(columns={"datetime": "timestamp"})
        .sort_values("timestamp")
        .reset_index(drop=True)
    )
    loaded = int(len(df))
    gated = _apply_density_gate(df, min_bars_per_day=min_bars_per_day, loaded=loaded)
    return gated, loaded


@dataclass(frozen=True)
class InputFile:
    """One Parquet partition file that fed this run."""

    path: str
    sha256: str
    size_bytes: int


def discover_input_files(
    data_root: Path, *, asset_class: str, symbol: str, start: date, end: date
) -> list[InputFile]:
    """List, in sorted order, the Parquet partitions inside ``[start, end]``."""
    base = data_root / asset_class / "minute" / f"code={symbol}"
    found: list[InputFile] = []
    for parquet in sorted(base.glob("year=*/month=*/day=*/*.parquet")):
        day_token = parquet.parent.name.removeprefix("day=")
        try:
            day = date.fromisoformat(day_token)
        except ValueError:
            continue
        if not (start <= day <= end):
            continue
        raw = parquet.read_bytes()
        found.append(
            InputFile(
                path=str(parquet.relative_to(data_root)),
                sha256=hashlib.sha256(raw).hexdigest(),
                size_bytes=len(raw),
            )
        )
    return found


@dataclass(frozen=True)
class StitchedInputs:
    """What reading a stitched window produced, beyond the frame itself."""

    manifest: StitchManifest
    recomputed: tuple[StitchJunction, ...]
    offsets_x100: dict[str, int]
    recompute_input_files: list[InputFile]
    recompute_bars: int


def _segment_day_bars(
    data_root: Path, *, asset_class: AssetClass, contract: str, day: date
) -> Any:
    """One ``(contract, day)`` partition, as the project's own store reads it."""
    store = ParquetMarketDataStore(root=data_root, asset_class=asset_class)
    df = store.get_minute_bars(contract, start=day, end=day)
    if df.empty:
        raise ProduceFieldsError(
            f"the stitch manifest names ({contract}, {day}) but no bar is "
            f"stored for that pair under {data_root}"
        )
    return df.rename(columns={"datetime": "timestamp"})


def _day_partition_files(
    data_root: Path, *, asset_class: AssetClass, contract: str, day: date
) -> list[InputFile]:
    return discover_input_files(
        data_root, asset_class=asset_class, symbol=contract, start=day, end=day
    )


def load_stitched_bars(
    data_root: Path,
    *,
    asset_class: AssetClass,
    manifest: StitchManifest,
    min_bars_per_day: int,
) -> tuple[Any, int, list[InputFile], StitchedInputs]:
    """Read exactly the manifest's ``(contract, day)`` pairs and align them."""
    import pandas as pd

    offsets = segment_offsets_x100(manifest)
    parts: list[Any] = []
    input_files: list[InputFile] = []
    loaded = 0
    for segment in manifest.segments:
        offset = offsets[segment.contract]
        for day in segment.days:
            frame = _segment_day_bars(
                data_root,
                asset_class=asset_class,
                contract=segment.contract,
                day=day,
            )
            loaded += int(len(frame))
            if offset:
                for column in ("open", "high", "low", "close"):
                    frame[column] = [
                        shift_price_x100(value, offset) for value in frame[column]
                    ]
            parts.append(frame)
            input_files.extend(
                _day_partition_files(
                    data_root,
                    asset_class=asset_class,
                    contract=segment.contract,
                    day=day,
                )
            )

    recomputed, recompute_files, recompute_bars = _recompute_junctions(
        data_root, asset_class=asset_class, manifest=manifest
    )
    assert_recomputed(manifest, recomputed)

    df = (
        pd.concat(parts, ignore_index=True)
        .sort_values("timestamp")
        .reset_index(drop=True)
    )
    df = _apply_density_gate(df, min_bars_per_day=min_bars_per_day, loaded=loaded)
    return (
        df,
        loaded,
        input_files,
        StitchedInputs(
            manifest=manifest,
            recomputed=tuple(recomputed),
            offsets_x100=offsets,
            recompute_input_files=recompute_files,
            recompute_bars=recompute_bars,
        ),
    )


def _recompute_junctions(
    data_root: Path, *, asset_class: AssetClass, manifest: StitchManifest
) -> tuple[list[StitchJunction], list[InputFile], int]:
    """Re-derive every junction from the stored UNADJUSTED bars."""
    recomputed: list[StitchJunction] = []
    files: list[InputFile] = []
    bars = 0
    for junction in manifest.junctions:
        old = _segment_day_bars(
            data_root,
            asset_class=asset_class,
            contract=junction.old_contract,
            day=junction.day,
        )
        new = _segment_day_bars(
            data_root,
            asset_class=asset_class,
            contract=junction.new_contract,
            day=junction.day,
        )
        bars += int(len(new))
        files.extend(
            _day_partition_files(
                data_root,
                asset_class=asset_class,
                contract=junction.new_contract,
                day=junction.day,
            )
        )
        recomputed.append(
            derive_junction(
                day=junction.day,
                old_contract=junction.old_contract,
                new_contract=junction.new_contract,
                old_bars=_as_parse_tuples(old, junction.old_contract),
                new_bars=_as_parse_tuples(new, junction.new_contract),
            )
        )
    return recomputed, files, bars


def _as_parse_tuples(df: Any, contract: str) -> list[tuple]:
    """A stored frame back in ``parse_ohlcv`` tuple shape, for the ``c`` math."""
    return [
        (contract, stamp.to_pydatetime(), 0.0, 0.0, 0.0, float(close), 0)
        for stamp, close in zip(df["timestamp"], df["close"])
    ]


def resolve_session_manifest(
    data_root: Path, *, symbol: str, stitch_manifest: Path | None
) -> StitchManifest | None:
    """The session-directory refusal rules of plan §3.2a (MEDIUM-1, N-2)."""
    manifest = load_manifest(stitch_manifest) if stitch_manifest else None
    in_session = data_root / STITCH_FILENAME
    if manifest is None and in_session.is_file():
        raise ProduceFieldsError(
            f"{in_session} exists but no stitch_manifest was given. That file "
            "means the frame under this data root was assembled across contract "
            "months; reading it without the manifest would quietly load only "
            f"the {symbol} partitions and compare a short frame against the "
            "producer's stitched one (plan §3.2a 「세션 dir 거부 규칙」)"
        )
    if manifest is not None and manifest.symbol != symbol:
        raise ProduceFieldsError(
            f"{stitch_manifest} targets {manifest.symbol!r} but symbol is "
            f"{symbol!r}. The manifest decides which segment is the reference "
            "for the back-adjust, so the wrong one aligns the wrong bars"
        )
    return manifest


FIELD_ORDER = (
    "open_x100",
    "high_x100",
    "low_x100",
    "close_x100",
    "volume",
    "session_token",
    "vwap_x100",
    "atr14_x100",
    "z_x1000",
    "hi_vol",
    "stall_ok",
    "reversal_ok",
    "entry_window",
    "vwap_reverted",
    "eod",
)


@dataclass(frozen=True)
class FieldRecord:
    """One published observation: a bar's scalar field set."""

    raw_event_id: str
    instrument: str
    as_of_ms: int
    fields: dict[str, int | bool | str]
    bar_kst: datetime

    def to_payload(self) -> dict[str, Any]:
        return {
            "raw_event_id": self.raw_event_id,
            "source_id": SOURCE_ID,
            "instrument": self.instrument,
            "as_of_ms": self.as_of_ms,
            "fields": self.fields,
        }

    def to_json_line(self) -> str:
        return json.dumps(self.to_payload(), separators=(",", ":"), ensure_ascii=True)


def _assert_scalar_fields(
    fields: dict[str, int | bool | str], raw_event_id: str
) -> None:
    """Guard the kernel's hard rule: a float field is rejected at the border."""
    for key, value in fields.items():
        if isinstance(value, (bool, str)):
            continue
        if not isinstance(value, int):
            raise ProduceFieldsError(
                f"{raw_event_id}: field {key!r} is {type(value).__name__}, "
                f"not int/bool/str: {value!r}"
            )


OMITTED_ID_LIST_CAP = 200


def _inputs_unusable(close: float, vwap: float, atr: float) -> str | None:
    """Name the reason this bar's ATR-scaled fields cannot be published."""
    for name, value in (("close", close), ("vwap", vwap), ("atr_14", atr)):
        if not math.isfinite(value):
            raise ProduceFieldsError(
                f"non-finite {name}={value!r} in the replayed bar stream — the "
                "Parquet window is corrupt; omitting the bar would hide that"
            )
    if atr <= 0:
        return "atr_14 <= 0 (z is undefined)"
    if vwap <= 0:
        return "vwap <= 0 (z would be a fabricated extreme)"
    if close <= 0:
        return "close <= 0"
    return None


@dataclass(frozen=True)
class ProducedBars:
    """Emitted records plus the bars deliberately left unpublished."""

    records: list[FieldRecord]
    bars_replayed: int
    omitted: list[tuple[str, str]]
    non_target_segment_bars: int = 0


def assert_dsl_refs_are_published(
    document: FieldsDocument, *, strategies_dir: Path
) -> None:
    """Refuse a tenant whose DSL reads a field the declaration does not publish."""
    published = {entry.name for entry in document.publish}
    if not strategies_dir.is_dir():
        raise ProduceFieldsError(
            f"{strategies_dir}: not a directory — the publish set cannot be "
            "checked against a strategy that is not there"
        )
    strategy_files = sorted(
        path
        for path in strategies_dir.iterdir()
        if path.is_file() and path.suffix in {".yaml", ".yml"}
    )
    if not strategy_files:
        raise ProduceFieldsError(
            f"{strategies_dir}: no *.yaml strategy to check the publish set "
            "against — refusing rather than reporting agreement with nothing"
        )
    missing: list[tuple[str, str]] = []
    for path in strategy_files:
        for name in sorted(_dsl_resolved_value_refs(path)):
            if name not in published:
                missing.append((path.name, name))
    if missing:
        detail = ", ".join(f"{file}: {name!r}" for file, name in missing)
        raise ProduceFieldsError(
            f"the strategy DSL reads resolved values this fields.yaml does not "
            f"publish ({detail}). Published: {sorted(published)}. A kernel poll "
            "is refused whole on a missing journal key, so this would surface "
            "as a refused poll every minute rather than as a missing field."
        )


def assert_publish_matches_critical_inputs(
    document: FieldsDocument, *, policy_path: Path
) -> None:
    """Refuse a declaration that publishes a different set than the tenant declares."""
    try:
        raw = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ProduceFieldsError(
            f"{policy_path}: the tenant's critical-input policy cannot be read, "
            "so the publish set cannot be checked against the freshness bounds "
            f"its consumers apply ({exc})"
        ) from exc
    except yaml.YAMLError as exc:
        raise ProduceFieldsError(
            f"{policy_path}: not parseable as YAML ({exc})"
        ) from exc
    entries = (raw or {}).get("fields") if isinstance(raw, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ProduceFieldsError(
            f"{policy_path}: no 'fields' list — refusing rather than reporting "
            "the publish set agrees with nothing"
        )
    declared: set[str] = set()
    for entry in entries:
        key = entry.get("field_key") if isinstance(entry, Mapping) else None
        if not isinstance(key, str) or not key.strip():
            raise ProduceFieldsError(
                f"{policy_path}: a 'fields' entry has no 'field_key' string "
                f"({entry!r}); the publish set cannot be compared to it"
            )
        declared.add(key)
    published = {entry.name for entry in document.publish}
    extra = sorted(published - declared)
    missing = sorted(declared - published)
    if extra or missing:
        raise ProduceFieldsError(
            f"the declaration publishes {sorted(published)} but "
            f"{policy_path} declares {sorted(declared)} — "
            f"published-but-undeclared {extra}, declared-but-unpublished "
            f"{missing}. An undeclared field reaches the snapshot with no "
            "freshness bound; an unpublished one makes the kernel refuse the "
            "whole poll on a missing journal key, every minute from the open"
        )


def assert_declaration_binds_to_the_run(
    document: FieldsDocument,
    *,
    anchor: OpenAnchor,
) -> None:
    """Refuse a declaration that is not the one this session is set up for."""
    opens = [
        spec for spec in document.fields if spec.op_name == "session.minutes_since_open"
    ]
    if len(opens) != 1:
        raise ProduceFieldsError(
            f"the declaration has {len(opens)} 'session.minutes_since_open' "
            "fields; the producer can bind the session open to exactly one"
        )
    declared_open = (
        int(opens[0].params["open_hour"]),
        int(opens[0].params["open_minute"]),
    )
    if declared_open != (anchor.hour, anchor.minute):
        raise ProduceFieldsError(
            "fields.yaml counts minutes from "
            f"{declared_open[0]:02d}:{declared_open[1]:02d} but this session's "
            f"open anchor is {anchor.kst} (source {anchor.source}) — the entry "
            "window would be shifted on every bar, and the published field is "
            "a bare bool that cannot say so"
        )

    if document.seed is None:
        raise ProduceFieldsError(
            "the declaration carries no 'seed' block, so the producer has no "
            "declared sample count to build a seed to — it would start a "
            "session on whatever the first density-passing days happen to "
            "hold, and a gated window short of its own warmup publishes None"
        )


def _dsl_resolved_value_refs(path: Path) -> set[str]:
    """Every ``capsule.resolved_values.<name>`` a strategy document reads."""
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ProduceFieldsError(
            f"{path}: not loadable as a single YAML document ({exc}) — the "
            "publish set cannot be checked against a DSL that cannot be read"
        ) from exc
    if not isinstance(document, dict):
        raise ProduceFieldsError(
            f"{path}: parsed as {type(document).__name__}, not a mapping — a "
            "strategy document that declares no rules cannot be checked, and "
            "reporting agreement with it would be agreement with nothing"
        )

    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            ref = node.get("ref")
            if (
                isinstance(ref, list)
                and len(ref) == 3
                and ref[0] == "capsule"
                and ref[1] == "resolved_values"
                and isinstance(ref[2], str)
            ):
                found.add(ref[2])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(document)
    return found


def produce_bars_declarative(
    df: Any,
    *,
    symbol: str,
    document: FieldsDocument,
    emit_days: frozenset[date] | None = None,
    grids: Mapping[str, PriceGrid] | None = None,
) -> ProducedBars:
    """Produce the published fields from a tenant's ``fields.yaml`` (P2-c)."""
    evaluator = FieldEvaluator(document, grids=grids)
    records: list[FieldRecord] = []
    omitted: list[tuple[str, str]] = []
    bars_replayed = 0
    non_target = 0
    admitted_from = replay_admission_offset(df)
    for index, row in enumerate(df.itertuples(index=False)):
        try:
            bar = FieldBar.create(
                row.timestamp,
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=float(row.volume),
            )
        except FieldEvalError as exc:
            raise ProduceFieldsError(
                f"{exc} — the Parquet window is corrupt; omitting the bar "
                "would hide that"
            ) from exc
        if index < admitted_from:
            evaluator.warm(bar)
            continue
        bars_replayed += 1
        now = bar.ts_kst
        on_an_emit_day = emit_days is None or now.date() in emit_days
        raw_event_id = derive_raw_event_id(symbol, now)
        try:
            evaluated = evaluator.step(bar)
        except FieldEvalError as exc:
            unusable = _gate_verdict(exc.values)
            if unusable is None:
                raise ProduceFieldsError(
                    f"{raw_event_id}: the declaration refused this bar for a "
                    f"reason the omission gate does not name ({exc}) — that is "
                    "a defect in fields.yaml, not an unpublishable bar, and "
                    "counting it as one would publish a shorter file quietly"
                ) from exc
            if on_an_emit_day:
                omitted.append((raw_event_id, unusable))
            else:
                non_target += 1
            continue
        if not on_an_emit_day:
            non_target += 1
            continue
        values = evaluated.values
        numbers = _gate_numbers(values)
        if numbers is None:
            raise ProduceFieldsError(
                "the declaration does not carry close/vwap/atr as numbers, so "
                "the omission gate cannot be evaluated and the run would "
                f"publish bars whose z may be undefined ({raw_event_id})"
            )
        unusable = _inputs_unusable(*numbers)
        if unusable is not None:
            omitted.append((raw_event_id, unusable))
            continue
        ordered = dict(evaluated.published)
        _assert_scalar_fields(ordered, raw_event_id)
        records.append(
            FieldRecord(
                raw_event_id=raw_event_id,
                instrument=symbol,
                as_of_ms=derive_as_of_ms(now),
                fields=ordered,
                bar_kst=now,
            )
        )
    if not records:
        raise ProduceFieldsError(
            "the declaration yielded no publishable bars: a window no longer "
            f"than the {admitted_from} bars dropped before replay (the "
            "warmup and the frame's first session), a window shorter than the "
            f"declaration's longest warmup, {len(omitted)} unusable-input "
            f"bars, or {non_target} bars outside the stitch manifest's target "
            "segment"
        )
    return ProducedBars(
        records=records,
        bars_replayed=bars_replayed,
        omitted=omitted,
        non_target_segment_bars=non_target,
    )


def replay_admission_offset(df: Any) -> int:
    """How many leading frame bars the witness reads but never decides on."""
    warmup_skipped, first_session_dropped = _bar_accounting(df)
    return warmup_skipped + first_session_dropped


def _gate_numbers(values: Mapping[str, Any]) -> tuple[float, float, float] | None:
    """The three omission-gate inputs, or ``None`` if they are not all there."""
    numbers: list[float] = []
    for name in ("close", "vwap", "atr"):
        value = values.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        numbers.append(float(value))
    close, vwap, atr = numbers
    return close, vwap, atr


def _gate_verdict(values: Mapping[str, Any]) -> str | None:
    """Ask the omission gate to name a REFUSED bar, else ``None``."""
    numbers = _gate_numbers(values)
    if numbers is None:
        return None
    return _inputs_unusable(*numbers)


def render_jsonl(records: list[FieldRecord]) -> bytes:
    """Serialize *records* to the exact bytes written to disk."""
    return "".join(f"{record.to_json_line()}\n" for record in records).encode("utf-8")


def _bar_accounting(df: Any) -> tuple[int, int]:
    """Return (warmup bars skipped, first-session bars dropped for no prior close)."""
    total = int(len(df))
    warmup = min(DEFAULT_WARMUP_BARS, total)
    first_date = df["timestamp"].dt.date.iloc[0]
    first_session_bars = int((df["timestamp"].dt.date == first_date).sum())
    return warmup, max(0, first_session_bars - warmup)
