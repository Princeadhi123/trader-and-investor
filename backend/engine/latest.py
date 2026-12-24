"""The latest known price of everything, and what a sudden change of it means.

After a 10 for 1 split a share costs a tenth, and nobody has lost anything. Yahoo often shows the new price hours before
the market opens, and now and then it sends a misprint. Both would look like a crash and stop all buying. So:
    a split explains the jump    every paper position gets its new number of shares in the same moment
    nothing explains it          the old price stays, and nothing is traded, until trades of the next day confirm the new one,
                                 when a split that Yahoo listed late would be known
The prices are stored as well: after a restart without internet the accounts are still worth what they were.
"""
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Iterable, Optional

import pandas as pd

from engine import alpaca, market_data, sessions
from engine.book import Book, new_splits
from engine.db import Database, now
from engine.instruments import FX_SYMBOL, display_name, is_us
from engine.market_data import Guess, Quote, nearest_split

logger = logging.getLogger(__name__)

STORE, DOUBTS, SCALES = "last_prices", "doubted_prices", "price_scales"
NORMAL = {"US": 1.33, "EU": 1.33, "FX": 1.05}              # the largest change within a week that needs no explanation
LONGER = {"US": 2.0, "EU": 2.0, "FX": 1.2}                 # and after a longer break
UNTRADED = 1.12                                            # and that of a euro fund nobody has traded today
LASTED = pd.Timedelta(hours=20)                            # so long a jump that nothing explains is not believed
ASK_AGAIN = pd.Timedelta(minutes=5)
AFTER_SALE = pd.Timedelta(hours=4)
READABLE = pd.Timedelta(hours=1)                           # so long normal prices wait for splits that cannot be read,
SAME_TIME = pd.Timedelta(minutes=2)
CALM = pd.Timedelta(hours=1)                               # and so long they have to last after a strange one before they are traded on
KEEP, WEEK, DAY = pd.Timedelta(days=60), pd.Timedelta(days=7), pd.Timedelta(days=1)
Events = tuple[dict[str, float], dict[str, float]]         # splits and dividends, by day


@dataclass
class Doubt:
    """A price that nothing explains yet."""
    price: float
    asked: pd.Timestamp
    first: pd.Timestamp                                    # when it was seen first, perhaps before the market opened
    since: Optional[pd.Timestamp] = None                   # the first time it was traded after that
    normal: Optional[pd.Timestamp] = None                  # and the first normal price since then


def kind(symbol: str) -> str:
    return "FX" if symbol == FX_SYMBOL else "US" if is_us(symbol) else "EU"


def untraded(quote: Quote) -> bool:
    """A euro fund nobody has traded yet that day. Its price can be a misprint, or the one from before a split."""
    return kind(quote.symbol) == "EU" and quote.volume <= 0


def jumped(old: Quote, new: Quote) -> bool:
    """Whether this change of price needs an explanation."""
    change = max(new.price / old.price, old.price / new.price)
    if new.time == old.time:                               # the same trade at another price: Yahoo changed the scale
        return change > 1.02
    if new.time - old.time > WEEK:
        return change > LONGER[kind(new.symbol)]
    return change > (UNTRADED if untraded(new) else NORMAL[kind(new.symbol)])


