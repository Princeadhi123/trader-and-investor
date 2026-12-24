"""Company accounts from the SEC's XBRL data, exactly as they were known at the time.

Every number is stored with the day its report was filed. A backtest therefore never sees a figure before
it was public, and later corrections do not reach back into the past. Flows (sales, profit, cash) are sums over the
last twelve months; share counts are adjusted for stock splits, like the prices.

Companies choose the names of their lines themselves. The order below was checked against gross profit plus cost of sales,
which has to give the revenue: many have a line for sales to customers and one for the total with rents, interest or premiums.
"""
import logging
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Optional

import httpx
import numpy as np
import pandas as pd

from engine import filings, market_data
from engine.config import DATA_DIR

logger = logging.getLogger(__name__)

STORE = DATA_DIR / "fundamentals.db"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
CONTRACTS, RENTS = "RevenueFromContractWithCustomerExcludingAssessedTax", "OperatingLeaseLeaseIncome"
# Companies use different names for the same thing; the first one with a value wins. Two names in brackets are added up
FLOWS = {
    "revenue": ("Revenues", "RevenuesNetOfInterestExpense", ("InterestIncomeExpenseNet", "NoninterestIncome"),
                "RegulatedAndUnregulatedOperatingRevenue", "SalesRevenueNet", (CONTRACTS, RENTS), CONTRACTS,
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet", "RealEstateRevenueNet", RENTS,
                "InterestAndDividendIncomeOperating"),
    "gross_profit": ("GrossProfit",),
    "cost_of_sales": ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"),
    "net_income": ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"),
    "operating_income": ("OperatingIncomeLoss",),
    "operating_cash": ("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
}
LEVELS = {
    "equity": ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
    "assets": ("Assets",),
    "debt": ("LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"),
}
SHARES = (("dei", "EntityCommonStockSharesOutstanding"), ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
          ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic"), ("us-gaap", "CommonStockSharesOutstanding"))
COLUMNS = (*FLOWS, *LEVELS, "shares")
FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A", "10-KT", "20-F", "40-F"}
MAX_AGE_DAYS = 400              # older accounts say nothing about today
REFRESH = pd.Timedelta(days=45)  # look again when the newest report is this old: in spring the next one comes after ten weeks or less
FAILED = 0.05                    # so many of the companies may be missing before a decision has to wait
AGREE = 1.8                      # two share counts that differ by less mean the same number of shares
PLAUSIBLE = (1e6, 1e11)          # shares of a company of the index: NVR has three million, Nvidia 24 billion
CLASS_A = {"BRK.B": 1500}         # its reports count A shares; one of them is 1,500 of the B shares in the index


# ── Reading one company ──────────────────────────────────────────────────────
# Each figure as columns (start, end, filed, value), oldest filing first; days are counted from 1970
def _facts(body: dict, area: str, tag: str, unit: str) -> np.ndarray:
    rows = body.get("facts", {}).get(area, {}).get(tag, {}).get("units", {}).get(unit, [])
    rows = [(r.get("start") or r["end"], r["end"], r["filed"], r["val"]) for r in rows if r.get("form") in FORMS and r.get("filed")]
    if not rows:
        return np.zeros((0, 4))
    dates = np.array([r[:3] for r in rows], dtype="datetime64[D]").astype(float)
    out = np.column_stack([dates, np.array([r[3] for r in rows], dtype=float)])
    return out[np.argsort(out[:, 2], kind="stable")]


def twelve_months(facts: np.ndarray, others: Iterable[np.ndarray] = ()) -> Optional[tuple[float, float]]:
    """(end, value) of the newest twelve months: a full year as reported, or last year plus this year so far
    minus the same part of last year. A company that has just renamed the line has last year's total among `others`."""
    start, end, value = facts[:, 0], facts[:, 1], facts[:, 3]
    days = end - start
    full, part = (days >= 350) & (days <= 385), (days >= 60) & (days <= 300)
    if not (full | part).any():
        return None
    newest = end[full | part].max()
    exact = np.flatnonzero(full & (end == newest))
    if len(exact):
        return newest, value[exact[-1]]
    now = np.flatnonzero(part & (end == newest))
    now = now[days[now] == days[now].max()][-1]                 # this year so far, as corrected last
    year = np.flatnonzero(full & (np.abs(end - (start[now] - 1)) <= 12))
    before = np.flatnonzero(part & (np.abs(end - (newest - 365)) <= 12) & (np.abs(days - days[now]) <= 12))
    if len(year) and len(before):
        return newest, value[year[-1]] + value[now] - value[before[-1]]
    for other in others if len(before) else ():                 # the same thing if it had the same value a year ago
        length = other[:, 1] - other[:, 0]
        total = other[(length >= 350) & (length <= 385) & (np.abs(other[:, 1] - (start[now] - 1)) <= 12), 3]
        same = other[(np.abs(other[:, 1] - end[before[-1]]) <= 12) & (np.abs(length - days[before[-1]]) <= 12), 3]
        if len(total) and len(same) and abs(same[-1] - value[before[-1]]) <= 0.02 * abs(value[before[-1]]):
            return newest, total[-1] + value[now] - value[before[-1]]
    quarters = {end[i]: value[i] for i in np.flatnonzero(part & (days <= 100))}
    last = sorted(quarters)[-4:]
    if len(last) == 4 and last[-1] == newest and 260 <= last[-1] - last[0] <= 290:
        return newest, sum(quarters[e] for e in last)
    return None


def _newest(names: tuple, known: dict[str, np.ndarray]) -> tuple[float, list[float]]:
    """(end, values) of the newest twelve months, one value for each name that has them."""
    single, found = {n for name in names for n in ((name,) if isinstance(name, str) else name)} & known.keys(), []
    sums = {n: twelve_months(known[n], [known[o] for o in names if o in single and o != n]) for n in single}
    for name in names:
        parts = [sums.get(n) for n in ((name,) if isinstance(name, str) else name)]
        if all(parts) and len({end for end, _ in parts}) == 1:
            found.append((parts[0][0], sum(value for _, value in parts)))
    newest = max((end for end, _ in found), default=0.0)
    return newest, [value for end, value in found if end == newest]


def _total(values: list[float], check: float) -> float:
    """The first of several revenues, or the one that agrees with gross profit plus cost of sales."""
    best = min(values, key=lambda v: abs(v - check)) if np.isfinite(check) else values[0]
    return best if np.isfinite(check) and abs(best - check) <= 0.03 * abs(check) else values[0]


class ShareCount:
    """The number of shares after each report, in today's shares, so that it fits the split-adjusted prices.

    The cover page is the newest source, but one report in a hundred gives thousands instead of units, or the wrong number.
    So a count needs another line of the report or the last report that agrees with it, or the next report that repeats it."""

    def __init__(self, splits: pd.Series):
        self.splits, self.sure, self.doubt = splits, None, None

    def _split_since(self, day: float) -> float:
        return float(np.prod(self.splits[self.splits.index > pd.Timestamp(day, unit="D")])) if len(self.splits) else 1.0

    def after(self, lines: list[tuple[float, float, float]]) -> Optional[float]:
        """`lines` are the newest (counted on, filed, shares) of each source, the cover page first."""
        near = lambda a, b: b is not None and 1 / AGREE < a / b < AGREE
        counts = []
        for counted, filed, shares in lines:
            if PLAUSIBLE[0] <= shares <= PLAUSIBLE[1]:
                # near a split a report may already count the new shares, even some weeks before; the one that fits is right
                options = [shares * self._split_since(d) for d in (counted, filed, filed + 30)]
                counts.append((min(options, key=lambda c: abs(np.log(c / self.sure))) if self.sure else options[0], counted))
        for i, (value, counted) in enumerate(counts):
            if near(value, self.sure) or any(near(value, other) for j, (other, _) in enumerate(counts) if j != i):
                self.sure, self.doubt = value, None
                return value
        if counts:
            value, counted = counts[0]
            if self.sure is None or self.doubt and near(value, self.doubt[0]) and counted > self.doubt[1]:
                self.sure, self.doubt = value, None
            elif not self.doubt or not near(value, self.doubt[0]):
                self.doubt = (value, counted)
        return self.sure


def history(body: dict, splits: pd.Series = pd.Series(dtype=float)) -> pd.DataFrame:
    """One row per day a report was filed: what was known about the company that evening."""
    tags = {n for names in FLOWS.values() for name in names for n in ((name,) if isinstance(name, str) else name)}
    flows = {tag: f for tag in tags if len(f := _facts(body, "us-gaap", tag, "USD"))}
    levels = {name: [f for f in (_facts(body, "us-gaap", tag, "USD") for tag in names) if len(f)] for name, names in LEVELS.items()}
    levels["shares"] = [f for area, tag in SHARES if len(f := _facts(body, area, tag, "shares"))]
    count, rows = ShareCount(splits), []
    for day in sorted({d for f in (*flows.values(), *(f for group in levels.values() for f in group)) for d in f[:, 2]}):
        row, ends = {"filed": day}, {}
        known = {tag: k for tag, f in flows.items() if len(k := f[(f[:, 2] <= day) & (f[:, 1] > day - 900)])}
        for name in reversed(FLOWS):                           # the revenue last: it is checked against the other two
            end, values = _newest(FLOWS[name], known)
            if values and day - end <= MAX_AGE_DAYS:
                parts = [row[n] for n in ("gross_profit", "cost_of_sales") if ends.get(n) == end]
                row[name], ends[name] = _total(values, sum(parts) if name == "revenue" and len(parts) == 2 else np.nan), end
        for name, tables in levels.items():
            known = [f[: np.searchsorted(f[:, 2], day, "right")] for f in tables]
            newest = [k[np.lexsort((k[:, 2], k[:, 1]))[-1]] for k in known if len(k)]
            fresh = [k for k in newest if day - k[1] <= MAX_AGE_DAYS]
            if fresh and name == "shares":
                row[name] = count.after([tuple(k[1:]) for k in fresh])
            elif fresh:
                row[name] = max(fresh, key=lambda k: k[1])[3]
        if ends:
            rows.append({**row, "period": max(ends.values())})
    table = pd.DataFrame(rows)
    for column in ("filed", "period"):
        if column in table:
            table[column] = pd.to_datetime(table[column], unit="D")
    return table


def split_history(symbol: str) -> pd.Series:
    """All stock splits Yahoo knows: day -> new shares per old share."""
    body = market_data.chart(symbol, period1=0, period2=int(time.time()), interval="3mo", events="split")
    events = (body["chart"]["result"][0].get("events") or {}).get("splits") or {}
    found = {pd.Timestamp(e["date"], unit="s").normalize(): e["numerator"] / e["denominator"] for e in events.values() if e.get("denominator")}
    return pd.Series(found, dtype=float).sort_index()


# ── Store ────────────────────────────────────────────────────────────────────
def _open() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(STORE, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(f"CREATE TABLE IF NOT EXISTS accounts (symbol TEXT, filed TEXT, period TEXT, {' REAL, '.join(COLUMNS)} REAL, "
               "PRIMARY KEY (symbol, filed))")
    db.execute("CREATE TABLE IF NOT EXISTS companies (symbol TEXT PRIMARY KEY, sic TEXT, checked TEXT, newest TEXT, price_day TEXT, price REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS announcements (accession TEXT PRIMARY KEY, symbol TEXT, accepted TEXT)")
    return db


def _price_then(symbol: str) -> tuple[Optional[str], Optional[float]]:
    """The newest stored price in dollars. A later split rescales it, and is recognised by that (market_value)."""
    frame = market_data.daily([symbol], 24 * 365).get(symbol)
    return (str(frame.index[-1].date()), float(frame["raw_close"].iloc[-1])) if frame is not None else (None, None)


def _filed(body: dict) -> Iterable[str]:
    return (r["filed"] for tags in body.get("facts", {}).values() for entry in tags.values() for rows in entry["units"].values()
            for r in rows if r.get("filed") and r.get("form") in FORMS)


def _merged(new: dict, old: dict) -> dict:
    """The facts of a company and of the one it continues. The new one begins as an empty shell, and the old one may go on
    reporting as a part of it: the change is the first report of the new one with a tenth of the other's assets."""
    ours, theirs = (_facts(body, "us-gaap", "Assets", "USD") for body in (new, old))
    grown = [filed for _, _, filed, value in ours if len(before := theirs[theirs[:, 2] <= filed]) and value >= 0.1 * before[-1, 3]]
    change = str(np.datetime64(int(min(grown)), "D")) if grown else min(_filed(new), default="9999")
    out: dict = {"facts": {}}
    for body, counts in ((old, lambda filed: filed < change), (new, lambda filed: filed >= change)):
        for area, tags in body.get("facts", {}).items():
            for tag, entry in tags.items():
                units = out["facts"].setdefault(area, {}).setdefault(tag, {"units": {}})["units"]
                for unit, rows in entry.get("units", {}).items():
                    units.setdefault(unit, []).extend(r for r in rows if r.get("filed") and counts(r["filed"]))
    return out


def _company(symbol: str, number: int) -> Optional[tuple[pd.DataFrame, str, pd.Series]]:
    """Its reports, its industry and its splits. Nothing if one of the answers is missing."""
    try:
        try:
            body = filings._json(FACTS_URL.format(number))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            return pd.DataFrame(), "", pd.Series(dtype=float)  # no accounts in this format
        for former in filings.FORMER_NUMBERS.get(symbol, ()):
            body = _merged(body, filings._json(FACTS_URL.format(former)))
        splits = split_history(symbol)
        table = history(body, splits.iloc[:0] if symbol in CLASS_A else splits)
        if symbol in CLASS_A and "shares" in table:
            table["shares"] *= CLASS_A[symbol]
        sic = str(filings._json(f"https://data.sec.gov/submissions/CIK{number:010d}.json").get("sic") or "")
        return table, sic, splits
    except httpx.HTTPStatusError as exc:
        logger.warning("Accounts of %s failed (HTTP %s)", symbol, exc.response.status_code)
    except (httpx.HTTPError, market_data.DataError, KeyError, IndexError, TypeError, ValueError) as exc:
        logger.warning("Accounts of %s failed (%s)", symbol, type(exc).__name__)
    return None


def collect(symbols: Iterable[str], retry_days: float = 4.0) -> int:
    """Download the accounts of every company that is new or due for a new report. Returns how many were read. Fails if
    too many are missing: what was read is kept, and only the others are asked again next time."""
    db, now, symbols = _open(), pd.Timestamp.now().normalize(), list(dict.fromkeys(symbols))
    known = {s: (pd.Timestamp(c), pd.Timestamp(n) if n else None) for s, c, n in db.execute("SELECT symbol, checked, newest FROM companies")}
    numbers = filings.company_numbers()

    def due(symbol: str) -> bool:
        if symbol not in numbers:
            return False
        if symbol not in known:
            return True
        checked, newest = known[symbol]
        return now - checked >= pd.Timedelta(days=retry_days if newest is not None else 60) and (newest is None or now - newest > REFRESH)

    todo, read = [s for s in symbols if due(s)], 0
    if todo:
        logger.info("Reading the accounts of %d companies", len(todo))
    with ThreadPoolExecutor(6) as pool:
        for symbol, answer in zip(todo, pool.map(lambda s: _company(s, numbers[s]), todo)):
            read += answer is not None and _store(db, symbol, *answer, now)
    db.close()
    if len(todo) - read > max(3, FAILED * len(symbols)):
        raise market_data.DataError(f"the accounts of {len(todo) - read} of {len(todo)} companies could not be read")
    return read


def _store(db: sqlite3.Connection, symbol: str, table: pd.DataFrame, sic: str, splits: pd.Series, now: pd.Timestamp) -> bool:
    """Put a company's reports in place of the stored ones. Older ones stay if the SEC does not have them any more: a new
    holding company starts without a past."""
    rows = [(symbol, str(r["filed"].date()), str(r["period"].date()), *(None if pd.isna(r.get(c)) else float(r.get(c)) for c in COLUMNS))
            for _, r in table.iterrows()]
    if not rows and db.execute("SELECT COUNT(*) FROM accounts WHERE symbol = ?", (symbol,)).fetchone()[0]:
        logger.warning("The SEC gave no accounts of %s this time; the stored ones are kept", symbol)
        return False
    if rows:
        last = db.execute("SELECT price_day FROM companies WHERE symbol = ?", (symbol,)).fetchone()
        since = float(np.prod(splits[splits.index > pd.Timestamp(last[0])])) if last and last[0] and len(splits) else 1.0
        db.execute("UPDATE accounts SET shares = shares * ? WHERE symbol = ? AND filed < ?", (since, symbol, rows[0][1]))
        db.execute("DELETE FROM accounts WHERE symbol = ? AND filed >= ?", (symbol, rows[0][1]))        # share counts change after a split
    db.executemany(f"INSERT OR REPLACE INTO accounts VALUES ({', '.join('?' * (3 + len(COLUMNS)))})", rows)
    db.execute("INSERT OR REPLACE INTO companies VALUES (?, ?, ?, ?, ?, ?)",
               (symbol, sic, str(now.date()), rows[-1][1] if rows else None, *_price_then(symbol)))
    db.commit()
    return True


def load() -> pd.DataFrame:
    """Every stored report, oldest first."""
    if not STORE.exists():
        return pd.DataFrame(columns=["symbol", "filed", "period", *COLUMNS])
    db = _open()
    table = pd.read_sql("SELECT * FROM accounts ORDER BY filed", db, parse_dates=["filed", "period"])
    db.close()
    return table


def collect_announcements(symbols: Iterable[str], since: str) -> int:
    """Store when each company published its quarterly results (8-K filings with item 2.02). Returns how many are new."""
    db, numbers, before = _open(), filings.company_numbers(), 0
    before = db.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]

    def ask(symbol: str) -> list[tuple[str, str, str]]:
        found = []
        for number in {numbers.get(symbol), *filings.FORMER_NUMBERS.get(symbol, ())} - {None}:
            try:
                found += [(accession, symbol, accepted) for accession, accepted in filings.earnings_filings(number, since)]
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                logger.warning("SEC list for %s failed (%s)", symbol, type(exc).__name__)
        return found
    with ThreadPoolExecutor(6) as pool:
        for rows in pool.map(ask, symbols):
            db.executemany("INSERT OR IGNORE INTO announcements VALUES (?, ?, ?)", rows)
            db.commit()
    added = db.execute("SELECT COUNT(*) FROM announcements").fetchone()[0] - before
    db.close()
    return added


def announcements() -> pd.DataFrame:
    """(symbol, moment in New York) of every known earnings report, oldest first; the releases the encoder read count too."""
    rows: list = []
    if STORE.exists():
        db = _open()
        rows = db.execute("SELECT accession, symbol, accepted FROM announcements").fetchall()
        db.close()
    if filings.STORE.exists():
        db = filings._open()
        rows += db.execute("SELECT accession, symbol, accepted FROM filings").fetchall()
        db.close()
    table = filings.with_twins(pd.DataFrame(rows, columns=["accession", "symbol", "accepted"]).drop_duplicates("accession"))
    table["accepted"] = pd.to_datetime(table["accepted"], utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None)
    return table.sort_values("accepted")[["symbol", "accepted"]].reset_index(drop=True)


def industries() -> pd.Series:
    """The SEC's industry number per company (four digits)."""
    if not STORE.exists():
        return pd.Series(dtype=str)
    db = _open()
    rows = db.execute("SELECT symbol, sic FROM companies WHERE sic != ''").fetchall()
    db.close()
    return pd.Series(dict(rows), dtype=str)


def market_value(panel: market_data.Panel, shares: pd.DataFrame) -> pd.DataFrame:
    """Size of each company in dollars, like its accounts. A split since the accounts were read has rescaled all past
    prices but not the share counts, so the counts are put right here."""
    close, rate = panel["close"], market_data.euro_dollar()
    rate = rate.reindex(rate.index.union(close.index)).ffill().reindex(close.index)
    price = panel["raw_close"].ffill(limit=10).mul(rate, axis=0)
    ratio = pd.Series(1.0, close.columns)
    if STORE.exists():
        db = _open()
        then = pd.read_sql("SELECT symbol, price_day, price FROM companies WHERE price > 0", db, parse_dates=["price_day"]).set_index("symbol")
        db.close()
        then = then[then.index.isin(close.columns)]
        where = close.index.get_indexer(then["price_day"])
        now = price.to_numpy()[where, close.columns.get_indexer(then.index)]
        found = pd.Series(np.where(where >= 0, then["price"] / now, np.nan), then.index, dtype=float)
        ratio = found[(found - 1).abs() > 0.01].reindex(close.columns).fillna(1.0)
    return shares.mul(ratio, axis=1) * price


def by_day(days: pd.DatetimeIndex, columns: pd.Index) -> dict[str, pd.DataFrame]:
    """{figure: table[day x stock]}. A report counts from the first close after the day it was filed."""
    table = load()
    table = table[table["symbol"].isin(columns)]
    position = days.searchsorted(table["filed"].to_numpy(), side="right")
    table, position = table[position < len(days)], position[position < len(days)]
    column = columns.get_indexer(table["symbol"])
    out = {}
    for name in COLUMNS:
        grid = np.full((len(days), len(columns)), np.nan)
        grid[position, column] = table[name].to_numpy(dtype=float)
        out[name] = pd.DataFrame(grid, days, columns).ffill(limit=MAX_AGE_DAYS * 5 // 7)
    return out
