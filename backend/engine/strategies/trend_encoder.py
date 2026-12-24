"""Trend Encoder: a small Transformer encoder that decides how much of each trend to follow.

Follows DeePM (arXiv 2601.05975, 2026), the strongest published trend model we found:
- it is trained on the result itself, the Sharpe ratio after costs, instead of on price forecasts;
- every market looks at the others before deciding, a part that starts switched off;
- the worst quarters count more in training.

Each market's last 60 days are cut into 12 patches of 5 days. Two encoder layers read them, a third one looks across
markets. The answer is a position between 0 and 1.5 slots. An untrained network answers exactly the plain rule
(1 above the 200-day average, 0 below, with a 3% band); training teaches it when to deviate from that. So it can also
buy before a trend is official, or leave early.

It learns from about 70 markets since 2001 (research/train_trend_encoder.py), more than it trades, because 18 markets
alone are too few to learn from. Weights are stored per test year: encoder_2025.npz only saw data from before 2025,
and each date is scored with its own year's model. Scoring is plain NumPy; the engine does not need PyTorch.
"""
import logging
from functools import lru_cache
from typing import Optional

import numpy as np
import pandas as pd

from engine.config import BACKEND_DIR
from engine.instruments import FUND_BY_SYMBOL
from engine.market_data import Panel
from .base import Strategy, cap, realized_vol

logger = logging.getLogger(__name__)

WEIGHTS_DIR = BACKEND_DIR / "engine" / "models" / "trend_encoder"
SEQ_DAYS, PATCH_DAYS, HEADS = 60, 5, 4
MAX_SIZE = 1.5
GROUPS = ("Equity", "Bond", "Commodity")
FEATURES = ("ret_1", "ret_5", "ret_21", "ret_63", "ret_126", "ret_252", "macd_8_24", "macd_16_48", "macd_32_96", "vol_ratio",
            "sma200_gap", "high_gap", "rule", "stocks_21", "stocks_200", "stocks_vol", "bonds_63", "breadth", *(f"is_{g}" for g in GROUPS))
STOCKS, BONDS = ("SXR8.DE", "SPY"), ("IS04.DE", "TLT")          # what every market sees of the world, whichever is there
VOL_TARGET, WINDOW, BAND = 0.25, 200, 0.03


def trend_state(close: pd.DataFrame) -> pd.DataFrame:
    """The plain rule: 1 from 3% above the 200-day average until 3% below it."""
    average = close.rolling(WINDOW).mean()
    state = pd.DataFrame(np.nan, close.index, close.columns).mask(close > average * (1 + BAND), 1.0).mask(close < average * (1 - BAND), 0.0)
    return state.ffill().fillna(0.0)


def slots(close: pd.DataFrame) -> pd.DataFrame:
    """The size of a full position: an equal slot per market with a year of history, calmer markets larger."""
    listed = close.notna() & (close.notna().cumsum() >= 252)
    return listed.astype(float).div(listed.sum(axis=1).clip(lower=1), axis=0) * (VOL_TARGET / realized_vol(close).clip(lower=0.05)).clip(upper=3)


def build_features(close: pd.DataFrame, world: pd.DataFrame, groups: dict[str, str]) -> np.ndarray:
    """[days, markets, features], each known at that day's close. `world` holds the stock and bond market."""
    returns = close.pct_change(fill_method=None)
    daily_vol = returns.ewm(span=60, min_periods=30).std().clip(lower=1e-3)

    def scaled(prices, days: int, vol):
        return prices.pct_change(days, fill_method=None) / (vol * np.sqrt(days))

    def macd(short: int, long: int) -> pd.DataFrame:
        gap = (close.ewm(span=short, min_periods=long).mean() - close.ewm(span=long, min_periods=long).mean()) / (close * daily_vol)
        return gap / gap.rolling(252, min_periods=60).std()

    def everywhere(series: pd.Series) -> pd.DataFrame:
        values = series.reindex(close.index, method="ffill").to_numpy()
        return pd.DataFrame(np.repeat(values[:, None], close.shape[1], axis=1), close.index, close.columns)

    stocks = world[next(s for s in STOCKS if s in world)].dropna()
    bonds = world[next(s for s in BONDS if s in world)].dropna()
    stock_vol, bond_vol = (s.pct_change().ewm(span=60, min_periods=30).std().clip(lower=1e-3) for s in (stocks, bonds))
    average = close.rolling(100).mean()
    columns = {
        **{f"ret_{d}": scaled(close, d, daily_vol) for d in (1, 5, 21, 63, 126, 252)},
        **{f"macd_{s}_{l}": macd(s, l) for s, l in ((8, 24), (16, 48), (32, 96))},
        "vol_ratio": np.log(returns.rolling(20).std().clip(lower=1e-5) / returns.rolling(120).std().clip(lower=1e-5)),
        "sma200_gap": (close / close.rolling(200).mean() - 1) / (daily_vol * np.sqrt(200)),
        "high_gap": (close / close.rolling(252, min_periods=120).max() - 1) / (daily_vol * np.sqrt(252)),
        "rule": trend_state(close) * 2 - 1,
        "stocks_21": everywhere(scaled(stocks, 21, stock_vol)),
        "stocks_200": everywhere((stocks / stocks.rolling(200).mean() - 1) / (stock_vol * np.sqrt(200))),
        "stocks_vol": everywhere(np.log(stock_vol * np.sqrt(252) / 0.18) * 2),
        "bonds_63": everywhere(scaled(bonds, 63, bond_vol)),
        "breadth": everywhere(((close > average).sum(axis=1) / average.notna().sum(axis=1).clip(lower=1)) * 2 - 1),
        **{f"is_{g}": pd.DataFrame([[1.0 if groups.get(s) == g else 0.0 for s in close.columns]] * len(close), close.index, close.columns) for g in GROUPS},
    }
    stacked = np.stack([columns[name].to_numpy(dtype=float) for name in FEATURES], axis=-1)
    return np.clip(np.nan_to_num(stacked, nan=0.0, posinf=4.0, neginf=-4.0), -4, 4).astype(np.float32)


