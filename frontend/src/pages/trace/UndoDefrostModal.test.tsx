import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { UndoDefrostModal } from './UndoDefrostModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: mocks.api, ApiError: class extends Error {} }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (a: () => Promise<unknown>) => { await a(); return true }, useToast: () => () => {} }))

describe('UndoDefrostModal', () => {
  it('needs a reason, then undoes the defrost and reports the result', async () => {
    const user = userEvent.setup()
    mocks.api.mockResolvedValue({ code: 'B1', undone: 'B1', restored: 'frozen' })
    const done = vi.fn()
    render(<UndoDefrostModal lot={{ id: 7, code: 'B1' } as Lot} part={false} onClose={() => {}} onDone={done} />)
    const submit = screen.getByRole('button', { name: 'Undo defrost' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    await user.type(screen.getByLabelText('Why is it undone?'), 'Wrong lot')
    await user.click(submit)
    expect(mocks.api).toHaveBeenCalledWith('/lots/7/undo-defrost', { body: { reason: 'Wrong lot' } })
    expect(done).toHaveBeenCalledWith({ code: 'B1', undone: 'B1', restored: 'frozen' })
  })
})
