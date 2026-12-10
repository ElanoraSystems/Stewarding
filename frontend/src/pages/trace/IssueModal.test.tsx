import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { IssueModal } from '@/pages/trace/IssueModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({ id: 12, code: 'F1-3', pack_description: '100 g issued to Beach Cafe', use_by: null, parent_used_up: false })) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: ({ ids }: { ids: number[] }) => <div>labels for {ids.join(',')}</div> }))
vi.mock('@/lib/useApi', () => ({ useApi: () => ({ data: [{ id: 1, name: 'Main Kitchen' }, { id: 3, name: 'Beach Cafe' }], loading: false, error: null, reload: () => undefined }) }))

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
})
