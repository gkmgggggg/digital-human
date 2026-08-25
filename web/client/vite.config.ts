import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import fs from 'node:fs'
import path from 'node:path'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, __dirname, '')
  const appOrigin = env.DH_APP_ORIGIN || 'http://127.0.0.1:18080'
  const wsOrigin = appOrigin.replace(/^http/, 'ws')
  const liveTalkOrigin = env.LIVETALK_ORIGIN || 'http://127.0.0.1:8010'
  const https =
    env.HTTPS_CERT_PATH && env.HTTPS_KEY_PATH
      ? {
          cert: fs.readFileSync(path.resolve(__dirname, env.HTTPS_CERT_PATH)),
          key: fs.readFileSync(path.resolve(__dirname, env.HTTPS_KEY_PATH)),
        }
      : undefined

  return {
    plugins: [react(), tailwindcss()],
    resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
    server: {
      host: true,
      port: 5273,
      https,
      proxy: {
        '/api': { target: appOrigin, changeOrigin: true },
        '/ws': { target: wsOrigin, ws: true },
        '/health': { target: appOrigin, changeOrigin: true },
        '/livetalk': {
          target: liveTalkOrigin,
          changeOrigin: true,
          ws: true,
          rewrite: (requestPath) => requestPath.replace(/^\/livetalk/, ''),
        },
      },
    },
  }
})
