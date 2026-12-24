"""The side-by-side accounts: same start, same rules, all in euros, and never mixed up with the others."""
from dataclasses import replace

import pandas as pd
import pytest

from engine import arena, instruments, market_data, planner, sessions
from engine.book import BOOKS, MAIN, Book
from engine.market_data import DataError, Quote
from engine.planner import Planner, Prices
from engine.strategies import STRATEGIES
from engine.trading_engine import TradingEngine

RATE = 1.25


def plan(strategy: str, targets: dict, made_at: str = "2026-01-01T00:00:00+00:00") -> dict:
    return {"day": "2026-12-23", "mix": {strategy: 1.0}, "made_at": made_at, "done": [], "signals": {}, "targets": targets, "parts": {strategy: targets}}


@pytest.fixture
def engine(db, monkeypatch, finished):
    finished("2026-12-23")
    engine, now = TradingEngine(db), pd.Timestamp.now(tz="UTC")
    hours = (now - pd.Timedelta(hours=1), now + pd.Timedelta(hours=1))
    known = {s: Quote(s, p, now, p, "", hours, 1000.0) for s, p in {"XNAS.DE": 60.0, "SMH.MI": 80.0, "SPY": 700.0, "NVDA": 200.0, "4GLD.DE": 120.0, "EURUSD=X": RATE}.items()}
    monkeypatch.setattr(market_data, "quotes", lambda symbols: {s: known[s] for s in symbols if s in known})
    monkeypatch.setattr(market_data, "splits_and_dividends", lambda symbol: ({}, {}))
    engine.known = known
    return engine


def test_every_contestant_starts_equal_and_has_a_twin_without_ai():
    for market in arena.MARKETS:
        roles = [c.role for c in arena.CONTESTANTS if c.market == market]
        assert "ai" in roles and "rule" in roles and roles.count("hold") == 1
    for name, c in arena.ACCOUNTS.items():
        info = BOOKS[name]
        assert (info.currency, info.start_cash, info.practice) == ("EUR", 10_000, True) and name not in MAIN
        assert STRATEGIES[c.strategy].uses_ai == (c.role == "ai")


def test_us_stocks_are_bought_in_euros_at_the_current_rate(engine, db):
    db.set("plan:arena_stock_ranker", plan("stock_ranker", {"NVDA": 0.5}))
    engine.tick()
    held = engine.books["arena_stock_ranker"].positions()["NVDA"]
    assert held["entry_price"] == pytest.approx(200 / RATE * 1.0003) and held["quantity"] * 200 / RATE == pytest.approx(5000, rel=0.01)
    assert held["fees"] == pytest.approx(0.9 + 5000 * 0.0003, rel=0.01)                    # $1 minimum plus changing the money
    view = engine.book_view("arena_stock_ranker")
    assert view["positions"][0]["currency"] == "EUR" and 9_990 < view["value"] < 10_000


def test_a_share_class_with_a_dot_is_a_us_stock(engine, db):
    assert [instruments.is_us(s) for s in ("BRK.B", "F", "NVDA", "XNAS.DE", "SMH.MI")] == [True, True, True, False, False]
    assert instruments.display_name("BRK.B") == "Berkshire Hathaway"
    engine.known["BRK.B"] = replace(engine.known["NVDA"], symbol="BRK.B", price=500.0, previous_close=495.0)
    db.set("plan:arena_stock_ranker", plan("stock_ranker", {"BRK.B": 0.5}))
    engine.tick()
    assert engine.books["arena_stock_ranker"].positions()["BRK.B"]["entry_price"] == pytest.approx(500 / RATE * 1.0003)


def test_nothing_american_is_traded_while_the_rate_is_unknown(engine, db):
    del engine.known["EURUSD=X"]
    db.set("plan:arena_stock_ranker", plan("stock_ranker", {"NVDA": 0.5}))
    db.set("plan:arena_trend_rule", plan("trend_rule", {"XNAS.DE": 0.5}))
    engine.tick()
    assert not engine.books["arena_stock_ranker"].positions() and engine.books["arena_trend_rule"].positions()
    assert engine.planner.current("arena_stock_ranker")["done"] == []                     # tried again later


def test_the_arena_leaves_the_real_accounts_and_the_news_alone(engine, db):
    db.set("plan:arena_trend_rule", plan("trend_rule", {"XNAS.DE": 0.5}))
    engine.tick()
    assert db.rows("SELECT * FROM orders WHERE book = 'arena_trend_rule'") and not db.rows("SELECT * FROM events WHERE kind = 'trade'")
    assert engine.total({n: engine.books[n].value(engine.prices(n)) for n in MAIN}) == pytest.approx(10_000 + 10_000 / RATE)
    names = {r["book"] for r in db.rows("SELECT DISTINCT book FROM equity")}
    assert names == {*MAIN, "total", *arena.ACCOUNTS}


