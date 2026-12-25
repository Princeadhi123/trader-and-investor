"""Weekly LLM Vote: a panel of open-weight LLMs reviews the Strongest Markets portfolio every week.

Studies from 2026 agree that LLM agents who pick trades freely earn market exposure, not skill (arXiv
2611.19530, 2510.02209, 2505.07078). So the momentum rule picks the markets, and the models, through
Snowflake Cortex, may only scale each position between 0 and 1.5 for the coming week. Each model votes
alone and the average counts. With fewer than MIN_VOTES answers the plain rule runs.

Against hindsight: names, dates and prices are hidden from the models. They still came out in 2025 and 2026
and may recognise a famous week, so only days after the newest model's release are certainly unseen;
`flattered_before` says so on every backtest. Votes are stored, so backtests replay them for free.
"""
import json
import logging
import random
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from engine import files, llm_client
from engine.config import BACKEND_DIR, DATA_DIR
from engine.instruments import FUND_BY_SYMBOL
from engine.market_data import Panel
from .base import Strategy, cap, realized_vol, week_ends
from .donchian import donchian_score
from .global_momentum import GlobalMomentumStrategy, strength

logger = logging.getLogger(__name__)

HISTORY_FILE = BACKEND_DIR / "engine" / "models" / "llm_decisions.json"     # shipped, for backtests
LIVE_FILE = DATA_DIR / "llm_decisions_live.json"                            # written by the running engine
MODELS = ("gemma-4-31b", "mistral-large3", "qwen3-next-80b-a3b")
MAX_TOKENS = 1500
MIN_VOTES = 2
MODELS_KNOW_UNTIL = pd.Timestamp("2026-05-01")
MAX_MULTIPLIER = 1.5
RETRY_MINUTES = 15

PROMPT = """You are the risk overseer of a long-only portfolio that holds the strongest markets of the world. \
A momentum rule already chose the positions below. Your job is to scale them for the next 7 days.

For each position give a multiplier from 0 to {max_mult}:
- 1.0 = keep the rule's size. Use this unless the data gives a clear reason to deviate.
- below 1.0 = cut risk (for example an overextended move, sharply rising volatility, a weak market around it).
- above 1.0 = add risk (for example a young, broad trend with contained volatility).
Every change costs trading fees, so avoid small adjustments.

World markets:
{market}

Positions (returns and gaps in percent, volatility annualised):
{table}

Reply with only this JSON, no other text:
{{"view": "<one sentence on the markets>", "multipliers": {{{example}}}}}"""


def build_prompt(date: pd.Timestamp, panel: Panel, weights: pd.Series, score: pd.DataFrame) -> tuple[str, dict[str, str]]:
    """Anonymous snapshot at the close of `date`. Returns (prompt, {label: symbol})."""
    close = panel["close"].loc[:date]
    symbols = sorted(weights.index[weights > 0])
    random.Random(date.toordinal()).shuffle(symbols)
    labels = {f"P{i + 1}": s for i, s in enumerate(symbols)}
    vol, vol20 = (realized_vol(close.tail(3 * n), n).iloc[-1] * 100 for n in (90, 20))

    def ret(symbol: str, days: int) -> float:
        return (close[symbol].iloc[-1] / close[symbol].iloc[-1 - days] - 1) * 100

    lines = ["position | kind | share | trend_score | ret_1w | ret_1m | ret_3m | ret_12m | gap_to_200d_avg | below_1y_high | vol_90d | vol_20d"]
    for label, s in labels.items():
        lines.append(
            f"{label} | {FUND_BY_SYMBOL[s].group.lower()} | {weights[s]:.0%} | {score.at[date, s]:.2f} | {ret(s, 5):+.0f} | "
            f"{ret(s, 21):+.0f} | {ret(s, 63):+.0f} | {ret(s, 252):+.0f} | {(close[s].iloc[-1] / close[s].tail(200).mean() - 1) * 100:+.0f} | "
            f"{(close[s].iloc[-1] / close[s].tail(252).max() - 1) * 100:.0f} | {vol[s]:.0f} | {vol20[s]:.0f}")
    listed = close.columns[close.notna().sum() > 252]
    above = (close[listed].iloc[-1] > close[listed].tail(200).mean()).mean()
    broad = strength(close[listed]).iloc[-1]
    market = [f"- share of {len(listed)} world markets above their 200-day average: {above:.0%}",
              f"- share with positive momentum: {(broad > 0).mean():.0%}",
              f"- large US companies: {ret('SXR8.DE', 21):+.0f}% in a month, {ret('SXR8.DE', 63):+.0f}% in three, "
              f"volatility {vol20['SXR8.DE']:.0f} (its 90-day level is {vol['SXR8.DE']:.0f})",
              f"- share of the portfolio in cash: {1 - weights.sum():.0%}"]
    example = ", ".join(f'"{label}": 1.0' for label in labels)
    return PROMPT.format(max_mult=MAX_MULTIPLIER, market="\n".join(market), table="\n".join(lines), example=example), labels


