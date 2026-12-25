"""Every number on the Research page and in research/README.md:  python -m research.evaluate   (about two minutes)

The part about the AI arena is read from the files that research.arena and research.train_ranker write."""
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import date

import pandas as pd

from engine import backtester, encoder, intraday, simulator, theme
from engine.config import RESEARCH_DIR
from engine.strategies import llm_analyst
from engine.strategies.ai_suppliers import AISuppliersStrategy
from engine.strategies.base import month_ends
from engine.strategies.core_trend import CoreTrendStrategy
from engine.strategies.global_momentum import GlobalMomentumStrategy
from research import arena, earnings_text, orb, run_analyst, setups, train_ranker

LAST = str(date.today())
HOLD = backtester.BENCHMARKS
FUND_ERAS = (("2007-06-01", "2015-12-31"), ("2016-01-01", LAST), ("2024-01-01", LAST))
STOCK_ERAS = (("2018-07-02", "2022-12-31"), ("2023-01-01", LAST), ("2018-07-02", LAST))


def cell(equity: pd.Series) -> str:
    p = simulator.performance(equity)
    return f"{p['cagr_pct']:+.1f}% / {p['sharpe']:.2f} / {p['max_drawdown_pct']:.0f}%"


def compare(rows: dict, eras, panel, initial=10_000.0) -> dict:
    """rows: name -> weights, or a mix of funds to buy and hold."""
    funds, out = backtester.panel_of("funds"), []
    for name, what in rows.items():
        cells = []
        for a, b in eras:
            equity = (simulator.buy_and_hold(funds, what, a, b) if isinstance(what, dict)
                      else simulator.simulate(what, panel, a, b, initial=initial).equity)
            cells.append(cell(equity))
        out.append([name, *cells])
    label = lambda a, b: f"{a[:4]} to {b[:4]}"
    return {"columns": ["Growth a year / Sharpe / largest drop", *(label(a, b) for a, b in eras)], "rows": out}


# ── The AI arena ─────────────────────────────────────────────────────────────
TRENDS = {"columns": ["What is used in 2026", "What studies found", "Here"], "rows": [
    ["Machine learning that ranks stocks", "Decision trees do best, but large companies leave little to gain", "AI Stock Ranker"],
    ["LLMs that read reports and news", "One study found a strong gain from April 2025 to January 2026, another that such gains were memory", "LLM Analyst"],
    ["Transformers that follow trends in many markets", "The best published one had a Sharpe ratio of 0.93 after costs, its plain rule 0.45", "Trend Encoder"],
    ["LLM agents that trade on their own", "Most lost money in public contests", "Not built"],
    ["Large forecasting models (Kronos, Chronos, TimesFM)", "No gain in the crypto bot's own test", "Not built"]]}


def signed(value: float, digits: int = 1, unit: str = "") -> str:
    return f"{value:+.{digits}f}{unit}"


def chance_text(c: dict, used: dict) -> str:
    low, high = c["2020 to now"]["best"]
    return (f"Part of it is chance, because the training uses random numbers. So {c['groups'] * c['size']} trainings are averaged. "
            f"Groups of {c['size']} of them agreed on {c['same']:.0%} of the 20 best stocks, and the result of these stocks since 2020 went from {low:+.2f}% to {high:+.2f}% a month. "
            f"All {c['groups'] * c['size']} together made {used['2020 to now']['best']:+.2f}%.")


