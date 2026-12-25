"""Cash, shares and profits have to add up, whatever happens."""
import json

import numpy as np
import pandas as pd
import pytest

from engine import config, costs, simulator
from engine.book import Book
from engine.db import Database

PRICES = {"XNAS.DE": 60.0, "SMH.MI": 80.0, "4GLD.DE": 120.0}


def test_buying_and_selling_leaves_only_the_costs(db):
    book = Book(db, "investor")
    bought = book.buy("XNAS.DE", 3000, 60, "test")
    sold = book.sell("XNAS.DE", 60, "test")
    trade = db.row("SELECT * FROM trades")
    assert bought["quantity"] * bought["price"] == pytest.approx(3000, abs=0.01)
    assert book.account["cash"] == pytest.approx(10_000 + sold["pnl"])
    assert trade["pnl"] == pytest.approx(sold["pnl"]) and trade["pnl"] < 0
    assert -trade["pnl"] == pytest.approx(2 * 1.5 + bought["quantity"] * 60 * 0.001, abs=0.1)


def test_whole_shares_if_fractions_are_switched_off(db, monkeypatch):
    monkeypatch.setattr(config, "FRACTIONAL_EU", False)
    assert Book(db, "investor").buy("XNAS.DE", 3000, 60, "test")["quantity"] == 49


def test_never_spends_more_than_the_cash(db):
    book = Book(db, "trader")
    book.buy("NVDA", 1e9, 200, "test")
    assert 0 <= book.account["cash"] < 100
    assert book.buy("AMD", 0, 100, "test", quantity=50) is None


def test_selling_part_splits_fees_and_profit(db):
    book = Book(db, "investor")
    book.buy("SMH.MI", 8000, 80, "test")
    total = sum(book.sell("SMH.MI", 90, "x", quantity=q)["pnl"] for q in (30, 40)) + book.sell("SMH.MI", 90, "x")["pnl"]
    assert book.account["cash"] == pytest.approx(10_000 + total)
    assert not book.positions()


