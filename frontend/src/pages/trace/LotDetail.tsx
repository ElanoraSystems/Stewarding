import { FileText } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { openPdf } from '@/lib/download'
import { useAuth } from '@/lib/auth'
import { fmtDate, fmtDateTime } from '@/lib/format'
import { useRun, useToast } from '@/lib/toast'
import { useApi } from '@/lib/useApi'
import { DefrostDoneModal, ThawModal } from '@/pages/trace/DefrostModals'
import { EraseLotModal } from '@/pages/trace/EraseLotModal'
import { RefreezeModal } from '@/pages/trace/RefreezeModal'
import { UndoDefrostModal } from '@/pages/trace/UndoDefrostModal'
import { UsedSomeModal } from '@/pages/trace/UsedSomeModal'
import { IssueModal } from '@/pages/trace/IssueModal'
import { EditLotModal } from '@/pages/trace/EditLotModal'
import { EditPortionModal } from '@/pages/trace/EditPortionModal'
import { LabelActions } from '@/pages/trace/LabelActions'
import { cn } from '@/lib/utils'
import { STATUS_LABEL, STATUS_TONE, type Lot, type Status, type TimelineItem, type Trace } from '@/pages/trace/types'

interface Props {
  id: number
  onOpen: (id: number) => void
  onChanged?: () => void
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt className="text-xs text-ink-muted">{label}</dt><dd className="text-sm font-medium">{children || '-'}</dd></div>
}

