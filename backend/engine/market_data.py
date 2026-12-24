"""Prices from Yahoo Finance's free chart service: daily history, 5-minute bars and latest quotes.

The service is unofficial and can lag: US quotes are close to live, Xetra is about 15 minutes
late and Milan about 20. Every quote carries its own time, and nothing trades on an old one (see sessions.py).
When Yahoo has no answer about a US share, Alpaca is asked, if it is set up (see alpaca.py).
Past euro/dollar rates come from the European Central Bank, because Yahoo's contain misprints.
"""
import io
import json
import logging
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

import httpx
import numpy as np
import pandas as pd

from engine import files, web
from engine.config import DATA_DIR
from engine.instruments import FUNDS, Fund, currency, is_us

logger = logging.getLogger(__name__)

HOSTS = ("query2.finance.yahoo.com", "query1.finance.yahoo.com")
ECB_RATES = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
DAILY_DIR = DATA_DIR / "daily"
SPARK_MAX = 20                  # most symbols one spark request accepts
WORKERS = 6
FIELDS = ("open", "high", "low", "close", "volume")
Panel = dict[str, pd.DataFrame]

_client = httpx.Client(headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
                       limits=httpx.Limits(max_connections=WORKERS * 2), verify=web.trusted())
_pause_until = 0.0
_pause_lock = threading.Lock()


class DataError(RuntimeError):
    pass


class Guess(float):
    """New shares per old share, read off the prices because Yahoo lists no split. A real move on the same day blurs it."""


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: float
    time: pd.Timestamp                       # UTC, when this price was traded
    previous_close: Optional[float]
    currency: str
    session: Optional[tuple[pd.Timestamp, pd.Timestamp]]    # today's opening hours, UTC
    volume: float = 0.0                      # shares traded in the latest session
    source: str = "Yahoo"


def _get(path: str, params: dict) -> dict:
    """One request, tried on both hosts. After "too many requests" every thread waits."""
    global _pause_until
    error = "no answer"
    for attempt in range(4):
        time.sleep(max(0.0, _pause_until - time.monotonic()))
        try:
            response = _client.get(f"https://{HOSTS[attempt % 2]}{path}", params=params)
        except httpx.HTTPError as exc:
            error = type(exc).__name__
            continue
        if response.status_code == 200:
            try:
                return response.json()
            except ValueError:                                 # a web page instead of data: the service is in trouble
                error = "unreadable answer"
                continue
        error = f"HTTP {response.status_code}"
        if response.status_code == 404:
            break
        if response.status_code == 429:
            with _pause_lock:
                _pause_until = time.monotonic() + 10 * (attempt + 1)
    raise DataError(f"Yahoo: {error}")


def yahoo_symbol(symbol: str) -> str:
    """BRK.B -> BRK-B, but SMH.MI stays: only US share classes use a one-letter suffix."""
    head, dot, tail = symbol.rpartition(".")
    return f"{head}-{tail}" if dot and len(tail) == 1 and head.isalpha() else symbol


def chart(symbol: str, **params) -> dict:
    """The raw chart answer for one symbol. The skill's tools read this format."""
    body = _get(f"/v8/finance/chart/{yahoo_symbol(symbol)}", params)
    if not (body.get("chart") or {}).get("result"):
        raise DataError(f"Yahoo has no data for {symbol}")
    return body


# ── Daily history ────────────────────────────────────────────────────────────
def _session(meta: dict) -> Optional[tuple[pd.Timestamp, pd.Timestamp]]:
    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    if "start" not in regular or "end" not in regular:
        return None
    return pd.Timestamp(regular["start"], unit="s", tz="UTC"), pd.Timestamp(regular["end"], unit="s", tz="UTC")


