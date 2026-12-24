"""The AI methods: the engine computes what was trained, and nobody sees the future."""
import numpy as np
import pandas as pd
import pytest

from engine import filings, fundamentals, market_data, ranker, universe
from engine.instruments import COMMODITIES
from engine.strategies import STRATEGIES, llm_analyst, stock_ranker, trend_encoder, trend_markets
from engine.strategies.base import MAX_GROSS
from engine.strategies.stock_momentum import hold_best


# ── Trend Encoder ────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def networks():
    """Two networks with random weights, so that every part of them does something."""
    torch = pytest.importorskip("torch")
    from research.train_trend_encoder import Encoder
    torch.manual_seed(3)
    made = [Encoder().eval(), Encoder().eval()]
    with torch.no_grad():
        for net in made:
            for p in net.parameters():
                p.add_(torch.randn_like(p) * 0.2)
    return made


@pytest.fixture
def trained(networks, tmp_path, monkeypatch):
    for year in (2020, 2022):
        np.savez(tmp_path / f"encoder_{year}.npz", **{f"s{i}/{k}": v.numpy() for i, net in enumerate(networks) for k, v in net.state_dict().items()})
    monkeypatch.setattr(trend_encoder, "WEIGHTS_DIR", tmp_path)
    trend_encoder.load_models.cache_clear()
    yield
    trend_encoder.load_models.cache_clear()


def test_the_engine_computes_exactly_what_was_trained(networks):
    import torch
    rng = np.random.default_rng(0)
    members = rng.random((5, 9)) > 0.3
    rule = (rng.random(members.shape) > 0.5).astype(np.float32)
    days = rng.normal(size=(members.sum(), trend_encoder.SEQ_DAYS, len(trend_encoder.FEATURES))).astype(np.float32)
    mine = trend_encoder.forward({k: v.numpy() for k, v in networks[0].state_dict().items()}, days, rule[members], members)
    with torch.no_grad():
        theirs = networks[0](torch.from_numpy(days), torch.from_numpy(members), torch.from_numpy(rule)).numpy()
    np.testing.assert_allclose(mine, theirs, atol=1e-4)
    assert mine[~members].max() == 0 and mine[members].std() > 0.1


def test_an_untrained_network_is_the_plain_rule():
    torch = pytest.importorskip("torch")
    from research.train_trend_encoder import Encoder
    members, rule = torch.ones(3, 4, dtype=torch.bool), torch.tensor([[1.0, 0, 1, 0]] * 3)
    with torch.no_grad():
        size = Encoder().eval()(torch.randn(12, trend_encoder.SEQ_DAYS, len(trend_encoder.FEATURES)), members, rule)
    np.testing.assert_allclose(size, rule, atol=0.03)


@pytest.mark.parametrize("market", ["funds", "commodities"])
@pytest.mark.parametrize("cut", [900, 1177])
def test_the_encoder_never_looks_ahead(trained, panel, market, cut, monkeypatch):
    world = panel["close"]
    monkeypatch.setattr(trend_markets, "world_of", lambda part: world.loc[:part["close"].index[-1]])
    if market == "commodities":
        names = [f.symbol for f in COMMODITIES]
        panel = {k: v.iloc[:, -len(names):].set_axis(names, axis=1) for k, v in panel.items()}
    whole = trend_markets.TrendEncoderStrategy(market).weights_history(panel).iloc[:cut]
    known = trend_markets.TrendEncoderStrategy(market).weights_history({k: v.iloc[:cut] for k, v in panel.items()})
    pd.testing.assert_frame_equal(whole, known, check_freq=False)
    plain = trend_markets.TrendRuleStrategy(market).weights_history(panel).iloc[:cut]
    unseen = whole.index < pd.Timestamp(2020, 1, 1)
    pd.testing.assert_frame_equal(whole[unseen], plain[unseen])                     # no model for these years: the plain rule
    assert (whole[~unseen] - plain[~unseen]).abs().max().max() > 0.01
    assert whole.sum(axis=1).max() <= MAX_GROSS + 1e-9 and whole.min().min() >= 0