function Family({ title, lots, onOpen }: { title: string; lots: Lot[]; onOpen: (id: number) => void }) {
  if (lots.length === 0) return null
  return (
    <section className="space-y-1">
      <h3 className="text-sm font-semibold">{title}</h3>
      <ul className="divide-y divide-border rounded-lg border border-border">
        {lots.map((l) => (
          <li key={l.id}>
            <button type="button" className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-surface-muted" onClick={() => onOpen(l.id)}>
              <span><span className="font-medium">{l.code}</span> <span className="text-ink-muted">{l.item}{l.pack_description ? `, ${l.pack_count ?? ''} x ${l.pack_description}` : ''}</span></span>
              <Badge tone={STATUS_TONE[l.status]}>{STATUS_LABEL[l.status]}</Badge>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** The whole family drawn from the delivery down: every portion and defrosted part, siblings too, with the lot being looked at highlighted. */
export function FamilyTree({ family, currentId, onOpen, events = [] }: { family: NonNullable<Trace['family']>; currentId: number; onOpen: (id: number) => void; events?: TimelineItem[] }) {
  if (family.lots.length < 2) return null
  const byId = new Map(family.lots.map((l) => [l.id, l]))
  const kids = new Map<number, number[]>()
  for (const [parent, child] of family.links) kids.set(parent, [...(kids.get(parent) ?? []), child])
  const node = (id: number, depth: number): ReactNode => {
    const l = byId.get(id)
    if (!l || depth > 8) return null
    const here = id === currentId
    const own = events.filter((e) => e.lot_code === l.code)
    return (
      <li key={id}>
        <button type="button" aria-current={here ? 'true' : undefined} disabled={here} onClick={() => onOpen(id)}
          className={cn('flex w-full flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-sm', here ? 'border-brand bg-brand-soft' : 'border-border hover:bg-surface-muted')}>
          <span className="min-w-0"><span className="font-semibold">{l.code}</span> <span className="text-ink-muted">{l.kind === 'received' ? 'Delivery' : l.pack_description ? `${l.pack_count ?? ''} x ${l.pack_description}` : 'Portion'}</span>{here && <span className="ml-2 text-xs font-medium text-brand-deep">You are here</span>}</span>
          <span className="flex flex-wrap items-center gap-1.5"><Badge>{l.condition_label}</Badge><Badge tone={STATUS_TONE[l.status]}>{STATUS_LABEL[l.status]}</Badge></span>
        </button>
        {own.length > 0 && (
          <ol className="ml-3 mt-1 space-y-1.5 border-l-2 border-border pl-4">
            {own.map((e, n) => (
              <li key={n} className="relative text-sm">
                <span aria-hidden className={cn('absolute -left-[1.4rem] top-1.5 h-2.5 w-2.5 rounded-full ring-4 ring-surface', DOT[e.tone])} />
                <span className="font-medium">{e.title}</span> <span className="text-ink-muted">{e.detail}</span>
                <span className="block text-xs text-ink-muted">{fmtDateTime(e.at)}{e.by ? ` - ${e.by}` : ''}</span>
              </li>
            ))}
          </ol>
        )}
        {(kids.get(id) ?? []).length > 0 && <ul className="ml-4 mt-2 space-y-2 border-l-2 border-border pl-3">{(kids.get(id) ?? []).map((c) => node(c, depth + 1))}</ul>}
      </li>
    )
  }
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold">Batch tree, from the supplier to the plate</h3>
      <ul>{node(family.root_id, 0)}</ul>
    </section>
  )
}

const DOT = { neutral: 'bg-ink-muted', ok: 'bg-ok', critical: 'bg-danger' }

function Timeline({ items }: { items: TimelineItem[] }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold">Timeline from the supplier to the plate</h3>
      <ol className="space-y-3 border-l-2 border-border pl-5">
        {items.map((item, n) => (
          <li key={n} className="relative">
            <span aria-hidden className={cn('absolute -left-[1.7rem] top-1.5 h-3 w-3 rounded-full ring-4 ring-surface', DOT[item.tone])} />
            <p className="text-sm"><span className="font-semibold">{item.title}</span> <span className="text-ink-muted">{item.lot_code}</span></p>
            <p className="text-sm text-ink-muted">{item.detail}</p>
            <p className="text-xs text-ink-muted">{fmtDateTime(item.at)}{item.by ? ` - ${item.by}` : ''}</p>
          </li>
        ))}
      </ol>
    </section>
  )
}

/** One lot with where it came from, what was made from it, the checks that used it and its history. It has one main action, chosen from the lot's state, and the rest sit under More actions. */
export function LotDetail({ id, onOpen, onChanged = () => undefined }: Props) {
  const { me } = useAuth()
  const run = useRun()
  const toast = useToast()
  const [note, setNote] = useState('')
  const [editing, setEditing] = useState(false)
  const [editingPortion, setEditingPortion] = useState(false)
  const [issuing, setIssuing] = useState(false)
  const [usingSome, setUsingSome] = useState(false)
  const [erasing, setErasing] = useState(false)
  const [undoing, setUndoing] = useState(false)
  const [refreezing, setRefreezing] = useState(false)
  const [thawing, setThawing] = useState<'start' | 'finish' | null>(null)
  const navigate = useNavigate()
  const { data, reload } = useApi<Trace>(`/lots/${id}`)
  const can = (permission: string) => me?.permissions.includes(permission) ?? false
  const lot = data?.lot

  async function change(status: Status) {
    if (await run(() => api(`/lots/${id}/status`, { body: { status, note: note || null } }), 'Lot updated')) {
      setNote('')
      reload()
      onChanged()
    }
  }

  async function openPack() {
    if (await run(() => api(`/lots/${id}/open-pack`, { method: 'POST' }), 'Vacuum pack opened: the open-product limit now applies. Reprint its label')) {
      reload()
      onChanged()
    }
  }

  async function exportTrace() {
    if (!(await openPdf(`/api/lots/${id}/trace/export`))) toast('error', 'Could not make the trace')
  }

  return (
    <div>
      {!lot || !data ? <Skeleton className="h-40 w-full" /> : (
        <div className="space-y-6">
          <div>
            <h2 className="text-xl font-semibold">Lot {lot.code}</h2>
            <p className="text-sm text-ink-muted">{lot.item}{lot.location ? `, ${lot.location}` : ''}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={STATUS_TONE[lot.status]}>{STATUS_LABEL[lot.status]}</Badge>
            {lot.past_use_by && lot.status === 'active' && <Badge tone="critical">Past use-by</Badge>}
            {lot.refrozen && <Badge tone="warn">Possible refreeze</Badge>}
            <span className="text-lg font-semibold">{lot.item}</span>
          </div>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-4 sm:grid-cols-4">
            <Fact label="Type">{lot.kind === 'portion' ? 'Portions' : 'Delivery'}</Fact>
            <Fact label="Storage">{lot.condition_label}{lot.thawed_at ? ` (defrosted ${fmtDateTime(lot.thawed_at)})` : ''}</Fact>
            <Fact label="Supplier">{lot.supplier}</Fact>
            <Fact label="Supplier lot">{lot.supplier_lot}</Fact>
            <Fact label="Produced">{lot.produced_on ? fmtDate(lot.produced_on) : ''}</Fact>
            <Fact label="Expiry (supplier)">{lot.expiry_on ? fmtDate(lot.expiry_on) : ''}</Fact>
            <Fact label="Use by">{lot.use_by ? fmtDateTime(lot.use_by) : ''}{lot.use_by_limited ? ' (the supplier\'s date limits it)' : ''}</Fact>
            <Fact label={lot.kind === 'portion' ? 'Portioned' : 'Received'}>{`${fmtDateTime(lot.created_at)}${lot.created_by_name ? ` by ${lot.created_by_name}` : ''}`}</Fact>
            <Fact label="Temperature on arrival">{lot.temp_c != null ? `${lot.temp_c} C` : ''}</Fact>
            <Fact label="Quantity">{lot.qty != null ? `${lot.qty} ${lot.unit ?? ''}` : ''}</Fact>
            <Fact label="Waste">{lot.waste_qty ? `${lot.waste_qty} ${lot.unit ?? ''}` : ''}</Fact>
            <Fact label="Pack">{lot.pack_description ? `${lot.pack_count ?? ''} x ${lot.pack_description}` : ''}</Fact>
            <Fact label="Origin">{lot.origin}</Fact>
            <Fact label="Tag number">{lot.tag_number}</Fact>
            <Fact label="Location">{lot.location}</Fact>
            <Fact label="Note">{lot.note}</Fact>
          </dl>

          <div className="flex flex-wrap items-end justify-between gap-3 rounded-lg bg-surface-muted p-3">
            <LabelActions ids={[lot.id]} packs={lot.kind === 'portion' ? lot.pack_count ?? 0 : 0} />
            <Button type="button" variant="outline" onClick={exportTrace}><FileText className="h-4 w-4" aria-hidden /> Trace report (PDF)</Button>
            <Button type="button" variant="outline" onClick={() => navigate(`/traceability?tab=recall&lot=${encodeURIComponent(lot.code)}`)}>Recall trace</Button>
          </div>

          {lot.kind === 'portion' && can('lot.manage') && (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <Button type="button" variant="outline" disabled={!!data.portion_edit_blocked} onClick={() => setEditingPortion(true)}>Correct this portion</Button>
              {data.portion_edit_blocked && <span className="text-ink-muted">{data.portion_edit_blocked}.</span>}
            </div>
          )}
          {lot.condition === 'thawed' && lot.thawed_at && can('lot.manage') && (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <Button type="button" variant="outline" disabled={!!data.undo_defrost_blocked} onClick={() => setUndoing(true)}>Undo defrost</Button>
              {data.undo_defrost_blocked && <span className="text-ink-muted">{data.undo_defrost_blocked}.</span>}
            </div>
          )}
          {(data.defrost?.count ?? 0) > 1 && (
            <p role="status" className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-sm font-medium text-warn">Defrosted {data.defrost?.count} times and frozen again in between. Each defrost counts its use-by from its own start time.</p>
          )}
          {lot.condition === 'thawed' && lot.thawed_at && lot.status === 'active' && (can('lot.manage') || can('lot.split')) && (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <Button type="button" variant="outline" disabled={!!data.refreeze_blocked} onClick={() => setRefreezing(true)}>Freeze again</Button>
              {data.refreeze_blocked && <span className="text-ink-muted">{data.refreeze_blocked}.</span>}
            </div>
          )}
          {lot.kind === 'received' && (can('lot.receive') || can('lot.manage')) && (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <Button type="button" variant="outline" disabled={!data.can_edit} onClick={() => setEditing(true)}>Correct this delivery</Button>
              {!data.can_edit && data.edit_blocked && <span className="text-ink-muted">{data.edit_blocked}.</span>}
            </div>
          )}

          {(can('lot.split') || can('lot.manage')) && (
            <div className="space-y-3 rounded-lg border border-border p-3">
              <div className="flex flex-wrap items-center gap-2">
                {can('lot.split') && lot.status === 'active' && lot.condition === 'frozen' && <Button type="button" onClick={() => setThawing('start')}>Defrost this lot</Button>}
                {can('lot.split') && lot.status === 'active' && lot.thawed_at && !data.defrost?.finished_at && <Button type="button" onClick={() => setThawing('finish')}>Record defrosting finished</Button>}
                {can('lot.split') && lot.status === 'active' && lot.condition !== 'frozen' && !(lot.thawed_at && !data.defrost?.finished_at) && (
                  <Button type="button" onClick={() => navigate(`/traceability?tab=split&lot=${encodeURIComponent(lot.code)}&lot_id=${lot.id}`)}>Portion this lot</Button>
                )}
                {lot.kind === 'portion' && lot.status === 'active' && (lot.packs_left ?? 0) > 0 && <Button type="button" variant="outline" onClick={() => setUsingSome(true)}>Used some ({lot.packs_left} of {lot.pack_count} packs left)</Button>}
                {can('lot.split') && lot.status === 'active' && !(lot.thawed_at && !data.defrost?.finished_at) && <Button type="button" variant="outline" onClick={() => setIssuing(true)}>Issue to outlet</Button>}
                {lot.status !== 'active' && can('lot.manage') && <Button type="button" onClick={() => change('active')}>{lot.status === 'on_hold' ? 'Release' : 'Reopen'}</Button>}
              </div>
              <details className="text-sm">
                <summary className="min-h-10 cursor-pointer py-2 font-medium text-brand-deep">More actions</summary>
                <div className="mt-2 flex flex-wrap items-end gap-2">
                  <Input aria-label="Reason" placeholder="Reason (needed to discard or hold)" className="max-w-xs" value={note} onChange={(e) => setNote(e.target.value)} />
                  {can('lot.split') && lot.status === 'active' && lot.condition === 'vacuum_chilled' && <Button type="button" variant="outline" onClick={() => openPack()}>Open the vacuum pack</Button>}
                  {can('lot.split') && lot.status === 'active' && lot.condition === 'frozen' && <Button type="button" variant="outline" onClick={() => navigate(`/traceability?tab=split&lot=${encodeURIComponent(lot.code)}&lot_id=${lot.id}`)}>Portion this lot</Button>}
                  {lot.status === 'active' && <Button type="button" variant="outline" onClick={() => change('used_up')}>Mark used up</Button>}
                  {lot.status === 'active' && <Button type="button" variant="outline" onClick={() => change('discarded')}>Discard</Button>}
                  {can('lot.manage') && lot.status === 'active' && <Button type="button" variant="outline" onClick={() => change('on_hold')}>Put on hold</Button>}
                  {can('lot.manage') && lot.kind === 'received' && <Button type="button" variant="danger" onClick={() => setErasing(true)}>Delete this lot for good</Button>}
                </div>
              </details>
            </div>
          )}

          {data.family && data.family.lots.length > 1
            ? <FamilyTree family={data.family} currentId={lot.id} onOpen={onOpen} events={data.timeline} />
            : <><Timeline items={data.timeline} /><Family title="Came from (back toward the supplier)" lots={data.back} onOpen={onOpen} /><Family title="Made from this lot" lots={data.forward} onOpen={onOpen} /></>}
        </div>
      )}
      {thawing && lot && data.defrost && (thawing === 'start' ? <ThawModal lot={lot} limits={data.defrost.limits} left={data.balance?.left} unit={data.balance?.unit} onClose={() => setThawing(null)} onDone={() => { reload(); onChanged() }} /> : <DefrostDoneModal lot={lot} limits={data.defrost.limits} onClose={() => setThawing(null)} onDone={() => { reload(); onChanged() }} />)}
      {erasing && lot && <EraseLotModal lot={lot} portions={data?.forward.length ?? 0} checks={new Set((data?.uses_forward ?? []).map((u) => u.reading_id)).size} onClose={() => setErasing(false)} />}
      {usingSome && lot && <UsedSomeModal lot={lot} onClose={() => setUsingSome(false)} onDone={() => { reload(); onChanged() }} />}
      {issuing && lot && <IssueModal lot={lot} left={data?.balance?.left} unit={data?.balance?.unit} onClose={() => setIssuing(false)} onDone={() => { reload(); onChanged() }} />}
      {refreezing && lot && <RefreezeModal lot={lot} onClose={() => setRefreezing(false)} onDone={() => { reload(); onChanged() }} />}
      {undoing && lot && <UndoDefrostModal lot={lot} part={data?.undo_defrost_part ?? false} onClose={() => setUndoing(false)} onDone={(r) => { if (r.restored === 'quantity') navigate(`/traceability?tab=lots&lot=${encodeURIComponent(r.code)}`); reload(); onChanged() }} />}
      {editingPortion && lot && <EditPortionModal lot={lot} onClose={() => setEditingPortion(false)} onSaved={() => { reload(); onChanged() }} />}
      {editing && lot && <EditLotModal lot={lot} onClose={() => setEditing(false)} onSaved={() => { reload(); onChanged() }} />}
    </div>
  )
}
