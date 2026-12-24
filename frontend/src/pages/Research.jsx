import { useApi } from '../api'
import { Card, day, Loading, Page } from '../components/ui'

/** Columns of numbers go to the right, columns with words read like text. */
function Table({ columns, rows }) {
  const align = columns.map((_, i) => i === 0 ? '' : rows.some(r => /[a-z]{4}/i.test(r[i])) ? '' : 'right')
  return (
    <div className="overflow-x-auto -mx-5 mt-3"><table className="table tight">
      <thead><tr>{columns.map((c, i) => <th key={c} className={align[i]}>{c}</th>)}</tr></thead>
      <tbody>{rows.map(r => <tr key={r[0]}>{r.map((v, i) => <td key={i} className={i ? align[i] || 'text-ink-2' : 'font-medium'}>{v}</td>)}</tr>)}</tbody>
    </table></div>
  )
}

export default function Research() {
  const { data, error } = useApi('/research', { live: false })
  if (!data) return <Page title="Research notes"><Loading error={error} /></Page>
  if (!data.results) return <Page title="Research notes" subtitle="Run python -m research.evaluate in the backend folder to create them." />
  const { made_on, sections } = data.results
  return (
    <Page title="Research notes" subtitle={`What was tested, what worked and what did not. Calculated on ${day(made_on)}, after costs, in euros.`}>
      {sections.map(s => (
        <Card key={s.title} title={s.title} flush={false}>
          <div className="space-y-2 text-[13px] text-ink-2 max-w-3xl leading-relaxed">{s.text.map(t => <p key={t}>{t}</p>)}</div>
          {s.table && <Table {...s.table} />}
          {s.links && <ul className="mt-3 space-y-1 text-[13px]">{s.links.map(([text, url]) => <li key={url}><a className="text-ink-2 hover:text-ink underline underline-offset-2" href={url} target="_blank" rel="noreferrer noopener">{text}</a></li>)}</ul>}
        </Card>
      ))}
    </Page>
  )
}
