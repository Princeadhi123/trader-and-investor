"""The backup for US prices. Its answers here have the form that Alpaca's documentation describes."""
import json

import httpx
import pandas as pd
import pytest

from engine import alpaca, config, holidays, latest, market_data
from engine.market_data import DataError
from tests.test_failures import plan, world                          # noqa: F401

NOON = pd.Timestamp("2026-12-16 17:00", tz="UTC")


def snapshot(price, time="2026-12-16T16:59:58.123456789Z", before=100.0):
    return {"latestTrade": {"t": time, "x": "V", "p": price, "s": 100, "c": ["@"], "i": 1, "z": "C"},
            "dailyBar": {"t": "2026-12-16T05:00:00Z", "o": 1, "h": 1, "l": 1, "c": price, "v": 5000, "n": 9, "vw": 1},
            "prevDailyBar": {"t": "2026-12-15T05:00:00Z", "o": 1, "h": 1, "l": 1, "c": before, "v": 5000, "n": 9, "vw": 1}}


class Server:
    def __init__(self, monkeypatch):
        self.stocks, self.actions, self.status, self.asked, self.unknown = {}, {}, 200, [], set()
        monkeypatch.setattr(config, "ALPACA_KEY_ID", "test-id")
        monkeypatch.setattr(config, "ALPACA_SECRET_KEY", "test-secret")
        monkeypatch.setattr(alpaca, "_client", httpx.Client(transport=httpx.MockTransport(self.answer)))
        for name, value in (("_quiet_until", 0.0), ("_refused", False), ("_unknown", set())):
            monkeypatch.setattr(alpaca, name, value)

    def answer(self, request):
        assert request.url.host == "data.alpaca.markets" and request.method == "GET"
        assert request.headers["APCA-API-KEY-ID"] == "test-id" and "test-secret" not in str(request.url)
        names = request.url.params["symbols"].split(",")
        self.asked.append(names)
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "no"})
        if self.unknown & set(names):
            return httpx.Response(400, json={"message": "invalid symbol"})
        if request.url.path == "/v1/corporate-actions":
            return httpx.Response(200, json={"corporate_actions": self.actions, "next_page_token": None})
        assert request.url.path == "/v2/stocks/snapshots" and request.url.params["feed"] == "iex"
        return httpx.Response(200, content=json.dumps({s: self.stocks[s] for s in names if s in self.stocks}))


@pytest.fixture
def server(monkeypatch):
    return Server(monkeypatch)


@pytest.fixture
def noon(monkeypatch):
    class Clock(pd.Timestamp):
        @classmethod
        def now(cls, tz=None):
            return NOON.tz_convert(tz) if tz else NOON.tz_localize(None)
    monkeypatch.setattr(pd, "Timestamp", Clock)


# ── Reading its answers ──────────────────────────────────────────────────────
def test_stocks_and_etfs_are_read_and_nothing_else_is_asked(server, noon):
    server.stocks = {"SPY": snapshot(700.5), "BRK.B": snapshot(500.0)}
    found = alpaca.quotes(["SPY", "BRK.B", "XNAS.DE", "SMH.MI", "EURUSD=X", "GONE"])
    assert set(found) == {"SPY", "BRK.B"} and server.asked == [["BRK.B", "GONE", "SPY"]]
    spy = found["SPY"]
    assert (spy.price, spy.previous_close, spy.currency, spy.source, spy.volume) == (700.5, 100.0, "USD", "Alpaca", 5000)
    assert spy.session == (pd.Timestamp("2026-12-16 14:30", tz="UTC"), pd.Timestamp("2026-12-16 21:00", tz="UTC"))


@pytest.mark.parametrize("record", [
    snapshot(10.0, "2026-12-16T13:00:00Z"), snapshot(10.0, "2026-12-15T21:00:00Z"), snapshot(10.0, "2026-12-24T18:30:00Z"),     # outside regular hours
    snapshot(0), snapshot("x"), snapshot(None), {}, {"latestTrade": None}, None, [], {"latestTrade": {"p": 5.0}}])
