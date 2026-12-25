"""Strongest Stocks: the 20 large US stocks that rose most over a year, without the last month.

The best known pattern in stock prices (Jegadeesh and Titman, 1993), as simple as it gets. It is the measuring
stick for the AI methods on US stocks: a model or an LLM is only worth its cost if it beats this.
"""
from typing import Optional

import numpy as np
import pandas as pd

from engine.market_data import Panel
from .base import MAX_GROSS, Strategy, month_ends

HELD, KEEP = 20, 40             # hold 20; one that stays among the best 40 is not sold, which halves the trading


def hold_best(scores: pd.DataFrame, close: pd.DataFrame, held: int = HELD, keep: int = KEEP, unscored: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """Equal weights in the best `held` stocks of each row of `scores`, held until the next row. The rows are the days of
    decision. Stocks without a score cannot be bought; those marked in `unscored` stay if they are held already."""
    stay = np.zeros(scores.shape, bool) if unscored is None else unscored.to_numpy(dtype=bool)
    ranks = scores.rank(axis=1, ascending=False, method="first").to_numpy()
    now, rows = np.zeros(scores.shape[1], bool), []
    for rank, may_stay in zip(ranks, stay):
        if np.isnan(rank).all():                                # nothing known: keep what is there
            rows.append(now * MAX_GROSS / held)
            continue
        now = now & ((rank <= keep) | may_stay & np.isnan(rank))
        fresh = np.argsort(np.where(np.isnan(rank) | now, np.inf, rank))[: held - now.sum()]
        now[fresh[~np.isnan(rank[fresh])]] = True
        rows.append(now * MAX_GROSS / held)
    weights = pd.DataFrame(np.array(rows).reshape(scores.shape), scores.index, scores.columns)
    weights = weights.reindex(close.index.union(weights.index)).ffill().reindex(close.index).fillna(0.0)
    return weights.where(close.notna(), 0.0)


class StockMomentumStrategy(Strategy):
    key = "stock_momentum"
    name = "Strongest Stocks"
    summary = "Each month, holds the 20 large US stocks that rose most over the past year. No AI: the measuring stick for the AI methods."
    decides = "Once a month"
    universe = "stocks"

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        days = month_ends(close.index, self.universe)
        rise = close.shift(21) / close.shift(252) - 1
        return hold_best(rise.where(panel["mask"])[days], close)

    def signals(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        rise = (close.iloc[-22] / close.iloc[-253] - 1).where(panel["mask"].iloc[-1]).dropna().sort_values(ascending=False)
        return pd.DataFrame({"strength_pct": rise * 100, "rank": rise.rank(ascending=False)})
