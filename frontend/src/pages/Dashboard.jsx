import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useApi } from '../api'
import { Lines } from '../components/charts'
import { Card, Change, day, Empty, Loading, moment, money, Notice, number, Page, Pnl, share, Stat, Tabs, when } from '../components/ui'

const BOOKS = [['total', 'Total'], ['investor', 'Trend Investor'], ['trader', 'AI Investor'], ['daytrade', 'Day Trader']]

export function Positions({ book, error }) {
  if (!book) return <div className="px-5"><Loading error={error} /></div>
  if (!book.positions.length) return <Empty>Nothing held right now.</Empty>
  return (
    <table className="table">
      <thead><tr><th>Name</th><th className="right">Quantity</th><th className="right">Bought at</th><th className="right">Price now</th><th className="right" title="Change on the last day it was traded">Last day</th>
        <th className="right">Value</th><th className="right">Share</th><th className="right">Profit</th></tr></thead>
      <tbody>{book.positions.map(p => (
        <tr key={p.symbol}>
          <td className="min-w-40"><div className="font-medium">{p.name}</div><div className="text-xs text-ink-3">{p.symbol}{p.price_time && `, price from ${when(p.price_time)}`}</div></td>
          <td className="right">{number(p.quantity, 4)}</td>
          <td className="right">{money(p.entry_price, p.currency)}</td>
          <td className="right">{money(p.price, p.currency)}</td>
          <td className="right"><Change value={p.day_pct} /></td>
          <td className="right">{money(p.value, book.currency)}</td>
          <td className="right">{share(p.weight)}</td>
          <td className="right"><Pnl value={p.pnl} currency={book.currency} /><div className="text-xs"><Change value={p.pnl_pct} /></div></td>
        </tr>))}
      </tbody>
    </table>
  )
}

function Growth() {
  const [name, setName] = useState('total')
  const { data, error } = useApi(`/equity/${name}`)
  const currency = name === 'trader' || name === 'daytrade' ? 'USD' : 'EUR'
  const lines = useMemo(() => ({ Value: (data || []).map(r => [r.time, r.value]) }), [data])
  const values = lines.Value.map(([, v]) => v)
  const digits = Math.max(...values) - Math.min(...values) < 20 ? 2 : 0
  return (
    <Card title="Value over time" subtitle={name === 'total' ? 'Trend Investor and AI Investor together, in euros. The practice day trader is not included.' : undefined}
      action={<Tabs label="Account" value={name} options={BOOKS} onChange={setName} />}>
      {!data ? <Loading error={error} /> : lines.Value.length > 1
        ? <Lines lines={lines} colors={{ Value: 'var(--c1)' }} times format={v => money(v, currency, digits)} height={230} />
        : <p className="text-[13px] text-ink-3 py-10 text-center">The line starts after the first few minutes of running.</p>}
    </Card>
  )
}

function Note({ note, possible }) {
  if (!note) return <Card title="Daily note"><p className="text-[13px] text-ink-3">{possible ? 'Written every weekday after 8:00 from the day\'s headlines.' : 'Needs Snowflake, which is not set up in backend/.env.'}</p></Card>
  return (
    <Card title="Daily note on XNAS and SMH" subtitle={`${day(note.day)}, written by an LLM on Snowflake. It can be wrong, and nothing trades on it.`}>
      <p className="text-[13px] leading-relaxed">{note.summary}</p>
      <ul className="mt-3 space-y-2 text-[13px] text-ink-2 list-disc pl-4">{note.points.map(p => <li key={p}>{p}</li>)}</ul>
      <details className="mt-3 text-xs text-ink-2">
        <summary className="cursor-pointer text-ink-3 hover:text-ink">Headlines it read</summary>
        <ul className="mt-2 space-y-1.5">{note.headlines.map(h => <li key={h.title}>{h.link ? <a className="hover:underline" href={h.link} target="_blank" rel="noreferrer noopener">{h.title}</a> : h.title}</li>)}</ul>
      </details>
    </Card>
  )
}

/** The AI methods next to the same trades without AI, in one small table. */
function ArenaCard() {
  const { data } = useApi('/arena')
  if (!data?.enabled) return null
  return (
    <Card flush title="AI arena" subtitle="Ten practice accounts: does the AI beat the same trade without it? Profit since the start." action={<Link className="btn" to="/arena">Open</Link>}>
      <table className="table">
        <thead><tr><th>Market</th>{Object.entries(data.roles).map(([role, label]) => <th key={role} className="right">{label}</th>)}</tr></thead>
        <tbody>{data.markets.map(m => (
          <tr key={m.key}><td className="font-medium whitespace-nowrap">{m.title}</td>
            {Object.keys(data.roles).map(role => (
              <td key={role} className="right">{m.rows.filter(r => r.role === role).map((r, _, all) => (
                <div key={r.account} title={r.name} className="whitespace-nowrap">{all.length > 1 && <span className="text-xs text-ink-3 mr-2">{r.name}</span>}<Change value={r.pnl_pct} digits={2} /></div>))}</td>))}
          </tr>))}
        </tbody>
      </table>
    </Card>
  )
}

