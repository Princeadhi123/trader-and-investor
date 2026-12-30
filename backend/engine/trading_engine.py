"""The loop that keeps everything running, on paper money.

Every 20 seconds: read the latest prices, trade what the plans ask for in the markets that are open, let
the day trader do its step, and record what the books are worth. The accounts of the AI arena take part every
two minutes. Plans and the day trader run in their own threads, so a slow download never holds up the rest.
What fails is shown on the dashboard until it works again, and never stops the other accounts.
"""
import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from engine import arena, briefing, market_data, sessions
from engine.book import BOOKS, MAIN, Book
from engine.db import Database, now
from engine.day_trader import DayTrader
from engine.instruments import CORE, FX_SYMBOL, MARKET, display_name, is_us
from engine.latest import LatestPrices
from engine.market_data import Quote
from engine.planner import DEFAULT_MIX, Planner
from engine.strategies import STRATEGIES

logger = logging.getLogger(__name__)

TICK_SECONDS = 20
RECORD_SECONDS, ARENA_SECONDS = 300, 120
SOON = pd.Timedelta(days=7)                               # a holding with a newer price than this will trade again; Easter takes 5 days
RATE_AGE = pd.Timedelta(days=4)                           # currencies are traded from Sunday evening to Friday evening
GONE = pd.Timedelta(days=14)                              # one without a new price for so long was taken over or delisted,
SILENT = 4                                                # if Yahoo was also asked for it in vain in so many different hours
DEFAULTS = {"running": True, "day_trader": True, "arena": True, "max_drawdown_pct": 35.0, "mix": DEFAULT_MIX}


