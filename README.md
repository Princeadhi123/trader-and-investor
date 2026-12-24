# Trader & Investor

A stock, ETF and commodity version of the crypto trading bot. It invests and trades **paper money** at real market prices, in euros and dollars, and shows everything on a dashboard. No broker is connected and the program cannot place real orders.

## Start

Double-click `start.bat`, or:

```powershell
cd backend
python main.py
```

Then open http://127.0.0.1:8010. `start.bat` does that for you. You need Python 3.11 to 3.13, and Node.js 18 or newer to build the dashboard the first time.

The engine works while the window is open. It does not start by itself when the computer is switched on again. After a break it continues where it stopped: plans, positions and cash are stored in `backend/data/trading.db`. Every day it saves a copy in `backend/data/backups`, one for each day of the week. What happened is written to `backend/data/engine.log`.

Only one engine can run at a time, because two would trade the same accounts twice. A second start only opens the dashboard. If another program uses port 8010, choose another `PORT` in `backend/.env`.

The first visit offers to set a password. You can skip that, and set, change or remove it under *Settings* later. It is stored on this computer only, as a hash. If you forget it, stop the engine and run `python main.py --forget-password` in the `backend` folder. The light and dark switch is on the sign-in page, in the menu and in *Settings*.

## Run it on a server

It can also run on an Ubuntu server, such as CSC's cPouta, and be opened from anywhere over HTTPS with your password. [deploy/SERVER.md](deploy/SERVER.md) has the steps, including how your accounts move there.

## Three separate accounts