def test_a_crash_inside_a_trade_changes_nothing(db, monkeypatch):
    book = Book(db, "investor")
    monkeypatch.setattr(book, "_log", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        book.buy("XNAS.DE", 3000, 60, "test")
    assert book.account["cash"] == 10_000 and not book.positions()


def test_rebalance_sells_first_and_settles_each_symbol_once(db):
    book = Book(db, "investor")
    first = book.rebalance({"XNAS.DE": 0.49, "SMH.MI": 0.49}, PRICES, PRICES, {}, set())
    assert first == {"XNAS.DE", "SMH.MI"}
    # Moves everything into gold: only possible if the sales come first
    second = book.rebalance({"4GLD.DE": 0.98}, PRICES, PRICES, {"4GLD.DE": "Strongest Markets"}, set())
    held = book.positions()
    assert set(held) == {"4GLD.DE"} and second == set(PRICES)
    assert held["4GLD.DE"]["strategy"] == "Strongest Markets"
    assert held["4GLD.DE"]["quantity"] * 120 > 9000
    assert book.rebalance({"4GLD.DE": 0.98}, PRICES, PRICES, {}, second) == set()


def test_a_closed_market_is_not_traded(db):
    book = Book(db, "investor")
    done = book.rebalance({"XNAS.DE": 0.4, "SMH.MI": 0.4}, {"XNAS.DE": 60.0}, PRICES, {}, set())
    assert done == {"XNAS.DE"} and set(book.positions()) == {"XNAS.DE"}


def test_drawdown_stops_buying_but_not_selling(db):
    book = Book(db, "investor")
    book.buy("XNAS.DE", 9000, 60, "test")
    book.mark({"XNAS.DE": 30.0}, 35)
    assert book.account["halted"] and book.buy("SMH.MI", 500, 80, "test") is None
    assert book.sell("XNAS.DE", 30, "test")
    book.resume({})
    assert book.buy("SMH.MI", 500, 80, "test")


def test_a_split_keeps_the_value(db):
    book = Book(db, "trader")
    book.buy("NVDA", 5000, 1000, "test", stop=900, target=1200)
    before = book.positions()["NVDA"]
    for _ in range(2):                                                         # the second time it is already known
        book.apply_splits("NVDA", {"2099-01-05": 10.0, "2001-01-01": 4.0})
    after = book.positions()["NVDA"]
    assert after["quantity"] == pytest.approx(before["quantity"] * 10) and after["entry_price"] == pytest.approx(before["entry_price"] / 10)
    assert (after["stop"], after["target"]) == (90, 120)


def test_dividends_are_paid_once_and_less_us_tax(db):
    trader, investor = Book(db, "trader"), Book(db, "investor")
    trader.buy("XOM", 1000, 100, "test"), investor.buy("EXSA.DE", 1000, 50, "test")
    before, shares = trader.account["cash"], trader.positions()["XOM"]["quantity"]
    for _ in range(2):                                                         # the second time it is already known
        trader.pay_dividends("XOM", {"2099-02-10": 1.0, "2001-02-10": 1.0})    # the old one was before the purchase
    assert trader.account["cash"] == pytest.approx(before + shares * 0.85)
    before, shares = investor.account["cash"], investor.positions()["EXSA.DE"]["quantity"]
    investor.pay_dividends("EXSA.DE", {"2099-02-10": 0.2})
    assert investor.account["cash"] == pytest.approx(before + shares * 0.2)
    assert [o["side"] for o in db.rows("SELECT side FROM orders ORDER BY id")] == ["buy", "buy", "dividend", "dividend"]
    trader.pay_dividends("JPM", {"2099-02-10": 1.0})                           # not held: nothing happens
    assert len(db.rows("SELECT * FROM orders")) == 4


def test_books_survive_a_restart(tmp_path):
    first = Database(tmp_path / "a.db")
    Book(first, "investor").buy("XNAS.DE", 3000, 60, "test")
    first.close()
    again = Book(Database(tmp_path / "a.db"), "investor")
    assert set(again.positions()) == {"XNAS.DE"} and again.account["cash"] < 7_100


def test_commissions():
    assert costs.commission("XNAS.DE", 1000, 60) == 1.25                       # the minimum
    assert costs.commission("XNAS.DE", 10_000, 60) == pytest.approx(5.0)
    assert costs.commission("NVDA", 10_000, 200, converts=False) == 1.0
    assert costs.commission("NVDA", 10_000, 200) == pytest.approx(4.0)         # plus 0.03% for changing euros into dollars


# ── Simulator ────────────────────────────────────────────────────────────────
def test_simulator_trades_at_the_next_open(panel):
    symbol, days = "XNAS.DE", panel["close"].index
    weights = pd.DataFrame(0.0, days, [symbol])
    weights.iloc[300:] = 0.98
    result = simulator.simulate(weights, panel, cost_scale=0)
    assert (result.equity.iloc[:301] == 10_000).all()                          # decided at close 300, bought at open 301
    opened, end = panel["open"].at[days[301], symbol], panel["close"][symbol].iloc[-1]
    assert result.equity.iloc[-1] == pytest.approx(10_000 * (0.02 + 0.98 * end / opened), rel=0.02)


def test_simulator_and_costs(panel):
    weights = pd.DataFrame(np.random.default_rng(3).dirichlet(np.ones(18), 1500) * 0.98, panel["close"].index, panel["close"].columns)
    free, real = (simulator.simulate(weights, panel, cost_scale=c) for c in (0, 1))
    assert real.costs > 0 and real.equity.iloc[-1] < free.equity.iloc[-1]
    assert (real.exposure <= 1).all() and (real.exposure >= 0).all()


def test_live_rebalance_and_simulator_agree(db, panel):
    """The same targets lead to the same holdings in the backtest and on the paper account."""
    day = panel["close"].index[-1]
    targets = {"XNAS.DE": 0.3, "4GLD.DE": 0.25, "SXR8.DE": 0.2}
    weights = pd.DataFrame(targets, index=panel["close"].index)
    result = simulator.simulate(weights, panel, day, day)
    opens = panel["open"].loc[day].to_dict()
    book = Book(db, "investor")
    book.rebalance(targets, opens, opens, {}, set())
    for symbol, weight in result.holdings.items():
        assert book.positions()[symbol]["quantity"] * panel["close"].at[day, symbol] / result.equity.iloc[-1] == pytest.approx(weight, rel=0.01)
