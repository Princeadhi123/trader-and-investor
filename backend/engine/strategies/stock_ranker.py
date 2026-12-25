"""AI Stock Ranker: boosted decision trees that rank every S&P 500 company by its chance to beat its own industry.

The classic use of machine learning in stock picking (Gu, Kelly and Xiu, 2020), in the form that studies of 2025
still find strongest, trees instead of deep networks (arXiv 2511.18578). The model reads some 35 numbers per company
(ranker.py), learns from all earlier years, and its 20 best stocks are held; one that stays among the best 40 is kept.

Its target is the next three months' return against the company's own industry: that takes the ups and downs of whole
industries out of the lesson, and changes slowly enough to pay for its trades. It was chosen among six targets
on 2012-2019 (research/README.md). Scores of past months come from models that had only seen earlier years; the running
engine adds one row at each month end, and never changes an old one.
"""
import io
import logging
from typing import Optional

import numpy as np
import pandas as pd

from engine import files, fundamentals, ranker
from engine.config import BACKEND_DIR, DATA_DIR
from engine.market_data import Panel
from .base import Strategy, month_ends
from .stock_momentum import hold_best

logger = logging.getLogger(__name__)

MODELS_DIR = BACKEND_DIR / "engine" / "models" / "stock_ranker"
HISTORY_FILE = MODELS_DIR / "scores.parquet"               # walk-forward scores, made by research/train_ranker.py
LIVE_FILE = DATA_DIR / "ranker_scores.parquet"             # added by the running engine


def _read(path) -> Optional[pd.DataFrame]:
    try:
        return pd.read_parquet(io.BytesIO(files.read(path)))
    except FileNotFoundError:
        return None


def stored_scores() -> pd.DataFrame:
    """[month end x stock]: the higher, the better."""
    parts = [p for p in (_read(HISTORY_FILE), _read(LIVE_FILE)) if p is not None]
    if not parts:
        return pd.DataFrame()
    table = pd.concat(parts)
    return table[~table.index.duplicated(keep="last")].sort_index()


def model_year(year: int) -> Optional[int]:
    years = {int(p.stem.split("_")[1]) for p in MODELS_DIR.glob("trees_*.txt")}
    return max((y for y in years if y <= year), default=None)


def year_of(day: pd.Timestamp) -> int:
    """The year whose model decides on `day`: from 15 December on it is the next one's, because the stocks are held in that year."""
    return (day + pd.Timedelta(days=17)).year


def predict(table: pd.DataFrame, day: pd.Timestamp) -> pd.Series:
    """Scores from the newest model that may be used on `day`."""
    import lightgbm
    found = model_year(year_of(day))
    if found is None:
        raise RuntimeError("no trained model: run python -m research.train_ranker")
    models = [lightgbm.Booster(model_str=p.read_text(encoding="utf-8")) for p in sorted(MODELS_DIR.glob(f"trees_{found}_*.txt"))]
    return pd.Series(np.mean([m.predict(table[m.feature_name()]) for m in models], axis=0), table.index)


class StockRankerStrategy(Strategy):
    key = "stock_ranker"
    name = "AI Stock Ranker"
    summary = "Machine learning ranks all S&P 500 companies each month by price, accounts and industry. The 20 best are held."
    decides = "Once a month"
    universe = "stocks"
    uses_ai = True

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        close, scores = panel["close"], stored_scores()
        if not len(scores):                      # an empty plan would sell everything
            raise RuntimeError("no scores yet: run python -m research.train_ranker")
        # A decision made on a day this panel does not know (another market's holiday) counts from the next one
        scores = scores[(scores.index >= close.index[0]) & (scores.index <= close.index[-1])].reindex(columns=close.columns)
        return hold_best(scores, close)

    def prepare_live(self, panel: Panel) -> None:
        """Score all members once per month, from what was public at the month's last close."""
        days = panel["close"].index
        ends = np.flatnonzero(month_ends(days, self.universe))
        scores = stored_scores()
        last = scores.index[-1] if len(scores) else pd.Timestamp(0)
        if not len(ends) or last >= days[ends[-1]]:
            return
        members = panel["close"].columns
        fundamentals.collect(members)
        fundamentals.collect_announcements(members, str((days[-1] - pd.Timedelta(days=120)).date()))
        table = ranker.features(panel, ends[-1:])
        found = predict(table, days[ends[-1]]).unstack()
        old = _read(LIVE_FILE)
        content = io.BytesIO()
        pd.concat([p for p in (old, found.astype(np.float32)) if p is not None]).to_parquet(content)
        files.write(LIVE_FILE, content.getvalue())
        logger.info("Ranked %d companies at the close of %s", found.shape[1], days[ends[-1]].date())

    def signals(self, panel: Panel) -> pd.DataFrame:
        scores = stored_scores()
        if not len(scores):
            return pd.DataFrame()
        newest = scores.iloc[-1].dropna().sort_values(ascending=False)
        return pd.DataFrame({"rank": np.arange(1, len(newest) + 1), "score_pct": (newest * 100).round(2)}, index=newest.index)