def arena_sections() -> list[dict]:
    markets = json.loads(arena.FILE.read_text(encoding="utf-8"))["markets"]
    won = sum(m["needed"].startswith("Yes") for m in markets.values())
    sections = [{"title": "AI trading in 2026, and what was built", "table": TRENDS, "text": [
        "A survey from 2026 sums up the research: no AI method has been shown to win after costs in every kind of market. So each method here trades next to the same trade without AI, in a paper account of its own. The page AI arena shows them side by side.",
        "The three leading methods were built and tested. " + (f"The AI beat the same trade without AI in {won} of 3 markets." if won else "In none of the three markets did the AI beat the same trade without AI by the usual test.")
        + " The next sections show the numbers."]}]
    titles = {"stocks": "AI arena: US stocks", "funds": "AI arena: world funds", "commodities": "AI arena: commodities"}
    for market, title in titles.items():
        m = markets[market]
        rows = [[r["name"], *(f"{c['growth']:+.1f}% / {c['sharpe']:.2f} / {c['drop']:.0f}%" if c else "–" for c in r["cells"])] for r in m["rows"]]
        sections.append({"title": title, "text": [m["about"], f"Is the AI needed here? {m['needed']}", *m["verdict"]],
                         "table": {"columns": ["Growth a year / Sharpe / largest drop", *m["periods"]], "rows": rows}})
    ranker = json.loads(train_ranker.TESTS_FILE.read_text(encoding="utf-8"))
    names = {"accounts": "Trees, prices and accounts (used)", "prices": "Trees, prices only", "texts": "Trees, with Snowflake's text encoder added",
             "straight line": "Straight-line model, no trees", "momentum": "Plain momentum, no learning"}
    eras, rows = ("2012 to 2019", "2020 to now"), []
    for key, name in names.items():
        found = [ranker["tests"][key].get(era) for era in eras]
        rows.append([name, *(x for f in found for x in ((signed(f["order"], 3), signed(f["t_order"]), signed(f["best"], 2, "%"), signed(f["t_best"])) if f else ("–",) * 4))])
    proven = any(v["t_order"] > 2 and v["t_best"] > 2 for k in ranker["tests"] if k != "momentum" for v in ranker["tests"][k].values())
    sections.append({"title": "What the AI Stock Ranker learned", "text": [
        "Each year's model learned from earlier years only. Rank correlation goes from -1 to 1 and says how well the ranking matched the next month. The other number is the return of the 20 best stocks minus the average stock, per month. "
        + ("Some versions passed the usual test." if proven else "No version reaches a t-value of 2, so none is proven. The texts did not add anything either."),
        chance_text(ranker["chance"], ranker["tests"]["accounts"]),
        "What today's model looks at most: " + ", ".join(n.lower().replace(", ", " over ") for n, _ in ranker["importance"][:8]) + ". No single number dominates."],
        "table": {"columns": ["Model", "Rank correlation, 2012-19", "t-value", "20 best, 2012-19", "t-value ", "Rank correlation since 2020", "t-value  ", "20 best since 2020", "t-value   "], "rows": rows}})
    return sections


def analyst_section() -> dict:
    found, rows = run_analyst.judge(backtester.panel_of("stocks")), []
    for name, t in found:
        rows.append([name, *(x for c, digits, unit in (("order", 3, ""), ("best", 2, "%")) for x in
                             (signed(t[c].mean(), digits, unit), signed(t[c].mean() / t[c].std() * len(t) ** 0.5), f"{(t[c] > 0).sum()} of {len(t)}"))])
    both, given = found[0][1], llm_analyst.stored()
    given = given[given["model"].isin(llm_analyst.MODELS)]
    ties = given.groupby(["day", "symbol"])["score"].mean().groupby("day").apply(lambda s: (s == s.nlargest(20).iloc[-1]).sum())
    chance = max(abs(both[c].mean() / both[c].std() * len(both) ** 0.5) for c in both) < 2
    return {"title": "Do LLMs pick better stocks?", "table": {"columns": ["Scores by", "Rank correlation", "t-value", "Months above 0", "20 best minus average, a month", "t-value ", "Months above 0 "], "rows": rows},
            "text": [f"Two LLMs scored 150 companies at {len(both)} month ends. All of these months came after the models' training ended, so they could not remember them.",
                     "The scores say little about the next month. " + ("The difference to zero is well within chance, so a good year of the LLM Analyst can be luck." if chance else "The result is larger than chance alone would explain.")
                     + " A year is a short test. The paper account keeps counting.",
                     f"One reason is that the models like almost every company: {(given['score'] > 0).mean():.0%} of their scores are above zero, although they were told that most shares deserve a score near 0. "
                     f"In a typical month {ties.median():.0f} companies share the score that decides who is among the best 20. The price trend then decides between them."]}


