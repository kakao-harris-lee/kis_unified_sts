"""The inspection's result shape, and the two renderings of it."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from tos.dsl import POSITION_NAMESPACE, DecisionKind, ScalarValue
from tos.dsl.vocabulary import UNKNOWN

from .inspect_evidence import BarEvidence
from .position_sim import GAP_EXIT_FIRST_VISIBLE_BAR, GAP_REENTRY_NEXT_BAR

__all__ = [
    "EVALUATION_ENGINE_VIEW",
    "EVALUATION_JOURNAL_ONLY",
    "EVALUATION_JOURNAL_UNJOINED",
    "EVALUATION_WITHHELD",
    "BarRow",
    "CompareSummary",
    "CompareView",
    "InspectReport",
    "RuleSummary",
    "RuleView",
    "halt_label",
    "position_absent_note",
    "position_text",
    "render_json",
    "render_text",
    "value_text",
]

EVALUATION_ENGINE_VIEW = "engine_view"

EVALUATION_WITHHELD = "withheld"

EVALUATION_JOURNAL_UNJOINED = "journal_unjoined"

EVALUATION_JOURNAL_ONLY = "journal_only"

_NUMERIC_COLUMNS: tuple[str, ...] = ("close_x100", "vwap_x100", "z_x1000")

ENGINE_OUTCOME_SHAPES: Mapping[str, str] = {
    "NoActionOutcome": "no_action",
    "Proposal": "proposal",
}


def value_text(value: object) -> str:
    """A resolved scalar as the table prints it (``UNKNOWN`` included)."""
    if value is UNKNOWN:
        return "UNKNOWN"
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "-"
    return str(value)


@dataclass(frozen=True)
class CompareView:
    """One comparison of one rule, on one bar."""

    index: int
    expression: str
    left_value: str
    right_value: str
    passed: bool


@dataclass(frozen=True)
class RuleView:
    """One authored rule's evaluation on one bar."""

    position: int
    label: str
    rule_id: str
    decision_kind: str
    fired: bool
    compares: tuple[CompareView, ...]


@dataclass(frozen=True)
class BarRow:
    """One recorded bar: its inputs, every rule's verdict, and what the engine did."""

    raw_event_id: str
    as_of_ms: int
    time_kst: str
    time_source: str
    fields: Mapping[str, ScalarValue]
    env_values: Mapping[str, ScalarValue]
    evaluation: str
    counted: bool
    rules: tuple[RuleView, ...]
    decision_rule_id: str | None
    decision_kind: str | None
    view_diff: Mapping[str, tuple[str, str]]
    engine_shape: str | None
    decision_disagrees: bool
    evidence: BarEvidence | None
    position: Mapping[str, ScalarValue] | None = None
    position_absent_reason: str | None = None
    position_source: str | None = None
    decision_quantity_basis: str | None = None

    @property
    def flags(self) -> str:
        """The four fixed-position markers, ``-`` where the concern is absent."""
        return "".join(
            (
                "V" if self.view_diff else "-",
                "D" if self.decision_disagrees else "-",
                "W" if self.evaluation == EVALUATION_WITHHELD else "-",
                "U" if self.evaluation == EVALUATION_JOURNAL_UNJOINED else "-",
            )
        )


@dataclass(frozen=True)
class CompareSummary:
    """How often one comparison was the thing that was false."""

    index: int
    expression: str
    failed_bars: int
    bars: int

    @property
    def failed_pct(self) -> float:
        """Share of COUNTED bars on which this comparison was false."""
        return 0.0 if not self.bars else 100.0 * self.failed_bars / self.bars


@dataclass(frozen=True)
class RuleSummary:
    """How often one rule fired, and which of its comparisons blocked it."""

    position: int
    label: str
    rule_id: str
    decision_kind: str
    fired_bars: int
    bars: int
    compares: tuple[CompareSummary, ...]

    @property
    def fired_pct(self) -> float:
        """Share of COUNTED bars on which this rule fired."""
        return 0.0 if not self.bars else 100.0 * self.fired_bars / self.bars


