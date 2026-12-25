"""XNAS and SMH Trend: your two funds, XNAS (Nasdaq 100) and SMH (semiconductors), held while their trend is up.

The stock-market version of the crypto bot's BTC+ETH Trend. Each fund gets half the account. It is bought
when its price is 3% above its 200-day average and sold when it is 3% below; in between nothing changes.

The crypto rule (above the 50, 100 and 200-day averages) was tried first and sells too often for stock
funds. The 200-day average with a 3% band had the best Sharpe ratio of six standard rules in 2007-2015,
and again in 2016-2026, which was not used for the choice (research/README.md).
"""
import pandas as pd

from engine.instruments import CORE
from engine.market_data import Panel
from .base import MAX_GROSS, Strategy


class CoreTrendStrategy(Strategy):
    key = "core_trend"
    name = "XNAS and SMH Trend"
    summary = "Holds XNAS and SMH while each is above its 200-day average price, otherwise cash."

    def __init__(self, windows: tuple[int, ...] = (200,), band: float = 0.03):
        self.windows, self.band = windows, band

    def in_trend(self, close: pd.DataFrame) -> pd.DataFrame:
        """In once the price is above every average by `band`, out once it is below any of them by `band`."""
        averages = [close.rolling(w).mean() for w in self.windows]
        above = pd.concat([(close > a * (1 + self.band)).astype(int) for a in averages]).groupby(level=0).min() == 1
        below = pd.concat([(close < a * (1 - self.band)).astype(int) for a in averages]).groupby(level=0).max() == 1
        state = pd.DataFrame(float("nan"), close.index, close.columns).mask(above, 1.0).mask(below, 0.0)
        return state.ffill().fillna(0.0)

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        core = [s for s in CORE if s in panel["close"]]
        return self.in_trend(panel["close"][core]) * MAX_GROSS / len(CORE)     # half each, also while one of them is missing

    def signals(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"][list(CORE)]
        table = pd.DataFrame({f"above_{w}d_pct": (close.iloc[-1] / close.tail(w).mean() - 1) * 100 for w in (50, 100, 200)})
        table["in_trend"] = self.in_trend(close).iloc[-1] > 0
        return table
