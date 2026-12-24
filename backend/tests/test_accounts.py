"""Company accounts, renamed companies and monthly choices: every case here was once wrong with real data."""
import pickle

import httpx
import numpy as np
import pandas as pd
import pytest

from engine import briefing, filings, fundamentals, market_data, universe
from engine.strategies import llm_analyst
from engine.strategies.stock_momentum import hold_best

YEAR = ("2025-01-01", "2025-12-31", "2026-02-10")
CONTRACTS = fundamentals.CONTRACTS


def body(unit="USD", area="us-gaap", **tags):
    """An answer of the SEC. Each line is a list of (start, end, filed, value)."""
    rows = lambda lines: [{"start": a, "end": b, "filed": f, "val": v, "form": "10-K"} for a, b, f, v in lines]
    return {"facts": {area: {tag: {"units": {unit: rows(lines)}} for tag, lines in tags.items()}}}


def both(*bodies):
    out = {"facts": {}}
    for b in bodies:
        for area, tags in b["facts"].items():
            out["facts"].setdefault(area, {}).update(tags)
    return out


# ── Revenue ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("lines, revenue", [
    ({CONTRACTS: 4.0, "Revenues": 17.5}, 17.5),                                                         # a rental company
    ({CONTRACTS: 12.0, "Revenues": 10.0, "GrossProfit": 5.0, "CostOfRevenue": 7.1}, 12.0),              # its own sum decides
    ({CONTRACTS: 12.0, "Revenues": 10.0, "GrossProfit": 5.0, "CostOfRevenue": 1.0}, 10.0),              # neither fits: the total
    ({"InterestIncomeExpenseNet": 14.6, "NoninterestIncome": 4.8, "InterestAndDividendIncomeOperating": 24.0}, 19.4),     # a bank
    ({CONTRACTS: 1.0, "OperatingLeaseLeaseIncome": 9.0}, 10.0),                                         # a landlord
    ({CONTRACTS: 7.0}, 7.0),
], ids=["rental", "sum decides", "sum does not fit", "bank", "landlord", "plain"])
def test_the_revenue_is_the_total_and_not_a_part(lines, revenue):
    table = fundamentals.history(body(**{tag: [(*YEAR, value)] for tag, value in lines.items()}))
    assert table["revenue"].tolist() == pytest.approx([revenue])


def test_a_company_that_renames_its_revenue_keeps_its_year():
    before, now = ("2025-01-01", "2025-06-30", "2026-07-25"), ("2026-01-01", "2026-06-30", "2026-07-25")
    renamed = lambda last_half: body(SalesRevenueNet=[(*YEAR, 100.0), ("2025-01-01", "2025-06-30", "2025-07-25", 45.0)],
                                     **{CONTRACTS: [(*before, last_half), (*now, 70.0)]})
    assert fundamentals.history(renamed(45.2))["revenue"].iloc[-1] == pytest.approx(100 + 70 - 45.2)
    other = fundamentals.history(renamed(30.0)).iloc[-1]                          # another thing: last year's total stays
    assert other["revenue"] == 100.0


# ── Companies with a new number ──────────────────────────────────────────────
def test_a_new_holding_company_counts_once_it_owns_the_old_one():
    old = body(Assets=[("2017-12-31",) * 2 + ("2018-02-20", 20e9), ("2018-09-30",) * 2 + ("2018-10-25", 21e9)],
               Revenues=[("2017-01-01", "2017-12-31", "2018-02-20", 11e9), ("2018-01-01", "2018-12-31", "2019-04-30", 5e9)])
    new = body(Assets=[("2018-06-30",) * 2 + ("2018-08-10", 5e6), ("2018-12-31",) * 2 + ("2019-03-18", 93e9)],
               Revenues=[("2018-01-01", "2018-12-31", "2019-03-18", 15e9)])
    table = fundamentals.history(fundamentals._merged(new, old)).set_index("filed")
    assert [str(d.date()) for d in table.index] == ["2018-02-20", "2018-10-25", "2019-03-18"]
    assert table["assets"].tolist() == [20e9, 21e9, 93e9] and table["revenue"].tolist() == [11e9, 11e9, 15e9]


