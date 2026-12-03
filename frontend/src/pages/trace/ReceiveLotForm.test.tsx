import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ReceiveLotForm } from '@/pages/trace/ReceiveLotForm'

vi.mock('@/lib/api', () => ({ api: vi.fn() }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/components/WorkLocationSelect', () => ({ WorkLocationSelect: () => null }))
vi.mock('@/lib/useApi', () => ({
  useApi: (path: string) => ({
    reload: vi.fn(),
    data: path === '/lots/food-items'
      ? [{ id: 1, name: 'Chicken breast', food_group: 'poultry', group_label: 'Poultry' }, { id: 2, name: 'Salmon fillet', food_group: 'seafood', group_label: 'Seafood' }]
      : [{ id: 1, name: 'Fresh Farms' }],
  }),
}))

describe('ReceiveLotForm', () => {
  it('finds a food item by typing part of its name', async () => {
    const user = userEvent.setup()
    render(<ReceiveLotForm onSaved={() => {}} />)
    await user.click(screen.getByRole('combobox', { name: 'Food item' }))
    await user.keyboard('salm')
    expect(screen.getByRole('option', { name: /Salmon fillet/ })).toBeTruthy()
    expect(screen.queryByRole('option', { name: /Chicken breast/ })).toBeNull()
    await user.click(screen.getByRole('option', { name: /Salmon fillet/ }))
    expect((screen.getByRole('combobox', { name: 'Food item' }) as HTMLInputElement).value).toContain('Salmon fillet')
    expect(screen.getByLabelText(/Shellfish or harvest tag number/)).toBeTruthy()
  })
})
