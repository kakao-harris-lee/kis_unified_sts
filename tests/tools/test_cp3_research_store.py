"""연구용 저장본 짓기 — 영업일 도장, 출처 지도, 그리고 닫히는 실패 셋."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from shared.storage.config import StorageConfig
from tools.tos_cp3 import data_manifest as dm
from tools.tos_cp3 import ingest_session_bars as ing
from tools.tos_cp3 import research_store as rs

MINI = "A05610"

COMMIT = "a" * 40

OPEN_HOUR = 9

PRICE = 420.00

TICK = 0.02


def _rows(bsop: str, *, minutes: int) -> list[dict[str, str]]:
    """합성 원문 행 — 실제 시세는 호스트에만 있고 공개 저장소에 두지 않는다."""
    rows = []
    for index in range(minutes):
        price = f"{PRICE + index * TICK:.2f}"
        hour = OPEN_HOUR + index // 60
        rows.append(
            {
                "stck_bsop_date": bsop,
                "stck_cntg_hour": f"{hour:02d}{index % 60:02d}00",
                "futs_oprc": price,
                "futs_hgpr": price,
                "futs_lwpr": price,
                "futs_prpr": price,
                "cntg_vol": "1",
                "acml_tr_pbmn": "1",
            }
        )
    return rows


def _write_page(capture: Path, name: str, body: dict[str, Any]) -> tuple[str, int]:
    """쪽 하나를 쓰고 ``(그 바이트의 digest, 행 수)``."""
    path = capture / name
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest(), len(body.get("output2") or [])


def _capture(root: Path, pages: list[tuple[str, date, list[dict[str, str]]]]) -> Path:
    """``HEADER.json`` · ``manifest.jsonl`` · ``raw/`` 를 갖춘 수집 디렉터리."""
    root.mkdir(parents=True, exist_ok=True)
    (root / rs.HEADER_NAME).write_text(
        json.dumps({"purpose": "synthetic", "repo_commit": COMMIT}), encoding="utf-8"
    )
    lines = []
    for index, (code, requested, rows) in enumerate(pages, start=1):
        name = f"raw/{code}/{requested.strftime('%Y%m%d')}/page-{index}.json"
        digest, count = _write_page(
            root, name, {"output1": {}, "output2": rows, "rt_cd": "0"}
        )
        lines.append(
            json.dumps(
                {
                    "code": code,
                    "day": requested.isoformat(),
                    "page": index,
                    "file": name,
                    "row_count": count,
                    "raw_payload_digest": digest,
                    "rt_cd": "0",
                    "msg_cd": "MCA00000",
                }
            )
        )
    (root / rs.PAGE_MANIFEST_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


REQUESTED_HOLIDAY = date(2026, 10, 5)

BUSINESS_DAY = date(2026, 10, 2)

SECOND_DAY = date(2026, 10, 6)


@pytest.fixture
def capture(tmp_path: Path) -> Path:
    """쪽 셋 — 한 쪽은 휴장일을 물어 앞 거래일 봉이 돌아온 경우다."""
    return _capture(
        tmp_path / "capture",
        [
            (MINI, REQUESTED_HOLIDAY, _rows("20261002", minutes=20)),
            (MINI, BUSINESS_DAY, _rows("20261002", minutes=30)),
            (MINI, SECOND_DAY, _rows("20261006", minutes=25)),
        ],
    )


def _day_dir(out_root: Path, day: date) -> Path:
    return (
        out_root
        / "futures"
        / "minute"
        / f"code={MINI}"
        / f"year={day.year}"
        / f"month={day.month:02d}"
        / f"day={day.isoformat()}"
    )


def test_bars_are_dated_by_business_date_and_the_ledger_reads_their_origin(
    capture: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_root = tmp_path / "research_kis"

    assert (
        rs.main(
            [
                "--capture",
                str(capture),
                "--out-root",
                str(out_root),
                "--write",
                "--json",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)

    assert report["pages"] == 3
    assert report["rows"] == 75
    # 겹친 30분은 먼저 온 쪽이 남고, 나머지 25분이 둘째 날이다
    assert report["bars"] == 55
    assert report["written_bars"] == 55
    assert report["code_days"] == 2
    assert report["other_business_date_rows"] == 20
    assert report["duplicate_minutes"] == 20
    assert report["conflicting_minutes"] == 0

    assert _day_dir(out_root, BUSINESS_DAY).is_dir()
    assert _day_dir(out_root, SECOND_DAY).is_dir()
    # SAFETY: 요청한 휴장일에는 하루가 생기지 않아야 한다 — 생기면 열리지 않은 날이 표본에 들어간다
    assert not _day_dir(out_root, REQUESTED_HOLIDAY).exists()

    assert dm.main(["build", "--data-root", str(out_root), "--write"]) == 0
    manifest = yaml.safe_load((out_root / dm.MANIFEST_NAME).read_text(encoding="utf-8"))
    manifest["datasets"][MINI]["previous_code"] = dm.FIRST
    (out_root / dm.MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, allow_unicode=True), encoding="utf-8"
    )

    assert dm.main(["check", "--data-root", str(out_root)]) == 0
    facts = dm.dataset_facts(out_root, MINI)
    assert facts.collected_revision == f"commit {COMMIT[:12]} (2일)"
    assert ing.UNKNOWN_LEGACY not in facts.collected_revision


def test_rebuilding_the_same_capture_gives_the_same_digest(
    capture: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_root = tmp_path / "research_kis"
    argv = ["--capture", str(capture), "--out-root", str(out_root), "--write", "--json"]

    assert rs.main(argv) == 0
    first = json.loads(capsys.readouterr().out)
    assert rs.main(argv) == 0
    second = json.loads(capsys.readouterr().out)

    assert second["digest"] == first["digest"]
    assert second["existing_code_days"] == 2


def _break_rt_cd(capture: Path) -> None:
    record = json.loads((capture / rs.PAGE_MANIFEST_NAME).read_text().splitlines()[1])
    digest, _rows = _write_page(
        capture, record["file"], {"output1": {}, "output2": [], "rt_cd": "1"}
    )
    lines = (capture / rs.PAGE_MANIFEST_NAME).read_text().splitlines()
    lines[1] = json.dumps({**record, "raw_payload_digest": digest, "rt_cd": "1"})
    (capture / rs.PAGE_MANIFEST_NAME).write_text("\n".join(lines) + "\n")


def _break_digest(capture: Path) -> None:
    record = json.loads((capture / rs.PAGE_MANIFEST_NAME).read_text().splitlines()[1])
    body = json.loads((capture / record["file"]).read_text())
    body["output2"][0]["futs_prpr"] = "999.99"
    (capture / record["file"]).write_text(json.dumps(body, ensure_ascii=False))


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        pytest.param(_break_rt_cd, "rt_cd", id="rt_cd"),
        pytest.param(_break_digest, "digest", id="digest"),
    ],
)
def test_one_bad_page_writes_nothing(
    capture: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    mutate: Callable[[Path], None],
    fragment: str,
) -> None:
    out_root = tmp_path / "research_kis"
    mutate(capture)

    assert (
        rs.main(["--capture", str(capture), "--out-root", str(out_root), "--write"])
        == 2
    )

    assert fragment in capsys.readouterr().err
    assert not out_root.exists()


def test_the_production_store_root_is_refused(
    capture: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    configured = Path(StorageConfig.load_or_default().market_data.parquet.root)
    out_root = tmp_path.joinpath(*configured.parts)

    assert (
        rs.main(["--capture", str(capture), "--out-root", str(out_root), "--write"])
        == 2
    )

    assert "운영 저장본" in capsys.readouterr().err
    assert not out_root.exists()


def _linked_production_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """입력 A — `data/market` 자체가 다른 자리로 가는 링크다(푼 이름은 `data/market` 이 아니다)."""
    production = tmp_path / "elsewhere" / "store"
    (production / "futures" / "minute").mkdir(parents=True)
    checkout = tmp_path / "checkout" / "data"
    checkout.mkdir(parents=True)
    (checkout / "market").symlink_to(production, target_is_directory=True)
    return checkout / "market", production


def _linked_asset_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """입력 B — `--out-root` 는 새 자리인데 그 안의 `futures` 가 운영 쪽 링크다."""
    production = tmp_path / "checkout" / "data" / "market"
    (production / "futures").mkdir(parents=True)
    out_root = tmp_path / "research_kis"
    out_root.mkdir()
    (out_root / "futures").symlink_to(production / "futures", target_is_directory=True)
    return out_root, production


def _env_points_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """입력 C — env 가 다른 절대 경로를 가리켜 설정이 운영 저장본을 말하지 않는다."""
    monkeypatch.setenv("MARKET_DATA_PARQUET_ROOT", str(tmp_path / "elsewhere"))
    production = tmp_path / "checkout" / "data" / "market"
    production.mkdir(parents=True)
    return production, production


@pytest.mark.parametrize(
    "prepare",
    [
        pytest.param(_linked_production_root, id="linked-root"),
        pytest.param(_linked_asset_dir, id="linked-asset-dir"),
        pytest.param(_env_points_elsewhere, id="env-elsewhere"),
    ],
)
def test_links_and_env_do_not_slip_past_the_production_refusal(
    capture: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prepare: Callable[[Path, pytest.MonkeyPatch], tuple[Path, Path]],
) -> None:
    out_root, production = prepare(tmp_path, monkeypatch)

    assert (
        rs.main(["--capture", str(capture), "--out-root", str(out_root), "--write"])
        == 2
    )

    assert "운영 저장본" in capsys.readouterr().err
    assert list(production.rglob("*.parquet")) == []


def test_a_minute_that_comes_twice_with_different_values_keeps_the_first(
    tmp_path: Path,
) -> None:
    first = _rows("20261002", minutes=2)
    later = [{**first[1], "futs_prpr": f"{PRICE + 9 * TICK:.2f}"}]
    capture = _capture(
        tmp_path / "capture",
        [(MINI, BUSINESS_DAY, first), (MINI, BUSINESS_DAY, later)],
    )

    build = rs.plan_build([capture], tmp_path / "research_kis")

    assert build.counts["duplicate_minutes"] == 1
    assert build.counts["conflicting_minutes"] == 1
    assert len(build.days) == 1
    kept = build.days[0].minutes[datetime(2026, 10, 2, 9, 1)]
    assert kept[3] == float(first[1]["futs_prpr"]) != float(later[0]["futs_prpr"])


def test_a_capture_without_a_commit_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capture = _capture(
        tmp_path / "capture",
        [(MINI, BUSINESS_DAY, _rows("20261002", minutes=5))],
    )
    (capture / rs.HEADER_NAME).write_text(
        json.dumps({"repo_commit": COMMIT[:7]}), encoding="utf-8"
    )
    out_root = tmp_path / "research_kis"

    assert (
        rs.main(["--capture", str(capture), "--out-root", str(out_root), "--write"])
        == 2
    )

    assert "출처 토큰" in capsys.readouterr().err
    assert not out_root.exists()
