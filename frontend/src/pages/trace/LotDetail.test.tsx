import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { LotDetail } from '@/pages/trace/LotDetail'

const mocks = vi.hoisted(() => ({ lot: {} as Record<string, unknown>, data: {} as Record<string, unknown> }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['lot.view', 'lot.split', 'lot.manage'] } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async () => true, useToast: () => () => undefined }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: () => null }))
vi.mock('@/lib/useApi', () => ({
  useApi: () => ({ reload: () => undefined, loading: false, error: null, data: { lot: { id: 1, code: 'B1', kind: 'received', item: 'Chicken', status: 'active', condition: 'chilled_raw', condition_label: 'Chilled', location: 'Main', created_at: '2026-12-10T08:00:00Z', thawed_at: null, past_use_by: false, ...mocks.lot }, can_edit: true, edit_blocked: null, balance: null, timeline: [], back: [], forward: [], uses_back: [], uses_forward: [], events: [], defrost: { limits: {}, finished_at: null }, ...mocks.data } }),
}))

const show = () => render(<MemoryRouter><LotDetail id={1} onOpen={() => undefined} /></MemoryRouter>)

describe('LotDetail next steps (chilled)', () => {
  it('offers Portion this lot for a chilled lot and keeps the rest under More actions', () => {
    mocks.lot = {}
    show()
    expect(screen.getAllByRole('button', { name: 'Portion this lot' })).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Defrost this lot' })).toBeNull()
    expect(screen.getByText('More actions')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Recall trace' })).toBeTruthy()
  })

  it('offers Defrost this lot for a frozen lot', () => {
    mocks.lot = { condition: 'frozen' }
    show()
    expect(screen.getAllByRole('button', { name: 'Defrost this lot' })).toHaveLength(1)
  })
})

describe('LotDetail next steps', () => {
  it('offers Issue to outlet (stays frozen), Defrost and Portion for a frozen lot', () => {
    mocks.lot = { condition: 'frozen' }
    show()
    expect(screen.getByRole('button', { name: 'Issue to outlet (stays frozen)' })).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Portion this lot' })).toHaveLength(1)
  })

  it('offers Freeze again for a defrosted lot and holds issuing until defrosting is finished', () => {
    mocks.lot = { condition: 'thawed', thawed_at: '2026-12-12T22:50:00Z' }
    show()
    expect(screen.getByRole('button', { name: /Freeze again/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Record defrosting finished' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Issue to outlet' })).toBeNull()
  })

  it('lets a manager undo the cut of a portion', () => {
    mocks.lot = { kind: 'portion', condition: 'chilled_raw', pack_count: 2, pack_description: 'Steaks' }
    show()
    expect(screen.getByRole('button', { name: 'Undo this cut' })).toBeTruthy()
  })

  it('disables Correct this delivery, with the reason, when deliveries are locked for butchers', () => {
    mocks.lot = {}
    mocks.data = { delivery_locked: true }
    show()
    expect((screen.getByRole('button', { name: 'Correct this delivery' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText(/locked received deliveries for butchers/)).toBeTruthy()
    mocks.data = {}
  })
})
