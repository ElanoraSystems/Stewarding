import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { DefrostedTab } from '@/pages/trace/DefrostedTab'

vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['lot.view'] } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', async (orig) => ({
  ...(await orig<object>()),
  useApi: () => ({
    loading: false, reload: vi.fn(),
    data: { total: 2, items: [
      { id: 1, code: 'L-1', kind: 'received', supplier: 'Al Wazzan', supplier_lot: 'B77', location: 'Main Kitchen', created_at: '2026-12-09T07:00:00Z', item: 'Sea bass', status: 'active', qty: 4, unit: 'kg', use_by: '2026-12-12T10:00:00Z', thawed_at: '2026-12-09T08:00:00Z', finished_at: '2026-12-09T20:00:00Z', finish_note: 'core 3 C', from_lot: null, minutes: null },
      { id: 2, code: 'P-2', kind: 'portion', item: 'Sea bass', status: 'active', qty: 5, unit: 'kg', use_by: '2026-12-12T10:00:00Z', thawed_at: '2026-12-09T09:00:00Z', finished_at: null, finish_note: null, from_lot: 'L-9', minutes: 90 },
    ] },
  }),
}))

describe('DefrostedTab', () => {
  it('shows time in, time out and what is still defrosting', () => {
    render(<MemoryRouter><DefrostedTab /></MemoryRouter>)
    expect(screen.getByText('Whole lot')).toBeInTheDocument()
    expect(screen.getByText(/Waiting for the time out, 1 h 30 min so far/)).toBeInTheDocument()
    expect(screen.getByText(/taken from L-9/)).toBeInTheDocument()
    expect(screen.getByText('core 3 C')).toBeInTheDocument()
    expect(screen.getByText('Al Wazzan, batch B77')).toBeInTheDocument()
  })
})
