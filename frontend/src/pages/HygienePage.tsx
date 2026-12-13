import { Download, Plus } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { SignaturePad } from '@/components/SignaturePad'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { DateInput } from '@/components/ui/date-input'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api, uploadFile } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { downloadFile } from '@/lib/download'
import { fmtDate } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'

type Response = 'signed' | 'pending' | 'acknowledged' | 'disputed'
interface Item { id: number; label: string; critical: boolean; active: boolean }
interface Row {
  employee_id: number; employee: string; job_title: string; status: 'pending' | 'pass' | 'fail' | 'waived' | 'missed' | 'upcoming'; check_id: number | null; late: boolean
  has_login: boolean; response: Response | null
  waiver_id: number | null; waiver_reason: string | null; waiver_note: string | null; waived_by: string | null; weeks_behind: number; behind_weeks: string[]
}
interface Week { week_start: string; week_end: string; today: string; mode: 'past' | 'current' | 'future'; digital: boolean; remind_from: string; rows: Row[]; counts: Record<Row['status'] | 'behind', number>; weeks_back: number; weeks_ahead: number }
export interface Check { id: number; employee: string; checked_on: string; week_start: string; late: boolean; result: 'pass' | 'fail'; notes: string; checker: string; checker_code: string; checker_title: string
  signoff: 'signature' | 'digital'; response: Response; responded_at: string | null; response_note: string; resolved_by: string | null; resolved_at: string | null; resolution_note: string; answers: { label: string; critical: boolean; ok: boolean; note: string }[] }

const textarea = 'w-full rounded-lg border border-border-strong bg-surface p-2 text-sm focus-visible:outline-2 focus-visible:outline-brand'
const TONE = { pending: 'warn', pass: 'ok', fail: 'critical', waived: 'neutral', missed: 'critical', upcoming: 'neutral' } as const
const LABEL = { pending: 'To do', pass: 'Passed', fail: 'Failed', waived: 'Skipped', missed: 'Missed', upcoming: 'Upcoming' } as const
const day = (iso: string) => new Date(iso).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'short', timeZone: 'UTC' })
const daysLeft = (today: string, end: string) => Math.round((Date.parse(end) - Date.parse(today)) / 86400000)
const FILTERS = [['', 'All'], ['pending', 'To do'], ['missed', 'Missed'], ['upcoming', 'Upcoming'], ['fail', 'Failed'], ['pass', 'Passed'], ['waived', 'Skipped'], ['behind', 'Behind']] as const
const shift = (iso: string, weeks: number) => new Date(Date.parse(iso) + weeks * 7 * 86400000).toISOString().slice(0, 10)
const REASONS = [['leave', 'On leave'], ['sick', 'Off sick'], ['not_working', 'Not working'], ['other', 'Other (say why)']] as const

