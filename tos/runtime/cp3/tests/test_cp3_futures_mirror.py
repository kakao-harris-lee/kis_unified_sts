"""선물형 초안 트리 둘(LONG · SHORT)의 결정 열이 거울인지 — 관측한 동작을 고정한다 (R2.2 F4)."""

# SAFETY: 이 파일은 결정 대칭만 본다 — 전송 경로를 켜거나 출하 트리(config/tos_runtime/)에 무언가를 더하면 동결된 SYNTHETIC 선물 전송을 되살리게 된다. 고정본 트리는 tmp_path 안에만 산다.

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from tos.dsl import DecisionKind, PositionSide, project_position_context

from ..inspect_report import InspectReport
from ..inspect_session import inspect_session
from ..position_sim import (
    DECLARED_UNIT_SOURCE,
    ENTRY_PRICE_BASIS,
    GAP_EXIT_FIRST_VISIBLE_BAR,
    GAP_REENTRY_NEXT_BAR,
    POSITION_MODE_SIMULATED,
    SCHEME,
    load_simulation_config,
)
from ..strategy import load_strategy_content

#: A KOSPI200 futures-shaped (합성) code — the ``101`` prefix is the regular
#: KOSPI200 futures form, not the mini one. This file sends nothing and reads no
#: market data: the digits are a shape, not an observed contract.
_INSTRUMENT = "101S6000"

_ACCOUNT = "9999999999"

_INSTRUMENT_CLASS = "krx-index-futures"

_PRICE_FIELD = "close_x100"

_BAR_INTERVAL_MS = 60_000

_STOP_LOSS_BP = -50

_TAKE_PROFIT_BP = 80

_STOP_RULE_ID = "F4-STOP-LOSS"

_TARGET_RULE_ID = "F4-TAKE-PROFIT"

_ENTRY_RULE_ID = "F4-ENTRY"

_DEFAULT_RULE_ID = "F4-DEFAULT-NO-ACTION"

_STRATEGY_FILE_NAME = "setup_d_futures_mirror.strategy.yaml"

_BINDINGS_FILE_NAME = "strategy_bindings.yaml"

_OCP_FILE_NAME = "order_construction_policy.yaml"

#: Every mirrored price column reflects through this one price, and every entry in
#: those columns fills at it — see :func:`_mirrored` for why the pivot matters.
_PIVOT_PRICE = 100_000

_BASE_AS_OF_MS = 1_794_268_800_000

#: The shipped FUTURES order construction policy, read-only. The fixture re-uses it
#: rather than hand-rolling a second document so the draft tree's sizing envelope is
#: the one a futures tenant actually carries (CONTRACTS, risk_budget 1 / per_unit 1).
_SHIPPED_FUTURES_OCP = (
    Path(__file__).resolve().parents[4]
    / "config"
    / "tos_runtime"
    / "cp3-setup-d-long"
    / _OCP_FILE_NAME
)

#: The two deployment coordinates the shipped document leaves operator-fill. The
#: loader refuses ``"TBD"``, so an unfilled copy would load as "no policy" and the
#: fixture would silently stand in the replay default unit instead of the declared one.
_OCP_COORDINATES: tuple[tuple[str, str], ...] = (
    (r'^(\s*accounts:) \["TBD"\]$', rf'\g<1> ["{_ACCOUNT}"]'),
    (r'^(\s*instruments:) \["TBD"\]$', rf'\g<1> ["{_INSTRUMENT}"]'),
)

_MARKETFEED = """instrument_class: "{instrument_class}"
direction: "{direction}"
quantity_basis: "RISK"
unit: "CONTRACTS"

position_context:
  enabled: true
  bar_interval_ms: {interval}
"""

_CONSTRUCTION = """account: "{account}"
instrument: "{instrument}"
action_class: "{action_class}"
instrument_class: "{instrument_class}"
outbound_side: "{side}"
price_field_key: "{price_field}"
shape_price_field_key: "{price_field}"
"""

_BINDINGS = """strategies:
  {stem}:
    config_binding_version: cp3-r2f4-bind-1
    bindings:
      stop_loss_bp: {stop}
      take_profit_bp: {target}
"""

