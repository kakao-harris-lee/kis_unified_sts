"""Builds the standing session approval source (:mod:`tos_runtime.authority.standing`) from"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from tos_runtime.authority.standing import StandingApprovalSource
from tos_runtime.brokercap import is_mock_order_class, is_synthetic_order_class

__all__ = ["build_standing_approval"]


def build_standing_approval(
    boot: Any,
    construction_stage: Any,
    *,
    trading_date_reader: Callable[[], str | None],
    custody_root: Path,
    environment_label: str,
    uid: int,
) -> StandingApprovalSource:
    """The standing source for this compose root, bound (and evidenced) at boot when the"""
    scope = boot.broker_scopes.active_scope
    instance = boot.instance_document
    # SAFETY: the SYNTHETIC arm is additionally gated on the tree's own opt-in key — without this conjunct the new predicate alone would switch standing approvals on for every synthetic tree at its next boot, with no tenant having asked for it
    synthetic_opted_in = boot.rcl.standing_approval_max_uses_per_action is not None
    source = StandingApprovalSource(
        custody_root,
        environment_label=environment_label,
        code_digest=boot.identity.code_digest or "",
        uid=uid,
        mock_class=lambda: is_mock_order_class(scope, instance),
        synthetic_class=lambda: synthetic_opted_in
        and is_synthetic_order_class(scope, instance),
        trading_date_reader=trading_date_reader,
        construction_reader=lambda: construction_stage.construction,
        rcl_log=boot.rcl.rcl_log,
        writer_epoch=boot.rcl.writer_epoch,
        evidence=boot.infra.evidence_store,
    )
    source.bind_at_boot()
    return source
