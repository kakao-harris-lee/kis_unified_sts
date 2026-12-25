"""Every ``fields.yaml`` refusal, by name."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
import yaml

from shared.indicators.fields import (
    CATALOG_VERSION,
    SCHEMA_VERSION,
    FieldSpecError,
    load_fields_file,
    parse_fields_document,
)

from .conftest import document

_CLOSE: dict[str, Any] = {"name": "close", "op": "bar.close"}
_POSITIVE: dict[str, Any] = {
    "name": "positive",
    "op": "gt",
    "inputs": ["close"],
    "params": {"const": 0},
}


def _refuse(raw: Any, match: str) -> str:
    with pytest.raises(FieldSpecError, match=match) as excinfo:
        parse_fields_document(raw)
    return str(excinfo.value)


class TestVersions:
    def test_a_valid_document_loads(self) -> None:
        loaded = parse_fields_document(document([_CLOSE, _POSITIVE]))
        assert loaded.schema == SCHEMA_VERSION
        assert loaded.catalog == CATALOG_VERSION
        assert [spec.name for spec in loaded.fields] == ["close", "positive"]
        assert [entry.name for entry in loaded.publish] == ["positive"]

    def test_unknown_schema(self) -> None:
        _refuse(
            document([_CLOSE, _POSITIVE], schema="tos-fields/2"),
            "unknown schema",
        )

    def test_missing_schema(self) -> None:
        raw = document([_CLOSE, _POSITIVE])
        del raw["schema"]
        _refuse(raw, "unknown schema")

    def test_catalog_version_mismatch(self) -> None:
        """A catalog bump must not silently reinterpret a shipped declaration."""
        message = _refuse(
            document([_CLOSE, _POSITIVE], catalog="tos-field-catalog/2"),
            "catalog version",
        )
        assert CATALOG_VERSION in message

    def test_unknown_top_level_key(self) -> None:
        raw = document([_CLOSE, _POSITIVE])
        raw["publsh"] = []
        _refuse(raw, "unknown key")


class TestFieldList:
    def test_fields_must_be_a_non_empty_list(self) -> None:
        raw = document([_CLOSE])
        raw["fields"] = []
        _refuse(raw, "fields must be a non-empty list")
        raw["fields"] = {"name": "close", "op": "bar.close"}
        _refuse(raw, "fields must be a non-empty list")

    def test_unknown_field_key(self) -> None:
        _refuse(
            document([{"name": "close", "op": "bar.close", "parms": {}}]),
            "unknown key",
        )

    def test_missing_name(self) -> None:
        _refuse(document([{"op": "bar.close"}]), "name must be a non-empty string")

    def test_unknown_op(self) -> None:
        message = _refuse(
            document([{"name": "probe", "op": "bar.typical_price"}]),
            "unknown op",
        )
        assert "bar.close" in message

    def test_duplicate_field_name(self) -> None:
        _refuse(
            document([_CLOSE, dict(_CLOSE), _POSITIVE]),
            "duplicate name",
        )


class TestReferences:
    def test_cycle_self_reference(self) -> None:
        _refuse(
            document([{"name": "loop", "op": "not", "inputs": ["loop"]}]),
            "cycle",
        )

    def test_forward_reference(self) -> None:
        """Fields may only read EARLIER fields — that is what makes a longer"""
        _refuse(
            document(
                [
                    {"name": "a", "op": "not", "inputs": ["b"]},
                    {"name": "b", "op": "not", "inputs": ["a"]},
                ]
            ),
            "forward reference",
        )

    def test_unknown_reference(self) -> None:
        _refuse(
            document([{"name": "probe", "op": "abs", "inputs": ["nope"]}]),
            "unknown reference",
        )

    def test_sample_when_forward_reference(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    {
                        "name": "probe",
                        "op": "gated_lag",
                        "inputs": ["close"],
                        "params": {"sample_when": "later"},
                    },
                    _POSITIVE,
                    {"name": "later", "op": "not", "inputs": ["positive"]},
                ]
            ),
            "forward reference",
        )


class TestArityAndKinds:
    def test_too_few_inputs(self) -> None:
        _refuse(
            document([_CLOSE, {"name": "probe", "op": "ratio_z", "inputs": ["close"]}]),
            "arity",
        )

    def test_too_many_inputs(self) -> None:
        _refuse(
            document(
                [_CLOSE, {"name": "probe", "op": "abs", "inputs": ["close", "close"]}]
            ),
            "arity",
        )

    def test_a_bool_where_a_number_is_required(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    _POSITIVE,
                    {"name": "probe", "op": "abs", "inputs": ["positive"]},
                ]
            ),
            "value kind",
        )

    def test_a_number_where_a_bool_is_required(self) -> None:
        _refuse(
            document([_CLOSE, {"name": "probe", "op": "all", "inputs": ["close"]}]),
            "value kind",
        )

    def test_a_string_where_a_number_is_required(self) -> None:
        _refuse(
            document(
                [
                    {"name": "token", "op": "session.token"},
                    {"name": "probe", "op": "abs", "inputs": ["token"]},
                ]
            ),
            "value kind",
        )

    def test_sample_when_must_name_a_bool(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    {
                        "name": "probe",
                        "op": "gated_lag",
                        "inputs": ["close"],
                        "params": {"sample_when": "close"},
                    },
                    _POSITIVE,
                ]
            ),
            "value kind",
        )


class TestParams:
    @pytest.mark.parametrize(
        ("params", "match"),
        [
            ({"periods": 14}, "unknown parameter"),
            (None, "params must be a mapping"),
        ],
        ids=["unknown-parameter", "empty"],
    )
    def test_params_the_loader_cannot_read(self, params: Any, match: str) -> None:
        _refuse(
            document([{"name": "probe", "op": "atr", "params": params}]),
            match,
        )

    def test_missing_required_parameter(self) -> None:
        _refuse(document([{"name": "probe", "op": "atr"}]), "missing required")

    def test_non_integer_count(self) -> None:
        _refuse(
            document([{"name": "probe", "op": "atr", "params": {"period": 14.5}}]),
            "must be an integer",
        )

    def test_count_below_one(self) -> None:
        _refuse(
            document([{"name": "probe", "op": "atr", "params": {"period": 0}}]),
            "must be >= 1",
        )

    @pytest.mark.parametrize("op", ["rsi", "williams_r"])
    def test_momentum_period_is_required(self, op: str) -> None:
        """No default period: a declaration that omits it is refused, not 14."""
        message = _refuse(document([{"name": "probe", "op": op}]), "missing required")
        assert "'period'" in message

    @pytest.mark.parametrize("op", ["rsi", "williams_r"])
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (14.5, "must be an integer"),
            ("14", "must be an integer"),
            (True, "must be an integer"),
            (0, "must be >= 1"),
            (-3, "must be >= 1"),
        ],
    )
    def test_momentum_period_must_be_a_positive_integer(
        self, op: str, value: object, expected: str
    ) -> None:
        _refuse(
            document([{"name": "probe", "op": op, "params": {"period": value}}]),
            expected,
        )

    @pytest.mark.parametrize("op", ["rsi", "williams_r"])
    def test_momentum_period_of_one_is_refused(self, op: str) -> None:
        """TA-Lib returns TA_BAD_PARAM below 2, so a value it will not compute"""
        message = _refuse(
            document([{"name": "probe", "op": op, "params": {"period": 1}}]),
            "TA-Lib",
        )
        assert "period=1" in message

    def test_rsi_period_above_the_catalog_bound_is_refused(self) -> None:
        """Wilder memory outlives the live seed above ~780/35 bars."""
        message = _refuse(
            document([{"name": "probe", "op": "rsi", "params": {"period": 21}}]),
            "above the catalog's limit",
        )
        assert "35 x period" in message
        assert "williams_r" in message

    def test_rsi_at_the_bound_still_loads(self) -> None:
        loaded = parse_fields_document(
            document(
                [
                    {"name": "ind", "op": "rsi", "params": {"period": 20}},
                    {
                        "name": "raw",
                        "op": "gt",
                        "inputs": ["ind"],
                        "params": {"const": 0},
                    },
                    {"name": "probe", "op": "permissive", "inputs": ["raw"]},
                ]
            )
        )
        assert loaded.fields[0].params["period"] == 20

    def test_williams_r_has_no_upper_bound(self) -> None:
        """Its window forgets, so a long lookback has no seed dependence."""
        loaded = parse_fields_document(
            document(
                [
                    {"name": "ind", "op": "williams_r", "params": {"period": 780}},
                    {
                        "name": "raw",
                        "op": "lt",
                        "inputs": ["ind"],
                        "params": {"const": 0},
                    },
                    {"name": "probe", "op": "permissive", "inputs": ["raw"]},
                ]
            )
        )
        assert loaded.fields[0].params["period"] == 780

    @pytest.mark.parametrize("op", ["rsi", "williams_r"])
    def test_momentum_takes_no_other_parameter(self, op: str) -> None:
        _refuse(
            document(
                [{"name": "probe", "op": op, "params": {"period": 14, "window": 30}}]
            ),
            "unknown parameter",
        )

    @pytest.mark.parametrize("op", ["rsi", "williams_r"])
    def test_momentum_takes_no_inputs(self, op: str) -> None:
        """They read the bar, not an earlier field — an input is a typo."""
        _refuse(
            document(
                [
                    {"name": "close", "op": "bar.close"},
                    {
                        "name": "probe",
                        "op": op,
                        "inputs": ["close"],
                        "params": {"period": 14},
                    },
                ]
            ),
            "arity",
        )

    def test_percentile_out_of_range(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    _POSITIVE,
                    {
                        "name": "probe",
                        "op": "gated_percentile",
                        "inputs": ["close"],
                        "params": {
                            "q": 120,
                            "window": 10,
                            "warmup": 2,
                            "sample_when": "positive",
                        },
                    },
                ]
            ),
            r"must be in \[0, 100\]",
        )

    def test_warmup_above_window(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    _POSITIVE,
                    {
                        "name": "probe",
                        "op": "gated_max",
                        "inputs": ["close"],
                        "params": {"window": 5, "warmup": 6, "sample_when": "positive"},
                    },
                ]
            ),
            "permanently None",
        )

    def test_between_with_an_empty_window(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    {
                        "name": "probe",
                        "op": "between",
                        "inputs": ["close"],
                        "params": {"lo": 10, "hi": 5},
                    },
                ]
            ),
            "window is empty",
        )

    def test_comparison_with_both_a_second_input_and_a_const(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    {
                        "name": "probe",
                        "op": "ge",
                        "inputs": ["close", "close"],
                        "params": {"const": 1},
                    },
                ]
            ),
            "ambiguous",
        )

    def test_comparison_with_no_right_hand_side(self) -> None:
        _refuse(
            document([_CLOSE, {"name": "probe", "op": "ge", "inputs": ["close"]}]),
            "no right-hand side",
        )

    @pytest.mark.parametrize("literal", [".nan", ".inf", "-.inf"])
    def test_non_finite_const(self, literal: str) -> None:
        """``gt const: .nan`` used to LOAD and then be false on every bar."""
        raw = yaml.safe_load(
            "schema: tos-fields/1\n"
            f"catalog: {CATALOG_VERSION}\n"
            "fields:\n"
            "  - {name: close, op: bar.close}\n"
            f"  - {{name: probe, op: gt, inputs: [close], params: {{const: {literal}}}}}\n"
            "publish:\n"
            "  - {field: probe}\n"
        )
        assert not math.isfinite(raw["fields"][1]["params"]["const"])
        _refuse(raw, "must be finite")

    @pytest.mark.parametrize("bound", ["lo", "hi"])
    def test_non_finite_between_bound(self, bound: str) -> None:
        """``between lo: .nan`` is the same hazard on a window bound."""
        params = {"lo": 15, "hi": 345}
        params[bound] = float("nan")
        _refuse(
            document(
                [
                    _CLOSE,
                    {
                        "name": "probe",
                        "op": "between",
                        "inputs": ["close"],
                        "params": params,
                    },
                ]
            ),
            "must be finite",
        )

    @pytest.mark.parametrize("literal", [".nan", ".inf", "-.inf"])
    def test_non_finite_const_op_value(self, literal: str) -> None:
        """A non-finite literal field would poison every comparison below it."""
        raw = yaml.safe_load(
            "schema: tos-fields/1\n"
            f"catalog: {CATALOG_VERSION}\n"
            "fields:\n"
            f"  - {{name: k, op: const, params: {{value: {literal}}}}}\n"
            "  - {name: probe, op: gt, inputs: [k], params: {const: 0}}\n"
            "publish:\n"
            "  - {field: probe}\n"
        )
        assert not math.isfinite(raw["fields"][0]["params"]["value"])
        _refuse(raw, "must be finite")

    def test_const_requires_a_value(self) -> None:
        _refuse(document([{"name": "k", "op": "const"}]), "missing required")

    def test_const_value_must_be_a_number(self) -> None:
        _refuse(
            document([{"name": "k", "op": "const", "params": {"value": "1.0"}}]),
            "must be a number",
        )

    def test_const_takes_no_inputs(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    {
                        "name": "k",
                        "op": "const",
                        "inputs": ["close"],
                        "params": {"value": 1.0},
                    },
                ]
            ),
            "arity",
        )

    def test_non_finite_mult(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    {
                        "name": "probe",
                        "op": "ge",
                        "inputs": ["close"],
                        "params": {"const": 1.0, "mult": float("inf")},
                    },
                ]
            ),
            "must be finite",
        )

    def test_bad_time_literal(self) -> None:
        _refuse(
            document([{"name": "probe", "op": "time_ge", "params": {"at": "15h40"}}]),
            "not a 'HH:MM'",
        )

    def test_non_bool_when_missing(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    _POSITIVE,
                    {
                        "name": "probe",
                        "op": "permissive",
                        "inputs": ["positive"],
                        "params": {"when_missing": "yes"},
                    },
                ]
            ),
            "must be true or false",
        )

    def test_open_anchor_bounds(self) -> None:
        _refuse(
            document(
                [
                    {
                        "name": "probe",
                        "op": "session.minutes_since_open",
                        "params": {"open_hour": 24, "open_minute": 0},
                    }
                ]
            ),
            "must be <= 23",
        )
        _refuse(
            document(
                [
                    {
                        "name": "probe",
                        "op": "session.minutes_since_open",
                        "params": {"open_hour": 8, "open_minute": 60},
                    }
                ]
            ),
            "must be <= 59",
        )


_MAYBE_MISSING: list[dict[str, Any]] = [
    _CLOSE,
    {"name": "t", "op": "gt", "inputs": ["close"], "params": {"const": 0}},
    {
        "name": "lag",
        "op": "gated_lag",
        "inputs": ["close"],
        "params": {"sample_when": "t"},
    },
    {"name": "raw", "op": "gt", "inputs": ["close", "lag"]},
]


class TestMayBeMissing:
    """A missing value must be refused at LOAD, not on the first warmup bar."""

    def test_all_operand_that_may_be_missing(self) -> None:
        message = _refuse(
            document(
                [*_MAYBE_MISSING, {"name": "bad", "op": "all", "inputs": ["t", "raw"]}]
            ),
            "may be missing",
        )
        assert "'raw'" in message

    @pytest.mark.parametrize("op", ["all", "any"])
    def test_any_boolean_combinator(self, op: str) -> None:
        _refuse(
            document(
                [*_MAYBE_MISSING, {"name": "bad", "op": op, "inputs": ["t", "raw"]}]
            ),
            "may be missing",
        )

    def test_not_operand_that_may_be_missing(self) -> None:
        _refuse(
            document(
                [*_MAYBE_MISSING, {"name": "bad", "op": "not", "inputs": ["raw"]}]
            ),
            "may be missing",
        )

    def test_sample_when_that_may_be_missing(self) -> None:
        _refuse(
            document(
                [
                    *_MAYBE_MISSING,
                    {
                        "name": "bad",
                        "op": "gated_max",
                        "inputs": ["close"],
                        "params": {"window": 3, "warmup": 1, "sample_when": "raw"},
                    },
                    {"name": "out", "op": "permissive", "inputs": ["raw"]},
                ]
            ),
            "may be missing",
        )

    def test_missingness_propagates_through_a_chain(self) -> None:
        """``abs(ratio_z(..., lag))`` is missing too — the check is transitive."""
        _refuse(
            document(
                [
                    *_MAYBE_MISSING,
                    {"name": "z", "op": "ratio_z", "inputs": ["close", "lag", "close"]},
                    {"name": "az", "op": "abs", "inputs": ["z"]},
                    {
                        "name": "far",
                        "op": "gt",
                        "inputs": ["az"],
                        "params": {"const": 1},
                    },
                    {"name": "bad", "op": "all", "inputs": ["t", "far"]},
                ]
            ),
            "may be missing",
        )

    def test_permissive_makes_it_definite(self) -> None:
        """The escape hatch, and the only one: wrap it in ``permissive``."""
        loaded = parse_fields_document(
            document(
                [
                    *_MAYBE_MISSING,
                    {"name": "ok", "op": "permissive", "inputs": ["raw"]},
                    {"name": "good", "op": "all", "inputs": ["t", "ok"]},
                ]
            )
        )
        assert [spec.name for spec in loaded.fields][-1] == "good"

    @pytest.mark.parametrize(
        ("op", "params"),
        [("rsi", {"period": 14}), ("williams_r", {"period": 14})],
    )
    def test_a_momentum_indicator_may_be_missing(
        self, op: str, params: dict[str, Any]
    ) -> None:
        """Their warmup is a hole in the field, so the same rule applies."""
        message = _refuse(
            document(
                [
                    _CLOSE,
                    _POSITIVE,
                    {"name": "ind", "op": op, "params": params},
                    {
                        "name": "low",
                        "op": "lt",
                        "inputs": ["ind"],
                        "params": {"const": 30},
                    },
                    {"name": "bad", "op": "all", "inputs": ["positive", "low"]},
                ]
            ),
            "may be missing",
        )
        assert "'low'" in message

    @pytest.mark.parametrize("op", ["rsi", "williams_r"])
    def test_a_momentum_indicator_cannot_be_published_raw(self, op: str) -> None:
        """A published field must be definite on every emitted bar."""
        _refuse(
            document(
                [
                    _CLOSE,
                    {"name": "ind", "op": op, "params": {"period": 14}},
                ],
                [{"field": "ind", "scale": {"mult": 100, "round": "half_up"}}],
            ),
            "no value during warmup",
        )

    @pytest.mark.parametrize("op", ["rsi", "williams_r"])
    def test_permissive_is_how_a_momentum_gate_is_published(self, op: str) -> None:
        """The shape a tenant actually writes: compare, resolve, publish."""
        loaded = parse_fields_document(
            document(
                [
                    _CLOSE,
                    {"name": "ind", "op": op, "params": {"period": 14}},
                    {
                        "name": "low_raw",
                        "op": "lt",
                        "inputs": ["ind"],
                        "params": {"const": 30},
                    },
                    {
                        "name": "low",
                        "op": "permissive",
                        "inputs": ["low_raw"],
                        "params": {"when_missing": False},
                    },
                ],
                [{"field": "low"}],
            )
        )
        assert loaded.publish[0].name == "low"
        assert loaded.publish[0].scale is None

    def test_an_atr_is_definite_and_still_loads(self) -> None:
        """The other side of the set: ``atr`` has a partial window, not a hole."""
        loaded = parse_fields_document(
            document(
                [
                    _CLOSE,
                    {"name": "atr", "op": "atr", "params": {"period": 14}},
                    {
                        "name": "good",
                        "op": "gt",
                        "inputs": ["atr"],
                        "params": {"const": 0},
                    },
                ],
                [{"field": "good"}],
            )
        )
        assert loaded.fields[-1].name == "good"

    def test_a_definite_operand_still_loads(self) -> None:
        loaded = parse_fields_document(
            document(
                [
                    _CLOSE,
                    _POSITIVE,
                    {"name": "good", "op": "not", "inputs": ["positive"]},
                ]
            )
        )
        assert loaded.fields[-1].name == "good"


class TestPublish:
    def test_publish_must_be_a_non_empty_list(self) -> None:
        raw = document([_CLOSE, _POSITIVE])
        raw["publish"] = []
        _refuse(raw, "publish must be a non-empty list")

    def test_publish_names_a_missing_field(self) -> None:
        _refuse(
            document([_CLOSE, _POSITIVE], [{"field": "hi_vol"}]),
            "which no field declares",
        )

    def test_duplicate_published_name(self) -> None:
        _refuse(
            document(
                [
                    _CLOSE,
                    _POSITIVE,
                    {"name": "other", "op": "not", "inputs": ["positive"]},
                ],
                [{"field": "positive", "as": "ok"}, {"field": "other", "as": "ok"}],
            ),
            "duplicate name",
        )

    def test_a_number_needs_a_scale(self) -> None:
        """The kernel drops a float at the border — an unscaled number is a"""
        _refuse(
            document([_CLOSE, _POSITIVE], [{"field": "close"}]),
            "it needs a scale",
        )

    @pytest.mark.parametrize(
        "scale",
        [{"mult": 100, "round": "half_up"}, None],
        ids=["filled", "empty"],
    )
    def test_a_bool_must_not_carry_a_scale(self, scale: Any) -> None:
        _refuse(
            document([_CLOSE, _POSITIVE], [{"field": "positive", "scale": scale}]),
            "a scale is meaningless",
        )

    @pytest.mark.parametrize(
        "snap",
        [{"grid": "venue_tick_ladder", "to": "floor"}, None],
        ids=["filled", "empty"],
    )
    def test_a_bool_must_not_carry_a_snap(self, snap: Any) -> None:
        _refuse(
            document([_CLOSE, _POSITIVE], [{"field": "positive", "snap": snap}]),
            "a snap is meaningless",
        )

    @pytest.mark.parametrize(
        ("snap", "match"),
        [
            ({"grid": "krx_ticks", "to": "floor"}, "snap grid='krx_ticks' is unknown"),
            (
                {"grid": "venue_tick_ladder", "to": "nearest"},
                "snap to='nearest' is unknown",
            ),
            (None, "snap must be a mapping"),
        ],
        ids=["unknown-grid", "unknown-direction", "empty"],
    )
    def test_a_snap_the_loader_cannot_read(self, snap: Any, match: str) -> None:
        """A grid, a direction or a whole snap it cannot read publishes a raw price."""
        _refuse(
            document(
                [_CLOSE, _POSITIVE],
                [
                    {
                        "field": "close",
                        "as": "close_tick_x100",
                        "scale": {"mult": 100, "round": "half_up"},
                        "snap": snap,
                    }
                ],
            ),
            match,
        )

    @pytest.mark.parametrize(
        ("offset_ticks", "match"),
        [
            (0, "offset_ticks=0 moves nothing"),
            (1.5, "offset_ticks=1.5 must be an integer"),
            (True, "offset_ticks=True must be an integer"),
            (None, "offset_ticks=None must be an integer"),
        ],
        ids=["zero", "float", "bool", "empty"],
    )
    def test_an_offset_that_is_not_a_nonzero_integer(
        self, offset_ticks: Any, match: str
    ) -> None:
        """A rung count is whole and moves: anything else would publish a price."""
        _refuse(
            document(
                [_CLOSE, _POSITIVE],
                [
                    {
                        "field": "close",
                        "as": "close_tick_x100",
                        "scale": {"mult": 100, "round": "half_up"},
                        "snap": {
                            "grid": "venue_tick_ladder",
                            "to": "floor",
                            "offset_ticks": offset_ticks,
                        },
                    }
                ],
            ),
            match,
        )

    def test_unknown_rounding_mode(self) -> None:
        _refuse(
            document(
                [_CLOSE, _POSITIVE],
                [
                    {
                        "field": "close",
                        "as": "close_x100",
                        "scale": {"mult": 100, "round": "bankers"},
                    }
                ],
            ),
            "round='bankers' is unknown",
        )

    def test_scale_requires_both_keys(self) -> None:
        _refuse(
            document(
                [_CLOSE, _POSITIVE],
                [{"field": "close", "as": "close_x100", "scale": {"mult": 100}}],
            ),
            "scale is missing",
        )

    def test_scale_mult_must_be_a_positive_integer(self) -> None:
        for mult in (0, -100, 100.0):
            _refuse(
                document(
                    [_CLOSE, _POSITIVE],
                    [
                        {
                            "field": "close",
                            "as": "close_x100",
                            "scale": {"mult": mult, "round": "half_up"},
                        }
                    ],
                ),
                "scale mult",
            )

    def test_as_defaults_to_the_field_name(self) -> None:
        loaded = parse_fields_document(document([_CLOSE, _POSITIVE]))
        assert loaded.publish[0].name == "positive"
        assert loaded.publish[0].field == "positive"
        assert loaded.publish[0].scale is None


class TestLoadFromFile:
    def test_loads_a_file(self, tmp_path: Path) -> None:
        path = tmp_path / "fields.yaml"
        path.write_text(
            "schema: tos-fields/1\n"
            f"catalog: {CATALOG_VERSION}\n"
            "fields:\n"
            "  - {name: close, op: bar.close}\n"
            "  - {name: eod, op: time_ge, params: {at: '15:40'}}\n"
            "publish:\n"
            "  - {field: close, as: close_x100, scale: {mult: 100, round: half_up}}\n"
            "  - {field: eod}\n",
            encoding="utf-8",
        )
        loaded = load_fields_file(path)
        assert [entry.name for entry in loaded.publish] == ["close_x100", "eod"]
        assert loaded.publish[0].scale is not None
        assert loaded.publish[0].scale.mult == 100

    def test_a_refusal_names_the_file(self, tmp_path: Path) -> None:
        path = tmp_path / "fields.yaml"
        path.write_text("schema: tos-fields/9\n", encoding="utf-8")
        with pytest.raises(FieldSpecError, match=r"fields\.yaml: unknown schema"):
            load_fields_file(path)

    def test_invalid_yaml(self, tmp_path: Path) -> None:
        path = tmp_path / "fields.yaml"
        path.write_text("schema: [unterminated\n", encoding="utf-8")
        with pytest.raises(FieldSpecError, match="not valid YAML"):
            load_fields_file(path)


class TestSeed:
    """The optional ``seed:`` block — how long a seed a producer must build."""

    @staticmethod
    def _with_seed(seed: Any) -> dict[str, Any]:
        raw = document([_CLOSE, _POSITIVE])
        raw["seed"] = seed
        return raw

    _GOOD: dict[str, Any] = {
        "min_samples": 780,
        "sample_when": "positive",
        "skip_first_session": True,
    }

    def test_a_document_without_a_seed_block_loads(self) -> None:
        assert parse_fields_document(document([_CLOSE, _POSITIVE])).seed is None

    def test_a_seed_block_loads(self) -> None:
        seed = parse_fields_document(self._with_seed(dict(self._GOOD))).seed
        assert seed is not None
        assert (seed.min_samples, seed.sample_when, seed.skip_first_session) == (
            780,
            "positive",
            True,
        )

    def test_an_unknown_key(self) -> None:
        _refuse(self._with_seed(dict(self._GOOD, window=780)), "unknown key")

    @pytest.mark.parametrize(
        ("seed", "match"),
        [
            (
                {key: value for key, value in _GOOD.items() if key != "sample_when"},
                r"seed: missing key\(s\)",
            ),
            (None, "seed must be a mapping"),
        ],
        ids=["missing-key", "empty"],
    )
    def test_a_seed_block_the_loader_cannot_read(self, seed: Any, match: str) -> None:
        """An empty block is not «no seed»: it asked for a window and sized none."""
        _refuse(self._with_seed(seed), match)

    def test_min_samples_must_be_a_positive_integer(self) -> None:
        _refuse(self._with_seed(dict(self._GOOD, min_samples=0)), "must be >= 1")

    def test_sample_when_must_name_a_declared_field(self) -> None:
        _refuse(
            self._with_seed(dict(self._GOOD, sample_when="nowhere")),
            "unknown reference",
        )

    def test_sample_when_must_name_a_bool(self) -> None:
        _refuse(self._with_seed(dict(self._GOOD, sample_when="close")), "value kind")

    def test_sample_when_must_be_definite(self) -> None:
        """A gate with no warmup verdict would make the seed length depend on it."""
        raw = document(
            [
                _CLOSE,
                {"name": "always", "op": "time_ge", "params": {"at": "09:00"}},
                {
                    "name": "lagged",
                    "op": "gated_lag",
                    "inputs": ["close"],
                    "params": {"sample_when": "always"},
                },
                {
                    "name": "warm",
                    "op": "gt",
                    "inputs": ["lagged"],
                    "params": {"const": 0},
                },
            ],
            publish=[{"field": "always"}],
        )
        raw["seed"] = dict(self._GOOD, sample_when="warm")
        _refuse(raw, "may be missing")

    def test_a_window_longer_than_the_seed_is_refused(self) -> None:
        """A seed this short cannot fill the window it exists to fill."""
        raw = document(
            [
                _CLOSE,
                {"name": "gate", "op": "time_ge", "params": {"at": "09:00"}},
                {
                    "name": "high_water",
                    "op": "gated_max",
                    "inputs": ["close"],
                    "params": {"window": 781, "warmup": 10, "sample_when": "gate"},
                },
            ],
            publish=[{"field": "gate"}],
        )
        raw["seed"] = dict(self._GOOD, sample_when="gate")
        _refuse(raw, "shorter than field 'high_water'")

    def test_skip_first_session_false_is_refused(self) -> None:
        """The producer WARMS that session, so its bars are never samples."""
        _refuse(
            self._with_seed(dict(self._GOOD, skip_first_session=False)),
            "skip_first_session=false",
        )
