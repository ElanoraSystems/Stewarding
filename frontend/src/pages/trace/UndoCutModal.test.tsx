import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { UndoCutModal } from './UndoCutModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: mocks.api, ApiError: class extends Error {} }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (a: () => Promise<unknown>) => { await a(); return true }, useToast: () => () => {} }))

describe('UndoCutModal', () => {
  it('needs a reason, then undoes the cut and reports where the quantity went', async () => {
    const user = userEvent.setup()
    mocks.api.mockResolvedValue({ code: 'B1', undone: 'B1-2', restored_to: 'B1' })
    const done = vi.fn()
    render(<UndoCutModal lot={{ id: 7, code: 'B1-2' } as Lot} onClose={() => {}} onDone={done} />)
    const submit = screen.getByRole('button', { name: 'Undo this cut' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    await user.type(screen.getByLabelText('Why is it undone?'), 'Wrong lot')
    await user.click(submit)
    expect(mocks.api).toHaveBeenCalledWith('/lots/7/undo-cut', { body: { reason: 'Wrong lot' } })
    expect(done).toHaveBeenCalledWith({ code: 'B1', undone: 'B1-2', restored_to: 'B1' })
  })
})
