import { useMemo } from 'react'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

// The colors are defined in index.css, for both modes; a name always keeps its color
export const COLORS = { Strategy: 'var(--c1)', 'Hold XNAS + SMH': 'var(--c2)', 'Hold S&P 500': 'var(--c3)' }
const AXIS = { fill: 'rgb(var(--ink-3))', fontSize: 11 }
const ink = (opacity) => `rgb(var(--ink) / ${opacity})`

function Tip({ active, payload, label, format, title }) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-lg border border-line bg-raised px-3 py-2 text-xs shadow-xl">
      <div className="text-ink-3 mb-1">{title(label)}</div>
      {[...payload].sort((a, b) => b.value - a.value).map(p => (
        <div key={p.dataKey} className="flex items-center gap-2 py-0.5">
          <span className="w-2.5 h-0.5 rounded" style={{ background: p.stroke }} />
          <span className="text-ink-2">{p.name}</span>
          <span className="num ml-auto pl-4 font-medium text-ink">{format(p.value)}</span>
        </div>
      ))}
    </div>
  )
}

const STEPS = [[1, 3], [1, 2, 5], [1, 1.5, 2, 3, 5, 7], [1, 1.2, 1.4, 1.6, 1.8, 2, 2.5, 3, 3.5, 4, 5, 6, 7, 8, 9]]

/** Round numbers for a log axis: the finest set with at most eight of them. */
function logTicks(low, high) {
  const sets = STEPS.map(steps => {
    const found = []
    for (let unit = 10 ** Math.floor(Math.log10(low)); unit <= high; unit *= 10) found.push(...steps.map(s => s * unit).filter(v => v >= low && v <= high))
    return found
  })
  return sets.filter(t => t.length <= 8).pop() ?? sets[0]
}

/** lines: { name: [[date, value], ...] }. One axis, one color per name, all values in the tooltip. */
export function Lines({ lines, colors = COLORS, format, height = 280, log = false, marks = [], times = false, zero = false }) {
  const names = Object.keys(lines)
  const data = useMemo(() => {
    const rows = new Map()
    for (const name of names) for (const [t, v] of lines[name]) {
      const x = new Date(t).getTime()
      rows.set(x, { ...rows.get(x), x, [name]: v })
    }
    return [...rows.values()].sort((a, b) => a.x - b.x)
  }, [lines])
  const span = data.length ? data[data.length - 1].x - data[0].x : 0
  const time = { hour: '2-digit', minute: '2-digit' }
  const tick = (x) => new Date(x).toLocaleString('en-GB', span <= 1e8 ? time : span <= 5e8 && times ? { weekday: 'short', ...time } : span <= 9e10 ? { day: 'numeric', month: 'short' } : { year: 'numeric' })
  const title = (x) => new Date(x).toLocaleString('en-GB', times ? { day: 'numeric', month: 'short', ...time } : { day: 'numeric', month: 'short', year: 'numeric' })
  // For long periods one label at each new year
  const years = useMemo(() => {
    if (span <= 9e10) return undefined
    const first = new Date(data[0].x).getFullYear() + 1, last = new Date(data[data.length - 1].x).getFullYear()
    const step = Math.ceil((last - first + 1) / 10)
    return Array.from({ length: Math.floor((last - first) / step) + 1 }, (_, i) => new Date(first + i * step, 0, 2).getTime())
  }, [data, span])
  const axis = useMemo(() => {
    if (!log) return { domain: zero ? ['auto', 0] : ['auto', 'auto'] }
    let low = Infinity, high = 0
    for (const row of data) for (const name of names) if (row[name] > 0) { low = Math.min(low, row[name]); high = Math.max(high, row[name]) }
    return high ? { scale: 'log', allowDataOverflow: true, domain: [low * 0.98, high * 1.02], ticks: logTicks(low * 0.98, high * 1.02) } : {}
  }, [data, log, zero])
  const spoken = data.length && `Line chart from ${title(data[0].x)} to ${title(data[data.length - 1].x)}. ` + names.filter(n => lines[n].length)
    .map(n => `${n}: first ${format(lines[n][0][1])}, last ${format(lines[n][lines[n].length - 1][1])}`).join('. ')
  return (
    <div>
      {names.length > 1 && (
        <div className="flex flex-wrap gap-x-5 gap-y-1 mb-3">
          {names.map(name => (
            <span key={name} className="inline-flex items-center gap-2 text-xs text-ink-2">
              <span className="w-3.5 h-0.5 rounded" style={{ background: colors[name] }} />{name}
            </span>
          ))}
        </div>
      )}
      <div role="img" aria-label={spoken || 'Empty chart'}><ResponsiveContainer width="100%" height={height}>
        <LineChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke={ink(0.07)} vertical={false} />
          <XAxis dataKey="x" type="number" scale="time" domain={['dataMin', 'dataMax']} ticks={years} tickFormatter={tick} tick={AXIS}
            tickLine={false} axisLine={{ stroke: ink(0.15) }} minTickGap={36} />
          <YAxis {...axis} tickFormatter={format} tick={AXIS} tickLine={false} axisLine={false} width={74} />
          <Tooltip content={<Tip format={format} title={title} />} cursor={{ stroke: ink(0.3) }} isAnimationActive={false} />
          {marks.map(m => <ReferenceLine key={m.label} y={m.y} stroke={ink(0.32)} ifOverflow="extendDomain"
            label={{ value: m.label, position: 'insideBottomLeft', fill: 'rgb(var(--ink-2))', fontSize: 11 }} />)}
          {names.map(name => <Line key={name} dataKey={name} name={name} stroke={colors[name]} strokeWidth={2} dot={false}
            activeDot={{ r: 4, stroke: 'rgb(var(--card))', strokeWidth: 2 }} connectNulls isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer></div>
    </div>
  )
}