def funds_section() -> list[dict]:
    panel = backtester.panel_of("funds")
    mix = lambda m: backtester.mixed_weights(m)[0]
    main = compare({"Trend Investor (half XNAS and SMH Trend, half Strongest Markets)": mix({"core_trend": .5, "global_momentum": .5}),
                    "XNAS and SMH Trend": mix({"core_trend": 1.0}), "Strongest Markets": mix({"global_momentum": 1.0}),
                    "Breakout Vote": mix({"donchian": 1.0}), **{k: v for k, v in HOLD.items()}}, FUND_ERAS, panel)
    trend = compare({"200 days, 3% band (used)": CoreTrendStrategy().weights_history(panel),
                     "200 days, no band": CoreTrendStrategy((200,), 0).weights_history(panel),
                     "100 days": CoreTrendStrategy((100,), 0).weights_history(panel),
                     "50, 100 and 200 days (the crypto bot's rule)": CoreTrendStrategy((50, 100, 200), 0).weights_history(panel)}, FUND_ERAS, panel)
    top = compare({f"Strongest {k}{' (used)' if k == 5 else ''}": GlobalMomentumStrategy(k).weights_history(panel) for k in (3, 4, 5, 6)}, FUND_ERAS, panel)
    plain, voted = mix({"global_momentum": 1.0}), mix({"llm_overseer": 1.0})
    llm = compare({"Strongest Markets, plain rule": plain, "Weekly LLM Vote, three models": voted},
                  (("2016-01-08", "2020-12-31"), ("2021-01-01", "2026-04-30"), ("2016-01-08", LAST), ("2026-05-01", LAST)), panel)
    llm["columns"] = ["Growth a year / Sharpe / largest drop", "2016 to 2020", "2021 to Apr 2026", "All", "Since May 2026, unseen"]
    return [
        {"title": "The Trend Investor account", "table": main, "text": [
            "Holding XNAS and SMH made the most money. The Trend Investor gave up part of that growth and in return had a much smaller largest drop, in both periods.",
            "XNAS and SMH Trend was chosen on 2007 to 2015 only. The years after that confirmed it, which is a fairer test than picking the best rule on all years."]},
        {"title": "Which trend rule", "table": trend, "text": ["The crypto bot's rule was tried first. It leaves stock funds too often and buys them back higher."]},
        {"title": "How many markets to hold", "table": top, "text": ["Neighbouring settings give similar results, so the choice of five is not a lucky one. Three did best since 2024 because semiconductors and Korea led. That can turn quickly."]},
        {"title": "Do LLMs improve the rule?", "table": llm, "text": [
            "Three models on Snowflake voted on every position in 572 weeks, with names and dates hidden. The votes did not help: the result is slightly worse than the plain rule, and positions they raised did not do better the week after than positions they cut.",
            "So the votes are collected and shown every week, but not traded. The engine can switch them on when unseen weeks show an advantage. This agrees with studies from 2025 and 2026, linked below."]}]


