// Takes the picture from src/architecture.js to the public results page and the README:  npm run architecture
import { copyFileSync, writeFileSync } from 'node:fs'
import { diagram } from '../src/architecture.js'

const docs = new URL('../../docs/', import.meta.url)
const COLORS = {
  light: { ink: '#1f2328', soft: '#59636e', box: '#ffffff', zone: '#f3f6fc', group: '#e6ecf8', line: '#c3cad6', flow: '#1240e0', badge: '#1240e0', onbadge: '#ffffff', page: '#ffffff' },
  dark: { ink: '#efefef', soft: '#a4adb8', box: '#161c28', zone: '#10151f', group: '#1b2333', line: '#3a4354', flow: '#8fa8ff', badge: '#8fa8ff', onbadge: '#0d1117', page: '#0d1117' },
}
for (const [name, colors] of Object.entries(COLORS)) {
  const svg = diagram('wide', 'close', false)
    .replace('<svg ', '<svg font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" ')
    .replace('>', `><rect width="100%" height="100%" fill="${colors.page}"/>`)
    .replace(/var\(--arch-(\w+)\)/g, (_, color) => colors[color])
  writeFileSync(new URL(`architecture-${name}.svg`, docs), svg + '\n')
}
copyFileSync(new URL('../src/architecture.js', import.meta.url), new URL('architecture.js', docs))
