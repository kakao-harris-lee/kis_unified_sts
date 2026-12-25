"""The simulated position replay carries, pinned to a hand-computed scenario (plan P4 S3)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from .._base import Cp3RunnerRefusal
from ..conservative_fill import (
    FILL_MODEL_CONSERVATIVE,
    LIMIT_UNFILLED,
    UNFILLED_REASONS,
)
from ..inspect_report import InspectReport, render_json, render_text
from ..inspect_session import inspect_session
from ..position_sim import (
    DECLARED_UNIT_SOURCE,
    DEFAULT_UNIT_SOURCE,
    ENTRY_SIZE_DENIED,
    ENTRY_UNIT_UNAVAILABLE,
    FIELD_UNIT_SOURCE,
    FILL_DAY_BOUNDARY,
    FILL_MODEL_NEXT_BAR,
    FILL_MODEL_SAME_BAR,
    FILL_PRICE_UNUSABLE,
    GAP_EXIT_FIRST_VISIBLE_BAR,
    GAP_FILL_AFTER_SKIPPED_BARS,
    GAP_REENTRY_NEXT_BAR,
    POSITION_MODE_SIMULATED,
    load_simulation_config,
)
from . import _position_tree as tree

_BASE_AS_OF_MS = 1_794_268_800_000

_MINUTE_MS = 60_000

_DAY_MS = 86_400_000

# SAFETY: 봉의 거래일은 as_of_ms 의 **KST** 달력 날짜다 — UTC 로 재면 09:00 KST 봉이 전날로 적히고, 날 경계 판정이 하루 어긋난다
_SESSION_DAY = "2026-11-10"

_ENTRY_PRICE = 100_000


def _journal(
    root: Path,
    prices: Sequence[int | None],
    windows: Sequence[bool],
    *,
    step_ms: int = _MINUTE_MS,
    units: Sequence[Any] | None = None,
    opens: Sequence[int | None] | None = None,
    highs: Sequence[int | None] | None = None,
    lows: Sequence[int | None] | None = None,
) -> Path:
    """One journal line per ``(price, entry_window)`` pair, one bar apart."""
    lines: list[str] = []
    risk_units = [None] * len(prices) if units is None else list(units)
    fill_prices = [None] * len(prices) if opens is None else list(opens)
    bar_highs = [None] * len(prices) if highs is None else list(highs)
    bar_lows = [None] * len(prices) if lows is None else list(lows)
    for index, (price, window) in enumerate(zip(prices, windows, strict=True)):
        fields: dict[str, Any] = {"entry_window": window}
        if risk_units[index] is not None:
            fields[tree.RISK_UNIT_FIELD] = risk_units[index]
        if fill_prices[index] is not None:
            fields[tree.FILL_FIELD] = fill_prices[index]
        if bar_highs[index] is not None:
            fields[tree.HIGH_FIELD] = bar_highs[index]
        if bar_lows[index] is not None:
            fields[tree.LOW_FIELD] = bar_lows[index]
        if price is not None:
            fields[tree.PRICE_FIELD] = price
        lines.append(
            json.dumps(
                {
                    "raw_event_id": f"{tree.INSTRUMENT}:1m:synthetic-{index:05d}",
                    "source_id": "tos-cp3-s3-test/0.1.0",
                    "instrument": tree.INSTRUMENT,
                    "as_of_ms": _BASE_AS_OF_MS + index * step_ms,
                    "fields": fields,
                },
                sort_keys=True,
            )
        )
    path = root / "journal.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def _inspect(
    root: Path,
    prices: Sequence[int | None],
    windows: Sequence[bool],
    *,
    step_ms: int = _MINUTE_MS,
    units: Sequence[Any] | None = None,
    opens: Sequence[int | None] | None = None,
    highs: Sequence[int | None] | None = None,
    lows: Sequence[int | None] | None = None,
    next_bar_fill_field: str | None = None,
    conservative_fill: str | None = None,
    **tree_kwargs: Any,
) -> InspectReport:
    """Replay one hand-written bar path against a freshly written tenant tree."""
    config_dir = tree.write_tree(root, **tree_kwargs)
    return inspect_session(
        journal_path=_journal(
            root,
            prices,
            windows,
            step_ms=step_ms,
            units=units,
            opens=opens,
            highs=highs,
            lows=lows,
        ),
        strategy_path=config_dir / "strategies" / tree.STRATEGY_FILE_NAME,
        bindings_path=config_dir / "strategy_bindings.yaml",
        session_name="s3-fixture",
        next_bar_fill_field=next_bar_fill_field,
        conservative_fill=conservative_fill,
    )


def _decisions(report: InspectReport) -> list[str | None]:
    """The first-match rule id per bar, in journal order."""
    return [row.decision_rule_id for row in report.bars]


def _sides(report: InspectReport) -> list[str | None]:
    """The ``side`` each bar's rules actually read, ``None`` where absent."""
    return [
        None if row.position is None else str(row.position.get("side"))
        for row in report.bars
    ]