/** The weekly personal hygiene check: a checker goes through the list with each employee. Both sign on the screen, or the checker is recorded from their login and the employee acknowledges. */
export function HygienePage() {
  const { me } = useAuth()
  const [params] = useSearchParams()
  const [tab, setTab] = useState<'week' | 'signed' | 'list'>(params.get('tab') === 'signed' ? 'signed' : 'week')  // a dispute alert links here with ?tab=signed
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
  const run = useRun()
  const { me } = useAuth()
  const canSkip = me?.permissions.includes('temp.review') ?? false  // skipping a week is a reviewer's call; a checker only checks
  const [weekDay, setWeekDay] = useState('')  // any day of the week shown; empty is this week
  const { data, loading, reload } = useApi<Week>(`/hygiene/week${qs({ day: weekDay })}`)
  const [checking, setChecking] = useState<Row | null>(null)
  const [skipping, setSkipping] = useState<Row | null>(null)
  const undo = async (r: Row) => { if (await run(() => api(`/hygiene/waivers/${r.waiver_id}/undo`, { body: {} }), 'Skip undone')) reload() }
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<(typeof FILTERS)[number][0]>('')
  const c = data?.counts
  const mode = data?.mode ?? 'current'
  const left = data ? daysLeft(data.today, data.week_end) : 0
  const shown = (data?.rows ?? []).filter((r) => r.employee.toLowerCase().includes(query.trim().toLowerCase()) && (!filter || (filter === 'behind' ? r.weeks_behind > 0 : r.status === filter)))
  const go = (day: string) => { setWeekDay(day); setFilter('') }
  const jumpToGap = (r: Row) => { setWeekDay(r.behind_weeks[0]); setQuery(r.employee); setFilter('') }  // open the first week they missed, on their own row
  return (
    <div className="space-y-4">
      <p className="max-w-2xl text-sm text-ink-muted">Every employee is checked once a week. Go through the list with them, then both of you sign on the screen. Someone on leave or not working is skipped for the week, with a reason. A week that was missed can still be checked late, and it is marked late.</p>
      {data && c && (
        <div className="max-w-2xl rounded-xl border border-border bg-surface p-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="flex flex-wrap items-center gap-2 font-semibold">Week of {day(data.week_start)} to {day(data.week_end)}
              {mode === 'current' ? <Badge tone={left < 0 ? 'critical' : left <= 1 ? 'warn' : 'neutral'}>{left < 0 ? 'Week ended' : left === 0 ? 'Due today' : left === 1 ? 'Due tomorrow' : `${left} days left`}</Badge>
                : <Badge tone="neutral">{mode === 'past' ? 'Past week' : 'Upcoming week'}</Badge>}</p>
            <span className="flex gap-1">
              <Button size="sm" variant="outline" onClick={() => go(shift(data.week_start, -1))}>Previous week</Button>
              <Button size="sm" variant="outline" disabled={mode === 'current'} onClick={() => go('')}>This week</Button>
              <Button size="sm" variant="outline" onClick={() => go(shift(data.week_start, 1))}>Next week</Button>
            </span>
          </div>
          <p className="text-ink-muted">{mode === 'current' ? `Due by the end of ${day(data.week_end)}. Reminders to supervisors start on ${day(data.remind_from)}. ` : mode === 'past' ? 'This week has ended. Anyone missed can still be checked late, or skipped with a reason. ' : 'This week has not started. Nobody can be checked yet, but someone booked on leave can be skipped in advance. '}
            {c.pass} passed, {c.fail} failed, {mode === 'past' ? `${c.missed} missed` : mode === 'future' ? `${c.upcoming} upcoming` : `${c.pending} still to do`}, {c.waived} skipped.</p>
        </div>
      )}
      {!!c?.behind && mode === 'current' && <p role="status" className="max-w-2xl rounded-lg bg-warn-soft px-3 py-2 text-sm text-warn">{c.behind} {c.behind === 1 ? 'person is' : 'people are'} behind on earlier weeks. Press the red Behind badge to open their first missed week, then record a late check{canSkip ? ' or skip it with a reason' : ''}.</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Input className="w-64" type="search" aria-label="Search by name" placeholder="Search by name" value={query} onChange={(e) => setQuery(e.target.value)} />
        <div className="flex flex-wrap gap-2" role="group" aria-label="Filter">
          {FILTERS.filter(([k]) => !k || (c?.[k] ?? 0) > 0).map(([k, label]) => <Button key={k} size="sm" variant={filter === k ? 'default' : 'outline'} aria-pressed={filter === k} onClick={() => setFilter(k)}>{label}{c && k ? ` (${c[k]})` : ''}</Button>)}
        </div>
      </div>
      {loading && !data ? <Skeleton className="h-32 w-full" /> : (data?.rows ?? []).length === 0 ? <EmptyState title="Nobody to check." hint="Employees appear here once they are added under Employees and tied to an outlet you look after." /> : shown.length === 0 ? <EmptyState title="Nobody matches." hint="Clear the search or choose All." /> : (
        <ul className="space-y-2">
          {shown.map((r) => (
            <li key={r.employee_id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface p-3 text-sm">
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-2 font-semibold">{r.employee} <span className="font-normal text-ink-muted">{r.job_title}</span>
                  <Badge tone={TONE[r.status]}>{r.status === 'waived' ? `Skipped: ${r.waiver_reason}` : LABEL[r.status]}</Badge>
                  {r.late && <Badge tone="warn" title="Checked after the week had ended">Late</Badge>}
                  {r.response === 'pending' && <Badge tone="warn">Awaiting {r.employee.split(' ')[0]}</Badge>}
                  {r.response === 'acknowledged' && <Badge tone="ok">Acknowledged</Badge>}
                  {r.response === 'disputed' && <Badge tone="critical">Disputed</Badge>}
                  {r.weeks_behind > 0 && mode === 'current' && <button type="button" title={`Not checked or skipped in the weeks of ${r.behind_weeks.map((w) => fmtDate(w)).join(', ')}. Press to open the first.`} onClick={() => jumpToGap(r)}><Badge tone={r.weeks_behind > 1 ? 'critical' : 'warn'}>Behind {r.weeks_behind} {r.weeks_behind === 1 ? 'week' : 'weeks'}</Badge></button>}
                </p>
                {r.status === 'waived' && <p className="text-ink-muted">{r.waiver_note ? `${r.waiver_note}. ` : ''}Skipped by {r.waived_by}.</p>}
              </div>
              <div className="flex flex-wrap gap-1">
                {canSkip && r.status === 'waived' && <Button size="sm" variant="outline" onClick={() => undo(r)}>Undo skip</Button>}
                {canSkip && (r.status === 'pending' || r.status === 'missed' || r.status === 'upcoming' || (mode === 'current' && r.weeks_behind > 0)) && <Button size="sm" variant="outline" onClick={() => setSkipping(r)}>Skip weeks</Button>}
                {mode === 'current' && <Button size="sm" variant={r.status === 'pending' ? 'default' : 'outline'} onClick={() => setChecking(r)}>{r.status === 'pending' ? 'Check now' : r.status === 'waived' ? 'Check anyway' : 'Check again'}</Button>}
                {mode === 'past' && r.status === 'missed' && <Button size="sm" onClick={() => setChecking(r)}>Record late check</Button>}
              </div>
            </li>
          ))}
        </ul>
      )}
      {checking && data && <CheckModal row={checking} digital={data.digital} lateFor={mode === 'past' ? data.week_start : undefined} onClose={() => setChecking(null)} onSaved={() => { setChecking(null); reload() }} />}
      {skipping && data && <SkipModal row={skipping} week={data.week_start} mode={mode} onClose={() => setSkipping(null)} onSaved={() => { setSkipping(null); reload() }} />}
    </div>
  )
}

/** Skip one or more weeks for someone who is not expected to be checked, such as on leave. */
function SkipModal({ row, week, mode, onClose, onSaved }: { row: Row; week: string; mode: Week['mode']; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const first = mode === 'current' && row.behind_weeks.length ? row.behind_weeks[0] : week  // from the oldest missed week, so one skip clears the whole gap
  const [from, setFrom] = useState(first)
  const [weeks, setWeeks] = useState(mode === 'current' ? Math.max(1, row.behind_weeks.length + (row.status === 'pending' ? 1 : 0)) : 1)
  const [reason, setReason] = useState<(typeof REASONS)[number][0]>('leave')
  const [note, setNote] = useState('')
  const count = Math.min(Math.max(1, weeks || 1), 12)
  const save = async () => { if (await run(() => api('/hygiene/waivers', { body: { employee_id: row.employee_id, week_start: from, weeks: count, reason, note: note.trim() } }), 'Weeks skipped')) onSaved() }
  return (
    <Modal open title={`Skip weeks: ${row.employee}`} onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!from || (reason === 'other' && note.trim().length < 3)} onClick={save}>Skip {count} {count === 1 ? 'week' : 'weeks'}</Button></>}>
      <div className="space-y-4">
        <p className="text-sm text-ink-muted">The skipped weeks no longer count as missed and stop the reminders. Who skipped them, and why, is kept and shown on the report. You can skip up to 12 weeks back and 12 weeks ahead, for a planned holiday.</p>
        <Field label="Starting with the week of"><DateInput value={from} onChange={(v) => setFrom(v)} /></Field>
        <Field label="How many weeks in a row"><Input type="number" min={1} max={12} value={weeks} onChange={(e) => setWeeks(Number(e.target.value))} /></Field>
        <Field label="Why"><Select value={reason} onChange={(e) => setReason(e.target.value as typeof reason)}>{REASONS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
        <Field label={reason === 'other' ? 'Note (required)' : 'Note (optional)'}><Input maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </div>
    </Modal>
  )
}

function CheckModal({ row, digital, lateFor, onClose, onSaved }: { row: Row; digital: boolean; lateFor?: string; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const { data: items } = useApi<Item[]>('/hygiene/items')
  const [answers, setAnswers] = useState<Record<number, { ok: boolean; note: string }>>({})
  const [notes, setNotes] = useState('')
  const [empSig, setEmpSig] = useState<Blob | null>(null)
  const [chkSig, setChkSig] = useState<Blob | null>(null)
  const list = items ?? []
  const checkerDraws = !digital  // digital: the checker is recorded from their login, so they do not draw
  const employeeDraws = !digital || !row.has_login  // someone with no login to answer on still signs on the screen
  const sendsToEmployee = digital && row.has_login
  const set = (id: number, patch: Partial<{ ok: boolean; note: string }>) => setAnswers((a) => ({ ...a, [id]: { ...{ ok: true, note: '' }, ...a[id], ...patch } }))
  const complete = list.length > 0 && list.every((i) => answers[i.id] && (answers[i.id].ok || answers[i.id].note.trim().length >= 3)) && (!employeeDraws || !!empSig) && (!checkerDraws || !!chkSig)
  const png = (b: Blob, name: string) => uploadFile(new File([b], name, { type: 'image/png' }))
  const save = async () => {
    const done = await run(async () => api('/hygiene/checks', { body: {
      employee_id: row.employee_id, ...(lateFor ? { week_start: lateFor } : {}), notes: notes.trim(),
      ...(employeeDraws ? { employee_signature: await png(empSig!, 'employee.png') } : {}), ...(checkerDraws ? { checker_signature: await png(chkSig!, 'checker.png') } : {}),
      answers: list.map((i) => ({ item_id: i.id, ok: answers[i.id].ok, note: answers[i.id].ok ? '' : answers[i.id].note.trim() })),
    } }), sendsToEmployee ? `Saved and sent to ${row.employee}` : 'Signed and saved')
    if (done) onSaved()
  }
  return (
    <Modal open title={lateFor ? `Late hygiene check: ${row.employee}` : `Hygiene check: ${row.employee}`} onClose={onClose} footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!complete} onClick={save}>{sendsToEmployee ? `Save and send to ${row.employee.split(' ')[0]}` : 'Sign and save'}</Button></>}>
      <div className="space-y-4">
        {lateFor && <p role="status" className="rounded-lg bg-warn-soft px-3 py-2 text-sm text-warn">This check is for the week of {fmtDate(lateFor)}, which has ended. It is recorded today and marked late.</p>}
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
          return <p role="status" className={`rounded-lg px-3 py-2 text-sm ${no.length ? 'bg-danger-soft text-danger' : 'bg-brand-soft'}`}>{left ? `${left} of ${list.length} points still to answer.` : no.length ? `${no.length} point${no.length > 1 ? 's' : ''} not met${no.some((i) => i.critical) ? ', including a critical one: a CAPA will be opened and the managers told' : ''}.` : `All ${list.length} points met.`}{sendsToEmployee ? ` It is recorded under your login and sent to ${row.employee} to acknowledge or dispute.` : ' This record is final once you both sign.'}</p>
        })()}
        {digital && <p className="rounded-lg bg-surface-muted px-3 py-2 text-sm text-ink-muted">Digital sign-off: you are recorded as the checker from your login, with your employee ID and the time. {row.has_login ? `${row.employee} will get the result on their own screen to acknowledge it, or to say they do not agree.` : `${row.employee} has no login to answer on, so they sign on the screen.`}</p>}
        {employeeDraws && <Field label={`${row.employee} signs here`}><SignaturePad onChange={setEmpSig} /></Field>}
        {checkerDraws && <Field label="Checker signs here"><SignaturePad onChange={setChkSig} /></Field>}
      </div>
    </Modal>
  )
}

