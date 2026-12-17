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
    """How many seed samples *df* holds, counted the way the windows take them.

    Runs *document* over the frame exactly as
    :func:`~tools.tos_cp3.produce_fields.produce_bars_declarative` does — the
    leading admission offset is WARMED, the rest is stepped — and counts the
    bars whose declared ``sample_when`` gate is true. That gate is the one the
    ``gated_*`` windows read, so the count is of the samples those windows
    actually hold rather than of the bars a separate rule guesses they hold.

    Args:
        df: Chronological bar frame with this module's :data:`COLUMNS`.
        document: The tenant declaration, which must carry a ``seed`` block.
        grids: The price grids the declaration's publish entries snap to —
            counting samples still publishes each bar, so a declaration that
            snaps needs its table here too.

    Returns:
        The number of samples the frame holds.

    Raises:
        ProduceFieldsError: when *document* declares no seed.
    """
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
    # By NAME, because callers hand in both frame shapes this package produces:
    # `frame()` carries a leading `code` column and `load_bars` does not.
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
            # The omission gate's own bars (`atr <= 0` and friends) reach here
            # with the fields BEFORE the refusing one already evaluated, which
            # is where the gate sits — so they are counted or skipped on their
            # own verdict rather than silently dropped from the seed.
            # SAFETY: the omission gate's own bars arrive with the fields before the refusing one already evaluated, so they are counted or skipped on their own verdict rather than silently dropped from the seed
            values = exc.values
            if seed.sample_when not in values:
                # SAFETY: a refusal BEFORE the gate was reached is a declaration the producer cannot evaluate, not an unpublishable bar — swallowing it would size a seed from a frame the session will then refuse bar by bar.
                raise
        if values.get(seed.sample_when) is True:
            samples += 1
    return samples
