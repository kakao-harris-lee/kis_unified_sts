"""Read-only reader for the multi-day trading journal document.

Plan ``docs/plans/2026-11-29-kimi-ux-briefs.md`` K1: one block per CP-3 tenant
on the ``/tos`` page — per trading day, the boots, the entries, the exits, the
round trips, the realized PnL, what was still held at the close, and what never
resolved. The operator runs a five-day window untouched and reads this table
every evening; the sibling documents answer «오늘» and «그 봉», this one answers
«며칠치를 한 표로».

This is a **read model**, not an authority source, and it is the exact sibling
of :mod:`services.dashboard.routes.tos_symbols`: it opens a JSON document
written on the host (by ``sts tos day --json``, the A3 exporter of
``docs/plans/2026-11-29-tos-full-loop-trial-plan.md``), mirrors its fields into
Pydantic v2 DTOs, never writes anything, and **never imports ``tos`` or
``tos_runtime``** — the file is opened purely as a path, which keeps this
outside the reverse import firewall (TOS-FW-R) and outside this virtualenv's
dependency set.

**Unknown is reported as unknown.** A missing document, an unreadable one,
invalid JSON, and a schema mismatch all return ``200`` with ``available=false``
and a ``reason`` rather than a 4xx/5xx — disguising "no data yet" as a server
error would violate ADR-DEV-014 OBS-INV-003. The reason prefixes are pinned by
``tests/fixtures/tos/days-reasons.json``, shared with the UI's matcher.

**No ``reason`` ever carries a value read from the document.** There is no
caller-supplied path segment at all — the document's name is fixed, so this
route has no id to validate and no traversal surface to close.

**What keeps host paths and account numbers out of this body**, on a page open
to the internet behind Cloudflare Access — two mechanisms, not a promise:

1. The exporter emits no path key.
2. That alone would not be enough: ``boot_reason`` and the unresolved-attempt
   ``reason`` are free text the RUNTIME wrote, and free text is exactly how
   #1179's review found host paths reaching the sibling status route. So every
   string leaf is run through
   :func:`services.dashboard.routes._redact.redact_payload` before validation,
   and the response reports ``redacted=true`` when it had to change anything.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    model_validator,
)

from services.dashboard.routes._redact import redact_payload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tos", tags=["tos"])

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_PROJECTION_PATH = "data/tos_runtime/operator_projection.json"

#: Mirrors the A3 exporter's own constants (``sts tos day --json``). The two
#: sides meet through the file, never through an import (the exporter is
#: host-side and this container does not hold ``tools/`` at all), so the names
#: are restated here and the schema string is checked on every read.
_DAYS_SUBDIR = "days"
#: The exporter's own ``tools/tos_cp3/day_report.py::DOCUMENT_NAME``. It is a
#: WINDOW of trading days, not one day, and the name says so — a reader that
#: opens ``days.json`` finds nothing on an evening the export succeeded and
#: reports «아직 거래 일지가 없습니다», which is the one failure that looks
#: exactly like a normal state (review round 1, H1).
_DOCUMENT_NAME = "window.json"
_SUPPORTED_SCHEMA = "tos-days/1"


def _document_path() -> Path:
    """The document's path INSIDE this container.

    Derived from ``TOS_OPERATOR_PROJECTION_PATH`` — the same env var the
    projection, bars and symbols readers use — so the read models cannot drift
    onto different mounts. Its host counterpart is
    ``TOS_OPERATOR_PROJECTION_DIR``; the compose file calls them a pair that
    must be set together.
    """
    raw = os.environ.get("TOS_OPERATOR_PROJECTION_PATH", _DEFAULT_PROJECTION_PATH)
    path = Path(raw)
    if not path.is_absolute():
        path = _REPO_ROOT / path
    return path.parent / _DAYS_SUBDIR / _DOCUMENT_NAME


class DaysWindow(BaseModel):
    """The KST trading days the journal covers, inclusive."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    from_: str | None = Field(default=None, alias="from")
    to: str | None = None