def parse_reply(reply: str, labels: dict[str, str]) -> dict:
    match = re.search(r"\{.*\}", reply, re.S)
    if not match:
        raise ValueError("no JSON in reply")
    data = json.loads(match.group(0))
    multipliers = {labels[k]: round(min(max(float(v), 0.0), MAX_MULTIPLIER), 2)
                   for k, v in data["multipliers"].items() if k in labels}
    if len(multipliers) != len(labels):
        raise ValueError("reply does not cover every position")
    return {"view": str(data.get("view", ""))[:300], "multipliers": multipliers}


def combine_votes(votes: dict[str, dict]) -> dict:
    """{model: parsed reply} -> the panel's decision: the average multiplier per position."""
    if len(votes) < MIN_VOTES:
        raise ValueError(f"only {len(votes)} of {len(MODELS)} models gave a usable answer")
    votes = {m: votes[m] for m in MODELS if m in votes}
    symbols = list(next(iter(votes.values()))["multipliers"])
    return {"view": next(iter(votes.values()))["view"],
            "multipliers": {s: round(float(np.mean([v["multipliers"][s] for v in votes.values()])), 3) for s in symbols},
            "votes": {m: {"view": v["view"], "multipliers": v["multipliers"]} for m, v in votes.items()}}


def load_decisions(path: Path) -> dict[str, dict]:
    try:
        return json.loads(files.read(path))
    except FileNotFoundError:
        return {}


def save_decisions(path: Path, decisions: dict[str, dict]) -> None:
    """One line per week."""
    lines = ",\n".join(f"{json.dumps(day)}: {json.dumps(decisions[day])}" for day in sorted(decisions))
    files.write(path, f"{{\n{lines}\n}}\n".encode())


class LLMOverseerStrategy(Strategy):
    key = "llm_overseer"
    name = "Weekly LLM Vote"
    summary = "Strongest Markets, with each position scaled once a week by the average vote of three LLMs on Snowflake."
    decides = "Once a week"
    uses_ai = True

    def __init__(self):
        self.rule = GlobalMomentumStrategy()
        self._last_attempt: Optional[pd.Timestamp] = None

    def flattered_before(self) -> pd.Timestamp:
        return MODELS_KNOW_UNTIL

    @staticmethod
    def decisions() -> dict[str, dict]:
        return {**load_decisions(HISTORY_FILE), **load_decisions(LIVE_FILE)}

    def latest_decision(self) -> dict:
        found = self.decisions()
        return {"date": max(found), **found[max(found)]} if found else {}

    def multipliers(self, index: pd.DatetimeIndex, columns: pd.Index) -> pd.DataFrame:
        rows = {pd.Timestamp(d): v["multipliers"] for d, v in self.decisions().items()}
        if not rows:
            return pd.DataFrame(1.0, index=index, columns=columns)
        table = pd.DataFrame.from_dict(rows, orient="index").sort_index().reindex(columns=columns).fillna(1.0)
        # A decision lasts one week; after that the plain rule applies again
        return table.reindex(index, method="ffill", tolerance=pd.Timedelta(days=9)).fillna(1.0)

    def weights_history(self, panel: Panel) -> pd.DataFrame:
        weights = self.rule.weights_history(panel)
        return cap(weights * self.multipliers(weights.index, weights.columns))

    def signals(self, panel: Panel) -> pd.DataFrame:
        table = self.rule.signals(panel)
        table["multiplier"] = pd.Series(self.latest_decision().get("multipliers", {}), dtype=float)
        return table

    def prepare_live(self, panel: Panel) -> None:
        """Ask for this week's decision if there is none yet."""
        days = panel["close"].index
        date = days[week_ends(days, self.universe)][-1]
        key = f"{date:%Y-%m-%d}"
        weights = self.rule.weights_history(panel).loc[date]
        if key in self.decisions() or not (weights > 0).any():
            return
        if not llm_client.is_configured():
            logger.warning("Weekly LLM Vote: Snowflake is not configured, running the plain rule")
            return
        now = pd.Timestamp.now()
        if self._last_attempt is not None and now - self._last_attempt < pd.Timedelta(minutes=RETRY_MINUTES):
            return
        self._last_attempt = now
        prompt, labels = build_prompt(date, panel, weights, donchian_score(panel["close"].tail(800)))

        def vote(model: str) -> Optional[dict]:
            error: Exception = ValueError("no answer")
            for _ in range(2):
                try:
                    return parse_reply(llm_client.complete(prompt, model, MAX_TOKENS), labels)
                except (llm_client.LLMError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    error = exc
            logger.warning("Weekly LLM Vote: no vote from %s (%s)", model, error)
            return None
        with ThreadPoolExecutor(len(MODELS)) as pool:
            votes = {m: v for m, v in zip(MODELS, pool.map(vote, MODELS)) if v}
        try:
            decision = combine_votes(votes)
        except ValueError as exc:
            logger.warning("Weekly LLM Vote: %s, running the plain rule", exc)
            return
        save_decisions(LIVE_FILE, {**load_decisions(LIVE_FILE), key: decision})
        logger.info("Weekly LLM Vote %s, %d of %d models: %s", key, len(votes), len(MODELS), decision["view"])