def stocks_section() -> list[dict]:
    panel = backtester.panel_of("stocks")
    mask = panel["mask"]
    theme.rate_missing(mask, month_ends(mask.index, "stocks") & (mask.index >= "2018-05-01") | (mask.index == mask.index[-1]))
    group = theme.group(mask)

    class EncoderOnly(AISuppliersStrategy):
        def candidates(self, panel):
            return encoder.ai_exposure(mask.index, mask.columns).where(mask).rank(axis=1, ascending=False) <= 40

    class Everything(AISuppliersStrategy):
        def candidates(self, panel):
            return mask
    weigh = lambda strategy: strategy.weights_history(panel)
    table = compare({"AI Company Finder (all confirmed by the LLM, used)": weigh(AISuppliersStrategy()), "Only the 20 strongest of them": weigh(AISuppliersStrategy(20)),
                     "Only the 10 strongest of them": weigh(AISuppliersStrategy(10)), "Only the 5 strongest of them": weigh(AISuppliersStrategy(5)),
                     "Encoder alone, 40 closest stocks": weigh(EncoderOnly()),
                     "10 strongest of all 150 stocks": weigh(Everything(10)), **HOLD}, STOCK_ERAS, panel)
    wide = compare({"All 150 stocks (with 100,000 euros)": weigh(Everything())}, STOCK_ERAS, panel, initial=100_000)
    table["rows"].insert(6, wide["rows"][0])
    now = ", ".join(sorted(group.columns[group.iloc[-1]]))
    text = earnings_text.run(panel)
    return [
        {"title": "The AI Investor account", "table": table, "text": [
            f"Snowflake's encoder read {len(earnings_text.filings.load()[0]):,} earnings releases and made a shortlist of 80 stocks close to the theme. An LLM then rated what each company sells. Confirmed today: {now}.",
            "It did about as well as holding XNAS and SMH, and much better than the average stock. Most of its profit is the AI theme itself, which you already own.",
            "This strategy has no unseen test yet. About 20 versions were compared. The first, with the encoder alone, did worse than holding XNAS and SMH and let in a health-care landlord and a gold miner, so the LLM step was added. All of that happened after seeing the results of both periods. The live paper account is its first real test.",
            "Holding only the strongest companies often made more: the 5 strongest did better until 2022, and the 10 strongest after. But both lost almost half at their worst after 2023, so all confirmed companies are held. That was a choice for smaller drops, not a proven advantage.",
            "Three more warnings. The description of the theme was written in 2026, when everybody knew that AI infrastructure had won, and the LLM that rated old releases may know what happened later. Both make the history look better than it could have been. The LLM also makes mistakes: Ford and Medtronic were confirmed at times. And stocks that were taken over or failed are partly missing from free price data."]},
        {"title": "Does the text of a release predict the price?", "text": [
            "Tested on the 20 trading days after each release, learning only from earlier years. Rank correlation goes from -1 to 1, and a t-value under 2 means it could be chance. " + verdict(text)],
         "table": {"columns": ["Signal", "Releases", "Rank correlation", "t-value", "Best minus worst fifth", "t-value "],
                   "rows": [[k, f"{v['releases']:,}", f"{v['rank_corr']:+.3f}", f"{v['t_corr']:+.1f}", f"{v['spread_pct']:+.2f}%", f"{v['t_spread']:+.1f}"] for k, v in text.items()]}},
        setups_section(panel)]


def verdict(text: dict) -> str:
    works = [k for k, v in text.items() if v["t_corr"] > 2 and v["t_spread"] > 2]
    return ("Passed both tests: " + ", ".join(works) + ".") if works else "No signal passed, so none is traded."


def setups_section(panel) -> dict:
    edge = setups.edges(panel, 5)
    names = {"breakout_20d": "Breakout over 20 days", "bull_flag": "Bull flag", "reclaim_ma20": "Back over the 20-day average",
             "oversold": "Oversold", "oversold_bounce": "Oversold bounce", "oversold in uptrend": "Oversold in an uptrend"}
    rows = [[names.get(n, n), *(x for a, _ in setups.ERAS for x in (f"{int(r[f'n {a}']):,}", f"{r[f'edge {a}']:+.2f}%", f"{r[f't {a}']:+.1f}"))] for n, r in edge.iterrows()]
    return {"title": "The skill's daily chart setups", "table": {"columns": ["Held for 5 days", "Cases 2017-21", "Edge", "t-value", "Cases 2022-26", "Edge ", "t-value "], "rows": rows},
            "text": ["Return after each setup, minus the average of the same 150 stocks. No setup had an advantage that held in both periods, so none gets money."]}


def day_section() -> dict:
    bars, rows, days = intraday.history(intraday.liquid_universe(), max_age_hours=100), [], 0
    for stop, target, name in (("mid", 2.0, "Stop in the middle, target 2 times the risk (used)"), ("mid", 1.0, "Stop in the middle, target 1 time the risk"),
                               ("low", 2.0, "Stop at the bottom, target 2 times the risk"), ("low", 99.0, "Stop at the bottom, sold at the close")):
        t = orb.trades(bars, stop, target)
        days = t["date"].nunique()
        top = t[t.groupby("date")["rel_volume"].rank(ascending=False) <= 20]
        for which, x in (("all", t), ("20 most unusual volume", top)):
            rows.append([f"{name}, {which}", f"{len(x):,}", f"{(x['r'] > 0).mean():.0%}", f"{x['r'].mean():+.3f}", f"{x['r_free'].mean():+.3f}"])
    after, before = ([float(r[i]) for r in rows] for i in (3, 4))
    outcome = f"{sum(x < 0 for x in after)} of {len(rows)} variants lost money, {sum(x < 0 for x in before)} of them even without costs."
    return {"title": "The day trader: opening-range breakouts", "table": {"columns": ["Rule", "Trades", "Won", "Result per trade, in risks", "Without costs"], "rows": rows},
            "text": [f"Tested on the {days} days for which free 5-minute prices exist. A result of -0.1 means that a trade risking $50 lost $5 on average. {outcome}",
                     "Published studies found gains with this rule until 2023. Two months are a short test, but there is no evidence for it now. It therefore runs on a practice account that does not count."]}