# ── US stocks ────────────────────────────────────────────────────────────────
@pytest.fixture
def stocks(tmp_path, monkeypatch):
    """60 made-up companies over 700 days, with accounts and earnings releases."""
    rng, days = np.random.default_rng(5), pd.bdate_range("2023-01-02", periods=700)
    names = [f"S{i:02}" for i in range(60)]
    close = pd.DataFrame(50 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, (700, 60)), axis=0)), days, names)
    monkeypatch.setattr(fundamentals, "STORE", tmp_path / "accounts.db")
    monkeypatch.setattr(filings, "STORE", tmp_path / "filings.db")
    monkeypatch.setattr(market_data, "euro_dollar", lambda: pd.Series(1.25, days))
    monkeypatch.setattr(universe, "member_mask", lambda index, columns: pd.DataFrame(True, index, columns))
    db, reports = fundamentals._open(), []
    for i, name in enumerate(names):
        db.execute("INSERT INTO companies VALUES (?, ?, '2023-01-01', '2023-01-01', NULL, NULL)", (name, f"{10 + i // 10}00"))
        for k in range(10):
            out = days[0] + pd.Timedelta(days=20 + i % 30 + 91 * k)
            figures = (rng.uniform(1, 9, len(fundamentals.COLUMNS)) * 1e8).tolist()
            db.execute(f"INSERT INTO accounts VALUES (?, ?, ?, {', '.join('?' * len(figures))})", (name, str(out.date()), str((out - pd.Timedelta(days=30)).date()), *figures))
            db.execute("INSERT INTO announcements VALUES (?, ?, ?)", (f"{name}-{k}", name, f"{out.date()}T21:05:00.000Z"))
            reports.append((f"{name}-{k}", name, out + pd.Timedelta(hours=16, minutes=5), f"Report {k} of {name}"))
    db.commit()
    db.close()
    table = pd.DataFrame(reports, columns=["accession", "symbol", "accepted", "text"]).sort_values("accepted").reset_index(drop=True)
    monkeypatch.setattr(filings, "load", lambda with_text=False: (table, np.zeros((len(table), 4), np.float32)))
    made = {"close": close, "open": close.shift(1).bfill(), "raw_close": close, "value": close * 1e6, "mask": close.notna()}
    return made, table


def test_the_ranker_never_looks_ahead(stocks):
    panel, rows = stocks[0], np.array([400, 480, 560])
    whole = ranker.features(panel, rows)
    known = ranker.features({k: v.iloc[:561] for k, v in panel.items()}, rows)
    pd.testing.assert_frame_equal(whole, known)
    assert len(whole) == 180 and whole.abs().max().max() <= 0.5
    used = whole.std() > 0
    assert used.sum() >= 30, f"without any difference between companies: {list(used[~used].index)}"


