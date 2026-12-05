"""설정에 기록된 계약별 왕복 비용 가정."""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import yaml


@dataclass(frozen=True)
class CostAssumptions:
    commission_rate: Decimal | None
    sell_tax_rate: Decimal | None
    slippage: Decimal | None
    sources: dict[str, str]
    sell_tax_applicable: bool = True


def _rate(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def load_cost_assumptions(config_path: Path, spec_key: str) -> CostAssumptions:
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    for block in ("stock_contract_spec", "futures_contract_spec"):
        specs = config.get(block) or {}
        if spec_key in specs:
            break
    else:
        raise ValueError(f"unknown contract spec: {spec_key}")

    assumptions = config.get("cost_assumptions") or {}
    stock = block == "stock_contract_spec"
    source = "config/execution.yaml::"
    return CostAssumptions(
        commission_rate=_rate(specs[spec_key].get("commission_rate")),
        sell_tax_rate=_rate(assumptions.get("stock_sell_tax_rate")) if stock else None,
        slippage=_rate(assumptions.get("hypothetical_slippage")),
        sources={
            "commission_rate": f"{source}{block}.{spec_key}.commission_rate",
            "sell_tax_rate": (
                f"{source}cost_assumptions.stock_sell_tax_rate"
                if stock
                else "해당 없음"
            ),
            "slippage": f"{source}cost_assumptions.hypothetical_slippage",
        },
        sell_tax_applicable=stock,
    )


def round_trip_costs(
    buy_amount: Decimal, sell_amount: Decimal, a: CostAssumptions
) -> dict[str, Decimal | None]:
    commission = None
    if a.commission_rate is not None:
        commission = (buy_amount + sell_amount) * a.commission_rate
    tax: Decimal | None = None
    if not a.sell_tax_applicable:
        tax = Decimal(0)
    elif a.sell_tax_rate is not None:
        tax = sell_amount * a.sell_tax_rate
    total = None if commission is None or tax is None else commission + tax
    return {"commission": commission, "tax": tax, "total": total}
