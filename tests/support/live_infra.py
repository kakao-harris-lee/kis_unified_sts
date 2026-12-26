"""Gating for tests that talk to real external infrastructure."""

from __future__ import annotations

LIVE_INFRA_ENV = "KIS_RUN_LIVE_INFRA_TESTS"


def live_infra_enabled() -> bool:
    """Return whether tests may touch real infrastructure."""
    from shared.config import env_flag

    return env_flag(LIVE_INFRA_ENV)


def skip_reason() -> str:
    """Why a live-infra module is skipped when the opt-in is absent."""
    return (
        f"live-infra test skipped by default; set {LIVE_INFRA_ENV}=1 only on an "
        "isolated test host or after stopping paper trading (the suite would "
        "otherwise reach infrastructure the paper runtime is using)"
    )
