"""Walk-forward training and test of the AI Stock Ranker:  python -m research.train_ranker   (about 20 minutes)

For each year from 2012 on, the model learns only from months whose result was known when it is first asked, in December
before that year, and then scores that year's month ends. Those scores are what every backtest uses. The same is done with simpler inputs and
models, to see which part is worth anything:

    momentum        one number, last year's return: no learning at all
    straight line   ridge regression on all numbers
    prices          the trees, with prices only
    accounts        the trees, with prices and company accounts (used)
    texts           the same plus two numbers from Snowflake's text encoder (from 2020, when enough texts exist)
"""
import argparse
import json
import pickle
import tempfile
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from itertools import combinations
from pathlib import Path

import lightgbm
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

from engine import fundamentals, market_data, ranker, universe
from engine.config import RESEARCH_DIR
from engine.strategies.base import month_ends
from engine.strategies.stock_ranker import HISTORY_FILE, MODELS_DIR, year_of

FIRST, MONTHS = 2012, 3                                 # first test year; months of return the model learns to predict
SEEDS, GROUP, ROUNDS = 25, 5, 250                       # trainings that are averaged, so that chance decides little (see `chance`)
TREES = {"objective": "regression", "learning_rate": 0.03, "num_leaves": 15, "min_data_in_leaf": 300, "feature_fraction": 0.5,
         "bagging_fraction": 0.7, "bagging_freq": 1, "lambda_l2": 10, "num_threads": 2, "verbose": -1}
TESTS_FILE = RESEARCH_DIR / "ranker_tests.json"


def data() -> dict:
    fundamentals.collect(universe.members_since("2001-01-01"))
    panel = market_data.stock_panel(universe.members_since("2001-01-01"), "2000-01-01", 24 * 7)
    mask, days = ranker.members(panel), panel["close"].index
    rows = np.flatnonzero(month_ends(days, "stocks"))
    rows = rows[days[rows] >= "2001-01-15"]
    table = ranker.features(panel, rows, mask, texts=True)
    month = ranker.next_returns(panel, rows)
    return {"x": table, "month": month, "target": target(month, mask), "end": pd.Series(days[rows][MONTHS:], days[rows][:-MONTHS])}


def target(month: pd.DataFrame, mask: pd.DataFrame) -> pd.Series:
    """Place of the next three months' return among all members, after taking out the industry's average."""
    ahead = (1 + month.fillna(0.0)).rolling(MONTHS).apply(np.prod, raw=True).shift(1 - MONTHS) - 1
    ahead = ahead.where(month.notna() & mask.loc[month.index])
    code = fundamentals.industries().reindex(month.columns).fillna("").str[:2]
    groups = ahead.T.groupby(code)
    average = groups.transform("mean").T.where(groups.transform("count").T >= 3)
    own = ahead.sub(average.where(average.notna(), ahead.mean(axis=1).to_numpy()[:, None] * np.ones((1, ahead.shape[1]))))
    return (own.rank(axis=1, pct=True) - 0.5).stack()


@cache
def _open(file: str) -> dict:
    return pickle.loads(Path(file).read_bytes())


def walk(name: str, year: int, file: str) -> pd.DataFrame:
    """Scores for one year's month ends from what was known before it, one column for each training."""
    d = _open(file)
    x, y = d["x"], d["target"].reindex(d["x"].index)
    day = x.index.get_level_values(0)
    test, newest = np.array([year_of(q) for q in day]) == year, year > day.max().year - 1
    keep = name == "accounts" and newest                          # the running engine needs this year's and next year's models
    if name == "momentum" or not test.any() and not keep:
        return x.loc[test, ["return_12m"]].set_axis([0], axis=1)
    prices = [c for c in ranker.PRICES if c in x]
    columns = {"prices": prices, "texts": list(x.columns)}.get(name, [*prices, *ranker.ACCOUNTS])
    known = d["end"].reindex(day).to_numpy()                      # when each row's result was known
    train = (known < np.datetime64(f"{year - 1}-12-15")) & y.notna().to_numpy()     # year_of: from then on it decides
    if name == "straight line":
        return pd.DataFrame(Ridge(alpha=1000).fit(x.loc[train, columns], y[train]).predict(x.loc[test, columns]), x.index[test])
    models = [lightgbm.train({**TREES, "seed": seed}, lightgbm.Dataset(x.loc[train, columns], y[train]), ROUNDS) for seed in range(SEEDS)]
    if keep:
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        for seed, model in enumerate(models):
            (MODELS_DIR / f"trees_{year}_{seed}.txt").write_text(model.model_to_string(), encoding="utf-8")
    return pd.DataFrame({seed: model.predict(x.loc[test, columns]) if test.any() else [] for seed, model in enumerate(models)}, x.index[test])


