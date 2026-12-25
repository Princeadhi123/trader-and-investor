"""LLM Analyst: two open-weight LLMs on Snowflake read a file on every large US company and score it, -5 to +5.

The most talked-about AI method of 2025 and 2026. A study that let a frontier LLM score every Russell 1000 stock each
day found a strong gain for the 20 best (arXiv 2601.11958, April 2025 to January 2026). Another one shows how such
results can be memory instead of skill: the edge was gone after the models' training ended (arXiv 2611.22177).

So the test is built to be fair. The models only see what was public that evening: the newest earnings release, the
accounts, and the price against the average stock. They are only tested on months after their training ended. The
20 stocks with the best average score are held for a month; one that stays among the best 40 is kept, to save costs.
Live, the newest headlines are added, which no free archive has for the past.
"""
import json
import logging
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Optional

import numpy as np
import pandas as pd

from engine import encoder, filings, fundamentals, llm_client, market_data
from engine.config import BACKEND_DIR, DATA_DIR
from engine.market_data import Panel
from .base import Strategy, month_ends
from .stock_momentum import hold_best

logger = logging.getLogger(__name__)

HISTORY_FILE = BACKEND_DIR / "engine" / "models" / "analyst_scores.csv"     # shipped, for backtests
STORE = DATA_DIR / "analyst.db"                                            # written by the running engine
MODELS = ("mistral-large3", "qwen3-next-80b-a3b")
KNOWS_UNTIL = pd.Timestamp("2026-01-01")                                   # both came out in 2025
MAX_TOKENS, BATCH, REQUESTS, TEXT_CHARS = 120, 24, 5, 3_200
LIMIT = 5
ENOUGH = 0.9                                                               # share of the companies each model has to have scored
ROUNDS = 3                                                                 # so often what a model left out is asked again at once
LATEST = 5                                                                 # trading days after a month's end; later, that month is over

PROMPT = """You are an equity analyst. Below is the file on one large US company as it was known this evening. \
Judge how its share will do over the next month compared with the average large US share.

{card}

Think about what the market may not have fully priced in yet: the quality of the results and the outlook, the reaction to them, \
the price paid for the business, and the trend. Most shares deserve a score near 0.
Reply with only this JSON: {{"score": <whole number from -5 (much worse) to 5 (much better)>, "reason": "<at most 15 words>"}}"""


# ── The file on one company ──────────────────────────────────────────────────
def _percent(value: Optional[float]) -> str:
    return "unknown" if value is None or not np.isfinite(value) else f"{value * 100:+.0f}%"


class Files:
    """Builds the text the models read, for any stock and day, from what was public at that day's close."""

    def __init__(self, panel: Panel):
        self.close = close = panel["close"]
        self.days = close.index
        self.average = close.pct_change(fill_method=None).where(panel["mask"]).mean(axis=1).fillna(0.0)
        self.growth = (1 + self.average).cumprod()
        a = fundamentals.by_day(close.index, close.columns)
        size = fundamentals.market_value(panel, a["shares"])
        year = lambda name: a[name] / a[name].shift(252).where(a[name].shift(252) > 0) - 1
        self.accounts = {"size": size, "profit": a["net_income"], "sales": a["revenue"], "sales_growth": year("revenue"),
                         "margin": a["net_income"] / a["revenue"].where(a["revenue"] > 0),
                         "margin_before": (a["net_income"] / a["revenue"].where(a["revenue"] > 0)).shift(252),
                         "cash": (a["operating_cash"] - a["capex"].fillna(0.0)) / size, "debt": a["debt"] / a["assets"], "shares": year("shares")}
        self.table = filings.with_twins(filings.load(with_text=True)[0])
        self.newest = encoder_rows(self.table, close)
        self.published = encoder.usable_from(self.table["accepted"], self.days)

    def _move(self, symbol: str, t: int, days: int) -> tuple[float, float]:
        price = self.close[symbol].to_numpy()
        if t < days or not np.isfinite(price[t - days]):
            return np.nan, np.nan
        own = price[t] / price[t - days] - 1
        return own, own - (self.growth.iat[t] / self.growth.iat[t - days] - 1)

    def card(self, symbol: str, day: pd.Timestamp, headlines: Iterable[str] = ()) -> Optional[str]:
        t, j = self.days.get_loc(day), self.close.columns.get_loc(symbol)
        row = self.newest[t, j]
        if np.isnan(row):
            return None
        row = int(row)
        value = {k: float(v.iat[t, j]) for k, v in self.accounts.items()}
        price = self.close[symbol].to_numpy()[: t + 1]
        moves = [f"{label} {_percent(own)} ({_percent(gap)} against the average)" for label, days in
                 (("1 week", 5), ("1 month", 21), ("3 months", 63), ("12 months", 252)) for own, gap in [self._move(symbol, t, days)]]
        news = self.published[row]
        reaction = price[min(news, t)] / price[news - 1] - 1 - self.average.iat[min(news, t)] if 0 < news <= t else np.nan
        earnings = "unknown" if np.isnan(value["size"] / (value["profit"] or 1)) else f"{value['size'] / value['profit']:.0f}" if value["profit"] > 0 else "none, it makes a loss"
        text = self.table["text"].iat[row][:TEXT_CHARS]
        lines = [f"Company: {symbol}. Date: {day:%d %B %Y}.",
                 f"Share price: {'; '.join(moves)}. It is {_percent(price[-1] / np.nanmax(price[-252:]) - 1)} from its highest price in a year. "
                  f"Yearly ups and downs: {np.nanstd(np.diff(np.log(price[-64:]))) * np.sqrt(252):.0%}.",
                  f"Accounts, last twelve months: sales growth {_percent(value['sales_growth'])}, profit margin {_percent(value['margin'])} "
                  f"(a year before {_percent(value['margin_before'])}), price divided by profit {earnings}, "
                  f"free cash flow {_percent(value['cash'])} of the company's price, debt {_percent(value['debt'])} of its assets, "
                  f"number of shares {_percent(value['shares'])} in a year.",
                  f"Its newest earnings report came out {t - news} trading days ago. On that day the share moved {_percent(reaction)} against the average. "
                  f"The report begins:\n\"\"\"{text}\"\"\""]
        headlines = [h for h in headlines if h]
        if headlines:
            lines.append("Newest headlines:\n" + "\n".join(f"- {h[:160]}" for h in headlines))
        return "\n".join(lines)


