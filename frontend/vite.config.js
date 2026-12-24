import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const ENGINE = process.env.ENGINE || '127.0.0.1:8010'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5174,
    proxy: { '/api': `http://${ENGINE}`, '/ws': { target: `ws://${ENGINE}`, ws: true } },
  },
  build: { chunkSizeWarningLimit: 900 },
})
