"""What the AI Stock Ranker looks at: some 40 numbers per stock, each as its place among all index members that day.

Every number comes from a published study of why some stocks beat others: momentum, reversal, calmness, value,
profitability, growth, share issues, the reaction to earnings, season and industry. The model (boosted decision trees,
trained in research/train_ranker.py) learns how to combine them. Ranks between -0.5 and 0.5 are used instead of
the raw numbers, so that a crash or a misprint cannot dominate; an unknown number counts as average.
"""
from typing import Optional

import numpy as np
import pandas as pd

from engine import encoder, fundamentals, universe
from engine.market_data import Panel

NAMES = {
    "return_1w": "Return, 1 week", "return_1m": "Return, 1 month", "return_3m": "Return, 3 months",
    "return_6m": "Return, 6 months before the last", "return_12m": "Return, 12 months before the last",
    "return_3y": "Return, 3 years before the last", "near_high": "Close to its 1-year high", "above_200d": "Above its 200-day average",
    "vol_3m": "Ups and downs, 3 months", "vol_1y": "Ups and downs, 1 year", "own_vol": "Ups and downs of its own",
    "largest_day": "Largest daily jump in a month", "beta": "Moves with the market", "traded": "Traded amount",
    "volume_change": "Traded more than usual", "season": "Usual return in the coming month", "news_jump": "Jump on its last earnings report",
    "news_age": "Days since its last earnings report", "industry_1m": "Industry, 1 month", "industry_6m": "Industry, 6 months",
    "in_industry_6m": "Better than its industry", "size": "Company size", "earnings_yield": "Profit for the price", "sales_yield": "Sales for the price",
    "book_yield": "Book value for the price", "cash_yield": "Free cash flow for the price", "profitability": "Gross profit on assets",
    "return_on_equity": "Profit on equity", "margin": "Profit margin", "margin_change": "Margin improvement", "sales_growth": "Sales growth",
    "profit_growth": "Profit growth", "asset_growth": "Asset growth", "share_growth": "New shares issued", "accruals": "Profit not backed by cash",
    "debt_ratio": "Debt", "text_change": "New wording in its report", "ai_score": "Report is about AI infrastructure",
}
ACCOUNTS = ("size", "earnings_yield", "sales_yield", "book_yield", "cash_yield", "profitability", "return_on_equity", "margin", "margin_change",
            "sales_growth", "profit_growth", "asset_growth", "share_growth", "accruals", "debt_ratio")
TEXTS = ("text_change", "ai_score")
PRICES = tuple(n for n in NAMES if n not in ACCOUNTS and n not in TEXTS)
MONTH, YEAR = 21, 252


def members(panel: Panel) -> pd.DataFrame:
    """Index members of that day with at least a year of prices."""
    close = panel["close"]
    return universe.member_mask(close.index, close.columns) & close.notna() & (close.notna().cumsum() >= YEAR)


def _group_mean(frame: pd.DataFrame, groups: pd.Series) -> pd.DataFrame:
    """Each stock's industry average; empty for industries with fewer than three stocks."""
    code = groups.reindex(frame.columns).fillna("").str[:2]
    out = pd.DataFrame(np.nan, frame.index, frame.columns)
    for name, columns in code[code != ""].groupby(code).groups.items():
        if len(columns) >= 3:
            part = frame[columns]
            mean = part.mean(axis=1).where(part.notna().sum(axis=1) >= 3)
            out[columns] = np.repeat(mean.to_numpy()[:, None], len(columns), axis=1)
    return out


def price_features(panel: Panel, mask: pd.DataFrame):
    close, value = panel["close"], panel["value"]
    daily = close.pct_change(fill_method=None)
    market = daily.where(mask).mean(axis=1)
    yield "return_1w", close / close.shift(5) - 1
    month = close / close.shift(MONTH) - 1
    yield "return_1m", month
    yield "return_3m", close / close.shift(3 * MONTH) - 1
    half = close.shift(MONTH) / close.shift(6 * MONTH) - 1
    yield "return_6m", half
    yield "return_12m", close.shift(MONTH) / close.shift(YEAR) - 1
    yield "return_3y", close.shift(YEAR) / close.shift(3 * YEAR) - 1
    yield "near_high", close / close.rolling(YEAR, min_periods=200).max()
    yield "above_200d", close / close.rolling(200, min_periods=150).mean()
    yield "vol_3m", daily.rolling(3 * MONTH, min_periods=40).std()
    year = daily.rolling(YEAR, min_periods=200)
    spread = year.std()
    yield "vol_1y", spread
    market_spread = market.rolling(YEAR, min_periods=200).std()
    together = daily.mul(market, axis=0).rolling(YEAR, min_periods=200).mean() - year.mean().mul(market.rolling(YEAR, min_periods=200).mean(), axis=0)
    beta = together.div(market_spread ** 2, axis=0)
    yield "beta", beta
    yield "own_vol", np.sqrt((spread ** 2 - (beta ** 2).mul(market_spread ** 2, axis=0)).clip(lower=0))
    yield "largest_day", daily.rolling(MONTH, min_periods=15).max()
    yield "traded", value.rolling(60, min_periods=40).median()
    yield "volume_change", value.rolling(20, min_periods=15).mean() / value.rolling(YEAR, min_periods=200).mean()
    yield "season", sum((close.shift(YEAR * k - MONTH) / close.shift(YEAR * k) - 1).fillna(0.0) for k in range(1, 6))
    industry = fundamentals.industries()
    six = _group_mean(half.where(mask), industry)
    yield "industry_1m", _group_mean(month.where(mask), industry)
    yield "industry_6m", six
    yield "in_industry_6m", half - six
    yield from news_features(daily.sub(market, axis=0))


