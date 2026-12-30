"""The dashboard's API. Everything here is about paper money; no route can place a real order."""
import json
import re
from datetime import date, datetime
from typing import Literal, Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from engine import alpaca, arena, backtester, config, costs, llm_client, market_data, universe
from engine.book import BOOKS, MAIN
from engine.db import now
from engine.instruments import CORE, FUND_BY_SYMBOL, FX_SYMBOL, display_name
from engine.planner import SHADOW
from engine.strategies import STRATEGIES, book_of, stock_ranker, trend_encoder
from engine.trading_engine import TradingEngine

router = APIRouter(prefix="/api")
# Until 25 December 2026 accounts and strategies had other names, which are saved in old events and orders
OLD_ACCOUNTS = {"Investor": "Trend Investor", "investor": "Trend Investor", "Trader": "AI Investor", "trader": "AI Investor", "AI companies": "AI Investor", "Day trader": "Day Trader"}
OLD_STRATEGIES = {"AI Suppliers": "AI Company Finder", "AI companies": "AI Company Finder", "Core Trend": "XNAS and SMH Trend", "Global Momentum": "Strongest Markets", "Donchian Ensemble": "Breakout Vote",
                  "LLM Overseer": "Weekly LLM Vote", "Stock Momentum": "Strongest Stocks"}

BookName = Literal[tuple(BOOKS)]


def engine_of(request: Request) -> TradingEngine:
    return request.app.state.engine


# ── Overview ─────────────────────────────────────────────────────────────────
def notices() -> list[str]:
    """What needs you, although everything else goes on."""
    out = []
    if llm_client.problem():
        out.append(f"The LLMs on Snowflake do not answer: {llm_client.problem()}.")
    if universe.outdated():
        out.append("The list of S&P 500 companies is more than a quarter old. Renew it with: python -m research.update_members")
    return out


@router.get("/status")
def status(request: Request):
    engine = engine_of(request)
    values = {n: engine.books[n].value(engine.prices(n)) for n in MAIN}
    start = engine.books["investor"].info.start_cash
    rate = engine.dollars_per_euro()
    first = engine.db.row("SELECT value FROM equity WHERE book = 'total' ORDER BY time LIMIT 1")
    total = engine.total(values)
    begun = first["value"] if first else (start + engine.books["trader"].info.start_cash / rate if rate else None)
    return {"version": engine.version, "settings": engine.settings, "last_tick": engine.last_tick, "error": engine.error,
            "plan_errors": engine.planner.errors, "busy": engine.busy(), "markets": engine.markets(), "total": total,
            "total_start": begun, "dollars_per_euro": rate, "snowflake": llm_client.is_configured(), "backup_prices": alpaca.state(), "notices": notices(),
            "books": {n: {k: v for k, v in engine.book_view(n).items() if k != "positions"} for n in MAIN},
            "day_trader_phase": engine.day_trader.phase, "paper": True}


@router.get("/books/{name}")
def book(name: BookName, request: Request):
    engine = engine_of(request)
    view = engine.book_view(name)
    plan = engine.planner.current(name) if name != "daytrade" else None
    if plan:
        weight = {p["symbol"]: p["weight"] for p in view["positions"]}
        plan = {**plan, "rows": sorted(({"symbol": s, "name": display_name(s), "target": w, "now": weight.get(s, 0.0), "done": s in plan["done"]}
                                        for s, w in {**{s: 0.0 for s in weight}, **plan["targets"]}.items()), key=lambda r: -r["target"])}
    return {**view, "plan": plan}


@router.get("/equity/{name}")
def equity(name: Literal[("total", *BOOKS)], request: Request):
    return _line(request, name, 1000)


