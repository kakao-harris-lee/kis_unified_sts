#!/usr/bin/env python3
"""Gate 3 판정 — 계획이 고정한 표본을 리플레이로 돌려 구간별 수와 지표를 낸다."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.instruments.futures import get_front_month_code  # noqa: E402
from shared.storage.market_data_store import MarketDataStoreError  # noqa: E402
from tools.tos_cp3 import data_manifest as dm  # noqa: E402
from tools.tos_cp3 import replay as rp  # noqa: E402
from tools.tos_cp3.ingest_session_bars import (  # noqa: E402
    UNKNOWN_LEGACY,
    IngestRefusal,
)
from tools.tos_cp3.produce_fields import ProduceFieldsError, load_bars  # noqa: E402
from tools.tos_cp3.research_config import (  # noqa: E402
    RESEARCH_CONFIG,
    DailyMetricsConfig,
    ResearchConfigError,
    load_research_assumptions,
)
from tools.tos_cp3.research_metrics import (  # noqa: E402
    HALT_NO_DAILY_SAMPLE,
    daily_after_cost_krw,
    research_metrics,
)
from tools.tos_cp3.research_store import (  # noqa: E402
    ASSET_CLASS,
    refuse_production_root,
)

__all__ = [
    "ALL_PERIODS",
    "PLAN_SCHEMA",
    "Chain",
    "Judgement",
    "Run",
    "SamplePlan",
    "SampleRefusal",
    "StoreFacts",
    "Window",
    "build_windows",
    "judge",
    "load_plan",
    "main",
    "render_json",
    "render_text",
    "verify_store",
]

PLAN_SCHEMA = "tos.cp3.research-sample-plan/1"
#: 계획이 적지 않아도 늘 있는 묶음 — 구간 전부.
ALL_PERIODS = "all"
DIRECTIONS = ("long", "short")
BASELINE_PREFIX = "baseline_"
COMBINED = "combined"
DIFF = "diff"
NO_SESSIONS = "NO_SESSIONS_IN_PERIOD"
#: 지표 줄의 일별 계열 — 전문에만 든다.
DAILY_SERIES = "daily_after_cost_krw"
#: 구간 안에서 더하는 값 — 왕복 수이거나 금액이다.
_Total = TypeVar("_Total", int, Decimal)


class SampleRefusal(RuntimeError):
    """이 입력으로는 판정을 돌리지 않는다."""


class _Plan(BaseModel):
    # SAFETY: 사전 등록된 표본은 계획 파일이 전부다 — extra 를 받으면 오타 난 구간 이름이 조용히 버려지고 판정이 등록한 적 없는 범위에서 돈다
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class PlanTrees(_Plan):
    """판정할 선언과, 있으면 견줄 기준선."""

    long: str
    short: str
    baseline_long: str | None = None
    baseline_short: str | None = None

    def pairs(self) -> tuple[tuple[str, str], ...]:
        """``(계열 이름, 트리 경로)`` — 계획이 적은 것만."""
        return tuple(
            (key, value)
            for key, value in (
                ("long", self.long),
                ("short", self.short),
                (f"{BASELINE_PREFIX}long", self.baseline_long),
                (f"{BASELINE_PREFIX}short", self.baseline_short),
            )
            if value is not None
        )


class PlanPeriod(_Plan):
    """판정 구간 하나 — 날짜는 계획에만 있고 코드에 없다."""

    name: str
    first_day: date
    last_day: date

    @model_validator(mode="after")
    def _ordered(self) -> PlanPeriod:
        if self.last_day < self.first_day:
            raise ValueError(f"{self.name}: last_day 가 first_day 보다 앞이다")
        return self


class SamplePlan(_Plan):
    """사전 등록 문서가 고정한 «무엇을 돌리는가»."""

    schema_id: str = Field(alias="schema")
    #: 원장이 쓰는 상품 이름 (`contract_spec` 의 이름, 예: ``kospi200_mini``).
    product: str
    #: 만기 규칙이 쓰는 상품 이름 (``mini`` · ``kospi200``).
    expiry_product: str
    trees: PlanTrees
    #: 표본의 첫 프레임 세션. 창의 첫 세션은 웜업이라 결정을 내지 않는다.
    first_session: date
    last_session: date
    next_bar_fill_field: str
    min_bars_per_day: int = Field(default=330, ge=1)
    periods: list[PlanPeriod] = Field(min_length=1)
    groups: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _sample_is_declared(self) -> SamplePlan:
        if self.schema_id != PLAN_SCHEMA:
            raise ValueError(f"schema 는 {PLAN_SCHEMA} 여야 한다 ({self.schema_id})")
        if self.last_session < self.first_session:
            raise ValueError("last_session 이 first_session 보다 앞이다")
        names = [period.name for period in self.periods]
        if len(set(names)) != len(names):
            raise ValueError("구간 이름이 겹친다")
        if ALL_PERIODS in names:
            raise ValueError(f"{ALL_PERIODS} 는 묶음 이름으로 예약돼 있다")
        seen: list[PlanPeriod] = []
        for period in sorted(self.periods, key=lambda item: item.first_day):
            if (
                period.first_day < self.first_session
                or period.last_day > self.last_session
            ):
                raise ValueError(f"{period.name}: 구간이 표본 범위를 벗어난다")
            # SAFETY: 구간이 겹치면 같은 날이 두 구간의 지표에 들어간다 — 독립 구간의 수가 설계 구간의 날을 품은 채 «손대지 않은 표본» 으로 읽힌다
            if seen and period.first_day <= seen[-1].last_day:
                raise ValueError(f"{period.name}: {seen[-1].name} 과 겹친다")
            seen.append(period)
        for group, members in self.groups.items():
            if group in names:
                raise ValueError(f"{group}: 구간 이름을 묶음 이름으로 쓴다")
            unknown = [name for name in members if name not in names]
            if unknown:
                raise ValueError(f"{group}: 그런 구간이 없다 — {', '.join(unknown)}")
        return self

    def period_names(self) -> tuple[str, ...]:
        return tuple(period.name for period in self.periods)

    def spans(self) -> dict[str, tuple[date, date]]:
        return {
            period.name: (period.first_day, period.last_day) for period in self.periods
        }

    def scopes(self) -> tuple[tuple[str, Sequence[str]], ...]:
        """수를 낼 범위들 — 구간 하나씩, 그 다음 묶음들."""
        return (
            *((name, (name,)) for name in self.period_names()),
            *self.groups.items(),
            (ALL_PERIODS, self.period_names()),
        )


@dataclass(frozen=True)
class Window:
    """월물 하나가 근월물이던 연속 구간 — 첫 세션은 리플레이의 웜업이다."""

    code: str
    first_day: date
    last_day: date
    sessions: int


@dataclass(frozen=True)
class Chain:
    """만기 규칙이 저장본에 그린 사슬."""

    windows: tuple[Window, ...]
    absent_days: tuple[str, ...]
    thin_days: tuple[str, ...]


@dataclass(frozen=True)
class Run:
    """한 트리 · 한 창 · 한 체결 모델의 실행 — 손익 계열은 지표 방식에서만 채운다."""

    tree_key: str
    code: str
    fill_model_id: str
    frame_sessions: tuple[str, ...]
    decided_sessions: tuple[str, ...]
    #: 진입한 날의 왕복 수 — 강제 종결까지 포함한 전부.
    trades_by_day: Mapping[str, int]
    dropped_sessions: tuple[str, ...]
    #: 그 실행이 읽은 비용 가정의 출처 — 어느 설정 키가 비용을 정했는가.
    cost_sources: Mapping[str, str] = dataclasses.field(default_factory=dict)
    halts: tuple[str, ...] = ()
    daily: tuple[tuple[str, Decimal], ...] | None = None
    #: 강제 종결된 왕복의 수와 금액 — 일별 표본 밖이라 날마다 따로 센다.
    forced_trades_by_day: Mapping[str, int] = dataclasses.field(default_factory=dict)
    forced_by_day: Mapping[str, Decimal] = dataclasses.field(default_factory=dict)

    @property
    def trades(self) -> int:
        return sum(self.trades_by_day.values())


@dataclass(frozen=True)
class StoreFacts:
    """판정이 읽은 저장본 — 원장이 말하는 것만."""

    digest: str
    codes: tuple[str, ...]
    sessions: int
    bars: int
    revisions: tuple[str, ...]


@dataclass(frozen=True)
class Judgement:
    """한 번의 판정 실행 전부."""

    plan: SamplePlan
    plan_sha256: str
    research_config_sha256: str
    commit: str
    #: 실행한 체크아웃에 커밋되지 않은 변경이 있었는가 — 읽지 못하면 참이다.
    dirty: bool
    store: StoreFacts
    trees: tuple[tuple[str, str, str], ...]
    chain: Chain
    runs: tuple[Run, ...]
    counts_only: bool
    metrics: tuple[dict[str, Any], ...] = ()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree_digest(tree_dir: Path) -> str:
    """트리가 선언한 파일 전부의 지문 — 상대 경로와 바이트를 함께 센다."""
    digest = hashlib.sha256()
    for path in sorted(tree_dir.rglob("*")):
        if not path.is_file():
            continue
        digest.update(str(path.relative_to(tree_dir)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def _source_state() -> tuple[str, bool]:
    """지금 체크아웃의 커밋과 «커밋되지 않은 변경이 있는가»."""
    commit = (_git("rev-parse", "HEAD") or "").strip()
    status = _git("status", "--porcelain")
    # SAFETY: 읽지 못하면 깨끗하다고 적지 않는다 — 판정 수가 어느 소스에서 나왔는지 모르는 채로 «commit <sha>» 만 적히면, 고치다 만 트리로 돌린 수가 그 커밋의 수로 인용된다
    return commit or "unknown", status is None or bool(status.strip())


def _tree_path(tree: str) -> Path:
    candidate = Path(tree)
    return candidate if candidate.is_absolute() else REPO_ROOT / candidate


def load_plan(path: Path) -> SamplePlan:
    """계획 파일. 모양과 구간은 선언이 지킨다."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SampleRefusal(f"{path}: YAML 로 읽히지 않는다 — {exc}") from exc
    if not isinstance(raw, dict):
        raise SampleRefusal(f"{path}: 최상위가 매핑이어야 한다")
    try:
        return SamplePlan.model_validate(raw)
    except ValidationError as exc:
        raise SampleRefusal(f"{path}: {exc}") from exc