export default function Dashboard() {
  const { data: status, error } = useApi('/status')
  const investor = useApi('/books/investor')
  const trader = useApi('/books/trader')
  const events = useApi('/events?limit=40')
  const { data: note } = useApi('/briefing')
  if (!status) return <Page title="Dashboard"><Loading error={error} /></Page>
  const { books } = status
  const gain = status.total !== null && status.total_start ? status.total - status.total_start : null
  const planning = status.busy.filter(b => b.startsWith('plan'))
  const failed = Object.values(books).filter(b => status.plan_errors[b.name])          // the arena's accounts say it on their own page
  return (
    <Page title="Dashboard" subtitle="Paper money traded at real market prices, with real costs." error={error}
      actions={status.markets.map(m => (
        <span key={m.name} className="pill" title={m.price_time ? `Last price ${moment(m.price_time)}${m.delayed ? ', 15 to 20 minutes late' : ''}` : ''}>
          <span className={`w-1.5 h-1.5 rounded-full ${m.open ? 'bg-up' : 'bg-ink-3'}`} />{m.name} {m.open ? 'open' : 'closed'}
        </span>))}>
      {!status.settings.running && <Notice>Trading is paused. Turn it on again in <Link className="underline" to="/settings">Settings</Link>.</Notice>}
      {status.error && <Notice error>{status.error}</Notice>}
      {failed.map(b => <Notice key={b.name} error>The {b.title.toLowerCase()} plan could not be updated, the last one stays in place. {status.plan_errors[b.name]}</Notice>)}
      {status.notices.map(n => <Notice key={n}>{n}</Notice>)}
      {planning.length > 0 && <Notice>Reading new prices and reports to update the plan…</Notice>}
      {Object.values(books).filter(b => b.halted).map(b => <Notice key={b.name}>The {b.title.toLowerCase()} account fell more than your limit and stopped buying. Resume it in <Link className="underline" to="/settings">Settings</Link>.</Notice>)}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Stat label="Total" value={money(status.total)}>{gain !== null && <><Pnl value={gain} currency="EUR" /> since the start</>}</Stat>
        <Stat label="Trend Investor, funds" value={money(books.investor.value)}><Pnl value={books.investor.pnl} currency="EUR" /> <Change value={books.investor.pnl_pct} digits={2} /></Stat>
        <Stat label="AI Investor, US stocks" value={money(books.trader.value, 'USD')}><Pnl value={books.trader.pnl} currency="USD" /> <Change value={books.trader.pnl_pct} digits={2} /></Stat>
        <Stat label="Day Trader, practice" value={money(books.daytrade.value, 'USD')}><Pnl value={books.daytrade.pnl} currency="USD" /> <Change value={books.daytrade.pnl_pct} digits={2} /></Stat>
      </div>

      <div className="grid lg:grid-cols-5 gap-5">
        <div className="lg:col-span-3"><Growth /></div>
        <Card title="What happened" className="lg:col-span-2">
          {!events.data ? <Loading error={events.error} /> : events.data.length ? <ul className="divide-y divide-ink/5 max-h-64 overflow-y-auto">{events.data.map(e => (
            <li key={e.id} className="py-2 text-[13px]"><span className="num text-xs text-ink-3">{moment(e.time)}</span><div className="text-ink-2">{e.text}{e.pnl !== null && <>, <Pnl value={e.pnl} currency={e.currency} /></>}</div></li>))}
          </ul> : <p className="text-[13px] text-ink-3">Nothing yet.</p>}
        </Card>
      </div>

      <ArenaCard />
      <Card flush title="Trend Investor" subtitle={`Funds that are rising, chosen by plain rules. ${money(books.investor.cash)} in cash`}><Positions book={investor.data} error={investor.error} /></Card>
      <Card flush title="AI Investor" subtitle={`US companies that sell to AI data centers, chosen by AI. ${money(books.trader.cash, 'USD')} in cash`}><Positions book={trader.data} error={trader.error} /></Card>

      <Note note={note} possible={status.snowflake} />
    </Page>
  )
}
