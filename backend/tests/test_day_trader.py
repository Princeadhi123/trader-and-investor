"""The day trader's chain, with made-up bars and no network."""
import datetime as dt
import json

import pandas as pd
import pytest

from engine import day_trader, intraday, market_data
from engine.book import Book
from engine.day_trader import DayTrader
from engine.market_data import Quote

DAY = dt.date(2026, 12, 18)
START = dt.datetime(2026, 12, 18, 14, 30)                  # 9:30 in New York, in UTC
HOURS = tuple(pd.Timestamp(START, tz="UTC") + pd.Timedelta(hours=h) for h in (0, 6.5))


def yahoo(closes, now):
    stamps = [int((START + dt.timedelta(minutes=5 * i) - dt.datetime(1970, 1, 1)).total_seconds()) for i in range(len(closes))]
    return {"chart": {"result": [{"meta": {"symbol": "TEST", "regularMarketPrice": closes[-1], "gmtoffset": -18000, "exchangeTimezoneName": "America/New_York"},
            "timestamp": stamps, "indicators": {"quote": [{"open": closes, "high": [c + 0.2 for c in closes], "low": [c - 0.2 for c in closes],
                                                           "close": closes, "volume": [50_000] * len(closes)}]}}], "error": None}}


@pytest.fixture
def desk(db, monkeypatch):
    book = Book(db, "daytrade")
    trader = DayTrader(db, book)
    monkeypatch.setattr(intraday, "liquid_universe", lambda: ["TEST"])
    monkeypatch.setattr(intraday, "history", lambda symbols: {})
    monkeypatch.setattr(trader, "scan", lambda today: trader._save(today, "TEST", "waiting", {"rel_volume": 4.0}))
    monkeypatch.setattr(day_trader, "judge_news", lambda s: {"verdict": "ok", "reason": "nothing special", "headlines": []})
    price = {"now": 101.6, "at": pd.Timestamp(START, tz="UTC")}
    monkeypatch.setattr(market_data, "chart", lambda symbol, **k: yahoo([100, 101, 100.5, 101.6], None))
    monkeypatch.setattr(market_data, "quotes", lambda symbols: {s: Quote(s, price["now"], price["at"], 100.0, "USD", HOURS) for s in symbols})
    trader.price = price
    return trader, book, price


def step(trader, minutes, price=None):
    now = START + dt.timedelta(minutes=minutes, seconds=20)
    trader.price["at"] = pd.Timestamp(now, tz="UTC")
    trader.step({"TEST": Quote("TEST", price, trader.price["at"], 100.0, "USD", HOURS)} if price else {}, now)


def test_breakout_is_bought_with_limited_risk_and_sold_at_the_target(desk, db):
    trader, book, _ = desk
    step(trader, 20)
    setup = db.row("SELECT * FROM setups")
    position = book.positions()["TEST"]
    assert setup["status"] == "traded", setup
    assert (position["entry_price"] - position["stop"]) * position["quantity"] <= 55        # 50 dollars, plus slippage
    step(trader, 40, position["target"] + 0.1)
    assert not book.positions() and db.row("SELECT * FROM trades")["reason"] == "target"


def test_everything_is_sold_before_the_close(desk, db):
    trader, book, _ = desk
    step(trader, 20)
    step(trader, 384, 101.7)
    assert book.positions()
    step(trader, 385, 101.7)                                                                # 15:55
    assert not book.positions() and db.row("SELECT * FROM trades")["reason"] == "end of day"


def test_a_price_under_the_stop_is_not_bought(desk, db):
    trader, book, price = desk
    price["now"] = 99.0
    step(trader, 20)
    assert not book.positions()
    assert "below the stop" in json.loads(db.row("SELECT * FROM setups")["details"])["reason"]


def test_bad_news_stops_the_trade(desk, db, monkeypatch):
    trader, book, _ = desk
    monkeypatch.setattr(day_trader, "judge_news", lambda s: {"verdict": "avoid", "reason": "share offering", "headlines": []})
    step(trader, 20)
    assert not book.positions() and db.row("SELECT * FROM setups")["status"] == "refused"


def test_an_old_breakout_is_missed_not_chased(desk, db):
    trader, book, _ = desk
    step(trader, 60)
    assert not book.positions() and db.row("SELECT * FROM setups")["status"] == "missed"


def test_an_open_trade_keeps_its_stop_when_the_day_trader_is_off(desk, db):
    trader, book, _ = desk
    step(trader, 20)
    now = START + dt.timedelta(minutes=40)
    stop = book.positions()["TEST"]["stop"]
    trader.step({"TEST": Quote("TEST", stop - 0.1, pd.Timestamp(now, tz="UTC"), 100.0, "USD", HOURS)}, now, new_trades=False)
    assert not book.positions() and db.row("SELECT reason FROM trades")["reason"] == "stop" and trader.phase == "off"