_LONG_PRICES: tuple[int, ...] = (
    _ENTRY_PRICE,
    _ENTRY_PRICE,
    99_700,
    99_500,
    99_500,
    99_500,
    99_500,
)
_LONG_WINDOWS: tuple[bool, ...] = (True, False, False, False, False, True, True)


@pytest.fixture
def long_report(tmp_path: Path) -> InspectReport:
    """The seven-bar LONG scenario: entry, stop at the computed bar, re-entry."""
    return _inspect(tmp_path, _LONG_PRICES, _LONG_WINDOWS)


def test_the_entry_bar_itself_is_still_flat(long_report: InspectReport) -> None:
    """Live reads the position before the bar's own decision, so bar N sees FLAT."""
    first = long_report.bars[0]
    assert first.position == {"side": "FLAT", "held_qty": 0}
    assert first.decision_rule_id == tree.ENTRY_RULE_ID


def test_the_position_is_visible_from_the_bar_after_the_fill(
    long_report: InspectReport,
) -> None:
    """Bar N+1 carries the fill: the entry price, one unit, and one bar held."""
    assert long_report.bars[1].position == {
        "side": "LONG",
        "held_qty": 1,
        "entry_price": _ENTRY_PRICE,
        "entry_price_basis": "ORDER",
        "unrealized": 0,
        "unrealized_bp": 0,
        "bars_held": 1,
    }


def test_the_declared_stop_fires_at_the_hand_computed_bar(
    long_report: InspectReport,
) -> None:
    """-30bp holds, -50bp closes: the bound is reached at bar 3, not bar 2."""
    assert long_report.bars[2].position == {
        "side": "LONG",
        "held_qty": 1,
        "entry_price": _ENTRY_PRICE,
        "entry_price_basis": "ORDER",
        "unrealized": -300,
        "unrealized_bp": -30,
        "bars_held": 2,
    }
    assert long_report.bars[2].decision_rule_id == tree.DEFAULT_RULE_ID
    assert long_report.bars[3].position == {
        "side": "LONG",
        "held_qty": 1,
        "entry_price": _ENTRY_PRICE,
        "entry_price_basis": "ORDER",
        "unrealized": -500,
        "unrealized_bp": tree.STOP_LOSS_BP,
        "bars_held": 3,
    }
    assert long_report.bars[3].decision_rule_id == tree.STOP_RULE_ID


def test_the_exit_is_flat_from_the_next_bar_and_re_entry_is_possible(
    long_report: InspectReport,
) -> None:
    """The FLAT fill lands at bar 3's price, so bar 4 is flat and bar 5 re-enters."""
    assert _sides(long_report) == [
        "FLAT",
        "LONG",
        "LONG",
        "LONG",
        "FLAT",
        "FLAT",
        "LONG",
    ]
    assert _decisions(long_report) == [
        tree.ENTRY_RULE_ID,
        tree.DEFAULT_RULE_ID,
        tree.DEFAULT_RULE_ID,
        tree.STOP_RULE_ID,
        tree.DEFAULT_RULE_ID,
        tree.ENTRY_RULE_ID,
        tree.DEFAULT_RULE_ID,
    ]
    assert long_report.bars[6].position == {
        "side": "LONG",
        "held_qty": 1,
        "entry_price": 99_500,
        "entry_price_basis": "ORDER",
        "unrealized": 0,
        "unrealized_bp": 0,
        "bars_held": 1,
    }


def test_the_round_trips_are_the_simulations_own_fills(
    long_report: InspectReport,
) -> None:
    """One closed round trip at the stop, plus the re-entry still open at the end."""
    assert long_report.position_mode == POSITION_MODE_SIMULATED
    assert [
        (
            trip["entry_rule_id"],
            trip["entry_price"],
            trip["exit_rule_id"],
            trip["exit_price"],
            trip["bars_held"],
            trip["unrealized"],
            trip["unrealized_bp"],
        )
        for trip in long_report.round_trips
    ] == [(tree.ENTRY_RULE_ID, _ENTRY_PRICE, tree.STOP_RULE_ID, 99_500, 3, -500, -50)]
    assert long_report.position_open_fill is not None
    assert long_report.position_open_fill["entry_price"] == 99_500


