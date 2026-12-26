#!/usr/bin/env python3
"""연구 입력 분봉의 원장 — 월물마다 무엇을 모았는지, 그것이 파일과 맞는지(계획 §5.1)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import export_bars, quote_client  # noqa: E402
from tools.tos_cp3.ingest_session_bars import (  # noqa: E402
    TIMEFRAME,
    TOKEN_BACKFILL,
    TOKEN_COMMIT,
    UNKNOWN_LEGACY,
    IngestRefusal,
    _codes,
    default_data_root,
    read_collected,
)
from tools.tos_cp3.produce_fields import AssetClass, contract_spec_for  # noqa: E402

__all__ = [
    "FIRST",
    "HALT_DATASET_FILES_MISSING",
    "HALT_MANIFEST_MISSING",
    "HALT_MANIFEST_STALE",
    "HALT_MIXED_PRODUCTS",
    "HALT_ROLL_LINEAGE_UNCLEAR",
    "HALT_UNKNOWN_PRODUCT",
    "MANIFEST_NAME",
    "SCHEMA",
    "DataManifestError",
    "DatasetEntry",
    "DatasetFacts",
    "Manifest",
    "build_manifest",
    "check_manifest",
    "collected_revision",
    "dataset_facts",
    "main",
    "read_manifest",
    "select_codes",
    "targets_for_check",
]

SCHEMA = "tos-market-manifest/1"

MANIFEST_NAME = "manifest.yaml"

ASSET_CLASS: AssetClass = "futures"

FIRST = "FIRST"

HALT_MANIFEST_MISSING = "MANIFEST_MISSING"
HALT_MANIFEST_STALE = "MANIFEST_STALE"
HALT_ROLL_LINEAGE_UNCLEAR = "ROLL_LINEAGE_UNCLEAR"
HALT_MIXED_PRODUCTS = "MIXED_PRODUCTS"
HALT_UNKNOWN_PRODUCT = "UNKNOWN_PRODUCT"

HALT_DATASET_FILES_MISSING = "DATASET_FILES_MISSING"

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

_DECLARED_KEYS = ("previous_code",)

_SHORT_SHA = 12

# SAFETY: 값이 없거나 NaN 인 가격은 ×100 정수로 만들지 않는다 — NaN 을 BIGINT 로 변환하면 월물 하나가 통째로 거부되고, NULL 을 그대로 나머지 연산에 넣으면 결과가 NULL 이라 «격자 밖» 으로도 세지 않아 조용히 사라진다
_SCALED = (
    "CASE WHEN {name} IS NULL OR isnan({name}) THEN NULL "
    "ELSE CAST(round({name} * 100) AS BIGINT) END AS {name}_x100"
)


class DataManifestError(RuntimeError):
    """원장을 만들거나 대조할 수 없다."""


class _Declared(BaseModel):
    """원장의 모양은 손으로 검사하지 않는다 — `venue/_policy_primitives.py` 의 관례."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class DatasetEntry(_Declared):
    """한 월물에 대해 원장이 적는 것 — 도출한 사실 + 파일이 말할 수 없는 선언 하나."""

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
    unpriced_bars: int
    normalized_digest: str
    raw_response_digest: str | None
    collected_revision: str
    previous_code: str | None


class Manifest(_Declared):
    """``data/market/manifest.yaml`` 전체."""

    schema_id: str = Field(alias="schema")
    root: str
    asset_class: str
    timeframe: str
    tr_id: str
    page_rows: int
    no_trade_minutes_note: str
    raw_response_digest_note: str
    datasets: dict[str, DatasetEntry]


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
    unpriced_bars: int
    normalized_digest: str
    collected_revision: str

    def as_json(self) -> dict[str, Any]:
        """원장에 적히는 모양. 선언 칸(`previous_code`)은 빼고."""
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
            "unpriced_bars": self.unpriced_bars,
            "normalized_digest": self.normalized_digest,
            "raw_response_digest": None,
            "collected_revision": self.collected_revision,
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
    return sorted(str(path) for path in directory.rglob("*.parquet"))


def _collected_parts(root: Path) -> Mapping[str, str]:
    """``collected.json`` 이 말하는 part → 출처 토큰. 지도가 없으면 빈 지도다."""
    try:
        recorded = read_collected(root)
    except IngestRefusal as exc:
        raise DataManifestError(str(exc)) from exc
    return {} if recorded is None else recorded.parts


def _day_of(key: str) -> str:
    """그 part 가 담은 거래일 — 경로의 ``day=`` 조각."""
    for segment in key.split("/"):
        if segment.startswith("day="):
            return segment.removeprefix("day=")
    return key


