"""Earnings press releases from SEC EDGAR, turned into numbers by Snowflake's text encoder.

Companies attach the press release to an 8-K filing with item 2.02. Each one is stored with the moment
the SEC accepted it, so a backtest only ever sees releases that were public at that time.
"""
import html
import logging
import re
import sqlite3
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Iterable, Optional

import httpx
import numpy as np
import pandas as pd

from engine import llm_client, web
from engine.config import BACKEND_DIR, DATA_DIR

logger = logging.getLogger(__name__)

STORE = DATA_DIR / "filings.db"
REQUESTS_PER_SECOND = 8            # the SEC allows 10
MAX_BYTES = 3_000_000              # the press release comes early in a filing; images follow
TEXT_CHARS = 7_000                 # headline, highlights and outlook: what the encoder reads
BATCH = 48
ENCODER_REQUESTS = 4               # side by side; Snowflake answers up to 8 requests at once
# Companies that moved to a new holding company, which has no past at the SEC: the numbers before it, newest first
FORMER_NUMBERS = {"XOM": (34088,), "GOOGL": (1288776,), "GOOG": (1288776,), "DIS": (1001039,), "MDT": (64670,), "CI": (701221,),
                  "BLK": (1364742,), "APA": (6769,), "ICE": (1174746,), "AVGO": (1649338, 1441634), "BG": (1144519,), "ETN": (31277,),
                  "EVRG": (54507,), "FERG": (1832433,), "FTI": (1135152,), "LIN": (884905,), "DD": (29915,), "NAVI": (1593538,),
                  "PRGO": (820096,), "SKYD": (813828,), "BKR": (808362,), "VTRS": (1623613, 69499), "XRX": (108772,), "AA": (4281,),
                  "CCEP": (1491675,), "DINO": (48039,)}

_client = httpx.Client(headers={"User-Agent": "stock-research-app/1.0", "Accept-Encoding": "gzip"}, timeout=30,
                       limits=httpx.Limits(max_connections=8), follow_redirects=True, verify=web.trusted())
_next_slot = 0.0
_slot_lock = threading.Lock()


def _wait_turn() -> None:
    global _next_slot
    with _slot_lock:
        now = time.monotonic()
        wait = max(0.0, _next_slot - now)
        _next_slot = max(now, _next_slot) + 1 / REQUESTS_PER_SECOND
    time.sleep(wait)


def _json(url: str) -> dict:
    _wait_turn()
    response = _client.get(url)
    response.raise_for_status()
    return response.json()


def company_numbers() -> dict[str, int]:
    """Ticker -> the SEC's company number."""
    current = pd.read_csv(BACKEND_DIR / "engine" / "models" / "sp500_current.csv")
    numbers = {row["Symbol"]: int(row["CIK"]) for _, row in current.iterrows()}
    try:
        for row in _json("https://www.sec.gov/files/company_tickers.json").values():
            numbers.setdefault(row["ticker"].replace("-", "."), int(row["cik_str"]))
    except (httpx.HTTPError, ValueError) as exc:               # today's index members are all in the first list
        logger.warning("SEC list of companies not reachable (%s)", type(exc).__name__)
    return numbers


def earnings_filings(cik: int, since: str) -> list[tuple[str, str]]:
    """[(accession number, time the SEC accepted it)] of 8-K filings with quarterly results."""
    body = _json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
    tables = [body["filings"]["recent"]]
    tables += [_json(f"https://data.sec.gov/submissions/{f['name']}") for f in body["filings"].get("files", [])
               if f["filingTo"] >= since]
    return [(accession, accepted) for t in tables
            for accession, accepted, form, items in zip(t["accessionNumber"], t["acceptanceDateTime"], t["form"], t["items"])
            if form == "8-K" and "2.02" in items and accepted[:10] >= since]


def press_release(cik: int, accession: str) -> str:
    """Plain text of exhibit 99.1, or of the filing itself if there is none."""
    _wait_turn()
    raw = ""
    with _client.stream("GET", f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}.txt") as response:
        response.raise_for_status()
        for part in response.iter_text(65_536):
            raw += part
            found = re.search(r"<TYPE>EX-99", raw)
            if len(raw) > MAX_BYTES or (found and "</TEXT>" in raw[found.end():]):
                break
    found = re.search(r"<TYPE>EX-99", raw)
    body = raw[found.end():] if found else raw[raw.find("<TEXT>"):]
    body = body.split("</TEXT>")[0]
    body = re.sub(r"(?is)<(script|style|ix:header).*?</\1>", " ", body)
    body = html.unescape(re.sub(r"<[^>]+>", " ", body))
    return re.sub(r"\s+", " ", body).strip()[:TEXT_CHARS]


