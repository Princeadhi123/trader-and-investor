"""A paper account: cash, positions and trades, filled at real market prices with real costs.

Every approach has its own book, so that each shows its own result:
    investor   euros     euro funds, held for months
    trader     dollars   US stocks, held for weeks to months
    daytrade   dollars   opening-range breakouts, closed the same day
    arena_...  euros     one per contestant of the AI arena (arena.py)

Prices are always passed in the book's own currency. A euro book pays for changing money when it trades US stocks.
"""
import json
import logging
import math
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, Optional

import numpy as np
import pandas as pd

from engine import arena, config, costs
from engine.db import Database, now
from engine.instruments import display_name, is_us
from engine.market_data import Guess
from engine.simulator import trade_mask
from engine.strategies import STRATEGIES

logger = logging.getLogger(__name__)

Notify = Callable[[str, dict], None]


@dataclass(frozen=True)
class BookInfo:
    name: str
    title: str
    currency: str
    start_cash: float
    about: str


MAIN = ("investor", "trader", "daytrade")                     # looked at every 20 seconds, the ten of the arena every two minutes
BOOKS = {
    "investor": BookInfo("investor", "Trend Investor", "EUR", config.INVESTOR_CASH_EUR, "Funds that are rising, by plain rules"),
    "trader": BookInfo("trader", "AI Investor", "USD", config.TRADER_CASH_USD, "US companies that sell to AI data centers, chosen by AI"),
    "daytrade": BookInfo("daytrade", "Day Trader", "USD", config.TRADER_CASH_USD, "US stocks, bought and sold the same day"),
    **{name: BookInfo(name, STRATEGIES[c.strategy].name, "EUR", arena.START_CASH, f"{arena.MARKETS[c.market]}: {arena.ROLES[c.role]}") for name, c in arena.ACCOUNTS.items()},
}


def new_splits(splits: dict[str, float], done: dict[str, float], since: str) -> Iterator[tuple[str, float, str, dict[str, float]]]:
    """The splits that a holding from the day `since` has not followed yet: (day, change of the number of shares, first day at
    the new price, all splits followed by then). A split that was read off the prices may be listed days later, under another
    day, and with another ratio, because the price also moved that day. Within a week it is the same one, and the listed ratio counts."""
    for day, ratio in sorted(splits.items()):
        near = {d: r for d, r in done.items() if abs(pd.Timestamp(day) - pd.Timestamp(d)) <= pd.Timedelta(days=7) and (r > 1) == (ratio > 1)}
        twice = any(d != day and d in splits and abs(ratio / r - 1) < 0.01 for d, r in near.items())
        if ratio <= 0 or day <= since or near.get(day) == ratio or twice or near and isinstance(ratio, Guess):
            continue
        same = {d: r for d, r in near.items() if d == day or d not in splits}
        done = {**{d: r for d, r in done.items() if d not in same}, day: float(ratio)}
        yield day, ratio / math.prod(same.values()), min([day, *same]), done


