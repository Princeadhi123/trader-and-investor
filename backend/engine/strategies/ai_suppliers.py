"""AI Company Finder: the US companies that sell into AI data centers, all of them, for as long as they do.

Snowflake reads the earnings releases of the 150 most traded S&P 500 stocks in two steps (theme.py): the text
encoder makes a shortlist, and an LLM confirms which of them really sell chips, memory, networking, servers,
power or cloud computing. All confirmed companies are held, calmer ones a little larger, and the list is
renewed each month. Nobody picks the names: a company enters when its own report shows that business.

Holding only the strongest ones (`top`) made more in some periods (5 in 2018-2022, 10 in 2023-2026), but lost
almost half at worst. Holding all was chosen for the smaller drops, after seeing both periods, so the backtest
is not an unseen test of this strategy.
"""
from typing import Optional

import pandas as pd

from engine import encoder, filings, llm_client, theme
from engine.market_data import Panel
from .base import MAX_GROSS, Strategy, cap, hold_between, month_ends, realized_vol
from .global_momentum import strength

MAX_STOCK = 0.15


class AISuppliersStrategy(Strategy):
    key = "ai_suppliers"
    name = "AI Company Finder"
    summary = "Holds the large US companies that sell into AI data centers. Snowflake finds them in their own earnings reports."
    decides = "Once a month"
    universe = "stocks"
    uses_ai = True

    def __init__(self, top: Optional[int] = None):
        self.top = top

    def candidates(self, panel: Panel) -> pd.DataFrame:
        return theme.group(panel["mask"])

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        close, picked = panel["close"], self.candidates(panel)
        if self.top:
            picked = strength(close).where(picked).rank(axis=1, ascending=False) <= self.top
        inverse = (1 / realized_vol(close).clip(lower=0.10)).where(picked)
        return hold_between(cap(inverse.div(inverse.sum(axis=1), axis=0) * MAX_GROSS, MAX_STOCK), month_ends(close.index, self.universe))

    def prepare_live(self, panel: Panel) -> None:
        """Read what is new at the last month end, which decides the holdings, and today, for the dashboard."""
        if not llm_client.is_configured():
            return
        latest = panel["mask"].iloc[-1]
        filings.collect(latest.index[latest], str((panel["close"].index[-1] - pd.DateOffset(months=14)).date()))
        days = month_ends(panel["close"].index, self.universe)
        days[: max(len(days) - 45, 0)] = False
        days[-1] = True
        theme.rate_missing(panel["mask"], days)

    def signals(self, panel: Panel) -> pd.DataFrame:
        mask, chosen = panel["mask"], self.candidates(panel).iloc[-1]
        table = pd.DataFrame({"ai_score": encoder.ai_exposure(mask.index, mask.columns).iloc[-1] * 100,
                              "strength_pct": strength(panel["close"]).iloc[-1] * 100})
        return table[chosen].sort_values("strength_pct", ascending=False)
