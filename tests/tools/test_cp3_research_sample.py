"""Gate 3 판정 명령 — 만기 규칙의 창, 구간 자르기, 그리고 닫히는 실패들."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from shared.storage.config import StorageConfig
from tools.tos_cp3 import data_manifest as dm
from tools.tos_cp3 import replay as rp
from tools.tos_cp3 import research_config as rc
from tools.tos_cp3 import research_sample as rsa
from tools.tos_cp3 import research_store as rs
from tools.tos_cp3.research_metrics import HALT_NO_DAILY_SAMPLE

FIRST_CODE = "A05601"

SECOND_CODE = "A05602"

FIRST_DAYS = (date(2026, 1, 6), date(2026, 1, 7), date(2026, 1, 8))

SECOND_DAYS = (date(2026, 1, 9), date(2026, 1, 12), date(2026, 1, 13))

TREES = {
    "long": "config/tos_research_tenants/cp3-research-d-long",
    "short": "config/tos_research_tenants/cp3-research-d-short",
}

NEXT_BAR_MODEL = "next_bar_price"

COMMITTED_PLAN = "config/tos_research_plans/gate3-setup-d.yaml"

METRIC_KEYS = (
    "total_after_cost_krw",
    "mean_daily_krw",
    "sharpe_daily_annualized",
    "mdd_krw",
    "worst_day_krw",
    "loss_share",
    "daily",
)


def _plan_document(**overrides: object) -> dict[str, object]:
    document: dict[str, object] = {
        "schema": rsa.PLAN_SCHEMA,
        "product": "kospi200_mini",
        "expiry_product": "mini",
        "trees": dict(TREES),
        "first_session": FIRST_DAYS[0],
        "last_session": SECOND_DAYS[-1],
        "next_bar_fill_field": "close_x100",
        "min_bars_per_day": 100,
        "periods": [
            {"name": "early", "first_day": FIRST_DAYS[0], "last_day": SECOND_DAYS[0]},
            {"name": "late", "first_day": SECOND_DAYS[1], "last_day": SECOND_DAYS[-1]},
        ],
        "groups": {"both": ["early", "late"]},
    }
    document.update(overrides)
    return document


@pytest.fixture
def plan(tmp_path: Path) -> Path:
    path = tmp_path / "plan.yaml"
    path.write_text(yaml.safe_dump(_plan_document()), encoding="utf-8")
    return path


@pytest.fixture
def store(
    tmp_path: Path,
    kis_capture: Callable[..., Path],
    kis_minute_rows: Callable[..., list[dict[str, str]]],
) -> Path:
    """월물 둘이 만기를 넘어 이어지는 작은 저장본 — 원장까지 선 상태."""
    pages = [
        (code, day, kis_minute_rows(day.strftime("%Y%m%d"), minutes=120))
        for code, days in ((FIRST_CODE, FIRST_DAYS), (SECOND_CODE, SECOND_DAYS))
        for day in days
    ]
    root = tmp_path / "research_kis"
    rs.run(
        captures=[kis_capture(tmp_path / "capture", pages)], out_root=root, write=True
    )
    _write_ledger(root)
    return root


def _write_ledger(root: Path, *, previous: str | None = FIRST_CODE) -> None:
    document = dm.build_manifest(root, dm.select_codes(root, "kospi200_mini"))
    datasets = document["datasets"]
    datasets[FIRST_CODE]["previous_code"] = dm.FIRST
    datasets[SECOND_CODE]["previous_code"] = previous
    (root / dm.MANIFEST_NAME).write_text(yaml.safe_dump(document), encoding="utf-8")


def _run(plan: Path, root: Path, *flags: str) -> int:
    return rsa.main(["--plan", str(plan), "--data-root", str(root), *flags])


def _counts(
    plan: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> dict[str, object]:
    assert _run(plan, root, "--counts-only", "--json") == 0
    return json.loads(capsys.readouterr().out)


def test_the_windows_follow_the_expiry_rule(
    plan: Path, store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """만기를 넘는 날은 다음 월물의 창이 된다 — 창의 첫 세션은 결정을 내지 않는다."""
    document = _counts(plan, store, capsys)

    assert document["windows"] == [
        {
            "code": FIRST_CODE,
            "from": str(FIRST_DAYS[0]),
            "to": str(FIRST_DAYS[-1]),
            "sessions": 3,
        },
        {
            "code": SECOND_CODE,
            "from": str(SECOND_DAYS[0]),
            "to": str(SECOND_DAYS[-1]),
            "sessions": 3,
        },
    ]
    runs = {
        (run["tree"], run["code"], run["fill_model_id"]): run
        for run in document["runs"]
    }
    assert len(runs) == 8
    assert all(run["frame_sessions"] == 3 for run in runs.values())
    assert all(run["decision_sessions"] == 2 for run in runs.values())


def test_counts_only_records_no_metric(
    plan: Path, store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """사전 등록 승인 전에 돌려도 되는 유일한 방식 — 손익 값이 어디에도 없다."""
    assert _run(plan, store, "--counts-only", "--json") == 0
    recorded = capsys.readouterr().out
    assert _run(plan, store, "--counts-only") == 0
    shown = capsys.readouterr().out

    for key in METRIC_KEYS:
        assert key not in recorded
        assert key not in shown
    assert json.loads(recorded)["counts_only"] is True
    assert "metrics" not in json.loads(recorded)


def test_the_periods_cut_the_days_the_plan_declares(
    plan: Path, store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """구간은 계획의 날짜로만 잘린다 — 묶음은 그 합이고, 왕복은 체결 모델마다 한 줄이다."""
    assert _run(plan, store, "--counts-only") == 0
    cells = [
        [cell.strip() for cell in line.split("|")]
        for line in capsys.readouterr().out.splitlines()
        if line.count("|") == 6
    ]
    rows = {
        (row[1], row[3]): row[2]
        for row in cells
        if row[3] in (rp.FILL_MODEL_CONSERVATIVE, NEXT_BAR_MODEL)
    }

    assert {model for _scope, model in rows} == {
        rp.FILL_MODEL_CONSERVATIVE,
        NEXT_BAR_MODEL,
    }
    for model in (rp.FILL_MODEL_CONSERVATIVE, NEXT_BAR_MODEL):
        assert rows[("early", model)] == "2"
        assert rows[("late", model)] == "2"
        assert rows[("both", model)] == "4"
        assert rows[(rsa.ALL_PERIODS, model)] == "4"


def _run_of(
    tree_key: str,
    daily: dict[str, int],
    *,
    code: str = FIRST_CODE,
    halts: tuple[str, ...] = (),
    trips: int = 1,
    forced: dict[str, int] | None = None,
) -> rsa.Run:
    """한 트리 · 한 창의 실행 — ``forced`` 는 그 날 강제 종결 한 건과 그 금액이다."""
    forced = forced or {}
    return rsa.Run(
        tree_key=tree_key,
        code=code,
        fill_model_id=NEXT_BAR_MODEL,
        frame_sessions=tuple(sorted(daily)),
        decided_sessions=tuple(sorted(daily)),
        trades_by_day={
            day: trips + (1 if day in forced else 0) for day in sorted(daily)
        },
        dropped_sessions=(),
        halts=halts,
        daily=tuple((day, Decimal(value)) for day, value in sorted(daily.items())),
        forced_trades_by_day=dict.fromkeys(forced, 1),
        forced_by_day={day: Decimal(value) for day, value in forced.items()},
    )


def _rows_of(runs: list[rsa.Run]) -> dict[tuple[str, str], dict[str, object]]:
    return {
        (str(row["period"]), str(row["series"])): row
        for row in rsa._metrics_rows(
            rsa.SamplePlan.model_validate(_plan_document()),
            runs,
            rc.load_research_assumptions().daily_metrics,
        )
    }


def test_combined_is_the_two_directions_of_the_same_day_and_diff_is_the_baseline_gap() -> (
    None
):
    """합산은 같은 날 두 방향의 합, 차이는 기준선과의 일별 차 — 손으로 센 값과 같다."""
    early, late = str(FIRST_DAYS[1]), str(SECOND_DAYS[1])
    runs = [
        _run_of("long", {early: 300, late: -100}),
        _run_of("short", {early: 50, late: 20}),
        _run_of("baseline_long", {early: 100, late: -100}),
        _run_of("baseline_short", {early: 50, late: 20}),
    ]

    series = rsa._series_of(runs, "next_bar_price")

    assert series["combined"] == {early: Decimal(350), late: Decimal(-80)}
    assert series["baseline_combined"] == {early: Decimal(150), late: Decimal(-80)}
    assert series["diff"] == {early: Decimal(200), late: Decimal(0)}
    rows = _rows_of(runs)
    assert rows[("early", "combined")]["days"] == 1
    assert rows[("early", "combined")]["total_after_cost_krw"] == "350"
    assert rows[("both", "diff")]["total_after_cost_krw"] == "200"
    assert rows[("both", "combined")]["trades"] == 4


def test_a_halted_run_keeps_its_reason_and_gets_no_metric() -> None:
    """가정이 비어 멈춘 실행이 든 구간은 지표를 내지 않는다 — 0 으로 채우지 않는다."""
    runs = [
        _run_of("long", {str(FIRST_DAYS[1]): 300}, halts=("SLIPPAGE_UNSET",)),
        _run_of("short", {str(FIRST_DAYS[1]): 50}),
    ]

    rows = _rows_of(runs)

    assert rows[("early", "long")]["halts"] == [f"long:{FIRST_CODE}:SLIPPAGE_UNSET"]
    assert "sharpe_daily_annualized" not in rows[("early", "long")]
    assert "total_after_cost_krw" not in rows[("early", "long")]
    assert rows[("early", "short")]["halts"] == []


def test_a_window_without_a_round_trip_halts_only_the_periods_it_covers() -> None:
    """한 창의 왕복이 0건이어도 다른 구간의 그 계열은 지표를 낸다 — 그 창의 날은 0 으로 센다."""
    early, late = str(FIRST_DAYS[1]), str(SECOND_DAYS[1])
    runs = [
        _run_of("long", {early: 300}),
        _run_of("long", {late: -100}, code=SECOND_CODE),
        _run_of("short", {early: 0}, trips=0),
        _run_of("short", {late: 50}, code=SECOND_CODE),
    ]

    rows = _rows_of(runs)

    assert rows[("early", "short")]["halts"] == [HALT_NO_DAILY_SAMPLE]
    assert rows[("early", "short")]["days"] == 1
    assert "total_after_cost_krw" not in rows[("early", "short")]
    assert rows[("late", "short")]["halts"] == []
    assert rows[("late", "short")]["total_after_cost_krw"] == "50"
    assert rows[("both", "short")]["days"] == 2
    assert rows[("both", "short")]["total_after_cost_krw"] == "50"
    assert rows[("both", "combined")]["halts"] == []


def test_the_forced_close_is_cut_by_period_and_left_out_of_the_round_trip_count() -> (
    None
):
    """강제 종결은 구간마다 따로 센다 — 지표 줄의 왕복은 일별 표본과 같은 기준이다."""
    early, late = str(FIRST_DAYS[1]), str(SECOND_DAYS[1])
    runs = [
        _run_of("long", {early: 300}, forced={early: -999}),
        _run_of("long", {late: -100}, code=SECOND_CODE, forced={late: 222}),
        _run_of("short", {early: 50}),
        _run_of("short", {late: 20}, code=SECOND_CODE),
        _run_of("baseline_long", {early: 100}),
        _run_of("baseline_short", {early: 50}),
    ]

    rows = _rows_of(runs)

    assert rows[("early", "long")]["forced_close_after_cost_krw"] == "-999"
    assert rows[("early", "long")]["forced_close_trades"] == 1
    assert rows[("early", "long")]["trades"] == 1
    assert rows[("late", "long")]["forced_close_after_cost_krw"] == "222"
    assert rows[("late", "long")]["forced_close_trades"] == 1
    assert rows[("late", "long")]["trades"] == 1
    assert rows[("both", "long")]["forced_close_after_cost_krw"] == "-777"
    for absent in ("trades", "forced_close_trades", "forced_close_after_cost_krw"):
        assert absent not in rows[("early", "diff")]


def test_the_text_table_shows_the_values_the_pass_line_reads() -> None:
    """합격선이 읽는 값은 텍스트 표의 그 줄에 있다 — 전문 JSON 을 열지 않아도 된다."""
    runs = [_run_of("long", {str(FIRST_DAYS[1]): 300, str(SECOND_DAYS[1]): -100})]
    metrics = rsa._metrics_rows(
        rsa.SamplePlan.model_validate(_plan_document()),
        runs,
        rc.load_research_assumptions().daily_metrics,
    )
    judgement = rsa.Judgement(
        plan=rsa.SamplePlan.model_validate(_plan_document()),
        plan_sha256="",
        research_config_sha256="",
        commit="deadbeef",
        dirty=True,
        store=rsa.StoreFacts(
            digest="", codes=(FIRST_CODE,), sessions=2, bars=240, revisions=()
        ),
        trees=(),
        chain=rsa.Chain(windows=(), absent_days=(), thin_days=()),
        runs=tuple(runs),
        counts_only=False,
        metrics=metrics,
    )

    table = {
        (cells[1], cells[2]): cells
        for cells in (
            [cell.strip() for cell in line.split("|")]
            for line in rsa.render_text(judgement).splitlines()
            if line.count("|") == 12
        )
    }

    row = next(
        item for item in metrics if (item["period"], item["series"]) == ("both", "long")
    )
    cells = table[("both", "long")]
    assert cells[4] == str(row["days"])
    assert cells[5] == str(row["trades"])
    assert cells[7] == row["mean_daily_krw"]
    assert cells[8] == row["worst_day_krw"]
    assert cells[9] == row["mdd_krw"]
    assert cells[10] == row["block_bootstrap"]["loss_share"]


def test_the_research_cost_source_is_the_research_key_once_it_is_set(
    plan: Path, store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """비율이 정해져 있으면 선물 연구 실행은 멈추지 않고 그 키를 비용 출처로 적는다."""
    document = yaml.safe_load(rc.RESEARCH_CONFIG.read_text(encoding="utf-8"))
    document["cost_assumptions"]["futures_slippage_ratio"] = 0.0001
    path = tmp_path / "tos_research.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    monkeypatch.setattr(
        rp, "load_research_assumptions", lambda: rc.load_research_assumptions(path)
    )

    judgement = rsa.judge(
        rsa.load_plan(plan), plan_path=plan, data_root=store, counts_only=False
    )

    models = {run.fill_model_id for run in judgement.runs}
    assert rp.FILL_MODEL_CONSERVATIVE in models
    assert {
        run.cost_sources.get("slippage")
        for run in judgement.runs
        if run.fill_model_id != rp.FILL_MODEL_CONSERVATIVE
    } == {rc.FUTURES_SLIPPAGE_RATIO_SOURCE}
    assert (
        judgement.research_config_sha256
        == hashlib.sha256(rc.RESEARCH_CONFIG.read_bytes()).hexdigest()
    )
    assert {halt for run in judgement.runs for halt in run.halts} == set()
    assert {halt for row in judgement.metrics for halt in row.get("halts") or ()} == {
        HALT_NO_DAILY_SAMPLE
    }


def test_the_source_digests_are_captured_before_replay(
    plan: Path, store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """리플레이 중에 계획이 바뀌어도 머리는 실행 전에 캡처한 지문을 유지한다."""
    before = hashlib.sha256(plan.read_bytes()).hexdigest()
    original_run_one = rsa._run_one

    def run_then_change_plan(*args: object, **kwargs: object) -> rsa.Run:
        run = original_run_one(*args, **kwargs)
        plan.write_bytes(plan.read_bytes() + b"\n")
        return run

    monkeypatch.setattr(rsa, "_run_one", run_then_change_plan)

    judgement = rsa.judge(
        rsa.load_plan(plan), plan_path=plan, data_root=store, counts_only=True
    )

    assert judgement.plan_sha256 == before
    assert judgement.plan_sha256 != hashlib.sha256(plan.read_bytes()).hexdigest()


def test_the_daily_series_is_written_to_the_file_and_not_to_stdout(
    plan: Path, store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """일별 계열은 ``--out`` 의 전문에만 든다 — 표준 출력에는 구간 줄만 간다."""
    out = tmp_path / "full"
    assert _run(plan, store, "--json") == 0
    shown = json.loads(capsys.readouterr().out)
    assert _run(plan, store, "--out", str(out)) == 0
    written = json.loads(next(out.glob("*.json")).read_text(encoding="utf-8"))

    assert "daily" not in shown
    assert all(rsa.DAILY_SERIES not in row for row in shown["metrics"])
    assert "daily" in written
    assert all(rsa.DAILY_SERIES in row for row in written["metrics"])


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        pytest.param(
            {
                "periods": [
                    {
                        "name": "early",
                        "first_day": FIRST_DAYS[0],
                        "last_day": SECOND_DAYS[1],
                    },
                    {
                        "name": "late",
                        "first_day": SECOND_DAYS[1],
                        "last_day": SECOND_DAYS[-1],
                    },
                ]
            },
            "겹친다",
            id="overlapping",
        ),
        pytest.param(
            {
                "periods": [
                    {
                        "name": "early",
                        "first_day": date(2025, 12, 1),
                        "last_day": SECOND_DAYS[-1],
                    }
                ]
            },
            "표본 범위를 벗어난다",
            id="outside",
        ),
        pytest.param(
            {
                "last_session": date(2026, 1, 14),
                "periods": [
                    {
                        "name": "early",
                        "first_day": FIRST_DAYS[0],
                        "last_day": date(2026, 1, 14),
                    }
                ],
                "groups": {"both": ["early"]},
            },
            "다르다",
            id="store-does-not-reach-the-sample",
        ),
    ],
)
def test_a_plan_that_does_not_fit_the_sample_is_refused(
    tmp_path: Path,
    store: Path,
    capsys: pytest.CaptureFixture[str],
    overrides: dict[str, object],
    fragment: str,
) -> None:
    path = tmp_path / "broken.yaml"
    path.write_text(yaml.safe_dump(_plan_document(**overrides)), encoding="utf-8")

    assert _run(path, store, "--counts-only") == 2

    assert fragment in capsys.readouterr().err


def test_the_committed_plan_is_the_pre_registered_one() -> None:
    """커밋된 계획이 사전 등록 문서 §2 · §3 그대로인지 — 승인 뒤에는 바꾸지 않는다."""
    plan = rsa.load_plan(rsa.REPO_ROOT / COMMITTED_PLAN)

    assert (plan.product, plan.expiry_product) == ("kospi200_mini", "mini")
    assert (plan.first_session, plan.last_session) == (
        date(2025, 12, 16),
        date(2026, 12, 24),
    )
    assert (plan.next_bar_fill_field, plan.min_bars_per_day) == ("close_x100", 330)
    assert [
        (period.name, period.first_day, period.last_day) for period in plan.periods
    ] == [
        ("design", date(2025, 12, 16), date(2026, 4, 30)),
        ("gray", date(2026, 5, 1), date(2026, 7, 1)),
        ("oos", date(2026, 7, 2), date(2026, 9, 15)),
        ("holdout", date(2026, 9, 16), date(2026, 12, 24)),
    ]
    assert plan.groups == {"independent": ["oos", "holdout"]}
    assert [key for key, _tree in plan.trees.pairs()] == [
        "long",
        "short",
        "baseline_long",
        "baseline_short",
    ]
    assert [tree for _key, tree in plan.trees.pairs()] == [
        "config/tos_research_tenants/cp3-research-d-long",
        "config/tos_research_tenants/cp3-research-d-short",
        "config/tos_research_tenants/cp3-research-d-baseline-long",
        "config/tos_research_tenants/cp3-research-d-baseline-short",
    ]
    for _key, tree in plan.trees.pairs():
        assert (rsa._tree_path(tree) / "fields.yaml").is_file()


def test_the_production_store_root_is_refused(
    plan: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """운영 저장본에서는 판정을 돌리지 않는다 — #1531 의 가드를 그대로 쓴다."""
    configured = Path(StorageConfig.load_or_default().market_data.parquet.root)

    assert _run(plan, tmp_path.joinpath(*configured.parts), "--counts-only") == 2

    assert "운영 저장본" in capsys.readouterr().err


def test_a_store_whose_ledger_does_not_check_is_refused(
    plan: Path, store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """원장이 파일과 맞지 않으면 판정하지 않는다 — 계보를 모르는 구간이 된다."""
    _write_ledger(store, previous=None)

    assert _run(plan, store, "--counts-only") == 2

    assert dm.HALT_ROLL_LINEAGE_UNCLEAR in capsys.readouterr().err


def test_a_store_without_a_collection_origin_is_refused(
    plan: Path, store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """출처를 모르는 봉이 표본 범위에 있으면 판정하지 않는다."""
    (store / "collected.json").unlink()
    _write_ledger(store)

    assert _run(plan, store, "--counts-only") == 2

    assert "출처를 모르는" in capsys.readouterr().err


def test_the_full_document_is_not_written_inside_the_repo(
    plan: Path, store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """일별 손익이 든 전문은 공개 저장소 안에 쓰지 않는다."""
    assert _run(plan, store, "--counts-only", "--out", str(rsa.REPO_ROOT / "docs")) == 2

    assert "저장소 안에는" in capsys.readouterr().err
