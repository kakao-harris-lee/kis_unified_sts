"""``tos_runtime.compose._attempt_arm`` — the arm step 2 selected for the CURRENT attempt"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from tos.egressgw import OrderConstructionStage, ProposedConstructionEnvelope
from tos.venue import ActionClass

__all__ = [
    "CLOSE_EFFECT",
    "AttemptArm",
    "attempt_action_class",
    "attempt_position_effect",
    "attempt_reader",
    "attempt_side",
    "price_field_key_for",
]

CLOSE_EFFECT = "CLOSE"


@dataclass(frozen=True)
class AttemptArm:
    """One ``(action_class, direction)`` arm of the OCP's ``action_class_shape`` this"""

    action_class: ActionClass
    direction: str
    side: str
    position_effect: str
    envelope: ProposedConstructionEnvelope


def attempt_reader(
    stage: OrderConstructionStage,
) -> Callable[[], AttemptArm | None]:
    """A zero-argument read of ``stage``'s current arm (``None`` for a plain kernel stage)."""
    return lambda: getattr(stage, "attempt", None)


def attempt_side(stage: OrderConstructionStage, boot_side: str) -> str:
    """The current attempt's side; ``boot_side`` only when step 2 selected no arm — a plain"""
    arm = getattr(stage, "attempt", None)
    return boot_side if arm is None else arm.side


def attempt_action_class(
    stage: OrderConstructionStage, boot_action_class: ActionClass
) -> ActionClass:
    """The current attempt's action class — same ``None`` rule as :func:`attempt_side`."""
    arm = getattr(stage, "attempt", None)
    return boot_action_class if arm is None else arm.action_class


def attempt_position_effect(stage: OrderConstructionStage) -> str | None:
    """The current attempt's position effect, or ``None`` when step 2 selected no arm."""
    arm = getattr(stage, "attempt", None)
    return None if arm is None else arm.position_effect


def price_field_key_for(
    arm: AttemptArm | None, *, base_key: str | None, close_key: str | None
) -> str | None:
    """``close_key`` for an arm that CLOSES a position, else ``base_key``.

    The ONE rule the order price (step 2) and the shape price step 3 judges both
    read, so a tenant cannot be composed with the two on different field keys —
    nothing downstream compares them, so the judgement would pass on one price
    while the send carried the other
    (``docs/plans/2026-12-25-tos-exit-limit-adverse-ticks-design.md`` §3.3).
    """
    if arm is None or close_key is None:
        return base_key
    return close_key if arm.position_effect == CLOSE_EFFECT else base_key
