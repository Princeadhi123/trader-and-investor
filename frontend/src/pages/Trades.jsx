import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useApi } from '../api'
import { Card, Empty, Loading, moment, money, number, Page, Pnl, Result, Tabs, whySold } from '../components/ui'

// The arena's accounts are named after their method, so they say where they belong
const Account = ({ row }) => <>{row.account}{row.book.startsWith('arena_') && <div className="text-xs font-normal text-ink-3">AI arena</div>}</>

function Results({ rows }) {
  return (
    <Card flush title="Profit or loss of the finished trades" subtitle="After all fees. Dividends are not included.">
      <table className="table">
        <thead><tr><th>Account</th><th className="right">Together</th><th className="right">Finished</th><th className="right">With a profit</th><th className="right">With a loss</th><th className="right">Average profit</th><th className="right">Average loss</th></tr></thead>
        <tbody>{rows.map(r => (
          <tr key={r.book}><td className="font-medium whitespace-nowrap"><Account row={r} /></td><td className="right font-semibold"><Pnl value={r.pnl} currency={r.currency} /></td><td className="right">{r.trades}</td><td className="right">{r.won}</td><td className="right">{r.trades - r.won}</td>
            <td className="right"><Pnl value={r.average_won} currency={r.currency} /></td><td className="right"><Pnl value={r.average_lost} currency={r.currency} /></td></tr>))}
        </tbody>
      </table>
    </Card>
  )
}

function Closed({ rows }) {
  return (
    <table className="table">
      <thead><tr><th>Name</th><th className="right">Result after fees</th><th>Sold</th><th>Account</th><th className="right">Paid</th><th className="right">Bought at</th><th className="right">Sold at</th><th>Why sold</th></tr></thead>
      <tbody>{rows.map(r => (
        <tr key={r.id}><td className="font-medium">{r.name}</td><td className="right"><Result trade={r} currency={r.currency} /></td>
          <td className="num whitespace-nowrap text-ink-2">{moment(r.closed_at)}</td><td className="whitespace-nowrap"><Account row={r} /></td><td className="right">{money(r.entry_price * r.quantity, r.currency)}</td>
          <td className="right">{money(r.entry_price, r.currency)}</td><td className="right">{money(r.exit_price, r.currency)}</td><td className="text-ink-2 min-w-40">{whySold(r.reason)}</td></tr>))}
      </tbody>
    </table>
  )
}

function Orders({ rows }) {
  return (
    <table className="table">
      <thead><tr><th>Order</th><th className="right" title="Only a sale has a result">Result after fees</th><th>Time</th><th>Account</th><th className="right">Quantity</th><th className="right">Price</th><th className="right">Value</th><th className="right" title="For a dividend: the tax the US keeps">Fee or tax</th><th>Why</th></tr></thead>
      <tbody>{rows.map(r => (
        <tr key={r.id}><td className="min-w-36"><span className="font-medium">{{ buy: 'Bought', sell: 'Sold', dividend: 'Dividend from' }[r.side]} {r.name}</span></td>
          <td className="right">{r.pnl !== null && <Result trade={r} currency={r.currency} />}</td>
          <td className="num whitespace-nowrap text-ink-2">{moment(r.time)}</td><td className="whitespace-nowrap"><Account row={r} /></td>
          <td className="right">{number(r.quantity, 4)}</td><td className="right">{money(r.price, r.currency)}</td><td className="right">{money(r.price * r.quantity, r.currency)}</td>
          <td className="right">{money(r.fee, r.currency)}</td><td className="text-ink-2 min-w-40">{r.side === 'sell' ? whySold(r.reason) : r.reason}</td></tr>))}
      </tbody>
    </table>
  )
}

export default function Trades() {
  const [view, setView] = useState('closed')
  const [query, setQuery] = useSearchParams(), book = query.get('account') || 'all'
  const { data: status } = useApi('/status')
  const { data, error } = useApi(`/trades?account=${book}`)
  const rows = data?.[view]
  return (
    <Page title="Trades" error={data && error} subtitle={<>A trade is finished when it has been sold. What an account still holds, and its profit so far, is on the <Link className="underline" to="/">Dashboard</Link>.</>}
      actions={<><Tabs label="Kind" value={view} options={[['closed', 'Finished trades'], ['orders', 'All orders']]} onChange={setView} />
        <select aria-label="Account" className="field !w-auto" value={book} onChange={e => setQuery(e.target.value === 'all' ? {} : { account: e.target.value }, { replace: true })}>
          <option value="all">All accounts</option>{Object.values(status?.books || {}).map(b => <option key={b.name} value={b.name}>{b.title}</option>)}<option value="arena">Only the AI arena</option></select></>}>
      {!data ? <Loading error={error} /> : <>
        {view === 'closed' && data.results.length > 0 && <Results rows={data.results} />}
        <Card flush>
          {rows.length === 0 ? <Empty>{view === 'orders' ? 'No orders yet.' : 'Nothing has been sold yet, so no profit or loss is final.'}</Empty>
            : view === 'orders' ? <Orders rows={rows} /> : <Closed rows={rows} />}
          {rows.length === data.limit && <p className="px-5 py-3 text-xs text-ink-3">These are the newest {data.limit}. Older ones are kept in the database.</p>}
        </Card>
      </>}
    </Page>
  )
}
