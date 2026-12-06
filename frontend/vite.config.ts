import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The search API (uv run gss ... serve) runs on :8000; /api is proxied to it in dev.
const apiTarget = process.env.GSS_API ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': { target: apiTarget, rewrite: (p) => p.replace(/^\/api/, '') },
    },
  },
  test: { environment: 'node' },
})
