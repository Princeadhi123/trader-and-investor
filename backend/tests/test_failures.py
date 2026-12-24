"""What goes wrong in months of running: splits, misprints, restarts, missing prices, failing downloads."""
import sqlite3
import ssl
from dataclasses import replace

import pandas as pd
import pytest

from engine import book as book_module, config, db as db_module, filings, holidays, latest, market_data, planner, sessions, trading_engine, universe, web
from engine.db import Database
from engine.market_data import DataError, Quote
from engine.planner import Planner
from engine.strategies import STRATEGIES
from engine.trading_engine import TradingEngine
from research import update_members

DAY = pd.Timedelta(days=1)
PRICES = {"XNAS.DE": 60.0, "SMH.MI": 80.0, "4GLD.DE": 120.0, "SPY": 700.0, "NVDA": 200.0, "EURUSD=X": 1.25}


class World:
    """Yahoo and the clock, as the tests want them."""

    def __init__(self, monkeypatch, db):
        self.at = pd.Timestamp("2026-12-16 15:30", tz="UTC")               # a Wednesday, all markets are open
        self.closed, self.online, self.splits, self.dividends, self.asked = False, True, {}, {}, []
        self.quotes = {s: Quote(s, p, self.at, p, "", None, 1000.0) for s, p in PRICES.items()}
        world = self

        class Clock(pd.Timestamp):
            @classmethod
            def now(cls, tz=None):
                return world.at.tz_convert(tz) if tz else world.at.tz_localize(None)
        monkeypatch.setattr(pd, "Timestamp", Clock)
        for module in (db_module, book_module, latest, trading_engine):
            monkeypatch.setattr(module, "now", lambda: self.at.isoformat(timespec="seconds"))
        monkeypatch.setattr(market_data, "quotes", self.read)
        monkeypatch.setattr(market_data, "splits_and_dividends", self.events)
        self.engine = TradingEngine(db)

    def read(self, symbols):
        if not self.online:
            return {}
        hours = (self.at - pd.Timedelta(hours=9), self.at - pd.Timedelta(hours=1) if self.closed else self.at + pd.Timedelta(hours=1))
        return {s: replace(self.quotes[s], session=hours) for s in symbols if s in self.quotes}

    def events(self, symbol):
        self.asked.append(symbol)
        if not self.online:
            raise DataError("no answer")
        return self.splits.get(symbol, {}), self.dividends.get(symbol, {})

    def price(self, symbol, price, traded=True, volume=1000.0):
        """A new price: from a trade right now, or the old trade shown at another price."""
        self.quotes[symbol] = replace(self.quotes[symbol], price=price, time=self.at if traded else self.quotes[symbol].time, volume=volume)

    def wait(self, **time):
        self.at += pd.Timedelta(**time)
        for symbol, q in self.quotes.items():
            self.quotes[symbol] = q if self.closed else replace(q, time=self.at)

    def step(self):
        self.engine._arena_done = self.engine._recorded = self.engine._arena_recorded = 0.0
        self.engine.tick()

    def view(self, book="investor"):
        return self.engine.book_view(book)


@pytest.fixture
def world(monkeypatch, db, finished):
    finished("2026-12-15")
    return World(monkeypatch, db)


def plan(strategy="core_trend", targets=None, day="2026-12-15", **more):
    targets = {} if targets is None else targets
    return {"day": day, "mix": {strategy: 1.0}, "made_at": "2026-01-01T00:00:00+00:00", "done": [], "signals": {}, "targets": targets, "parts": {strategy: targets}, **more}


# ── Splits, misprints, crashes ───────────────────────────────────────────────
@pytest.mark.parametrize("running", [True, False])
def test_a_split_shown_before_the_market_opens_loses_nothing(world, db, running):
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 9000, 60.0, "test")
    world.step()
    before, shares = world.view()["value"], book.positions()["XNAS.DE"]["quantity"]
    world.engine.change_settings(running=running)
    world.closed = True
    world.at += pd.Timedelta(hours=16)                                       # the next morning: no trade yet, but Yahoo already shows a tenth
    world.splits["XNAS.DE"] = {"2026-12-17": 10.0}
    world.price("XNAS.DE", 6.0, traded=False)
    world.step()
    assert world.view()["value"] == pytest.approx(before) and not book.account["halted"]
    assert book.positions()["XNAS.DE"]["quantity"] == pytest.approx(10 * shares)
    world.closed = False
    world.wait(hours=2)
    world.price("XNAS.DE", 6.1)
    world.step()                                                             # the first real trade: not counted twice
    assert book.positions()["XNAS.DE"]["quantity"] == pytest.approx(10 * shares) and 0 < world.view()["value"] - before < 200
    assert min(r["value"] for r in db.rows("SELECT value FROM equity WHERE book = 'investor'")) > 9_900


def test_a_split_while_the_engine_was_off(world, db):
    world.engine.books["investor"].buy("XNAS.DE", 9000, 60.0, "test")
    world.step()
    before = world.view()["value"]
    world.wait(days=40)
    world.splits["XNAS.DE"] = {"2027-01-04": 4.0}
    world.price("XNAS.DE", 15.0)
    world.engine = TradingEngine(db)
    world.step()
    assert world.view()["value"] == pytest.approx(before) and not world.view()["halted"]


def test_a_misprint_is_not_believed_and_not_traded(world, db):
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 9000, 60.0, "test")
    world.step()
    before = world.view()["value"]
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={}))                                 # wants to sell everything
    world.wait(minutes=5)
    world.price("XNAS.DE", 20.0)
    world.step()
    assert world.view()["value"] == before and not book.account["halted"] and book.positions()
    for minutes in (5, 59, 1):                                                  # one normal price does not yet prove which was the misprint
        assert book.positions()
        world.wait(minutes=minutes)
        world.price("XNAS.DE", 60.6)
        world.engine.latest.store()
        world.engine = TradingEngine(db)
        world.step()
    assert not book.positions() and db.row("SELECT exit_price FROM trades")["exit_price"] == pytest.approx(60.6, rel=0.001)


@pytest.mark.parametrize("restarts", [False, True])
def test_a_real_crash_of_a_stock_counts_the_next_day(world, db, restarts):
    """By then a split would be listed. A computer that is switched off every night does not start the wait again."""
    world.engine.books["trader"].buy("NVDA", 5000, 200.0, "test")
    world.step()
    world.price("NVDA", 90.0)
    for hours in (0, 3, 4):
        world.wait(hours=hours)
        world.step()
        assert world.view("trader")["value"] > 9_900
    if restarts:
        world.engine = TradingEngine(db)
    world.wait(hours=14)
    world.step()
    assert world.view("trader")["value"] == pytest.approx(10_000 - 5000 * 110 / 200, rel=0.01)


def test_the_first_price_after_a_long_break_is_checked_too(world, db):
    """Nine days off, a split in between, and the request for it fails at first."""
    book = world.engine.books["trader"]
    book.buy("NVDA", 9000, 200.0, "test")
    world.step()
    before = world.view("trader")["value"]
    world.wait(days=9)
    world.price("NVDA", 21.0)
    world.engine, answers = TradingEngine(db), world.events
    world.events = lambda symbol: 1 / 0                                         # as strange as an answer can be
    market_data.splits_and_dividends = lambda symbol: world.events(symbol)
    world.step()
    assert world.view("trader")["value"] == before and not book.account["halted"]
    world.events, world.splits["NVDA"] = answers, {"2026-12-21": 10.0}
    world.wait(minutes=6)                                                       # it does not ask every 20 seconds
    world.step()
    assert world.view("trader")["value"] == pytest.approx(before + 9000 * 0.05, rel=0.01) and not book.account["halted"]


