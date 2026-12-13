import { useState } from 'react'
import { useLocation, useSearchParams } from 'react-router-dom'
import { LocationSelect } from '@/components/LocationSelect'
import { ScanButton } from '@/components/ScanButton'
import { WorkLocationSelect } from '@/components/WorkLocationSelect'
import { DecisionDialog } from '@/components/DecisionDialog'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { DateInput } from '@/components/ui/date-input'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { fmtDate, todayIso, weekRange } from '@/lib/format'
import { useRun, useToast } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'
import { cn } from '@/lib/utils'
import { ChecklistConfig } from '@/pages/ChecklistConfig'
import { ChecklistGroups } from '@/pages/ChecklistGroups'
import { ChecklistTaskCard, type Instance } from '@/pages/ChecklistTaskCard'
import { OverdueBacklog } from '@/pages/OverdueBacklog'
import type { EmployeeRow } from '@/pages/EmployeeForm'

const DONE = ['completed', 'pending_verification', 'verified', 'waived']

export function ChecklistsPage() {
  const { me } = useAuth()
  const run = useRun()
  const toast = useToast()
  const arrived = useLocation().state as { locationId?: number } | null
  const [locationId, setLocationId] = useState<number | null>(arrived?.locationId ?? null)
  const [day, setDay] = useState(todayIso())
  const [moreFilters, setMoreFilters] = useState(false)  // on a phone the frequency and status filters fold away
  const [params] = useSearchParams()
  const [view, setView] = useState<'day' | 'week' | 'overdue'>(params.get('view') === 'overdue' ? 'overdue' : 'day')  // the dashboard's overdue count opens the backlog
  const [approvingAll, setApprovingAll] = useState(false)
  const [status, setStatus] = useState('')
  const [frequency, setFrequency] = useState('')
  const [configuring, setConfiguring] = useState(false)
  const [selected, setSelected] = useState<number[]>([])
  const [selecting, setSelecting] = useState(false)
  const [assignee, setAssignee] = useState('')
  const [waiving, setWaiving] = useState(false)
  const [reason, setReason] = useState('')
  const canConfigure = me?.permissions.includes('checklist.configure') ?? false
  const range = weekRange(day)

  const { data, loading, reload } = useApi<{ items: Instance[]; total: number }>(
    locationId === null && view !== 'overdue' ? null : `/checklists/instances${qs(view === 'overdue'
      ? { location_id: locationId, status: 'overdue', frequency, size: 200 }  // every date, so the overdue count can be worked through in one place
      : { location_id: locationId, status, frequency, ...(view === 'week' ? { date_from: range.from, date_to: range.to } : { day }), size: 200 })}`,
  )
  // after midnight yesterday's unfinished tasks are not yet due (a night shift): keep them in front, so today's list is not done by mistake
  const carried = useApi<{ items: Instance[] }>(view === 'day' && locationId !== null && day === todayIso() ? `/checklists/instances${qs({ location_id: locationId, carry_over: true, day, size: 200 })}` : null)
  const carriedItems = view === 'day' && day === todayIso() ? carried.data?.items ?? [] : []
  const places = new Map((me?.locations ?? []).map((l) => [l.id, l.name]))
  const staff = useApi<{ items: EmployeeRow[] }>(me?.permissions.includes('employee.view') ? '/employees?size=200&status=active' : null)
  const items = data?.items ?? []
  const done = items.filter((i) => DONE.includes(i.effective_status)).length
  const percent = items.length ? Math.round((done / items.length) * 100) : 0
  const timezone = me?.locations.find((l) => l.id === locationId)?.timezone
  const approvable = me?.permissions.includes('checklist.verify') ? items.filter((i) => i.effective_status === 'pending_verification' && i.completed_by !== me.id) : []
  const days = [...new Set(items.map((i) => i.local_date))].sort()
  const canAssign = me?.permissions.includes('task.assign') ?? false
  const canWaive = me?.permissions.includes('checklist.verify') ?? false
  const selectable = items.filter((i) => !['verified', 'waived'].includes(i.effective_status)).map((i) => i.id)
  const people = (staff.data?.items ?? []).filter((e) => e.location_ids.length === 0 || e.location_ids.includes(locationId ?? -1))
  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))

  async function afterBulk(path: string, body: Record<string, unknown>, done: (r: Record<string, number>) => string) {
    try {
      toast('ok', done(await api<Record<string, number>>(`/checklists/instances/${path}`, { body })))
    } catch (err) {
      toast('error', err instanceof Error ? err.message : 'Something went wrong')
      return
    }
    setSelected([])
    setWaiving(false)
    setReason('')
    reload()
  }

  async function approveAll(note: string) {
    const ids = approvable.map((i) => i.id)
    const result = await run(() => api('/checklists/instances/verify-many', { body: { instance_ids: ids, comment: note || null } }), `${ids.length} task${ids.length === 1 ? '' : 's'} approved`)
    if (result) reload()
    return Boolean(result)
  }

  // the tasks of a day as one section per checklist (Opening, Closing and so on) instead of one long mixed list
  const cards = (list: Instance[], opened = status !== '' || frequency !== '', headsUp?: string) => (
    <ChecklistGroups items={list} places={view === 'overdue' ? places : undefined} timezone={timezone} openAll={opened}
      selection={selecting ? { selectable: new Set(selectable), selected, onSet: (ids, on) => setSelected((s) => (on ? [...new Set([...s, ...ids])] : s.filter((id) => !ids.includes(id)))) } : undefined}
      renderTask={(i) => (
        <ChecklistTaskCard key={i.id} item={i} timezone={timezone} staff={staff.data?.items ?? []} onChanged={() => { reload(); carried.reload() }} headsUp={headsUp}
          selection={selecting && selectable.includes(i.id) ? { checked: selected.includes(i.id), onToggle: () => toggle(i.id) } : undefined} />
      )} />
  )

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Checklists</h1>
        <div className="flex flex-wrap items-center gap-3">
          {me?.permissions.includes('checklist.complete') && <ScanButton />}
          {canConfigure && <Button variant="outline" onClick={() => setConfiguring((c) => !c)}>{configuring ? 'Back to tasks' : 'Configure'}</Button>}
        </div>
      </div>

      {configuring ? <ChecklistConfig locationId={locationId} onLocation={setLocationId} /> : (
        <>
          <div className="filter-bar">
            {view === 'overdue' ? <LocationSelect allowAll value={locationId} onChange={setLocationId} /> : <WorkLocationSelect value={locationId} onChange={setLocationId} />}
            <div role="group" aria-label="View" className="inline-flex rounded-lg border border-border bg-surface p-0.5">
              {(['day', 'week', 'overdue'] as const).map((v) => (
                <button key={v} type="button" aria-pressed={view === v} onClick={() => { setView(v); if (v === 'overdue') setLocationId(null) }}
                  className={cn('rounded-md px-3 py-1.5 text-sm font-medium', view === v ? 'bg-brand text-brand-ink' : 'text-ink-muted hover:text-ink')}>
                  {v === 'day' ? 'Day' : v === 'week' ? 'Week' : 'Overdue'}
                </button>
              ))}
            </div>
            {view !== 'overdue' && <DateInput aria-label="Date" className="w-auto" value={day} onChange={(v) => setDay(v)} />}
            <Button type="button" variant="outline" size="sm" className="md:hidden" aria-expanded={moreFilters} onClick={() => setMoreFilters((m) => !m)}>
              {moreFilters ? 'Fewer filters' : `More filters${[frequency, status].filter(Boolean).length ? ` (${[frequency, status].filter(Boolean).length})` : ''}`}
            </Button>
            <div className={cn('gap-3', moreFilters ? 'flex flex-wrap' : 'hidden md:contents')}>
            <Select aria-label="Frequency filter" className="w-auto" value={frequency} onChange={(e) => setFrequency(e.target.value)}>
              <option value="">Every frequency</option>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
              <option value="per_shift">Once per shift</option>
              <option value="custom">Custom</option>
            </Select>
            {view !== 'overdue' && <Select aria-label="Status filter" className="w-auto" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All statuses</option>
              <option value="not_started">Not started</option>
              <option value="in_progress">In progress</option>
              <option value="pending_verification">Pending verification</option>
              <option value="completed">Completed</option>
              <option value="verified">Verified</option>
              <option value="failed">Failed</option>
              <option value="overdue">Overdue</option>
              <option value="waived">Waived</option>
            </Select>}
            </div>
          </div>

          {view !== 'overdue' && <div aria-label="Completion progress">
            <div className="mb-1 flex justify-between text-sm"><span>{done} of {items.length} done</span><span>{percent}%</span></div>
            <div className="h-2 overflow-hidden rounded bg-border"><div className="h-full bg-brand" style={{ width: `${percent}%` }} /></div>
          </div>}

          {(canAssign || canWaive) && items.length > 0 && (
            <div className="flex flex-wrap items-end gap-3 rounded-md border border-border bg-surface px-3 py-2 text-sm">
              <Button size="sm" variant={selecting ? 'default' : 'outline'} onClick={() => { setSelecting((s) => !s); setSelected([]) }}>{selecting ? 'Done selecting' : 'Select tasks'}</Button>
              {selecting && (
                <>
                  <Button size="sm" variant="outline" onClick={() => setSelected(selectable)}>Select all ({selectable.length})</Button>
                  <span className="py-1.5 text-ink-muted">{selected.length} selected</span>
                  {canAssign && (
                    <>
                      <Select aria-label="Assign to" className="h-8 w-48" value={assignee} onChange={(e) => setAssignee(e.target.value)}>
                        <option value="">Assign to...</option>
                        {people.map((p) => <option key={p.id} value={p.id}>{p.full_name}</option>)}
                      </Select>
                      <Button size="sm" disabled={selected.length === 0 || !assignee}
                        onClick={() => afterBulk('assign-many', { instance_ids: selected, employee_id: Number(assignee) }, (r) => `${r.assigned} assigned${r.skipped ? `, ${r.skipped} skipped` : ''}`)}>Assign</Button>
                    </>
                  )}
                  {canWaive && <Button size="sm" variant="outline" disabled={selected.length === 0} onClick={() => setWaiving(true)}>Waive...</Button>}
                </>
              )}
            </div>
          )}
          {approvable.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border bg-surface px-3 py-2 text-sm">
              <span>{approvable.length} task{approvable.length === 1 ? '' : 's'} awaiting your approval</span>
              <Button size="sm" onClick={() => setApprovingAll(true)}>Approve all ({approvable.length})</Button>
            </div>
          )}
          {loading && !data ? <Skeleton className="h-32 w-full" /> : items.length === 0 ? (
            <EmptyState title={view === 'overdue' ? 'Nothing is overdue' : 'No tasks for this selection'} />
          ) : view === 'overdue' ? (
            <OverdueBacklog items={items} total={data?.total ?? items.length} canWaive={canWaive}
              onWaiveDay={(ids) => { setSelected(ids); setWaiving(true) }}
              renderDay={(_, tasks) => cards(tasks, new Set(tasks.map((t) => `${t.template_name}|${t.location_id}`)).size === 1)} />
          ) : view === 'week' ? (
            <div className="space-y-5">
              {days.map((d) => (
                <section key={d} aria-label={fmtDate(d)} className="space-y-2">
                  <h2 className="text-sm font-semibold text-ink-muted">{new Intl.DateTimeFormat('en-GB', { weekday: 'long', timeZone: 'UTC' }).format(new Date(`${d}T00:00:00Z`))}, {fmtDate(d)}</h2>
                  {cards(items.filter((i) => i.local_date === d))}
                </section>
              ))}
            </div>
          ) : (
            <>
              {carriedItems.length > 0 && (
                <section aria-label="Still open from yesterday" className="space-y-2 rounded-md border border-warning bg-warning/5 p-3">
                  <h2 className="text-sm font-semibold">Still open from yesterday</h2>
                  <p className="text-sm text-ink-muted">These are not due yet. If you are still on last night's shift, do these first; today's list is below.</p>
                  {cards(carriedItems, true)}
                </section>
              )}
              {carriedItems.length > 0 && <h2 className="text-sm font-semibold text-ink-muted">Today, {fmtDate(day)}</h2>}
              {cards(items, undefined, carriedItems.length > 0 ? `Yesterday's tasks are still open. This one is for today, ${fmtDate(day)}. Do yesterday's first if you are still on that shift.` : undefined)}
            </>
          )}
        </>
      )}
      <Modal
        open={waiving}
        size="md"
        title={`Waive ${selected.length} task${selected.length === 1 ? '' : 's'}`}
        description="Waived tasks count as done. The reason is kept with each one."
        onClose={() => setWaiving(false)}
        footer={<>
          <Button variant="outline" onClick={() => setWaiving(false)}>Cancel</Button>
          <Button variant="danger" disabled={reason.trim().length < 5}
            onClick={() => afterBulk('waive-many', { instance_ids: selected, reason: reason.trim() }, (r) => `${r.waived} waived${r.skipped ? `, ${r.skipped} skipped` : ''}`)}>Waive</Button>
        </>}
      >
        <Field label="Reason"><Input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} /></Field>
      </Modal>
      <DecisionDialog open={approvingAll} approveOnly title={`Approve ${approvable.length} task${approvable.length === 1 ? '' : 's'}`} onClose={() => setApprovingAll(false)}
        onDecide={async (_, note) => {
          const ok = await approveAll(note)
          if (ok) setApprovingAll(false)
          return ok
        }} />
    </div>
  )
}