def news_features(own: pd.DataFrame):
    """The stock's move against the market on the day its last earnings were out and the day after."""
    days, columns = own.index, own.columns
    table = fundamentals.announcements()
    table = table[table["symbol"].isin(columns)]
    position = encoder.usable_from(table["accepted"], days)
    jump = own.fillna(0.0) + own.shift(1).fillna(0.0)          # known one day after the news
    grid, age = np.full(own.shape, np.nan), np.full(own.shape, np.nan)
    ok = position + 1 < len(days)
    rows, cols = position[ok] + 1, columns.get_indexer(table["symbol"][ok])
    grid[rows, cols], age[rows, cols] = jump.to_numpy()[rows, cols], rows
    seen = pd.DataFrame(age, days, columns).ffill(limit=3 * MONTH + 10)
    yield "news_jump", pd.DataFrame(grid, days, columns).ffill(limit=3 * MONTH + 10)
    yield "news_age", -seen.sub(np.arange(len(days)), axis=0)


def account_features(panel: Panel):
    close = panel["close"]
    a = fundamentals.by_day(close.index, close.columns)
    size = fundamentals.market_value(panel, a["shares"])
    size = size.where(size > 1e8)
    ago = {k: a[k].shift(YEAR) for k in ("revenue", "net_income", "assets", "shares")}
    gross = a["gross_profit"].fillna(a["revenue"] - a["cost_of_sales"])
    equity, assets, sales = a["equity"].where(a["equity"] > 0), a["assets"].where(a["assets"] > 0), a["revenue"].where(a["revenue"] > 0)
    yield "size", size
    yield "earnings_yield", a["net_income"] / size
    yield "sales_yield", sales / size
    yield "book_yield", a["equity"] / size
    yield "cash_yield", (a["operating_cash"] - a["capex"].fillna(0.0)) / size
    yield "profitability", gross / assets
    yield "return_on_equity", a["net_income"] / equity
    margin = a["net_income"] / sales
    yield "margin", margin
    yield "margin_change", margin - margin.shift(YEAR)
    yield "sales_growth", sales / ago["revenue"].where(ago["revenue"] > 0) - 1
    yield "profit_growth", (a["net_income"] - ago["net_income"]) / size
    yield "asset_growth", assets / ago["assets"].where(ago["assets"] > 0) - 1
    yield "share_growth", a["shares"] / ago["shares"].where(ago["shares"] > 0) - 1
    yield "accruals", (a["net_income"] - a["operating_cash"]) / assets
    yield "debt_ratio", a["debt"] / assets


def text_features(panel: Panel):
    from engine import filings
    close = panel["close"]
    yield "ai_score", encoder.ai_exposure(close.index, close.columns)
    table, vectors = filings.load()
    grid = np.full(close.shape, np.nan)
    known = table["symbol"].isin(close.columns).to_numpy()
    position = encoder.usable_from(table["accepted"], close.index)
    for symbol, rows in table[known].groupby("symbol").groups.items():
        rows = np.array(sorted(rows))
        for before, now in zip(rows[:-4], rows[4:]):           # against the same quarter a year earlier
            if position[now] < len(close):
                grid[position[now], close.columns.get_loc(symbol)] = 1 - float(vectors[now] @ vectors[before])
    yield "text_change", pd.DataFrame(grid, close.index, close.columns).ffill(limit=90)


def features(panel: Panel, rows: np.ndarray, mask: Optional[pd.DataFrame] = None, texts: bool = False) -> pd.DataFrame:
    """[day x stock] rows by feature, for the days at positions `rows`: ranks among the members of that day."""
    mask = members(panel) if mask is None else mask
    small = mask.iloc[rows]
    stacked = small.stack()
    index = stacked.index[stacked.to_numpy()]
    chosen = small.to_numpy()
    out = {}
    parts = [price_features(panel, mask), account_features(panel), *([text_features(panel)] if texts else [])]
    for part in parts:
        for name, frame in part:
            ranks = frame.iloc[rows].replace([np.inf, -np.inf], np.nan).where(small).rank(axis=1, pct=True) - 0.5
            out[name] = ranks.fillna(0.0).to_numpy()[chosen].astype(np.float32)
    return pd.DataFrame(out, index=index)[[n for n in NAMES if n in out]]


def next_returns(panel: Panel, rows: np.ndarray) -> pd.DataFrame:
    """Return from the opening after each day to the opening after the next one in `rows`. A stock that ends in between
    counts at its last price."""
    opening = panel["open"].bfill(limit=5).fillna(panel["close"])
    last = panel["close"].ffill()
    start = np.minimum(rows + 1, len(opening) - 1)
    first = opening.iloc[start[:-1]].to_numpy()
    then = np.where(np.isnan(opening.iloc[start[1:]].to_numpy()), last.iloc[start[1:]].to_numpy(), opening.iloc[start[1:]].to_numpy())
    return pd.DataFrame(then / first - 1, panel["close"].index[rows[:-1]], panel["close"].columns)
