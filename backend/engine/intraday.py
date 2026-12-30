"""5-minute bars of the most traded US stocks, for the day trader.

Which stocks: the skill's Chart Scanner reads Nasdaq Trader's lists of every US-listed company, and the most
traded ones stay. How unusual this morning is: the volume of the first 15 minutes against the same 15
minutes of the last 14 sessions ("relative volume"; Zarattini, Barbon and Aziz, 2024, trade the stocks where
it is highest, because that is where news is being priced).
"""
import json
import logging
import pickle
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Iterable, Iterator, Mapping, Optional

import httpx
import numpy as np

from engine import files, market_data, web
from engine.config import DATA_DIR
from skill import scan, timemachine

logger = logging.getLogger(__name__)

UNIVERSE_FILE = DATA_DIR / "day_universe.json"
BARS_FILE = DATA_DIR / "bars_5m_packed.pkl"
UNIVERSE_SIZE = 300
MIN_PRICE = 5.0
RANGE_BARS = 3                       # the first 15 minutes
VOLUME_DAYS = 14

Session = list[dict]                 # bars with o, h, l, c, v; index = 5-minute slot since 9:30


class Bars(Mapping):
    """{symbol: {date: {slot: bar}}}, held as plain tables of numbers and unpacked one stock at a time.

    1.4 million bars as dictionaries take about 800 MB. Each morning the new set is loaded beside the old one,
    and two of them were more than the server allows the engine."""
    FIELDS = ("o", "h", "l", "c", "v")

    def __init__(self) -> None:
        self._tables: dict[str, tuple[list[str], np.ndarray]] = {}

    def add(self, symbol: str, days: dict[str, dict[int, dict]]) -> None:
        dates = list(days)
        rows = [(d, slot, *(bar[f] for f in self.FIELDS)) for d, date in enumerate(dates) for slot, bar in days[date].items()]
        self._tables[symbol] = dates, np.array(rows, dtype=float).reshape(-1, 2 + len(self.FIELDS))

    def __getitem__(self, symbol: str) -> dict[str, dict[int, dict]]:
        dates, table = self._tables[symbol]
        days: dict[str, dict[int, dict]] = {date: {} for date in dates}
        for d, slot, *values in table.tolist():
            minute = timemachine.OPEN_MIN + 5 * int(slot)
            days[dates[int(d)]][int(slot)] = {"date": dates[int(d)], "slot": int(slot), "start": f"{minute // 60:02d}:{minute % 60:02d}",
                                              **dict(zip(self.FIELDS, values))}
        return days

    def __contains__(self, symbol: object) -> bool:             # without unpacking
        return symbol in self._tables

    def __iter__(self) -> Iterator[str]:
        return iter(self._tables)

    def __len__(self) -> int:
        return len(self._tables)


def utc_now() -> datetime:
    """Naive UTC, the form the skill's tools expect."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def liquid_universe(size: int = UNIVERSE_SIZE, max_age_days: float = 5) -> list[str]:
    """The most traded US stocks by dollars, rebuilt weekly. While that fails, last week's."""
    stored = json.loads(files.read(UNIVERSE_FILE)) if UNIVERSE_FILE.exists() else []
    if len(stored) >= size and time.time() - UNIVERSE_FILE.stat().st_mtime < max_age_days * 86_400:
        return stored[:size]
    try:
        names = _build_universe(size)
    except (httpx.HTTPError, market_data.DataError, KeyError, ValueError) as exc:
        if len(stored) < size:
            raise
        logger.warning("List of the most traded stocks not renewed (%s: %s)", type(exc).__name__, exc)
        return stored[:size]
    files.write(UNIVERSE_FILE, json.dumps(names).encode())
    return names[:size]


def _build_universe(size: int) -> list[str]:
    texts = {}
    for name in scan.NASDAQ_FILES:
        answer = httpx.get(scan.NASDAQ_URL + name, timeout=30, headers={"User-Agent": scan.UA}, verify=web.trusted())
        answer.raise_for_status()
        texts[name] = answer.text
    symbols = [symbol for symbol, _ in scan.build_universe(texts)[0]]
    found = market_data.yahoo_quotes(symbols)
    ranked = sorted((q for q in found.values() if q.price >= MIN_PRICE), key=lambda q: -q.price * q.volume)
    # One loud day is not liquidity: rank the busiest thousand again on their median day
    history = market_data.daily([q.symbol for q in ranked[:3 * size]], max_age_hours=24)
    value = {s: (f["raw_close"] * f["volume"]).tail(40).median() for s, f in history.items() if len(f) >= 40}
    names = sorted(value, key=lambda s: -value[s])
    if len(names) < size:
        raise market_data.DataError(f"only {len(found)} of {len(symbols)} listed stocks answered")
    logger.info("Day-trading universe: %d of %d listed stocks answered, %d kept", len(found), len(symbols), size)
    return names


def sessions(text: str, now: Optional[datetime] = None) -> dict[str, dict[int, dict]]:
    """Yahoo JSON -> {date: {slot: bar}}, finished regular-hours bars only (the Time Machine's own parser)."""
    _, bars, _ = timemachine.parse_bars(json.loads(text)["chart"]["result"][0], now or utc_now())
    return timemachine.split_sessions(bars)


def full(days: dict[str, dict[int, dict]], before: str) -> list[tuple[str, Session]]:
    return timemachine.full_sessions(days, before)[0]


def download(symbols: Iterable[str], span: str = "60d") -> Bars:
    found = Bars()

    def one(symbol: str) -> None:
        try:
            days = sessions(market_data.intraday_text(symbol, span))
        except (market_data.DataError, KeyError, TypeError, ValueError) as exc:
            logger.debug("No 5-minute bars for %s (%s)", symbol, exc)
            return
        if days:
            found.add(symbol, days)                             # packed at once, so that only a few stocks are unpacked together
    with ThreadPoolExecutor(market_data.WORKERS) as pool:
        list(pool.map(one, symbols))
    return found


def history(symbols: Iterable[str], max_age_hours: float = 12) -> Bars:
    """60 days of 5-minute bars per stock, stored for the day."""
    symbols = list(symbols)
    if BARS_FILE.exists() and time.time() - BARS_FILE.stat().st_mtime < max_age_hours * 3600:
        try:
            stored = pickle.loads(files.read(BARS_FILE))
        except (pickle.UnpicklingError, EOFError, OSError):    # damaged: download again
            stored = Bars()
        if len(set(symbols) - set(stored)) <= 0.1 * len(symbols):
            return stored
    bars = download(symbols)
    if len(bars) < len(symbols) / 2:
        raise market_data.DataError(f"5-minute bars of only {len(bars)} of {len(symbols)} stocks")
    files.write(BARS_FILE, pickle.dumps(bars))
    return bars


def range_volume(day: dict[int, dict]) -> Optional[float]:
    """Shares traded in the first 15 minutes, if all three bars are there."""
    if any(k not in day for k in range(RANGE_BARS)):
        return None
    return float(sum(day[k]["v"] for k in range(RANGE_BARS)))


def normal_range_volume(days: dict[str, dict[int, dict]], before: str) -> Optional[float]:
    volumes = [v for d in sorted(days) if d < before for v in [range_volume(days[d])] if v]
    return float(np.mean(volumes[-VOLUME_DAYS:])) if len(volumes) >= VOLUME_DAYS else None