def rule_logit(rule: np.ndarray) -> np.ndarray:
    """Where the network starts: 1 slot where the rule holds a market, almost nothing where it does not."""
    return np.where(rule > 0, -np.log(MAX_SIZE - 1), -4.0).astype(np.float32)


# ── NumPy forward pass (mirrors research/train_trend_encoder.py) ─────────────
def _layer_norm(x, p, name):
    return (x - x.mean(-1, keepdims=True)) / np.sqrt(x.var(-1, keepdims=True) + 1e-5) * p[f"{name}.weight"] + p[f"{name}.bias"]


def _linear(x, p, name):
    return x @ p[f"{name}.weight"].T + p[f"{name}.bias"]


def _block(x, p, name, members=None):
    h = _layer_norm(x, p, f"{name}.norm1")
    b, n, d = h.shape
    q, k, v = (a.reshape(b, n, HEADS, d // HEADS).transpose(0, 2, 1, 3) for a in np.split(_linear(h, p, f"{name}.qkv"), 3, axis=-1))
    scores = q @ k.transpose(0, 1, 3, 2) / np.sqrt(d // HEADS)
    if members is not None:
        scores = np.where(members[:, None, None, :], scores, -1e9)
    scores = np.exp(scores - scores.max(-1, keepdims=True))
    mixed = (scores / scores.sum(-1, keepdims=True)) @ v
    x = x + _linear(mixed.transpose(0, 2, 1, 3).reshape(b, n, d), p, f"{name}.proj")
    return x + _linear(np.maximum(_linear(_layer_norm(x, p, f"{name}.norm2"), p, f"{name}.fc1"), 0), p, f"{name}.fc2")


def forward(params: dict, sequences: np.ndarray, rule: np.ndarray, members: np.ndarray) -> np.ndarray:
    """members [days, markets] marks the markets with enough history; sequences [members.sum(), SEQ_DAYS, features] and
    rule [members.sum()] hold those only. Returns [days, markets] positions between 0 and MAX_SIZE slots."""
    importance = np.exp(params["select"] - params["select"].max())
    x = sequences * (importance / importance.sum() * len(importance))
    x = _linear(x.reshape(len(x), SEQ_DAYS // PATCH_DAYS, -1), params, "embed") + params["pos"]
    x = _block(_block(x, params, "time1"), params, "time2")[:, -1]
    own = np.zeros((*members.shape, x.shape[-1]), x.dtype)
    own[members] = x
    mixed = own + params["rezero"] * (_block(own, params, "assets", members) - own)
    logits = _linear(_layer_norm(mixed, params, "norm"), params, "head")[..., 0]
    start = np.full(members.shape, -4.0, np.float32)
    start[members] = rule_logit(rule)
    return MAX_SIZE / (1 + np.exp(-(logits + start))) * members


@lru_cache(maxsize=32)
def load_models(year: int) -> list[dict]:
    """Several networks, trained only on data from before `year`."""
    path = WEIGHTS_DIR / f"encoder_{year}.npz"
    if not path.exists():
        return []
    with np.load(path) as stored:
        seeds = sorted({key.split("/")[0] for key in stored.files})
        return [{key.split("/", 1)[1]: stored[key] for key in stored.files if key.startswith(f"{seed}/")} for seed in seeds]


def years_trained() -> list[int]:
    return sorted(int(p.stem.split("_")[1]) for p in WEIGHTS_DIR.glob("encoder_*.npz"))


def model_year(year: int) -> Optional[int]:
    """The model that may be used in `year`: its own, or the newest older one until the yearly training has run."""
    return max((y for y in years_trained() if y <= year), default=None)


def sizes(close: pd.DataFrame, world: pd.DataFrame, days: Optional[np.ndarray] = None) -> pd.DataFrame:
    """Position per market and day in slots. Before the first model, and without any, it is the plain rule."""
    rules = trend_state(close).to_numpy()
    out = rules.copy()
    members = (close.notna() & (close.notna().cumsum() >= 252)).to_numpy()
    wanted = np.arange(len(close)) if days is None else np.asarray(days)
    wanted = wanted[wanted >= SEQ_DAYS - 1]
    used = np.array([model_year(y) or 0 for y in close.index.year[wanted]])
    if used.any():
        table = build_features(close, world, {s: FUND_BY_SYMBOL[s].group for s in close.columns if s in FUND_BY_SYMBOL})
        windows = np.lib.stride_tricks.sliding_window_view(table, SEQ_DAYS, axis=0)
    for year in np.unique(used[used > 0]):
        mine = wanted[used == year]
        for part in np.array_split(mine, len(mine) // 128 + 1):
            day, market = np.nonzero(members[part])
            sequences = windows[part[day] - SEQ_DAYS + 1, market].transpose(0, 2, 1)
            answers = [forward(m, sequences, rules[part[day], market], members[part]) for m in load_models(year)]
            out[part] = np.mean(answers, axis=0)
    return pd.DataFrame(out, close.index, close.columns)
