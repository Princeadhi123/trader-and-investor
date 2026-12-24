// Every color is a CSS variable with a light and a dark value, see src/index.css
const color = (name) => `rgb(var(--${name}) / <alpha-value>)`

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        ink: { DEFAULT: color('ink'), 2: color('ink-2'), 3: color('ink-3') },
        page: color('page'), side: color('side'), card: color('card'), raised: color('raised'), line: 'rgb(var(--ink) / 0.1)', edge: 'rgb(var(--ink) / var(--edge))',
        up: color('up'), down: color('down'), warn: color('warn'), accent: color('accent'), fill: color('fill'),
      },
    },
  },
}
