import { FileText } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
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
import { UndoCutModal } from '@/pages/trace/UndoCutModal'
import { UndoMixModal } from '@/pages/trace/UndoMixModal'
import { UndoDefrostModal } from '@/pages/trace/UndoDefrostModal'
import { UsedSomeModal } from '@/pages/trace/UsedSomeModal'
import { IssueModal } from '@/pages/trace/IssueModal'
import { EditLotModal } from '@/pages/trace/EditLotModal'
import { EditPortionModal } from '@/pages/trace/EditPortionModal'
import { LabelActions } from '@/pages/trace/LabelActions'
import { LotHistory } from '@/pages/trace/LotHistory'
import { StatusBox } from '@/pages/trace/LotStory'
import type { Status, Trace } from '@/pages/trace/types'

export type LotSection = 'overview' | 'actions' | 'labels' | 'history'

interface Props {
  id: number
  section?: LotSection  // one part of the lot, for the lot window; left out, the whole lot is shown (its own page)
  onOpen: (id: number) => void
  onChanged?: () => void
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt className="text-xs text-ink-muted">{label}</dt><dd className="text-sm font-medium">{children || '-'}</dd></div>
}

/** One lot with where it came from, what was made from it, the checks that used it and its history. It has one main action, chosen from the lot's state, and the rest sit under More actions. */
export function LotDetail({ id, section, onOpen, onChanged = () => undefined }: Props) {
  const show = (part: LotSection) => !section || section === part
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
  const [undoingCut, setUndoingCut] = useState(false)
  const [undoingMix, setUndoingMix] = useState(false)
  const [thawing, setThawing] = useState<'start' | 'finish' | null>(null)
  const navigate = useNavigate()
  const { data, reload } = useApi<Trace>(`/lots/${id}`)
  const can = (permission: string) => me?.permissions.includes(permission) ?? false
  const canUndo = can('lot.manage') || can('lot.split')  // a butcher may correct a portion and take back a defrost or a cut
  const lot = data?.lot
  const frozen = lot?.condition === 'frozen'
  const defrosting = !!lot && lot.condition === 'thawed' && !!lot.thawed_at && !data?.defrost?.finished_at  // defrosting is under way until its time out is recorded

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
          {!section && <div>
            <h2 className="text-xl font-semibold">Lot {lot.code}</h2>
            <p className="text-sm text-ink-muted">{lot.item}{lot.location ? `, ${lot.location}` : ''}</p>
          </div>}
          {show('overview') && <StatusBox lot={lot} family={data.family} defrostCount={data.defrost?.count ?? 0} />}
          {show('overview') && <dl className="grid grid-cols-2 gap-x-4 gap-y-4 sm:grid-cols-4">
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
          </dl>}

          {show('overview') && (data.defrost?.count ?? 0) > 1 && (
            <p role="status" className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-sm font-medium text-warn">Defrosted {data.defrost?.count} times and frozen again in between. Each defrost counts its use-by from its own start time.</p>
          )}

          {show('actions') && (can('lot.split') || can('lot.manage')) && (
            <div className="space-y-4 rounded-lg border border-border p-3">
              {lot.status !== 'active' && can('lot.manage') && <Button type="button" onClick={() => change('active')}>{lot.status === 'on_hold' ? 'Release' : 'Reopen'}</Button>}
              {lot.status === 'active' && (
                <div className="space-y-1.5">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">What next</h3>
                  <div className="flex flex-wrap items-center gap-2">
                    {can('lot.split') && frozen && <Button type="button" variant="outline" onClick={() => setThawing('start')}>Defrost this lot</Button>}
                    {can('lot.split') && defrosting && <Button type="button" variant="outline" onClick={() => setThawing('finish')}>Record defrosting finished</Button>}
                    {can('lot.split') && !defrosting && <Button type="button" variant="outline" onClick={() => setIssuing(true)}>{frozen ? 'Issue to outlet (stays frozen)' : 'Issue to outlet'}</Button>}
                    {lot.condition === 'thawed' && (can('lot.manage') || can('lot.split')) && <Button type="button" variant="outline" disabled={!!data.refreeze_blocked} onClick={() => setRefreezing(true)}>Freeze again (back to the freezer)</Button>}
                    {lot.kind === 'portion' && (lot.packs_left ?? 0) > 0 && !defrosting && <Button type="button" variant="outline" onClick={() => setUsingSome(true)}>Used some ({lot.packs_left} of {lot.pack_count} packs left)</Button>}
                    {can('lot.split') && !defrosting && <Button type="button" variant="outline" onClick={() => navigate(`/traceability?tab=split&lot=${encodeURIComponent(lot.code)}&lot_id=${lot.id}`)}>Portion this lot</Button>}
                  </div>
                  {lot.condition === 'thawed' && data.refreeze_blocked && <p className="text-sm text-ink-muted">Freeze again is not possible: {data.refreeze_blocked}.</p>}
                  {defrosting && <p className="text-sm text-ink-muted">Issuing, using and portioning wait until defrosting is recorded as finished.</p>}
                </div>
              )}
              {((lot.kind === 'portion' && canUndo) || (lot.kind === 'received' && (can('lot.receive') || can('lot.manage'))) || (lot.condition === 'thawed' && lot.thawed_at && canUndo)) && (
                <div className="space-y-1.5">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Correct or undo</h3>
                  <div className="flex flex-wrap items-center gap-2">
                    {lot.kind === 'portion' && canUndo && <Button type="button" variant="outline" disabled={!!data.portion_edit_blocked} onClick={() => setEditingPortion(true)}>Correct this portion</Button>}
                    {lot.kind === 'portion' && canUndo && !data.undo_defrost_part && !data.mix_sources && <Button type="button" variant="outline" disabled={!!data.undo_cut_blocked} onClick={() => setUndoingCut(true)}>Undo this cut</Button>}
                    {canUndo && data.mix_sources && <Button type="button" variant="outline" disabled={!!data.undo_mix_blocked} onClick={() => setUndoingMix(true)}>Undo this mix</Button>}
                    {lot.kind === 'received' && (can('lot.receive') || can('lot.manage')) && <Button type="button" variant="outline" disabled={!data.can_edit || !!data.delivery_locked} onClick={() => setEditing(true)}>Correct this delivery</Button>}
                    {lot.condition === 'thawed' && lot.thawed_at && canUndo && <Button type="button" variant="outline" disabled={!!data.undo_defrost_blocked} onClick={() => setUndoing(true)}>Undo defrost</Button>}
                  </div>
                  {[lot.kind === 'portion' && canUndo ? data.portion_edit_blocked : null, lot.kind === 'portion' && canUndo && !data.undo_defrost_part && !data.mix_sources ? data.undo_cut_blocked : null, canUndo && data.mix_sources ? data.undo_mix_blocked : null, lot.kind === 'received' && data.delivery_locked ? 'A manager has locked received deliveries for butchers, so only a manager can correct this delivery' : lot.kind === 'received' && !data.can_edit ? data.edit_blocked : null, lot.condition === 'thawed' && lot.thawed_at && canUndo ? data.undo_defrost_blocked : null].filter(Boolean).map((why) => <p key={why} className="text-sm text-ink-muted">{why}.</p>)}
                </div>
              )}
              <details className="text-sm">
                <summary className="min-h-10 cursor-pointer py-2 font-medium text-brand-deep">More actions</summary>
                <div className="mt-2 flex flex-wrap items-end gap-2">
                  <Input aria-label="Reason" placeholder="Reason (needed to discard or hold)" className="max-w-xs" value={note} onChange={(e) => setNote(e.target.value)} />
                  {can('lot.split') && lot.status === 'active' && lot.condition === 'vacuum_chilled' && <Button type="button" variant="outline" onClick={() => openPack()}>Open the vacuum pack</Button>}
                  {lot.status === 'active' && <Button type="button" variant="outline" onClick={() => change('used_up')}>Mark used up</Button>}
                  {lot.status === 'active' && <Button type="button" variant="outline" onClick={() => change('discarded')}>Discard</Button>}
                  {can('lot.manage') && lot.status === 'active' && <Button type="button" variant="outline" onClick={() => change('on_hold')}>Put on hold</Button>}
                  {can('lot.manage') && lot.kind === 'received' && <Button type="button" variant="danger" onClick={() => setErasing(true)}>Delete this lot for good</Button>}
                </div>
              </details>
            </div>
          )}

          {show('labels') && <div className="flex flex-wrap items-end justify-between gap-3 rounded-lg bg-surface-muted p-3">
            <LabelActions ids={[lot.id]} packs={lot.kind === 'portion' ? lot.pack_count ?? 0 : 0} />
            <Button type="button" variant="outline" onClick={exportTrace}><FileText className="h-4 w-4" aria-hidden /> Trace report (PDF)</Button>
            <Button type="button" variant="outline" onClick={() => navigate(`/traceability?tab=recall&lot=${encodeURIComponent(lot.code)}`)}>Recall trace</Button>
          </div>}

          {show('history') && <LotHistory lot={lot} family={data.family} items={data.timeline} onOpen={onOpen} />}
        </div>
      )}
      {thawing && lot && data.defrost && (thawing === 'start' ? <ThawModal lot={lot} limits={data.defrost.limits} left={data.balance?.left} unit={data.balance?.unit} onClose={() => setThawing(null)} onDone={() => { reload(); onChanged() }} onPortion={can('lot.split') ? (d) => navigate(`/traceability?tab=split&lot=${encodeURIComponent(d.code)}&lot_id=${d.id}`) : undefined} /> : <DefrostDoneModal lot={lot} limits={data.defrost.limits} onClose={() => setThawing(null)} onDone={() => { reload(); onChanged() }} />)}
      {erasing && lot && <EraseLotModal lot={lot} portions={data?.forward.length ?? 0} checks={new Set((data?.uses_forward ?? []).map((u) => u.reading_id)).size} onClose={() => setErasing(false)} />}
      {usingSome && lot && <UsedSomeModal lot={lot} onClose={() => setUsingSome(false)} onDone={() => { reload(); onChanged() }} />}
      {issuing && lot && <IssueModal lot={lot} left={data?.balance?.left} unit={data?.balance?.unit} onClose={() => setIssuing(false)} onDone={() => { reload(); onChanged() }} />}
      {refreezing && lot && <RefreezeModal lot={lot} onClose={() => setRefreezing(false)} onDone={() => { reload(); onChanged() }} />}
      {undoingCut && lot && <UndoCutModal lot={lot} onClose={() => setUndoingCut(false)} onDone={(r) => { navigate(`/traceability?tab=lots&lot=${encodeURIComponent(r.restored_to)}`); reload(); onChanged() }} />}
      {undoingMix && lot && <UndoMixModal lot={lot} onClose={() => setUndoingMix(false)} onDone={(r) => { navigate(`/traceability?tab=lots&lot=${encodeURIComponent(r.restored[0]?.lot ?? '')}`); reload(); onChanged() }} />}
      {undoing && lot && <UndoDefrostModal lot={lot} part={data?.undo_defrost_part ?? false} onClose={() => setUndoing(false)} onDone={(r) => { if (r.restored === 'quantity') navigate(`/traceability?tab=lots&lot=${encodeURIComponent(r.code)}`); reload(); onChanged() }} />}
      {editingPortion && lot && <EditPortionModal lot={lot} onClose={() => setEditingPortion(false)} onSaved={() => { reload(); onChanged() }} />}
      {editing && lot && <EditLotModal lot={lot} onClose={() => setEditing(false)} onSaved={() => { reload(); onChanged() }} />}
    </div>
  )
}
