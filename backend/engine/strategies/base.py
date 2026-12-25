"""Base class for strategies that decide a target weight for every asset at once.

A strategy turns finished daily bars into one row of target weights per day. Weights are long-only and add
up to at most MAX_GROSS, so there is never any borrowed money. Row t may only use bars up to and including
day t. The live engine, the dashboard's backtests and the research scripts all call the same code.
"""
from abc import ABC, abstractmethod
from typing import Optional

import numpy as np
import pandas as pd

from engine import holidays
from engine.market_data import Panel

DAYS_PER_YEAR = 252
MAX_GROSS = 0.98                    # the rest pays fees
MAX_WEIGHT = 0.40


def realized_vol(close: pd.DataFrame, window: int = 90) -> pd.DataFrame:
    returns = close.pct_change(fill_method=None)
    return returns.rolling(window, min_periods=window // 2).std() * np.sqrt(DAYS_PER_YEAR)


def _last_days(index: pd.DatetimeIndex, frequency: str, market: str) -> np.ndarray:
    """The newest day only counts if its exchange next opens in a new week or month: 30 December is the last day of a
    year in Frankfurt, not in New York."""
    period, after = index.to_period(frequency), pd.Period(holidays.next_open(index[-1], market), frequency)
    return np.append(period[1:] != period[:-1], after != period[-1])


def month_ends(index: pd.DatetimeIndex, market: str) -> np.ndarray:
    """True on the last trading day of each finished month."""
    return _last_days(index, "M", market)


def week_ends(index: pd.DatetimeIndex, market: str) -> np.ndarray:
    """True on the last trading day of each finished week."""
    return _last_days(index, "W", market)


def hold_between(weights: pd.DataFrame, rebalance: np.ndarray) -> pd.DataFrame:
    """Keep each rebalance day's weights until the next one."""
    return weights.where(pd.Series(rebalance, weights.index), np.nan, axis=0).ffill().fillna(0.0)


def cap(weights: pd.DataFrame, max_weight: float = MAX_WEIGHT) -> pd.DataFrame:
    """Limit each asset, and the total."""
    weights = weights.fillna(0.0).clip(0, max_weight)
    gross = weights.sum(axis=1)
    return weights.mul((MAX_GROSS / gross.where(gross > MAX_GROSS)).fillna(1.0), axis=0)


class Strategy(ABC):
    key = ""
    name = ""
    summary = ""                    # one plain sentence for the dashboard
    decides = "Every trading day"   # how often it changes its mind, for the dashboard
    universe = "funds"              # "funds" (18 euro funds), "commodities" (14 euro notes) or "stocks" (US)
    uses_ai = False
    benchmark = False               # only there to compare with

    @abstractmethod
    def weights_history(self, panel: Panel) -> pd.DataFrame:
        """Target weights for every day (date x symbol), using no later data."""

    def prepare_live(self, panel: Panel) -> None:
        """Called before live weights are read, for example to ask the LLMs."""

    def flattered_before(self) -> Optional[pd.Timestamp]:
        """Results before this day may look too good, because a trained model could already know them."""
        return None

    def begins(self) -> Optional[pd.Timestamp]:
        """First day it can decide on, if that is later than its prices allow."""
        return None

    def signals(self, panel: Panel) -> pd.DataFrame:
        """What the strategy sees today, for the dashboard: one row per asset."""
        return pd.DataFrame()

    def target_weights(self, panel: Panel) -> dict[str, float]:
        self.prepare_live(panel)
        return {s: float(w) for s, w in self.weights_history(panel).iloc[-1].items() if w > 0}
