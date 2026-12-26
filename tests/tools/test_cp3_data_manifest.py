"""연구 입력 분봉 원장 — 계획 §5.1 의 도출 사실과 §8 의 중단 조건."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from shared.storage.market_data_store import ParquetMarketDataStore
from tools.tos_cp3 import data_manifest as dm
from tools.tos_cp3 import ingest_session_bars as ing

MINI = "A05610"

PREVIOUS = "A05609"

FULL = "A01612"

_OPEN = datetime(2026, 5, 4, 9, 0)

_PRICE = 420.00

_TICK = 0.02


def _bars(code: str, *, day: datetime, minutes: int, step: int = 1) -> list[dict]:
    rows = []
    for index in range(minutes):
        price = _PRICE + index * _TICK
        rows.append(
            {
                "code": code,
                "datetime": day + timedelta(minutes=index * step),
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "volume": 1,
            }
        )
    return rows


def _store(root: Path, code: str, rows: list[dict]) -> None:
    ParquetMarketDataStore(root, asset_class="futures").append_minute_bars(rows)
    assert (root / "futures" / "minute" / f"code={code}").exists()


@pytest.fixture
def market(tmp_path: Path) -> Path:
    """두 월물의 합성 분봉 — 실제 시세는 호스트에만 있고 공개 저장소에 두지 않는다."""
    root = tmp_path / "market"
    _store(root, PREVIOUS, _bars(PREVIOUS, day=_OPEN - timedelta(days=30), minutes=5))
    _store(root, MINI, _bars(MINI, day=_OPEN, minutes=4))
    return root


def _write(root: Path, manifest: dict[str, Any]) -> None:
    (root / dm.MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, allow_unicode=True), encoding="utf-8"
    )


def _declared(root: Path, **overrides: Any) -> dict[str, Any]:
    """도출한 원장에 선언 칸을 채워 파일로 쓴다."""
    manifest = dm.build_manifest(root, [PREVIOUS, MINI])
    manifest["datasets"][PREVIOUS].update({"previous_code": dm.FIRST})
    manifest["datasets"][MINI].update({"previous_code": PREVIOUS})
    manifest["datasets"][MINI].update(overrides)
    _write(root, manifest)
    return manifest


def _collected(root: Path, parts: dict[str, str]) -> None:
    (root / ing.COLLECTED_NAME).write_text(
        json.dumps({"schema": ing.COLLECTED_SCHEMA, "parts": parts}),
        encoding="utf-8",
    )


def _part_keys(root: Path, code: str) -> list[str]:
    base = root / "futures" / "minute" / f"code={code}"
    return sorted(path.relative_to(root).as_posix() for path in base.rglob("*.parquet"))


def test_the_facts_come_from_the_files_not_from_the_manifest(market: Path) -> None:
    """월물·기간·봉 수·세션 수는 Parquet 이 말한다 — 원장은 그 사본일 뿐이다."""
    facts = dm.dataset_facts(market, MINI)

    assert facts.product == "kospi200_mini"
    assert facts.contract_month == "2026-10"
    assert facts.bars == 4
    assert facts.sessions == 1
    assert facts.first_session == facts.last_session == "2026-05-04"
    assert facts.duplicate_timestamps == 0
    assert facts.no_trade_minutes == 0
    assert facts.off_grid_prices == 0


def test_a_minute_with_no_trade_is_counted_but_does_not_halt(tmp_path: Path) -> None:
    """허봉을 빼고 조회하므로 세션 안의 빈 분은 결손이 아니라 체결 없음이다."""
    root = tmp_path / "market"
    _store(root, MINI, _bars(MINI, day=_OPEN, minutes=3, step=2))

    facts = dm.dataset_facts(root, MINI)

    assert facts.bars == 3
    assert facts.no_trade_minutes == 2


def test_a_price_off_the_contracts_tick_grid_is_counted(tmp_path: Path) -> None:
    """미니 틱은 0.02 다 — 격자 밖 가격은 그 상품의 체결가일 수 없다."""
    root = tmp_path / "market"
    rows = _bars(MINI, day=_OPEN, minutes=2)
    rows[1]["close"] = _PRICE + 0.01
    _store(root, MINI, rows)

    assert dm.dataset_facts(root, MINI).off_grid_prices == 1


def test_a_code_no_contract_spec_resolves_is_refused(tmp_path: Path) -> None:
    """어느 상품인지 모르면 승수도 틱도 모른다 — 그 월물은 연구 입력이 될 수 없다."""
    root = tmp_path / "market"
    _store(root, "0001", _bars("0001", day=_OPEN, minutes=2))

    with pytest.raises(dm.DataManifestError, match=dm.HALT_UNKNOWN_PRODUCT):
        dm.dataset_facts(root, "0001")


def test_a_missing_manifest_halts_the_judgment(market: Path) -> None:
    """원장이 없으면 무엇을 본 것인지 적힌 곳이 없다(계획 §8)."""
    halts = dm.check_manifest(market, [MINI])

    assert halts == [f"{dm.HALT_MANIFEST_MISSING}:{market / dm.MANIFEST_NAME}"]


def test_a_manifest_that_disagrees_with_the_files_halts(market: Path) -> None:
    """원장이 파일과 다르면 그것은 다른 데이터의 기록이다."""
    _declared(market, bars=99)

    halts = dm.check_manifest(market, [MINI])

    assert halts == [f"{dm.HALT_MANIFEST_STALE}:{MINI}:bars"]


@pytest.mark.parametrize(
    "previous_code", [None, "A05599", MINI], ids=["unset", "unknown", "self"]
)
def test_an_unclear_roll_lineage_halts(market: Path, previous_code: str | None) -> None:
    """롤 전후가 서로 다른 월물임을 확인할 수 없으면 판정하지 않는다(계획 §5.1 · §8)."""
    _declared(market, previous_code=previous_code)

    halts = dm.check_manifest(market, [MINI])

    assert any(halt.startswith(dm.HALT_ROLL_LINEAGE_UNCLEAR) for halt in halts)


def test_a_collection_map_that_no_longer_matches_the_files_halts(market: Path) -> None:
    """출처는 선언이 아니라 도출 칸이다 — 지도가 바뀌면 원장은 다른 데이터의 기록이 된다."""
    _declared(market)
    assert dm.check_manifest(market, [PREVIOUS, MINI]) == []

    _collected(market, {_part_keys(market, MINI)[0]: f"{ing.TOKEN_COMMIT}{'a' * 40}"})

    assert dm.check_manifest(market, [MINI]) == [
        f"{dm.HALT_MANIFEST_STALE}:{MINI}:collected_revision"
    ]


def test_a_month_collected_under_two_sources_names_both(tmp_path: Path) -> None:
    """한 월물의 날들이 서로 다른 출처에서 왔으면 원장은 둘 다 적는다 — 운영자 결정 15."""
    root = tmp_path / "market"
    _store(root, MINI, _bars(MINI, day=_OPEN, minutes=2))
    _store(root, MINI, _bars(MINI, day=_OPEN + timedelta(days=1), minutes=2))
    _store(root, MINI, _bars(MINI, day=_OPEN + timedelta(days=2), minutes=2))
    keys = _part_keys(root, MINI)
    _collected(
        root,
        {
            keys[0]: f"{ing.TOKEN_COMMIT}{'b' * 40}",
            keys[1]: f"{ing.TOKEN_BACKFILL}2026-06-10T16:05:08",
        },
    )

    assert dm.dataset_facts(root, MINI).collected_revision == (
        f"commit {'b' * 12} (1일) · backfill-job 2026-06-10T16:05:08 (1일) · "
        f"{ing.UNKNOWN_LEGACY} (1일)"
    )


def test_a_collection_map_token_the_schema_does_not_declare_is_refused(
    market: Path,
) -> None:
    """출처 토큰이 꼴을 벗어나면 거부한다 — 지어낸 출처가 원장의 도출 칸으로 들어간다."""
    _collected(market, {_part_keys(market, MINI)[0]: "deadbeef"})

    with pytest.raises(dm.DataManifestError, match=ing.COLLECTED_NAME):
        dm.dataset_facts(market, MINI)


def test_mixing_two_products_in_one_manifest_halts(market: Path) -> None:
    """mini 와 full 은 승수도 틱도 다르다 — 한 구간으로 합치면 어느 상품의 성적도 아니다."""
    _store(market, FULL, _bars(FULL, day=_OPEN, minutes=2))
    manifest = _declared(market)
    manifest["datasets"][FULL] = dm.dataset_facts(market, FULL).as_json()
    manifest["datasets"][FULL].update({"previous_code": dm.FIRST})
    _write(market, manifest)

    halts = dm.check_manifest(market, [MINI, FULL])

    assert any(halt.startswith(dm.HALT_MIXED_PRODUCTS) for halt in halts)


def test_a_manifest_that_matches_its_files_and_lineage_passes(market: Path) -> None:
    """파일과 맞고 계보가 분명하면 중단 사유가 없다."""
    _declared(market)

    assert dm.check_manifest(market, [PREVIOUS, MINI]) == []


def test_rebuilding_carries_the_declared_values_forward(market: Path) -> None:
    """선언 칸은 파일에서 도출되지 않는다 — 다시 지으면서 지워 버리면 운영자가 다시 적어야 한다."""
    _declared(market)

    rebuilt = dm.build_manifest(market, [PREVIOUS, MINI])

    assert rebuilt["datasets"][MINI]["previous_code"] == PREVIOUS


def test_build_writes_nothing_without_write(market: Path) -> None:
    """``ingest-bars`` 와 같게 기본은 dry-run 이다."""
    assert dm.main(["build", "--data-root", str(market), "--code", MINI]) == 0
    assert not (market / dm.MANIFEST_NAME).exists()

    assert (
        dm.main(["build", "--data-root", str(market), "--code", MINI, "--write"]) == 0
    )
    assert (market / dm.MANIFEST_NAME).exists()


def test_the_manifest_records_the_official_collection_facts(market: Path) -> None:
    """어떤 TR 로 몇 건씩 모았는지가 원장에 남는다 — 공식 예제가 말하는 수집 경로의 사실이다."""
    manifest = dm.build_manifest(market, [MINI])

    assert manifest["tr_id"] == "FHKIF03020200"
    assert manifest["page_rows"] == 102
    assert manifest["datasets"][MINI]["raw_response_digest"] is None


def test_a_declared_month_whose_files_are_gone_halts(market: Path) -> None:
    """원장에만 남은 월물은 «맞다» 가 아니다 — 가운데가 빠진 구간을 연구에 쓰게 된다."""
    _declared(market)
    shutil.rmtree(market / "futures" / "minute" / f"code={PREVIOUS}")

    halts = dm.check_manifest(
        market, dm.targets_for_check(dm.read_manifest(market), [MINI])
    )

    assert halts == [f"{dm.HALT_DATASET_FILES_MISSING}:{PREVIOUS}"]


def test_rebuilding_one_month_keeps_the_others(market: Path) -> None:
    """원장은 gitignore 된 파일이다 — 한 월물만 다시 지으면서 나머지를 떨어뜨리면 되살릴 곳이 없다."""
    _declared(market)

    rebuilt = dm.build_manifest(market, [MINI])

    assert set(rebuilt["datasets"]) == {PREVIOUS, MINI}
    assert rebuilt["datasets"][PREVIOUS]["previous_code"] == dm.FIRST


def test_a_previous_month_that_is_not_earlier_halts(market: Path) -> None:
    """앞 월물은 계약월이 더 일러야 한다 — 뒤를 가리키면 계보가 순환한다."""
    manifest = _declared(market)
    manifest["datasets"][PREVIOUS]["previous_code"] = MINI
    _write(market, manifest)

    halts = dm.check_manifest(market, [PREVIOUS, MINI])

    assert halts == [f"{dm.HALT_ROLL_LINEAGE_UNCLEAR}:{PREVIOUS}:{MINI}:not_earlier"]


def test_a_manifest_key_the_schema_does_not_declare_is_refused(market: Path) -> None:
    """모르는 키를 조용히 넘기면 오타 하나로 선언 칸이 빈 채로 통과한다."""
    manifest = _declared(market)
    manifest["datasets"][MINI]["collected_revison"] = "deadbeef"
    _write(market, manifest)

    with pytest.raises(dm.DataManifestError):
        dm.read_manifest(market)


def test_a_bar_without_a_price_is_counted_apart_from_the_tick_grid(
    tmp_path: Path,
) -> None:
    """값이 빈 가격은 «격자 밖» 이 아니다 — 같은 칸에 세면 어느 쪽인지 알 수 없다."""
    root = tmp_path / "market"
    rows = _bars(MINI, day=_OPEN, minutes=2)
    rows[1]["close"] = float("nan")
    _store(root, MINI, rows)

    facts = dm.dataset_facts(root, MINI)

    assert facts.unpriced_bars == 1
    assert facts.off_grid_prices == 0