def test_a_smaller_change_after_days_off_waits_for_the_splits_too(world, db):
    """A 5 for 4 split looks like a bad week."""
    world.engine.books["trader"].buy("NVDA", 9000, 200.0, "test")
    world.step()
    before = world.view("trader")["value"]
    world.wait(days=5)
    world.price("NVDA", 160.0)
    world.engine, answers = TradingEngine(db), world.events
    market_data.splits_and_dividends = lambda symbol: 1 / 0
    world.step()
    assert world.view("trader")["value"] == before
    market_data.splits_and_dividends, world.splits["NVDA"] = answers, {"2026-12-18": 1.25}
    world.wait(minutes=6)
    world.step()
    assert world.view("trader")["value"] == pytest.approx(before)


def test_the_authority_with_the_stolen_keys_is_not_believed(monkeypatch):
    """In every version of certifi, also the old ones that still list it."""
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    names = [str(c["subject"]) for c in web.trusted().get_ca_certs()]
    assert len(names) > 100 and not [n for n in names if "emSign" in n or "eMudhra" in n]
    assert web.trusted().verify_mode == ssl.CERT_REQUIRED and web.trusted().check_hostname
    for client in (market_data._client, filings._client):
        assert client._transport._pool._ssl_context is web.trusted()


def test_a_split_listed_late_counts_only_for_the_old_shares(world, db):
    book = world.engine.books["trader"]
    book.buy("NVDA", 2000, 200.0, "test")
    world.wait(days=1)
    book.buy("NVDA", 1000, 20.0, "test")                                        # at the new price, before the split was known
    old, new = (r["quantity"] for r in db.rows("SELECT quantity FROM orders ORDER BY id"))
    book.apply_splits("NVDA", {"2026-12-17": 10.0})
    held = book.positions()["NVDA"]
    assert held["quantity"] == pytest.approx(10 * old + new) and held["entry_price"] * held["quantity"] == pytest.approx(3000)
    paid = book.account["cash"]
    book.pay_dividends("NVDA", {"2026-12-17": 1.0})                             # the later shares came without it
    assert book.account["cash"] - paid == pytest.approx(0.85 * 10 * old)


def test_a_split_of_a_fund_that_is_listed_days_later_or_never(world, db):
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    before, shares = world.view()["value"], book.positions()["XNAS.DE"]["quantity"]
    world.wait(days=1)
    world.price("XNAS.DE", 6.0)
    world.step()
    assert world.view()["value"] == before
    world.wait(hours=21)
    world.step()
    assert world.view()["value"] == pytest.approx(before) and book.positions()["XNAS.DE"]["quantity"] == pytest.approx(10 * shares)
    world.splits["XNAS.DE"] = {"2026-12-17": 10.0}                              # listed after all, under its own day
    world.wait(days=1)
    world.step()
    assert world.view()["value"] == pytest.approx(before) and book.positions()["XNAS.DE"]["quantity"] == pytest.approx(10 * shares)


def test_the_euro_rate_does_not_jump(world, db):
    world.engine.books["arena_stock_ranker"].buy("NVDA", 5000, 160.0, "test")
    world.step()
    world.price("EURUSD=X", 12.5)
    world.wait(minutes=5)
    world.step()
    assert world.engine.dollars_per_euro() == 1.25 and world.view("arena_stock_ranker")["value"] > 9_900
    assert any("jumped" in e["text"] for e in db.rows("SELECT text FROM events"))


def test_a_consolidation_nobody_announced(world):
    """Yahoo misses some of them: a commodity note that costs 100 times as much for good."""
    book = world.engine.books["arena_hold_commodities"]
    world.quotes["NGAS.MI"] = replace(world.quotes["XNAS.DE"], symbol="NGAS.MI", price=0.05)
    book.buy("NGAS.MI", 5000, 0.05, "test")
    world.step()
    before, peak = world.view("arena_hold_commodities")["value"], book.account["peak"]
    world.wait(minutes=5)
    world.price("NGAS.MI", 5.1)
    world.step()
    assert world.view("arena_hold_commodities")["value"] == before
    world.wait(hours=24)
    world.step()
    assert world.view("arena_hold_commodities")["value"] == pytest.approx(before, rel=0.03) and book.account["peak"] < 1.05 * peak


@pytest.mark.parametrize("closes, found", [
    ([60] * 9 + [6.1, 6.0], 10.0), ([60] * 9 + [6.1], None), ([5] * 9 + [51, 50, 52], 1 / 10),
    ([60] * 9 + [29, 60, 61], None), ([60] * 9 + [29, 30, 60, 61], None), ([60, 58, 50, 41, 33, 28, 27, 27, 27, 27, 27], None),
    ([60] * 9 + [45, 44, 45], None)], ids=["split", "only today", "put together", "misprint", "misprint of two days", "crash", "a quarter less"])
def test_a_split_yahoo_does_not_list_shows_in_the_closing_prices(monkeypatch, closes, found):
    days = pd.bdate_range("2026-12-01", periods=len(closes))
    answer = {"timestamp": [int(d.timestamp()) + 28_800 for d in days] + [int(days[-1].timestamp()) + 30_000], "indicators": {"quote": [{"close": [*closes, None]}]}}
    monkeypatch.setattr(market_data, "chart", lambda symbol, **params: {"chart": {"result": [answer]}})
    day = str(days[9].date()) if len(closes) > 9 else ""
    assert market_data.splits_and_dividends("XNAS.DE") == ({day: pytest.approx(found)} if found else {}, {})
    assert market_data.splits_and_dividends("NVDA") == ({}, {})                 # a single company can lose half in a day
    listed = days[8 if found else 0]                                            # and if it is listed after all, it counts once
    answer["events"] = {"splits": {"1": {"date": int(listed.timestamp()) + 28_800, "numerator": 10, "denominator": 1}}}
    assert list(market_data.splits_and_dividends("XNAS.DE")[0]) == [str(listed.date())]


@pytest.mark.parametrize("book, symbol, price, wrong", [("investor", "SMH.MI", 80.0, 52.0), ("investor", "SMH.MI", 80.0, 140.0), ("trader", "NVDA", 200.0, 600.0)])
def test_a_misprint_in_the_last_trade_before_a_weekend(world, book, symbol, price, wrong):
    """Nobody trades on Saturday, so the time that passes confirms nothing."""
    world.engine.books[book].buy(symbol, 4000, price, "test")
    world.wait(days=2)                                                           # Friday
    world.step()
    before = world.view(book)["value"]
    world.price(symbol, wrong)
    world.step()
    world.closed = True
    for hours in (3, 18, 24):
        world.wait(hours=hours)
        world.step()
        assert world.view(book)["value"] == pytest.approx(before)
    world.closed = False
    world.wait(hours=24)
    world.price(symbol, price * 1.01)
    world.step()                                                                 # Monday: the right price counts at once
    assert world.engine.quotes[symbol].price == price * 1.01 and not world.engine.books[book].account["halted"]


