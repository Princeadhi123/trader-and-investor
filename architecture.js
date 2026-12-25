/**
 * How this program works, as one picture. Plain JavaScript that draws an SVG; the way it is drawn comes from the
 * crypto trading bot's page of the same kind.
 */

// Box positions [x, y, width, height]: `wide` for computers, `tall` for phones
const SIZE = { wide: [1080, 690], tall: [360, 1048] }
const COMPUTER = { wide: [14, 136, 1052, 538], tall: [4, 104, 352, 836] }
const GROUP = { wide: [204, 276, 654, 124], tall: [56, 224, 256, 240] }

export const PARTS = {
  alpaca: {
    title: 'Alpaca', short: 'spare prices', sub: 'backup prices, US', sometimes: true, wide: [34, 20, 130, 72], tall: [6, 8, 82, 58],
    text: 'Only a second source of prices for US stocks and ETFs, not a place where this program trades. It is asked only when Yahoo has no answer or shows a strange price. It also knows their splits and dividends, but has no European funds. Data is only read: no order is ever sent there.',
    tech: 'Free IEX prices of Alpaca, alpaca.py. Needs two free keys in backend/.env',
  },
  yahoo: {
    title: 'Yahoo Finance', short: 'prices', flat: 'Yahoo', sub: '600 stocks and funds', wide: [174, 20, 200, 72], tall: [94, 8, 80, 58],
    text: 'Free prices of US stocks, euro funds and commodity notes. US prices are almost live, Xetra is about 15 minutes late and Milan about 20. If Yahoo stops answering, Alpaca helps out with US prices. For everything else the engine waits instead of guessing.',
    tech: 'Chart service of Yahoo Finance, market_data.py',
  },
  sec: {
    title: 'SEC and ECB', short: 'reports', flat: 'SEC, ECB', sub: 'company reports, euro rate', wide: [394, 20, 210, 72], tall: [180, 8, 78, 58],
    text: 'The US stock exchange authority publishes every company report the moment it is filed. The European Central Bank publishes the official euro and dollar rate of each day.',
    tech: 'SEC EDGAR, ECB reference rates',
  },
  snowflake: {
    title: 'Snowflake', short: 'AI models', sub: 'LLMs and text encoder', wide: [634, 20, 212, 72], tall: [264, 8, 90, 58],
    text: 'Runs the language models. A text encoder turns earnings reports into numbers, and open-weight LLMs read and score companies, and check the news for the Day Trader. Everything else works without it.',
    tech: 'Snowflake Cortex: Arctic Embed, Mistral Large 3, Qwen3-Next 80B, Gemma 4 31B',
  },
  browser: {
    title: 'Your browser', sub: 'light or dark', wide: [886, 20, 160, 72], tall: [60, 984, 240, 56],
    text: 'Shows the dashboard. You can close it at any time: the engine keeps working without it. On a server, that is also true while your own computer is off.',
    tech: 'React, Vite, Tailwind CSS, Recharts',
  },
  live: {
    title: 'Live prices', short: '20 seconds', sub: 'every 20 seconds', wide: [34, 166, 160, 70], tall: [12, 132, 104, 56],
    text: 'The newest price of everything that is held or about to be bought. Each price carries its own time, and nothing is traded on an old one. Share splits and dividends are followed, and a jump that looks like a misprint has to last before it counts.',
    tech: 'market_data.py, latest.py, sessions.py',
  },
  daily: {
    title: 'Daily prices', short: 'after close', sub: 'only finished days', wide: [224, 166, 180, 70], tall: [122, 132, 106, 56],
    text: 'Opening, high, low and closing price of each day, in euros. Strategies decide on finished days only. Misprints and missed share splits are repaired.',
    tech: 'pandas, Parquet files',
  },
  reports: {
    title: 'Reports', short: 'companies', sub: 'accounts of 500 companies', wide: [424, 166, 190, 70], tall: [234, 132, 96, 56],
    text: 'Sales, profit, debt and other figures of every S&P 500 company, and its earnings releases, each with the moment it became public. A test on the past therefore never sees a report too early.',
    tech: 'fundamentals.py, filings.py',
  },
  rules: {
    title: 'Simple|Rules', sub: 'no AI', when: 'daily to monthly', short: 'daily to monthly', wide: [216, 306, 118, 88], tall: [66, 254, 236, 36], strategy: true,
    text: 'XNAS and SMH Trend holds XNAS and SMH while each is above its 200-day average, and checks that every trading day. Strongest Markets holds the five strongest of 18 funds, chosen once a month. Together they steer the Trend Investor. The arena uses such rules as measuring sticks for the AI methods.',
    tech: 'core_trend.py, global_momentum.py, trend_markets.py, stock_momentum.py',
  },
  encoder: {
    title: 'Trend|Encoder', sub: 'AI: Transformer', when: 'once a week', short: 'AI, weekly', wide: [344, 306, 118, 88], tall: [66, 295, 236, 36], strategy: true,
    text: 'A small Transformer that decides each week how much of every fund or commodity to hold. It was trained on your own computer with 74 markets, for each year on earlier years only.',
    tech: 'Trained in PyTorch, runs in NumPy, trend_encoder.py',
  },
  ranker: {
    title: 'AI Stock|Ranker', sub: 'AI: decision trees', when: 'once a month', short: 'AI, monthly', wide: [472, 306, 118, 88], tall: [66, 336, 236, 36], strategy: true,
    text: 'Machine learning on 36 figures per company: price moves, accounts, industry. Once a month it ranks all S&P 500 companies, and the 20 best are held.',
    tech: 'LightGBM, ranker.py, stock_ranker.py',
  },
  analyst: {
    title: 'LLM|Analyst', sub: 'AI: two LLMs', when: 'once a month', short: 'AI, monthly', wide: [600, 306, 118, 88], tall: [66, 377, 236, 36], strategy: true,
    text: 'Once a month two LLMs read a file on each of 150 large US companies: its newest report, accounts, price moves and headlines. The 20 best scores are held.',
    tech: 'Mistral Large 3 and Qwen3-Next 80B on Snowflake, llm_analyst.py',
  },
  suppliers: {
    title: 'AI Company|Finder', sub: 'AI: encoder, LLM', when: 'once a month', short: 'AI, monthly', wide: [728, 306, 118, 88], tall: [66, 418, 236, 36], strategy: true,
    text: 'The strategy of the AI Investor. It uses an encoder and an LLM, both on Snowflake: the text encoder reads the earnings reports and makes a shortlist of 80 companies close to the AI theme, then the LLM confirms which of them really sell to AI data centers. All confirmed ones are held, and the list is renewed each month.',
    tech: 'Encoder: Arctic Embed. LLM: Mistral Large 3. ai_suppliers.py, theme.py',
  },
  plan: {
    title: 'One plan per account', sub: 'how much of each to hold', wide: [224, 440, 230, 70], tall: [76, 500, 236, 56],
    text: 'Each account has its own strategies and gets its own plan after every closed trading day. What no strategy wants to invest stays in cash. A plan is traded once, also after a restart.',
    tech: 'planner.py',
  },
  lab: {
    title: 'Backtesting lab', short: 'on old prices', sub: 'the same code on old prices', wide: [618, 440, 228, 70], tall: [148, 776, 164, 56],
    text: 'Runs the same strategies on old prices with the same costs and order sizes, one alone, in a mix, or all next to each other.',
    tech: 'backtester.py, simulator.py',
  },
  daytrader: {
    title: 'Day Trader', short: 'practice', sub: 'practice, every day', wide: [34, 560, 160, 70], tall: [8, 592, 112, 56],
    text: 'Follows the day-trader skill: finds the stocks with the most unusual volume, waits for a breakout, lets an LLM on Snowflake read the newest headlines, checks the risk, and closes everything the same day. It lost money in tests, so it only practises.',
    tech: 'day_trader.py and the skill\'s own tools',
  },
  orders: {
    title: 'Paper orders', short: 'no broker', sub: 'no broker, real costs', wide: [224, 560, 230, 70], tall: [148, 592, 164, 56],
    text: 'Sells first, then buys with the free cash, never with borrowed money. Every order pays the commission a broker would charge and a little slippage. No order leaves this program: neither Alpaca nor any other broker gets one.',
    tech: 'trading_engine.py, book.py, costs.py',
  },
  accounts: {
    title: '13 paper accounts', short: 'cash and holdings', sub: 'cash, holdings, trades', wide: [618, 560, 228, 70], tall: [148, 684, 164, 56],
    text: 'Trend Investor and AI Investor are your total. The day trader and the ten accounts of the AI arena are practice. Everything is saved, so a restart carries on where it stopped.',
    tech: 'SQLite, data/trading.db',
  },
  web: {
    title: 'Dashboard|server', flat: 'Dashboard server', sub: 'sign-in and pages', wide: [886, 166, 160, 464], tall: [12, 868, 336, 56],
    text: 'Sends the dashboard to your browser and passes on what you change. On a server, a web server in front encrypts the connection, and nobody gets in without your password. On your own computer it answers only that computer. Requests that other websites start are refused.',
    tech: 'FastAPI, accounts.py, auth.py. On a server also Nginx with HTTPS',
  },
}

