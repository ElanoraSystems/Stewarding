import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { tokenStore } from '@/lib/api'
import { AuthProvider, useAuth } from '@/lib/auth'

function Probe() {
  const { logout } = useAuth()
  return (
    <>
      <p data-testid="path">{useLocation().pathname}</p>
      <button onClick={logout}>Sign out</button>
    </>
  )
}

describe('AuthProvider', () => {
  it('goes back to the start when someone signs out, so the next person does not land on their page', () => {
    render(<MemoryRouter initialEntries={['/stock-movements']}><AuthProvider><Probe /></AuthProvider></MemoryRouter>)
    expect(screen.getByTestId('path').textContent).toBe('/stock-movements')
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(screen.getByTestId('path').textContent).toBe('/')
  })

  describe('on opening the app with a saved sign-in', () => {
    afterEach(() => { tokenStore.clear(); vi.unstubAllGlobals() })
    const open = () => render(<MemoryRouter><AuthProvider><Probe /></AuthProvider></MemoryRouter>)

    it('keeps the sign-in when the connection drops, and signs out only when the server refuses it', async () => {
      tokenStore.set('t')
      vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))
      vi.useFakeTimers({ shouldAdvanceTime: true })
      open()
      await vi.advanceTimersByTimeAsync(2500)
      vi.useRealTimers()
      expect(tokenStore.get()).toBe('t')
    })

    it('ends the session when the server says 401', async () => {
      tokenStore.set('t')
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({ detail: 'expired' }) }))
      open()
      await waitFor(() => expect(tokenStore.get()).toBeNull())
    })
  })
})
