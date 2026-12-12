import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { fmtDateTime } from '@/lib/format'
import { qs, useApi } from '@/lib/useApi'

interface TraceStep { id: number; kind: string; point: string; stage: string; phase: string | null; at: string; value: number | null; unit: string | null; passed: boolean | null; joined_by: 'link' | 'name'; recorded_by_name?: string | null }
interface Trace { label: string; steps: TraceStep[]; summary: { cooked: boolean; cooled: boolean; defrosted: number; reheated: number; failed: number; by_name_only: number } }

export const LABELLED = /^.+ · \d{1,2} \w{3} \d{4} · #\d+$/  // "Chicken curry · 3 Dec 2026 · #1"

/** Every step one cooked batch went through, in order: cooking, cooling, defrosting, reheating, with temperatures and times. */
export function BatchTraceModal({ label, locationId, timezone, onClose }: { label: string | null; locationId: number | null; timezone?: string; onClose: () => void }) {
  const { data, loading } = useApi<Trace>(label ? `/monitoring/batch-trace${qs({ label, location_id: locationId })}` : null)
  return (
    <Modal open={label !== null} title="Batch trace" description={label ?? undefined} onClose={onClose}>
      {loading && !data ? <p className="text-sm text-ink-muted">Loading...</p> : !data || data.steps.length === 0 ? <p className="text-sm text-ink-muted">No steps were found for this batch.</p> : (
        <div className="space-y-3">
          <p className="text-sm text-ink-muted">
            {data.summary.cooked ? 'Cooked' : 'Cooking not recorded'} · {data.summary.cooled ? 'cooled' : 'not cooled'} · defrosted {data.summary.defrosted}× · reheated {data.summary.reheated}×
            {data.summary.failed > 0 && <> · <Badge tone="critical">{data.summary.failed} failed</Badge></>}
          </p>
          {data.summary.by_name_only > 0 && <p className="rounded-lg bg-warn-soft px-3 py-2 text-xs">{data.summary.by_name_only} step{data.summary.by_name_only === 1 ? ' was' : 's were'} joined to this batch by its name only, not by a tapped link. Check they are really this batch.</p>}
          <ol className="space-y-0 border-l-2 border-border pl-4">
            {data.steps.map((s) => (
              <li key={s.id} className="relative pb-3 last:pb-0">
                <span className={`absolute -left-[1.4rem] top-1.5 h-3 w-3 rounded-full ${s.passed === false ? 'bg-danger' : 'bg-brand'}`} />
                <p className="text-sm font-medium">{s.kind}: {s.stage}{s.value != null && <span className="ml-2 font-normal">{s.value} {s.unit ?? '°C'}</span>} {s.passed === false ? <Badge tone="critical">Fail</Badge> : s.passed ? <Badge tone="ok">Pass</Badge> : null}</p>
                <p className="text-xs text-ink-muted">{fmtDateTime(s.at, timezone)} · {s.point}{s.recorded_by_name ? ` · ${s.recorded_by_name}` : ''}{s.joined_by === 'name' && s.kind !== 'Cooking' ? ' · joined by name' : ''}</p>
              </li>
            ))}
          </ol>
        </div>
      )}
    </Modal>
  )
}
