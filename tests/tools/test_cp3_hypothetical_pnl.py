"""``tools/tos_cp3/hypothetical_pnl.py`` — 판단 전용 tenant 의 «체결됐다면» 손익."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tools.tos_cp3 import hypothetical_pnl as hp

#: 연구 전용 비용 키의 출처 문자열 — ``build_hypothetical_pnl`` 은 이 값을 그대로 싣기만 한다.
RESEARCH_SOURCE = "config/tos_research.yaml::cost_assumptions.futures_slippage_ratio"

MINI = hp.Contract(
    name="kospi200_mini",
    multiplier_krw_per_point=50_000,
    price_field="close_x100",
    price_scale=100,
)


def bar(
    time_kst: str,
    close_x100: int | None,
    *,
    kind: str | None = None,
    rule_id: str | None = None,
    counted: bool = True,
    disagrees: bool = False,
) -> dict[str, Any]:
    """실 바 문서의 봉 한 줄 — ``counted`` 까지 포함해서."""
    fields: dict[str, Any] = {} if close_x100 is None else {"close_x100": close_x100}
    return {
        "time_kst": time_kst,
        "decision_kind": kind,
        "decision_rule_id": rule_id,
        "counted": counted,
        "decision_disagrees": disagrees,
        "fields": fields,
    }


def test_a_long_round_trip_is_exit_minus_entry_times_the_multiplier() -> None:
    """진입 735.64 → 청산 738.58 = +2.94 포인트 × 50,000 = +147,000 원."""
    out = hp.build_hypothetical_pnl(
        [
            bar("09:13", 73_500),
            bar("09:14", 73_564, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("09:30", 73_700),
            bar("09:50", 73_858, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
        ],
        direction=hp.LONG,
        contract=MINI,
        instrument="A05612",
    )
    (trade,) = out["trades"]
    assert trade["entry_price_points"] == "735.64"
    assert trade["exit_price_points"] == "738.58"
    assert trade["points"] == "2.94"
    assert trade["hypothetical_pnl_krw"] == "147000"
    assert trade["forced_close"] is False
    assert out["totals"] == {
        "trades": 1,
        "wins": 1,
        "points": "2.94",
        "hypothetical_pnl_krw": "147000",
        "forced_closes": 0,
    }


def test_a_short_is_the_exact_mirror_of_the_same_prices() -> None:
    """비협상 규칙 «long/short symmetry» — 부호를 빠뜨리면 SHORT 성적이 뒤집힌다."""
    bars = [
        bar("09:14", 73_564, kind="ACTION", rule_id="R1-ENTRY-SHORT"),
        bar("09:50", 73_858, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
    ]
    long_out = hp.build_hypothetical_pnl(bars, direction=hp.LONG, contract=MINI)
    short_out = hp.build_hypothetical_pnl(bars, direction=hp.SHORT, contract=MINI)

    assert short_out["trades"][0]["points"] == "-2.94"
    assert short_out["trades"][0]["hypothetical_pnl_krw"] == "-147000"
    assert short_out["totals"]["wins"] == 0
    assert long_out["totals"]["wins"] == 1
    assert float(short_out["totals"]["hypothetical_pnl_krw"]) == -float(
        long_out["totals"]["hypothetical_pnl_krw"]
    )


def test_an_entry_while_a_position_is_open_is_ignored() -> None:
    """한 계약만 든다는 가정이다 — 쌓으면 가정도 수도 다른 것이 된다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("09:14", 73_500, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("09:20", 73_000, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("09:50", 73_600, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    (trade,) = out["trades"]
    assert trade["entry_price_points"] == "735"
    assert trade["points"] == "1"


def test_an_exit_with_no_open_position_is_not_a_trade() -> None:
    """진입 전의 FLAT 판단(장 초반 매 봉)이 거래가 되면 안 된다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("08:48", 74_524, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
            bar("08:50", 74_510, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    assert out["trades"] == []
    assert out["totals"]["trades"] == 0


def test_a_position_still_open_at_the_last_bar_is_closed_and_flagged() -> None:
    """안 닫으면 그날이 «진입만 있고 결과 없음» 으로 빠져 조용히 좋아 보인다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("09:14", 73_500, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("15:19", 73_200),
            bar("15:20", 73_100, kind="ACTION", rule_id="R1-ENTRY-LONG"),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    (trade,) = out["trades"]
    assert trade["forced_close"] is True
    assert trade["forced_close_reason"] == hp.FORCED_CLOSE_REASON
    assert trade["exit_rule_id"] is None
    assert trade["exit_time_kst"] == "15:20"
    assert trade["points"] == "-4"
    assert out["totals"]["forced_closes"] == 1


def test_the_forced_close_uses_the_last_bar_not_the_last_decision_bar() -> None:
    """마지막 **결정** 봉에서 닫으면 그 뒤의 장을 통째로 버린다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("10:00", 70_000, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("10:01", 71_000),
            bar("10:59", 72_000),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    (trade,) = out["trades"]
    assert trade["entry_price_points"] == "700"
    assert trade["exit_time_kst"] == "10:59"
    assert trade["exit_price_points"] == "720"
    assert trade["points"] == "20"
    assert trade["hypothetical_pnl_krw"] == "1000000"
    assert trade["forced_close"] is True


def test_the_last_bar_mark_may_come_from_a_bar_the_engine_did_not_decide() -> None:
    """표시는 **가격**이고 가격은 참이다 — 결정만 엔진의 것을 요구한다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("10:00", 70_000, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("10:30", 72_000, kind="FLAT", rule_id="R2", counted=False),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    (trade,) = out["trades"]
    assert trade["forced_close"] is True
    assert trade["exit_price_points"] == "720"
    assert [s["reason"] for s in out["skipped_decisions"]] == [
        hp.SKIP_NOT_ENGINE_COUNTED
    ]


def test_a_decision_bar_without_a_readable_close_is_named_not_guessed() -> None:
    """가격을 모르는 봉은 세지 않고, 세지 않았다는 사실을 문서가 말한다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("09:14", None, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("09:20", 73_500, kind="ACTION", rule_id="R1-ENTRY-LONG"),
            bar("09:50", 73_600, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    assert out["unpriced_decisions"] == [
        {"time_kst": "09:14", "decision_kind": "ACTION", "rule_id": "R1-ENTRY-LONG"}
    ]
    (trade,) = out["trades"]
    assert trade["entry_time_kst"] == "09:20"


def test_a_withheld_bar_carries_no_decision_and_so_no_trade() -> None:
    """보류 봉은 ``decision_kind`` 가 없다 — 짝짓기에 들어오지 않는다."""
    out = hp.build_hypothetical_pnl(
        [bar("09:14", 73_500), bar("09:20", 73_600)],
        direction=hp.LONG,
        contract=MINI,
    )
    assert out["trades"] == []
    assert out["unpriced_decisions"] == []


def test_a_bar_the_engine_never_decided_is_not_a_trade() -> None:
    """증거를 잇지 못한 봉의 ``decision_kind`` 는 **점검이 다시 도출한** 값이다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("09:14", 70_000, kind="ACTION", rule_id="R1-ENTRY-LONG", counted=False),
            bar("09:50", 72_000, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    assert out["trades"] == []
    assert out["totals"]["trades"] == 0
    assert out["skipped_decisions"] == [
        {
            "time_kst": "09:14",
            "decision_kind": "ACTION",
            "rule_id": "R1-ENTRY-LONG",
            "reason": hp.SKIP_NOT_ENGINE_COUNTED,
        }
    ]


def test_a_bar_whose_decision_disagrees_with_the_engine_is_not_a_trade() -> None:
    """어느 쪽이 참인지 여기서 정할 수 없다 — 그러면 세지 않는 것이 맞다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("09:14", 70_000, kind="ACTION", rule_id="R1", disagrees=True),
            bar("09:50", 72_000, kind="FLAT", rule_id="R2"),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    assert out["trades"] == []
    assert [s["reason"] for s in out["skipped_decisions"]] == [hp.SKIP_ENGINE_DISAGREES]


def test_a_probe_entry_is_not_a_strategy_entry() -> None:
    """``R4-M2-PROBE-ENTRY-LONG`` 은 주문 경로 시험이다 — 성적에 섞이면 거짓이 된다."""
    bars = [
        bar("09:14", 70_000, kind="ACTION", rule_id="R4-M2-PROBE-ENTRY-LONG"),
        bar("09:50", 72_000, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
    ]
    out = hp.build_hypothetical_pnl(
        bars,
        direction=hp.LONG,
        contract=MINI,
        probe_rule_ids=frozenset({"R4-M2-PROBE-ENTRY-LONG"}),
    )
    assert out["trades"] == []
    assert [s["reason"] for s in out["skipped_decisions"]] == [hp.SKIP_PROBE_ENTRY]

    assert hp.build_hypothetical_pnl(bars, direction=hp.LONG, contract=MINI)["trades"]


def test_a_session_with_no_trade_reports_no_total_rather_than_zero_won() -> None:
    """«0원» 은 «오늘 ±0» 으로 읽힌다. «신호가 없었다» 와 전혀 다른 말이다."""
    out = hp.build_hypothetical_pnl([], direction=hp.SHORT, contract=MINI)
    assert out["totals"]["trades"] == 0
    assert out["totals"]["wins"] == 0
    assert out["totals"]["points"] is None
    assert out["totals"]["hypothetical_pnl_krw"] is None
    assert out["totals"]["forced_closes"] == 0


def test_every_number_travels_with_its_assumptions() -> None:
    """수만 떼어 그릴 수 없게, 가정은 문서 안에 값과 **함께** 있다."""
    out = hp.build_hypothetical_pnl([], direction=hp.LONG, contract=MINI)
    assert out["hypothetical"] is True
    assert out["assumptions"] == list(hp.ASSUMPTIONS)
    assert "FILL_ALWAYS_ASSUMED" in out["assumptions"]
    assert "NO_FEES" in out["assumptions"]
    assert "NO_SLIPPAGE" in out["assumptions"]


def test_no_key_here_is_named_like_a_realized_pnl_field() -> None:
    """실현 손익과 같은 키 이름이면 언젠가 합산된다."""
    out = hp.build_hypothetical_pnl(
        [
            bar("09:14", 73_500, kind="ACTION", rule_id="R1"),
            bar("09:50", 73_600, kind="FLAT", rule_id="R2"),
        ],
        direction=hp.LONG,
        contract=MINI,
    )
    assert "pnl_krw" not in out["totals"]
    assert "pnl_krw" not in out["trades"][0]
    assert out["totals"]["hypothetical_pnl_krw"]


@pytest.mark.parametrize("scale,expected", [(100, "735"), (1, "73500")])
def test_the_scale_comes_from_config_not_from_a_literal(
    scale: int, expected: str
) -> None:
    """배수를 100 틀리게 읽으면 틀려 보이지 않는다 — 아주 좋은 날처럼 보인다."""
    contract = hp.Contract(
        name="x",
        multiplier_krw_per_point=50_000,
        price_field="close_x100",
        price_scale=scale,
    )
    out = hp.build_hypothetical_pnl(
        [
            bar("09:14", 73_500, kind="ACTION", rule_id="R1"),
            bar("09:50", 73_500, kind="FLAT", rule_id="R2"),
        ],
        direction=hp.LONG,
        contract=contract,
    )
    assert out["trades"][0]["entry_price_points"] == expected


def test_a_still_open_position_is_marked_not_closed_while_the_session_runs() -> None:
    """장중 내보내기가 5분마다 가짜 청산을 기록하면 안 된다."""
    bars = [
        bar("09:14", 73_564, kind="ACTION", rule_id="R1-ENTRY-LONG"),
        bar("09:20", 73_800),
    ]
    out = hp.build_hypothetical_pnl(
        bars, direction=hp.LONG, contract=MINI, session_ended=False
    )
    assert out["session_ended"] is False
    assert out["trades"] == []
    assert out["totals"]["trades"] == 0
    assert out["totals"]["wins"] == 0
    assert out["totals"]["hypothetical_pnl_krw"] is None
    open_position = out["open_position"]
    assert open_position["entry_time_kst"] == "09:14"
    assert open_position["as_of_time_kst"] == "09:20"
    assert open_position["points"] == "2.36"
    assert open_position["unrealized_pnl_krw"] == "118000"
    assert open_position["basis"] == hp.OPEN_MARK_BASIS
    assert "hypothetical_pnl_krw" not in open_position
    assert "forced_close" not in open_position


def test_the_same_bars_close_at_the_last_bar_once_the_session_has_ended() -> None:
    """끝난 세션의 동작은 그대로다 — 11-25 숫자가 움직이면 안 된다."""
    bars = [
        bar("09:14", 73_564, kind="ACTION", rule_id="R1-ENTRY-LONG"),
        bar("09:20", 73_800),
    ]
    out = hp.build_hypothetical_pnl(
        bars, direction=hp.LONG, contract=MINI, session_ended=True
    )
    assert out["open_position"] is None
    assert len(out["trades"]) == 1
    assert out["trades"][0]["forced_close"] is True
    assert out["totals"]["hypothetical_pnl_krw"] == "118000"


def _round_trip(*, held_qty: int) -> dict[str, Any]:
    """시뮬레이션이 낸 왕복 하나 — 진입 735.64, 청산 738.58, 보유 ``held_qty``."""
    return {
        "entry_time_kst": "09:14",
        "entry_rule_id": "R1-ENTRY-LONG",
        "entry_price": 73_564,
        "held_qty": held_qty,
        "exit_time_kst": "09:50",
        "exit_rule_id": "R2-EXIT-VWAP-REVERTED",
        "exit_price": 73_858,
    }


@pytest.mark.parametrize(
    ("held_qty", "expected"),
    [(1, "147000"), (10, "1470000")],
    ids=["one", "ten"],
)
def test_a_simulated_round_trip_is_multiplied_by_the_quantity_it_held(
    held_qty: int, expected: str
) -> None:
    """2.94 포인트 × 50,000 × 보유 수량. 수량 1 이면 결정 짝짓기와 같은 수다."""
    out = hp.build_hypothetical_pnl(
        [bar("09:14", 73_564), bar("09:50", 73_858)],
        direction=hp.LONG,
        contract=MINI,
        instrument="A05612",
        fills={"round_trips": [_round_trip(held_qty=held_qty)], "open_entry": None},
    )
    (trade,) = out["trades"]
    assert trade["points"] == "2.94"
    assert trade["hypothetical_pnl_krw"] == expected
    assert out["totals"]["hypothetical_pnl_krw"] == expected


def test_a_still_open_simulated_fill_is_marked_at_the_quantity_it_holds() -> None:
    """평가도 같은 수량을 쓴다 — 한쪽만 곱하면 장중 표와 확정 표가 서로 다른 규모다."""
    out = hp.build_hypothetical_pnl(
        [bar("09:14", 73_564), bar("09:50", 73_858)],
        direction=hp.LONG,
        contract=MINI,
        session_ended=False,
        fills={
            "round_trips": [],
            "open_entry": {
                "entry_time_kst": "09:14",
                "entry_rule_id": "R1-ENTRY-LONG",
                "entry_price": 73_564,
                "held_qty": 10,
            },
        },
    )
    assert out["open_position"]["points"] == "2.94"
    assert out["open_position"]["unrealized_pnl_krw"] == "1470000"


def test_a_simulated_fill_that_states_no_quantity_holds_one() -> None:
    """수량을 적지 않은 체결은 1 로 센다 — 0 으로 세면 손익이 조용히 사라진다."""
    trip = _round_trip(held_qty=1)
    del trip["held_qty"]
    out = hp.build_hypothetical_pnl(
        [bar("09:14", 73_564), bar("09:50", 73_858)],
        direction=hp.LONG,
        contract=MINI,
        fills={"round_trips": [trip], "open_entry": None},
    )
    assert out["trades"][0]["hypothetical_pnl_krw"] == "147000"


def test_a_session_that_closed_its_position_is_unaffected_by_the_flag() -> None:
    """닫힌 거래는 세션이 돌든 끝났든 같은 수다."""
    bars = [
        bar("09:14", 73_564, kind="ACTION", rule_id="R1-ENTRY-LONG"),
        bar("09:50", 73_858, kind="FLAT", rule_id="R2-EXIT-VWAP-REVERTED"),
        bar("09:55", 74_000),
    ]
    running = hp.build_hypothetical_pnl(
        bars, direction=hp.LONG, contract=MINI, session_ended=False
    )
    ended = hp.build_hypothetical_pnl(
        bars, direction=hp.LONG, contract=MINI, session_ended=True
    )
    assert running["trades"] == ended["trades"]
    assert running["totals"] == ended["totals"]
    assert running["open_position"] is None


@pytest.mark.parametrize(("direction", "net"), [(hp.LONG, "6.24"), (hp.SHORT, "-9.76")])
def test_simulated_costs_use_both_fill_notionals_and_held_quantity(
    tmp_path, direction, net
) -> None:
    import json

    path = tmp_path / "execution.yaml"
    path.write_text(
        "futures_contract_spec:\n  sample:\n    commission_rate: 0.02\n"
        "cost_assumptions:\n  stock_sell_tax_rate: 0.5\n  hypothetical_slippage: 0.02\n",
        encoding="utf-8",
    )
    contract = hp.Contract("sample", 2, "close_x100", 1)
    trip = {"entry_price": 9, "exit_price": 13, "held_qty": 1}
    fills = {"round_trips": [trip, {**trip, "held_qty": 2}]}
    args = {
        "direction": direction,
        "contract": contract,
        "config_path": path,
        "fills": fills,
    }
    doc = hp.build_hypothetical_pnl([], **args)
    assert doc["trades"][0]["hypothetical_pnl_after_costs_krw"] == net

    assert Decimal(doc["trades"][1]["hypothetical_pnl_after_costs_krw"]) == 2 * Decimal(
        net
    )
    assert Decimal(doc["hypothetical_pnl_after_costs_krw"]) == 3 * Decimal(net)
    assert doc["cost_assumptions"]["sources"]["sell_tax_rate"] == "해당 없음"
    assert doc["cost_assumptions"]["slippage"] == "0.02"
    assert (
        json.dumps(doc).encode()
        == json.dumps(hp.build_hypothetical_pnl([], **args)).encode()
    )


@pytest.mark.parametrize(("rate", "net"), [("null", None), ("0.1", "0.5")])
def test_forced_close_with_missing_slippage_or_commission(tmp_path, rate, net) -> None:
    path = tmp_path / "execution.yaml"
    path.write_text(
        f"futures_contract_spec:\n  sample:\n    commission_rate: {rate}\n",
        encoding="utf-8",
    )
    bars = [bar("09:01", 2, kind="ACTION"), bar("09:02", 3)]
    doc = hp.build_hypothetical_pnl(
        bars,
        direction=hp.LONG,
        contract=hp.Contract("sample", 1, "close_x100", 1),
        config_path=path,
    )
    assert doc["cost_assumptions"]["slippage"] is None
    assert doc["trades"][0]["forced_close"]
    assert doc["trades"][0]["hypothetical_pnl_after_costs_krw"] == net
    assert doc["hypothetical_pnl_after_costs_krw"] == net
    assert doc["totals"]["hypothetical_pnl_krw"] == "1"


def test_a_fill_price_that_already_carries_slippage_is_not_charged_twice(
    tmp_path,
) -> None:
    """보수 모델의 체결가에는 불리한 틱이 이미 들어 있다 — 비용 쪽에서 또 빼면 두 번 센다."""
    path = tmp_path / "execution.yaml"
    path.write_text(
        "futures_contract_spec:\n  sample:\n    commission_rate: 0\n"
        "cost_assumptions:\n  hypothetical_slippage: 0.0000476\n",
        encoding="utf-8",
    )
    contract = hp.Contract("sample", 50_000, "close_x100", 100)
    fills = {
        "round_trips": [{"entry_price": 42002, "exit_price": 42098, "held_qty": 1}]
    }
    args = {"direction": hp.LONG, "contract": contract, "config_path": path}

    charged = hp.build_hypothetical_pnl([], fills=fills, **args)
    in_price = hp.build_hypothetical_pnl(
        [], fills=fills, fill_price_includes_slippage=True, **args
    )
    overridden = hp.build_hypothetical_pnl(
        [],
        fills=fills,
        fill_price_includes_slippage=True,
        slippage_override=(Decimal("0.0000476"), RESEARCH_SOURCE),
        **args,
    )

    assert charged["hypothetical_pnl_after_costs_krw"] == "45998.42"
    assert in_price["hypothetical_pnl_after_costs_krw"] == "48000"
    assert in_price["cost_assumptions"]["sources"]["slippage"] == (
        hp.SLIPPAGE_IN_FILL_PRICE
    )
    assert overridden["hypothetical_pnl_after_costs_krw"] == "48000"


def test_a_research_slippage_is_charged_instead_of_the_shared_cost_key(
    tmp_path,
) -> None:
    """연구 전용 비율이 공용 키를 덮는다 — 공용 키는 대시보드·계좌 위험도 같은 비율로 읽는다."""
    path = _costs_config(
        tmp_path / "execution.yaml",
        "futures_contract_spec:\n  sample:\n    commission_rate: 0\n"
        "cost_assumptions:\n  hypothetical_slippage: 0.5\n",
    )
    fills = {"round_trips": [{"entry_price": 100, "exit_price": 110, "held_qty": 1}]}

    doc = hp.build_hypothetical_pnl(
        [],
        direction=hp.LONG,
        contract=_one_unit("sample"),
        config_path=path,
        fills=fills,
        slippage_override=(Decimal("0.01"), RESEARCH_SOURCE),
    )

    (trade,) = doc["trades"]
    # 10 − (100 + 110) × 0.01 = 7.9. 공용 키 0.5 가 쓰였다면 −95 다.
    assert trade["hypothetical_pnl_after_costs_krw"] == "7.9"
    assert doc["cost_assumptions"]["slippage"] == "0.01"
    assert doc["cost_assumptions"]["sources"]["slippage"] == RESEARCH_SOURCE
    assert doc["after_costs_excludes"] == []


def _one_unit(name: str) -> hp.Contract:
    """배수 1 · 스케일 1 의 계약 — 비용만 보는 테스트가 쓰는 작은 수."""
    return hp.Contract(name, 1, "close_x100", 1)


def _costs_config(path: Path, body: str) -> Path:
    """비용 설정 한 장. 실 ``config/execution.yaml`` 을 건드리지 않는다."""
    path.write_text(body, encoding="utf-8")
    return path


def test_a_session_with_no_trade_has_no_cost_left_to_subtract(tmp_path) -> None:
    """뺄 비용이 없는 날의 비용 후 합계는 «모른다» 가 아니라 0 이다."""
    path = _costs_config(
        tmp_path / "execution.yaml",
        "futures_contract_spec:\n  sample:\n    commission_rate: 0.01\n",
    )
    doc = hp.build_hypothetical_pnl(
        [bar("09:01", 2), bar("09:02", 3)],
        direction=hp.LONG,
        contract=_one_unit("sample"),
        config_path=path,
    )
    assert doc["trades"] == []
    assert doc["cost_assumptions"]["commission_rate"] == "0.01"
    assert doc["totals"]["hypothetical_pnl_krw"] is None
    assert doc["hypothetical_pnl_after_costs_krw"] == "0"


@pytest.mark.parametrize(
    ("extra", "excludes"),
    [
        ("", [hp.EXCLUDE_SLIPPAGE_UNSET]),
        ("cost_assumptions:\n  hypothetical_slippage: 0.01\n", []),
    ],
    ids=["slippage-unset", "slippage-set"],
)
def test_the_document_says_which_cost_the_after_costs_number_left_out(
    tmp_path, extra: str, excludes: list[str]
) -> None:
    """슬리피지가 없으면 그 수는 수수료만 뺀 값이다 — 수 옆에 그 사실이 있어야 한다."""
    path = _costs_config(
        tmp_path / "execution.yaml",
        "futures_contract_spec:\n  sample:\n    commission_rate: 0.01\n" + extra,
    )
    doc = hp.build_hypothetical_pnl(
        [bar("09:01", 2, kind="ACTION", rule_id="R1"), bar("09:02", 3)],
        direction=hp.LONG,
        contract=_one_unit("sample"),
        config_path=path,
    )
    assert doc["after_costs_excludes"] == excludes
    assert doc["totals"]["hypothetical_pnl_krw"] == "1"


@pytest.mark.parametrize(
    "body",
    [None, "futures_contract_spec:\n  sample:\n    commission_rate: 수수료\n"],
    ids=["missing-file", "non-numeric-rate"],
)
def test_an_unreadable_cost_config_does_not_stop_the_export(
    tmp_path, body: str | None
) -> None:
    """비용 설정을 못 읽어도 비용 전 수는 그대로 서 있어야 한다."""
    path = tmp_path / "execution.yaml"
    if body is not None:
        _costs_config(path, body)
    doc = hp.build_hypothetical_pnl(
        [bar("09:01", 2, kind="ACTION", rule_id="R1"), bar("09:02", 3)],
        direction=hp.LONG,
        contract=_one_unit("sample"),
        config_path=path,
    )
    assert doc["cost_assumptions"]["commission_rate"] is None
    (trade,) = doc["trades"]
    assert trade["hypothetical_pnl_krw"] == "1"
    assert trade["hypothetical_pnl_after_costs_krw"] is None
    assert doc["hypothetical_pnl_after_costs_krw"] is None


def test_a_stock_trade_with_no_tax_rate_reports_no_after_costs_number(
    tmp_path,
) -> None:
    """증권거래세를 모르면 비용 후 값은 0 이 아니라 «모른다» 다."""
    path = _costs_config(
        tmp_path / "execution.yaml",
        "stock_contract_spec:\n  sample:\n    commission_rate: 0.01\n",
    )
    doc = hp.build_hypothetical_pnl(
        [bar("09:01", 2, kind="ACTION", rule_id="R1"), bar("09:02", 3)],
        direction=hp.LONG,
        contract=_one_unit("sample"),
        config_path=path,
    )
    assert doc["cost_assumptions"]["commission_rate"] == "0.01"
    assert doc["cost_assumptions"]["sell_tax_rate"] is None
    (trade,) = doc["trades"]
    assert trade["points"] == "1"
    assert trade["hypothetical_pnl_krw"] == "1"
    assert trade["hypothetical_pnl_after_costs_krw"] is None
    assert doc["hypothetical_pnl_after_costs_krw"] is None
    assert doc["totals"]["hypothetical_pnl_krw"] == "1"
