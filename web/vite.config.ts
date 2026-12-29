import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Dev: the web app on :5173, the FastAPI backend on :8011 behind /api. Prod: FastAPI serves dist/ itself.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://127.0.0.1:8011' } },
})
