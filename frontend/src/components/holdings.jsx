import { useApi } from '../api'
import { Change, Empty, Loading, money, number, Pnl, share, when } from './ui'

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

/** What an account holds, or will buy at the next opening if it is still empty */
export function Holdings({ account }) {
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
