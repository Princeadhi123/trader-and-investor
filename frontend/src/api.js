import { createContext, useCallback, useContext, useEffect, useState } from 'react'

/** Ask again who is signed in: a session ended, or the password was set, changed or removed. */
export const askWho = () => window.dispatchEvent(new Event('session'))

async function request(path, options) {
  let response
  try { response = await fetch(`/api${path}`, options) } catch { throw new Error('The engine does not answer. Is it still running?') }
  const body = await response.json().catch(() => null)
  if (response.status === 401 && !path.startsWith('/session')) askWho()
  if (!response.ok) {
    const detail = body?.detail
    throw new Error(Array.isArray(detail) ? detail.map(d => d.msg).join('; ') : detail || `The engine answered ${response.status}`)
  }
  return body
}

export const get = (path) => request(path)
export const send = (method, path, body) =>
  request(path, { method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })

/** `version` goes up whenever something changed in the engine, and after every new connection; every useApi then reads its data again. */
export const Live = createContext({ version: 0, connected: false })

export function useLive() {
  const [state, setState] = useState({ version: 0, connected: null })   // null: not known yet
  useEffect(() => {
    let socket, timer, closed = false
    const connect = () => {
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`)
      socket.onmessage = () => setState(s => ({ version: s.version + 1, connected: true }))
      socket.onclose = () => {
        if (closed) return
        setState(s => ({ ...s, connected: false }))
        askWho()                                                       // or did only the session end?
        timer = setTimeout(connect, 3000)
      }
    }
    connect()
    return () => { closed = true; clearTimeout(timer); socket.close() }
  }, [])
  return state
}

/** { data, error, reload }. Old data stays visible while new data loads. `live: false` reads only once. */
export function useApi(path, { live = true } = {}) {
  const { version } = useContext(Live)
  const [state, setState] = useState({ path, data: null, error: '' })
  const [again, setAgain] = useState(0)
  useEffect(() => {
    let current = true
    get(path)
      .then(data => current && setState({ path, data, error: '' }))
      .catch(error => current && setState(s => ({ path, data: s.path === path ? s.data : null, error: error.message })))
    return () => { current = false }
  }, [path, live ? version : 0, again])
  const reload = useCallback(() => setAgain(n => n + 1), [])
  const mine = state.path === path                                     // not the answer to the previous question
  return { data: mine ? state.data : null, error: mine ? state.error : '', reload }
}
