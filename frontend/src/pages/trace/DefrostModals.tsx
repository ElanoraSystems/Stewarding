import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Modal } from '@/components/ui/modal'
import { SignedNumberInput } from '@/components/ui/signed-number-input'
import { api } from '@/lib/api'
import { useRun, useToast } from '@/lib/toast'
import type { Lot } from '@/pages/trace/types'

export interface DefrostLimits {
  in_min: number
  in_max: number
  out_min: number
  out_max: number
}

interface Props {
  lot: Lot
  limits: DefrostLimits
  onClose: () => void
  onDone: () => void
}

/** Starting to defrost a frozen lot: the temperature going in, as the defrosting log's time in. */
export function ThawModal({ lot, limits, onClose, onDone }: Props) {
  const run = useRun()
  const toast = useToast()
  const [temp, setTemp] = useState('')
  const value = Number(temp)
  const outside = temp !== '' && Number.isFinite(value) && (value < limits.in_min || value > limits.in_max)

  async function save(event: FormEvent) {
    event.preventDefault()
    const ok = await run(() => api(`/lots/${lot.id}/thaw`, { method: 'POST', body: { temp_c: value } }), 'Lot thawed: reprint its label')
    if (ok) {
      toast('ok', 'Press "Defrosting finished" on the lot when it is fully defrosted')
      onDone()
      onClose()
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Start defrosting ${lot.code}`}
      description="Record the temperature as defrosting starts. The thawed use-by counts from now, and the lot cannot be frozen again."
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="thaw-form" disabled={temp === '' || !Number.isFinite(value)}>Start defrosting</Button></>}>
      <form id="thaw-form" onSubmit={save} className="space-y-3">
        <Field label={`Temperature going in (C), frozen is ${limits.in_min} to ${limits.in_max}`}>
          <SignedNumberInput value={temp} onChange={setTemp} required />
        </Field>
        {outside && <p role="alert" className="text-sm text-danger">This is outside {limits.in_min} to {limits.in_max} C. It will be recorded with a warning.</p>}
      </form>
    </Modal>
  )
}

/** Defrosting is done: fully defrosted and the core temperature, as the defrosting log's time out. */
export function DefrostDoneModal({ lot, limits, onClose, onDone }: Props) {
  const run = useRun()
  const toast = useToast()
  const [temp, setTemp] = useState('')
  const [full, setFull] = useState(true)
  const value = Number(temp)
  const warm = temp !== '' && Number.isFinite(value) && value > limits.out_max
  const cold = temp !== '' && Number.isFinite(value) && value < limits.out_min

  async function save(event: FormEvent) {
    event.preventDefault()
    let completed = true
    const ok = await run(async () => {
      completed = (await api<{ completed: boolean }>(`/lots/${lot.id}/defrosted`, { method: 'POST', body: { fully_defrosted: full, temp_c: value } })).completed
    }, 'Defrost recorded')
    if (ok) {
      if (!completed) toast('ok', 'Not finished yet: check it again when it is fully defrosted')
      onDone()
      onClose()
    }
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Defrosting finished: ${lot.code}`}
      description={`Core temperature once defrosted should be ${limits.out_min} to ${limits.out_max} C. Warmer than that puts the lot on hold.`}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="defrost-form" disabled={temp === '' || !Number.isFinite(value)}>Record</Button></>}>
      <form id="defrost-form" onSubmit={save} className="space-y-3">
        <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={full} onChange={(e) => setFull(e.target.checked)} /> Fully defrosted</label>
        <Field label="Core temperature (C)"><SignedNumberInput value={temp} onChange={setTemp} required /></Field>
        {warm && <p role="alert" className="text-sm text-danger">Above {limits.out_max} C: the lot will be put on hold for a manager.</p>}
        {cold && <p role="alert" className="text-sm text-danger">Below {limits.out_min} C: it is still frozen inside, so defrosting is not finished.</p>}
      </form>
    </Modal>
  )
}