def parse_daily(body: dict, now: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """Finished daily bars, adjusted for splits and dividends. `raw_close` is adjusted for splits only."""
    result = body["chart"]["result"][0]
    meta, stamps = result["meta"], result.get("timestamp") or []
    quote = result["indicators"]["quote"][0] or {}
    if not stamps or not all(quote.get(f) for f in FIELDS):
        return pd.DataFrame(columns=[*FIELDS, "raw_close"])
    local = pd.to_datetime(np.array(stamps) + meta.get("gmtoffset", 0), unit="s").normalize()
    frame = pd.DataFrame({f: np.array(quote[f], dtype=float) for f in FIELDS}, index=local)
    adjusted = (result["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    frame["raw_close"] = frame["close"]
    if adjusted:
        ratio = np.array(adjusted, dtype=float) / frame["close"].to_numpy()
        for field in ("open", "high", "low", "close"):
            frame[field] *= ratio
    frame = frame[frame["close"] > 0]
    frame = frame[~frame.index.duplicated(keep="last")]
    # Yahoo returns the running day too. It counts once the closing auction is in (quotes are up to 20 minutes late).
    now, session = now or pd.Timestamp.now(tz="UTC"), _session(meta)
    if len(frame) and session:
        end_day = (session[1] + pd.Timedelta(seconds=meta.get("gmtoffset", 0))).tz_localize(None).normalize()
        if frame.index[-1] == end_day and now < session[1] + pd.Timedelta(minutes=25):
            frame = frame.iloc[:-1]
    return repair(frame)


def repair(frame: pd.DataFrame) -> pd.DataFrame:
    """European listings have the odd misprint: a price that jumps by a third and is back the next day. Yahoo also misses
    some consolidations, when many old shares become one (a price that triples for good in a day), and for a few notes it
    shows the price in dollars on days without a trade. If far more was traded than usual, a jump was real, like PG&E's
    crash of November 2018."""
    frame, prices = frame.copy(), ["open", "high", "low", "close", "raw_close"]
    traded = frame["close"].where(frame["volume"] > 0).ffill()
    other = (frame["volume"] <= 0) & ((frame["close"] / traded - 1).abs() > 0.15)
    if other.any():
        frame.loc[other, prices] = frame[prices].mul(traded / frame["close"], axis=0)
    busy = frame["volume"] > 1.5 * frame["volume"].rolling(60, min_periods=10).median().shift(1)
    for day, ratio in (frame["close"] / frame["close"].shift(1)).loc[lambda r: r > 3].items():
        before = frame.index < day
        if not busy[day] and frame["close"][~before].head(5).median() > 2 * frame["close"][before].tail(5).median():
            frame.loc[before, prices] *= ratio
            frame.loc[before, "volume"] /= ratio
    close = frame["close"]
    jump, back = close / close.shift(1), close.shift(-1) / close
    misprint = ((jump > 1.33) | (jump < 1 / 1.33)) & ((jump * back - 1).abs() < 0.10) & ~busy
    if misprint.any():
        for field in ("open", "high", "low", "close", "raw_close"):
            frame.loc[misprint, field] = frame["raw_close" if field == "raw_close" else "close"].shift(1)[misprint]
    for field in ("open", "high", "low"):
        broken = ~frame[field].between(frame["close"] / 1.5, frame["close"] * 1.5)
        frame.loc[broken, field] = frame["close"]
    frame["high"] = frame[["open", "high", "low", "close"]].max(axis=1)
    frame["low"] = frame[["open", "high", "low", "close"]].min(axis=1)
    return frame


def unconfirmed(frame: pd.DataFrame) -> bool:
    """Whether the newest price of a euro listing jumped by more than a third. That is far more often a misprint than the
    truth, and `repair` can only tell once the next day is known. The strategies wait for it."""
    return len(frame) > 1 and not 1 / 1.33 < frame["close"].iloc[-1] / frame["close"].iloc[-2] < 1.33


def empty_days(body: dict) -> list[pd.Timestamp]:
    """Days of the last month Yahoo lists without a price. It happens to every exchange, often for the latest day."""
    result = body["chart"]["result"][0]
    stamps = np.array(result.get("timestamp") or [], dtype=float) + result["meta"].get("gmtoffset", 0)
    closes = (result["indicators"]["quote"][0] or {}).get("close") or []
    recent = time.time() - 30 * 86_400
    return [pd.Timestamp(t, unit="s").normalize() for t, c in zip(stamps, closes) if c is None and t > recent]


def fill_from_hours(frame: pd.DataFrame, missing: list[pd.Timestamp], hourly: dict) -> pd.DataFrame:
    """Rebuild missing daily bars from hourly ones."""
    result = hourly["chart"]["result"][0]
    offset, quote = result["meta"].get("gmtoffset", 0), result["indicators"]["quote"][0]
    if not result.get("timestamp") or not quote:
        return frame
    hours = pd.DataFrame({f: np.array(quote[f], dtype=float) for f in FIELDS},
                         index=pd.to_datetime(np.array(result["timestamp"]) + offset, unit="s")).dropna(subset=["close"])
    session = _session(result["meta"])
    if session and pd.Timestamp.now(tz="UTC") < session[1] + pd.Timedelta(minutes=25):     # today is not over
        hours = hours[hours.index < (session[0] + pd.Timedelta(seconds=offset)).tz_localize(None).normalize()]
    bars = hours.groupby(hours.index.normalize()).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    bars = bars[bars.index.isin(missing) & ~bars.index.isin(frame.index)]
    bars["raw_close"] = bars["close"]
    return pd.concat([frame, bars]).sort_index() if len(bars) else frame


def fetch_daily(symbol: str, start: str = "2000-01-01") -> pd.DataFrame:
    begin = max(0, int(pd.Timestamp(start, tz="UTC").timestamp()))
    body = chart(symbol, period1=begin, period2=int(time.time()) + 86_400, interval="1d", events="div,split")
    frame, missing = parse_daily(body), empty_days(body)
    if not is_us(symbol):                                       # otherwise the strategies would see a crash, and sell
        for day, ratio in unlisted_splits(frame["raw_close"]).items():
            before = frame.index < day
            frame.loc[before, ["open", "high", "low", "close", "raw_close"]] /= ratio
            frame.loc[before, "volume"] *= ratio
    if missing:
        try:
            frame = fill_from_hours(frame, missing, chart(symbol, range="1mo", interval="60m"))
        except DataError:
            logger.info("%s: no hourly bars to fill %d empty days", symbol, len(missing))
    return frame.iloc[:-1] if not is_us(symbol) and unconfirmed(frame) else frame


def splits_and_dividends(symbol: str) -> tuple[dict[str, float], dict[str, float]]:
    """From Yahoo, or from the backup if Yahoo does not answer."""
    from engine import alpaca
    try:
        return yahoo_events(symbol)
    except DataError:
        if not is_us(symbol) or not alpaca.is_configured():
            raise
        return alpaca.splits_and_dividends(symbol)


def yahoo_events(symbol: str) -> tuple[dict[str, float], dict[str, float]]:
    """Of the last year, however long the engine was off: {day: new shares per old share}, and {first day without it: amount per share}."""
    result = chart(symbol, range="1y", interval="1d", events="div,split")["chart"]["result"][0]
    events, day = result.get("events") or {}, lambda seconds: str(pd.Timestamp(seconds, unit="s").date())
    splits = {day(e["date"]): e["numerator"] / e["denominator"] for e in (events.get("splits") or {}).values() if e.get("denominator")}
    if not is_us(symbol):
        closes = (result["indicators"]["quote"][0] or {}).get("close") or []
        found = unlisted_splits(pd.Series(closes, [day(t) for t in result.get("timestamp") or []], dtype=float).dropna())
        near = lambda a, b: abs(pd.Timestamp(a) - pd.Timestamp(b)) <= pd.Timedelta(days=7)
        splits = {**{d: r for d, r in found.items() if not any(near(d, known) for known in splits)}, **splits}
    return splits, {day(e["date"]): e["amount"] for e in (events.get("dividends") or {}).values() if e.get("amount")}


def unlisted_splits(closes: pd.Series) -> dict[str, Guess]:
    """Days on which a euro fund suddenly cost half or twice as much, or an even more different amount, and stayed there. A fund
    does not do that by itself: it was split, or shares were put together. Yahoo missed that for four commodity notes on
    2 January 2013. A misprint is over within days, and a crash is no single step."""
    found = {}
    for i in np.flatnonzero((np.log(closes / closes.shift(1)).abs() > np.log(1.9)).to_numpy()):
        before, after, change = closes.iloc[max(0, i - 5):i], closes.iloc[i:i + 5], float(closes.iloc[i - 1] / closes.iloc[i])
        if len(after) > 1 and (before.min() > 1.5 * after.max() if change > 1 else after.min() > 1.5 * before.max()):
            found[closes.index[i]] = nearest_split(change)
    return found


def nearest_split(change: float) -> Guess:
    """The split that explains best that a share costs `change` times less."""
    return Guess(round(change) if change > 1 else 1 / round(1 / change))


def _store(frame: pd.DataFrame, path: Path) -> None:
    content = io.BytesIO()
    frame.to_parquet(content)
    files.write(path, content.getvalue())


def _stored(path: Path) -> Optional[pd.DataFrame]:
    """A stored table, or nothing if there is none or it is damaged. It is then downloaded again."""
    try:
        return pd.read_parquet(io.BytesIO(files.read(path)))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("%s cannot be read (%s)", path.name, type(exc).__name__)
        return None


def euro_dollar(max_age_hours: float = 6.0) -> pd.Series:
    """Dollars per euro, the ECB's reference rate for each working day since 1999."""
    path = DATA_DIR / "eurusd.parquet"
    stored = _stored(path)
    if stored is None or time.time() - path.stat().st_mtime > max_age_hours * 3600:
        try:
            answer = httpx.get(ECB_RATES, timeout=30, verify=web.trusted())
            answer.raise_for_status()
            table = pd.read_csv(io.BytesIO(zipfile.ZipFile(io.BytesIO(answer.content)).read("eurofxref-hist.csv")),
                                index_col=0, parse_dates=True)
            fresh = table[["USD"]].astype(float).sort_index()
            _store(fresh, path)
            stored = fresh
        except (httpx.HTTPError, zipfile.BadZipFile, KeyError, ValueError) as exc:
            if stored is None:
                raise DataError(f"no euro/dollar rates ({type(exc).__name__})") from None
            logger.warning("ECB rates not refreshed (%s)", type(exc).__name__)
    return stored["USD"]


def _joined(stored: pd.DataFrame, fresh: pd.DataFrame) -> pd.DataFrame:
    """The new bars, plus the trading days that were known before and are missing now, in the same scale. Yahoo sometimes
    leaves out its newest day, or everything, and keeps a single day of a company that was taken over."""
    lost, shared = stored.index[stored["volume"] > 0].difference(fresh.index), stored.index.intersection(fresh.index)
    if not len(fresh):
        return stored
    if not len(shared):
        follows = fresh.index[0] > stored.index[-1] and 0.5 < fresh["raw_close"].iloc[0] / stored["raw_close"].iloc[-1] < 2
        if follows and len(fresh) <= 30:
            return pd.concat([stored, fresh])
        return fresh if len(fresh) > 30 else stored             # nothing in common: the ticker went to another company
    if not len(lost):
        return fresh
    out = pd.concat([stored.loc[lost], fresh]).sort_index()
    price, raw = ((fresh.loc[shared, f] / stored.loc[shared, f]).reindex(out.index).ffill().bfill()[lost] for f in ("close", "raw_close"))
    out.loc[lost, ["open", "high", "low", "close"]] = out.loc[lost, ["open", "high", "low", "close"]].mul(price, axis=0)
    out.loc[lost, "raw_close"] *= raw
    out.loc[lost, "volume"] /= raw
    return repair(out)                                          # a day Yahoo took back may have been a misprint


def _refresh(symbol: str, max_age_hours: float) -> Optional[pd.DataFrame]:
    """The stored history, brought up to date. A split or dividend rescales the past, so then all of it is reloaded."""
    path = DAILY_DIR / f"{symbol.replace('=', '_').replace('^', '_')}.parquet"
    stored = _stored(path)
    if stored is not None and time.time() - path.stat().st_mtime < max_age_hours * 3600:
        return stored
    try:
        if stored is not None and len(stored) > 30:
            recent = fetch_daily(symbol, str((stored.index[-1] - pd.Timedelta(days=20)).date()))
            shared = recent.index.intersection(stored.index)
            if len(shared) > 3 and np.allclose(recent.loc[shared, "close"], stored.loc[shared, "close"], rtol=1e-3):
                fresh = pd.concat([stored[stored.index < recent.index[0]], recent])
            else:
                fresh = fetch_daily(symbol)
        else:
            fresh = fetch_daily(symbol)
    except DataError as exc:
        logger.debug("%s: %s", symbol, exc)
        return stored
    if stored is not None:
        fresh = _joined(stored, fresh)
    if len(fresh):
        _store(fresh, path)
    return fresh


def daily(symbols: Iterable[str], max_age_hours: float = 1.0) -> dict[str, pd.DataFrame]:
    """Daily bars per symbol. Symbols Yahoo does not know are missing from the answer."""
    symbols = list(dict.fromkeys(symbols))
    with ThreadPoolExecutor(WORKERS) as pool:
        frames = list(pool.map(lambda s: _refresh(s, max_age_hours), symbols))
    return {s: f for s, f in zip(symbols, frames) if f is not None and len(f)}


# ── Panels: one table per field, in euros ────────────────────────────────────
def _in_euros(frame: pd.DataFrame, fx: pd.Series) -> pd.DataFrame:
    rate = fx.reindex(frame.index.union(fx.index)).ffill().reindex(frame.index)
    out = frame.copy()
    for field in ("open", "high", "low", "close", "raw_close"):
        out[field] = frame[field] / rate
    return out[rate.notna()]


def extend_history(fund: pd.DataFrame, proxy_eur: Optional[pd.DataFrame]) -> pd.DataFrame:
    """The euro fund's own prices, and its US twin's before that, scaled to meet them. A young fund can go
    days without a trade and shows a stale price, so its own prices start once it trades nearly every day."""
    traded = (fund["volume"] > 0).rolling(60).mean()
    if (traded >= 0.9).any():
        fund = fund.loc[(traded >= 0.9).idxmax():]
    if proxy_eur is None or not len(proxy_eur):
        return fund
    earlier = proxy_eur[proxy_eur.index < fund.index[0]]
    if not len(earlier):
        return fund
    base = proxy_eur["close"].reindex(proxy_eur.index.union(fund.index)).ffill().loc[fund.index[0]]
    scale = fund["close"].iloc[0] / base
    earlier = earlier.copy()
    earlier[["open", "high", "low", "close", "raw_close"]] *= scale
    earlier["volume"] /= scale               # keeps the traded value in euros the same
    return pd.concat([earlier, fund])


def to_panel(frames: dict[str, pd.DataFrame], start: Optional[str] = None) -> Panel:
    """{field: DataFrame[date x symbol]}. `close` is carried over holidays for valuation, `open` is empty
    on days a market was closed: no trades then. `value` is the traded amount per day, `raw_close` the price
    without dividends counted in."""
    panel = {f: pd.DataFrame({s: x[f] for s, x in frames.items()}).sort_index() for f in ("open", "high", "low", "close")}
    panel["value"] = pd.DataFrame({s: x["raw_close"] * x["volume"] for s, x in frames.items()}).sort_index()
    panel["raw_close"] = pd.DataFrame({s: x["raw_close"] for s, x in frames.items()}).sort_index()
    days = panel["close"].index
    keep = days[(days.dayofweek < 5) & (days >= pd.Timestamp(start or days[0]))]
    last_seen = panel["close"].apply(pd.Series.last_valid_index)
    panel = {f: x.loc[keep] for f, x in panel.items()}
    filled = panel["close"].ffill(limit=10)
    for symbol, last in last_seen.items():                      # a delisted stock ends, it is not carried on
        if last is not None and last < keep[-1] - pd.Timedelta(days=14):
            filled.loc[filled.index > last, symbol] = np.nan
    panel["close"] = filled
    return panel


def fund_panel(funds: Iterable[Fund] = FUNDS, start: str = "2006-01-01", max_age_hours: float = 1.0) -> Panel:
    """All funds in euros, each extended with its US twin before it was launched."""
    funds = list(funds)
    raw = daily([*(f.symbol for f in funds), *(f.proxy for f in funds if f.proxy)], max_age_hours)
    fx, frames = euro_dollar(), {}
    for fund in funds:
        proxy = _in_euros(raw[fund.proxy], fx) if fund.proxy in raw else None
        if fund.symbol in raw:
            frames[fund.symbol] = extend_history(raw[fund.symbol], proxy)
    return to_panel(frames, start)


def stock_panel(symbols: Iterable[str], start: str = "2006-01-01", max_age_hours: float = 1.0) -> Panel:
    """US stocks in euros."""
    fx = euro_dollar()
    return to_panel({s: _in_euros(f, fx) for s, f in daily(symbols, max_age_hours).items()}, start)


# ── Latest prices ────────────────────────────────────────────────────────────
def _quote(symbol: str, record: dict) -> Optional[Quote]:
    """The latest trade. An answer that makes no sense counts as none, so that it cannot stop the other symbols."""
    try:
        meta = record["response"][0]["meta"]
        price, before = float(meta["regularMarketPrice"]), float(meta.get("previousClose") or meta.get("chartPreviousClose") or 0)
        if not 0 < price < np.inf or meta.get("currency", currency(symbol)) != currency(symbol):
            return None
        return Quote(symbol, price, pd.Timestamp(meta["regularMarketTime"], unit="s", tz="UTC"), before if 0 < before < np.inf else None,
                     meta.get("currency") or "", _session(meta), float(meta.get("regularMarketVolume", 1)))      # not given does not mean untraded
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        logger.info("Quote of %s not readable (%s)", symbol, type(exc).__name__)
        return None


def quotes(symbols: Iterable[str]) -> dict[str, Quote]:
    """Latest trade per symbol. US symbols that Yahoo does not answer about are asked for at the backup."""
    from engine import alpaca
    symbols = list(symbols)
    found = yahoo_quotes(symbols)
    return {**alpaca.quotes(s for s in symbols if s not in found), **found}


def yahoo_quotes(symbols: Iterable[str]) -> dict[str, Quote]:
    """Latest trade per symbol, 20 to a request. Symbols without an answer are missing."""
    wanted = {yahoo_symbol(s): s for s in symbols}
    names = list(wanted)

    def ask(part: list[str]) -> list[Optional[Quote]]:
        try:
            body = _get("/v7/finance/spark", {"symbols": ",".join(part), "range": "1d", "interval": "5m"})
        except DataError as exc:
            logger.warning("Quotes failed for %d symbols (%s)", len(part), exc)
            return []
        rows = (body.get("spark") or {}).get("result") or []
        return [_quote(wanted[r["symbol"]], r) for r in rows if isinstance(r, dict) and r.get("symbol") in wanted]
    with ThreadPoolExecutor(WORKERS) as pool:
        parts = pool.map(ask, [names[i:i + SPARK_MAX] for i in range(0, len(names), SPARK_MAX)])
        return {q.symbol: q for part in parts for q in part if q}


def intraday_text(symbol: str, days: str = "60d") -> str:
    """5-minute bars as Yahoo's own JSON text, the form the skill's tools parse."""
    return json.dumps(chart(symbol, range=days, interval="5m"))


def market_of(symbol: str) -> str:
    return "US" if is_us(symbol) else "EU"
