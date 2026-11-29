import { Download, Plus } from 'lucide-react'
import { useState } from 'react'
import { SignaturePad } from '@/components/SignaturePad'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api, uploadFile } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { downloadFile } from '@/lib/download'
import { fmtDate } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { useApi } from '@/lib/useApi'

interface Item { id: number; label: string; critical: boolean; active: boolean }
interface Row { employee_id: number; employee: string; job_title: string; status: 'pending' | 'pass' | 'fail'; check_id: number | null }
interface Week { week_start: string; rows: Row[]; counts: Record<Row['status'], number> }
export interface Check { id: number; employee: string; checked_on: string; result: 'pass' | 'fail'; notes: string; checker: string; answers: { label: string; critical: boolean; ok: boolean; note: string }[] }

const textarea = 'w-full rounded-lg border border-border-strong bg-surface p-2 text-sm focus-visible:outline-2 focus-visible:outline-brand'
const TONE = { pending: 'warn', pass: 'ok', fail: 'critical' } as const
const LABEL = { pending: 'To do', pass: 'Passed', fail: 'Failed' } as const

/** The weekly personal hygiene check: a checker goes through the list with each employee and both sign. */
export function HygienePage() {
  const { me } = useAuth()
  const [tab, setTab] = useState<'week' | 'signed' | 'list'>('week')
  const tabs = [['week', 'This week'], ['signed', 'Signed checks'], ...(me?.permissions.includes('settings.manage') ? [['list', 'What is checked']] : [])] as [typeof tab, string][]
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Personal hygiene checks</h1>
      <div className="flex gap-2" role="tablist" aria-label="Personal hygiene checks">
        {tabs.map(([k, label]) => <Button key={k} role="tab" aria-selected={tab === k} variant={tab === k ? 'default' : 'outline'} onClick={() => setTab(k)}>{label}</Button>)}
      </div>
      {tab === 'week' ? <ThisWeek /> : tab === 'signed' ? <Signed /> : <ItemList />}
    </div>
  )
}

function ThisWeek() {
  const { data, loading, reload } = useApi<Week>('/hygiene/week')
  const [checking, setChecking] = useState<Row | null>(null)
  return (
    <div className="space-y-4">
      <p className="max-w-2xl text-sm text-ink-muted">Every employee is checked once a week. Go through the list with them, then both of you sign on the screen.{data && ` Week of ${fmtDate(data.week_start)}: ${data.counts.pass} passed, ${data.counts.fail} failed, ${data.counts.pending} still to do.`}</p>
      {loading && !data ? <Skeleton className="h-32 w-full" /> : (data?.rows ?? []).length === 0 ? <EmptyState title="Nobody to check." hint="Employees appear here once they are added under Employees and tied to an outlet you look after." /> : (
        <ul className="space-y-2">
          {data!.rows.map((r) => (
            <li key={r.employee_id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface p-3 text-sm">
              <p className="flex flex-wrap items-center gap-2 font-semibold">{r.employee} <span className="font-normal text-ink-muted">{r.job_title}</span><Badge tone={TONE[r.status]}>{LABEL[r.status]}</Badge></p>
              <Button size="sm" variant={r.status === 'pending' ? 'default' : 'outline'} onClick={() => setChecking(r)}>{r.status === 'pending' ? 'Check now' : 'Check again'}</Button>
            </li>
          ))}
        </ul>
      )}
      {checking && <CheckModal row={checking} onClose={() => setChecking(null)} onSaved={() => { setChecking(null); reload() }} />}
    </div>
  )
}

function CheckModal({ row, onClose, onSaved }: { row: Row; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const { data: items } = useApi<Item[]>('/hygiene/items')
  const [answers, setAnswers] = useState<Record<number, { ok: boolean; note: string }>>({})
  const [notes, setNotes] = useState('')
  const [empSig, setEmpSig] = useState<Blob | null>(null)
  const [chkSig, setChkSig] = useState<Blob | null>(null)
  const list = items ?? []
  const set = (id: number, patch: Partial<{ ok: boolean; note: string }>) => setAnswers((a) => ({ ...a, [id]: { ...{ ok: true, note: '' }, ...a[id], ...patch } }))
  const complete = list.length > 0 && list.every((i) => answers[i.id] && (answers[i.id].ok || answers[i.id].note.trim().length >= 3)) && !!empSig && !!chkSig
  const png = (b: Blob, name: string) => uploadFile(new File([b], name, { type: 'image/png' }))
  const save = async () => {
    const done = await run(async () => api('/hygiene/checks', { body: {
      employee_id: row.employee_id, notes: notes.trim(), employee_signature: await png(empSig!, 'employee.png'), checker_signature: await png(chkSig!, 'checker.png'),
      answers: list.map((i) => ({ item_id: i.id, ok: answers[i.id].ok, note: answers[i.id].ok ? '' : answers[i.id].note.trim() })),
    } }), 'Signed and saved')
    if (done) onSaved()
  }
  return (
    <Modal open title={`Hygiene check: ${row.employee}`} onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!complete} onClick={save}>Sign and save</Button></>}>
      <div className="space-y-4">
        <ul className="space-y-2">
          {list.map((i) => {
            const a = answers[i.id]
            return (
              <li key={i.id} className="rounded-lg border border-border p-2 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>{i.label}{i.critical && <Badge tone="critical" className="ml-2">Critical</Badge>}</span>
                  <span className="flex gap-1" role="group" aria-label={i.label}>
                    <Button size="sm" variant={a?.ok === true ? 'default' : 'outline'} aria-pressed={a?.ok === true} onClick={() => set(i.id, { ok: true })}>Yes</Button>
                    <Button size="sm" variant={a?.ok === false ? 'danger' : 'outline'} aria-pressed={a?.ok === false} onClick={() => set(i.id, { ok: false })}>No</Button>
                  </span>
                </div>
                {a?.ok === false && <Input className="mt-2" aria-label={`What was wrong: ${i.label}`} placeholder="What was wrong?" maxLength={200} value={a.note} onChange={(e) => set(i.id, { note: e.target.value })} />}
              </li>
            )
          })}
        </ul>
        <Field label="Notes (optional)"><textarea className={textarea} rows={2} maxLength={300} value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
        {list.length > 0 && (() => {
          const no = list.filter((i) => answers[i.id]?.ok === false)
          const left = list.length - list.filter((i) => answers[i.id]).length
          return <p role="status" className={`rounded-lg px-3 py-2 text-sm ${no.length ? 'bg-danger-soft text-danger' : 'bg-brand-soft'}`}>{left ? `${left} of ${list.length} points still to answer.` : no.length ? `${no.length} point${no.length > 1 ? 's' : ''} not met${no.some((i) => i.critical) ? ', including a critical one: a CAPA will be opened and the managers told' : ''}.` : `All ${list.length} points met.`} This record is final once you both sign.</p>
        })()}
        <Field label={`${row.employee} signs here`}><SignaturePad onChange={setEmpSig} /></Field>
        <Field label="Checker signs here"><SignaturePad onChange={setChkSig} /></Field>
      </div>
    </Modal>
  )
}

