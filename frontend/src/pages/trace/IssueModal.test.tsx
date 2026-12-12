import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { IssueModal } from '@/pages/trace/IssueModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({ id: 12, code: 'F1-3', pack_description: '100 g issued to Beach Cafe', use_by: null, parent_used_up: false })) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: ({ ids }: { ids: number[] }) => <div>labels for {ids.join(',')}</div> }))
const state = vi.hoisted(() => ({ outlets: { data: [{ id: 1, name: 'Main Kitchen' }, { id: 3, name: 'Beach Cafe' }] as { id: number; name: string }[] | null, error: null as string | null } }))
vi.mock('@/lib/useApi', () => ({ useApi: () => ({ ...state.outlets, loading: false, reload: () => undefined }) }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { locations: [{ id: 1, name: 'Main Kitchen' }, { id: 2, name: 'Banquet Hall' }] } }) }))

describe('IssueModal', () => {
  it('issues part of a lot to the chosen outlet and then offers its label', async () => {
    const user = userEvent.setup()
    render(<IssueModal lot={{ id: 5, code: 'F1', location_id: 1 } as unknown as Lot} left={400} unit="g" onClose={() => {}} onDone={() => {}} />)
    const issue = screen.getByRole('button', { name: 'Issue' }) as HTMLButtonElement
    expect(issue.disabled).toBe(true)
    expect(screen.queryByRole('option', { name: 'Main Kitchen' })).toBeNull()   // not the place it is already in
    await user.selectOptions(screen.getByLabelText('Issue to'), '3')
    await user.clear(screen.getByLabelText(/How much/))
    await user.type(screen.getByLabelText(/How much/), '100')
    await user.click(issue)
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/issue', { body: { location_id: 3, qty: 100 } })
    expect(screen.getByText('labels for 12')).toBeTruthy()
  })

  it('a lot counted in packs is issued by the number of packs, and a weight can be cut into packs', async () => {
    const user = userEvent.setup()
    const packed = { id: 5, code: 'F1', location_id: 1, qty: 1000, unit: 'g', pack_count: 5 } as unknown as Lot
    const { unmount } = render(<IssueModal lot={packed} left={1000} unit="g" onClose={() => {}} onDone={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Issue to'), '3')
    await user.clear(screen.getByLabelText(/How many packs\?/))
    await user.type(screen.getByLabelText(/How many packs\?/), '2')
    await user.click(screen.getByRole('button', { name: 'Issue' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/issue', { body: { location_id: 3, packs: 2 } })
    unmount()
    mocks.api.mockClear()
    render(<IssueModal lot={{ ...packed, pack_count: 1 } as unknown as Lot} left={1000} unit="g" onClose={() => {}} onDone={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Issue to'), '3')
    await user.clear(screen.getByLabelText(/How much/))
    await user.type(screen.getByLabelText(/How much/), '600')
    await user.type(screen.getByLabelText(/Cut into packs/), '3')
    expect(screen.getByText(/3 packs of 200 g/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Issue' }))
    expect(mocks.api).toHaveBeenCalledWith('/lots/5/issue', { body: { location_id: 3, qty: 600, packs: 3 } })
  })

  it('falls back to the user\'s own locations and says so when the outlet list cannot be loaded', () => {
    state.outlets = { data: null, error: 'Not found' }
    render(<IssueModal lot={{ id: 5, code: 'F1', location_id: 1 } as unknown as Lot} left={400} unit="g" onClose={() => {}} onDone={() => {}} />)
    expect(screen.getByRole('option', { name: 'Banquet Hall' })).toBeTruthy()
    expect(screen.getByRole('status').textContent).toMatch(/could not be loaded/)
    state.outlets = { data: [{ id: 1, name: 'Main Kitchen' }, { id: 3, name: 'Beach Cafe' }], error: null }
  })
})
