import { useState } from 'react'
import { useApi } from '../api'
import { Card, Change, Empty, Loading, moment, money, number, Page, Pnl, Tabs } from '../components/ui'

const ACCOUNTS = [['main', 'All'], ['investor', 'Trend Investor'], ['trader', 'AI Investor'], ['daytrade', 'Day Trader'], ['arena', 'AI arena']]

export default function Trades() {
  const [view, setView] = useState('orders')
  const [book, setBook] = useState('main')
  const { data, error } = useApi(`/trades?account=${book}`)
  const rows = data?.[view]
  return (
    <Page title="Trades" error={data && error} subtitle="Every paper order, with the commission a real broker would charge."
      actions={<><Tabs label="Kind" value={view} options={[['orders', 'All orders'], ['closed', 'Closed trades']]} onChange={setView} />
        <Tabs label="Account" value={book} options={ACCOUNTS} onChange={setBook} /></>}>
      {!data ? <Loading error={error} /> : <Card flush>
        {rows.length === 0 ? <Empty>{view === 'orders' ? 'No orders yet.' : 'Nothing has been sold yet.'}</Empty> : view === 'orders' ? (
          <table className="table">
            <thead><tr><th>Time</th><th>Account</th><th>Order</th><th className="right">Quantity</th><th className="right">Price</th><th className="right">Value</th><th className="right" title="For a dividend: the tax the US keeps">Fee or tax</th><th>Why</th></tr></thead>
            <tbody>{rows.map(r => (
              <tr key={r.id}><td className="num whitespace-nowrap text-ink-2">{moment(r.time)}</td><td className="whitespace-nowrap">{r.account}</td>
                <td className="min-w-36"><span className="font-medium">{{ buy: 'Bought', sell: 'Sold', dividend: 'Dividend from' }[r.side]} {r.name}</span></td>
                <td className="right">{number(r.quantity, 4)}</td><td className="right">{money(r.price, r.currency)}</td><td className="right">{money(r.price * r.quantity, r.currency)}</td>
                <td className="right">{money(r.fee, r.currency)}</td><td className="text-ink-2 min-w-40">{r.reason}</td></tr>))}
            </tbody>
          </table>
        ) : (
          <table className="table">
            <thead><tr><th>Closed</th><th>Account</th><th>Name</th><th className="right">Bought at</th><th className="right">Sold at</th><th className="right">Profit after fees</th><th>Why sold</th></tr></thead>
            <tbody>{rows.map(r => (
              <tr key={r.id}><td className="num whitespace-nowrap text-ink-2">{moment(r.closed_at)}</td><td className="whitespace-nowrap">{r.account}</td><td className="font-medium">{r.name}</td>
                <td className="right">{money(r.entry_price, r.currency)}</td><td className="right">{money(r.exit_price, r.currency)}</td>
                <td className="right"><Pnl value={r.pnl} currency={r.currency} /> <Change value={r.pnl_pct} /></td><td className="text-ink-2 min-w-40">{r.reason}</td></tr>))}
            </tbody>
          </table>
        )}
        {rows.length === data.limit && <p className="px-5 py-3 text-xs text-ink-3">These are the newest {data.limit}. Older ones are kept in the database.</p>}
      </Card>}
    </Page>
  )
}