def test_what_cannot_be_a_price_is_left_out(server, noon, record):
    server.stocks = {"SPY": record, "QQQ": snapshot(600.0)}
    assert list(alpaca.quotes(["SPY", "QQQ"])) == ["QQQ"]


def test_an_unknown_symbol_does_not_stop_the_others(server, noon):
    server.stocks, server.unknown = {f"S{i}": snapshot(10.0) for i in range(99)}, {"S7"}
    names = [f"S{i}" for i in range(99)]
    assert len(alpaca.quotes(names)) == 98 and len(server.asked) < 20
    server.asked.clear()
    assert len(alpaca.quotes(names)) == 98 and len(server.asked) == 1


@pytest.mark.parametrize("status, state", [(401, "refused"), (403, "refused"), (429, "ready"), (500, "ready")])
def test_after_a_refusal_it_is_left_alone_for_a_while(server, noon, status, state):
    server.status = status
    assert alpaca.quotes(["SPY"]) == {} and alpaca.quotes(["SPY"]) == {} and len(server.asked) == 1
    assert alpaca.state() == state


def test_without_keys_nothing_is_asked(server, monkeypatch):
    monkeypatch.setattr(config, "ALPACA_SECRET_KEY", "")
    assert alpaca.quotes(["SPY"]) == {} and alpaca.state() == "off" and not server.asked
    with pytest.raises(DataError):
        alpaca.splits_and_dividends("SPY")


def test_the_same_short_days_as_the_day_trader():
    from skill import check
    days = [d for d in pd.date_range("2026-01-01", "2027-12-31") if holidays.is_open(d, "stocks")]
    assert {str(d.date()) for d in days if holidays.new_york_closes(d) == 13} == {d for d in check.NYSE_EARLY_CLOSE if d[:4] in ("2026", "2027")}


def test_splits_and_dividends_in_yahoos_form(server):
    row = {"symbol": "NVDA", "process_date": "2026-06-10"}
    server.actions = {"forward_splits": [{**row, "ex_date": "2026-06-10", "old_rate": 1, "new_rate": 10}],
                      "reverse_splits": [{**row, "symbol": "OTHER", "ex_date": "2026-07-01", "old_rate": 50, "new_rate": 1}],
                      "cash_dividends": [{**row, "ex_date": "2026-03-01", "rate": 0.4}, {**row, "ex_date": "2026-09-01", "rate": 0.01},
                                         {**row, "ex_date": "2026-09-01", "rate": 0.5, "special": True}]}
    assert alpaca.splits_and_dividends("NVDA") == ({"2026-06-10": 10.0}, {"2026-09-01": pytest.approx(0.51)})
    server.actions = {}
    assert alpaca.splits_and_dividends("NVDA") == ({}, {})
    for broken in ({"forward_splits": [{**row, "ex_date": "2026-06-10"}]}, {"forward_splits": [{**row, "ex_date": "2026-06-10", "old_rate": 0, "new_rate": 1}]}, None):
        server.actions = broken
        with pytest.raises(DataError):
            alpaca.splits_and_dividends("NVDA")


# ── When it is used ──────────────────────────────────────────────────────────
def test_only_what_yahoo_leaves_open_is_asked(server, noon, monkeypatch):
    yahoo = market_data.Quote("SPY", 700.0, NOON, 699.0, "USD", None)
    monkeypatch.setattr(market_data, "yahoo_quotes", lambda symbols: {"SPY": yahoo})
    server.stocks = {"SPY": snapshot(1.0), "QQQ": snapshot(600.0)}
    found = market_data.quotes(s for s in ["SPY", "QQQ", "XNAS.DE"])
    assert found["SPY"] is yahoo and found["QQQ"].price == 600.0 and server.asked == [["QQQ"]]


