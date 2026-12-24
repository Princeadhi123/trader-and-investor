import { useEffect, useMemo, useState } from 'react'
import { send, useApi } from '../api'
import { Lines } from '../components/charts'
import { Card, Change, day, Loading, money, Notice, number, Page, Pnl, share, Stat, Tabs } from '../components/ui'

const today = () => new Date().toLocaleDateString('sv-SE')              // 2026-12-31, in local time
const PERIODS = [['2007-06-01', 'Since 2007'], ['2016-01-01', 'Since 2016'], ['2020-01-01', 'Since 2020'], ['2024-01-01', 'Since 2024'], ['custom', 'Own dates']]

function Result({ r }) {
  const [log, setLog] = useState(r.performance['Hold XNAS + SMH'].growth > 5)
  const names = Object.keys(r.performance), s = r.performance.Strategy, hold = r.performance['Hold XNAS + SMH']
  const years = Object.keys(r.years.Strategy)
  return (
    <>
      {r.halted_on && <Notice>Buying stopped on {day(r.halted_on)}, when the loss limit was reached.</Notice>}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Stat label="Growth a year" value={<Change value={s.cagr_pct} />}>Holding XNAS and SMH: <Change value={hold.cagr_pct} /></Stat>
        <Stat label="Largest drop" value={<Change value={s.max_drawdown_pct} />}>Holding XNAS and SMH: <Change value={hold.max_drawdown_pct} /></Stat>
        <Stat label="Sharpe ratio" value={s.sharpe.toFixed(2)}>Holding XNAS and SMH: {hold.sharpe.toFixed(2)}</Stat>
        <Stat label={`${money(r.initial, 'EUR', 0)} became`} value={money(r.initial * s.growth, 'EUR', 0)} note={`${money(r.costs, 'EUR', 0)} of costs paid on the way`} />
      </div>
      <Card title="Value over time" subtitle={`${day(r.start)} to ${day(r.end)}, in euros, after costs`} action={<Tabs label="Scale" value={log ? 'log' : 'linear'} options={[['linear', 'Normal scale'], ['log', 'Log scale']]} onChange={v => setLog(v === 'log')} />}>
        <Lines lines={r.lines} log={log} format={v => money(v, 'EUR', 0)} height={320} />
      </Card>
      <Card title="Drop from the highest value so far"><Lines lines={r.drawdown} zero format={v => `${Math.round(v)}%`} height={200} /></Card>
      <div className="grid xl:grid-cols-2 gap-5">
        <Card flush title="Year by year">
          <table className="table"><thead><tr><th>Year</th>{names.map(n => <th key={n} className="right">{n}</th>)}</tr></thead>
            <tbody>{years.map(y => <tr key={y}><td>{y}</td>{names.map(n => <td key={n} className="right"><Change value={r.years[n][y]} /></td>)}</tr>)}</tbody></table>
        </Card>
        <div className="space-y-5">
          <Card flush title="In numbers">
            <table className="table"><thead><tr><th></th>{names.map(n => <th key={n} className="right">{n}</th>)}</tr></thead>
              <tbody>
                <tr><td>Growth a year</td>{names.map(n => <td key={n} className="right"><Change value={r.performance[n].cagr_pct} /></td>)}</tr>
                <tr><td>Ups and downs (volatility)</td>{names.map(n => <td key={n} className="right">{r.performance[n].vol_pct.toFixed(1)}%</td>)}</tr>
                <tr><td>Largest drop</td>{names.map(n => <td key={n} className="right"><Change value={r.performance[n].max_drawdown_pct} /></td>)}</tr>
                <tr><td>Sharpe ratio</td>{names.map(n => <td key={n} className="right">{r.performance[n].sharpe.toFixed(2)}</td>)}</tr>
              </tbody></table>
          </Card>
          <Card title="Trading">
            <dl className="grid grid-cols-2 gap-y-2 text-[13px]">
              <dt className="text-ink-2">Positions closed</dt><dd className="num text-right">{r.trades_closed}</dd>
              <dt className="text-ink-2">Closed with a profit</dt><dd className="num text-right">{r.win_rate_pct === null ? '–' : `${Math.round(r.win_rate_pct)}%`}</dd>
              <dt className="text-ink-2">Money invested on average</dt><dd className="num text-right">{Math.round(r.exposure_pct)}%</dd>
              <dt className="text-ink-2">Account traded over per year</dt><dd className="num text-right">{number(r.turnover, 1)} times</dd>
              <dt className="text-ink-2">Held at the end</dt><dd className="text-right">{Object.entries(r.holdings).map(([n, w]) => `${n} ${share(w)}`).join(', ') || 'Cash'}</dd>
            </dl>
          </Card>
        </div>
      </div>
      {r.trades.length > 0 && (
        <Card flush title="Latest closed positions">
          <div className="max-h-96 overflow-y-auto"><table className="table"><thead><tr><th>Name</th><th>Bought</th><th>Sold</th><th className="right">Bought at</th><th className="right">Sold at</th><th className="right">Profit</th></tr></thead>
            <tbody>{r.trades.map((t, i) => <tr key={i}><td className="font-medium">{t.name}</td><td className="whitespace-nowrap">{day(t.opened_at)}</td><td className="whitespace-nowrap">{day(t.closed_at)}</td>
              <td className="right">{money(t.entry_price)}</td><td className="right">{money(t.exit_price)}</td><td className="right"><Pnl value={t.pnl} currency="EUR" /></td></tr>)}</tbody></table></div>
        </Card>
      )}
      {r.warnings.length > 0 && <Notice>{r.warnings.map(w => <p key={w}>{w}</p>)}</Notice>}
    </>
  )
}

