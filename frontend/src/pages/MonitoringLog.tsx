import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AuthImage } from '@/components/AuthImage'
import { DecisionDialog, type Decision } from '@/components/DecisionDialog'
import { Badge } from '@/components/ui/badge'
import { DecisionButtons } from '@/components/DecisionButtons'
import { Button } from '@/components/ui/button'
import { DateInput } from '@/components/ui/date-input'
import { Pagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { StatusBadge } from '@/components/ui/status-badge'
import { EmptyState, SkeletonRows, Table, Td, Th } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { fmtDateTime, fmtLate, label } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'
import { UnlinkedBatchesModal } from '@/pages/UnlinkedBatchesModal'
import { BatchTraceModal, LABELLED } from '@/pages/BatchTraceModal'
import type { EquipmentItem } from '@/pages/MonitoringRecordForm'

interface Reading {
  id: number
  equipment_id: number
  recorded_at: string
  stage: string
  source: string
  display: string
  value_type: string
  parameter: string
  reference: string | null
  lots?: { id: number; code: string; item: string; pack: string | null }[]
  min_limit: number | null
  max_limit: number | null
  passed: boolean
  open_minutes?: number | null
  waiting_for_time_out?: boolean
  warning?: boolean
  recorded_by: number
  recorded_by_name: string | null
  retest_of_id: number | null
  reviewed_at: string | null
  reviewed_by_name: string | null
  rejected_at: string | null
  rejected_by_name: string | null
  reject_reason: string | null
  corrective_action: { status: string } | null
  capa?: { id: number; number: string } | null
  late_minutes?: number | null
  cooked_from?: { kind?: string; reference: string | null; value: number | null; unit: string | null; recorded_at: string; point: string | null } | null
}

const SIZE = 15

/** What a check was about: the food and portion name with the lot code when lots were linked, else the typed reference. */
const referenceOf = (r: Reading) => (r.lots && r.lots.length > 0 ? r.lots.map((l) => `${l.item}${l.pack ? ` - ${l.pack}` : ''} (${l.code})`).join(', ') : r.reference)

interface LogProps {
  locationId: number | null
  equipment: EquipmentItem[]
  refreshKey: number
}

export function MonitoringLog({ locationId, equipment, refreshKey }: LogProps) {
  const { me } = useAuth()
  const run = useRun()
  const canReview = me?.permissions.includes('temp.review') ?? false
  const [equipmentId, setEquipmentId] = useState('')
  const [result, setResult] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<number[]>([])
  const [showUnlinked, setShowUnlinked] = useState(false)
  const [tracing, setTracing] = useState<string | null>(null)
  const [deciding, setDeciding] = useState<{ ids: number[]; initial: Decision } | null>(null)
  const timezone = me?.locations.find((l) => l.id === locationId)?.timezone
  const names = new Map(equipment.map((e) => [e.id, e.name]))

  const { data, loading, reload } = useApi<{ total: number; items: Reading[] }>(
    `/monitoring/readings${qs({ location_id: locationId, equipment_id: equipmentId, passed: result, date_from: from, date_to: to, page, size: SIZE, k: refreshKey })}`,
  )

  const pending = (data?.items ?? []).filter((r) => !r.reviewed_at && !r.rejected_at && !r.waiting_for_time_out && r.recorded_by !== me?.id)
  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))

  async function decide(decision: Decision, note: string) {
    if (!deciding) return false
    const ids = deciding.ids
    const many = `${ids.length} reading${ids.length === 1 ? '' : 's'}`
    const ok = decision === 'approved'
      ? await run(() => api('/monitoring/readings/review', { body: { reading_ids: ids, comment: note || null } }), `${many} approved`)
      : await run(() => api('/monitoring/readings/reject', { body: { reading_ids: ids, reason: note } }), `${many} rejected`)
    if (ok) {
      setDeciding(null)
      setSelected([])
      reload()
    }
    return Boolean(ok)
  }

  const approvalOf = (r: Reading) => (
    r.reviewed_at ? <Badge tone="ok">Approved by {r.reviewed_by_name}</Badge>
      : r.rejected_at ? <span><Badge tone="critical">Rejected by {r.rejected_by_name}</Badge><span className="mt-1 block text-xs text-ink-muted">{r.reject_reason}</span></span>
      : r.waiting_for_time_out ? <Badge tone="warn" title="A time in goes for approval together with its time out">Waiting for the time out</Badge>
      : canReview && r.recorded_by !== me?.id ? (
        <DecisionButtons onApprove={() => setDeciding({ ids: [r.id], initial: 'approved' })} onReject={() => setDeciding({ ids: [r.id], initial: 'rejected' })} />
      ) : <Badge title={r.recorded_by === me?.id ? 'You recorded this, so someone else approves it' : 'Waiting for a supervisor or manager'}>Awaiting approval</Badge>
  )

  const limitsOf = (r: Reading) => (r.value_type === 'yes_no' ? 'Must be Yes' : r.value_type === 'number' ? `${r.min_limit ?? '-'} to ${r.max_limit ?? '-'}` : '-')
  const valueOf = (r: Reading) => (r.value_type === 'signature' || r.value_type === 'image' ? <AuthImage name={r.display} alt={r.value_type === 'signature' ? 'Signature' : 'Image'} /> : (
    <>{r.display}{r.open_minutes != null && <span className="block text-xs font-normal text-ink-muted">Open for {Math.floor(r.open_minutes / 60)} h {String(r.open_minutes % 60).padStart(2, '0')} min</span>}</>
  ))

  return (
    <div className="space-y-4">
      <div className="filter-bar">
        <Select aria-label="Monitoring point" className="w-auto" value={equipmentId} onChange={(e) => { setEquipmentId(e.target.value); setPage(1) }}>
          <option value="">All monitoring points</option>
          {equipment.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
        </Select>
        <Select aria-label="Result" className="w-auto" value={result} onChange={(e) => { setResult(e.target.value); setPage(1) }}>
          <option value="">Pass and fail</option>
          <option value="true">Passed</option>
          <option value="false">Failed</option>
        </Select>
        <DateInput aria-label="From date" className="w-auto" value={from} onChange={(v) => { setFrom(v); setPage(1) }} />
        <DateInput aria-label="To date" className="w-auto" value={to} onChange={(v) => { setTo(v); setPage(1) }} />
        {locationId && <Button size="sm" variant="outline" onClick={() => setShowUnlinked(true)}>Not linked to a batch</Button>}
      </div>
      {canReview && pending.length > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-md border border-border bg-surface px-3 py-2 text-sm">
          <span>{pending.length} on this page awaiting approval</span>
          <Button size="sm" variant="outline" onClick={() => setSelected(pending.map((r) => r.id))}>Select all</Button>
          <Button size="sm" disabled={selected.length === 0} onClick={() => setDeciding({ ids: selected, initial: 'approved' })}>Approve selected ({selected.length})</Button>
          <Button size="sm" variant="outline" disabled={selected.length === 0} onClick={() => setDeciding({ ids: selected, initial: 'rejected' })}>Reject selected</Button>
        </div>
      )}
      <ul className="space-y-3 xl:hidden">
        {loading && !data ? <li className="h-24 animate-pulse rounded-xl bg-surface-muted" /> : data?.items.map((r) => (
          <li key={r.id} className={`space-y-3 rounded-xl border border-border p-4 ${!r.passed ? 'border-danger/30 bg-danger-soft/40' : r.warning ? 'border-warn/30 bg-warn-soft/40' : 'bg-surface'}`}>
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="truncate font-semibold">{names.get(r.equipment_id)}</p>
                <p className="text-sm text-ink-muted">{label(r.stage)}{r.retest_of_id && <Badge className="ml-1">Retest</Badge>} - {fmtDateTime(r.recorded_at, timezone)}</p>
              </div>
              <span className="flex shrink-0 items-center gap-2">
                {canReview && !r.reviewed_at && !r.rejected_at && !r.waiting_for_time_out && r.recorded_by !== me?.id && <input type="checkbox" className="h-5 w-5" aria-label={`Select reading ${r.id}`} checked={selected.includes(r.id)} onChange={() => toggle(r.id)} />}
                <Badge tone={!r.passed ? 'critical' : r.warning ? 'warn' : 'ok'}>{!r.passed ? 'Fail' : r.warning ? 'Approaching limit' : 'Pass'}</Badge>
              </span>
            </div>
            <dl className="grid grid-cols-2 gap-3 text-sm">
              <div><dt className="text-xs text-ink-muted">Value</dt><dd className="font-medium">{valueOf(r)}</dd></div>
              <div><dt className="text-xs text-ink-muted">Limits</dt><dd>{limitsOf(r)}</dd></div>
              {r.reference && <div><dt className="text-xs text-ink-muted">Reference</dt><dd>{referenceOf(r)}{r.reference && LABELLED.test(r.reference) && <> <button type="button" className="text-xs font-medium text-brand underline" onClick={() => setTracing(r.reference)}>Trace this batch</button></>}</dd></div>}
              {r.cooked_from && <div><dt className="text-xs text-ink-muted">{r.cooked_from.kind === 'Cooling' ? 'Cooled' : 'Cooked'}</dt><dd>{r.cooked_from.value ?? '-'} {r.cooked_from.unit ?? '°C'}{r.cooked_from.kind === 'Cooling' ? ' at time in,' : ' core,'} {fmtDateTime(r.cooked_from.recorded_at, timezone)}{r.cooked_from.point ? ` (${r.cooked_from.point})` : ''}</dd></div>}
              <div><dt className="text-xs text-ink-muted">Recorded by</dt><dd>{r.recorded_by_name}</dd></div>
            </dl>
            <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
              {r.corrective_action && <StatusBadge status={r.corrective_action.status} />}
              {r.late_minutes ? <Badge tone="critical">Late by {fmtLate(r.late_minutes)}</Badge> : null}
              {r.capa && <Link className="text-xs font-medium text-brand underline" to={`/capa?open=${r.capa.id}`}>{r.capa.number}</Link>}
              {approvalOf(r)}
            </div>
          </li>
        ))}
      </ul>
      <div className="hidden xl:block">
      <Table>
        <thead>
          <tr>{canReview && <Th />}<Th>Time</Th><Th>Monitoring point</Th><Th>Check</Th><Th>Value</Th><Th>Reference</Th><Th>Limits</Th><Th>Result</Th><Th>By</Th><Th>Approval</Th></tr>
        </thead>
        <tbody>
          {loading && !data ? <SkeletonRows cols={10} /> : data?.items.map((r) => (
            <tr key={r.id} className={!r.passed ? 'bg-danger-soft/50' : r.warning ? 'bg-warn-soft/50' : undefined}>
              {canReview && (
                <Td>{!r.reviewed_at && !r.rejected_at && !r.waiting_for_time_out && r.recorded_by !== me?.id && <input type="checkbox" aria-label={`Select reading ${r.id}`} checked={selected.includes(r.id)} onChange={() => toggle(r.id)} />}</Td>
              )}
              <Td>{fmtDateTime(r.recorded_at, timezone)}</Td>
              <Td className="font-medium">{names.get(r.equipment_id)}</Td>
              <Td>{label(r.stage)}{r.retest_of_id && <Badge className="ml-1">Retest</Badge>}</Td>
              <Td>{r.value_type === 'signature' || r.value_type === 'image' ? <AuthImage name={r.display} alt={r.value_type === 'signature' ? 'Signature' : 'Image'} /> : r.display}</Td>
              <Td>{referenceOf(r) ?? '-'}{r.reference && LABELLED.test(r.reference) && <> <button type="button" className="text-xs font-medium text-brand underline" onClick={() => setTracing(r.reference)}>Trace</button></>}</Td>
              <Td>{r.value_type === 'yes_no' ? 'Must be Yes' : r.value_type === 'number' ? `${r.min_limit ?? '-'} to ${r.max_limit ?? '-'}` : '-'}</Td>
              <Td>
                <Badge tone={!r.passed ? 'critical' : r.warning ? 'warn' : 'ok'}>{!r.passed ? 'Fail' : r.warning ? 'Approaching limit' : 'Pass'}</Badge>
                {r.corrective_action && <span className="ml-1"><StatusBadge status={r.corrective_action.status} /></span>}
                {r.late_minutes ? <span className="ml-1"><Badge tone="critical">Late by {fmtLate(r.late_minutes)}</Badge></span> : null}
                {r.capa && <Link className="ml-1 text-xs font-medium text-brand underline" to={`/capa?open=${r.capa.id}`}>{r.capa.number}</Link>}
              </Td>
              <Td>{r.recorded_by_name}</Td>
              <Td>
                {r.reviewed_at ? <Badge tone="ok">Approved by {r.reviewed_by_name}</Badge>
                  : r.rejected_at ? <span><Badge tone="critical">Rejected by {r.rejected_by_name}</Badge><span className="mt-1 block text-xs text-ink-muted">{r.reject_reason}</span></span>
                  : r.waiting_for_time_out ? <Badge tone="warn" title="A time in goes for approval together with its time out">Waiting for the time out</Badge>
                  : canReview && r.recorded_by !== me?.id ? (
                    <DecisionButtons compact onApprove={() => setDeciding({ ids: [r.id], initial: 'approved' })} onReject={() => setDeciding({ ids: [r.id], initial: 'rejected' })} />
                  ) : <Badge title={r.recorded_by === me?.id ? 'You recorded this, so someone else approves it' : 'Waiting for a supervisor or manager'}>Awaiting approval</Badge>}
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
      </div>
      {data?.items.length === 0 && <EmptyState title="No checks recorded for this selection" />}
      <UnlinkedBatchesModal open={showUnlinked} locationId={locationId} timezone={timezone} onClose={() => setShowUnlinked(false)} onTrace={(l) => { setShowUnlinked(false); setTracing(l) }} />
      <BatchTraceModal label={tracing} locationId={locationId} timezone={timezone} onClose={() => setTracing(null)} />
      <DecisionDialog open={deciding !== null} initial={deciding?.initial} title={`Approve or reject ${deciding?.ids.length ?? 0} reading${deciding?.ids.length === 1 ? '' : 's'}`}
        subject="A rejected reading is recorded again by the person who took it, and the check shows as due until they do." onClose={() => setDeciding(null)} onDecide={decide} />
      {data && <Pagination page={page} size={SIZE} total={data.total} onPage={setPage} />}
    </div>
  )
}