// Arrows. `badge` is where the step number goes, `label` is [x, y, text-anchor]
const LINKS = {
  backup: { label: 'if Yahoo fails', dashed: true, wide: { path: [[74, 92], [74, 166]], badge: [74, 118], label: [91, 122] }, tall: { path: [[36, 66], [36, 132]], badge: [36, 88] } },
  live: { label: 'latest trades', wide: { path: [[184, 92], [184, 166]], badge: [184, 118], label: [201, 122] }, tall: { path: [[104, 66], [104, 132]], badge: [104, 88] } },
  daily: { label: 'after each close', wide: { path: [[314, 92], [314, 166]], badge: [314, 118], label: [331, 122] }, tall: { path: [[150, 66], [150, 132]], badge: [150, 88] } },
  report: { label: 'new filings', wide: { path: [[519, 92], [519, 166]], badge: [519, 118], label: [536, 122] }, tall: { path: [[246, 66], [246, 132]], badge: [246, 88] } },
  ask: { label: 'read and score', both: true, wide: { path: [[740, 92], [740, 306]], badge: [740, 118], label: [757, 122] }, tall: { path: [[336, 66], [336, 395], [302, 395]], badge: [336, 90] } },
  open: { label: 'your clicks', both: true, wide: { path: [[966, 92], [966, 166]], badge: [966, 118], label: [983, 122] }, tall: { path: [[180, 924], [180, 984]], badge: [180, 959], label: [196, 963] } },
  read: { label: 'same prices for all', wide: { path: [[314, 236], [314, 276]], badge: [314, 253], label: [331, 258] }, tall: { path: [[175, 188], [175, 224]], badge: [175, 204] } },
  facts: { label: 'figures and texts', wide: { path: [[519, 236], [519, 276]], badge: [519, 253], label: [536, 258] }, tall: { path: [[282, 188], [282, 224]], badge: [282, 204] } },
  decide: { label: 'what each one wants', wide: { path: [[339, 400], [339, 440]], badge: [339, 417], label: [356, 422] }, tall: { path: [[194, 464], [194, 500]], badge: [194, 480], label: [210, 485] } },
  test: { label: 'same code', wide: { path: [[732, 400], [732, 440]], badge: [732, 417], label: [749, 422] }, tall: { path: [[312, 440], [336, 440], [336, 804], [312, 804]], badge: [336, 660] } },
  watch: { label: 'prices', wide: { path: [[80, 236], [80, 560]], badge: [80, 420] }, tall: { path: [[24, 188], [24, 592]], badge: [24, 400] } },
  price: { label: 'is it fresh?', wide: { path: [[150, 236], [150, 535], [270, 535], [270, 560]], badge: [150, 420], label: [167, 424] }, tall: { path: [[44, 188], [44, 576], [176, 576], [176, 592]], badge: [44, 500] } },
  trade: { label: 'only the difference', wide: { path: [[339, 510], [339, 560]], badge: [339, 529], label: [356, 534] }, tall: { path: [[240, 556], [240, 592]], badge: [240, 572] } },
  // Only drawn in the view that is about it
  news: { label: 'an LLM reads the newest headlines', both: true, hidden: true, wide: { path: [[846, 56], [866, 56], [866, 652], [114, 652], [114, 630]], badge: [250, 652], label: [270, 646] }, tall: { path: [[349, 66], [349, 666], [64, 666], [64, 648]], badge: [180, 666] } },
  send: { wide: { path: [[194, 595], [224, 595]], badge: [207, 595] }, tall: { path: [[120, 620], [148, 620]], badge: [132, 620] } },
  book: { label: 'filled, minus costs', wide: { path: [[454, 595], [618, 595]], badge: [536, 595], label: [536, 578, 'middle'] }, tall: { path: [[230, 648], [230, 684]], badge: [230, 664] } },
  data: { both: true, wide: { path: [[846, 595], [886, 595]], badge: [866, 595] }, tall: { path: [[148, 712], [120, 712], [120, 868]], badge: [120, 790] } },
  results: { both: true, wide: { path: [[846, 475], [886, 475]], badge: [866, 475] }, tall: { path: [[230, 832], [230, 868]], badge: [230, 850] } },
}

