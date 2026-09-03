import { defineConfig } from 'vitest/config'

export default defineConfig({
  test: {
    // media 用例全靠 vi.stubGlobal 造 WebCodecs / AudioContext，不需要 jsdom。
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
})
