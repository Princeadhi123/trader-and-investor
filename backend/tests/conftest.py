import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import config, sessions                                           # noqa: E402
from engine.db import Database                                        # noqa: E402
from engine.instruments import FUNDS                                  # noqa: E402


@pytest.fixture(autouse=True)
def no_backup(monkeypatch):
    """Your own keys are not used by tests."""
    monkeypatch.setattr(config, "ALPACA_KEY_ID", "")


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    yield database
    database.close()


@pytest.fixture
def finished(monkeypatch):
    """Sets the newest day whose closing prices are known, so that no test depends on today's date."""
    def last(day: str) -> None:
        monkeypatch.setattr(sessions, "last_finished_day", lambda market, now=None: pd.Timestamp(day))
    return last


@pytest.fixture(scope="session")
def panel():
    """1,500 made-up trading days for all funds."""
    rng, days = np.random.default_rng(7), pd.bdate_range("2018-01-01", periods=1500)
    symbols = [f.symbol for f in FUNDS]
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0.0004, 0.012, (1500, len(symbols))), axis=0)), days, symbols)
    open_ = close.shift(1).bfill() * (1 + rng.normal(0, 0.002, close.shape))
    return {"open": open_, "close": close, "high": np.maximum(open_, close) * 1.003, "low": np.minimum(open_, close) * 0.997, "value": close * 1e6}