def test_every_row_marks_its_position_as_simulated(long_report: InspectReport) -> None:
    """A reader must never take a replayed position for one the engine recorded."""
    assert {row.position_source for row in long_report.bars} == {
        POSITION_MODE_SIMULATED
    }
    assert long_report.position_simulation is not None
    assert long_report.position_simulation["price_field_key"] == tree.PRICE_FIELD
    assert long_report.position_simulation["bar_interval_ms"] == tree.BAR_INTERVAL_MS
    assert long_report.position_simulation["held_qty_source"] == DEFAULT_UNIT_SOURCE


def test_the_rendered_report_says_the_position_carries_across_sessions(
    long_report: InspectReport,
) -> None:
    """Plan §11 #3: a stock swing is held overnight, so the replay never resets."""
    text = render_text(long_report)
    assert "세션 경계에서 초기화되지 않는다" in text
    document = json.loads(render_json(long_report))
    simulation = document["position"]["simulation"]
    assert "세션 경계에서 초기화되지 않는다" in str(
        simulation["carries_across_sessions"]
    )


def test_the_long_path_counts_no_decision_live_could_not_reproduce(
    long_report: InspectReport,
) -> None:
    """Bar 3's exit is three bars after the entry and bar 5's entry two after the exit."""
    assert long_report.position_live_gap == {
        GAP_REENTRY_NEXT_BAR: 0,
        GAP_EXIT_FIRST_VISIBLE_BAR: 0,
    }
    assert f"{GAP_REENTRY_NEXT_BAR} 0" in render_text(long_report)


def test_a_next_bar_exit_and_the_re_entry_behind_it_are_both_counted(
    tmp_path: Path,
) -> None:
    """Live carries no namespace while a send is unresolved, so these two it may not make."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_500, 99_500, 99_500),
        (True, False, True, False),
    )
    assert _decisions(report) == [
        tree.ENTRY_RULE_ID,
        tree.STOP_RULE_ID,
        tree.ENTRY_RULE_ID,
        tree.DEFAULT_RULE_ID,
    ]
    assert report.position_live_gap == {
        GAP_REENTRY_NEXT_BAR: 1,
        GAP_EXIT_FIRST_VISIBLE_BAR: 1,
    }
    text = render_text(report)
    assert f"{GAP_EXIT_FIRST_VISIBLE_BAR} 1" in text
    assert "전송이 미결인 봉에 포지션 이름공간이 없어" in text
    document = json.loads(render_json(report))
    assert document["position"]["live_gap"] == {
        GAP_REENTRY_NEXT_BAR: 1,
        GAP_EXIT_FIRST_VISIBLE_BAR: 1,
    }


def test_the_published_fill_model_does_not_claim_parity_with_live(
    long_report: InspectReport,
) -> None:
    """The one sentence a consumer may print alone must carry live's absence gap."""
    simulation = long_report.position_simulation
    assert simulation is not None
    fill_model = str(simulation["fill_model"])
    assert "전송이 미결인 동안" in fill_model
    assert "side EQ FLAT" in fill_model
    assert GAP_EXIT_FIRST_VISIBLE_BAR in fill_model
    note = str(simulation["entry_price_basis_note"])
    assert "EXECUTION" in note and "ORDER" in note
    header = render_text(long_report)
    assert fill_model in header
    assert note in header


def test_an_action_while_already_held_changes_nothing(tmp_path: Path) -> None:
    """Live halts the second entry at the capacity stage, so replay stacks nothing."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_900, 99_900, 99_500),
        (True, True, True, False),
        flat_guard=False,
    )
    assert _decisions(report)[:3] == [tree.ENTRY_RULE_ID] * 3
    assert [
        None if row.position is None else row.position.get("entry_price")
        for row in report.bars
    ] == [None, _ENTRY_PRICE, _ENTRY_PRICE, _ENTRY_PRICE]
    assert len(report.round_trips) == 1
    assert report.round_trips[0]["entry_price"] == _ENTRY_PRICE


def test_the_declared_target_fires_at_the_hand_computed_bar(tmp_path: Path) -> None:
    """+80bp is exactly 100_800; +79bp (100_790) is not yet the declared target."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 100_790, 100_800),
        (True, False, False),
    )
    assert _decisions(report) == [
        tree.ENTRY_RULE_ID,
        tree.DEFAULT_RULE_ID,
        tree.TARGET_RULE_ID,
    ]
    assert report.bars[1].position is not None
    assert report.bars[1].position["unrealized_bp"] == 79
    assert report.bars[2].position is not None
    assert report.bars[2].position["unrealized_bp"] == tree.TAKE_PROFIT_BP