def test_a_big_loss_does_not_stop_a_contestant(engine, db):
    db.set("plan:arena_trend_rule", plan("trend_rule", {"XNAS.DE": 0.9}))
    engine.tick()
    for price in (50, 40, 32, 25, 20, 16, 13, 10, 8, 6):
        old = engine.known["XNAS.DE"]
        engine.known["XNAS.DE"] = replace(old, price=price, time=old.time + pd.Timedelta(seconds=1), volume=1000)
        engine._arena_done = engine._arena_recorded = 0.0
        engine.tick()
    assert engine.book_view("arena_trend_rule")["pnl_pct"] < -70 and not engine.books["arena_trend_rule"].account["halted"]


def test_switched_off_the_arena_stands_still(engine, db):
    db.set("plan:arena_trend_rule", plan("trend_rule", {"XNAS.DE": 0.5}))
    engine.change_settings(arena=False)
    engine.tick()
    assert not db.rows("SELECT * FROM orders")


def test_splits_and_dividends_reach_every_account_that_holds_the_stock(engine, db, monkeypatch):
    names = ("arena_stock_ranker", "arena_stock_momentum", "trader")
    for name in names:
        engine.books[name].buy("NVDA", 5000, 160.0, "test")
    asked, later = [], engine.known["NVDA"].time + pd.Timedelta(days=4)
    split, payday = (str((later - pd.Timedelta(days=d)).date()) for d in (2, 1))
    monkeypatch.setattr(market_data, "splits_and_dividends", lambda symbol: asked.append(symbol) or ({split: 10.0}, {payday: 0.5}))
    before = {n: (engine.books[n].positions()["NVDA"]["quantity"], engine.books[n].account["cash"]) for n in names}
    nvda = {"NVDA": replace(engine.known["NVDA"], price=20.0, time=later)}
    assert not engine.latest.update(nvda)                                      # the euro rate is not known yet
    assert "NVDA" in engine.latest.update({**nvda, "EURUSD=X": engine.known["EURUSD=X"]})
    asked.clear()
    assert "NVDA" in engine.latest.update(nvda) and not asked                  # once a day is enough
    for name, (quantity, cash) in before.items():
        book, rate = engine.books[name], 1.0 if name == "trader" else RATE
        assert book.positions()["NVDA"]["quantity"] == pytest.approx(10 * quantity)
        assert book.account["cash"] == pytest.approx(cash + 10 * quantity * 0.5 / rate * 0.85)      # in the account's own money, less tax


# ── Prices shared by all plans ───────────────────────────────────────────────
@pytest.fixture
def market(monkeypatch, panel):
    """The funds' market with a clock and a list of what was downloaded."""
    class Market:
        last, needed, loads = panel["close"].index[-1], panel["close"].index[-1], []
    monkeypatch.setitem(planner.LOAD, "funds", lambda age: Market.loads.append(age) or {k: v.loc[:Market.last] for k, v in panel.items()})
    monkeypatch.setattr(sessions, "last_finished_day", lambda name, now=None: Market.needed)
    monkeypatch.setattr(market_data, "daily", lambda symbols, age: {s: panel["close"][[s]].loc[:Market.last] for s in symbols})
    return Market


def test_prices_are_loaded_once_for_all_accounts(market):
    prices = Prices()
    assert prices.get("funds") is prices.get("funds") and market.loads == [12]


def test_a_holiday_does_not_download_everything_again(market):
    market.needed = market.last + pd.Timedelta(days=1)                        # no exchange was open that day
    prices = Prices()
    prices.get("funds")
    prices._stored["funds"] = (prices._stored["funds"][0] - pd.Timedelta(hours=1), prices._stored["funds"][1])
    prices.get("funds")
    assert market.loads == [12]


def test_new_prices_are_fetched_when_they_are_out(market, panel):
    market.last = panel["close"].index[-2]
    prices = Prices()
    old = prices.get("funds")
    market.last = market.needed
    prices._stored["funds"] = (prices._stored["funds"][0] - pd.Timedelta(hours=1), old)
    assert prices.get("funds")["close"].index[-1] == market.needed and market.loads == [12, 0.3]


def test_plans_of_the_arena(db, market):
    made = Planner(db)
    assert made.make("arena_trend_rule")["mix"] == {"trend_rule": 1.0} and made.make("arena_hold_funds")
    assert not made.due("arena_trend_rule") and made.make("arena_trend_rule") is None                     # nothing new until the next close
    assert len(market.loads) == 1 and sum(made.current("arena_hold_funds")["targets"].values()) == pytest.approx(0.98)
