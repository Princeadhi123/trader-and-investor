"""When a price may be traded on: the market is open now and the quote is recent.

Yahoo sends each exchange's opening hours with its quotes, so trading needs no calendar of holidays and half days.
Xetra is about 15 minutes late, Milan about 20, US stocks almost live; an older price is never traded on.
"""
from typing import Optional

import pandas as pd

from engine import holidays
from engine.instruments import is_us
from engine.market_data import Quote

MAX_AGE = {"US": pd.Timedelta(minutes=6), "EU": pd.Timedelta(minutes=40)}     # a quiet euro fund can go a while without a trade
# Per market: time zone, and the hour after which the day's closing price is final and published
CLOSES = {"funds": ("Europe/Berlin", 18.0), "commodities": ("Europe/Berlin", 18.0), "stocks": ("America/New_York", 16.5)}


def is_open(quote: Quote, now: Optional[pd.Timestamp] = None) -> bool:
    if quote.session is None:
        return False
    now = now or pd.Timestamp.now(tz="UTC")
    start, end = quote.session
    return start <= now < end and quote.time >= start and now - quote.time <= MAX_AGE["US" if is_us(quote.symbol) else "EU"]


def day_of(quote: Quote) -> str:
    """The day at the exchange on which this price was traded."""
    return str(quote.time.tz_convert("America/New_York" if is_us(quote.symbol) else "Europe/Berlin").date())


def last_finished_day(market: str, now: Optional[pd.Timestamp] = None) -> pd.Timestamp:
    """The newest trading day whose closing prices should be known."""
    zone, hour = CLOSES[market]
    local = (now or pd.Timestamp.now(tz="UTC")).tz_convert(zone)
    day = local.tz_localize(None).normalize()
    if local.hour + local.minute / 60 < hour:
        day -= pd.Timedelta(days=1)
    while not holidays.is_open(day, market):
        day -= pd.Timedelta(days=1)
    return day


def since_close(market: str, now: Optional[pd.Timestamp] = None) -> pd.Timedelta:
    """How long the closing prices of the last finished day should have been known."""
    zone, hour = CLOSES[market]
    now = now or pd.Timestamp.now(tz="UTC")
    return now - (last_finished_day(market, now) + pd.Timedelta(hours=hour)).tz_localize(zone)
