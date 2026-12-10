import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { useRun } from '@/lib/toast'
import type { Lot } from '@/pages/trace/types'

/** A manager permanently deletes a received lot and everything made from it. It cannot be undone, so the lot code has to be typed and a reason given. */
export function EraseLotModal({ lot, portions, checks, onClose }: { lot: Lot; portions: number; checks: number; onClose: () => void }) {
  const run = useRun()
  const navigate = useNavigate()
  const [code, setCode] = useState('')
  const [reason, setReason] = useState('')
  const ready = code.trim().toUpperCase() === lot.code.toUpperCase() && reason.trim().length >= 3

  async function save(event: FormEvent) {
    event.preventDefault()
    const ok = await run(() => api(`/lots/${lot.id}/erase`, { body: { confirm_code: code.trim(), reason: reason.trim() } }), 'Lot deleted')
    if (ok) {
      onClose()
      navigate('/traceability?tab=lots', { replace: true })
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Delete ${lot.code} for good`}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="erase-form" variant="danger" disabled={!ready}>Delete for good</Button></>}>
      <form id="erase-form" onSubmit={save} className="space-y-3">
        <p role="alert" className="rounded-lg bg-danger-soft p-3 text-sm text-danger">
          This deletes the lot, {portions === 0 ? 'its history' : `${portions} lot${portions === 1 ? '' : 's'} made from it, their history`}{checks > 0 ? ` and ${checks} monitoring record${checks === 1 ? '' : 's'} made from them` : ''}, and cannot be undone.
          Use it for lots entered by mistake or for testing. For food that was really received, mark it used up or discard it instead, so the record stays for traceability.
        </p>
        <Field label={`Type ${lot.code} to confirm`}><Input autoFocus autoComplete="off" value={code} onChange={(e) => setCode(e.target.value)} /></Field>
        <Field label="Why is it deleted?"><Input maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <p className="text-xs text-ink-muted">The deletion itself (who, when, why and which lots) stays in the audit log.</p>
      </form>
    </Modal>
  )
}