def verify_store(root: Path, plan: SamplePlan) -> StoreFacts:
    """판정해도 되는 저장본인지 — 운영 저장본 거부 · 원장 대조 · 출처 확인."""
    refuse_production_root(root)
    codes = dm.select_codes(root, plan.product)
    manifest = dm.read_manifest(root)
    halts = dm.check_manifest(root, dm.targets_for_check(manifest, codes))
    if halts:
        # SAFETY: 원장이 파일과 다른 저장본으로는 판정하지 않는다 — 사전 등록이 적은 표본과 지금 읽는 표본이 같다는 것을 아무도 확인할 수 없다
        raise SampleRefusal(
            f"{root}: 원장이 판정을 멈춘다 — {'; '.join(halts)}. "
            "`python -m tools.tos_cp3.data_manifest check` 가 말하는 것을 먼저 고친다"
        )
    if manifest is None or not codes:
        raise SampleRefusal(f"{root}: {plan.product} 월물이 원장에 없다")
    datasets = {code: manifest.datasets[code] for code in codes}
    unmapped = sorted(
        code
        for code, entry in datasets.items()
        if UNKNOWN_LEGACY in entry.collected_revision
        and entry.last_session >= plan.first_session.isoformat()
        and entry.first_session <= plan.last_session.isoformat()
    )
    if unmapped:
        # SAFETY: 출처를 모르는 봉으로는 판정하지 않는다 — 어느 수집본에서 온 값인지 적을 수 없으면 두 번째 판정이 같은 표본을 본다고 말할 수 없다
        raise SampleRefusal(
            f"{root}: 표본 범위 안에 출처를 모르는 월물이 있다 — {', '.join(unmapped)}"
        )
    digest = hashlib.sha256()
    for code in sorted(datasets):
        digest.update(f"{code}:{datasets[code].normalized_digest}\n".encode())
    return StoreFacts(
        digest=digest.hexdigest(),
        codes=tuple(sorted(datasets)),
        sessions=sum(entry.sessions for entry in datasets.values()),
        bars=sum(entry.bars for entry in datasets.values()),
        revisions=tuple(
            sorted({entry.collected_revision for entry in datasets.values()})
        ),
    )


