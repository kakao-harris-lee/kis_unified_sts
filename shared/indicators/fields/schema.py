"""``fields.yaml`` — schema ``tos-fields/1``, its loader, and its refusals.

Shape (``docs/plans/2026-11-11-tos-p2-declarative-fields.md`` §2.2)::

    schema: tos-fields/1
    catalog: tos-field-catalog/1          # pinned — boot is refused on a mismatch
    fields:                               # order = evaluation order
      - {name: close, op: bar.close}
      - {name: atr,   op: atr, params: {period: 14}}
      - {name: entry_window, op: between, inputs: [mso], params: {lo: 15, hi: 345}}
    publish:                              # what leaves for the journal, and how
      - {field: close, as: close_x100, scale: {mult: 100, round: half_up}}
      - {field: close, as: close_tick_x100, scale: {mult: 100, round: half_up},
         snap: {grid: venue_tick_ladder, to: floor}}
      - {field: hi_vol}
    seed:                                 # optional — how long a seed to build
      min_samples: 780
      sample_when: usable
      skip_first_session: true

Everything here fails at LOAD time, before a bar is read. A declaration this
module accepts cannot surprise the evaluator with a missing field, an unknown
op, a mistyped parameter or a reference to a value that does not exist yet.

The refusals, each with its own message, because a producer that refuses without
saying which rule it refused on is not operable:

=========================== =============================================
refusal                     what it catches
=========================== =============================================
``unknown schema``          a ``schema:`` other than ``tos-fields/1``
``catalog version``         a ``catalog:`` other than the loaded catalog
``unknown op``              an op not in ``tos-field-catalog/1``
``duplicate name``          two fields, or two published names, colliding
``cycle``                   a field whose input is itself
``forward reference``       an input naming a field declared later
``unknown reference``       an input naming no field at all
``arity``                   the wrong number of inputs for the op
``value kind``              a bool field where a number is required (or vv.)
``bad params``              unknown / missing / out-of-range / non-finite
                            parameters
``may be missing``          a field that is ``None`` during warmup used where
                            a definite value is needed: an ``all``/``any``/
                            ``not`` operand, a ``sample_when`` gate, or a
                            published field
``publish``                 publishing an undeclared field, the wrong scale
                            for its kind, or an unknown snap grid/direction
``seed``                    a seed block with a missing key, a non-positive
                            ``min_samples``, a ``min_samples`` shorter than a
                            window sampling on its gate, or
                            ``skip_first_session: false``
=========================== =============================================

A cycle longer than a self-reference cannot exist: ``fields`` is an ordered list
and an input may only name an EARLIER field, so any loop needs a forward
reference and is refused as one. The self-reference case is reported as a cycle
because that is what it is.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Any, Final

import yaml

from shared.indicators.fields.catalog import (
    CATALOG,
    CATALOG_VERSION,
    MOMENTUM_MIN_PERIOD,
    RSI_MAX_PERIOD,
    WARMUP_MISSING_OPS,
    NonePolicy,
    OpSpec,
    ValueKind,
    known_op_names,
)
from shared.indicators.fields.errors import FieldSpecError
from shared.indicators.fields.scaling import (
    GRID_NAMES,
    ROUNDING_MODES,
    SNAP_DIRECTIONS,
)

#: The only ``fields.yaml`` schema this loader understands.
SCHEMA_VERSION: Final[str] = "tos-fields/1"

#: Top-level keys a document may carry. An unknown key is refused rather than
#: ignored: a mistyped ``publish:`` would otherwise produce an empty journal.
_DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"schema", "catalog", "fields", "publish", "seed"}
)
_FIELD_KEYS: Final[frozenset[str]] = frozenset({"name", "op", "inputs", "params"})
_PUBLISH_KEYS: Final[frozenset[str]] = frozenset({"field", "as", "scale", "snap"})
_SCALE_KEYS: Final[frozenset[str]] = frozenset({"mult", "round"})
_SNAP_KEYS: Final[frozenset[str]] = frozenset({"grid", "to", "offset_ticks"})
_SNAP_REQUIRED_KEYS: Final[frozenset[str]] = frozenset({"grid", "to"})
_SEED_KEYS: Final[frozenset[str]] = frozenset(
    {"min_samples", "sample_when", "skip_first_session"}
)

#: Ops whose right-hand side is either a second input or a ``const``.
_BINARY_COMPARISONS: Final[frozenset[str]] = frozenset({"gt", "ge", "lt", "le"})

#: Ops whose ``period`` is bounded by their TA-Lib reference (and, for ``rsi``,
#: by the live seed length). See ``catalog.py`` beside the two ops.
_MOMENTUM_OPS: Final[frozenset[str]] = frozenset({"rsi", "williams_r"})


@dataclass(frozen=True)
class ScaleSpec:
    """How a numeric field becomes the integer the kernel compares.

    Attributes:
        mult: Positive integer multiplier (100 for a price at 0.01 resolution).
        rounding: ``half_up`` or ``toward_zero`` — a key of
            :data:`~shared.indicators.fields.scaling.ROUNDING_MODES`.
    """

    mult: int
    rounding: str


@dataclass(frozen=True)
class SnapSpec:
    """How a scaled integer is moved onto a venue's price grid.

    Attributes:
        grid: Name of the grid the caller supplies — a member of
            :data:`~shared.indicators.fields.scaling.GRID_NAMES`.
        to: Direction, a key of
            :data:`~shared.indicators.fields.scaling.SNAP_DIRECTIONS`.
        offset_ticks: Rungs to walk along the grid after the snap — negative
            down, positive up, ``None`` when the declaration does not ask for a
            walk. Its sign IS its direction; there is no second key for that.
    """

    grid: str
    to: str
    offset_ticks: int | None = None


@dataclass(frozen=True)
class PublishSpec:
    """One journal field: which declared field, under which name, scaled how.

    Attributes:
        field: Declared field name to publish.
        name: Published key (the ``as:`` value; defaults to ``field``).
        scale: Required for a numeric field, forbidden for bool/str.
        snap: Optional grid alignment, applied to the scaled integer. A bar
            whose value falls outside the grid's table publishes no value under
            this name.
    """

    field: str
    name: str
    scale: ScaleSpec | None
    snap: SnapSpec | None = None


@dataclass(frozen=True)
class FieldSpec:
    """One declared field, with its catalog op resolved.

    Attributes:
        name: Field name, unique within the document.
        inputs: Names of EARLIER fields this op reads, in op-argument order.
        params: Parameters, already coerced and range-checked by the loader
            (``at`` is a :class:`datetime.time`, counts are ``int``, thresholds
            are ``float``).
        op: The resolved catalog entry.
    """

    name: str
    inputs: tuple[str, ...]
    params: Mapping[str, Any]
    op: OpSpec

    @property
    def op_name(self) -> str:
        """The op's catalog name."""
        return self.op.name

    @property
    def returns(self) -> ValueKind:
        """The kind of value this field carries."""
        return self.op.returns


