# Research notes

Made by `python -m research.evaluate` on 2026-12-24. After costs, in euros. The dashboard shows the same page.

## AI trading in 2026, and what was built

A survey from 2026 sums up the research: no AI method has been shown to win after costs in every kind of market. So each method here trades next to the same trade without AI, in a paper account of its own. The page AI arena shows them side by side.

The three leading methods were built and tested. In none of the three markets did the AI beat the same trade without AI by the usual test. The next sections show the numbers.

| What is used in 2026 | What studies found | Here |
|---|---|---|
| Machine learning that ranks stocks | Decision trees do best, but large companies leave little to gain | AI Stock Ranker |
| LLMs that read reports and news | One study found a strong gain from April 2025 to January 2026, another that such gains were memory | LLM Analyst |
| Transformers that follow trends in many markets | The best published one had a Sharpe ratio of 0.93 after costs, its plain rule 0.45 | Trend Encoder |
| LLM agents that trade on their own | Most lost money in public contests | Not built |
| Large forecasting models (Kronos, Chronos, TimesFM) | No gain in the crypto bot's own test | Not built |

## AI arena: US stocks

20 stocks at a time from the S&P 500, chosen once a month. AI Company Finder and Strongest Stocks choose among the 150 most traded.

Is the AI needed here? Not by the evidence so far.

AI Stock Ranker against Strongest Stocks: -2.7% a year from 2012 to 2019 (t -0.6); -6.1% a year since 2020 (t -0.7); +2.1% a year in 2026 (t +0.1). The AI did not help.

LLM Analyst against Strongest Stocks: +6.3% a year in 2026 (t +0.2). A t-value under 2 can be chance, so this is no proof that the AI helps.

Best result for the risk taken in both periods: Hold the S&P 500.

The AI Company Finder, the strategy of your AI Investor, was chosen when all these years were known, so its row is not a fair test. Its paper account is.

Keep in mind: there are no free prices for many companies that went bankrupt or were bought. 26% of the index's members of 2012 and 9% of the index's members of 2020 are missing. That makes every method that picks stocks look better than it was, compared with holding the index.

| Growth a year / Sharpe / largest drop | 2012 to 2019 | 2020 to now | 2026 only |
|---|---|---|---|
| AI Stock Ranker | +14.6% / 0.87 / -33% | +11.0% / 0.52 / -45% | +44.1% / 1.82 / -11% |
| LLM Analyst | – | – | +46.4% / 1.21 / -29% |
| AI Company Finder | – | +26.4% / 0.93 / -33% | +40.6% / 1.08 / -27% |
| Strongest Stocks | +17.7% / 0.96 / -28% | +17.2% / 0.63 / -44% | +27.2% / 0.70 / -44% |
| Hold the S&P 500 | +16.3% / 1.08 / -19% | +14.4% / 0.86 / -33% | +19.1% / 1.31 / -8% |

## AI arena: world funds

18 euro funds on stocks, bonds and commodities, decided once a week.

Is the AI needed here? Not by the evidence so far.

Trend Encoder against Trend Rule: 0.0% a year from 2012 to 2019 (t 0.0); -3.0% a year since 2020 (t -1.5). The AI did not help.

Why: it was careful at the wrong time. Since 2020 it had 63% as much invested as the rule, and least in 2021, only 28%. The rule made +26% that year.

Best result for the risk taken: Trend Encoder until 2019 and Hold all 18 funds since 2020.

| Growth a year / Sharpe / largest drop | 2012 to 2019 | 2020 to now |
|---|---|---|
| Trend Encoder | +6.2% / 0.84 / -13% | +5.3% / 0.70 / -17% |
| Trend Rule | +6.1% / 0.72 / -16% | +8.5% / 0.90 / -13% |
| Hold all 18 funds | +7.4% / 0.72 / -23% | +13.6% / 0.99 / -28% |

## AI arena: commodities

14 commodity notes in euros, decided once a week. Ten of them trade little, so they pay three times the slippage.

Is the AI needed here? No, it did clearly worse.