class Book:
    def __init__(self, db: Database, name: str, notify: Optional[Notify] = None):
        self.db, self.info, self.notify = db, BOOKS[name], notify or (lambda kind, data: None)
        db.run("INSERT OR IGNORE INTO books (name, currency, cash, start_cash, peak, opened_at) VALUES (?, ?, ?, ?, ?, ?)",
               name, self.info.currency, self.info.start_cash, self.info.start_cash, self.info.start_cash, now())

    # ── State ────────────────────────────────────────────────────────────────
    @property
    def account(self) -> dict:
        return self.db.row("SELECT * FROM books WHERE name = ?", self.info.name)

    def positions(self) -> dict[str, dict]:
        rows = self.db.rows("SELECT * FROM positions WHERE book = ? ORDER BY symbol", self.info.name)
        return {r["symbol"]: {**r, "details": json.loads(r["details"] or "{}")} for r in rows}

    def value(self, prices: dict[str, float]) -> float:
        """Cash plus positions; one without a price counts at what was paid."""
        with self.db.transaction():                           # both of the same moment
            return self.account["cash"] + sum(p["quantity"] * prices.get(s, p["entry_price"]) for s, p in self.positions().items())

    def unpriced(self, prices: dict[str, float]) -> list[str]:
        """Holdings without a price. With one the value is a guess: nothing to record or to stop after."""
        return [s for s in self.positions() if s not in prices]

    def mark(self, prices: dict[str, float], max_drawdown_pct: float, sure: bool = True) -> float:
        """Record the value, and stop all buying after a drop larger than the limit. A price in doubt (not `sure`) makes no new
        peak: if it was a misprint, the way back would look like a loss."""
        value, account = self.value(prices), self.account
        peak = max(account["peak"], value) if sure else account["peak"]
        self.db.run("UPDATE books SET peak = ? WHERE name = ?", peak, self.info.name)
        if not account["halted"] and value < peak * (1 - max_drawdown_pct / 100):
            self.db.run("UPDATE books SET halted = 1 WHERE name = ?", self.info.name)
            self.db.event("risk", f"{self.info.title}: down {(1 - value / peak):.0%} from its peak. No new purchases until you resume.")
            self.notify("risk", {"book": self.info.name})
        return value

    def resume(self, prices: dict[str, float]) -> None:
        self.db.run("UPDATE books SET halted = 0, peak = ? WHERE name = ?", self.value(prices), self.info.name)
        self.db.event("risk", f"{self.info.title}: purchases resumed")

    # ── Fills ────────────────────────────────────────────────────────────────
    def round_quantity(self, symbol: str, quantity: float) -> float:
        fractional = config.FRACTIONAL_US if is_us(symbol) else config.FRACTIONAL_EU
        return math.floor(quantity * 10_000) / 10_000 if fractional else float(math.floor(quantity + 1e-9))

    def free_cash(self) -> float:
        """What can be spent, with a little left for the fee."""
        return self.account["cash"] * 0.998 - 1.5

    def _fee(self, symbol: str, value: float, price: float) -> float:
        dollars = self.info.currency == "USD"
        return costs.commission(symbol, value, price, fx=1.0 if dollars else costs.DOLLAR_IN_EUROS, converts=not dollars)

    def buy(self, symbol: str, amount: float, price: float, strategy: str, *, quantity: Optional[float] = None,
            stop: Optional[float] = None, target: Optional[float] = None, details: Optional[dict] = None) -> Optional[dict]:
        """Buy for `amount`, or an exact `quantity`, never with more than the free cash. None if nothing was bought."""
        if price <= 0 or self.account["halted"]:
            return None
        fill = price * (1 + costs.slippage(symbol))
        cash = self.account["cash"]
        if quantity is None:
            quantity = self.round_quantity(symbol, min(amount, self.free_cash()) / fill)
        value = quantity * fill
        fee = self._fee(symbol, value, fill)
        if quantity <= 0 or value + fee > cash + 1e-6:
            return None
        with self.db.transaction():
            held = self.positions().get(symbol)
            if held:
                total = held["quantity"] + quantity
                self.db.run("UPDATE positions SET quantity = ?, entry_price = ?, fees = fees + ?, strategy = ? WHERE id = ?",
                            total, (held["quantity"] * held["entry_price"] + value) / total, fee, strategy, held["id"])
            else:
                self.db.run("INSERT INTO positions (book, symbol, strategy, quantity, entry_price, fees, stop, target, opened_at, details) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", self.info.name, symbol, strategy, quantity, fill, fee,
                            stop, target, now(), json.dumps(details or {}))
            self.db.run("UPDATE books SET cash = cash - ? WHERE name = ?", value + fee, self.info.name)
            self._log(symbol, "buy", quantity, fill, fee, strategy)
        return {"symbol": symbol, "quantity": quantity, "price": fill, "fee": fee}

    def sell(self, symbol: str, price: float, reason: str, quantity: Optional[float] = None) -> Optional[dict]:
        """Sell all of a position, or part of it. Selling is never blocked."""
        held = self.positions().get(symbol)
        if not held or price <= 0:
            return None
        if quantity is not None:
            quantity = self.round_quantity(symbol, quantity)
        if quantity is None or quantity > held["quantity"] - 1e-6:
            quantity = held["quantity"]
        if quantity <= 0:
            return None
        fill = price * (1 - costs.slippage(symbol))
        value, share = quantity * fill, quantity / held["quantity"]
        fee, paid_before = self._fee(symbol, value, fill), held["fees"] * share
        pnl = value - fee - quantity * held["entry_price"] - paid_before
        with self.db.transaction():
            if share >= 1 - 1e-9:
                self.db.run("DELETE FROM positions WHERE id = ?", held["id"])
            else:
                self.db.run("UPDATE positions SET quantity = quantity - ?, fees = fees - ? WHERE id = ?", quantity, paid_before, held["id"])
            self.db.run("UPDATE books SET cash = cash + ? WHERE name = ?", value - fee, self.info.name)
            self.db.run("INSERT INTO trades (book, symbol, strategy, quantity, entry_price, exit_price, fees, pnl, pnl_pct, reason, "
                        "opened_at, closed_at, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", self.info.name, symbol,
                        held["strategy"], quantity, held["entry_price"], fill, fee + paid_before, pnl,
                        pnl / (quantity * held["entry_price"]) * 100, reason, held["opened_at"], now(), json.dumps(held["details"]))
            self._log(symbol, "sell", quantity, fill, fee, reason)
        return {"symbol": symbol, "quantity": quantity, "price": fill, "fee": fee, "pnl": pnl}

    def _held_before(self, symbol: str, day: str, left: float, until: str = "9999") -> float:
        """How many of the shares were there before that day, if `left` are still there. Later ones were bought after the split,
        or without the dividend."""
        since = self.db.row("SELECT SUM(CASE side WHEN 'buy' THEN quantity WHEN 'sell' THEN -quantity ELSE 0 END) AS shares FROM orders "
                            "WHERE book = ? AND symbol = ? AND time >= ? AND time <= ?", self.info.name, symbol, day, until)["shares"] or 0.0
        return max(left - since, 0.0)

    def apply_splits(self, symbol: str, splits: dict[str, float]) -> None:
        """After a split there are more shares at a lower price; the paper position has to follow."""
        held = self.positions().get(symbol)
        if held is None:
            return
        for day, change, first, done in new_splits(splits, held["details"].get("splits", {}), held["opened_at"][:10]):
            held = self.positions()[symbol]
            more = 1 + (change - 1) * self._held_before(symbol, first, held["quantity"]) / held["quantity"]
            if more <= 0:                                     # shares were put together, and more were sold since than there were
                price = self.db.row("SELECT price FROM orders WHERE book = ? AND symbol = ? AND side = 'sell' ORDER BY id DESC LIMIT 1", self.info.name, symbol)["price"]
                self.sell(symbol, price, "shares put together")
                self.settle_sale(self.sales_since(held["opened_at"])[-1], splits, {})
                return
            self.db.run("UPDATE positions SET quantity = quantity * ?, entry_price = entry_price / ?, stop = stop / ?, "
                        "target = target / ?, details = ? WHERE id = ?", more, more, change, change,
                        json.dumps({**held["details"], "splits": done}), held["id"])
            if abs(change - 1) > 1e-9:
                self.db.event("trade", f"{self.info.title}: {symbol} split {splits[day]:g} for 1, position adjusted")

    def pay_dividends(self, symbol: str, dividends: dict[str, float]) -> None:
        """Cash for what was held before the first day without the dividend, when the price drops by about as much.
        Amounts are per share, in the book's currency."""
        held = self.positions().get(symbol)
        done = held["details"].get("dividends", []) if held else []
        for day, amount in dividends.items():
            if held is None or day <= held["opened_at"][:10] or day in done or amount <= 0:
                continue
            done = [*done, day]
            with self.db.transaction():
                self.db.run("UPDATE positions SET details = ? WHERE id = ?", json.dumps({**held["details"], "dividends": done}), held["id"])
                self._pay(symbol, self._held_before(symbol, day, held["quantity"]), amount)

    def _pay(self, symbol: str, shares: float, amount: float) -> None:
        tax = shares * amount * costs.DIVIDEND_TAX if is_us(symbol) else 0.0
        self.db.run("UPDATE books SET cash = cash + ? WHERE name = ?", shares * amount - tax, self.info.name)
        self._log(symbol, "dividend", shares, amount, tax, "dividend")

    # ── After the last share was sold ────────────────────────────────────────
    def sales_since(self, time: str) -> list[dict]:
        """The sale that ended each position since then."""
        still = {(p["symbol"], p["opened_at"]) for p in self.positions().values()}
        rows = self.db.rows("SELECT * FROM trades WHERE book = ? AND closed_at >= ? ORDER BY id", self.info.name, time)
        last = {(r["symbol"], r["opened_at"]): {**r, "details": json.loads(r["details"] or "{}")} for r in rows}
        return [sale for key, sale in last.items() if key not in still]

    def settle_sale(self, sale: dict, splits: dict[str, float], dividends: dict[str, float]) -> None:
        """Yahoo often lists a split or a dividend hours after the market opened, and the position can be sold by then. The
        dividend is still yours. So are the shares that the split added: they are sold at the price of the others."""
        symbol, sold, details = sale["symbol"], sale["closed_at"], dict(sale["details"])
        with self.db.transaction():
            for day, change, first, done in new_splits({d: r for d, r in splits.items() if d <= sold[:10]}, details.get("splits", {}), sale["opened_at"][:10]):
                more, price, details["splits"] = (change - 1) * self._held_before(symbol, first, 0.0, sold), sale["exit_price"], done
                if abs(more) < 1e-6:
                    continue
                shares, pnl, paid = sale["quantity"] + more, sale["pnl"] + more * price, sale["quantity"] * sale["entry_price"]
                sale = {**sale, "quantity": shares, "entry_price": paid / shares, "pnl": pnl}
                self.db.run("UPDATE trades SET quantity = ?, entry_price = ?, pnl = ?, pnl_pct = ? WHERE id = ?", shares, paid / shares, pnl, pnl / paid * 100, sale["id"])
                self.db.run("UPDATE books SET cash = cash + ? WHERE name = ?", more * price, self.info.name)
                self._log(symbol, "sell" if more > 0 else "buy", abs(more), price, 0.0, f"split {splits[day]:g} for 1, listed after the sale", sold)
            for day, amount in dividends.items():
                if sale["opened_at"][:10] < day <= sold[:10] and day not in details.get("dividends", []) and amount > 0:
                    details["dividends"] = [*details.get("dividends", []), day]
                    self._pay(symbol, self._held_before(symbol, day, 0.0, sold), amount)
            if details != sale["details"]:
                self.db.run("UPDATE trades SET details = ? WHERE id = ?", json.dumps(details), sale["id"])

    def _log(self, symbol: str, side: str, quantity: float, price: float, fee: float, reason: str, time: Optional[str] = None) -> None:
        self.db.run("INSERT INTO orders (time, book, symbol, side, quantity, price, fee, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    time or now(), self.info.name, symbol, side, quantity, price, fee, reason)
        name, currency = display_name(symbol), self.info.currency
        text = (f"{self.info.title}: dividend of {quantity * price - fee:,.2f} {currency} from {name}" if side == "dividend"
                else f"{self.info.title}: {'bought' if side == 'buy' else 'sold'} {quantity:g} {name} at {price:,.2f} {currency}")
        self.db.event("trade", text)
        logger.info("%s (%s)", text, reason)
        self.notify("trade", {"book": self.info.name, "symbol": symbol, "side": side})

    # ── Target weights ───────────────────────────────────────────────────────
    def rebalance(self, targets: dict[str, float], tradeable: dict[str, float], prices: dict[str, float], why: dict[str, str],
                  done: set[str], soon: Iterable[str] = ()) -> set[str]:
        """Move towards the target weights in every market that is open now, sales first.

        `tradeable` holds fresh prices of open markets, `prices` the last known price of everything, `why` the
        strategies behind each symbol and `soon` the holdings that will trade again. Each symbol is settled once
        per plan, like the simulator does; the ones settled now are returned. Purchases that are stopped stay open."""
        held, value, price = self.positions(), self.value(prices), {**prices, **tradeable}
        symbols, settled = [s for s in sorted({*targets, *held}) if s in price and s not in done], set()
        if not any(s in tradeable for s in symbols):
            return settled
        want = np.array([max(targets.get(s, 0.0), 0.0) * value for s in symbols])
        have = np.array([held[s]["quantity"] * price[s] if s in held else 0.0 for s in symbols])
        rows = sorted(zip(symbols, want, have, trade_mask(want, have, np.array([costs.min_order(s) for s in symbols]))), key=lambda r: r[1] - r[2])
        # Money that still comes in from sales in a market that has not opened or traded yet
        waiting = any(go and w < h and s not in tradeable and s in soon for s, w, h, go in rows)
        for s, w, h, go in rows:
            if s not in tradeable:
                continue
            if not go:
                settled.add(s)
            elif w < h:
                self.sell(s, tradeable[s], "signal" if w <= 0 else "rebalance", None if w <= 0 else (h - w) / tradeable[s])
                settled.add(s)
            elif self.account["halted"]:
                continue
            elif not waiting or self.free_cash() >= w - h:     # otherwise try again when the sales are done
                if self.free_cash() >= costs.min_order(s):
                    self.buy(s, w - h, tradeable[s], why.get(s, ""))
                settled.add(s)
        return settled
