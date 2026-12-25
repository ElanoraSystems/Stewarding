import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DefrostDoneModal, ThawModal } from '@/pages/trace/DefrostModals'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({ completed: true })) }))
vi.mock('@/components/RecentActivityNotice', () => ({ useRecentActivity: () => ({ notice: null, ok: true }) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true), useToast: () => vi.fn() }))

vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: ({ ids }: { ids: number[] }) => <div>labels for {ids.join(',')}</div> }))

const lot = { id: 5, code: 'F1', condition: 'frozen' } as unknown as Lot
const limits = { in_min: -40, in_max: -18, out_min: 0, out_max: 5 }

describe('defrosting', () => {
  beforeEach(() => mocks.api.mockClear())

  it('needs the temperature going in, warns when it is out of range, and sends it', async () => {
    const user = userEvent.setup()
    const onDone = vi.fn()
    render(<ThawModal lot={lot} limits={limits} onClose={() => {}} onDone={onDone} />)
    const start = screen.getByRole('button', { name: 'Start defrosting' }) as HTMLButtonElement
    expect(start.disabled).toBe(true)
    await user.type(screen.getByLabelText(/Temperature going in/), '-10')
    expect(screen.getByRole('alert').textContent).toContain('outside')
    expect(start.disabled).toBe(true)                                   // the method is chosen every time
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(start)
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/thaw', { method: 'POST', body: { temp_c: -10, method: 'chiller' } })
    expect(onDone).toHaveBeenCalled()
  })

  it('offers the new label as soon as defrosting is saved, for the part that was split off when it is partial', async () => {
    const user = userEvent.setup()
    mocks.api.mockResolvedValueOnce({ id: 9, code: 'F1-1', completed: true } as never)
    render(<ThawModal lot={lot} limits={limits} onClose={() => {}} onDone={() => {}} />)
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(screen.getByRole('button', { name: 'Start defrosting' }))
    expect(screen.getByText('Print the new label for F1-1')).toBeTruthy()
    expect(screen.getByText('labels for 9')).toBeTruthy()
  })

  it('offers Portion this lot after defrosting, for the lot that was defrosted, but not for a record past its use-by', async () => {
    const user = userEvent.setup()
    const onPortion = vi.fn()
    mocks.api.mockResolvedValueOnce({ id: 9, code: 'F1-1', completed: true } as never)
    const { unmount } = render(<ThawModal lot={lot} limits={limits} onClose={() => {}} onDone={() => {}} onPortion={onPortion} />)
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(screen.getByRole('button', { name: 'Start defrosting' }))
    await user.click(screen.getByRole('button', { name: 'Portion this lot' }))
    expect(onPortion).toHaveBeenCalledWith(expect.objectContaining({ id: 9, code: 'F1-1' }))
    unmount()
    mocks.api.mockResolvedValueOnce({ id: 5, code: 'F1', past_use_by: true } as never)
    render(<ThawModal lot={lot} limits={limits} onClose={() => {}} onDone={() => {}} onPortion={onPortion} />)
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(screen.getByRole('button', { name: 'Start defrosting' }))
    expect(screen.queryByRole('button', { name: 'Portion this lot' })).toBeNull()
  })

  it('needs the words when the method is other', async () => {
    const user = userEvent.setup()
    render(<ThawModal lot={lot} limits={limits} onClose={() => {}} onDone={() => {}} />)
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'other')
    const start = screen.getByRole('button', { name: 'Start defrosting' }) as HTMLButtonElement
    expect(start.disabled).toBe(true)
    await user.type(screen.getByLabelText('Describe the method'), 'Combi oven')
    await user.click(start)
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/thaw', { method: 'POST', body: { temp_c: -20, method: 'other', method_other: 'Combi oven' } })
  })

  it('asks how much is being defrosted and sends the amount when it is part of the lot', async () => {
    const user = userEvent.setup()
    render(<ThawModal lot={lot} limits={limits} left={12} unit="kg" onClose={() => {}} onDone={() => {}} />)
    const amount = screen.getByLabelText(/How much are you defrosting/)
    await user.clear(amount)
    await user.type(amount, '6')
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(screen.getByRole('button', { name: 'Start defrosting' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/thaw', { method: 'POST', body: { temp_c: -20, method: 'chiller', qty: 6 } })
  })

  it('a lot counted in packs is defrosted by the number of packs, and the rest stays frozen', async () => {
    const user = userEvent.setup()
    const packed = { ...lot, qty: 1000, unit: 'g', pack_count: 5 } as unknown as Lot
    render(<ThawModal lot={packed} limits={limits} left={1000} unit="g" onClose={() => {}} onDone={() => {}} />)
    const packs = screen.getByLabelText(/How many packs\?/)
    await user.clear(packs)
    await user.type(packs, '2')
    expect(screen.getByText(/stays frozen under its original label/)).toBeTruthy()
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(screen.getByRole('button', { name: 'Start defrosting' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/thaw', { method: 'POST', body: { temp_c: -20, method: 'chiller', packs: 2 } })
  })

  it('a weight can be cut into packs, with a label for each pack', async () => {
    const user = userEvent.setup()
    render(<ThawModal lot={{ ...lot, qty: 1000, unit: 'g', pack_count: 1 } as unknown as Lot} limits={limits} left={1000} unit="g" onClose={() => {}} onDone={() => {}} />)
    const amount = screen.getByLabelText(/How much are you defrosting/)
    await user.clear(amount)
    await user.type(amount, '600')
    await user.type(screen.getByLabelText(/Cut into packs/), '3')
    expect(screen.getByText(/3 packs of 200 g/)).toBeTruthy()
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(screen.getByRole('button', { name: 'Start defrosting' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/thaw', { method: 'POST', body: { temp_c: -20, method: 'chiller', qty: 600, packs: 3 } })
  })

  it('can enter an earlier time in and an already finished time out with its core temperature', async () => {
    const user = userEvent.setup()
    render(<ThawModal lot={lot} limits={limits} onClose={() => {}} onDone={() => {}} />)
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    const timeIn = screen.getByLabelText('Time in (date and time)')
    fireEvent.change(timeIn, { target: { value: '2026-03-02T08:00' } })
    await user.type(screen.getByLabelText('Time out (optional, only if it has already finished)'), '02/03/2026 09:00')
    const start = screen.getByRole('button', { name: 'Start defrosting' }) as HTMLButtonElement
    expect(start.disabled).toBe(true)
    await user.type(screen.getByLabelText('Core temperature at the time out (C)'), '3')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    await user.click(start)
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/thaw', { method: 'POST', body: expect.objectContaining({ temp_c: -20, core_temp_c: 3, started_at: expect.any(String), finished_at: expect.any(String) }) })
  })

  it('offers a reason picked from a list for a back-dated entry, already chosen, and sends it', async () => {
    const user = userEvent.setup()
    render(<ThawModal lot={lot} limits={limits} onClose={() => {}} onDone={() => {}} />)
    expect(screen.queryByLabelText(/Reason for a back-dated entry/)).toBeNull()
    await user.type(screen.getByLabelText(/Temperature going in/), '-20')
    await user.selectOptions(screen.getByLabelText('Method of defrosting'), 'chiller')
    fireEvent.change(screen.getByLabelText('Time in (date and time)'), { target: { value: '2026-03-02T08:00' } })
    const reason = screen.getByLabelText(/Reason for a back-dated entry/) as HTMLSelectElement
    expect(reason.tagName).toBe('SELECT')
    expect(reason.value).toBe('forgot')
    await user.selectOptions(reason, 'busy')
    await user.click(screen.getByRole('button', { name: 'Start defrosting' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/thaw', { method: 'POST', body: expect.objectContaining({ started_at: expect.any(String), back_dated_reason: 'busy' }) })
  })

  it('records fully defrosted with the core temperature and warns when too warm', async () => {
    const user = userEvent.setup()
    render(<DefrostDoneModal lot={{ ...lot, condition: 'thawed' }} limits={limits} onClose={() => {}} onDone={() => {}} />)
    await user.type(screen.getByRole('textbox'), '8')
    expect(screen.getByRole('alert').textContent).toContain('on hold')
    await user.click(screen.getByRole('button', { name: 'Record' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/defrosted', { method: 'POST', body: { fully_defrosted: true, temp_c: 8 } })
  })
})