# ── Shares ───────────────────────────────────────────────────────────────────
def shares(splits=None, cover=(), diluted=()):
    """The share count after each report, from the cover pages and the accounts."""
    line = lambda rows: [(day, day, filed, count) for day, filed, count in rows]
    ago = lambda filed, days: str((pd.Timestamp(filed) - pd.Timedelta(days=days)).date())
    facts = both(body(Revenues=[(ago(f, 394), ago(f, 30), f, 1e9) for f in sorted({r[1] for r in [*cover, *diluted]})]),
                 body("shares", "dei", EntityCommonStockSharesOutstanding=line(cover)))
    if diluted:
        facts["facts"]["us-gaap"].update(body("shares", WeightedAverageNumberOfDilutedSharesOutstanding=line(diluted))["facts"]["us-gaap"])
    splits = pd.Series({pd.Timestamp(d): r for d, r in (splits or {}).items()}, dtype=float)
    return fundamentals.history(facts, splits)["shares"].tolist()


def test_a_report_in_thousands_is_not_believed():
    cover = [("2020-01-31", "2020-02-07", 188e6), ("2020-03-31", "2020-05-05", 189e12), ("2020-06-30", "2020-07-31", 191e9), ("2020-09-30", "2020-10-30", 192e6)]
    diluted = [("2020-03-31", "2020-05-05", 190e6), ("2020-06-30", "2020-07-31", 190.5e6)]
    assert shares(cover=cover, diluted=diluted) == [188e6, 190e6, 190.5e6, 192e6]
    assert shares(cover=[("2020-01-31", "2020-02-07", 188.0), ("2020-03-31", "2020-05-05", 189e6)])[-1] == 189e6       # the first one was wrong


def test_a_real_change_counts_once_the_next_report_repeats_it():
    doubled = [("2020-01-31", "2020-02-07", 100e6), ("2020-04-30", "2020-05-07", 230e6), ("2020-07-31", "2020-08-07", 232e6)]
    assert shares(cover=doubled) == [100e6, 100e6, 232e6]
    assert shares(cover=[*doubled[:2], ("2020-07-31", "2020-08-07", 101e6)]) == [100e6, 100e6, 101e6]                 # it was a slip


@pytest.mark.parametrize("counted, filed, count", [
    ("2021-03-31", "2021-04-27", 90e6), ("2021-03-31", "2021-04-27", 270e6), ("2021-04-20", "2021-04-27", 270e6), ("2021-02-28", "2021-03-20", 270e6)],
    ids=["old shares", "new shares, counted the day before", "after the split", "new shares, reported before the split"])
def test_a_split_around_the_day_of_the_report_counts_once(counted, filed, count):
    """3 for 1 on 1 April."""
    cover = [("2021-01-31", "2021-02-15", 90e6), (counted, filed, count), ("2021-07-15", "2021-07-27", 271e6)]
    assert shares({"2021-04-01": 3.0}, cover=cover) == [270e6, 270e6, 271e6]


# ── Reading from the SEC ─────────────────────────────────────────────────────
@pytest.fixture
def sec(tmp_path, monkeypatch):
    """The SEC's answers by company number; a missing one is an error 404, an exception is raised."""
    answers = {}

    def ask(url):
        answer = {"sic": "3674"} if "submissions" in url else answers.get(int(url.split("CIK")[1][:10]), 404)
        if answer == 404 or answer == 503:
            raise httpx.HTTPStatusError("", request=httpx.Request("GET", url), response=httpx.Response(answer))
        return pickle.loads(pickle.dumps(answer))
    monkeypatch.setattr(filings, "_json", ask)
    monkeypatch.setattr(filings, "company_numbers", lambda: {f"S{i}": i for i in range(1, 41)} | {"XOM": 50})
    monkeypatch.setattr(fundamentals, "STORE", tmp_path / "accounts.db")
    monkeypatch.setattr(fundamentals, "split_history", lambda symbol: pd.Series(dtype=float))
    monkeypatch.setattr(fundamentals, "_price_then", lambda symbol: ("2026-02-10", 10.0))
    return answers


def year(value, filed="2026-02-10", assets=None):
    return body(Revenues=[(YEAR[0], YEAR[1], filed, value)], **({"Assets": [(YEAR[1], YEAR[1], filed, assets)]} if assets else {}))