def _bars_per_day(frame: Any) -> dict[date, int]:
    """프레임이 쥔 날마다 봉 몇 개인가."""
    counted: dict[date, int] = defaultdict(int)
    for stamp in frame["timestamp"]:
        counted[stamp.date()] += 1
    return dict(counted)


def _frame_of(root: Path, *, code: str, start: date, end: date) -> Any:
    try:
        # SAFETY: 밀도 게이트는 리플레이가 한 번만 적용한다 — 두 번 걸면 둘째 호출이 첫째가 버린 날을 다시 세어 「전부 버렸다」로 거부한다
        frame, _loaded = load_bars(
            root,
            asset_class=ASSET_CLASS,
            symbol=code,
            start=start,
            end=end,
            min_bars_per_day=0,
        )
    except ProduceFieldsError as exc:
        raise SampleRefusal(f"{code}: 봉을 읽지 못했다 — {exc}") from exc
    return frame


def build_windows(root: Path, plan: SamplePlan, store: StoreFacts) -> Chain:
    """만기 규칙으로 월물 창을 짓는다 — 규칙이 지목한 월물의 날만 사슬에 든다."""
    per_code = {
        code: _bars_per_day(
            _frame_of(root, code=code, start=plan.first_session, end=plan.last_session)
        )
        for code in store.codes
    }
    chain: list[tuple[date, str]] = []
    absent: list[str] = []
    thin: list[str] = []
    for day in sorted({day for counted in per_code.values() for day in counted}):
        rule = get_front_month_code(plan.expiry_product, day)
        bars = per_code.get(rule, {}).get(day, 0)
        if bars >= plan.min_bars_per_day:
            chain.append((day, rule))
        elif bars == 0:
            absent.append(day.isoformat())
        else:
            thin.append(day.isoformat())

    windows: list[Window] = []
    for day, code in chain:
        if windows and windows[-1].code == code:
            last = windows[-1]
            windows[-1] = Window(code, last.first_day, day, last.sessions + 1)
        else:
            windows.append(Window(code, day, day, 1))
    opened = windows[0].first_day if windows else None
    closed = windows[-1].last_day if windows else None
    if opened != plan.first_session or closed != plan.last_session:
        # SAFETY: 사전 등록이 고정한 범위와 저장본이 내는 범위가 다르면 다른 표본이다 — 그대로 돌리면 등록한 적 없는 구간의 수가 등록된 판정의 수로 적힌다
        raise SampleRefusal(
            f"{root}: 계획의 표본 범위({plan.first_session}..{plan.last_session})와 "
            f"저장본이 {plan.min_bars_per_day}봉 이상으로 내는 범위"
            f"({opened}..{closed})가 다르다"
        )
    return Chain(
        windows=tuple(windows), absent_days=tuple(absent), thin_days=tuple(thin)
    )


