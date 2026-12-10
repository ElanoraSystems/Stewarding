import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { EraseLotModal } from '@/pages/trace/EraseLotModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({ deleted: ['B1'] })) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))

describe('EraseLotModal', () => {
  it('stays locked until the lot code is typed and a reason is given, then deletes', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><EraseLotModal lot={{ id: 4, code: 'B1' } as unknown as Lot} portions={3} checks={1} onClose={() => {}} /></MemoryRouter>)
    expect(screen.getByRole('alert').textContent).toMatch(/3 lots made from it.*1 monitoring record/)
    const go = screen.getByRole('button', { name: 'Delete for good' }) as HTMLButtonElement
    expect(go.disabled).toBe(true)
    await user.type(screen.getByLabelText('Type B1 to confirm'), 'b1')
    expect(go.disabled).toBe(true)                                         // a reason is needed too
    await user.type(screen.getByLabelText('Why is it deleted?'), 'Test entry')
    await user.click(go)
    expect(mocks.api).toHaveBeenCalledWith('/lots/4/erase', { body: { confirm_code: 'b1', reason: 'Test entry' } })
  })
})
