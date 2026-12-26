"""Gate 3 판정 명령 — 만기 규칙의 창, 구간 자르기, 그리고 닫히는 실패들."""

from __future__ import annotations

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

#: 2026-01-08 이 1월물 만기(둘째 목요일)라 그 다음 거래일부터 근월물이 2월물이다.
FIRST_CODE = "A05601"

SECOND_CODE = "A05602"

FIRST_DAYS = (date(2026, 1, 6), date(2026, 1, 7), date(2026, 1, 8))

SECOND_DAYS = (date(2026, 1, 9), date(2026, 1, 12), date(2026, 1, 13))

TREES = {
    "long": "config/tos_research_tenants/cp3-research-d-long",
    "short": "config/tos_research_tenants/cp3-research-d-short",
}

NEXT_BAR_MODEL = "next_bar_price"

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
    tree_key: str, daily: dict[str, int], *, halts: tuple[str, ...] = ()
) -> rsa.Run:
    return rsa.Run(
        tree_key=tree_key,
        code=FIRST_CODE,
        fill_model_id="next_bar_price",
        frame_sessions=tuple(sorted(daily)),
        decided_sessions=tuple(sorted(daily)),
        trades_by_day=dict.fromkeys(daily, 1),
        dropped_sessions=(),
        halts=halts,
        daily=tuple((day, Decimal(value)) for day, value in sorted(daily.items())),
    )


def test_combined_is_the_two_directions_of_the_same_day_and_diff_is_the_baseline_gap() -> (
    None
):
    """합산은 같은 날 두 방향의 합, 차이는 기준선과의 일별 차 — 손으로 센 값과 같다."""
    plan = rsa.SamplePlan.model_validate(_plan_document())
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
    rows = {
        (row["period"], row["series"]): row
        for row in rsa._metrics_rows(
            plan, runs, rc.load_research_assumptions().daily_metrics
        )
    }
    assert rows[("early", "combined")]["days"] == 1
    assert rows[("early", "combined")]["total_after_cost_krw"] == "350"
    assert rows[("both", "diff")]["total_after_cost_krw"] == "200"
    assert rows[("both", "combined")]["trades"] == 4


def test_a_halted_run_keeps_its_reason_and_gets_no_metric() -> None:
    """가정이 비어 멈춘 실행이 든 구간은 지표를 내지 않는다 — 0 으로 채우지 않는다."""
    plan = rsa.SamplePlan.model_validate(_plan_document())
    runs = [
        _run_of("long", {str(FIRST_DAYS[1]): 300}, halts=("SLIPPAGE_UNSET",)),
        _run_of("short", {str(FIRST_DAYS[1]): 50}),
    ]

    rows = {
        (row["period"], row["series"]): row
        for row in rsa._metrics_rows(
            plan, runs, rc.load_research_assumptions().daily_metrics
        )
    }

    assert rows[("early", "long")]["halts"] == [f"long:{FIRST_CODE}:SLIPPAGE_UNSET"]
    assert "sharpe_daily_annualized" not in rows[("early", "long")]
    assert "total_after_cost_krw" not in rows[("early", "long")]
    assert rows[("early", "short")]["halts"] == []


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
    # 합성 봉은 신호를 내지 않으므로 남는 사유는 «거래 없음» 하나뿐이어야 한다
    assert {halt for run in judgement.runs for halt in run.halts} == {
        HALT_NO_DAILY_SAMPLE
    }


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
