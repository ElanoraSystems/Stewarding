import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { LotDetail } from '@/pages/trace/LotDetail'

const mocks = vi.hoisted(() => ({ lot: {} as Record<string, unknown> }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['lot.view', 'lot.split', 'lot.manage'] } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async () => true, useToast: () => () => undefined }))
vi.mock('@/pages/trace/LabelActions', () => ({ LabelActions: () => null }))
vi.mock('@/lib/useApi', () => ({
  useApi: () => ({ reload: () => undefined, loading: false, error: null, data: { lot: { id: 1, code: 'B1', kind: 'received', item: 'Chicken', status: 'active', condition: 'chilled_raw', condition_label: 'Chilled', location: 'Main', created_at: '2026-12-10T08:00:00Z', thawed_at: null, past_use_by: false, ...mocks.lot }, can_edit: true, edit_blocked: null, balance: null, timeline: [], back: [], forward: [], uses_back: [], uses_forward: [], events: [], defrost: { limits: {}, finished_at: null } } }),
}))

const show = () => render(<MemoryRouter><LotDetail id={1} onOpen={() => undefined} /></MemoryRouter>)

describe('LotDetail main action', () => {
  it('offers Portion this lot for a chilled lot and keeps the rest under More actions', () => {
    mocks.lot = {}
    show()
    expect(screen.getAllByRole('button', { name: 'Portion this lot' })).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Defrost this lot' })).toBeNull()
    expect(screen.getByText('More actions')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Recall trace' })).toBeTruthy()
  })

  it('offers Defrost this lot first for a frozen lot', () => {
    mocks.lot = { condition: 'frozen' }
    show()
    expect(screen.getAllByRole('button', { name: 'Defrost this lot' })).toHaveLength(1)
  })
})
