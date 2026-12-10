import { render, screen } from '@testing-library/react'
import { Suspense } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { lazyPage } from '@/lib/lazyPage'

describe('lazyPage', () => {
  afterEach(() => { sessionStorage.clear(); vi.restoreAllMocks() })

  it('reloads the page once when a page file is missing after a new deploy', async () => {
    const reload = vi.fn()
    vi.stubGlobal('location', { ...window.location, reload })
    const Page = lazyPage(() => Promise.reject(new Error('Failed to fetch dynamically imported module')))
    render(<Suspense fallback="loading"><Page /></Suspense>)
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1))
    vi.unstubAllGlobals()
  })

  it('shows the error instead of looping when it fails again right after a reload', async () => {
    sessionStorage.setItem('plato.chunk-reload', String(Date.now()))
    const reload = vi.fn()
    vi.stubGlobal('location', { ...window.location, reload })
    const Page = lazyPage(() => Promise.reject(new Error('still missing')))
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    class Catch extends (await import('react')).Component<{ children: React.ReactNode }, { failed: boolean }> {
      state = { failed: false }
      static getDerivedStateFromError() { return { failed: true } }
      render() { return this.state.failed ? 'boundary caught it' : this.props.children }
    }
    render(<Catch><Suspense fallback="loading"><Page /></Suspense></Catch>)
    expect(await screen.findByText('boundary caught it')).toBeTruthy()
    expect(reload).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
  })
})
