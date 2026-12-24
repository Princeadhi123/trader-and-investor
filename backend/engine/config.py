"""Settings from backend/.env. Import this first: it loads the file."""
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
try:
    load_dotenv(BACKEND_DIR / ".env", encoding="utf-8-sig")
except UnicodeDecodeError:                                     # saved by an older editor
    load_dotenv(BACKEND_DIR / ".env", encoding="cp1252")

DATA_DIR = BACKEND_DIR / "data"
RESEARCH_DIR = BACKEND_DIR / "research"


def _number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def _flag(name: str, default: bool) -> bool:
    value = os.getenv(name, "").strip().lower()
    return default if not value else value in ("1", "true", "yes", "on")


# On a server: the address you type into the browser, https://name or https://name:port. A web server in front answers there and
# passes everything on. Then nobody gets in without the password, and the engine itself listens to that web server only
PUBLIC_ADDRESS = os.getenv("PUBLIC_ADDRESS", "").strip().lower().rstrip("/").removesuffix(":443")
HOST = "127.0.0.1" if PUBLIC_ADDRESS else os.getenv("HOST", "") or "127.0.0.1"
PORT = int(_number("PORT", 8010))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "") or "data/trading.db")
if not DATABASE_PATH.is_absolute():
    DATABASE_PATH = BACKEND_DIR / DATABASE_PATH

def _cash(name: str) -> float:
    """What a paper account starts with. Zero, less, or no number at all cannot be traded with."""
    amount = _number(name, 10_000 if not os.getenv(name) else 0)
    if 100 <= amount < float("inf"):
        return amount
    print(f"{name}={os.getenv(name)} in backend/.env is not an amount like 10000. A new account starts with 10000 instead.")
    return 10_000.0


INVESTOR_CASH_EUR = _cash("INVESTOR_CASH_EUR")
TRADER_CASH_USD = _cash("TRADER_CASH_USD")
FRACTIONAL_US = _flag("FRACTIONAL_US", True)
FRACTIONAL_EU = _flag("FRACTIONAL_EU", True)
ALPACA_KEY_ID, ALPACA_SECRET_KEY = os.getenv("ALPACA_KEY_ID", "").strip(), os.getenv("ALPACA_SECRET_KEY", "").strip()
CORE_NASDAQ = os.getenv("CORE_NASDAQ", "") or "XNAS.DE"
CORE_SEMIS = os.getenv("CORE_SEMIS", "") or "SMH.MI"
