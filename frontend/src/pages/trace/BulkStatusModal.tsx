import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { useRun, useToast } from '@/lib/toast'

interface Result { changed: number; codes: string[]; skipped: { id: number; code: string | null; why: string }[] }

/** Marks one or several lots used up (all of it eaten or sent out) or discarded (thrown away, with a reason) after the person confirms. */
export function BulkStatusModal({ ids, status, onClose, onDone }: { ids: number[]; status: 'used_up' | 'discarded'; onClose: () => void; onDone: () => void }) {
  const run = useRun()
  const toast = useToast()
  const [note, setNote] = useState('')
  const used = status === 'used_up'
  const many = ids.length > 1

  async function save(event: FormEvent) {
    event.preventDefault()
    let result: Result | null = null
    const ok = await run(async () => {
      result = await api<Result>('/lots/status-bulk', { body: { ids, status, ...(note.trim() ? { note: note.trim() } : {}) } })
    }, used ? 'Marked as used up' : 'Discarded')
    if (ok) {
      const skipped = (result as Result | null)?.skipped ?? []
      if (skipped.length > 0) toast('error', `Not changed: ${skipped.map((s) => `${s.code ?? s.id} (${s.why})`).join(', ')}`)
      onDone()
      onClose()
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={used ? `Mark ${many ? `${ids.length} lots` : 'this lot'} as used up` : `Discard ${many ? `${ids.length} lots` : 'this lot'}`}
      description={used ? 'Everything of it has been used or sent out. It moves to History and no longer shows with the live lots.' : 'It is thrown away. It moves to History with the reason you give.'}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="bulk-status-form" variant={used ? 'default' : 'danger'} disabled={!used && note.trim().length < 3}>{used ? 'Mark as used up' : 'Discard'}</Button></>}>
      <form id="bulk-status-form" onSubmit={save} className="space-y-3">
        <Field label={used ? 'Note (optional)' : 'Why is it discarded?'}><Input autoFocus maxLength={300} required={!used} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </form>
    </Modal>
  )
}
