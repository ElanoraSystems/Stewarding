import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DefrostLotPicker } from '@/components/DefrostLotPicker'
import type { LotChoice } from '@/components/LotPicker'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))

const row = (id: number, code: string, extra = {}) => ({ id, code, item: 'Veal Tenderloin', pack: null, packs: 6, qty: 12, unit: 'kg', use_by: '2027-01-21T10:00:00Z', past_use_by: false, location: 'Freezer 2', supplier_lot: null, started_at: null, blocked: null, ...extra })

function Harness() {
  const [lots, setLots] = useState<LotChoice[]>([])
  const [name, setName] = useState('')
  const [reason, setReason] = useState('')
  return <><DefrostLotPicker locationId={3} value={lots} onChange={setLots} noLot={{ name, onName: setName, reason, onReason: setReason }} /><output aria-label="state">{JSON.stringify({ lots: lots.map((l) => l.id), name, reason })}</output></>
}

describe('the Defrosting log lot picker', () => {
  beforeEach(() => {
    mocks.api.mockReset()
    mocks.api.mockImplementation(async (path: string) => (path.includes('q=1181126')
      ? { frozen: [row(1, '01181126-B')], defrosting: [row(2, '01181126-A', { started_at: '2026-12-20T09:10:00Z' })] }
      : { frozen: [row(1, '01181126-B'), row(3, '01181126-C')], defrosting: [] }))
  })

  it('lists frozen lots of the place, narrows them by typing, and chooses with a tap', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Choose 01181126-C' })).toBeTruthy()
    expect(String(mocks.api.mock.calls[0][0])).toContain('location_id=3')
    await user.type(screen.getByLabelText('Find a frozen lot'), '1181126')
    expect(await screen.findByText(/Already defrosting since/)).toBeTruthy()                       // greyed, with no Choose button
    expect(screen.queryByRole('button', { name: 'Choose 01181126-A' })).toBeNull()
    await user.click(await screen.findByRole('button', { name: 'Choose 01181126-B' }))
    expect(screen.getByLabelText('state').textContent).toContain('"lots":[1]')
    await user.click(screen.getByRole('button', { name: 'Chosen 01181126-B' }))                 // a second tap takes it back
    expect(screen.getByLabelText('state').textContent).toContain('"lots":[]')
  })

  it('records food without a lot only through the extra box, with a name and a reason', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(await screen.findByRole('button', { name: 'Not a listed lot? Record without a lot' }))
    await user.type(screen.getByLabelText('Food name'), 'Prawns')
    await user.type(screen.getByLabelText('Why is there no lot'), 'Bought in a shop')
    expect(screen.getByLabelText('state').textContent).toContain('"name":"Prawns","reason":"Bought in a shop"')
  })
})