def test_an_old_price_sells_nothing(desk, db):
    """After a restart the engine may only know yesterday's price."""
    trader, book, _ = desk
    step(trader, 20)
    now = START + dt.timedelta(minutes=40)
    trader.step({"TEST": Quote("TEST", 1.0, pd.Timestamp(now, tz="UTC") - pd.Timedelta(hours=20), 100.0, "USD", HOURS)}, now)
    trader.step({"TEST": Quote("TEST", 1.0, pd.Timestamp(now, tz="UTC"), 100.0, "USD", None)}, now)
    assert book.positions()


def test_a_failed_morning_is_tried_again_after_five_minutes(desk, monkeypatch):
    trader, book, _ = desk
    asked = []
    monkeypatch.setattr(intraday, "liquid_universe", lambda: asked.append(1) or 1 / 0)
    with pytest.raises(ZeroDivisionError):
        step(trader, 20)
    for minutes in (21, 24):
        step(trader, minutes)
    assert len(asked) == 1 and "tries again at 09:55" in trader.phase
    monkeypatch.setattr(intraday, "liquid_universe", lambda: ["TEST"])
    step(trader, 26)
    assert trader.scanned_for == DAY.isoformat()


def test_a_scan_without_answers_is_not_a_quiet_morning(db, monkeypatch):
    trader = DayTrader(db, Book(db, "daytrade"))
    trader.history = {s: {} for s in "ABCD"}
    monkeypatch.setattr(intraday, "download", lambda symbols, span: {})
    with pytest.raises(market_data.DataError):
        trader.scan("2026-12-18")
    assert not db.rows("SELECT * FROM events")


def test_a_stopped_account_says_so(desk, db):
    trader, book, _ = desk
    db.run("UPDATE books SET halted = 1 WHERE name = 'daytrade'")
    step(trader, 20)
    assert not book.positions() and "Buying is stopped" in json.loads(db.row("SELECT * FROM setups")["details"])["reason"]


def test_last_weeks_list_of_stocks_is_better_than_none(tmp_path, monkeypatch):
    monkeypatch.setattr(intraday, "UNIVERSE_FILE", tmp_path / "list.json")
    monkeypatch.setattr(intraday, "_build_universe", lambda size: 1 / 0 if size > 3 else (_ for _ in ()).throw(market_data.DataError("no answer")))
    with pytest.raises(market_data.DataError):
        intraday.liquid_universe(3)
    (tmp_path / "list.json").write_text('["A", "B", "C"]')
    assert intraday.liquid_universe(3, max_age_days=-1) == ["A", "B", "C"]
    monkeypatch.setattr(intraday, "_build_universe", lambda size: ["D", "E", "F"])
    assert intraday.liquid_universe(3, max_age_days=-1) == ["D", "E", "F"] == json.loads((tmp_path / "list.json").read_text())


def test_nothing_happens_on_a_holiday(desk):
    trader, book, _ = desk
    trader.step({}, dt.datetime(2026, 12, 25, 15, 0))
    assert trader.phase.startswith("closed") and not book.positions()


def test_packed_bars_come_back_unchanged_and_survive_the_file(monkeypatch, tmp_path):
    def text(symbol, span):
        if symbol == "BAD":
            raise market_data.DataError("no bars")
        start = int(dt.datetime(2026, 7, 6, 13, 30, tzinfo=dt.timezone.utc).timestamp())       # 9:30 New York time
        stamps = [start + day * 86_400 + 300 * k for day in range(2) for k in range(78) if (day, k) != (1, 5)]
        closes = [100 + 0.1 * i for i in range(len(stamps))]
        quote = {"open": closes, "high": [c + 0.05 for c in closes], "low": [c - 0.05 for c in closes], "close": closes,
                 "volume": [1000 + i for i in range(len(stamps))]}
        return json.dumps({"chart": {"result": [{"meta": {}, "timestamp": stamps, "indicators": {"quote": [quote]}}]}})

    monkeypatch.setattr(market_data, "intraday_text", text)
    monkeypatch.setattr(intraday, "BARS_FILE", tmp_path / "bars.pkl")
    plain = intraday.sessions(text("AAA", "60d"))
    assert [len(day) for day in plain.values()] == [78, 77]
    loaded = intraday.history(["AAA", "BBB", "BAD"])
    assert set(loaded) == {"AAA", "BBB"} and "BAD" not in loaded and loaded.get("BAD", {}) == {}
    assert loaded["AAA"] == plain
    monkeypatch.setattr(market_data, "intraday_text", lambda *a: pytest.fail("downloaded again"))
    assert intraday.history(["AAA", "BBB"])["BBB"] == plain
