import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RefreezeModal } from './RefreezeModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: mocks.api, ApiError: class extends Error {} }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (a: () => Promise<unknown>) => { await a(); return true }, useToast: () => () => {} }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: () => <div>label actions</div> }))

describe('RefreezeModal', () => {
  it('needs a reason, freezes the lot again and then offers the new label', async () => {
    const user = userEvent.setup()
    mocks.api.mockResolvedValue({})
    const done = vi.fn()
    render(<RefreezeModal lot={{ id: 7, code: 'B1', pack_count: 2 } as Lot} onClose={() => {}} onDone={done} />)
    const submit = screen.getByRole('button', { name: 'Freeze again' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    await user.type(screen.getByLabelText('Why is it frozen again?'), 'Not needed today')
    await user.click(submit)
    expect(mocks.api).toHaveBeenCalledWith('/lots/7/refreeze', { body: { reason: 'Not needed today', vacuum_packed: false } })
    expect(done).toHaveBeenCalled()
    expect(screen.getByText('label actions')).toBeTruthy()
  })
})
