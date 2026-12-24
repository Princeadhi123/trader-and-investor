"""How stocks moved after each of the skill's daily setups, 2016-2026.

    python -m research.setups

Universe: the 150 most traded S&P 500 members at the time. Bought at the next open, sold at the close h days
later. "Edge" is the return minus the average of the same 150 stocks over the same days.
"""
import numpy as np
import pandas as pd

from engine import universe


def rsi(close: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    move = close.diff()
    up = move.clip(lower=0).ewm(alpha=1 / n, min_periods=n).mean()
    down = (-move.clip(upper=0)).ewm(alpha=1 / n, min_periods=n).mean()
    return 100 - 100 / (1 + up / down)


def setups(close: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The five rules of the skill's scan.find_setups, for every stock and day at once, and two classics."""
    ma20, ma200 = close.rolling(20).mean(), close.rolling(200).mean()
    strength, strength2 = rsi(close), rsi(close, 2)
    high5, low5 = close.rolling(5).max(), close.rolling(5).min()
    up = close > ma200
    return {
        "breakout_20d": close > close.shift(1).rolling(20).max(),
        "bull_flag": (close.shift(5) / close.shift(15) - 1 > 0.10) & ((high5 - low5) / close < 0.05),
        "reclaim_ma20": (close.shift(1) < ma20.shift(1)) & (close > ma20),
        "oversold": strength < 30,
        "oversold_bounce": (strength.shift(1) < 30) & (close > close.shift(1)),
        "oversold in uptrend": (strength < 35) & up,
        "RSI(2) below 10 in uptrend": (strength2 < 10) & up,
        "RSI(2) below 5 in uptrend": (strength2 < 5) & up,
        "52-week high": close >= close.rolling(252).max(),
    }


ERAS = (("2017", "2021"), ("2022", "2026"))


def edges(panel, h: int) -> pd.DataFrame:
    """Per setup and era: how often, and the average edge per day with its t-value (overlapping days counted once)."""
    mask, close, open_ = panel["mask"], panel["close"], panel["open"]
    ahead = (close.shift(-h) / open_.shift(-1) - 1).where(mask)
    edge = ahead.sub(ahead.mean(axis=1), axis=0)
    rows = {}
    for name, hit in setups(close).items():
        for a, b in ERAS:
            daily = edge.where(hit & mask).loc[a:b].mean(axis=1).dropna()
            t = daily.mean() / (daily.std() / np.sqrt(len(daily) / h)) if len(daily) > 20 else np.nan
            rows.setdefault(name, {}).update({f"n {a}": int((hit & mask).loc[a:b].sum().sum()), f"edge {a}": daily.mean() * 100, f"t {a}": t})
    return pd.DataFrame(rows).T


if __name__ == "__main__":
    stocks = universe.load(max_age_hours=100)
    stocks["mask"] = universe.traded_mask(stocks)
    for days in (1, 3, 5, 10, 20):
        print(f"\nheld {days} days, edge in percent\n{edges(stocks, days).round(2).to_string()}")