def skill(scores: pd.Series, month: pd.DataFrame) -> pd.DataFrame:
    """How well scores ordered the stocks each month: rank correlation with the next month's return ("order"), and the
    20 best against the average in percent ("best")."""
    groups = pd.concat([scores, month.stack()], axis=1, keys=["score", "later"]).dropna().groupby(level=0)
    return pd.DataFrame({
        "order": groups.apply(lambda g: g["score"].corr(g["later"], method="spearman")),
        "best": groups.apply(lambda g: g.loc[g["score"].rank(ascending=False, method="first") <= 20, "later"].mean() - g["later"].mean()) * 100})


def judge(scores: pd.Series, month: pd.DataFrame) -> dict:
    table, out = skill(scores, month), {}
    order, best = table["order"], table["best"]
    for label, a, b in (("2012 to 2019", "2011-12", "2019-11"), ("2020 to now", "2019-12", "2100-01")):
        o, p = order.loc[a:b], best.loc[a:b]
        if len(o) > 12 and o.index[0] <= pd.Timestamp(a) + pd.Timedelta(days=62):
            out[label] = {"months": len(o), "order": float(o.mean()), "t_order": float(o.mean() / o.std() * len(o) ** 0.5),
                          "best": float(p.mean()), "t_best": float(p.mean() / p.std() * len(p) ** 0.5)}
    return out


def chance(scores: pd.DataFrame, month: pd.DataFrame) -> dict:
    """How much hangs on the random numbers of the training: the lowest and highest result of smaller groups of the same
    trainings, and how many of the 20 best two such groups have in common."""
    groups = [scores.loc[:, i:i + GROUP - 1].mean(axis=1) for i in range(0, SEEDS, GROUP)]
    results = [judge(g, month) for g in groups]
    best = [g.groupby(level=0).rank(ascending=False, method="first") <= 20 for g in groups]
    same = [(a & b).sum() / a.sum() for a, b in combinations(best, 2)]
    return {"groups": len(groups), "size": GROUP, "same": float(np.mean(same)),
            **{era: {k: [min(r[era][k] for r in results), max(r[era][k] for r in results)] for k in ("order", "best")} for era in results[0]}}


def importance() -> list[tuple[str, float]]:
    """Which numbers the newest model uses most, in percent."""
    newest = sorted(MODELS_DIR.glob("trees_*.txt"))[-SEEDS:]
    models = [lightgbm.Booster(model_str=p.read_text(encoding="utf-8")) for p in newest]
    total = pd.Series(np.mean([m.feature_importance("gain") for m in models], axis=0), models[0].feature_name())
    return [(ranker.NAMES[n], round(float(v), 1)) for n, v in (total / total.sum() * 100).sort_values(ascending=False).items()]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--only-models", action="store_true", help="skip the comparisons")
    args = parser.parse_args()
    d = data()
    print(f"{len(d['x']):,} rows, {d['x'].shape[1]} numbers each", flush=True)
    names = ["accounts"] if args.only_models else ["accounts", "momentum", "straight line", "prices", "texts"]
    years = range(FIRST, d["x"].index.get_level_values(0).max().year + 2)
    tests, luck = {}, {}
    with tempfile.TemporaryDirectory() as folder, ProcessPoolExecutor(args.processes) as pool:
        file = Path(folder) / "data.pkl"
        file.write_bytes(pickle.dumps(d))
        for name in names:
            own = [y for y in years if y >= 2020 or name != "texts"]
            scores = pd.concat([part for part in pool.map(walk, [name] * len(own), own, [str(file)] * len(own)) if len(part)])
            average = scores.mean(axis=1)
            tests[name] = judge(average, d["month"])
            print(name, json.dumps(tests[name]), flush=True)
            if name == "accounts":
                luck = chance(scores, d["month"])
                print("chance", json.dumps(luck), flush=True)
                HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
                average.unstack().astype(np.float32).dropna(axis=1, how="all").to_parquet(HISTORY_FILE)
    if not args.only_models:
        TESTS_FILE.write_text(json.dumps({"tests": tests, "chance": luck, "importance": importance()}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
