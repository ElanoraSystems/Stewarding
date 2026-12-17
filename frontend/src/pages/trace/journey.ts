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
  const kidsOf = (id: number) => links.filter(([p]) => p === id).map(([, c]) => c)
  const up = new Set<number>()  // every lot this one came from, all the sources of a mix included
  const climb = (id: number) => links.forEach(([p, c]) => { if (c === id && !up.has(p)) { up.add(p); climb(p) } })
  climb(lot.id)
  const ancestors = [...up].map((id) => byId.get(id)).filter((l): l is Lot => !!l).sort((a, b) => a.id - b.id)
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

/** One dot on the tree. A defrost start and its finish are drawn as one dot; `items` lists every event behind it. */
export interface TreeNode { key: string; lotId: number; x: number; y: number; item: TimelineItem; items: TimelineItem[]; folded: boolean }
export interface TreeSegment { lotId: number; x: number; y1: number; y2: number; state: State }
export interface TreeFork { fromX: number; toX: number; y: number; lotId: number; label?: string }
export interface TreeLane { lot: Lot; x: number; startY: number }
export interface Tree { lanes: TreeLane[]; nodes: TreeNode[]; segments: TreeSegment[]; forks: TreeFork[]; width: number; height: number; endY: number }

export const ROW = 62
export const COLUMN = 176
const LEFT = 26
const TOP = 56

/** A defrost start and the finish that follows it become one step: "Defrosted, in -19 C, out core 3 C". */
function merged(events: TimelineItem[]): { item: TimelineItem; items: TimelineItem[] }[] {
  const out: { item: TimelineItem; items: TimelineItem[] }[] = []
  const used = new Set<TimelineItem>()
  for (const e of events) {
    if (used.has(e)) continue
    if (e.kind === 'thaw') {
      const done = events.find((d) => d.kind === 'defrosted' && !used.has(d) && new Date(d.at).getTime() >= new Date(e.at).getTime())
      const next = events.find((x) => x !== e && x.kind === 'thaw' && new Date(x.at).getTime() > new Date(e.at).getTime())
      if (done && (!next || new Date(done.at).getTime() < new Date(next.at).getTime())) {
        used.add(done)
        out.push({ item: { ...e, title: 'Defrosted', detail: `${e.detail}. ${done.detail}` }, items: [e, done] })
        continue
      }
    }
    out.push({ item: e, items: [e] })
  }
  return out
}

/** Lays the whole family out as a tree that runs down the page: one column per lot, the delivery first, every cut a fork to the side at the moment it was made. Rows follow the order of events. */
export function buildTree(lot: Lot, family: Trace['family'] | undefined, items: TimelineItem[], showLog: boolean): Tree {
  const lots = family?.lots ?? [lot]
  const links = family?.links ?? []
  const byId = new Map(lots.map((l) => [l.id, l]))
  const rootIds = family?.roots?.length ? family.roots : [family?.root_id ?? lot.id]
  const kids = (id: number) => links.filter(([p]) => p === id).map(([, c]) => byId.get(c)).filter((l): l is Lot => !!l).sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime())
  const order: Lot[] = []
  const visit = (l: Lot, depth: number) => { if (depth > 8 || order.includes(l)) return; order.push(l); for (const k of kids(l.id)) visit(k, depth + 1) }
  for (const id of rootIds) { const r = byId.get(id); if (r) visit(r, 0) }
  if (order.length === 0) visit(lot, 0)
  const columns = Math.max(order.length, 1)
  const gap = columns > 4 ? 150 : COLUMN
  const colX = new Map(order.map((l, n) => [l.id, LEFT + n * gap]))
  // the events that become dots: everything except cuts (those are forks) and log lines unless asked for; a defrost start and finish are one dot
  const perLot = new Map<number, { item: TimelineItem; items: TimelineItem[] }[]>()
  for (const l of order) perLot.set(l.id, merged(items.filter((i) => i.lot_code === l.code && i.kind !== 'split' && (showLog || !i.folded))))
  const dots: { lotId: number; item: TimelineItem; items: TimelineItem[] }[] = []
  for (const l of order) for (const d of perLot.get(l.id)!) dots.push({ lotId: l.id, ...d })
  const slots: { t: number; kind: 0 | 1; lotId: number; n: number }[] = []
  order.forEach((l) => slots.push({ t: new Date(l.created_at).getTime(), kind: 0, lotId: l.id, n: -1 }))
  dots.forEach((d, n) => slots.push({ t: new Date(d.item.at).getTime(), kind: 1, lotId: d.lotId, n }))
  slots.sort((a, b) => a.t - b.t || a.kind - b.kind || a.n - b.n)
  const ys = new Map<string, number>()
  slots.forEach((s, n) => ys.set(s.kind === 0 ? `lot-${s.lotId}` : `dot-${s.n}`, TOP + n * ROW))
  const endY = TOP + Math.max(slots.length, 1) * ROW
  const lanes: TreeLane[] = order.map((l) => ({ lot: l, x: colX.get(l.id)!, startY: ys.get(`lot-${l.id}`)! }))
  const nodes: TreeNode[] = dots.map((d, n) => ({ key: `dot-${n}`, lotId: d.lotId, x: colX.get(d.lotId)!, y: ys.get(`dot-${n}`)!, item: d.item, items: d.items, folded: !!d.item.folded }))
  const segments: TreeSegment[] = []
  const forks: TreeFork[] = []
  for (const l of order) {
    const x = colX.get(l.id)!
    const y0 = ys.get(`lot-${l.id}`)!
    // state along the lane, from the lot's own events; the last stretch is always the lot's real state now
    const flips = items.filter((i) => i.lot_code === l.code && (i.kind === 'thaw' || i.kind === 'refreeze'))
    const hasThaw = flips.some((i) => i.kind === 'thaw')
    const hasRefreeze = flips.some((i) => i.kind === 'refreeze')
    let state: State = hasThaw ? 'frozen' : hasRefreeze ? 'thawed' : stateOf(l)
    let at = y0
    for (const f of flips) {
      const dot = nodes.findIndex((n) => n.lotId === l.id && n.items.includes(f))
      const y = dot >= 0 ? nodes[dot].y : y0
      if (y > at) segments.push({ lotId: l.id, x, y1: at, y2: y, state })
      at = Math.max(at, y)
      state = f.kind === 'thaw' ? 'thawed' : 'refrozen'
    }
    const final = stateOf(l)
    segments.push({ lotId: l.id, x, y1: at, y2: endY, state: flips.length === 0 || state !== final ? final : state })
    for (const [p, c] of links) {
      if (c !== l.id || !colX.has(p)) continue
      const put = family?.amounts?.find((a) => a.parent === p && a.child === c)
      forks.push({ fromX: colX.get(p)!, toX: x, y: y0, lotId: l.id, label: put ? `${put.qty} ${put.unit ?? ''}`.trim() : undefined })  // every source of a mix joins here, with what it put in
    }
  }
  return { lanes, nodes, segments, forks, width: LEFT + (columns - 1) * gap + gap, height: endY + 56, endY }
}
