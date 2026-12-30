"""The Day Trader skill, run end to end on a practice book.

    scanner       rank the 300 most traded US stocks at 9:45 New York time by relative volume, keep 20
    entry         wait for the first 5-minute bar that closes above the 15-minute opening range
    exit          stop in the middle of the range, target at twice the risk, out by 15:55
    time machine  10,000 replays of the rest of the day from the stock's own last 60 days
    news          headlines, judged by an LLM on Snowflake: is this a trap (offering, takeover, halt)?
    budget        whole shares that lose at most the maximum loss at the stop
    risk          PASS or BLOCK; only a PASS is filled, on paper

Each step is the skill's own code (backend/skill). In the test on the last 43 trading days this strategy
LOST money (research/README.md), so its book is practice: it never counts towards your total.
"""
import datetime as dt
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Mapping, Optional

import pandas as pd

from engine import intraday, llm_client, market_data, sessions
from engine.book import Book
from engine.db import Database
from engine.market_data import Quote
from skill import check, entry, exit as exit_plan, news, size, timemachine

logger = logging.getLogger(__name__)

WATCH = 20
FRESH_MINUTES = 10                  # a breakout older than this is a different trade: missed
AFTER_A_FAILURE = dt.timedelta(minutes=5)
JUDGE = "mistral-large3"
BENCHMARK = "SPY"
RULES = {
    "cash_buffer_pct": 5, "max_position_pct": 40, "max_order_usd": 4000, "min_order_usd": 100,
    "max_loss_per_trade_usd": 50, "max_daily_loss_usd": 150, "max_trades_per_day": 3, "max_orders_per_day": 10,
    "min_reward_risk": 1.0, "require_stop": True, "no_entries_before": "09:45", "no_entries_after": "15:30",
    "flat_by": "15:55", "paper": True, "blocked": [], "allow_short": False, "allow_margin": False, "allow_options": False,
}

NEWS_PROMPT = """You check news before a same-day stock trade. {symbol} just broke out of its morning range on unusual volume. \
Decide if the headlines describe a trap for a buyer who will sell again before the close.

Say "avoid" only for: an agreed takeover at a fixed price, a share offering, a trading halt or delisting, \
fraud or bankruptcy, or results due later today. Otherwise say "ok". No headline is also "ok".

Headlines of the last two days, newest first:
{headlines}

Reply with only this JSON: {{"verdict": "ok" or "avoid", "reason": "<one short sentence>"}}"""


def judge_news(symbol: str) -> dict:
    """The LLM's verdict on the latest headlines. If news or LLM are unreachable, it says so and lets the rule decide."""
    try:
        items = news.parse_rss(news.Fetcher().get(news.YAHOO % news.yahoo_symbol(symbol), symbol), symbol)
    except (news.NewsError, OSError) as exc:
        return {"verdict": "ok", "reason": f"News not reachable ({type(exc).__name__})", "headlines": []}
    recent = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
    items = sorted((i for i in items if i["time"] and i["time"] > recent), key=lambda i: i["time"], reverse=True)[:12]
    headlines = [{"title": i["title"], "link": i["link"], "time": i["time"].isoformat()} for i in items]
    if not headlines or not llm_client.is_configured():
        return {"verdict": "ok", "reason": "No headlines in the last two days" if not headlines else "Snowflake is not configured",
                "headlines": headlines}
    listing = "\n".join(f"- {i['time']:%d %b %H:%M} UTC: {i['title'][:200]}" for i in items)
    try:
        reply = llm_client.complete(NEWS_PROMPT.format(symbol=symbol, headlines=listing), JUDGE, 200, timeout=30)
        answer = json.loads(re.search(r"\{.*\}", reply, re.S).group(0))
        verdict = "avoid" if str(answer.get("verdict")).lower() == "avoid" else "ok"
        return {"verdict": verdict, "reason": str(answer.get("reason", ""))[:200], "headlines": headlines}
    except (llm_client.LLMError, AttributeError, ValueError) as exc:
        return {"verdict": "ok", "reason": f"No LLM answer ({type(exc).__name__})", "headlines": headlines}