@dataclass(frozen=True)
class InspectReport:
    """Everything one ``inspect`` run read, as data a caller can render or serve."""

    session_name: str
    instrument: str
    strategy_path: Path
    strategy_sha256: str
    bindings_path: Path
    bindings: Mapping[str, ScalarValue]
    data_dir: Path | None
    window_from: str | None
    window_to: str | None
    default_rule_id: str
    default_decision_kind: str
    bars: tuple[BarRow, ...]
    rules: tuple[RuleSummary, ...]
    counted_bars: int
    withheld_bars: int
    substituted_bars: int
    view_diff_bars: int
    view_diff_fields: Mapping[str, int]
    disagreement_bars: int
    not_comparable_bars: int
    decision_counts: Mapping[str, int]
    outcome_counts: Mapping[str, int]
    halt_counts: Mapping[str, int]
    unjoined_counts: Mapping[str, int]
    view_refusal_counts: Mapping[str, int]
    position_mode: str | None = None
    position_simulation: Mapping[str, object] | None = None
    position_absence_counts: Mapping[str, int] | None = None
    round_trips: tuple[Mapping[str, object], ...] = ()
    position_open_fill: Mapping[str, object] | None = None
    position_pending_fill: Mapping[str, object] | None = None
    position_unfilled: Mapping[str, int] | None = None
    position_live_gap: Mapping[str, int] | None = None
    position_entry_refusals: Mapping[str, int] | None = None


def _no_position_text(row: BarRow) -> str:
    """Why this bar's rules read no position — a REFUSED stored context says so itself."""
    evidence = row.evidence
    refusal = None if evidence is None else evidence.position_context_refusal
    if refusal is not None:
        # SAFETY: a refused stored context gets its own cell, never `absent:-` — the engine DID carry a position on this bar and the record was rejected here, and an absence cell would read as "the engine had none" while hiding that a declared stop was compared against a rejected holding
        return f"refused:{refusal.partition(':')[0]}"
    return f"absent:{row.position_absent_reason or '-'}"


def position_text(row: BarRow) -> str:
    """One bar's position cell — the values its rules read, or why there were none."""
    values = row.position
    if values is None:
        return _no_position_text(row)
    side = value_text(values.get("side"))
    if side == "FLAT":
        return "FLAT"
    return (
        f"{side} {value_text(values.get('held_qty'))} "
        f"{value_text(values.get('unrealized_bp'))}bp "
        f"{value_text(values.get('bars_held'))}b"
    )


_ABSENT_NOTE_NO_ACTION = "관망"

_ABSENT_NOTE_NO_VALUE = "포지션 값 없음"

_ABSENT_NOTE_REASON_UNRECORDED = "증거에 없음"

_ABSENT_NOTE_NOT_EVALUABLE = "평가 불가"

_ABSENT_NOTE_SEPARATOR = " · "


def _position_rule_ids(row: BarRow) -> tuple[str, ...]:
    """The rules whose guard reads the position namespace, in the authored order."""
    prefix = f"{POSITION_NAMESPACE}."
    # SAFETY: an operand matches only as a whole space-separated token — a bare substring test lists a rule whose own field key merely ENDS in the namespace (`net_position.x`) as «평가 불가», telling the operator a value field was never read when it was
    return tuple(
        view.rule_id
        for view in row.rules
        if any(
            token.startswith(prefix)
            for compare in view.compares
            for token in compare.expression.split(" ")
        )
    )


def position_absent_note(row: BarRow) -> str | None:
    """One absent-position bar's trailing note, or ``None`` where it needs none."""
    evidence = row.evidence
    refused = evidence is not None and evidence.position_context_refusal is not None
    if row.position is not None or refused:
        return None
    blocked = _position_rule_ids(row)
    if not blocked:
        return None
    # SAFETY: a rule that read no position prints the same `n ---` marks as one that was evaluated and did not trigger, so this note names the rules that were NOT evaluated — without it an operator reads a bar with no position value as «손절은 확인됐고 발동하지 않았다» and takes an unguarded holding for a guarded one
    parts = (
        [_ABSENT_NOTE_NO_ACTION] if row.decision_kind == DecisionKind.NO_ACTION else []
    )
    reason = row.position_absent_reason or _ABSENT_NOTE_REASON_UNRECORDED
    parts.append(f"{_ABSENT_NOTE_NO_VALUE}({reason})")
    parts.append(f"{_ABSENT_NOTE_SEPARATOR.join(blocked)} {_ABSENT_NOTE_NOT_EVALUABLE}")
    return _ABSENT_NOTE_SEPARATOR.join(parts)