def test_a_stock_that_crashed_and_is_not_traded_any_more_keeps_its_last_price(world):
    world.engine.books["trader"].buy("NVDA", 4000, 200.0, "test")
    world.step()
    world.price("NVDA", 40.0)
    world.step()
    world.closed = True
    world.at += 5 * DAY
    world.step()
    assert world.engine.quotes["NVDA"].price == 200.0
    world.at += 3 * DAY
    world.step()
    assert world.engine.quotes["NVDA"].price == 40.0


def test_another_jump_weeks_later_is_a_new_doubt(world):
    world.engine.books["trader"].buy("NVDA", 4000, 200.0, "test")
    world.step()
    world.price("NVDA", 90.0)
    world.step()
    world.wait(hours=24)
    world.price("NVDA", 500.0)
    world.step()
    assert world.engine.quotes["NVDA"].price == 200.0
    world.wait(hours=24)
    world.step()
    assert world.engine.quotes["NVDA"].price == 500.0


def test_the_first_price_of_a_symbol_is_compared_with_the_close_before(world, db):
    book = world.engine.books["trader"]
    db.set("settings", {"mix": {"trader": {"ai_suppliers": 1.0}}})
    db.set("plan:trader", plan("ai_suppliers", {"NVDA": 0.3}))
    world.quotes["NVDA"] = replace(world.quotes["NVDA"], price=90.0, previous_close=200.0)
    world.quotes["EURUSD=X"] = replace(world.quotes["EURUSD=X"], price=12.5)
    world.step()
    assert not book.positions() and world.engine.dollars_per_euro() is None
    for time in (1, 60):
        world.price("NVDA", 201.0)
        world.price("EURUSD=X", 1.25)
        world.wait(minutes=time)
        world.step()
    assert book.positions()["NVDA"]["entry_price"] == pytest.approx(201.0, rel=0.001) and world.engine.dollars_per_euro() == 1.25


def test_the_day_trader_gets_the_price_of_a_stock_that_opened_far_higher(world):
    """It buys what jumped, and its stop needs the price at once."""
    world.quotes["NVDA"] = replace(world.quotes["NVDA"], price=290.0, previous_close=200.0)
    world.engine.books["daytrade"].buy("NVDA", 2000, 290.0, "test")
    world.step()
    assert world.engine.quotes["NVDA"].price == 290.0


def test_two_wrong_closing_prices_are_no_split(world):
    """The quotes were right all the time."""
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    shares = book.positions()["XNAS.DE"]["quantity"]
    world.splits["XNAS.DE"] = market_data.unlisted_splits(pd.Series([60, 60, 60, 30, 30], [f"2026-12-{d}" for d in (14, 15, 16, 17, 18)]))
    assert list(world.splits["XNAS.DE"]) == ["2026-12-17"]
    for _ in range(4):
        world.wait(days=1)
        world.step()
    assert book.positions()["XNAS.DE"]["quantity"] == shares


@pytest.mark.parametrize("ratio, price", [(10.0, 6.0), (1.5, 46.0)])
@pytest.mark.parametrize("restarts", [False, True])
def test_a_listed_split_waits_until_the_price_shows_it(world, db, ratio, price, restarts):
    """A euro fund nobody has traded yet: Yahoo lists the split of today, and still shows the old price."""
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    before, shares = world.view()["value"], book.positions()["XNAS.DE"]["quantity"]
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.9}, day="2026-12-16"))
    world.splits["XNAS.DE"] = {"2026-12-17": ratio}
    for days in (1, 1, 3):
        world.wait(days=days)
        world.price("XNAS.DE", 60.0, volume=0.0)
        if restarts:
            world.engine.latest.store()
            world.engine = TradingEngine(db)
            book = world.engine.books["investor"]
        world.step()
        assert world.view()["value"] == pytest.approx(before) and book.positions()["XNAS.DE"]["quantity"] == shares
    db.set("plan:investor", None)
    world.wait(minutes=5)
    world.price("XNAS.DE", price)
    world.step()
    assert book.positions()["XNAS.DE"]["quantity"] == pytest.approx(ratio * shares) and world.view()["value"] == pytest.approx(before - shares * 60 + shares * ratio * price)


def test_a_split_that_showed_early_is_not_waited_for_again(world, db):
    """The new price came the evening before, then the old one again (nobody had traded), and then the new one for good."""
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    before, shares = world.view()["value"], book.positions()["XNAS.DE"]["quantity"]
    world.closed, world.splits["XNAS.DE"] = True, {"2026-12-17": 10.0}
    world.at += pd.Timedelta(hours=8)
    world.price("XNAS.DE", 6.0, traded=False)
    world.step()
    world.closed = False
    for hours, price, volume in ((9, 60.0, 0.0), (1, 6.0, 500.0), (1, 6.0, 500.0)):
        world.wait(hours=hours)
        world.price("XNAS.DE", price, volume=volume)
        world.engine.latest.store()
        world.engine = TradingEngine(db)
        world.step()
        assert world.view()["value"] == pytest.approx(before) and world.engine.books["investor"].positions()["XNAS.DE"]["quantity"] == pytest.approx(10 * shares)
    assert "XNAS.DE" in world.engine.latest.update({"XNAS.DE": replace(world.quotes["XNAS.DE"], time=world.at)})


def test_a_real_jump_is_believed_on_a_computer_that_is_only_on_in_the_evening(world, db):
    world.engine.books["investor"].buy("4GLD.DE", 5000, 120.0, "test")
    world.step()
    world.closed, seen = True, []
    for _ in range(3):
        world.at += pd.Timedelta(hours=24)
        world.price("4GLD.DE", 80.0)
        world.engine = TradingEngine(db)
        world.step()
        seen.append(world.engine.latest.quotes["4GLD.DE"].price)
    assert seen == [120.0, 120.0, 80.0]


def test_a_fund_is_not_bought_at_the_price_from_before_its_split(world, db):
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"4GLD.DE": 0.5}))
    world.splits["4GLD.DE"] = {"2026-12-16": 10.0}
    world.price("4GLD.DE", 120.0, volume=0.0)
    world.step()
    assert not world.engine.books["investor"].positions()
    for hours in (1, 23):                                                        # a new price that has to be confirmed first
        assert not world.engine.books["investor"].positions()
        world.wait(hours=hours)
        world.price("4GLD.DE", 12.0)
        world.step()
    assert world.engine.books["investor"].positions()["4GLD.DE"]["quantity"] == pytest.approx(5000 / 12, rel=0.01)


@pytest.mark.parametrize("ratio, move", [(10, -0.06), (10, 0.06), (5, -0.10), (3, -0.15), (2, -0.22), (3, 0.22)])
def test_the_listed_ratio_replaces_the_one_read_off_the_price(world, db, ratio, move):
    """The price moved as well on the day of the split, so the guess is a little off. Shares sold meanwhile stay sold."""
    db.set("holdings", [{"symbol": "XNAS.DE", "shares": 20.0, "average_cost": 50.0, "since": "2026-12-01"}])
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    shares, price = book.positions()["XNAS.DE"]["quantity"], 60 / ratio * (1 + move)
    world.wait(days=1)
    world.price("XNAS.DE", price)
    world.step()
    world.wait(hours=21)
    world.step()
    assert book.positions()["XNAS.DE"]["quantity"] != pytest.approx(ratio * shares)
    book.sell("XNAS.DE", price, "test", 10.0)
    world.splits["XNAS.DE"] = {"2026-12-17": float(ratio)}
    for _ in range(3):
        world.wait(days=1)
        world.step()
    assert book.positions()["XNAS.DE"]["quantity"] == pytest.approx(ratio * shares - 10)
    assert db.get("holdings")[0]["shares"] == pytest.approx(20 * ratio) and db.get("holdings")[0]["average_cost"] == pytest.approx(50 / ratio)


