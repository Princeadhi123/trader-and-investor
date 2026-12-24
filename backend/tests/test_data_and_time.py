"""Prices: unfinished days, misprints, missing days, opening hours."""
import threading

import numpy as np
import pandas as pd
import pytest

from engine import market_data, sessions
from engine.market_data import Quote


def utc(text):
    return pd.Timestamp(text, tz="UTC")


def chart(closes, first="2026-12-14", session=("2026-12-18 08:00", "2026-12-18 16:30")):
    days = pd.bdate_range(first, periods=len(closes))
    values = [None if c is None else float(c) for c in closes]
    return {"chart": {"result": [{
        "meta": {"gmtoffset": 3600, "currentTradingPeriod": {"regular": {"start": utc(session[0]).timestamp(), "end": utc(session[1]).timestamp()}}},
        "timestamp": [int((d + pd.Timedelta(hours=8)).timestamp()) for d in days],
        "indicators": {"quote": [{f: values for f in ("open", "high", "low", "close", "volume")}], "adjclose": [{"adjclose": values}]}}]}}


def test_the_running_day_is_not_a_finished_bar():
    body = chart([10, 11, 12, 13, 14])
    assert len(market_data.parse_daily(body, utc("2026-12-18 15:00"))) == 4
    assert len(market_data.parse_daily(body, utc("2026-12-18 16:40"))) == 4          # quotes are 15 minutes late
    assert len(market_data.parse_daily(body, utc("2026-12-18 17:00"))) == 5


def test_empty_days_are_dropped_and_misprints_repaired():
    frame = market_data.parse_daily(chart([10, None, 10.1, 25, 10.2]), utc("2026-12-18 17:00"))
    assert len(frame) == 4 and frame["close"].max() < 11


def test_a_real_crash_is_kept():
    assert market_data.parse_daily(chart([100, 101, 60, 61, 59]), utc("2026-12-18 17:00"))["close"].min() == 59


def quote(symbol="XNAS.DE", time="2026-12-18 10:00", session=("2026-12-18 08:00", "2026-12-18 16:30")):
    return Quote(symbol, 60.0, utc(time), 59.0, "EUR", (utc(session[0]), utc(session[1])))


@pytest.mark.parametrize("symbol, traded, now, expected", [
    ("XNAS.DE", "2026-12-18 10:00", "2026-12-18 10:15", True),       # 15 minutes late is normal in Europe
    ("XNAS.DE", "2026-12-18 10:00", "2026-12-18 11:00", False),      # an hour is not
    ("XNAS.DE", "2026-12-17 16:29", "2026-12-18 08:05", False),      # yesterday's price just after the opening
    ("XNAS.DE", "2026-12-18 16:29", "2026-12-18 16:35", False),      # closed
    ("NVDA", "2026-12-18 10:00", "2026-12-18 10:03", True),
    ("NVDA", "2026-12-18 10:00", "2026-12-18 10:15", False)])
def test_only_fresh_prices_of_open_markets_are_traded(symbol, traded, now, expected):
    assert sessions.is_open(quote(symbol, traded), utc(now)) is expected


@pytest.mark.parametrize("now, europe, new_york", [
    ("2026-12-23 15:00", "2026-12-22", "2026-12-22"),
    ("2026-12-23 17:30", "2026-12-23", "2026-12-22"),                # Europe has closed, New York has not
    ("2026-12-23 21:45", "2026-12-23", "2026-12-23"),
    ("2026-12-27 12:00", "2026-12-23", "2026-12-24"),                # Sunday after Christmas: Frankfurt closed on the 24th, New York at noon
    ("2027-03-30 12:00", "2027-03-25", "2027-03-29")])               # after Easter Monday, a holiday only in Europe
def test_last_finished_day(now, europe, new_york):
    assert str(sessions.last_finished_day("funds", utc(now)).date()) == europe
    assert str(sessions.last_finished_day("stocks", utc(now)).date()) == new_york


def test_panel_ends_a_delisted_stock_and_leaves_closed_days_untradeable():
    days = pd.bdate_range("2026-01-01", periods=60)
    bars = lambda idx: pd.DataFrame({f: np.linspace(10, 20, len(idx)) for f in ("open", "high", "low", "close", "volume", "raw_close")}, idx)
    panel = market_data.to_panel({"A": bars(days), "GONE": bars(days[:20]), "HOLIDAY": bars(days.delete(30))})
    assert panel["close"]["GONE"].iloc[25:].isna().all()
    assert np.isnan(panel["open"]["HOLIDAY"].iloc[30]) and not np.isnan(panel["close"]["HOLIDAY"].iloc[30])


def test_a_price_file_is_never_seen_half_written(tmp_path):
    """The planner, the dashboard and the day trader share these files, and once read one while it was being written."""
    path, stop, seen = tmp_path / "X.parquet", threading.Event(), []
    frames = [pd.DataFrame({"close": np.full(3000, float(i))}, pd.date_range("2015-01-01", periods=3000)) for i in range(2)]
    market_data._store(frames[0], path)

    def read():
        while not stop.is_set():
            table = market_data._stored(path)
            seen.append(table is not None and len(table) == 3000 and table["close"].nunique() == 1)

    readers = [threading.Thread(target=read) for _ in range(4)]
    for r in readers:
        r.start()
    for i in range(150):
        market_data._store(frames[i % 2], path)
    stop.set()
    for r in readers:
        r.join()
    assert len(seen) > 50 and all(seen)
    assert [p.name for p in tmp_path.iterdir()] == ["X.parquet"]                     # nothing left behind


def test_a_damaged_price_file_is_downloaded_again(tmp_path, monkeypatch):
    bars = market_data.parse_daily(chart([10, 11, 12, 13, 14]), utc("2026-12-18 17:00"))
    monkeypatch.setattr(market_data, "DAILY_DIR", tmp_path)
    monkeypatch.setattr(market_data, "fetch_daily", lambda symbol, *since: bars)
    (tmp_path / "X.parquet").write_bytes(b"PAR1")
    assert len(market_data.daily(["X"])["X"]) == 5
    assert len(pd.read_parquet(tmp_path / "X.parquet")) == 5
