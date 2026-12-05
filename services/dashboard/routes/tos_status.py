"""Read-only reader for the exported one-page status board.

Plan ``docs/plans/2026-11-25-tos-operator-page-legibility-plan.md`` §4 ① «상태 띠»:
the strip at the top of ``/tos`` that answers "is this all right now?" — which
tenants ran, how many issues are open and at what level, how many clean trading
days have accumulated against the target, and whether the resident paper session
is alive.

This is a **read model**, not an authority source, and it is the exact sibling of
:mod:`services.dashboard.routes.tos_symbols`: it opens a JSON document written on
the host by ``tools/tos_cp3/export_status.py``, mirrors its fields into Pydantic
v2 DTOs, never writes anything, and **never imports ``tos`` or ``tos_runtime``**
— the file is opened purely as a path, which keeps this outside the reverse
import firewall (TOS-FW-R) and outside this virtualenv's dependency set.

The producer could not be called in-process even if the firewall allowed it, for
the four walls ``export_bars`` already records: this image does not carry
``tools/`` (``Dockerfile.dashboard`` copies ``shared/``, ``services/`` and
``cli/`` only), it does not mount the 0700 state directories the board reads, it
cannot import the kernel, and ``tos_runtime`` is not installed here. The boundary
is a file, deliberately.

**This route judges nothing.** Every level, issue sentence and count is the one
``sts tos status`` already produced on the host; re-deriving any of them here
would let the page and the CLI disagree about the same day.

**Unknown is reported as unknown.** A missing document, an unreadable one,
invalid JSON, and a schema or version mismatch all return ``200`` with
``available=false`` and a ``reason`` rather than a 4xx/5xx — disguising "no data
yet" as a server error would violate ADR-DEV-014 OBS-INV-003. The reason prefixes
are pinned by ``tests/fixtures/tos/status-reasons.json``, shared with the UI's
matcher.

**No ``reason`` ever carries a value read from the document.** Like
``tos_symbols`` and unlike ``tos_bars`` there is no caller-supplied path segment
at all — the document's name is fixed, so this route has no id to validate and
no traversal surface to close.

**What actually keeps host paths out of this body** — the page is open to the
internet behind Cloudflare Access, so this is the part to get right, and it is
*two* mechanisms, not a promise:

1. The DTOs declare no path-bearing key, so ``extra="ignore"`` drops
   ``state_dir``, the clean-streak calendar path, the release digests and the
   boot proof's revision line even if a document carries them.
2. That is **not enough on its own**, because several declared fields are free
   text: issue sentences, ``aborts``, the streak's ``error``. Runner ``die``
   messages interpolate absolute paths (``$TENANT_CUSTODY_ROOT``,
   ``$TENANT_LOG``) and leaf/calendar errors are ``f"{type}: {exc}"``. That is
   exactly how #1179's review found an ``ABORT: … /home/deploy/…`` line reaching
   this route. So every string leaf of the payload is run through
   :func:`services.dashboard.routes._redact.redact_payload` **before**
   validation, and the response says ``redacted=true`` when it had to change
   anything. The exporter redacts too; this tier does not take that on trust.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from services.dashboard.routes._redact import redact_payload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tos", tags=["tos"])

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_PROJECTION_PATH = "data/tos_runtime/operator_projection.json"

#: Mirrors ``tools/tos_cp3/export_status.py``'s own constants. The two sides meet
#: through the file, never through an import (the exporter is host-side and this
#: container does not hold ``tools/`` at all), so the names are restated here and
#: the version is checked on every read.
_STATUS_SUBDIR = "status"
_DOCUMENT_NAME = "board.json"
_SUPPORTED_SCHEMA_VERSION = 1


def _document_path() -> Path:
    """The document's path INSIDE this container.

    Derived from ``TOS_OPERATOR_PROJECTION_PATH`` — the same env var the
    projection, bars and symbols readers use — so the four read models cannot
    drift onto different mounts. Its host counterpart is
    ``TOS_OPERATOR_PROJECTION_DIR``; the compose file calls them a pair that
    must be set together.
    """
    raw = os.environ.get("TOS_OPERATOR_PROJECTION_PATH", _DEFAULT_PROJECTION_PATH)
    path = Path(raw)
    if not path.is_absolute():
        path = _REPO_ROOT / path
    return path.parent / _STATUS_SUBDIR / _DOCUMENT_NAME


class StatusIssue(BaseModel):
    """One thing the board wants an operator to look at.

    ``level`` is the board's own word — the document's ``levels`` block names
    both of them, so the page can label and sort without a literal of its own.
    """

    model_config = ConfigDict(extra="ignore")

    level: str | None = None
    #: Which session (or ``paper``, or ``streak/<label>``) raised it.
    where: str | None = None
    text: str | None = None


class StatusTenantIssue(BaseModel):
    """One issue raised by a single tenant session (no ``where`` — it is the row)."""

    model_config = ConfigDict(extra="ignore")

    level: str | None = None
    text: str | None = None


class StatusExitEvaluability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bars: int | None = None
    possible: int | None = None
    impossible: int | None = None
    impossible_by_reason: dict[str, int] | None = None
    unrecorded: int | None = None


class StatusRiskStageProof(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bars: int | None = None
    by_proof_status: dict[str, int] | None = None
    without_close_effect: int | None = None


class StatusBrokerFlatRelease(BaseModel):
    """Entry reservations the broker-flat poll released on the board's session day.

    The kernel admits only ``FINAL_QUANTITY_PROOF`` into ``RELEASED``, so the
    ledger row for one of these looks exactly like a fill-proven release; that
    this one was a recognized NON-TRADE change lives in the evidence row the
    board counted (decision record DR-0006 §4-2).

    ``refused`` is the count of attempts that ended **so far** refused by the
    ledger — the evidence row for a release is written BEFORE the transition, so
    a refused attempt released nothing and the entry limit may still be held. It
    is not an outcome: a later poll on the same day can retry and succeed, which
    is why the CLI labels the whole line "지금까지". What became of the
    reservation afterwards is not here — the board never opens the ledger.

    ``refused_by_reason`` is the ledger's own refusal sentence counted per
    distinct reason, and ``refused`` is the authoritative count: two reasons
    that differ only in a path this tier redacts would merge into one key, so
    the page must read the count from ``refused`` and never sum the map.
    """

    model_config = ConfigDict(extra="ignore")

    released: int | None = None
    refused: int | None = None
    refused_by_reason: dict[str, int] | None = None


class StatusTenant(BaseModel):
    """One CP-3 tenant session on the board's day."""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    label: str | None = None
    tree_id: str | None = None
    market: str | None = None
    direction: str | None = None
    instrument: str | None = None
    #: ``PRE-BOOT``/``RUNNING``/``ENDED``/``FAILED``/``ABORT``/``LOST``…
    status: str | None = None
    #: Only meaningful for today: the exporter does not look at ``/proc`` for a
    #: past date, and both flags are then ``False`` rather than "unknown".
    run_alive: bool | None = None
    producer_alive: bool | None = None
    boot_at: str | None = None
    end_at: str | None = None
    run_rc: int | None = None
    producer_rc: int | None = None
    ticks: int | None = None
    issues: list[StatusTenantIssue] | None = None
    exit_evaluability: StatusExitEvaluability | None = None
    risk_stage_proof: StatusRiskStageProof | None = None
    #: ``None`` on a day with neither a release nor a refusal — not a zero.
    broker_flat_release: StatusBrokerFlatRelease | None = None