def test_an_empty_answer_does_not_wipe_out_a_company(sec):
    sec[1] = year(5e9)
    assert fundamentals.collect(["S1"], 0) == 1 and len(fundamentals.load()) == 1
    for nothing in (404, {}, 503):
        sec[1] = nothing
        assert fundamentals.collect(["S1"], -1) == 0 and fundamentals.load()["revenue"].tolist() == [5e9]


def test_reports_the_sec_no_longer_has_are_kept(sec, monkeypatch):
    sec[1] = both(year(5e9, "2024-02-10"), body("shares", "dei", EntityCommonStockSharesOutstanding=[("2024-01-31",) * 2 + ("2024-02-10", 1e8)]))
    fundamentals.collect(["S1"], 0)
    monkeypatch.setattr(fundamentals, "split_history", lambda symbol: pd.Series({pd.Timestamp("2026-03-01"): 4.0}))       # split since then
    sec[1] = year(7e9, "2026-05-10")
    fundamentals.collect(["S1"], -1)
    table = fundamentals.load()
    assert table["revenue"].tolist() == [5e9, 7e9] and table["shares"].iloc[0] == 4e8


def test_without_its_former_number_a_company_is_asked_again(sec):
    sec[50] = year(3e9, "2026-05-10", 4e11)
    assert fundamentals.collect(["XOM"], 0) == 0 and fundamentals.load().empty
    sec[34088] = year(3e11, "2026-02-20", 4e11)
    assert fundamentals.collect(["XOM"], 0) == 1 and len(fundamentals.load()) == 2


def test_a_decision_waits_while_too_many_accounts_are_missing(sec):
    names = [f"S{i}" for i in range(1, 41)]
    sec.update({i: year(i * 1e9) if i > 6 else 503 for i in range(1, 41)})
    with pytest.raises(market_data.DataError, match="6 of 40"):
        fundamentals.collect(names, 0)
    assert fundamentals.load()["symbol"].nunique() == 34                             # what came is kept
    sec.update({i: year(1e9) for i in range(4, 7)})
    assert fundamentals.collect(names, 1) == 3                                       # only the missing ones are asked again


def test_accounts_are_looked_up_again_before_the_next_quarter(sec):
    sec[1] = year(5e9, str((pd.Timestamp.now() - pd.Timedelta(days=50)).date()))      # reported seven weeks ago
    fundamentals.collect(["S1"], 0)
    assert fundamentals.collect(["S1"], 0) == 1


# ── Renamed companies ────────────────────────────────────────────────────────
def test_a_renamed_company_is_found_under_its_new_ticker():
    days = pd.DatetimeIndex(["2014-06-02", "2021-06-01", "2023-06-01"])
    mask = universe.member_mask(days, pd.Index(["META", "FB", "CB", "WM", "TFC"]))
    assert mask["META"].tolist() == [True, True, True] and not mask["FB"].any()
    assert mask["CB"].tolist() == [True, True, True]                                  # ACE until 2016, which then took the name Chubb
    early = universe.member_mask(pd.DatetimeIndex(["2001-06-01", "2017-06-01"]), pd.Index(["CNC"]))
    assert early["CNC"].tolist() == [False, True]                                    # Conseco had the ticker of Centene before


def test_the_table_of_renamed_companies_fits_the_member_list():
    members = pd.read_csv(universe.MEMBERS_FILE, parse_dates=["start_date", "end_date"]).fillna({"end_date": pd.Timestamp("2100-01-01")})
    renamed = pd.read_csv(universe.RENAMED_FILE, parse_dates=["since", "until"])
    for r in renamed.itertuples():
        assert ((members["ticker"] == r.ticker) & (members["start_date"] <= r.since) & (members["end_date"] >= r.until)).any(), r
    for prices, periods in universe.intervals().dropna(subset=["prices"]).sort_values("start_date").groupby("prices"):
        assert (periods["start_date"].iloc[1:].to_numpy() >= periods["end_date"].iloc[:-1].to_numpy()).all(), prices    # never two companies at once
    assert set(universe.members_since("2026-12-24")) == set(members.loc[members["end_date"] > "2026-12-24", "ticker"])