| Account | Starts with | What it does |
|---|---|---|
| Investor | €10,000 | **Core Trend** holds XNAS and SMH while each is above its 200-day average. **Global Momentum** holds the 5 strongest of 18 euro funds: stocks, commodities, bonds. Half the money each. |
| Trader | $10,000 | **AI Suppliers** holds the large US companies that sell into AI data centers, found by Snowflake in their own earnings reports. Chosen after seeing all the test years, so the paper account is its first real test. |
| Day trader | $10,000, practice | The [day-trader skill](https://github.com/Jakeschincariol/day-trader-skill) from scan to paper fill. It lost money in tests, so it does not count towards the total. |

## The AI arena

Ten more paper accounts with €10,000 each test the three leading kinds of trading AI of 2026 in three markets. Each runs next to the same trade without AI and next to buying and waiting. They are practice and do not count towards the total.

| Market | With AI | Same trade, no AI | Buy and wait |
|---|---|---|---|
| US stocks | **AI Stock Ranker**: decision trees rank all S&P 500 companies by 36 figures. **LLM Analyst**: two LLMs on Snowflake read reports, accounts and prices of 150 companies. Both hold 20 stocks and decide once a month. | Stock Momentum | S&P 500 |
| World funds | **Trend Encoder**: a small Transformer trained on this computer with 74 markets. Decides once a week how much of each of 18 funds to hold. | Trend Rule | All 18 funds |
| Commodities | The same Trend Encoder on 14 single commodities, from gold to coffee | Trend Rule | All 14 commodities |

**Is the AI needed?** The past gives no proof of it. Since 2020 the AI Stock Ranker and the Trend Encoder made less than their twins without AI. The LLM Analyst made more in 2026, the only year it can be tested on, but that lead can be luck. The live accounts keep testing all of them on days nobody has seen.

The page *AI arena* shows the live accounts and the test on the past. *How it works* is a picture of the whole program.

The two trained models are ready up to the end of 2027. After that, train them once a year with the newest data: `python -m research.yearly` in the `backend` folder (about 20 minutes, needs `requirements-dev.txt`). The page reminds you.

Results of all tests, good and bad: [backend/research/README.md](backend/research/README.md).

## Euros

- Every fund is a euro listing that EU private investors may buy (UCITS funds and commodity notes). US-listed ETFs such as QQQ are not sold to them.
- XNAS is `XNAS.DE` (Xetra) and SMH is `SMH.MI` (Milan). If you buy SMH on Xetra, set `CORE_SEMIS=VVSM.DE` in `backend/.env`. It is the same fund.
- The paper accounts buy fractions of shares, because one share of the S&P 500 fund costs over 700 euros. If you want whole shares only, set `FRACTIONAL_EU=false` in `backend/.env`. Funds that are too expensive for the account are then left out.
- The page *XNAS and SMH* splits each fund's result into the part from the companies and the part from the dollar. You can type in your own shares there. They are saved only in this program.

## What Snowflake does

| Part | Model | Effect on trades |
|---|---|---|
| Text encoder reads earnings releases from the SEC | `snowflake-arctic-embed-l-v2.0-8k` | Makes a shortlist of stocks close to the AI theme |
| LLM reads the same releases and rates what the company sells | `mistral-large3` | Decides which stocks AI Suppliers holds |
| News check before each day trade | `mistral-large3` | Can stop a trade |
| Weekly panel votes on Global Momentum | `gemma-4-31b`, `mistral-large3`, `qwen3-next-80b-a3b` | None: ten years of votes did not beat the plain rule. You can switch it on under *Strategies* |
| LLM Analyst scores 150 companies once a month, about $0.20 each time | `mistral-large3`, `qwen3-next-80b-a3b` | Decides one account of the AI arena |
| Daily note on XNAS and SMH | `mistral-large3` | None |

The access token is read from the file named by `SNOWFLAKE_ENV_FILE` in `backend/.env`, and is never copied. Without Snowflake everything runs except these parts.

## How a day runs

1. After each market closes, the engine reads the final prices and makes a new plan (Europe about 18:00, New York about 16:30, local times). It knows the holidays and short days of New York, Frankfurt and Milan.
2. When a market is open and its price is fresh, the plan is traded: sales first, then purchases. Small drifts under 20% of a position are left alone to save fees. A plan that is older than the last trading day is replaced and not traded.
3. Fees follow Interactive Brokers' price list, plus slippage.
4. An account that falls 35% below its highest value stops buying until you resume it. The limit is in *Settings*.
5. Holdings follow share splits by themselves. A price that jumps by more than a third without a known split counts only if it is still there the next day, because it is usually a misprint. After such a price, the share is traded again once normal prices have lasted an hour.
6. When trading is switched off, nothing new is bought or sold. Only an open day trade is still closed the same day.

## Limits

- Prices are free Yahoo Finance data. US prices are almost live. Xetra arrives about 15 minutes late and Milan about 20, because these exchanges sell their live prices. A paper order therefore waits for the first price from after it was given. If Yahoo changes its service, prices stop and the engine waits.
- US prices can have a backup: Alpaca's free data plan, for stocks and ETFs. It is asked when Yahoo has no answer or shows a strange price. Open a *Paper Only* account at alpaca.markets, put the two keys into `backend/.env` as `ALPACA_KEY_ID` and `ALPACA_SECRET_KEY`, and restart. `python -m engine.alpaca` in the `backend` folder checks them. The backup bridges hours, not weeks: new plans still need Yahoo's closing prices, and Alpaca has no European funds. Only prices are read, no order is sent.
- The S&P 500 changes every quarter. `python -m research.update_members` in the `backend` folder brings the list up to date, and the dashboard reminds you. The last update is from 21 December 2026.
- Companies that were taken over or failed often have no free prices. That makes tests of strategies that pick stocks look better than they were. The page *AI arena* says how many are missing.
- Dividends are added to the paper accounts on the first day a share trades without them, less the 15% that the US keeps. The backtests count them without that tax.
- A small split, such as 6 new shares for 5 old ones, looks like an ordinary bad day until Yahoo lists it. The account shows too little until then. A split or dividend that Yahoo lists after the shares were sold is still added for a week.
- Your own taxes are not included.
- Paper results are not a promise, and nothing here is investment advice.

## Folders

```
backend/engine       prices, strategies, trained models, paper accounts, day trader, main loop
backend/skill        the day-trader skill's own tools, unchanged
backend/research     training of the models, and every test: python -m research.arena, python -m research.evaluate
backend/tests        python -m pytest   (needs requirements-dev.txt)
frontend             the dashboard: npm install, npx vite build
deploy               everything for a server
```

## Credits and copyright

- The day trader's tools in `backend/skill` come from the [day-trader skill](https://github.com/Jakeschincariol/day-trader-skill) by Jake Schincariol, under the MIT license in that folder.
- [backend/research/README.md](backend/research/README.md) names the sources of the data and the studies.
- Built with the help of Claude Code.

Everything else: © 2026 Princeadhi123, all rights reserved. You are welcome to read it. Please ask before you use or copy it.
