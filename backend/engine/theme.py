"""Which companies really sell into data centers: a two-step reading of their earnings releases.

1. The text encoder scores every stock and keeps the SHORTLIST closest to the theme (encoder.py). Fast and
   cheap, but it also lets in a health-care landlord that writes a lot about its data platform.
2. An LLM on Snowflake reads the latest release of each of those and rates what the company sells, 0 to 3.
   Only 2 and 3 count. Ratings are stored, so each release is read once.

A rating is used from the close of the day the release was public. The encoder alone found only 14 of 26 known
AI suppliers in its top 40, and its backtest was weak; the LLM step was added after seeing that. The ratings were
checked on 24 known companies before their own returns were calculated.
"""
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from engine import encoder, filings, llm_client

logger = logging.getLogger(__name__)

MODEL = "mistral-large3"
SHORTLIST = 80
ENOUGH = 2                      # rating from which a company belongs to the group
BATCH, REQUESTS = 24, 5
TEXT_CHARS = 5_000

PROMPT = """Below is the start of a company's quarterly earnings release. How much of this company's business is selling \
products or services that build, equip, power or run data centers and AI computing? That covers chips, memory, \
chip-making and test equipment, servers, storage, networking, optics, electrical and cooling equipment, \
electricity supply and cloud computing.
Judge what the company sells, not how often AI is mentioned. A company that only uses AI in its own work gets 0.
0 = nothing, 1 = a small part, 2 = an important part, 3 = the main business.
Reply with only the number.

"""


def _open() -> sqlite3.Connection:
    db = filings._open()
    db.execute("CREATE TABLE IF NOT EXISTS ratings (accession TEXT PRIMARY KEY, model TEXT, rating INTEGER)")
    return db


def stored_ratings() -> dict[str, int]:
    db = _open()
    rows = dict(db.execute("SELECT accession, rating FROM ratings").fetchall())
    db.close()
    return rows


def shortlist(mask: pd.DataFrame) -> pd.DataFrame:
    exposure = encoder.ai_exposure(mask.index, mask.columns).where(mask)
    return exposure.rank(axis=1, ascending=False) <= SHORTLIST


def latest_release(table: pd.DataFrame, days: pd.DatetimeIndex, columns: pd.Index) -> pd.DataFrame:
    """Row number in `table` of each stock's newest public release, per day. Empty after 200 days without one."""
    day = encoder.usable_from(table["accepted"], days)
    known = (day < len(days)) & table["symbol"].isin(columns).to_numpy()
    grid = np.full((len(days), len(columns)), np.nan)
    grid[day[known], columns.get_indexer(table["symbol"][known])] = np.flatnonzero(known)
    return pd.DataFrame(grid, days, columns).ffill(limit=encoder.MAX_AGE_DAYS * 5 // 7)


def group(mask: pd.DataFrame) -> pd.DataFrame:
    """True where a stock is on the shortlist and its newest release was rated as an AI infrastructure business."""
    table, _ = filings.load()
    if not len(table):
        return mask & False
    # A release the LLM has not read yet (Snowflake was not reachable) counts like the company's last one
    ratings = table["accession"].map(stored_ratings()).astype(float).groupby(table["symbol"]).ffill().to_numpy()
    newest = latest_release(table, mask.index, mask.columns).to_numpy()
    rated = np.where(np.isnan(newest), np.nan, ratings[np.nan_to_num(newest).astype(int)])
    return shortlist(mask) & (rated >= ENOUGH)


def parse_rating(reply: str) -> int:
    first = reply.strip()[:1]
    if first not in ("0", "1", "2", "3"):
        raise ValueError("no rating in reply")
    return int(first)


def rate_missing(mask: pd.DataFrame, days: np.ndarray) -> int:
    """Let the LLM read the newest release of every shortlisted stock on the given days. Returns how many are new."""
    table, _ = filings.load(with_text=True)
    if not len(table):
        return 0
    rows = latest_release(table, mask.index, mask.columns).where(shortlist(mask))[days].to_numpy()
    done = stored_ratings()
    need = [i for i in np.unique(rows[~np.isnan(rows)]).astype(int) if table["accession"].iat[i] not in done]

    def ask(part: list[int]) -> list[tuple]:
        try:
            replies = llm_client.complete_many([PROMPT + table["text"].iat[i][:TEXT_CHARS] for i in part], MODEL, 10)
        except llm_client.LLMError as exc:
            logger.warning("Ratings: %s; tried again with the next plan", exc)
            return []
        out = []
        for i, reply in zip(part, replies):
            try:
                out.append((table["accession"].iat[i], MODEL, parse_rating(reply)))
            except ValueError:
                logger.warning("No rating for %s", table["symbol"].iat[i])
        return out

    db, added = _open(), 0
    with ThreadPoolExecutor(REQUESTS) as pool:
        for found in pool.map(ask, [need[i:i + BATCH] for i in range(0, len(need), BATCH)]):
            db.executemany("INSERT OR REPLACE INTO ratings VALUES (?, ?, ?)", found)
            db.commit()
            added += len(found)
    db.close()
    return added
