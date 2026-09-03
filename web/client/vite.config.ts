import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

const APP = process.env.DH_APP_ORIGIN ?? 'http://127.0.0.1:18080'
const WS = APP.replace(/^http/, 'ws')

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
  build: {
    // AudioWorklet 模块必须留成真实文件：内联成 data: URI 后
    // addModule() 在严格 CSP 下会被拒，麦克风采集直接失效。
    assetsInlineLimit: (filePath) => (filePath.includes('mic-worklet') ? false : undefined),
  },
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
