"""Collect the LLM panel's weekly votes for the backtest. Safe to stop and run again.

    python -m research.run_llm --start 2012-01-01
"""
import argparse
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from engine import llm_client
from engine.market_data import fund_panel
from engine.strategies.base import week_ends
from engine.strategies.donchian import donchian_score
from engine.strategies.global_momentum import GlobalMomentumStrategy
from engine.strategies.llm_overseer import (HISTORY_FILE, MAX_TOKENS, MIN_VOTES, MODELS, build_prompt, combine_votes,
                                            load_decisions, parse_reply, save_decisions)

WEEKS_PER_REQUEST = 26


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2012-01-01")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--show-prompt", action="store_true")
    args = parser.parse_args()
    panel = fund_panel(max_age_hours=100)
    weights, score = GlobalMomentumStrategy().weights_history(panel), donchian_score(panel["close"])
    questions = {}
    days = panel["close"].index
    for date in [d for d in days[week_ends(days, "funds")] if d >= pd.Timestamp(args.start)][:args.limit]:
        if (weights.loc[date] > 0).any():
            questions[f"{date:%Y-%m-%d}"] = build_prompt(date, panel, weights.loc[date], score)
    if args.show_prompt:
        print(questions[max(questions)][0])
    votes = {day: dict(d["votes"]) for day, d in load_decisions(HISTORY_FILE).items()}

    def ask(job):
        model, days = job
        try:
            replies = llm_client.complete_many([questions[d][0] for d in days], model, MAX_TOKENS)
        except llm_client.LLMError as exc:
            return [(d, model, str(exc)) for d in days]
        out = []
        for day, reply in zip(days, replies):
            try:
                out.append((day, model, parse_reply(reply, questions[day][1])))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                out.append((day, model, str(exc)))
        return out

    for _ in range(3):
        jobs = []
        for model in MODELS:
            missing = [d for d in questions if model not in votes.get(d, {})]
            jobs += [(model, missing[i:i + WEEKS_PER_REQUEST]) for i in range(0, len(missing), WEEKS_PER_REQUEST)]
        if not jobs:
            break
        failed = []
        with ThreadPoolExecutor(3) as pool:                 # leaves room for the filings encoder
            for rows in pool.map(ask, jobs):
                for day, model, vote in rows:
                    if isinstance(vote, str):
                        failed.append((day, model, vote))
                    else:
                        votes.setdefault(day, {})[model] = vote
                save_decisions(HISTORY_FILE, {d: combine_votes(v) for d, v in votes.items() if len(v) >= MIN_VOTES})
        print(f"{sum(len(d) for _, d in jobs) - len(failed)} new votes, {len(failed)} failed", failed[:3], flush=True)


if __name__ == "__main__":
    main()
