"""Walk-forward training of the Trend Encoder (needs PyTorch; the engine itself does not).

    python -m research.train_trend_encoder --years 2012 2013 ... 2027

For each test year the networks learn only from weeks before 1 January of that year. One network takes about two
minutes on one processor core.

About 70 markets in euros take part: everything the engine trades plus US sector, country and bond funds since 2000.
Every training step draws 24 of them, so a network cannot learn single markets by heart. Positions change once a week.
The loss is DeePM's (arXiv 2601.05975): the negative Sharpe ratio of the whole portfolio after trading costs, plus a soft
minimum over quarters. COST is what an account of 10,000 euros really pays, minimum commissions included. With the 0.05%
that a large fund pays, the networks learned to trade twice as much, and the gain went to the broker.

There is no early stopping: a Sharpe ratio measured over a few years is mostly luck, and stopping at its best epoch
picks the luck. Instead every network trains for the same number of epochs and its weights are averaged along the way.
The cost and the number of epochs were chosen on the test years 2012 to 2018. The years since then are unseen.
"""
import argparse
import copy
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn

from engine import market_data
from engine.instruments import COMMODITIES, FUNDS
from engine.strategies.trend_encoder import (FEATURES, HEADS, MAX_SIZE, PATCH_DAYS, SEQ_DAYS, WEIGHTS_DIR, build_features,
                                             slots, trend_state)

WIDTH, DROPOUT, SEEDS = 32, 0.3, 3
WINDOW, BATCH, MARKETS, EPOCHS, AVERAGE = 13, 8, 24, 20, 0.97   # windows of 13 weeks, 8 per step, 24 markets each time
COST = 0.0030                                                  # commission and slippage per unit traded
WORST_WEIGHT, WORST_TEMPERATURE = 0.2, 0.5
WARM_UP = 300
PRACTICE = {
    "Equity": ("DIA MDY XLB XLF XLI XLK XLP XLU XLV XLY EWA EWC EWG EWH EWI EWK EWL EWM EWN EWO EWP EWQ EWS EWU EWD EWW EWZ EWT "
               "EFA EPP ILF FXI IYR IBB ITB XRT XME KRE").split(),
    "Bond": "IEF SHY LQD AGG TIP".split(), "Commodity": "DBA DBB DBE".split()}


