import { useState } from 'react'
import { fmtDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import { buildTree, type State } from '@/pages/trace/journey'
import type { Lot, TimelineItem, Trace } from '@/pages/trace/types'

const STROKE: Record<State, string> = { frozen: 'stroke-frozen', thawed: 'stroke-warn', refrozen: 'stroke-frozen', chilled: 'stroke-ok' }
const STATE_LABEL: Record<State, string> = { frozen: 'Frozen', thawed: 'Defrosted', refrozen: 'Frozen again (possibly refrozen)', chilled: 'Chilled' }

/** The whole family as a branching timeline: the delivery on top, every cut a fork, the line's colour the food's state. Built from the same lots and events as the stage list. */
export function LotTree({ lot, family, items, onOpen, showLog }: { lot: Lot; family?: Trace['family']; items: TimelineItem[]; onOpen: (id: number) => void; showLog: boolean }) {
  const tree = buildTree(lot, family, items, showLog)
  const [picked, setPicked] = useState<string | null>(null)
  const node = tree.nodes.find((n) => n.key === picked)
  const used = new Set<State>(tree.segments.map((s) => s.state))
  const here = tree.lanes.find((l) => l.lot.id === lot.id)
  return (
    <section className="space-y-3" aria-label="Journey tree">
      <h3 className="text-sm font-semibold">Journey tree, from the supplier to the plate</h3>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-muted">
        {([...used] as State[]).map((s) => (
          <li key={s} className="flex items-center gap-1.5"><svg aria-hidden width="22" height="8"><line x1="2" y1="4" x2="20" y2="4" strokeWidth="5" strokeLinecap="round" strokeDasharray={s === 'refrozen' ? '1 7' : undefined} className={STROKE[s]} /></svg>{STATE_LABEL[s]}</li>
        ))}
      </ul>
      <div className="overflow-x-auto rounded-lg border border-border bg-surface p-2">
        <svg role="img" aria-label={`Tree for ${family ? family.lots.find((l) => l.id === family.root_id)?.code ?? lot.code : lot.code}`} width={tree.width} height={tree.height} className="block max-w-none">
          {tree.forks.map((f) => (
            <path key={f.lotId} d={`M${f.x} ${f.fromY} C${f.x} ${f.fromY + (f.toY - f.fromY) * 0.7} ${f.x + 14} ${f.toY} ${f.x + 60} ${f.toY}`} fill="none" strokeWidth="2.5" className="stroke-border-strong" />
          ))}
          {tree.segments.map((s, n) => (
            <line key={n} x1={s.x1} y1={s.y} x2={s.x2} y2={s.y} strokeWidth="7" strokeLinecap="round" strokeDasharray={s.state === 'refrozen' ? '1 11' : undefined} className={STROKE[s.state]} />
          ))}
          {tree.lanes.map((l) => (
            <g key={l.lot.id}>
              <circle cx={l.startX} cy={l.y} r="6" className="fill-surface stroke-border-strong" strokeWidth="3" />
              <text x={l.startX + 10} y={l.y - 14} className={cn('fill-ink text-[12px] font-semibold', l.lot.id !== lot.id && 'cursor-pointer underline')} onClick={() => l.lot.id !== lot.id && onOpen(l.lot.id)}>
                {l.lot.code}{l.lot.kind === 'portion' && l.lot.pack_description ? ` · ${l.lot.pack_count ?? ''} x ${l.lot.pack_description}` : ''}
              </text>
            </g>
          ))}
          {tree.nodes.map((n, i) => (
            <g key={n.key} role="button" tabIndex={0} aria-label={`${n.item.title}, ${n.item.lot_code}, ${fmtDateTime(n.item.at)}`} className="cursor-pointer outline-none" onClick={() => setPicked(n.key)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setPicked(n.key) }}>
              <title>{`${n.item.title}: ${n.item.detail}`}</title>
              <circle cx={n.x} cy={n.y} r={n.folded ? 4 : 7} className={cn('stroke-surface', picked === n.key ? 'fill-brand' : n.item.tone === 'critical' ? 'fill-danger' : n.item.tone === 'ok' ? 'fill-ok' : 'fill-ink-muted')} strokeWidth="2" />
              {!n.folded && <text x={n.x} y={n.y + (i % 2 ? 36 : 22)} textAnchor="middle" className="fill-ink text-[11px]">{n.item.title}</text>}
            </g>
          ))}
          {here && (
            <g>
              <circle cx={tree.endX - 20} cy={here.y} r="11" className="fill-surface stroke-brand" strokeWidth="4" />
              <text x={tree.endX - 2} y={here.y + 4} className="fill-brand-deep text-[12px] font-semibold">You are here</text>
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
