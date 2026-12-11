import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { EditPortionModal } from '@/pages/trace/EditPortionModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({})) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))

const lot = {
  id: 12, code: 'B2610-884-1', kind: 'portion', item: 'Prawns', food_item_id: 1, food_group: 'seafood', group_label: 'Seafood', condition: 'frozen',
  condition_label: 'Frozen', qty: 1.2, unit: 'kg', pack_count: 6, pack_description: '200 g prawns', note: null, status: 'active',
} as unknown as Lot

describe('EditPortionModal', () => {
  beforeEach(() => mocks.api.mockClear())

  it('needs a reason, then sends the corrected storage', async () => {
    const user = userEvent.setup()
    const onSaved = vi.fn()
    render(<EditPortionModal lot={lot} onClose={() => {}} onSaved={onSaved} />)
    const save = screen.getByRole('button', { name: 'Save correction' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    await user.selectOptions(screen.getByLabelText('Storage'), 'vacuum_chilled')
    await user.type(screen.getByLabelText('What is being corrected and why'), 'Chosen frozen by mistake')
    await user.click(save)
    expect(mocks.api).toHaveBeenCalledWith('/lots/12/portion', { method: 'PUT', body: expect.objectContaining({ condition: 'vacuum_chilled', qty: 1.2, pack_count: 6, reason: 'Chosen frozen by mistake' }) })
    expect(onSaved).toHaveBeenCalled()
  })

  it('late-enters a defrost that was never recorded, needing the time', async () => {
    const user = userEvent.setup()
    render(<EditPortionModal lot={lot} onClose={() => {}} onSaved={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Storage'), 'thawed')
    await user.type(screen.getByLabelText('What is being corrected and why'), 'Defrosted but not logged')
    const save = screen.getByRole('button', { name: 'Save correction' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    await user.type(screen.getByLabelText('Time in: when did defrosting start?'), '02/03/2026 08:30')
    await user.click(save)
    expect(mocks.api).toHaveBeenCalledWith('/lots/12/portion', { method: 'PUT', body: expect.objectContaining({ condition: 'thawed', thawed_at: expect.stringContaining('2026-03-02') }) })
  })

  it('sends corrected dates, and a use-by only when it was set by hand', async () => {
    const user = userEvent.setup()
    render(<EditPortionModal lot={{ ...lot, expiry_on: '2026-03-10', produced_on: '2026-03-01' } as Lot} onClose={() => {}} onSaved={() => {}} />)
    fireEvent.change(screen.getByLabelText('Supplier expiry date'), { target: { value: '2026-03-08' } })
    await user.type(screen.getByLabelText('What is being corrected and why'), 'Wrong date typed')
    await user.click(screen.getByRole('button', { name: 'Save correction' }))
    const body = (mocks.api.mock.calls[0] as unknown as [string, { body: Record<string, unknown> }])[1].body
    expect(body.expiry_on).toBe('2026-03-08')
    expect(body.produced_on).toBeUndefined()
    expect(body.use_by).toBeUndefined()
  })

  it('keeps defrosted portions defrosted', () => {
    render(<EditPortionModal lot={{ ...lot, condition: 'thawed' }} onClose={() => {}} onSaved={() => {}} />)
    expect((screen.getByLabelText('Storage') as HTMLSelectElement).disabled).toBe(true)
  })

  it('warns that food frozen again after defrosting is flagged as refrozen when the storage is frozen', async () => {
    const user = userEvent.setup()
    render(<EditPortionModal lot={{ ...lot, condition: 'vacuum_chilled' }} onClose={() => {}} onSaved={() => {}} />)
    expect(screen.queryByRole('alert')).toBeNull()
    await user.selectOptions(screen.getByLabelText('Storage'), 'frozen')
    expect(screen.getByRole('alert').textContent).toContain('flagged as possibly refrozen')
    expect(screen.getByRole('alert').textContent).toContain('refreezing')
  })
})
