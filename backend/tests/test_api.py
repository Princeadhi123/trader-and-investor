"""The server: what it shows, what it refuses. The engine loop does not run here."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main
from engine import arena, backtester
from engine.market_data import DataError, Quote
from engine.strategies import STRATEGIES
from engine.trading_engine import TradingEngine

PLAN = {"day": "2026-12-22", "mix": {"core_trend": 0.5, "global_momentum": 0.5}, "made_at": "2026-01-01T00:00:00+00:00", "done": [], "signals": {"core_trend": []},
        "targets": {"XNAS.DE": 0.245}, "parts": {"core_trend": {"XNAS.DE": 0.49}, "global_momentum": {}}}


@pytest.fixture
def client(db, panel, monkeypatch, finished):
    finished("2026-12-22")
    async def nothing(self):
        return None
    monkeypatch.setattr(TradingEngine, "start", nothing)
    monkeypatch.setattr(main, "TradingEngine", lambda: TradingEngine(db))
    monkeypatch.setattr(backtester, "panel_of", lambda kind: panel)
    with TestClient(main.app, base_url="http://127.0.0.1:8010") as c:
        now = pd.Timestamp.now(tz="UTC")
        hours = (now - pd.Timedelta(hours=1), now + pd.Timedelta(hours=1))
        quotes = {s: Quote(s, p, now, p, "", hours, 1000.0) for s, p in {"XNAS.DE": 60.0, "SMH.MI": 80.0, "SPY": 700.0, "EURUSD=X": 1.25}.items()}
        c.engine = main.app.state.engine
        monkeypatch.setattr("engine.market_data.quotes", lambda symbols: {s: quotes[s] for s in symbols if s in quotes})
        monkeypatch.setattr("engine.market_data.splits_and_dividends", lambda symbol: ({}, {}))
        yield c


def test_a_plan_is_traded_once_and_shown(client, db):
    db.set("plan:investor", PLAN)
    client.engine.tick()
    client.engine.tick()
    assert len(db.rows("SELECT * FROM orders")) == 1
    book = client.get("/api/books/investor").json()
    assert book["positions"][0]["symbol"] == "XNAS.DE" and book["plan"]["done"] == ["XNAS.DE"]
    assert db.row("SELECT strategy FROM positions")["strategy"] == "XNAS and SMH Trend"
    status = client.get("/api/status").json()
    assert status["together"]["value"] == pytest.approx(status["books"]["investor"]["value"] + 10 * 10_000 + 2 * 10_000 / 1.25)


def test_a_newer_plan_is_not_marked_as_done(client, db):
    db.set("plan:investor", {**PLAN, "made_at": "2026-01-02T00:00:00+00:00"})
    client.engine.planner.settle("investor", "old", {"XNAS.DE"})
    assert client.engine.planner.current("investor")["done"] == []


def test_a_symbol_waits_while_its_splits_are_unknown(client, db, monkeypatch):
    db.set("plan:investor", PLAN)
    client.engine.tick()
    def broken(symbol):
        raise DataError("no answer")
    monkeypatch.setattr("engine.market_data.splits_and_dividends", broken)
    db.set("plan:investor", {**PLAN, "made_at": "2026-01-03T00:00:00+00:00", "targets": {}})
    client.engine.tick()
    assert client.engine.books["investor"].positions() and not client.engine.error


def test_pausing_stops_trading(client, db):
    db.set("plan:investor", PLAN)
    client.put("/api/settings", json={"running": False})
    client.engine.tick()
    assert not db.rows("SELECT * FROM orders")


def test_every_page_has_its_data(client):
    for path in ("status", "books/investor", "books/trader", "books/daytrade", "equity/total", "trades", "events", "briefing", "strategies", "day", "research"):
        assert client.get(f"/api/{path}").status_code == 200, path
    assert client.get("/api/nothing-here").status_code == 404                  # and not a web page


def test_backtest(client):
    body = client.post("/api/backtest", json={"mix": {"core_trend": 0.5, "global_momentum": 0.5}, "start": "2019-06-01"}).json()
    assert set(body["lines"]) == {"Strategy", "Hold XNAS + SMH", "Hold S&P 500"} and body["lines"]["Strategy"][0][1] == pytest.approx(10_000, rel=0.03)      # after the first day


def test_all_strategies_side_by_side(client, monkeypatch):
    monkeypatch.setattr(backtester, "STRATEGIES", {k: STRATEGIES[k] for k in ("core_trend", "trend_rule", "hold_funds")})
    body = client.post("/api/backtest/compare", json={"start": "2019-06-01"}).json()
    ratios = [r["sharpe"] for r in body["rows"]]
    assert {r["key"] for r in body["rows"]} == {"core_trend", "trend_rule", "hold_funds"} == set(body["lines"]) and ratios == sorted(ratios, reverse=True)
    monkeypatch.setattr(STRATEGIES["trend_rule"], "begins", lambda: pd.Timestamp("2022-01-03"), raising=False)
    body = client.post("/api/backtest/compare", json={"start": "2019-06-01"}).json()
    assert [m["name"] for m in body["missing"]] == ["Trend Rule"] and len(body["rows"]) == 2


def test_the_arena_page(client, db):
    db.set("plan:arena_trend_rule", {**PLAN, "mix": {"trend_rule": 1.0}, "parts": {"trend_rule": {"XNAS.DE": 0.245}}})
    db.set("plan:arena_trend_encoder", {**PLAN, "mix": {"trend_encoder": 1.0}, "targets": {"4GLD.DE": 0.2, "SMH.MI": 0.002}, "parts": {"trend_encoder": {}}})
    client.engine.tick()
    body = client.get("/api/arena").json()
    planned = {r["account"]: r["planned"] for m in body["markets"] for r in m["rows"]}
    assert planned["arena_trend_encoder"] == 1 and planned["arena_hold_funds"] == 0      # 20 euros would never be bought
    assert [m["key"] for m in body["markets"]] == list(arena.MARKETS) and sum(len(m["rows"]) for m in body["markets"]) == len(arena.ACCOUNTS)
    row = next(r for m in body["markets"] for r in m["rows"] if r["account"] == "arena_trend_rule")
    assert row["positions"] == 1 and row["role"] == "rule" and 9_990 < row["value"] < 10_000 and row["line"]
    assert client.get("/api/books/arena_trend_rule").json()["positions"][0]["symbol"] == "XNAS.DE"
    assert client.get("/api/trades").json()["orders"][0]["account"] == "Trend Rule"
    assert [o["account"] for o in client.get("/api/trades?account=arena").json()["orders"]] == ["Trend Rule"]
    db.set("plan:arena_trend_rule", {**client.engine.planner.current("arena_trend_rule"), "signals": {"trend_rule": [{"symbol": "XNAS.DE", "in_trend": True}]}})
    shown = {s["key"]: s for s in client.get("/api/strategies").json()["strategies"]}
    assert shown["trend_rule"]["signals"][0]["target"] == 0.245 and shown["trend_rule"]["share"] == 0     # what it sees, although it has no money of yours


@pytest.mark.parametrize("method, path, body", [
    ("post", "/api/backtest", {"mix": {"core_trend": 0.8, "donchian": 0.8}}), ("post", "/api/backtest", {"mix": {}}),
    ("post", "/api/backtest", {"mix": {"nonsense": 1}}), ("post", "/api/backtest", {"mix": {"core_trend": 1}, "start": "yesterday"}),
    ("put", "/api/settings", {"mix": {"investor": {"ai_suppliers": 1}}}), ("put", "/api/settings", {"max_drawdown_pct": 1}),
    ("put", "/api/holdings", [{"symbol": "GME", "shares": 1, "average_cost": 1}]), ("put", "/api/holdings", [{"symbol": "XNAS.DE", "shares": -1, "average_cost": 1}])])
def test_wrong_input_is_refused(client, method, path, body):
    assert getattr(client, method)(path, json=body).status_code == 422


@pytest.mark.parametrize("path, text", [("/api/settings", '{"max_drawdown_pct": NaN}'), ("/api/settings", '{"mix": {"investor": {"core_trend": NaN}}}'),
                                        ("/api/settings", '{"mix": {"investor": {"\\ud83d": 1}}}'), ("/api/holdings", '[{"symbol": "XNAS.DE", "shares": Infinity, "average_cost": 1}]')])
def test_what_cannot_be_written_down_is_refused_too(client, path, text):
    answer = client.put(path, content=text, headers={"Content-Type": "application/json"})
    assert answer.status_code == 422 and answer.json()["detail"][0]["msg"] and "input" not in answer.json()["detail"][0]


def test_a_backtest_needs_a_real_period(client):
    ask = lambda **period: client.post("/api/backtest", json={"mix": {"core_trend": 1.0}, **period})
    assert ask(start="2023-09-25", end="2023-09-26").status_code == 422 and "longer period" in ask(start="2023-09-25", end="2023-09-26").json()["detail"]
    assert ask(start="2023-02-31").status_code == ask(start="2031-01-01").status_code == ask(start="2023-05-01", end="2022-05-01").status_code == 422
    assert client.post("/api/backtest/compare", json={"start": "2030-01-01"}).status_code == 422


def test_the_result_is_where_the_line_ends(client):
    r = client.post("/api/backtest", json={"mix": {"global_momentum": 1.0}, "start": "2023-06-01", "initial": 5000}).json()
    for name, p in r["performance"].items():
        assert 5000 * p["growth"] == pytest.approx(r["lines"][name][-1][1], abs=0.01) and r["lines"][name][0][1] == 5000
    total = 1.0
    for change in r["years"]["Strategy"].values():
        total *= 1 + change / 100
    assert total == pytest.approx(r["performance"]["Strategy"]["growth"], rel=0.001)


def test_every_account_shows_its_own_newest_trades(client, db):
    for book in ("investor", *["trader"] * 5):
        db.run("INSERT INTO orders (time, book, symbol, side, quantity, price, fee, reason) VALUES ('2026-12-01', ?, 'AAPL', 'buy', 1, 1, 0, 'test')", book)
    count = lambda account: len(client.get(f"/api/trades?limit=3&account={account}").json()["orders"])
    assert [count(a) for a in ("all", "trader", "investor", "daytrade", "arena", "arena_trend_rule")] == [3, 3, 1, 0, 0, 0]


def test_old_events_show_the_new_name_of_the_account(client, db):
    for text in ("Day trader: sold 4 AXON", "New trader plan from the close of 2026-12-24: 40 positions", "Trader: bought 1 IBM"):
        db.event("trade", text)
    assert [e["text"] for e in client.get("/api/events?limit=3").json()] == [
        "AI Investor: bought 1 IBM", "New AI Investor plan from the close of 2026-12-24: 40 positions", "Day Trader: sold 4 AXON"]


def test_old_orders_show_the_new_name_of_the_strategy(client, db):
    db.run("INSERT INTO orders (time, book, symbol, side, quantity, price, fee, reason) VALUES ('2026-12-23', 'trader', 'IBM', 'buy', 1, 1, 0, 'AI Suppliers + Stock Momentum')")
    assert client.get("/api/trades?account=trader").json()["orders"][0]["reason"] == "AI Company Finder + Strongest Stocks"


def test_the_price_chart_ends_with_the_last_day(client, panel, monkeypatch):
    monkeypatch.setattr("engine.market_data.euro_dollar", lambda: pd.Series(1.1, panel["close"].index))
    for cut in (0, 1):                                      # an even and an odd number of days
        monkeypatch.setattr(backtester, "panel_of", lambda kind: {f: x.iloc[: len(x) - cut] for f, x in panel.items()})
        assert client.get("/api/funds").json()["funds"][0]["history"][-1][0] == str(panel["close"].index[-1 - cut].date())


def test_errors_of_a_part_that_is_off_are_gone(client):
    client.engine._failed("day trader", RuntimeError("no bars"))
    client.engine.planner.errors["arena_hold_funds"] = "no prices"
    before = client.engine.version
    client.engine._failed("day trader", RuntimeError("no bars"))
    assert client.engine.version == before and "no bars" in client.get("/api/status").json()["error"]
    client.engine._failed("engine", RuntimeError("something new"))
    assert client.engine.version > before                          # open pages hear of it
    client.put("/api/settings", json={"day_trader": False, "arena": False})
    status = client.get("/api/status").json()
    assert status["error"] == "" and status["plan_errors"] == {}


def test_a_settings_file_from_an_old_editor_is_read(tmp_path, monkeypatch):
    from engine import llm_client
    file = tmp_path / "settings.txt"
    for key in llm_client.KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SNOWFLAKE_ENV_FILE", str(file))
    for text in ("# für Snowflake\nSNOWFLAKE_ACCOUNT_HOST=abc.snowflakecomputing.com\nSNOWFLAKE_PAT=x\n".encode("cp1252"),
                 "\ufeffSNOWFLAKE_PAT=x\nSNOWFLAKE_ACCOUNT_HOST=abc.snowflakecomputing.com\n".encode()):
        file.write_bytes(text)
        assert llm_client.is_configured()


def test_other_websites_are_refused(client):
    assert client.put("/api/settings", json={"running": False}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400
    assert client.engine.settings["running"] is True


def test_no_page_can_be_framed_and_no_address_becomes_a_path(client):
    answer = client.get("/")
    assert answer.headers["x-frame-options"] == "DENY" and answer.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/status").headers["cache-control"] == "no-store"
    for path in ("/docs", "/openapi.json", "///server/share/x", "/..%5C..%5Cbackend%5C.env", "/%00", "/C:/Windows/win.ini"):
        body = client.get(path)
        assert "SNOWFLAKE" not in body.text and ("<!doctype html" in body.text.lower() or body.status_code in (404, 503)), path
    assert client.get("/assets/old-1234.js").status_code == 404                # not a web page that pretends to be a script


def test_only_one_engine_at_a_time(tmp_path):
    first = main.lock(tmp_path / "trading.lock")
    assert first and main.lock(tmp_path / "trading.lock") is None              # another copy would trade the same accounts
    first.close()
    main.lock(tmp_path / "trading.lock").close()
    taken = main.reserve("127.0.0.1", 0)
    taken.listen()
    assert main.reserve("127.0.0.1", taken.getsockname()[1]) is None
    taken.close()


def test_the_dashboard_says_what_does_not_work(client, monkeypatch):
    from engine import llm_client, universe
    monkeypatch.setattr(llm_client, "_problem", "Snowflake refused the access token (HTTP 401). It may have expired")
    monkeypatch.setattr(universe, "outdated", lambda: True)
    assert [("Snowflake" in n, "update_members" in n) for n in client.get("/api/status").json()["notices"]] == [(True, False), (False, True)]


def test_a_saved_holding_remembers_since_when(client, db):
    rows = [{"symbol": "XNAS.DE", "shares": 10, "average_cost": 50}, {"symbol": "SMH.MI", "shares": 5, "average_cost": 80}]
    db.set("holdings", [{**rows[0], "since": "2026-01-02"}, {**rows[1], "since": "2026-01-02"}])
    client.put("/api/holdings", json=[rows[0], {**rows[1], "shares": 6}])
    since = {h["symbol"]: h["since"] for h in db.get("holdings")}
    assert since["XNAS.DE"] == "2026-01-02" < since["SMH.MI"]


def test_holdings_are_saved(client):
    client.engine.tick()
    client.put("/api/holdings", json=[{"symbol": "XNAS.DE", "shares": 10, "average_cost": 50}])
    mine = client.get("/api/funds").json()["funds"][0]["holding"]
    assert (mine["value"], mine["pnl"]) == (600, 100)
    client.put("/api/holdings", json=[{"symbol": "XNAS.DE", "shares": 10, "average_cost": 0}])
    mine = client.get("/api/funds").json()["funds"][0]["holding"]
    assert (mine["value"], mine["pnl"], mine["pnl_pct"]) == (600, None, None)      # no price typed in: profit is unknown


def test_a_finished_trade_shows_its_profit_or_loss_everywhere(client, db):
    book = client.engine.books["daytrade"]
    for symbol, sold_at in (("IBM", 110.0), ("KO", 95.0)):
        book.buy(symbol, 0, 100.0, "Opening-range breakout", quantity=10)
        book.sell(symbol, sold_at, "stop")
    book.buy("PEP", 0, 100.0, "Opening-range breakout", quantity=10)
    today = db.row("SELECT substr(opened_at, 1, 10) AS day FROM trades")["day"]
    for symbol in ("IBM", "PEP"):
        db.run("INSERT INTO setups (date, symbol, status, details) VALUES (?, ?, 'traded', '{}')", today, symbol)
    won, lost = (db.row("SELECT pnl FROM trades WHERE symbol = ?", s)["pnl"] for s in ("IBM", "KO"))
    assert 90 < won < 100 and -60 < lost < -50

    body = client.get("/api/trades?account=daytrade").json()
    assert {(o["symbol"], o["side"]): o["pnl"] for o in body["orders"]} == {
        ("IBM", "buy"): None, ("IBM", "sell"): won, ("KO", "buy"): None, ("KO", "sell"): lost, ("PEP", "buy"): None}
    row = body["results"][0]
    assert (row["account"], row["trades"], row["won"], row["average_won"], row["average_lost"]) == ("Day Trader", 2, 1, won, lost)
    assert row["pnl"] == pytest.approx(won + lost)
    assert [e["pnl"] for e in client.get("/api/events?limit=5").json()] == [None, lost, None, won, None]
    assert {s["symbol"]: s["result"] and s["result"]["pnl"] for s in client.get("/api/day").json()["setups"]} == {"IBM": won, "PEP": None}
    assert client.get("/api/trades?account=investor").json()["results"] == []

    practice = client.engine.books["arena_stock_ranker"]
    practice.buy("IBM", 0, 100.0, "test", quantity=10)
    practice.sell("IBM", 120.0, "test")
    everything = client.get("/api/trades?account=all").json()
    assert [r["book"] for r in everything["results"]] == ["daytrade", "arena_stock_ranker"] and len(everything["closed"]) == 3
    assert everything["orders"][0]["pnl"] > 190 and len(client.get("/api/trades?account=arena_stock_ranker").json()["closed"]) == 1


def test_shares_a_split_added_do_not_show_the_result_twice(client, db):
    book = client.engine.books["trader"]
    book.buy("IBM", 0, 100.0, "test", quantity=10)
    book.sell("IBM", 60.0, "test")
    sale = db.row("SELECT * FROM trades")
    book._log("IBM", "sell", 10, sale["exit_price"], 0.0, "split 2 for 1, listed after the sale", sale["closed_at"])
    assert [o["pnl"] for o in client.get("/api/trades?account=trader").json()["orders"]] == [None, sale["pnl"], None]


def test_the_overview_adds_up(client, db):
    start = 11 * 10_000 + 2 * 10_000 / 1.25
    db.run("INSERT INTO equity VALUES ('total', '2026-01-01T00:00:00+00:00', ?)", start)
    db.run("INSERT INTO equity VALUES ('daytrade', '2026-01-01T00:00:00+00:00', 9900)")
    client.engine.tick()                                                                # reads the prices
    client.engine.books["daytrade"].buy("SPY", 0, 690.0, "test", quantity=5)
    client.engine.books["arena_trend_rule"].buy("XNAS.DE", 0, 50.0, "test", quantity=20)
    client.engine.books["arena_trend_rule"].sell("XNAS.DE", 55.0, "test", quantity=10)
    status = client.get("/api/status").json()
    books, together = status["books"], status["together"]
    assert len(books) == 13
    for b in books.values():
        assert b["pnl"] == pytest.approx(b["held_pnl"] + b["closed_pnl"])
    assert books["daytrade"]["today"] == pytest.approx(books["daytrade"]["value"] - 9900) and books["daytrade"]["holds"] == 1
    assert (books["arena_trend_rule"]["trades"], books["arena_trend_rule"]["won"], together["trades"], together["won"], together["holds"]) == (1, 1, 1, 1, 2)
    assert together["pnl"] == pytest.approx(together["value"] - start) == pytest.approx(together["held_pnl"] + together["closed_pnl"])


def test_old_totals_are_worked_out_again_with_every_account(db):
    db.run("DELETE FROM store")
    for book, time, value in (("total", "2026-12-23T16:00:00", 18_000), ("investor", "2026-12-23T16:00:00", 10_000),                       # no price of the trader yet
                              ("total", "2026-12-24T16:00:00", 18_500), ("investor", "2026-12-24T16:00:00", 10_100), ("trader", "2026-12-24T16:00:00", 10_500),
                              ("daytrade", "2026-12-24T15:00:00", 10_250), ("arena_trend_rule", "2026-12-24T15:59:00", 10_040)):
        db.run("INSERT INTO equity VALUES (?, ?, ?)", book, time, value)
    for _ in range(2):                                                                  # only once
        TradingEngine(db)
        assert [r["value"] for r in db.rows("SELECT value FROM equity WHERE book = 'total' ORDER BY time")] == pytest.approx(
            [11 * 10_000 + 20_000 / 1.25, 10_100 + 10_040 + 9 * 10_000 + 20_750 / 1.25])
