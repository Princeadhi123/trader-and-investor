import { Fragment, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown } from 'lucide-react'
import { useApi } from '../api'
import { Lines } from '../components/charts'
import { Holdings } from '../components/holdings'
import { Card, Change, day, Loading, moment, money, Notice, Page, Pnl, Stat, Tabs } from '../components/ui'

function Growth({ books }) {
  const [name, setName] = useState('total')
  const { data, error } = useApi(`/equity/${name}`)
  const currency = books[name]?.currency || 'EUR'
  const lines = useMemo(() => ({ Value: (data || []).map(r => [r.time, r.value]) }), [data])
  const values = lines.Value.map(([, v]) => v)
  const digits = Math.max(...values) - Math.min(...values) < 20 ? 2 : 0
  return (
    <Card title="Value over time" subtitle={name === 'total' ? 'All accounts together, in euros' : books[name].about}
      action={<select aria-label="Account" className="field !w-auto" value={name} onChange={e => setName(e.target.value)}>
        <option value="total">All accounts</option>{Object.values(books).map(b => <option key={b.name} value={b.name}>{b.title}</option>)}</select>}>
      {!data ? <Loading error={error} /> : lines.Value.length > 1
        ? <Lines lines={lines} colors={{ Value: 'var(--c1)' }} times format={v => money(v, currency, digits)} height={230} />
        : <p className="text-[13px] text-ink-3 py-10 text-center">The line starts after the first few minutes of running.</p>}
    </Card>
  )
}

const ORDER = { best: (a, b) => b.pnl_pct - a.pnl_pct, today: (a, b) => b.today_pct - a.today_pct, kind: () => 0 }

