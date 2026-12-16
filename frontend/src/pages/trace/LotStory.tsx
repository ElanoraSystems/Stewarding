import { Badge } from '@/components/ui/badge'
import { fmtDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import { storySets } from '@/pages/trace/journey'
import { STATUS_LABEL, STATUS_TONE, type Lot, type TimelineItem, type Trace } from '@/pages/trace/types'

const DOT = { neutral: 'bg-ink-muted', ok: 'bg-ok', critical: 'bg-danger' }

/** The use-by as a short phrase: today, past, or the date. */
export function describeUseBy(lot: Lot, now = new Date()): { text: string; tone: 'critical' | 'warn' | 'neutral' } | null {
  if (!lot.use_by) return null
  const at = new Date(lot.use_by)
  if (lot.status === 'active' && (lot.past_use_by || at.getTime() < now.getTime())) return { text: `Past use-by (${fmtDateTime(lot.use_by)})`, tone: 'critical' }
  const time = at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
  if (at.toDateString() === now.toDateString()) return { text: `Use by today ${time}`, tone: 'warn' }
  return { text: `Use by ${fmtDateTime(lot.use_by)}`, tone: at.getTime() - now.getTime() < 48 * 3600000 ? 'warn' : 'neutral' }
}

/** One sentence on what has happened to the lot, built from what the page already knows. */
export function lotSummary(lot: Lot, family: Trace['family'] | undefined, defrostCount: number): string {
  const parents = family ? family.lots.filter((l) => family.links.some(([p, c]) => c === lot.id && p === l.id)) : []
  const parent = parents[0]
  const amount = (id: number) => { const a = family?.amounts?.find((x) => x.parent === id && x.child === lot.id); return a ? ` ${a.qty} ${a.unit ?? ''}`.trimEnd() : '' }
  const parts: string[] = []
  const pack = lot.pack_count ? `${lot.pack_count} x ${lot.pack_description ?? 'packs'}` : lot.pack_description ?? 'Portion'
  if (lot.kind === 'portion' && parents.length > 1) parts.push(`${pack} made in a mix on ${fmtDateTime(lot.created_at)} from ${parents.map((l) => `${l.code}${amount(l.id)}`).join(', ')}`)
  else if (lot.kind === 'portion') parts.push(`${pack} cut on ${fmtDateTime(lot.created_at)}${parent ? ` from ${parent.code}` : ''}`)
  else parts.push(`Delivered ${fmtDateTime(lot.created_at)}`)
  if (lot.thawed_at && lot.condition === 'thawed') parts.push(`defrosted ${fmtDateTime(lot.thawed_at)}`)
  if (lot.refrozen) parts.push(defrostCount > 1 ? `defrosted ${defrostCount} times and frozen again in between` : 'possibly refrozen')
  const text = parts.join(', ')
  return text.charAt(0).toUpperCase() + text.slice(1) + '.'
}

export function StatusBox({ lot, family, defrostCount }: { lot: Lot; family?: Trace['family']; defrostCount: number }) {
  const useBy = lot.status === 'active' ? describeUseBy(lot) : null
  return (
    <section aria-label="Where this lot stands" className="space-y-2 rounded-lg border border-border bg-surface-muted p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge>{lot.condition_label}</Badge>
        <Badge tone={STATUS_TONE[lot.status]}>{STATUS_LABEL[lot.status]}</Badge>
        {useBy && <Badge tone={useBy.tone === 'neutral' ? undefined : useBy.tone}>{useBy.text}</Badge>}
        {lot.refrozen && <Badge tone="warn">Possibly refrozen</Badge>}
      </div>
      <p className="text-sm font-medium">{lotSummary(lot, family, defrostCount)}</p>
    </section>
  )
}

function Steps({ items, showLog }: { items: TimelineItem[]; showLog: boolean }) {
  const shown = items.filter((i) => showLog || !i.folded)
  return (
    <ol className="space-y-2 border-l-2 border-border pl-5">
      {shown.map((e, n) => (
        <li key={n} className="relative text-sm">
          <span aria-hidden className={cn('absolute -left-[1.6rem] top-1.5 h-2.5 w-2.5 rounded-full ring-4 ring-surface', DOT[e.tone])} />
          <span className="font-medium">{e.title}</span> <span className="text-ink-muted">{e.detail}</span>
          <span className="block text-xs text-ink-muted">{fmtDateTime(e.at)}{e.by ? ` - ${e.by}` : ''}</span>
        </li>
      ))}
    </ol>
  )
}

function LotRow({ lot, onOpen, note }: { lot: Lot; onOpen: (id: number) => void; note?: string }) {
  return (
    <button type="button" onClick={() => onOpen(lot.id)} className="flex w-full flex-wrap items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 text-left text-sm hover:bg-surface-muted">
      <span className="min-w-0"><span className="font-semibold">{lot.code}</span> <span className="text-ink-muted">{lot.kind === 'received' ? 'Delivery' : lot.pack_description ? `${lot.pack_count ?? ''} x ${lot.pack_description}` : 'Portion'}{note ? `, ${note}` : ''}</span></span>
      <span className="flex flex-wrap items-center gap-1.5"><Badge>{lot.condition_label}</Badge><Badge tone={STATUS_TONE[lot.status]}>{STATUS_LABEL[lot.status]}</Badge></span>
    </button>
  )
}

/** What happened to this one lot, by stage: before it was cut, its own steps, what was made from it, and the other lots of the same delivery. */
export function LotStory({ lot, family, items, onOpen, showLog, onToggleLog }: { lot: Lot; family?: Trace['family']; items: TimelineItem[]; onOpen: (id: number) => void; showLog: boolean; onToggleLog: () => void }) {
  const { ancestors, before, own, later, made, others } = storySets(lot, family, items)
  const logCount = [...before, ...own, ...later].filter((i) => i.folded).length
  return (
    <section className="space-y-4" aria-label="What happened to this lot">
      <h3 className="text-sm font-semibold">What happened to {lot.code}</h3>
      {before.length > 0 && (
        <div className="space-y-1.5 opacity-90">
          <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Before it was cut, from {ancestors.map((a) => a.code).join(' / ')}</p>
          <Steps items={before} showLog={showLog} />
        </div>
      )}
      <div className="space-y-1.5 rounded-lg border border-brand bg-brand-soft/40 p-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">This lot, {lot.code}</p>
        <Steps items={own} showLog={showLog} />
        <p className="text-sm font-medium">Now: {lot.condition_label.toLowerCase()}{lot.use_by && lot.status === 'active' ? `, use by ${fmtDateTime(lot.use_by)}` : ''}</p>
      </div>
      {logCount > 0 && <LogToggle count={logCount} showLog={showLog} onToggle={onToggleLog} />}
      {made.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Made from this lot</p>
          <div className="space-y-1.5">{made.map((l) => <LotRow key={l.id} lot={l} onOpen={onOpen} />)}</div>
        </div>
      )}
      {(others.length > 0 || later.length > 0) && (
        <div className="space-y-1.5">
          <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Other lots from the same delivery</p>
          <div className="space-y-1.5">{others.map((l) => <LotRow key={l.id} lot={l} onOpen={onOpen} />)}</div>
          {later.length > 0 && (
            <div className="space-y-1">
              <p className="text-xs text-ink-muted">Later, on {ancestors.map((a) => a.code).join(' / ')}:</p>
              <Steps items={later} showLog={showLog} />
            </div>
          )}
        </div>
      )}
    </section>
  )
}

export function LogToggle({ count, showLog, onToggle }: { count: number; showLog: boolean; onToggle: () => void }) {
  return (
    <button type="button" aria-pressed={showLog} onClick={onToggle} className="text-sm font-medium text-brand-deep underline-offset-2 hover:underline">
      {showLog ? 'Hide the Defrosting log entries' : `Show the Defrosting log entries (${count})`}
    </button>
  )
}
