"""Standing session approval — one operator artifact that approves a bounded set of step-4"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from tos.canonical import EV_L1_PROVISIONAL_VERSION, get_scheme
from tos.engine.records import StageRequest, StageVerdict
from tos.engine.vocabulary import StageOutcome
from tos.iap import ApprovalResult, IndependentApprovalDecision
from tos.ioc.vocabulary import ConformanceAxis
from tos.rcl import CapacityState, CommandType

from tos_runtime._named_tbd import reject_named_tbd
from tos_runtime.authority.iap import LoadedApproval, _consumption_command_id
from tos_runtime.custody.file_custody import verify_file_mode_and_owner
from tos_runtime.rcl.log import SqliteCommitLog

__all__ = [
    "STANDING_APPROVAL_RELPATH",
    "STANDING_APPROVAL_SCHEMA",
    "SYNTHETIC_ORDER_CLASS",
    "StandingAction",
    "StandingApproval",
    "StandingApprovalError",
    "StandingApprovalSource",
    "load_standing_approval",
    "standing_approval_digest",
]

STANDING_APPROVAL_RELPATH = Path("approvals") / "standing-session.yaml"
STANDING_APPROVAL_SCHEMA = "tos-standing-session-approval/1"

SYNTHETIC_ORDER_CLASS = "SYNTHETIC_ORDER"
_MOCK_ORDER_CLASS = "MOCK_ORDER"

_SLOT_PREFIX = "standing-approval"
_CONSUMPTION_PREFIX = "iap-consumption"

_EVIDENCE_BOUND = "APPROVAL_STANDING_BOUND"
_EVIDENCE_REFUSED = "APPROVAL_STANDING_REFUSED"
_EVIDENCE_CONSUMED = "APPROVAL_STANDING_CONSUMED"
_EVIDENCE_NOT_COVERED = "APPROVAL_STANDING_NOT_COVERED"

_TOP_KEYS = frozenset(
    {
        "schema",
        "environment_label",
        "code_digest",
        "trading_date",
        "strategy_id",
        "instrument",
        "max_quantity",
        "actions",
        "trading_approval_policy_id",
        "trading_approval_policy_generation",
        "trading_approval_policy_digest",
    }
)
_ACTION_KEYS = frozenset({"position_effect", "direction", "side", "max_uses"})

# SAFETY: the key is OPTIONAL and its only admitted value is the synthetic class — a required key would change every KIS MOCK artifact's bytes (and so its digest) on the day this landed, and a free-form value would let an operator write a class this runtime never checks
_OPTIONAL_TOP_KEYS = frozenset({"authorization_class"})

_SCHEME = get_scheme(EV_L1_PROVISIONAL_VERSION)
_OPEN_EFFECT = "OPEN"


class StandingApprovalError(RuntimeError):
    """The artifact is unreadable, fails custody, or is malformed — never an approval."""


@dataclass(frozen=True)
class StandingAction:
    """One declared action: the proposal's position effect and direction, the command's side,"""

    position_effect: str
    direction: str
    side: str
    max_uses: int

    @property
    def key(self) -> str:
        """The slot-id token for this action (``OPEN-LONG-<side>``)."""
        return f"{self.position_effect}-{self.direction}-{self.side}"


@dataclass(frozen=True)
class StandingApproval:
    """A parsed, digest-bound standing session approval."""

    digest: str
    environment_label: str
    code_digest: str
    trading_date: str
    strategy_id: str
    instrument: str
    max_quantity: int
    actions: tuple[StandingAction, ...]
    trading_approval_policy_id: str
    trading_approval_policy_generation: int
    trading_approval_policy_digest: str | None
    authorization_class: str | None


def standing_approval_digest(raw: Mapping[str, Any]) -> str:
    """The artifact's canonical digest (the kernel's registered scheme, never a new one)."""
    return _SCHEME.compute_digest(raw)


def _require_str(raw: Mapping[str, Any], key: str, path: Path) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise StandingApprovalError(f"{path}: {key!r} must be a non-empty string")
    reject_named_tbd(
        value, field=key, context=str(path), error_cls=StandingApprovalError
    )
    return value


def _require_positive_int(raw: Mapping[str, Any], key: str, path: Path) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise StandingApprovalError(f"{path}: {key!r} must be a positive integer")
    return value


def _parse_actions(raw: Any, path: Path) -> tuple[StandingAction, ...]:
    if not isinstance(raw, list) or not raw:
        raise StandingApprovalError(f"{path}: 'actions' must be a non-empty list")
    actions: list[StandingAction] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) != _ACTION_KEYS:
            raise StandingApprovalError(
                f"{path}: every action must carry exactly {sorted(_ACTION_KEYS)}"
            )
        actions.append(
            StandingAction(
                position_effect=_require_str(item, "position_effect", path),
                direction=_require_str(item, "direction", path),
                side=_require_str(item, "side", path),
                max_uses=_require_positive_int(item, "max_uses", path),
            )
        )
    keys = [a.key for a in actions]
    if len(set(keys)) != len(keys):
        raise StandingApprovalError(f"{path}: duplicate action {keys}")
    return tuple(actions)


def _parse_authorization_class(raw: Mapping[str, Any], path: Path) -> str | None:
    """``None`` for a MOCK artifact (the key is absent), else exactly the synthetic class."""
    if "authorization_class" not in raw:
        return None
    value = raw["authorization_class"]
    if value != SYNTHETIC_ORDER_CLASS:
        raise StandingApprovalError(
            f"{path}: 'authorization_class' must be {SYNTHETIC_ORDER_CLASS!r} when present "
            f"(got {value!r}) — it is the only non-MOCK order class a standing approval binds"
        )
    return SYNTHETIC_ORDER_CLASS


def parse_standing_approval(raw: Any, path: Path) -> StandingApproval:
    """Parse ``raw`` strictly: exact key set, no defaults, no unknown field."""
    if not isinstance(raw, dict) or set(raw) - _OPTIONAL_TOP_KEYS != _TOP_KEYS:
        got = sorted(raw) if isinstance(raw, dict) else type(raw).__name__
        raise StandingApprovalError(
            f"{path}: must be a mapping with exactly {sorted(_TOP_KEYS)} "
            f"(plus optionally {sorted(_OPTIONAL_TOP_KEYS)}) (got {got})"
        )
    if raw["schema"] != STANDING_APPROVAL_SCHEMA:
        raise StandingApprovalError(
            f"{path}: schema must be {STANDING_APPROVAL_SCHEMA!r}"
        )
    trading_date = _require_str(raw, "trading_date", path)
    if len(trading_date) != 8 or not trading_date.isdigit():
        raise StandingApprovalError(f"{path}: 'trading_date' must be YYYYMMDD")
    policy_digest = raw["trading_approval_policy_digest"]
    if policy_digest is not None and not isinstance(policy_digest, str):
        raise StandingApprovalError(
            f"{path}: 'trading_approval_policy_digest' must be a string or null"
        )
    reject_named_tbd(
        policy_digest,
        field="trading_approval_policy_digest",
        context=str(path),
        error_cls=StandingApprovalError,
    )
    return StandingApproval(
        digest=standing_approval_digest(raw),
        environment_label=_require_str(raw, "environment_label", path),
        code_digest=_require_str(raw, "code_digest", path),
        trading_date=trading_date,
        strategy_id=_require_str(raw, "strategy_id", path),
        instrument=_require_str(raw, "instrument", path),
        max_quantity=_require_positive_int(raw, "max_quantity", path),
        actions=_parse_actions(raw["actions"], path),
        trading_approval_policy_id=_require_str(
            raw, "trading_approval_policy_id", path
        ),
        trading_approval_policy_generation=_require_positive_int(
            raw, "trading_approval_policy_generation", path
        ),
        trading_approval_policy_digest=policy_digest,
        authorization_class=_parse_authorization_class(raw, path),
    )


def load_standing_approval(
    path: Path, *, expected_owner_uid: int, getuid: Callable[[], int] = os.getuid
) -> StandingApproval:
    """Custody gate (0600, owner) BEFORE parsing, then a strict parse."""
    try:
        verify_file_mode_and_owner(
            path, expected_owner_uid=expected_owner_uid, getuid=getuid
        )
    except Exception as exc:  # noqa: BLE001 - re-raised under this module's own type
        raise StandingApprovalError(
            f"{path}: failed the custody mode/owner gate: {exc}"
        ) from exc
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise StandingApprovalError(f"{path}: unreadable or not YAML: {exc}") from exc
    return parse_standing_approval(raw, path)


@dataclass(frozen=True)
class _Covered:
    """A proposal the artifact covers, with the slot it will consume."""

    action: StandingAction
    slot: int
    command_digest: str


@dataclass(frozen=True)
class _PendingUse:
    decision_id: str
    rcl_command_id: str
    proposal_digest: str
    action_key: str
    slot: int
    command_id: str
    command_digest: str


def _not_synthetic() -> bool:
    """The default for ``synthetic_class``: a caller that names no synthetic tree has none."""
    return False


def _document_class(approval: StandingApproval) -> str:
    """Which order class this artifact was derived for — an absent key means MOCK."""
    return approval.authorization_class or _MOCK_ORDER_CLASS


class StandingApprovalSource:
    """Resolves step-4 decisions from the standing artifact (module docstring)."""

    def __init__(
        self,
        custody_root: Path,
        *,
        environment_label: str,
        code_digest: str,
        uid: int,
        mock_class: Callable[[], bool],
        synthetic_class: Callable[[], bool] = _not_synthetic,
        trading_date_reader: Callable[[], str | None],
        construction_reader: Callable[[], Any],
        rcl_log: SqliteCommitLog,
        writer_epoch: int,
        evidence: Any,
        getuid: Callable[[], int] = os.getuid,
    ) -> None:
        """Wire the source over facts the composition root already owns."""
        self._path = custody_root / STANDING_APPROVAL_RELPATH
        self._environment_label = environment_label
        self._code_digest = code_digest
        self._uid = uid
        self._mock_class = mock_class
        self._synthetic_class = synthetic_class
        self._trading_date_reader = trading_date_reader
        self._construction_reader = construction_reader
        self._rcl_log = rcl_log
        self._writer_epoch = writer_epoch
        self._evidence = evidence
        self._getuid = getuid
        self._bound_digest: str | None = None
        self._refused_digests: set[str] = set()
        self._not_covered_reasons: set[str] = set()
        self._not_covered_reason: str | None = None
        self._pending: _PendingUse | None = None

    def begin_request(self) -> None:
        """Forget the previous request's not-covered reason before a new one is judged."""
        self._not_covered_reason = None

    @property
    def last_not_covered_reason(self) -> str | None:
        """Why THIS request was not covered, or ``None`` — read by the recording stage."""
        return self._not_covered_reason

    def order_class(self) -> str | None:
        """This tree's order class — the explicit MOCK-or-SYNTHETIC union, else ``None``."""
        mock = self._mock_class() is True
        synthetic = self._synthetic_class() is True
        # SAFETY: ambiguity grants nothing — a scope both predicates claim is not one of the two named classes, and «not real» was never the test
        if mock and synthetic:
            return None
        if mock:
            return _MOCK_ORDER_CLASS
        if synthetic:
            return SYNTHETIC_ORDER_CLASS
        return None

    def bind_at_boot(self) -> None:
        """Bind (and evidence) the artifact if it is already present at boot — never on a"""
        order_class = self.order_class()
        if order_class is not None and self._path.is_file():
            self._load_bound(order_class)

    def _load_bound(self, order_class: str) -> StandingApproval | None:
        """Load the artifact, binding its digest on first sight and refusing any other digest"""
        try:
            approval = load_standing_approval(
                self._path, expected_owner_uid=self._uid, getuid=self._getuid
            )
        except StandingApprovalError as exc:
            self._refuse("unloadable", str(exc))
            return None
        if approval.environment_label != self._environment_label:
            self._refuse("environment_label_mismatch", approval.digest)
            return None
        # SAFETY: a document derived for one order class must never be read by a tree of the other — without this the MOCK stock tenant's artifact (no `authorization_class`) would satisfy a SYNTHETIC futures tree whose strategy/instrument happened to match, and the operator act that wrote it approved neither tree
        if _document_class(approval) != order_class:
            self._refuse("authorization_class_not_for_this_tree", approval.digest)
            return None
        if self._bound_digest is None:
            self._bound_digest = approval.digest
            self._evidence.append(
                {
                    "path": str(self._path),
                    "artifact_digest": approval.digest,
                    "trading_date": approval.trading_date,
                    "strategy_id": approval.strategy_id,
                    "instrument": approval.instrument,
                    "max_quantity": approval.max_quantity,
                    "actions": [
                        {"action": a.key, "max_uses": a.max_uses}
                        for a in approval.actions
                    ],
                },
                kind=_EVIDENCE_BOUND,
                record_class=_EVIDENCE_BOUND,
            )
        elif approval.digest != self._bound_digest:
            self._refuse("digest_changed_since_bound", approval.digest)
            return None
        return approval

    def _refuse(self, reason: str, detail: str) -> None:
        key = f"{reason}:{detail}"
        if key in self._refused_digests:
            return
        self._refused_digests.add(key)
        self._evidence.append(
            {"path": str(self._path), "reason": reason, "detail": detail},
            kind=_EVIDENCE_REFUSED,
            record_class=_EVIDENCE_REFUSED,
        )

    def _not_covered(self, reason: str) -> None:
        # SAFETY: set before the once-per-reason evidence dedupe, or every repeat of a reason loses its per-request attribution and the halt text falls back to the unattributable generic one (2026-11-25: 315 stock OPENs)
        self._not_covered_reason = reason
        if reason in self._not_covered_reasons:
            return
        self._not_covered_reasons.add(reason)
        self._evidence.append(
            {"artifact_digest": self._bound_digest, "reason": reason},
            kind=_EVIDENCE_NOT_COVERED,
            record_class=_EVIDENCE_NOT_COVERED,
        )

    def provide(self, request: StageRequest) -> LoadedApproval | None:
        """The decision for ``request`` if the artifact covers it, else ``None``."""
        self._pending = None
        self.begin_request()
        order_class = self.order_class()
        if order_class is None:
            return None
        if not self._path.is_file():
            return None
        approval = self._load_bound(order_class)
        if approval is None:
            return None
        covered = self._covered(approval, request)
        if covered is None:
            return None
        try:
            return self._issue(approval, request, covered)
        except (
            Exception
        ) as exc:  # noqa: BLE001 - a decision that cannot be issued grants nothing
            self._not_covered(f"decision_issue_failed:{type(exc).__name__}")
            return None

    def _covered(
        self, approval: StandingApproval, request: StageRequest
    ) -> _Covered | None:
        reason, action, command_digest = _bounds_verdict(
            approval,
            request,
            self._construction_reader(),
            code_digest=self._code_digest,
            trading_date=self._trading_date_reader(),
        )
        if reason is not None or action is None or command_digest is None:
            self._not_covered(reason or "unbounded")
            return None
        slot = self.free_slot(approval.trading_date, action)
        if slot is None:
            self._not_covered(f"uses_exhausted:{action.key}")
            return None
        if action.position_effect == _OPEN_EFFECT and self._scope_held(request):
            self._not_covered("open_over_outstanding_reservation")
            return None
        return _Covered(action=action, slot=slot, command_digest=command_digest)

    def _scope_held(self, request: StageRequest) -> bool:
        """Step 8 will deny this OPEN (no pyramiding): spend no use on it. Unreadable = held."""
        key = request.instrument_key
        try:
            return any(
                scope.account == key.account
                and scope.instrument == key.instrument
                and state is not CapacityState.RELEASED
                for _reservation_id, state, _seq, scope in self._rcl_log.reservation_rows()
            )
        except (
            Exception
        ):  # noqa: BLE001 - an unreadable ledger grants no use (fail closed)
            return True

    def free_slot(self, trading_date: str, action: StandingAction) -> int | None:
        """The lowest uncommitted slot for ``action`` today, read from the committed log;"""
        prefix = f"{_CONSUMPTION_PREFIX}:{_SLOT_PREFIX}:{trading_date}:{action.key}:"
        try:
            view = self._rcl_log.read_linearizable(writer_epoch=self._writer_epoch)
        except (
            Exception
        ):  # noqa: BLE001 - an unreadable log grants no use (fail closed)
            return None
        used: set[int] = set()
        for entry in view.entries:
            if entry.command_id is None or not entry.command_id.startswith(prefix):
                continue
            if entry.kind is not CommandType.CONSUME_APPROVAL_DECISION:
                return None
            token = entry.command_id[len(prefix) :].split(":", 1)[0]
            if not token.isdigit():
                return None
            used.add(int(token))
        for slot in range(1, action.max_uses + 1):
            if slot not in used:
                return slot
        return None

    def _issue(
        self, approval: StandingApproval, request: StageRequest, covered: _Covered
    ) -> LoadedApproval:
        action, slot = covered.action, covered.slot
        construction = self._construction_reader()
        intent = construction.intent
        command = construction.command
        proposal_digest = request.proposal.canonical_digest
        decision = IndependentApprovalDecision.issue(
            scheme=_SCHEME,
            decision_id=f"{_SLOT_PREFIX}:{approval.digest}:{action.key}:{slot}",
            decision_generation=1,
            request_id=f"{_SLOT_PREFIX}:{approval.trading_date}:{action.key}:{slot}",
            request_digest=proposal_digest,
            trading_approval_policy_id=approval.trading_approval_policy_id,
            trading_approval_policy_generation=approval.trading_approval_policy_generation,
            trading_approval_policy_digest=approval.trading_approval_policy_digest,
            result=ApprovalResult.APPROVE,
            reason_codes=("STANDING_SESSION_APPROVAL",),
            approved_intent_envelope_id=intent.intent_id,
            approved_intent_envelope_digest=intent.canonical_digest,
            max_decision_age_ms=None,
            invalidation_generation=None,
            supersedes_decision_id=None,
        )
        assert isinstance(decision, IndependentApprovalDecision)
        self._pending = _PendingUse(
            decision_id=decision.decision_id or "",
            rcl_command_id=_consumption_command_id(decision),
            proposal_digest=proposal_digest or "",
            action_key=action.key,
            slot=slot,
            command_id=command.command_id or "",
            command_digest=covered.command_digest,
        )
        return LoadedApproval(
            decision=decision,
            issued_at_unix_ms=None,
            receipt_continuity=None,
            receipt_anchor=None,
            issuer_signed_age_ms=None,
            issuer_age_uncertainty_ms=None,
        )

    def record_verdict(self, verdict: StageVerdict) -> None:
        """Evidence one committed use (step 4 ADMIT on a standing decision)."""
        pending, self._pending = self._pending, None
        if pending is None or verdict.bound_identity != pending.decision_id:
            return
        if verdict.outcome is not StageOutcome.ADMIT:
            return
        self._evidence.append(
            {
                "artifact_digest": self._bound_digest,
                "proposal_digest": pending.proposal_digest,
                "rcl_command_id": pending.rcl_command_id,
                "action": pending.action_key,
                "slot": pending.slot,
                "command_id": pending.command_id,
                "command_digest": pending.command_digest,
                "consumption_outcome": verdict.native_verdict_value,
            },
            kind=_EVIDENCE_CONSUMED,
            record_class=_EVIDENCE_CONSUMED,
        )


