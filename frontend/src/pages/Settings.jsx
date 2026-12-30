import { useEffect, useState } from 'react'
import { askWho, send, useApi } from '../api'
import ThemeSwitch from '../components/ThemeSwitch'
import { PasswordField, Username } from './Login'
import { Card, Loading, money, moment, Notice, Page, Toggle } from '../components/ui'

function Password() {
  const { data, reload } = useApi('/session', { live: false })
  const [form, setForm] = useState({ current: '', fresh: '' })
  const [message, setMessage] = useState(null)
  if (!data) return null
  const set = data.password_set
  const act = async (work, text) => {
    try { await work(); setForm({ current: '', fresh: '' }); setMessage({ text }); reload(); askWho() } catch (e) { setMessage({ text: e.message, bad: true }) }
  }
  const save = (e) => {
    e.preventDefault()
    act(() => send('PUT', '/session/password', { password: form.fresh, current: form.current }), set ? 'Changed. All other devices were signed out.' : 'Set. From now on the dashboard asks for it.')
  }
  return (
    <Card title="Password" subtitle={set ? 'The dashboard asks for your password. You stay signed in for 30 days.' : 'No password is set. Only this computer can open the dashboard.'}>
      <form onSubmit={save} className="grid sm:grid-cols-2 gap-3 max-w-xl">
        <Username />
        {set && <PasswordField label="Current password" value={form.current} onChange={v => setForm({ ...form, current: v })} />}
        <PasswordField label={`New password, at least ${data.min_length} characters`} value={form.fresh} onChange={v => setForm({ ...form, fresh: v })} fresh />
        <div className="sm:col-span-2 flex flex-wrap items-center gap-3">
          <button className="btn-main" disabled={form.fresh.length < data.min_length || (set && !form.current)}>{set ? 'Change password' : 'Set password'}</button>
          {set && !data.on_server && <button type="button" className="btn" disabled={!form.current} title="Type your current password first"
            onClick={() => act(() => send('POST', '/session/remove', { current: form.current }), 'Removed.')}>Remove password</button>}
          {message && <span role="status" className={`text-[13px] ${message.bad ? 'text-down' : 'text-ink-2'}`}>{message.text}</span>}
        </div>
      </form>
    </Card>
  )
}

export default function Settings() {
  const { data, error, reload } = useApi('/status')
  const [limit, setLimit] = useState('')
  const [problem, setProblem] = useState('')
  useEffect(() => { if (data) setLimit(data.settings.max_drawdown_pct) }, [data?.settings.max_drawdown_pct])
  if (!data) return <Page title="Settings"><Loading error={error} /></Page>
  const act = async (method, path, body) => {
    try { await send(method, path, body); setProblem(''); reload() } catch (e) { setProblem(e.message) }
  }
  const save = (body) => act('PUT', '/settings', body)
  const { settings, books } = data
  return (
    <Page title="Settings">
      {problem && <Notice error>{problem}</Notice>}
      <Card title="Engine">
        <div className="space-y-3 max-w-xl">
          <Toggle on={settings.running} onChange={v => save({ running: v })} label="Trade on paper" note="When off, prices still update, but nothing new is bought or sold. Only an open day trade is still closed the same day." />
          <Toggle on={settings.day_trader} onChange={v => save({ day_trader: v })} label="Run the Day Trader" note="Watches 20 US stocks during New York hours." />
          <Toggle on={settings.arena} onChange={v => save({ arena: v })} label="Run the AI arena" note="Ten of the 13 accounts, which compare AI methods side by side. They are never stopped after a loss, so that the comparison stays fair. The LLM Analyst asks Snowflake once a month." />
          <form className="flex flex-wrap items-end gap-3 pt-2" onSubmit={e => { e.preventDefault(); save({ max_drawdown_pct: Number(limit) }) }}>
            <label className="text-[13px] font-medium">Stop buying when an account is this far below its highest value, %
              <input className="field mt-1.5 !w-28 block num" type="number" min="5" max="100" step="any" required value={limit} onChange={e => setLimit(e.target.value)} /></label>
            <button className="btn" disabled={Number(limit) === settings.max_drawdown_pct}>Save</button>
          </form>
        </div>
      </Card>
      <Card title="Appearance"><ThemeSwitch words /></Card>
      <Password />
      <Card flush title="Accounts">
        <table className="table"><thead><tr><th>Account</th><th className="right">Started with</th><th className="right">Now</th><th>State</th></tr></thead>
          <tbody>{Object.values(books).map(b => (
            <tr key={b.name}><td className="font-medium">{b.title}<div className="text-xs font-normal text-ink-3">{b.about}</div></td><td className="right">{money(b.start_cash, b.currency)}</td><td className="right">{money(b.value, b.currency)}</td>
              <td>{b.halted ? <button className="btn" onClick={() => act('POST', `/books/${b.name}/resume`)}>Buying stopped. Resume</button> : 'Active'}</td></tr>))}</tbody></table>
      </Card>
      <Card title="Connections">
        <dl className="grid grid-cols-[auto_1fr] gap-x-8 gap-y-2 text-[13px]">
          <dt className="text-ink-2">Snowflake (LLM and text encoder)</dt><dd>{data.snowflake ? 'Configured' : 'Not configured. Set it in backend/.env'}</dd>
          <dt className="text-ink-2">Prices</dt><dd>Yahoo Finance, free. US almost live, Xetra about 15 minutes late, Milan about 20.</dd>
          <dt className="text-ink-2">Backup for US prices</dt><dd>{{ off: 'Not configured. Alpaca\'s free keys go into backend/.env', refused: 'Alpaca does not accept the keys in backend/.env', ready: 'Alpaca, free. Asked when Yahoo has no answer or shows a strange price.' }[data.backup_prices]}</dd>
          <dt className="text-ink-2">Last update</dt><dd>{moment(data.last_tick)}</dd>
          <dt className="text-ink-2">Broker</dt><dd>None. This program cannot place real orders.</dd>
        </dl>
      </Card>
    </Page>
  )
}
