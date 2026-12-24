"""Lets the LLM Analyst score past months:  python -m research.run_analyst   (needs Snowflake, about $2.50 for a year)

Only months after both models' training ended are asked, so they cannot remember what happened next.
Safe to stop and run again: only missing scores are asked.
"""
import argparse
import csv

import numpy as np
import pandas as pd

from engine import ranker
from engine.planner import load_stocks
from engine.strategies.base import month_ends
from engine.strategies.llm_analyst import HISTORY_FILE, KNOWS_UNTIL, MODELS, Files, ask, stored
from research.train_ranker import skill

NAMES = {"mistral-large3": "Mistral Large 3", "qwen3-next-80b-a3b": "Qwen3-Next 80B"}


def judge(panel) -> list[tuple[str, pd.DataFrame]]:
    """(name, monthly skill) of both models together, of each alone, and of plain momentum on the same stocks."""
    close, table = panel["close"], stored()
    scores = {m: table[table["model"] == m].pivot(index="day", columns="symbol", values="score").reindex(columns=close.columns) for m in MODELS}
    rows = close.index.get_indexer(scores[MODELS[0]].index)
    later = ranker.next_returns(panel, np.append(rows, len(close) - 2))
    momentum = (close.shift(21) / close.shift(252) - 1).iloc[rows].where(panel["mask"].iloc[rows])
    return [(name, skill(s.stack(), later)) for name, s in
            (("Both LLMs together (used)", sum(scores.values()) / len(scores)), *((NAMES[m], s) for m, s in scores.items()), ("Plain momentum, no AI", momentum))]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="stocks per month, to try it out")
    args = parser.parse_args()
    panel = load_stocks(max_age_hours=24)
    days, reader = panel["close"].index, Files(panel)
    done = set()
    if HISTORY_FILE.exists():
        table = pd.read_csv(HISTORY_FILE, keep_default_na=False)
        done = set(zip(table["day"], table["symbol"], table["model"]))
    with HISTORY_FILE.open("a", newline="", encoding="utf-8") as file:
        out = csv.writer(file)
        if not done:
            out.writerow(["day", "symbol", "model", "score", "reason"])
        for day in (d for d in days[month_ends(days, "stocks")] if d >= KNOWS_UNTIL - pd.Timedelta(days=5)):
            stamp, wanted = str(day.date()), panel["mask"].columns[panel["mask"].loc[day]]
            for model in MODELS:
                cards = {s: reader.card(s, day) for s in (wanted[: args.limit] if args.limit else wanted) if (stamp, s, model) not in done}
                found = ask({s: c for s, c in cards.items() if c}, model)
                out.writerows([stamp, s, model, score, reason] for s, (score, reason) in found.items())
                file.flush()
                print(f"{stamp} {model}: {len(found)} of {len(cards)} scored", flush=True)


if __name__ == "__main__":
    main()