def test_a_listed_split_on_the_day_of_a_crash_counts_once(world):
    book = world.engine.books["arena_hold_commodities"]
    world.quotes["NGAS.MI"] = replace(world.quotes["XNAS.DE"], symbol="NGAS.MI")
    book.buy("NGAS.MI", 700, 60.0, "test")
    world.step()
    shares = book.positions()["NGAS.MI"]["quantity"]
    world.splits["NGAS.MI"] = {"2026-12-17": 10.0}
    world.wait(days=1)
    world.price("NGAS.MI", 3.9)
    world.step()
    world.wait(hours=21)
    world.step()
    assert book.positions()["NGAS.MI"]["quantity"] == pytest.approx(10 * shares) and world.engine.quotes["NGAS.MI"].price == 3.9


def test_which_splits_are_new():
    change = lambda splits, done, since="2026-12-01": [(d, c) for d, c, _, _ in book_module.new_splits(splits, done, since)]
    assert change({"2026-12-17": 10.0}, {}) == [("2026-12-17", 10.0)] and not change({"2026-12-17": 10.0}, {}, "2026-12-17")
    assert not change({"2026-12-17": 10.0}, {"2026-12-17": 10.0})
    assert change({"2026-12-17": 10.0, "2026-12-18": 10.0}, {}) == [("2026-12-17", 10.0)]                       # listed twice
    assert change({"2026-12-17": 1.05, "2026-12-18": 10.0}, {}) == [("2026-12-17", 1.05), ("2026-12-18", 10.0)]     # two different ones
    assert not change({"2026-12-17": 1.05, "2026-12-18": 10.0}, {"2026-12-17": 1.05, "2026-12-18": 10.0})
    assert change({"2026-12-18": 10.0}, {"2026-12-17": 10.0}) == [("2026-12-18", 1.0)]                              # Yahoo moved it
    assert not change({"2026-12-18": market_data.Guess(11)}, {"2026-12-17": 10.0})                                  # a guess never corrects
    assert change({"2026-12-18": 0.1}, {"2026-12-17": 10.0}) == [("2026-12-18", 0.1)]
    assert change({"2027-01-18": 10.0}, {"2026-12-17": 10.0}) == [("2027-01-18", 10.0)]


def test_a_full_disk_does_not_lose_a_split(world, db, monkeypatch):
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    before = world.view()["value"]
    world.wait(days=1)
    world.price("XNAS.DE", 6.0)
    world.splits["XNAS.DE"] = {"2026-12-17": 10.0}
    keep = Database.set
    monkeypatch.setattr(Database, "set", lambda self, key, value: 1 / 0 if key == latest.STORE else keep(self, key, value))
    with pytest.raises(ZeroDivisionError):
        world.step()
    assert world.view()["value"] == pytest.approx(before)
    monkeypatch.setattr(Database, "set", keep)
    world.step()
    assert world.view()["value"] == pytest.approx(before) and world.engine.quotes["XNAS.DE"].price == 6.0


def test_it_is_said_when_splits_cannot_be_read(world, db):
    """The prices still count, but nothing is traded."""
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    world.wait(days=5)
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={}))
    market_data.splits_and_dividends = lambda symbol: (1 / 0 if symbol == "XNAS.DE" else ({}, {}))
    world.price("XNAS.DE", 57.0)
    world.step()
    assert world.engine.quotes["XNAS.DE"].price == 60.0 and "split" not in world.engine.error
    for _ in range(12):
        world.wait(minutes=6)
        world.step()
    assert world.engine.quotes["XNAS.DE"].price == 57.0 and "Nasdaq 100" in world.engine.error and book.positions()
    market_data.splits_and_dividends = world.events
    world.wait(minutes=6)
    world.step()
    assert not world.engine.error and not book.positions()


def test_a_normal_price_after_a_failure_is_traded_again(world):
    """A symbol nobody holds: its price jumped, the splits could not be read, and then the price was normal again."""
    world.step()
    market_data.splits_and_dividends = lambda symbol: 1 / 0
    world.price("SPY", 300.0)
    world.step()
    market_data.splits_and_dividends = world.events
    world.wait(minutes=6)
    world.price("SPY", 701.0)
    world.step()
    assert world.engine.quotes["SPY"].price == 701.0


def test_an_old_euro_rate_is_said(world):
    world.step()
    rate = world.quotes["EURUSD=X"]
    world.wait(days=5)
    world.quotes["EURUSD=X"] = rate
    world.step()
    assert "euro rate" in world.engine.error


@pytest.mark.parametrize("record", [{}, {"response": []}, {"response": [{}]}, {"response": [{"meta": {"regularMarketPrice": "n/a", "regularMarketTime": 1_797_000_000}}]},
                                    {"response": [{"meta": {"regularMarketPrice": -5, "regularMarketTime": 1_797_000_000}}]}, {"response": [{"meta": {"regularMarketPrice": 5}}]}, {"response": None}])
def test_one_strange_record_does_not_stop_the_others(monkeypatch, record):
    good = {"symbol": "SPY", "response": [{"meta": {"regularMarketPrice": 700.0, "regularMarketTime": 1_797_000_000, "currency": "USD"}}]}
    monkeypatch.setattr(market_data, "_get", lambda path, params: {"spark": {"result": [good, None, {"symbol": "NVDA", **record}]}})
    assert list(market_data.quotes(["SPY", "NVDA"])) == ["SPY"] and market_data.quotes(["SPY"])["SPY"].volume > 0


def test_a_fund_that_was_split_while_the_engine_was_off_for_long(world, db):
    """2 for 1, not listed: after twelve days it could also have been a crash, so the closing prices decide."""
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 5000, 60.0, "test")
    world.step()
    before = world.view()["value"]
    world.engine.latest.store()
    world.wait(days=12)
    world.price("XNAS.DE", 29.0)
    world.engine, world.splits["XNAS.DE"] = TradingEngine(db), market_data.unlisted_splits(pd.Series([60, 60, 60, 30, 29.5, 29], [f"2026-12-{d}" for d in (17, 18, 21, 22, 23, 28)]))
    world.step()
    assert world.view()["value"] == pytest.approx(before - 5000 / 30, rel=0.01) and not book.account["halted"]


def test_your_own_holding_follows_a_split(world, db):
    db.set("holdings", [{"symbol": "XNAS.DE", "shares": 20.0, "average_cost": 50.0}])
    world.engine = TradingEngine(db)
    world.step()
    world.wait(days=1)
    world.splits["XNAS.DE"] = {"2026-12-17": 10.0}
    world.price("XNAS.DE", 6.0)
    for _ in range(3):
        world.step()
    held = db.get("holdings")[0]
    assert (held["shares"], held["average_cost"]) == (200.0, 5.0) and world.engine.quotes["XNAS.DE"].price == 6.0
    assert any("compare it with your broker" in e["text"] for e in db.rows("SELECT text FROM events"))


