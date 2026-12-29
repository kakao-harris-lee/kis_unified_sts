#!/usr/bin/env python3
"""KIS 과거 분봉 원문 수집본으로 연구용 저장본을 짓는다 — 기본은 dry-run."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel, ConfigDict, ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.storage.market_data_store import (  # noqa: E402
    AssetClass,
    MarketDataStoreError,
    ParquetMarketDataStore,
)
from tools.tos_cp3.ingest_session_bars import (  # noqa: E402
    TIMEFRAME,
    TOKEN_COMMIT,
    BarKey,
    IngestRefusal,
    _day_dirs,
    _declared_token,
    _write_collected,
    default_data_root,
    read_collected,
)
from tools.tos_cp3.live_producer.frame import raw_minute  # noqa: E402

__all__ = [
    "ASSET_CLASS",
    "HEADER_NAME",
    "PAGE_MANIFEST_NAME",
    "PRODUCTION_TAIL",
    "Build",
    "CaptureHeader",
    "Day",
    "PageRecord",
    "main",
    "plan_build",
    "read_capture",
    "refuse_production_root",
    "render_json",
    "render_text",
    "run",
    "write_build",
]

ASSET_CLASS: AssetClass = "futures"

PAGE_MANIFEST_NAME = "manifest.jsonl"

HEADER_NAME = "HEADER.json"

OK_RT_CD = "0"

# SAFETY: 설정이 무엇을 가리키든 이 꼴로 끝나는 자리는 운영 저장본으로 본다 — `config/storage.yaml::market_data.parquet.root` 의 기본값이고, 체크아웃마다 그 자리에 있다
PRODUCTION_TAIL = ("data", "market")


class _Capture(BaseModel):
    """수집본이 적은 것 중 이 명령이 쓰는 칸만 — 나머지 출처 칸은 읽지 않는다."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class CaptureHeader(_Capture):
    """``HEADER.json`` — 토큰에 담는 것은 수집 때의 저장소 커밋 하나다."""

    repo_commit: str


class PageRecord(_Capture):
    """``manifest.jsonl`` 한 줄 — 쪽 하나의 자리 · 응답 코드 · 바이트 digest."""

    code: str
    day: date
    file: str
    row_count: int
    raw_payload_digest: str
    rt_cd: str


@dataclass(frozen=True)
class Day:
    """한 (월물, 영업일) 에 모인 분 — 분마다 OHLCV 하나."""

    key: BarKey
    token: str
    minutes: dict[datetime, tuple[float, float, float, float, int]]

    @property
    def rows(self) -> list[dict[str, Any]]:
        """저장소에 넘길 행 — 분 순서."""
        return [
            {
                "code": self.key.code,
                "datetime": stamp,
                "open": bar[0],
                "high": bar[1],
                "low": bar[2],
                "close": bar[3],
                "volume": bar[4],
            }
            for stamp, bar in sorted(self.minutes.items())
        ]


@dataclass(frozen=True)
class Build:
    """한 번의 실행이 보는 전부 — 무엇을 어디서 읽어 어디에 담는가."""

    out_root: Path
    captures: tuple[Path, ...]
    days: tuple[Day, ...]
    counts: Mapping[str, int]
    write: bool
    written: int = 0
    collected: int = 0

    @property
    def bars(self) -> int:
        return sum(len(day.minutes) for day in self.days)

    @property
    def digest(self) -> str:
        """지은 내용의 해시 — 다시 지었을 때 같은지 보는 용도."""
        lines = sorted(
            f"{day.key.code}|{stamp.isoformat()}|{bar[0]!r}|{bar[1]!r}|"
            f"{bar[2]!r}|{bar[3]!r}|{bar[4]}"
            for day in self.days
            for stamp, bar in day.minutes.items()
        )
        return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()

    @property
    def by_code(self) -> list[tuple[str, int, int, str, str, str]]:
        """월물마다 (코드, 날 수, 봉 수, 첫 날, 끝 날, 토큰)."""
        codes: dict[str, list[Day]] = {}
        for day in self.days:
            codes.setdefault(day.key.code, []).append(day)
        return [
            (
                code,
                len(entries),
                sum(len(entry.minutes) for entry in entries),
                min(entry.key.day for entry in entries).isoformat(),
                max(entry.key.day for entry in entries).isoformat(),
                ",".join(sorted({entry.token for entry in entries})),
            )
            for code, entries in sorted(codes.items())
        ]


