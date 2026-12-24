"""Download and encode the earnings releases of every stock that was ever among the most traded.

    python -m research.collect_filings          (about 30 minutes the first time; stop and restart freely)
"""
import logging

from engine import filings
from engine import universe

SINCE = "2017-10-01"

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mask = universe.traded_mask(universe.load(max_age_hours=72))
    symbols = sorted(mask.columns[mask.loc[SINCE:].any()])
    print(f"{len(symbols)} stocks, {filings.collect(symbols, SINCE)} new releases", flush=True)