class DaysRevision(BaseModel):
    """The code revision the window ran on, and whether it stayed pinned.

    ``unreadable_sessions`` counts the sessions that booted but whose revision
    could not be read (contract note ⑭). It is why ``pinned`` is not the whole
    story: a session nobody could read is not a session that agreed.
    """

    model_config = ConfigDict(extra="ignore")

    sha: str | None = None
    pinned: bool | None = None
    unreadable_sessions: int | None = None


class DaysUnresolved(BaseModel):
    """One order attempt that never resolved — outside every PnL figure.

    ``reason`` is free text the runtime wrote, so it passes the reader-side
    redactor like every other string leaf.

    ``qty`` and ``limit_price`` admit a float as well as an int: the exporter
    renders them through ``_num``, which keeps a Decimal's fractional part when
    it has one, and an ``int``-only field would turn one fractional quantity
    into a whole-document schema mismatch (review round 1, LOW).
    """

    model_config = ConfigDict(extra="ignore")

    side: str | None = None
    qty: int | float | None = None
    limit_price: int | float | None = None
    reason: str | None = None


class DaysPositionAbsent(BaseModel):
    """Bars whose position value could not be read, with the cause's code."""

    model_config = ConfigDict(extra="ignore")

    reason: str | None = None
    bars: int | None = None


class DaysEndCheck(BaseModel):
    """That evening's broker read of the mock account (contract note ⑰).

    A DIFFERENT source from ``DaysDay.holding_at_close``, which is TOS's own
    FIFO ledger. The page shows the two side by side exactly when they
    disagree, because the disagreement itself is the finding.

    ``holding_qty`` and ``open_order_count`` are ``None`` for **unknown**, not
    for zero: the exporter refuses to read a record it cannot parse as flat.
    """

    model_config = ConfigDict(extra="ignore")

    outcome: str | None = None
    holding_qty: int | None = None
    open_order_count: int | None = None
    reason: str | None = None


class DaysHalt(BaseModel):
    """The day's last flow halt, as the evidence recorded it."""

    model_config = ConfigDict(extra="ignore")

    reason: str | None = None
    step: str | None = None
    time_kst: str | None = None


class DaysDecisions(BaseModel):
    """Proposals decided and orders sealed that day (contract note ②).

    Two numbers, never one: a day with proposals and zero sends is not «거래
    없음» but «주문에 이르지 못함», and summing them would delete that fact.
    """

    model_config = ConfigDict(extra="ignore")

    proposals: int | None = None
    sends: int | None = None
    halt: DaysHalt | None = None


class DaysCostContract(BaseModel):
    model_config = ConfigDict(extra="ignore")

    contract: str | None = None
    commission_rate: str | None = None
    sell_tax_rate: str | None = None
    slippage: str | None = None
    sell_tax_applicable: bool | None = None
    sources: dict[str, str] | None = None
    unset: list[str] | None = None


class DaysCostAssumptions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    contracts: list[DaysCostContract] | None = None
    after_costs_excludes: list[str] | None = None


class DaysGenerationRisk(BaseModel):
    model_config = ConfigDict(extra="ignore")

    days_counted: int | None = None
    mdd_krw: int | float | None = None
    worst_day_krw: int | float | None = None
    max_loss_streak_days: int | None = None
    basis_note: str | None = None


class DaysExitEvaluability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bars: int | None = None
    possible: int | None = None
    impossible: int | None = None
    impossible_by_reason: dict[str, int] | None = None
    unrecorded: int | None = None