class TradingEngine:
    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()
        self.version = 0                                  # goes up on every change; the dashboard reloads then
        self.books = {name: Book(self.db, name, self._changed) for name in BOOKS}
        self.planner = Planner(self.db)
        self.day_trader = DayTrader(self.db, self.books["daytrade"], self._changed)
        self.latest = LatestPrices(self.db, self.books)
        self.last_tick: Optional[str] = None
        self.orders_from = pd.Timestamp.now(tz="UTC")      # no order was given before
        self.errors: dict[str, str] = {}                  # what does not work at the moment
        self._recorded = self._arena_done = 0.0
        self._silent: dict[str, set[str]] = {}            # symbol -> the hours in which Yahoo had prices, but no new one of it
        self._tidied = ""
        self._loop_task: Optional[asyncio.Task] = None
        self._jobs: dict[str, asyncio.Task] = {}
        self._count_every_account()

    # ── Settings ─────────────────────────────────────────────────────────────
    @property
    def settings(self) -> dict:
        return {**DEFAULTS, **self.db.get("settings", {})}

    def change_settings(self, **changes) -> dict:
        with self.db.transaction():
            old = self.settings
            if "mix" in changes:
                changes["mix"] = {**old["mix"], **changes["mix"]}
            self.db.set("settings", {**old, **changes})
        if changes.get("running") and not old["running"]:
            self.orders_from = pd.Timestamp.now(tz="UTC")
        self.errors, self.planner.errors = {}, {}             # those of a part that is now off would stay; the others come back
        self._changed()
        return self.settings

    def resume(self, book: str) -> None:
        """Let an account buy again after it was stopped."""
        self.orders_from = pd.Timestamp.now(tz="UTC")
        self.books[book].resume(self.prices(book))
        self._changed()

    def _changed(self, kind: str = "", data: Optional[dict] = None) -> None:
        self.version += 1

    # ── Loop ─────────────────────────────────────────────────────────────────
    async def start(self) -> None:
        if self._loop_task is None:
            self.db.event("engine", "Engine started")
            self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        for task in [self._loop_task, *self._jobs.values()]:
            if task:
                task.cancel()
        self._loop_task = None
        self.latest.store()

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.tick)
                running, day_trader = self.settings["running"], self.settings["running"] and self.settings["day_trader"]
                if day_trader or self.books["daytrade"].positions():       # an open day trade keeps its stop and its end of day
                    self._job("day trader", self.day_trader.step, dict(self.quotes), None, day_trader)
                if running:
                    for book in DEFAULT_MIX:
                        if self.planner.due(book):
                            self._job(f"plan {book}", self.planner.make, book)
                    if self.settings["arena"] and any(self.planner.due(b) for b in arena.ACCOUNTS):
                        self._job("plan AI arena", self.planner.make_arena)
                    if briefing.due(self.db):
                        self._job("briefing", briefing.write, self.db)
                self._works("engine")
            except Exception as exc:
                self._failed("engine", exc)
            await asyncio.sleep(TICK_SECONDS)

    def _job(self, name: str, work, *args) -> None:
        """Run something slow in a thread, unless it is still running."""
        running = self._jobs.get(name)
        if running and not running.done():
            return

        async def run():
            try:
                await asyncio.to_thread(work, *args)
                self._works(name)
            except Exception as exc:
                self._failed(name, exc)
            self._changed()
        self._jobs[name] = asyncio.create_task(run())

    def _failed(self, name: str, exc: Exception) -> None:
        text = f"{type(exc).__name__}: {exc}"[:200]
        if self.errors.get(name) != text:                     # once, not every 20 seconds
            logger.exception("%s failed", name)
            self._note(name, text)

    def _works(self, name: str) -> None:
        self._note(name, "")

    def _note(self, name: str, text: str) -> None:
        """What is shown about this job until it works again."""
        if self.errors.get(name, "") != text:
            self.errors = {k: v for k, v in {**self.errors, name: text}.items() if v}
            self._changed()

    def busy(self) -> list[str]:
        return [name for name, task in self._jobs.items() if not task.done()]

    # ── One step ─────────────────────────────────────────────────────────────
    def tick(self) -> None:
        usable = self._read_quotes({*CORE, MARKET, FX_SYMBOL}, MAIN)
        if self.settings["running"]:
            self._trade(MAIN, usable)
        limit = self.settings["max_drawdown_pct"]
        values = {name: self.books[name].mark(self.prices(name), limit, self.latest.sure(self.books[name].positions())) for name in MAIN if self._priced(name)}
        if self.settings["arena"] and (time.monotonic() - self._arena_done > ARENA_SECONDS or not self._arena_done):
            try:
                self._arena_tick()
                self._works("AI arena")
            except Exception as exc:                          # the other accounts go on
                self._failed("AI arena", exc)
            self._arena_done = time.monotonic()
        if time.monotonic() - self._recorded > RECORD_SECONDS or not self._recorded:
            stamp = now()
            if self.settings["arena"]:                        # they are never stopped after a loss: that would compare the brake, not the methods
                values |= {n: self.books[n].mark(self.prices(n), 100) for n in arena.ACCOUNTS if self._priced(n)}
            for name, value in values.items():
                self.db.run("INSERT OR REPLACE INTO equity VALUES (?, ?, ?)", name, stamp, value)
            total = self.total({**{n: self.books[n].value(self.prices(n)) for n in BOOKS if not self.books[n].unpriced(self.prices(n))}, **values})
            if total is not None:
                self.db.run("INSERT OR REPLACE INTO equity VALUES ('total', ?, ?)", stamp, total)
            self.latest.store()
            self._recorded = time.monotonic()
            if self._tidied != stamp[:10]:
                self._tidied = stamp[:10]
                self.db.thin_equity()
                self.db.back_up()
        self.last_tick = now()
        self.version += 1

    def _priced(self, name: str) -> bool:
        """Whether the account can be valued. If not, its brake does not work: that has to be seen."""
        missing = self.books[name].unpriced(self.prices(name))
        self._note(f"value of {name}", f"no price yet for {', '.join(missing)}" if missing else "")
        return not missing

    def _read_quotes(self, wanted: set[str], names) -> dict[str, Quote]:
        """Latest prices of everything these accounts hold or are about to buy. Returns those that may be traded on."""
        for name in names:
            plan = self.planner.current(name)
            wanted |= set(self.books[name].positions()) | set(plan["targets"] if plan else ())
        fresh = market_data.quotes(sorted(wanted))
        backup = fresh and all(q.source != "Yahoo" for q in fresh.values())
        self._note("prices", "Yahoo does not answer. Prices of US stocks come from Alpaca, and nothing is traded in Europe" if backup else
                   "" if fresh else "Yahoo does not answer. The last known prices are shown, and nothing is traded")
        if MARKET in fresh:
            for symbol in wanted:
                if symbol in fresh and fresh[MARKET].time - fresh[symbol].time < GONE:
                    self._silent.pop(symbol, None)
                else:
                    self._silent.setdefault(symbol, set()).add(now()[:13])
        usable, rate = self.latest.update(fresh), self.quotes.get(FX_SYMBOL)
        unread = [display_name(s) for s in self.latest.unread()]
        self._note("splits", f"Yahoo does not say whether these were split, so they are not traded: {', '.join(unread[:5])}{' and others' if len(unread) > 5 else ''}" if unread else "")
        old = fresh and rate and pd.Timestamp.now(tz="UTC") - rate.time > RATE_AGE
        self._note("euro rate", f"the newest one Yahoo has is from {rate.time:%d %B}" if old else "")
        return {s: q for s, q in usable.items() if sessions.is_open(q)}

    def _trade(self, names, usable: dict[str, Quote]) -> None:
        """Move these accounts towards the targets of their plans, in the markets that are open."""
        for name in names:
            try:
                self._sell_what_is_gone(name)
                plan, stuck = self.planner.ready(name), self.planner.stuck(name)
                if plan:
                    self._follow(name, plan, usable)
                self._note(name, f"no closing prices since {stuck}. Nothing is traded until newer ones arrive" if stuck else "")
            except Exception as exc:                          # the other accounts go on
                self._failed(name, exc)

    def _follow(self, name: str, plan: dict, usable: dict[str, Quote]) -> None:
        book, prices, at = self.books[name], self.prices(name), pd.Timestamp.now(tz="UTC")
        soon = [s for s in book.positions() if s in self.quotes and at - self.quotes[s].time < SOON]
        # Prices from Europe come 15 to 20 minutes late. A real order gets no price from before it was given, so neither does this one
        given = max(self.orders_from, pd.Timestamp(plan["made_at"]))
        fresh = {s: prices[s] for s, q in usable.items() if s in prices and q.time >= given}
        with self.db.transaction():                           # the trades, and the note that they were done
            settled = book.rebalance(plan["targets"], fresh, prices, self._reasons(plan), set(plan["done"]), soon)
            if settled:
                self.planner.settle(name, plan["made_at"], settled)

    def _sell_what_is_gone(self, name: str) -> None:
        """A company that was taken over has no new prices. The last one is about what its owners were paid."""
        market, prices = self.quotes.get(MARKET), self.prices(name)
        for symbol in self.books[name].positions():
            quote, silent = self.quotes.get(symbol), len(self._silent.get(symbol, ())) >= SILENT
            if silent and market and quote and symbol in prices and market.time - quote.time > GONE:
                self.books[name].sell(symbol, prices[symbol], "delisted")

    def _arena_tick(self) -> None:
        """The side-by-side accounts. They follow the same rules."""
        usable = self._read_quotes({MARKET, FX_SYMBOL}, arena.ACCOUNTS)
        if self.settings["running"]:
            self._trade(arena.ACCOUNTS, usable)

    @staticmethod
    def _reasons(plan: dict) -> dict[str, str]:
        """Which strategies want each symbol, in words."""
        return {symbol: " + ".join(STRATEGIES[k].name for k in plan["mix"] if symbol in plan["parts"][k]) for symbol in plan["targets"]}

    # ── Reading ──────────────────────────────────────────────────────────────
    @property
    def quotes(self) -> dict[str, Quote]:
        """The latest known price of everything, however old."""
        return self.latest.quotes

    @property
    def error(self) -> str:
        return "; ".join(f"{name}: {text}" for name, text in self.errors.items())[:300]

    def prices(self, book: str) -> dict[str, float]:
        """Latest prices in the account's currency. A dollar price without a known rate is left out."""
        rate = 1.0 if BOOKS[book].currency == "USD" else self.dollars_per_euro()
        return {s: q.price / rate if is_us(s) else q.price for s, q in self.quotes.items() if rate or not is_us(s)}

    def dollars_per_euro(self) -> Optional[float]:
        return self.latest.dollars_per_euro()

    def total(self, values: dict[str, float]) -> Optional[float]:
        """All accounts together, in euros."""
        rate = self.dollars_per_euro()
        return sum(values[n] / (rate if info.currency == "USD" else 1) for n, info in BOOKS.items()) if rate and BOOKS.keys() <= values.keys() else None

    def _count_every_account(self) -> None:
        """Until 30 December 2026 the total was only Trend Investor and AI Investor. Its saved values are worked out again with all
        accounts, at the euro rate they were made with. One that was not open yet counts with the money it started with."""
        if self.db.get("total_of") == "all":
            return
        with self.db.transaction():
            rows = pd.DataFrame(self.db.rows("SELECT * FROM equity"), columns=["book", "time", "value"])
            table = rows.pivot(index="time", columns="book", values="value").sort_index()
            if {"total", "investor", "trader"} <= set(table):
                rate = (table["trader"] / (table["total"] - table["investor"])).ffill().bfill()
                known = table.reindex(columns=list(BOOKS)).ffill().fillna({n: i.start_cash for n, i in BOOKS.items()})
                total = sum(known[n] / (rate if i.currency == "USD" else 1) for n, i in BOOKS.items())[table["total"].notna()].dropna()
                for time_, value in total.items():
                    self.db.run("UPDATE equity SET value = ? WHERE book = 'total' AND time = ?", float(value), time_)
            self.db.set("total_of", "all")

    def overview(self) -> dict:
        """The state of every account in numbers, and all of them together in euros."""
        midnight = datetime.now().replace(hour=0, minute=0, second=0).astimezone(timezone.utc).isoformat(timespec="seconds")
        before = lambda name: (self.db.row("SELECT value FROM equity WHERE book = ? AND time < ? ORDER BY time DESC LIMIT 1", name, midnight) or {}).get("value")
        sold = {r["book"]: r for r in self.db.rows("SELECT book, COUNT(*) AS trades, SUM(pnl > 0) AS won, SUM(pnl) AS pnl FROM trades GROUP BY book")}
        rate, books = self.dollars_per_euro(), {}
        for name in BOOKS:
            view = self.book_view(name)
            held, done, value = view.pop("positions"), sold.get(name, {}), view["value"]
            morning = before(name) or view["start_cash"]
            books[name] = {**view, "holds": len(held), "held_pnl": sum(p["pnl"] for p in held), "today": value - morning, "today_pct": (value / morning - 1) * 100,
                           "trades": done.get("trades", 0), "won": done.get("won", 0), "closed_pnl": done.get("pnl", 0.0)}
        euros = lambda key: sum(b[key] / (rate if b["currency"] == "USD" else 1) for b in books.values()) if rate else None
        together = {key: euros(key) for key in ("value", "cash", "held_pnl", "closed_pnl")}
        together |= {key: sum(b[key] for b in books.values()) for key in ("holds", "trades", "won")}
        first = self.db.row("SELECT value FROM equity WHERE book = 'total' ORDER BY time LIMIT 1")
        start, morning = first["value"] if first else euros("start_cash"), before("total")
        gain = lambda since: (together["value"] - since, (together["value"] / since - 1) * 100) if rate and since else (None, None)
        together["pnl"], together["pnl_pct"] = gain(start)
        together["today"], together["today_pct"] = gain(morning or start)
        return {"books": books, "together": together}

    def book_view(self, name: str) -> dict:
        book, prices = self.books[name], self.prices(name)
        account, info, rows = book.account, book.info, []
        for symbol, p in book.positions().items():
            quote = self.quotes.get(symbol)
            price = prices.get(symbol, p["entry_price"])
            value, paid = p["quantity"] * price, p["quantity"] * p["entry_price"] + p["fees"]
            rows.append({"symbol": symbol, "name": display_name(symbol), "quantity": p["quantity"], "entry_price": p["entry_price"],
                         "price": price, "value": value, "pnl": value - paid,
                         "pnl_pct": (value / paid - 1) * 100, "day_pct": self.day_change(symbol), "stop": p["stop"],
                         "target": p["target"], "opened_at": p["opened_at"], "currency": info.currency,
                         "price_time": str(quote.time) if quote else None, "open": bool(quote and sessions.is_open(quote))})
        value_all = book.value(prices)
        for row in rows:
            row["weight"] = row["value"] / value_all
        return {"name": name, "title": info.title, "currency": info.currency, "about": info.about, "value": value_all,
                "cash": account["cash"], "start_cash": account["start_cash"], "pnl": value_all - account["start_cash"],
                "pnl_pct": (value_all / account["start_cash"] - 1) * 100, "halted": bool(account["halted"]),
                "opened_at": account["opened_at"], "positions": sorted(rows, key=lambda r: -r["value"])}

    def day_change(self, symbol: str) -> Optional[float]:
        quote = self.quotes.get(symbol)
        return (quote.price / quote.previous_close - 1) * 100 if quote and quote.previous_close else None

    def markets(self) -> list[dict]:
        out = []
        for name, symbol in (("US stocks", MARKET), ("Xetra", CORE[0]), ("Milan", CORE[1])):
            quote = self.quotes.get(symbol)
            session = quote.session if quote else None
            out.append({"name": name, "open": bool(quote and session and session[0] <= pd.Timestamp.now(tz="UTC") < session[1]),
                        "opens": str(session[0]) if session else None, "closes": str(session[1]) if session else None,
                        "price_time": str(quote.time) if quote else None, "delayed": not is_us(symbol)})
        return out
