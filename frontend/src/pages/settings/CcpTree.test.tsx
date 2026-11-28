import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CcpTree } from '@/pages/settings/CcpTree'
import { next } from '@/pages/settings/ccpQuestions'

describe('the decision tree', () => {
  it('leads each answer to the next question or a result', () => {
    expect(next(0, 'no')).toBe('not')       // no control measure: not a CCP here
    expect(next(0, 'yes')).toBe(1)
    expect(next(1, 'yes')).toBe('ccp')      // the step is designed to control it
    expect(next(1, 'no')).toBe(2)
    expect(next(2, 'no')).toBe('not')       // it cannot get worse here
    expect(next(2, 'yes')).toBe(3)
    expect(next(3, 'yes')).toBe('not')      // a later step controls it
    expect(next(3, 'no')).toBe('ccp')
  })

  it('walks the questions and offers to mark a CCP with a note of the answers', async () => {
    const onUse = vi.fn()
    render(<CcpTree step="Cooking" onUse={onUse} onClose={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: 'Yes' }))
    await userEvent.click(screen.getByRole('button', { name: 'Yes' }))
    expect(screen.getByText('This is a critical control point (CCP).')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Mark the step as CCP' }))
    expect(onUse).toHaveBeenCalledWith('CCP', 'Decision tree: Q1 yes, Q2 yes: CCP.')
  })

  it('says when a step is not a CCP and offers OPRP or leaving it', async () => {
    const onUse = vi.fn()
    render(<CcpTree step="Storage" onUse={onUse} onClose={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: 'No' }))
    expect(screen.getByText('This is not a CCP at this step.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Mark the step as OPRP' }))
    expect(onUse).toHaveBeenCalledWith('OPRP', 'Decision tree: Q1 no: not a CCP.')
  })
})
