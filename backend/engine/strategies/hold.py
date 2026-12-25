"""Buy and wait: the yardstick every other method has to beat after costs."""
from typing import Optional

import pandas as pd

from engine.market_data import Panel
from .base import MAX_GROSS, Strategy


class HoldStrategy(Strategy):
    """Equal parts of everything in a market, or one fund. A part is only topped up or trimmed once it is a fifth off."""
    benchmark = True
    decides = "Only once"

    def __init__(self, key: str, name: str, summary: str, universe: str, symbol: Optional[str] = None):
        self.key, self.name, self.summary, self.universe, self.symbol = key, name, summary, universe, symbol

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        close = panel["close"]
        listed = (close.notna() & (close.notna().cumsum() >= 252)).astype(float)
        if self.symbol:
            listed.loc[:, listed.columns != self.symbol] = 0.0
        return listed.div(listed.sum(axis=1).clip(lower=1), axis=0) * MAX_GROSS


HOLDS = (HoldStrategy("hold_sp500", "Hold the S&P 500", "Buys one euro fund on the 500 largest US companies and waits.", "funds", "SXR8.DE"),
         HoldStrategy("hold_funds", "Hold all 18 funds", "Buys equal parts of the 18 world funds and waits.", "funds"),
         HoldStrategy("hold_commodities", "Hold all 14 commodities", "Buys equal parts of the 14 commodities and waits.", "commodities"))