class LatestPrices:
    def __init__(self, db: Database, books: dict[str, Book]):
        self.db, self.books = db, books
        self.quotes = {s: Quote(s, price, pd.Timestamp(time), before, "", None) for s, (price, time, before) in db.get(STORE, {}).items()}
        self._followed: dict[str, str] = {}                # symbol -> the trading day whose splits and dividends were read
        self._doubts = {s: Doubt(price, pd.Timestamp(0, tz="UTC"), *(pd.Timestamp(t) if t else None for t in times)) for s, (price, *times) in db.get(DOUBTS, {}).items()}
        # A price counts the splits up to its own day. Where not: symbol -> [the day up to which it does, price before, splits that do not show yet]
        self._scales: dict[str, list] = db.get(SCALES, {})
        self._unread: dict[str, tuple[pd.Timestamp, pd.Timestamp]] = {}    # symbol -> first and last time its splits could not be read
        self._sold: dict[str, pd.Timestamp] = {}           # symbol -> when it was last asked about after its sale
        db.set("holdings", [{"since": now()[:10], **h} for h in db.get("holdings", [])])

    def store(self, quotes: Optional[dict[str, Quote]] = None) -> None:
        recent, held = pd.Timestamp.now(tz="UTC") - KEEP, self._holders()
        self.db.set(STORE, {s: [q.price, str(q.time), q.previous_close] for s, q in (quotes or self.quotes).items() if q.time > recent or s in held})

    def dollars_per_euro(self) -> Optional[float]:
        quote = self.quotes.get(FX_SYMBOL)
        return quote.price if quote else None

    def unread(self) -> list[str]:
        """Symbols whose splits and dividends cannot be read for some time. They are not traded."""
        at = pd.Timestamp.now(tz="UTC")
        return sorted(s for s, (first, last) in self._unread.items() if last - first > READABLE and at - last < 3 * ASK_AGAIN)

    # ── New quotes ───────────────────────────────────────────────────────────
    def sure(self, symbols: Iterable[str]) -> bool:
        return not any(s in self._doubts for s in symbols)

    def update(self, fresh: dict[str, Quote]) -> dict[str, Quote]:
        """Take in new quotes, after the splits and dividends that belong to them. Returns those that may be traded on."""
        at, held, usable = pd.Timestamp.now(tz="UTC"), self._holders(), {}
        if FX_SYMBOL in fresh:                             # first, because dividends are changed into euros
            fresh = {FX_SYMBOL: fresh[FX_SYMBOL], **fresh}
        fresh = self._second_look(fresh, held)
        asked = self._read_events([s for s, q in fresh.items() if self._has_to_ask(q, s in held, at)])
        for symbol, quote in fresh.items():
            old, day = self._before(quote, symbol in held), sessions.day_of(quote)
            if old and quote.time < old.time <= at:        # Yahoo's servers are not all equally far
                continue
            events, strange = self._events(symbol, asked, at), bool(old) and jumped(old, quote)
            if events is None or is_us(symbol) and symbol in held and not self.dollars_per_euro():
                waited = at - self._unread.get(symbol, (at, at))[0]
                if old and not strange and (quote.time - old.time <= DAY or waited > READABLE):
                    self.quotes = {**self.quotes, symbol: quote}               # counts, but is not traded until its splits are known
                continue
            counted, before, waiting = self._scales.get(symbol, ["", 0.0, {}])
            if not waiting:
                counted, before = max(counted, sessions.day_of(old) if old else day), old.price if old else quote.price
            listed = events[0] if symbol in asked else waiting
            splits = {d: r for d, r in listed.items() if self._counts(d, r, counted, before, quote, bool(waiting))}
            if strange and not self._explained(old, quote, splits, counted):
                if not self._lasted(old, quote, at):
                    continue
                if not any(d > counted for d in splits) and self._unlisted_split(old, quote):
                    splits[day] = self._unlisted_split(old, quote)
            self._take(quote, splits, {d: amount for d, amount in events[1].items() if d <= day}, held.get(symbol, []))
            calm = self._calm(symbol, quote, strange)
            if symbol in asked:
                self._followed[symbol] = day
            waiting = {d: r for d, r in listed.items() if counted < d <= day and d not in splits and not isinstance(r, Guess)}
            newest = max(day, counted, *splits)
            self._note_scale(symbol, [counted, before, waiting] if waiting else [newest, 0.0, {}] if newest > day else None)
            if calm and not untraded(quote) and (not waiting or pd.Timestamp(day) - pd.Timestamp(counted) > 2 * WEEK):       # by then it was no split
                usable[symbol] = quote
        if fresh:
            self._settle_sales(at)
        return usable

    def _second_look(self, fresh: dict[str, Quote], held: dict[str, list[Book]]) -> dict[str, Quote]:
        """A strange price of a US share is compared with the backup. If that one saw a normal trade at the same time, Yahoo's was a
        misprint and the other counts. If it is as strange, it changes nothing: a crash and an unlisted split look alike."""
        before = {s: self._before(q, s in held) for s, q in fresh.items() if is_us(s)}
        strange = {s: old for s, old in before.items() if old and jumped(old, fresh[s]) and fresh[s].source == "Yahoo"}
        better = {s: replace(q, session=fresh[s].session) for s, q in (alpaca.quotes(strange) if strange else {}).items()
                  if q.time >= max(fresh[s].time - SAME_TIME, strange[s].time) and not jumped(strange[s], q)}
        return {**fresh, **better}

    def _settle_sales(self, at: pd.Timestamp) -> None:
        """For a week after a sale: what Yahoo lists late still counts (see Book.settle_sale)."""
        sales = [(book, sale) for book in self.books.values() for sale in book.sales_since((at - WEEK).isoformat(timespec="seconds"))]
        due = {sale["symbol"] for _, sale in sales if at - self._sold.get(sale["symbol"], at - DAY) > AFTER_SALE}
        for symbol, events in self._read_events(due).items():
            self._sold[symbol] = at
            for book, sale in sales:
                rate = self.dollars_per_euro() if is_us(symbol) and book.info.currency == "EUR" else 1.0
                if events and rate and sale["symbol"] == symbol:
                    book.settle_sale(sale, {d: r for d, r in events[0].items() if not isinstance(r, Guess)}, {d: a / rate for d, a in events[1].items()})

    def _before(self, quote: Quote, held: bool) -> Optional[Quote]:
        """The price before this one. For a symbol that is new here it is Yahoo's own previous close, so that a misprint is not
        bought. (Not for what is held already: the day trader picks stocks that jumped, and its stop needs their price at once.)"""
        known = self.quotes.get(quote.symbol)
        if known or held or not quote.previous_close:
            return known
        return replace(quote, price=quote.previous_close, time=quote.time - DAY)

    def _events(self, symbol: str, asked: dict[str, Optional[Events]], at: pd.Timestamp) -> Optional[Events]:
        """Its splits and dividends: nothing if there was no reason to ask, None if they cannot be read."""
        if symbol in asked and asked[symbol] is None:
            self._unread[symbol] = self._unread.get(symbol, (at, at))[0], at
        elif symbol in asked:
            self._unread.pop(symbol, None)
        return None if symbol in self._unread else asked.get(symbol, ({}, {}))

    def _take(self, quote: Quote, splits: dict[str, float], dividends: dict[str, float], books: list[Book]) -> None:
        """The new price and the new number of shares belong together: both are stored, or neither."""
        quotes = {**self.quotes, quote.symbol: quote}
        if splits or dividends:
            with self.db.transaction():
                for book in books:
                    book.apply_splits(quote.symbol, splits)          # first, because dividends are quoted per new share
                    rate = self.dollars_per_euro() if is_us(quote.symbol) and book.info.currency == "EUR" else 1.0
                    book.pay_dividends(quote.symbol, {d: amount / rate for d, amount in dividends.items()})
                self._adjust_own(quote.symbol, splits)
                if splits:
                    self.store(quotes)
        self.quotes = quotes                               # not before it is stored: the disk can be full

    def _holders(self) -> dict[str, list[Book]]:
        """Who holds what: the paper accounts, and yourself."""
        out: dict[str, list[Book]] = {h["symbol"]: [] for h in self.db.get("holdings", []) if h["shares"]}
        for row in self.db.rows("SELECT book, symbol FROM positions"):
            if row["book"] in self.books:
                out.setdefault(row["symbol"], []).append(self.books[row["book"]])
        return out

    def _adjust_own(self, symbol: str, splits: dict[str, float]) -> None:
        """The holdings you typed in follow a split too, like at your broker."""
        own = self.db.get("holdings", [])
        for holding in own:
            if holding["symbol"] != symbol or not holding["shares"]:
                continue
            for day, change, _, done in new_splits(splits, holding.get("splits", {}), holding["since"]):
                holding.update(shares=holding["shares"] * change, average_cost=holding["average_cost"] / change, splits=done)
                if abs(change - 1) > 1e-9:
                    self.db.event("trade", f"{display_name(symbol)} was split {splits[day]:g} for 1. Your own holding was adjusted: please compare it with your broker")
        self.db.set("holdings", own)

    # ── Doubts ───────────────────────────────────────────────────────────────
    def _has_to_ask(self, quote: Quote, held: bool, at: pd.Timestamp) -> bool:
        """Splits and dividends are read once a day for what is held, and whenever a price jumps."""
        old, doubt = self._before(quote, held), self._doubts.get(quote.symbol)
        if quote.symbol in self._unread:
            return at - self._unread[quote.symbol][1] > ASK_AGAIN
        if old and jumped(old, quote):
            return doubt is None or at - doubt.asked > ASK_AGAIN
        return held and self._followed.get(quote.symbol) != sessions.day_of(quote)

    @staticmethod
    def _read_events(symbols: Iterable[str]) -> dict[str, Optional[Events]]:
        def read(symbol: str) -> Optional[Events]:
            try:
                splits, dividends = market_data.splits_and_dividends(symbol)
                return {d: r for d, r in splits.items() if r > 0}, dividends
            except Exception as exc:                       # a strange answer about one stock must not stop all accounts
                logger.info("Splits of %s not known (%s: %s)", symbol, type(exc).__name__, exc)
                return None
        symbols = list(symbols)
        with ThreadPoolExecutor(market_data.WORKERS) as pool:
            return dict(zip(symbols, pool.map(read, symbols)))

    @staticmethod
    def _counts(split_day: str, ratio: float, counted: str, before: float, quote: Quote, waiting: bool) -> bool:
        """Whether this price counts the split already, so that the number of shares has to follow. Yahoo can show a split before
        its day, and for a euro fund nobody has traded since it can still show the old price."""
        day, guess = sessions.day_of(quote), isinstance(ratio, Guess)
        if split_day <= counted:
            return not guess                               # the prices of these days were seen here, and showed none
        late = not waiting and pd.Timestamp(day) - pd.Timestamp(split_day) > WEEK
        if split_day <= day and not guess and (is_us(quote.symbol) or 0.75 < ratio < 1.33 or late):
            return True
        change = math.log(quote.price / before)
        return abs(change + math.log(ratio)) < abs(change)            # it is nearer to the price before, divided by the ratio

    def _note_scale(self, symbol: str, scale: Optional[list]) -> None:
        scales = {**{s: x for s, x in self._scales.items() if s != symbol}, **({symbol: scale} if scale else {})}
        if scales != self._scales:
            self.db.set(SCALES, scales)
            self._scales = scales

    @staticmethod
    def _explained(old: Quote, quote: Quote, splits: dict[str, float], counted: str) -> bool:
        since = math.prod(r for d, r in splits.items() if d > counted)
        return since != 1 and not jumped(replace(old, price=old.price / since), quote)

    @staticmethod
    def _unlisted_split(old: Quote, quote: Quote) -> Optional[Guess]:
        """New shares per old share, if only a split that Yahoo does not list can explain the price of a euro fund: no fund
        halves or doubles within days."""
        change = old.price / quote.price
        if kind(quote.symbol) != "EU" or max(change, 1 / change) < (1.9 if quote.time - old.time <= 4 * DAY else 8):
            return None
        return nearest_split(change)

    def _store_doubts(self) -> None:
        self.db.set(DOUBTS, {s: [d.price, *(str(t) if t is not None else "" for t in (d.first, d.since, d.normal))] for s, d in self._doubts.items()})

    def _calm(self, symbol: str, quote: Quote, strange: bool) -> bool:
        """Whether this price may be traded on. Right after a strange one nobody knows yet which of the two was the misprint."""
        doubt = self._doubts.get(symbol)
        if doubt is None:
            return True
        over = strange or doubt.normal is not None and quote.time - doubt.normal >= CALM       # a strange one that gets here is explained
        if over:
            del self._doubts[symbol]
        if over or doubt.normal is None:
            doubt.normal = quote.time
            self._store_doubts()
        return over

    def _lasted(self, old: Quote, quote: Quote, at: pd.Timestamp) -> bool:
        """A jump that nothing explains is believed if trades of the next day confirm it. Time alone proves nothing: over a weekend
        nobody trades. Only a US stock that is not traded any more for a week keeps its last price."""
        symbol, doubt = quote.symbol, self._doubts.get(quote.symbol)
        if doubt is None or not 1 / NORMAL[kind(symbol)] < quote.price / doubt.price < NORMAL[kind(symbol)]:
            then = "The old price counts until tomorrow" if symbol in self.quotes else "It is not traded until tomorrow"
            text = f"{display_name(symbol)}: the price jumped from {old.price:,.2f} to {quote.price:,.2f} and no split explains it. {then}, in case it is a mistake"
            logger.warning(text)
            self.db.event("risk", text)
            doubt = self._doubts[symbol] = Doubt(quote.price, at, at)
            self._store_doubts()
        if at - doubt.asked > ASK_AGAIN:
            doubt.asked = at
        doubt.normal = None
        if doubt.since is None and (sessions.is_open(quote, at) or quote.time > doubt.first):       # this computer can be off all day
            doubt.since = at if sessions.is_open(quote, at) else quote.time
            self._store_doubts()
        if is_us(symbol) and at - quote.time > WEEK:
            return True
        return not untraded(quote) and doubt.since is not None and quote.time - doubt.since >= LASTED
