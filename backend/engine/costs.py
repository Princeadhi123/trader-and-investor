"""What a trade costs. Modelled on Interactive Brokers' published prices (tiered for Europe, fixed for the US).

    Euro funds   0.05% of the trade, at least EUR 1.25, at most EUR 29
    US stocks    $0.005 a share, at least $1, at most 1% of the trade, plus 0.03% to change euros into dollars
    Slippage     0.05% for euro funds, 0.15% for thinly traded commodity notes, 0.03% for large US stocks (an
                 estimate: half the usual gap between buyers and sellers)
"""
import numpy as np

from engine.instruments import FUND_BY_SYMBOL, is_us

EU_RATE, EU_MIN, EU_MAX = 0.0005, 1.25, 29.0
US_PER_SHARE, US_MIN, US_MAX_RATE = 0.005, 1.0, 0.01
FX_RATE = 0.0003
DOLLAR_IN_EUROS = 0.9                         # roughly; only for the $1 minimum in a euro account
DIVIDEND_TAX = 0.15                           # kept by the US from the dividends of its companies
MIN_ORDER = {"EU": 250.0, "US": 100.0}        # below this, the minimum commission eats too much
SLIPPAGE = {"EU": 0.0005, "US": 0.0003, "THIN": 0.0015}


def slippage(symbol: str) -> float:
    if is_us(symbol):
        return SLIPPAGE["US"]
    fund = FUND_BY_SYMBOL.get(symbol)
    return SLIPPAGE["THIN" if fund and fund.thin else "EU"]


def min_order(symbol: str) -> float:
    return MIN_ORDER["US" if is_us(symbol) else "EU"]


def commission(symbol: str, value: float, price: float, fx: float = 1.0, converts: bool = True) -> float:
    """Fee in the currency of `value` and `price`. `fx` is what one dollar is worth in it. `converts` is
    False for an account that already holds dollars."""
    if value <= 0:
        return 0.0
    if is_us(symbol):
        fee = min(max(US_PER_SHARE * value / price, US_MIN) * fx, US_MAX_RATE * value)
        return fee + (FX_RATE * value if converts else 0.0)
    return float(np.clip(EU_RATE * value, EU_MIN, EU_MAX))