def _line(request: Request, name: str, points: int) -> list[dict]:
    rows = engine_of(request).db.rows("SELECT time, value FROM equity WHERE book = ? ORDER BY time", name)
    step = max(1, len(rows) // points)
    return rows[::-1][::step][::-1]


# The sale in the list of orders and its result in the list of trades are written together. Shares that a split added later
# are sold in an order of their own, and their money is already in the result of the first one.
SOLD = """SELECT o.*, t.pnl, t.pnl_pct FROM orders o LEFT JOIN trades t ON o.side = 'sell' AND o.reason NOT LIKE 'split %' AND t.id = (
    SELECT id FROM trades WHERE book = o.book AND symbol = o.symbol AND exit_price = o.price
    AND ABS(julianday(closed_at) - julianday(o.time)) * 86400 < 5 LIMIT 1)"""


@router.get("/trades")
def trades(request: Request, limit: int = 300, account: Literal[("all", "main", "arena", *MAIN)] = "main"):
    """The newest ones of an account, or of a group of them."""
    db, books = engine_of(request).db, {"all": (*MAIN, *arena.ACCOUNTS), "main": MAIN, "arena": tuple(arena.ACCOUNTS)}.get(account, (account,))
    limit, which = min(max(limit, 1), 2000), ", ".join("?" * len(books))
    closed = db.rows(f"SELECT * FROM trades WHERE book IN ({which}) ORDER BY id DESC LIMIT ?", *books, limit)
    orders = db.rows(f"{SOLD} WHERE o.book IN ({which}) ORDER BY o.id DESC LIMIT ?", *books, limit)
    results = db.rows(f"SELECT book, COUNT(*) AS trades, SUM(pnl > 0) AS won, SUM(pnl) AS pnl, AVG(CASE WHEN pnl > 0 THEN pnl END) AS average_won, "
                      f"AVG(CASE WHEN pnl <= 0 THEN pnl END) AS average_lost FROM trades WHERE book IN ({which}) GROUP BY book", *books)
    results.sort(key=lambda r: books.index(r["book"]))
    for row in closed + orders + results:
        row["currency"], row["account"] = BOOKS[row["book"]].currency, BOOKS[row["book"]].title
    for row in closed + orders:
        row["name"] = display_name(row["symbol"])
        row.pop("details", None)
        for old, name in OLD_STRATEGIES.items():
            row["reason"] = (row["reason"] or "").replace(old, name)
    return {"closed": closed, "orders": orders, "results": results, "limit": limit}


@router.get("/events")
def events(request: Request, limit: int = 60):
    """The newest messages. The one about a sale carries its result."""
    db = engine_of(request).db
    rows = db.rows("SELECT * FROM events ORDER BY id DESC LIMIT ?", min(max(limit, 1), 500))
    sales = {}
    for t in db.rows(f"SELECT book, symbol, quantity, exit_price, pnl FROM trades WHERE book IN ({', '.join('?' * len(MAIN))}) AND closed_at >= ?",
                     *MAIN, min((r["time"] for r in rows), default="")[:10]):
        info = BOOKS[t["book"]]
        sales[f"{info.title}: sold {t['quantity']:g} {display_name(t['symbol'])} at {t['exit_price']:,.2f} {info.currency}"] = t["pnl"], info.currency
    for row in rows:
        row["text"] = re.sub(r"^(New )?(Investor|investor|Trader|trader|AI companies|Day trader)(?=:| plan)", lambda m: (m[1] or "") + OLD_ACCOUNTS[m[2]], row["text"])
        row["pnl"], row["currency"] = sales.get(row["text"], (None, None))
    return rows


@router.get("/briefing")
def daily_note(request: Request):
    return engine_of(request).db.get("briefing")


# ── AI arena ─────────────────────────────────────────────────────────────────
@router.get("/arena")
def arena_view(request: Request):
    """Every contestant's paper account next to its test on the past."""
    engine = engine_of(request)
    file = config.RESEARCH_DIR / "arena.json"
    tested = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    markets = []
    for market, title in arena.MARKETS.items():
        rows = []
        for c in (c for c in arena.CONTESTANTS if c.market == market):
            view, plan, strategy = engine.book_view(c.account), engine.planner.current(c.account), STRATEGIES[c.strategy]
            rows.append({"account": c.account, "strategy": c.strategy, "name": strategy.name, "summary": strategy.summary, "decides": strategy.decides, "role": c.role,
                         "value": view["value"], "pnl": view["pnl"], "pnl_pct": view["pnl_pct"], "cash": view["cash"], "opened_at": view["opened_at"],
                         "positions": len(view["positions"]), "plan_day": plan["day"] if plan else None, "planned": sum(w * view["value"] >= costs.min_order(s) for s, w in plan["targets"].items()) if plan else 0,
                         "error": engine.planner.errors.get(c.account), "line": _line(request, c.account, 300)})
        markets.append({"key": market, "title": title, "rows": rows, "tested": tested.get("markets", {}).get(market)})
    newest = [module.model_year(9999) or 0 for module in (stock_ranker, trend_encoder)]
    return {"enabled": engine.settings["arena"], "start_cash": arena.START_CASH, "roles": arena.ROLES, "markets": markets,
            "tested_on": tested.get("made_on"), "models_old": min(newest) < datetime.now().year}


# ── Your two funds ───────────────────────────────────────────────────────────
class Holding(BaseModel):
    symbol: str
    shares: float = Field(ge=0, le=1e7)
    average_cost: float = Field(ge=0, le=1e6)

    @field_validator("symbol")
    @classmethod
    def known(cls, value: str) -> str:
        if value not in CORE:
            raise ValueError("only the two core funds")
        return value


def _change(series: pd.Series, days: int) -> Optional[float]:
    return float((series.iloc[-1] / series.iloc[-1 - days] - 1) * 100) if len(series) > days else None


@router.get("/funds")
def funds(request: Request):
    """XNAS and SMH in euros: price, trend, how much of the move came from the dollar, and what you own."""
    engine = engine_of(request)
    panel, fx = backtester.panel_of("funds"), market_data.euro_dollar()
    owned = {h["symbol"]: h for h in engine.db.get("holdings", [])}
    trend = STRATEGIES["core_trend"].signals(panel)
    out = []
    for symbol in CORE:
        close, quote = panel["close"][symbol].dropna(), engine.quotes.get(symbol)
        price = quote.price if quote else float(close.iloc[-1])
        average = close.rolling(200).mean()
        rate = fx.reindex(close.index.union(fx.index)).ffill().reindex(close.index)
        periods = []
        for label, days in (("1 month", 21), ("3 months", 63), ("1 year", 252), ("3 years", 756)):
            euro, dollar = _change(close, days), _change(1 / rate, days)
            if euro is not None:
                periods.append({"period": label, "euro_pct": euro, "dollar_effect_pct": dollar,
                                "in_dollars_pct": ((1 + euro / 100) / (1 + dollar / 100) - 1) * 100})
        mine = owned.get(symbol, {"symbol": symbol, "shares": 0, "average_cost": 0})
        value = mine["shares"] * price
        cost = mine["shares"] * mine["average_cost"]
        out.append({"symbol": symbol, "name": FUND_BY_SYMBOL[symbol].name, "twin": FUND_BY_SYMBOL[symbol].proxy, "price": price,
                    "price_time": str(quote.time) if quote else None, "day_pct": engine.day_change(symbol),
                    "average_200d": float(average.iloc[-1]), "above_200d_pct": (price / float(average.iloc[-1]) - 1) * 100,
                    "sell_line": float(average.iloc[-1]) * 0.97, "buy_line": float(average.iloc[-1]) * 1.03,
                    "in_trend": bool(trend.at[symbol, "in_trend"]), "below_high_pct": (price / max(float(close.tail(252).max()), price) - 1) * 100,
                    "periods": periods, "holding": {**mine, "value": value, "pnl": value - cost if cost else None,      # unknown without a price
                                                     "pnl_pct": (value / cost - 1) * 100 if cost else None},
                    "history": [[str(d.date()), round(float(c), 3), round(float(a), 3)]
                                for d, c, a in zip(close.index[-756:], close.tail(756), average.tail(756))][::-1][::2][::-1]})      # always with the last day
    return {"funds": out, "dollars_per_euro": engine.dollars_per_euro()}


@router.put("/holdings")
def save_holdings(holdings: list[Holding], request: Request):
    """What you really own, typed in by you. It stays in the local database and is never traded."""
    engine = engine_of(request)
    with engine.db.transaction():                             # `since`: a later split is added by itself (engine/latest.py)
        before = {h["symbol"]: h for h in engine.db.get("holdings", [])}
        new = {h.symbol: h.model_dump() for h in holdings}
        engine.db.set("holdings", [before[s] if s in before and {**before[s], **h} == before[s] else {**h, "since": now()[:10]} for s, h in new.items()])
    engine.version += 1
    return {"ok": True}


# ── Strategies ───────────────────────────────────────────────────────────────
@router.get("/strategies")
def strategies(request: Request):
    engine, out = engine_of(request), []
    for key, s in STRATEGIES.items():
        if s.benchmark:
            continue
        name, account = book_of(key), f"arena_{key}"
        plan = engine.planner.current(name) or {}
        if key not in plan.get("parts", {}) and account in arena.ACCOUNTS:      # without a share of your money: from its practice account
            plan = engine.planner.current(account) or {}
        rows = [{**r, "name": display_name(r["symbol"]), "target": plan["parts"][key].get(r["symbol"], 0.0)}
                for r in plan.get("signals", {}).get(key, [])]
        out.append({"key": key, "name": s.name, "summary": s.summary, "decides": s.decides, "book": name, "uses_ai": s.uses_ai, "shadow": key in SHADOW.get(name, ()),
                    "market": s.universe, "arena": account in arena.ACCOUNTS,
                    "share": engine.planner.mix(name).get(key, 0.0), "day": plan.get("day"), "signals": rows})
    return {"strategies": out, "overseer": STRATEGIES["llm_overseer"].latest_decision()}


class Settings(BaseModel):
    running: Optional[bool] = None
    day_trader: Optional[bool] = None
    arena: Optional[bool] = None
    max_drawdown_pct: Optional[float] = Field(None, ge=5, le=100)
    mix: Optional[dict[Literal["investor", "trader"], dict[str, float]]] = None

    @field_validator("mix")
    @classmethod
    def valid_mix(cls, value):
        for name, shares in (value or {}).items():
            for key, share in shares.items():
                if key not in STRATEGIES or STRATEGIES[key].benchmark or book_of(key) != name:
                    raise ValueError(f"{key} is not a strategy of the {name} book")
                if not 0 <= share <= 1:
                    raise ValueError("shares go from 0 to 1")
            if not shares or not 0 < sum(shares.values()) <= 1.0001:
                raise ValueError("the shares of a book must add up to at most 100%")
        return value


@router.put("/settings")
def save_settings(body: Settings, request: Request):
    engine = engine_of(request)
    changes = body.model_dump(exclude_none=True)
    if "mix" in changes:
        changes["mix"] = {b: {k: v for k, v in m.items() if v > 0} for b, m in changes["mix"].items()}
    return engine.change_settings(**changes)


@router.post("/books/{name}/resume")
def resume(name: BookName, request: Request):
    engine_of(request).resume(name)
    return {"ok": True}


# ── Day trader ───────────────────────────────────────────────────────────────
@router.get("/day")
def day(request: Request, date: Optional[str] = None):
    engine = engine_of(request)
    dates = [r["date"] for r in engine.db.rows("SELECT DISTINCT date FROM setups ORDER BY date DESC LIMIT 60")]
    chosen = date if date in dates else (dates[0] if dates else None)
    rows = engine.db.rows("SELECT symbol, status, details FROM setups WHERE date = ? ORDER BY id", chosen) if chosen else []
    sold = {t["symbol"]: t for t in engine.db.rows("SELECT symbol, exit_price, pnl, pnl_pct, reason FROM trades WHERE book = 'daytrade' AND substr(opened_at, 1, 10) = ?", chosen)}
    results = engine.db.row("SELECT COUNT(*) AS trades, COALESCE(SUM(pnl), 0) AS pnl, COALESCE(SUM(pnl > 0), 0) AS won FROM trades WHERE book = 'daytrade'")
    return {"phase": engine.day_trader.phase, "enabled": engine.settings["day_trader"], "dates": dates, "date": chosen, "results": results,
            "setups": [{"symbol": r["symbol"], "status": r["status"], "result": sold.get(r["symbol"]), **json.loads(r["details"])} for r in rows]}


# ── Backtests and research ───────────────────────────────────────────────────
class BacktestRequest(BaseModel):
    mix: dict[str, float]
    start: Optional[date] = None
    end: Optional[date] = None
    initial: float = Field(10_000, ge=1_000, le=10_000_000)
    cost_scale: float = Field(1.0, ge=0, le=5)
    max_drawdown_pct: float = Field(100, ge=5, le=100)

    @field_validator("mix")
    @classmethod
    def valid(cls, value):
        value = {k: v for k, v in value.items() if v > 0}
        if not value or any(k not in STRATEGIES for k in value) or sum(value.values()) > 1.0001:
            raise ValueError("pick at least one strategy; shares may add up to at most 100%")
        return value


@router.post("/backtest")
def backtest(body: BacktestRequest):
    return _tested(backtester.run, body)


def _tested(run, body: BaseModel) -> dict:
    try:
        return run(**body.model_dump(mode="json"))
    except backtester.NoTest as exc:
        raise HTTPException(422, str(exc)) from None
    except (IndexError, KeyError, ValueError) as exc:
        raise HTTPException(422, f"No prices for that period ({type(exc).__name__})") from None


class CompareRequest(BaseModel):
    start: date = date(2018, 7, 2)
    end: Optional[date] = None
    cost_scale: float = Field(1.0, ge=0, le=5)


@router.post("/backtest/compare")
def compare(body: CompareRequest):
    """All strategies next to each other. The first time can take a minute, because every model has to run."""
    return _tested(backtester.compare, body)


@router.get("/research")
def research():
    results = config.RESEARCH_DIR / "results.json"
    notes = config.RESEARCH_DIR / "README.md"
    return {"results": json.loads(results.read_text(encoding="utf-8")) if results.exists() else None,
            "notes": notes.read_text(encoding="utf-8") if notes.exists() else ""}
