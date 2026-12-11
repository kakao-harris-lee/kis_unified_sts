from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from tools.tos_cp3.costs import load_cost_assumptions, round_trip_costs


@pytest.mark.parametrize("block", ["stock_contract_spec", "futures_contract_spec"])
def test_shipped_assumptions_use_the_contract_commission(block: str) -> None:
    path = Path(__file__).resolve().parents[2] / "config" / "execution.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    name, spec = next(iter(config[block].items()))
    a = load_cost_assumptions(path, name)
    rate = Decimal(str(spec["commission_rate"]))
    assert a.commission_rate == rate
    assert (
        a.sources["commission_rate"]
        == f"config/execution.yaml::{block}.{name}.commission_rate"
    )
    assert a.slippage is None
    amounts = round_trip_costs(Decimal("2"), Decimal("3"), a)
    commission = Decimal("5") * rate
    if block == "stock_contract_spec":
        # 운영자 결정 2026-12-02 — 거래세 0.05% + 농특세 0.15%. null 로 돌아가면
        # 비용 후 손익이 다시 전부 «미설정» 이 되므로 그 값을 여기에 못 박는다.
        assert a.sell_tax_rate == Decimal("0.0020")
        # 세금은 출하 설정의 율로 매도 금액에만 붙는다 — 코드가 율을 다시 적지 않는다.
        tax = Decimal("3") * Decimal(
            str(config["cost_assumptions"]["stock_sell_tax_rate"])
        )
        assert amounts == {
            "commission": commission,
            "tax": tax,
            "total": commission + tax,
        }
    else:
        assert a.sell_tax_rate is None
        assert a.sources["sell_tax_rate"] == "해당 없음"
        assert amounts == {
            "commission": commission,
            "tax": Decimal(0),
            "total": commission,
        }


def test_stock_tax_uses_only_sell_notional(tmp_path: Path) -> None:
    path = tmp_path / "execution.yaml"
    path.write_text(
        "stock_contract_spec:\n  sample:\n    commission_rate: 0.01\n"
        "cost_assumptions:\n  stock_sell_tax_rate: 0.02\n  hypothetical_slippage: 0\n",
        encoding="utf-8",
    )
    a = load_cost_assumptions(path, "sample")
    assert a.sources == {
        "commission_rate": "config/execution.yaml::stock_contract_spec.sample.commission_rate",
        "sell_tax_rate": "config/execution.yaml::cost_assumptions.stock_sell_tax_rate",
        "slippage": "config/execution.yaml::cost_assumptions.hypothetical_slippage",
    }
    assert a.slippage == Decimal(0)
    assert round_trip_costs(Decimal("2.5"), Decimal("3.25"), a) == {
        "commission": Decimal("0.0575"),
        "tax": Decimal("0.065"),
        "total": Decimal("0.1225"),
    }


def test_missing_assumptions_and_unknown_contract(tmp_path: Path) -> None:
    path = tmp_path / "execution.yaml"
    path.write_text("stock_contract_spec:\n  sample: {}\n", encoding="utf-8")
    a = load_cost_assumptions(path, "sample")
    assert a.slippage is None
    assert round_trip_costs(Decimal(2), Decimal(3), a) == dict.fromkeys(
        ("commission", "tax", "total")
    )
    with pytest.raises(ValueError, match="unknown contract spec"):
        load_cost_assumptions(path, "absent")