export function CheckCard({ c, mine, canResolve, onChanged }: { c: Check; mine?: boolean; canResolve?: boolean; onChanged?: () => void }) {
  const run = useRun()
  const [answering, setAnswering] = useState<'dispute' | 'resolve' | null>(null)
  const [note, setNote] = useState('')
  const acknowledge = async () => { if (await run(() => api(`/hygiene/checks/${c.id}/respond`, { body: { action: 'acknowledge' } }), 'Acknowledged')) onChanged?.() }
  const send = async () => {
    const path = answering === 'resolve' ? `/hygiene/checks/${c.id}/resolve` : `/hygiene/checks/${c.id}/respond`
    const body = answering === 'resolve' ? { note: note.trim() } : { action: 'dispute', note: note.trim() }
    if (await run(() => api(path, { body }), answering === 'resolve' ? 'Dispute resolved' : 'Your objection was sent to the managers')) { setAnswering(null); setNote(''); onChanged?.() }
  }
  const digital = c.signoff === 'digital'
  return (
    <li className="rounded-xl border border-border bg-surface p-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="flex flex-wrap items-center gap-2 font-semibold">{c.employee}<Badge tone={c.result === 'pass' ? 'ok' : 'critical'}>{c.result === 'pass' ? 'Passed' : 'Failed'}</Badge>{c.late && <Badge tone="warn">Late</Badge>}
          {c.response === 'pending' && <Badge tone="warn">Awaiting acknowledgement</Badge>}{c.response === 'acknowledged' && <Badge tone="ok">Acknowledged</Badge>}{c.response === 'disputed' && <Badge tone={c.resolved_at ? 'neutral' : 'critical'}>{c.resolved_at ? 'Dispute resolved' : 'Disputed'}</Badge>}
          <span className="font-normal text-ink-muted">{c.late ? `For the week of ${fmtDate(c.week_start)}, made on ` : ''}{fmtDate(c.checked_on)}, {digital ? `recorded digitally by ${c.checker}${c.checker_code ? ` (ID ${c.checker_code})` : ''}` : `checked by ${c.checker}, signed by both`}</span></p>
        <Button size="sm" variant="outline" onClick={() => downloadFile(`/api/hygiene/checks/${c.id}/pdf`, 'hygiene-check.pdf')}><Download className="h-4 w-4" /> PDF</Button>
      </div>
      {c.answers.filter((a) => !a.ok).map((a) => <p key={a.label} className="text-ink-muted">No: {a.label}{a.critical ? ' (critical)' : ''}. {a.note}</p>)}
      {c.notes && <p className="text-ink-muted">{c.notes}</p>}
      {c.response === 'disputed' && <p className="text-danger">{mine ? 'You do not agree' : `${c.employee} does not agree`}: {c.response_note}</p>}
      {c.resolved_at && <p className="text-ink-muted">Resolved by {c.resolved_by}: {c.resolution_note}</p>}
      {mine && c.response === 'pending' && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className="text-ink-muted">Is this check fair and correct?</span>
          <Button size="sm" onClick={acknowledge}>Acknowledge</Button>
          <Button size="sm" variant="outline" onClick={() => setAnswering('dispute')}>I do not agree</Button>
        </div>
      )}
      {canResolve && c.response === 'disputed' && !c.resolved_at && <div className="mt-2"><Button size="sm" onClick={() => setAnswering('resolve')}>Resolve the dispute</Button></div>}
      {answering && (
        <Modal open title={answering === 'resolve' ? `Resolve: ${c.employee}'s dispute` : 'Say what you do not agree with'} onClose={() => setAnswering(null)}
          footer={<><Button variant="outline" onClick={() => setAnswering(null)}>Cancel</Button><Button disabled={note.trim().length < 5} onClick={send}>{answering === 'resolve' ? 'Resolve' : 'Send to the managers'}</Button></>}>
          <Field label={answering === 'resolve' ? 'What was decided (required)' : 'Why (required)'}><textarea className={textarea} rows={3} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        </Modal>
      )}
    </li>
  )
}

