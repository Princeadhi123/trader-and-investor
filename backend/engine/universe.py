"""Which stocks were tradeable when: S&P 500 members at the time, most traded first.

Membership comes from https://github.com/fja05680/sp500 (MIT). Stocks that were bought up or went
bankrupt often have no free price history; `coverage` says how many are missing.

Yahoo keeps a renamed company's whole past under its new ticker, and gives old tickers to other companies. RENAMED_FILE
says for such times where the prices are now (Facebook's under META) or that there are none (Washington Mutual was WM once).
"""
from typing import Optional

import pandas as pd

from engine.config import BACKEND_DIR
from engine.market_data import Panel, stock_panel

START = "2016-01-01"
TOP = 150
MEMBERS_FILE = BACKEND_DIR / "engine" / "models" / "sp500_intervals.csv"
RENAMED_FILE = BACKEND_DIR / "engine" / "models" / "sp500_renamed.csv"
STALE = pd.Timedelta(days=110)          # the index changes at least every quarter


def newest() -> pd.Timestamp:
    """Day of the last change in our list of members."""
    table = pd.read_csv(MEMBERS_FILE, parse_dates=["start_date", "end_date"])
    return max(table["start_date"].max(), table["end_date"].max())


def outdated(today: Optional[pd.Timestamp] = None) -> bool:
    """Whether the list is too old to be true. research/update_members.py renews it."""
    return (today or pd.Timestamp.now()) - newest() > STALE


def intervals() -> pd.DataFrame:
    """ticker, start_date, end_date and `prices`: the ticker that has this company's prices today, empty if none has."""
    table = pd.read_csv(MEMBERS_FILE, parse_dates=["start_date", "end_date"]).fillna({"end_date": pd.Timestamp("2100-01-01")})
    renamed = pd.read_csv(RENAMED_FILE, parse_dates=["since", "until"]).sort_values("since")
    changes, rows = {t: list(g.itertuples()) for t, g in renamed.groupby("ticker")}, []
    for row in table.itertuples():
        begin = row.start_date
        for change in changes.get(row.ticker, []):
            if change.since >= row.end_date or change.until <= begin:
                continue
            if change.since > begin:
                rows.append((row.ticker, begin, change.since, row.ticker))
            rows.append((row.ticker, max(begin, change.since), min(change.until, row.end_date), change.prices_under))
            begin = change.until
        if begin < row.end_date:
            rows.append((row.ticker, begin, row.end_date, row.ticker))
    return pd.DataFrame(rows, columns=["ticker", "start_date", "end_date", "prices"])


def members_since(start: str = START) -> list[str]:
    table = intervals()
    return sorted(set(table.loc[table["end_date"] >= start, "prices"].dropna()))


def member_mask(index: pd.DatetimeIndex, columns: pd.Index) -> pd.DataFrame:
    mask = pd.DataFrame(False, index=index, columns=columns)
    for row in intervals().itertuples():
        if row.prices in mask:
            mask.loc[(index >= row.start_date) & (index < row.end_date), row.prices] = True
    return mask


def traded_mask(panel: Panel, top: int = TOP) -> pd.DataFrame:
    """The `top` most traded members, picked at each month end from data up to that day."""
    close = panel["close"]
    value = panel["value"].rolling(60, min_periods=40).median()
    eligible = member_mask(close.index, close.columns) & close.notna() & (close.notna().cumsum() >= 252)
    picked = value.where(eligible).rank(axis=1, ascending=False) <= top
    month_end = close.index.to_series().groupby(close.index.to_period("M")).transform("max") == close.index
    picked = picked[month_end].astype(float).reindex(close.index).ffill().fillna(0.0) > 0
    return picked & close.notna()


def load(start: str = START, max_age_hours: float = 24.0) -> Panel:
    return stock_panel(members_since(start), start, max_age_hours)


def coverage(panel: Panel) -> pd.Series:
    """Share of the index's members with prices, per year."""
    table, close, out = intervals(), panel["close"], {}
    for year in sorted(set(close.index.year)):
        day = close.index[close.index.year == year][-1]
        members = table.loc[(table["start_date"] <= day) & (table["end_date"] > day), "prices"]
        out[year] = sum(s in close and pd.notna(close.at[day, s]) for s in members) / len(members)
    return pd.Series(out)