def _axis(command: Any, axis: ConformanceAxis) -> str | None:
    value = command.axis_value(axis)
    return value if isinstance(value, str) else None


def _quantity_within(command: Any, max_quantity: int) -> bool:
    raw = _axis(command, ConformanceAxis.QUANTITY)
    if raw is None:
        return False
    try:
        quantity = Decimal(raw)
    except InvalidOperation:
        return False
    if (
        not quantity.is_finite()
        or quantity <= 0
        or quantity != quantity.to_integral_value()
    ):
        return False
    return quantity <= max_quantity


def _bounds_verdict(
    approval: StandingApproval,
    request: StageRequest,
    construction: Any,
    *,
    code_digest: str,
    trading_date: str | None,
) -> tuple[str | None, StandingAction | None, str | None]:
    """``(None, action, command_digest)`` when every bound holds, else ``(reason, None, None)``."""
    proposal = request.proposal
    if approval.code_digest != code_digest:
        return "code_digest_mismatch", None, None
    if trading_date is None or trading_date != approval.trading_date:
        return "trading_date_mismatch_or_session_closed", None, None
    command = None if construction is None else construction.command
    if command is None or construction.intent is None:
        return "no_step2_command", None, None
    if (
        not proposal.canonical_digest
        or command.proposal_digest != proposal.canonical_digest
    ):
        return "step2_command_not_for_this_proposal", None, None
    if not command.canonical_digest:
        return "command_digest_missing", None, None
    strategy_id = None if proposal.proposer is None else proposal.proposer.strategy_id
    if strategy_id != approval.strategy_id:
        return "strategy_mismatch", None, None
    if (
        proposal.instrument != approval.instrument
        or _axis(command, ConformanceAxis.INSTRUMENT) != approval.instrument
    ):
        return "instrument_mismatch", None, None
    side = _axis(command, ConformanceAxis.SIDE)
    action = next(
        (
            a
            for a in approval.actions
            if a.position_effect == proposal.position_effect
            and a.direction == proposal.direction
            and a.side == side
        ),
        None,
    )
    if action is None:
        return "action_not_declared", None, None
    if not _quantity_within(command, approval.max_quantity):
        return "quantity_exceeds_max", None, None
    return None, action, command.canonical_digest


