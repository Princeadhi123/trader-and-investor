"""The AI arena on the past:  python -m research.arena   (two to three minutes)

Every contestant trades the past with the same code, costs and order sizes as its live account, 10,000 euros each.
Two periods are kept apart. Everything that could be chosen, such as the AI's target, its number of training rounds
or the length of a trend, was chosen on the first one, so the second one is the honest test. The LLM Analyst can only be tested on
2026: the models may remember older years. Writes arena.json for the dashboard.
"""
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import date

import numpy as np
import pandas as pd

from engine import arena, backtester, market_data, simulator, universe
from engine.config import RESEARCH_DIR
from engine.instruments import COMMODITIES, FUNDS
from engine.planner import COMMODITY_START, FUND_START
from engine.strategies import STRATEGIES

FILE = RESEARCH_DIR / "arena.json"
LAST = str(date.today())
EARLY, LATE, UNSEEN = ("2012-01-02", "2019-12-31"), ("2020-01-01", LAST), ("2026-01-01", LAST)
LABEL = {EARLY: "2012 to 2019", LATE: "2020 to now", UNSEEN: "2026 only"}
# market -> periods, methods in the order of the table, (AI, same trade without AI) pairs to compare
PLAN = {
    "stocks": ((EARLY, LATE, UNSEEN), ("stock_ranker", "llm_analyst", "ai_suppliers", "stock_momentum", "hold_sp500"),
               (("stock_ranker", "stock_momentum"), ("llm_analyst", "stock_momentum"))),
    "funds": ((EARLY, LATE), ("trend_encoder", "trend_rule", "hold_funds"), (("trend_encoder", "trend_rule"),)),
    "commodities": ((EARLY, LATE), ("trend_encoder_commodities", "trend_rule_commodities", "hold_commodities"),
                    (("trend_encoder_commodities", "trend_rule_commodities"),)),
}
EXTRA = {"ai_suppliers": "Your AI Investor account"}
FROM = {"llm_analyst": "2025-12-31", "ai_suppliers": "2018-07-02"}          # no fair test before
WHY = {"llm_analyst": "It could remember these years", "ai_suppliers": "Too few reports before 2018"}


def panel_for(market: str):
    if market == "funds":
        return market_data.fund_panel(FUNDS, FUND_START, 24)
    if market == "commodities":
        return market_data.fund_panel(COMMODITIES, COMMODITY_START, 24)
    panel = universe.load("2010-06-01", 24)
    panel["mask"] = universe.traded_mask(panel)
    return panel


def monthly(equity: pd.Series) -> pd.Series:
    ends = equity.groupby(equity.index.to_period("M")).last()
    return ends / ends.shift(1).fillna(equity.iloc[0]) - 1


def difference(ai: pd.Series, plain: pd.Series) -> dict:
    """What the AI added per year, in percent, and its t-value: under 2 it may well be chance."""
    gap = (monthly(ai) - monthly(plain)).dropna()
    return {"per_year": float(gap.mean() * 1200), "t": float(gap.mean() / gap.std() * len(gap) ** 0.5), "months": len(gap)}


def held(ai: pd.DataFrame, plain: pd.DataFrame, plain_equity: pd.Series) -> dict:
    """How much the AI had invested next to the plain rule since 2020: on average, and in the year it held least."""
    ours, rule = (w.loc[LATE[0]:].sum(axis=1) for w in (ai, plain))
    yearly = ours.groupby(ours.index.year).mean() / rule.groupby(rule.index.year).mean()
    year = int(yearly.idxmin())
    then, before = plain_equity[plain_equity.index.year == year], plain_equity[plain_equity.index.year < year]
    return {"average": float(ours.mean() / rule.mean()), "year": year, "least": float(yearly.min()),
            "rule_gained": float(then.iloc[-1] / (before.iloc[-1] if len(before) else then.iloc[0]) * 100 - 100)}


def test(market: str) -> dict:
    periods, methods, duels = PLAN[market]
    panel, funds = panel_for(market), panel_for("funds") if market == "stocks" else None
    weights = {}
    for key in methods:
        own = funds if key == "hold_sp500" else panel
        w = STRATEGIES[key].weights_history(own)
        weights[key] = w.loc[:, (w > 0).any()], own
    runs, rows = {}, []
    for key in methods:
        cells = []
        for a, b in periods:
            if pd.Timestamp(a) + pd.Timedelta(days=5) < pd.Timestamp(FROM.get(key, "2000-01-01")):
                cells.append(None)
                continue
            result = simulator.simulate(*weights[key], a, b, initial=arena.START_CASH)
            p = simulator.performance(result.equity)
            runs[key, a] = result.equity
            cells.append({"growth": p["cagr_pct"], "sharpe": p["sharpe"], "drop": p["max_drawdown_pct"], "vol": p["vol_pct"], "turnover": result.turnover})
        role = next((c.role for c in arena.CONTESTANTS if c.strategy == key), EXTRA.get(key))
        rows.append({"strategy": key, "name": STRATEGIES[key].name, "role": role, "cells": cells, "why": WHY.get(key)})
    compared = [{"ai": ai, "plain": plain, "periods": [difference(runs[ai, a], runs[plain, a]) if (ai, a) in runs else None for a, _ in periods],
                 "held": held(weights[ai][0], weights[plain][0], runs[plain, LATE[0]]) if ai.startswith("trend_encoder") else None} for ai, plain in duels]
    whole = {}
    for key in methods:
        if FROM.get(key) is None:
            whole[key] = simulator.simulate(*weights[key], EARLY[0], LAST, initial=arena.START_CASH).equity
    known = universe.coverage(panel) if market == "stocks" else {}
    return {"periods": [LABEL[p] for p in periods], "rows": rows, "duels": compared,
            "missing": {str(y): float(1 - known[y]) for y in (2012, 2020) if y in known},
            "lines": {k: backtester.points(e.iloc[::-5][::-1]) for k, e in whole.items()}}