# ── Store ────────────────────────────────────────────────────────────────────
def _open() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(STORE, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS filings (accession TEXT PRIMARY KEY, symbol TEXT, accepted TEXT, "
               "text TEXT, vector BLOB)")
    return db


def collect(symbols: Iterable[str], since: str) -> int:
    """Download and encode every release not stored yet. Safe to stop and run again. Returns how many are new."""
    db, numbers, added = _open(), company_numbers(), 0
    known = {row[0] for row in db.execute("SELECT accession FROM filings")}

    def listing(symbol: str) -> list[tuple[int, str, str, str]]:
        try:
            return [(cik, symbol, a, t) for cik in (numbers[symbol], *FORMER_NUMBERS.get(symbol, ()))
                    for a, t in earnings_filings(cik, since) if a not in known] if symbol in numbers else []
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.warning("SEC list for %s failed (%s)", symbol, type(exc).__name__)
            return []

    def download(job: tuple[int, str, str, str]) -> Optional[tuple[str, str, str, str]]:
        cik, *release = job
        try:
            text = press_release(cik, release[1])
            return (*release, text) if len(text) > 300 else None
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("SEC filing %s failed (%s)", release[1], type(exc).__name__)
            return None

    def encode(rows: list[tuple[str, str, str, str]]) -> list[tuple]:
        vectors = llm_client.embed([r[3] for r in rows])
        return [(a, s, t, text, v.tobytes()) for (s, a, t, text), v in zip(rows, vectors)]

    with ThreadPoolExecutor(8) as pool, ThreadPoolExecutor(ENCODER_REQUESTS) as encoders:
        jobs = [job for part in pool.map(listing, symbols) for job in part]
        if jobs:
            logger.info("%d new earnings releases to read", len(jobs))
        waiting: list[Future] = []

        def store(future: Future) -> int:
            try:
                rows = future.result()
            except llm_client.LLMError as exc:
                logger.warning("Encoder: %s; these releases will be tried again", exc)
                return 0
            db.executemany("INSERT OR IGNORE INTO filings VALUES (?, ?, ?, ?, ?)", rows)
            db.commit()
            return len(rows)

        for i in range(0, len(jobs), BATCH):
            rows = [r for r in pool.map(download, jobs[i:i + BATCH]) if r]
            if rows:
                waiting.append(encoders.submit(encode, rows))
            if len(waiting) > ENCODER_REQUESTS:
                added += store(waiting.pop(0))
                logger.info("%d of %d releases encoded", added, len(jobs))
        added += sum(store(f) for f in waiting)
    db.close()
    return added


def with_twins(table: pd.DataFrame) -> pd.DataFrame:
    """A report belongs to every share class of its company: Alphabet's is stored once, but counts for GOOGL and GOOG."""
    current = pd.read_csv(BACKEND_DIR / "engine" / "models" / "sp500_current.csv")
    classes = [list(g) for _, g in current.groupby("CIK")["Symbol"] if len(g) > 1]
    more = [table[table["symbol"] == a].assign(symbol=b) for group in classes for a in group for b in group if a != b]
    return pd.concat([table, *more]).drop_duplicates(["accession", "symbol"]).sort_values("accepted", kind="stable").reset_index(drop=True)


def load(with_text: bool = False) -> tuple[pd.DataFrame, np.ndarray]:
    """(table with symbol and accepted time in New York, vectors), oldest first."""
    if not STORE.exists():
        return pd.DataFrame(columns=["symbol", "accepted"]), np.zeros((0, 1024), np.float32)
    db = _open()
    columns = "accession, symbol, accepted, vector" + (", text" if with_text else "")
    rows = db.execute(f"SELECT {columns} FROM filings ORDER BY accepted").fetchall()
    db.close()
    table = pd.DataFrame([(r[0], r[1], r[2], *r[4:]) for r in rows],
                         columns=["accession", "symbol", "accepted", *(["text"] if with_text else [])])
    table["accepted"] = pd.to_datetime(table["accepted"], utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None)
    vectors = np.array([np.frombuffer(r[3], np.float32) for r in rows]) if rows else np.zeros((0, 1024), np.float32)
    return table, vectors
