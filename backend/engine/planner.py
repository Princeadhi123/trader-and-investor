"""Turns finished daily bars into the target weights each account should move to.

A plan is made once per closed trading day, and again when you change the mix of strategies. It is
stored, so a restart never trades the same plan twice. Each market's prices are read once a day and shared
by all accounts that need them. After a pause the stored plan is old: it is not traded before a newer one was looked for.
"""
import logging
import threading
from datetime import date
from typing import Optional

import pandas as pd

from engine import arena, market_data, sessions, universe
from engine.db import Database, now
from engine.instruments import COMMODITIES, FUNDS, Fund
from engine.market_data import Panel
from engine.strategies import STRATEGIES

logger = logging.getLogger(__name__)

DEFAULT_MIX = {"investor": {"core_trend": 0.5, "global_momentum": 0.5}, "trader": {"ai_suppliers": 1.0}}
SHADOW = {"investor": ("llm_overseer",)}        # asked every week and shown, but only traded if you give it a share
RETRY = pd.Timedelta(minutes=20)                # after a holiday or a failed download
PATIENCE = pd.Timedelta(hours=3)                # so long a plan waits for closing prices that are still missing
OLDEST = pd.Timedelta(days=5)                   # and so long the last plan is followed while no new one can be made
FUND_START, COMMODITY_START, STOCK_START = "2006-01-01", "2008-01-01", "2016-01-01"
STOCK_YEARS = 7                                 # what the live stock strategies look back on (the AI Stock Ranker needs six)


def load_funds(funds: tuple[Fund, ...], start: str, max_age_hours: float) -> Panel:
    panel = market_data.fund_panel(funds, start, max_age_hours)
    missing = [f.symbol for f in funds if f.symbol not in panel["close"]]
    if missing:                                             # the first download was not complete
        raise market_data.DataError(f"no prices for {', '.join(missing)}")
    return panel


def load_stocks(max_age_hours: float) -> Panel:
    """Today's S&P 500 members, with the 150 most traded marked."""
    members = universe.members_since(str(date.today()))
    panel = market_data.stock_panel(members, f"{date.today().year - STOCK_YEARS}-01-01", max_age_hours)
    if panel["close"].shape[1] < 0.9 * len(members):        # the rest was renamed or taken over since the list was made
        raise market_data.DataError(f"prices of only {panel['close'].shape[1]} of {len(members)} stocks")
    panel["mask"] = universe.traded_mask(panel)
    return panel


LOAD = {"funds": lambda age: load_funds(FUNDS, FUND_START, age),
        "commodities": lambda age: load_funds(COMMODITIES, COMMODITY_START, age),
        "stocks": load_stocks}
PROBE = {"funds": ("SXR8.DE", "SMH.MI"), "commodities": ("4GLD.DE", "PHAG.MI"), "stocks": ("AAPL", "MSFT", "JPM")}
FULL = 0.9                                                  # share that has to have traded on the last day
SHOWN = 40                                                  # signals kept for the dashboard, with everything that is held


def table(frame: pd.DataFrame, held=()) -> list[dict]:
    """The strongest signals and all that is held, as plain records; empty cells become null."""
    best = frame.index[:SHOWN]
    frame = frame.reindex([*best, *(s for s in held if s not in best)])
    if not len(frame):
        return []
    rows = frame.round(3).astype(object).where(frame.notna(), None)
    return [{"symbol": s, **{k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()}} for s, row in rows.iterrows()]


class Prices:
    """The newest finished daily bars of each market, loaded once and shared."""

    def __init__(self):
        self._stored: dict[str, tuple[pd.Timestamp, Panel]] = {}
        self._locks = {m: threading.Lock() for m in LOAD}

    @staticmethod
    def _complete(panel: Panel, needed: pd.Timestamp) -> bool:
        return panel["close"].index[-1] >= needed and panel["open"].iloc[-1].notna().mean() >= FULL

    def final(self, market: str, panel: Panel) -> bool:
        """Whether a plan can be made of it: nearly every closing price is there, or the others will not come any more."""
        return self._complete(panel, sessions.last_finished_day(market)) or sessions.since_close(market) > PATIENCE

    def get(self, market: str) -> Panel:
        with self._locks[market]:
            at, needed = pd.Timestamp.now(tz="UTC"), sessions.last_finished_day(market)
            loaded, panel = self._stored.get(market, (at, None))
            if panel is None:
                panel = LOAD[market](12)                          # the files on disk may already be complete
                loaded = at - 2 * RETRY
            if not self._complete(panel, needed) and at - loaded > RETRY:
                # On an unplanned holiday nothing new comes. A few symbols show that, without asking for all 500
                if any(f.index[-1] >= needed for f in market_data.daily(PROBE[market], 0.3).values()):
                    panel = LOAD[market](0.3)
                loaded = at
            self._stored[market] = loaded, panel
            return panel


