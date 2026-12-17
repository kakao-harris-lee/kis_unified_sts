#!/usr/bin/env python3
"""Export one recorded session's per-bar inspection for the operator UI to read."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import (  # noqa: E402
    bars_explain,
    hypothetical_pnl,
    inspect_session,
    status_board,
)

__all__ = [
    "BARS_SCHEMA_VERSION",
    "BARS_SUBDIR",
    "CONTRACT_SPEC_CONFIG",
    "DECISION_ONLY_MARKETS",
    "DIR_MODE",
    "DOCUMENT_MODE",
    "POSITION_SOURCE_RECORDED",
    "POSITION_STATE_ABSENT",
    "POSITION_STATE_FLAT",
    "POSITION_STATE_HELD",
    "PROJECTION_DIR_ENV",
    "ExportRefusal",
    "attach_explanations",
    "attach_positions",
    "default_out_dir",
    "document_path",
    "export_bars",
    "main",
    "resolve_contract",
    "session_ended",
]

BARS_SUBDIR = "bars"

BARS_SCHEMA_VERSION = 1

PROJECTION_DIR_ENV = "TOS_OPERATOR_PROJECTION_DIR"

DIR_MODE = 0o700
DOCUMENT_MODE = 0o600

SESSION_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

POSITION_STATE_HELD = "held"
POSITION_STATE_FLAT = "flat"
POSITION_STATE_ABSENT = "absent"
POSITION_SOURCE_RECORDED = "recorded"

_POSITION_SIDE_FLAT = "FLAT"
_POSITION_SIDES_HELD = frozenset({"LONG", "SHORT"})

_POSITION_STR_KEYS: tuple[str, ...] = ("side", "entry_price_basis")
_POSITION_INT_KEYS: tuple[str, ...] = (
    "held_qty",
    "entry_price",
    "unrealized_bp",
    "bars_held",
)

_POSITION_BOUND_KEYS: tuple[str, ...] = ("stop_loss_bp", "take_profit_bp")

RUN_RC_FILE_NAME = "session.log.run-rc"

# SAFETY: only these markets get a hypothetical PnL — on a tenant that really trades, a second "PnL" beside the realized one is an invitation to read the wrong number
DECISION_ONLY_MARKETS = frozenset({"futures"})

CONTRACT_SPEC_CONFIG = REPO_ROOT / "config" / "execution.yaml"

CONSTRUCTION_FILE_NAME = "construction.yaml"
PRICE_FIELD_CONFIG_KEY = "price_field_key"

_CONTRACT_REFUSALS = (
    bars_explain.ExplainRefusal,
    OSError,
    UnicodeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    yaml.YAMLError,
)


class ExportRefusal(Exception):
    """An export refusal — a bad destination, or an inspection that refused."""


def default_out_dir() -> Path:
    """The projection directory from the environment."""
    raw = os.environ.get(PROJECTION_DIR_ENV, "").strip()
    if not raw:
        raise ExportRefusal(
            f"{PROJECTION_DIR_ENV} is not set — it names the HOST directory the "
            "dashboard has bind-mounted read-only, and a document written "
            "anywhere else would look exactly like no document at all on the "
            "page. Pass --out-dir to override deliberately."
        )
    return Path(os.path.expandvars(os.path.expanduser(raw)))


def document_path(out_dir: Path, session_name: str) -> Path:
    """Where ``session_name``'s document belongs under ``out_dir``."""
    return out_dir / BARS_SUBDIR / f"{session_name}.json"


def _session_dir(session: str, *, state_dir: str | None) -> Path | None:
    """Where this session's runner records live, or None when unresolvable."""
    try:
        config = status_board.load_config(status_board.DEFAULT_CONFIG_PATH)
        root = (
            status_board.expand_path(state_dir)
            if state_dir is not None
            else config.state_dir
        )
        return inspect_session.resolve_session(
            session,
            state_dir=root,
            sessions_subdir=config.tenant_sessions_subdir,
            with_evidence=False,
        ).session_dir
    except (inspect_session.InspectRefusal, ValueError, OSError):
        return None


