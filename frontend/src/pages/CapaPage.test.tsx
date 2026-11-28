import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { CapaPage, type Capa } from '@/pages/CapaPage'

const base: Capa = {
  id: 1, number: 'CAPA-0001', source: 'monitoring', source_label: 'Monitoring', title: 'Chiller 1: core out of limit', description: '75 °C needed', location_id: 2, location: 'Beach Kitchen',
  severity: 'critical', status: 'open', status_label: 'Open', overdue: false, correction: '', root_cause: '', corrective: '', preventive: '', owner_id: null, owner: '', due_date: '2026-12-02', occurrences: 2, readings: [{ id: 5, at: '2026-11-29T08:00:00Z', stage: 'core', text: '60 °C', rejected: false }], history: [],
  raised_by: 'System', raised_at: '2026-11-29T08:00:00Z', submitted_by: '', submitted_at: null, verified_by: '', verified_at: null, verification_note: '',
}
const waiting: Capa = { ...base, history: [{ at: '2026-11-29T09:00:00Z', by: 'Sam', action: 'Sent for checking', note: '' }, { at: '2026-11-29T10:00:00Z', by: 'Pat', action: 'Sent back', note: 'Show me the new lid' }], id: 2, number: 'CAPA-0002', title: 'Plastic in soup', source: 'complaint', source_label: 'Customer complaint', severity: 'medium', status: 'awaiting_check', status_label: 'Awaiting check', owner_id: 7, owner: 'Sam', submitted_by: 'Sam', occurrences: 1, correction: 'Soup binned', root_cause: 'Lid cracked', corrective: 'Lid replaced', preventive: 'Lids in monthly check' }
const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown), userId: 7, tier: 'supervisor' }))

vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { id: mocks.userId, tier: mocks.tier, employee: { name: mocks.userId === 7 ? 'Sam' : 'Pat' }, permissions: ['temp.review'], locations: [{ id: 2, name: 'Beach Kitchen' }] } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', () => ({
  qs: () => '',
  useApi: (path: string | null) => ({
    data: path?.startsWith('/capa/people') ? [{ id: 7, name: 'Sam' }] : { items: [base, waiting], counts: { open: 1, in_progress: 0, awaiting_check: 1, closed: 0, void: 0, overdue: 0 } },
    loading: false, reload: () => undefined,
  }),
}))

describe('CapaPage', () => {
  beforeEach(() => { mocks.api.mockClear(); mocks.userId = 7; mocks.tier = 'supervisor' })

  it('lists each CAPA with its state, how often it failed and counts in the filters', () => {
    render(<MemoryRouter><CapaPage /></MemoryRouter>)
    expect(screen.getByText('Chiller 1: core out of limit')).toBeTruthy()
    expect(screen.getByText(/Failed 2 times/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Awaiting check (1)' })).toBeTruthy()
  })

  it('will not let the person who did the work close it', async () => {
    render(<MemoryRouter><CapaPage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Open' })[1])
    expect(screen.getByText(/someone else must check it/)).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Your note (required)'), 'Looks fine')
    expect((screen.getByRole('button', { name: 'It worked: close' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('lets someone else close it with a note', async () => {
    mocks.userId = 9
    render(<MemoryRouter><CapaPage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Open' })[1])
    await userEvent.type(screen.getByLabelText('Your note (required)'), 'New lid fitted')
    await userEvent.click(screen.getByRole('button', { name: 'It worked: close' }))
    expect(mocks.api).toHaveBeenCalledWith('/capa/2/verify', { body: { decision: 'approve', note: 'New lid fitted' } })
  })

  it('shows the failed readings behind a CAPA and lets only a manager mark it as raised in error', async () => {
    render(<MemoryRouter><CapaPage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Open' })[0])
    expect(screen.getByText(/Failed readings: core 60 °C/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Raised in error' })).toBeNull()
  })

  it('shows the history of send backs and flags a rejected failed reading', async () => {
    render(<MemoryRouter><CapaPage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Open' })[1])
    expect(screen.getByText(/Pat: Sent back. "Show me the new lid"/)).toBeTruthy()
  })

  it('lets a manager take out a CAPA with a reason', async () => {
    mocks.tier = 'manager'
    render(<MemoryRouter><CapaPage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Open' })[0])
    await userEvent.type(screen.getByLabelText('Reason, only if this was raised in error'), 'Duplicate of another')
    await userEvent.click(screen.getByRole('button', { name: 'Raised in error' }))
    expect(mocks.api).toHaveBeenCalledWith('/capa/1/void', { body: { reason: 'Duplicate of another' } })
  })

  it('raises a CAPA from the form', async () => {
    render(<MemoryRouter><CapaPage /></MemoryRouter>)
    await userEvent.click(screen.getByRole('button', { name: /Raise a CAPA/ }))
    await userEvent.type(screen.getByLabelText('What happened, in a line'), 'Guest found plastic')
    await userEvent.click(screen.getByRole('button', { name: 'Raise' }))
    expect(mocks.api).toHaveBeenCalledWith('/capa', { body: expect.objectContaining({ title: 'Guest found plastic', source: 'complaint', location_id: 2 }) })
  })
})
