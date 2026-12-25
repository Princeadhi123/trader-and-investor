"""Trend Encoder and its plain twin, for two markets: the 18 world funds and 14 single commodities.

Both decide once a week and use the same position sizes: an equal slot per market, calmer markets larger, at most
40% in one. The plain rule holds a market while its price is above the 200-day average. The encoder may deviate from
that, and only the difference between the two shows whether it is worth having.
"""
from typing import Optional

import numpy as np
import pandas as pd

from engine import market_data
from engine.instruments import FUNDS
from engine.market_data import Panel
from . import trend_encoder as net
from .base import Strategy, cap, hold_between, week_ends


def world_of(panel: Panel) -> pd.DataFrame:
    """Large US companies and US government bonds, which every market looks at."""
    close = panel["close"]
    if any(s in close for s in net.STOCKS) and any(s in close for s in net.BONDS):
        return close
    names = [f for f in FUNDS if f.symbol in (net.STOCKS[0], net.BONDS[0])]
    return market_data.fund_panel(names, str(close.index[0].date()), max_age_hours=12)["close"]


class TrendRuleStrategy(Strategy):
    decides = "Once a week"

    def __init__(self, universe: str = "funds"):
        self.universe = universe
        where = {"funds": "18 world funds", "commodities": "14 commodities"}[universe]
        self.key = "trend_rule" if universe == "funds" else f"trend_rule_{universe}"
        self.name = "Trend Rule" if universe == "funds" else f"Trend Rule, {universe}"
        self.summary = f"Holds each of {where} while its price is above its 200-day average. No AI: the measuring stick for the Trend Encoder."

    def positions(self, panel: Panel) -> pd.DataFrame:
        return net.trend_state(panel["close"])

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        weekly = self.positions(panel) * net.slots(close)
        return hold_between(cap(weekly), week_ends(close.index, self.universe))

    def signals(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        return pd.DataFrame({"above_200d_pct": (close.iloc[-1] / close.tail(200).mean() - 1) * 100, "in_trend": net.trend_state(close).iloc[-1] > 0})


class TrendEncoderStrategy(TrendRuleStrategy):
    uses_ai = True

    def __init__(self, universe: str = "funds"):
        super().__init__(universe)
        where = {"funds": "18 world funds", "commodities": "14 commodities"}[universe]
        self.key = "trend_encoder" if universe == "funds" else f"trend_encoder_{universe}"
        self.name = "Trend Encoder" if universe == "funds" else f"Trend Encoder, {universe}"
        self.summary = f"A small Transformer, trained on about 70 markets, decides each week how much of each of {where} to hold."
        self._known: Optional[tuple] = None

    def positions(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        key = (close.index[0], close.index[-1], len(close), tuple(close.columns), float(np.nansum(close.iloc[-1])), tuple(net.years_trained()))
        known = self._known                                     # the same history is asked for by plans, signals and backtests,
        if known is None or known[0] != key:                    # in threads of their own: each returns what it asked for
            weeks = week_ends(close.index, self.universe)
            weeks[-1] = True                                    # today's view, for the dashboard
            known = self._known = key, net.sizes(close, world_of(panel), np.flatnonzero(weeks))
        return known[1]

    def signals(self, panel: Panel) -> pd.DataFrame:
        table = super().signals(panel)
        table["encoder"] = self.positions(panel).iloc[-1]
        return table


def first_unseen() -> Optional[int]:
    """From this year on the encoder decides; before it, the plain rule does, because there is too little history to learn from."""
    return min(net.years_trained(), default=None)