def _inspect_document(
    session: str,
    *,
    state_dir: str | None,
    data_dir: str | None,
    runner: inspect_session.Runner | None = None,
) -> tuple[str, dict[str, object], Path | None]:
    """``(session name, the inspection document, the session directory)``."""
    extra = {} if runner is None else {"runner": runner}
    outcome = inspect_session.run(
        session=session,
        state_dir=state_dir,
        data_dir=data_dir,
        as_json=True,
        **extra,  # type: ignore[arg-type]
    )
    if outcome.exit_code != 0:
        raise ExportRefusal(
            f"inspection of {session!r} refused (exit {outcome.exit_code}): "
            f"{outcome.stderr.strip() or '(no message)'}"
        )
    try:
        document = json.loads(outcome.stdout)
    except json.JSONDecodeError as exc:
        raise ExportRefusal(
            f"inspection of {session!r} emitted invalid JSON: {exc}"
        ) from exc
    if not isinstance(document, dict):
        raise ExportRefusal(
            f"inspection of {session!r} emitted a {type(document).__name__}, "
            "not a JSON object"
        )
    name = document.get("session")
    if not isinstance(name, str) or not name:
        raise ExportRefusal(
            f"inspection of {session!r} names no session, so the document has "
            "no filename the page could ask for"
        )
    if not SESSION_NAME_PATTERN.match(name):
        raise ExportRefusal(
            f"inspection of {session!r} names session {name!r}, which is outside "
            f"{SESSION_NAME_PATTERN.pattern} — that name is both this document's "
            "filename and the path segment GET /api/tos/sessions/{id}/bars is "
            "asked for, so a document written under it could never be served"
        )
    return name, document, _session_dir(session, state_dir=state_dir)


def _narrow_directory(directory: Path) -> None:
    """Ensure ``directory`` exists and carries no bit outside :data:`DIR_MODE`."""
    directory.mkdir(parents=True, exist_ok=True)
    if stat.S_IMODE(directory.stat().st_mode) & ~DIR_MODE:
        os.chmod(directory, DIR_MODE)


def _write_atomically(path: Path, payload: str) -> None:
    """Write ``payload`` to ``path`` through a temp file in the same directory."""
    _narrow_directory(path.parent.parent)
    _narrow_directory(path.parent)
    handle, temp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_path, DOCUMENT_MODE)
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def resolve_contract(
    instrument: str,
    *,
    price_field: str,
    price_scale: int,
    config_path: Path | None = None,
) -> hypothetical_pnl.Contract:
    """The contract facts for ``instrument``, all read from config."""
    from shared.instruments.contract_spec import (
        ContractSpecRegistry,
        resolve_contract_spec,
    )

    registry = ContractSpecRegistry.from_yaml(
        str(CONTRACT_SPEC_CONFIG if config_path is None else config_path)
    )
    spec = resolve_contract_spec(instrument, registry)
    return hypothetical_pnl.Contract(
        name=spec.name,
        multiplier_krw_per_point=spec.multiplier_krw_per_point,
        price_field=price_field,
        price_scale=price_scale,
    )


