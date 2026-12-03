import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { EditLotModal } from '@/pages/trace/EditLotModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({})) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', () => ({
  useApi: (path: string) => ({ data: path === '/lots/food-items' ? [{ id: 1, name: 'Chicken breast', food_group: 'poultry', group_label: 'Poultry' }] : [{ id: 2, name: 'Fresh Farms' }], reload: vi.fn() }),
}))

const lot = {
  id: 9, code: 'B2610-884', kind: 'received', item: 'Chicken breast', food_item_id: 1, food_group: 'poultry', group_label: 'Poultry', condition: 'chilled_raw',
  condition_label: 'Chilled, raw', supplier: 'Fresh Farms', supplier_id: 2, supplier_lot: 'B2610-884', produced_on: null, expiry_on: null, use_by: null, past_use_by: false,
  temp_c: 3, qty: 6, waste_qty: null, unit: 'kg', pack_count: null, pack_description: null, tag_number: null, origin: 'Brazil', location_id: 1, location: 'Main Kitchen',
  status: 'active', note: null, created_by_name: null, created_at: '2026-03-02T02:05:00Z', thawed_at: null,
} as unknown as Lot

describe('EditLotModal', () => {
  beforeEach(() => mocks.api.mockClear())

  it('needs a reason, then sends the corrected facts', async () => {
    const user = userEvent.setup()
    const onSaved = vi.fn()
    render(<EditLotModal lot={lot} onClose={() => {}} onSaved={onSaved} />)
    const save = screen.getByRole('button', { name: 'Save correction' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    const origin = screen.getByLabelText(/Origin/)
    await user.clear(origin)
    await user.type(origin, 'Australia')
    await user.type(screen.getByLabelText('What is being corrected and why'), 'Wrong country')
    expect(save.disabled).toBe(false)
    await user.click(save)
    expect(mocks.api).toHaveBeenCalledWith('/lots/9', { method: 'PUT', body: expect.objectContaining({ origin: 'Australia', supplier_id: 2, reason: 'Wrong country', qty: 6 }) })
    expect(onSaved).toHaveBeenCalled()
  })
})