const STRATEGIES = Object.keys(PARTS).filter(id => PARTS[id].strategy)

export const FLOWS = [
  {
    id: 'close', name: 'After each close', parts: ['yahoo', 'daily', ...STRATEGIES, 'plan'],
    intro: 'All planned trades start here. Prices in Europe are final at about 18:00 Berlin time, and in New York at about 16:30 local time.',
    steps: [
      ['daily', 'The engine loads the finished prices of the day. It knows the holidays of New York, Frankfurt and Milan; then nothing changes.'],
      ['read', 'Each strategy looks at the same prices and says how much of each stock, fund or commodity it wants.'],
      ['decide', 'Every account turns the wishes of its own strategies into one plan.'],
    ],
  },
  {
    id: 'tick', name: 'Every 20 seconds', parts: ['yahoo', 'alpaca', 'live', 'plan', 'orders', 'accounts'],
    intro: 'Plans are carried out when the market of each share is open. The accounts of the AI arena take part every two minutes.',
    steps: [
      ['live', 'The engine asks Yahoo for the latest prices.'],
      ['backup', 'If a US price is missing or looks strange, Alpaca is asked too.'],
      ['price', 'Only a price of the last few minutes, from an open market, may be traded on.'],
      ['trade', 'The plan is compared with what the account holds, and only the difference is traded. Drifts under a fifth of a position are left alone.'],
      ['book', 'The order is filled on paper, with commission and slippage, and saved.'],
    ],
  },
  {
    id: 'month', name: 'The AI methods', parts: ['sec', 'reports', 'snowflake', ...STRATEGIES.slice(1), 'plan'],
    intro: 'Three of the four AI methods decide at the end of each month, the Trend Encoder at the end of each week. In between they keep what they hold.',
    steps: [
      ['report', 'New company accounts and earnings reports are collected.'],
      ['facts', 'AI Stock Ranker compares 36 figures of all S&P 500 companies.'],
      ['ask', 'Snowflake reads the earnings reports: two LLMs score companies for LLM Analyst, and the text encoder and an LLM find the companies for AI Company Finder.'],
      ['decide', 'AI Company Finder steers the AI Investor. The other AI methods each have an arena account, next to one that does the same trade without AI.'],
    ],
  },
  {
    id: 'day', name: 'The Day Trader', parts: ['yahoo', 'alpaca', 'snowflake', 'live', 'daytrader', 'orders', 'accounts'],
    intro: 'Runs from the opening in New York until five minutes before the close. It has its own practice account.',
    steps: [
      ['live', 'It scans the 300 most traded US stocks for unusual volume in the first 15 minutes.'],
      ['watch', 'It waits for a price to break out, and plans the stop and the target before it buys.'],
      ['news', 'An LLM on Snowflake reads the newest headlines and can stop the purchase. Then the risk limits are checked.'],
      ['send', 'At most three trades a day, each with a stop and a target.'],
      ['book', 'Everything is closed before the market closes.'],
    ],
  },
  {
    id: 'you', name: 'The dashboard', parts: ['browser', 'web', 'accounts'],
    intro: 'The dashboard is only a window into the engine. Trading goes on when nobody is looking.',
    steps: [
      ['open', 'You open the page and sign in. On a server, this works from anywhere, also on a phone.'],
      ['data', 'The server reads accounts and plans, and saves what you change. The page updates by itself.'],
    ],
  },
  {
    id: 'test', name: 'Backtests', parts: ['browser', 'web', 'lab', ...STRATEGIES],
    intro: 'A backtest shows what a strategy would have done in the past. It never changes your accounts.',
    steps: [
      ['open', 'You choose strategies and a period.'],
      ['test', 'The lab runs the same code day by day, with trading costs. A trained model only decides on years it has not learned from.'],
      ['results', 'You see the result next to simply holding.'],
    ],
  },
]

