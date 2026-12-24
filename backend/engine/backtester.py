"""Replays any mix of strategies over the past, with the live engine's rules and costs. Amounts are in euros."""
import logging
import threading
from datetime import date
from typing import Optional

import pandas as pd

from engine import market_data, simulator, universe
from engine.instruments import COMMODITIES, CORE, FUNDS, display_name
from engine.market_data import Panel
from engine.planner import COMMODITY_START, FUND_START, STOCK_START
from engine.strategies import STRATEGIES

logger = logging.getLogger(__name__)

# Enough history to decide from. The encoder has read earnings releases since 2018
EARLIEST = {"funds": pd.Timestamp("2007-06-01"), "commodities": pd.Timestamp("2009-06-01"), "stocks": pd.Timestamp("2018-07-02")}
BENCHMARKS = {"Hold XNAS + SMH": {CORE[0]: 0.5, CORE[1]: 0.5}, "Hold S&P 500": {"SXR8.DE": 1.0}}
CHART_POINTS = 700
SHORTEST = 10                                                 # trading days; "growth a year" means nothing below that


class NoTest(ValueError):
    """The message is shown to the user."""

_locks = {kind: threading.Lock() for kind in EARLIEST}        # loading 600 stocks once is enough, and does not hold up the funds
_cache: dict[str, tuple[date, Panel]] = {}


def panel_of(kind: str) -> Panel:
    """All funds, all commodities, or every S&P 500 member since 2016 with a price history. Kept in memory for the day."""
    with _locks[kind]:
        day, panel = _cache.get(kind, (None, None))
        if day != date.today():
            _cache.pop(kind, None)                             # frees the memory first
            if kind == "funds":
                panel = market_data.fund_panel(FUNDS, FUND_START, max_age_hours=12)
            elif kind == "commodities":
                panel = market_data.fund_panel(COMMODITIES, COMMODITY_START, max_age_hours=12)
            else:
                panel = universe.load(STOCK_START, max_age_hours=24)
                panel["mask"] = universe.traded_mask(panel)
            _cache[kind] = date.today(), panel
        return panel


def combine(panels: list[Panel]) -> Panel:
    if len(panels) == 1:
        return panels[0]
    days = panels[0]["close"].index
    for panel in panels[1:]:
        days = days.union(panel["close"].index)
    out = {f: pd.concat([p[f].reindex(days) for p in panels], axis=1) for f in ("open", "close")}
    out = {f: x.loc[:, ~x.columns.duplicated()] for f, x in out.items()}      # gold is a fund and a commodity
    for panel in reversed(panels):                         # value a closed market at its last price, but never past a delisting
        columns = panel["close"].columns
        out["close"][columns] = panel["close"].reindex(days, method="ffill")
    return out


def mixed_weights(mix: dict[str, float]) -> tuple[pd.DataFrame, Panel]:
    kinds = list(dict.fromkeys(STRATEGIES[k].universe for k in mix))
    panel = combine([panel_of(k) for k in kinds])
    total = pd.DataFrame(0.0, index=panel["close"].index, columns=panel["close"].columns)
    for key, share in mix.items():
        weights = STRATEGIES[key].weights_history(panel_of(STRATEGIES[key].universe))
        total = total.add(share * weights.reindex(total.index, method="ffill").reindex(columns=total.columns), fill_value=0.0)
    return total.loc[:, (total > 0).any()], panel


def earliest(mix: dict[str, float]) -> pd.Timestamp:
    return max(d for k in mix for d in (EARLIEST[STRATEGIES[k].universe], STRATEGIES[k].begins()) if d is not None)


def from_start(equity: pd.Series, initial: float) -> pd.Series:
    """With the money it began with, so that the first day counts too."""
    return pd.concat([pd.Series([float(initial)], [equity.index[0] - pd.Timedelta(days=1)]), equity])


def simulated(weights: pd.DataFrame, panel: Panel, first: pd.Timestamp, end: Optional[str], **how) -> simulator.SimResult:
    if len(panel["close"].loc[first:end]) < SHORTEST:
        raise NoTest(f"Choose a longer period: at least {SHORTEST} trading days between {first:%d %B %Y} and the end")
    return simulator.simulate(weights, panel, first, end, **how)