class Block(nn.Module):
    def __init__(self):
        super().__init__()
        self.norm1, self.norm2 = nn.LayerNorm(WIDTH), nn.LayerNorm(WIDTH)
        self.qkv, self.proj = nn.Linear(WIDTH, 3 * WIDTH), nn.Linear(WIDTH, WIDTH)
        self.fc1, self.fc2 = nn.Linear(WIDTH, 2 * WIDTH), nn.Linear(2 * WIDTH, WIDTH)
        self.drop = nn.Dropout(DROPOUT)

    def forward(self, x, mask=None):
        b, n, d = x.shape
        q, k, v = (a.reshape(b, n, HEADS, d // HEADS).transpose(1, 2) for a in self.qkv(self.norm1(x)).chunk(3, -1))
        mixed = nn.functional.scaled_dot_product_attention(q, k, v, attn_mask=None if mask is None else torch.where(mask[:, None, None, :], 0.0, -1e9))
        x = x + self.drop(self.proj(mixed.transpose(1, 2).reshape(b, n, d)))
        return x + self.drop(self.fc2(torch.relu(self.fc1(self.norm2(x)))))


class Encoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.select = nn.Parameter(torch.zeros(len(FEATURES)))      # how much each feature counts
        self.embed = nn.Linear(PATCH_DAYS * len(FEATURES), WIDTH)
        self.pos = nn.Parameter(torch.randn(SEQ_DAYS // PATCH_DAYS, WIDTH) * 0.02)
        self.time1, self.time2, self.assets = Block(), Block(), Block()
        self.rezero = nn.Parameter(torch.zeros(1))                  # the look across markets starts switched off
        self.norm, self.head = nn.LayerNorm(WIDTH), nn.Linear(WIDTH, 1)
        nn.init.zeros_(self.head.weight)
        nn.init.zeros_(self.head.bias)

    def forward(self, x, mask, rule):
        """mask, rule [days, markets]; x [mask.sum(), SEQ_DAYS, features], those markets only -> [days, markets] in slots"""
        x = x * torch.softmax(self.select, 0) * len(self.select)
        h = self.time2(self.time1(self.embed(x.reshape(len(x), SEQ_DAYS // PATCH_DAYS, -1)) + self.pos))[:, -1]
        h = torch.zeros(*mask.shape, WIDTH).index_put(mask.nonzero(as_tuple=True), h)
        h = h + self.rezero * (self.assets(h, mask) - h)
        start = torch.where(rule > 0, -float(np.log(MAX_SIZE - 1)), -4.0)
        return MAX_SIZE * torch.sigmoid(self.head(self.norm(h))[..., 0] + start) * mask


def profit(position, days):
    """position [windows, weeks, markets], days [windows, weeks, 5, markets] -> profit per day [windows, weeks * 5], after costs"""
    daily = (position[:, :, None] * days).sum(-1)
    turnover = torch.cat([position[:, :1] * 0, (position[:, 1:] - position[:, :-1]).abs()], 1).sum(-1)
    return (daily - COST * turnover[..., None] / 5).flatten(1)


def sharpe(pnl):
    return pnl.mean(-1) / (pnl.std(-1) + 1e-5) * 252 ** 0.5


def training_data() -> dict:
    """All markets in euros, from 2000 where they existed; one row per week."""
    twins = {f.symbol: f.proxy for f in FUNDS if f.proxy}
    traded = market_data.fund_panel({f.symbol: f for f in (*FUNDS, *COMMODITIES)}.values(), "2000-01-03", 100)["close"]
    practice = [s for names in PRACTICE.values() for s in names if s not in twins.values()]
    close = pd.concat([traded, market_data.stock_panel(practice, "2000-01-03", 100)["close"]], axis=1).sort_index().ffill(limit=5)
    groups = {f.symbol: f.group for f in (*FUNDS, *COMMODITIES)} | {s: g for g, names in PRACTICE.items() for s in names}
    listed = close.notna() & (close.notna().cumsum() >= 252)
    unit = slots(close).mul(listed.sum(axis=1), axis=0) / MARKETS      # a slot of one of 24 markets
    returns = close.pct_change(fill_method=None).clip(-0.5, 0.5).fillna(0).to_numpy(np.float32)
    weeks = np.flatnonzero(week_ends(close.index, "funds"))
    weeks = weeks[(weeks >= WARM_UP) & (weeks + 5 < len(close))]
    return {"dates": close.index[weeks], "names": list(close.columns), "weeks": weeks, "features": build_features(close, close, groups),
            "mask": listed.to_numpy()[weeks], "rule": trend_state(close).to_numpy(np.float32)[weeks],
            "unit": unit.fillna(0).to_numpy(np.float32)[weeks],
            "days": np.stack([returns[weeks + k] for k in range(1, 6)], axis=1)}         # the five days after each decision


def batch(data: dict, chosen: np.ndarray, markets: np.ndarray) -> list[torch.Tensor]:
    windows = np.lib.stride_tricks.sliding_window_view(data["features"], SEQ_DAYS, axis=0)
    pick = np.ix_(chosen, markets)
    week, market = np.nonzero(data["mask"][pick])
    x = windows[data["weeks"][chosen[week]] - SEQ_DAYS + 1, markets[market]].transpose(0, 2, 1)
    days = data["days"][chosen][:, :, markets]
    return [torch.from_numpy(np.ascontiguousarray(a)) for a in (x, data["mask"][pick], data["rule"][pick], data["unit"][pick], days)]


def judge(answer, data: dict, chosen: np.ndarray, markets: np.ndarray) -> float:
    """Sharpe ratio after costs."""
    with torch.no_grad():
        parts = [profit((answer(x, m, r) * u)[None], d[None])[0]
                 for x, m, r, u, d in (batch(data, part, markets) for part in np.array_split(chosen, max(1, len(chosen) // 100)))]
    return float(sharpe(torch.cat(parts)))


def train(year: int, seed: int, data: dict) -> tuple[int, int, dict, str]:
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    rng, began = np.random.default_rng(seed), time.time()
    fit = np.flatnonzero((data["dates"] < pd.Timestamp(year, 1, 1) - pd.Timedelta(days=8)) & (data["mask"].sum(1) >= 12))
    model = Encoder()
    average = copy.deepcopy(model).eval()
    optimiser = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-2)
    for _ in range(EPOCHS):
        model.train()
        starts = rng.permutation(np.arange(rng.integers(WINDOW), len(fit) - WINDOW + 1, WINDOW))
        for i in range(0, len(starts), BATCH):
            chosen = starts[i:i + BATCH]
            if len(chosen) < 2:
                continue
            weeks = np.concatenate([fit[s:s + WINDOW] for s in chosen])
            there = np.flatnonzero(data["mask"][weeks].mean(0) > 0.3)
            x, mask, rule, unit, days = batch(data, weeks, rng.choice(there, min(MARKETS, len(there)), replace=False))
            pnl = profit((model(x, mask, rule) * unit).view(len(chosen), WINDOW, -1), days.view(len(chosen), WINDOW, 5, -1))
            worst = WORST_TEMPERATURE * torch.logsumexp(-sharpe(pnl) / WORST_TEMPERATURE, 0)
            loss = -sharpe(pnl.reshape(-1)) + WORST_WEIGHT * worst
            optimiser.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimiser.step()
            with torch.no_grad():
                for kept, new in zip(average.parameters(), model.parameters()):
                    kept.mul_(AVERAGE).add_(new, alpha=1 - AVERAGE)
    own = np.array([i for i, n in enumerate(data["names"]) if "." in n])                  # the markets the engine trades
    learned, plain = judge(average, data, fit, own), judge(lambda x, m, r: r * m, data, fit, own)
    return year, seed, {k: v.numpy() for k, v in average.state_dict().items()}, (
        f"{year} seed {seed}: Sharpe on the years it learned from {learned:.2f} (plain rule {plain:.2f}), {time.time() - began:.0f}s")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, nargs="+", required=True)
    parser.add_argument("--processes", type=int, default=4)
    parser.add_argument("--out", type=Path, default=WEIGHTS_DIR)
    args = parser.parse_args()
    data = training_data()
    args.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(args.processes) as pool:
        jobs = [pool.submit(train, year, seed, data) for year in args.years for seed in range(SEEDS)]
        stored: dict[int, dict] = {}
        for job in jobs:
            year, seed, state, line = job.result()
            print(line, flush=True)
            stored.setdefault(year, {}).update({f"s{seed}/{k}": v for k, v in state.items()})
            if seed == SEEDS - 1:
                np.savez_compressed(args.out / f"encoder_{year}.npz", **stored[year])


if __name__ == "__main__":
    main()