def test_a_short_tree_fires_the_same_rule_text_on_the_mirrored_path(
    tmp_path: Path,
) -> None:
    """Futures symmetry: unrealized already carries the direction (plan P4 §2 D2)."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 100_300, 100_500),
        (True, False, False),
        direction="SHORT",
    )
    assert _sides(report) == ["FLAT", "SHORT", "SHORT"]
    assert report.bars[1].position is not None
    assert report.bars[1].position["unrealized_bp"] == -30
    assert report.bars[2].position is not None
    assert report.bars[2].position["unrealized_bp"] == tree.STOP_LOSS_BP
    assert _decisions(report) == [
        tree.ENTRY_RULE_ID,
        tree.DEFAULT_RULE_ID,
        tree.STOP_RULE_ID,
    ]


def test_an_unusable_price_field_leaves_the_namespace_absent(tmp_path: Path) -> None:
    """Live's PRICE_FIELD_UNUSABLE: no context for that bar, and no state change."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, None, 99_500),
        (True, False, False),
    )
    assert report.bars[1].position is None
    assert report.bars[1].position_absent_reason == "PRICE_FIELD_UNUSABLE"
    assert report.bars[1].decision_rule_id == tree.DEFAULT_RULE_ID
    assert report.bars[2].position is not None
    assert report.bars[2].position["entry_price"] == _ENTRY_PRICE
    assert report.bars[2].decision_rule_id == tree.STOP_RULE_ID
    assert report.position_absence_counts == {"PRICE_FIELD_UNUSABLE": 1}


def test_the_position_is_held_across_a_session_boundary(tmp_path: Path) -> None:
    """``bars_held`` is wall-clock, so an overnight hold counts the whole gap."""
    gap_ms = 24 * 60 * 60 * 1000
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, _ENTRY_PRICE),
        (True, False),
        step_ms=gap_ms,
    )
    assert report.bars[1].position is not None
    assert report.bars[1].position["side"] == "LONG"
    assert report.bars[1].position["bars_held"] == gap_ms // tree.BAR_INTERVAL_MS


def test_a_tree_without_the_block_simulates_no_position(tmp_path: Path) -> None:
    """An absent ``position_context`` block is OFF: no namespace, no column, no block."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, _ENTRY_PRICE),
        (True, False),
        marketfeed=False,
        position_refs=False,
    )
    assert report.position_mode is None
    assert [row.position for row in report.bars] == [None, None]
    assert report.round_trips == ()
    assert "position  " not in render_text(report)


def test_a_position_ref_with_the_namespace_off_is_refused(tmp_path: Path) -> None:
    """Boot-refusal parity: live refuses this tree, so the inspector refuses it too."""
    with pytest.raises(Cp3RunnerRefusal, match="position_context.enabled"):
        _inspect(
            tmp_path,
            (_ENTRY_PRICE,),
            (True,),
            enabled=False,
        )


def test_an_unnamed_action_direction_is_refused_not_assumed_long(
    tmp_path: Path,
) -> None:
    """The DSL types direction as a free string; a guessed side flips every bp figure."""
    with pytest.raises(Cp3RunnerRefusal, match="direction"):
        _inspect(
            tmp_path,
            (_ENTRY_PRICE,),
            (True,),
            direction="BUY",
        )


def test_the_declared_sizing_bound_is_where_held_qty_comes_from(
    tmp_path: Path,
) -> None:
    """A tree whose OCP is unreadable falls back to one unit, and says which it used."""
    config_dir = tree.write_tree(tmp_path)
    declared = load_simulation_config(config_dir)
    assert declared is not None
    assert (declared.held_qty, declared.held_qty_source) == (1, DEFAULT_UNIT_SOURCE)
    assert declared.held_qty_source != DECLARED_UNIT_SOURCE


def test_a_fixed_sizing_bound_still_gives_every_fill_the_same_declared_n(
    tmp_path: Path,
) -> None:
    """(P4 §2 D6) An OCP with a fixed risk unit is read exactly as before S5."""
    config_dir = tree.write_tree(tmp_path, sizing="fixed")
    declared = load_simulation_config(config_dir)
    assert declared is not None
    assert (declared.held_qty, declared.held_qty_source) == (1, DECLARED_UNIT_SOURCE)
    assert declared.per_unit_risk_field_key is None
    assert declared.risk_budget is None


def test_the_replay_quantity_follows_the_declared_risk_unit_field(
    tmp_path: Path,
) -> None:
    """(P4 §2 D6 / D7) 1000 / 100 = 10 at the entry bar — the field is the divisor."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_700, 99_500),
        (True, False, False),
        units=(100, 100, 100),
        sizing="field",
    )

    assert report.position_simulation is not None
    assert report.position_simulation["held_qty"] is None
    assert report.position_simulation["held_qty_source"] == FIELD_UNIT_SOURCE
    assert report.position_simulation["per_unit_risk_field_key"] == tree.RISK_UNIT_FIELD
    assert report.position_simulation["risk_budget"] == tree.RISK_BUDGET
    assert report.bars[1].position is not None
    assert report.bars[1].position["held_qty"] == 10
    assert _decisions(report) == [
        tree.ENTRY_RULE_ID,
        tree.DEFAULT_RULE_ID,
        tree.STOP_RULE_ID,
    ]
    assert [trip["held_qty"] for trip in report.round_trips] == [10]
    assert f"risk_unit_field {tree.RISK_UNIT_FIELD}" in render_text(report)