def test_splits_come_from_the_backup_only_if_yahoo_is_silent(server, monkeypatch):
    server.actions = {"forward_splits": [{"symbol": "NVDA", "ex_date": "2026-12-01", "old_rate": 1, "new_rate": 2}]}
    monkeypatch.setattr(market_data, "yahoo_events", lambda symbol: ({}, {}))
    assert market_data.splits_and_dividends("NVDA") == ({}, {})
    def silent(symbol):
        raise DataError("no answer")
    monkeypatch.setattr(market_data, "yahoo_events", silent)
    assert market_data.splits_and_dividends("NVDA") == ({"2026-12-01": 2.0}, {})
    with pytest.raises(DataError):
        market_data.splits_and_dividends("XNAS.DE")


def test_us_plans_are_still_traded_while_yahoo_is_down(server, world, db, monkeypatch):    # noqa: F811
    """What is held is sold, what is planned is bought, and Europe waits."""
    trader, investor = world.engine.books["trader"], world.engine.books["investor"]
    db.set("settings", {"mix": {"trader": {"ai_suppliers": 1.0}, "investor": {"core_trend": 1.0}}})
    trader.buy("NVDA", 4000, 200.0, "test")
    investor.buy("XNAS.DE", 4000, 60.0, "test")
    world.step()
    world.wait(hours=24)
    db.set("plan:trader", plan("ai_suppliers", {"SPY": 0.5}))
    db.set("plan:investor", plan(targets={}))
    monkeypatch.setattr(market_data, "yahoo_quotes", lambda symbols: {})
    monkeypatch.setattr(market_data, "yahoo_events", world.events)
    monkeypatch.setattr(market_data, "quotes", QUOTES)
    monkeypatch.setattr(market_data, "splits_and_dividends", EVENTS)
    world.online = False
    server.stocks = {"NVDA": snapshot(210.0, world.at.isoformat()), "SPY": snapshot(701.0, world.at.isoformat())}
    world.step()
    held = trader.positions()
    assert list(held) == ["SPY"] and held["SPY"]["entry_price"] == pytest.approx(701.0, rel=0.001)
    assert db.row("SELECT exit_price FROM trades")["exit_price"] == pytest.approx(210.0, rel=0.001)
    assert list(investor.positions()) == ["XNAS.DE"] and "Alpaca" in world.engine.error


def test_a_misprint_is_replaced_by_the_price_of_the_backup(server, world, db):    # noqa: F811
    trader = world.engine.books["trader"]
    trader.buy("NVDA", 4000, 200.0, "test")
    world.step()
    db.set("settings", {"mix": {"trader": {"ai_suppliers": 1.0}}})
    db.set("plan:trader", plan("ai_suppliers", {}))
    world.wait(minutes=5)
    world.price("NVDA", 20.0)
    server.stocks = {"NVDA": snapshot(202.0, (world.at - pd.Timedelta(seconds=30)).isoformat())}
    world.step()
    assert not trader.positions() and db.row("SELECT exit_price FROM trades")["exit_price"] == pytest.approx(202.0, rel=0.001)
    assert not world.engine.latest._doubts


@pytest.mark.parametrize("price, minutes", [(90.0, 0), (201.0, 10)])       # just as strange, or from before the jump
def test_the_backup_explains_nothing_when_it_shows_the_jump_too_or_is_old(server, world, db, price, minutes):    # noqa: F811
    trader = world.engine.books["trader"]
    trader.buy("NVDA", 4000, 200.0, "test")
    world.step()
    db.set("settings", {"mix": {"trader": {"ai_suppliers": 1.0}}})
    db.set("plan:trader", plan("ai_suppliers", {}))
    world.wait(minutes=20)
    world.price("NVDA", 90.0)
    server.stocks = {"NVDA": snapshot(price, (world.at - pd.Timedelta(minutes=minutes)).isoformat())}
    world.step()
    assert trader.positions() and world.engine.quotes["NVDA"].price == 200.0 and "NVDA" in world.engine.latest._doubts


QUOTES, EVENTS = market_data.quotes, market_data.splits_and_dividends
