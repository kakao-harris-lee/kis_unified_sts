"""출하 주식 트리의 합성 갭 하락·연속 하락에서 체결과 재진입을 고정한다."""

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from tools.tos_cp3 import replay as rp


def _position_trees() -> list[Path]:
    trees = []
    for path in sorted(rp.TENANT_ROOT.glob("*/marketfeed.yaml")):
        feed = yaml.safe_load(path.read_text(encoding="utf-8"))
        if (
            feed["instrument_class"] == "krx-stock"
            and feed.get("position_context", {}).get("enabled") is True
        ):
            trees.append(path.parent)
    assert len(trees) == 2
    return trees


@pytest.fixture(params=_position_trees(), ids=lambda tree: tree.name)
def tree(request) -> Path:
    return request.param


def _scenario(tree, scenario, tmp_path, capsys):
    symbol = rp.default_symbol(rp.tenant_facts(tree))
    if symbol == "000660":
        prefix = [200 - minute for minute in range(22)] + [180]
    else:
        assert symbol == "005380"
        prefix = [200 - minute for minute in range(16)]

    entry = prefix[-1]
    if scenario == "gap":
        closes = prefix + [entry - 20] * 8
    else:
        closes = prefix + [entry - step for step in range(1, 16)]

    path = tmp_path / f"synthetic-{scenario}.csv"
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(rp.BARS_CSV_COLUMNS)
        for day, session in (
            (7, [200 + minute % 2 for minute in range(160)]),
            (8, closes),
        ):
            for minute, close in enumerate(session):
                opening = close
                if day == 8 and minute >= len(prefix) and scenario == "decline":
                    opening = session[minute - 1]
                timestamp = datetime(2030, 1, day, 9) + timedelta(minutes=minute)
                writer.writerow(
                    (timestamp, opening, max(opening, close) + 1, close, close, 1)
                )

    args = [
        "--tree",
        tree.name,
        "--bars-csv",
        str(path),
        "--min-bars-per-day",
        "0",
        "--json",
    ]
    assert rp.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["bars_source"] == f"csv {path.name}"
    assert result["bars_source"] != "parquet (host market data)"
    assert result["bars_counted"] == len(closes)
    return result


def _stop_bp(tree: Path) -> int:
    strategies = yaml.safe_load((tree / "strategy_bindings.yaml").read_text("utf-8"))
    (strategy,) = strategies["strategies"].values()
    return strategy["bindings"]["stop_loss_bp"]


def test_gap_closes_once_at_the_gap_bar_price(tree, tmp_path, capsys):
    result = _scenario(tree, "gap", tmp_path, capsys)
    entry_minute, exit_rule, actions, live_gap = {
        "000660": (
            22,
            "R5-EXIT-STOP-LOSS",
            [(22, "R1-ENTRY-LONG")],
            {"exit_first_visible_bar": 1, "reentry_next_bar": 0},
        ),
        "005380": (
            15,
            "R4-EXIT-STOP-LOSS",
            [(15, "R1-ENTRY-LONG-RSI-WR"), (17, "R1-ENTRY-LONG-RSI-WR")],
            {"exit_first_visible_bar": 1, "reentry_next_bar": 1},
        ),
    }[result["symbol"]]
    bars = result["inspection"]["bars"]
    gap = bars[entry_minute + 1]
    assert bars[entry_minute]["decision_kind"] == "ACTION"
    assert gap["position"]["side"] == "LONG"
    assert [bar for bar in bars if bar["decision_kind"] == "FLAT"] == [gap]
    assert bars[entry_minute + 2]["position"]["side"] == "FLAT"
    assert [
        (minute, bar["decision_rule_id"])
        for minute, bar in enumerate(bars)
        if bar["decision_kind"] == "ACTION"
    ] == actions
    assert result["position"]["live_gap"] == live_gap

    (trip,) = result["position"]["round_trips"]
    assert gap["decision_rule_id"] == trip["exit_rule_id"] == exit_rule
    assert gap["time_kst"] == trip["exit_time_kst"]
    price_key = yaml.safe_load((tree / "construction.yaml").read_text("utf-8"))[
        "price_field_key"
    ]
    assert trip["exit_price"] == gap["fields"][price_key]
    assert trip["entry_price"] == bars[entry_minute]["fields"][price_key]
    move = trip["exit_price"] - trip["entry_price"]
    assert move * 10_000 < trip["entry_price"] * _stop_bp(tree)


def test_continued_decline_pins_each_exit_reentry_and_live_gap(tree, tmp_path, capsys):
    result = _scenario(tree, "decline", tmp_path, capsys)
    if result["symbol"] == "000660":
        entries = [(22, "R1-ENTRY-LONG")]
        exits = [(24, "R5-EXIT-STOP-LOSS")]
    else:
        entries = [(minute, "R1-ENTRY-LONG-RSI-WR") for minute in (15, 22, 29)]
        exits = [(minute, "R4-EXIT-STOP-LOSS") for minute in (21, 28)]

    bars = result["inspection"]["bars"]
    for kind, expected in (("ACTION", entries), ("FLAT", exits)):
        assert [
            (minute, bar["decision_rule_id"])
            for minute, bar in enumerate(bars)
            if bar["decision_kind"] == kind
        ] == expected
    stop_bp = _stop_bp(tree)
    assert all(
        bars[minute]["position"]["unrealized_bp"] <= stop_bp for minute, _ in exits
    )
    assert result["position"]["live_gap"] == {
        "exit_first_visible_bar": 0,
        "reentry_next_bar": len(entries) - 1,
    }
