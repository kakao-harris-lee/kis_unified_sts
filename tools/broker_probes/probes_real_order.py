"""The P-R5 id, which only refuses."""

from __future__ import annotations

import argparse

from tools.broker_probes.common import ProbeRun, SafetyViolation


def probe_real_order(args: argparse.Namespace) -> ProbeRun:
    # SAFETY: keeps the P-R5 id from being wired back to a real-account futures order path
    raise SafetyViolation(
        "P-R5 stage 2 is permanently refused: it would submit a real futures order "
        "to the real account, which the non-negotiable rule in the root CLAUDE.md "
        "forbids (never fund the real futures account or emit real futures "
        "orders). No flag, config value or environment variable lifts this. For "
        "order-latency and page-size bounds use the mock probe P-5 and its derived "
        "ceiling."
    )