def test_a_misprint_that_looks_normal_after_a_real_jump_is_not_traded(world, db):
    """The share really doubled, and one quote shows half of it: the price of yesterday."""
    db.set("settings", {"mix": {"trader": {"ai_suppliers": 1.0}}})
    world.step()
    world.engine.latest.quotes["NVDA"] = replace(world.quotes["NVDA"], time=world.at)
    db.set("plan:trader", plan("ai_suppliers", {"NVDA": 0.3}))
    for price in (400.0, 200.0, 400.0, 401.0):
        world.wait(minutes=20)
        world.price("NVDA", price)
        world.step()
    assert not world.engine.books["trader"].positions()
    world.wait(hours=24)
    world.step()
    assert world.engine.books["trader"].positions()["NVDA"]["entry_price"] == pytest.approx(401.0, rel=0.001)


def test_a_price_in_doubt_makes_no_new_peak(world):
    book = world.engine.books["investor"]
    book.buy("XNAS.DE", 9000, 60.0, "test")
    world.step()
    peak = book.account["peak"]
    for minutes, price, higher in ((5, 20.0, False), (5, 75.0, False), (50, 75.0, False), (11, 75.0, True)):
        world.wait(minutes=minutes)
        world.price("XNAS.DE", price)
        world.step()
        assert (book.account["peak"] > peak + 1000) == higher


def after_the_sale(world, book, symbol, hours=5.0):
    """What an account has after everything was sold and Yahoo listed the rest later, looked at several times and after a restart."""
    for _ in range(2):
        world.wait(hours=hours)
        world.engine = TradingEngine(world.engine.db)
        world.step()
    return world.engine.books[book].account["cash"]


@pytest.mark.parametrize("ratio", [1.2, 0.8])
def test_a_small_split_that_is_listed_after_the_sale_is_put_right(world, db, ratio):
    book = world.engine.books["trader"]
    book.buy("NVDA", 4000, 200.0, "test")
    book.buy("NVDA", 0, 200.0, "test", quantity=5.0)
    world.step()
    shares, cash = book.positions()["NVDA"]["quantity"], book.account["cash"]
    world.wait(hours=24)
    book.sell("NVDA", 200.0 / ratio, "rebalance", quantity=5.0)
    book.sell("NVDA", 200.0 / ratio, "signal")
    sold, fees = db.row("SELECT price FROM orders ORDER BY id DESC LIMIT 1")["price"], sum(r["fee"] for r in db.rows("SELECT fee FROM orders WHERE side = 'sell'"))
    world.price("NVDA", 200.0 / ratio)
    world.splits["NVDA"] = {"2026-12-17": ratio}
    assert after_the_sale(world, "trader", "NVDA") == pytest.approx(cash + shares * ratio * sold - fees, abs=0.01)
    trades = db.rows("SELECT * FROM trades ORDER BY id")
    assert sum(t["pnl"] for t in trades) == pytest.approx(book.account["cash"] - 10_000, abs=0.01) and len(trades) == 2
    assert sum(t["quantity"] for t in trades) == pytest.approx(shares * ratio)


def test_shares_put_together_after_most_of_them_were_sold(world):
    """Ten became eight, and nine were sold before Yahoo said so: one too many, which has to be bought back."""
    book = world.engine.books["trader"]
    book.buy("NVDA", 0, 200.0, "test", quantity=10.0)
    world.step()
    cash = book.account["cash"]
    world.wait(hours=24)
    book.sell("NVDA", 250.0, "rebalance", quantity=9.0)
    world.price("NVDA", 250.0)
    world.splits["NVDA"] = {"2026-12-17": 0.8}
    assert after_the_sale(world, "trader", "NVDA") == pytest.approx(cash + 8 * 250.0, abs=3) and not world.engine.books["trader"].positions()


@pytest.mark.parametrize("day, paid", [("2026-12-17", True), ("2026-12-18", False), ("2026-12-16", False)])
def test_a_dividend_that_is_listed_after_the_sale_is_paid(world, day, paid):
    """Bought on the 16th and sold on the 17th: only who holds a share the evening before gets it."""
    book = world.engine.books["arena_stock_momentum"]
    book.buy("NVDA", 4000, 160.0, "test")
    world.step()
    world.wait(hours=24)
    shares = book.sell("NVDA", 160.0, "signal")["quantity"]
    cash = book.account["cash"]
    world.dividends["NVDA"] = {day: 2.0}
    assert after_the_sale(world, "arena_stock_momentum", "NVDA") == pytest.approx(cash + (shares * 2.0 / 1.25 * 0.85 if paid else 0.0))


def test_a_share_bought_again_does_not_change_what_the_first_one_is_owed(world):
    book = world.engine.books["trader"]
    book.buy("NVDA", 2000, 200.0, "test")
    world.step()
    world.wait(hours=24)
    first = book.sell("NVDA", 200.0, "signal")["quantity"]
    world.wait(hours=1)
    book.buy("NVDA", 6000, 200.0, "test")
    cash, shares = book.account["cash"], book.positions()["NVDA"]["quantity"]
    world.dividends["NVDA"] = {"2026-12-17": 2.0}
    assert after_the_sale(world, "trader", "NVDA") == pytest.approx(cash + first * 2.0 * 0.85)
    assert world.engine.books["trader"].positions()["NVDA"]["quantity"] == shares


def test_an_order_does_not_get_a_price_from_before_it_was_given(world, db):
    """Prices from Europe come 15 minutes late, and nobody trades in the past."""
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.5}))
    late = pd.Timedelta(minutes=15)
    def step(price):
        world.price("XNAS.DE", price)
        world.quotes["XNAS.DE"] = replace(world.quotes["XNAS.DE"], time=world.at - late)
        world.step()
        return world.engine.books["investor"].positions().get("XNAS.DE")
    assert step(60.0) is None                                                  # the engine started just now
    world.wait(minutes=16)
    assert step(61.0)["entry_price"] == pytest.approx(61.0, rel=0.001)
    db.set("plan:investor", plan(targets={}, made_at=(world.at - pd.Timedelta(minutes=5)).isoformat()))
    assert step(62.0)
    world.wait(minutes=11)
    world.engine.change_settings(running=False)
    world.engine.change_settings(running=True)
    assert step(62.0)
    world.wait(minutes=16)
    world.engine.resume("investor")
    assert step(63.0)
    world.wait(minutes=16)
    assert step(64.0) is None and db.row("SELECT exit_price FROM trades")["exit_price"] == pytest.approx(64.0, rel=0.001)


def test_a_dividend_is_paid_on_its_day_and_not_before(world):
    book = world.engine.books["trader"]
    book.buy("NVDA", 5000, 200.0, "test")
    world.dividends["NVDA"] = {"2026-12-17": 1.0}
    world.step()
    before = book.account["cash"]
    world.wait(days=1)
    world.step()
    assert book.account["cash"] == pytest.approx(before + 0.85 * book.positions()["NVDA"]["quantity"])


def test_an_older_answer_does_not_replace_a_newer_one(world):
    world.step()
    world.quotes["XNAS.DE"] = replace(world.quotes["XNAS.DE"], price=59.0, time=world.at - pd.Timedelta(minutes=10))
    world.step()
    assert world.engine.quotes["XNAS.DE"].price == 60.0


# ── Restarts ─────────────────────────────────────────────────────────────────
def test_a_restart_without_internet_keeps_the_value(world, db):
    world.engine.books["investor"].buy("XNAS.DE", 9000, 60.0, "test")
    for price in (75, 90, 108, 120):                                         # doubled since it was bought
        world.wait(minutes=5)
        world.price("XNAS.DE", price)
        world.step()
    before = world.view()["value"]
    world.online = False
    world.engine = TradingEngine(db)
    world.step()
    assert "Yahoo does not answer" in world.engine.error
    assert world.view()["value"] == pytest.approx(before) and not world.view()["halted"]
    assert db.rows("SELECT value FROM equity WHERE book = 'investor' ORDER BY time")[-1]["value"] == pytest.approx(before)


