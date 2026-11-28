import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AllergenPage } from '@/pages/AllergenPage'

const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown), perms: ['checklist.view', 'temp.review'] as string[] }))
const matrix = {
  review_days: 365,
  allergens: [{ key: 'peanuts', label: 'Peanuts' }, { key: 'milk', label: 'Milk' }, { key: 'fish', label: 'Fish' }],
  dishes: [
    { id: 1, name: 'Chicken satay', category: 'Starter', ingredients: '', allergens: { peanuts: 'contains', milk: 'may_contain' }, active: true, reviewed_on: '2026-11-01', reviewed_by: 'Sam', review_due: false },
    { id: 2, name: 'Fish pie', category: 'Main', ingredients: '', allergens: { fish: 'contains' }, active: true, reviewed_on: null, reviewed_by: '', review_due: true },
  ],
}
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: mocks.perms } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', () => ({ qs: () => '', useApi: () => ({ data: matrix, loading: false, reload: () => undefined }) }))

describe('AllergenPage', () => {
  beforeEach(() => { mocks.api.mockClear(); mocks.perms = ['checklist.view', 'temp.review'] })

  it('shows each dish against the allergens it contains or may contain, and says what is due for review', () => {
    render(<AllergenPage />)
    expect(screen.getByLabelText('Chicken satay, Peanuts: contains')).toBeTruthy()
    expect(screen.getByLabelText('Chicken satay, Milk: may contain')).toBeTruthy()
    expect(screen.getByLabelText('Fish pie, Peanuts: none')).toBeTruthy()
    expect(screen.getByText(/1 dish not checked in the last 365 days/)).toBeTruthy()
  })

  it('lets staff look dishes up but not edit them', () => {
    mocks.perms = ['checklist.view']
    render(<AllergenPage />)
    expect(screen.queryByRole('button', { name: /Add a dish/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Chicken satay' })).toBeNull()
  })

  it('adds a dish with the chosen allergens', async () => {
    render(<AllergenPage />)
    await userEvent.click(screen.getByRole('button', { name: /Add a dish/ }))
    await userEvent.type(screen.getByLabelText('Dish'), 'Pad thai')
    await userEvent.selectOptions(screen.getByLabelText('Peanuts'), 'contains')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(mocks.api).toHaveBeenCalledWith('/allergens', { body: expect.objectContaining({ name: 'Pad thai', allergens: { peanuts: 'contains' } }) })
  })
})