/** Every account in one table; a row opens to show what it holds. */
function Accounts({ books, errors }) {
  const [open, setOpen] = useState(''), [order, setOrder] = useState('best')
  const rows = Object.values(books).sort(ORDER[order])
  return (
    <Card flush title={`All ${rows.length} accounts`} subtitle="Each has its own money. Select one to see what it holds."
      action={<Tabs label="Order" value={order} options={[['best', 'Best first'], ['today', 'Best today'], ['kind', 'By kind']]} onChange={setOrder} />}>
      <table className="table tight">
        <thead><tr><th>Account</th><th className="right">Profit</th><th className="right">Today</th><th className="right">Value</th><th className="right">In cash</th><th className="right">Holds</th>
          <th className="right" title="Profit or loss so far of what it still holds">On what it holds</th><th className="right" title="Profit or loss of what it has sold, after fees">From sold trades</th><th aria-label="Details" /></tr></thead>
        <tbody>{rows.map(b => (
          <Fragment key={b.name}>
            <tr className="cursor-pointer" onClick={() => setOpen(open === b.name ? '' : b.name)}>
              <td className="min-w-40"><div className="font-medium">{b.title}</div><div className="text-xs text-ink-3">{b.about}</div>
                {b.halted && <div className="text-xs text-down">Buying stopped after a loss</div>}{errors[b.name] && <div className="text-xs text-down">Its plan could not be updated</div>}</td>
              <td className="right"><Change value={b.pnl_pct} digits={2} className="font-semibold" /><div className="text-xs"><Pnl value={b.pnl} currency={b.currency} /></div></td>
              <td className="right"><Change value={b.today_pct} digits={2} /><div className="text-xs"><Pnl value={b.today} currency={b.currency} /></div></td>
              <td className="right">{money(b.value, b.currency)}</td>
              <td className="right">{money(b.cash, b.currency, 0)}</td>
              <td className="right">{b.holds || <span className="text-ink-3">Nothing</span>}</td>
              <td className="right">{b.holds ? <Pnl value={b.held_pnl} currency={b.currency} /> : <span className="text-ink-3">–</span>}</td>
              <td className="right">{b.trades ? <><Pnl value={b.closed_pnl} currency={b.currency} /><div className="text-xs text-ink-3">{b.won} won, {b.trades - b.won} lost</div></> : <span className="text-ink-3">None yet</span>}</td>
              <td className="right"><button className="p-1.5 rounded-md text-ink-3 hover:text-ink hover:bg-ink/5" aria-expanded={open === b.name} aria-label={`Holdings of ${b.title}`}><ChevronDown size={16} className={open === b.name ? 'rotate-180' : ''} /></button></td>
            </tr>
            {open === b.name && <tr><td colSpan={9} className="!p-0 bg-ink/[0.03]"><div className="overflow-x-auto"><Holdings account={b.name} /></div>
              <p className="px-5 py-3 text-xs"><Link className="underline text-ink-2" to={`/trades?account=${b.name}`}>Its trades</Link></p></td></tr>}
          </Fragment>))}
        </tbody>
      </table>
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

export default function Dashboard() {
  const { data: status, error } = useApi('/status')
  const events = useApi('/events?limit=60')
  const { data: note } = useApi('/briefing')
  if (!status) return <Page title="Dashboard"><Loading error={error} /></Page>
  const { books, together: all } = status, list = Object.values(books)
  const planning = status.busy.filter(b => b.startsWith('plan'))
  const ranked = [...list].sort(ORDER.best), best = ranked[0], worst = ranked[ranked.length - 1]
  const up = list.filter(b => b.pnl > 0).length
  return (
    <Page title="Dashboard" subtitle="Paper money traded at real market prices, with real costs." error={error}
      actions={status.markets.map(m => (
        <span key={m.name} className="pill" title={m.price_time ? `Last price ${moment(m.price_time)}${m.delayed ? ', 15 to 20 minutes late' : ''}` : ''}>
          <span className={`w-1.5 h-1.5 rounded-full ${m.open ? 'bg-up' : 'bg-ink-3'}`} />{m.name} {m.open ? 'open' : 'closed'}
        </span>))}>
      {!status.settings.running && <Notice>Trading is paused. Turn it on again in <Link className="underline" to="/settings">Settings</Link>.</Notice>}
      {status.error && <Notice error>{status.error}</Notice>}
      {list.filter(b => status.plan_errors[b.name]).map(b => <Notice key={b.name} error>The plan of {b.title} could not be updated, the last one stays in place. {status.plan_errors[b.name]}</Notice>)}
      {status.notices.map(n => <Notice key={n}>{n}</Notice>)}
      {planning.length > 0 && <Notice>Reading new prices and reports to update the plans…</Notice>}
      {list.filter(b => b.halted).map(b => <Notice key={b.name}>{b.title} fell more than your limit and stopped buying. Resume it in <Link className="underline" to="/settings">Settings</Link>.</Notice>)}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Stat label={`All ${list.length} accounts together`} value={money(all.value, 'EUR', 0)}><Pnl value={all.pnl} currency="EUR" /> <Change value={all.pnl_pct} digits={2} /> since the start</Stat>
        <Stat label="Today" value={<Pnl value={all.today} currency="EUR" />}><Change value={all.today_pct} digits={2} /> since midnight</Stat>
        <Stat label="Profit on what they hold" value={<Pnl value={all.held_pnl} currency="EUR" />} note={`${all.holds} positions, not final until sold`} />
        <Stat label="Profit from sold trades" value={<Pnl value={all.closed_pnl} currency="EUR" />}>{all.trades ? <>{all.won} with a profit, {all.trades - all.won} with a loss. <Link className="underline" to="/trades">See them</Link></> : 'Nothing sold yet'}</Stat>
        <Stat label="In cash" value={money(all.cash, 'EUR', 0)} note={all.value ? `${Math.round(all.cash / all.value * 100)}% of the money` : ''} />
        <Stat label="Accounts with a profit" value={`${up} of ${list.length}`} note="Since the start" />
        <Stat label="Best account" value={<span className="text-base">{best.title}</span>}><Change value={best.pnl_pct} digits={2} /> since the start</Stat>
        <Stat label="Weakest account" value={<span className="text-base">{worst.title}</span>}><Change value={worst.pnl_pct} digits={2} /> since the start</Stat>
      </div>

      <Accounts books={books} errors={status.plan_errors} />

      <div className="grid lg:grid-cols-5 gap-5">
        <div className="lg:col-span-3"><Growth books={books} /></div>
        <Card title="What happened" className="lg:col-span-2">
          {!events.data ? <Loading error={events.error} /> : events.data.length ? <ul className="divide-y divide-ink/5 max-h-64 overflow-y-auto">{events.data.map(e => (
            <li key={e.id} className="py-2 text-[13px]"><span className="num text-xs text-ink-3">{moment(e.time)}</span><div className="text-ink-2">{e.text}{e.pnl !== null && <>, <Pnl value={e.pnl} currency={e.currency} /></>}</div></li>))}
          </ul> : <p className="text-[13px] text-ink-3">Nothing yet.</p>}
        </Card>
      </div>

      <p className="text-xs text-ink-3">AI Investor and Day Trader count in dollars. In the sums they are changed to euros at today's rate, so a move of the dollar also changes the total. Dividends are in the profit of an account, but in neither of the two last columns.</p>
      <Note note={note} possible={status.snowflake} />
    </Page>
  )
}