const text = (x, y, content, { size = 12.5, fill = 'soft', weight = 400, anchor = 'start' } = {}) =>
  `<text x="${x}" y="${y}" font-size="${size}" font-weight="${weight}" text-anchor="${anchor}" fill="var(--arch-${fill})">${content}</text>`

function box(id, layout, active, interactive) {
  const part = PARTS[id], [x, y, w, h] = part[layout], cx = x + w / 2, cy = y + h / 2
  const titles = layout === 'wide' ? part.title.split('|') : [part.flat || part.title.replace('|', ' ')]
  let words
  if (part.strategy && layout === 'tall') {
    words = text(x + 12, cy + 5, titles[0], { size: 13.5, weight: 600, fill: 'ink' }) + text(x + w - 12, cy + 4, part.short, { size: 12, anchor: 'end' })
  } else {
    const top = cy - (titles.length - 1) * 9 - (part.when ? 12 : 3)
    words = titles.map((line, i) => text(cx, top + i * 18, line, { size: layout === 'wide' ? 15 : 14, weight: 600, fill: 'ink', anchor: 'middle' })).join('') +
      text(cx, top + titles.length * 18 + 1, (layout === 'tall' && part.short) || part.sub, { size: layout === 'wide' ? 12.5 : 12, anchor: 'middle' }) +
      (part.when ? text(cx, top + titles.length * 18 + 18, part.when, { size: 12.5, weight: 600, anchor: 'middle' }) : '')
  }
  const button = interactive ? ` data-part="${id}" role="button" tabindex="0" aria-label="${titles.join(' ')}: ${part.sub}${part.when ? `, ${part.when}` : ''}"` : ''
  return `<g${button} opacity="${active ? 1 : 0.65}"><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="9" fill="var(--arch-box)" stroke="var(--arch-${active ? 'flow' : 'line'})" stroke-width="${active ? 1.6 : 1.2}"${part.sometimes ? ' stroke-dasharray="6 4"' : ''}/>${words}</g>`
}