def test_the_risk_unit_of_the_entry_bar_is_the_one_the_position_carries(
    tmp_path: Path,
) -> None:
    """The size is fixed at the fill, not re-read: a later bar's unit never resizes it."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_700, 99_500),
        (True, False, False),
        units=(250, 1, 1),
        sizing="field",
    )

    assert report.bars[1].position is not None
    assert report.bars[1].position["held_qty"] == 4
    assert report.bars[2].position is not None
    assert report.bars[2].position["held_qty"] == 4


@pytest.mark.parametrize("unit", [None, 0, -100, True, 100.0, "100"], ids=str)
def test_an_unusable_risk_unit_opens_no_entry_and_is_counted(
    tmp_path: Path, unit: Any
) -> None:
    """Live's derivation denies that send, so the replay opens nothing and says so."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_500),
        (True, False),
        units=(unit, 100),
        sizing="field",
    )

    assert report.position_entry_refusals == {
        ENTRY_UNIT_UNAVAILABLE: 1,
        ENTRY_SIZE_DENIED: 0,
    }
    assert report.bars[1].position == {"side": "FLAT", "held_qty": 0}
    assert report.round_trips == ()
    assert report.position_open_fill is None
    text = render_text(report)
    assert f"entry refused: {ENTRY_UNIT_UNAVAILABLE} 1" in text
    document = json.loads(render_json(report))
    assert document["position"]["entry_refusals"] == {
        ENTRY_UNIT_UNAVAILABLE: 1,
        ENTRY_SIZE_DENIED: 0,
    }


def test_the_replay_quantity_is_floored_to_the_lot_exactly_as_live_floors_it(
    tmp_path: Path,
) -> None:
    """(M1) FLOOR_TO_LOT: live sends 1000 // 300 = 3, so the replay holds 3, not nothing."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_700, 99_500),
        (True, False, False),
        units=(300, 300, 300),
        sizing="field",
        lot_rounding="FLOOR_TO_LOT",
    )

    assert report.position_entry_refusals == {
        ENTRY_UNIT_UNAVAILABLE: 0,
        ENTRY_SIZE_DENIED: 0,
    }
    assert report.bars[1].position is not None
    assert report.bars[1].position["held_qty"] == 3
    assert [trip["held_qty"] for trip in report.round_trips] == [3]


def test_a_quantity_the_authored_lot_policy_refuses_opens_no_entry_and_is_counted(
    tmp_path: Path,
) -> None:
    """(M1) EXACT_MULTIPLE_REQUIRED: 1000 / 300 is no exact lot, so live sends nothing."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_500),
        (True, False),
        units=(300, 300),
        sizing="field",
    )

    assert report.position_entry_refusals == {
        ENTRY_UNIT_UNAVAILABLE: 0,
        ENTRY_SIZE_DENIED: 1,
    }
    assert report.bars[1].position == {"side": "FLAT", "held_qty": 0}
    assert report.round_trips == ()
    text = render_text(report)
    assert f"{ENTRY_SIZE_DENIED} 1" in text


