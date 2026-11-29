import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { CompliancePage } from '@/pages/CompliancePage'

const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown) }))
const docs = {
  counts: { expired: 1, due_soon: 1, ok: 0, no_expiry: 0 },
  items: [
    { id: 1, subject_type: 'supplier', subject: 'Gulf Fresh Foods', kind_label: 'Food business licence', reference: 'FL-1', expires_on: '2026-10-01', days_left: -58, status: 'expired', status_label: 'Expired', notes: '' },
    { id: 2, subject_type: 'staff', subject: 'Simon', kind_label: 'Food handler card', reference: '', expires_on: '2026-12-10', days_left: 11, status: 'due_soon', status_label: 'Expires soon', notes: '' },
  ],
}
const people = { suppliers: [{ id: 5, name: 'Gulf Fresh Foods' }], staff: [{ id: 7, name: 'Simon' }], kinds: { supplier: { food_licence: 'Food business licence' }, staff: { food_handler_card: 'Food handler card' } }, symptoms: { vomiting: 'Vomiting' } }
const exclusions = { clear_hours: 48, items: [{ id: 3, employee: 'Simon', symptoms_label: 'Vomiting', started_on: '2026-11-27', note: 'Sent home', excluded: true, symptom_free_since: null, cleared_on: null, cleared_by: '', clear_note: '' }] }

vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', () => ({ qs: () => '', useApi: (path: string) => ({ data: path.startsWith('/compliance/docs') ? docs : path.startsWith('/compliance/people') ? people : exclusions, loading: false, reload: () => undefined }) }))

describe('CompliancePage', () => {
  beforeEach(() => mocks.api.mockClear())

  it('lists certificates with their status and counts the expired and expiring ones', () => {
    render(<MemoryRouter><CompliancePage /></MemoryRouter>)
    expect(screen.getByText('Gulf Fresh Foods')).toBeTruthy()
    expect(screen.getByText('Expired', { selector: 'span.font-semibold, span' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Expired (1)' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Expiring soon (1)' })).toBeTruthy()
  })

  it('adds a certificate for a supplier', async () => {
    render(<MemoryRouter><CompliancePage /></MemoryRouter>)
    await userEvent.click(screen.getByRole('button', { name: /Add a certificate/ }))
    await userEvent.selectOptions(screen.getByLabelText('Supplier'), '5')
    await userEvent.selectOptions(screen.getByLabelText('Kind of document'), 'food_licence')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(mocks.api).toHaveBeenCalledWith('/compliance/docs', { body: expect.objectContaining({ subject_type: 'supplier', subject_id: 5, kind: 'food_licence', expires_on: null }) })
  })

  it('returns an excluded person to work only with a date and a note', async () => {
    render(<MemoryRouter><CompliancePage /></MemoryRouter>)
    await userEvent.click(screen.getByRole('tab', { name: 'Illness exclusions' }))
    await userEvent.click(screen.getByRole('button', { name: 'Return to work' }))
    const clear = screen.getByRole('button', { name: 'Clear to return' }) as HTMLButtonElement
    expect(clear.disabled).toBe(true)
    await userEvent.type(screen.getByLabelText('Free of symptoms since'), '2026-11-28')
    await userEvent.type(screen.getByLabelText('Note (required)'), 'Two days clear')
    await userEvent.click(clear)
    expect(mocks.api).toHaveBeenCalledWith('/compliance/exclusions/3/return', { body: { symptom_free_since: '2026-11-28', note: 'Two days clear' } })
  })
})
