import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { LotsTab } from '@/pages/trace/LotsTab'

vi.mock('@/lib/api', () => ({ api: vi.fn() }))
vi.mock('@/lib/toast', () => ({ useRun: () => async () => true, useToast: () => vi.fn() }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['lot.view'] } }) }))
vi.mock('@/pages/trace/LotDetail', () => ({ LotDetail: ({ id, section }: { id: number; section: string }) => <p>Lot {id} section {section}</p> }))
const lot = { from_codes: ['D0'], balance: { qty: 5, unit: 'kg', portioned: 3.6, waste: 0, left: 1.4, unmeasured: 0 }, id: 7, code: 'D1', kind: 'received', item: 'Beef striploin', status: 'active', condition: 'frozen', condition_label: 'Frozen', created_at: '2026-12-10T08:00:00Z', use_by: null, past_use_by: false, supplier: 'Alpha', supplier_lot: null, pack_count: null, pack_description: null, qty: 20, unit: 'kg', location: 'Main' }
vi.mock('@/lib/useApi', () => ({
  qs: () => '?',
  useApi: (path: string | null) => ({ reload: vi.fn(), loading: false, error: null, data: path?.startsWith('/lots?') ? { total: 1, items: [lot] } : path === '/lots/suppliers' ? [] : undefined }),
}))

describe('the lot cards and window', () => {
  it('opens one window for a card and moves between its sections without leaving the list', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><LotsTab kind="all" /></MemoryRouter>)
    expect(screen.getByText('Beef striploin')).toBeTruthy()
    expect(screen.getByText('Cut from D0')).toBeTruthy()                       // what it was cut from, and how much is in portions and left
    expect(screen.getByText(/3.6 kg in portions/)).toBeTruthy()
    expect(screen.getByText('1.4 kg left')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /Open lot D1/ }))
    expect(screen.getByRole('dialog', { name: 'Lot D1' })).toBeTruthy()
    expect(screen.getByText('Lot 7 section overview')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Actions' })).toBeNull()   // viewing only: no actions section
    await user.click(screen.getByRole('button', { name: 'Journey and history' }))
    expect(screen.getByText('Lot 7 section history')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
