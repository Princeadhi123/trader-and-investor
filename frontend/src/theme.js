import { useCallback, useEffect, useState } from 'react'

/** Light, dark, or whatever the computer is set to. public/first-paint.js applies the stored choice before anything is drawn. */
export const THEMES = ['light', 'dark', 'system']
const system = matchMedia('(prefers-color-scheme: dark)')
const listeners = new Set()

function stored() {
  try {
    const choice = localStorage.getItem('theme')
    return THEMES.includes(choice) ? choice : 'dark'
  } catch { return 'dark' }
}
let choice = stored()

function apply() {
  const mode = choice === 'system' ? (system.matches ? 'dark' : 'light') : choice
  document.documentElement.dataset.theme = mode
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', mode === 'dark' ? '#0c1018' : '#ffffff')
  listeners.forEach(tell => tell(choice))
}
system.addEventListener('change', apply)
window.addEventListener('storage', (e) => { if (e.key === 'theme') { choice = stored(); apply() } })      // another tab changed it
apply()

export function useTheme() {
  const [value, setValue] = useState(choice)
  useEffect(() => { listeners.add(setValue); return () => { listeners.delete(setValue) } }, [])
  const change = useCallback((next) => {
    choice = next
    try { localStorage.setItem('theme', next) } catch { /* only for this visit then */ }
    apply()
  }, [])
  return [value, change]
}
