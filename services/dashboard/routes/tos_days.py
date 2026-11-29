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
import time
from pathlib import Path

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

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
_DOCUMENT_NAME = "days.json"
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
    """The code revision the window ran on, and whether it stayed pinned."""

    model_config = ConfigDict(extra="ignore")

    sha: str | None = None
    pinned: bool | None = None


class DaysUnresolved(BaseModel):
    """One order attempt that never resolved — outside every PnL figure.

    ``reason`` is free text the runtime wrote, so it passes the reader-side
    redactor like every other string leaf.
    """

    model_config = ConfigDict(extra="ignore")

    side: str | None = None
    qty: int | None = None
    limit_price: int | None = None
    reason: str | None = None


class DaysPositionAbsent(BaseModel):
    """Bars whose position value could not be read, with the cause's code."""

    model_config = ConfigDict(extra="ignore")

    reason: str | None = None
    bars: int | None = None


class DaysDay(BaseModel):
    """One tenant's one trading day.

    Counts and the PnL are ``None`` — never ``0`` — on a day the tenant did not
    run: a zero would claim «it traded and came out even» where the truth is
    «there was no session». ``boot`` says which of the three shapes the day is
    (``ok`` / ``refused`` / ``not_run``), and ``boot_reason`` is the exporter's
    own sentence for a refusal, shown verbatim.
    """

    model_config = ConfigDict(extra="ignore")

    date: str | None = None
    boot: str | None = None
    boot_reason: str | None = None
    entries: int | None = None
    exits: int | None = None
    round_trips: int | None = None
    wins: int | None = None
    pnl_krw: int | None = None
    #: True when at least one leg of the figure fell back to the sealed order
    #: price, so the page can say the basis is not the broker's fill price.
    pnl_has_limit_price_fallback: bool | None = None
    exits_by_rule: dict[str, int] | None = None
    holding_at_close: int | None = None
    unresolved: list[DaysUnresolved] | None = None
    position_absent: list[DaysPositionAbsent] | None = None


class DaysTotals(BaseModel):
    """One tenant's sums over the window, as the exporter computed them.

    ``days_clean`` counts the days that booted ok, closed flat and left no
    unresolved attempt — the exporter's definition, restated on the page.
    """

    model_config = ConfigDict(extra="ignore")

    round_trips: int | None = None
    wins: int | None = None
    pnl_krw: int | None = None
    days_clean: int | None = None
    days_total: int | None = None


class DaysTenant(BaseModel):
    """One tenant's block.

    ``role`` separates the trading strategies from the canary and the
    signal-only tenants, which the page folds away and never sums. ``transport``
    separates the PnL figures the page may add up: two transports are two
    totals, never one.
    """

    model_config = ConfigDict(extra="ignore")

    tenant: str | None = None
    symbol: str | None = None
    label: str | None = None
    role: str | None = None
    transport: str | None = None
    days: list[DaysDay] | None = None
    totals: DaysTotals | None = None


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


def _unavailable(
    reason: str,
    path: Path,
    age_seconds: float | None = None,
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
        age_seconds=age_seconds,
        document=None,
    )


def _read_document(path: Path) -> TosDaysResponse:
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
        return _unavailable("days document absent", path, level=logging.INFO)
    except (UnicodeError, json.JSONDecodeError) as exc:
        return _unavailable(f"invalid json: {type(exc).__name__}", path, age_seconds)
    except OSError as exc:
        # NOT a data-format problem: a 0700 directory or a uid mismatch on the
        # mount. It gets its own reason so the operator looks at permissions
        # rather than at the exporter's output.
        return _unavailable(
            f"cannot read days document: {type(exc).__name__}", path, age_seconds
        )

    if not isinstance(payload, dict):
        return _unavailable(
            "invalid json: top-level value is not an object", path, age_seconds
        )

    schema = payload.get("schema")
    if not isinstance(schema, str) or schema != _SUPPORTED_SCHEMA:
        # The type, never the value — `schema` is read from the file.
        return _unavailable(
            f"unsupported schema (expected {_SUPPORTED_SCHEMA}, "
            f"got {type(schema).__name__})",
            path,
            age_seconds,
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
        return _unavailable(f"schema mismatch: {type(exc).__name__}", path, age_seconds)

    return TosDaysResponse(
        available=True,
        reason=None,
        age_seconds=age_seconds,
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