def signed(value: float) -> str:
    return "0.0" if abs(value) < 0.05 else f"{value:+.1f}"


def words(market: str, r: dict) -> dict:
    """The verdict in plain words, from the numbers alone."""
    name = {x["strategy"]: x["name"] for x in r["rows"]}
    cells = {x["strategy"]: x["cells"] for x in r["rows"]}
    late = r["periods"].index(LABEL[LATE])
    out, wins, losses = [], [], []
    for duel in r["duels"]:
        parts = []
        for label, d in zip(r["periods"], duel["periods"]):
            if d:
                parts.append(f"{signed(d['per_year'])}% a year in {label} (t {signed(d['t'])})".replace("in 2020 to now", "since 2020").replace("in 2026 only", "in 2026").replace("in 2012 to 2019", "from 2012 to 2019"))
        known = [d for label, d in zip(r["periods"], duel["periods"]) if d and label != LABEL[UNSEEN]] or [d for d in duel["periods"] if d]
        good = all(d["per_year"] > 0 for d in known) and known[-1]["t"] > 2
        wins.append(good)
        losses.append(known[-1]["t"] < -2)
        out.append(f"{name[duel['ai']]} against {name[duel['plain']]}: {'; '.join(parts)}. "
                   + ("That is a real advantage by the usual test." if good else "A t-value under 2 can be chance, so this is no proof that the AI helps."
                      if known[-1]["per_year"] > 0 else "The AI was clearly worse." if losses[-1] else "The AI did not help."))
        h = duel["held"]
        if h and not good and h["average"] < 0.9:
            out.append(f"Why: it was careful at the wrong time. Since 2020 it had {h['average']:.0%} as much invested as the rule, and least in {h['year']}, only {h['least']:.0%}. "
                       f"The rule made {h['rule_gained']:+.0f}% that year.")
    tested = [k for k in cells if all(cells[k][i] for i in range(late + 1))]
    best = [max(tested, key=lambda k: cells[k][i]["sharpe"]) for i in range(late + 1)]
    out.append(f"Best result for the risk taken: {name[best[0]]} until 2019 and {name[best[1]]} since 2020." if best[0] != best[1]
               else f"Best result for the risk taken in both periods: {name[best[0]]}.")
    if "ai_suppliers" in cells:
        out.append("The AI Company Finder, the strategy of your AI Investor, was chosen when all these years were known, so its row is not a fair test. Its paper account is.")
    if r["missing"]:
        out.append("Keep in mind: there are no free prices for many companies that went bankrupt or were bought. "
                   + " and ".join(f"{share:.0%} of the index's members of {year}" for year, share in r["missing"].items())
                   + " are missing. That makes every method that picks stocks look better than it was, compared with holding the index.")
    return {"needed": "Yes, by the usual test." if any(wins) else "No, it did clearly worse." if all(losses) else "Not by the evidence so far.", "verdict": out}


ABOUT = {"stocks": "20 stocks at a time from the S&P 500, chosen once a month. AI Company Finder and Strongest Stocks choose among the 150 most traded.",
         "funds": "18 euro funds on stocks, bonds and commodities, decided once a week.",
         "commodities": "14 commodity notes in euros, decided once a week. Ten of them trade little, so they pay three times the slippage."}


def main() -> None:
    with ProcessPoolExecutor(3) as pool:
        jobs = {market: pool.submit(test, market) for market in PLAN}
        markets = {market: job.result() for market, job in jobs.items()}
    for market, r in markets.items():
        r.update(words(market, r), about=ABOUT[market])
        print(f"\n== {market}: {r['needed']}")
        for row in r["rows"]:
            print(f"  {row['name']:26}", " | ".join(f"{c['growth']:+6.1f}% {c['sharpe']:5.2f} {c['drop']:4.0f}% x{c['turnover']:.1f}" if c else f"{'-':>24}" for c in row["cells"]))
        print("\n".join("  " + v for v in r["verdict"]))
    FILE.write_text(json.dumps({"made_on": LAST, "markets": markets}, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