def _marks(row: BarRow, position: int) -> str:
    """One rule's cell for one bar: fired flag plus a mark per comparison."""
    if not row.rules:
        return "?"
    view = row.rules[position - 1]
    marks = "".join("+" if compare.passed else "-" for compare in view.compares)
    return f"{'Y' if view.fired else 'n'} {marks}"


def _populations(report: InspectReport) -> str:
    """The one line that says which bars the denominators contain, and on what."""
    source = (
        "the journal (no engine view read)"
        if report.data_dir is None
        else "the engine's value view"
    )
    return (
        f"{report.counted_bars} counted on {source} · "
        f"{report.withheld_bars} withheld · {report.substituted_bars} journal-substituted"
    )


def _position_header_lines(report: InspectReport) -> list[str]:
    """The ``position`` header block — nothing at all when this tree enables none."""
    if report.position_mode is None:
        return []
    simulated = report.position_simulation
    if simulated is None:
        return [
            f"position  {report.position_mode} — 엔진이 payload 에 실어 읽은 값 그대로"
        ]
    return [
        f"position  {report.position_mode} · price {simulated.get('price_field_key')}"
        f" · bar {simulated.get('bar_interval_ms')}ms"
        f" · held_qty {simulated.get('held_qty')} ({simulated.get('held_qty_source')})"
        f" · risk_unit_field {simulated.get('per_unit_risk_field_key')}"
        f" · entry_price_basis {simulated.get('entry_price_basis')}",
        f"          {simulated.get('fill_model')}",
        f"          {simulated.get('entry_price_basis_note')}",
        f"          {simulated.get('carries_across_sessions')}",
    ]


def _header_lines(report: InspectReport) -> list[str]:
    """The header + legend block: what was read, and the compare order per rule."""
    window = (
        f"{report.window_from or report.bars[0].time_kst}"
        f"–{report.window_to or report.bars[-1].time_kst}"
    )
    bindings = (
        " · ".join(
            f"{key}={value_text(value)}" for key, value in report.bindings.items()
        )
        or "(none)"
    )
    lines = [
        f"TOS inspect — session {report.session_name} · instrument "
        f"{report.instrument} · {len(report.bars)} bars · {window} KST · read-only",
        f"strategy  {report.strategy_path} (sha256 {report.strategy_sha256[:12]})",
        f"bindings  {report.bindings_path} · {bindings}",
    ]
    if report.data_dir is None:
        lines.append("evidence  (not read — no --data-dir)")
    else:
        lines.append(f"evidence  {report.data_dir}")
    lines.append(f"bars      {_populations(report)}")
    lines += _position_header_lines(report)
    lines.append("")
    lines.append("rules (comparison order, as authored):")
    for rule in report.rules:
        lines.append(f"  {rule.label} = {rule.rule_id} ({rule.decision_kind})")
        for compare in rule.compares:
            lines.append(f"       {compare.index} {compare.expression}")
    lines.append(
        f"  default = {report.default_rule_id} ({report.default_decision_kind})"
    )
    return lines


_TABLE_LEGEND = (
    "bars (+ true · - false; rule Y fired · n not · ? not evaluated; flags "
    "V=view≠journal D=decision≠engine W=withheld U=journal-substituted):"
)

_POSITION_COLUMN_WIDTH = 30


def _bar_cells(
    report: InspectReport, row: BarRow, widths: Mapping[str, int]
) -> list[str]:
    """One bar's table cells, left to right."""
    cells = [f"{row.time_kst:<6}", row.flags]
    cells += [f"{value_text(row.fields.get(key)):>11}" for key in _NUMERIC_COLUMNS]
    if report.position_mode is not None:
        cells.append(f"{position_text(row):<{_POSITION_COLUMN_WIDTH}}")
    cells += [
        f"{_marks(row, rule.position):<{widths[rule.label]}}" for rule in report.rules
    ]
    cells.append(f"{row.decision_rule_id or '(not evaluated)':<24}")
    evidence = row.evidence
    if evidence is None:
        cells += [f"{'-':<20}", "-"]
    elif not evidence.joined:
        cells += [f"{'UNJOINED':<20}", evidence.unjoined_reason or "-"]
    else:
        outcome = evidence.outcome_type or evidence.withheld_reason or "-"
        cells += [f"{outcome:<20}", halt_label(evidence) or "-"]
    if report.position_mode is not None:
        note = position_absent_note(row)
        if note is not None:
            cells.append(note)
    return cells


