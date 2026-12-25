#!/usr/bin/env python3
"""연구 입력 분봉의 원장 — 월물마다 무엇을 모았는지, 그것이 파일과 맞는지(계획 §5.1)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import export_bars, quote_client  # noqa: E402
from tools.tos_cp3.ingest_session_bars import (  # noqa: E402
    TIMEFRAME,
    _codes,
    default_data_root,
)
from tools.tos_cp3.produce_fields import AssetClass, contract_spec_for  # noqa: E402

__all__ = [
    "FIRST",
    "HALT_COLLECTION_REVISION_UNSET",
    "HALT_MANIFEST_MISSING",
    "HALT_MANIFEST_STALE",
    "HALT_MIXED_PRODUCTS",
    "HALT_ROLL_LINEAGE_UNCLEAR",
    "HALT_UNKNOWN_PRODUCT",
    "MANIFEST_NAME",
    "SCHEMA",
    "DataManifestError",
    "DatasetFacts",
    "build_manifest",
    "check_manifest",
    "dataset_facts",
    "main",
    "select_codes",
]

SCHEMA = "tos-market-manifest/1"

MANIFEST_NAME = "manifest.yaml"

ASSET_CLASS: AssetClass = "futures"

FIRST = "FIRST"

HALT_MANIFEST_MISSING = "MANIFEST_MISSING"
HALT_MANIFEST_STALE = "MANIFEST_STALE"
HALT_ROLL_LINEAGE_UNCLEAR = "ROLL_LINEAGE_UNCLEAR"
HALT_COLLECTION_REVISION_UNSET = "COLLECTION_REVISION_UNSET"
HALT_MIXED_PRODUCTS = "MIXED_PRODUCTS"
HALT_UNKNOWN_PRODUCT = "UNKNOWN_PRODUCT"

# SAFETY: 공식 예제(koreainvestment/open-trading-api examples_llm/domestic_futureoption/inquire_time_fuopchartprice)가 말하는 실전계좌 한 호출 상한이다 — 이 수를 잘못 적으면 «몇 번 조회해 모은 구간인가» 가 틀리고, 재수집으로 대조할 때 쪽수가 맞지 않는다
PAGE_ROWS = 102

NO_TRADE_MINUTES_NOTE = (
    "세션 안의 빠진 분은 결손이 아니라 «그 분에 체결이 없었다» 다 — 생산자가 "
    "FID_FAKE_TICK_INCU_YN=N 으로 조회하므로 허봉이 오지 않는다(공식 예제 "
    "inquire_time_fuopchartprice). 그래서 이 수는 중단 사유가 아니라 세션 밀도의 설명이다."
)

RAW_DIGEST_NOTE = (
    "원문 응답은 보관하지 않는다 — 지금 수집 경로는 정규화한 분봉만 Parquet 로 남기므로 "
    "원문 해시를 다시 계산할 방법이 없다. 원문 대조가 필요해지면 수집 때 함께 남겨야 한다."
)

_PRICE_COLUMNS = ("open", "high", "low", "close")

_DECLARED_KEYS = ("collected_revision", "previous_code")


class DataManifestError(RuntimeError):
    """원장을 만들거나 대조할 수 없다."""


@dataclass(frozen=True)
class DatasetFacts:
    """한 월물에 대해 **파일이** 말하는 것 전부."""

    code: str
    product: str
    contract_month: str
    tick_size_points: float
    first_session: str
    last_session: str
    sessions: int
    bars: int
    bars_per_session_min: int
    bars_per_session_max: int
    duplicate_timestamps: int
    no_trade_minutes: int
    off_grid_prices: int
    normalized_digest: str

    def as_json(self) -> dict[str, Any]:
        """원장에 적히는 모양. 선언 칸(`collected_revision` · `previous_code`)은 빼고."""
        return {
            "product": self.product,
            "contract_month": self.contract_month,
            "tick_size_points": self.tick_size_points,
            "first_session": self.first_session,
            "last_session": self.last_session,
            "sessions": self.sessions,
            "bars": self.bars,
            "bars_per_session_min": self.bars_per_session_min,
            "bars_per_session_max": self.bars_per_session_max,
            "duplicate_timestamps": self.duplicate_timestamps,
            "no_trade_minutes": self.no_trade_minutes,
            "off_grid_prices": self.off_grid_prices,
            "normalized_digest": self.normalized_digest,
            "raw_response_digest": None,
        }


def _contract_month(code: str) -> str:
    """``A05610`` → ``2026-10``. 월물 코드의 마지막 세 자리가 연 한 자리 + 월 두 자리다."""
    tail = code[-3:]
    if not tail.isdigit():
        raise DataManifestError(f"{code}: 월물 코드에서 연·월을 읽을 수 없다")
    month = int(tail[1:])
    if not 1 <= month <= 12:
        raise DataManifestError(f"{code}: 월물 {tail} 의 월이 1~12 가 아니다")
    # SAFETY: 연은 한 자리뿐이라 10년마다 돌아온다 — 2020년대 안에서만 맞는 해석이고, 같은 저장소에 2030년대 월물이 섞이면 이 줄부터 고쳐야 한다
    return f"202{tail[0]}-{month:02d}"


def _files(root: Path, code: str) -> list[str]:
    directory = root / ASSET_CLASS / TIMEFRAME / f"code={code}"
    files = sorted(str(path) for path in directory.rglob("*.parquet"))
    if not files:
        raise DataManifestError(f"{code}: {directory} 아래에 Parquet 파일이 없다")
    return files


def dataset_facts(
    root: Path, code: str, *, execution_yaml: Path = export_bars.CONTRACT_SPEC_CONFIG
) -> DatasetFacts:
    """한 월물의 Parquet 파일들이 말하는 사실 — 읽기만 한다."""
    try:
        spec = contract_spec_for(
            code, asset_class=ASSET_CLASS, execution_yaml=execution_yaml
        )
    except ValueError as exc:
        raise DataManifestError(f"{HALT_UNKNOWN_PRODUCT}:{code} — {exc}") from exc
    tick_units = round(spec.tick_size_points * 100)
    if tick_units < 1:
        raise DataManifestError(
            f"{code}: 틱 {spec.tick_size_points} 가 ×100 에서 0 이다"
        )

    import duckdb

    files = _files(root, code)
    connection = duckdb.connect(database=":memory:")
    try:
        row = connection.execute(
            f"""
            WITH bars AS (
                SELECT datetime, CAST(day AS VARCHAR) AS day, volume,
                       {", ".join(f"CAST(round({name} * 100) AS BIGINT) AS {name}_x100" for name in _PRICE_COLUMNS)}
                FROM read_parquet(?, union_by_name = true, hive_partitioning = true)
            ), per_session AS (
                SELECT day, count(*) AS c,
                       (epoch(max(datetime)) - epoch(min(datetime))) / 60 + 1 AS span
                FROM bars GROUP BY day
            )
            SELECT (SELECT count(*) FROM bars),
                   (SELECT count(DISTINCT datetime) FROM bars),
                   (SELECT min(day) FROM bars),
                   (SELECT max(day) FROM bars),
                   (SELECT count(*) FROM per_session),
                   (SELECT min(c) FROM per_session),
                   (SELECT max(c) FROM per_session),
                   (SELECT CAST(sum(span - c) AS BIGINT) FROM per_session),
                   (SELECT count(*) FROM bars
                     WHERE {" OR ".join(f"{name}_x100 % ? <> 0" for name in _PRICE_COLUMNS)}),
                   (SELECT sha256(string_agg(line, chr(10) ORDER BY line)) FROM (
                        SELECT concat_ws('|', CAST(epoch_ms(datetime) AS BIGINT),
                               {", ".join(f"{name}_x100" for name in _PRICE_COLUMNS)},
                               volume) AS line FROM bars))
            """,
            [files, *([tick_units] * len(_PRICE_COLUMNS))],
        ).fetchone()
    finally:
        connection.close()
    if row is None or not row[0]:
        raise DataManifestError(f"{code}: 읽을 수 있는 봉이 없다")
    return DatasetFacts(
        code=code,
        product=spec.name,
        contract_month=_contract_month(code),
        tick_size_points=spec.tick_size_points,
        first_session=str(row[2]),
        last_session=str(row[3]),
        sessions=int(row[4]),
        bars=int(row[0]),
        bars_per_session_min=int(row[5]),
        bars_per_session_max=int(row[6]),
        duplicate_timestamps=int(row[0]) - int(row[1]),
        no_trade_minutes=int(row[7] or 0),
        off_grid_prices=int(row[8]),
        normalized_digest=str(row[9]),
    )


def select_codes(root: Path, product: str) -> list[str]:
    """저장소에서 ``product`` 로 풀리는 월물 코드들 — mini 와 full 을 섞지 않으려는 것이다."""
    selected: list[str] = []
    for code in _codes(root, ASSET_CLASS):
        try:
            spec = contract_spec_for(
                code,
                asset_class=ASSET_CLASS,
                execution_yaml=export_bars.CONTRACT_SPEC_CONFIG,
            )
        except ValueError:
            continue
        if spec.name == product:
            selected.append(code)
    return selected


def build_manifest(root: Path, codes: Sequence[str]) -> dict[str, Any]:
    """파일에서 도출한 원장. 선언 칸은 기존 원장에서 이어받고, 없으면 ``null`` 로 남긴다."""
    previous = _read_manifest(root) or {}
    recorded = previous.get("datasets") if isinstance(previous, dict) else None
    recorded = recorded if isinstance(recorded, dict) else {}
    datasets: dict[str, Any] = {}
    for code in codes:
        facts = dataset_facts(root, code).as_json()
        carried = recorded.get(code)
        for key in _DECLARED_KEYS:
            value = carried.get(key) if isinstance(carried, dict) else None
            facts[key] = value
        datasets[code] = facts
    return {
        "schema": SCHEMA,
        "root": str(root),
        "asset_class": ASSET_CLASS,
        "timeframe": TIMEFRAME,
        "tr_id": quote_client.TR,
        "page_rows": PAGE_ROWS,
        "no_trade_minutes_note": NO_TRADE_MINUTES_NOTE,
        "raw_response_digest_note": RAW_DIGEST_NOTE,
        "datasets": datasets,
    }


def _read_manifest(root: Path) -> dict[str, Any] | None:
    path = root / MANIFEST_NAME
    if not path.exists():
        return None
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise DataManifestError(f"{path}: 최상위가 매핑이어야 한다")
    return loaded


def check_manifest(root: Path, codes: Sequence[str]) -> list[str]:
    """성과 판정을 멈추는 사유들(계획 §8). 비어 있으면 이 입력으로 판정해도 된다."""
    manifest = _read_manifest(root)
    if manifest is None:
        return [f"{HALT_MANIFEST_MISSING}:{root / MANIFEST_NAME}"]
    recorded = manifest.get("datasets")
    if not isinstance(recorded, dict):
        return [f"{HALT_MANIFEST_MISSING}:datasets"]

    halts: list[str] = []
    products = {
        str(entry.get("product"))
        for entry in recorded.values()
        if isinstance(entry, dict)
    }
    if len(products) > 1:
        # SAFETY: mini 와 full 은 승수도 틱도 다르다 — 한 원장에 섞이면 두 상품의 봉이 한 연구 구간으로 합쳐지고, 그 성적은 어느 상품의 것도 아니다(계획 §5.1 · §8)
        halts.append(f"{HALT_MIXED_PRODUCTS}:{','.join(sorted(products))}")

    for code in codes:
        entry = recorded.get(code)
        if not isinstance(entry, dict):
            halts.append(f"{HALT_MANIFEST_MISSING}:{code}")
            continue
        facts = dataset_facts(root, code).as_json()
        drifted = [key for key, value in facts.items() if entry.get(key) != value]
        if drifted:
            # SAFETY: 원장이 파일과 다르면 그 원장은 다른 데이터의 기록이다 — 그대로 두면 판정이 «봉 5,330개를 봤다» 고 적으면서 실제로는 다시 수집된 다른 구간을 본다
            halts.append(f"{HALT_MANIFEST_STALE}:{code}:{','.join(sorted(drifted))}")
        if not entry.get("collected_revision"):
            halts.append(f"{HALT_COLLECTION_REVISION_UNSET}:{code}")
        halts.extend(_roll_halts(code, entry, recorded))
    return halts


def _roll_halts(
    code: str, entry: dict[str, Any], recorded: dict[str, Any]
) -> list[str]:
    """이 월물의 계보가 분명한가 — 앞 월물이 원장에 있거나, 수집의 시작이라고 적혀 있거나."""
    previous = entry.get("previous_code")
    if not previous:
        return [f"{HALT_ROLL_LINEAGE_UNCLEAR}:{code}:previous_code"]
    if previous == FIRST:
        return []
    if previous not in recorded:
        # SAFETY: 앞 월물이 원장에 없으면 접합을 확인할 방법이 없다 — 롤 전후가 서로 다른 월물임을 지키지 못하면 월물 경계의 가격 차이가 실제 갭으로 섞여 들어간다(계획 §5.1)
        return [f"{HALT_ROLL_LINEAGE_UNCLEAR}:{code}:{previous}"]
    if previous == code:
        return [f"{HALT_ROLL_LINEAGE_UNCLEAR}:{code}:self"]
    return []


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["build", "check"])
    parser.add_argument("--data-root", default=None, metavar="DIR")
    parser.add_argument(
        "--product",
        default="kospi200_mini",
        help="config/execution.yaml 의 계약 규격 이름 — 이 상품의 월물만 본다",
    )
    parser.add_argument(
        "--code", action="append", default=None, help="월물 코드 (반복 가능)"
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help=f"build: 도출한 원장을 {MANIFEST_NAME} 에 쓴다. 없으면 출력만 한다",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = Path(args.data_root) if args.data_root else default_data_root()
    try:
        codes = list(args.code) if args.code else select_codes(root, args.product)
        if not codes:
            raise DataManifestError(
                f"{root}: {args.product} 로 풀리는 월물이 없다 — --code 로 지정하거나 "
                "--product 를 확인한다"
            )
        if args.mode == "build":
            manifest = build_manifest(root, codes)
            text = yaml.safe_dump(manifest, allow_unicode=True, sort_keys=True)
            if args.write:
                (root / MANIFEST_NAME).write_text(text, encoding="utf-8")
                print(f"wrote {root / MANIFEST_NAME} ({len(codes)} datasets)")
                return 0
            print(text, end="")
            return 0
        halts = check_manifest(root, codes)
    except DataManifestError as exc:
        print(f"data manifest refused: {exc}", file=sys.stderr)
        return 2
    if halts:
        print("성과 판정 중단:", file=sys.stderr)
        for halt in halts:
            print(f"  {halt}", file=sys.stderr)
        return 1
    print(f"ok {len(codes)} datasets — 원장이 파일과 맞고 계보가 분명하다")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