class DayTrader:
    def __init__(self, db: Database, book: Book, notify: Optional[Callable[[str, dict], None]] = None):
        self.db, self.book = db, book
        self.notify = notify or (lambda kind, data: None)
        self.history: Mapping[str, dict] = {}
        self.prepared_for = ""
        self.scanned_for = ""
        self.last_bar = None
        self.wait_until: Optional[dt.datetime] = None
        self.phase = "waiting"

    # ── The day's steps ──────────────────────────────────────────────────────
    def step(self, quotes: dict[str, Quote], now: Optional[dt.datetime] = None, new_trades: bool = True) -> None:
        """Called every few seconds; does whatever this moment of the New York session asks for. If it is turned off, it
        still looks after an open trade."""
        now = now or intraday.utc_now()
        try:
            self._step(quotes, now, new_trades)
        except Exception as exc:                              # 300 downloads are not repeated every few seconds
            self.wait_until = now + AFTER_A_FAILURE
            self.phase = f"stopped by an error, tries again at {entry.to_eastern(self.wait_until):%H:%M} New York time ({type(exc).__name__}: {exc})"[:200]
            raise

    def _step(self, quotes: dict[str, Quote], now: dt.datetime, new_trades: bool) -> None:
        local = entry.to_eastern(now)
        today = local.date().isoformat()
        trading, why = entry.trading_day(local.date())
        if not trading:
            self.phase = f"closed ({why})"
            return
        opens, closes = (dt.datetime.combine(local.date(), t) for t in entry.session(local.date()))
        self.manage({s: q for s, q in quotes.items() if sessions.is_open(q, pd.Timestamp(now, tz="UTC"))}, local, closes)
        if local < opens - dt.timedelta(minutes=60) or local >= closes or not new_trades:
            self.phase = "closed" if new_trades else "off"
            return
        if self.wait_until and now < self.wait_until:
            return
        if self.prepared_for != today:
            self.phase = "loading 60 days of 5-minute bars"
            symbols = intraday.liquid_universe()
            self.history = intraday.history(symbols)
            self.prepared_for = today
        if local < opens + dt.timedelta(minutes=16):
            self.phase = "waiting for the opening range (9:45 New York)"
            return
        if self.scanned_for != today:
            self.phase = "scanning"
            self.scan(today)
            self.scanned_for = today
        cutoff = entry.early_cutoff(local.date(), entry.parse_hhmm(RULES["no_entries_after"], ""), closes)
        if local > cutoff + dt.timedelta(minutes=5):
            self.phase = f"no new trades after {cutoff:%H:%M}"
            return
        self.phase = "watching for breakouts"
        bar = int((local - opens).total_seconds() - 15) // 300          # look once per finished bar, 15 seconds after it
        if bar != self.last_bar:
            self.last_bar = bar
            self.look(today, now)

    def scan(self, today: str) -> None:
        """Rank by relative volume and store the watchlist."""
        if self.db.rows("SELECT 1 FROM setups WHERE date = ? LIMIT 1", today):
            return                                                       # restarted during the day: keep this morning's list
        fresh, ranked = intraday.download(self.history, "1d"), []
        if len(fresh) < len(self.history) / 2:
            raise market_data.DataError(f"this morning's bars of only {len(fresh)} of {len(self.history)} stocks")
        for symbol, days in fresh.items():
            normal = intraday.normal_range_volume(self.history[symbol], today)
            volume = intraday.range_volume(days.get(today, {}))
            if normal and volume and days[today][0]["o"] >= intraday.MIN_PRICE:
                ranked.append((volume / normal, symbol))
        ranked.sort(reverse=True)
        for relative, symbol in ranked[:WATCH]:
            self._save(today, symbol, "waiting", {"rel_volume": round(relative, 2)})
        self.db.event("day", f"Scanner: {len(ranked)} of {len(self.history)} stocks usable, watching "
                             + ", ".join(s for _, s in ranked[:WATCH]))
        self.notify("day", {})

    def _evaluate(self, symbol: str, now: dt.datetime) -> Optional[dict]:
        try:
            chart = entry.parse_chart(json.dumps(market_data.chart(symbol, range="1d", interval="5m")), symbol)
            return entry.evaluate(chart, now, "orb", 15, "5m", cfg=RULES)
        except (market_data.DataError, entry.EntryError) as exc:
            logger.info("Day trader: no bars for %s (%s)", symbol, exc)
            return None

    def look(self, today: str, now: dt.datetime) -> None:
        """Has a watched stock closed a 5-minute bar above its opening range?"""
        rows = self.db.rows("SELECT * FROM setups WHERE date = ? AND status = 'waiting' ORDER BY id", today)
        with ThreadPoolExecutor(market_data.WORKERS) as pool:
            results = list(pool.map(lambda row: self._evaluate(row["symbol"], now), rows))
        for row, found in zip(rows, results):
            if found is None:
                continue
            symbol, details = row["symbol"], json.loads(row["details"])
            details["reason"] = found["reason"]
            details["range"] = found["opening_range"]
            if found["status"] == "triggered":
                details["trigger"] = found["trigger"]
                if found["minutes_since"] > FRESH_MINUTES:
                    self._save(today, symbol, "missed", {**details, "reason": f"Broke out at {found['trigger']['time']} New York time, before the engine was watching"})
                else:
                    status, reason = self.trade(symbol, found, details, now)
                    self._save(today, symbol, status, {**details, "reason": reason})
            else:
                self._save(today, symbol, "expired" if found["status"] == "expired" else "waiting", details)
        self.notify("day", {})

    def trade(self, symbol: str, found: dict, details: dict, now: dt.datetime) -> tuple[str, str]:
        """From a breakout to a paper fill, or to the reason why not."""
        if self.book.account["halted"]:
            return "refused", "Buying is stopped after a loss larger than your limit"
        trigger, orr = found["trigger"], found["opening_range"]
        try:
            plan = exit_plan.compute(trigger["price"], "or_mid", None, "r", exit_plan.D("2"), orr["high"], orr["low"])
        except exit_plan.PlanError as exc:
            return "refused", f"Exit planner: {exc}"
        price, stop, target = float(plan["entry"]), float(plan["stop"]), float(plan["target"])
        details["plan"] = {"entry": price, "stop": stop, "target": target, "risk": float(plan["risk"])}

        opens, closes = (dt.datetime.combine(dt.date.fromisoformat(found["date"]), t) for t in entry.session(dt.date.fromisoformat(found["date"])))
        flat = closes - dt.timedelta(minutes=5)                          # on half days three hours earlier
        past = intraday.full(self.history.get(symbol, {}), found["date"])
        if len(past) >= timemachine.MIN_SESSIONS:
            replay = timemachine.simulate(timemachine.build_pool(past), price, stop, target, trigger["bar_index"], int((flat - opens).seconds / 300) - 1)
            replay["until"] = f"{flat:%H:%M}"
            details["replay"] = {k: replay[k] for k in ("p_target", "p_stop", "p_neither", "p_green", "avg_R")}
            details["verdict"] = timemachine.verdict(replay)
            if details["verdict"].startswith("Strongly toward the stop"):
                return "refused", f"Time machine: {details['verdict']}"

        judged = judge_news(symbol)
        details["news"] = judged
        if judged["verdict"] == "avoid":
            return "refused", f"News: {judged['reason']}"

        held = self.book.positions()
        latest = market_data.quotes([symbol, *held])
        if symbol not in latest or not sessions.is_open(latest[symbol], pd.Timestamp(now, tz="UTC")):
            return "refused", "No live price"
        prices = {s: q.price for s, q in latest.items()}
        now_at, cash = prices[symbol], self.book.account["cash"]
        if not stop < now_at < target:
            return "refused", f"The price is already {'below the stop' if now_at <= stop else 'above the target'} ({now_at:.2f})"
        rules = {**RULES, "budget": self.book.value(prices)}
        full_plan = {"symbol": symbol, "side": "buy", "date": found["date"], "setup": "orb", "entry": price, "stop": stop,
                     "target": target, "entry_time": trigger["time"], "flat_by": f"{flat:%H:%M}"}
        try:
            sized = size.size_trade(full_plan, rules, price=now_at, cash=cash, today=found["date"])
        except size.SizeError as exc:
            return "refused", f"Budget: {exc}"
        order = size.bracket_order(sized)
        if order is None:
            return "refused", f"Budget: {sized['refusal']}"
        result = check.check([order], rules, {"cash": cash, "positions": [{"symbol": s, "shares": p["quantity"]} for s, p in held.items()]},
                             prices, {"orders": self._orders_today(found["date"])}, now=now)
        verdict = result["results"][0]
        details["risk"] = verdict
        if result["block"]:
            return "refused", "Risk manager: " + "; ".join(verdict["reasons"])
        filled = self.book.buy(symbol, 0, now_at, "Opening-range breakout", quantity=float(order["qty"]), stop=stop, target=target,
                               details={"max_loss": sized["max_loss"], "rel_volume": details["rel_volume"]})
        if not filled:
            return "refused", "Not enough cash"
        return "traded", f"Bought {order['qty']} shares at {filled['price']:.2f}: stop {stop:.2f}, target {target:.2f}, at most ${sized['max_loss']:.0f} at risk"

    def manage(self, quotes: dict[str, Quote], local: dt.datetime, closes: dt.datetime) -> None:
        """Stops, targets, and everything out five minutes before the close. `quotes` holds only live prices."""
        flat_at = closes - dt.timedelta(minutes=5)
        for symbol, position in self.book.positions().items():
            quote = quotes.get(symbol)
            if quote is None:
                continue
            opened = entry.to_eastern(dt.datetime.fromisoformat(position["opened_at"]).replace(tzinfo=None))
            if quote.price <= position["stop"]:
                self.book.sell(symbol, quote.price, "stop")
            elif quote.price >= position["target"]:
                self.book.sell(symbol, quote.price, "target")
            elif local >= flat_at or opened.date() < local.date():
                self.book.sell(symbol, quote.price, "end of day")

    # ── Records ──────────────────────────────────────────────────────────────
    def _orders_today(self, today: str) -> list[dict]:
        """Today's entries with their maximum loss, in the form the skill's risk check reads."""
        closed = self.db.rows("SELECT symbol, opened_at, details FROM trades WHERE book = ?", self.book.info.name)
        still_open = self.db.rows("SELECT symbol, opened_at, details FROM positions WHERE book = ?", self.book.info.name)
        out = []
        for row in closed + still_open:
            day = entry.to_eastern(dt.datetime.fromisoformat(row["opened_at"]).replace(tzinfo=None)).date().isoformat()
            if day == today:
                out.append({"symbol": row["symbol"], "side": "buy", "status": "placed", "kind": "entry", "date": day,
                            "max_loss": json.loads(row["details"] or "{}").get("max_loss")})
        return out

    def _save(self, date: str, symbol: str, status: str, details: dict) -> None:
        self.db.run("INSERT INTO setups (date, symbol, status, details) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (date, symbol) DO UPDATE SET status = excluded.status, details = excluded.details",
                    date, symbol, status, json.dumps(details, default=str))
