import { useCallback, useEffect, useRef, useState } from 'react'
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { Activity, FlaskConical, History, LayoutDashboard, LogOut, Menu, NotebookText, Settings as Gear, Swords, Target, TrendingUp, Wallet, Workflow, X } from 'lucide-react'
import { get, Live, send, useLive } from './api'
import ThemeSwitch from './components/ThemeSwitch'
import { Notice } from './components/ui'
import Architecture from './pages/Architecture'
import Arena from './pages/Arena'
import Backtest from './pages/Backtest'
import Dashboard from './pages/Dashboard'
import DayTrader from './pages/DayTrader'
import Funds from './pages/Funds'
import { Login, Welcome } from './pages/Login'
import Research from './pages/Research'
import Settings from './pages/Settings'
import Strategies from './pages/Strategies'
import Trades from './pages/Trades'

const PAGES = [
  ['/', 'Dashboard', LayoutDashboard, Dashboard],
  ['/funds', 'My XNAS and SMH', Wallet, Funds],
  ['/arena', 'AI arena', Swords, Arena],
  ['/strategies', 'Strategies', Target, Strategies],
  ['/day-trader', 'Day Trader', Activity, DayTrader],
  ['/trades', 'Trades', History, Trades],
  ['/backtest', 'Backtesting lab', FlaskConical, Backtest],
  ['/research', 'Research notes', NotebookText, Research],
  ['/architecture', 'How it works', Workflow, Architecture],
  ['/settings', 'Settings', Gear, Settings],
]

function Layout({ connected, onSignOut, children }) {
  const [open, setOpen] = useState(false)
  const { pathname } = useLocation(), page = useRef(null), last = useRef(pathname)
  useEffect(() => {
    setOpen(false)
    if (last.current !== pathname) page.current?.focus()                 // the keyboard and a screen reader go on in the new page
    last.current = pathname
  }, [pathname])
  useEffect(() => {
    if (!open) return undefined
    const close = (e) => { if (e.key === 'Escape') setOpen(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [open])
  const brand = (
    <div className="flex items-center gap-2.5">
      <span className="w-8 h-8 rounded-lg bg-fill grid place-items-center"><TrendingUp size={17} color="white" /></span>
      <span className="text-sm font-semibold">Trader &amp; Investor</span>
    </div>
  )
  return (
    <div className="h-dvh flex flex-col md:flex-row">
      <header className="md:hidden flex items-center gap-2 h-14 px-2 bg-side border-b border-line flex-shrink-0">
        <button className="p-2.5 text-ink-2" aria-label="Open menu" aria-expanded={open} onClick={() => setOpen(true)}><Menu size={20} /></button>{brand}
      </header>
      {open && <div className="md:hidden fixed inset-0 z-30 bg-black/60" onClick={() => setOpen(false)} />}
      <aside className={`fixed inset-y-0 left-0 z-40 w-60 bg-side border-r border-line flex flex-col md:static md:visible md:translate-x-0 transition-transform
        ${open ? '' : '-translate-x-full invisible'}`}>
        <div className="flex items-center justify-between h-16 px-4">{brand}
          <button className="md:hidden p-2 text-ink-2" aria-label="Close menu" onClick={() => setOpen(false)}><X size={18} /></button>
        </div>
        <nav className="flex-1 px-3 space-y-0.5 overflow-y-auto">
          {PAGES.map(([path, label, Icon]) => (
            <NavLink key={path} to={path} end={path === '/'} className={({ isActive }) =>
              `flex items-center gap-3 px-3 py-2 rounded-lg text-[13px] font-medium ${isActive ? 'bg-accent/15 text-ink' : 'text-ink-2 hover:text-ink hover:bg-ink/5'}`}>
              <Icon size={16} strokeWidth={1.8} />{label}
            </NavLink>
          ))}
        </nav>
        <div className="flex items-center justify-between gap-2 px-4 py-3">
          <ThemeSwitch />
          {onSignOut && <button className="p-2 rounded-lg text-ink-3 hover:text-ink hover:bg-ink/5" onClick={onSignOut} aria-label="Sign out" title="Sign out"><LogOut size={16} /></button>}
        </div>
        <div className="px-5 py-4 border-t border-line text-xs text-ink-3 space-y-1.5">
          <div className="flex items-center gap-2"><span className={`w-2 h-2 rounded-full ${connected ? 'bg-up' : connected === null ? 'bg-ink-3' : 'bg-down'}`} />{connected ? 'Engine connected' : connected === null ? 'Connecting' : 'Engine not reachable'}</div>
          <div>Paper money only. No broker is connected.</div>
        </div>
      </aside>
      <main key={pathname} ref={page} tabIndex={-1} className="relative flex-1 min-w-0 overflow-y-auto outline-none">
        {connected === false && <div className="max-w-6xl mx-auto px-4 md:px-7 pt-5"><Notice error>The engine is not reachable. What you see is from before; it updates by itself as soon as the engine answers.</Notice></div>}
        {children}
      </main>
    </div>
  )
}

function Dashboards({ onSignOut }) {
  const live = useLive()
  return (
    <Live.Provider value={live}>
      <BrowserRouter>
        <Layout connected={live.connected} onSignOut={onSignOut}>
          <Routes>
            {PAGES.map(([path, , , Component]) => <Route key={path} path={path} element={<Component />} />)}
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Layout>
      </BrowserRouter>
    </Live.Provider>
  )
}

/** Decides what is shown first: the welcome page, the sign-in page or the dashboard. */
export default function App() {
  const [session, setSession] = useState(undefined)                  // null: the engine does not answer
  const check = useCallback(() => get('/session').then(setSession, () => setSession(known => known || null)), [])      // an open dashboard stays open
  useEffect(() => {
    check()
    window.addEventListener('session', check)
    return () => window.removeEventListener('session', check)
  }, [check])
  useEffect(() => {
    if (session !== null) return undefined
    const timer = setInterval(check, 3000)
    return () => clearInterval(timer)
  }, [session, check])
  if (session === undefined) return null
  if (session === null) return (
    <div className="min-h-dvh grid place-items-center p-6 text-center">
      <div><h1 className="text-lg font-semibold">The engine is not running</h1>
        <p className="text-[13px] text-ink-2 mt-2">Start it with start.bat. This page opens by itself as soon as it answers.</p></div>
    </div>
  )
  if (session.first_visit) return <Welcome onDone={check} />
  if (!session.signed_in) return <Login onDone={check} atHome={session.on_server === false} />
  return <Dashboards onSignOut={session.password_set ? () => send('DELETE', '/session').finally(check) : null} />
}
