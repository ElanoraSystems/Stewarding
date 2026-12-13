import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { useRun } from '@/lib/toast'
import type { Lot } from '@/pages/trace/types'

export interface UndoResult { code: string; undone: string; restored: 'frozen' | 'quantity' }

/** A manager takes back a defrost entered by mistake, while nothing has been made from the lot. */
export function UndoDefrostModal({ lot, part, onClose, onDone }: { lot: Lot; part: boolean; onClose: () => void; onDone: (result: UndoResult) => void }) {
  const run = useRun()
  const [reason, setReason] = useState('')

  async function save(event: FormEvent) {
    event.preventDefault()
    let result: UndoResult | undefined
    const ok = await run(async () => { result = await api<UndoResult>(`/lots/${lot.id}/undo-defrost`, { body: { reason: reason.trim() } }) }, 'Defrost undone')
    if (ok && result) {
      onClose()
      onDone(result)
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Undo the defrost of ${lot.code}`}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="undo-defrost-form" disabled={reason.trim().length < 3}>Undo defrost</Button></>}>
      <form id="undo-defrost-form" onSubmit={save} className="space-y-3">
        <p className="rounded-lg bg-surface-muted p-3 text-sm">
          {part
            ? `${lot.code} is cancelled and its quantity goes back to the frozen lot it was taken from.`
            : `${lot.code} goes back to frozen with its old use-by date.`}
          {' '}Its defrost history is removed and its Defrosting log entries are rejected with your reason. This is only possible until the lot is used.
        </p>
        <Field label="Why is it undone?"><Input autoFocus maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <p className="text-xs text-ink-muted">The undo (who, when and why) stays in the audit log.</p>
      </form>
    </Modal>
  )
}
