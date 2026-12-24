import { useEffect, useRef } from 'react'
import { Page } from '../components/ui'
import { mount } from '../architecture'

const COLORS = {
  '--arch-ink': 'rgb(var(--ink))', '--arch-soft': 'rgb(var(--ink-2))', '--arch-box': 'rgb(var(--card))', '--arch-zone': 'rgb(var(--ink) / 0.03)', '--arch-group': 'rgb(var(--ink) / 0.05)',
  '--arch-line': 'rgb(var(--ink) / 0.22)', '--arch-flow': 'rgb(var(--accent))', '--arch-badge': 'rgb(var(--fill))', '--arch-onbadge': '#ffffff', '--arch-pick': 'rgb(var(--raised))',
}

export default function Architecture() {
  const picture = useRef(null)
  useEffect(() => mount(picture.current), [])
  return (
    <Page title="How it works" subtitle="From prices and company reports to paper trades. Select any box to read what it does.">
      <div ref={picture} style={COLORS} />
    </Page>
  )
}