@dataclass(frozen=True)
class SeedSpec:
    """How long a seed a producer must assemble before it may start.

    Attributes:
        min_samples: Samples the seed must hold, counted over ``sample_when``.
        sample_when: Name of the declared bool field that decides whether a bar
            is a sample — the same gate the ``gated_*`` windows read, so the
            count is of the bars those windows actually take.
        skip_first_session: Whether the frame's first session counts. Only
            ``true`` loads; see :func:`_parse_seed`.
    """

    min_samples: int
    sample_when: str
    skip_first_session: bool


@dataclass(frozen=True)
class FieldsDocument:
    """A loaded, validated ``fields.yaml``.

    Attributes:
        fields: Declared fields in evaluation order.
        publish: Journal fields in publication order.
        seed: The seed requirement, or ``None`` when the document declares none.
            Optional here because reading a declaration is not producing from
            one; a producer that builds a seed refuses a document without it.
        catalog: Catalog version the document pinned.
        schema: Document schema version.
    """

    fields: tuple[FieldSpec, ...]
    publish: tuple[PublishSpec, ...]
    seed: SeedSpec | None = None
    catalog: str = CATALOG_VERSION
    schema: str = SCHEMA_VERSION

    def field_kinds(self) -> dict[str, ValueKind]:
        """Map each declared field name to the kind of value it carries."""
        return {spec.name: spec.returns for spec in self.fields}


# ---------------------------------------------------------------------------
# Primitive coercion
# ---------------------------------------------------------------------------


