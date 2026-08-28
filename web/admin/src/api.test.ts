import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, setCsrfToken } from './api'

afterEach(() => vi.restoreAllMocks())

describe('admin API client', () => {
  it('sends the CSRF token on writes', async () => {
    setCsrfToken('csrf-test')
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    await api('/defaults', { method: 'PUT', body: JSON.stringify({}) })
    const headers = new Headers(fetchMock.mock.calls[0]?.[1]?.headers)
    expect(headers.get('X-CSRF-Token')).toBe('csrf-test')
  })

  it('preserves the structured server error', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ code: 'CONFLICT', message: '资源未就绪', requestId: 'req_1' }), { status: 409, headers: { 'Content-Type': 'application/json' } }),
    )
    await expect(api('/defaults')).rejects.toEqual(
      expect.objectContaining({ code: 'CONFLICT', message: '资源未就绪', requestId: 'req_1', status: 409 }),
    )
  })
})
