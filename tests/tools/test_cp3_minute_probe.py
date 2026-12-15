"""Hermetic canaries for the two surviving CP-3 bar-frame helpers."""

from datetime import datetime, timedelta
from typing import Any

import pytest

from shared.indicators.fields import parse_fields_document
from tools.tos_cp3 import minute_probe as p
from tools.tos_cp3.produce_fields import ProduceFieldsError

_FIELDS: list[dict[str, Any]] = [
    {"name": "close", "op": "bar.close"},
    {"name": "atr", "op": "atr", "params": {"period": 14}},
    {
        "name": "mso",
        "op": "session.minutes_since_open",
        "params": {"open_hour": 8, "open_minute": 45},
    },
    {
        "name": "entry_window",
        "op": "between",
        "inputs": ["mso"],
        "params": {"lo": 15, "hi": 345},
    },
    {"name": "atr_pos", "op": "gt", "inputs": ["atr"], "params": {"const": 0}},
    {"name": "usable", "op": "all", "inputs": ["entry_window", "atr_pos"]},
]


def _document(seed: dict[str, Any] | None) -> Any:
    raw: dict[str, Any] = {
        "schema": "tos-fields/1",
        "catalog": "tos-field-catalog/1",
        "fields": _FIELDS,
        "publish": [{"field": "entry_window", "as": "entry_window"}],
    }
    if seed is not None:
        raw["seed"] = seed
    return parse_fields_document(raw)


def _rows(*, moving: bool) -> list[tuple]:
    rows = []
    for day in (6, 7, 8, 12):
        for minute in range(420):
            stamp = datetime(2026, 10, day, 8, 45) + timedelta(minutes=minute)
            high, low = (101, 99) if moving else (100, 100)
            rows.append(("A05611", stamp, 100, high, low, 100, 20))
    return rows


def test_seed_capacity_excludes_first_session_and_off_window():
    document = _document(
        {"min_samples": 780, "sample_when": "usable", "skip_first_session": True}
    )
    rows = _rows(moving=True)
    assert p.seed_capacity(p.frame(rows), document) == 993
    assert p.seed_capacity(p.frame(rows[:1260]), document) == 662


def test_seed_capacity_counts_the_gate_the_window_samples_on():
    """A frame the gate rejects holds no samples, however many bars it has."""
    document = _document(
        {"min_samples": 780, "sample_when": "usable", "skip_first_session": True}
    )
    assert p.seed_capacity(p.frame(_rows(moving=False)), document) == 0


def test_seed_capacity_refuses_a_declaration_with_no_seed():
    with pytest.raises(ProduceFieldsError, match="no 'seed' block"):
        p.seed_capacity(p.frame(_rows(moving=True)), _document(None))


def test_frame_sorts_by_timestamp_and_keeps_the_column_order():
    """``frame`` is the shape every CP-3 caller builds; order is load-bearing."""
    late = datetime(2026, 10, 12, 9, 2)
    early = datetime(2026, 10, 12, 9, 0)
    df = p.frame(
        [
            ("A05611", late, 2, 2, 2, 2, 20),
            ("A05611", early, 1, 1, 1, 1, 10),
        ]
    )
    assert list(df.columns) == p.COLUMNS
    assert list(df.timestamp) == [early, late]
    assert list(df.index) == [0, 1]