def test_a_quantity_above_the_authorized_ceiling_opens_no_entry_and_is_counted(
    tmp_path: Path,
) -> None:
    """(M1) The envelope's own ceiling denies, never clamps — 10 outside [1, 1] is no send."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_500),
        (True, False),
        units=(100, 100),
        sizing="field",
        max_quantity=1,
    )

    assert report.position_entry_refusals == {
        ENTRY_UNIT_UNAVAILABLE: 0,
        ENTRY_SIZE_DENIED: 1,
    }
    assert report.bars[1].position == {"side": "FLAT", "held_qty": 0}
    assert report.round_trips == ()
    document = json.loads(render_json(report))
    assert document["position"]["entry_refusals"][ENTRY_SIZE_DENIED] == 1


_RESEARCH_PRICES: tuple[int, ...] = (_ENTRY_PRICE, _ENTRY_PRICE, _ENTRY_PRICE)
_RESEARCH_OPENS: tuple[int, ...] = (_ENTRY_PRICE, 99_960, 99_960)
_RESEARCH_WINDOWS: tuple[bool, ...] = (True, False, False)


def test_the_decision_of_one_bar_fills_at_the_next_bars_named_field(
    tmp_path: Path,
) -> None:
    """Y3 §4.3: bar 0 decides, bar 1 fills — at bar 1's fill field, not bar 0's price."""
    report = _inspect(
        tmp_path,
        _RESEARCH_PRICES,
        _RESEARCH_WINDOWS,
        opens=_RESEARCH_OPENS,
        next_bar_fill_field=tree.FILL_FIELD,
    )

    assert report.bars[0].position == {"side": "FLAT", "held_qty": 0}
    assert report.bars[0].decision_rule_id == tree.ENTRY_RULE_ID
    assert report.bars[1].position == {
        "side": "LONG",
        "held_qty": 1,
        "entry_price": 99_960,
        "entry_price_basis": "ORDER",
        "unrealized": 40,
        "unrealized_bp": 4,
        "bars_held": 0,
    }
    assert report.position_open_fill is not None
    assert report.position_open_fill["entry_raw_event_id"] == (
        report.bars[1].raw_event_id
    )
    assert report.position_simulation is not None
    assert report.position_simulation["fill_model_id"] == FILL_MODEL_NEXT_BAR
    assert report.position_simulation["fill_price_field_key"] == tree.FILL_FIELD


def test_the_last_bars_decision_is_left_unfilled(tmp_path: Path) -> None:
    """There is no bar t+1 to fill it at, so the replay reports it instead of filling it."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, _ENTRY_PRICE),
        (False, True),
        opens=(_ENTRY_PRICE, _ENTRY_PRICE),
        next_bar_fill_field=tree.FILL_FIELD,
    )

    assert report.bars[1].decision_rule_id == tree.ENTRY_RULE_ID
    assert report.round_trips == ()
    assert report.position_open_fill is None
    assert report.position_pending_fill == {
        "decision_kind": "ACTION",
        "rule_id": tree.ENTRY_RULE_ID,
        "held_qty": 1,
        "decided_raw_event_id": report.bars[1].raw_event_id,
        "decided_time_kst": report.bars[1].time_kst,
        "decided_session_day": _SESSION_DAY,
        "limit_price": _ENTRY_PRICE,
    }
    document = json.loads(render_json(report))
    assert document["position"]["pending_fill"]["rule_id"] == tree.ENTRY_RULE_ID


def test_a_fill_bar_without_the_named_field_drops_that_decision_and_counts_it(
    tmp_path: Path,
) -> None:
    """Fail-closed: the order was for THAT bar's price, so a later bar never fills it."""
    report = _inspect(
        tmp_path,
        _RESEARCH_PRICES,
        _RESEARCH_WINDOWS,
        opens=(_ENTRY_PRICE, None, 99_960),
        next_bar_fill_field=tree.FILL_FIELD,
    )

    assert report.position_unfilled == {
        **_seeded(FILL_PRICE_UNUSABLE),
        FILL_PRICE_UNUSABLE: 1,
    }
    assert report.bars[1].position == {"side": "FLAT", "held_qty": 0}
    assert report.bars[2].position == {"side": "FLAT", "held_qty": 0}
    assert report.round_trips == ()
    assert report.position_open_fill is None


