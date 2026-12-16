import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { useRun } from '@/lib/toast'
import type { Lot } from '@/pages/trace/types'

export interface UndoCutResult { code: string; undone: string; restored_to: string }

/** A manager takes back a portion cut by mistake, while nothing has been done with it. */
export function UndoCutModal({ lot, onClose, onDone }: { lot: Lot; onClose: () => void; onDone: (result: UndoCutResult) => void }) {
  const run = useRun()
  const [reason, setReason] = useState('')

  async function save(event: FormEvent) {
    event.preventDefault()
    let result: UndoCutResult | undefined
    const ok = await run(async () => { result = await api<UndoCutResult>(`/lots/${lot.id}/undo-cut`, { body: { reason: reason.trim() } }) }, 'Cut undone')
    if (ok && result) {
      onClose()
      onDone(result)
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Undo the cut of ${lot.code}`}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="undo-cut-form" disabled={reason.trim().length < 3}>Undo this cut</Button></>}>
      <form id="undo-cut-form" onSubmit={save} className="space-y-3">
        <p className="rounded-lg bg-surface-muted p-3 text-sm">
          {lot.code} is cancelled and its quantity, waste included, goes back to the lot it was cut from. This is only possible until the portion is issued, used, portioned again or checked.
        </p>
        <Field label="Why is it undone?"><Input autoFocus maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <p className="text-xs text-ink-muted">The undo (who, when and why) stays in the lot's history and the audit log.</p>
      </form>
    </Modal>
  )
}