def test_without_any_price_nothing_is_recorded_or_stopped(world, db):
    world.engine.books["investor"].buy("XNAS.DE", 9000, 60.0, "test")
    db.run("UPDATE books SET peak = 20000 WHERE name = 'investor'")
    world.online = False
    world.step()
    assert not world.view()["halted"] and not db.rows("SELECT * FROM equity WHERE book IN ('investor', 'total')")


def test_an_old_plan_is_not_traded_after_a_pause(world, db, finished):
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.5}, day="2026-12-01"))
    world.step()
    assert not db.rows("SELECT * FROM orders") and world.engine.planner.due("investor")
    planner_, answers = world.engine.planner, iter([None, None, None, None])
    planner_._decide = lambda book, mix: next(answers)                         # there is no newer one
    for _ in range(2):
        assert planner_.make("investor") is None and not planner_.due("investor")
        world.wait(minutes=21)
        world.step()
    assert not db.rows("SELECT * FROM orders")                                # two weeks old: never
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.5}, day="2026-12-14"))
    world.wait(hours=2)
    planner_.make("investor")                                                 # just woken up: maybe only the network is missing
    world.step()
    assert not db.rows("SELECT * FROM orders")
    world.wait(minutes=21)
    planner_.make("investor")
    world.step()
    assert len(db.rows("SELECT * FROM orders")) == 1                          # one day old, and there is no better one


def test_a_failed_look_for_a_new_plan_does_not_count(world, db):
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.5}, day="2026-12-14"))
    world.engine.planner._decide = lambda book, mix: 1 / 0
    for _ in range(4):
        world.engine.planner.make("investor")
        world.wait(minutes=21)
        world.step()
    assert not db.rows("SELECT * FROM orders") and "ZeroDivisionError" in world.engine.planner.errors["investor"]


# ── Plans ────────────────────────────────────────────────────────────────────
@pytest.fixture
def plans(db, panel, monkeypatch, finished):
    """A planner for the investor account, with made-up prices up to a chosen day."""
    made = Planner(db)
    made.panel = panel
    finished(str(panel["close"].index[-1].date()))
    monkeypatch.setattr(made.prices, "get", lambda market: made.panel)
    monkeypatch.setattr(sessions, "since_close", lambda market, now=None: pd.Timedelta(minutes=10))
    monkeypatch.setattr(STRATEGIES["llm_overseer"], "target_weights", lambda panel: {})
    monkeypatch.setattr(STRATEGIES["llm_overseer"], "signals", lambda panel: pd.DataFrame())
    return made


def test_a_strategy_that_is_only_watched_cannot_block_the_plan(plans, monkeypatch):
    monkeypatch.setattr(STRATEGIES["llm_overseer"], "target_weights", lambda panel: 1 / 0)
    made = plans.make("investor")
    assert made and "llm_overseer" not in made["parts"] and not plans.errors


def test_everything_held_is_in_the_table_of_signals():
    signals = pd.DataFrame({"rank": range(1, 101)}, [f"S{i}" for i in range(100)])
    rows = planner.table(signals, {"S3": 0.05, "S70": 0.05, "GONE": 0.05})
    assert [r["symbol"] for r in rows] == [f"S{i}" for i in range(40)] + ["S70", "GONE"] and rows[-2]["rank"] == 71 and rows[-1]["rank"] is None
    assert planner.table(pd.DataFrame(), {"S3": 0.05}) == [{"symbol": "S3"}] and planner.table(pd.DataFrame()) == []


def test_a_day_that_disappears_does_not_bring_back_an_old_plan(plans, panel):
    first = plans.make("investor")
    plans.settle("investor", first["made_at"], {"XNAS.DE"})
    plans.panel = {k: v.iloc[:-1] for k, v in panel.items()}
    assert plans.make("investor") is None and plans.current("investor")["done"] == ["XNAS.DE"]


def test_a_plan_waits_for_the_missing_closing_prices(plans, panel, monkeypatch):
    late = panel["open"].copy()
    late.iloc[-1, :6] = float("nan")
    plans.panel = {**panel, "open": late}
    assert plans.make("investor") is None and not plans.errors
    monkeypatch.setattr(sessions, "since_close", lambda market, now=None: pd.Timedelta(hours=4))
    assert plans.make("investor")                                            # these will not come any more


def test_a_new_mix_that_fails_is_not_tried_every_20_seconds(plans, monkeypatch):
    plans.make("investor")
    plans.db.set("settings", {"mix": {"investor": {"donchian": 1.0}}})
    assert plans.due("investor")
    monkeypatch.setattr(STRATEGIES["donchian"], "target_weights", lambda panel: 1 / 0)
    assert plans.make("investor") is None and "ZeroDivisionError" in plans.errors["investor"]
    assert not plans.due("investor") and plans.ready("investor") is None       # and the old mix is not traded either
    plans.db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    assert plans.due("investor")


# ── Accounts ─────────────────────────────────────────────────────────────────
def test_one_broken_account_does_not_stop_the_others(world, db, monkeypatch):
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.5}))
    db.set("plan:trader", plan("ai_suppliers", {"NVDA": 0.5}))
    monkeypatch.setattr(world.engine.books["investor"], "rebalance", lambda *a: 1 / 0)
    world.step()
    assert world.engine.books["trader"].positions() and "investor: ZeroDivisionError" in world.engine.error
    world.step()
    assert "investor" in world.engine.error                                  # shown until it works again
    monkeypatch.undo()


def test_the_trades_and_the_note_that_they_were_done_belong_together(world, db, monkeypatch):
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.5}))
    monkeypatch.setattr(world.engine.planner, "settle", lambda *a: 1 / 0)
    world.step()
    assert not db.rows("SELECT * FROM orders") and world.engine.books["investor"].account["cash"] == 10_000


def test_a_company_that_was_taken_over_is_paid_out(world, db):
    book = world.engine.books["trader"]
    book.buy("NVDA", 5000, 200.0, "test")
    world.step()
    world.quotes.pop("NVDA")
    for _ in range(13):
        world.wait(days=1)
        world.step()
    assert book.positions()
    world.wait(days=2)
    world.step()
    assert not book.positions() and db.row("SELECT reason FROM trades")["reason"] == "delisted" and book.account["cash"] > 9_990


def test_a_missing_answer_after_a_holiday_sells_nothing(world, db):
    """Three weeks off, and the first request for one stock fails."""
    book = world.engine.books["trader"]
    book.buy("NVDA", 5000, 200.0, "test")
    world.step()
    world.wait(days=20)
    late, world.engine = world.quotes.pop("NVDA"), TradingEngine(db)
    for _ in range(3):
        world.step()
        world.wait(seconds=20)
    assert book.positions()
    world.quotes["NVDA"] = replace(late, price=240.0, time=world.at)
    world.step()
    assert book.positions() and world.view("trader")["value"] == pytest.approx(11_000, rel=0.01)


def test_an_account_that_cannot_be_valued_says_so(world, db):
    book = world.engine.books["trader"]
    book.buy("NVDA", 5000, 200.0, "test")
    known = world.quotes.pop("NVDA")
    world.step()
    assert "no price yet for NVDA" in world.engine.error
    world.quotes["NVDA"] = known
    world.step()
    assert not world.engine.error


