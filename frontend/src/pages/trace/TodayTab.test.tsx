import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { TodayTab } from '@/pages/trace/TodayTab'

vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['lot.view', 'lot.receive'] } }) }))
vi.mock('@/lib/useApi', () => ({ useApi: () => ({ data: { expiring: 3, on_hold: 1, defrosting: 2, received_today: 5 }, loading: false, error: null, reload: () => undefined }) }))

describe('TodayTab', () => {
  it('shows the four counts, each linking to the filtered list, with the receive button', () => {
    render(<MemoryRouter><TodayTab /></MemoryRouter>)
    expect(screen.getByText('Use-by within 48 hours').closest('a')?.getAttribute('href')).toBe('/traceability?tab=lots&filter=soon')
    expect(screen.getByText('On hold').closest('a')?.getAttribute('href')).toBe('/traceability?tab=lots&filter=hold')
    expect(screen.getByText('Defrosting now').closest('a')?.getAttribute('href')).toBe('/traceability?tab=defrosted')
    expect(screen.getByText('5')).toBeTruthy()
    expect(screen.getByRole('button', { name: /Receive food/ })).toBeTruthy()
  })
})