Trend Encoder, commodities against Trend Rule, commodities: +0.8% a year from 2012 to 2019 (t +0.8); -5.9% a year since 2020 (t -2.8). The AI was clearly worse.

Why: it was careful at the wrong time. Since 2020 it had 48% as much invested as the rule, and least in 2021, only 22%. The rule made +26% that year.

Best result for the risk taken: Hold all 14 commodities until 2019 and Trend Rule, commodities since 2020.

| Growth a year / Sharpe / largest drop | 2012 to 2019 | 2020 to now |
|---|---|---|
| Trend Encoder, commodities | -1.9% / -0.36 / -21% | +1.8% / 0.30 / -16% |
| Trend Rule, commodities | -2.8% / -0.39 / -29% | +7.8% / 0.81 / -14% |
| Hold all 14 commodities | -3.8% / -0.26 / -41% | +8.0% / 0.58 / -25% |

## What the AI Stock Ranker learned

Each year's model learned from earlier years only. Rank correlation goes from -1 to 1 and says how well the ranking matched the next month. The other number is the return of the 20 best stocks minus the average stock, per month. No version reaches a t-value of 2, so none is proven. The texts did not add anything either.

Part of it is chance, because the training uses random numbers. So 25 trainings are averaged. Groups of 5 of them agreed on 82% of the 20 best stocks, and the result of these stocks since 2020 went from +0.05% to +0.19% a month. All 25 together made +0.29%.

What today's model looks at most: traded amount, free cash flow for the price, ups and downs over 1 year, return over 3 years before the last, company size, gross profit on assets, ups and downs of its own, jump on its last earnings report. No single number dominates.

| Model | Rank correlation, 2012-19 | t-value | 20 best, 2012-19 | t-value | Rank correlation since 2020 | t-value | 20 best since 2020 | t-value |
|---|---|---|---|---|---|---|---|---|
| Trees, prices and accounts (used) | +0.014 | +1.2 | +0.03% | +0.2 | +0.004 | +0.4 | +0.29% | +0.7 |
| Trees, prices only | +0.017 | +1.5 | -0.17% | -0.7 | +0.011 | +0.9 | +0.25% | +0.6 |
| Trees, with Snowflake's text encoder added | – | – | – | – | +0.008 | +0.7 | +0.42% | +1.0 |
| Straight-line model, no trees | +0.009 | +0.6 | +0.04% | +0.1 | +0.001 | +0.1 | -0.07% | -0.2 |
| Plain momentum, no learning | -0.001 | -0.0 | +0.01% | +0.0 | +0.006 | +0.3 | +0.36% | +0.5 |

## Do LLMs pick better stocks?

Two LLMs scored 150 companies at 12 month ends. All of these months came after the models' training ended, so they could not remember them.

The scores say little about the next month. The difference to zero is well within chance, so a good year of the LLM Analyst can be luck. A year is a short test. The paper account keeps counting.

One reason is that the models like almost every company: 92% of their scores are above zero, although they were told that most shares deserve a score near 0. In a typical month 23 companies share the score that decides who is among the best 20. The price trend then decides between them.

| Scores by | Rank correlation | t-value | Months above 0 | 20 best minus average, a month | t-value | Months above 0 |
|---|---|---|---|---|---|---|
| Both LLMs together (used) | -0.007 | -0.2 | 6 of 12 | +0.87% | +0.8 | 7 of 12 |
| Mistral Large 3 | +0.021 | +0.3 | 6 of 12 | +1.96% | +0.9 | 7 of 12 |
| Qwen3-Next 80B | -0.015 | -0.5 | 6 of 12 | +0.52% | +0.6 | 7 of 12 |
| Plain momentum, no AI | +0.034 | +0.4 | 8 of 12 | +1.83% | +0.5 | 9 of 12 |

## The Trend Investor account

Holding XNAS and SMH made the most money. The Trend Investor gave up part of that growth and in return had a much smaller largest drop, in both periods.

XNAS and SMH Trend was chosen on 2007 to 2015 only. The years after that confirmed it, which is a fairer test than picking the best rule on all years.

