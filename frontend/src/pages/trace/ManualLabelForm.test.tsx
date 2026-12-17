import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ManualLabelForm } from './ManualLabelForm'

const seen = vi.hoisted(() => ({ custom: undefined as unknown }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: ({ custom }: { custom: unknown }) => { seen.custom = custom; return <p>print buttons</p> } }))

describe('ManualLabelForm', () => {
  it('waits for a food name, then offers printing a label that belongs to no lot', async () => {
    const user = userEvent.setup()
    render(<ManualLabelForm />)
    expect(screen.queryByText('print buttons')).toBeNull()
    await user.type(screen.getByLabelText('Food name'), 'Staff meal')
    await user.type(screen.getByLabelText('Storage note (optional)'), 'Keep chilled')
    await user.click(screen.getByRole('button', { name: '2 days after made' }))
    expect(screen.getByText('print buttons')).toBeTruthy()
    expect(seen.custom).toMatchObject({ item: 'Staff meal', storage: 'Keep chilled' })
    expect((seen.custom as { use_by?: string }).use_by).toBeTruthy()
  })
})
