import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { LotsTab } from '@/pages/trace/LotsTab'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({ changed: 2, codes: [], skipped: [] })) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true), useToast: () => vi.fn() }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['lot.view', 'lot.split'] } }) }))
const lot = (id: number, code: string, status = 'active') => ({ id, code, kind: 'portion', item: 'Chicken', status, condition: 'frozen', condition_label: 'Frozen', created_at: '2026-12-10T08:00:00Z', use_by: null, past_use_by: false, supplier: null, supplier_lot: null, pack_count: 1, pack_description: '200 g', qty: 200, unit: 'g', location: 'Main' })
vi.mock('@/lib/useApi', () => ({
  qs: (o: Record<string, unknown>) => `?${Object.entries(o).filter(([, v]) => v !== '' && v != null).map(([k, v]) => `${k}=${v}`).join('&')}`,
  useApi: (path: string | null) => ({ reload: vi.fn(), loading: false, error: null, data: path?.startsWith('/lots?') ? { total: 3, items: [lot(1, 'B1-1'), lot(2, 'B1-2'), lot(3, 'B1-3', 'on_hold')] } : path === '/lots/suppliers' ? [] : undefined }),
}))

describe('clearing lots from the list', () => {
  it('ticks lots and marks them used up together, leaving held lots out of the selection', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><LotsTab kind="all" /></MemoryRouter>)
    expect(screen.queryByLabelText('Select B1-3')).toBeNull()   // on hold: managers decide, it is not cleared from here
    await user.click(screen.getByLabelText('Select all on this page'))
    expect(screen.getByText('2 selected')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Mark as used up' }))
    await user.click(screen.getAllByRole('button', { name: 'Mark as used up' }).at(-1)!)
    expect(mocks.api).toHaveBeenCalledWith('/lots/status-bulk', { body: { ids: [1, 2], status: 'used_up' } })
  })

  it('has a Used up button on a single card and a reason is required to discard', async () => {
    const user = userEvent.setup()
    mocks.api.mockClear()
    render(<MemoryRouter><LotsTab kind="all" /></MemoryRouter>)
    await user.click(screen.getAllByRole('button', { name: 'Used up' })[0])
    await user.click(screen.getByRole('button', { name: 'Mark as used up' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/status-bulk', { body: { ids: [1], status: 'used_up' } })
    await user.click(screen.getByLabelText('Select B1-2'))
    await user.click(screen.getByRole('button', { name: 'Discard' }))
    expect((screen.getAllByRole('button', { name: 'Discard' }).at(-1) as HTMLButtonElement).disabled).toBe(true)
  })
})