def test_both_share_classes_have_the_reports(tmp_path, monkeypatch):
    monkeypatch.setattr(fundamentals, "STORE", tmp_path / "a.db")
    monkeypatch.setattr(filings, "STORE", tmp_path / "b.db")
    db = fundamentals._open()
    db.execute("INSERT INTO announcements VALUES ('1', 'GOOG', '2026-10-28T20:05:00.000Z'), ('2', 'NVDA', '2026-11-18T21:20:00.000Z')")
    db.commit(), db.close()
    table = fundamentals.announcements()
    assert sorted(table["symbol"]) == ["GOOG", "GOOGL", "NVDA"] and table["accepted"].is_monotonic_increasing


# ── Monthly choices ──────────────────────────────────────────────────────────
def test_a_stock_nobody_answered_about_is_kept_but_not_bought():
    days = pd.bdate_range("2026-01-01", periods=6)
    close = pd.DataFrame(100.0, days, list("ABCD"))
    scores = pd.DataFrame([[4, 3, 2, 1], [np.nan, np.nan, 2, np.nan]], days[[0, 3]], close.columns, dtype=float)
    asked = pd.DataFrame([[True] * 4, [True, False, True, True]], scores.index, close.columns)                       # B left the index
    held = lambda weights, i: "".join(weights.columns[weights.iloc[i] > 0])
    weights = hold_best(scores, close, held=2, keep=3, unscored=asked)
    assert held(weights, 1) == "AB" and held(weights, 4) == "AC"
    assert held(hold_best(scores, close, held=2, keep=3), 4) == "C"


def test_the_analyst_asks_again_at_once_and_only_after_the_month_ends(monkeypatch, tmp_path):
    days = pd.bdate_range("2026-10-01", "2026-12-31")
    panel = {"close": pd.DataFrame(1.0, days, list("AB"))}
    monkeypatch.setattr(llm_analyst, "STORE", tmp_path / "scores.db")
    monkeypatch.setattr(llm_analyst, "Files", lambda panel: type("F", (), {"card": lambda self, s, day, headlines: "card"})())
    monkeypatch.setattr(llm_analyst, "latest_headlines", lambda symbol, day: [])
    asked, answers = [], iter([{"A": (3, "x")}, {}, {}, {"B": (1, "y")}, {"A": (2, "z")}])

    def ask(cards, model):
        asked.append((model, "".join(cards)))
        return next(answers)
    monkeypatch.setattr(llm_analyst, "ask", ask)
    first, second = llm_analyst.MODELS
    added = llm_analyst.LLMAnalystStrategy.score_day(None, panel, days[-1], {first: pd.Index(["A", "B"]), second: pd.Index(["A", "B"])})
    assert asked == [(first, "AB"), (first, "B"), (second, "AB")] and added == 1


def test_only_headlines_of_that_evening_count(monkeypatch):
    news = [{"title": t, "time": time} for t, time in (("later", "2026-12-02T06:00:00+00:00"), ("evening", "2026-12-01T03:00:00+00:00"), ("before", "2026-11-28T12:00:00+00:00"))]
    monkeypatch.setattr(briefing, "headlines", lambda count, symbols, hours: news)
    assert llm_analyst.latest_headlines("A", pd.Timestamp("2026-11-30")) == ["evening", "before"]


def test_the_ranker_learns_only_what_was_known_in_december(tmp_path):
    from research import train_ranker
    days = pd.DatetimeIndex([d for d in pd.bdate_range("2009-01-01", "2012-12-31") if (d + pd.offsets.BDay(1)).month != d.month])
    index = pd.MultiIndex.from_product([days, [f"S{i}" for i in range(30)]])
    x = pd.DataFrame({n: np.random.default_rng(0).normal(size=len(index)) for n in (*train_ranker.ranker.PRICES, *train_ranker.ranker.ACCOUNTS)}, index)
    end = pd.Series(days[3:], days[:-3])

    def answer(poison_from):
        y = x["return_12m"] * 0.01
        known = end.reindex(index.get_level_values(0)).to_numpy()
        y[known >= np.datetime64(poison_from)] = 1e6                                # results nobody could know when 2012 is decided
        file = tmp_path / "d.pkl"
        file.write_bytes(pickle.dumps({"x": x, "target": y, "end": end, "month": None}))
        train_ranker._open.cache_clear()
        return train_ranker.walk("straight line", 2012, str(file)).iloc[:30]         # decided at the end of December 2011
    pd.testing.assert_frame_equal(answer("2011-12-15"), answer("2013-01-01"))
    assert not np.allclose(answer("2011-10-15"), answer("2013-01-01"))               # and it does notice what it may know
