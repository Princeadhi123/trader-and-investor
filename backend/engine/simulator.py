"""Day-by-day simulator for strategies that set target weights.

The order of events is the live engine's: targets are decided from finished daily bars, and traded at the
NEXT day's opening price of each market. A closed market does not trade that day. Every fill pays
commission, slippage and, for US stocks, the currency conversion (costs.py). Amounts are in euros.
"""
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from engine import costs
from engine.market_data import Panel

DAYS_PER_YEAR = 252
THRESHOLD = 0.20            # ignore drift smaller than 20% of the target


def trade_mask(want: np.ndarray, have: np.ndarray, min_order: np.ndarray, threshold: float = THRESHOLD) -> np.ndarray:
    """Which positions to trade, given target and current values and the smallest sensible order for each.
    The live engine uses the same rule."""
    gap = np.abs(want - have)
    trade = (gap > threshold * np.maximum(want, 1e-9)) & (gap >= min_order)
    return trade | ((want <= 0) & (have > 0))              # leaving a position always goes through


@dataclass
class SimResult:
    equity: pd.Series
    trades: list[dict]
    costs: float                                            # fees and slippage, euros
    turnover: float                                         # traded value / equity, per year
    exposure: pd.Series
    halted_on: Optional[pd.Timestamp] = None
    holdings: dict = field(default_factory=dict)


def simulate(weights: pd.DataFrame, panel: Panel, start=None, end=None, *, initial: float = 10_000.0,
             threshold: float = THRESHOLD, cost_scale: float = 1.0,
             max_drawdown_pct: float = 100.0, label: str = "") -> SimResult:
    symbols = list(weights.columns)
    days = panel["close"].loc[start:end].index
    first = panel["close"].index.get_loc(days[0])
    targets = weights.reindex(panel["close"].index).ffill().fillna(0.0).to_numpy()
    open_, close = (panel[f][symbols].to_numpy() for f in ("open", "close"))
    slip = np.array([costs.slippage(s) for s in symbols]) * cost_scale
    smallest = np.array([costs.min_order(s) for s in symbols])
    n = len(symbols)
    qty, entry, last = np.zeros(n), np.zeros(n), np.zeros(n)
    opened: list = [None] * n
    cash, peak, paid, traded = initial, initial, 0.0, 0.0
    equity, exposure, trades, halted_on = [], [], [], None

    def fee(j: int, value: float, price: float) -> float:
        return cost_scale * costs.commission(symbols[j], value, price, fx=costs.DOLLAR_IN_EUROS)

    for t, day in enumerate(days, first):
        can = ~np.isnan(open_[t]) & (open_[t] > 0)
        price = np.where(can, open_[t], last)
        gone = (qty > 0) & np.isnan(close[t])                # taken over or delisted: out at the last price
        for j in np.flatnonzero(gone):
            cash += qty[j] * last[j]
            trades.append(_trade(symbols[j], label, entry[j], last[j], qty[j], opened[j], day, "delisted", 0.0))
            qty[j] = 0.0
        value = cash + float(qty @ price)
        if t > 0:
            want, have = np.where(can, targets[t - 1], 0.0) * value, qty * price
            go = trade_mask(want, have, smallest, threshold) & can
            for j in np.flatnonzero(go & (want < have)):
                amount = qty[j] if want[j] <= 0 else (have[j] - want[j]) / price[j]
                fill = price[j] * (1 - slip[j])
                cost = fee(j, amount * fill, fill)
                cash += amount * fill - cost
                paid += cost + amount * price[j] * slip[j]
                traded += amount * fill / value
                trades.append(_trade(symbols[j], label, entry[j], fill, amount, opened[j], day,
                                     "signal" if want[j] <= 0 else "rebalance", cost))
                qty[j] = 0.0 if want[j] <= 0 else qty[j] - amount
            if halted_on is None:
                for j in np.flatnonzero(go & (want > have)):
                    fill = price[j] * (1 + slip[j])
                    spend = min(want[j] - have[j], cash * 0.998 - 1.5)
                    if spend < smallest[j]:
                        continue
                    cost, bought = fee(j, spend, fill), spend / fill
                    cash -= spend + cost
                    paid += cost + bought * price[j] * slip[j]
                    traded += spend / value
                    if qty[j] == 0:
                        opened[j] = day
                    entry[j] = (qty[j] * entry[j] + spend) / (qty[j] + bought)
                    qty[j] += bought
        last = np.where(np.isnan(close[t]), last, close[t])
        value = cash + float(qty @ last)
        peak = max(peak, value)
        if halted_on is None and value < peak * (1 - max_drawdown_pct / 100):
            halted_on = day
        equity.append(value)
        exposure.append(1 - cash / value)
    years = max(len(days) / DAYS_PER_YEAR, 1e-9)
    return SimResult(pd.Series(equity, days), trades, paid, traded / years, pd.Series(exposure, days), halted_on,
                     {symbols[j]: float(qty[j] * last[j] / value) for j in np.flatnonzero(qty)})


def _trade(symbol, label, entry, exit_, qty, opened, closed, reason, fee) -> dict:
    return {"symbol": symbol, "strategy": label, "entry_price": float(entry), "exit_price": float(exit_),
            "quantity": float(qty), "pnl": float(qty * (exit_ - entry) - fee), "opened_at": str(opened)[:10],
            "closed_at": str(closed)[:10], "exit_reason": reason}


def performance(equity: pd.Series) -> dict:
    returns = equity.pct_change().dropna()
    years = max((equity.index[-1] - equity.index[0]).days / 365.25, 1e-9)
    std = returns.std() if len(returns) > 1 else 0.0
    growth = equity.iloc[-1] / equity.iloc[0]
    drawdown = equity / equity.cummax() - 1
    return {"growth": float(growth), "return_pct": float((growth - 1) * 100),
            "cagr_pct": float((growth ** (1 / years) - 1) * 100),
            "vol_pct": float(std * np.sqrt(DAYS_PER_YEAR) * 100),
            "sharpe": float(returns.mean() / std * np.sqrt(DAYS_PER_YEAR)) if std > 0 else 0.0,
            "max_drawdown_pct": float(drawdown.min() * 100)}


def buy_and_hold(panel: Panel, mix: dict[str, float], start=None, end=None, initial: float = 10_000.0) -> pd.Series:
    """Bought once at the first close and never touched."""
    close = panel["close"][list(mix)].loc[start:end].ffill().dropna()
    return initial * (close / close.iloc[0] * pd.Series(mix)).sum(axis=1) / sum(mix.values())
