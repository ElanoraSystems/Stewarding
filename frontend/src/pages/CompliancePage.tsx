import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { DateInput } from '@/components/ui/date-input'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { fmtDate } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'

type Status = 'expired' | 'due_soon' | 'ok' | 'no_expiry'
interface Doc { id: number; subject_type: 'supplier' | 'staff'; subject: string; kind_label: string; reference: string; expires_on: string | null; days_left: number | null; status: Status; status_label: string; notes: string }
interface Docs { items: Doc[]; counts: Record<Status, number> }
interface People { suppliers: { id: number; name: string }[]; staff: { id: number; name: string }[]; kinds: Record<'supplier' | 'staff', Record<string, string>>; symptoms: Record<string, string> }
interface Exclusion { id: number; employee: string; symptoms_label: string; started_on: string; note: string; excluded: boolean; symptom_free_since: string | null; cleared_on: string | null; cleared_by: string; clear_note: string }

const TONE: Record<Status, 'critical' | 'warn' | 'ok' | 'neutral'> = { expired: 'critical', due_soon: 'warn', ok: 'ok', no_expiry: 'neutral' }
const textarea = 'w-full rounded-lg border border-border-strong bg-surface p-2 text-sm focus-visible:outline-2 focus-visible:outline-brand'

/** Certificates that expire (suppliers and staff) and who is off food handling because of illness. */
export function CompliancePage() {
  const [params] = useSearchParams()
  const [tab, setTab] = useState<'docs' | 'health'>(params.get('tab') === 'health' ? 'health' : 'docs')  // an illness alert links here with ?tab=health
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Certificates and health</h1>
      <div className="flex gap-2" role="tablist" aria-label="Certificates and health">
        <Button role="tab" aria-selected={tab === 'docs'} variant={tab === 'docs' ? 'default' : 'outline'} onClick={() => setTab('docs')}>Certificates</Button>
        <Button role="tab" aria-selected={tab === 'health'} variant={tab === 'health' ? 'default' : 'outline'} onClick={() => setTab('health')}>Illness exclusions</Button>
      </div>
      {tab === 'docs' ? <Documents /> : <Exclusions />}
    </div>
  )
}

function Documents() {
  const [type, setType] = useState('')
  const [filter, setFilter] = useState<Status | ''>('')
  const { data, loading, reload } = useApi<Docs>(`/compliance/docs${qs({ subject_type: type })}`)
  const [adding, setAdding] = useState(false)
  const run = useRun()
  const items = (data?.items ?? []).filter((d) => !filter || d.status === filter)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-sm text-ink-muted">Licences, certificates and food handler cards, with the date each runs out. You are alerted before one expires. Adding a new one of the same kind replaces the old one.</p>
        <div className="flex flex-wrap items-center gap-2">
          <Select aria-label="Whose" className="w-auto" value={type} onChange={(e) => setType(e.target.value)}><option value="">Suppliers and staff</option><option value="supplier">Suppliers</option><option value="staff">Staff</option></Select>
          <Button onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Add a certificate</Button>
        </div>
      </div>
      <div className="flex flex-wrap gap-2" role="group" aria-label="Filter">
        {([['', 'All'], ['expired', 'Expired'], ['due_soon', 'Expiring soon'], ['ok', 'In date']] as const).map(([k, label]) => (
          <Button key={k} size="sm" variant={filter === k ? 'default' : 'outline'} aria-pressed={filter === k} onClick={() => setFilter(k)}>{label}{data && k ? ` (${data.counts[k]})` : ''}</Button>
        ))}
      </div>
      {loading && !data ? <Skeleton className="h-32 w-full" /> : items.length === 0 ? <EmptyState title="No certificates here yet." hint="Add each licence, certificate and food handler card with its expiry date, and you are alerted before it runs out." /> : (
        <ul className="space-y-2">
          {items.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface p-3 text-sm">
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-2 font-semibold">{d.subject} <span className="font-normal text-ink-muted">{d.kind_label}{d.reference ? `, ${d.reference}` : ''}</span><Badge tone={TONE[d.status]}>{d.status_label}</Badge></p>
                <p className="text-ink-muted">{d.expires_on ? `${d.days_left! < 0 ? 'Expired' : 'Expires'} ${fmtDate(d.expires_on)}${d.days_left! >= 0 ? ` (${d.days_left} days)` : ''}` : 'Does not expire'}{d.notes ? `. ${d.notes}` : ''}</p>
              </div>
              <Button size="sm" variant="outline" onClick={async () => { if (await run(() => api(`/compliance/docs/${d.id}/retire`, { body: {} }), 'Removed')) reload() }}>Remove</Button>
            </li>
          ))}
        </ul>
      )}
      {adding && <AddDoc onClose={() => setAdding(false)} onSaved={() => { setAdding(false); reload() }} />}
    </div>
  )
}

