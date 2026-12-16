import type { Lot, TimelineItem, Trace } from '@/pages/trace/types'

/** What each view of a lot's history is built from. Both the stage list and the journey tree take their lots and events from here, so they cannot disagree. */
export interface StorySets {
  ancestors: Lot[]
  descendants: Lot[]
  before: TimelineItem[]
  own: TimelineItem[]
  later: TimelineItem[]
  made: Lot[]
  others: Lot[]
}

export function storySets(lot: Lot, family: Trace['family'] | undefined, items: TimelineItem[]): StorySets {
  const lots = family?.lots ?? [lot]
  const links = family?.links ?? []
  const byId = new Map(lots.map((l) => [l.id, l]))
  const parentOf = new Map(links.map(([p, c]) => [c, p]))
  const kidsOf = (id: number) => links.filter(([p]) => p === id).map(([, c]) => c)
  const ancestors: Lot[] = []
  for (let id = parentOf.get(lot.id), guard = 0; id !== undefined && guard < 10; id = parentOf.get(id), guard++) {
    const a = byId.get(id)
    if (a) ancestors.unshift(a)
  }
  const ancestorCodes = new Set(ancestors.map((a) => a.code))
  const down = new Set<number>()
  const walk = (id: number) => kidsOf(id).forEach((c) => { if (!down.has(c)) { down.add(c); walk(c) } })
  walk(lot.id)
  const cutAt = new Date(lot.created_at).getTime()
  const mentionsThis = (i: TimelineItem) => i.kind !== 'split' || i.detail.includes(lot.code)
  const descendants = [...down].map((id) => byId.get(id)).filter((l): l is Lot => !!l)
  return {
    ancestors,
    descendants,
    before: items.filter((i) => ancestorCodes.has(i.lot_code) && new Date(i.at).getTime() <= cutAt && mentionsThis(i)),
    own: items.filter((i) => i.lot_code === lot.code),
    later: items.filter((i) => ancestorCodes.has(i.lot_code) && new Date(i.at).getTime() > cutAt && i.kind !== 'split'),
    made: descendants,
    others: lots.filter((l) => l.id !== lot.id && !ancestorCodes.has(l.code) && !down.has(l.id)),
  }
}

export type State = 'frozen' | 'thawed' | 'refrozen' | 'chilled'

export const stateOf = (lot: Lot): State => (lot.condition === 'frozen' ? (lot.refrozen ? 'refrozen' : 'frozen') : lot.condition === 'thawed' ? 'thawed' : 'chilled')

export interface TreeNode { key: string; lotId: number; x: number; y: number; item: TimelineItem; folded: boolean }
export interface TreeSegment { lotId: number; x1: number; x2: number; y: number; state: State }
export interface TreeFork { fromY: number; toY: number; x: number; lotId: number }
export interface TreeLane { lot: Lot; y: number; startX: number }
export interface Tree { lanes: TreeLane[]; nodes: TreeNode[]; segments: TreeSegment[]; forks: TreeFork[]; width: number; height: number; endX: number }

export const STEP = 104
export const LANE = 96
const LEFT = 70
const TOP = 70

/** Lays the whole family out as a tree: one lane per lot, the delivery on top, every cut a fork at the moment it was made. Positions follow the order of events. */
export function buildTree(lot: Lot, family: Trace['family'] | undefined, items: TimelineItem[], showLog: boolean): Tree {
  const lots = family?.lots ?? [lot]
  const links = family?.links ?? []
  const byId = new Map(lots.map((l) => [l.id, l]))
  const rootId = family?.root_id ?? lot.id
  const kids = (id: number) => links.filter(([p]) => p === id).map(([, c]) => byId.get(c)).filter((l): l is Lot => !!l).sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime())
  const order: Lot[] = []
  const parent = new Map<number, number>()
  const visit = (l: Lot, depth: number) => { if (depth > 8 || order.includes(l)) return; order.push(l); for (const k of kids(l.id)) { parent.set(k.id, l.id); visit(k, depth + 1) } }
  const root = byId.get(rootId) ?? lot
  visit(root, 0)
  // events that become nodes: everything except cuts, which are forks, and log lines unless asked for
  const shown = items.filter((i) => i.kind !== 'split' && (showLog || !i.folded) && order.some((l) => l.code === i.lot_code))
  const slots: { t: number; kind: 0 | 1; lotId?: number; item?: TimelineItem; seq: number }[] = []
  order.forEach((l) => slots.push({ t: new Date(l.created_at).getTime(), kind: 0, lotId: l.id, seq: -1 }))
  shown.forEach((i, n) => slots.push({ t: new Date(i.at).getTime(), kind: 1, item: i, seq: n }))
  slots.sort((a, b) => a.t - b.t || a.kind - b.kind || a.seq - b.seq)
  const xs = new Map<string, number>()
  slots.forEach((s, n) => xs.set(s.kind === 0 ? `lot-${s.lotId}` : `ev-${s.seq}`, LEFT + n * STEP))
  const endX = LEFT + Math.max(slots.length, 1) * STEP
  const laneY = new Map(order.map((l, n) => [l.id, TOP + n * LANE]))
  const lanes: TreeLane[] = order.map((l) => ({ lot: l, y: laneY.get(l.id)!, startX: xs.get(`lot-${l.id}`)! }))
  const nodes: TreeNode[] = []
  const segments: TreeSegment[] = []
  const forks: TreeFork[] = []
  for (const l of order) {
    const y = laneY.get(l.id)!
    const x0 = xs.get(`lot-${l.id}`)!
    const mine = shown.map((item, n) => ({ item, n })).filter(({ item }) => item.lot_code === l.code)
    mine.forEach(({ item, n }) => nodes.push({ key: `ev-${n}`, lotId: l.id, x: xs.get(`ev-${n}`)!, y, item, folded: !!item.folded }))
    // state along the lane
    const own = items.filter((i) => i.lot_code === l.code)
    const flips = own.filter((i) => i.kind === 'thaw' || i.kind === 'refreeze')
    const hasThaw = flips.some((i) => i.kind === 'thaw')
    const hasRefreeze = flips.some((i) => i.kind === 'refreeze')
    let state: State = hasThaw ? 'frozen' : hasRefreeze ? 'thawed' : stateOf(l)
    const cuts: { x: number; state: State }[] = []
    flips.forEach((i) => {
      const n = shown.indexOf(i)
      const x = n >= 0 ? xs.get(`ev-${n}`)! : x0
      cuts.push({ x, state: i.kind === 'thaw' ? 'thawed' : 'refrozen' })
    })
    let at = x0
    for (const c of cuts) { if (c.x > at) segments.push({ lotId: l.id, x1: at, x2: c.x, y, state }); at = Math.max(at, c.x); state = c.state }
    const final = stateOf(l)
    segments.push({ lotId: l.id, x1: at, x2: endX, y, state: cuts.length === 0 || state !== final ? final : state })
    const p = parent.get(l.id)
    if (p !== undefined) forks.push({ fromY: laneY.get(p)!, toY: y, x: x0, lotId: l.id })
  }
  return { lanes, nodes, segments, forks, width: endX + 150, height: TOP + order.length * LANE + 30, endX }
}