export function CheckCard({ c }: { c: Check }) {
  return (
    <li className="rounded-xl border border-border bg-surface p-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="flex flex-wrap items-center gap-2 font-semibold">{c.employee}<Badge tone={c.result === 'pass' ? 'ok' : 'critical'}>{c.result === 'pass' ? 'Passed' : 'Failed'}</Badge><span className="font-normal text-ink-muted">{fmtDate(c.checked_on)}, checked by {c.checker}, signed by both</span></p>
        <Button size="sm" variant="outline" onClick={() => downloadFile(`/api/hygiene/checks/${c.id}/pdf`, 'hygiene-check.pdf')}><Download className="h-4 w-4" /> PDF</Button>
      </div>
      {c.answers.filter((a) => !a.ok).map((a) => <p key={a.label} className="text-ink-muted">No: {a.label}{a.critical ? ' (critical)' : ''}. {a.note}</p>)}
      {c.notes && <p className="text-ink-muted">{c.notes}</p>}
    </li>
  )
}

function Signed() {
  const { data, loading } = useApi<Check[]>('/hygiene/checks')
  return loading && !data ? <Skeleton className="h-32 w-full" /> : (data ?? []).length === 0 ? <EmptyState title="No checks signed yet." hint="Open This week, press Check now beside someone, go through the points and sign. The signed check is kept here." /> : (
    <div className="space-y-2">
      <p className="max-w-2xl text-sm text-ink-muted">Each signed check is sent to the employee as well. A critical failure opens a CAPA for the managers; if it was an illness, also record it under Certificates and health so they are kept off food work.</p>
      <ul className="space-y-2">{data!.map((c) => <CheckCard key={c.id} c={c} />)}</ul>
    </div>
  )
}

function ItemList() {
  const run = useRun()
  const { data, reload } = useApi<Item[]>('/hygiene/items')
  const [label, setLabel] = useState('')
  const [critical, setCritical] = useState(false)
  const add = async () => { if (await run(() => api('/hygiene/items', { body: { label: label.trim(), critical } }), 'Added')) { setLabel(''); setCritical(false); reload() } }
  const patch = async (i: Item, body: Partial<Item>) => { if (await run(() => api(`/hygiene/items/${i.id}`, { method: 'PATCH', body }), 'Saved')) reload() }
  return (
    <div className="space-y-4">
      <p className="max-w-2xl text-sm text-ink-muted">What the checker looks at. A critical point means the person should be off food work if it fails, and the manager is told. Changing the list never changes checks that are already signed.</p>
      <ul className="space-y-2">
        {(data ?? []).map((i) => (
          <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-surface p-3 text-sm">
            <span className={i.active ? '' : 'text-ink-muted line-through'}>{i.label}{i.critical && <Badge tone="critical" className="ml-2">Critical</Badge>}</span>
            <span className="flex gap-1">
              <Button size="sm" variant="outline" onClick={() => patch(i, { critical: !i.critical })}>{i.critical ? 'Not critical' : 'Make critical'}</Button>
              <Button size="sm" variant="outline" onClick={() => patch(i, { active: !i.active })}>{i.active ? 'Stop checking' : 'Check again'}</Button>
            </span>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Add a point"><Input value={label} maxLength={120} onChange={(e) => setLabel(e.target.value)} /></Field>
        <label className="flex items-center gap-2 pb-2 text-sm"><input type="checkbox" checked={critical} onChange={(e) => setCritical(e.target.checked)} /> Critical</label>
        <Button disabled={label.trim().length < 3} onClick={add}><Plus className="h-4 w-4" /> Add</Button>
      </div>
    </div>
  )
}
