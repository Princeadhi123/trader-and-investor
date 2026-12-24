"""A second source for US stocks and ETFs, used when Yahoo has no answer or shows a strange price: Alpaca's free data plan.

It is live, but only sees the trades of one exchange (IEX), so the last trade of a quiet share can be minutes old. It has no
European listings. Only the address for market data is used here. The one for orders does not appear in this program.
Without ALPACA_KEY_ID and ALPACA_SECRET_KEY in backend/.env nothing is asked.

    python -m engine.alpaca          checks the keys and compares its prices with Yahoo's
"""
import logging
import time
from typing import Iterable, Optional

import httpx
import pandas as pd

from engine import config, holidays, web
from engine.instruments import is_us
from engine.market_data import DataError, Quote

logger = logging.getLogger(__name__)

HOST = "https://data.alpaca.markets"
BATCH = 100
REQUESTS = 25                                    # at most for one call; the free plan allows 200 a minute
PAUSE = {401: 600.0, 403: 600.0, 429: 60.0}      # seconds without a request after such an answer
FAILED = 30.0                                    # and after none at all
ZONE = "America/New_York"

_client = httpx.Client(headers={"User-Agent": "stock-research-app/1.0"}, timeout=10, verify=web.trusted())
_quiet_until = 0.0
_refused = False
_unknown: set[str] = set()


class Unknown(DataError):
    """One of the symbols does not exist there."""


def is_configured() -> bool:
    return bool(config.ALPACA_KEY_ID and config.ALPACA_SECRET_KEY)


def state() -> str:
    return "off" if not is_configured() else "refused" if _refused else "ready"