def yearly(equity: pd.Series) -> dict[int, float]:
    ends = equity.groupby(equity.index.year).last()
    before = ends.shift(1).fillna(equity.iloc[0])
    return {int(y): round(float(v), 2) for y, v in ((ends / before - 1) * 100).items()}


def points(series: pd.Series) -> list:
    """Enough points for a chart; always with the last one."""
    step = max(1, len(series) // CHART_POINTS)
    thin = series.iloc[::-1].iloc[::step].iloc[::-1]
    return [[str(d.date()), round(float(v), 2)] for d, v in thin.items()]


def run(mix: dict[str, float], start: Optional[str] = None, end: Optional[str] = None, initial: float = 10_000.0,
        cost_scale: float = 1.0, max_drawdown_pct: float = 100.0) -> dict:
    first = max(pd.Timestamp(start or "2016-01-01"), earliest(mix))
    weights, panel = mixed_weights(mix)
    result = simulated(weights, panel, first, end, initial=initial, cost_scale=cost_scale, max_drawdown_pct=max_drawdown_pct, label="+".join(mix))
    equity, funds = result.equity, panel_of("funds")
    closed = [t for t in result.trades if t["exit_reason"] != "rebalance"]
    lines = {"Strategy": equity}
    for name, assets in BENCHMARKS.items():
        lines[name] = simulator.buy_and_hold(funds, assets, equity.index[0], end, initial).reindex(equity.index).ffill().bfill()
    lines = {name: from_start(line, initial) for name, line in lines.items()}
    warnings = []
    seen = [STRATEGIES[k].flattered_before() for k in mix if STRATEGIES[k].flattered_before() is not None]
    if seen and equity.index[0] < max(seen):
        warnings.append(f"The LLMs may remember earlier weeks from their training. Only results after {max(seen):%d %B %Y} are certainly unseen.")
    if any(STRATEGIES[k].universe == "stocks" for k in mix):
        warnings.append("Stocks that were taken over or went bankrupt often have no free price history. About 18% of index members are missing in 2018, 7% in 2022, none today, which flatters earlier years.")
    if equity.index[0] < pd.Timestamp("2019-01-01"):
        warnings.append("Before a euro fund existed, its US twin in euros stands in for it.")
    return {"mix": mix, "start": str(equity.index[0].date()), "end": str(equity.index[-1].date()), "initial": initial,
            "lines": {name: points(line) for name, line in lines.items()},
            "drawdown": {name: points((line / line.cummax() - 1) * 100) for name, line in lines.items()},
            "performance": {name: simulator.performance(line) for name, line in lines.items()},
            "years": {name: yearly(line) for name, line in lines.items()},
            "costs": result.costs, "turnover": result.turnover, "exposure_pct": float(result.exposure.mean() * 100),
            "halted_on": str(result.halted_on.date()) if result.halted_on is not None else None,
            "trades_closed": len(closed), "win_rate_pct": 100 * sum(t["pnl"] > 0 for t in closed) / len(closed) if closed else None,
            "trades": [{**t, "name": display_name(t["symbol"])} for t in closed[-150:]][::-1],
            "holdings": {display_name(s): w for s, w in sorted(result.holdings.items(), key=lambda x: -x[1])}, "warnings": warnings}


def compare(start: Optional[str] = None, end: Optional[str] = None, cost_scale: float = 1.0) -> dict:
    """Every strategy alone, over the same period, best risk-adjusted result first. A strategy without enough
    history for the whole period is left out and named."""
    first, rows, lines, missing = pd.Timestamp(start or "2018-07-02"), [], {}, []
    for key, strategy in STRATEGIES.items():
        begins = earliest({key: 1.0})
        if begins > first + pd.Timedelta(days=10):
            missing.append({"name": strategy.name, "from": str(begins.date())})
            continue
        weights, panel = mixed_weights({key: 1.0})
        result = simulated(weights, panel, first, end, cost_scale=cost_scale)
        equity = from_start(result.equity, 10_000)
        lines[key] = points(equity / 100)
        rows.append({"key": key, "name": strategy.name, "market": strategy.universe, "uses_ai": strategy.uses_ai, "benchmark": strategy.benchmark,
                     "turnover": result.turnover, "costs": result.costs, **simulator.performance(equity)})
    rows.sort(key=lambda r: -r["sharpe"])
    return {"start": str(first.date()), "end": end or str(date.today()), "rows": rows, "lines": lines, "missing": missing}