def encoder_rows(table: pd.DataFrame, close: pd.DataFrame) -> np.ndarray:
    """Row number of each stock's newest public release per day; empty after 200 days without one."""
    day = encoder.usable_from(table["accepted"], close.index)
    known = (day < len(close)) & table["symbol"].isin(close.columns).to_numpy()
    grid = np.full(close.shape, np.nan)
    grid[day[known], close.columns.get_indexer(table["symbol"][known])] = np.flatnonzero(known)
    return pd.DataFrame(grid).ffill(limit=encoder.MAX_AGE_DAYS * 5 // 7).to_numpy()


def parse_reply(reply: str) -> tuple[int, str]:
    match = re.search(r"\{.*\}", reply, re.S)
    data = json.loads(match.group(0)) if match else {}
    score = int(round(float(data["score"])))
    if not -LIMIT <= score <= LIMIT:
        raise ValueError("score out of range")
    return score, str(data.get("reason", ""))[:200]


def ask(cards: dict, model: str, prompt: str = PROMPT) -> dict:
    """{key: card} -> {key: (score, reason)}. A batch that fails is left out and asked again next time."""
    keys = list(cards)

    def batch(part: list) -> dict:
        try:
            replies = llm_client.complete_many([prompt.format(card=cards[k]) for k in part], model, MAX_TOKENS)
        except llm_client.LLMError as exc:
            logger.warning("Analyst %s: %s", model, exc)
            return {}
        out = {}
        for key, reply in zip(part, replies):
            try:
                out[key] = parse_reply(reply)
            except (ValueError, KeyError, TypeError):
                logger.warning("Analyst %s gave no score for %s", model, key)
        return out
    with ThreadPoolExecutor(REQUESTS) as pool:
        return {k: v for found in pool.map(batch, [keys[i:i + BATCH] for i in range(0, len(keys), BATCH)]) for k, v in found.items()}


# ── Stored scores ────────────────────────────────────────────────────────────
def _open() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(STORE, timeout=60)
    db.execute("CREATE TABLE IF NOT EXISTS scores (day TEXT, symbol TEXT, model TEXT, score INTEGER, reason TEXT, PRIMARY KEY (day, symbol, model))")
    return db


def stored() -> pd.DataFrame:
    """day, symbol, model, score, reason: the replay shipped with the program and what the engine asked since."""
    parts = []
    if HISTORY_FILE.exists():
        parts.append(pd.read_csv(HISTORY_FILE, keep_default_na=False, parse_dates=["day"]))
    if STORE.exists():
        db = _open()
        parts.append(pd.read_sql("SELECT * FROM scores", db, parse_dates=["day"]))
        db.close()
    if not parts:
        return pd.DataFrame(columns=["day", "symbol", "model", "score", "reason"])
    return pd.concat(parts).drop_duplicates(["day", "symbol", "model"], keep="last")


class LLMAnalystStrategy(Strategy):
    key = "llm_analyst"
    name = "LLM Analyst"
    summary = "Two LLMs on Snowflake read the newest report, accounts and price trend of 150 large US companies. The 20 best scores are held for a month."
    decides = "Once a month"
    universe = "stocks"
    uses_ai = True

    def scores(self, panel: Panel) -> pd.DataFrame:
        """Average score per stock on each day it was asked for; empty on the other days."""
        close = panel["close"]
        table = stored()
        table = table[table["model"].isin(MODELS) & table["symbol"].isin(close.columns) & table["day"].isin(close.index)]
        if not len(table):
            return pd.DataFrame(np.nan, close.index[:0], close.columns)
        both = table.groupby(["day", "symbol"])["score"].agg(["mean", "count"])
        return both["mean"].where(both["count"] == len(MODELS)).unstack().reindex(columns=close.columns)

    def order(self, panel: Panel) -> pd.DataFrame:
        """The scores as they are compared. Whole numbers often tie; the stronger price trend decides between equals."""
        scores = self.scores(panel)
        momentum = panel["close"].pct_change(252, fill_method=None).reindex(scores.index).rank(axis=1, pct=True)
        return scores.where(panel["mask"].reindex(scores.index)) + momentum.fillna(0.5) * 0.01

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        order = self.order(panel)                                  # what a model did not answer about is no reason to sell it
        return hold_best(order, panel["close"], unscored=panel["mask"].loc[order.index])

    def prepare_live(self, panel: Panel) -> None:
        """Ask once per month, on the evening of its last trading day (or later, if that was missed). What a model did not
        answer is asked again with the next plan; what is known already is not."""
        if not llm_client.is_configured():
            return
        days, table = panel["close"].index, stored()
        due = days[month_ends(days, self.universe)][-1]
        begun = table.loc[(table["day"] >= due) & table["day"].isin(days), "day"]
        day = begun.max() if len(begun) else due if len(days[days > due]) <= LATEST else days[-1]
        members, known = panel["mask"].columns[panel["mask"].loc[day]], table[table["day"] == day]
        missing = {m: members.difference(known.loc[known["model"] == m, "symbol"]) for m in MODELS}
        if all(len(m) <= (1 - ENOUGH) * len(members) for m in missing.values()) or len(begun) and len(days[days > day]) > LATEST:
            return
        if not len(begun):
            filings.collect(members, str((day - pd.DateOffset(months=14)).date()))
            fundamentals.collect(members)
        self.score_day(panel, day, missing)

    def score_day(self, panel: Panel, day: pd.Timestamp, missing: dict[str, pd.Index]) -> int:
        """Ask each model about the companies it has not scored yet, with the newest headlines of that evening added."""
        reader, added = Files(panel), 0
        cards = {s: reader.card(s, day, headlines=latest_headlines(s, day)) for s in sorted(set().union(*missing.values()))}
        db = _open()
        for model in MODELS:
            wanted = {s: cards[s] for s in missing[model] if cards[s]}
            for _ in range(ROUNDS):
                found = ask(wanted, model) if wanted else {}
                db.executemany("INSERT OR REPLACE INTO scores VALUES (?, ?, ?, ?, ?)",
                               [(str(day.date()), s, model, score, reason) for s, (score, reason) in found.items()])
                db.commit()
                added, wanted = added + len(found), {s: c for s, c in wanted.items() if s not in found}
                if not found:                                      # Snowflake is not there: the next plan asks again
                    break
        db.close()
        return added

    def flattered_before(self) -> Optional[pd.Timestamp]:
        return KNOWS_UNTIL

    def begins(self) -> Optional[pd.Timestamp]:
        table = stored()
        return table["day"].min() if len(table) else None

    def signals(self, panel: Panel) -> pd.DataFrame:
        order = self.order(panel)
        if not len(order):
            return pd.DataFrame()
        best, table = order.iloc[-1].dropna().sort_values(ascending=False), stored()
        reasons = table[(table["day"] == order.index[-1]) & (table["model"] == MODELS[0])].set_index("symbol")["reason"]
        return pd.DataFrame({"rank": np.arange(1, len(best) + 1), "llm_score": self.scores(panel).iloc[-1].reindex(best.index),
                             "reason": reasons.reindex(best.index)})


def latest_headlines(symbol: str, day: pd.Timestamp, count: int = 5) -> list[str]:
    """The newest headlines of the evening of `day`. Later ones are left out: the score is stored under that day."""
    from engine import briefing
    evening = (day + pd.Timedelta(days=1)).tz_localize("America/New_York")
    try:
        news = briefing.headlines(100, (market_data.yahoo_symbol(symbol),), hours=24 * 14)
        return [h["title"] for h in news if pd.Timestamp(h["time"]) < evening][:count]
    except Exception as exc:                                    # news is a bonus, never a reason to stop
        logger.info("No headlines for %s (%s)", symbol, type(exc).__name__)
        return []
