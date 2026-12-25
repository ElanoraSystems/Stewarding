import { useState } from 'react'
import { LotPicker, type LotChoice } from '@/components/LotPicker'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { fmtDateTime } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'

interface Item { reading_id: number; reference: string; comment: string | null; at: string; by: string | null; point: string; location_id: number; match: { id: number; code: string; item: string | null; started_at: string } | null }

/** Defrosting log entries typed by name with no lot: a manager joins each to the lot it really was, so reports stop showing the same defrost twice. */
export function UnlinkedDefrostsModal({ open, locationId, onClose, onChanged }: { open: boolean; locationId?: number | null; onClose: () => void; onChanged?: () => void }) {
  const run = useRun()
  const { data, loading, reload } = useApi<Item[]>(open ? `/lots/unlinked-defrosts${qs({ location_id: locationId ?? undefined })}` : null)
  const [skipped, setSkipped] = useState<number[]>([])  // "not this": the suggestion is set aside, the entry stays in the list
  const [choosing, setChoosing] = useState<number | null>(null)
  const [other, setOther] = useState<LotChoice[]>([])
  const link = async (readingId: number, lotId: number) => {
    if (await run(() => api(`/lots/unlinked-defrosts/${readingId}/link`, { method: 'POST', body: { lot_id: lotId } }), 'Linked')) { setChoosing(null); setOther([]); reload(); onChanged?.() }
  }
  return (
    <Modal open={open} size="lg" title="Defrosting entries with no lot" description="Typed into the Defrosting log by name, in the last 30 days. Link each to its lot." onClose={onClose}>
      {loading && !data ? <p className="text-sm text-ink-muted">Loading...</p> : !Array.isArray(data) || data.length === 0 ? <p className="text-sm text-ink-muted">Every Defrosting entry is linked to a lot.</p> : (
        <ul className="divide-y divide-border text-sm">
          {data.map((x) => {
            const match = x.match && !skipped.includes(x.reading_id) ? x.match : null
            return (
              <li key={x.reading_id} className="space-y-1.5 py-3">
                <p className="font-medium">&quot;{x.reference}&quot;</p>
                <p className="text-xs text-ink-muted">{fmtDateTime(x.at)} · {x.point}{x.by ? ` · ${x.by}` : ''}{x.comment ? ` · ${x.comment}` : ''}</p>
                {match && (
                  <div className="flex flex-wrap items-center gap-2">
                    <span>Best match: <span className="font-semibold">{match.item} {match.code}</span> <span className="text-xs text-ink-muted">defrosted {fmtDateTime(match.started_at)}</span></span>
                    <Button type="button" size="sm" onClick={() => link(x.reading_id, match.id)}>Link</Button>
                    <Button type="button" size="sm" variant="outline" onClick={() => setSkipped((s) => [...s, x.reading_id])}>Not this</Button>
                  </div>
                )}
                {!match && choosing !== x.reading_id && <Button type="button" size="sm" variant="outline" onClick={() => { setChoosing(x.reading_id); setOther([]) }}>Choose the lot</Button>}
                {choosing === x.reading_id && (
                  <div className="space-y-2">
                    <LotPicker value={other} onChange={setOther} max={1} />
                    {other[0] && <Button type="button" size="sm" onClick={() => link(x.reading_id, other[0].id)}>Link to {other[0].code}</Button>}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </Modal>
  )
}
