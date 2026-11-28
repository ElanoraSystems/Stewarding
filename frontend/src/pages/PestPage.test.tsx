import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { PestPage } from '@/pages/PestPage'

const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown), tier: 'supervisor' }))
const entries = [
  { id: 1, location: 'Beach Kitchen', logged_on: '2026-11-20', kind: 'sighting', pest: 'rodent', pest_label: 'Rodent', area: 'Dry store', details: 'Droppings behind the bins', action: 'Bins sealed', contractor: '', capa: 'CAPA-0003', capa_id: 3, recorded_by: 'Sam' },
  { id: 2, location: 'Beach Kitchen', logged_on: '2026-11-18', kind: 'visit', pest: 'none', pest_label: 'Nothing found', area: 'Whole kitchen', details: '', action: '', contractor: 'SafeGuard', capa: null, capa_id: null, recorded_by: 'Pat' },
]

vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { tier: mocks.tier, locations: [{ id: 2, name: 'Beach Kitchen' }] } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', () => ({ qs: () => '', useApi: () => ({ data: entries, loading: false, reload: () => undefined }) }))

const show = () => render(<MemoryRouter><PestPage /></MemoryRouter>)

describe('PestPage', () => {
  beforeEach(() => { mocks.api.mockClear(); mocks.tier = 'supervisor' })

  it('lists sightings with their CAPA and contractor visits', () => {
    show()
    expect(screen.getByText(/Rodent sighted: Dry store/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'CAPA-0003' })).toBeTruthy()
    expect(screen.getByText(/Contractor visit: Whole kitchen/)).toBeTruthy()
  })

  it('reports a sighting only once it says what was seen', async () => {
    show()
    await userEvent.click(screen.getByRole('button', { name: /Report a sighting/ }))
    await userEvent.type(screen.getByLabelText('Area'), 'Dry store')
    expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(true)
    await userEvent.type(screen.getByLabelText('Describe what you saw'), 'Droppings by the flour')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(mocks.api).toHaveBeenCalledWith('/pest', { body: expect.objectContaining({ kind: 'sighting', pest: 'rodent', area: 'Dry store', location_id: 2 }) })
  })

  it('leaves contractor visits to supervisors and managers', () => {
    mocks.tier = 'steward'
    show()
    expect(screen.queryByRole('button', { name: 'Log a contractor visit' })).toBeNull()
  })
})
