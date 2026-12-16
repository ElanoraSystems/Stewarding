import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { UndoMixModal } from './UndoMixModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: mocks.api, ApiError: class extends Error {} }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (a: () => Promise<unknown>) => { await a(); return true }, useToast: () => () => {} }))

describe('UndoMixModal', () => {
  it('needs a reason, then undoes the mix', async () => {
    const user = userEvent.setup()
    const result = { undone: 'MX-1', restored: [{ lot: 'AU-1', qty: 6, unit: 'kg', reopened: false }] }
    mocks.api.mockResolvedValue(result)
    const done = vi.fn()
    render(<UndoMixModal lot={{ id: 9, code: 'MX-1' } as Lot} onClose={() => {}} onDone={done} />)
    const submit = screen.getByRole('button', { name: 'Undo this mix' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    await user.type(screen.getByLabelText('Why is it undone?'), 'Wrong lots')
    await user.click(submit)
    expect(mocks.api).toHaveBeenCalledWith('/lots/9/undo-mix', { body: { reason: 'Wrong lots' } })
    expect(done).toHaveBeenCalledWith(result)
  })
})
