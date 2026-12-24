"""Every strategy the engine can run. `universe` says what it buys, and with that which account can hold it."""
from .ai_suppliers import AISuppliersStrategy
from .base import Strategy
from .core_trend import CoreTrendStrategy
from .donchian import DonchianStrategy
from .global_momentum import GlobalMomentumStrategy
from .hold import HOLDS
from .llm_analyst import LLMAnalystStrategy
from .llm_overseer import LLMOverseerStrategy
from .stock_momentum import StockMomentumStrategy
from .stock_ranker import StockRankerStrategy
from .trend_markets import TrendEncoderStrategy, TrendRuleStrategy

STRATEGIES: dict[str, Strategy] = {s.key: s for s in (
    CoreTrendStrategy(), GlobalMomentumStrategy(), DonchianStrategy(), LLMOverseerStrategy(), TrendRuleStrategy(), TrendEncoderStrategy(),
    TrendRuleStrategy("commodities"), TrendEncoderStrategy("commodities"),
    AISuppliersStrategy(), StockRankerStrategy(), LLMAnalystStrategy(), StockMomentumStrategy(), *HOLDS)}
BOOK_OF = {"funds": "investor", "commodities": "investor", "stocks": "trader"}


def book_of(key: str) -> str:
    return BOOK_OF[STRATEGIES[key].universe]