| Growth a year / Sharpe / largest drop | 2007 to 2015 | 2016 to 2026 | 2024 to 2026 |
|---|---|---|---|
| Trend Investor (half XNAS and SMH Trend, half Strongest Markets) | +10.3% / 0.73 / -19% | +16.6% / 1.03 / -18% | +27.7% / 1.36 / -18% |
| XNAS and SMH Trend | +8.8% / 0.62 / -26% | +19.0% / 0.95 / -26% | +23.4% / 1.03 / -22% |
| Strongest Markets | +11.5% / 0.72 / -21% | +14.3% / 0.89 / -17% | +33.4% / 1.51 / -15% |
| Breakout Vote | +1.6% / 0.25 / -14% | +3.1% / 0.47 / -12% | +8.5% / 1.03 / -9% |
| Hold XNAS + SMH | +11.4% / 0.56 / -52% | +25.8% / 0.95 / -34% | +30.5% / 1.02 / -31% |
| Hold S&P 500 | +8.2% / 0.46 / -51% | +14.3% / 0.89 / -34% | +18.0% / 1.16 / -23% |

## Which trend rule

The crypto bot's rule was tried first. It leaves stock funds too often and buys them back higher.

| Growth a year / Sharpe / largest drop | 2007 to 2015 | 2016 to 2026 | 2024 to 2026 |
|---|---|---|---|
| 200 days, 3% band (used) | +8.8% / 0.62 / -26% | +19.0% / 0.95 / -26% | +23.4% / 1.03 / -22% |
| 200 days, no band | +8.4% / 0.59 / -27% | +17.1% / 0.87 / -26% | +20.5% / 0.92 / -23% |
| 100 days | +8.5% / 0.60 / -30% | +14.9% / 0.85 / -26% | +23.4% / 1.12 / -21% |
| 50, 100 and 200 days (the crypto bot's rule) | +3.5% / 0.34 / -24% | +11.8% / 0.77 / -17% | +19.8% / 1.07 / -16% |

## How many markets to hold

Neighbouring settings give similar results, so the choice of five is not a lucky one. Three did best since 2024 because semiconductors and Korea led. That can turn quickly.

| Growth a year / Sharpe / largest drop | 2007 to 2015 | 2016 to 2026 | 2024 to 2026 |
|---|---|---|---|
| Strongest 3 | +11.2% / 0.65 / -26% | +14.2% / 0.74 / -23% | +43.6% / 1.53 / -21% |
| Strongest 4 | +10.7% / 0.65 / -25% | +13.4% / 0.77 / -23% | +38.5% / 1.56 / -18% |
| Strongest 5 (used) | +11.5% / 0.72 / -21% | +14.3% / 0.89 / -17% | +33.4% / 1.51 / -15% |
| Strongest 6 | +9.6% / 0.65 / -23% | +13.5% / 0.92 / -19% | +27.6% / 1.43 / -16% |

## Do LLMs improve the rule?

Three models on Snowflake voted on every position in 572 weeks, with names and dates hidden. The votes did not help: the result is slightly worse than the plain rule, and positions they raised did not do better the week after than positions they cut.

So the votes are collected and shown every week, but not traded. The engine can switch them on when unseen weeks show an advantage. This agrees with studies from 2025 and 2026, linked below.

| Growth a year / Sharpe / largest drop | 2016 to 2020 | 2021 to Apr 2026 | All | Since May 2026, unseen |
|---|---|---|---|---|
| Strongest Markets, plain rule | +8.4% / 0.68 / -16% | +22.0% / 1.20 / -17% | +14.8% / 0.92 / -17% | +8.6% / 0.45 / -15% |
| Weekly LLM Vote, three models | +7.9% / 0.68 / -15% | +19.1% / 1.11 / -19% | +13.5% / 0.90 / -18% | +7.9% / 0.44 / -15% |

## The AI Investor account

Snowflake's encoder read 11,798 earnings releases and made a shortlist of 80 stocks close to the theme. An LLM then rated what each company sells. Confirmed today: ADI, AMAT, AMD, AMZN, ANET, APH, AVGO, BE, CDNS, CIEN, COHR, CSCO, DELL, EQIX, ETN, GEV, GOOG, HPE, IBM, INTC, KLAC, LITE, LRCX, MCHP, META, MPWR, MRVL, MSFT, MU, NVDA, ON, ORCL, SMCI, SNDK, SNPS, STX, TER, TXN, VRT, WDC.

It did about as well as holding XNAS and SMH, and much better than the average stock. Most of its profit is the AI theme itself, which you already own.

This strategy has no unseen test yet. About 20 versions were compared. The first, with the encoder alone, did worse than holding XNAS and SMH and let in a health-care landlord and a gold miner, so the LLM step was added. All of that happened after seeing the results of both periods. The live paper account is its first real test.

Holding only the strongest companies often made more: the 5 strongest did better until 2022, and the 10 strongest after. But both lost almost half at their worst after 2023, so all confirmed companies are held. That was a choice for smaller drops, not a proven advantage.

Three more warnings. The description of the theme was written in 2026, when everybody knew that AI infrastructure had won, and the LLM that rated old releases may know what happened later. Both make the history look better than it could have been. The LLM also makes mistakes: Ford and Medtronic were confirmed at times. And stocks that were taken over or failed are partly missing from free price data.

| Growth a year / Sharpe / largest drop | 2018 to 2022 | 2023 to 2026 | 2018 to 2026 |
|---|---|---|---|
| AI Company Finder (all confirmed by the LLM, used) | +16.6% / 0.68 / -32% | +36.2% / 1.20 / -30% | +25.8% / 0.94 / -32% |
| Only the 20 strongest of them | +16.5% / 0.68 / -32% | +35.6% / 1.06 / -43% | +25.3% / 0.88 / -43% |
| Only the 10 strongest of them | +17.3% / 0.68 / -34% | +46.0% / 1.13 / -48% | +30.4% / 0.92 / -48% |
| Only the 5 strongest of them | +17.6% / 0.73 / -30% | +38.8% / 1.06 / -47% | +27.3% / 0.91 / -47% |
| Encoder alone, 40 closest stocks | +13.6% / 0.65 / -32% | +24.3% / 1.06 / -24% | +18.5% / 0.84 / -32% |
| 10 strongest of all 150 stocks | +11.8% / 0.52 / -30% | +22.4% / 0.73 / -48% | +16.4% / 0.62 / -48% |
| All 150 stocks (with 100,000 euros) | +12.4% / 0.65 / -34% | +13.6% / 0.97 / -19% | +13.1% / 0.76 / -34% |
| Hold XNAS + SMH | +15.8% / 0.64 / -33% | +36.2% / 1.22 / -32% | +25.9% / 0.93 / -33% |
| Hold S&P 500 | +11.6% / 0.67 / -34% | +18.4% / 1.24 / -23% | +15.0% / 0.91 / -34% |

## Does the text of a release predict the price?

Tested on the 20 trading days after each release, learning only from earlier years. Rank correlation goes from -1 to 1, and a t-value under 2 means it could be chance. No signal passed, so none is traded.

| Signal | Releases | Rank correlation | t-value | Best minus worst fifth | t-value |
|---|---|---|---|---|---|
| Text, read by the encoder | 4,371 | +0.005 | +0.2 | -0.30% | -0.4 |
| Jump on the news | 4,371 | +0.006 | +0.4 | +0.57% | +1.3 |
| Both, averaged | 4,371 | +0.007 | +0.3 | -0.27% | -0.4 |
| AI score of the text | 4,371 | -0.004 | -0.1 | -0.15% | -0.2 |

## The skill's daily chart setups

Return after each setup, minus the average of the same 150 stocks. No setup had an advantage that held in both periods, so none gets money.

| Held for 5 days | Cases 2017-21 | Edge | t-value | Cases 2022-26 | Edge | t-value |
|---|---|---|---|---|---|---|
| Breakout over 20 days | 29,175 | -0.08% | -0.7 | 25,564 | -0.07% | -0.5 |
| Bull flag | 5,203 | -0.02% | -0.1 | 7,134 | +0.19% | +1.0 |
| Back over the 20-day average | 11,702 | -0.10% | -0.7 | 11,492 | -0.15% | -1.0 |
| Oversold | 5,634 | +0.16% | +0.6 | 5,852 | +0.04% | +0.2 |
| Oversold bounce | 3,047 | -0.01% | -0.0 | 3,251 | -0.07% | -0.2 |
| Oversold in an uptrend | 2,703 | -0.15% | -0.6 | 2,510 | -0.04% | -0.1 |
| RSI(2) below 10 in uptrend | 10,583 | +0.00% | +0.0 | 9,646 | +0.10% | +0.6 |
| RSI(2) below 5 in uptrend | 4,953 | -0.03% | -0.1 | 4,390 | +0.00% | +0.0 |
| 52-week high | 13,099 | -0.07% | -0.4 | 9,851 | -0.01% | -0.1 |

## The day trader: opening-range breakouts

Tested on the 43 days for which free 5-minute prices exist. A result of -0.1 means that a trade risking $50 lost $5 on average. 8 of 8 variants lost money, 8 of them even without costs.

Published studies found gains with this rule until 2023. Two months are a short test, but there is no evidence for it now. It therefore runs on a practice account that does not count.

| Rule | Trades | Won | Result per trade, in risks | Without costs |
|---|---|---|---|---|
| Stop in the middle, target 2 times the risk (used), all | 7,322 | 40% | -0.104 | -0.032 |
| Stop in the middle, target 2 times the risk (used), 20 most unusual volume | 860 | 37% | -0.193 | -0.134 |
| Stop in the middle, target 1 time the risk, all | 7,322 | 48% | -0.101 | -0.028 |
| Stop in the middle, target 1 time the risk, 20 most unusual volume | 860 | 43% | -0.170 | -0.112 |
| Stop at the bottom, target 2 times the risk, all | 7,322 | 45% | -0.065 | -0.025 |
| Stop at the bottom, target 2 times the risk, 20 most unusual volume | 860 | 40% | -0.143 | -0.111 |
| Stop at the bottom, sold at the close, all | 7,322 | 45% | -0.068 | -0.028 |
| Stop at the bottom, sold at the close, 20 most unusual volume | 860 | 40% | -0.144 | -0.111 |

## What these tests cannot show

Prices come from free sources. European prices arrive about 15 minutes late, and tax is left out, except the 15% that the US keeps from dividends in the paper accounts.

Commissions follow Interactive Brokers' price list. Slippage is an estimate: 0.05% for euro funds, 0.15% for commodity notes that trade little and 0.03% for large US stocks.

Many rules were compared here, and the best of many always looks a little too good. Expect less than these tables show.

- [Survey of AI in trading (arXiv 2609.04917)](https://arxiv.org/abs/2609.04917)
- [DeePM, the trend Transformer (arXiv 2601.05975)](https://arxiv.org/abs/2601.05975)
- [LLMs that score stocks every day (arXiv 2601.11958)](https://arxiv.org/abs/2601.11958)
- [LLM trading gains that were memory (arXiv 2611.22177)](https://arxiv.org/abs/2611.22177)
- [Trees against deep networks for stock returns (arXiv 2511.18578)](https://arxiv.org/abs/2511.18578)
- [LiveTradeBench, LLM agents in live markets (arXiv 2511.03628)](https://arxiv.org/abs/2511.03628)
- [LLM Trading Agents Earn Beta, Not Alpha (arXiv 2611.19530)](https://arxiv.org/abs/2611.19530)
- [LLM-based investing strategies over the long run (arXiv 2505.07078)](https://arxiv.org/abs/2505.07078)
- [StockBench: Can LLM Agents Trade Stocks Profitably In Real-world Markets? (arXiv 2510.02209)](https://arxiv.org/abs/2510.02209)
- [Moskowitz, Ooi and Pedersen: Time series momentum](https://doi.org/10.1016/j.jfineco.2011.11.003)
- [Zarattini, Barbon and Aziz: opening-range breakouts with unusual volume](https://ideas.repec.org/p/chf/rpseri/rp2498.html)
- [The day-trader skill](https://github.com/Jakeschincariol/day-trader-skill)
- [S&P 500 membership over time (MIT license)](https://github.com/fja05680/sp500)
