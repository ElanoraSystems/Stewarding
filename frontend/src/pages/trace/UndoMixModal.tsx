import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { useRun } from '@/lib/toast'
import type { Lot } from '@/pages/trace/types'

export interface UndoMixResult { undone: string; restored: { lot: string; qty: number | null; unit: string | null; reopened: boolean }[] }

/** A manager or butcher takes back a mix made by mistake, while nothing has been done with it. */
export function UndoMixModal({ lot, onClose, onDone }: { lot: Lot; onClose: () => void; onDone: (result: UndoMixResult) => void }) {
  const run = useRun()
  const [reason, setReason] = useState('')

  async function save(event: FormEvent) {
    event.preventDefault()
    let result: UndoMixResult | undefined
    const ok = await run(async () => { result = await api<UndoMixResult>(`/lots/${lot.id}/undo-mix`, { body: { reason: reason.trim() } }) }, 'Mix undone')
    if (ok && result) {
      onClose()
      onDone(result)
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Undo the mix ${lot.code}`}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="undo-mix-form" disabled={reason.trim().length < 3}>Undo this mix</Button></>}>
      <form id="undo-mix-form" onSubmit={save} className="space-y-3">
        <p className="rounded-lg bg-surface-muted p-3 text-sm">
          {lot.code} is cancelled and each lot that went into it gets its amount back. A lot used up by this mix is active again. This is only possible until the mix is issued, used, portioned again or checked.
        </p>
        <Field label="Why is it undone?"><Input autoFocus maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <p className="text-xs text-ink-muted">The undo (who, when and why) stays in the lot's history and the audit log.</p>
      </form>
    </Modal>
  )
}
