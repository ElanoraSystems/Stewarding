import { Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { LocationSelect } from '@/components/LocationSelect'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { fmtDate } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'

interface Entry {
  id: number; location: string; logged_on: string; kind: 'visit' | 'sighting'; pest: string; pest_label: string; area: string; details: string; action: string
  contractor: string; capa: string | null; capa_id: number | null; recorded_by: string
}
const PESTS = [['rodent', 'Rodent'], ['cockroach', 'Cockroach'], ['flies', 'Flies'], ['ants', 'Ants'], ['birds', 'Birds'], ['stored_product', 'Stored-product insects'], ['other', 'Other']] as const
const textarea = 'w-full rounded-lg border border-border-strong bg-surface p-2 text-sm focus-visible:outline-2 focus-visible:outline-brand'

/** Pest-control contractor visits and staff sightings. A sighting opens a CAPA so the cause is found and fixed. */
export function PestPage() {
  const [locationId, setLocationId] = useState<number | null>(null)
  const { data, loading, reload } = useApi<Entry[]>(`/pest${qs({ location_id: locationId })}`)
  const [adding, setAdding] = useState<'sighting' | 'visit' | null>(null)
  const { me } = useAuth()
  const canVisit = me?.tier !== 'steward'
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Pest control</h1>
        <div className="flex flex-wrap items-center gap-2">
          <LocationSelect value={locationId} onChange={setLocationId} allowAll />
          {canVisit && <Button variant="outline" onClick={() => setAdding('visit')}>Log a contractor visit</Button>}
          <Button onClick={() => setAdding('sighting')}><Plus className="h-4 w-4" /> Report a sighting</Button>
        </div>
      </div>
      <p className="text-sm text-ink-muted">Report any sign of pests the moment it is seen: droppings, insects, gnawing. A sighting opens a CAPA for the supervisors. Log each visit from the pest-control company so there is a record for inspectors.</p>
      {loading && !data ? <Skeleton className="h-32 w-full" /> : (data ?? []).length === 0 ? <EmptyState title="Nothing logged yet." hint="Record each pest-control visit and each sighting. A sighting opens a CAPA so it is followed up." /> : (
        <ul className="space-y-3">
          {(data ?? []).map((e) => (
            <li key={e.id} className="rounded-xl border border-border bg-surface p-4 text-sm">
              <p className="flex flex-wrap items-center gap-2 text-base font-semibold">
                {e.kind === 'visit' ? 'Contractor visit' : `${e.pest_label} sighted`}: {e.area}
                <Badge tone={e.kind === 'sighting' ? 'critical' : 'ok'}>{e.kind === 'sighting' ? 'Sighting' : 'Visit'}</Badge>
                {e.capa && <Link className="text-xs font-medium text-brand underline" to={`/capa?open=${e.capa_id}`}>{e.capa}</Link>}
              </p>
              <p className="mt-1 text-ink-muted">{fmtDate(e.logged_on)}, {e.location}. Recorded by {e.recorded_by}{e.contractor ? `. ${e.contractor}` : ''}.</p>
              {e.details && <p className="mt-1">{e.details}</p>}
              {e.action && <p className="mt-1 text-ink-muted">Action: {e.action}</p>}
            </li>
          ))}
        </ul>
      )}
      {adding && <AddEntry kind={adding} locationId={locationId} onClose={() => setAdding(null)} onSaved={() => { setAdding(null); reload() }} />}
    </div>
  )
}

function AddEntry({ kind, locationId, onClose, onSaved }: { kind: 'sighting' | 'visit'; locationId: number | null; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const { me } = useAuth()
  const [form, setForm] = useState({ pest: kind === 'visit' ? 'none' : 'rodent', area: '', details: '', action: '', contractor: '', location_id: locationId ?? me?.locations[0]?.id ?? 0 })
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: key === 'location_id' ? Number(e.target.value) : e.target.value }))
  const ready = form.area.trim().length >= 2 && (kind === 'visit' ? form.contractor.trim().length >= 2 : form.details.trim().length >= 5)
  const save = async () => { if (await run(() => api('/pest', { body: { ...form, kind } }), kind === 'sighting' ? 'Reported, and a CAPA was opened' : 'Visit logged')) onSaved() }
  return (
    <Modal open title={kind === 'sighting' ? 'Report a sighting' : 'Log a contractor visit'} onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!ready} onClick={save}>Save</Button></>}>
      <div className="space-y-4">
        <Field label="Where?"><Select value={form.location_id} onChange={set('location_id')}>{(me?.locations ?? []).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Field>
        {kind === 'visit' && <Field label="Pest-control company"><Input value={form.contractor} maxLength={120} onChange={set('contractor')} /></Field>}
        <Field label={kind === 'visit' ? 'Pest found' : 'What was seen?'}>
          <Select value={form.pest} onChange={set('pest')}>{kind === 'visit' && <option value="none">Nothing found</option>}{PESTS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select>
        </Field>
        <Field label="Area"><Input value={form.area} maxLength={120} onChange={set('area')} placeholder="Dry store, behind the flour bins" /></Field>
        <Field label={kind === 'visit' ? 'Findings (optional)' : 'Describe what you saw'}><textarea className={textarea} rows={3} maxLength={2000} value={form.details} onChange={set('details')} /></Field>
        <Field label={kind === 'visit' ? 'Action taken or advised' : 'What you did about it (optional)'}><textarea className={textarea} rows={2} maxLength={2000} value={form.action} onChange={set('action')} /></Field>
      </div>
    </Modal>
  )
}
