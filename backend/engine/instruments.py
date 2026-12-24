"""What can be bought in euros, and which US fund stands in for the years before the euro fund existed.

EU rules (PRIIPs) keep retail investors from buying US-domiciled ETFs, so every fund here is a UCITS
fund or an exchange-traded commodity quoted in euros. The US twin is only used for history: its price
divided by EUR/USD extends the euro fund's series backwards, so backtests can start in 2007.
"""
import csv
from dataclasses import dataclass
from functools import lru_cache

from engine.config import BACKEND_DIR, CORE_NASDAQ, CORE_SEMIS

FX_SYMBOL = "EURUSD=X"          # dollars per euro


@dataclass(frozen=True)
class Fund:
    symbol: str                 # Yahoo ticker of the euro listing
    name: str
    group: str                  # Equity, Commodity or Bond
    proxy: str                  # US twin in dollars, history only ("" if there is none)
    thin: bool = False          # less than about a million euros traded a day, so buying and selling costs more


FUNDS: tuple[Fund, ...] = (
    Fund(CORE_NASDAQ, "Nasdaq 100 (XNAS)", "Equity", "QQQ"),
    Fund(CORE_SEMIS, "Semiconductors (SMH)", "Equity", "SMH"),
    Fund("SXR8.DE", "S&P 500", "Equity", "SPY"),
    Fund("ZPRR.DE", "US small companies", "Equity", "IWM"),
    Fund("EXSA.DE", "Europe 600", "Equity", "VGK"),
    Fund("EUNN.DE", "Japan", "Equity", "EWJ"),
    Fund("IS3N.DE", "Emerging markets", "Equity", "EEM"),
    Fund("FLXK.DE", "South Korea (memory chips)", "Equity", "EWY"),
    Fund("QDVF.DE", "US energy companies", "Equity", "XLE"),
    Fund("DFEN.DE", "Defence companies", "Equity", "ITA"),
    Fund("G2X.DE", "Gold miners", "Equity", "GDX"),
    Fund("4GLD.DE", "Gold", "Commodity", "GLD"),
    Fund("PHAG.MI", "Silver", "Commodity", "SLV"),
    Fund("COPA.MI", "Copper", "Commodity", "CPER"),
    Fund("CRUD.MI", "Crude oil", "Commodity", "USO"),
    Fund("EXXY.DE", "Broad commodities", "Commodity", "DBC"),
    Fund("IS04.DE", "US government bonds 20+ years", "Bond", "TLT"),
    Fund("EUNH.DE", "Euro government bonds", "Bond", ""),
)
# Single commodities as exchange-traded notes, a market of their own (some are also in FUNDS)
COMMODITIES: tuple[Fund, ...] = (
    Fund("4GLD.DE", "Gold", "Commodity", "GLD"),
    Fund("PHAG.MI", "Silver", "Commodity", "SLV"),
    Fund("PHPT.MI", "Platinum", "Commodity", "PPLT", thin=True),
    Fund("PHPD.MI", "Palladium", "Commodity", "PALL", thin=True),
    Fund("COPA.MI", "Copper", "Commodity", "CPER"),
    Fund("ALUM.MI", "Aluminium", "Commodity", "", thin=True),
    Fund("NICK.MI", "Nickel", "Commodity", "", thin=True),
    Fund("CRUD.MI", "Crude oil", "Commodity", "USO"),
    Fund("NGAS.MI", "Natural gas", "Commodity", "UNG", thin=True),
    Fund("WEAT.MI", "Wheat", "Commodity", "", thin=True),
    Fund("CORN.MI", "Corn", "Commodity", "", thin=True),
    Fund("SUGA.MI", "Sugar", "Commodity", "", thin=True),
    Fund("COFF.MI", "Coffee", "Commodity", "", thin=True),
    Fund("COCO.MI", "Cocoa", "Commodity", "", thin=True),
)
FUND_BY_SYMBOL = {f.symbol: f for f in (*COMMODITIES, *FUNDS)}
CORE = (CORE_NASDAQ, CORE_SEMIS)
MARKET = "SPY"                  # the broad US market, for filters and comparison


def is_us(symbol: str) -> bool:
    """US stocks have plain tickers or a one-letter share class (BRK.B); euro listings end in .DE, .MI, .PA..."""
    return "." not in symbol or len(symbol.rpartition(".")[2]) == 1


def currency(symbol: str) -> str:
    return "USD" if is_us(symbol) else "EUR"


@lru_cache(maxsize=1)
def _companies() -> dict[str, str]:
    names = {}
    for table, symbol, name in (("sp500_intervals.csv", "ticker", "company"), ("sp500_current.csv", "Symbol", "Security")):      # past members too
        with open(BACKEND_DIR / "engine" / "models" / table, encoding="utf-8", newline="") as file:
            names.update((row[symbol], row[name]) for row in csv.DictReader(file) if row[name])
    return names


def display_name(symbol: str) -> str:
    fund = FUND_BY_SYMBOL.get(symbol)
    return fund.name if fund else _companies().get(symbol, symbol)