def _run_one(
    root: Path,
    plan: SamplePlan,
    *,
    tree_key: str,
    tree: str,
    window: Window,
    conservative: bool,
    counts_only: bool,
) -> Run:
    """리플레이 한 번 — 파이썬 경로로 부르고 출력을 읽지 않는다."""
    frame = _frame_of(
        root, code=window.code, start=window.first_day, end=window.last_day
    )
    dropped = tuple(
        day.isoformat()
        for day, bars in sorted(_bars_per_day(frame).items())
        if bars < plan.min_bars_per_day
    )
    try:
        result = rp.replay(
            _tree_path(tree),
            symbol=window.code,
            bars=frame,
            min_bars_per_day=plan.min_bars_per_day,
            next_bar_fill_field=None if conservative else plan.next_bar_fill_field,
            conservative_fill=conservative,
        )
    except rp.ReplayError as exc:
        raise SampleRefusal(
            f"{tree_key} {window.code}: 리플레이가 멈췄다 — {exc}"
        ) from exc
    decided = result.decided_sessions
    trades = dict.fromkeys(decided, 0)
    forced_trades = dict.fromkeys(decided, 0)
    for trade in result.pnl.get("trades") or []:
        day = str(trade.get("entry_time_kst") or "")[:10]
        if day not in trades:
            continue
        # SAFETY: 진입한 날에 센다 — 날을 넘겨 청산된 왕복을 청산일에 세면 구간 경계의 왕복이 두 구간 어디에도 없거나 양쪽에 선다
        trades[day] += 1
        if trade.get("forced_close"):
            forced_trades[day] += 1
    run = Run(
        tree_key=tree_key,
        code=window.code,
        fill_model_id=str((result.research or {}).get("fill_model_id") or ""),
        frame_sessions=tuple(str(day) for day in result.emitted_sessions),
        decided_sessions=decided,
        trades_by_day=trades,
        dropped_sessions=dropped,
        cost_sources=dict(
            (result.pnl.get("cost_assumptions") or {}).get("sources") or {}
        ),
        forced_trades_by_day=forced_trades,
    )
    if counts_only:
        return run
    sample = daily_after_cost_krw(result.pnl, list(decided))
    return dataclasses.replace(
        run,
        # SAFETY: 창 하나의 «거래 0건» 은 표본의 사유가 아니다 — 창마다 달아 두면 (구간 × 계열)로 모을 때 왕복이 있는 구간까지 멈춰, 새 월물의 첫 며칠만 든 창 하나로 독립 구간의 지표가 통째로 사라진다. 그 판단은 구간 단위로 ``_metrics_rows`` 가 한다
        halts=tuple(halt for halt in sample.halts if halt != HALT_NO_DAILY_SAMPLE),
        daily=tuple(sample.daily),
        forced_by_day=dict(sample.forced_close_by_day),
    )


