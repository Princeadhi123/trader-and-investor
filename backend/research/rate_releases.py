"""Let the LLM rate every release the backtest needs:  python -m research.rate_releases   (a few minutes, safe to repeat)"""
import logging

from engine import theme, universe
from engine.strategies.base import month_ends

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mask = universe.traded_mask(universe.load(max_age_hours=72))
    print(theme.rate_missing(mask, month_ends(mask.index, "stocks") & (mask.index >= "2018-05-01")), "new ratings", flush=True)
