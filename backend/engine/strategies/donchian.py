"""Donchian Ensemble: nine breakout rules averaged into one signal, over 18 markets.

The rules of "Catching Crypto Trends" (Zarattini, Pagani, Barbon, 2025), which the crypto bot also uses:
- Each rule buys when the close is the highest of the last n days and leaves on the first close below a
  trailing stop. The stop is the middle of the channel and never moves down.
- n = 5, 10, 20, 30, 60, 90, 150, 250, 360. The score is the share of rules that are in the market.
- Each market gets an equal slot, scaled so that calmer markets get larger positions.
"""
import numpy as np
import pandas as pd

from engine.market_data import Panel
from .base import Strategy, cap, realized_vol

LOOKBACKS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
VOL_TARGET = 0.25


def _breakout_state(close: np.ndarray, high: np.ndarray, mid: np.ndarray) -> np.ndarray:
    state = np.zeros(len(close))
    in_market, stop = False, 0.0
    for t in range(len(close)):
        if np.isnan(high[t]):
            in_market = False
        elif in_market:
            if close[t] < stop:
                in_market = False
            else:
                stop = max(stop, mid[t])
        elif close[t] >= high[t]:
            in_market, stop = True, mid[t]
        state[t] = in_market
    return state


def donchian_score(close: pd.DataFrame, lookbacks: tuple[int, ...] = LOOKBACKS) -> pd.DataFrame:
    """Share of breakout rules that are in the market, per asset and day (0 to 1)."""
    total, values = np.zeros(close.shape), close.to_numpy(dtype=float)
    for n in lookbacks:
        high = close.rolling(n, min_periods=n).max().to_numpy()
        low = close.rolling(n, min_periods=n).min().to_numpy()
        for j in range(values.shape[1]):
            total[:, j] += _breakout_state(values[:, j], high[:, j], 0.5 * (high[:, j] + low[:, j]))
    return pd.DataFrame(total / len(lookbacks), index=close.index, columns=close.columns)


def size_positions(score: pd.DataFrame, close: pd.DataFrame, risk_scale: float) -> pd.DataFrame:
    listed = close.notna().cumsum() >= 252
    slots = listed.sum(axis=1).clip(lower=1)
    vol = realized_vol(close).clip(lower=0.05)
    return cap((score.clip(0, 1) * listed).div(slots, axis=0) * (risk_scale * VOL_TARGET / vol))


class DonchianStrategy(Strategy):
    key = "donchian"
    name = "Donchian Ensemble"
    summary = "Nine breakout rules vote on each of 18 markets; calmer markets get larger positions."

    def __init__(self, risk_scale: float = 1.0):
        self.risk_scale = risk_scale

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        return size_positions(donchian_score(panel["close"]), panel["close"], self.risk_scale)

    def signals(self, panel: Panel) -> pd.DataFrame:
        return pd.DataFrame({"trend_score": donchian_score(panel["close"].tail(800)).iloc[-1]})
