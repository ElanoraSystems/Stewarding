import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { LotHistory } from '@/pages/trace/LotHistory'
import { StatusBox, lotSummary, describeUseBy } from '@/pages/trace/LotStory'
import type { Lot, TimelineItem } from '@/pages/trace/types'

const l = (id: number, code: string, kind: string, extra: Record<string, unknown> = {}) => ({ id, code, kind, status: 'active', condition: 'frozen', condition_label: 'Frozen', pack_description: kind === 'portion' ? 'Ribeye' : null, pack_count: kind === 'portion' ? 20 : null, created_at: '2026-12-15T10:58:00Z', use_by: null, past_use_by: false, thawed_at: null, refrozen: false, ...extra }) as unknown as Lot
const ev = (lot_code: string, title: string, at: string, extra: Partial<TimelineItem> = {}): TimelineItem => ({ at, kind: 'x', title, detail: 'd', lot_code, by: null, tone: 'neutral', ...extra })
const family = { root_id: 1, lots: [l(1, 'B1', 'received', { created_at: '2026-12-07T13:30:00Z' }), l(2, 'B1-1', 'portion'), l(3, 'B1-2', 'portion', { condition: 'thawed', condition_label: 'Defrosted' })], links: [[1, 2], [1, 3]] as [number, number][] }
const items = [
  ev('B1', 'Received', '2026-12-07T13:30:00Z'),
  ev('B1', 'Defrosted', '2026-12-12T22:50:00Z'),
  ev('B1', 'Split', '2026-12-12T22:52:00Z', { kind: 'split', detail: 'Split into B1-1' }),
  ev('B1', 'Split', '2026-12-15T10:58:00Z', { kind: 'split', detail: 'Split into B1-2' }),
  ev('B1', 'Time in', '2026-12-12T22:50:00Z', { folded: true }),
  ev('B1-2', 'Portioned', '2026-12-15T10:58:00Z'),
  ev('B1', 'Frozen again', '2026-12-15T12:45:00Z'),
]

describe('LotStory', () => {
  it('shows this lot apart from what came before, its siblings and the delivery\'s later events', async () => {
    const open = vi.fn()
    render(<LotHistory lot={family.lots[2]} family={family} items={items} onOpen={open} />)
    expect(screen.getByText('Before it was cut, from B1')).toBeTruthy()
    expect(screen.getByText('Received')).toBeTruthy()
    expect(screen.getAllByText('Split')).toHaveLength(1)                       // only the cut of this lot, not its sibling's
    expect(screen.getByText('Portioned').closest('div')!.textContent).toContain('This lot, B1-2')
    expect(screen.getByText('Frozen again')).toBeTruthy()                      // on the delivery, after the cut: listed with the other lots
    expect(screen.queryByText('Time in')).toBeNull()                           // log entries are folded away
    await userEvent.setup().click(screen.getByRole('button', { name: /Show the Defrosting log entries \(1\)/ }))
    expect(screen.getByText('Time in')).toBeTruthy()
    await userEvent.setup().click(screen.getByText('B1-1'))
    expect(open).toHaveBeenCalledWith(2)
  })
})

describe('StatusBox', () => {
  it('says what happened and flags a use-by that is today', () => {
    const now = new Date('2026-12-15T09:00:00Z')
    const lot = l(3, 'B1-2', 'portion', { condition: 'thawed', condition_label: 'Defrosted', thawed_at: '2026-12-12T22:50:00Z', use_by: '2026-12-15T12:50:00Z' })
    expect(describeUseBy(lot, now)?.text).toMatch(/^Use by today/)
    expect(lotSummary(lot, family, 1)).toMatch(/^20 x Ribeye cut on 15 Dec 2026.* from B1, defrosted 12 Dec 2026.*\.$/)
    render(<StatusBox lot={lot} family={family} defrostCount={1} />)
    expect(screen.getByText('Defrosted')).toBeTruthy()
  })
})

describe('LotHistory views', () => {
  it('switches to the journey tree and back, showing the same events', async () => {
    const user = userEvent.setup()
    render(<LotHistory lot={family.lots[2]} family={family} items={items} onOpen={vi.fn()} />)
    await user.click(screen.getByRole('button', { name: 'Show the journey tree' }))
    expect(screen.getByRole('region', { name: 'Journey tree' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /^Received, B1/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /^Frozen again, B1/ })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /^Portioned, B1-2/ }))
    expect(screen.getByRole('status').textContent).toContain('Portioned')
    await user.click(screen.getByRole('button', { name: 'Show the stages' }))
    expect(screen.getByLabelText('What happened to this lot')).toBeTruthy()
  })
})
