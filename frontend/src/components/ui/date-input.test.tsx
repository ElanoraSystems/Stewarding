import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { DateInput, toDisplay, toIso } from './date-input'

function Host({ withTime = false, start = '', max }: { withTime?: boolean; start?: string; max?: string }) {
  const [v, setV] = useState(start)
  return <><DateInput aria-label="when" withTime={withTime} value={v} max={max} onChange={setV} /><output>{v}</output></>
}

describe('DateInput', () => {
  it('shows an ISO value as dd/mm/yyyy', () => {
    expect(toDisplay('2026-03-02', false)).toBe('02/03/2026')
    expect(toDisplay('2026-03-02T09:05', true)).toBe('02/03/2026 09:05')
  })
  it('reads dd/mm/yyyy, not mm/dd, and refuses days that do not exist', () => {
    expect(toIso('02/03/2026', false)).toBe('2026-03-02')
    expect(toIso('31/02/2026', false)).toBe('')
    expect(toIso('13/13/2026', false)).toBe('')
    expect(toIso('02/03/2026', true)).toBe('')
    expect(toIso('2/3/2026 9:05', true)).toBe('2026-03-02T09:05')
    expect(toIso('2026-03-02T09:00', true)).toBe('2026-03-02T09:00')
  })
  it('puts in the slashes while typing and gives back an ISO value', async () => {
    const user = userEvent.setup()
    render(<Host />)
    const box = screen.getByLabelText('when') as HTMLInputElement
    await user.type(box, '02032026')
    expect(box.value).toBe('02/03/2026')
    expect(screen.getByRole('status').textContent).toBe('2026-03-02')
  })
  it('adds the space and colon for a time and marks a wrong date', async () => {
    const user = userEvent.setup()
    render(<Host withTime />)
    const box = screen.getByLabelText('when') as HTMLInputElement
    await user.type(box, '020320260905')
    expect(box.value).toBe('02/03/2026 09:05')
    await user.clear(box)
    await user.type(box, '99/99/2026 10:00')
    expect(box.validity.customError).toBe(true)
  })
  it('flags a date after the maximum', async () => {
    const user = userEvent.setup()
    render(<Host max="2026-03-01" />)
    const box = screen.getByLabelText('when') as HTMLInputElement
    await user.type(box, '02/03/2026')
    expect(box.validationMessage).toBe('This is too late')
  })
})
