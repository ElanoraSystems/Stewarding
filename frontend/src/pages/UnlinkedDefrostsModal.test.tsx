import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { UnlinkedDefrostsModal } from '@/pages/UnlinkedDefrostsModal'

const mocks = vi.hoisted(() => ({ api: vi.fn(async () => ({})), data: [] as unknown[] }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', async (orig) => ({ ...(await orig<typeof import('@/lib/useApi')>()), useApi: () => ({ data: mocks.data, loading: false, reload: vi.fn() }) }))

describe('defrosting entries with no lot', () => {
  beforeEach(() => { mocks.api.mockClear(); mocks.data = [{ reading_id: 9, reference: 'veal tender', comment: 'typed', at: '2026-12-20T09:10:00Z', by: 'AA', point: 'Defrosting', location_id: 1, match: { id: 4, code: '01181126-A', item: 'Veal Tenderloin', started_at: '2026-12-20T09:12:00Z' } }] })

  it('links an entry to the suggested lot', async () => {
    const user = userEvent.setup()
    render(<UnlinkedDefrostsModal open onClose={() => {}} />)
    expect(screen.getByText(/Veal Tenderloin 01181126-A/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Link' }))
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith('/lots/unlinked-defrosts/9/link', { method: 'POST', body: { lot_id: 4 } }))
  })

  it('sets a suggestion aside with Not this and then offers to choose the lot', async () => {
    const user = userEvent.setup()
    render(<UnlinkedDefrostsModal open onClose={() => {}} />)
    await user.click(screen.getByRole('button', { name: 'Not this' }))
    expect(screen.queryByText(/Best match/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Choose the lot' })).toBeTruthy()
  })

  it('says so when everything is linked', () => {
    mocks.data = []
    render(<UnlinkedDefrostsModal open onClose={() => {}} />)
    expect(screen.getByText('Every Defrosting entry is linked to a lot.')).toBeTruthy()
  })
})
