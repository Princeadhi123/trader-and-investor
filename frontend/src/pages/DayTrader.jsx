import { useState } from 'react'
import { useApi } from '../api'
import { Positions } from './Dashboard'
import { Card, day, Empty, Loading, money, Notice, number, Page, Pnl, Result, Stat, whySold } from '../components/ui'

const STATUS = { waiting: 'Waiting', traded: 'Bought', refused: 'Refused', missed: 'Missed', expired: 'No breakout' }
const DOT = { traded: 'bg-up', refused: 'bg-down', waiting: 'bg-fill' }

function Setup({ s }) {
  return (
    <details className="border-b border-ink/5 last:border-0 px-5 py-3">
      <summary className="grid grid-cols-[4rem_7.5rem_1fr] md:grid-cols-[5rem_8rem_8rem_1fr] gap-3 items-baseline cursor-pointer text-[13px]">
        <span className="font-semibold">{s.symbol}</span>
        <span className="text-ink-2 inline-flex items-center gap-2"><span className={`w-1.5 h-1.5 rounded-full ${DOT[s.status] || 'bg-ink-3'}`} />{s.result ? 'Sold' : STATUS[s.status]}</span>
        <span className="hidden md:block text-ink-3 num">{number(s.rel_volume, 1)}× volume</span>
        <span className="text-ink-2">{s.result && <><Result trade={s.result} currency="USD" /><br /></>}{s.reason || 'Waiting for the first bars'}</span>
      </summary>
      <div className="mt-3 text-[13px] text-ink-2 space-y-1.5 md:pl-[5.75rem]">
        {s.range && <p>Opening range {money(s.range.low, 'USD')} to {money(s.range.high, 'USD')}</p>}
        {s.trigger && <p>Breakout at {s.trigger.time} New York time, at {money(s.trigger.price, 'USD')}</p>}
        {s.plan && <p>Plan: buy {money(s.plan.entry, 'USD')}, stop {money(s.plan.stop, 'USD')}, target {money(s.plan.target, 'USD')}</p>}
        {s.result && <p>Sold at {money(s.result.exit_price, 'USD')}: {whySold(s.result.reason).toLowerCase()}. The result is after fees</p>}
        {s.verdict && <p>Time machine: {s.verdict}</p>}
        {s.news && <p>News check by an LLM on Snowflake: {s.news.reason}{s.news.headlines?.length > 0 && ` (${s.news.headlines.length} headlines read)`}</p>}
      </div>
    </details>
  )
}

export default function DayTrader() {
  const [date, setDate] = useState('')
  const { data, error } = useApi(`/day${date ? `?date=${date}` : ''}`)
  const { data: book, error: broken } = useApi('/books/daytrade')
  if (!data || !book) return <Page title="Day Trader"><Loading error={error || broken} /></Page>
  const { results } = data
  const sold = data.setups.filter(s => s.result)
  return (
    <Page title="Day Trader" error={error} subtitle="The day-trader skill, run end to end: scan, breakout, exit plan, replay, news, size, risk check, paper fill."
      actions={data.dates.length > 0 && <select aria-label="Day" className="field !w-auto" value={data.date} onChange={e => setDate(e.target.value)}>{data.dates.map(d => <option key={d} value={d}>{day(d)}</option>)}</select>}>
      <Notice>This strategy lost money in our test of the last 43 trading days (7,322 breakouts, about 0.1 of the risked amount lost per trade). It runs as practice and does not count towards your total.</Notice>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Stat label="Right now" value={<span className="text-base">{data.enabled ? data.phase : 'turned off'}</span>} note="New York hours 9:30 to 16:00, on some days before a holiday to 13:00" />
        <Stat label="Practice account" value={money(book.value, 'USD')}><Pnl value={book.pnl} currency="USD" /></Stat>
        <Stat label="Finished trades" value={results.trades} >
          {results.trades ? <>{results.won} with a profit, {results.trades - results.won} with a loss. Together <Pnl value={results.pnl} currency="USD" /></> : 'None yet'}</Stat>
        <Stat label="Risk limits" value={<span className="text-base">$50 a trade, $150 a day</span>} note="At most 3 trades, all closed before the market closes" />
      </div>
      {book.positions.length > 0 && <Card flush title="Open now"><Positions book={book} /></Card>}
      <Card flush title={data.date ? `Watchlist of ${day(data.date)}` : 'Watchlist'} subtitle="The 20 stocks with the most unusual volume in the first 15 minutes. Open a row for every step."
        action={sold.length > 0 && <span className="text-[13px] text-ink-2">{sold.length} finished: <Pnl value={sold.reduce((sum, s) => sum + s.result.pnl, 0)} currency="USD" /></span>}>
        {data.setups.length ? <div className="border-t border-line">{data.setups.map(s => <Setup key={s.symbol} s={s} />)}</div>
          : <Empty>The first list appears 16 minutes after the US market opens.</Empty>}
      </Card>
    </Page>
  )
}