def _require_mapping(raw: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise FieldSpecError(f"{what} must be a mapping, got {type(raw).__name__}")
    for key in raw:
        if not isinstance(key, str):
            raise FieldSpecError(f"{what} has a non-string key {key!r}")
    return raw


def _reject_unknown_keys(
    raw: Mapping[str, Any], allowed: frozenset[str], what: str
) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise FieldSpecError(
            f"{what} has unknown key(s) {unknown}; allowed: {sorted(allowed)}"
        )


def _as_int(value: Any, *, what: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FieldSpecError(f"bad params: {what} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise FieldSpecError(f"bad params: {what} must be >= {minimum}, got {value}")
    return value


def _as_float(value: Any, *, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FieldSpecError(f"bad params: {what} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        # YAML spells these ``.nan`` / ``.inf``, so they arrive as ordinary
        # scalars. A NaN threshold would LOAD and then make its comparison
        # false on every bar (every comparison against NaN is false) — a
        # silently dead gate, which is exactly what this loader exists to
        # refuse. An infinite one is a gate that can never change state.
        raise FieldSpecError(
            f"bad params: {what} must be finite, got {number!r} — a non-finite "
            "threshold makes its comparison constant on every bar"
        )
    return number


def _as_bool(value: Any, *, what: str) -> bool:
    if not isinstance(value, bool):
        raise FieldSpecError(f"bad params: {what} must be true or false, got {value!r}")
    return value


def _as_time(value: Any, *, what: str) -> time:
    if not isinstance(value, str):
        raise FieldSpecError(
            f"bad params: {what} must be a 'HH:MM' or 'HH:MM:SS' string, got {value!r}"
        )
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise FieldSpecError(
            f"bad params: {what}={value!r} is not a 'HH:MM' / 'HH:MM:SS' time ({exc})"
        ) from exc


# ---------------------------------------------------------------------------
# Field parsing
# ---------------------------------------------------------------------------


def _parse_inputs(raw: Any, field_name: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        raise FieldSpecError(
            f"field {field_name!r}: inputs must be a list of field names, "
            f"got {raw!r}"
        )
    names: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item:
            raise FieldSpecError(
                f"field {field_name!r}: every input must be a non-empty field "
                f"name, got {item!r}"
            )
        names.append(item)
    return tuple(names)


def _resolve_reference(
    name: str,
    *,
    field_name: str,
    what: str,
    declared: Mapping[str, FieldSpec],
    later: frozenset[str],
) -> FieldSpec:
    """Resolve a reference to an earlier field, naming the reason it cannot be."""
    if name == field_name:
        raise FieldSpecError(f"cycle: field {field_name!r} names itself as {what}")
    if name in declared:
        return declared[name]
    if name in later:
        raise FieldSpecError(
            f"forward reference: field {field_name!r} names {name!r} as {what}, "
            "but it is declared later — fields may only read EARLIER fields"
        )
    raise FieldSpecError(
        f"unknown reference: field {field_name!r} names {name!r} as {what}, "
        "which no field declares"
    )


def _assert_definite(
    referenced: FieldSpec,
    *,
    field_name: str,
    op: OpSpec,
    what: str,
    declared: Mapping[str, FieldSpec],
) -> None:
    """Refuse a reference that can be missing where a definite value is needed.

    ``all``/``any``/``not`` and a ``sample_when`` gate have no sensible reading
    for "no value yet", so the evaluator raises on one. That raise is a
    BACKSTOP; this is the refusal that matters, because it fires at boot on the
    declaration rather than on whichever bar first happens to be inside the
    warmup. The input that made the difference visible is
    ``all: [t, gt(c, gated_lag(c))]`` — valid to load, and dead on bar 1.
    """
    if not _may_be_missing(referenced, declared):
        return
    raise FieldSpecError(
        f"may be missing: field {field_name!r} (op {op.name!r}) reads "
        f"{referenced.name!r} as {what}, but that field has no value during "
        "warmup and this op needs a definite value — resolve it with "
        "'permissive' first"
    )


def _validate_params(
    *,
    field_name: str,
    op: OpSpec,
    raw_params: Mapping[str, Any],
    inputs: tuple[str, ...],
    declared: Mapping[str, FieldSpec],
    later: frozenset[str],
) -> dict[str, Any]:
    """Coerce and range-check one field's parameters, or refuse."""
    allowed = op.required_params | op.optional_params
    unknown = sorted(set(raw_params) - allowed)
    if unknown:
        raise FieldSpecError(
            f"bad params: field {field_name!r} (op {op.name!r}) has unknown "
            f"parameter(s) {unknown}; allowed: {sorted(allowed)}"
        )
    missing = sorted(op.required_params - set(raw_params))
    if missing:
        raise FieldSpecError(
            f"bad params: field {field_name!r} (op {op.name!r}) is missing "
            f"required parameter(s) {missing}"
        )

    out: dict[str, Any] = {}
    where = f"field {field_name!r} (op {op.name!r})"
    for key, value in raw_params.items():
        what = f"{where} parameter {key!r}"
        if key in {"period", "window", "warmup"}:
            out[key] = _as_int(value, what=what, minimum=1)
        elif key == "open_hour":
            hour = _as_int(value, what=what, minimum=0)
            if hour > 23:
                raise FieldSpecError(f"bad params: {what} must be <= 23, got {hour}")
            out[key] = hour
        elif key == "open_minute":
            minute = _as_int(value, what=what, minimum=0)
            if minute > 59:
                raise FieldSpecError(f"bad params: {what} must be <= 59, got {minute}")
            out[key] = minute
        elif key == "q":
            q = _as_float(value, what=what)
            if not 0.0 <= q <= 100.0:
                raise FieldSpecError(f"bad params: {what} must be in [0, 100], got {q}")
            out[key] = q
        elif key in {"const", "mult", "lo", "hi", "value"}:
            # ``_as_float`` refuses a non-finite literal, so `const value: .nan`
            # — a constant that makes every comparison against it false — is a
            # load refusal like any other dead threshold.
            out[key] = _as_float(value, what=what)
        elif key == "when_missing":
            out[key] = _as_bool(value, what=what)
        elif key == "at":
            out[key] = _as_time(value, what=what)
        elif key == "sample_when":
            if not isinstance(value, str) or not value:
                raise FieldSpecError(
                    f"bad params: {what} must name a boolean field, got {value!r}"
                )
            gate = _resolve_reference(
                value,
                field_name=field_name,
                what="sample_when",
                declared=declared,
                later=later,
            )
            if gate.returns is not ValueKind.BOOL:
                raise FieldSpecError(
                    f"value kind: {what} names {value!r}, which carries "
                    f"{gate.returns.value}, not bool"
                )
            _assert_definite(
                gate,
                field_name=field_name,
                op=op,
                what="sample_when",
                declared=declared,
            )
            out[key] = value
        else:  # pragma: no cover - unreachable while the catalog and this agree
            raise FieldSpecError(
                f"bad params: {what} is declared by the catalog but this loader "
                "does not know how to validate it"
            )

    if "warmup" in out and out["warmup"] > out["window"]:
        # The legacy's own footgun note (``trend_warmup_bars``): a warmup above
        # the window cap means the window never reaches warmup, so the field is
        # permanently None and every gate built on it is silently permissive.
        raise FieldSpecError(
            f"bad params: {where} has warmup={out['warmup']} > "
            f"window={out['window']}, so the window can never reach warmup and "
            "the field would be permanently None (a silently dead gate)"
        )
    if op.name in _MOMENTUM_OPS:
        period = out["period"]
        if period < MOMENTUM_MIN_PERIOD:
            raise FieldSpecError(
                f"bad params: {where} has period={period}, but TA-Lib — the "
                f"reference these ops reproduce bit for bit — refuses anything "
                f"below {MOMENTUM_MIN_PERIOD} (TA_BAD_PARAM), so a value it "
                "will not compute must not reach a published field"
            )
        if op.name == "rsi" and period > RSI_MAX_PERIOD:
            raise FieldSpecError(
                f"bad params: {where} has period={period}, above the catalog's "
                f"limit of {RSI_MAX_PERIOD}. Wilder smoothing never forgets, so "
                "an rsi value depends on where the bar stream started: the live "
                "producer boots from a ~780-bar seed and the replay starts "
                "elsewhere, and two starts agree to the last bit only after "
                "about 35 x period bars (measured: period 14 -> 470, 50 -> "
                "1758, 200 -> never within 7000). Above 780 / 35 ~= 22 the live "
                "and replayed value of the SAME bar would differ while both "
                "looked correct. Use williams_r, whose window forgets, for a "
                "longer lookback"
            )

    if op.name == "between" and out["lo"] > out["hi"]:
        raise FieldSpecError(
            f"bad params: {where} has lo={out['lo']} > hi={out['hi']}, so the "
            "window is empty and the field would be permanently false"
        )
    if op.name in _BINARY_COMPARISONS:
        if len(inputs) == 2 and "const" in out:
            raise FieldSpecError(
                f"bad params: {where} has both a second input ({inputs[1]!r}) "
                "and a const — the right-hand side would be ambiguous"
            )
        if len(inputs) == 1 and "const" not in out:
            raise FieldSpecError(
                f"bad params: {where} has one input and no const, so it has no "
                "right-hand side to compare against"
            )
    return out


def _parse_field(
    raw: Any,
    *,
    index: int,
    declared: Mapping[str, FieldSpec],
    later: frozenset[str],
) -> FieldSpec:
    mapping = _require_mapping(raw, f"fields[{index}]")
    _reject_unknown_keys(mapping, _FIELD_KEYS, f"fields[{index}]")

    name = mapping.get("name")
    if not isinstance(name, str) or not name:
        raise FieldSpecError(f"fields[{index}]: name must be a non-empty string")
    if name in declared:
        raise FieldSpecError(f"duplicate name: field {name!r} is declared twice")

    op_name = mapping.get("op")
    if not isinstance(op_name, str) or not op_name:
        raise FieldSpecError(f"field {name!r}: op must be a non-empty string")
    op = CATALOG.get(op_name)
    if op is None:
        raise FieldSpecError(
            f"unknown op: field {name!r} uses op {op_name!r}, which "
            f"{CATALOG_VERSION} does not define; known ops: "
            f"{list(known_op_names())}"
        )

    inputs = _parse_inputs(mapping.get("inputs"), name)
    if not op.accepts_input_count(len(inputs)):
        raise FieldSpecError(
            f"arity: field {name!r} (op {op_name!r}) takes {op.arity_text()} "
            f"input(s), got {len(inputs)}"
        )
    for position, ref in enumerate(inputs):
        referenced = _resolve_reference(
            ref,
            field_name=name,
            what=f"input[{position}]",
            declared=declared,
            later=later,
        )
        if op.accepts is not None and referenced.returns is not op.accepts:
            raise FieldSpecError(
                f"value kind: field {name!r} (op {op_name!r}) requires "
                f"{op.accepts.value} inputs, but input[{position}] {ref!r} "
                f"carries {referenced.returns.value}"
            )
        if op.none_policy is NonePolicy.REFUSE:
            # all / any / not: no reading for "no value yet", so the operand
            # must be definite on every bar — checked here, at boot, not on
            # whichever bar first lands inside the warmup.
            _assert_definite(
                referenced,
                field_name=name,
                op=op,
                what=f"input[{position}]",
                declared=declared,
            )

    # SAFETY: only an ABSENT `params` means «declares none» — a key written with an empty
    # value asked for parameters and named none, and reading it as absent silently takes
    # every default (reachable on the ops whose params are all optional)
    params_mapping = (
        _require_mapping(mapping["params"], f"field {name!r} params")
        if "params" in mapping
        else {}
    )
    params = _validate_params(
        field_name=name,
        op=op,
        raw_params=params_mapping,
        inputs=inputs,
        declared=declared,
        later=later,
    )
    return FieldSpec(name=name, inputs=inputs, params=params, op=op)


# ---------------------------------------------------------------------------
# Publish parsing
# ---------------------------------------------------------------------------


def _parse_scale(raw: Any, *, where: str) -> ScaleSpec:
    mapping = _require_mapping(raw, f"{where} scale")
    _reject_unknown_keys(mapping, _SCALE_KEYS, f"{where} scale")
    missing = sorted(_SCALE_KEYS - set(mapping))
    if missing:
        raise FieldSpecError(f"publish: {where} scale is missing {missing}")
    mult = _as_int(mapping["mult"], what=f"{where} scale mult", minimum=1)
    rounding = mapping["round"]
    if rounding not in ROUNDING_MODES:
        raise FieldSpecError(
            f"publish: {where} scale round={rounding!r} is unknown; "
            f"known modes: {sorted(ROUNDING_MODES)}"
        )
    return ScaleSpec(mult=mult, rounding=rounding)


def _parse_snap(raw: Any, *, where: str) -> SnapSpec:
    mapping = _require_mapping(raw, f"{where} snap")
    _reject_unknown_keys(mapping, _SNAP_KEYS, f"{where} snap")
    missing = sorted(_SNAP_REQUIRED_KEYS - set(mapping))
    if missing:
        raise FieldSpecError(f"publish: {where} snap is missing {missing}")
    grid = mapping["grid"]
    if grid not in GRID_NAMES:
        raise FieldSpecError(
            f"publish: {where} snap grid={grid!r} is unknown; "
            f"known grids: {sorted(GRID_NAMES)}"
        )
    direction = mapping["to"]
    if direction not in SNAP_DIRECTIONS:
        raise FieldSpecError(
            f"publish: {where} snap to={direction!r} is unknown; "
            f"known directions: {sorted(SNAP_DIRECTIONS)}"
        )
    # SAFETY: only an ABSENT key means «no walk» — a key written with an empty value
    # (`offset_ticks:`, `~`, `null`) is a declaration that meant to move the price and
    # says nothing, and treating it as absent publishes the unwalked close as the
    # order price, which is the #1446 incident
    if "offset_ticks" not in mapping:
        return SnapSpec(grid=grid, to=direction)
    raw_offset = mapping["offset_ticks"]
    if isinstance(raw_offset, bool) or not isinstance(raw_offset, int):
        raise FieldSpecError(
            f"publish: {where} snap offset_ticks={raw_offset!r} must be an "
            "integer — a rung count is whole, and the sign is the direction"
        )
    if raw_offset == 0:
        raise FieldSpecError(
            f"publish: {where} snap offset_ticks=0 moves nothing; omit the key "
            "rather than declaring a walk that does not happen"
        )
    return SnapSpec(grid=grid, to=direction, offset_ticks=raw_offset)


def _parse_publish(
    raw: Any,
    *,
    index: int,
    declared: Mapping[str, FieldSpec],
    taken: Mapping[str, str],
) -> PublishSpec:
    mapping = _require_mapping(raw, f"publish[{index}]")
    _reject_unknown_keys(mapping, _PUBLISH_KEYS, f"publish[{index}]")

    field = mapping.get("field")
    if not isinstance(field, str) or not field:
        raise FieldSpecError(f"publish[{index}]: field must be a non-empty string")
    if field not in declared:
        raise FieldSpecError(
            f"publish: entry {index} names field {field!r}, which no field " "declares"
        )
    published_as = mapping.get("as", field)
    if not isinstance(published_as, str) or not published_as:
        raise FieldSpecError(
            f"publish: entry {index} ('{field}') has a non-string 'as' name "
            f"{published_as!r}"
        )
    if published_as in taken:
        raise FieldSpecError(
            f"duplicate name: published name {published_as!r} is used by both "
            f"{taken[published_as]!r} and {field!r}"
        )

    where = f"entry {index} ('{field}')"
    spec = declared[field]
    if _may_be_missing(spec, declared):
        # A published field must be definite on every emitted bar: the kernel's
        # journal reader refuses the whole poll on a missing key
        # (``tos/runtime/src/tos_runtime/marketfeed/journal.py``).
        raise FieldSpecError(
            f"publish: {where} names a field (op {spec.op_name!r}) which has "
            "no value during warmup — a published field must be definite on "
            "every bar; resolve it with 'permissive' first"
        )
    kind = spec.returns
    # SAFETY: only an ABSENT key means «not declared» — one written with an empty value
    # (`snap:`, `~`, `null`) asked for a grid or a scale and said nothing. Reading snap as
    # absent publishes a price that was neither snapped nor walked; reading either as
    # absent on a field that may carry neither drops the refusal that says so
    has_scale = "scale" in mapping
    has_snap = "snap" in mapping
    raw_scale = mapping["scale"] if has_scale else None
    raw_snap = mapping["snap"] if has_snap else None
    if kind is ValueKind.NUMBER:
        if raw_scale is None:
            raise FieldSpecError(
                f"publish: {where} carries a number, which the kernel cannot "
                "compare — it needs a scale {mult, round}"
            )
        scale: ScaleSpec | None = _parse_scale(raw_scale, where=where)
        snap = _parse_snap(raw_snap, where=where) if has_snap else None
    else:
        if has_scale:
            raise FieldSpecError(
                f"publish: {where} carries {kind.value}, which is published as "
                "is — a scale is meaningless for it"
            )
        if has_snap:
            raise FieldSpecError(
                f"publish: {where} carries {kind.value}, which sits on no price "
                "grid — a snap is meaningless for it"
            )
        scale = None
        snap = None
    return PublishSpec(field=field, name=published_as, scale=scale, snap=snap)


# ---------------------------------------------------------------------------
# Seed parsing
# ---------------------------------------------------------------------------


def _parse_seed(raw: Any, *, declared: Mapping[str, FieldSpec]) -> SeedSpec:
    """Validate the optional ``seed:`` block, or refuse.

    The block says how long a seed the producer must assemble before the first
    decision: how many samples, which bars are samples, and whether the frame's
    first session counts. Every value is checked against the fields declared
    above it, so a seed sized for one window and consumed by another is a load
    refusal rather than a window that silently never fills.
    """
    mapping = _require_mapping(raw, "seed")
    _reject_unknown_keys(mapping, _SEED_KEYS, "seed")
    missing = sorted(_SEED_KEYS - set(mapping))
    if missing:
        raise FieldSpecError(
            f"seed: missing key(s) {missing}; all of {sorted(_SEED_KEYS)} are "
            "required once a seed is declared — a defaulted one would be a seed "
            "length nobody wrote down"
        )

    min_samples = _as_int(mapping["min_samples"], what="seed min_samples", minimum=1)

    gate_name = mapping["sample_when"]
    if not isinstance(gate_name, str) or not gate_name:
        raise FieldSpecError(
            f"bad params: seed sample_when must name a boolean field, got "
            f"{gate_name!r}"
        )
    gate = _resolve_reference(
        gate_name,
        field_name="seed",
        what="sample_when",
        declared=declared,
        later=frozenset(),
    )
    if gate.returns is not ValueKind.BOOL:
        raise FieldSpecError(
            f"value kind: seed sample_when names {gate_name!r}, which carries "
            f"{gate.returns.value}, not bool"
        )
    if _may_be_missing(gate, declared):
        raise FieldSpecError(
            f"may be missing: seed sample_when names {gate_name!r}, which has no "
            "value during warmup — a bar with no verdict can be neither counted "
            "nor skipped, so the seed length would depend on where the warmup "
            "ended; resolve it with 'permissive' first"
        )

    for spec in declared.values():
        # Every windowed field sampling on this gate is what the seed exists to
        # fill, so a window longer than the seed is a field that is None on the
        # first decided bar however conforming the seed was. Until 2026-12-16
        # this agreement was checked between `fields.yaml` and the legacy
        # strategy YAML the seed length used to come from; both operands are in
        # this file now, so the loader checks it here.
        if spec.params.get("sample_when") != gate_name or "window" not in spec.params:
            continue
        window = int(spec.params["window"])
        if window > min_samples:
            raise FieldSpecError(
                f"seed: min_samples={min_samples} is shorter than field "
                f"{spec.name!r} (op {spec.op_name!r}), which samples on "
                f"{gate_name!r} over a window of {window} — a seed this long "
                "cannot fill that window, so the field has no value on the "
                "first bar the session decides on"
            )

    skip_first_session = _as_bool(
        mapping["skip_first_session"], what="seed skip_first_session"
    )
    if not skip_first_session:
        # A producer evaluates the frame's first session WITHOUT deciding on it
        # (``FieldEvaluator.warm``): the frame-wide indicators advance, the
        # ``gated_*`` windows deliberately do not. So those bars hold no
        # ``sample_when`` verdict at all, and the windows this seed exists to
        # fill never took them. Accepting `false` would report a seed longer
        # than the window it feeds and start a session on an unfilled window.
        raise FieldSpecError(
            "seed: skip_first_session=false, but the producer warms the frame's "
            "first session instead of deciding on it, so its bars are never "
            "samples of the gated windows this seed fills — counting them would "
            "report a seed that the window it feeds does not hold"
        )

    return SeedSpec(
        min_samples=min_samples,
        sample_when=gate_name,
        skip_first_session=skip_first_session,
    )


# ---------------------------------------------------------------------------
# Document parsing
# ---------------------------------------------------------------------------


def parse_fields_document(raw: Any) -> FieldsDocument:
    """Validate an already-parsed ``fields.yaml`` mapping.

    Pure: no file system, no YAML. :func:`load_fields_file` is the thin wrapper
    that reads a path.

    Args:
        raw: The document as a mapping (what ``yaml.safe_load`` returns).

    Returns:
        The validated document.

    Raises:
        FieldSpecError: on any refusal listed in the module docstring.
    """
    document = _require_mapping(raw, "fields document")
    _reject_unknown_keys(document, _DOCUMENT_KEYS, "fields document")

    schema = document.get("schema")
    if schema != SCHEMA_VERSION:
        raise FieldSpecError(
            f"unknown schema: {schema!r}; this loader reads {SCHEMA_VERSION!r}"
        )
    catalog = document.get("catalog")
    if catalog != CATALOG_VERSION:
        raise FieldSpecError(
            f"catalog version: document pins {catalog!r} but the loaded catalog "
            f"is {CATALOG_VERSION!r} — the ops may have changed meaning, so the "
            "declaration is refused rather than reinterpreted"
        )

    raw_fields = document.get("fields")
    if not isinstance(raw_fields, Sequence) or isinstance(raw_fields, str):
        raise FieldSpecError("fields must be a non-empty list")
    if not raw_fields:
        raise FieldSpecError("fields must be a non-empty list")

    names_in_order: list[str] = []
    for entry in raw_fields:
        if isinstance(entry, Mapping):
            candidate = entry.get("name")
            if isinstance(candidate, str):
                names_in_order.append(candidate)

    declared: dict[str, FieldSpec] = {}
    specs: list[FieldSpec] = []
    for index, entry in enumerate(raw_fields):
        later = frozenset(names_in_order[index + 1 :])
        spec = _parse_field(entry, index=index, declared=declared, later=later)
        specs.append(spec)
        declared[spec.name] = spec

    raw_publish = document.get("publish")
    if not isinstance(raw_publish, Sequence) or isinstance(raw_publish, str):
        raise FieldSpecError("publish must be a non-empty list")
    if not raw_publish:
        raise FieldSpecError("publish must be a non-empty list")

    taken: dict[str, str] = {}
    published: list[PublishSpec] = []
    for index, entry in enumerate(raw_publish):
        publish_spec = _parse_publish(
            entry, index=index, declared=declared, taken=taken
        )
        taken[publish_spec.name] = publish_spec.field
        published.append(publish_spec)

    # SAFETY: only an ABSENT `seed` means «no seed block» — the producer, replay, probe
    # and equivalence check already refuse a declaration with no seed, so this check does
    # not stop a seedless run; it refuses the empty value here, at load, instead of
    # letting it be reported downstream as a block nobody wrote
    seed = (
        _parse_seed(document["seed"], declared=declared) if "seed" in document else None
    )

    return FieldsDocument(
        fields=tuple(specs),
        publish=tuple(published),
        seed=seed,
        catalog=CATALOG_VERSION,
        schema=SCHEMA_VERSION,
    )


def _may_be_missing(spec: FieldSpec, declared: Mapping[str, FieldSpec]) -> bool:
    """Return whether *spec* can evaluate to ``None`` on some bar.

    ``permissive`` resolves a missing value, so it never can. A field whose op
    has a warmup (:data:`~shared.indicators.fields.catalog.WARMUP_MISSING_OPS`:
    the ``gated_*`` windows, ``rsi``, ``williams_r``) is ``None`` until that
    warmup completes, so it always can. Everything else inherits the answer from
    its inputs — which terminates because an input is always an EARLIER field (a
    forward reference is refused), so the graph is acyclic.
    """
    if spec.op.none_policy is NonePolicy.RESOLVE:
        return False
    if spec.op_name in WARMUP_MISSING_OPS:
        return True
    if spec.op.none_policy is NonePolicy.REFUSE:
        # all / any / not are themselves refused a missing operand, so their
        # own value is definite whenever they loaded.
        return False
    return any(_may_be_missing(declared[ref], declared) for ref in spec.inputs)


def load_fields_file(path: Path | str) -> FieldsDocument:
    """Read and validate the ``fields.yaml`` at *path*.

    Args:
        path: Path to the declaration file.

    Returns:
        The validated document.

    Raises:
        FieldSpecError: on any refusal listed in the module docstring, and on
            YAML that does not parse.
    """
    file_path = Path(path)
    try:
        raw = yaml.safe_load(file_path.read_bytes().decode("utf-8"))
    except yaml.YAMLError as exc:
        raise FieldSpecError(f"{file_path}: not valid YAML ({exc})") from exc
    try:
        return parse_fields_document(raw)
    except FieldSpecError as exc:
        raise FieldSpecError(f"{file_path}: {exc}") from exc


__all__ = [
    "SCHEMA_VERSION",
    "FieldSpec",
    "FieldsDocument",
    "PublishSpec",
    "ScaleSpec",
    "SeedSpec",
    "load_fields_file",
    "parse_fields_document",
]
