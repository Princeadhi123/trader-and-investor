# Trader & Investor

A self-hosted paper trading engine for US stocks, euro funds and commodities, with a React dashboard and a backtester. It tests three kinds of trading AI next to the same trades without AI. It uses **virtual money only**: no broker is connected, and the program cannot place real orders.

### [Explore the results (interactive)](https://princeadhi123.github.io/trader-and-investor/) · [Open the live dashboard](https://195.148.75.113:8443/)

The dashboard needs a login. Its certificate comes from [Let's Encrypt](https://letsencrypt.org/), so browsers open it without a warning.

> **Risk warning:** trading can lose you money. The results below are backtests, not real profits, and past performance does not guarantee future results. This is not investment advice.

**Contents:** [Live setup](#what-runs-now) · [Architecture](#architecture) · [Results](#results) · [Screenshots](#screenshots) · [Features](#features) · [Quick start](#quick-start) · [Strategies](#strategies) · [Euros](#euros) · [Settings](#settings) · [Risk controls](#risk-controls) · [Server](#run-it-on-a-server) · [Limits](#limits) · [Tests and research](#tests-and-research)

## What runs now

| Account | Starts with | What it does |
|---|---|---|
| Trend Investor | €10,000 | **XNAS and SMH Trend** holds XNAS and SMH while each is above its 200-day average. **Strongest Markets** holds the 5 strongest of 18 euro funds: stocks, commodities, bonds. Half the money each |
| AI Investor | $10,000 | The **AI Company Finder** picks the large US companies that sell into AI data centers |
| AI arena, ten accounts | €10,000 each, practice | Three AI methods in three markets, next to the same trade without AI and next to buying and waiting |
| Day Trader | $10,000, practice | The [day-trader skill](https://github.com/Jakeschincariol/day-trader-skill) from scan to paper fill. It lost money in tests |

Only Trend Investor and AI Investor count towards the total. The accounts opened on 23 and 24 December 2026, so they are too young to judge.

**What it costs to run**

- **Prices:** free, from Yahoo Finance. Alpaca's free plan is an optional backup for US prices.
- **AI:** about $3 a month on Snowflake, or roughly $5 to $20 with the day trader's news checks. Without Snowflake, everything else still runs.
- **Trading fees:** only simulated. Paper trades pay what Interactive Brokers would charge, plus slippage.
- **A server,** if you want it to run all the time. It also runs on your own computer.

## Architecture

<a href="https://princeadhi123.github.io/trader-and-investor/#architecture">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
    <img src="docs/architecture-light.svg" alt="How the program works, from prices and company reports to paper trades. The numbers show what happens after each market close.">
  </picture>
</a>

The picture is [interactive on the results page](https://princeadhi123.github.io/trader-and-investor/#architecture) and on the dashboard's **How it works** page: select a box to read what it does. The numbers show what happens after a market closes.

1. After each market closes, the engine reads the final prices and makes a new plan (Europe about 18:00, New York about 16:30, local times). It knows the holidays and short days of New York, Frankfurt and Milan.
2. When a market is open and its price is fresh, the plan is traded: sales first, then purchases. Small drifts under 20% of a position are left alone to save fees. A plan that is older than the last trading day is replaced and not traded.
3. Fees follow Interactive Brokers' price list, plus slippage.
4. An account that falls 35% below its highest value stops buying until you resume it. The limit is in *Settings*.
5. Holdings follow share splits by themselves. A price that jumps by more than a third without a known split counts only if it is still there the next day, because it is usually a misprint. After such a price, the share is traded again once normal prices have lasted an hour.
6. When trading is switched off, nothing new is bought or sold. Only an open day trade is still closed the same day.

| Part | Made with |
|---|---|
| Dashboard | React, Vite, Tailwind CSS, Recharts |
| Server and login | FastAPI, behind Nginx with HTTPS and fail2ban |
| Prices | Yahoo Finance, with Alpaca as a backup for US stocks and ETFs |
| Company reports, euro rate | SEC EDGAR, European Central Bank |
| Strategies | pandas and NumPy; the ranker uses LightGBM, the Trend Encoder was trained in PyTorch |
| AI models | Open-weight LLMs and a text encoder on Snowflake Cortex |
| Database | SQLite |

## Results

<a href="https://princeadhi123.github.io/trader-and-investor/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/results-dark.svg">
    <img src="docs/results-light.svg" alt="Trend Investor: growth of 10,000 euros from January 2016 to December 2026, after costs">
  </picture>
</a>

4 January 2016 to 23 December 2026, in euros, after commission and slippage:

| Strategy | Return | A year | Worst drop | Sharpe |
|---|---|---|---|---|
| Hold XNAS + SMH, for comparison | +1,138% | +25.8% | -34% | 0.95 |
| XNAS and SMH Trend | +571% | +19.0% | -26% | 0.95 |
| **Trend Investor** (half XNAS and SMH Trend, half Strongest Markets) | **+441%** | +16.6% | -18% | 1.03 |
| Strongest Markets | +332% | +14.3% | -17% | 0.89 |
| Hold S&P 500, for comparison | +332% | +14.3% | -34% | 0.89 |

- **Holding XNAS and SMH made the most money.** The Trend Investor gave up part of that and in return had a largest drop about half as deep.
- **XNAS and SMH Trend was chosen on 2007 to 2015 only.** The years after that confirmed it.

### Does the AI help?

**Not by the evidence so far.** Growth a year of each AI method and of the same trade without AI:

| AI method | Market | 2012 to 2019 | 2020 to 2026 | 2026 alone |
|---|---|---|---|---|
| AI Stock Ranker | US stocks | +14.6% against +17.7% | +11.0% against +17.2% | +44.1% against +27.2% |
| LLM Analyst | US stocks | – | – | +46.4% against +27.2% |
| Trend Encoder | World funds | +6.2% against +6.1% | +5.3% against +8.5% | – |
| Trend Encoder | Commodities | -1.9% against -2.8% | +1.8% against +7.8% | – |

- **Since 2020, the AI Stock Ranker and the Trend Encoder made less than their twins without AI.** Only for commodities is the gap unlikely to be chance.
- **The LLM Analyst made more in 2026,** the only year it can be tested on, because its models may remember older ones. That lead can easily be luck.
- **The live accounts keep testing all of them** on days nobody has seen.

<a href="https://princeadhi123.github.io/trader-and-investor/#ai">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/arena-dark.svg">
    <img src="docs/arena-light.svg" alt="US stocks: growth of 10,000 euros from January 2020 to December 2026, after costs">
  </picture>
</a>

The AI Company Finder, the strategy of the AI Investor, was chosen after seeing all of these years, so its line is not a fair test. It grew about as fast as holding XNAS and SMH.

Everything that was tried, good and bad, is on the [results page](https://princeadhi123.github.io/trader-and-investor/), on the dashboard's **Research notes** page and in the [research README](backend/research/README.md), with the method and its limits.

## Screenshots

The dashboard with the paper accounts of 25 December 2026. Select a picture to see it larger.

<table>
  <tr>
    <td width="50%" align="center" valign="top"><b>Dashboard</b><br><br><a href="docs/dashboard.jpg"><img src="docs/dashboard.jpg" width="100%" alt="Dashboard with the paper accounts, their value over time and the latest trades"></a></td>
    <td width="50%" align="center" valign="top"><b>AI arena</b><br><br><a href="docs/arena.jpg"><img src="docs/arena.jpg" width="100%" alt="The AI arena, with each AI method next to the same trade without AI"></a></td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top"><b>Backtesting lab</b><br><br><a href="docs/backtest.jpg"><img src="docs/backtest.jpg" width="100%" alt="A backtest of the Trend Investor since 2016"></a></td>
    <td width="50%" align="center" valign="top"><b>Strategies</b><br><br><a href="docs/strategies.jpg"><img src="docs/strategies.jpg" width="100%" alt="The strategies and how the money is split between them"></a></td>
  </tr>
</table>

## Features

- **13 separate paper accounts** at real market prices, with real commissions, slippage, splits and dividends
- **AI arena** that shows live whether an AI method beats the same trade without it
- **Backtesting lab** that runs the live strategy code on old prices, one strategy alone, a mix, or all next to each other
- **Research notes** with every idea that was tried and how it did
- **XNAS and SMH page** that splits each fund's result into the part from the companies and the part from the dollar
- **How it works page** with an interactive picture of the whole program
- **Dashboard** for computers and phones, in light and dark
- **Security:** a login, HTTPS on a server, and limits against password guessing

## Quick start

You need Python 3.11 to 3.13 and Node.js 18 or newer.

```bash
git clone https://github.com/Princeadhi123/trader-and-investor.git
cd trader-and-investor
```

### Windows

Double-click `start.bat`. It installs what is missing, builds the dashboard the first time and opens it at **http://127.0.0.1:8010**.

### macOS and Linux

```bash
cd frontend
npm install
npx vite build
cd ../backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python main.py --open
```

### Good to know

- **The engine works while its window is open.** After a break it continues where it stopped: plans, positions and cash are stored in `backend/data/trading.db`. Every day it saves a copy in `backend/data/backups`, one for each day of the week.
- **Only one engine can run at a time,** because two would trade the same accounts twice. A second start only opens the dashboard.
- **The first visit offers to set a password.** You can skip that on your own computer and change it later in *Settings*. It is stored only as a hash. If you forget it, stop the engine and run `python main.py --forget-password` in the `backend` folder.
- What happened is written to `backend/data/engine.log`.

## Strategies

Choose how each account splits its money on the **Strategies** page.

| Strategy | What it does | Decides | Market |
|---|---|---|---|
| **XNAS and SMH Trend** | Holds each fund while it is above its 200-day average, with a 3% band | Every trading day | XNAS and SMH |
| **Strongest Markets** | Holds the 5 strongest funds, known as momentum | Once a month | 18 euro funds |
| **AI Company Finder** | A text encoder makes a shortlist from earnings reports, an LLM confirms what each company sells | Once a month | 150 most traded US stocks |
| **AI Stock Ranker** | Decision trees rank all companies by 36 figures and hold the best 20 | Once a month | S&P 500 |
| **LLM Analyst** | Two LLMs read reports, accounts and prices and hold the best 20 | Once a month | 150 most traded US stocks |
| **Trend Encoder** | A small Transformer, trained on 74 markets, decides how much of each to hold | Once a week | 18 funds, 14 commodities |
| **Strongest Stocks, Trend Rule** | The same trades without AI, as measuring sticks | Once a month, once a week | The same markets |
| **Weekly LLM Vote** | Three LLMs vote on Strongest Markets. Shown, not traded | Once a week | 18 euro funds |
| **Breakout Vote** | Many breakout rules vote, as in the [crypto trading bot](https://github.com/Princeadhi123/Crypto-trading-bot). Not used by default | Every trading day | 18 euro funds |

The two trained models are ready up to the end of 2027. After that, train them once a year with the newest data: `python -m research.yearly` in the `backend` folder (about 20 minutes, needs `requirements-dev.txt`). The dashboard reminds you.

**What Snowflake does**

| Part | Model | Effect on trades |
|---|---|---|
| Text encoder reads earnings releases from the SEC | `snowflake-arctic-embed-l-v2.0-8k` | Makes a shortlist of stocks close to the AI theme |
| LLM reads the same releases and rates what the company sells | `mistral-large3` | Decides which stocks the AI Investor holds |
| News check before each day trade | `mistral-large3` | Can stop a trade |
| Weekly panel votes on Strongest Markets | `gemma-4-31b`, `mistral-large3`, `qwen3-next-80b-a3b` | None: ten years of votes did not beat the plain rule. You can switch it on under *Strategies* |
| LLM Analyst scores 150 companies once a month, about $0.20 each time | `mistral-large3`, `qwen3-next-80b-a3b` | Decides one account of the AI arena |
| Daily note on XNAS and SMH | `mistral-large3` | None |

The access token is read from the file named by `SNOWFLAKE_ENV_FILE` in `backend/.env`, and is never copied. Without Snowflake everything runs except these parts.

## Euros

- Every fund is a euro listing that EU private investors may buy (UCITS funds and commodity notes). US-listed ETFs such as QQQ are not sold to them.
- XNAS is `XNAS.DE` (Xetra) and SMH is `SMH.MI` (Milan). If you buy SMH on Xetra, set `CORE_SEMIS=VVSM.DE` in `backend/.env`. It is the same fund.
- The paper accounts buy fractions of shares, because one share of the S&P 500 fund costs over 700 euros. If you want whole shares only, set `FRACTIONAL_EU=false` in `backend/.env`. Funds that are too expensive for the account are then left out.
- The page *XNAS and SMH* splits each fund's result into the part from the companies and the part from the dollar. You can type in your own shares there. They are saved only in this program.

## Settings

The split of the money, the drawdown limit, the password and the switch for trading are on the dashboard. The file `backend/.env` holds the rest. The main options:

| Setting | Default | Meaning |
|---|---|---|
| `SNOWFLAKE_ENV_FILE` | empty | File holding the Snowflake host and token for the AI parts |
| `ALPACA_KEY_ID`, `ALPACA_SECRET_KEY` | empty | Free backup for US prices |
| `INVESTOR_CASH_EUR`, `TRADER_CASH_USD` | `10000` | Virtual money at the first start |
| `CORE_NASDAQ`, `CORE_SEMIS` | `XNAS.DE`, `SMH.MI` | The two funds of XNAS and SMH Trend |
| `FRACTIONAL_US`, `FRACTIONAL_EU` | `true` | Whether the paper accounts may buy parts of a share |
| `PORT` | `8010` | Port of the dashboard |

All of them are explained in [.env.example](backend/.env.example).

## Risk controls

1. **No real orders:** there is no code that sends an order to a broker.
2. **No borrowed money:** a purchase never exceeds the free cash.
3. **Drawdown limit:** an account that falls 35% below its highest value stops buying until you resume it.
4. **Fresh prices only:** nothing is traded on an old price or while a market is closed, and a price that looks like a misprint has to last before it counts.
5. **Day trader:** at most three trades a day, each with a stop and at most $50 at risk, and everything is closed the same day.

## Run it on a server

It can run on an Ubuntu server and be opened from anywhere over HTTPS with your password. [deploy/SERVER.md](deploy/SERVER.md) has all the steps, from the certificate to moving your accounts there. It also explains how to share a server with another program.

Pushing to GitHub does not update a running server. `deploy/send.ps1` does that.

## Limits

- Prices are free Yahoo Finance data. US prices are almost live. Xetra arrives about 15 minutes late and Milan about 20, because these exchanges sell their live prices. A paper order therefore waits for the first price from after it was given. If Yahoo changes its service, prices stop and the engine waits.
- US prices can have a backup: Alpaca's free data plan, for stocks and ETFs. It is asked when Yahoo has no answer or shows a strange price. Open a *Paper Only* account at alpaca.markets, put the two keys into `backend/.env` as `ALPACA_KEY_ID` and `ALPACA_SECRET_KEY`, and restart. `python -m engine.alpaca` in the `backend` folder checks them. The backup bridges hours, not weeks: new plans still need Yahoo's closing prices, and Alpaca has no European funds. Only prices are read, no order is sent.
- The S&P 500 changes every quarter. `python -m research.update_members` in the `backend` folder brings the list up to date, and the dashboard reminds you. The last update is from 21 December 2026.
- Companies that were taken over or failed often have no free prices. That makes tests of strategies that pick stocks look better than they were. The page *AI arena* says how many are missing.
- Dividends are added to the paper accounts on the first day a share trades without them, less the 15% that the US keeps. The backtests count them without that tax.
- A small split, such as 6 new shares for 5 old ones, looks like an ordinary bad day until Yahoo lists it. The account shows too little until then. A split or dividend that Yahoo lists after the shares were sold is still added for a week.
- Your own taxes are not included.
- Paper results are not a promise, and nothing here is investment advice.

## Tests and research

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest

python -m research.arena          # the AI methods against their twins
python -m research.evaluate       # every number in the research notes
python -m research.export_site    # refresh the results page in docs/
python -m research.update_members # bring the S&P 500 list up to date
```

The architecture picture is drawn in `frontend/src/architecture.js`. After changing it, run `npm run architecture` in `frontend` to update this README and the results page.

The interactive page is served from the `gh-pages` branch. After committing changes in `docs/`, publish them with `git subtree push --prefix docs origin gh-pages`.

## Project structure

```
backend/
  main.py          The server: starts everything
  api/             Routes and login
  engine/          Prices, paper accounts, day trader, backtester, main loop
    strategies/    The strategies
    models/        The trained models
  skill/           The day-trader skill's own tools
  research/        Training, tests and results
  data/            Database and downloaded prices (not in Git)
  tests/
frontend/          React dashboard
deploy/            Everything for a server
docs/              Interactive results page
```

<details>
<summary><b>API reference</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/status` | Accounts, markets and notices |
| GET | `/api/books/{name}` | One account with its positions |
| POST | `/api/books/{name}/resume` | Buy again after the drawdown limit was reached |
| GET | `/api/equity/{name}` | Value over time |
| GET | `/api/trades` | Orders and finished trades, with the profit or loss of each |
| GET | `/api/events` | What happened |
| GET | `/api/arena` | The AI arena, live and on the past |
| GET | `/api/funds` | XNAS and SMH in euros |
| PUT | `/api/holdings` | Save your own shares for that page |
| GET | `/api/strategies` | Strategies, their signals and their share |
| PUT | `/api/settings` | Change the settings |
| GET | `/api/day` | The day trader's day |
| GET | `/api/briefing` | The daily note |
| POST | `/api/backtest` | Test a mix of strategies |
| POST | `/api/backtest/compare` | Test all strategies next to each other |
| GET | `/api/research` | The research notes |

On a server, all of them need a login.

</details>

## Credits and copyright

- The day trader's tools in `backend/skill` come from the [day-trader skill](https://github.com/Jakeschincariol/day-trader-skill) by Jake Schincariol, under the MIT license in that folder.
- [backend/research/README.md](backend/research/README.md) names the sources of the data and the studies.
- Built with the help of Claude Code.

Everything else: © 2026 Princeadhi123, all rights reserved. You are welcome to read it. Please ask before you use or copy it.
