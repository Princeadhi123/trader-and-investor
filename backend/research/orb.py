"""Backtest of the day trader on the last 60 days of 5-minute bars (all the free history there is).

    python -m research.orb

Same rules as the live day trader: rank stocks at 9:45 by relative volume, buy the first 5-minute bar that
closes above the 15-minute range, stop and target set at the entry, everything sold by 15:55 New York time.
"""
import numpy as np
import pandas as pd

from engine import intraday

LAST = 76                       # the 15:50 bar: out at its close, 15:55
ENTRY_UNTIL = 71                # the 15:25 bar closes at 15:30
COST = 0.0003                   # half spread and slippage per side, large US stocks


def trades(bars: dict, stop_rule: str = "mid", target_r: float = 2.0, or_bars: int = 3, short: bool = False,
           atr: dict | None = None) -> pd.DataFrame:
    """Every breakout of every stock and day, with its result in R (multiples of the amount at risk)."""
    rows = []
    for symbol, days in bars.items():
        dates = [d for d in sorted(days) if len(days[d]) == 78]
        for i, date in enumerate(dates):
            if i < intraday.VOLUME_DAYS:
                continue
            day = days[date]
            normal = intraday.normal_range_volume(days, date)
            volume = intraday.range_volume(day)
            if not normal or not volume or day[0]["o"] < intraday.MIN_PRICE:
                continue
            high = max(day[k]["h"] for k in range(or_bars))
            low = min(day[k]["l"] for k in range(or_bars))
            entry_bar = next((k for k in range(or_bars, ENTRY_UNTIL + 1) if day[k]["c"] > high), None)
            if entry_bar is None:
                continue
            entry = day[entry_bar]["c"]
            stop = {"mid": (high + low) / 2, "low": low}[stop_rule]
            risk = entry - stop
            if risk < 0.0005 * entry:
                continue
            target = entry + target_r * risk
            out = None
            for k in range(entry_bar + 1, LAST + 1):
                if day[k]["l"] <= stop:
                    out = min(stop, day[k]["o"])            # a gap through the stop fills worse
                    break
                if day[k]["h"] >= target:
                    out = target
                    break
            out = out or day[LAST]["c"]
            r = ((out * (1 - COST)) - entry * (1 + COST)) / risk
            previous = days[dates[i - 1]][77]["c"]
            rows.append({"date": date, "symbol": symbol, "bar": entry_bar, "rel_volume": volume / normal, "r": r,
                         "risk_pct": risk / entry * 100, "gap_pct": (day[0]["o"] / previous - 1) * 100,
                         "r_free": (out - entry) / risk})
    return pd.DataFrame(rows)


def summary(t: pd.DataFrame, label: str) -> str:
    if len(t) < 5:
        return f"{label:44} too few trades"
    by_day = t.groupby("date")["r"].mean()
    error = by_day.std() / np.sqrt(len(by_day))
    return (f"{label:44} {len(t):5} trades  won {np.mean(t['r'] > 0):4.0%}  average {t['r'].mean():+.3f}R "
            f"(before costs {t['r_free'].mean():+.3f})  per day {by_day.mean():+.3f} ± {1.96 * error:.3f}")


if __name__ == "__main__":
    bars = intraday.history(intraday.liquid_universe(), max_age_hours=100)
    for stop_rule, target_r in (("mid", 2.0), ("mid", 1.0), ("low", 2.0), ("mid", 99.0), ("low", 99.0)):
        t = trades(bars, stop_rule, target_r)
        name = f"stop {stop_rule}, target {'close' if target_r > 9 else f'{target_r:g}R'}"
        print(summary(t, f"{name}, all breakouts"))
        ranked = t.assign(rank=t.groupby("date")["rel_volume"].rank(ascending=False))
        print(summary(ranked[ranked["rank"] <= 20], f"{name}, top 20 relative volume"))
        print(summary(ranked[(ranked["rank"] <= 20) & (ranked["bar"] <= 12)], f"{name}, top 20, before 10:35"))
    print("days:", t["date"].nunique(), t["date"].min(), t["date"].max())