def halt_label(evidence: BarEvidence) -> str | None:
    """The engine's halt for one bar as ``REASON@STEP``, or ``None``."""
    if evidence.halt_reason is None and evidence.halt_step is None:
        return None
    return f"{evidence.halt_reason or '-'}@{evidence.halt_step or '-'}"


def _bar_table(report: InspectReport) -> list[str]:
    """The per-bar table: one line per bar, marks in the legend's order."""
    widths = {
        rule.label: max(len(rule.label), 2 + len(rule.compares))
        for rule in report.rules
    }
    head = [f"{'time':<6}", "VDWU"]
    head += [f"{key:>11}" for key in _NUMERIC_COLUMNS]
    if report.position_mode is not None:
        head.append(f"{'position':<{_POSITION_COLUMN_WIDTH}}")
    head += [f"{rule.label:<{widths[rule.label]}}" for rule in report.rules]
    head += [f"{'decision':<24}", f"{'outcome':<20}", "halt"]
    lines = ["", _TABLE_LEGEND, " ".join(head).rstrip()]
    for row in report.bars:
        lines.append(" ".join(_bar_cells(report, row, widths)).rstrip())
    return lines


def _tally_line(label: str, counts: Mapping[str, int]) -> str:
    """One ``label: key N · key N`` summary line."""
    body = " · ".join(f"{key} {value}" for key, value in counts.items()) or "(none)"
    return f"  {label}: {body}"


def _summary_lines(report: InspectReport) -> list[str]:
    """The summary block — which comparison blocked which rule, how often."""
    lines = ["", f"summary — {len(report.bars)} bars · {_populations(report)}"]
    for rule in report.rules:
        lines.append(
            f"  {rule.label} {rule.rule_id:<24} fired {rule.fired_bars:>5} / "
            f"{rule.bars:<5} {rule.fired_pct:6.1f}%"
        )
        for compare in rule.compares:
            lines.append(
                f"      {compare.index} {compare.expression:<48} false "
                f"{compare.failed_bars:>5} / {compare.bars:<5} "
                f"{compare.failed_pct:6.1f}%"
            )
    lines.append(_tally_line("decisions", report.decision_counts))
    if report.data_dir is not None:
        lines.append(
            f"  value view ≠ journal: {report.view_diff_bars} bars"
            + (
                " · "
                + " · ".join(
                    f"{key} {count}" for key, count in report.view_diff_fields.items()
                )
                if report.view_diff_fields
                else ""
            )
        )
        lines.append(
            f"  decision ≠ engine outcome: {report.disagreement_bars} bars "
            f"({report.not_comparable_bars} not comparable)"
        )
        lines.append(
            f"  withheld (empty view or DECISION_WITHHELD): "
            f"{report.withheld_bars} bars"
        )
        lines.append(_tally_line("evidence outcomes", report.outcome_counts))
        lines.append(_tally_line("evidence halts", report.halt_counts))
        lines.append(_tally_line("unjoined", report.unjoined_counts))
        if report.view_refusal_counts:
            lines.append(_tally_line("value view refused", report.view_refusal_counts))
    return lines


_ROUND_TRIP_COLUMNS = ("entry", "rule", "exit", "rule", "bars", "unrealized", "bp")

_LIVE_GAP_NOTE = (
    "라이브는 전송이 미결인 봉에 포지션 이름공간이 없어 이 결정을 미루거나 내지 않는다"
)


def _live_gap_line(report: InspectReport) -> str:
    """The absence gap as two numbers — the decisions live may not reproduce."""
    gap = report.position_live_gap or {}
    extra = " · ".join(
        f"{key} {gap[key]}"
        for key in sorted(gap)
        if key not in (GAP_REENTRY_NEXT_BAR, GAP_EXIT_FIRST_VISIBLE_BAR)
    )
    return (
        f"  live gap: {GAP_REENTRY_NEXT_BAR} {gap.get(GAP_REENTRY_NEXT_BAR, 0)} · "
        f"{GAP_EXIT_FIRST_VISIBLE_BAR} {gap.get(GAP_EXIT_FIRST_VISIBLE_BAR, 0)}"
        f"{f' · {extra}' if extra else ''} — {_LIVE_GAP_NOTE}"
    )