def test_the_filled_quantity_is_the_one_derived_on_the_decision_bar(
    tmp_path: Path,
) -> None:
    """Live sizes the order when it builds it, so the fill bar's own risk unit never resizes it."""
    report = _inspect(
        tmp_path,
        _RESEARCH_PRICES,
        _RESEARCH_WINDOWS,
        opens=_RESEARCH_OPENS,
        units=(100, 250, 250),
        sizing="field",
        next_bar_fill_field=tree.FILL_FIELD,
    )

    assert report.bars[1].position is not None
    assert report.bars[1].position["held_qty"] == 10
    assert report.position_entry_refusals == {
        ENTRY_UNIT_UNAVAILABLE: 0,
        ENTRY_SIZE_DENIED: 0,
    }


def _seeded(*reasons: str) -> dict[str, int]:
    """미체결 집계의 기대값 — 그 모델이 낼 수 있는 사유 전부가 0 으로 깔린다."""
    return dict.fromkeys((*reasons, FILL_DAY_BOUNDARY), 0)


def _conservative(**overrides: Any) -> str:
    """The conservative scenario's assumptions, as the tool layer hands them over."""
    plan: dict[str, Any] = {
        "bar_high_field": tree.HIGH_FIELD,
        "bar_low_field": tree.LOW_FIELD,
        "tick_units": 2,
        "limit_penetration_ticks": 1,
        "adverse_slippage_ticks": 1,
        "partial_fill_ratio": 1.0,
        "reprice_bars": 0,
    }
    return json.dumps({**plan, **overrides})


@pytest.mark.parametrize(
    ("direction", "highs", "lows", "entry_price"),
    [
        ("LONG", None, (None, 99_998, None), 100_002),
        ("SHORT", (None, 100_002, None), None, 99_998),
    ],
)
def test_a_penetrated_limit_fills_at_the_adverse_price_and_is_visible_from_that_bar(
    tmp_path: Path,
    direction: str,
    highs: tuple[int | None, ...] | None,
    lows: tuple[int | None, ...] | None,
    entry_price: int,
) -> None:
    """보수 시나리오: 관통한 봉에서 지정가보다 불리한 가격에 체결되고 그 봉부터 보인다."""
    report = _inspect(
        tmp_path,
        _RESEARCH_PRICES,
        _RESEARCH_WINDOWS,
        highs=highs,
        lows=lows,
        conservative_fill=_conservative(),
        direction=direction,
    )

    assert report.bars[1].position == {
        "side": direction,
        "held_qty": 1,
        "entry_price": entry_price,
        "entry_price_basis": "ORDER",
        "unrealized": -2,
        "unrealized_bp": 0,
        "bars_held": 0,
    }
    assert report.position_unfilled == _seeded(*UNFILLED_REASONS)
    assert report.position_simulation is not None
    assert report.position_simulation["fill_model_id"] == FILL_MODEL_CONSERVATIVE


def test_a_limit_the_next_bar_misses_is_repriced_rather_than_counted(
    tmp_path: Path,
) -> None:
    """재지정이 남아 있으면 그 결정은 미체결로 세지 않고 이 봉의 가격으로 다시 낸다."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_500),
        (True, False),
        lows=(None, _ENTRY_PRICE),
        conservative_fill=_conservative(reprice_bars=1),
    )

    assert report.position_unfilled == _seeded(*UNFILLED_REASONS)
    assert report.position_pending_fill is not None
    assert report.position_pending_fill["decision_kind"] == "ACTION"
    assert report.position_pending_fill["rule_id"] == tree.ENTRY_RULE_ID
    assert report.position_pending_fill["limit_price"] == 99_500
    assert report.round_trips == ()


def test_a_limit_that_outlives_its_repricings_is_counted_unfilled(
    tmp_path: Path,
) -> None:
    """다시 낼 횟수가 끝나면 그 결정은 체결되지 않은 채 세고 버린다 — 나중 봉에 체결하지 않는다."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_500),
        (True, False),
        lows=(None, _ENTRY_PRICE),
        conservative_fill=_conservative(),
    )

    assert report.position_unfilled == {
        **_seeded(*UNFILLED_REASONS),
        LIMIT_UNFILLED: 1,
    }
    assert report.position_pending_fill is None
    assert report.bars[1].position == {"side": "FLAT", "held_qty": 0}


