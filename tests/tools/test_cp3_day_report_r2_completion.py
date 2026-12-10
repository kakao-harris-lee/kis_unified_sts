"""R2.1 일지의 반복 출력, 출처별 합계, 비용 미설정 표시."""

import json
from pathlib import Path

import pytest
import test_cp3_day_report as leaves

from tools.tos_cp3 import day_report as dr

world = leaves.world


@pytest.mark.parametrize("configured", [True, False], ids=["priced", "no-config"])
def test_stop_day_payload_and_text_repeat(world, tmp_path: Path, configured: bool):
    config = tmp_path / "execution.yaml"
    if configured:
        leaves.write_execution_config(config)
    stop = leaves.write_stop_rules(tmp_path / "stop.yaml", leaves.STOP_RULE)
    leaves._two_stop_firings(world, {}, leaves._filled_send("s-3"))
    outputs = []
    for _ in range(2):
        doc, notes = leaves._build(
            world, execution_config=config, stop_rules_config=stop
        )
        tenant = leaves._tenant(doc, leaves.STRATEGY_TREE)
        day = leaves._day(tenant, "2026-12-04")
        assert [f["verdict"] for f in day["stop_execution"]["firings"]] == [
            "NOT_SENT",
            "OBSERVED",
        ]
        assert (day["pnl_after_costs_krw"] is not None) == configured
        text = dr.render_text(doc, notes=notes).encode()
        del doc["generated_at"]
        outputs.append((json.dumps(doc, ensure_ascii=False, indent=2).encode(), text))
    assert outputs[0] == outputs[1]


def test_each_strategy_source_has_its_own_totals(world, tmp_path: Path):
    scopes = world.trees / leaves.CANARY_TREE / dr.BROKER_SCOPES_FILE
    scopes.write_text(scopes.read_text().replace("MOCK_VTS", "SYNTHETIC"))
    world.roles.write_text(
        world.roles.read_text().replace('role: "canary"', 'role: "experiment-b"')
    )
    config = leaves.write_execution_config(tmp_path / "execution.yaml")
    doc = leaves._document(world, execution_config=config, end=leaves.WINDOW_FROM)
    strategies = [t for t in doc["tenants"] if t["role"] == "strategy"]
    assert len(strategies) == 2
    expected_amounts = {
        "real": (1500, 201.5, 203, 1095.5),
        "synthetic": (500, 200.5, 201, 98.5),
    }
    keys = ("pnl_krw", "commission_krw", "tax_krw", "pnl_after_costs_krw")
    assert {tenant["source"] for tenant in strategies} == expected_amounts.keys()
    for tenant in strategies:
        assert tenant["totals"] == {
            **dict(zip(keys, expected_amounts[tenant["source"]], strict=True)),
            "entries": 1,
            "exits": 1,
            "holding_at_close": 0,
            "unresolved_count": 0,
            "round_trips": 1,
            "wins": 1,
            "days_clean": 1,
            "days_total": 1,
            "days": {"clean": 1, "total": 1, "pending": 0},
        }
    assert set(doc) == {
        "schema",
        "generated_at",
        "revision",
        "window",
        "pnl_basis_note",
        "cost_assumptions",
        "strategy_summary",
        "tenants",
    }
    lines = [
        line
        for line in dr.render_text(doc).splitlines()
        if line.startswith("전략 합계")
    ]
    assert lines == [
        "전략 합계 (KIS_MOCK · real): 왕복 1 · 승 1 · 손익 1,500 · 깨끗한 날 1 / 1",
        "전략 합계 (SYNTHETIC · synthetic): 왕복 1 · 승 1 · 손익 500 · 깨끗한 날 1 / 1",
    ]


def test_cost_configuration_preserves_gross_days_totals_and_basis(
    world, tmp_path: Path
):
    config = tmp_path / "execution.yaml"
    unpriced = leaves._document(world, execution_config=config)
    leaves.write_execution_config(config)
    priced = leaves._document(world, execution_config=config)
    for doc in (unpriced, priced):
        assert doc["pnl_basis_note"] == "수수료·세금·슬리피지 전"
        tenant = leaves._tenant(doc, leaves.STRATEGY_TREE)
        assert [day["pnl_krw"] for day in tenant["days"]] == [1500, -1000, 0, 0, 0]
        assert tenant["totals"]["pnl_krw"] == 500


def test_unset_tax_propagates_to_risk_but_quiet_day_renders_zero(world, tmp_path: Path):
    doc = leaves._priced(world, tmp_path, sell_tax_rate=None)
    tenant = leaves._tenant(doc, leaves.STRATEGY_TREE)
    (generation,) = tenant["generations"]
    risk = generation["risk"]
    assert risk["days_counted"] == 4
    assert "날짜별 비용 후 손익" in risk["basis_note"]
    for key in ("mdd_krw", "worst_day_krw", "max_loss_streak_days"):
        assert risk[key] is None
    assert leaves._day(tenant, "2026-12-07")["pnl_after_costs_krw"] == 0
    text = dr.render_text(doc)
    section = text.split("[전략] " + leaves.STRATEGY_TREE, 1)[1].split("\n\n", 1)[0]
    rows = {
        line.split()[0]: line.split()
        for line in section.splitlines()
        if line.startswith("2026-")
    }
    assert rows["2026-12-07"][7] == "0"
    assert rows["2026-12-03"][7] == "—"