function Signed() {
  const { me } = useAuth()
  const { data, loading, reload } = useApi<Check[]>('/hygiene/checks')
  const [query, setQuery] = useState('')
  const found = (data ?? []).filter((c) => c.employee.toLowerCase().includes(query.trim().toLowerCase()))
  return loading && !data ? <Skeleton className="h-32 w-full" /> : (data ?? []).length === 0 ? <EmptyState title="No checks signed yet." hint="Open This week, press Check now beside someone, go through the points and sign. The signed check is kept here." /> : (
    <div className="space-y-2">
      <p className="max-w-2xl text-sm text-ink-muted">Each check is sent to the employee as well. When sign-off is digital they acknowledge it, or say they do not agree, and a manager resolves any dispute. A critical failure opens a CAPA for the managers; if it was an illness, also record it under Certificates and health so they are kept off food work.</p>
      <Input className="w-64" type="search" aria-label="Search by name" placeholder="Search by name" value={query} onChange={(e) => setQuery(e.target.value)} />
      {found.length === 0 ? <EmptyState title="Nobody matches." hint="Clear the search to see every signed check." /> : <ul className="space-y-2">{found.map((c) => <CheckCard key={c.id} c={c} canResolve={me?.permissions.includes('settings.manage')} onChanged={reload} />)}</ul>}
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