function link(id, layout, step) {
  const { both, label, dashed } = LINKS[id], { path, badge, label: at } = LINKS[id][layout], color = step ? 'flow' : 'soft'
  // The line stops inside the arrowhead, so that its square end never shows at the tip
  const head = ([x, y], [fx, fy]) => {
    const dx = Math.sign(x - fx), dy = Math.sign(y - fy)
    return { tip: `<path d="M${x},${y} L${x - 9 * dx - 5 * dy},${y - 9 * dy - 5 * dx} L${x - 9 * dx + 5 * dy},${y - 9 * dy + 5 * dx} Z" fill="var(--arch-${color})"/>`, end: [x - 6 * dx, y - 6 * dy] }
  }
  const points = [...path], last = head(path.at(-1), path.at(-2)), first = head(path[0], path[1])
  points[points.length - 1] = last.end
  if (both) points[0] = first.end
  return `<g opacity="${step ? 1 : 0.7}"><polyline points="${points.join(' ')}" fill="none" stroke="var(--arch-${color})" stroke-width="${step ? 2.2 : 1.4}"${dashed ? ' stroke-dasharray="6 4"' : ''}/>${last.tip}${both ? first.tip : ''}` +
    (at && label ? text(at[0], at[1], label, { size: layout === 'wide' ? 12.5 : 11.5, anchor: at[2], fill: step ? 'ink' : 'soft' }) : '') +
    (step ? `<circle cx="${badge[0]}" cy="${badge[1]}" r="10.5" fill="var(--arch-badge)"/>${text(badge[0], badge[1] + 4.5, step, { size: 12.5, weight: 700, fill: 'onbadge', anchor: 'middle' })}` : '') + '</g>'
}

