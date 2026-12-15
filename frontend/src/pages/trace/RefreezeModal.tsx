import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { useRun } from '@/lib/toast'
import { LabelActions } from '@/pages/trace/LabelActions'
import type { Lot } from '@/pages/trace/types'

/** Defrosted food goes back in the freezer. Same lot, same quantity and packs; the label then reads "possibly refrozen". */
export function RefreezeModal({ lot, onClose, onDone }: { lot: Lot; onClose: () => void; onDone: () => void }) {
  const run = useRun()
  const [reason, setReason] = useState('')
  const [vacuum, setVacuum] = useState(false)
  const [done, setDone] = useState(false)

  async function save(event: FormEvent) {
    event.preventDefault()
    if (await run(() => api(`/lots/${lot.id}/refreeze`, { body: { reason: reason.trim(), vacuum_packed: vacuum } }), 'Frozen again')) {
      setDone(true)
      onDone()
    }
  }

  if (done) {
    return (
      <Modal open onClose={onClose} size="md" title={`Print the new label for ${lot.code}`}
        description="It is frozen again with the same quantity and packs. The label says possibly refrozen. Print it and take the old label off."
        footer={<Button type="button" onClick={onClose}>Done</Button>}>
        <LabelActions ids={[lot.id]} packs={lot.pack_count ?? undefined} />
      </Modal>
    )
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Freeze ${lot.code} again`}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="refreeze-form" disabled={reason.trim().length < 3}>Freeze again</Button></>}>
      <form id="refreeze-form" onSubmit={save} className="space-y-3">
        <p className="rounded-lg bg-surface-muted p-3 text-sm">
          {lot.code} goes back to frozen with the same quantity and packs. It is marked possibly refrozen, its use-by cannot be later than the defrosted use-by. If it is defrosted again, the new use-by counts from that defrost and the lot is flagged as defrosted more than once.
        </p>
        <Field label="Why is it frozen again?"><Input autoFocus maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={vacuum} onChange={(e) => setVacuum(e.target.checked)} /> Vacuum packed</label>
      </form>
    </Modal>
  )
}
