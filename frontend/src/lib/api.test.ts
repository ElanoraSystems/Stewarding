import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, onSessionEnded, tokenStore } from './api'

function reply(status: number, body: unknown = { detail: 'x' }) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: status < 400, status, json: async () => body }))
}

describe('an expired sign-in', () => {
  afterEach(() => { onSessionEnded(null); tokenStore.clear(); vi.unstubAllGlobals() })

  it('tells the app so it can go to the sign-in page', async () => {
    const ended = vi.fn()
    onSessionEnded(ended)
    tokenStore.set('t')
    reply(401)
    await expect(api('/lots')).rejects.toThrow()
    expect(ended).toHaveBeenCalledTimes(1)
  })

  it('is not triggered by a wrong password or by being signed out already', async () => {
    const ended = vi.fn()
    onSessionEnded(ended)
    tokenStore.set('t')
    reply(401)
    await expect(api('/auth/login', { body: {} })).rejects.toThrow()
    tokenStore.clear()
    await expect(api('/lots')).rejects.toThrow()
    expect(ended).not.toHaveBeenCalled()
  })
})
