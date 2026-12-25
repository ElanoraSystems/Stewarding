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
import { useRecentActivity } from '@/components/RecentActivityNotice'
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
export const BACK_DATED_REASONS = [['forgot', 'Forgot to record it on the day'], ['busy', 'Recorded late after a busy shift'], ['system_down', 'The app or tablet was not available'], ['paper_record', 'Entered from a paper record']] as const
export const DEFROST_METHODS = [['chiller', 'In the chiller (0 to 4 C)'], ['cold_water', 'Under cold running water'], ['microwave', 'Microwave'], ['other', 'Other (type it)']] as const

export function ThawModal({ lot, limits, left, unit, onClose, onDone, onPortion }: Props & { left?: number | null; unit?: string | null; onPortion?: (defrosted: { id: number; code: string }) => void }) {
  const run = useRun()
  const toast = useToast()
  const recent = useRecentActivity(lot.id, 'cut')  // the same defrost saved twice a moment apart is questioned first
  const [temp, setTemp] = useState('')
  const [startedAt, setStartedAt] = useState('')  // empty is now; the field shows the time of opening and is sent only if it was changed
  const [changed, setChanged] = useState(false)
  const [backReason, setBackReason] = useState('forgot')  // a back-dated defrost that already ran past its use-by is recorded only with a reason
  const [finishedAt, setFinishedAt] = useState('')
  const [core, setCore] = useState('')
  const [method, setMethod] = useState('')  // how it is defrosted, chosen every time
  const [methodOther, setMethodOther] = useState('')
  const [labelFor, setLabelFor] = useState<{ id: number; code: string; packs: number; usable: boolean } | null>(null)  // after saving: the new label to print, so the old frozen one is replaced
  const nowLocal = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)
  const measured = left != null && left > 0 && !!unit
  const packSize = lot.pack_count && lot.pack_count > 1 && lot.qty ? lot.qty / lot.pack_count : null  // a lot counted in packs: the weight of one
  const packsLeft = measured && packSize ? Math.floor(left! / packSize + 1e-6) : 0
  const [by, setBy] = useState<'packs' | 'weight'>(packSize && packsLeft > 0 ? 'packs' : 'weight')
  const [packsText, setPacksText] = useState(String(packsLeft))
  const [splitText, setSplitText] = useState('')  // by weight: cut what is taken into this many packs
  const packsMode = by === 'packs' && !!packSize && packsLeft > 0
  const nPacks = Number(packsText)
  const [amount, setAmount] = useState(measured ? String(left) : '')
  const qty = packsMode ? Math.round(nPacks * packSize! * 1000) / 1000 : Number(amount)
  const split = Number(splitText)
  const badSplit = !packsMode && splitText !== '' && (!Number.isInteger(split) || split < 1 || split > 1000)
  const badAmount = measured && (packsMode ? !Number.isInteger(nPacks) || nPacks < 1 || nPacks > packsLeft : !Number.isFinite(qty) || qty <= 0 || qty > left!)
  const partial = measured && !badAmount && qty < left! - 1e-9
  const packsOut = packsMode ? (partial ? nPacks : packsLeft) : split > 1 ? split : 0  // how many packs the defrosted food is in, 0 for one container
  const value = Number(temp)
  const outside = temp !== '' && Number.isFinite(value) && (value < limits.in_min || value > limits.in_max)

  async function save(event: FormEvent) {
    event.preventDefault()
    let note = ''
    let made: { id: number; code: string; packs: number; usable: boolean } = { id: lot.id, code: lot.code, packs: 0, usable: true }
    const ok = await run(async () => {
      const got = (await api<{ id: number; code: string; packs?: number; past_use_by?: boolean; monitoring?: { note: string } | null }>(`/lots/${lot.id}/thaw`, { method: 'POST', body: { temp_c: value, method, ...(method === 'other' ? { method_other: methodOther.trim() } : {}), ...(packsMode ? (partial ? { packs: nPacks } : {}) : { ...(partial || split > 1 ? { qty: partial ? qty : left } : {}), ...(split > 1 ? { packs: split } : {}) }), ...(startedAt && changed ? { started_at: new Date(startedAt).toISOString(), back_dated_reason: backReason } : {}), ...(finishedAt ? { finished_at: new Date(finishedAt).toISOString(), core_temp_c: Number(core) } : {}) } }))
      note = got?.monitoring?.note ?? ''
      const whole = !partial && measured && left! < (lot.qty ?? 0) - 1e-9  // some of it went earlier: the pack numbers would not match
      if (got?.id) made = { id: got.id, code: got.code, packs: whole ? 0 : (got.packs ?? 0) > 1 ? got.packs! : 0, usable: !got.past_use_by }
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
        footer={<>{onPortion && labelFor.usable && <Button type="button" onClick={() => onPortion(labelFor)}>Portion this lot</Button>}<Button type="button" variant={onPortion && labelFor.usable ? 'outline' : 'default'} onClick={onClose}>Done</Button></>}>
        <LabelActions ids={[labelFor.id]} packs={labelFor.packs} />
      </Modal>
    )
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Start defrosting ${lot.code}`}
      description="Record the temperature as defrosting starts. The defrosted use-by counts from the time out, when it is fully defrosted (until then, from the time in). Portions frozen again afterwards are flagged as possibly refrozen."
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="thaw-form" disabled={!recent.ok || temp === '' || !Number.isFinite(value) || badAmount || badSplit || method === '' || (method === 'other' && methodOther.trim() === '') || (finishedAt !== '' && (core === '' || !Number.isFinite(Number(core))))}>Start defrosting</Button></>}>
      <form id="thaw-form" onSubmit={save} className="space-y-3">
        {recent.notice}
        {measured && packSize && packsLeft > 0 && (
          <div className="flex gap-1 rounded-lg border border-border p-1" role="group" aria-label="Defrost by">
            {([['packs', 'By number of packs'], ['weight', 'By weight']] as const).map(([key, text]) => (
              <button key={key} type="button" aria-pressed={by === key} onClick={() => setBy(key)} className={`min-h-9 flex-1 rounded-md px-3 text-sm font-medium ${by === key ? 'bg-brand text-brand-ink' : 'text-ink-muted hover:text-ink'}`}>{text}</button>
            ))}
          </div>
        )}
        {measured && packsMode && (
          <Field label={`How many packs? ${packsLeft} left, ${Math.round(packSize! * 1000) / 1000} ${unit} each`}>
            <input className="h-10 w-full rounded-md border border-border bg-surface px-3 text-sm" inputMode="numeric" value={packsText} onChange={(e) => setPacksText(e.target.value)} required />
          </Field>
        )}
        {measured && !packsMode && (
          <Field label={`How much are you defrosting? (${unit}), ${left} ${unit} left`}>
            <input className="h-10 w-full rounded-md border border-border bg-surface px-3 text-sm" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} required />
          </Field>
        )}
        {measured && !packsMode && (
          <Field label="Cut into packs (optional): how many packs?">
            <input className="h-10 w-full rounded-md border border-border bg-surface px-3 text-sm" inputMode="numeric" value={splitText} onChange={(e) => setSplitText(e.target.value)} placeholder="Leave empty for one container" />
          </Field>
        )}
        {badAmount && <p role="alert" className="text-sm text-danger">{packsMode ? `Enter a whole number of packs from 1 to ${packsLeft}.` : `Enter an amount above 0 and up to ${left} ${unit}.`}</p>}
        {badSplit && <p role="alert" className="text-sm text-danger">Enter a whole number of packs, or leave it empty.</p>}
        {!badAmount && !badSplit && packsOut > 1 && <p className="text-sm text-muted-foreground">{packsMode ? `${nPacks} pack${nPacks === 1 ? '' : 's'}` : `${packsOut} packs of ${Math.round((qty / packsOut) * 1000) / 1000} ${unit}`}{packsMode ? ` (${qty} ${unit})` : ''} will be defrosted{partial ? ' as their own lot' : ''}, with a label for each pack.</p>}
        {partial && <p className="text-sm text-muted-foreground">{qty} {unit} is split off as its own defrosted lot. The other {Math.round((left! - qty) * 1000) / 1000} {unit} stays frozen under its original label.</p>}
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
        {changed && (
          <Field label="Reason for a back-dated entry (needed if it is already past its use-by)">
            <Select value={backReason} onChange={(e) => setBackReason(e.target.value)}>
              {BACK_DATED_REASONS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </Select>
            <p className="mt-1 text-xs text-ink-muted">If the defrosted use-by has already passed, the lot is saved only as a record, past its use-by. It cannot be portioned or issued.</p>
          </Field>
        )}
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