@pytest.mark.parametrize(
    ("next_bar_fill_field", "conservative_fill"),
    [(tree.FILL_FIELD, None), (None, _conservative(reprice_bars=1))],
    ids=["next_bar", "conservative_reprice"],
)
def test_a_pending_decision_does_not_cross_the_trading_day_boundary(
    tmp_path: Path, next_bar_fill_field: str | None, conservative_fill: str | None
) -> None:
    """라이브의 DAY 주문은 그날 만료된다 — 어제의 보류 결정은 오늘 첫 봉에 체결되지 않는다."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, _ENTRY_PRICE),
        (True, False),
        step_ms=_DAY_MS,
        opens=(None, _ENTRY_PRICE),
        lows=(None, 99_990),
        next_bar_fill_field=next_bar_fill_field,
        conservative_fill=conservative_fill,
    )

    assert report.position_unfilled is not None
    assert report.position_unfilled[FILL_DAY_BOUNDARY] == 1
    assert report.round_trips == ()
    assert report.position_open_fill is None
    assert report.position_pending_fill is None


def test_a_fill_after_a_skipped_bar_is_counted_but_not_blocked(
    tmp_path: Path,
) -> None:
    """저널에 봉이 빠져도 체결은 막지 않는다 — 그 수를 따로 세어 보고에 싣는다."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, _ENTRY_PRICE),
        (True, False),
        step_ms=2 * _MINUTE_MS,
        opens=(None, _ENTRY_PRICE),
        next_bar_fill_field=tree.FILL_FIELD,
    )

    assert report.bars[1].position is not None
    assert report.bars[1].position["entry_price"] == _ENTRY_PRICE
    assert report.position_live_gap is not None
    assert report.position_live_gap[GAP_FILL_AFTER_SKIPPED_BARS] == 1


@pytest.mark.parametrize(("reprice_bars", "unfilled"), [(0, 7), (1, 3)])
def test_a_working_limit_is_not_replaced_by_the_same_bars_decision(
    tmp_path: Path, reprice_bars: int, unfilled: int
) -> None:
    """재호가 상한이 실제로 상한이다 — 매 봉 새로 걸면 횟수가 되돌아가 미체결이 세어지지 않는다."""
    bars = 8
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE,) * bars,
        (True,) * bars,
        lows=(_ENTRY_PRICE,) * bars,
        conservative_fill=_conservative(reprice_bars=reprice_bars),
    )

    assert report.position_unfilled is not None
    assert report.position_unfilled[LIMIT_UNFILLED] == unfilled
    assert report.round_trips == ()


def test_naming_both_research_fill_models_is_refused(tmp_path: Path) -> None:
    """두 모델은 같은 결정을 서로 다른 가격에 체결한다 — 하나만 돈다."""
    with pytest.raises(Cp3RunnerRefusal):
        _inspect(
            tmp_path,
            (_ENTRY_PRICE,),
            (True,),
            opens=(_ENTRY_PRICE,),
            next_bar_fill_field=tree.FILL_FIELD,
            conservative_fill=_conservative(),
        )


@pytest.mark.parametrize(
    ("next_bar_fill_field", "conservative_fill"),
    [("open_x100", None), (None, _conservative())],
)
def test_a_research_fill_model_with_no_simulated_position_is_refused(
    tmp_path: Path, next_bar_fill_field: str | None, conservative_fill: str | None
) -> None:
    """A report that quietly kept the other model's position would be read as this one's."""
    with pytest.raises(Cp3RunnerRefusal):
        _inspect(
            tmp_path,
            (_ENTRY_PRICE,),
            (True,),
            opens=(_ENTRY_PRICE,),
            marketfeed=False,
            position_refs=False,
            next_bar_fill_field=next_bar_fill_field,
            conservative_fill=conservative_fill,
        )


def test_the_reference_fill_model_is_the_default_and_has_no_research_block(
    long_report: InspectReport,
) -> None:
    """Without a named fill field the replay still fills on the decision bar, as before."""
    simulation = long_report.position_simulation
    assert simulation is not None
    assert simulation["fill_model_id"] == FILL_MODEL_SAME_BAR
    assert simulation["fill_price_field_key"] is None
    assert long_report.position_unfilled is None
    assert long_report.position_pending_fill is None


def test_a_fixed_n_tree_refuses_no_entry_for_a_missing_risk_unit_field(
    tmp_path: Path,
) -> None:
    """The counters are the field path's own — a fixed-N tree never reaches them."""
    report = _inspect(
        tmp_path,
        (_ENTRY_PRICE, 99_500),
        (True, False),
        sizing="fixed",
    )

    assert report.position_entry_refusals == {
        ENTRY_UNIT_UNAVAILABLE: 0,
        ENTRY_SIZE_DENIED: 0,
    }
    assert report.bars[1].position is not None
    assert report.bars[1].position["held_qty"] == 1
