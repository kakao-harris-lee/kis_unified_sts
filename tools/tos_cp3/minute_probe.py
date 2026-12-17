"""CP-3 bar-frame helpers shared by the live producer and B1a."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from shared.indicators.fields import (
    FieldBar,
    FieldEvalError,
    FieldEvaluator,
    FieldsDocument,
    PriceGrid,
)
from tools.tos_cp3.produce_fields import ProduceFieldsError, replay_admission_offset

COLUMNS = ["code", "timestamp", "open", "high", "low", "close", "volume"]

__all__ = ["COLUMNS", "frame", "seed_capacity"]


def frame(rows: list[tuple]) -> pd.DataFrame:
    return (
        pd.DataFrame(rows, columns=COLUMNS)
        .sort_values("timestamp")
        .reset_index(drop=True)
    )


def seed_capacity(
    df: pd.DataFrame,
    document: FieldsDocument,
    *,
    grids: Mapping[str, PriceGrid] | None = None,
) -> int:
    """How many seed samples *df* holds, counted the way the windows take them."""
    seed = document.seed
    if seed is None:
        raise ProduceFieldsError(
            "the declaration carries no 'seed' block, so the seed length it "
            "needs is unknown — refusing rather than assuming a window length"
        )
    if df.empty:
        return 0
    evaluator = FieldEvaluator(document, grids=grids)
    admitted_from = replay_admission_offset(df)
    samples = 0
    ohlcv = df[["timestamp", "open", "high", "low", "close", "volume"]]
    for index, row in enumerate(ohlcv.itertuples(index=False, name=None)):
        timestamp, open_, high, low, close, volume = row
        bar = FieldBar.create(
            timestamp,
            open=float(open_),
            high=float(high),
            low=float(low),
            close=float(close),
            volume=float(volume),
        )
        if index < admitted_from:
            evaluator.warm(bar)
            continue
        try:
            values = evaluator.step(bar).values
        except FieldEvalError as exc:
            # SAFETY: the omission gate's own bars arrive with the fields before the refusing one already evaluated, so they are counted or skipped on their own verdict rather than silently dropped from the seed
            values = exc.values
            if seed.sample_when not in values:
                # SAFETY: a refusal BEFORE the gate was reached is a declaration the producer cannot evaluate, not an unpublishable bar — swallowing it would size a seed from a frame the session will then refuse bar by bar.
                raise
        if values.get(seed.sample_when) is True:
            samples += 1
    return samples
