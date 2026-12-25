import { Fragment, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown } from 'lucide-react'
import { useApi } from '../api'
import { Lines } from '../components/charts'
import { Card, Change, day, Loading, money, moment, Notice, Page, Pnl, Tabs } from '../components/ui'
import { Positions } from './Dashboard'

// A method keeps its color in every chart of its market
const COLOR = {
  stock_ranker: 'var(--c1)', llm_analyst: 'var(--c4)', stock_momentum: 'var(--c2)', hold_sp500: 'var(--c3)',
  trend_encoder: 'var(--c1)', trend_rule: 'var(--c2)', hold_funds: 'var(--c3)',
  trend_encoder_commodities: 'var(--c1)', trend_rule_commodities: 'var(--c2)', hold_commodities: 'var(--c3)',
}
const Method = ({ row, roles }) => (
  <div className="flex items-start gap-2.5 min-w-44">
    <span className="w-2.5 h-2.5 rounded-sm mt-1 flex-shrink-0" style={{ background: COLOR[row.strategy] || 'rgb(var(--ink-3))' }} />
    <div><div className="font-medium">{row.name}</div><div className="text-xs text-ink-3">{roles[row.role] || row.role}{row.decides && row.role !== 'hold' && `, ${row.decides.toLowerCase()}`}</div></div>
  </div>
)

function Holdings({ account }) {
  const { data, error } = useApi(`/books/${account}`)
  if (!data) return <Positions error={error} />
  const planned = data.positions.length ? [] : data.plan?.rows.filter(r => r.target > 0.01) || []
  if (!planned.length) return <Positions book={data} />
  return (
    <div className="px-5 py-4">
      <div className="text-xs font-medium text-ink-2">Will be bought at the next opening</div>
      <ul className="mt-2 grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 gap-x-6 gap-y-1 text-[13px]">
        {planned.map(r => <li key={r.symbol} className="flex justify-between gap-2"><span className="truncate" title={r.name}>{r.name}</span><span className="num text-ink-3">{(r.target * 100).toFixed(1)}%</span></li>)}
      </ul>
    </div>
  )
}

function LiveMarket({ market, roles, start }) {
  const [open, setOpen] = useState('')
  const lines = useMemo(() => Object.fromEntries(market.rows.map(r => [r.name, r.line.map(p => [p.time, (p.value / start - 1) * 100])])), [market, start])
  const colors = Object.fromEntries(market.rows.map(r => [r.name, COLOR[r.strategy]]))
  const started = market.rows.some(r => r.positions > 0) && Object.values(lines).some(l => l.length > 1)
  const rows = [...market.rows].sort((a, b) => b.pnl_pct - a.pnl_pct)
  return (
    <Card flush title={market.title} subtitle={started ? 'Profit since the start, in percent' : 'The lines start when this market opens and the first orders are filled.'}>
      {started && <div className="px-5 pb-3"><Lines lines={lines} colors={colors} times format={v => `${v > 0 ? '+' : ''}${v.toFixed(1)}%`} height={220} /></div>}
      <table className="table">
        <thead><tr><th>Method</th><th className="right">Profit</th><th className="right">Value</th><th className="right">In cash</th><th className="right">Holds</th><th aria-label="Details" /></tr></thead>
        <tbody>{rows.map(r => (
          <Fragment key={r.account}>
            <tr>
              <td><Method row={r} roles={roles} />{r.error && <div className="text-xs text-down mt-1">Its plan could not be updated: {r.error}</div>}</td>
              <td className="right"><Change value={r.pnl_pct} digits={2} /><div className="text-xs"><Pnl value={r.pnl} currency="EUR" /></div></td>
              <td className="right">{money(r.value)}</td>
              <td className="right">{money(r.cash, 'EUR', 0)}</td>
              <td className="right">{r.positions || (r.planned ? <span className="text-ink-3">{r.planned} planned</span> : r.plan_day ? 'Nothing' : <span className="text-ink-3">First plan soon</span>)}</td>
              <td className="right"><button className="p-1.5 rounded-md text-ink-3 hover:text-ink hover:bg-ink/5" aria-expanded={open === r.account} aria-label={`Holdings of ${r.name}`}
                onClick={() => setOpen(open === r.account ? '' : r.account)}><ChevronDown size={16} className={open === r.account ? 'rotate-180' : ''} /></button></td>
            </tr>
            {open === r.account && <tr><td colSpan={6} className="!p-0 bg-ink/[0.03]"><p className="px-5 pt-3 text-xs text-ink-3 max-w-3xl">{r.summary}</p><div className="overflow-x-auto"><Holdings account={r.account} /></div></td></tr>}
          </Fragment>))}
        </tbody>
      </table>
    </Card>
  )
}

