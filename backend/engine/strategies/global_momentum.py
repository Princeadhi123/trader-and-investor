"""Strongest Markets: each month, move into the strongest markets.

Momentum is the best documented pattern across stocks, commodities and bonds (Asness, Moskowitz and
Pedersen, 2013; Antonacci's Dual Momentum; Faber's tactical allocation). The usual settings are used as
published: strength is the average return over 1, 3, 6 and 12 months, the top markets are held only if that
is positive, and calmer ones get larger positions. This is how the engine follows whatever is leading,
chips and Korean memory in 2026, gold and silver in 2025, energy in 2022, without being told in advance.
"""
import numpy as np
import pandas as pd

from engine.market_data import Panel
from .base import MAX_GROSS, Strategy, cap, hold_between, month_ends, realized_vol

LOOKBACKS = (21, 63, 126, 252)


def strength(close: pd.DataFrame) -> pd.DataFrame:
    return sum(close.pct_change(n, fill_method=None) for n in LOOKBACKS) / len(LOOKBACKS)


class GlobalMomentumStrategy(Strategy):
    key = "global_momentum"
    name = "Strongest Markets"
    summary = "Each month, holds the 5 strongest of 18 markets: stocks, commodities and bonds, all in euros."
    decides = "Once a month"

    def __init__(self, top: int = 5):
        self.top = top

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        power = strength(close)
        picked = (power.rank(axis=1, ascending=False) <= self.top) & (power > 0)
        inverse = (1 / realized_vol(close).clip(lower=0.05)).where(picked)
        # Each pick has a slot of 1/top; empty slots stay in cash
        share = inverse.div(inverse.sum(axis=1), axis=0).mul(picked.sum(axis=1) / self.top, axis=0)
        return hold_between(cap(share * MAX_GROSS), month_ends(close.index, self.universe))

    def signals(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        power = strength(close).iloc[-1]
        return pd.DataFrame({"strength_pct": power * 100, "rank": power.rank(ascending=False)})