def _series_members(series_key: str) -> tuple[str, ...]:
    """그 계열이 어느 트리들의 합인가."""
    if series_key == DIFF:
        return (*DIRECTIONS, *(f"{BASELINE_PREFIX}{side}" for side in DIRECTIONS))
    if series_key.endswith(COMBINED):
        prefix = series_key[: -len(COMBINED)]
        return tuple(f"{prefix}{side}" for side in DIRECTIONS)
    return (series_key,)


def _series_of(runs: Sequence[Run], model: str) -> dict[str, dict[str, Decimal]]:
    """계열마다 ``날 → 비용 후 손익`` — 합산과 기준선 차이까지."""
    series: dict[str, dict[str, Decimal]] = {}
    for run in runs:
        if run.fill_model_id != model or run.daily is None:
            continue
        bucket = series.setdefault(run.tree_key, {})
        for day, value in run.daily:
            bucket[day] = bucket.get(day, Decimal(0)) + value
    for prefix in ("", BASELINE_PREFIX):
        sides = [series.get(f"{prefix}{side}") for side in DIRECTIONS]
        if any(side is None for side in sides):
            continue
        combined: dict[str, Decimal] = {}
        for side in sides:
            for day, value in (side or {}).items():
                combined[day] = combined.get(day, Decimal(0)) + value
        series[f"{prefix}{COMBINED}"] = combined
    declared = series.get(COMBINED)
    baseline = series.get(f"{BASELINE_PREFIX}{COMBINED}")
    if declared is not None and baseline is not None:
        series[DIFF] = {
            day: declared.get(day, Decimal(0)) - baseline.get(day, Decimal(0))
            for day in sorted({*declared, *baseline})
        }
    return series


def _inside(
    day: str, members: Sequence[str], spans: Mapping[str, tuple[date, date]]
) -> bool:
    when = date.fromisoformat(day)
    return any(spans[name][0] <= when <= spans[name][1] for name in members)


def _selected(runs: Sequence[Run], model: str, series_key: str) -> list[Run]:
    members = _series_members(series_key)
    return [
        run for run in runs if run.fill_model_id == model and run.tree_key in members
    ]


def _inside_sum(
    runs: Sequence[Run],
    model: str,
    series_key: str,
    members: Sequence[str],
    spans: Mapping[str, tuple[date, date]],
    *,
    pick: Callable[[Run], Mapping[str, _Total]],
    zero: _Total,
) -> _Total:
    """그 계열의 실행들이 구간 안의 날에 올린 값의 합."""
    total = zero
    for run in _selected(runs, model, series_key):
        for day, value in pick(run).items():
            if _inside(day, members, spans):
                total += value
    return total


def _metrics_rows(
    plan: SamplePlan, runs: Sequence[Run], daily_config: DailyMetricsConfig
) -> tuple[dict[str, Any], ...]:
    """(구간 × 계열 × 모델)마다 한 줄 — 지표는 ``research_metrics`` 가 낸다."""
    spans = plan.spans()
    rows: list[dict[str, Any]] = []
    for model in sorted({run.fill_model_id for run in runs}):
        series = _series_of(runs, model)
        for scope, members in plan.scopes():
            for series_key in sorted(series):
                # SAFETY: 그 창의 결정 세션이 이 구간에 들어올 때만 사유를 붙인다 — 창마다 모으면 설계 구간 창의 사유가 독립 구간 줄까지 멈춘다
                halts = sorted(
                    {
                        f"{run.tree_key}:{run.code}:{halt}"
                        for run in _selected(runs, model, series_key)
                        if any(
                            _inside(day, members, spans) for day in run.decided_sessions
                        )
                        for halt in run.halts
                    }
                )
                inside = [
                    (day, value)
                    for day, value in sorted(series[series_key].items())
                    if _inside(day, members, spans)
                ]
                row: dict[str, Any] = {
                    "period": scope,
                    "series": series_key,
                    "fill_model_id": model,
                }
                if not inside:
                    rows.append({**row, "halts": [*halts, NO_SESSIONS]})
                    continue
                counted = _inside_sum(
                    runs,
                    model,
                    series_key,
                    members,
                    spans,
                    pick=lambda run: run.trades_by_day,
                    zero=0,
                )
                forced_trades = _inside_sum(
                    runs,
                    model,
                    series_key,
                    members,
                    spans,
                    pick=lambda run: run.forced_trades_by_day,
                    zero=0,
                )
                if counted == forced_trades:
                    # SAFETY: 비강제 왕복이 0 이면 0 으로 깔린 날들은 표본이 아니라 빈 달력이다 — 구간 단위로 묻는다(창 단위로 물으면 왕복이 있는 구간까지 멈춘다)
                    halts.append(HALT_NO_DAILY_SAMPLE)
                row.update(
                    research_metrics(
                        inside,
                        halts=halts,
                        fill_model_id=model,
                        # SAFETY: 일별 표본과 같은 기준으로 센다 — 강제 종결을 더해 적으면 같은 줄의 왕복 수와 날이 창 수만큼 어긋난다
                        trades=counted - forced_trades,
                        forced_close_after_cost_krw=_inside_sum(
                            runs,
                            model,
                            series_key,
                            members,
                            spans,
                            pick=lambda run: run.forced_by_day,
                            zero=Decimal(0),
                        ),
                        block_days=daily_config.block_days,
                        draws=daily_config.bootstrap_draws,
                        seed=daily_config.bootstrap_seed,
                    )
                )
                row["forced_close_trades"] = forced_trades
                if series_key == DIFF:
                    # SAFETY: 차이 계열의 부속 칸은 네 트리의 합이라 뜻이 없다 — 선언과 기준선의 왕복·강제 종결을 더한 수가 «차이» 의 값으로 읽히면 보고값이 두 배가 된다
                    for key in (
                        "trades",
                        "forced_close_trades",
                        "forced_close_after_cost_krw",
                    ):
                        row.pop(key, None)
                rows.append(row)
    return tuple(rows)