/** The picture as SVG text. Colours come from the CSS variables --arch-*. */
export function diagram(layout, flowId, interactive = true) {
  const flow = FLOWS.find(f => f.id === flowId), [w, h] = SIZE[layout], wide = layout === 'wide'
  const steps = Object.fromEntries(flow.steps.map(([id], i) => [id, i + 1]))
  const frame = ([x, y, width, height], fill, extra = '') => `<rect x="${x}" y="${y}" width="${width}" height="${height}" rx="14" fill="var(--arch-${fill})" stroke="var(--arch-line)" ${extra}/>`
  const busy = STRATEGIES.some(id => flow.parts.includes(id))
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" role="${interactive ? 'group' : 'img'}" aria-label="How it works: ${flow.name.toLowerCase()}. ${flow.steps.map((s, i) => `${i + 1}. ${s[1]}`).join(' ')}">` +
    frame(COMPUTER[layout], 'zone', 'stroke-dasharray="5 5"') +
    (wide ? text(677, 206, 'The engine', { size: 13, weight: 600, fill: 'soft', anchor: 'middle' }) : '') +
    `<g opacity="${busy ? 1 : 0.65}">${frame(GROUP[layout], 'group')}${wide ? text(216, 295, 'Strategies', { size: 13, fill: 'ink' }) : text(68, 244, 'Strategies', { size: 12.5, fill: 'ink' })}</g>` +
    Object.keys(PARTS).map(id => box(id, layout, flow.parts.includes(id), interactive)).join('') +
    Object.keys(LINKS).filter(id => steps[id] || !LINKS[id].hidden).sort((a, b) => (steps[a] || 0) - (steps[b] || 0)).map(id => link(id, layout, steps[id])).join('') + '</svg>'
}

const CSS = `
.arch{container-type:inline-size;position:relative}
.arch-tabs{display:flex;flex-wrap:wrap;gap:6px}
.arch-tabs button{font:inherit;font-size:13px;font-weight:500;min-height:36px;padding:0 13px;border-radius:8px;border:1px solid var(--arch-line);background:var(--arch-box);color:var(--arch-ink);cursor:pointer}
.arch-tabs button[aria-pressed=true]{background:var(--arch-badge);border-color:var(--arch-badge);color:#fff;font-weight:600}
.arch-body{display:flex;flex-direction:column}
.arch-intro{margin:14px 0 0;font-size:14.5px;line-height:1.55;max-width:75ch;color:var(--arch-ink)}
.arch-picture{margin-top:16px}.arch-picture svg{display:block;width:100%;height:auto;max-width:1180px}
.arch-picture g[data-part]{cursor:pointer;outline:none}.arch-picture g[data-part]:hover{opacity:1}
.arch-picture g[data-part]:hover rect,.arch-picture g[aria-pressed=true] rect{fill:var(--arch-pick)}
.arch-picture g[aria-pressed=true]{opacity:1}.arch-picture g[aria-pressed=true] rect,.arch-picture g[data-part]:focus-visible rect{stroke:var(--arch-ink);stroke-width:2.5}
.arch-tabs button:focus-visible,.arch-card button:focus-visible{outline:3px solid var(--arch-flow);outline-offset:2px}
.arch-steps{list-style:none;margin:18px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px 28px}
.arch-steps li{display:flex;gap:11px;margin:0;font-size:14px;line-height:1.5;color:var(--arch-ink)}
.arch-steps b{flex:none;width:23px;height:23px;border-radius:50%;background:var(--arch-badge);color:#fff;font-size:12.5px;display:grid;place-items:center}
.arch-card{position:sticky;bottom:12px;margin-top:16px;padding:14px 52px 14px 18px;border-radius:12px;border:1px solid var(--arch-flow);background:var(--arch-pick);box-shadow:0 10px 30px #0005;color:var(--arch-ink)}
.arch-card[hidden]{display:none}.arch-card strong{font-size:16px}.arch-card p{margin:4px 0 0;font-size:14px;line-height:1.55;max-width:85ch}.arch-card .arch-tech{font-size:12.5px;color:var(--arch-soft)}
.arch-card button{position:absolute;top:4px;right:4px;width:44px;height:44px;border:0;background:none;color:inherit;font-size:24px;line-height:1;cursor:pointer}
@container(max-width:640px){.arch-tabs button{flex:1 1 40%}.arch-picture svg{max-width:440px}.arch-steps{order:-1}.arch-intro{order:-2}}`

