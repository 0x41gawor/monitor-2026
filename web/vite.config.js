import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  // `npm run dev`: MONITOR_URL=http://localhost:32137 talks to a running Monitor
  server: { proxy: { '/api': process.env.MONITOR_URL ?? 'http://localhost:5000' } },
})
