import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { useRun } from '@/lib/toast'
import type { Lot } from '@/pages/trace/types'

/** Some packs of a portion lot were used: the packs left go down, and the lot is marked used up when none are left. */
export function UsedSomeModal({ lot, onClose, onDone }: { lot: Lot; onClose: () => void; onDone: () => void }) {
  const run = useRun()
  const left = lot.packs_left ?? lot.pack_count ?? 0
  const [packs, setPacks] = useState('1')
  const [note, setNote] = useState('')
  const n = Number(packs)
  const bad = !Number.isInteger(n) || n < 1 || n > left

  async function save(event: FormEvent) {
    event.preventDefault()
    const ok = await run(() => api(`/lots/${lot.id}/use`, { body: { packs: n, ...(note.trim() ? { note: note.trim() } : {}) } }), n === left ? 'All packs used: lot marked as used up' : `${left - n} pack${left - n === 1 ? '' : 's'} left`)
    if (ok) {
      onDone()
      onClose()
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Used some of ${lot.code}`} description={`${left} of ${lot.pack_count} packs left (${lot.pack_description ?? 'portions'}). The lot is marked used up when none are left.`}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="used-some-form" disabled={bad}>Record</Button></>}>
      <form id="used-some-form" onSubmit={save} className="space-y-3">
        <Field label="How many packs were used?"><Input autoFocus type="number" min={1} max={left} step={1} required value={packs} onChange={(e) => setPacks(e.target.value)} /></Field>
        <Field label="Note (optional)"><Input maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {n === left && !bad && <p className="text-sm text-ink-muted">That is all of them, so the lot moves to History.</p>}
      </form>
    </Modal>
  )
}