class StatusAccountRiskReason(BaseModel):
    """One reason a verdict carries — the code, and what was measured against what.

    ``measured`` and ``limit`` are a KRW amount as a decimal STRING (so a round
    trip through a float cannot move the last won) or a plain count as an int,
    exactly as ``account_risk_records.verdict_document`` writes them. ``detail``
    is free text written on the host: a leaf path, an exception message, a
    trading date. This tier redacts every string before validating it.
    """

    model_config = ConfigDict(extra="ignore")

    code: str | None = None
    measured: str | int | None = None
    limit: str | int | None = None
    detail: str | None = None


class StatusAccountRiskNumbers(BaseModel):
    """The display figures of one verdict (design §4.2).

    Every amount is the maximum over the CLOSED-BAR PATH since the account's
    start day or its last MDD release, not a reading of "now": a drawdown that
    touched the limit at 10:00 and recovered by 10:05 keeps the account denied,
    which is the whole reason the figure is defined that way.
    """

    model_config = ConfigDict(extra="ignore")

    daily_loss_path_max_krw: str | None = None
    drawdown_path_max_krw: str | None = None
    peak_krw: str | None = None
    consecutive_losses: int | None = None
    #: Trading days the oldest open lot has been held, counting its entry day as
    #: 1. ``None`` is "no open lot", which is not a zero.
    oldest_open_lot_holding_days: int | None = None
    mdd_release_count: int | None = None
    #: How far a recomputed peak drifted from the one the release record wrote.
    #: Non-null means a late fill moved a past figure; the record still rules.
    peak_reseed_drift_krw: str | None = None
    acknowledged_past_days: list[str] | None = None


