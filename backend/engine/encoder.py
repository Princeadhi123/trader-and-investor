"""How much a company's own earnings releases are about AI infrastructure, read by Snowflake's text encoder.

The score is the closeness of the text to a description of that business, minus the closeness to the best
matching other industry, averaged over the last four releases. (Whether the text also predicts the next
weeks' price was tested too: research/earnings_text.py.)
It is known at the close of the day the release was public, never earlier.
"""
from functools import lru_cache

import numpy as np
import pandas as pd

from engine import filings, llm_client
from engine.config import BACKEND_DIR

MODELS_DIR = BACKEND_DIR / "engine" / "models"
ANCHOR_FILE = MODELS_DIR / "anchors.npz"
AI_TEXT = ("Artificial intelligence data center infrastructure: AI chips, GPUs, accelerators, high-bandwidth memory, "
           "networking, optical components, servers, power and cooling")
OTHER_TEXTS = (
    "Restaurants and consumer brands: same-store sales and menu prices.",
    "Banking: net interest income, loans, deposits and credit losses.",
    "Pharmaceuticals: clinical trials, drug approvals and patients.",
    "Oil and gas production, refining and drilling.",
    "Airlines and travel bookings: passengers, hotels, nights booked.",
    "Insurance premiums, underwriting and claims.",
    "Regulated electric and gas utility customers and rates.",
    "Payroll, consulting and business services.",
    "Retail stores, merchandise and e-commerce shoppers.",
    "Aerospace, defense contracts and aircraft deliveries.",
    "Consumer software subscriptions, advertising and digital media.",
)
RELEASES = 4                    # average of the last four quarters: one release alone is noisy
MAX_AGE_DAYS = 200              # an older release says little about today


@lru_cache(maxsize=1)
def _anchors() -> tuple[np.ndarray, np.ndarray]:
    """The encoded theme and the encoded other industries, asked once and then kept."""
    if ANCHOR_FILE.exists():
        with np.load(ANCHOR_FILE) as stored:
            return stored["ai"], stored["others"]
    vectors = llm_client.embed([AI_TEXT, *OTHER_TEXTS])
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    np.savez(ANCHOR_FILE, ai=vectors[0], others=vectors[1:])
    return vectors[0], vectors[1:]


def ai_scores(vectors: np.ndarray) -> np.ndarray:
    ai, others = _anchors()
    return vectors @ ai - (vectors @ others.T).max(axis=1)


def usable_from(accepted: pd.Series, days: pd.DatetimeIndex) -> np.ndarray:
    """Position of the first close at which a release was public. After 16:00 New York time: the next day's."""
    moment = accepted + pd.Timedelta(hours=8)               # 16:00 becomes midnight of the next day
    return days.searchsorted(moment.dt.normalize().to_numpy())


def ai_exposure(days: pd.DatetimeIndex, columns: pd.Index) -> pd.DataFrame:
    """Score per stock and day, from its latest releases. Empty when there is none from the last 200 days."""
    table, vectors = filings.load()
    out = pd.DataFrame(np.nan, index=days, columns=columns)
    if not len(table):
        return out
    table = table.assign(score=ai_scores(vectors), day=usable_from(table["accepted"], days))
    table["score"] = table.groupby("symbol")["score"].transform(lambda s: s.rolling(RELEASES, min_periods=1).mean())
    table = table[(table["day"] < len(days)) & table["symbol"].isin(columns)]
    grid = out.to_numpy(copy=True)
    grid[table["day"].to_numpy(), columns.get_indexer(table["symbol"])] = table["score"].to_numpy()
    return pd.DataFrame(grid, index=days, columns=columns).ffill(limit=MAX_AGE_DAYS * 5 // 7)
