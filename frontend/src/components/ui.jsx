import { useEffect } from 'react'
import { AlertTriangle } from 'lucide-react'

const none = (v) => v === null || v === undefined || Number.isNaN(v)
export const money = (v, currency = 'EUR', digits = 2) =>
  none(v) ? '–' : v.toLocaleString('en-US', { style: 'currency', currency, minimumFractionDigits: digits, maximumFractionDigits: digits })
export const number = (v, digits = 2) => none(v) ? '–' : v.toLocaleString('en-US', { maximumFractionDigits: digits })
export const percent = (v, digits = 1) => {
  if (none(v)) return '–'
  const text = Math.abs(v).toFixed(digits)
  return Number(text) === 0 ? `${text}%` : `${v > 0 ? '+' : '-'}${text}%`
}
export const share = (v) => none(v) ? '–' : `${Math.round(v * 100)}%`
export const day = (v) => v ? new Date(v.length === 10 ? `${v}T12:00:00` : v).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '–'
export const clock = (v) => v ? new Date(v.replace(' ', 'T')).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '–'
export const moment = (v) => v ? new Date(v.replace(' ', 'T')).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '–'

/** Only the time if it was today */
export const isToday = (v) => Boolean(v) && new Date(v.replace(' ', 'T')).toDateString() === new Date().toDateString()
export const when = (v) => isToday(v) ? clock(v) : moment(v)

// The color and the sign follow the number that is shown: 0.0% is neither a gain nor a loss
const rounded = (v, digits) => none(v) ? v : Number(v.toFixed(digits)) || 0
const tone = (v) => !v ? 'text-ink-2' : v > 0 ? 'text-up' : 'text-down'
export const Change = ({ value, digits = 1, className = '' }) => <span className={`num whitespace-nowrap ${tone(rounded(value, digits))} ${className}`}>{percent(value, digits)}</span>
export const Pnl = ({ value, currency, className = '' }) => {
  const shown = rounded(value, 2)
  return <span className={`num whitespace-nowrap ${tone(shown)} ${className}`}>{shown > 0 ? '+' : ''}{money(shown, currency)}</span>
}

/** The result of a finished trade in words, money and percent */
export const Result = ({ trade, currency }) => (
  <span className="whitespace-nowrap"><span className={`font-medium ${tone(rounded(trade.pnl, 2))}`}>{trade.pnl > 0 ? 'Profit' : 'Loss'}</span>{' '}
    <Pnl value={trade.pnl} currency={currency} /> <Change value={trade.pnl_pct} className="text-xs" /></span>)
const WHY = { stop: 'Fell to its stop', target: 'Reached its target', 'end of day': 'Sold before the market closed' }
export const whySold = (reason) => WHY[reason] || reason

export const useTitle = (title) => useEffect(() => { document.title = `${title} · Trader & Investor` }, [title])

export function Page({ title, subtitle, actions, error, children }) {
  useTitle(title)
  return (
    <div className="max-w-6xl mx-auto px-4 md:px-7 py-6 space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-2xl">
          <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
          {subtitle && <p className="text-[13px] text-ink-2 mt-1">{subtitle}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {error && <Notice error>This page could not be updated just now: {error}</Notice>}
      {children}
    </div>
  )
}

export function Card({ title, subtitle, action, flush = false, className = '', children }) {
  return (
    <section className={`card ${className}`}>
      {(title || action) && (
        <div className="flex flex-wrap items-start justify-between gap-2 px-5 pt-4 pb-3">
          <div>
            <h2 className="text-sm font-semibold">{title}</h2>
            {subtitle && <p className="text-xs text-ink-3 mt-0.5">{subtitle}</p>}
          </div>
          {action}
        </div>
      )}
      <div className={flush ? 'overflow-x-auto pb-1' : `px-5 pb-5 ${title || action ? '' : 'pt-5'}`}>{children}</div>
    </section>
  )
}

export function Stat({ label, value, note, children }) {
  return (
    <div className="card px-5 py-4">
      <div className="text-xs text-ink-3">{label}</div>
      <div className="text-[22px] font-semibold num mt-1 leading-tight">{value}</div>
      <div className="text-xs text-ink-2 mt-1">{children ?? note}</div>
    </div>
  )
}

export const Notice = ({ children, error = false }) => (
  <div role={error ? 'alert' : undefined}
    className={`flex gap-2.5 rounded-xl border px-4 py-3 text-[13px] ${error ? 'border-down/30 bg-down/10' : 'border-warn/25 bg-warn/5'}`}>
    <AlertTriangle size={15} className={`flex-shrink-0 mt-0.5 ${error ? 'text-down' : 'text-warn'}`} />
    <div className="space-y-1">{children}</div>
  </div>
)

export const Empty = ({ children }) => <p className="px-5 py-8 text-center text-[13px] text-ink-3">{children}</p>
export const Loading = ({ error }) => error ? <Notice error>{error}</Notice> : <p className="text-[13px] text-ink-3 py-6">Loading…</p>

export function Tabs({ value, options, onChange, label }) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded-lg border border-line p-0.5">
      {options.map(([key, text]) => (
        <button key={key} aria-pressed={value === key} onClick={() => onChange(key)}
          className={`px-3 py-1 rounded-md text-xs font-medium ${value === key ? 'bg-ink/10 text-ink' : 'text-ink-3 hover:text-ink'}`}>{text}</button>
      ))}
    </div>
  )
}

export function Toggle({ on, onChange, label, note }) {
  return (
    <label className="flex items-center justify-between gap-4 cursor-pointer py-1">
      <span>
        <span className="block text-[13px] font-medium">{label}</span>
        {note && <span className="block text-xs text-ink-3 mt-0.5">{note}</span>}
      </span>
      <input type="checkbox" role="switch" className="sr-only peer" checked={on} onChange={e => onChange(e.target.checked)} />
      <span aria-hidden className="w-9 h-5 rounded-full bg-edge peer-checked:bg-fill relative flex-shrink-0 transition-colors
        after:content-[''] after:absolute after:top-0.5 after:left-0.5 after:w-4 after:h-4 after:rounded-full after:bg-white after:transition-transform
        peer-checked:after:translate-x-4 peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-accent" />
    </label>
  )
}