_HEAD = """dsl_version: cp3-r2f4-dsl-1
config_binding_version: cp3-r2f4-bind-1

policy:
  rules:
"""

#: The exit guard carries NO direction: ``side NE "FLAT"`` admits LONG and SHORT
#: alike, and ``unrealized_bp`` already arrives with the holding's own sign
#: (tos/src/tos/dsl/position_context.py::project_position_context).
_EXIT_RULE = """    - all_of:
        - left:
            ref: [capsule, position, side]
          op: NE
          right:
            const: "FLAT"
        - left:
            ref: [capsule, position, unrealized_bp]
          op: {op}
          right:
            ref: [config, {binding}]
      decision:
        kind: FLAT
        rationale: >-
          {rule_id}: the declared bound is reached — go flat.
        target:
          kind: FLAT
          account: {account_ref}
          instrument: {instrument_ref}
          direction: {close_direction}
          position_effect: CLOSE
          rationale: >-
            {rule_id}: close the contract at its declared bound.
"""

_ENTRY_RULE = """    - all_of:
        - left:
            ref: [capsule, position, side]
          op: EQ
          right:
            const: "FLAT"
        - left:
            ref: [capsule, resolved_values, entry_window]
          op: EQ
          right:
            const: true
      decision:
        kind: ACTION
        rationale: >-
          {rule_id}: the entry window is open — propose one new contract.
        target:
          kind: ACTION
          account: {account_ref}
          instrument: {instrument_ref}
          direction: {direction}
          position_effect: OPEN
          quantity_basis: RISK
          rationale: >-
            {rule_id}: open one new contract in the declared direction.
"""

_TAIL = f"""  default:
    kind: NO_ACTION
    rationale: >-
      {_DEFAULT_RULE_ID}: no rule fired — hold exposure unchanged.
"""


def _substituted(text: str, pattern: str, replacement: str) -> str:
    """``text`` with the ONE line ``pattern`` matches replaced, or a named failure."""
    out, count = re.subn(pattern, replacement, text, flags=re.MULTILINE)
    assert (
        count == 1
    ), f"{_SHIPPED_FUTURES_OCP}: {pattern!r} matched {count} lines, expected 1"
    return out


def _ocp_yaml() -> str:
    """The shipped futures OCP with its two deployment coordinates filled."""
    # SAFETY: 이 사본은 sizing 만 대표한다 — 리플레이는 construction_rules.sizing_bound 만 읽으므로 두 트리가 같은 사본을 써도 무해하지만, 사본에 남는 `axes DIRECTION: LONG` 은 SHORT 트리에 맞지 않는다. 전송 · compose 경로로 옮기면 방향 축이 어긋난다.
    text = _SHIPPED_FUTURES_OCP.read_text(encoding="utf-8")
    for pattern, replacement in _OCP_COORDINATES:
        text = _substituted(text, pattern, replacement)
    return text


def _close_direction(direction: str) -> str:
    """The direction a CLOSE target names for a tree whose entries go ``direction``."""
    return "SHORT" if direction == "LONG" else "LONG"


def _strategy_yaml(*, direction: str) -> str:
    """Stop, target, then a flat-guarded entry — the exits direction-neutral."""
    account_anchor = f'&account "{_ACCOUNT}"'
    instrument_anchor = f'&instrument "{_INSTRUMENT}"'
    close = _close_direction(direction)
    rules = _EXIT_RULE.format(
        op="LE",
        binding="stop_loss_bp",
        rule_id=_STOP_RULE_ID,
        account_ref=account_anchor,
        instrument_ref=instrument_anchor,
        close_direction=close,
    )
    rules += _EXIT_RULE.format(
        op="GE",
        binding="take_profit_bp",
        rule_id=_TARGET_RULE_ID,
        account_ref="*account",
        instrument_ref="*instrument",
        close_direction=close,
    )
    rules += _ENTRY_RULE.format(
        rule_id=_ENTRY_RULE_ID,
        account_ref="*account",
        instrument_ref="*instrument",
        direction=direction,
    )
    return _HEAD + rules + _TAIL


