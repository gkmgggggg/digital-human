import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

const APP = process.env.DH_APP_ORIGIN ?? 'http://192.168.5.17:18080'
const WS = APP.replace(/^http/, 'ws')

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
  server: {
    host: true,
    port: 5273,
    proxy: {
      '/api': { target: APP, changeOrigin: true },
      '/ws': { target: WS, ws: true },
      '/health': { target: APP, changeOrigin: true },
    },
  },
})