def test_a_purchase_waits_for_the_money_of_a_sale(world, db):
    """Milan has not traded yet: the fund to be sold there pays for the one in Frankfurt."""
    book = world.engine.books["investor"]
    book.buy("SMH.MI", 9500, 80.0, "test")
    world.step()
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.9}))
    world.wait(hours=1)
    world.quotes["SMH.MI"] = replace(world.quotes["SMH.MI"], time=world.at - pd.Timedelta(hours=3))
    world.step()
    assert set(book.positions()) == {"SMH.MI"} and world.engine.planner.current("investor")["done"] == []
    world.wait(minutes=1)
    world.step()
    held = book.positions()
    assert set(held) == {"XNAS.DE"} and held["XNAS.DE"]["quantity"] * 60 > 8_900


def test_a_purchase_waits_after_christmas_too(world, db, finished):
    """On 28 December the last price of Milan is five days old."""
    world.at = pd.Timestamp("2026-12-23 16:25", tz="UTC")
    world.wait(seconds=0)
    book = world.engine.books["investor"]
    book.buy("SMH.MI", 9500, 80.0, "test")
    world.step()
    last = world.quotes["SMH.MI"]
    finished("2026-12-23")
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.9}, day="2026-12-23"))
    world.wait(days=4, hours=16)
    world.quotes["SMH.MI"] = last
    world.step()
    assert set(book.positions()) == {"SMH.MI"}
    world.wait(minutes=6)
    world.step()
    assert set(book.positions()) == {"XNAS.DE"}


def test_a_purchase_does_not_wait_for_a_sale_that_would_be_skipped(world, db):
    book = world.engine.books["investor"]
    book.buy("SMH.MI", 5000, 80.0, "test")                                    # a little more than the plan wants
    world.step()
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"SMH.MI": 0.45, "XNAS.DE": 0.5}))
    world.wait(hours=1)
    world.quotes["SMH.MI"] = replace(world.quotes["SMH.MI"], time=world.at - pd.Timedelta(hours=3))
    world.step()
    assert set(book.positions()) == {"SMH.MI", "XNAS.DE"}


def test_purchases_that_were_stopped_come_after_the_resume(world, db):
    book = world.engine.books["investor"]
    db.set("settings", {"mix": {"investor": {"core_trend": 1.0}}})
    db.set("plan:investor", plan(targets={"XNAS.DE": 0.5}))
    db.run("UPDATE books SET halted = 1 WHERE name = 'investor'")
    world.step()
    assert not book.positions() and world.engine.planner.current("investor")["done"] == []
    book.resume(world.engine.prices("investor"))
    world.step()
    assert set(book.positions()) == {"XNAS.DE"}


# ── Storage ──────────────────────────────────────────────────────────────────
def test_a_transaction_inside_another_belongs_to_it(db):
    with pytest.raises(ZeroDivisionError), db.transaction():
        with db.transaction():
            db.set("a", 1)
        1 / 0
    assert db.get("a") is None
    with db.transaction():
        db.set("a", 2)
    assert db.get("a") == 2


def test_a_failed_commit_does_not_block_the_database(tmp_path):
    first, second = Database(tmp_path / "x.db"), sqlite3.connect(tmp_path / "x.db", timeout=0, isolation_level=None)
    first._db.execute("PRAGMA busy_timeout = 0")
    second.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError), first.transaction():
        first.set("a", 1)
    second.execute("COMMIT")
    with first.transaction():
        first.set("a", 2)
    assert first.get("a") == 2
    first.close(), second.close()


def test_old_values_are_thinned_but_the_first_one_stays(db):
    now = pd.Timestamp.now(tz="UTC").floor("h")
    for age in range(200 * 24):
        for minute in (0, 30):
            db.run("INSERT INTO equity VALUES ('total', ?, ?)", str((now - pd.Timedelta(hours=age, minutes=minute)).isoformat(timespec="seconds")), age + minute / 100)
    first = db.row("SELECT * FROM equity ORDER BY time LIMIT 1")
    db.thin_equity()
    left = pd.Series([r["value"] for r in db.rows("SELECT * FROM equity ORDER BY time")], pd.to_datetime([r["time"] for r in db.rows("SELECT time FROM equity ORDER BY time")]))
    assert db.row("SELECT * FROM equity ORDER BY time LIMIT 1") == first
    assert (left.loc[now - 6 * DAY:].groupby(left.loc[now - 6 * DAY:].index.floor("h")).size().iloc[1:-1] == 2).all()
    middle, old = left.loc[now - 80 * DAY: now - 9 * DAY], left.loc[: now - 92 * DAY].iloc[1:]
    assert middle.index.floor("h").is_unique and old.index.floor("D").is_unique and 100 < len(old) < 112
    size = len(left)
    db.thin_equity()
    assert len(db.rows("SELECT 1 FROM equity")) == size


def test_the_accounts_are_copied_every_day(world, db):
    world.engine.books["investor"].buy("XNAS.DE", 9000, 60.0, "test")
    world.step()
    copies = list((db.path.parent / "backups").iterdir())
    assert len(copies) == 1 and "XNAS.DE" in {p["symbol"] for p in Database(copies[0]).rows("SELECT symbol FROM positions")}


@pytest.mark.parametrize("text, cash", [("5000", 5000), ("", 10_000), ("0", 10_000), ("-5", 10_000), ("inf", 10_000), ("nan", 10_000), ("ten", 10_000)])
def test_an_account_starts_with_money(monkeypatch, text, cash):
    monkeypatch.setenv("SOME_CASH", text)
    assert config._cash("SOME_CASH") == cash


# ── The list of S&P 500 companies ────────────────────────────────────────────
@pytest.fixture
def lists():
    files = {n: (update_members.FOLDER / n).read_bytes() for n in update_members.TABLES}
    return {n: update_members.read(c) for n, c in files.items()}


def changed(lists, rows=lambda t: t, current=lambda t: t):
    return {"sp500_intervals.csv": rows(lists["sp500_intervals.csv"].copy()), "sp500_current.csv": current(lists["sp500_current.csv"].copy())}


def test_only_a_sensible_new_list_is_accepted(lists):
    def swap(table):
        table.loc[table["ticker"] == "AAPL", "end_date"] = "2027-03-22"
        return pd.concat([table, pd.DataFrame([["NEWCO", "New Company", "2027-03-22", ""]], columns=table.columns)])
    new = lambda t: pd.concat([t[t["Symbol"] != "AAPL"], t[t["Symbol"] == "AAPL"].assign(Symbol="NEWCO")])
    wrong = update_members.wrong
    assert wrong(lists, changed(lists, swap, new)) == "" == wrong(lists, lists)
    assert "contradict" in wrong(lists, changed(lists, swap)) and "name 100" in wrong(lists, changed(lists, current=lambda t: t.head(100)))
    assert "other columns" in wrong(lists, changed(lists, current=lambda t: t.rename(columns={"Symbol": "<!DOCTYPE html>"})))
    assert "another past" in wrong(lists, changed(lists, lambda t: t.assign(start_date=t["start_date"].where(t["end_date"] == "", "1999-01-01"))))
    assert "older" in wrong(lists, changed(lists, lambda t: t.assign(start_date=t["start_date"].where(t["start_date"] < "2026-01-01", "2026-01-01"), end_date=t["end_date"].where(t["end_date"] < "2026-01-01", "2026-01-01").where(t["end_date"] != "", ""))))