def write_tree(root: Path, *, direction: str) -> Path:
    """Write one futures-shaped draft tree under ``root`` and return its config dir."""
    config_dir = root / direction.lower()
    (config_dir / "strategies").mkdir(parents=True, exist_ok=True)
    (config_dir / "strategies" / _STRATEGY_FILE_NAME).write_text(
        _strategy_yaml(direction=direction), encoding="utf-8"
    )
    (config_dir / _BINDINGS_FILE_NAME).write_text(
        _BINDINGS.format(
            stem=_STRATEGY_FILE_NAME.removesuffix(".yaml"),
            stop=_STOP_LOSS_BP,
            target=_TAKE_PROFIT_BP,
        ),
        encoding="utf-8",
    )
    (config_dir / "marketfeed.yaml").write_text(
        _MARKETFEED.format(
            instrument_class=_INSTRUMENT_CLASS,
            direction=direction,
            interval=_BAR_INTERVAL_MS,
        ),
        encoding="utf-8",
    )
    (config_dir / "construction.yaml").write_text(
        _CONSTRUCTION.format(
            account=_ACCOUNT,
            instrument=_INSTRUMENT,
            action_class="NEW_LONG" if direction == "LONG" else "NEW_SHORT",
            instrument_class=_INSTRUMENT_CLASS,
            side="BUY" if direction == "LONG" else "SELL",
            price_field=_PRICE_FIELD,
        ),
        encoding="utf-8",
    )
    (config_dir / _OCP_FILE_NAME).write_text(_ocp_yaml(), encoding="utf-8")
    return config_dir


def _journal(config_dir: Path, prices: Sequence[int], windows: Sequence[bool]) -> Path:
    """One journal line per ``(price, entry_window)`` pair, one minute bar apart."""
    lines: list[str] = []
    for index, (price, window) in enumerate(zip(prices, windows, strict=True)):
        fields: dict[str, Any] = {"entry_window": window, _PRICE_FIELD: price}
        lines.append(
            json.dumps(
                {
                    "raw_event_id": f"{_INSTRUMENT}:1m:synthetic-{index:05d}",
                    "source_id": "tos-cp3-r2f4-test/0.1.0",
                    "instrument": _INSTRUMENT,
                    "as_of_ms": _BASE_AS_OF_MS + index * _BAR_INTERVAL_MS,
                    "fields": fields,
                },
                sort_keys=True,
            )
        )
    path = config_dir / "journal.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def _inspect(
    root: Path, prices: Sequence[int], windows: Sequence[bool], *, direction: str
) -> InspectReport:
    """Replay one hand-written bar path against a freshly written futures draft tree."""
    config_dir = write_tree(root, direction=direction)
    return inspect_session(
        journal_path=_journal(config_dir, prices, windows),
        strategy_path=config_dir / "strategies" / _STRATEGY_FILE_NAME,
        bindings_path=config_dir / _BINDINGS_FILE_NAME,
        session_name=f"r2f4-{direction.lower()}",
    )


def _mirrored(prices: Sequence[int]) -> tuple[int, ...]:
    """``prices`` reflected through :data:`_PIVOT_PRICE` — every delta's sign flipped."""
    return tuple(2 * _PIVOT_PRICE - price for price in prices)


def _decisions(report: InspectReport) -> list[str | None]:
    """The first-match rule id per bar, in journal order."""
    return [row.decision_rule_id for row in report.bars]


def _sides(report: InspectReport) -> list[str | None]:
    """The ``side`` each bar's rules actually read, ``None`` where absent."""
    return [
        None if row.position is None else str(row.position.get("side"))
        for row in report.bars
    ]


def _bps(report: InspectReport) -> list[int | None]:
    """The ``unrealized_bp`` each bar's rules were compared against."""
    return [
        None if row.position is None else row.position.get("unrealized_bp")  # type: ignore[misc]
        for row in report.bars
    ]


def _pair(
    tmp_path: Path, long_prices: Sequence[int], windows: Sequence[bool]
) -> tuple[InspectReport, InspectReport]:
    """The LONG report on ``long_prices`` and the SHORT report on their mirror."""
    return (
        _inspect(tmp_path, long_prices, windows, direction="LONG"),
        _inspect(tmp_path, _mirrored(long_prices), windows, direction="SHORT"),
    )


