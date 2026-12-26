"""연구 단계 가정 값의 선언 — `config/tos_research.yaml` 을 읽는 하나뿐인 자리."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

__all__ = [
    "FUTURES_SLIPPAGE_RATIO_SOURCE",
    "RESEARCH_CONFIG",
    "ConservativeFill",
    "DailyMetricsConfig",
    "ResearchAssumptions",
    "ResearchConfigError",
    "ResearchCostAssumptions",
    "load_research_assumptions",
]

RESEARCH_CONFIG = Path(__file__).resolve().parents[2] / "config" / "tos_research.yaml"

FUTURES_SLIPPAGE_RATIO_SOURCE = (
    "config/tos_research.yaml::cost_assumptions.futures_slippage_ratio"
)


class ResearchConfigError(RuntimeError):
    """연구 가정 파일이 없거나, 모양이 선언과 다르다."""


class _ResearchModel(BaseModel):
    # SAFETY: strict 는 YAML 작성자가 실수로 적은 따옴표 친 숫자를 바꿔 받지 않고 거부하며, extra='forbid' 는 아무 규칙도 읽지 않는 키를 거부한다 — 오타 난 잎은 그러지 않으면 조용히 버려지고, 아무도 정하지 않은 가정으로 판정이 돈다
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class ConservativeFill(_ResearchModel):
    """계획 §4.3 의 보수 시나리오 가정 — null 인 값은 운영자가 아직 정하지 않았다."""

    bar_high_field: str
    bar_low_field: str
    limit_penetration_ticks: int | None = Field(default=None, ge=0)
    adverse_slippage_ticks: int | None = Field(default=None, ge=0)
    partial_fill_ratio: float | None = Field(default=None, gt=0.0, le=1.0)
    reprice_bars: int | None = Field(default=None, ge=0)

    def unset(self) -> tuple[str, ...]:
        """아직 정해지지 않은 가정의 이름들. 비어 있을 때만 이 시나리오를 돌린다."""
        return tuple(
            name
            for name in (
                "limit_penetration_ticks",
                "adverse_slippage_ticks",
                "partial_fill_ratio",
                "reprice_bars",
            )
            if getattr(self, name) is None
        )


class DailyMetricsConfig(_ResearchModel):
    """계획 §4.3 · §5.2 의 일별 지표 설정. ``block_days`` 가 null 이면 부트스트랩을 내지 않는다."""

    block_days: int | None = Field(default=None, ge=1)
    bootstrap_draws: int = Field(ge=1)
    bootstrap_seed: int = Field(ge=0)


class ResearchCostAssumptions(_ResearchModel):
    """연구 리플레이만 읽는 비용 가정 — 공용 `config/execution.yaml::cost_assumptions` 와 별개다."""

    # SAFETY: `allow_inf_nan=False` 는 `.inf` 를 거부한다 — 무한 비율은 ge=0 을 통과하면서 비용 후 손익을 전부 -Infinity 로 만들고, 그 수가 «손실뿐인 전략» 으로 읽힌다
    futures_slippage_ratio: float | None = Field(
        default=None, ge=0.0, allow_inf_nan=False
    )


class ResearchAssumptions(_ResearchModel):
    conservative_fill: ConservativeFill
    cost_assumptions: ResearchCostAssumptions
    daily_metrics: DailyMetricsConfig


def load_research_assumptions(path: Path = RESEARCH_CONFIG) -> ResearchAssumptions:
    """선언된 연구 가정. 파일이 없거나 모양이 다르면 :class:`ResearchConfigError`."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ResearchConfigError(
            f"{path}: 연구 가정 파일을 읽지 못했다 — {exc}"
        ) from exc
    except yaml.YAMLError as exc:
        raise ResearchConfigError(f"{path}: YAML 로 읽히지 않는다 — {exc}") from exc
    if not isinstance(raw, dict):
        raise ResearchConfigError(f"{path}: 최상위가 매핑이어야 한다")
    try:
        return ResearchAssumptions.model_validate(raw)
    except ValidationError as exc:
        raise ResearchConfigError(f"{path}: {exc}") from exc
