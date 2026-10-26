/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // Dev server and preview both proxy the health endpoints to the backend so
  // the built UI can be served from one origin in local development.
  server: {
    port: 5173,
    proxy: {
      '/healthz': 'http://127.0.0.1:8400',
      '/readyz': 'http://127.0.0.1:8400',
    },
  },
  preview: {
    port: 8466,
    proxy: {
      '/healthz': 'http://127.0.0.1:8400',
      '/readyz': 'http://127.0.0.1:8400',
    },
  },
  build: {
    outDir: 'dist',
  },
  test: {
    environment: 'jsdom',
    globals: true,
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