class StatusAccountRiskGap(BaseModel):
    """A stretch with a position but no bars — shown, but it does not deny."""

    model_config = ConfigDict(extra="ignore")

    trading_date: str | None = None
    detail: str | None = None


class StatusAccountRiskFault(BaseModel):
    """One operator-record line that could not be read. ``line`` 0 is the file."""

    model_config = ConfigDict(extra="ignore")

    line: int | None = None
    detail: str | None = None


class StatusAccountRiskRecords(BaseModel):
    """The operator records this verdict read, and the lines it could not.

    A fault is never skipped: each one puts the account in ``UNKNOWN`` through
    ``OPERATOR_RECORD_UNREADABLE``, because a release or an acknowledgement the
    verdict did not see would read as "inside the limit".
    """

    model_config = ConfigDict(extra="ignore")

    # The host writes the records file's path here, and neither this model nor
    # `StatusAccountRiskFault` declares it: the redactor already replaces it
    # with a placeholder, so it would reach the browser as «<경로>» and tell the
    # operator nothing, and `test_no_host_path_digest_or_commit_is_declared_on_
    # the_dtos` refuses a `path` field outright. The count and each fault's
    # detail are what the page shows.
    count: int | None = None
    faults: list[StatusAccountRiskFault] | None = None


class StatusAccountRiskVerdict(BaseModel):
    """One account's verdict — the host's ``tos-account-risk-verdict/1`` document.

    Mirrored key for key from ``sts tos account-risk verdict --json`` so the CLI,
    the export, this route and the page cannot disagree about one account's
    numbers (brief §5). This tier judges nothing.

    ``state`` is one of ``OPEN_ALLOWED`` / ``NEW_RISK_DENIED`` / ``UNKNOWN`` /
    ``NOT_CONFIGURED`` (design §4.1). Stage 1 is DISPLAY ONLY: nothing here is
    applied to a session, and ``exit_allowed`` is true in every state — this
    design adds no refusal to closing a position.

    ``evaluated_day``/``evaluated_at`` are the verdict's own moment, which is
    "now" when the board was built — NOT the board's ``date``. A board rendered
    for a past day still carries today's verdict, and these two fields are what
    say so.
    """

    # `populate_by_name` and the alias for the same reason `TosDaysDocument` has
    # them: a field literally named `schema` shadows BaseModel's own
    # (deprecated) attribute and pydantic warns on every import. The alias keeps
    # the wire shape `tos-account-risk-verdict/1`.
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    #: The host's schema string for one verdict document.
    schema_: str | None = Field(default=None, alias="schema")
    account_alias: str | None = None
    state: str | None = None
    evaluated_day: str | None = None
    evaluated_at: str | None = None
    day_closed: bool | None = None
    #: ``REALIZED`` (broker fills) or ``HYPOTHETICAL`` (a tenant that sends no
    #: order). The two are never added together.
    pnl_basis: str | None = None
    exit_allowed: bool | None = None
    limit_reasons: list[StatusAccountRiskReason] | None = None
    incompleteness_reasons: list[StatusAccountRiskReason] | None = None
    numbers: StatusAccountRiskNumbers | None = None
    measurement_gaps: list[StatusAccountRiskGap] | None = None
    records: StatusAccountRiskRecords | None = None