def _business_date(row: Mapping[str, Any]) -> date | None:
    """행이 말하는 영업일 — 요청한 날짜가 아니라 ``stck_bsop_date`` 다."""
    try:
        return datetime.strptime(str(row.get("stck_bsop_date") or ""), "%Y%m%d").date()
    except ValueError:
        return None


def read_capture(directory: Path) -> tuple[str, tuple[PageRecord, ...]]:
    """``(출처 토큰, 쪽 기록들)``. 토큰 꼴이 틀리면 거부한다."""
    header_path = directory / HEADER_NAME
    manifest_path = directory / PAGE_MANIFEST_NAME
    try:
        header = CaptureHeader.model_validate_json(
            header_path.read_text(encoding="utf-8")
        )
        records = tuple(
            PageRecord.model_validate_json(line)
            for line in manifest_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    except (OSError, ValidationError, ValueError) as exc:
        raise IngestRefusal(f"{directory}: 수집본을 읽지 못했다 — {exc}") from exc
    token = _declared_token(f"{TOKEN_COMMIT}{header.repo_commit}")
    if token is None:
        raise IngestRefusal(
            f"{header_path}: repo_commit {header.repo_commit!r} 가 출처 토큰의 꼴이 "
            "아니다 (40자리 커밋 sha 여야 한다)"
        )
    return token, records


def _page_rows(directory: Path, record: PageRecord) -> list[dict[str, Any]]:
    """한 쪽의 행들 — 응답 코드와 바이트 digest 를 먼저 확인한다."""
    path = directory / record.file
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise IngestRefusal(f"{path}: 쪽을 읽지 못했다 — {exc}") from exc
    digest = hashlib.sha256(payload).hexdigest()
    if digest != record.raw_payload_digest:
        # SAFETY: digest 가 다른 쪽은 수집 때 받은 그 응답이 아니다 — 그대로 담으면 저장본은 KIS 원문에서 왔다고 말하면서 손댄 바이트를 Gate 3 표본으로 세고, 수집 기록으로는 그 차이를 다시 찾을 수 없다
        raise IngestRefusal(
            f"{path}: 쪽의 digest 가 {PAGE_MANIFEST_NAME} 과 다르다 — "
            f"기록 {record.raw_payload_digest[:12]}… · 파일 {digest[:12]}…"
        )
    body = json.loads(payload)
    if record.rt_cd != OK_RT_CD or str(body.get("rt_cd")) != OK_RT_CD:
        # SAFETY: 실패한 응답에도 output2 가 빈 배열로 온다 — 거부하지 않고 넘기면 그 날은 «봉이 없는 거래일» 로 저장본에 남고, 밀도 게이트가 조용히 걸러 표본에서 사라진다
        raise IngestRefusal(
            f"{path}: rt_cd 가 {OK_RT_CD} 가 아니다 "
            f"(기록 {record.rt_cd!r} · 응답 {body.get('rt_cd')!r})"
        )
    rows = body.get("output2") or []
    return list(rows)


def _absorb(
    days: dict[BarKey, Day],
    rows: Sequence[dict[str, Any]],
    *,
    record: PageRecord,
    token: str,
    counts: Counter[str],
) -> None:
    """쪽의 행을 영업일마다 담는다. 같은 분이 또 오면 **먼저 온 것**을 남긴다."""
    for row in rows:
        day = _business_date(row)
        stamp = None if day is None else raw_minute(row, day)
        if day is None or stamp is None:
            counts["unstamped_rows"] += 1
            continue
        if day != record.day:
            # SAFETY: 요청한 날짜가 아니라 행의 영업일로 찍는다 — KIS 는 휴장일을 물으면 앞 거래일 봉을 주므로, 요청 날짜로 찍으면 열리지 않은 날에 세션이 생긴다(2026-12-26 대조: 운영 저장본의 휴장일 넷이 그렇게 들어갔다)
            counts["other_business_date_rows"] += 1
        key = BarKey(asset_class=ASSET_CLASS, code=record.code, day=day)
        entry = days.setdefault(key, Day(key=key, token=token, minutes={}))
        bar = (
            float(row["futs_oprc"]),
            float(row["futs_hgpr"]),
            float(row["futs_lwpr"]),
            float(row["futs_prpr"]),
            int(row["cntg_vol"]),
        )
        if not all(math.isfinite(value) for value in bar):
            raise IngestRefusal(
                f"{record.code} {day}: 행의 가격과 거래량은 유한한 수여야 한다"
            )
        held = entry.minutes.get(stamp)
        if held is None:
            entry.minutes[stamp] = bar
            continue
        counts["duplicate_minutes"] += 1
        if held != bar:
            counts["conflicting_minutes"] += 1


def _refuse_changed_days(out_root: Path, days: Sequence[Day]) -> None:
    """이미 있는 날은 저장된 봉과 이번 계획이 같을 때만 다시 쓴다."""
    store = ParquetMarketDataStore(root=out_root, asset_class=ASSET_CLASS)
    for day in days:
        if not _day_dirs(out_root, day.key):
            continue
        try:
            held = store.get_minute_bars(
                day.key.code, start=day.key.day, end=day.key.day
            )
        except duckdb.InvalidInputException as exc:
            raise IngestRefusal(
                f"{day.key.code} {day.key.day}: 저장된 봉을 읽지 못했다 — 새 뿌리에 짓는다"
            ) from exc
        if held.to_dict("records") != day.rows:
            # SAFETY: replace_minute_day 는 기존 하루를 통째로 지운다 — 더 작거나 다른 수집본으로 덮어 독립 표본의 기존 봉이 조용히 사라지는 것을 막는다
            raise IngestRefusal(
                f"{day.key.code} {day.key.day}: 저장된 봉과 이번 계획이 다르다 — "
                "새 뿌리에 짓는다"
            )


def plan_build(
    captures: Sequence[Path], out_root: Path, *, write: bool = False
) -> Build:
    """수집본을 읽어 담을 내용과 쓰기 거부를 정한다 — 쓰지는 않는다."""
    if not captures:
        raise IngestRefusal("--capture 로 수집 디렉터리를 하나 이상 준다")
    refuse_production_root(out_root)
    days: dict[BarKey, Day] = {}
    counts: Counter[str] = Counter()
    for directory in captures:
        token, records = read_capture(directory)
        for record in records:
            rows = _page_rows(directory, record)
            counts["pages"] += 1
            counts["rows"] += len(rows)
            try:
                _absorb(days, rows, record=record, token=token, counts=counts)
            except KeyError as exc:
                raise IngestRefusal(
                    f"{directory / record.file}: 행에 필드가 없다 — {exc}"
                ) from exc
            except (ValueError, OverflowError) as exc:
                raise IngestRefusal(
                    f"{directory / record.file}: 행의 가격이나 거래량이 수가 아니다 — {exc}"
                ) from exc
    if write:
        read_collected(out_root)
        _refuse_changed_days(out_root, tuple(days.values()))
    counts["existing_code_days"] = sum(1 for key in days if _day_dirs(out_root, key))
    return Build(
        out_root=out_root,
        captures=tuple(captures),
        days=tuple(days[key] for key in sorted(days)),
        counts=dict(counts),
        write=False,
    )


def _is_production(candidate: Path, roots: Sequence[Path]) -> bool:
    """그 자리가 운영 저장본인가 — 실제 뿌리 안이거나, 어느 체크아웃의 ``data/market`` 이거나."""
    if any(candidate == root or candidate.is_relative_to(root) for root in roots):
        return True
    # SAFETY: 설정이나 `MARKET_DATA_PARQUET_ROOT` 가 다른 절대 경로를 가리켜도 `…/data/market` 꼴은 늘 막는다 — env 손잡이 하나로 메인 체크아웃의 운영 저장본이 «설정에 없는 자리» 가 되어 거부를 지나간다(리뷰 입력 C)
    return any(
        path.parts[-len(PRODUCTION_TAIL) :] == PRODUCTION_TAIL
        for path in (candidate, *candidate.parents)
    )


def refuse_production_root(out_root: Path) -> None:
    """운영 저장본에는 쓰지 않는다 — 뿌리도, 쓰게 될 하위 디렉터리도, 링크를 푼 자리도."""
    configured = default_data_root().expanduser()
    roots = (configured.absolute(), configured.resolve())
    for target in (
        out_root,
        out_root / ASSET_CLASS,
        out_root / ASSET_CLASS / TIMEFRAME,
    ):
        expanded = target.expanduser()
        # SAFETY: 링크를 푼 자리와 풀기 전 자리를 **둘 다** 본다 — 푼 것만 보면 `data/market` 자체가 링크일 때 이름이 달라져 지나가고(리뷰 입력 A), 풀기 전만 보면 `--out-root` 안의 `futures` 가 운영 쪽 링크일 때 지나간다(입력 B)
        for candidate in (expanded.absolute(), expanded.resolve()):
            if _is_production(candidate, roots):
                # SAFETY: replace_minute_day 는 쓰기 전에 그 날 디렉터리를 지운다 — 오타 난 --out-root 하나로 운영 저장본의 하루가 사라진다. 2026-12-26 대조에서 그 저장본의 2026-10 이전 구간이 KIS 원문과 다른 것이 드러났고, 운영자는 «지우거나 덮어쓰지 않는다» 로 정했다(런북 §7.11 도 같은 말) — 그 구간은 다시 만들 수 없다
                raise IngestRefusal(
                    f"{out_root}: 운영 저장본({candidate})에는 쓰지 않는다 — "
                    "연구용 저장본은 따로 짓는다 (운영자 결정 2026-12-26)"
                )


def write_build(build: Build) -> Build:
    """계획한 (월물, 날)을 저장본에 올리고 출처 지도를 갱신한다."""
    build.out_root.mkdir(parents=True, exist_ok=True)
    written = 0
    for day in build.days:
        store = ParquetMarketDataStore(
            root=build.out_root, asset_class=day.key.asset_class
        )
        written += store.replace_minute_day(day.key.code, day.key.day, day.rows)
    tokens, prefixes = _collected_tokens(build)
    held = read_collected(build.out_root)
    _write_collected(
        build.out_root, {} if held is None else held.parts, tokens, prefixes
    )
    return Build(
        out_root=build.out_root,
        captures=build.captures,
        days=build.days,
        counts=build.counts,
        write=True,
        written=written,
        collected=len(tokens),
    )


def _collected_tokens(build: Build) -> tuple[dict[str, str], tuple[str, ...]]:
    """``(상대 part 경로 → 출처 토큰, 다시 지어진 날 디렉터리의 접두사들)``."""
    tokens: dict[str, str] = {}
    prefixes: list[str] = []
    for day in build.days:
        for directory in _day_dirs(build.out_root, day.key):
            prefixes.append(f"{directory.relative_to(build.out_root).as_posix()}/")
            for path in sorted(directory.glob("*.parquet")):
                tokens[path.relative_to(build.out_root).as_posix()] = day.token
    return tokens, tuple(prefixes)


def render_text(build: Build) -> str:
    """사람이 읽는 표 — 합계 한 덩이, 월물마다 한 줄."""
    counts = build.counts
    lines = [
        f"연구용 저장본 ({'write' if build.write else 'dry-run'}) · "
        f"수집본 {len(build.captures)} · 뿌리 {build.out_root}",
        f"  쪽 {counts.get('pages', 0)} · 행 {counts.get('rows', 0)} · "
        f"봉 {build.bars} · (월물, 날) {len(build.days)}",
        f"  도장 못 찍은 행 {counts.get('unstamped_rows', 0)} · "
        f"요청 날짜와 다른 영업일의 행 {counts.get('other_business_date_rows', 0)} · "
        f"겹친 분 {counts.get('duplicate_minutes', 0)} "
        f"(값이 다른 분 {counts.get('conflicting_minutes', 0)} — 먼저 온 것을 남긴다)",
        f"  이미 있던 (월물, 날) {counts.get('existing_code_days', 0)}",
        f"  내용 digest {build.digest}",
    ]
    if build.write:
        lines.append(f"  올린 봉 {build.written} · 출처 적은 part {build.collected}")
    lines += [
        f"  {code}  {sessions}일  {bars}봉  {first}..{last}  {token}"
        for code, sessions, bars, first, last, token in build.by_code
    ]
    return "\n".join(lines) + "\n"


def render_json(build: Build) -> str:
    """기계가 읽는 같은 수들."""
    document = {
        "out_root": str(build.out_root),
        "captures": [str(path) for path in build.captures],
        "write": build.write,
        "pages": build.counts.get("pages", 0),
        "rows": build.counts.get("rows", 0),
        "bars": build.bars,
        "code_days": len(build.days),
        "unstamped_rows": build.counts.get("unstamped_rows", 0),
        "other_business_date_rows": build.counts.get("other_business_date_rows", 0),
        "duplicate_minutes": build.counts.get("duplicate_minutes", 0),
        "conflicting_minutes": build.counts.get("conflicting_minutes", 0),
        "existing_code_days": build.counts.get("existing_code_days", 0),
        "written_bars": build.written,
        "collected_parts": build.collected,
        "digest": build.digest,
        "by_code": [
            {
                "code": code,
                "sessions": sessions,
                "bars": bars,
                "first_session": first,
                "last_session": last,
                "collected_token": token,
            }
            for code, sessions, bars, first, last, token in build.by_code
        ],
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def run(
    *,
    captures: Sequence[Path],
    out_root: Path,
    write: bool = False,
    as_json: bool = False,
) -> str:
    """한 번의 실행 — 읽고, 대조하고, (``write`` 면) 담는다."""
    build = plan_build(captures, out_root, write=write)
    if write:
        build = write_build(build)
    return render_json(build) if as_json else render_text(build)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools.tos_cp3.research_store",
        description=(
            "KIS 과거 분봉 원문 수집본으로 연구용 저장본을 짓는다. 봉의 날짜는 행의 "
            "영업일(stck_bsop_date)로 찍는다. 기본은 dry-run 이고, 담으려면 --write "
            "를 준다. 운영 저장본 뿌리에는 쓰지 않는다."
        ),
    )
    parser.add_argument(
        "--capture",
        action="append",
        type=Path,
        default=None,
        metavar="DIR",
        help=f"수집 디렉터리 ({HEADER_NAME} · {PAGE_MANIFEST_NAME} · raw/) — 반복 가능",
    )
    parser.add_argument(
        "--out-root",
        type=Path,
        required=True,
        metavar="DIR",
        help="연구용 분봉 Parquet 저장본의 뿌리 (운영 저장본과 같은 자리는 거부한다)",
    )
    parser.add_argument(
        "--write", action="store_true", help="계획한 (월물, 날)을 실제로 담는다"
    )
    parser.add_argument("--json", dest="as_json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """성공 ``0``, 거부 ``2``."""
    args = _parser().parse_args(argv)
    try:
        text = run(
            captures=list(args.capture or ()),
            out_root=args.out_root,
            write=args.write,
            as_json=args.as_json,
        )
    except (IngestRefusal, MarketDataStoreError, OSError) as exc:
        print(f"research store refused: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
