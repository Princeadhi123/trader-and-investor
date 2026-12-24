"""No strategy may use tomorrow's prices, borrow money or go short."""
import numpy as np
import pandas as pd
import pytest

from engine import encoder, filings, theme
from engine.strategies import STRATEGIES
from engine.strategies.ai_suppliers import AISuppliersStrategy
from engine.strategies.base import MAX_GROSS, month_ends
from engine.strategies.llm_overseer import combine_votes, parse_reply

FUNDS_ONLY = [s for s in STRATEGIES.values() if s.universe == "funds"]


@pytest.mark.parametrize("strategy", FUNDS_ONLY, ids=lambda s: s.key)
def test_weights_are_long_only_without_leverage(strategy, panel):
    weights = strategy.weights_history(panel)
    assert (weights >= 0).all().all()
    assert weights.sum(axis=1).max() <= MAX_GROSS + 1e-9
    assert weights.sum(axis=1).max() > 0


@pytest.mark.parametrize("strategy", FUNDS_ONLY, ids=lambda s: s.key)
@pytest.mark.parametrize("cut", [900, 1177, 1400])
def test_later_prices_do_not_change_earlier_weights(strategy, panel, cut):
    whole = strategy.weights_history(panel).iloc[:cut]
    known = strategy.weights_history({k: v.iloc[:cut] for k, v in panel.items()})
    pd.testing.assert_frame_equal(whole, known, check_freq=False)


def test_month_end_is_only_counted_when_the_month_is_over():
    days = pd.bdate_range("2026-01-01", "2026-03-30")          # 31 March is still to come
    assert [str(d.date()) for d in days[month_ends(days, "funds")]] == ["2026-01-30", "2026-02-27"]


def test_releases_count_from_the_first_close_after_they_were_public():
    days = pd.bdate_range("2026-01-05", "2026-01-16")
    accepted = pd.Series(pd.to_datetime(["2026-01-06 07:00", "2026-01-06 16:05", "2026-01-09 17:00"]))    # New York time
    assert [str(days[i].date()) for i in encoder.usable_from(accepted, days)] == ["2026-01-06", "2026-01-07", "2026-01-12"]


def test_ai_suppliers_never_uses_a_later_release(panel, monkeypatch):
    rng = np.random.default_rng(1)
    symbols, days = [f"S{i}" for i in range(120)], panel["close"].index
    close = pd.DataFrame(50 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, (len(days), 120)), axis=0)), days, symbols)
    stocks = {"close": close, "open": close, "mask": close.notna()}
    table = pd.DataFrame({"accession": [f"A{i}" for i in range(2400)], "symbol": np.repeat(symbols, 20),
                          "accepted": np.tile(pd.date_range("2018-01-10 17:00", periods=20, freq="91D"), 120)})
    vectors = rng.normal(size=(len(table), 8)).astype(np.float32)
    monkeypatch.setattr(encoder, "_anchors", lambda: (np.eye(8, dtype=np.float32)[0], np.eye(8, dtype=np.float32)[1:3]))
    ratings = dict(zip(table["accession"], rng.integers(0, 4, len(table)).tolist()))
    monkeypatch.setattr(theme, "stored_ratings", lambda: ratings)
    monkeypatch.setattr(filings, "load", lambda with_text=False: (table, vectors))
    whole = AISuppliersStrategy(top=5).weights_history(stocks).iloc[:1100]
    early = (table["accepted"] < days[1099] + pd.Timedelta(hours=16)).to_numpy()
    monkeypatch.setattr(filings, "load", lambda with_text=False: (table[early].reset_index(drop=True), vectors[early]))
    known = AISuppliersStrategy(top=5).weights_history({k: v.iloc[:1100] for k, v in stocks.items()})
    pd.testing.assert_frame_equal(whole, known, check_freq=False)
    assert (whole.iloc[-1] > 0).sum() == 5 and whole.iloc[-1].max() <= 0.15 + 1e-9


def test_only_companies_the_llm_confirmed_are_in_the_group(panel, monkeypatch):
    days = panel["close"].index[-100:]
    mask = pd.DataFrame(True, days, ["CHIPS", "LANDLORD", "UNREAD"])
    table = pd.DataFrame({"accession": ["a", "b", "c"], "symbol": mask.columns, "accepted": [days[10] + pd.Timedelta(hours=8)] * 3})
    monkeypatch.setattr(encoder, "_anchors", lambda: (np.eye(4, dtype=np.float32)[0], np.eye(4, dtype=np.float32)[1:]))
    monkeypatch.setattr(filings, "load", lambda with_text=False: (table, np.eye(4, dtype=np.float32)[[0, 0, 0]]))
    monkeypatch.setattr(theme, "stored_ratings", lambda: {"a": 3, "b": 0})
    group = theme.group(mask)
    assert not group.iloc[:10].any().any()                                     # not public yet
    assert group.iloc[-1].to_dict() == {"CHIPS": True, "LANDLORD": False, "UNREAD": False}
    assert theme.parse_rating(" 2\n") == 2
    for bad in ("", "main business", "7"):
        with pytest.raises(ValueError):
            theme.parse_rating(bad)


def test_llm_replies_are_read_strictly():
    labels = {"P1": "XNAS.DE", "P2": "4GLD.DE"}
    good = parse_reply('Sure! {"view": "calm", "multipliers": {"P1": 9, "P2": -3}}', labels)
    assert good["multipliers"] == {"XNAS.DE": 1.5, "4GLD.DE": 0.0}             # kept between 0 and 1.5
    for bad in ("no idea", '{"view": "x", "multipliers": {"P1": 1}}', '{"view": "x", "multipliers": {"P1": "high", "P2": 1}}'):
        with pytest.raises((ValueError, KeyError, TypeError)):
            parse_reply(bad, labels)
    with pytest.raises(ValueError):
        combine_votes({"gemma-4-31b": good})                                   # one vote is not a panel
