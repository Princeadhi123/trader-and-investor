import { Monitor, Moon, Sun } from 'lucide-react'
import { useTheme } from '../theme'

const OPTIONS = [['light', 'Light', Sun], ['dark', 'Dark', Moon], ['system', 'Same as this computer', Monitor]]

/** Light, dark or automatic. `words` shows the names next to the icons. */
export default function ThemeSwitch({ words = false }) {
  const [theme, setTheme] = useTheme()
  return (
    <div role="group" aria-label="Light or dark" className="inline-flex rounded-lg border border-line p-0.5">
      {OPTIONS.map(([key, label, Icon]) => (
        <button key={key} type="button" aria-pressed={theme === key} aria-label={label} title={label} onClick={() => setTheme(key)}
          className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${theme === key ? 'bg-ink/10 text-ink' : 'text-ink-3 hover:text-ink'}`}>
          <Icon size={14} strokeWidth={2} />{words && <span>{label}</span>}
        </button>
      ))}
    </div>
  )
}
