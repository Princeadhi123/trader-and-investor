"""Brings the list of S&P 500 companies up to date:  python -m research.update_members

The index changes every quarter. Source: two small tables at https://github.com/fja05680/sp500 (MIT license). They only
replace ours if they look right: about 500 companies, nearly all of them known, and the same past.
"""
import io

import httpx
import pandas as pd

from engine import files, web
from engine.config import BACKEND_DIR

SOURCE = "https://raw.githubusercontent.com/fja05680/sp500/master/"
FOLDER = BACKEND_DIR / "engine" / "models"
TABLES = {"sp500_intervals.csv": "S%26P%20500%20Ticker%20Intervals.csv", "sp500_current.csv": "S%26P%20500%20Current%20Components.csv"}


def read(content: bytes) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(content), keep_default_na=False)


def wrong(old: dict[str, pd.DataFrame], new: dict[str, pd.DataFrame]) -> str:
    """Why the new tables cannot be right, or nothing."""
    before, after = old["sp500_intervals.csv"], new["sp500_intervals.csv"]
    was, now = old["sp500_current.csv"]["Symbol"], new["sp500_current.csv"].get("Symbol", pd.Series(dtype=str))
    if any(list(new[n].columns) != list(old[n].columns) for n in TABLES):
        return "they have other columns"
    if not 490 <= now.nunique() <= 515 or not now.is_unique:
        return f"they name {now.nunique()} companies"
    if set(after.loc[after["end_date"] == "", "ticker"]) != set(now):
        return "they contradict each other"
    if now.isin(was).mean() < 0.9:
        return "too many companies are new at once"
    dates = pd.concat([after["start_date"], after.loc[after["end_date"] != "", "end_date"]])
    if not dates.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all() or dates.max() < before["start_date"].max():
        return "they are older than ours"
    past = lambda t: set(zip(t["ticker"], t["start_date"]))
    if len(past(before) - past(after)) > 0.02 * len(before):
        return "they tell another past"
    return ""


def main() -> None:
    old, content = {n: read(files.read(FOLDER / n)) for n in TABLES}, {}
    for name, address in TABLES.items():
        answer = httpx.get(SOURCE + address, timeout=30, follow_redirects=True, verify=web.trusted())
        answer.raise_for_status()
        content[name] = answer.content
    new = {n: read(c) for n, c in content.items()}
    problem = wrong(old, new)
    if problem:
        raise SystemExit(f"Nothing was changed. The new tables do not look right: {problem}.")
    for name, data in content.items():
        files.write(FOLDER / name, data)
    was, now = (set(t["sp500_current.csv"]["Symbol"]) for t in (old, new))
    print(f"New in the index: {', '.join(sorted(now - was)) or 'none'}. No longer in it: {', '.join(sorted(was - now)) or 'none'}.")


if __name__ == "__main__":
    main()
