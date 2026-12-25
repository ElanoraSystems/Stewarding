import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { SplitLotForm } from '@/pages/trace/SplitLotForm'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({ lots: [] })) }))
vi.mock('@/components/RecentActivityNotice', () => ({ useRecentActivity: () => ({ notice: null, ok: true }) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: () => null }))
vi.mock('@/components/LotPicker', () => ({ LotPicker: ({ onChange }: { onChange: (c: unknown[]) => void }) => <><button type="button" onClick={() => onChange([{ id: 7 }])}>pick lot</button><button type="button" onClick={() => onChange([{ id: 8 }])}>pick frozen lot</button></> }))
vi.mock('@/lib/useApi', () => ({
  useApi: (path: string | null) => ({ reload: vi.fn(), data: path === '/lots/7' ? { lot: { id: 7, item: 'Chicken', condition: 'chilled_raw', food_item_id: 1, expiry_on: '2026-03-10' }, balance: null } : path === '/lots/8' ? { lot: { id: 8, item: 'Prawns', condition: 'frozen', food_item_id: 2, expiry_on: null }, balance: null, defrost: { limits: { in_min: -40, in_max: -18, out_min: 0, out_max: 5 } } } : path ? [] : undefined }),
}))

describe('SplitLotForm temperature and time', () => {
  it('warns when too warm or too slow and sends both with the split', async () => {
    const user = userEvent.setup()
    render(<SplitLotForm onSaved={() => {}} />)
    await user.click(screen.getByText('pick lot'))
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.type(screen.getByLabelText(/Portion name/), 'Breast')
    await user.type(screen.getByLabelText('Size of one portion'), '200')
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.type(screen.getByLabelText(/Temperature while portioning/), '9')
    await user.type(screen.getByLabelText(/Time out of refrigeration/), '150')
    expect(screen.getByRole('alert').textContent).toMatch(/warmer than chilled food.*2 hours/)
    await user.click(screen.getByRole('button', { name: /Create portion lots/ }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/7/split', { body: expect.objectContaining({ temp_c: 9, minutes_out: 150 }) })
  })

  it('shows the warning when defrosting of the lot is not finished yet', async () => {
    const user = userEvent.setup()
    mocks.api.mockClear()
    mocks.api.mockResolvedValueOnce({ lots: [], warnings: ['Defrosting of B1 is not finished yet. Record the time out in the Defrosting log or on the lot'] } as never)
    render(<SplitLotForm onSaved={() => {}} />)
    await user.click(screen.getByText('pick lot'))
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.type(screen.getByLabelText(/Portion name/), 'Breast')
    await user.type(screen.getByLabelText('Size of one portion'), '200')
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.click(screen.getByRole('button', { name: /Create portion lots/ }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/not finished yet/)
  })

  it('sends whether the portion is marinated', async () => {
    const user = userEvent.setup()
    mocks.api.mockClear()
    render(<SplitLotForm onSaved={() => {}} />)
    await user.click(screen.getByText('pick lot'))
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.type(screen.getByLabelText(/Portion name/), 'Breast')
    await user.type(screen.getByLabelText('Size of one portion'), '200')
    await user.click(screen.getByLabelText(/Marinated/))
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.click(screen.getByRole('button', { name: /Create portion lots/ }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/7/split', { body: expect.objectContaining({ parts: [expect.objectContaining({ marinated: true })] }) })
  })

  it('explains that the supplier date caps the in-house limit instead of offering to keep it', async () => {
    const user = userEvent.setup()
    mocks.api.mockClear()
    render(<SplitLotForm onSaved={() => {}} />)
    await user.click(screen.getByText('pick lot'))
    await user.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText(/opens the pack/)).toBeTruthy()
    expect(screen.queryByLabelText('Use-by date for these portions')).toBeNull()
    await user.type(screen.getByLabelText(/Portion name/), 'Breast')
    await user.type(screen.getByLabelText('Size of one portion'), '200')
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.click(screen.getByRole('button', { name: /Create portion lots/ }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/7/split', { body: expect.objectContaining({ parts: [expect.not.objectContaining({ keep_supplier_date: true })] }) })
  })

  it('defrosts and portions a frozen lot in one window and sends both in one request', async () => {
    const user = userEvent.setup()
    mocks.api.mockClear()
    mocks.api.mockResolvedValueOnce({ lots: [], warnings: [], defrosted: { id: 8 } } as never)
    render(<SplitLotForm onSaved={() => {}} />)
    await user.click(screen.getByText('pick frozen lot'))
    expect(screen.getByText('Defrost it now, then portion it')).toBeTruthy()
    const next = screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement
    expect(next.disabled).toBe(true)                                                       // the time in, time out and core temperature are needed first
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.type(screen.getByLabelText('Time out (date and time)'), '02/03/2026 09:00')
    await user.type(screen.getByLabelText('Core temperature at the time out (C)'), '3')
    expect(next.disabled).toBe(false)
    await user.click(next)
    await user.type(screen.getByLabelText(/Portion name/), 'Breast')
    await user.type(screen.getByLabelText('Size of one portion'), '200')
    await user.selectOptions(screen.getByLabelText('Stored as'), 'frozen')
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.click(screen.getByRole('button', { name: /Defrost and create portion lots/ }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/8/defrost-and-portion', { body: {
      thaw: expect.objectContaining({ temp_c: -20, method: 'chiller', core_temp_c: 3, started_at: expect.any(String), finished_at: expect.any(String) }),
      split: expect.objectContaining({ parts: [expect.objectContaining({ description: 'Breast', condition: 'frozen' })] }),
    } })
  })
})