def _get(path: str, params: dict) -> dict:
    global _quiet_until, _refused
    if not is_configured() or time.monotonic() < _quiet_until:
        raise DataError("Alpaca is not asked now")
    try:
        answer = _client.get(HOST + path, params=params, headers={"APCA-API-KEY-ID": config.ALPACA_KEY_ID, "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY})
        body = answer.json() if answer.status_code == 200 else None
    except (httpx.HTTPError, ValueError) as exc:
        _quiet_until = time.monotonic() + FAILED
        raise DataError(f"Alpaca: {type(exc).__name__}") from None
    _refused = answer.status_code in (401, 403)
    if answer.status_code == 400:
        raise Unknown("Alpaca: HTTP 400")
    if not isinstance(body, dict):
        _quiet_until = time.monotonic() + PAUSE.get(answer.status_code, FAILED)
        logger.warning("Alpaca answers HTTP %s%s", answer.status_code, ": the keys in backend/.env are not accepted" if _refused else "")
        raise DataError(f"Alpaca: HTTP {answer.status_code}")
    return body


# ── Latest prices ────────────────────────────────────────────────────────────
def opening_hours(day: pd.Timestamp) -> Optional[tuple[pd.Timestamp, pd.Timestamp]]:
    """Of New York on that day, in UTC. Alpaca does not send them."""
    day = day.tz_localize(None).normalize()
    if not holidays.is_open(day, "stocks"):
        return None
    start, end = day + pd.Timedelta(hours=9.5), day + pd.Timedelta(hours=holidays.new_york_closes(day))
    return start.tz_localize(ZONE).tz_convert("UTC"), end.tz_localize(ZONE).tz_convert("UTC")


def _quote(symbol: str, record: dict, now: pd.Timestamp) -> Optional[Quote]:
    """The last trade, if it was made in regular hours: before and after them prices jump around, and Yahoo leaves those out too."""
    try:
        trade, today, before = record["latestTrade"], record.get("dailyBar") or {}, record.get("prevDailyBar") or {}
        price, at = float(trade["p"]), pd.Timestamp(trade["t"]).tz_convert("UTC")
        hours = opening_hours(at.tz_convert(ZONE))
        if not 0 < price < float("inf") or hours is None or not hours[0] <= at < hours[1]:
            return None
        return Quote(symbol, price, at, float(before["c"]) if before.get("c") else None, "USD", opening_hours(now.tz_convert(ZONE)),
                     float(today.get("v") or 1), "Alpaca")
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        logger.info("Alpaca's price of %s not readable (%s)", symbol, type(exc).__name__)
        return None


def quotes(symbols: Iterable[str]) -> dict[str, Quote]:
    """Latest trade per US symbol. Whatever goes wrong, the others are answered: this is only the backup."""
    names, now, out = sorted({s for s in symbols if is_us(s) and "=" not in s} - _unknown), pd.Timestamp.now(tz="UTC"), {}
    todo = [names[i:i + BATCH] for i in range(0, len(names), BATCH)] if is_configured() else []
    for _ in range(REQUESTS):
        if not todo:
            break
        part = todo.pop()
        try:
            body = _get("/v2/stocks/snapshots", {"symbols": ",".join(part), "feed": "iex"})
        except Unknown:                                        # find out which one it is
            if len(part) > 1:
                todo += [part[:len(part) // 2], part[len(part) // 2:]]
            else:
                _unknown.update(part)
            continue
        except DataError:
            break
        found = (_quote(s, body[s], now) for s in part if s in body)
        out.update({q.symbol: q for q in found if q})
    return out


# ── Splits and dividends ─────────────────────────────────────────────────────
def splits_and_dividends(symbol: str) -> tuple[dict[str, float], dict[str, float]]:
    """Of the last year, in the form of market_data.splits_and_dividends."""
    today = pd.Timestamp.now(tz="UTC").tz_convert(ZONE)
    body = _get("/v1/corporate-actions", {"symbols": symbol, "types": "forward_split,reverse_split,stock_dividend,cash_dividend", "limit": 1000,
                                          "start": str((today - pd.DateOffset(years=1)).date()), "end": str(today.date())})
    found = body.get("corporate_actions")
    if not isinstance(found, dict) or body.get("next_page_token"):
        raise DataError("Alpaca: unreadable splits")
    try:
        rows = lambda kind: [r for r in found.get(kind) or [] if r["symbol"] == symbol]
        splits = {r["ex_date"]: float(r["new_rate"]) / float(r["old_rate"]) for kind in ("forward_splits", "reverse_splits") for r in rows(kind)}
        splits |= {r["ex_date"]: float(r["rate"]) for r in rows("stock_dividends")}
        dividends: dict[str, float] = {}
        for r in rows("cash_dividends"):                       # a special one can fall on the day of the usual one
            dividends[r["ex_date"]] = dividends.get(r["ex_date"], 0.0) + float(r["rate"])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        raise DataError("Alpaca: unreadable splits") from None
    # Whether a dividend from before a split counts old or new shares is not said. Yahoo will tell when it is back
    return splits, {d: a for d, a in dividends.items() if d >= max(splits, default="")}


def main() -> None:
    from engine import market_data
    if not is_configured():
        raise SystemExit("ALPACA_KEY_ID and ALPACA_SECRET_KEY are not set in backend/.env")
    names, now = ["SPY", "QQQ", "SMH", "NVDA", "JPM", "BRK.B"], pd.Timestamp.now(tz="UTC")
    mine, other = quotes(names), market_data.yahoo_quotes(names)
    if state() == "refused":
        raise SystemExit("Alpaca does not accept the keys. Copy both again, without spaces")
    for s in names:
        show = lambda q: f"{q.price:10.2f}, {(now - q.time).total_seconds() / 60:8.1f} minutes old" if q else "   no price from regular hours"
        print(f"{s:6} Alpaca {show(mine.get(s)):34} Yahoo {show(other.get(s))}")
    try:
        print("Splits and dividends of NVDA in the last year:", *splits_and_dividends("NVDA"))
        print("The same at Yahoo:                           ", *market_data.yahoo_events("NVDA"))
    except DataError as exc:
        print("Splits and dividends cannot be read:", exc)


if __name__ == "__main__":
    main()
