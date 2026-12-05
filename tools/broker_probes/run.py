"""CLI entrypoint for the KIS broker-capability probes."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.broker_probes.common import (  # noqa: E402
    ProbeError,
    ProbeRun,
    SafetyViolation,
    add_common_args,
    resolve_out_dir,
)
from tools.broker_probes.registry import (  # noqa: E402
    PROBES,
    ProbeSpec,
    coverage_report,
    get,
)

_ARG_ADDERS = {
    "tools.broker_probes.probes_order": "add_order_args",
    "tools.broker_probes.probes_auth": "add_auth_args",
    "tools.broker_probes.probes_query": "add_query_args",
    "tools.broker_probes.probes_real": "add_real_args",
    "tools.broker_probes.probes_balance": "add_balance_args",
    "tools.broker_probes.probes_real_order": "add_real_order_args",
    "tools.broker_probes.probes_ca": "add_ca_args",
    "tools.broker_probes.probes_venue_limits": "add_venue_limits_args",
    "tools.broker_probes.probes_stock_cancel": "add_stock_cancel_args",
}


def _print_table() -> None:
    header = f"{'ID':<7} {'KIND':<16} {'ENV':<10} {'RISK':<7} {'ORDER':<6} {'CONFIRM':<8} TITLE"
    print(header)
    print("-" * len(header))
    for spec in PROBES.values():
        mark = "n/a" if not spec.supported else ("yes" if spec.emits_orders else "no")
        print(
            f"{spec.probe_id:<7} {spec.kind:<16} {spec.environment:<10} "
            f"{spec.risk:<7} {mark:<6} {'yes' if spec.requires_confirm else 'no':<8} {spec.title}"
        )
    print(
        "\nORDER=yes probes are 모의투자-only and refuse to run without --confirm.\n"
        "P-R5 is permanently refused (no real-account order path exists); every "
        "other REAL_PROD probe is\nread-only by construction (GET + allowlist)."
    )


def _report_refused_run(
    spec: ProbeSpec, args: argparse.Namespace, exc: ProbeError
) -> None:
    """Write the refusal onto the probe's own partial run, if it built one."""
    # SAFETY: 거부 전에 런을 만들지 않은 프로브의 산출물을 꾸며내면 선행조건 거부가 관측으로 보인다 — 일반 분기와 달리 여기서는 새 ProbeRun 을 만들지 않는다
    run = ProbeRun.salvage(spec.probe_id)
    if run is None:
        return
    run.error(f"{type(exc).__name__}: {exc}")
    # SAFETY: 런은 자격증명·인터록 검사 전에 만들어진다 — dry-run 거부에 «주문이 쉬고 있을 수 있다» 고 적으면 브로커에 닿지 않은 실행이 계좌 점검 사유로 읽힌다
    live = run.mode == "live"
    try:
        path = run.write(spec, resolve_out_dir(args))
    except Exception as write_exc:  # noqa: BLE001 - the refusal outranks the artifact
        print(
            f"  the refused run's record could NOT be written "
            f"({type(write_exc).__name__}: {write_exc})"
            + (
                " — this was a live run: if it had placed an order, that order "
                "may still be resting. Check the account by hand."
                if live
                else "."
            ),
            file=sys.stderr,
        )
        return
    print(
        f"  the refused run's record is at {path} — read its errors"
        + (
            ": this was a live run, and if it had placed an order, that order "
            "may still be resting."
            if live
            else "."
        ),
        file=sys.stderr,
    )


def main(argv: list[str] | None = None) -> int:
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("probe_id", nargs="?", default=None)
    pre.add_argument("--list", action="store_true")
    pre.add_argument("--coverage", action="store_true")
    known, _rest = pre.parse_known_args(argv)

    if known.list or (not known.probe_id and not known.coverage):
        _print_table()
        return 0
    if known.coverage:
        print(json.dumps(coverage_report(), indent=2, ensure_ascii=False))
        return 0

    try:
        spec = get(known.probe_id)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if not spec.supported:
        print(f"{spec.probe_id} is not a runnable script.\n\n  {spec.skip_reason}\n")
        return 0

    parser = argparse.ArgumentParser(
        prog=f"python -m tools.broker_probes.run {spec.probe_id}",
        description=f"{spec.title}\n\nsource: {spec.source}\nrisk: {spec.risk}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("probe_id", help=argparse.SUPPRESS)
    parser.add_argument("--list", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--coverage", action="store_true", help=argparse.SUPPRESS)
    add_common_args(parser)

    module_name, func_name = spec.entrypoint.split(":")
    module = importlib.import_module(module_name)
    adder = _ARG_ADDERS.get(module_name)
    if adder:
        getattr(module, adder)(parser)
    args = parser.parse_args(argv)

    print(f"\n=== {spec.probe_id} — {spec.title}")
    print(f"    source     : {spec.source}")
    print(
        f"    environment: {spec.environment}    risk: {spec.risk}    "
        f"emits_orders: {spec.emits_orders}"
    )
    if spec.bounds_keys:
        print(f"    feeds bounds: {', '.join(spec.bounds_keys)}")
    if spec.instance_fields:
        print(f"    INSTANCE    : {', '.join(spec.instance_fields)}")
    for item in spec.prerequisites:
        print(f"    prereq     : {item}")
    print()

    func = getattr(module, func_name)

    ProbeRun.reset_salvage()
    try:
        run = func(args)
    except SafetyViolation as exc:
        print(f"\nSAFETY VIOLATION — refused: {exc}", file=sys.stderr)
        _report_refused_run(spec, args, exc)
        return 3
    except ProbeError as exc:
        print(f"\nPRECONDITION NOT MET: {exc}", file=sys.stderr)
        _report_refused_run(spec, args, exc)
        return 4
    except Exception as exc:  # noqa: BLE001
        failed = ProbeRun.salvage(spec.probe_id) or ProbeRun(
            probe_id=spec.probe_id,
            title=spec.title,
            mode="live" if getattr(args, "confirm", False) else "dry-run",
            environment=spec.environment,
            args=vars(args),
        )
        failed.error(f"{type(exc).__name__}: {exc}")
        failed.write(spec, resolve_out_dir(args))
        print(f"\nPROBE FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 5

    run.write(spec, resolve_out_dir(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
