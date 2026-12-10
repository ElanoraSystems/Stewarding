import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { UsedSomeModal } from '@/pages/trace/UsedSomeModal'
import type { Lot } from '@/pages/trace/types'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({})) }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
const lot = { id: 8, code: 'B1-1', pack_count: 10, packs_used: 3, packs_left: 7, pack_description: '200 g Breast' } as unknown as Lot

describe('UsedSomeModal', () => {
  it('counts packs, refuses more than are left, and warns when it is all of them', async () => {
    const user = userEvent.setup()
    render(<UsedSomeModal lot={lot} onClose={() => {}} onDone={() => {}} />)
    const record = screen.getByRole('button', { name: 'Record' }) as HTMLButtonElement
    const input = screen.getByLabelText('How many packs were used?')
    await user.clear(input)
    await user.type(input, '8')
    expect(record.disabled).toBe(true)                                    // only 7 are left
    await user.clear(input)
    await user.type(input, '7')
    expect(screen.getByText(/moves to History/)).toBeTruthy()
    await user.clear(input)
    await user.type(input, '2')
    await user.click(record)
    expect(mocks.api).toHaveBeenCalledWith('/lots/8/use', { body: { packs: 2 } })
  })
})
