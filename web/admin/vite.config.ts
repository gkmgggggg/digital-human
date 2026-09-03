import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

const APP = process.env.DH_APP_ORIGIN ?? 'http://127.0.0.1:18080'

export default defineConfig({
  base: '/admin/',
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
  build: {
    // AudioWorklet 模块必须留成真实文件：内联成 data: URI 后
    // addModule() 在严格 CSP 下会被拒，麦克风采集直接失效。
    assetsInlineLimit: (filePath) => (filePath.includes('mic-worklet') ? false : undefined),
  },
  server: {
    host: true,
    port: 5274,
    proxy: { '/api': { target: APP, changeOrigin: true } },
  },
})