class StatusAccountRisk(BaseModel):
    """The board's account-risk block: one verdict per configured account.

    ``error`` is set when the config itself could not be read, and then
    ``accounts`` is EMPTY while every account is unknown — the aliases live in
    that same file, so a reader that could not open it cannot name them. The
    page must say "모든 계좌 판정 불가", never "계좌 없음" (design §4.1).

    ``unconfigured_tenants`` are tenants that ran on the board's day and that no
    configured account claims — «계좌 위험 미설정». Deleting an account entry is
    a deliberate switch-off and this is where it becomes visible.
    """

    model_config = ConfigDict(extra="ignore")

    error: str | None = None
    accounts: list[StatusAccountRiskVerdict] | None = None
    unconfigured_tenants: list[str] | None = None


class StatusStreak(BaseModel):
    """One tree's clean-trading-day count against ``TOS_PAPER_READY``'s target.

    Cumulative, not consecutive (relaxation 2026-11-11): a broken day costs that
    day only and never erases what came before, which is why ``broke_on`` and
    ``broke_reason`` stay beside the count instead of resetting it.
    """

    model_config = ConfigDict(extra="ignore")

    label: str | None = None
    days: int | None = None
    target_days: int | None = None
    window_days: int | None = None
    met: bool | None = None
    start: str | None = None
    window_start: str | None = None
    #: Why today cannot be judged yet (a running session), not a failure.
    pending: str | None = None
    broke_on: str | None = None
    broke_reason: str | None = None
    calendar_version: str | None = None
    #: Set when the count could not be taken at all — the page must then show
    #: "unknown", never a zero.
    error: str | None = None


class StatusPaperReport(BaseModel):
    """How the resident paper session ended. The worktree commit is NOT a field."""

    model_config = ConfigDict(extra="ignore")

    verdict: str | None = None
    exit_code: int | None = None
    stop_reason: str | None = None
    started_kst: str | None = None
    ended_kst: str | None = None
    events_consumed: int | None = None
    stale_withheld: int | None = None
    stale_ratio: float | None = None


class StatusPaper(BaseModel):
    """The resident paper session's liveness and outcome."""

    model_config = ConfigDict(extra="ignore")

    session: str | None = None
    #: False for a past date: the exporter did not look at ``/proc``, so the two
    #: ``*_alive`` flags below say nothing and the page must not draw them.
    live_check: bool | None = None
    runtime_alive: bool | None = None
    driver_alive: bool | None = None
    #: The boot proof's verdict alone. ``None`` is "no boot-proof line", which
    #: is not the same as ``False`` ("there was one and it was not OK").
    boot_ok: bool | None = None
    report: StatusPaperReport | None = None
    issues: list[StatusTenantIssue] | None = None


class StatusLevels(BaseModel):
    """The two level words the board uses, so the page needs no literal."""

    model_config = ConfigDict(extra="ignore")

    blocked: str | None = None
    check: str | None = None


class TosStatusDocument(BaseModel):
    """Mirrors the exporter's document (``tools/tos_cp3/export_status.py``).

    Every leaf is nullable: the board's own sources report "no source == null"
    and this DTO must not paper over that with a default that looks like a fact.
    Unknown extra keys are ignored rather than rejected, so an exporter-side
    field addition does not break this reader until the DTO is deliberately
    updated — and the exporter's stripped keys (host paths, digests, the repo
    commit) are not declared here *by design* (module docstring).
    """

    model_config = ConfigDict(extra="ignore")

    schema_version: int
    #: The KST day this board judges. The page compares it against its own
    #: today, so an export that stopped running yesterday is visible as such.
    date: str | None = None
    generated_kst: str | None = None
    tenants: list[StatusTenant] | None = None
    clean_streak: list[StatusStreak] | None = None
    paper: StatusPaper | None = None
    #: ``None`` when the export did not measure account risk at all — an older
    #: document, or a board built without the paths. That is NOT «계좌 위험
    #: 미설정», which is a configured-file fact about one tenant, so the page
    #: must word the two differently.
    account_risk: StatusAccountRisk | None = None
    issues: list[StatusIssue] | None = None
    #: Counted by the exporter from the same list, so the strip and the list can
    #: never disagree about how many blocks there are.
    blocked: int | None = None
    checks: int | None = None
    levels: StatusLevels | None = None


