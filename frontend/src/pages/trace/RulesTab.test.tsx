import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { RulesTab } from '@/pages/trace/RulesTab'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({})) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['lot.view', 'lot.manage'] } }) }))
vi.mock('@/lib/useApi', () => ({
  useApi: () => ({ reload: vi.fn(), data: { groups: [{ key: 'meat', label: 'Meat' }], conditions: [{ key: 'chilled_raw', label: 'Chilled, raw' }, { key: 'frozen', label: 'Frozen' }],
    rules: [{ id: 1, food_group: 'meat', condition: 'chilled_raw', hours: 72, note: null }, { id: 2, food_group: 'meat', condition: 'frozen', hours: 36, note: null }], cold_chain: {} } }),
}))

describe('the shelf life table', () => {
  beforeEach(() => { mocks.api.mockClear(); localStorage.clear() })

  it('shows the hours it keeps as days, with half days, and saves what is typed back as hours', async () => {
    const user = userEvent.setup()
    render(<RulesTab />)
    expect(screen.getByText('Chilled, raw (days)')).toBeTruthy()
    expect((screen.getByLabelText('Meat, Chilled, raw, days') as HTMLInputElement).value).toBe('3')       // 72 hours
    expect((screen.getByLabelText('Meat, Frozen, days') as HTMLInputElement).value).toBe('1.5')           // 36 hours
    const box = screen.getByLabelText('Meat, Chilled, raw, days')
    await user.clear(box)
    await user.type(box, '2{Enter}')
    expect(mocks.api).toHaveBeenCalledWith('/lots/rules', { method: 'PUT', body: { food_group: 'meat', condition: 'chilled_raw', hours: 48 } })
  })

  it('leaves a rule alone when it is only looked at, and can show and enter hours instead', async () => {
    const user = userEvent.setup()
    render(<RulesTab />)
    const frozen = screen.getByLabelText('Meat, Frozen, days')
    await user.click(frozen)
    await user.tab()
    expect(mocks.api).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Hours' }))
    expect(screen.getByText('Chilled, raw (hours)')).toBeTruthy()
    expect((screen.getByLabelText('Meat, Chilled, raw, hours') as HTMLInputElement).value).toBe('72')
    const box = screen.getByLabelText('Meat, Frozen, hours')
    await user.clear(box)
    await user.type(box, '6{Enter}')
    expect(mocks.api).toHaveBeenCalledWith('/lots/rules', { method: 'PUT', body: { food_group: 'meat', condition: 'frozen', hours: 6 } })
  })
})