LINKS = [
    ("Survey of AI in trading (arXiv 2609.04917)", "https://arxiv.org/abs/2609.04917"),
    ("DeePM, the trend Transformer (arXiv 2601.05975)", "https://arxiv.org/abs/2601.05975"),
    ("LLMs that score stocks every day (arXiv 2601.11958)", "https://arxiv.org/abs/2601.11958"),
    ("LLM trading gains that were memory (arXiv 2611.22177)", "https://arxiv.org/abs/2611.22177"),
    ("Trees against deep networks for stock returns (arXiv 2511.18578)", "https://arxiv.org/abs/2511.18578"),
    ("LiveTradeBench, LLM agents in live markets (arXiv 2511.03628)", "https://arxiv.org/abs/2511.03628"),
    ("LLM Trading Agents Earn Beta, Not Alpha (arXiv 2611.19530)", "https://arxiv.org/abs/2611.19530"),
    ("LLM-based investing strategies over the long run (arXiv 2505.07078)", "https://arxiv.org/abs/2505.07078"),
    ("StockBench: Can LLM Agents Trade Stocks Profitably In Real-world Markets? (arXiv 2510.02209)", "https://arxiv.org/abs/2510.02209"),
    ("Moskowitz, Ooi and Pedersen: Time series momentum", "https://doi.org/10.1016/j.jfineco.2011.11.003"),
    ("Zarattini, Barbon and Aziz: opening-range breakouts with unusual volume", "https://ideas.repec.org/p/chf/rpseri/rp2498.html"),
    ("The day-trader skill", "https://github.com/Jakeschincariol/day-trader-skill"),
    ("S&P 500 membership over time (MIT license)", "https://github.com/fja05680/sp500")]


def main() -> None:
    with ProcessPoolExecutor(3) as pool:                       # independent parts, side by side
        funds, stocks, day, analyst = (pool.submit(part) for part in (funds_section, stocks_section, day_section, analyst_section))
        parts = [*arena_sections(), analyst.result(), *funds.result(), *stocks.result(), day.result()]
    sections = [*parts,
                {"title": "What these tests cannot show", "links": LINKS, "text": [
                    "Prices come from free sources. European prices arrive about 15 minutes late, and tax is left out, except the 15% that the US keeps from dividends in the paper accounts.",
                    "Commissions follow Interactive Brokers' price list. Slippage is an estimate: 0.05% for euro funds, 0.15% for commodity notes that trade little and 0.03% for large US stocks.",
                    "Many rules were compared here, and the best of many always looks a little too good. Expect less than these tables show."]}]
    RESEARCH_DIR.joinpath("results.json").write_text(json.dumps({"made_on": LAST, "sections": sections}, indent=1, ensure_ascii=False), encoding="utf-8")
    lines = ["# Research notes", "", f"Made by `python -m research.evaluate` on {LAST}. After costs, in euros. The dashboard shows the same page.", ""]
    for s in sections:
        lines += [f"## {s['title']}", "", *(x for t in s["text"] for x in (t, ""))]
        if "table" in s:
            lines += ["| " + " | ".join(c.strip() for c in s["table"]["columns"]) + " |", "|---" * len(s["table"]["columns"]) + "|",
                      *("| " + " | ".join(r) + " |" for r in s["table"]["rows"]), ""]
        lines += [f"- [{text}]({url})" for text, url in s.get("links", [])]
    RESEARCH_DIR.joinpath("README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