class TosStatusResponse(BaseModel):
    """Response DTO for ``GET /api/tos/status``."""

    model_config = ConfigDict(extra="ignore")

    available: bool
    reason: str | None = None
    age_seconds: float | None = None
    #: True when this tier had to strip a path or account-shaped value from the
    #: document. It means the EXPORTER regressed, so the page should say the
    #: document was altered rather than present a scrubbed broken export as
    #: normal. The body is safe either way.
    redacted: bool = False
    document: TosStatusDocument | None = None
    # The document's filesystem path is deliberately NOT a response field, for
    # the same reason the other three read models' are not: it is a
    # host/container deployment detail the page never renders, and operators get
    # it from the server log line in `_unavailable` instead.


def _unavailable(
    reason: str,
    path: Path,
    age_seconds: float | None = None,
    level: int = logging.WARNING,
) -> TosStatusResponse:
    """The one unavailable shape, logged at a level that matches the cause.

    ``status document absent`` is a **normal** state before the first export, so
    it logs at ``INFO``. A real fault — unreadable file, invalid JSON, schema or
    version mismatch — logs at ``WARNING``, which reaches the container's stderr.
    """
    logger.log(level, "tos status document unavailable (%s): %s", reason, path)
    return TosStatusResponse(
        available=False,
        reason=reason,
        age_seconds=age_seconds,
        document=None,
    )


def _read_document(path: Path) -> TosStatusResponse:
    """Read and validate the document, or report why not."""
    age_seconds: float | None = None
    try:
        # The exporter atomically replaces the file; read age and content from
        # the same open inode so a concurrent export cannot mix generations.
        with path.open(encoding="utf-8") as stream:
            mtime = os.fstat(stream.fileno()).st_mtime
            delta = time.time() - mtime
            age_seconds = delta if delta >= 0 else None
            payload = json.load(stream)
    except FileNotFoundError:
        return _unavailable("status document absent", path, level=logging.INFO)
    except (UnicodeError, json.JSONDecodeError) as exc:
        return _unavailable(f"invalid json: {type(exc).__name__}", path, age_seconds)
    except OSError as exc:
        # NOT a data-format problem: a 0700 directory or a uid mismatch on the
        # mount. It gets its own reason so the operator looks at permissions
        # rather than at the exporter's output.
        return _unavailable(
            f"cannot read status document: {type(exc).__name__}", path, age_seconds
        )

    if not isinstance(payload, dict):
        return _unavailable(
            "invalid json: top-level value is not an object", path, age_seconds
        )

    schema_version = payload.get("schema_version")
    # `type(...) is int` excludes `bool`: `True == 1`, so a JSON `true` would
    # otherwise pass this gate and render as a valid v1 document.
    if type(schema_version) is not int or schema_version != _SUPPORTED_SCHEMA_VERSION:
        # The type, never the value — `schema_version` is read from the file.
        return _unavailable(
            f"unsupported schema_version (expected {_SUPPORTED_SCHEMA_VERSION}, "
            f"got {type(schema_version).__name__})",
            path,
            age_seconds,
        )

    # Redact BEFORE validating, so nothing a hostile or regressed document
    # carries can reach the body — not even through a field this DTO ignores
    # but a future one declares. The exporter redacts too; this tier does not
    # take that on trust (module docstring of `_redact`).
    payload, redacted = redact_payload(payload)
    if redacted:
        logger.warning(
            "tos status document carried a path or account-shaped value and was "
            "redacted by the reader; the exporter should have done this: %s",
            path,
        )

    try:
        document = TosStatusDocument.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - report as unknown, never 5xx
        # Exception type only. Pydantic's `str(exc)` embeds `input_value=...`,
        # i.e. the offending slice of a file this body would then echo to a
        # browser; the invalid-JSON branch above makes the same reduction.
        return _unavailable(f"schema mismatch: {type(exc).__name__}", path, age_seconds)

    return TosStatusResponse(
        available=True,
        reason=None,
        age_seconds=age_seconds,
        redacted=redacted,
        document=document,
    )


@router.get("/status", response_model=TosStatusResponse)
async def get_tos_status(response: Response) -> TosStatusResponse:
    """Return the exported one-page status board, if any.

    Read-only: opens the document by path only, never imports
    ``tos``/``tos_runtime``, never calls a broker, and never writes. A missing
    document, an unreadable one, or a schema/version mismatch all report
    ``available=false`` with a ``reason`` rather than raising — this route never
    returns a 5xx for those cases.
    """
    response.headers["Cache-Control"] = "no-store"
    return _read_document(_document_path())