def judge(
    plan: SamplePlan,
    *,
    plan_path: Path,
    data_root: Path,
    counts_only: bool,
) -> Judgement:
    """판정 한 번. ``counts_only`` 는 지표를 부르지 않는 유일한 방식이다."""
    store = verify_store(data_root, plan)
    chain = build_windows(data_root, plan, store)
    daily_config = None
    if not counts_only:
        try:
            daily_config = load_research_assumptions().daily_metrics
        except ResearchConfigError as exc:
            raise SampleRefusal(str(exc)) from exc
    commit, dirty = _source_state()
    # SAFETY: 계획 · 설정 · 트리의 지문은 리플레이 전에 잰다 — 수 분 걸리는 실행 뒤에 읽으면 그 사이에 바뀐 파일의 지문이 적혀, 판정 수를 낸 입력과 머리에 적힌 입력이 달라진다
    sources = (
        _sha256(plan_path),
        _sha256(RESEARCH_CONFIG),
        tuple(
            (
                key,
                rp.tenant_facts(_tree_path(tree)).tree_id,
                _tree_digest(_tree_path(tree)),
            )
            for key, tree in plan.trees.pairs()
        ),
    )
    runs = tuple(
        _run_one(
            data_root,
            plan,
            tree_key=key,
            tree=tree,
            window=window,
            conservative=conservative,
            counts_only=counts_only,
        )
        for key, tree in plan.trees.pairs()
        for window in chain.windows
        # SAFETY: 수만 셀 때도 두 체결 모델을 다 돈다 — 보수 모델은 관통 1틱 · 재호가 0 이라 왕복이 많이 빠질 수 있고, 그 수를 모르면 «보수 모델에서도 평균 양수» 합격선이 몇 왕복 위에 서는지 승인 전에 알 수 없다
        for conservative in (False, True)
    )
    plan_sha256, research_config_sha256, trees = sources
    judgement = Judgement(
        plan=plan,
        plan_sha256=plan_sha256,
        research_config_sha256=research_config_sha256,
        commit=commit,
        dirty=dirty,
        store=store,
        trees=trees,
        chain=chain,
        runs=runs,
        counts_only=counts_only,
    )
    if daily_config is None:
        return judgement
    return dataclasses.replace(
        judgement, metrics=_metrics_rows(plan, runs, daily_config)
    )