const MARKET = { funds: 'World funds', commodities: 'Commodities', stocks: 'US stocks' }
const COMPARE_FROM = [['2009-06-01', 'Since 2009'], ['2018-07-02', 'Since mid 2018'], ['2022-01-03', 'Since 2022'], ['2026-01-02', 'Since January 2026']]

/** Every strategy alone over the same period, best first. */
function CompareAll({ start, setStart, state, setState }) {
  const run = async () => {
    setState(s => ({ ...s, busy: true, error: '' }))
    try { setState({ busy: false, error: '', result: await send('POST', '/backtest/compare', { start }) }) }
    catch (error) { setState(s => ({ ...s, busy: false, error: error.message })) }
  }
  const r = state.result
  return (
    <>
      <Card title="All strategies next to each other" subtitle="Each one alone with €10,000, the same period and the same costs. Sorted by Sharpe ratio: growth for each unit of ups and downs.">
        <div className="flex flex-wrap items-center gap-3">
          <Tabs label="Period" value={start} options={COMPARE_FROM} onChange={setStart} />
          <button className="btn-main" disabled={state.busy} onClick={run}>{state.busy ? 'Running all of them…' : 'Compare all'}</button>
          {state.busy && <span className="text-xs text-ink-3">The first time can take a minute, because every model has to run.</span>}
        </div>
      </Card>
      {state.error && <Notice error>{state.error}</Notice>}
      {r && (
        <Card flush title={`${day(r.start)} to ${day(r.end)}`}>
          <table className="table">
            <thead><tr><th>Strategy</th><th>Market</th><th className="right">Growth a year</th><th className="right">Sharpe</th><th className="right">Largest drop</th><th className="right" title="How many times a year the whole account is bought and sold">Turnover</th><th className="right">€10,000 became</th></tr></thead>
            <tbody>{r.rows.map(x => (
              <tr key={x.key} className={x.benchmark ? 'text-ink-2' : ''}>
                <td className="min-w-48"><span className="font-medium">{x.name}</span> {x.uses_ai && <span className="pill ml-1">AI</span>}</td><td className="whitespace-nowrap">{MARKET[x.market]}</td>
                <td className="right"><Change value={x.cagr_pct} /></td><td className="right">{x.sharpe.toFixed(2)}</td><td className="right">{Math.round(x.max_drawdown_pct)}%</td>
                <td className="right">{number(x.turnover, 1)}×</td><td className="right">{money(10000 * x.growth, 'EUR', 0)}</td>
              </tr>))}
            </tbody>
          </table>
          {r.missing.length > 0 && <p className="px-5 py-3 text-xs text-ink-3">Left out, because there is no fair test that far back: {r.missing.map(m => `${m.name} (from ${day(m.from)})`).join(', ')}.</p>}
        </Card>
      )}
    </>
  )
}