_STOP_PRICES: tuple[int, ...] = (
    _PIVOT_PRICE,
    99_700,
    99_500,
    99_500,
    99_500,
)
_STOP_WINDOWS: tuple[bool, ...] = (True, False, False, False, False)

_TARGET_PRICES: tuple[int, ...] = (_PIVOT_PRICE, 100_790, 100_800, 100_800)
_TARGET_WINDOWS: tuple[bool, ...] = (True, False, False, False)

_REENTRY_PRICES: tuple[int, ...] = (
    _PIVOT_PRICE,
    99_700,
    99_500,
    _PIVOT_PRICE,
    99_500,
)
_REENTRY_WINDOWS: tuple[bool, ...] = (True, False, False, True, False)


def test_the_draft_trees_are_futures_shaped_and_mirror_their_order_coordinates(
    tmp_path: Path,
) -> None:
    """Both drafts are index-futures trees; only the action class and side differ."""
    from tos_runtime.compose._construction_config import load_construction_config

    shapes = {}
    for direction in ("LONG", "SHORT"):
        config_dir = write_tree(tmp_path, direction=direction)
        construction = load_construction_config(config_dir / "construction.yaml")
        shapes[direction] = (
            construction.instrument_class,
            str(construction.action_class),
            construction.outbound_side,
            construction.price_field_key,
        )
    assert shapes == {
        "LONG": (_INSTRUMENT_CLASS, "NEW_LONG", "BUY", _PRICE_FIELD),
        "SHORT": (_INSTRUMENT_CLASS, "NEW_SHORT", "SELL", _PRICE_FIELD),
    }


def test_both_draft_trees_turn_the_position_namespace_on_from_the_futures_policy(
    tmp_path: Path,
) -> None:
    """The namespace is on and the held quantity comes from the SHIPPED futures OCP."""
    for direction in ("LONG", "SHORT"):
        config_dir = write_tree(tmp_path, direction=direction)
        declared = load_simulation_config(config_dir)
        assert declared is not None, direction
        assert declared.price_field_key == _PRICE_FIELD
        assert declared.bar_interval_ms == _BAR_INTERVAL_MS
        assert (declared.held_qty, declared.held_qty_source) == (
            1,
            DECLARED_UNIT_SOURCE,
        )
        assert declared.per_unit_risk_field_key is None


def test_the_two_trees_differ_only_in_their_three_direction_lines() -> None:
    """The stop and target guards name no direction at all — only the targets do."""
    long_lines = _strategy_yaml(direction="LONG").splitlines()
    short_lines = _strategy_yaml(direction="SHORT").splitlines()
    differing = [
        (one.strip(), other.strip())
        for one, other in zip(long_lines, short_lines, strict=True)
        if one != other
    ]
    assert differing == [
        ("direction: SHORT", "direction: LONG"),
        ("direction: SHORT", "direction: LONG"),
        ("direction: LONG", "direction: SHORT"),
    ]


def _figures(*, side: PositionSide, entry_price: int, price: int) -> tuple[int, int]:
    """``(unrealized, unrealized_bp)`` straight from the kernel's own projection."""
    held = project_position_context(
        side=side,
        held_qty=1,
        entry_price=entry_price,
        entry_price_basis=ENTRY_PRICE_BASIS,
        entry_as_of=_BASE_AS_OF_MS,
        price=price,
        as_of=_BASE_AS_OF_MS + _BAR_INTERVAL_MS,
        bar_interval_ms=_BAR_INTERVAL_MS,
        source_ref=f"r2f4:{side.value.lower()}",
        scheme=SCHEME,
    )
    assert held.unrealized is not None and held.unrealized_bp is not None
    return held.unrealized, held.unrealized_bp


def test_the_unrealized_figure_already_carries_the_holdings_own_sign() -> None:
    """Code check (plan §2.2): the bar columns' own -500 move reads -50 bp on both sides."""
    long_figures = _figures(
        side=PositionSide.LONG, entry_price=_PIVOT_PRICE, price=99_500
    )
    short_figures = _figures(
        side=PositionSide.SHORT,
        entry_price=_PIVOT_PRICE,
        price=_mirrored((99_500,))[0],
    )
    assert long_figures == (-500, _STOP_LOSS_BP)
    assert short_figures == (-500, _STOP_LOSS_BP)


