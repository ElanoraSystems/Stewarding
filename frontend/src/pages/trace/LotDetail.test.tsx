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

describe('FamilyTree', () => {
  it('draws the delivery with its portions, marks the current lot and opens another on click', async () => {
    const { FamilyTree } = await import('@/pages/trace/LotDetail')
    const { default: userEvent } = await import('@testing-library/user-event')
    const l = (id: number, code: string, kind: string) => ({ id, code, kind, status: 'active', condition_label: 'Chilled', pack_description: kind === 'portion' ? 'Steaks' : null, pack_count: 2 })
    const open = vi.fn()
    render(<FamilyTree family={{ root_id: 1, lots: [l(1, 'B1', 'received'), l(2, 'B1-1', 'portion'), l(3, 'B1-2', 'portion')] as never, links: [[1, 2], [1, 3]] }} currentId={2} onOpen={open} />)
    expect(screen.getByText('You are here')).toBeTruthy()
    await userEvent.setup().click(screen.getByText('B1-2'))
    expect(open).toHaveBeenCalledWith(3)
  })

  it('puts each lot\'s history under its own branch', async () => {
    const { FamilyTree } = await import('@/pages/trace/LotDetail')
    const l = (id: number, code: string, kind: string) => ({ id, code, kind, status: 'active', condition_label: 'Chilled', pack_description: null, pack_count: null })
    const ev = (lot_code: string, title: string) => ({ at: '2026-12-12T10:00:00Z', kind: 'x', title, detail: 'd', lot_code, by: null, tone: 'neutral' as const })
    render(<FamilyTree family={{ root_id: 1, lots: [l(1, 'B1', 'received'), l(2, 'B1-1', 'portion')] as never, links: [[1, 2]] }} currentId={1} onOpen={vi.fn()} events={[ev('B1', 'Received'), ev('B1-1', 'Portioned')]} />)
    expect(screen.getByText('Portioned').closest('ol')!.textContent).not.toContain('Received')
    expect(screen.getByText('Received')).toBeTruthy()
  })
})
