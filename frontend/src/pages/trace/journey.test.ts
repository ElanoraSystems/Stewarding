import { describe, expect, it } from 'vitest'
import { buildTree, storySets } from '@/pages/trace/journey'
import type { Lot, TimelineItem } from '@/pages/trace/types'

const l = (id: number, code: string, kind: string, extra: Record<string, unknown> = {}) => ({ id, code, kind, status: 'active', condition: 'frozen', condition_label: 'Frozen', created_at: '2026-12-15T10:58:00Z', refrozen: false, thawed_at: null, ...extra }) as unknown as Lot
const ev = (lot_code: string, title: string, at: string, kind = 'x', extra: Partial<TimelineItem> = {}): TimelineItem => ({ at, kind, title, detail: `${title} d`, lot_code, by: null, tone: 'neutral', ...extra })
const root = l(1, 'B1', 'received', { created_at: '2026-12-07T13:30:00Z', condition: 'frozen', refrozen: true })
const a = l(2, 'B1-1', 'portion', { created_at: '2026-12-12T22:52:00Z' })
const b = l(3, 'B1-2', 'portion', { condition: 'thawed', condition_label: 'Defrosted' })
const family = { root_id: 1, lots: [root, a, b], links: [[1, 2], [1, 3]] as [number, number][] }
const items = [
  ev('B1', 'Received', '2026-12-07T13:30:00Z', 'received'),
  ev('B1', 'Defrosting started', '2026-12-12T22:50:00Z', 'thaw'),
  ev('B1', 'Time in', '2026-12-12T22:50:00Z', 'check', { folded: true }),
  ev('B1', 'Defrosting finished', '2026-12-12T22:51:00Z', 'defrosted'),
  ev('B1', 'Split', '2026-12-12T22:52:00Z', 'split', { detail: 'Split into B1-1' }),
  ev('B1', 'Split', '2026-12-15T10:58:00Z', 'split', { detail: 'Split into B1-2' }),
  ev('B1-2', 'Portioned', '2026-12-15T10:58:00Z', 'portion'),
  ev('B1', 'Frozen again', '2026-12-15T12:45:00Z', 'refreeze'),
]

describe('the journey tree and the stage list', () => {
  it('draw the same events', () => {
    const sets = storySets(b, family, items)
    const inList = [...sets.before, ...sets.own, ...sets.later].filter((i) => !i.folded && i.kind !== 'split')
    const tree = buildTree(b, family, items, false)
    const inTree = tree.nodes.flatMap((n) => n.items)
    for (const i of inList) expect(inTree).toContain(i)                          // nothing the list shows is missing from the tree
    for (const i of inTree) expect(items).toContain(i)                           // and the tree shows nothing the data does not have
    expect(inTree.every((i) => !i.folded) && inTree.every((i) => i.kind !== 'split')).toBe(true)
  })

  it('draws a defrost start and its finish as one step', () => {
    const tree = buildTree(b, family, items, false)
    expect(tree.nodes.filter((n) => n.item.title === 'Defrosted' && n.items.length === 2)).toHaveLength(1)
  })

  it('shows the log lines in both when asked', () => {
    expect(buildTree(b, family, items, true).nodes.some((n) => n.item.title === 'Time in')).toBe(true)
    expect(buildTree(b, family, items, false).nodes.some((n) => n.item.title === 'Time in')).toBe(false)
  })

  it('gives each cut a fork and ends every lane in the lot\'s real state', () => {
    const tree = buildTree(b, family, items, false)
    expect(tree.lanes.map((x) => x.lot.code)).toEqual(['B1', 'B1-1', 'B1-2'])
    expect(tree.forks.map((f) => f.lotId)).toEqual([2, 3])
    const last = (id: number) => tree.segments.filter((s) => s.lotId === id).at(-1)!.state
    expect(last(1)).toBe('refrozen')   // the delivery was frozen again
    expect(last(2)).toBe('frozen')
    expect(last(3)).toBe('thawed')     // still defrosted
    expect(tree.segments.filter((s) => s.lotId === 1).map((s) => s.state)).toEqual(['frozen', 'thawed', 'refrozen'])
  })

  it('works for a lot with no family', () => {
    const tree = buildTree(root, undefined, [items[0]], false)
    expect(tree.lanes).toHaveLength(1)
    expect(tree.nodes).toHaveLength(1)
  })
})
