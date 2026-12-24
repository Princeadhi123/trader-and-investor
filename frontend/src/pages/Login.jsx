import { useState } from 'react'
import { Eye, EyeOff, TrendingUp } from 'lucide-react'
import { send } from '../api'
import ThemeSwitch from '../components/ThemeSwitch'
import { Notice, useTitle } from '../components/ui'

export function PasswordField({ label, value, onChange, fresh = false, autoFocus = false }) {
  const [shown, setShown] = useState(false)
  return (
    <label className="block text-xs text-ink-3">{label}
      <span className="relative block mt-1.5">
        <input className="field !py-2.5 !pr-11" type={shown ? 'text' : 'password'} value={value} onChange={e => onChange(e.target.value)}
          autoComplete={fresh ? 'new-password' : 'current-password'} maxLength={200} required autoFocus={autoFocus} />
        <button type="button" className="absolute right-1 top-1/2 -translate-y-1/2 p-2 text-ink-3 hover:text-ink" onClick={() => setShown(!shown)}
          aria-label={shown ? 'Hide password' : 'Show password'}>{shown ? <EyeOff size={15} /> : <Eye size={15} />}</button>
      </span>
    </label>
  )
}

function Frame({ title, children }) {
  useTitle(title)
  return (
    <div className="min-h-dvh flex flex-col relative overflow-hidden">
      <svg aria-hidden viewBox="0 0 1200 300" preserveAspectRatio="none" className="absolute inset-x-0 bottom-0 w-full h-[38vh] pointer-events-none">
        <path d="M0 262 L90 244 L170 256 L260 214 L340 228 L430 176 L520 196 L610 138 L700 160 L800 108 L890 128 L990 70 L1090 88 L1200 34 V300 H0 Z" fill="rgb(var(--accent) / 0.07)" />
        <path d="M0 262 L90 244 L170 256 L260 214 L340 228 L430 176 L520 196 L610 138 L700 160 L800 108 L890 128 L990 70 L1090 88 L1200 34" fill="none" stroke="rgb(var(--accent) / 0.35)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="relative flex justify-end p-4"><ThemeSwitch /></div>
      <main className="relative flex-1 grid place-items-center px-4 pb-24">
        <div className="w-full max-w-sm">
          <div className="flex flex-col items-center text-center mb-6">
            <span className="w-12 h-12 rounded-2xl bg-fill grid place-items-center mb-4"><TrendingUp size={24} color="white" /></span>
            <div className="text-[13px] text-ink-2">Trader &amp; Investor</div>
            <h1 className="text-xl font-semibold tracking-tight mt-0.5">{title}</h1>
          </div>
          <div className="card p-6 shadow-xl shadow-black/5">{children}</div>
        </div>
      </main>
    </div>
  )
}

function useSubmit(work, onDone) {
  const [state, setState] = useState({ busy: false, error: '' })
  return [state, async (e) => {
    e?.preventDefault()
    setState({ busy: true, error: '' })
    try { await work(); onDone() } catch (error) { setState({ busy: false, error: error.message }) }
  }]
}

/** For password managers, which look for a user name next to the password */
export const Username = () => <input type="text" name="username" autoComplete="username" value="Trader and Investor" readOnly hidden />

/** `atHome`: only on your own computer it says how to get back in. On a server, strangers see this page too. */
export function Login({ onDone, atHome }) {
  const [password, setPassword] = useState('')
  const [{ busy, error }, submit] = useSubmit(() => send('POST', '/session', { password }), onDone)
  return (
    <Frame title="Sign in">
      <form onSubmit={submit} className="space-y-4">
        <Username />
        <PasswordField label="Password" value={password} onChange={setPassword} autoFocus />
        {error && <Notice error>{error}</Notice>}
        <button className="btn-main w-full !py-2.5" disabled={busy || !password}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
      {atHome && <details className="mt-4 text-xs text-ink-3">
        <summary className="cursor-pointer hover:text-ink">Forgot the password?</summary>
        <p className="mt-2 leading-relaxed">Run <code className="text-ink-2">python main.py --forget-password</code> in the backend folder on this computer. Your accounts and trades stay as they are.</p>
      </details>}
    </Frame>
  )
}

/** The first visit: a password is offered, not forced. */
export function Welcome({ onDone }) {
  const [password, setPassword] = useState('')
  const [{ busy, error }, submit] = useSubmit(() => send('PUT', '/session/password', { password }), onDone)
  const [later, skip] = useSubmit(() => send('POST', '/session/skip'), onDone)
  return (
    <Frame title="Choose a password">
      <p className="text-[13px] text-ink-2 leading-relaxed mb-4">It keeps others who use this computer out of the dashboard. It is stored here only, and not in readable form.</p>
      <form onSubmit={submit} className="space-y-4">
        <Username />
        <PasswordField label="New password, at least 8 characters" value={password} onChange={setPassword} fresh autoFocus />
        {(error || later.error) && <Notice error>{error || later.error}</Notice>}
        <button className="btn-main w-full !py-2.5" disabled={busy || password.length < 8}>{busy ? 'Saving…' : 'Set password'}</button>
        <button type="button" className="btn w-full" disabled={later.busy} onClick={skip}>Not now</button>
      </form>
      <p className="mt-4 text-xs text-ink-3">You can add, change or remove it in Settings at any time.</p>
    </Frame>
  )
}