#: Entry prices the mirror identity is swept over: two tiny ones, where the bp
#: quotient truncates hardest, and three around the bar columns' own pivot.
_SWEEP_ENTRY_PRICES: tuple[int, ...] = (3, 7, 99_000, 100_000, 101_000)


def _sweep_cases() -> tuple[tuple[int, int], ...]:
    """Every ``(entry_price, delta)`` whose two mirrored prices are positive ints."""
    cases: list[tuple[int, int]] = []
    for entry_price in _SWEEP_ENTRY_PRICES:
        for delta in (-entry_price + 1, -495, -1, 1, 495, entry_price - 1):
            # SAFETY: a combination whose mirrored price would be <= 0 is DROPPED, not clamped — project_position_context refuses a non-positive price, and clamping would quietly sweep a different move than the one named here.
            if entry_price - delta > 0 and entry_price + delta > 0:
                cases.append((entry_price, delta))
    return tuple(dict.fromkeys(cases))


@pytest.mark.parametrize(("entry_price", "delta"), _sweep_cases(), ids=str)
def test_the_two_sides_agree_on_every_swept_move_from_the_same_entry_price(
    entry_price: int, delta: int
) -> None:
    """같은 진입가에서는 거울 가격의 (unrealized, unrealized_bp) 가 스윕 전체에서 같다."""
    long_figures = _figures(
        side=PositionSide.LONG, entry_price=entry_price, price=entry_price - delta
    )
    short_figures = _figures(
        side=PositionSide.SHORT, entry_price=entry_price, price=entry_price + delta
    )
    assert long_figures == short_figures
    assert long_figures[0] == -delta


def test_the_authored_exit_direction_is_the_mirror_of_the_entry_direction(
    tmp_path: Path,
) -> None:
    """Entry LONG closes SHORT and entry SHORT closes LONG, in the authored targets."""
    observed: dict[str, tuple[str, tuple[str, ...]]] = {}
    for direction in ("LONG", "SHORT"):
        config_dir = write_tree(tmp_path, direction=direction)
        content = load_strategy_content(
            strategy_path=config_dir / "strategies" / _STRATEGY_FILE_NAME,
            bindings_path=config_dir / _BINDINGS_FILE_NAME,
            position_context_enabled=True,
        )
        policy = content.strategy.policy
        assert policy is not None
        closes = tuple(
            str(rule.decision.target.direction)
            for rule in policy.rules
            if rule.decision.kind is DecisionKind.FLAT
            and rule.decision.target is not None
        )
        observed[direction] = (content.direction, closes)
    assert observed == {
        "LONG": ("LONG", ("SHORT", "SHORT")),
        "SHORT": ("SHORT", ("LONG", "LONG")),
    }


def test_the_stop_fires_at_the_same_bar_in_both_trees(tmp_path: Path) -> None:
    """The mirrored column's -50 bp bar is bar 2 for LONG and for SHORT alike."""
    long_report, short_report = _pair(tmp_path, _STOP_PRICES, _STOP_WINDOWS)
    assert _decisions(long_report) == [
        _ENTRY_RULE_ID,
        _DEFAULT_RULE_ID,
        _STOP_RULE_ID,
        _DEFAULT_RULE_ID,
        _DEFAULT_RULE_ID,
    ]
    assert _decisions(short_report) == _decisions(long_report)
    assert _bps(long_report) == [None, -30, _STOP_LOSS_BP, None, None]
    assert _bps(short_report) == _bps(long_report)
    assert _sides(long_report) == ["FLAT", "LONG", "LONG", "FLAT", "FLAT"]
    assert _sides(short_report) == ["FLAT", "SHORT", "SHORT", "FLAT", "FLAT"]
    assert long_report.position_mode == POSITION_MODE_SIMULATED
    assert short_report.position_mode == POSITION_MODE_SIMULATED


