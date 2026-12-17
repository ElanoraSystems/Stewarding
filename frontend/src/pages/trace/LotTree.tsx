import { useState } from 'react'
import { fmtDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import { buildTree, type State } from '@/pages/trace/journey'
import type { Lot, TimelineItem, Trace } from '@/pages/trace/types'

const STROKE: Record<State, string> = { frozen: 'stroke-frozen', thawed: 'stroke-warn', refrozen: 'stroke-frozen', chilled: 'stroke-ok' }
const STATE_LABEL: Record<State, string> = { frozen: 'Frozen', thawed: 'Defrosted', refrozen: 'Frozen again (possibly refrozen)', chilled: 'Chilled' }

/** The whole family as a tree that runs down the page: one column per lot, every cut a fork to the side, the line's colour the food's state. Built from the same lots and events as the stage list. */
export function LotTree({ lot, family, items, onOpen, showLog }: { lot: Lot; family?: Trace['family']; items: TimelineItem[]; onOpen: (id: number) => void; showLog: boolean }) {
  const tree = buildTree(lot, family, items, showLog)
  const [picked, setPicked] = useState<string | null>(null)
  const node = tree.nodes.find((n) => n.key === picked)
  const used = new Set<State>(tree.segments.map((s) => s.state))
  const here = tree.lanes.find((l) => l.lot.id === lot.id)
  const root = family ? family.lots.find((l) => l.id === family.root_id)?.code ?? lot.code : lot.code
  return (
    <section className="space-y-3" aria-label="Journey tree">
      <h3 className="text-sm font-semibold">Journey tree, from the supplier to the plate</h3>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-muted">
        {([...used] as State[]).map((s) => (
          <li key={s} className="flex items-center gap-1.5"><svg aria-hidden width="22" height="8"><line x1="2" y1="4" x2="20" y2="4" strokeWidth="5" strokeLinecap="round" strokeDasharray={s === 'refrozen' ? '1 7' : undefined} className={STROKE[s]} /></svg>{STATE_LABEL[s]}</li>
        ))}
      </ul>
      <div className="overflow-x-auto rounded-lg border border-border bg-surface p-2">
        <svg role="img" aria-label={`Tree for ${root}`} width={tree.width} height={tree.height} className="block max-w-none">
          {tree.forks.map((f) => (
            <g key={`${f.fromX}-${f.lotId}`}>
              <line x1={f.fromX} y1={f.y} x2={f.toX} y2={f.y} strokeWidth="2.5" className="stroke-border-strong" />
              {f.label && <text x={(f.fromX + f.toX) / 2} y={f.y - 6} textAnchor="middle" className="fill-ink-muted text-[10.5px]">{f.label}</text>}
            </g>
          ))}
          {tree.segments.map((s, n) => (
            <line key={n} x1={s.x} y1={s.y1} x2={s.x} y2={s.y2} strokeWidth="7" strokeLinecap="round" strokeDasharray={s.state === 'refrozen' ? '1 11' : undefined} className={STROKE[s.state]} />
          ))}
          {tree.lanes.map((l) => (
            <g key={l.lot.id}>
              <circle cx={l.x} cy={l.startY} r="6" className="fill-surface stroke-border-strong" strokeWidth="3" />
              <text x={l.x - 6} y={l.startY - 14} className={cn('fill-ink text-[12px] font-semibold', l.lot.id !== lot.id && 'cursor-pointer underline')} onClick={() => l.lot.id !== lot.id && onOpen(l.lot.id)}>{l.lot.code}</text>
              {l.lot.kind === 'portion' && l.lot.pack_description && <text x={l.x + 14} y={l.startY + 20} className="fill-ink-muted text-[10.5px]">{`${l.lot.pack_count ?? ''} x ${l.lot.pack_description}`.slice(0, 26)}</text>}
            </g>
          ))}
          {tree.nodes.map((n) => (
            <g key={n.key} role="button" tabIndex={0} aria-label={`${n.item.title}, ${n.item.lot_code}, ${fmtDateTime(n.item.at)}`} className="cursor-pointer outline-none" onClick={() => setPicked(n.key)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setPicked(n.key) }}>
              <title>{`${n.item.title}: ${n.item.detail}`}</title>
              <circle cx={n.x} cy={n.y} r={n.folded ? 4 : 7} className={cn('stroke-surface', picked === n.key ? 'fill-brand' : n.item.tone === 'critical' ? 'fill-danger' : n.item.tone === 'ok' ? 'fill-ok' : 'fill-ink-muted')} strokeWidth="2" />
              {!n.folded && (
                <>
                  <text x={n.x + 14} y={n.y - 1} className="fill-ink text-[11.5px] font-medium">{n.item.title}</text>
                  <text x={n.x + 14} y={n.y + 12} className="fill-ink-muted text-[10px]">{fmtDateTime(n.item.at)}</text>
                </>
              )}
            </g>
          ))}
          {here && (
            <g>
              <circle cx={here.x} cy={tree.endY} r="11" className="fill-surface stroke-brand" strokeWidth="4" />
              <text x={here.x + 18} y={tree.endY + 4} className="fill-brand-deep text-[12px] font-semibold">You are here</text>
            </g>
          )}
        </svg>
      </div>
      {node ? (
        <div role="status" className="rounded-lg border border-border bg-surface-muted p-3 text-sm">
          <p><span className="font-semibold">{node.item.title}</span> <span className="text-ink-muted">{node.item.lot_code}</span></p>
          <p>{node.item.detail}</p>
          <p className="text-xs text-ink-muted">{fmtDateTime(node.item.at)}{node.item.by ? ` - ${node.item.by}` : ''}</p>
        </div>
      ) : <p className="text-xs text-ink-muted">Tap a dot to see what happened. The steps follow the order of events, not the clock.</p>}
    </section>
  )
}