function TestedMarket({ market, roles }) {
  const t = market.tested
  const [log, setLog] = useState(true)
  if (!t) return <Card title={market.title}><p className="text-[13px] text-ink-3">Run python -m research.arena in the backend folder to test this market.</p></Card>
  const names = Object.fromEntries(t.rows.map(r => [r.strategy, r.name]))
  const lines = Object.fromEntries(Object.entries(t.lines).map(([k, l]) => [names[k], l]))
  const colors = Object.fromEntries(Object.keys(t.lines).map(k => [names[k], COLOR[k]]))
  return (
    <Card flush title={market.title} subtitle={t.about} action={<Tabs label="Scale" value={log ? 'log' : 'linear'} options={[['log', 'Log scale'], ['linear', 'Normal scale']]} onChange={v => setLog(v === 'log')} />}>
      <div className="mx-5 mb-4 rounded-lg border border-line bg-ink/[0.03] px-4 py-3">
        <div className="text-[13px] font-semibold">Is the AI needed here? {t.needed}</div>
        <div className="text-[13px] text-ink-2 mt-1 space-y-1 max-w-3xl">{t.verdict.map(v => <p key={v}>{v}</p>)}</div>
      </div>
      <div className="px-5 pb-3"><Lines lines={lines} colors={colors} log={log} format={v => money(v, 'EUR', 0)} height={250} /></div>
      <table className="table tight">
        <thead>
          <tr><th className="!border-b-0" />{t.periods.map(p => <th key={p} colSpan={3} className="!text-center !border-b-0 border-l border-ink/5">{p}</th>)}</tr>
          <tr><th>Method</th>{t.periods.map(p => <Fragment key={p}><th className="right border-l border-ink/5">Growth a year</th><th className="right">Sharpe</th><th className="right">Largest drop</th></Fragment>)}</tr>
        </thead>
        <tbody>{t.rows.map(r => (
          <tr key={r.strategy}><td><Method row={r} roles={roles} /></td>
            {r.cells.map((c, i) => c
              ? <Fragment key={i}><td className="right border-l border-ink/5"><Change value={c.growth} /></td><td className="right">{c.sharpe.toFixed(2)}</td><td className="right">{Math.round(c.drop)}%</td></Fragment>
              : <td key={i} colSpan={3} className="!text-center text-xs text-ink-3 border-l border-ink/5">{r.why || 'Not possible'}</td>)}
          </tr>))}
        </tbody>
      </table>
    </Card>
  )
}

export default function Arena() {
  const { data, error } = useApi('/arena')
  const [view, setView] = useState('live')
  if (!data) return <Page title="AI arena"><Loading error={error} /></Page>
  const since = data.markets.flatMap(m => m.rows.map(r => r.opened_at)).sort()[0]
  return (
    <Page title="AI arena" error={error} subtitle="The three leading kinds of trading AI, each next to the same trade without AI, in three markets. Every method has €10,000 of paper money of its own, the same costs and the same clock."
      actions={<Tabs label="View" value={view} options={[['live', 'Live on paper'], ['tested', 'Tested on the past']]} onChange={setView} />}>
      {!data.enabled && <Notice>The arena is paused. Turn it on again in <Link className="underline" to="/settings">Settings</Link>.</Notice>}
      {data.models_old && <Notice>The AI Stock Ranker or the Trend Encoder has not been trained for this year. Run python -m research.yearly in the backend folder.</Notice>}
      {data.markets.map(m => view === 'live' ? <LiveMarket key={m.key} market={m} roles={data.roles} start={data.start_cash} /> : <TestedMarket key={m.key} market={m} roles={data.roles} />)}
      <p className="text-xs text-ink-3">{view === 'live'
        ? `Running since ${moment(since)}. None of this counts towards your total. A few weeks of results are mostly luck; judge the methods over months.`
        : `Calculated ${data.tested_on ? `on ${day(data.tested_on)}` : ''} with the same code, costs and order sizes as the live accounts, in euros. A Sharpe ratio is growth for each unit of ups and downs: above 1 is good. t says how sure a difference is: between -2 and 2 it can be chance. The past is no promise.`}</p>
    </Page>
  )
}
