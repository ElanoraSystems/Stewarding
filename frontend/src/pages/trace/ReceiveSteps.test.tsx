import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ReceiveLotForm } from '@/pages/trace/ReceiveLotForm'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({ id: 9, code: 'B9', item: 'Salmon fillet', status: 'active', use_by: null, supplier: 'Fresh Farms' })) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: () => null }))
vi.mock('@/components/WorkLocationSelect', () => ({ WorkLocationSelect: ({ onChange }: { onChange: (id: number) => void }) => <button type="button" onClick={() => onChange(1)}>pick place</button> }))
vi.mock('@/lib/useApi', () => ({
  useApi: (path: string) => ({ reload: vi.fn(), data: path === '/lots/food-items' ? [{ id: 2, name: 'Salmon fillet', food_group: 'seafood', group_label: 'Seafood' }] : [{ id: 1, name: 'Fresh Farms' }] }),
}))

describe('Receive food steps', () => {
  it('moves through three steps and saves only on the last one', async () => {
    const user = userEvent.setup()
    render(<ReceiveLotForm onSaved={() => {}} />)
    const next = () => screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement
    expect(next().disabled).toBe(true)
    await user.click(screen.getByText('pick place'))
    await user.click(screen.getByRole('combobox', { name: 'Food item' }))
    await user.click(screen.getByRole('option', { name: /Salmon fillet/ }))
    await user.selectOptions(screen.getByLabelText('Supplier'), '1')
    await user.type(screen.getByLabelText('Supplier lot or batch number'), 'L77')
    await user.click(next())
    expect(screen.getByLabelText('Temperature on arrival (C)')).toBeTruthy()
    await user.click(next())
    expect(screen.getByText('L77')).toBeTruthy()  // the check step lists what was entered
    expect(mocks.api).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Create lot and label' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots', { body: expect.objectContaining({ food_item_id: 2, supplier_lot: 'L77', location_id: 1 }) })
  })
})
