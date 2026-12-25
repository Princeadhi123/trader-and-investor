import { useEffect, useState } from 'react'
import { send, useApi } from '../api'
import { Card, Change, day, Empty, Loading, number, Page, share } from '../components/ui'

const COLUMNS = {
  above_50d_pct: ['vs 50-day avg', 'pct'], above_100d_pct: ['vs 100-day avg', 'pct'], above_200d_pct: ['vs 200-day avg', 'pct'],
  in_trend: ['In trend', 'yes'], strength_pct: ['Strength', 'pct'], rank: ['Rank', 'int'], multiplier: ['LLM multiplier', 'x'],
  llm_score: ['LLM score, -5 to 5', 'num'], score_pct: ['AI score', 'num'], encoder: ['Encoder wants', 'x', 'Next to a full position of the Trend Rule: ×1 is the same size, ×1.5 the most, ×0 nothing'], ai_score: ['AI score', 'num'], trend_score: ['Trend score', 'num'], vol_pct: ['Volatility', 'num'],
}
const cell = (value, kind) => value === null || value === undefined ? '–'
  : kind === 'pct' ? <Change value={value} /> : kind === 'yes' ? (value ? 'Yes' : 'No') : kind === 'x' ? `×${value.toFixed(2)}` : number(value, kind === 'int' ? 0 : 1)

function Strategy({ s }) {
  const columns = s.signals.length ? Object.keys(COLUMNS).filter(c => c in s.signals[0]) : []
  const rows = [...s.signals].sort((a, b) => b.target - a.target || (b.strength_pct ?? 0) - (a.strength_pct ?? 0))
  return (
    <Card flush title={s.name} subtitle={s.summary}
      action={<div className="flex flex-wrap justify-end gap-2"><span className="pill" title="How often it decides what to hold">{s.decides}</span>{s.uses_ai && <span className="pill">AI</span>}{s.arena && <span className="pill">In the arena</span>}
        {(s.share > 0 || !s.arena) && <span className="pill">{s.share > 0 ? `${share(s.share)} of ${s.book === 'trader' ? 'AI Investor' : 'Trend Investor'}` : s.shadow ? 'Watching only' : 'Not used'}</span>}</div>}>
      {rows.length === 0 ? <Empty>{s.share > 0 || s.arena ? 'The first plan is being made.' : 'Give it a share above to see its signals.'}</Empty> : (
        <details open={s.share > 0}>
          <summary className="px-5 pb-2 text-xs text-ink-3 cursor-pointer hover:text-ink">What it sees, from the close of {day(s.day)}</summary>
          <table className="table">
            <thead><tr><th>Name</th>{columns.map(c => <th key={c} className="right" title={COLUMNS[c][2]}>{COLUMNS[c][0]}</th>)}<th className="right">Wants to hold</th></tr></thead>
            <tbody>{rows.map(r => (
              <tr key={r.symbol} className={r.target > 0.005 ? '' : 'text-ink-3'}>
                <td className="font-medium min-w-36">{r.name}</td>{columns.map(c => <td key={c} className="right">{cell(r[c], COLUMNS[c][1])}</td>)}
                <td className="right">{r.target > 0.005 ? share(r.target) : 'No'}</td>
              </tr>))}
            </tbody>
          </table>
        </details>
      )}
    </Card>
  )
}

const tenth = (v) => Math.round(v * 10) / 10

function Mix({ strategies, onSaved }) {
  const [shares, setShares] = useState({})
  const [message, setMessage] = useState(null)
  const saved = JSON.stringify(strategies.map(s => [s.key, s.share]))
  useEffect(() => setShares(Object.fromEntries(strategies.map(s => [s.key, tenth(s.share * 100)]))), [saved])
  const books = [['investor', 'Trend Investor'], ['trader', 'AI Investor']].map(([b, title]) => ({ name: b, title, list: strategies.filter(s => s.book === b) }))
  const sum = (b) => tenth(b.list.reduce((t, s) => t + (Number(shares[s.key]) || 0), 0))
  const wrong = books.some(b => sum(b) > 100 || sum(b) <= 0)
  const changed = strategies.some(s => Number(shares[s.key]) !== tenth(s.share * 100))
  const save = async () => {
    try {
      const { running } = await send('PUT', '/settings', { mix: Object.fromEntries(books.map(b => [b.name, Object.fromEntries(b.list.map(s => [s.key, (Number(shares[s.key]) || 0) / 100]))])) })
      setMessage({ text: running ? 'Saved. The new plan is on its way.' : 'Saved. The new plan is made as soon as trading is on again.' }); onSaved()
    } catch (error) { setMessage({ text: error.message, bad: true }) }
  }
  return (
    <Card title="How the money is split" subtitle="Percent of each account. What is left over stays in cash.">
      <div className="grid md:grid-cols-2 gap-6">{books.map(b => (
        <div key={b.name}>
          <div className="text-xs text-ink-3 mb-2">{b.title}</div>
          {b.list.map(s => (
            <label key={s.key} className="flex items-center justify-between gap-3 py-1.5 text-[13px]">{s.name}
              <span className="flex items-center gap-1.5"><input className="field !w-20 text-right num" type="number" min="0" max="100" step="any" value={shares[s.key] ?? ''}
                onChange={e => { setMessage(null); setShares({ ...shares, [s.key]: e.target.value }) }} />%</span>
            </label>))}
          <div className={`text-xs text-right mt-1 num ${sum(b) > 100 || sum(b) <= 0 ? 'text-down' : 'text-ink-3'}`}>{sum(b)}% used</div>
        </div>))}
      </div>
      <div className="flex items-center gap-3 mt-3"><button className="btn-main" disabled={!changed || wrong} onClick={save}>Save split</button>
        {wrong && <span className="text-[13px] text-down">Each account needs between 1% and 100%.</span>}
        {message && <span role="status" className={`text-[13px] ${message.bad ? 'text-down' : 'text-ink-2'}`}>{message.text}</span>}</div>
    </Card>
  )
}

export default function Strategies() {
  const { data, error, reload } = useApi('/strategies')
  if (!data) return <Page title="Strategies"><Loading error={error} /></Page>
  const list = [...data.strategies].sort((a, b) => b.share - a.share)
  const { overseer } = data
  return (
    <Page title="Strategies" error={error} subtitle="Rules decide what is held. A new plan is made after every closed trading day, and traded when the market opens.">
      <Mix strategies={data.strategies} onSaved={reload} />
      {overseer.votes && (
        <Card title="This week's LLM panel" subtitle={`Week of ${day(overseer.date)}. Three models on Snowflake vote on every Strongest Markets position. In ten years of tests their votes did not beat the plain rule, so they are shown, not traded.`}>
          <ul className="space-y-2 text-[13px]">{Object.entries(overseer.votes).map(([model, v]) => <li key={model}><span className="text-ink-3">{model}: </span>{v.view}</li>)}</ul>
        </Card>
      )}
      {list.map(s => <Strategy key={s.key} s={s} />)}
    </Page>
  )
}
