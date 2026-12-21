import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ManualLabelForm } from './ManualLabelForm'

const seen = vi.hoisted(() => ({ custom: undefined as unknown, paths: [] as string[] }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: ({ custom }: { custom: unknown }) => { seen.custom = custom; return <p>print buttons</p> } }))
vi.mock('@/lib/useApi', () => ({
  useApi: (path: string | null) => {
    if (path) seen.paths.push(path)
    const data = path === '/lots/portion-names' ? [{ id: 1, name: 'Burger patties', food_item_id: 5, food_item: 'Beef mince', active: true }]
      : path === '/lots/food-items' ? [{ id: 5, name: 'Beef mince', food_group: 'mince' }]
        : path === '/lots/rules' ? { groups: [{ key: 'poultry', label: 'Poultry' }] }
          : path?.startsWith('/lots/shelf-life-preview') ? { use_by: '2030-01-03T10:00:00Z', problem: null } : undefined
    return { data, reload: () => {} }
  },
}))

describe('ManualLabelForm', () => {
  it('works the use-by out from the shelf-life rule for the portion name and whether it is chilled or frozen', async () => {
    const user = userEvent.setup()
    render(<ManualLabelForm />)
    expect(screen.queryByText('print buttons')).toBeNull()
    await user.selectOptions(screen.getByLabelText('Food (portion name)'), '1')
    expect(screen.queryByLabelText('Food type (for the shelf life)')).toBeNull()          // the portion name already says what food it is
    await user.click(screen.getByRole('button', { name: 'Frozen' }))
    expect(await screen.findByText(/from the shelf-life rule for this food/)).toBeTruthy()
    expect(seen.paths.some((p) => p.includes('food_group=mince') && p.includes('condition=frozen'))).toBe(true)
    expect(screen.getByText('print buttons')).toBeTruthy()
    expect(seen.custom).toMatchObject({ item: 'Burger patties', storage: 'Frozen', use_by: '2030-01-03T10:00:00Z' })
  })

  it('asks for the food type when the name is typed', async () => {
    const user = userEvent.setup()
    render(<ManualLabelForm />)
    await user.selectOptions(screen.getByLabelText('Food (portion name)'), 'other')
    await user.type(screen.getByLabelText('Name'), 'Staff meal')
    await user.selectOptions(screen.getByLabelText('Food type (for the shelf life)'), 'poultry')
    expect(seen.paths.some((p) => p.includes('food_group=poultry') && p.includes('condition=chilled_raw'))).toBe(true)
    expect(seen.custom).toMatchObject({ item: 'Staff meal', storage: 'Chilled' })
  })

  it('warns "Do not refreeze" for chilled food, says when no vacuum rule is set, and has no storage note', async () => {
    const user = userEvent.setup()
    render(<ManualLabelForm />)
    await user.selectOptions(screen.getByLabelText('Food (portion name)'), '1')
    expect(screen.queryByLabelText(/Storage note/)).toBeNull()
    expect(screen.getByText(/Do not refreeze/)).toBeTruthy()
    expect(seen.custom).toMatchObject({ chilled: true })
    await user.click(screen.getByLabelText('Vacuum packed'))
    expect(await screen.findByText(/No vacuum packed shelf life is set/)).toBeTruthy()
    expect(seen.paths.some((p) => p.includes('condition=vacuum_chilled') && p.includes('vacuum_packed=true'))).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Frozen' }))
    expect(screen.queryByText(/Do not refreeze/)).toBeNull()
    expect(seen.custom).toMatchObject({ chilled: false })
  })
})