def _price_field(render_dir: Path, fields_doc: dict[str, Any]) -> tuple[str, int]:
    """``(close field's published name, its scale)`` for this tenant."""
    try:
        raw = yaml.safe_load((render_dir / CONSTRUCTION_FILE_NAME).read_text("utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        # SAFETY: raised as a refusal, not let out — `attach_explanations` must never fail the export over a block the page can do without, and a bare YAMLError is not in the exception set it catches
        raise bars_explain.ExplainRefusal(
            f"{CONSTRUCTION_FILE_NAME}: {type(exc).__name__}"
        ) from exc
    if not isinstance(raw, dict) or not isinstance(
        raw.get(PRICE_FIELD_CONFIG_KEY), str
    ):
        raise bars_explain.ExplainRefusal(
            f"{CONSTRUCTION_FILE_NAME}: '{PRICE_FIELD_CONFIG_KEY}' 가 없다"
        )
    field = str(raw[PRICE_FIELD_CONFIG_KEY])
    for entry in fields_doc.get("publish") or []:
        if not isinstance(entry, dict) or entry.get("as") != field:
            continue
        scale = entry.get("scale")
        # SAFETY: 배수를 모를 때 1 로 떨어지면 가격이 100배가 되고 가상 손익도 100배가 된다 — 틀려 보이지 않고 아주 좋은 날처럼 보인다
        if scale is None:
            return field, 1
        mult = scale.get("mult") if isinstance(scale, dict) else None
        if isinstance(mult, bool) or not isinstance(mult, int) or mult <= 0:
            raise bars_explain.ExplainRefusal(
                f"{field}: publish 배수가 양의 정수가 아니다"
            )
        return field, mult
    raise bars_explain.ExplainRefusal(f"{field}: publish 블록에 없다 — 배수를 모른다")


def _held_or_flat(values: Mapping[str, Any]) -> dict[str, Any] | None:
    """The engine's own position mapping as ``held``/``flat``, or None if unreadable."""
    side = values.get("side")
    if side == _POSITION_SIDE_FLAT:
        return {"state": POSITION_STATE_FLAT}
    if side not in _POSITION_SIDES_HELD:
        return None
    position: dict[str, Any] = {"state": POSITION_STATE_HELD}
    for key in _POSITION_STR_KEYS:
        text = values.get(key)
        if isinstance(text, str) and text:
            position[key] = text
    for key in _POSITION_INT_KEYS:
        number = values.get(key)
        if isinstance(number, int) and not isinstance(number, bool):
            position[key] = number
    return position


def _bar_position(bar: Mapping[str, Any]) -> dict[str, Any] | None:
    """One bar's PROVEN position in the page's shape, or None to carry no key."""
    # SAFETY: only the inspection's `recorded` source is exported — a simulated position carries no key at all, because the page reads this key as proven and would draw a stop-loss distance for a fill that never happened
    if bar.get("position_source") != POSITION_SOURCE_RECORDED:
        return None
    values = bar.get("position")
    if isinstance(values, dict):
        return _held_or_flat(values)
    reason = bar.get("position_absent_reason")
    if isinstance(reason, str) and reason:
        return {"state": POSITION_STATE_ABSENT, "reason": reason}
    # SAFETY: a bar whose position this export could not read at all (unjoined evidence, a stored context the inspection rejected) carries NO key — the page's `absent` branch asserts «이 동안 손절·목표 규칙은 발화하지 않습니다», which is false about an engine that may well have been holding
    return None


def attach_positions(document: dict[str, Any]) -> dict[str, Any]:
    """Normalize each bar's recorded position, and lift the declared stop/target."""
    for bar in document.get("bars") or []:
        if not isinstance(bar, dict):
            continue
        position = _bar_position(bar)
        # SAFETY: the key is REMOVED when nothing proven can be said — the raw inspection mapping carries no `state`, and a bar that kept it would be the page's «latest word on the position» while saying nothing the page can read
        bar.pop("position", None)
        if position is not None:
            bar["position"] = position
    bindings = document.get("bindings")
    values = bindings.get("values") if isinstance(bindings, dict) else None
    if isinstance(bindings, dict) and isinstance(values, dict):
        for key in _POSITION_BOUND_KEYS:
            bound = values.get(key)
            if isinstance(bound, int) and not isinstance(bound, bool):
                bindings[key] = bound
    return document


def _price_field_or_refusal(
    content: bars_explain.TenantContent,
) -> tuple[str | None, int | None, str | None]:
    """``(the close field's published name, its scale, the refusal)`` for this tenant."""
    try:
        field, scale = _price_field(content.render_dir, content.fields_doc)
    except _CONTRACT_REFUSALS as exc:
        return None, None, type(exc).__name__
    return field, scale, None


def attach_explanations(
    document: dict[str, Any],
    session: str,
    *,
    state_dir: str | None = None,
    session_ended: bool = True,
) -> dict[str, Any]:
    """Add ``explain`` and, for a decision-only tenant, ``hypothetical_pnl``."""
    try:
        content = bars_explain.read_tenant_content(session, state_dir=state_dir)
        document["explain"] = bars_explain.build_explain(
            content.strategy,
            content.fields_doc,
            probe_rule_ids=bars_explain.load_probe_rule_ids(),
        )
    except bars_explain.ExplainRefusal as exc:
        document["explain"] = None
        document["explain_error"] = str(exc)
        return document

    document["market"] = content.market
    document["decision_only"] = content.market in DECISION_ONLY_MARKETS
    price_field, price_scale, price_refusal = _price_field_or_refusal(content)
    if price_scale is not None:
        document["price_scale"] = price_scale
    if not document["decision_only"]:
        return document

    instrument = document.get("instrument")
    if not isinstance(instrument, str) or content.direction not in (
        hypothetical_pnl.LONG,
        hypothetical_pnl.SHORT,
    ):
        document["hypothetical_pnl"] = None
        document["hypothetical_pnl_error"] = "방향 또는 월물을 읽지 못했다"
        return document

    if price_field is None or price_scale is None:
        document["hypothetical_pnl"] = None
        document["hypothetical_pnl_error"] = price_refusal
        return document
    try:
        contract = resolve_contract(
            instrument, price_field=price_field, price_scale=price_scale
        )
    except _CONTRACT_REFUSALS as exc:
        document["hypothetical_pnl"] = None
        document["hypothetical_pnl_error"] = type(exc).__name__
        return document

    document["hypothetical_pnl"] = hypothetical_pnl.build_hypothetical_pnl(
        document.get("bars") or [],
        direction=content.direction,
        contract=contract,
        instrument=instrument,
        probe_rule_ids=frozenset(
            rule["rule_id"]
            for rule in document["explain"]["rules"]
            if rule.get("probe") and rule.get("rule_id")
        ),
        session_ended=session_ended,
    )
    return document


def session_ended(session_dir: Path | None) -> bool:
    """Whether the runner recorded an exit for this session."""
    # SAFETY: unknown is NOT ended — a session dir this cannot read leaves an open position marked rather than closed at a bar that is not the day's last
    if session_dir is None:
        return False
    try:
        return (session_dir / RUN_RC_FILE_NAME).is_file()
    except OSError:
        return False


def _existing_is_final(path: Path) -> bool:
    """Whether a document already at ``path`` says it is the session's last."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
    return isinstance(payload, dict) and payload.get("final") is True


def export_bars(
    session: str,
    *,
    out_dir: Path | None = None,
    state_dir: str | None = None,
    data_dir: str | None = None,
    runner: inspect_session.Runner | None = None,
) -> Path:
    """Export ``session``'s inspection document and return where it landed."""
    destination_root = default_out_dir() if out_dir is None else out_dir
    name, document, session_dir = _inspect_document(
        session, state_dir=state_dir, data_dir=data_dir, runner=runner
    )
    document["schema_version"] = BARS_SCHEMA_VERSION
    ended = session_ended(session_dir)
    document["final"] = ended
    attach_positions(document)
    attach_explanations(document, session, state_dir=state_dir, session_ended=ended)
    path = document_path(destination_root, name)
    # SAFETY: a late intraday tick must never replace the session-end document with a mid-session one — the operator would read a half day as the whole day
    if not ended and _existing_is_final(path):
        raise ExportRefusal(
            f"{path}: refusing to replace a final document with a mid-session one "
            "— that session already recorded its exit"
        )
    try:
        _write_atomically(
            path, json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n"
        )
    except OSError as exc:
        raise ExportRefusal(f"{path}: cannot write the bars document: {exc}") from exc
    return path


def _parser() -> argparse.ArgumentParser:
    """The standalone CLI (``sts tos export-bars`` is a thin wrapper on :func:`export_bars`)."""
    parser = argparse.ArgumentParser(
        prog="tools.tos_cp3.export_bars",
        description=(
            "Export one recorded CP-3 session's per-bar inspection as JSON into "
            "the directory the dashboard has bind-mounted read-only."
        ),
    )
    parser.add_argument("session", help="session directory name, or a path to one")
    parser.add_argument(
        "--out-dir",
        default=None,
        help=f"destination root (default: ${PROJECTION_DIR_ENV})",
    )
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--data-dir", default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Export one session. ``0`` on success, ``2`` on any refusal."""
    args = _parser().parse_args(argv)
    try:
        path = export_bars(
            args.session,
            out_dir=None if args.out_dir is None else Path(args.out_dir),
            state_dir=args.state_dir,
            data_dir=args.data_dir,
        )
    except ExportRefusal as exc:
        print(f"export-bars refused: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