class DaysRiskStageProof(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bars: int | None = None
    by_proof_status: dict[str, int] | None = None
    without_close_effect: int | None = None


class DaysPricePath(BaseModel):
    model_config = ConfigDict(extra="ignore")

    side: str | None = None
    decision_bar_id: str | None = None
    decision_bar_precision: str | None = None
    decision_price_krw: int | float | None = None
    sent_price_krw: int | float | None = None
    fill_price_krw: int | float | None = None
    decision_to_send_krw: int | float | None = None
    decision_to_send_bp: int | float | None = None
    send_to_fill_krw: int | float | None = None
    send_to_fill_bp: int | float | None = None


class DaysFillStates(BaseModel):
    model_config = ConfigDict(extra="ignore")

    full: int | None = None
    partial: int | None = None
    unfilled: int | None = None
    unknown: int | None = None
    never_sent: int | None = None
    attempts_unreadable: int | None = None
    same_side_retries_estimated: int | None = None


class DaysBrokerFlatRelease(BaseModel):
    """One entry reservation released because the broker's balance read flat.

    The ledger's transition cause for this release is the SAME value a
    fill-proven release carries (``FINAL_QUANTITY_PROOF``), because the kernel
    admits no other cause into ``RELEASED``. The fact that this one was a
    recognized NON-TRADE change — a mock-account reset, an operator
    liquidation — lives only in the evidence row the exporter counted here
    (decision record DR-0006 §4-2). Dropping this list leaves the page nothing
    to tell the two apart.

    The row carries no quantity and no observed broker quantity, and no time of
    day: ``balance_reads_gap_ms`` is the interval between the releasing poll's
    two balance reads, taken from a process-local monotonic clock, and ``None``
    when either read is missing — never zero.

    The runtime builds both identifiers around the account number
    (``resv-{account}-{instrument}-{permit}``); the exporter removes it, so they
    name the permit and instrument, not the account.
    """

    model_config = ConfigDict(extra="ignore")

    reservation_id: str | None = None
    command_id: str | None = None
    trading_date: str | None = None
    rcl_writer_epoch: int | None = None
    rcl_last_seq: int | None = None
    balance_reads_gap_ms: int | None = None


class DaysBrokerFlatReleaseRefusal(BaseModel):
    """One release the runtime attempted and the ledger REFUSED — not a release.

    The evidence row for a release is written BEFORE the ledger transition, so
    an attempt whose transition was refused released nothing. The exporter pairs
    the two row kinds by ``(trading day, command_id)`` and reports an attempt
    that ended that day refused here instead, with the refusal's own ``detail``.
    What became of the reservation afterwards is NOT in this document: the
    exporter never opens the ledger, and a later fill proof could have released
    it. Such a day is not a clean day, and the exporter's ``clean`` says so.
    It never reaches ``broker_flat_releases``: mixing the two would stop that
    list's length from being the release count.
    """

    model_config = ConfigDict(extra="ignore")

    reservation_id: str | None = None
    command_id: str | None = None
    trading_date: str | None = None
    detail: str | None = None


class DaysStopFiring(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rule_id: str | None = None
    leaf_generation: str | None = None
    decision_bar_id: str | None = None
    decision_bar_precision: str | None = None
    send_started_time: str | None = None
    send_started_time_precision: str | None = None
    fill_observed_bar_id: str | None = None
    fill_observed_bar_precision: str | None = None
    verdict: str | None = None


class DaysStopExecution(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rule_ids_declared: bool | None = None
    stop_rule_in_tree: bool | None = None
    decision_bars_covered: bool | None = None
    verdict: str | None = None
    firings: list[DaysStopFiring] | None = None


class DaysDay(BaseModel):
    """One tenant's one trading day.

    Counts and the PnL are ``None`` — never ``0`` — on a day the tenant did not
    run: a zero would claim «it traded and came out even» where the truth is
    «there was no session». ``boot`` says which of the four shapes the day is
    (``ok`` / ``refused`` / ``not_run`` / ``running``), and ``boot_reason`` is
    the exporter's own sentence for a refusal, shown verbatim.

    ``clean`` is the SINGLE definition of «깨끗한 날» (contract note ⑫) and the
    page does not recompute it: ``True`` / ``False`` / ``None`` for a day that
    cannot be judged yet. Dropping it — as this reader first did — left the
    page inferring «깨끗» from a holding of zero, so a day whose evening
    broker read came back ``not_flat`` rendered with no warning at all.
    """

    model_config = ConfigDict(extra="ignore")

    date: str | None = None
    boot: str | None = None
    boot_reason: str | None = None
    entries: int | None = None
    exits: int | None = None
    round_trips: int | None = None
    wins: int | None = None
    #: ``int | float`` for the same reason ``DaysUnresolved.qty`` is: one
    #: fractional won must not fail the whole document's validation.
    pnl_krw: int | float | None = None
    #: True when at least one leg of the figure fell back to the sealed order
    #: price, so the page can say the basis is not the broker's fill price.
    pnl_has_limit_price_fallback: bool | None = None
    exits_by_rule: dict[str, int] | None = None
    holding_at_close: int | None = None
    #: That evening's broker read — a different source from the line above.
    end_check: DaysEndCheck | None = None
    unresolved: list[DaysUnresolved] | None = None
    position_absent: list[DaysPositionAbsent] | None = None
    decisions: DaysDecisions | None = None
    #: The leaf generation the day's counts were read from, and the sentence
    #: for a day that spans two generations or has no record in any of them
    #: (contract note ⑪). ``None`` generation with a note is «모름», not «0».
    leaf_generation: str | None = None
    leaf_generation_note: str | None = None
    clean: bool | None = None
    commission_krw: int | float | None = None
    tax_krw: int | float | None = None
    pnl_after_costs_krw: int | float | None = None
    unresolved_waited_ms_max_lower_bound: int | None = None
    #: Reservations released on a flat broker balance, not on a fill
    #: (DR-0006). An empty list is «read, and there were none»; ``None`` is a
    #: document written before the key existed.
    broker_flat_releases: list[DaysBrokerFlatRelease] | None = None
    broker_flat_release_refusals: list[DaysBrokerFlatReleaseRefusal] | None = None
    exit_evaluability: DaysExitEvaluability | None = None
    risk_stage_proof: DaysRiskStageProof | None = None
    price_paths: list[DaysPricePath] | None = None
    fill_states: DaysFillStates | None = None
    stop_execution: DaysStopExecution | None = None


Count = Annotated[StrictInt, Field(ge=0)]
StrictAmount = StrictInt | StrictFloat | None


class DaysCounts(BaseModel):
    """Day counts as the exporter's single counter produced them (note ⑲)."""

    model_config = ConfigDict(extra="ignore")

    clean: Count
    total: Count
    pending: Count

    @model_validator(mode="after")
    def _clean_days_are_counted_days(self) -> DaysCounts:
        if self.clean > self.total:
            raise ValueError("clean days exceed counted days")
        return self


def _counted(days: list[DaysDay] | None) -> tuple[int, int, int]:
    """The rows' own ``(clean, total, pending)``, by the exporter's rule.

    The exporter remains the sole counter; this restates the one rule it counts
    by — ``tools/tos_cp3/day_report.py::count_days``, which groups the rows BY
    DATE and judges each date whole: one dirty row makes the date dirty, one
    unjudged row (``clean: None``) makes it pending, and a pending date is
    outside ``total`` altogether. Checking only necessary conditions admitted a
    summary that dropped a clean day, and one that counted a day still running
    as «깨끗한 날 1 / 1» (Codex review, HIGH).
    """
    marks: dict[str, list[bool | None]] = {}
    for day in days or []:
        if day.date is not None:
            marks.setdefault(day.date, []).append(day.clean)
    clean = pending = 0
    for date_marks in marks.values():
        if any(mark is False for mark in date_marks):
            continue
        if any(mark is None for mark in date_marks):
            pending += 1
            continue
        clean += 1
    return clean, len(marks) - pending, pending


def _check_counts(counts: DaysCounts, days: list[DaysDay] | None) -> None:
    if (counts.clean, counts.total, counts.pending) != _counted(days):
        raise ValueError("day counts differ from the rows they count")


class DaysTotals(BaseModel):
    """One tenant's sums over the window, as the exporter computed them.

    ``days_clean`` counts the days that booted ok, closed flat and left no
    unresolved attempt — the exporter's definition, restated on the page.

    ``entries``, ``exits``, ``holding_at_close`` and ``unresolved_count`` are
    the four cells the CLI's totals row prints. They are optional because a
    document written before the exporter carried them has none, and the page
    then shows «—» rather than a number it computed itself (#1358).
    ``holding_at_close`` is the LAST day row's closing holding, and ``None``
    is «모름» — a window with no trading day did not close flat.
    """

    model_config = ConfigDict(extra="ignore")

    entries: int | None = None
    exits: int | None = None
    holding_at_close: int | None = None
    unresolved_count: int | None = None
    round_trips: int | None = None
    wins: int | None = None
    pnl_krw: int | float | None = None
    days_clean: int | None = None
    days_total: int | None = None
    commission_krw: int | float | None = None
    tax_krw: int | float | None = None
    pnl_after_costs_krw: int | float | None = None
    days: DaysCounts | None = None


def _summed_count(days: list[DaysDay] | None, key: str) -> int | None:
    """The rows' own sum of one count column, by the exporter's rule.

    ``tools/tos_cp3/day_report.py::_count_total``, restated: unknown as soon as
    one row's own count is unknown, because a sum over the days it could be
    counted on is not the window's figure.
    """
    total = 0
    for day in days or []:
        value: int | None = getattr(day, key)
        if value is None:
            return None
        total += value
    return total


def _unresolved_counted(days: list[DaysDay] | None) -> int | None:
    """The window's unresolved attempts — the exporter counts the list per day."""
    total = 0
    for day in days or []:
        if day.unresolved is None:
            return None
        total += len(day.unresolved)
    return total


def _check_window_totals(totals: DaysTotals, days: list[DaysDay] | None) -> None:
    """The four window cells, recomputed from the rows they cover.

    A stated figure must be the rows' own; ``None`` is «the document does not
    say» and is left alone, so a document written before these cells existed
    still loads. The exporter is the sole counter — this restates its rule to
    refuse a totals row that contradicts the table beneath it, which is how the
    CLI and the page could print different windows from one document (#1358).
    """
    for key, counted in (
        ("entries", _summed_count(days, "entries")),
        ("exits", _summed_count(days, "exits")),
        ("unresolved_count", _unresolved_counted(days)),
    ):
        stated = getattr(totals, key)
        if stated is not None and stated != counted:
            raise ValueError("a window total differs from the rows it counts")
    # SAFETY: 마감 보유는 마지막 날짜 행의 값이다 — 다른 날의 보유를 그 자리에 적으면 운영자가 구간을 평탄하게 끝낸 것으로 읽는다
    last = days[-1] if days else None
    if totals.holding_at_close is not None and (
        last is None or totals.holding_at_close != last.holding_at_close
    ):
        raise ValueError("the closing holding is not the last day's")


class DaysGeneration(BaseModel):
    """One leaf generation the exporter found (contract note ⑯).

    Usually one. A tenant whose rules changed mid-window has several, and the
    page lists them so «거래 0 · 손익 0 · 깨끗» on the days before the new leaf
    cannot pass for a fact.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    tag: str | None = None
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None
    days_in_window: int | None = None
    fills: int | None = None
    open_quantity_end: int | float | None = None
    decisions_read: bool | None = None
    risk: DaysGenerationRisk | None = None


class DaysOutsideUnresolved(BaseModel):
    """An unresolved order that can stand on no date row (contract note ⑬).

    Dropping these — as this reader first did — turned «the window has one
    unresolved order we cannot place» into «미해결 0» for every day in it.

    ``taints`` is what the item does to the judgement, which is NOT the same
    as being on the list: an archived generation's order is history, and an
    order opened after ``window.to`` does not dirty the days before it. The
    page groups ``taints: false`` items separately and warns only on true.
    """

    model_config = ConfigDict(extra="ignore")

    date: str | None = None
    side: str | None = None
    qty: int | float | None = None
    limit_price: int | float | None = None
    reason: str | None = None
    why: str | None = None
    leaf_generation: str | None = None
    generation_state: str | None = None
    taints: bool | None = None


class DaysStrayFill(BaseModel):
    """A fill the PnL could not account for (contract note ⑮).

    The same «집계 밖» item ``sts tos perf`` prints, carrying the generation it
    belongs to and whether it dirties any day in this window.
    """

    model_config = ConfigDict(extra="ignore")

    date: str | None = None
    side: str | None = None
    qty: int | float | None = None
    reason: str | None = None
    leaf_generation: str | None = None
    generation_state: str | None = None
    taints: bool | None = None


class DaysTenant(BaseModel):
    """One tenant's block.

    ``role`` separates the trading strategies from the canary and the
    signal-only tenants, which the page folds away and never sums. ``transport``
    separates the PnL figures the page may add up: two transports are two
    totals, never one.

    ``error`` is the one sentence for a tenant whose fills could not be read at
    all (contract note ⑩). Every ``pnl_krw`` is then ``None`` and every day is
    dirty, and a page that dropped this key would render that tenant as «성과
    0 · 무사고».
    """

    model_config = ConfigDict(extra="ignore")

    tenant: str | None = None
    symbol: str | None = None
    label: str | None = None
    role: str | None = None
    transport: str | None = None
    error: str | None = None
    generations: list[DaysGeneration] | None = None
    unresolved_outside_days: list[DaysOutsideUnresolved] | None = None
    unattributed_fills: list[DaysStrayFill] | None = None
    unmatched_sell_fills: list[DaysStrayFill] | None = None
    days: list[DaysDay] | None = None
    totals: DaysTotals | None = None
    source: str | None = None
    cost_contract: str | None = None

    @model_validator(mode="after")
    def _totals_do_not_contradict_the_rows(self) -> DaysTenant:
        if self.totals is None:
            return self
        if self.totals.days is not None:
            _check_counts(self.totals.days, self.days)
        _check_window_totals(self.totals, self.days)
        return self


class DaysTransportSummary(BaseModel):
    """One transport's strategy-tenant sums; a null amount means unknown (⑲)."""

    model_config = ConfigDict(extra="ignore")

    transport: str | None = None
    source: str | None = None
    tenants: Count
    round_trips: Count
    wins: Count
    pnl_krw: StrictAmount
    commission_krw: StrictAmount
    tax_krw: StrictAmount
    pnl_after_costs_krw: StrictAmount
    cost_contracts: list[str | None]
    days: DaysCounts


class DaysStrategySummary(BaseModel):
    """The exporter's strategy-tenant summary; the page reads it, never recounts."""

    model_config = ConfigDict(extra="ignore")

    days: DaysCounts
    transports: list[DaysTransportSummary]


#: The amounts the exporter sums with ``_sum_cell``, which reports the sum as
#: unknown as soon as one member tenant's own total is unknown.
_SUMMED_AMOUNTS = ("pnl_krw", "commission_krw", "tax_krw", "pnl_after_costs_krw")


def _transport_source(bucket: list[DaysTenant]) -> str | None:
    """The source that line may publish — its members', when they all agree.

    The exporter's ``_bucket_source``, restated: a transport NAME cannot answer
    this, because the exporter masks the name before grouping and a masked name
    has no source at all. Reading the name instead of the members is what made
    this tier refuse every document of a window whose pin path happened to equal
    the transport name (Codex re-review, HIGH).
    """
    sources = {tenant.source for tenant in bucket}
    return sources.pop() if len(sources) == 1 else None


def _summed(bucket: list[DaysTenant], key: str) -> Decimal | None:
    """One cell of the members' totals, added the way the exporter's ``_sum_cell``
    adds it: exactly, and unknown as soon as one member's own value is unknown."""
    total = Decimal(0)
    for tenant in bucket:
        value = None if tenant.totals is None else getattr(tenant.totals, key)
        if value is None:
            return None
        total += Decimal(str(value))
    return total


def _amount_agrees(amount: int | float, expected: Decimal) -> bool:
    """Exact: both sides add the same ``Decimal`` values and convert once.

    The exporter sums its tenants' amounts as exact ``Decimal`` values and
    renders the result through one ``float`` conversion; this side repeats
    that on the same rows, so a figure that differs at all is another figure.
    """
    if isinstance(amount, int):
        return Decimal(amount) == expected
    return amount == float(expected)


def _check_amounts(
    line: DaysTransportSummary, bucket: list[DaysTenant], source: str | None
) -> None:
    """Every figure on the line, recomputed from the tenants it covers.

    Checking only that no member was unknown let a line keep its transport, its
    source and its tenant count while carrying another transport's money: the
    KIS mock line could report the SYNTHETIC tenant's loss and the synthetic
    line the mock account's gain (Codex re-review, HIGH).
    """
    for key in ("round_trips", "wins"):
        counted = _summed(bucket, key)
        if counted is not None and Decimal(getattr(line, key)) != counted:
            raise ValueError("a transport count differs from its tenants'")
    # SAFETY: 출처가 갈리거나 모르는 묶음의 금액은 더한 수가 아니라 «모름» 이다 — 섞인 수를 내면 운영자가 그것으로 구간의 계속/중단을 정한다
    unsummed = source is None and len(bucket) > 1
    for key in _SUMMED_AMOUNTS:
        amount = getattr(line, key)
        if unsummed:
            if amount is not None:
                raise ValueError(
                    "a transport total is a number where its source is unknown"
                )
            continue
        expected = _summed(bucket, key)
        if expected is None:
            # SAFETY: 구성원 하나가 «모름» 인데 줄이 숫자면 모르는 돈이 0 으로 합쳐진 것이다
            if amount is not None:
                raise ValueError(
                    "a transport total is a number where a tenant's is unknown"
                )
            continue
        if amount is None or not _amount_agrees(amount, expected):
            raise ValueError("a transport total is not its tenants' sum")


def _check_transports(summary: DaysStrategySummary, strategy: list[DaysTenant]) -> None:
    """One line per transport the strategy tenants actually have, and only one.

    Comparing the tenant TOTAL alone let a single line claim another
    transport's tenant as its own, which is how a SYNTHETIC tenant's PnL could
    be served as the KIS mock account's realized figure (Codex review, HIGH).
    """
    buckets: dict[str | None, list[DaysTenant]] = {}
    for tenant in strategy:
        buckets.setdefault(tenant.transport, []).append(tenant)
    lines: dict[str | None, DaysTransportSummary] = {}
    for line in summary.transports:
        if line.transport in lines:
            raise ValueError("a transport is summarized twice")
        lines[line.transport] = line
    if set(lines) != set(buckets):
        raise ValueError("the summarized transports are not the tenants' transports")
    for transport, line in lines.items():
        bucket = buckets[transport]
        if line.tenants != len(bucket):
            raise ValueError("transport tenants differ from the strategy tenants")
        source = _transport_source(bucket)
        if line.source != source:
            raise ValueError("a transport line names a source its tenants do not")
        if line.cost_contracts != [tenant.cost_contract for tenant in bucket]:
            raise ValueError("a transport line names cost contracts its tenants do not")
        _check_counts(line.days, [day for t in bucket for day in t.days or []])
        _check_amounts(line, bucket, source)


class TosDaysDocument(BaseModel):
    """Mirrors the exporter's document (the ``tos-days/1`` contract).

    Every leaf is nullable: the exporter's own sources report "no source ==
    null" and this DTO must not paper over that with a default that looks like
    a fact. Unknown extra keys are ignored rather than rejected, so an
    exporter-side field addition does not break this reader until the DTO is
    deliberately updated.
    """

    # Named `schema_` with the wire key as alias: a field literally named
    # `schema` shadows BaseModel's own (deprecated) attribute and pydantic
    # warns on every import. The alias keeps the wire shape `tos-days/1`.
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    schema_: str = Field(alias="schema")
    generated_at: str | None = None
    window: DaysWindow | None = None
    revision: DaysRevision | None = None
    #: The one sentence every PnL on the page must carry («수수료·세금·슬리피지
    #: 전»): the figure is gross, and the page may not drop the caveat.
    pnl_basis_note: str | None = None
    tenants: list[DaysTenant] | None = None
    cost_assumptions: DaysCostAssumptions | None = None
    strategy_summary: DaysStrategySummary | None = None

    @model_validator(mode="after")
    def _summary_does_not_contradict_the_tenants(self) -> TosDaysDocument:
        if self.strategy_summary is None:
            return self
        strategy = [t for t in self.tenants or [] if t.role == "strategy"]
        _check_counts(
            self.strategy_summary.days,
            [day for tenant in strategy for day in tenant.days or []],
        )
        _check_transports(self.strategy_summary, strategy)
        return self


class TosDaysResponse(BaseModel):
    """Response DTO for ``GET /api/tos/days``."""

    model_config = ConfigDict(extra="ignore")

    available: bool
    reason: str | None = None
    age_seconds: float | None = None
    #: True when this tier had to strip a path or account-shaped value. It means
    #: the EXPORTER regressed; the body is safe either way.
    redacted: bool = False
    document: TosDaysDocument | None = None
    # The document's filesystem path is deliberately NOT a response field, for
    # the same reason the projection's and the symbols document's are not: it
    # is a host/container deployment detail the page never renders, and
    # operators get it from the server log line in `_unavailable` instead.


def _age_seconds(generated_at: str | None) -> float | None:
    """Seconds since the EXPORTER wrote the document, by its own timestamp.

    Not the file's modification time: restoring a backup or copying the export
    gives the file a fresh mtime, and the banner then read «0초 전 내보냄» beside
    a ``generated_at`` from six days earlier (#1358). A stamp that is missing,
    unparsable or carries no timezone names no instant, so the age is unknown
    and the page says the generation time is unknown. A stamp in the future is
    unknown too (the host's clock has run ahead before), never a negative age.
    """
    if generated_at is None:
        return None
    try:
        stamp = datetime.fromisoformat(generated_at)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return None
    delta = (datetime.now(UTC) - stamp).total_seconds()
    return delta if delta >= 0 else None


def _unavailable(
    reason: str,
    path: Path,
    level: int = logging.WARNING,
) -> TosDaysResponse:
    """The one unavailable shape, logged at a level that matches the cause.

    ``days document absent`` is a **normal** state before the first export, so
    it logs at ``INFO`` (recorded in the call, silent in this deployment, where
    the root logger keeps level ``WARNING``). A real fault — unreadable file,
    invalid JSON, schema mismatch — logs at ``WARNING``, which reaches the
    container's stderr.
    """
    logger.log(level, "tos days document unavailable (%s): %s", reason, path)
    return TosDaysResponse(
        available=False,
        reason=reason,
        age_seconds=None,
        document=None,
    )


def _read_document(path: Path) -> TosDaysResponse:
    """Read and validate the document, or report why not.

    An unavailable read reports no age at all: the age this route publishes is
    the document's own ``generated_at``, and a document it could not parse has
    no timestamp it may stand behind.
    """
    try:
        with path.open(encoding="utf-8") as stream:
            payload = json.load(stream)
    except FileNotFoundError:
        return _unavailable("days document absent", path, level=logging.INFO)
    except (UnicodeError, json.JSONDecodeError) as exc:
        return _unavailable(f"invalid json: {type(exc).__name__}", path)
    except OSError as exc:
        # NOT a data-format problem: a 0700 directory or a uid mismatch on the
        # mount. It gets its own reason so the operator looks at permissions
        # rather than at the exporter's output.
        return _unavailable(f"cannot read days document: {type(exc).__name__}", path)

    if not isinstance(payload, dict):
        return _unavailable("invalid json: top-level value is not an object", path)

    schema = payload.get("schema")
    if not isinstance(schema, str) or schema != _SUPPORTED_SCHEMA:
        # The type, never the value — `schema` is read from the file.
        return _unavailable(
            f"unsupported schema (expected {_SUPPORTED_SCHEMA}, "
            f"got {type(schema).__name__})",
            path,
        )

    # Redact before validating — `boot_reason` and the unresolved `reason` are
    # free text the runtime wrote, and this tier does not trust the exporter to
    # have cleaned them (see `_redact`'s module docstring).
    payload, redacted = redact_payload(payload)
    if redacted:
        logger.warning(
            "tos days document carried a path or account-shaped value and was "
            "redacted by the reader; the exporter should have done this: %s",
            path,
        )

    try:
        document = TosDaysDocument.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - report as unknown, never 5xx
        # Exception type only. Pydantic's `str(exc)` embeds `input_value=...`,
        # i.e. the offending slice of a file this body would then echo to a
        # browser; the invalid-JSON branch above makes the same reduction.
        return _unavailable(f"schema mismatch: {type(exc).__name__}", path)

    return TosDaysResponse(
        available=True,
        reason=None,
        age_seconds=_age_seconds(document.generated_at),
        redacted=redacted,
        document=document,
    )


@router.get("/days", response_model=TosDaysResponse)
async def get_tos_days(response: Response) -> TosDaysResponse:
    """Return the exported multi-day trading journal, if any.

    Read-only: opens the document by path only, never imports
    ``tos``/``tos_runtime``, never calls a broker, and never writes. A missing
    document, an unreadable one, or a schema mismatch all report
    ``available=false`` with a ``reason`` rather than raising — this route
    never returns a 5xx for those cases.
    """
    response.headers["Cache-Control"] = "no-store"
    return _read_document(_document_path())
