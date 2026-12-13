import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DecisionButtons } from './DecisionButtons'

describe('DecisionButtons', () => {
  it('has two separate buttons with a gap and calls the right one', async () => {
    const approve = vi.fn(), reject = vi.fn()
    render(<DecisionButtons onApprove={approve} onReject={reject} />)
    const group = screen.getByRole('button', { name: 'Approve' }).parentElement!
    expect(group.className).toMatch(/gap-3/)
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }))
    expect(reject).toHaveBeenCalledTimes(1)
    expect(approve).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(approve).toHaveBeenCalledTimes(1)
  })
  it('can rename the first button', () => {
    render(<DecisionButtons approveLabel="Review" onApprove={() => {}} onReject={() => {}} />)
    expect(screen.getByRole('button', { name: 'Review' })).toBeTruthy()
  })
})
