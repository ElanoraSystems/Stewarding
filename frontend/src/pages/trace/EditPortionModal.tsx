import { TriangleAlert } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { api } from '@/lib/api'
import { fmtDateTime } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { DEFROST_METHODS } from '@/pages/trace/DefrostModals'
import { RECEIVED_CONDITIONS, type Lot } from '@/pages/trace/types'

const QTY_UNITS = ['kg', 'g', 'l', 'ml', 'pcs']

/** Corrects a portion lot, for example a storage condition chosen by mistake: its use-by is worked out again from the shelf-life rule. */
export function EditPortionModal({ lot, onClose, onSaved }: { lot: Lot; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const thawed = lot.condition === 'thawed'
  const [form, setForm] = useState({ condition: lot.condition, qty: lot.qty != null ? String(lot.qty) : '', unit: lot.unit ?? '', count: lot.pack_count != null ? String(lot.pack_count) : '', note: lot.note ?? '', reason: '', thawedAt: '', thawTemp: '', finishedAt: '', coreTemp: '', vacuum: lot.vacuum_packed ?? false, marinated: lot.marinated ?? false, method: '', methodOther: '', produced: lot.produced_on ?? '', expiry: lot.expiry_on ?? '', useBy: '' })
  const late = !thawed && form.condition === 'thawed'
  const set = (key: keyof typeof form, value: string | boolean) => setForm((f) => ({ ...f, [key]: value }))

  async function save(event: FormEvent) {
    event.preventDefault()
    const ok = await run(() => api(`/lots/${lot.id}/portion`, { method: 'PUT', body: {
      condition: form.condition, qty: form.qty !== '' ? Number(form.qty) : null, unit: form.unit || null,
      pack_count: form.count !== '' ? Number(form.count) : null, note: form.note || null, reason: form.reason, vacuum_packed: form.condition === 'frozen' && form.vacuum, marinated: form.marinated,
      ...(form.produced && form.produced !== lot.produced_on ? { produced_on: form.produced } : {}),
      ...(form.expiry && form.expiry !== lot.expiry_on ? { expiry_on: form.expiry } : {}),
      ...(form.useBy ? { use_by: new Date(form.useBy).toISOString() } : {}),
      ...(late ? { thawed_at: new Date(form.thawedAt).toISOString(), ...(form.method ? { defrost_method: form.method, ...(form.method === 'other' ? { defrost_method_other: form.methodOther } : {}) } : {}), ...(form.thawTemp !== '' ? { thaw_temp_c: Number(form.thawTemp) } : {}),
        ...(form.finishedAt ? { defrost_finished_at: new Date(form.finishedAt).toISOString(), defrost_core_temp_c: Number(form.coreTemp) } : {}) } : {}),
    } }), 'Portion corrected. Reprint its label')
    if (ok) {
      onSaved()
      onClose()
    }
  }

  return (
    <Modal open onClose={onClose} size="lg" title={`Correct portion ${lot.code}`} description="Fix a mistake made when the lot was portioned. The use-by date is worked out again from the shelf life for the new storage, and never goes past the delivery's."
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="edit-portion-form" disabled={form.reason.trim().length < 3 || (late && (!form.thawedAt || (form.finishedAt !== '' && form.coreTemp === '')))}>Save correction</Button></>}>
      <form id="edit-portion-form" onSubmit={save} className="grid gap-3 sm:grid-cols-2">
        <Field label="Storage">
          <Select value={form.condition} disabled={thawed} onChange={(e) => set('condition', e.target.value)}>
            {thawed ? <option value="thawed">Defrosted</option> : ([...RECEIVED_CONDITIONS, ['thawed', 'Defrosted earlier (late entry)']] as ReadonlyArray<readonly [string, string]>).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </Select>
        </Field>
        {late && (
          <div className="sm:col-span-2 space-y-2">
            <Field label="Method of defrosting (if known)">
              <Select value={form.method} onChange={(e) => set('method', e.target.value)}>
                <option value="">Not known</option>
                {DEFROST_METHODS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
              </Select>
            </Field>
            {form.method === 'other' && <Field label="Describe the method"><Input maxLength={30} value={form.methodOther} onChange={(e) => set('methodOther', e.target.value)} required /></Field>}
            <Field label="Time in: when did defrosting start?"><Input type="datetime-local" required value={form.thawedAt} onChange={(e) => set('thawedAt', e.target.value)} /></Field>
            <Field label="Temperature then (C), if known"><Input type="number" step="any" value={form.thawTemp} onChange={(e) => set('thawTemp', e.target.value)} /></Field>
            <Field label="Time out: when did it finish? (optional)"><Input type="datetime-local" value={form.finishedAt} onChange={(e) => set('finishedAt', e.target.value)} /></Field>
            {form.finishedAt && <Field label="Core temperature at the time out (C)"><Input type="number" step="any" required value={form.coreTemp} onChange={(e) => set('coreTemp', e.target.value)} /></Field>}
            <p className="text-sm text-muted-foreground">Use this when the portion was defrosted but the defrosting was never recorded before it was cut. The use-by counts from that time, the entry is marked as a late entry, and with a temperature it is also added to the Defrosting log.</p>
          </div>
        )}
        {form.condition === 'frozen' && (
          <p role="alert" className="flex items-start gap-2 rounded-lg border border-danger/40 bg-danger-soft p-3 text-sm sm:col-span-2">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden />
            <span><strong className="text-danger">Frozen again after defrosting is flagged as possibly refrozen.</strong> The portion keeps its defrosted limit as a ceiling for the use-by.{lot.condition !== 'frozen' && ' You are changing a chilled portion to frozen, which is refreezing.'}</span>
          </p>
        )}
        <label className="flex items-center gap-2 text-sm font-medium sm:col-span-2"><input type="checkbox" checked={form.marinated} onChange={(e) => set('marinated', e.target.checked)} /> Marinated (keeps for a shorter time when not frozen)</label>
        {form.condition === 'frozen' && (
          <label className="flex items-center gap-2 text-sm font-medium sm:col-span-2"><input type="checkbox" checked={form.vacuum} onChange={(e) => set('vacuum', e.target.checked)} /> Vacuum packed (keeps longer when frozen)</label>
        )}
        <Field label="Number of portions"><Input type="number" min={1} step={1} value={form.count} onChange={(e) => set('count', e.target.value)} /></Field>
        <Field label="Total quantity"><Input type="number" min={0} step="any" value={form.qty} onChange={(e) => set('qty', e.target.value)} /></Field>
        <Field label="Unit">
          <Select value={form.unit} onChange={(e) => set('unit', e.target.value)}>
            <option value="">Select</option>
            {QTY_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
          </Select>
        </Field>
        <Field label="Production date"><Input type="date" value={form.produced} onChange={(e) => set('produced', e.target.value)} /></Field>
        <Field label="Supplier expiry date"><Input type="date" value={form.expiry} onChange={(e) => set('expiry', e.target.value)} /></Field>
        <div className="sm:col-span-2">
          <Field label="Use-by (date and time), set by hand">
            <Input type="datetime-local" value={form.useBy} onChange={(e) => set('useBy', e.target.value)} />
          </Field>
          <p className="mt-1 text-xs text-ink-muted">Leave empty to have it worked out from the storage and the dates above. Set by hand it can shorten the date, but never go past the supplier&apos;s date or the lot it was cut from. Now: {lot.use_by ? fmtDateTime(lot.use_by) : 'not set'}.</p>
        </div>
        <div className="sm:col-span-2"><Field label="Note (optional)"><Input maxLength={500} value={form.note} onChange={(e) => set('note', e.target.value)} /></Field></div>
        <div className="sm:col-span-2"><Field label="What is being corrected and why"><Input required minLength={3} maxLength={200} value={form.reason} onChange={(e) => set('reason', e.target.value)} /></Field></div>
      </form>
    </Modal>
  )
}
