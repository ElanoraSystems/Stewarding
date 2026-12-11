import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { DateInput } from '@/components/ui/date-input'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { SignedNumberInput } from '@/components/ui/signed-number-input'
import { api } from '@/lib/api'
import { useRun, useToast } from '@/lib/toast'
import { LabelActions } from '@/pages/trace/LabelActions'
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
export const DEFROST_METHODS = [['chiller', 'In the chiller (0 to 4 C)'], ['cold_water', 'Under cold running water'], ['microwave', 'Microwave'], ['other', 'Other (type it)']] as const

export function ThawModal({ lot, limits, left, unit, onClose, onDone }: Props & { left?: number | null; unit?: string | null }) {
  const run = useRun()
  const toast = useToast()
  const [temp, setTemp] = useState('')
  const [startedAt, setStartedAt] = useState('')  // empty is now; the field shows the time of opening and is sent only if it was changed
  const [changed, setChanged] = useState(false)
  const [finishedAt, setFinishedAt] = useState('')
  const [core, setCore] = useState('')
  const [method, setMethod] = useState('')  // how it is defrosted, chosen every time
  const [methodOther, setMethodOther] = useState('')
  const [labelFor, setLabelFor] = useState<{ id: number; code: string } | null>(null)  // after saving: the new label to print, so the old frozen one is replaced
  const nowLocal = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)
  const measured = left != null && left > 0 && !!unit
  const [amount, setAmount] = useState(measured ? String(left) : '')
  const qty = Number(amount)
  const badAmount = measured && (!Number.isFinite(qty) || qty <= 0 || qty > left!)
  const partial = measured && !badAmount && qty < left!
  const value = Number(temp)
  const outside = temp !== '' && Number.isFinite(value) && (value < limits.in_min || value > limits.in_max)

  async function save(event: FormEvent) {
    event.preventDefault()
    let note = ''
    let made: { id: number; code: string } = { id: lot.id, code: lot.code }
    const ok = await run(async () => {
      const got = (await api<{ id: number; code: string; monitoring?: { note: string } | null }>(`/lots/${lot.id}/thaw`, { method: 'POST', body: { temp_c: value, method, ...(method === 'other' ? { method_other: methodOther.trim() } : {}), ...(partial ? { qty } : {}), ...(startedAt && changed ? { started_at: new Date(startedAt).toISOString() } : {}), ...(finishedAt ? { finished_at: new Date(finishedAt).toISOString(), core_temp_c: Number(core) } : {}) } }))
      note = got?.monitoring?.note ?? ''
      if (got?.id) made = { id: got.id, code: got.code }
    }, partial ? 'Defrosted part split off as its own lot: print its label' : 'Lot defrosted: reprint its label')
    if (ok) {
      toast('ok', `${note ? `${note}. ` : ''}Press "Defrosting finished" on the lot when it is fully defrosted`)
      onDone()
      setLabelFor(made)
    }
  }

  if (labelFor) {
    return (
      <Modal open onClose={onClose} size="md" title={`Print the new label for ${labelFor.code}`}
        description="The food is now defrosted with a new use-by. Print this label and take the old frozen label off."
        footer={<Button type="button" onClick={onClose}>Done</Button>}>
        <LabelActions ids={[labelFor.id]} />
      </Modal>
    )
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Start defrosting ${lot.code}`}
      description="Record the temperature as defrosting starts. The defrosted use-by counts from the time in. Portions frozen again afterwards are flagged as possibly refrozen."
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="thaw-form" disabled={temp === '' || !Number.isFinite(value) || badAmount || method === '' || (method === 'other' && methodOther.trim() === '') || (finishedAt !== '' && (core === '' || !Number.isFinite(Number(core))))}>Start defrosting</Button></>}>
      <form id="thaw-form" onSubmit={save} className="space-y-3">
        {measured && (
          <Field label={`How much are you defrosting? (${unit}), ${left} ${unit} left`}>
            <input className="h-10 w-full rounded-md border border-border bg-surface px-3 text-sm" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} required />
          </Field>
        )}
        {badAmount && <p role="alert" className="text-sm text-danger">Enter an amount above 0 and up to {left} {unit}.</p>}
        {partial && <p className="text-sm text-muted-foreground">{qty} {unit} is split off as its own defrosted lot. The other {Math.round((left! - qty) * 1000) / 1000} {unit} stays frozen.</p>}
        <Field label={`Temperature going in (C), frozen is ${limits.in_min} to ${limits.in_max}`}>
          <SignedNumberInput value={temp} onChange={setTemp} required />
        </Field>
        {outside && <p role="alert" className="text-sm text-danger">This is outside {limits.in_min} to {limits.in_max} C. It will be recorded with a warning.</p>}
        <Field label="Method of defrosting">
          <Select value={method} onChange={(e) => setMethod(e.target.value)} required>
            <option value="">Choose how it is defrosted</option>
            {DEFROST_METHODS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </Select>
        </Field>
        {method === 'other' && <Field label="Describe the method"><Input maxLength={30} value={methodOther} onChange={(e) => setMethodOther(e.target.value)} required /></Field>}
        <Field label="Time in (date and time)"><DateInput withTime value={startedAt || nowLocal} max={nowLocal} onChange={(v) => { setStartedAt(v); setChanged(true) }} /></Field>
        <Field label="Time out (optional, only if it has already finished)"><DateInput withTime max={nowLocal} value={finishedAt} onChange={setFinishedAt} /></Field>
        {finishedAt && <Field label="Core temperature at the time out (C)"><SignedNumberInput value={core} onChange={setCore} required /></Field>}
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
    let note = ''
    const ok = await run(async () => {
      const got = await api<{ completed: boolean; monitoring?: { note: string } | null }>(`/lots/${lot.id}/defrosted`, { method: 'POST', body: { fully_defrosted: full, temp_c: value } })
      completed = got.completed
      note = got.monitoring?.note ?? ''
    }, 'Defrost recorded')
    if (ok) {
      if (note) toast('ok', note)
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