def chain_decision_providers(
    primary: Callable[[StageRequest], LoadedApproval | None],
    standing: StandingApprovalSource,
) -> Callable[[StageRequest], LoadedApproval | None]:
    """Per-proposal file first (unchanged path); the standing artifact only when no"""

    def _provider(request: StageRequest) -> LoadedApproval | None:
        loaded = primary(request)
        if loaded is not None:
            return loaded
        return standing.provide(request)

    return _provider


class StandingRecordingStage:
    """Step 4 wrapped so a committed standing use is evidenced and a refusal is named."""

    def __init__(
        self,
        inner: Callable[[StageRequest], StageVerdict],
        standing: StandingApprovalSource,
    ) -> None:
        self._inner = inner
        self._standing = standing

    def __call__(self, request: StageRequest) -> StageVerdict:
        # SAFETY: reset before the stage runs, or a request that never reaches the standing source inherits the PREVIOUS request's refusal reason and names a cause that did not happen here
        self._standing.begin_request()
        verdict = self._inner(request)
        self._standing.record_verdict(verdict)
        reason = self._standing.last_not_covered_reason
        if (
            reason is None
            or verdict.outcome is not StageOutcome.UNKNOWN
            or verdict.bound_identity is not None
        ):
            return verdict
        prefix = "" if verdict.reason is None else f"{verdict.reason} · "
        return verdict.model_copy(update={"reason": f"{prefix}standing: {reason}"})
