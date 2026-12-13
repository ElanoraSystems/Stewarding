import { Modal } from '@/components/ui/modal'
import { fmtDateTime } from '@/lib/format'
import { qs, useApi } from '@/lib/useApi'

interface Item { id: number; kind: string; point: string; reference: string; at: string; recorded_by_name: string | null; maybe: string | null }

/** Reheating and Defrosting entries whose dish name matched no cooled batch: a typo, or a dish cooked elsewhere. */
export function UnlinkedBatchesModal({ open, locationId, timezone, onClose, onTrace }: { open: boolean; locationId: number | null; timezone?: string; onClose: () => void; onTrace: (label: string) => void }) {
  const { data, loading } = useApi<Item[]>(open && locationId ? `/monitoring/unlinked${qs({ location_id: locationId, days: 30 })}` : null)
  return (
    <Modal open={open} title="Not linked to a cooled batch" description="Reheating and Defrosting entries from the last 30 days whose dish name matched no cooling record." onClose={onClose}>
      {loading && !data ? <p className="text-sm text-ink-muted">Loading...</p> : !data || data.length === 0 ? <p className="text-sm text-ink-muted">Everything is linked to a cooled batch.</p> : (
        <ul className="divide-y divide-border text-sm">
          {data.map((x) => (
            <li key={x.id} className="space-y-0.5 py-2">
              <p className="font-medium">{x.reference} <span className="font-normal text-ink-muted">· {x.kind}</span></p>
              <p className="text-xs text-ink-muted">{fmtDateTime(x.at, timezone)} · {x.point}{x.recorded_by_name ? ` · ${x.recorded_by_name}` : ''}</p>
              {x.maybe ? <p className="text-xs">Did they mean <button type="button" className="font-medium text-brand underline" onClick={() => onTrace(x.maybe!)}>{x.maybe}</button>?</p> : <p className="text-xs text-ink-muted">No similar cooled batch. It may have come from elsewhere.</p>}
            </li>
          ))}
        </ul>
      )}
    </Modal>
  )
}