def _round_trip_lines(report: InspectReport) -> list[str]:
    """The simulated round trips — the same fills the hypothetical PnL counts."""
    if report.position_mode is None:
        return []
    lines: list[str] = [""]
    counts = report.position_absence_counts or {}
    lines.append(_tally_line("position absent", counts))
    # SAFETY: a recorded session has no simulated fills at all, so it gets no round-trip block — printing "(none)" there would read as "this session traded nothing" rather than "nothing was simulated"
    if report.position_simulation is None:
        return lines
    lines.append(_live_gap_line(report))
    lines.append(_tally_line("entry refused", report.position_entry_refusals or {}))
    unfilled = report.position_unfilled
    if unfilled is not None:
        lines.append(_tally_line("decisions not filled", unfilled))
    pending = report.position_pending_fill
    if pending is not None:
        lines.append(
            f"  still pending: {value_text(pending.get('decided_time_kst'))} "
            f"{value_text(pending.get('rule_id'))} "
            f"{value_text(pending.get('decision_kind'))} — 체결할 다음 봉이 없다"
        )
    if not report.round_trips and report.position_open_fill is None:
        lines.append("  simulated round trips: (none)")
        return lines
    lines.append(f"  simulated round trips: {len(report.round_trips)}")
    lines.append(
        "      "
        + " ".join(
            [
                f"{_ROUND_TRIP_COLUMNS[0]:<16}",
                f"{_ROUND_TRIP_COLUMNS[1]:<24}",
                f"{_ROUND_TRIP_COLUMNS[2]:<16}",
                f"{_ROUND_TRIP_COLUMNS[3]:<24}",
                f"{_ROUND_TRIP_COLUMNS[4]:>5}",
                f"{_ROUND_TRIP_COLUMNS[5]:>11}",
                f"{_ROUND_TRIP_COLUMNS[6]:>7}",
            ]
        )
    )
    for trip in report.round_trips:
        lines.append(
            "      "
            + " ".join(
                [
                    f"{value_text(trip.get('entry_time_kst')):<16}",
                    f"{value_text(trip.get('entry_rule_id')):<24}",
                    f"{value_text(trip.get('exit_time_kst')):<16}",
                    f"{value_text(trip.get('exit_rule_id')):<24}",
                    f"{value_text(trip.get('bars_held')):>5}",
                    f"{value_text(trip.get('unrealized')):>11}",
                    f"{value_text(trip.get('unrealized_bp')):>7}",
                ]
            )
        )
    open_fill = report.position_open_fill
    if open_fill is not None:
        lines.append(
            f"      still open: {value_text(open_fill.get('entry_time_kst'))} "
            f"{value_text(open_fill.get('entry_rule_id'))} @ "
            f"{value_text(open_fill.get('entry_price'))}"
        )
    return lines


def render_text(report: InspectReport) -> str:
    """The whole report as the operator table (header + legend + bars + summary)."""
    lines = (
        _header_lines(report)
        + _bar_table(report)
        + _summary_lines(report)
        + _round_trip_lines(report)
    )
    return "\n".join(lines) + "\n"


def _evidence_json(evidence: BarEvidence) -> dict[str, object]:
    """One bar's evidence join as JSON-native fields."""
    return {
        "joined": evidence.joined,
        "unjoined_reason": evidence.unjoined_reason,
        "event_id": evidence.event_id,
        "snapshot_id": evidence.snapshot_id,
        "value_view": (
            None if evidence.value_view is None else dict(evidence.value_view)
        ),
        "value_view_refusal": evidence.value_view_refusal,
        "position_context": (
            None
            if evidence.position_context is None
            else dict(evidence.position_context)
        ),
        "position_context_refusal": evidence.position_context_refusal,
        "position_absent_reason": evidence.position_absent_reason,
        "position_bound_refusal": evidence.position_bound_refusal,
        "outcome_type": evidence.outcome_type,
        "outcome_halt_reason": evidence.outcome_halt_reason,
        "consumed_halt_reason": evidence.consumed_halt_reason,
        "consumed_halt_step": evidence.consumed_halt_step,
        "withheld_reason": evidence.withheld_reason,
        "halt_step": evidence.halt_step,
        "halt_reason": evidence.halt_reason,
        "halt_detail": evidence.halt_detail,
    }