/** Puts the interactive picture into `root`. Returns a function that removes it again. */
export function mount(root) {
  let flow = FLOWS[0], picked = null, layout = null
  root.innerHTML = `<style>${CSS}</style><div class="arch"><div class="arch-tabs" role="group" aria-label="What to show">${FLOWS.map(f => `<button type="button" data-flow="${f.id}">${f.name}</button>`).join('')}</div>` +
    '<div class="arch-body"><p class="arch-intro"></p><div class="arch-picture"></div><ol class="arch-steps"></ol></div>' +
    '<div class="arch-card" role="status" hidden></div></div>'
  const arch = root.querySelector('.arch'), picture = root.querySelector('.arch-picture'), card = root.querySelector('.arch-card')

  const draw = () => {
    picture.innerHTML = diagram(layout, flow.id)
    root.querySelector('.arch-intro').textContent = flow.intro
    root.querySelector('.arch-steps').innerHTML = flow.steps.map(([, words], i) => `<li><b>${i + 1}</b><span>${words}</span></li>`).join('')
    root.querySelectorAll('[data-flow]').forEach(b => b.setAttribute('aria-pressed', b.dataset.flow === flow.id))
    pick(picked)
  }
  const pick = (id) => {
    picked = id
    picture.querySelectorAll('[data-part]').forEach(g => g.setAttribute('aria-pressed', g.dataset.part === id))
    card.hidden = !id
    if (!id) return
    const part = PARTS[id]
    card.innerHTML = `<strong>${part.flat || part.title.replace('|', ' ')}</strong><p>${part.text}</p><p class="arch-tech">Technical: ${part.tech}</p><button type="button" aria-label="Close">×</button>`
    const box = picture.querySelector(`[data-part="${id}"]`)
    if (box.getBoundingClientRect().bottom > card.getBoundingClientRect().top) box.scrollIntoView({ block: 'center' })
  }
  const close = () => {
    const box = picture.querySelector(`[data-part="${picked}"]`)
    pick(null)
    box?.focus({ preventScroll: true })
  }
  arch.addEventListener('click', (e) => {
    const tab = e.target.closest('[data-flow]'), box = e.target.closest('[data-part]')
    if (tab) { flow = FLOWS.find(f => f.id === tab.dataset.flow); draw() }
    else if (box) pick(box.dataset.part === picked ? null : box.dataset.part)
    else if (e.target.closest('.arch-card button')) close()
  })
  arch.addEventListener('keydown', (e) => {
    const box = e.target.closest('[data-part]')
    if (box && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); pick(box.dataset.part === picked ? null : box.dataset.part) }
    if (e.key === 'Escape' && picked) close()
  })
  const observer = new ResizeObserver(() => {
    const next = arch.clientWidth > 640 ? 'wide' : 'tall'
    if (next !== layout) { layout = next; draw() }
  })
  observer.observe(arch)
  return () => { observer.disconnect(); root.replaceChildren() }
}