class Planner:
    def __init__(self, db: Database):
        self.db = db
        self.prices = Prices()
        self._begun: dict[str, tuple[pd.Timestamp, dict]] = {}     # last attempt, and the mix it was for
        self._vain: dict[str, tuple[pd.Timestamp, pd.Timestamp]] = {}     # first and last time a newer plan was not to be had
        self._locks = {b: threading.Lock() for b in (*DEFAULT_MIX, *arena.ACCOUNTS)}
        self.errors: dict[str, str] = {}

    def mix(self, book: str) -> dict[str, float]:
        if book in arena.ACCOUNTS:
            return {arena.ACCOUNTS[book].strategy: 1.0}
        return (self.db.get("settings", {}).get("mix") or DEFAULT_MIX).get(book, DEFAULT_MIX[book])

    def current(self, book: str) -> Optional[dict]:
        return self.db.get(f"plan:{book}")

    def _late(self, book: str, plan: dict, at: pd.Timestamp) -> pd.Timedelta:
        """How far a plan is behind the newest closing prices."""
        market = STRATEGIES[next(iter(plan["mix"]))].universe      # all strategies of an account trade in the same time zone
        return sessions.last_finished_day(market, at) - pd.Timestamp(plan["day"])

    def due(self, book: str, at: Optional[pd.Timestamp] = None) -> bool:
        plan, at, mix = self.current(book), at or pd.Timestamp.now(tz="UTC"), self.mix(book)
        if plan and plan["mix"] == mix and self._late(book, plan, at) <= pd.Timedelta(0):
            return False
        begun, wanted = self._begun.get(book, (None, None))
        return begun is None or wanted != mix or at - begun > RETRY

    def ready(self, book: str, at: Optional[pd.Timestamp] = None) -> Optional[dict]:
        """The plan to trade now. One that is behind only counts if a newer one was looked for in vain, twice: right after the
        computer wakes up there is no network yet."""
        plan, at = self.current(book), at or pd.Timestamp.now(tz="UTC")
        if not plan or plan["mix"] != self.mix(book):
            return None
        late, (first, last) = self._late(book, plan, at), self._vain.get(book, (at, at))
        return plan if late <= pd.Timedelta(0) or late <= OLDEST and last - first >= RETRY and at - last < 2 * RETRY else None

    def stuck(self, book: str, at: Optional[pd.Timestamp] = None) -> Optional[str]:
        """The day of a plan that is not followed any more, because there have been no newer closing prices for too long."""
        plan, at = self.current(book), at or pd.Timestamp.now(tz="UTC")
        first, last = self._vain.get(book, (at, at))
        return plan["day"] if plan and plan["mix"] == self.mix(book) and self._late(book, plan, at) > OLDEST and last - first >= RETRY else None

    def make(self, book: str) -> Optional[dict]:
        """Read the newest bars and decide. Returns the plan if it is a new one."""
        if not self._locks[book].acquire(blocking=False):
            return None
        try:
            mix = self.mix(book)
            self._begun[book] = pd.Timestamp.now(tz="UTC"), mix
            plan, at = self._decide(book, mix), pd.Timestamp.now(tz="UTC")
            first, last = self._vain.get(book, (at, at))
            self._vain[book] = (at, at) if plan or at - last > 3 * RETRY else (first, at)
            self.errors.pop(book, None)
            return plan
        except Exception as exc:                                   # keep the old plan, try again later
            self.errors[book] = f"{type(exc).__name__}: {exc}"[:200]
            logger.exception("Planning the %s account failed", book)
            return None
        finally:
            self._locks[book].release()

    def _decide(self, book: str, mix: dict[str, float]) -> Optional[dict]:
        old, panels = self.current(book), {m: self.prices.get(m) for m in dict.fromkeys(STRATEGIES[k].universe for k in mix)}
        if not all(self.prices.final(m, p) for m, p in panels.items()):
            return None                                            # the closing prices are still coming in
        day = str(max(p["close"].index[-1] for p in panels.values()).date())
        if old and old["day"] >= day and old["mix"] == mix:
            return None                                            # a holiday: nothing new
        parts, signals = {}, {}
        for key in dict.fromkeys([*mix, *SHADOW.get(book, ())]):
            strategy = STRATEGIES[key]
            try:
                panel = panels[strategy.universe] if strategy.universe in panels else self.prices.get(strategy.universe)
                weights = strategy.target_weights(panel)
                seen = table(strategy.signals(panel), weights)
            except Exception:
                if key in mix:
                    raise
                logger.exception("%s has no answer. It is only watched, so the plan is made without it", strategy.name)
                continue
            parts[key], signals[key] = weights, seen
        targets: dict[str, float] = {}
        for key, share in mix.items():
            for symbol, weight in parts[key].items():
                targets[symbol] = targets.get(symbol, 0.0) + share * weight
        plan = {"day": day, "mix": mix, "made_at": now(), "targets": targets, "parts": parts, "signals": signals, "done": []}
        self.db.set(f"plan:{book}", plan)
        if book not in arena.ACCOUNTS:
            self.db.event("plan", f"{'AI companies' if book == 'trader' else book.capitalize()}: new plan from the close of {day}, {len(targets)} positions, {1 - sum(targets.values()):.0%} cash")
        return plan

    def make_arena(self) -> int:
        """All side-by-side accounts that need a new plan, one after the other."""
        made = [b for b in arena.ACCOUNTS if self.due(b) and self.make(b)]
        if made:
            days = sorted({self.current(b)["day"] for b in made})
            self.db.event("plan", f"AI arena: {len(made)} new plan{'s' if len(made) > 1 else ''} from the close of {' and '.join(days)}")
        return len(made)

    def settle(self, book: str, made_at: str, symbols: set[str]) -> None:
        """Remember which symbols of this plan were handled, so each is traded once per plan."""
        with self.db.transaction():
            plan = self.current(book)
            if plan and plan["made_at"] == made_at:                 # not a newer plan that arrived meanwhile
                plan["done"] = sorted({*plan["done"], *symbols})
                self.db.set(f"plan:{book}", plan)