export default function Backtest() {
  const { data, error } = useApi('/strategies', { live: false })
  const [view, setView] = useState('mix')
  const [from, setFrom] = useState('2018-07-02')                          // kept here, so that a look at the other view loses nothing
  const [compared, setCompared] = useState({ busy: false, error: '', result: null })
  const [shares, setShares] = useState(null)
  const [period, setPeriod] = useState('2016-01-01')
  const [form, setForm] = useState({ start: '2016-01-01', end: today(), initial: 10000, cost_scale: 1, max_drawdown_pct: 100 })
  const [state, setState] = useState({ busy: false, error: '', result: null })
  useEffect(() => { if (data && !shares) setShares(Object.fromEntries(data.strategies.map(s => [s.key, s.book === 'investor' ? Math.round(s.share * 1000) / 10 : 0]))) }, [data, shares])
  const sum = useMemo(() => Math.round(10 * Object.values(shares || {}).reduce((t, v) => t + (Number(v) || 0), 0)) / 10, [shares])
  if (!shares) return <Page title="Backtesting lab"><Loading error={error} /></Page>
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value })
  const run = async (e) => {
    e.preventDefault()
    setState(s => ({ ...s, busy: true, error: '' }))
    try {
      const mix = Object.fromEntries(Object.entries(shares).map(([k, v]) => [k, (Number(v) || 0) / 100]))
      const result = await send('POST', '/backtest', { mix, start: period === 'custom' ? form.start : period, end: period === 'custom' ? form.end : null,
        initial: Number(form.initial), cost_scale: Number(form.cost_scale), max_drawdown_pct: Number(form.max_drawdown_pct) })
      setState({ busy: false, error: '', result })
    } catch (error) { setState(s => ({ ...s, busy: false, error: error.message })) }
  }
  return (
    <Page title="Backtesting lab" subtitle="Replay any mix over the past with the same rules and costs the live engine uses. The past is no promise."
      actions={<Tabs label="View" value={view} options={[['mix', 'One mix'], ['all', 'Compare all']]} onChange={setView} />}>
      {view === 'all' ? <CompareAll start={from} setStart={setFrom} state={compared} setState={setCompared} /> : <>
      <Card>
        <form onSubmit={run} className="space-y-5">
          <div className="grid lg:grid-cols-3 gap-x-10 gap-y-5">{Object.entries(MARKET).map(([market, title]) => (
            <fieldset key={market}>
              <legend className="text-xs text-ink-3 mb-1">{title}</legend>
              {data.strategies.filter(s => s.market === market).map(s => (
                <label key={s.key} className="flex items-center justify-between gap-3 py-1 text-[13px]">{s.name}
                  <span className="flex items-center gap-1.5 text-ink-3"><input className="field !w-20 text-right num" type="number" min="0" max="100" step="any" value={shares[s.key]} onChange={e => setShares({ ...shares, [s.key]: e.target.value })} />%</span></label>))}
            </fieldset>))}
          </div>
          <div className="flex flex-wrap items-end gap-4">
            <Tabs label="Period" value={period} options={PERIODS} onChange={setPeriod} />
            {period === 'custom' && <>
              <label className="text-xs text-ink-3">From<input className="field mt-1" type="date" required min="2007-06-01" max={form.end} value={form.start} onChange={set('start')} /></label>
              <label className="text-xs text-ink-3">To<input className="field mt-1" type="date" required min={form.start} max={today()} value={form.end} onChange={set('end')} /></label></>}
            <label className="text-xs text-ink-3 w-32">Start with, euros<input className="field mt-1 num" type="number" required min="1000" max="10000000" step="any" value={form.initial} onChange={set('initial')} /></label>
            <label className="text-xs text-ink-3 w-36">Costs<select className="field mt-1" value={form.cost_scale} onChange={set('cost_scale')}><option value="0">None</option><option value="1">Realistic</option><option value="2">Double</option></select></label>
            <label className="text-xs text-ink-3 w-40">Stop buying after a drop of<select className="field mt-1" value={form.max_drawdown_pct} onChange={set('max_drawdown_pct')}><option value="100">Never</option><option value="20">20%</option><option value="35">35%</option><option value="50">50%</option></select></label>
            <button className="btn-main" disabled={state.busy || sum <= 0 || sum > 100}>{state.busy ? 'Running…' : 'Run backtest'}</button>
          </div>
          {(sum <= 0 || sum > 100) && <p className="text-[13px] text-down">The shares must add up to between 1% and 100%, now {sum}%.</p>}
          {state.busy && data.strategies.some(s => s.market === 'stocks' && Number(shares[s.key]) > 0) && <p className="text-xs text-ink-3">The first test with US stocks loads 600 price histories and takes up to a minute.</p>}
        </form>
      </Card>
      {state.error && <Notice error>{state.error}</Notice>}
      {state.result && <Result key={`${state.result.start}${state.result.end}${JSON.stringify(state.result.mix)}`} r={state.result} />}
      </>}
    </Page>
  )
}