def test_the_ranker_scores_each_month_once(stocks, tmp_path, monkeypatch):
    lightgbm = pytest.importorskip("lightgbm")
    panel, ends = stocks[0], np.flatnonzero(stock_ranker.month_ends(stocks[0]["close"].index, "stocks"))
    monkeypatch.setattr(stock_ranker, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(stock_ranker, "HISTORY_FILE", tmp_path / "none.parquet")
    monkeypatch.setattr(stock_ranker, "LIVE_FILE", tmp_path / "live.parquet")
    for name in ("collect", "collect_announcements"):
        monkeypatch.setattr(fundamentals, name, lambda *_: 0)
    strategy, day = STRATEGIES["stock_ranker"], ends[-1] + 3
    known = {k: v.iloc[:day] for k, v in panel.items()}
    with pytest.raises(RuntimeError):                       # never "hold nothing" just because a file is missing
        strategy.weights_history(known)
    table = ranker.features(known, ends[-6:-1])
    for year in (2024, 2026):                               # the newer one may not be used in 2025
        sign = 1 if year == 2024 else -1
        model = lightgbm.train({"objective": "regression", "num_leaves": 4, "min_data_in_leaf": 5, "verbosity": -1}, lightgbm.Dataset(table, sign * table["return_12m"]), 5)
        (tmp_path / f"trees_{year}_0.txt").write_text(model.model_to_string(), encoding="utf-8")
    strategy.prepare_live(known)
    scores = stock_ranker.stored_scores()
    assert list(scores.index) == [known["close"].index[ends[-1]]] and scores.notna().all().all()
    rise = ranker.features(known, ends[-1:])["return_12m"].unstack().iloc[0]
    assert scores.iloc[0].corr(rise) > 0.5
    monkeypatch.setattr(stock_ranker, "predict", None)      # asking again would fail
    strategy.prepare_live(known)
    held = strategy.weights_history(known).iloc[-1]
    assert (held > 0).sum() == 20 and held.sum() == pytest.approx(MAX_GROSS)


def test_the_same_model_decides_in_the_test_and_live(tmp_path, monkeypatch):
    monkeypatch.setattr(stock_ranker, "MODELS_DIR", tmp_path)
    for year in (2025, 2026):
        (tmp_path / f"trees_{year}_0.txt").touch()
    used = [stock_ranker.model_year(stock_ranker.year_of(pd.Timestamp(d))) for d in ("2025-11-28", "2025-12-31", "2026-01-30", "2026-12-31")]
    assert used == [2025, 2026, 2026, 2026]                 # held in January: decided by the new year's model


def test_the_analyst_asks_only_what_is_missing(stocks, tmp_path, monkeypatch):
    panel, day = stocks[0], stocks[0]["close"].index[-1]
    monkeypatch.setattr(llm_analyst, "HISTORY_FILE", tmp_path / "none.csv")
    monkeypatch.setattr(llm_analyst, "STORE", tmp_path / "scores.db")
    monkeypatch.setattr(llm_analyst, "latest_headlines", lambda symbol, day: [])
    monkeypatch.setattr(llm_analyst.llm_client, "is_configured", lambda: True)
    for module, name in ((filings, "collect"), (fundamentals, "collect")):
        monkeypatch.setattr(module, name, lambda *a: 0)
    asked, silent = [], {llm_analyst.MODELS[1]}

    def ask(cards, model):
        asked.append((model, len(cards)))
        return {} if model in silent else {s: (3, "good") for s in cards}
    monkeypatch.setattr(llm_analyst, "ask", ask)
    strategy = STRATEGIES["llm_analyst"]
    strategy.prepare_live(panel)
    silent.clear()
    strategy.prepare_live(panel)
    strategy.prepare_live(panel)
    assert asked == [(llm_analyst.MODELS[0], 60), (llm_analyst.MODELS[1], 60), (llm_analyst.MODELS[1], 60)]
    assert strategy.scores(panel).iloc[-1].notna().all() and strategy.scores(panel).index[-1] <= day


def test_an_unread_report_counts_like_the_last_one(tmp_path, monkeypatch):
    from engine import theme
    days = pd.bdate_range("2026-01-01", periods=40)
    table = pd.DataFrame({"accession": ["a1", "a2", "b1"], "symbol": ["A", "A", "B"], "accepted": pd.to_datetime(["2026-01-05 16:00", "2026-02-10 16:00", "2026-02-10 16:01"])})
    monkeypatch.setattr(filings, "load", lambda with_text=False: (table, None))
    monkeypatch.setattr(theme, "stored_ratings", lambda: {"a1": 3})                 # Snowflake was not reachable since
    monkeypatch.setattr(theme, "shortlist", lambda mask: mask)
    monkeypatch.setattr(theme.encoder, "usable_from", lambda accepted, index: index.searchsorted(accepted.dt.normalize(), side="right"))
    group = theme.group(pd.DataFrame(True, days, ["A", "B"]))
    assert group["A"].iloc[-1] and not group["B"].any() and not group["A"].iloc[0]


def test_companies_are_known_without_the_sec(monkeypatch):
    monkeypatch.setattr(filings, "_json", lambda url: 1 / 0 if "company_tickers" not in url else (_ for _ in ()).throw(filings.httpx.ConnectError("offline")))
    filings.company_numbers.cache_clear() if hasattr(filings.company_numbers, "cache_clear") else None
    assert filings.company_numbers()["NVDA"] == 1045810
    filings.company_numbers.cache_clear() if hasattr(filings.company_numbers, "cache_clear") else None


def test_the_analyst_reads_only_what_was_public(stocks, monkeypatch):
    panel, table = stocks
    day = panel["close"].index[560]
    whole = {s: llm_analyst.Files(panel).card(s, day) for s in ("S03", "S17", "S41")}
    early = table[table["accepted"] < day + pd.Timedelta(hours=16)]
    monkeypatch.setattr(filings, "load", lambda with_text=False: (early, None))
    files = llm_analyst.Files({k: v.loc[:day] for k, v in panel.items()})
    assert {s: files.card(s, day) for s in whole} == whole
    newest = early[early["symbol"] == "S03"]["text"].iloc[-1]
    assert newest in whole["S03"] and "S03" in whole["S03"]


def test_analyst_replies_are_read_strictly():
    assert llm_analyst.parse_reply('Sure: {"score": 3, "reason": "strong orders"}') == (3, "strong orders")
    for bad in ("", '{"score": 9}', '{"reason": "x"}', '{"score": "high"}'):
        with pytest.raises((ValueError, KeyError, TypeError)):
            llm_analyst.parse_reply(bad)


def test_a_stock_is_kept_while_it_is_still_good():
    days = pd.bdate_range("2026-01-01", periods=8)
    close = pd.DataFrame(100.0, days, list("ABCDE"))
    close.loc[days[7], "C"] = np.nan                                                # taken off the market
    scores = pd.DataFrame([[5, 4, 3, 2, 1], [3, 4, 5, 2, 1], [np.nan] * 5, [1, 2, 5, 4, 3]], days[[0, 2, 3, 5]], close.columns, dtype=float)
    weights = hold_best(scores, close, held=2, keep=3)
    held = ["".join(weights.columns[weights.iloc[i] > 0]) for i in (1, 2, 3, 5, 7)]
    assert held == ["AB", "AB", "AB", "CD", "D"]                                    # nothing known on day 3: nothing changes
    assert weights.iloc[0].sum() == pytest.approx(MAX_GROSS)


# ── Company accounts ─────────────────────────────────────────────────────────
def test_twelve_months_are_added_up_from_the_reports():
    day = lambda text: float(np.datetime64(text, "D").astype(int))
    row = lambda start, end, filed, value: (day(start), day(end), day(filed), value)
    year = row("2025-01-01", "2025-12-31", "2026-02-10", 100)
    before, now = row("2025-01-01", "2025-06-30", "2025-07-25", 45), row("2026-01-01", "2026-06-30", "2026-07-25", 70)
    assert fundamentals.twelve_months(np.array([year])) == (day("2025-12-31"), 100)
    assert fundamentals.twelve_months(np.array([before, year, now])) == (day("2026-06-30"), 125)      # 100 + 70 - 45
    quarters = [row(f"2025-{m:02}-01", str((pd.Timestamp(2025, m, 1) + pd.offsets.MonthEnd(3)).date()), "2026-02-10", 10 * k) for k, m in enumerate((1, 4, 7, 10), 1)]
    assert fundamentals.twelve_months(np.array(quarters)) == (day("2025-12-31"), 100)
    assert fundamentals.twelve_months(np.array(quarters[:2])) is None


def test_reports_from_before_a_move_to_a_new_holding_company_are_read_too(tmp_path, monkeypatch):
    listed, read = {34088: [("old", "2026-01-30T12:00:00Z")], 1: [("new", "2026-07-31T12:00:00Z")]}, []
    monkeypatch.setattr(filings, "STORE", tmp_path / "filings.db")
    monkeypatch.setattr(filings, "company_numbers", lambda: {"XOM": 1})
    monkeypatch.setattr(filings, "earnings_filings", lambda cik, since: listed[cik])
    monkeypatch.setattr(filings, "press_release", lambda cik, accession: read.append((cik, accession)) or "profit " * 60)
    monkeypatch.setattr(filings.llm_client, "embed", lambda texts: np.zeros((len(texts), 1024), np.float32))
    assert filings.collect(["XOM", "GONE"], "2025-01-01") == 2 and filings.collect(["XOM"], "2025-01-01") == 0
    assert sorted(read) == [(1, "new"), (34088, "old")] and list(filings.load()[0]["accession"]) == ["old", "new"]


def test_a_split_after_the_accounts_were_read_is_put_right(tmp_path, monkeypatch):
    days = pd.bdate_range("2026-01-01", periods=30)
    monkeypatch.setattr(fundamentals, "STORE", tmp_path / "accounts.db")
    monkeypatch.setattr(market_data, "euro_dollar", lambda: pd.Series(1.25, days))
    db = fundamentals._open()
    for name, price in (("SPLIT", 400.0), ("SAME", 100.0)):                         # dollars, on the day its accounts were read
        db.execute("INSERT INTO companies VALUES (?, '3674', '2026-01-15', '2026-01-10', ?, ?)", (name, str(days[10].date()), price))
    db.commit()
    db.close()
    euros = pd.DataFrame({"SPLIT": 32.0, "SAME": 80.0}, days)                       # Yahoo since a 10 for 1 split: 40 dollars on all days
    value = fundamentals.market_value({"close": euros, "raw_close": euros}, pd.DataFrame(1e6, days, euros.columns))
    assert value.iloc[-1].to_dict() == pytest.approx({"SPLIT": 400e6, "SAME": 100e6})