def test_the_target_fires_at_the_same_bar_in_both_trees(tmp_path: Path) -> None:
    """+79 bp holds and +80 bp closes, at the same bar on either side of the mirror."""
    long_report, short_report = _pair(tmp_path, _TARGET_PRICES, _TARGET_WINDOWS)
    assert _decisions(long_report) == [
        _ENTRY_RULE_ID,
        _DEFAULT_RULE_ID,
        _TARGET_RULE_ID,
        _DEFAULT_RULE_ID,
    ]
    assert _decisions(short_report) == _decisions(long_report)
    assert _bps(long_report) == [None, 79, _TAKE_PROFIT_BP, None]
    assert _bps(short_report) == _bps(long_report)
    assert _sides(long_report) == ["FLAT", "LONG", "LONG", "FLAT"]
    assert _sides(short_report) == ["FLAT", "SHORT", "SHORT", "FLAT"]


def test_the_exit_and_re_entry_bars_mirror_when_every_entry_fills_at_the_pivot(
    tmp_path: Path,
) -> None:
    """Two round trips, both entered at the pivot: the whole decision column mirrors."""
    long_report, short_report = _pair(tmp_path, _REENTRY_PRICES, _REENTRY_WINDOWS)
    assert _decisions(long_report) == [
        _ENTRY_RULE_ID,
        _DEFAULT_RULE_ID,
        _STOP_RULE_ID,
        _ENTRY_RULE_ID,
        _STOP_RULE_ID,
    ]
    assert _decisions(short_report) == _decisions(long_report)
    assert _sides(long_report) == ["FLAT", "LONG", "LONG", "FLAT", "LONG"]
    assert _sides(short_report) == ["FLAT", "SHORT", "SHORT", "FLAT", "SHORT"]
    for report, exit_price in ((long_report, 99_500), (short_report, 100_500)):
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
            for trip in report.round_trips
        ] == [
            (
                _ENTRY_RULE_ID,
                _PIVOT_PRICE,
                _STOP_RULE_ID,
                exit_price,
                2,
                -500,
                _STOP_LOSS_BP,
            ),
            (
                _ENTRY_RULE_ID,
                _PIVOT_PRICE,
                _STOP_RULE_ID,
                exit_price,
                1,
                -500,
                _STOP_LOSS_BP,
            ),
        ]
        assert report.position_live_gap == {
            GAP_REENTRY_NEXT_BAR: 1,
            GAP_EXIT_FIRST_VISIBLE_BAR: 1,
        }
        assert report.position_open_fill is None


@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        ("LONG", _STOP_RULE_ID),
        ("SHORT", _DEFAULT_RULE_ID),
    ],
)
def test_a_re_entry_away_from_the_pivot_breaks_the_bp_mirror_by_one_bp(
    tmp_path: Path, direction: str, expected: str
) -> None:
    """관측된 비대칭을 그대로 고정한다: 같은 -495 움직임이 LONG -50 bp · SHORT -49 bp."""
    # SAFETY: bp 는 그 트리 **자신의** 진입가로 나눈 값이라 피벗이 아닌 가격에 재진입하면 같은 금액 움직임이 한 bp 어긋나고 손절 발화 봉이 갈린다 — 규칙의 방향 비대칭으로 읽어 커널을 고치려 들면(등급 A) 아무 결함도 없는 코드를 바꾸게 된다. 거울 구성 자체의 한계이고, 고치지 않는다.
    long_prices = (_PIVOT_PRICE, 99_500, 99_000, 98_505)
    prices = long_prices if direction == "LONG" else _mirrored(long_prices)
    report = _inspect(tmp_path, prices, (True, True, True, False), direction=direction)
    assert _decisions(report) == [
        _ENTRY_RULE_ID,
        _STOP_RULE_ID,
        _ENTRY_RULE_ID,
        expected,
    ]
    assert _bps(report) == [
        None,
        _STOP_LOSS_BP,
        None,
        -50 if direction == "LONG" else -49,
    ]
    assert [
        (trip["entry_price"], trip["exit_price"]) for trip in report.round_trips
    ] == (
        [(_PIVOT_PRICE, 99_500), (99_000, 98_505)]
        if direction == "LONG"
        else [(_PIVOT_PRICE, 100_500)]
    )
