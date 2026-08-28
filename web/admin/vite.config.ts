import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

const APP = process.env.DH_APP_ORIGIN ?? 'http://127.0.0.1:18080'

export default defineConfig({
  base: '/admin/',
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
  server: {
    host: true,
    port: 5274,
    proxy: { '/api': { target: APP, changeOrigin: true } },
  },
})