def collected_revision(
    root: Path, files: Sequence[str], parts: Mapping[str, str]
) -> str:
    """그 월물의 파일들이 말하는 출처 — 토큰 종류마다 요약한 결정적 문자열."""
    commits: set[str] = set()
    jobs: set[str] = set()
    days: dict[str, set[str]] = {TOKEN_COMMIT: set(), TOKEN_BACKFILL: set(), "": set()}
    for name in files:
        key = Path(name).relative_to(root).as_posix()
        token = parts.get(key)
        if token is None:
            days[""].add(_day_of(key))
        elif token.startswith(TOKEN_COMMIT):
            commits.add(token.removeprefix(TOKEN_COMMIT)[:_SHORT_SHA])
            days[TOKEN_COMMIT].add(_day_of(key))
        else:
            jobs.add(token.removeprefix(TOKEN_BACKFILL))
            days[TOKEN_BACKFILL].add(_day_of(key))
    pieces: list[str] = []
    if commits:
        pieces.append(
            f"commit {','.join(sorted(commits))} ({len(days[TOKEN_COMMIT])}일)"
        )
    if jobs:
        span = min(jobs) if len(jobs) == 1 else f"{min(jobs)}..{max(jobs)}"
        pieces.append(f"backfill-job {span} ({len(days[TOKEN_BACKFILL])}일)")
    if days[""]:
        # SAFETY: 지도에 없는 part 는 «출처를 모른다» 이지 «출처가 없다» 가 아니다 — 빼고 적으면 그 월물이 기록된 구간만으로 모인 것처럼 보이고, 수집 기록이 없는 날이 Gate 3 표본에 섞여도 원장이 말해 주지 않는다(운영자 결정 15)
        pieces.append(f"{UNKNOWN_LEGACY} ({len(days[''])}일)")
    return " · ".join(pieces)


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
    if not files:
        raise DataManifestError(
            f"{HALT_DATASET_FILES_MISSING}:{code} — "
            f"{root / ASSET_CLASS / TIMEFRAME / f'code={code}'} 아래에 Parquet 파일이 없다"
        )
    connection = duckdb.connect(database=":memory:")
    try:
        row = connection.execute(
            f"""
            WITH bars AS (
                SELECT datetime, CAST(day AS VARCHAR) AS day, volume,
                       {", ".join(_SCALED.format(name=name) for name in _PRICE_COLUMNS)}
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
                   (SELECT count(*) FROM bars
                     WHERE {" OR ".join(f"{name}_x100 IS NULL" for name in _PRICE_COLUMNS)}),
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
        unpriced_bars=int(row[9]),
        normalized_digest=str(row[10]),
        collected_revision=collected_revision(root, files, _collected_parts(root)),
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
    """파일에서 도출한 원장. 선언 칸은 기존 원장에서 이어받고, 없으면 ``null`` 로 남긴다.

    ``collected_revision`` 은 이어받지 않는다 — ``collected.json`` 에서 도출하므로
    기존 원장의 값이 파일과 다르면 ``check`` 가 ``MANIFEST_STALE`` 로 잡는다.
    """
    previous = read_manifest(root)
    recorded = {} if previous is None else dict(previous.datasets)
    named = set(codes)
    # SAFETY: 이번에 짓지 않은 월물의 항목은 그대로 둔다 — `--code` 하나로 다시 지을 때 나머지를 떨어뜨리면 그들의 수집 리비전과 롤 계보가 사라지고, 원장은 gitignore 된 파일이라 되살릴 곳이 없다
    datasets: dict[str, Any] = {
        code: entry.model_dump(mode="json")
        for code, entry in recorded.items()
        if code not in named
    }
    for code in codes:
        facts = dataset_facts(root, code).as_json()
        carried = recorded.get(code)
        for key in _DECLARED_KEYS:
            facts[key] = None if carried is None else getattr(carried, key)
        datasets[code] = facts
    document = {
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
    # SAFETY: 쓰기 전에 제 원장을 스스로 읽어 본다 — 읽지 못하는 원장을 남기면 그 다음 `check` 가 중단 사유 대신 거부로 끝나고, 무엇이 틀렸는지가 판정이 아니라 예외로 나온다
    Manifest.model_validate(document)
    return document


def read_manifest(root: Path) -> Manifest | None:
    """``root`` 의 원장, 또는 없으면 ``None``. 모양은 선언이 지킨다."""
    path = root / MANIFEST_NAME
    if not path.exists():
        return None
    try:
        return Manifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except ValidationError as exc:
        raise DataManifestError(f"{path}: 원장이 선언과 다르다 — {exc}") from exc


def targets_for_check(manifest: Manifest | None, codes: Sequence[str]) -> list[str]:
    """대조할 월물 — 디스크에 있는 것과 **원장에 적힌 것**의 합집합."""
    recorded = () if manifest is None else manifest.datasets
    # SAFETY: 원장에만 있는 월물도 돈다 — 디스크에 있는 코드만 돌면 가운데 월물의 파일이 사라져도 `ok` 가 나오고, 구멍 난 구간을 연구에 써도 된다고 말하게 된다
    return sorted({*codes, *recorded})


def check_manifest(root: Path, codes: Sequence[str]) -> list[str]:
    """성과 판정을 멈추는 사유들(계획 §8). 비어 있으면 이 입력으로 판정해도 된다."""
    manifest = read_manifest(root)
    if manifest is None:
        return [f"{HALT_MANIFEST_MISSING}:{root / MANIFEST_NAME}"]
    recorded = manifest.datasets

    halts: list[str] = []
    products = {entry.product for entry in recorded.values()}
    if len(products) > 1:
        # SAFETY: mini 와 full 은 승수도 틱도 다르다 — 한 원장에 섞이면 두 상품의 봉이 한 연구 구간으로 합쳐지고, 그 성적은 어느 상품의 것도 아니다(계획 §5.1 · §8)
        halts.append(f"{HALT_MIXED_PRODUCTS}:{','.join(sorted(products))}")

    for code in codes:
        entry = recorded.get(code)
        if entry is None:
            halts.append(f"{HALT_MANIFEST_MISSING}:{code}")
            continue
        if not _files(root, code):
            # SAFETY: 선언된 월물의 파일이 없으면 그 구간은 원장이 말하는 구간이 아니다 — 통과시키면 롤 계보가 이어진 것처럼 보이는 채로 가운데 월물이 통째로 빠진 데이터를 연구에 쓴다
            halts.append(f"{HALT_DATASET_FILES_MISSING}:{code}")
            continue
        facts = dataset_facts(root, code).as_json()
        drifted = [key for key, value in facts.items() if getattr(entry, key) != value]
        if drifted:
            # SAFETY: 원장이 파일과 다르면 그 원장은 다른 데이터의 기록이다 — 그대로 두면 판정이 «봉 5,330개를 봤다» 고 적으면서 실제로는 다시 수집된 다른 구간을 본다
            halts.append(f"{HALT_MANIFEST_STALE}:{code}:{','.join(sorted(drifted))}")
        halts.extend(_roll_halts(code, entry, recorded))
    return halts


def _roll_halts(
    code: str, entry: DatasetEntry, recorded: Mapping[str, DatasetEntry]
) -> list[str]:
    """이 월물의 계보가 분명한가 — 앞 월물이 원장에 있고, 실제로 **앞** 월물인가."""
    previous = entry.previous_code
    if not previous:
        return [f"{HALT_ROLL_LINEAGE_UNCLEAR}:{code}:previous_code"]
    if previous == FIRST:
        return []
    earlier = recorded.get(previous)
    if earlier is None:
        # SAFETY: 앞 월물이 원장에 없으면 접합을 확인할 방법이 없다 — 롤 전후가 서로 다른 월물임을 지키지 못하면 월물 경계의 가격 차이가 실제 갭으로 섞여 들어간다(계획 §5.1)
        return [f"{HALT_ROLL_LINEAGE_UNCLEAR}:{code}:{previous}"]
    if earlier.contract_month >= entry.contract_month:
        # SAFETY: 앞 월물은 계약월이 더 일러야 한다 — 자기 자신이나 더 뒤의 월물을 가리키면 계보가 순환하고, 그 원장은 롤 순서를 확인한 적이 없으면서 확인했다고 말한다
        return [f"{HALT_ROLL_LINEAGE_UNCLEAR}:{code}:{previous}:not_earlier"]
    return []


def _ok_line(manifest: Manifest | None, targets: Sequence[str]) -> str:
    """통과 줄 — 중단은 아니지만 읽는 사람이 알아야 하는 수들을 함께 적는다."""
    entries = [] if manifest is None else [manifest.datasets[code] for code in targets]
    return (
        f"ok {len(entries)} datasets — 원장이 파일과 맞고 계보가 분명하다 · "
        f"중복 {sum(entry.duplicate_timestamps for entry in entries)} · "
        f"격자 밖 {sum(entry.off_grid_prices for entry in entries)} · "
        f"값 없는 가격 {sum(entry.unpriced_bars for entry in entries)}"
    )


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
        if not codes and args.mode == "build":
            raise DataManifestError(
                f"{root}: {args.product} 로 풀리는 월물이 없다 — --code 로 지정하거나 "
                "--product 를 확인한다"
            )
        if args.mode == "build":
            document = build_manifest(root, codes)
            text = yaml.safe_dump(document, allow_unicode=True, sort_keys=True)
            if args.write:
                (root / MANIFEST_NAME).write_text(text, encoding="utf-8")
                print(f"wrote {root / MANIFEST_NAME} ({len(codes)} rebuilt)")
                return 0
            print(text, end="")
            return 0
        targets = (
            sorted(codes)
            if args.code
            else targets_for_check(read_manifest(root), codes)
        )
        halts = check_manifest(root, targets)
    except DataManifestError as exc:
        print(f"data manifest refused: {exc}", file=sys.stderr)
        return 2
    if halts:
        print("성과 판정 중단:", file=sys.stderr)
        for halt in halts:
            print(f"  {halt}", file=sys.stderr)
        return 1
    print(_ok_line(read_manifest(root), targets))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
