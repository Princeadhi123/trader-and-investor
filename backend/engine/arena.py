"""The AI arena: the three AI methods that lead in 2026, each next to the same trade without AI, in three markets.

    US stocks      AI Stock Ranker (machine learning), LLM Analyst (large language models), against plain momentum
    World funds    Trend Encoder (a Transformer), against the plain trend rule
    Commodities    the same Trend Encoder and rule on 14 single commodities

Each contestant has a paper account of its own with 10,000 euros. They all trade by the same clock, costs and minimum
orders, so a difference between them comes from the method. In every market one account just buys and waits.
None of it counts towards your total.
"""
from dataclasses import dataclass

START_CASH = 10_000.0
MARKETS = {"stocks": "US stocks", "funds": "World funds", "commodities": "Commodities"}
ROLES = {"ai": "AI", "rule": "Same trade, no AI", "hold": "Buy and wait"}


@dataclass(frozen=True)
class Contestant:
    market: str
    strategy: str                       # its key in STRATEGIES
    role: str                           # one of ROLES

    @property
    def account(self) -> str:
        return f"arena_{self.strategy}"


CONTESTANTS = (
    Contestant("stocks", "stock_ranker", "ai"), Contestant("stocks", "llm_analyst", "ai"),
    Contestant("stocks", "stock_momentum", "rule"), Contestant("stocks", "hold_sp500", "hold"),
    Contestant("funds", "trend_encoder", "ai"), Contestant("funds", "trend_rule", "rule"), Contestant("funds", "hold_funds", "hold"),
    Contestant("commodities", "trend_encoder_commodities", "ai"), Contestant("commodities", "trend_rule_commodities", "rule"),
    Contestant("commodities", "hold_commodities", "hold"),
)
ACCOUNTS = {c.account: c for c in CONTESTANTS}
