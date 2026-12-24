"""Do earnings releases, read by the text encoder, say where a stock goes next?  python -m research.earnings_text

For every release: the return from the next morning's opening until 20 trading days later, minus the
average of the 150 most traded stocks over the same days. A ridge regression on the encoded text learns
from releases whose 20 days ended before the year it is tested on. Compared with the simplest signal there
is, the stock's own jump on the news (post-earnings drift).
"""
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from engine import encoder, filings, universe

HOLD = 20
YEARS = range(2020, 2027)


def events(panel) -> tuple[pd.DataFrame, np.ndarray]:
    """One row per release of a stock that was in the universe that day."""
    table, vectors = filings.load()
    close, open_, mask = panel["close"], panel["open"], panel["mask"]
    days = close.index
    daily = close.pct_change(fill_method=None)
    market = daily.where(mask).mean(axis=1)
    table = table.assign(t=encoder.usable_from(table["accepted"], days), row=np.arange(len(table)))
    table = table[table["symbol"].isin(close.columns) & (table["t"] > 0) & (table["t"] + HOLD < len(days))]
    c, o, m = close.to_numpy(), open_.to_numpy(), mask.to_numpy()
    growth = np.cumprod(1 + market.fillna(0).to_numpy())
    j, t = close.columns.get_indexer(table["symbol"]), table["t"].to_numpy()
    table["jump"] = c[t, j] / c[t - 1, j] - 1 - market.to_numpy()[t]
    # The market's own way from the close to the next opening is not known per day; it is the same for all stocks of a day
    table["later"] = c[t + HOLD, j] / o[t + 1, j] - growth[t + HOLD] / growth[t]
    table["date"], table["ends"], table["member"] = days[t], days[t + HOLD], m[t, j]
    table = table[table["member"] & table["later"].notna() & table["jump"].notna()]
    return table, vectors[table["row"].to_numpy()]


def text_signal(table: pd.DataFrame, vectors: np.ndarray) -> pd.Series:
    out = pd.Series(np.nan, table.index)
    target = table["later"].clip(-0.3, 0.3)
    for year in YEARS:
        train = (table["ends"] < pd.Timestamp(year, 1, 1)).to_numpy()
        test = (table["date"].dt.year == year).to_numpy()
        if train.sum() < 500 or not test.any():
            continue
        scale = StandardScaler().fit(vectors[train])
        model = Ridge(alpha=3e4).fit(scale.transform(vectors[train]), target[train])          # strong shrinkage: 1,024 inputs, little signal
        out[test] = model.predict(scale.transform(vectors[test]))
    return out


def judge(table: pd.DataFrame, signal: pd.Series) -> dict:
    """Rank correlation per quarter, and the best fifth minus the worst fifth."""
    data = table.assign(signal=signal).dropna(subset=["signal"])
    quarter = data.groupby(data["date"].dt.to_period("Q"))
    ic = quarter.apply(lambda g: g["signal"].corr(g["later"], method="spearman") if len(g) >= 40 else np.nan, include_groups=False).dropna()
    fifth = quarter["signal"].rank(pct=True)
    spread = data["later"][fifth > 0.8].groupby(data["date"].dt.to_period("Q")).mean() - data["later"][fifth <= 0.2].groupby(data["date"].dt.to_period("Q")).mean()
    t = lambda x: float(x.mean() / x.std() * np.sqrt(len(x)))
    return {"releases": len(data), "quarters": len(ic), "rank_corr": float(ic.mean()), "t_corr": t(ic),
            "spread_pct": float(spread.mean() * 100), "t_spread": t(spread.dropna())}


def run(panel=None) -> dict[str, dict]:
    if panel is None:
        panel = universe.load(max_age_hours=100)
        panel["mask"] = universe.traded_mask(panel)
    table, vectors = events(panel)
    text = text_signal(table, vectors)
    seen = text.notna()
    rank = lambda s: s[seen].rank(pct=True)
    return {"Text, read by the encoder": judge(table, text), "Jump on the news": judge(table, table["jump"].where(seen)),
            "Both, averaged": judge(table, rank(text) + rank(table["jump"])),
            "AI score of the text": judge(table, pd.Series(encoder.ai_scores(vectors), table.index).where(seen))}


if __name__ == "__main__":
    print(pd.DataFrame(run()).T.round(3).to_string())