def test_the_age_of_the_list_is_noticed(monkeypatch):
    monkeypatch.setattr(universe, "newest", lambda: pd.Timestamp("2026-12-21"))
    assert not universe.outdated(pd.Timestamp("2027-03-25")) and universe.outdated(pd.Timestamp("2027-05-01"))


# ── Prices from Yahoo ────────────────────────────────────────────────────────
def bars(closes, first="2026-01-01", volume=1000.0):
    days = pd.bdate_range(first, periods=len(closes))
    return pd.DataFrame({f: pd.Series(closes, days, dtype=float) for f in ("open", "high", "low", "close", "raw_close")}).assign(volume=volume)


@pytest.fixture
def files(tmp_path, monkeypatch):
    """One stored history of 40 days, and what Yahoo answers next."""
    answer = {}
    monkeypatch.setattr(market_data, "DAILY_DIR", tmp_path)
    monkeypatch.setattr(market_data, "fetch_daily", lambda symbol, start="1990": answer["bars"].loc[start:])
    market_data._store(bars(range(100, 140)), tmp_path / "X.parquet")

    def ask(new):
        answer["bars"] = new
        return market_data.daily(["X"], 0)["X"]
    return ask


def test_a_day_yahoo_forgets_is_kept(files):
    assert files(bars(range(100, 139)))["close"].tolist() == list(range(100, 140))
    assert files(bars(range(100, 142)))["close"].tolist() == list(range(100, 142))
    assert len(files(bars([]))) == 42


def test_a_day_yahoo_forgets_is_kept_in_the_new_scale(files):
    after = files(bars([c / 10 for c in range(100, 139)]))
    assert after["close"].tolist() == pytest.approx([c / 10 for c in range(100, 140)]) and after["volume"].iloc[-1] == pytest.approx(10_000)


def test_another_company_with_the_same_ticker_replaces_the_old_one(files):
    assert len(files(bars(range(5, 20), "2026-06-01"))) == 40                # too short to take it for the whole history
    assert len(files(bars(range(5, 40), "2026-06-01"))) == 35


def test_the_history_of_a_company_that_was_taken_over_is_kept(files):
    assert len(files(bars([139.5], "2026-03-09"))) == 41                     # Yahoo has only this one day left
    assert len(files(bars([900.0], "2026-04-01"))) == 41                     # and this belongs to somebody else


def test_a_misprint_yahoo_takes_back_does_not_stay(files):
    closes = [*range(100, 140)]
    closes[-2] = 80
    market_data._store(bars(closes), market_data.DAILY_DIR / "X.parquet")     # the newest price when it was stored
    assert files(bars([*range(100, 138)]))["close"].min() == 100


def test_one_day_at_a_tenth_is_a_misprint_and_not_a_consolidation():
    closes = [*range(100, 140)]
    repaired = market_data.repair(bars([*closes[:30], 13.0, *closes[31:]]))["close"]
    assert repaired.tolist() == [*closes[:30], 129, *closes[31:]]
    assert market_data.repair(bars([10] * 30 + [101] * 9))["close"].tolist() == pytest.approx([101] * 39)


def test_a_crash_with_many_trades_is_no_misprint():
    calm, busy = bars([100] * 30 + [65, 97] + [98] * 5), bars([100] * 30 + [65, 97] + [98] * 5)
    busy.iloc[30, busy.columns.get_loc("volume")] = 20_000
    assert market_data.repair(calm)["close"].min() == 97 and market_data.repair(busy)["close"].min() == 65


def test_a_price_that_triples_with_many_trades_is_no_consolidation():
    calm, busy = bars([10] * 30 + [35] * 5), bars([10] * 30 + [35] * 5)
    busy.iloc[30:, busy.columns.get_loc("volume")] = 50_000
    assert market_data.repair(calm)["close"].iloc[0] == 35 and market_data.repair(busy)["close"].iloc[0] == 10


def test_the_newest_price_of_a_euro_fund_has_to_be_confirmed(monkeypatch):
    def chart_of(closes):
        stamps = [int((d + pd.Timedelta(hours=8)).timestamp()) for d in pd.bdate_range("2026-01-05", periods=len(closes))]
        return {"chart": {"result": [{"meta": {"gmtoffset": 3600}, "timestamp": stamps, "indicators": {"quote": [{f: closes for f in market_data.FIELDS}]}}]}}
    answer = {}
    monkeypatch.setattr(market_data, "chart", lambda symbol, **k: chart_of(answer["closes"]))
    answer["closes"] = [10.0, 10.1, 10.2, 6.0]
    assert len(market_data.fetch_daily("X.DE")) == 3 and len(market_data.fetch_daily("X")) == 4
    answer["closes"] = [10.0, 10.1, 10.2, 6.0, 6.1]                          # it was true
    assert market_data.fetch_daily("X.DE")["close"].tolist() == [10.0, 10.1, 10.2, 6.0, 6.1]
    answer["closes"] = [10.0, 10.1, 10.2, 5.0, 5.1]                          # half the price for good: a split that is not listed
    assert market_data.fetch_daily("X.DE")["close"].tolist() == [5.0, 5.05, 5.1, 5.0, 5.1]
    assert market_data.fetch_daily("X.DE")["volume"].tolist() == pytest.approx([20.0, 20.2, 20.4, 5.0, 5.1])       # here also 10 to 5.1
    assert market_data.fetch_daily("X")["close"].tolist() == [10.0, 10.1, 10.2, 5.0, 5.1]


def test_a_web_page_instead_of_prices_is_an_error_not_a_crash(monkeypatch):
    class Page:
        status_code = 200

        def json(self):
            raise ValueError("<!DOCTYPE html>")
    asked = []
    monkeypatch.setattr(market_data._client, "get", lambda url, params: asked.append(url) or Page())
    with pytest.raises(DataError, match="unreadable"):
        market_data._get("/x", {})
    assert len(asked) == 4


def test_a_quote_in_another_currency_is_ignored():
    meta = {"regularMarketPrice": 70.0, "regularMarketTime": 1_797_000_000, "currency": "USD"}
    assert market_data._quote("XNAS.DE", {"response": [{"meta": meta}]}) is None and market_data._quote("NVDA", {"response": [{"meta": meta}]}).price == 70.0


# ── Holidays ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("last, market, month, week", [
    ("2026-12-30", "funds", True, True), ("2026-12-30", "stocks", False, False),      # Frankfurt is closed on New Year's Eve
    ("2026-12-23", "funds", False, True), ("2026-12-23", "stocks", False, False),     # and on Christmas Eve
    ("2026-12-24", "stocks", False, True), ("2027-03-25", "stocks", False, True),     # before Good Friday
    ("2024-03-28", "funds", True, True), ("2024-03-28", "stocks", True, True), ("2021-05-28", "stocks", True, True), ("2021-05-28", "funds", False, True),
    ("2026-12-28", "funds", False, False)])
def test_the_last_trading_day_is_known_that_evening(last, market, month, week):
    from engine.strategies.base import month_ends, week_ends
    days = pd.bdate_range(end=last, periods=40)
    assert (month_ends(days, market)[-1], week_ends(days, market)[-1]) == (month, week)


def test_the_same_holidays_as_the_day_trader():
    from skill import entry
    assert {str(d) for y in (2026, 2027) for d in holidays.new_york(y)} == set(entry.NYSE_HOLIDAYS)
