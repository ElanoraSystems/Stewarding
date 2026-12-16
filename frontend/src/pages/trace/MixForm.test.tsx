import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MixForm } from './MixForm'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: mocks.api, ApiError: class extends Error {} }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (a: () => Promise<unknown>) => { await a(); return true }, useToast: () => () => {} }))
vi.mock('@/lib/useApi', () => ({ useApi: (path: string | null) => ({ data: path === '/lots/food-items' ? [{ id: 5, name: 'Burger patty', group_label: 'Mince' }] : undefined, reload: () => {} }) }))
vi.mock('@/components/LotPicker', () => ({ LotPicker: ({ onChange }: { onChange: (l: { id: number; code: string }[]) => void }) => <button type="button" onClick={() => onChange([{ id: 1, code: 'AU-1' }, { id: 2, code: 'BR-2' }])}>pick lots</button> }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: () => <p>labels</p> }))

describe('MixForm', () => {
  it('stays disabled until two lots have amounts, then sends every source with its amount', async () => {
    const user = userEvent.setup()
    mocks.api.mockImplementation(async (path: string) => (path === '/lots/mix' ? { lot: { id: 9, code: 'MX-1', pack_count: 50, pack_description: '0.2 g burger patties', condition_label: 'Chilled, raw', use_by: null }, made_from: 'AU-1 6 kg, BR-2 4 kg' } : { lot: { item: 'Beef', condition_label: 'Chilled, raw' }, balance: { left: 20, unit: 'kg' } }))
    render(<MixForm onSaved={() => {}} />)
    const make = screen.getByRole('button', { name: 'Make the mix' }) as HTMLButtonElement
    expect(make.disabled).toBe(true)
    await user.click(screen.getByRole('button', { name: 'pick lots' }))
    await user.type(screen.getByLabelText('Amount of AU-1'), '6')
    await user.type(screen.getByLabelText('Amount of BR-2'), '4')
    await user.type(screen.getByLabelText('Pack name'), 'burger patties')
    await user.type(screen.getByLabelText('Size of each pack'), '200')
    await user.type(screen.getByLabelText('Number of packs'), '50')
    await user.type(screen.getByRole('combobox', { name: 'Food item' }), 'Burger')
    await user.click(await screen.findByText('Burger patty'))
    expect(make.disabled).toBe(false)
    await user.click(make)
    const call = mocks.api.mock.calls.find((c) => c[0] === '/lots/mix')!
    expect(call[1].body).toMatchObject({ food_item_id: 5, count: 50, size: 200, unit: 'g', condition: 'chilled_raw', sources: [{ lot_id: 1, qty: 6, finish: false }, { lot_id: 2, qty: 4, finish: false }] })
    expect(await screen.findByText(/Mix MX-1 made/)).toBeTruthy()
  })
})