function AddDoc({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const { data } = useApi<People>('/compliance/people')
  const [form, setForm] = useState({ subject_type: 'supplier' as 'supplier' | 'staff', subject_id: '', kind: '', reference: '', issued_on: '', expires_on: '', notes: '' })
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: e.target.value, ...(key === 'subject_type' ? { subject_id: '', kind: '' } : {}) }))
  const pool = form.subject_type === 'supplier' ? data?.suppliers : data?.staff
  const kinds = Object.entries(data?.kinds[form.subject_type] ?? {})
  const body = { ...form, subject_id: Number(form.subject_id), issued_on: form.issued_on || null, expires_on: form.expires_on || null }
  const save = async () => { if (await run(() => api('/compliance/docs', { body }), 'Certificate recorded')) onSaved() }
  return (
    <Modal open title="Add a certificate" onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!form.subject_id || !form.kind} onClick={save}>Save</Button></>}>
      <div className="space-y-4">
        <Field label="For"><Select value={form.subject_type} onChange={set('subject_type')}><option value="supplier">A supplier</option><option value="staff">A staff member</option></Select></Field>
        <Field label={form.subject_type === 'supplier' ? 'Supplier' : 'Employee'}><Select value={form.subject_id} onChange={set('subject_id')}><option value="">Choose</option>{(pool ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
        <Field label="Kind of document"><Select value={form.kind} onChange={set('kind')}><option value="">Choose</option>{kinds.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
        <Field label="Number or reference (optional)"><Input value={form.reference} maxLength={120} onChange={set('reference')} /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Issued (optional)"><DateInput value={form.issued_on} onChange={(v) => set('issued_on')({ target: { value: v } })} /></Field>
          <Field label="Expires (leave empty if it does not)"><DateInput value={form.expires_on} onChange={(v) => set('expires_on')({ target: { value: v } })} /></Field>
        </div>
        <Field label="Notes (optional)"><Input value={form.notes} maxLength={300} onChange={set('notes')} /></Field>
      </div>
    </Modal>
  )
}

function Exclusions() {
  const { data, loading, reload } = useApi<{ items: Exclusion[]; clear_hours: number }>('/compliance/exclusions')
  const [adding, setAdding] = useState(false)
  const [returning, setReturning] = useState<Exclusion | null>(null)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-sm text-ink-muted">Someone with vomiting, diarrhoea, fever, jaundice or an infected sore must stay off food handling. They return once symptom-free for {data?.clear_hours ?? 48} hours. Supervisors and managers are told when you record one.</p>
        <Button onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Record an illness</Button>
      </div>
      {loading && !data ? <Skeleton className="h-24 w-full" /> : (data?.items ?? []).length === 0 ? <EmptyState title="Nobody is excluded." hint="When someone has vomiting, diarrhoea, fever, jaundice or an infected sore, record it so they stay off food work until cleared." /> : (
        <ul className="space-y-2">
          {data!.items.map((x) => (
            <li key={x.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface p-3 text-sm">
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-2 font-semibold">{x.employee} <span className="font-normal text-ink-muted">{x.symptoms_label}</span><Badge tone={x.excluded ? 'critical' : 'ok'}>{x.excluded ? 'Excluded' : 'Returned'}</Badge></p>
                <p className="text-ink-muted">From {fmtDate(x.started_on)}{x.note ? `. ${x.note}` : ''}</p>
                {!x.excluded && <p className="text-ink-muted">Symptom-free since {fmtDate(x.symptom_free_since)}, back on {fmtDate(x.cleared_on)}, cleared by {x.cleared_by}: {x.clear_note}</p>}
              </div>
              {x.excluded && <Button size="sm" onClick={() => setReturning(x)}>Return to work</Button>}
            </li>
          ))}
        </ul>
      )}
      {adding && <AddExclusion onClose={() => setAdding(false)} onSaved={() => { setAdding(false); reload() }} />}
      {returning && <ReturnToWork x={returning} hours={data?.clear_hours ?? 48} onClose={() => setReturning(null)} onSaved={() => { setReturning(null); reload() }} />}
    </div>
  )
}

function AddExclusion({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const { data } = useApi<People>('/compliance/people')
  const [form, setForm] = useState({ employee_id: '', symptoms: 'vomiting', note: '' })
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: e.target.value }))
  const save = async () => { if (await run(() => api('/compliance/exclusions', { body: { ...form, employee_id: Number(form.employee_id) } }), 'Recorded and the supervisors were told')) onSaved() }
  return (
    <Modal open title="Record an illness" onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!form.employee_id} onClick={save}>Exclude from food handling</Button></>}>
      <div className="space-y-4">
        <Field label="Employee"><Select value={form.employee_id} onChange={set('employee_id')}><option value="">Choose</option>{(data?.staff ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
        <Field label="Symptoms"><Select value={form.symptoms} onChange={set('symptoms')}>{Object.entries(data?.symptoms ?? {}).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
        <Field label="Note (optional)"><textarea className={textarea} rows={2} maxLength={300} value={form.note} onChange={set('note')} /></Field>
      </div>
    </Modal>
  )
}

function ReturnToWork({ x, hours, onClose, onSaved }: { x: Exclusion; hours: number; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const [free, setFree] = useState('')
  const [note, setNote] = useState('')
  const save = async () => { if (await run(() => api(`/compliance/exclusions/${x.id}/return`, { body: { symptom_free_since: free, note: note.trim() } }), 'Back on food handling')) onSaved() }
  return (
    <Modal open title={`${x.employee}: return to work`} onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!free || note.trim().length < 5} onClick={save}>Clear to return</Button></>}>
      <div className="space-y-4">
        <p className="text-sm text-ink-muted">They can return once they have been free of symptoms for {hours} hours.</p>
        <Field label="Free of symptoms since"><DateInput value={free} onChange={(v) => setFree(v)} /></Field>
        <Field label="Note (required)"><textarea className={textarea} rows={2} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </div>
    </Modal>
  )
}