def _counts_lines(judgement: Judgement) -> list[str]:
    """창 표와 구간 표 — 손익 칸은 없다. 왕복은 체결 모델마다 한 줄이다."""
    plan = judgement.plan
    runs = judgement.runs
    spans = plan.spans()
    models = sorted({run.fill_model_id for run in runs})
    # SAFETY: 프레임 · 결정 세션은 체결 모델과 무관하므로 한 모델에서만 센다 — 모델마다 더하면 창의 세션 수가 모델 수만큼 부풀고, 그 수가 사전 등록의 표본 크기로 적힌다
    declared = [
        run
        for run in runs
        if run.tree_key == DIRECTIONS[0] and run.fill_model_id == models[0]
    ]
    frame = {run.code: len(run.frame_sessions) for run in declared}
    decided = {run.code: len(run.decided_sessions) for run in declared}
    lines = [
        f"창 {len(judgement.chain.windows)} · 프레임 {sum(frame.values())} · "
        f"결정 {sum(decided.values())} · 밀도로 버린 세션 "
        f"{len({day for run in declared for day in run.dropped_sessions})} · "
        f"규칙 월물이 없는 날 {len(judgement.chain.absent_days)} · "
        f"체결 모델 {', '.join(models)}",
        "",
        "| 월물 | 첫 날 | 마지막 날 | 프레임 | 결정 |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for window in judgement.chain.windows:
        lines.append(
            f"| {window.code} | {window.first_day} | {window.last_day} | "
            f"{frame.get(window.code, 0)} | {decided.get(window.code, 0)} |"
        )
    heads = [f"왕복 {key}" for key, _tree in plan.trees.pairs()]
    lines += [
        "",
        "| 구간 | 결정 세션 | 모델 | " + " | ".join(heads) + " |",
        "| --- | ---: | --- | " + " | ".join("---:" for _ in heads) + " |",
    ]
    for scope, members in plan.scopes():
        sessions = len(
            {
                day
                for run in declared
                for day in run.decided_sessions
                if _inside(day, members, spans)
            }
        )
        for model in models:
            trips = [
                _inside_sum(
                    runs,
                    model,
                    key,
                    members,
                    spans,
                    pick=lambda run: run.trades_by_day,
                    zero=0,
                )
                for key, _tree in plan.trees.pairs()
            ]
            lines.append(
                f"| {scope} | {sessions} | {model} | "
                + " | ".join(str(value) for value in trips)
                + " |"
            )
    return lines


def _cost_sources(judgement: Judgement) -> tuple[str, ...]:
    """실행들이 읽은 비용 가정의 출처 — 설정 키 이름들."""
    return tuple(
        sorted(
            {
                f"{name}={source}"
                for run in judgement.runs
                for name, source in run.cost_sources.items()
            }
        )
    )


def _cell(value: Any) -> str:
    """표의 한 칸 — 뜻이 없거나 내지 않은 값은 줄표다."""
    return "—" if value is None else str(value)


def render_text(judgement: Judgement) -> str:
    """사람이 읽는 표 — 머리에 출처, 그 다음 수."""
    plan = judgement.plan
    store = judgement.store
    lines = [
        f"판정 표본 {plan.product} · "
        f"{'counts-only' if judgement.counts_only else '지표'} · "
        f"{plan.first_session}..{plan.last_session}",
        f"  commit {judgement.commit}{' (dirty)' if judgement.dirty else ''}",
        f"  store_digest {store.digest}",
        f"  plan_sha256 {judgement.plan_sha256}",
        f"  research_config_sha256 {judgement.research_config_sha256}",
        f"  저장본 월물 {len(store.codes)} · 세션 {store.sessions} · 봉 {store.bars}",
        f"  수집 출처 {' / '.join(store.revisions)}",
        f"  비용 출처 {' / '.join(_cost_sources(judgement))}",
    ]
    lines += [
        f"  tree {key} {tree_id} {digest}" for key, tree_id, digest in judgement.trees
    ]
    lines += ["", *_counts_lines(judgement)]
    if judgement.counts_only:
        return "\n".join(lines) + "\n"
    lines += [
        "",
        "| 구간 | 계열 | 모델 | 날 | 왕복 | 강제 종결(수/원) | 평균 일손익 | 최악 일 | "
        "MDD | 손실 확률 | 멈춤 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in judgement.metrics:
        # SAFETY: 합격선이 읽는 값은 텍스트 표에 보인다 — 날 · 왕복만 내면 판정을 읽으려고 전문 JSON 을 열어야 하고, 그 파일에는 일별 손익이 들어 있다
        bootstrap = row.get("block_bootstrap") or {}
        lines.append(
            f"| {row['period']} | {row['series']} | {row['fill_model_id']} | "
            f"{row.get('days', 0)} | {_cell(row.get('trades'))} | "
            f"{_cell(row.get('forced_close_trades'))} / "
            f"{_cell(row.get('forced_close_after_cost_krw'))} | "
            f"{_cell(row.get('mean_daily_krw'))} | "
            f"{_cell(row.get('worst_day_krw'))} | {_cell(row.get('mdd_krw'))} | "
            f"{_cell(bootstrap.get('loss_share'))} | "
            f"{'; '.join(row.get('halts') or ()) or '—'} |"
        )
    return "\n".join(lines) + "\n"


def render_json(judgement: Judgement, *, full: bool) -> str:
    """``full`` 일 때만 일별 계열이 든다 — 전문은 ``--out`` 의 파일에만 쓴다."""
    document: dict[str, Any] = {
        "commit": judgement.commit,
        "dirty": judgement.dirty,
        "counts_only": judgement.counts_only,
        "plan_sha256": judgement.plan_sha256,
        "research_config_sha256": judgement.research_config_sha256,
        "store": {
            "digest": judgement.store.digest,
            "codes": list(judgement.store.codes),
            "sessions": judgement.store.sessions,
            "bars": judgement.store.bars,
            "collected_revisions": list(judgement.store.revisions),
        },
        "trees": [
            {"key": key, "tree_id": tree_id, "digest": digest}
            for key, tree_id, digest in judgement.trees
        ],
        "windows": [
            {
                "code": window.code,
                "from": str(window.first_day),
                "to": str(window.last_day),
                "sessions": window.sessions,
            }
            for window in judgement.chain.windows
        ],
        "cost_sources": list(_cost_sources(judgement)),
        "absent_days": list(judgement.chain.absent_days),
        "thin_days": list(judgement.chain.thin_days),
        "runs": [
            {
                "tree": run.tree_key,
                "code": run.code,
                "fill_model_id": run.fill_model_id,
                "frame_sessions": len(run.frame_sessions),
                "decision_sessions": len(run.decided_sessions),
                "trades": run.trades,
                "dropped_sessions": list(run.dropped_sessions),
            }
            for run in judgement.runs
        ],
    }
    if not judgement.counts_only:
        # SAFETY: 일별 손익은 표준 출력에 내지 않는다 — 터미널 로그와 보고서로 흘러 들어가면 공개 저장소의 이슈 · PR 에 그대로 붙는다
        document["metrics"] = [
            dict(row) if full else {k: v for k, v in row.items() if k != DAILY_SERIES}
            for row in judgement.metrics
        ]
        if full:
            document["daily"] = {
                f"{run.tree_key}:{run.code}:{run.fill_model_id}": [
                    [day, str(value)] for day, value in run.daily or ()
                ]
                for run in judgement.runs
            }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _refuse_repo_out(out: Path) -> None:
    """전문은 저장소 밖이나 gitignore 된 ``data/`` 아래에만 쓴다."""
    for candidate in (out.expanduser().absolute(), out.expanduser().resolve()):
        if not candidate.is_relative_to(REPO_ROOT):
            continue
        if candidate.is_relative_to(REPO_ROOT / "data"):
            continue
        # SAFETY: 일별 손익은 공개 저장소에 들어가면 안 된다 — 한 번 커밋되면 지워도 이력에 남는다
        raise SampleRefusal(
            f"{out}: 저장소 안에는 전문을 쓰지 않는다 — gitignore 된 "
            f"{REPO_ROOT / 'data'} 아래나 저장소 밖을 준다"
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="사전 등록된 계획으로 Gate 3 판정을 돌린다"
    )
    parser.add_argument("--plan", required=True, type=Path, help="계획 YAML")
    parser.add_argument("--data-root", required=True, type=Path, help="연구용 저장본")
    parser.add_argument(
        "--counts-only",
        action="store_true",
        help="세션 · 왕복 수만 센다(체결 모델 둘 다) — 손익 지표를 부르지 않는 유일한 방식",
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="전문 JSON 을 쓸 디렉터리 (저장소 밖)"
    )
    parser.add_argument("--json", dest="as_json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.out is not None:
            _refuse_repo_out(args.out)
        judgement = judge(
            load_plan(args.plan),
            plan_path=args.plan,
            data_root=args.data_root,
            counts_only=args.counts_only,
        )
        text = (
            render_json(judgement, full=False)
            if args.as_json
            else render_text(judgement)
        )
        if args.out is not None:
            args.out.mkdir(parents=True, exist_ok=True)
            target = args.out / f"{args.plan.stem}-{judgement.store.digest[:12]}.json"
            target.write_text(render_json(judgement, full=True), encoding="utf-8")
            text += f"전문 {target.name}\n"
        sys.stdout.write(text)
    except (
        SampleRefusal,
        IngestRefusal,
        dm.DataManifestError,
        MarketDataStoreError,
        OSError,
    ) as exc:
        sys.stderr.write(f"research_sample: {exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