def _bar_json(row: BarRow) -> dict[str, object]:
    """One bar as JSON-native fields."""
    return {
        "raw_event_id": row.raw_event_id,
        "as_of_ms": row.as_of_ms,
        "time_kst": row.time_kst,
        "time_source": row.time_source,
        "fields": dict(row.fields),
        "env_values": dict(row.env_values),
        "evaluation": row.evaluation,
        "counted": row.counted,
        "flags": row.flags,
        "view_diff": {
            key: {"value_view": view, "journal": journal}
            for key, (view, journal) in row.view_diff.items()
        },
        "engine_shape": row.engine_shape,
        "decision_disagrees": row.decision_disagrees,
        "decision_rule_id": row.decision_rule_id,
        "decision_kind": row.decision_kind,
        "position": None if row.position is None else dict(row.position),
        "position_absent_reason": row.position_absent_reason,
        "position_source": row.position_source,
        "rules": [
            {
                "label": view.label,
                "rule_id": view.rule_id,
                "decision_kind": view.decision_kind,
                "fired": view.fired,
                "compares": [
                    {
                        "index": compare.index,
                        "expression": compare.expression,
                        "left_value": compare.left_value,
                        "right_value": compare.right_value,
                        "passed": compare.passed,
                    }
                    for compare in view.compares
                ],
            }
            for view in row.rules
        ],
        "evidence": None if row.evidence is None else _evidence_json(row.evidence),
    }


def _summary_json(report: InspectReport) -> dict[str, object]:
    """The summary block as JSON-native fields."""
    return {
        "bars": len(report.bars),
        "counted_bars": report.counted_bars,
        "withheld_bars": report.withheld_bars,
        "substituted_bars": report.substituted_bars,
        "view_diff_bars": report.view_diff_bars,
        "view_diff_fields": dict(report.view_diff_fields),
        "disagreement_bars": report.disagreement_bars,
        "not_comparable_bars": report.not_comparable_bars,
        "rules": [
            {
                "label": rule.label,
                "rule_id": rule.rule_id,
                "fired_bars": rule.fired_bars,
                "bars": rule.bars,
                "fired_pct": round(rule.fired_pct, 4),
                "compares": [
                    {
                        "index": compare.index,
                        "expression": compare.expression,
                        "failed_bars": compare.failed_bars,
                        "bars": compare.bars,
                        "failed_pct": round(compare.failed_pct, 4),
                    }
                    for compare in rule.compares
                ],
            }
            for rule in report.rules
        ],
        "decisions": dict(report.decision_counts),
        "evidence_outcomes": dict(report.outcome_counts),
        "evidence_halts": dict(report.halt_counts),
        "unjoined": dict(report.unjoined_counts),
        "value_view_refused": dict(report.view_refusal_counts),
        "position_absent": dict(report.position_absence_counts or {}),
    }


def render_json(report: InspectReport) -> str:
    """The whole report as one JSON document, for a machine consumer."""
    document = {
        "session": report.session_name,
        "instrument": report.instrument,
        "strategy": {
            "path": str(report.strategy_path),
            "sha256": report.strategy_sha256,
        },
        "bindings": {
            "path": str(report.bindings_path),
            "values": dict(report.bindings),
        },
        "data_dir": None if report.data_dir is None else str(report.data_dir),
        "window": {"from": report.window_from, "to": report.window_to},
        "default": {
            "rule_id": report.default_rule_id,
            "decision_kind": report.default_decision_kind,
        },
        "bars": [_bar_json(row) for row in report.bars],
        "summary": _summary_json(report),
        "position": {
            "mode": report.position_mode,
            "simulation": (
                None
                if report.position_simulation is None
                else dict(report.position_simulation)
            ),
            "round_trips": [dict(trip) for trip in report.round_trips],
            "open_fill": (
                None
                if report.position_open_fill is None
                else dict(report.position_open_fill)
            ),
            "pending_fill": (
                None
                if report.position_pending_fill is None
                else dict(report.position_pending_fill)
            ),
            "unfilled": (
                None
                if report.position_unfilled is None
                else dict(report.position_unfilled)
            ),
            "live_gap": (
                None
                if report.position_live_gap is None
                else dict(report.position_live_gap)
            ),
            "entry_refusals": (
                None
                if report.position_entry_refusals is None
                else dict(report.position_entry_refusals)
            ),
        },
    }
    return json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
