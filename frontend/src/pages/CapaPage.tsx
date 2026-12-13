import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { LocationSelect } from '@/components/LocationSelect'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { DateInput } from '@/components/ui/date-input'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { fmtDate, fmtDateTime } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'

type Status = 'open' | 'in_progress' | 'awaiting_check' | 'closed' | 'void'
export interface Capa {
  id: number; number: string; source: string; source_label: string; title: string; description: string; location_id: number | null; location: string
  severity: 'low' | 'medium' | 'high' | 'critical'; status: Status; status_label: string; overdue: boolean
  correction: string; root_cause: string; corrective: string; preventive: string
  owner_id: number | null; owner: string; due_date: string | null; occurrences: number; raised_by: string; raised_at: string
  readings: { id: number; at: string; stage: string; text: string; rejected: boolean }[]
  history: { at: string; by: string; action: string; note: string }[]
  submitted_by: string; submitted_at: string | null; verified_by: string; verified_at: string | null; verification_note: string
}
interface Listing { items: Capa[]; counts: Record<Status | 'overdue', number> }
interface Person { id: number; name: string }

const SOURCES = [['complaint', 'Customer complaint'], ['audit', 'Inspection or audit'], ['delivery', 'Delivery'], ['pest', 'Pest'], ['hygiene', 'Personal hygiene'], ['checklist', 'Checklist'], ['recall', 'Recall'], ['monitoring', 'Monitoring'], ['other', 'Other']] as const
const SEVERITIES = [['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['critical', 'Critical']] as const
const FILTERS = [['', 'All'], ['open', 'Open'], ['in_progress', 'In progress'], ['awaiting_check', 'Awaiting check'], ['closed', 'Closed'], ['void', 'Raised in error'], ['overdue', 'Overdue']] as const
const WORK = [
  ['correction', 'What was done at once', 'For example: food discarded, unit taken out of use'],
  ['root_cause', 'Why it happened', 'The reason behind it, not just what went wrong'],
  ['corrective', 'Corrective action', 'What removes that cause so this does not come back'],
  ['preventive', 'Preventive action', 'What stops the same kind of problem somewhere else'],
] as const
const tone = (s: Capa) => (s.overdue || s.severity === 'critical' ? 'critical' : s.status === 'closed' ? 'ok' : s.status === 'void' ? 'neutral' : s.status === 'awaiting_check' || s.severity === 'high' ? 'warn' : 'neutral') as 'critical' | 'ok' | 'warn' | 'neutral'
const live = (c: Capa) => c.status === 'open' || c.status === 'in_progress' || c.status === 'awaiting_check'
const textarea = 'w-full rounded-lg border border-border-strong bg-surface p-2 text-sm focus-visible:outline-2 focus-visible:outline-brand'

/** Every problem that needed putting right: what was done at once, why it happened, what stops it coming back, and a second person's check that it worked. */
export function CapaPage() {
  const [locationId, setLocationId] = useState<number | null>(null)
  const [filter, setFilter] = useState('')
  const { data, loading, reload } = useApi<Listing>(`/capa${qs({ location_id: locationId, ...(filter === 'overdue' ? { overdue: 'true' } : filter ? { status_filter: filter } : {}) })}`)
  const [raising, setRaising] = useState(false)
  const [params] = useSearchParams()
  const [openId, setOpenId] = useState<number | null>(Number(params.get('open')) || null)  // a reading links here with ?open=
  const counts = data?.counts
  const items = data?.items ?? []
  const opened = items.find((c) => c.id === openId) ?? null

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">CAPA log</h1>
        <div className="flex flex-wrap items-center gap-2">
          <LocationSelect value={locationId} onChange={setLocationId} allowAll />
          <Button onClick={() => setRaising(true)}><Plus className="h-4 w-4" /> Raise a CAPA</Button>
        </div>
      </div>
      <p className="text-sm text-ink-muted">A CAPA is a problem that needs putting right for good. Failures of a critical control point, and points that keep failing, open one on their own. Anything else, such as a complaint or an inspector's finding, is raised here.</p>

      <div className="flex flex-wrap gap-2" role="group" aria-label="Filter">
        {FILTERS.map(([key, label]) => {
          const n = counts ? (key === '' ? counts.open + counts.in_progress + counts.awaiting_check + counts.closed + counts.void : counts[key]) : null
          return <Button key={key} size="sm" variant={filter === key ? 'default' : 'outline'} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}{n !== null ? ` (${n})` : ''}</Button>
        })}
      </div>

      {loading && !data ? <Skeleton className="h-32 w-full" /> : items.length === 0 ? (
        <EmptyState title="Nothing here." hint="A CAPA appears on its own when a critical control point fails or a sighting is logged, or you can raise one yourself." />
      ) : (
        <ul className="space-y-3">
          {items.map((c) => (
            <li key={c.id} className="rounded-xl border border-border bg-surface p-4 text-sm">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2 text-base font-semibold">
                    <span className="text-xs font-normal text-ink-muted">{c.number}</span> {c.title}
                    <Badge tone={tone(c)}>{c.overdue ? 'Overdue' : c.status_label}</Badge>
                    <Badge tone={c.severity === 'critical' ? 'critical' : c.severity === 'high' ? 'warn' : 'neutral'}>{c.severity[0].toUpperCase() + c.severity.slice(1)}</Badge>
                  </p>
                  <p className="mt-1 text-ink-muted">{c.source_label}{c.location ? `, ${c.location}` : ''}. Raised {fmtDateTime(c.raised_at)} by {c.raised_by}.{c.occurrences > 1 ? ` Failed ${c.occurrences} times.` : ''}</p>
                  <p className="text-ink-muted">Owner: {c.owner || 'not assigned'}{c.due_date ? `. Due ${fmtDate(c.due_date)}` : ''}.</p>
                  {live(c) && c.readings.some((r) => r.rejected) && <p className="mt-1 text-danger">A failed reading behind this was rejected as a recording mistake. If it was not a real failure, a manager can mark this as raised in error.</p>}
                  {c.status === 'in_progress' && c.verification_note && <p className="mt-1 text-danger">Sent back: {c.verification_note}</p>}
                  {c.status === 'void' && <p className="mt-1 text-ink-muted">Raised in error, taken out by {c.verified_by}: {c.verification_note}</p>}
                  {c.status === 'closed' && <p className="mt-1 text-ink-muted">Checked by {c.verified_by} on {fmtDateTime(c.verified_at)}: {c.verification_note}</p>}
                </div>
                <Button size="sm" variant="outline" onClick={() => setOpenId(c.id)}>{c.status === 'closed' || c.status === 'void' ? 'View' : 'Open'}</Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {raising && <RaiseCapa locationId={locationId} onClose={() => setRaising(false)} onSaved={() => { setRaising(false); reload() }} />}
      {opened && <CapaDetail capa={opened} onClose={() => setOpenId(null)} onChanged={reload} />}
    </div>
  )
}

function RaiseCapa({ locationId, onClose, onSaved }: { locationId: number | null; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const { me } = useAuth()
  const [form, setForm] = useState({ source: 'complaint', title: '', description: '', severity: 'medium', location_id: locationId ?? me?.locations[0]?.id ?? 0 })
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: key === 'location_id' ? Number(e.target.value) : e.target.value }))
  const save = async () => { if (await run(() => api('/capa', { body: form }), 'CAPA raised')) onSaved() }
  return (
    <Modal open title="Raise a CAPA" onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={form.title.trim().length < 3 || !form.location_id} onClick={save}>Raise</Button></>}>
      <div className="space-y-4">
        <Field label="What kind of problem?"><Select value={form.source} onChange={set('source')}>{SOURCES.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
        <Field label="Where?"><Select value={form.location_id} onChange={set('location_id')}>{(me?.locations ?? []).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Field>
        <Field label="What happened, in a line"><Input value={form.title} maxLength={200} onChange={set('title')} placeholder="Guest found plastic in the soup" /></Field>
        <Field label="Details (optional)"><textarea className={textarea} rows={3} maxLength={2000} value={form.description} onChange={set('description')} /></Field>
        <Field label="How serious?"><Select value={form.severity} onChange={set('severity')}>{SEVERITIES.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
      </div>
    </Modal>
  )
}

function CapaDetail({ capa, onClose, onChanged }: { capa: Capa; onClose: () => void; onChanged: () => void }) {
  const run = useRun()
  const { me } = useAuth()
  const { data: people } = useApi<Person[]>('/capa/people')
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [note, setNote] = useState('')
  const value = (key: keyof Capa) => draft[key] ?? String(capa[key] ?? '')
  const editable = capa.status === 'open' || capa.status === 'in_progress'
  const mine = capa.owner_id === me?.id || capa.submitted_by === me?.employee?.name
  const changed = Object.keys(draft).length > 0
  const set = (key: string) => (e: { target: { value: string } }) => setDraft((d) => ({ ...d, [key]: e.target.value }))
  const body = () => Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, k === 'owner_id' ? (v ? Number(v) : null) : k === 'due_date' ? (v || null) : v]))
  const after = async (action: () => Promise<unknown>, done: string) => { if (await run(action, done)) { setDraft({}); setNote(''); onChanged(); onClose() } }
  const save = () => after(() => api(`/capa/${capa.id}`, { method: 'PUT', body: body() }), 'Saved')
  const submit = () => after(async () => { if (changed) await api(`/capa/${capa.id}`, { method: 'PUT', body: body() }); await api(`/capa/${capa.id}/submit`, { body: {} }) }, 'Sent for checking')
  const isManager = me?.tier === 'manager'
  const voidIt = () => after(() => api(`/capa/${capa.id}/void`, { body: { reason: note.trim() } }), 'Marked as raised in error')
  const decide = (decision: 'approve' | 'reject') => after(() => api(`/capa/${capa.id}/verify`, { body: { decision, note: note.trim() } }), decision === 'approve' ? 'CAPA closed' : 'Sent back')

  return (
    <Modal open wide title={`${capa.number}: ${capa.title}`} onClose={onClose}
      footer={<>
        <Button variant="outline" onClick={onClose}>Close</Button>
        {isManager && (editable || capa.status === 'awaiting_check') && <Button variant="outline" disabled={note.trim().length < 5} onClick={voidIt}>Raised in error</Button>}
        {editable && <Button variant="outline" disabled={!changed} onClick={save}>Save</Button>}
        {editable && <Button onClick={submit}>Send for checking</Button>}
        {capa.status === 'awaiting_check' && <Button variant="outline" disabled={note.trim().length < 5 || mine} onClick={() => decide('reject')}>Send back</Button>}
        {capa.status === 'awaiting_check' && <Button disabled={note.trim().length < 5 || mine} onClick={() => decide('approve')}>It worked: close</Button>}
      </>}>
      <div className="space-y-4">
        {capa.description && <p className="text-sm text-ink-muted">{capa.description}</p>}
        {capa.readings.length > 0 && (
          <p className="text-sm text-ink-muted">Failed readings: {capa.readings.map((r) => `${r.stage} ${r.text} at ${fmtDateTime(r.at)}${r.rejected ? ' (rejected as a recording mistake)' : ''}`).join('; ')}</p>
        )}
        {capa.status === 'void' && <p className="text-sm text-ink-muted">Raised in error: {capa.verification_note}</p>}
        {capa.history.length > 0 && (
          <div className="text-sm">
            <p className="font-medium">History</p>
            <ul className="mt-1 space-y-1 text-ink-muted">
              {capa.history.map((h, i) => <li key={i}>{fmtDateTime(h.at)}, {h.by}: {h.action}{h.note ? `. "${h.note}"` : ''}</li>)}
            </ul>
          </div>
        )}
        {editable && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Owner"><Select value={value('owner_id')} onChange={set('owner_id')}><option value="">Not assigned</option>{(people ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
            <Field label="Due"><DateInput value={value('due_date')} onChange={(v) => set('due_date')({ target: { value: v } })} /></Field>
            <Field label="Severity"><Select value={value('severity')} onChange={set('severity')}>{SEVERITIES.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
          </div>
        )}
        {WORK.map(([key, label, hint]) => (
          <Field key={key} label={label}>
            {editable
              ? <textarea className={textarea} rows={2} maxLength={2000} placeholder={hint} value={value(key)} onChange={set(key)} />
              : <p className="whitespace-pre-wrap rounded-lg bg-surface-muted p-2 text-sm font-normal">{capa[key]}</p>}
          </Field>
        ))}
        {isManager && editable && (
          <Field label="Reason, only if this was raised in error"><textarea className={textarea} rows={2} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        )}
        {capa.status === 'awaiting_check' && (
          <div className="space-y-2 border-t border-border pt-3">
            <p className="text-sm text-ink-muted">Sent for checking by {capa.submitted_by}. Check that the fix was made and that it worked, then close it or send it back.{mine ? ' You did the work, so someone else must check it.' : ''}</p>
            <Field label="Your note (required)"><textarea className={textarea} rows={2} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
          </div>
        )}
      </div>
    </Modal>
  )
}
