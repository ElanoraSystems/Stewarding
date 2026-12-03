import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { fmtDate, fmtDateTime } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { useApi } from '@/lib/useApi'

interface Approved { id: number; description: string; checklist: string; location_id: number; local_date: string; done_by: string; approved_by: string; approved_at: string }

/** Checklist tasks approved in the last week. Whoever holds the revoke authority can undo a mistaken approval so staff redo the task. */
export function ApprovedTasks({ onChanged }: { onChanged: () => void }) {
  const { me } = useAuth()
  const run = useRun()
  const [revoking, setRevoking] = useState<Approved | null>(null)
  const [reason, setReason] = useState('')
  const list = useApi<{ tasks: Approved[]; days: number }>('/approvals/approved')
  const places = new Map((me?.locations ?? []).map((l) => [l.id, l.name]))
  const canRevoke = me?.permissions.includes('checklist.revoke') ?? false

  async function revoke() {
    if (!revoking) return
    if (await run(() => api(`/checklists/instances/${revoking.id}/revoke`, { body: { reason } }), 'Approval revoked')) {
      setRevoking(null)
      setReason('')
      list.reload()
      onChanged()
    }
  }

  return (
    <section aria-label="Recently approved" className="space-y-2">
      <p className="text-xs text-ink-muted">Approved in the last {list.data?.days ?? 7} days{canRevoke ? '. Revoke one approved by mistake and staff can redo it.' : '.'}</p>
      {list.loading && !list.data ? <Skeleton className="h-24 w-full" /> : !list.data || list.data.tasks.length === 0
        ? <EmptyState title="No tasks approved in the last 7 days" />
        : (
          <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-surface">
            {list.data.tasks.map((t) => (
              <li key={t.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2">
                <div className="min-w-0 flex-1 basis-56">
                  <p className="text-sm font-medium">{t.description}</p>
                  <p className="text-xs text-ink-muted">{t.checklist} · {places.get(t.location_id) ?? ''} · {fmtDate(t.local_date)} · done by {t.done_by} · approved by {t.approved_by} {fmtDateTime(t.approved_at)}</p>
                </div>
                {canRevoke && <Button size="sm" variant="outline" className="text-danger" onClick={() => { setReason(''); setRevoking(t) }}>Revoke approval</Button>}
              </li>
            ))}
          </ul>
        )}
      <Modal open={revoking !== null} title="Revoke approval" onClose={() => setRevoking(null)}>
        <div className="space-y-3">
          <p className="text-sm">{revoking?.description}</p>
          <p className="text-sm text-ink-muted">The task reopens as not done so staff can fill it in again. The original entry stays in the audit log and the revoke is recorded against your name.</p>
          <Field label="Reason for revoking"><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setRevoking(null)}>Cancel</Button>
            <Button variant="danger" disabled={reason.trim().length < 5} onClick={revoke}>Revoke</Button>
          </div>
        </div>
      </Modal>
    </section>
  )
}
