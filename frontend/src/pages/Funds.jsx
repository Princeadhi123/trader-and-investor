import { useEffect, useMemo, useState } from 'react'
import { send, useApi } from '../api'
import { Lines } from '../components/charts'
import { Card, Change, day, isToday, Loading, moment, money, Notice, Page, Pnl, Stat } from '../components/ui'

const COLORS = { Price: 'var(--c1)', '200-day average': 'var(--c2)' }

function Fund({ fund }) {
  const lines = useMemo(() => ({
    Price: fund.history.map(([d, c]) => [d, c]),
    '200-day average': fund.history.map(([d, , a]) => [d, a]),
  }), [fund.history])
  const mine = fund.holding
  return (
    <Card title={fund.name} subtitle={`${fund.symbol}${fund.price_time ? `, price from ${moment(fund.price_time)}` : ''}`}
      action={<span className="pill"><span className={`w-1.5 h-1.5 rounded-full ${fund.in_trend ? 'bg-up' : 'bg-warn'}`} />Core Trend rule: {fund.in_trend ? 'holds it' : 'in cash'}</span>}>
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="text-2xl font-semibold num">{money(fund.price)}</span>
        <span className="text-[13px] text-ink-2"><Change value={fund.day_pct} digits={2} /> {isToday(fund.price_time) || !fund.price_time ? 'today' : `on ${day(fund.price_time)}`}</span>
        <span className="text-[13px] text-ink-2"><Change value={fund.above_200d_pct} /> from its 200-day average</span>
        <span className="text-[13px] text-ink-2"><Change value={fund.below_high_pct} /> from the highest close in a year</span>
      </div>
      {mine.shares > 0 && (
        <p className="mt-3 text-[13px] text-ink-2">You own {mine.shares} shares worth <b className="text-ink num">{money(mine.value)}</b>
          {mine.pnl !== null && <>, <Pnl value={mine.pnl} currency="EUR" /> (<Change value={mine.pnl_pct} />)</>}.</p>
      )}
      <div className="mt-4"><Lines lines={lines} colors={COLORS} format={v => money(v, 'EUR', 0)} height={240} /></div>
      <p className="mt-2 text-xs text-ink-3">
        {fund.in_trend
          ? `The rule holds this fund until it closes below ${money(fund.sell_line)}, 3% under the average.`
          : `The rule stays in cash until the fund closes above ${money(fund.buy_line)}, 3% over the average.`}
      </p>
      <div className="overflow-x-auto"><table className="table mt-4">
        <thead><tr><th className="!pl-0">Period</th><th className="right">In euros (yours)</th><th className="right">Fund in dollars</th><th className="right !pr-0">Effect of the dollar</th></tr></thead>
        <tbody>{fund.periods.map(p => (
          <tr key={p.period}><td className="!pl-0">{p.period}</td><td className="right"><Change value={p.euro_pct} /></td><td className="right"><Change value={p.in_dollars_pct} /></td><td className="right !pr-0"><Change value={p.dollar_effect_pct} /></td></tr>))}
        </tbody>
      </table></div>
    </Card>
  )
}

function Holdings({ funds }) {
  const [rows, setRows] = useState([])
  const [message, setMessage] = useState(null)
  const stored = JSON.stringify(funds.map(f => ({ symbol: f.symbol, name: f.name, shares: f.holding.shares || '', average_cost: f.holding.average_cost || '' })))
  useEffect(() => setRows(JSON.parse(stored)), [stored])                // also when a split changed them
  const change = (i, key) => (e) => { setMessage(null); setRows(rows.map((r, j) => j === i ? { ...r, [key]: e.target.value } : r)) }
  const save = async (e) => {
    e.preventDefault()
    try {
      await send('PUT', '/holdings', rows.map(r => ({ symbol: r.symbol, shares: Number(r.shares) || 0, average_cost: Number(r.average_cost) || 0 })))
      setMessage({ text: 'Saved on this computer.' })
    } catch (error) { setMessage({ text: error.message, bad: true }) }
  }
  return (
    <Card title="What you really own" subtitle="Type in your shares and average price to follow them here. They stay on this computer and are never traded.">
      <form onSubmit={save} className="space-y-3">
        {rows.map((r, i) => (
          <div key={r.symbol} className="grid sm:grid-cols-3 gap-3 sm:items-end">
            <div className="text-[13px] font-medium sm:pb-2">{r.name}</div>
            <label className="text-xs text-ink-3">Shares<input className="field mt-1" type="number" min="0" step="any" value={r.shares} onChange={change(i, 'shares')} /></label>
            <label className="text-xs text-ink-3">Average price in euros<input className="field mt-1" type="number" min="0" step="any" value={r.average_cost} onChange={change(i, 'average_cost')} /></label>
          </div>
        ))}
        <div className="flex items-center gap-3"><button className="btn-main">Save</button>
          {message && <span role="status" className={`text-[13px] ${message.bad ? 'text-down' : 'text-ink-2'}`}>{message.text}</span>}</div>
      </form>
    </Card>
  )
}

export default function Funds() {
  const { data, error } = useApi('/funds')
  if (!data) return <Page title="XNAS and SMH"><Loading error={error} /></Page>
  const owned = data.funds.filter(f => f.holding.shares > 0)
  const value = owned.reduce((s, f) => s + f.holding.value, 0)
  const priced = owned.filter(f => f.holding.pnl !== null), pnl = priced.reduce((s, f) => s + f.holding.pnl, 0)
  const newest = owned.map(f => f.price_time).filter(Boolean).sort().pop()
  const about = !priced.length ? 'Add your average price below to see it' : priced.length < owned.length ? `Only ${priced.map(f => f.name).join(', ')}. Add the other average price below` : 'Compared with your average prices'
  return (
    <Page title="XNAS and SMH" error={error} subtitle="Your two funds in euros. They own US-listed companies, so the euro price moves with the companies and with the dollar.">
      {owned.length > 0 && (
        <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
          <Stat label="Your holdings" value={money(value)} note={newest ? `At the prices of ${moment(newest)}` : 'At the last closing prices'} />
          <Stat label="Your profit" value={priced.length ? <Pnl value={pnl} currency="EUR" /> : 'Not known yet'} note={about} />
          <Stat label="One euro" value={money(data.dollars_per_euro, 'USD', 4)} note="A weaker euro raises the value of both funds" />
        </div>
      )}
      <div className="grid xl:grid-cols-2 gap-5">{data.funds.map(f => <Fund key={f.symbol} fund={f} />)}</div>
      <Holdings funds={data.funds} />
      <Notice>The rule's position is what the paper account does. It is not advice for your own shares.</Notice>
    </Page>
  )
}
