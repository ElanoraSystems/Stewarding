import { CircleCheck } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { WorkLocationSelect } from '@/components/WorkLocationSelect'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { SignedNumberInput } from '@/components/ui/signed-number-input'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { ItemPicker } from '@/components/ItemPicker'
import type { Item } from '@/lib/useItems'
import { Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { fmtDateTime } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { useApi } from '@/lib/useApi'
import { LabelActions } from '@/pages/trace/LabelActions'
import { useStepMotion } from '@/lib/motion'
import { RECEIVED_CONDITIONS, type Lot } from '@/pages/trace/types'

interface FoodItem {
  id: number
  name: string
  food_group: string
  group_label: string
}

const QTY_UNITS = ['kg', 'g', 'l', 'ml', 'pcs', 'cases', 'packs']

const nowLocal = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)

const BLANK = { received_at: '', item: '', condition: 'chilled_raw', supplier: '', supplier_lot: '', produced_on: '', expiry_on: '', temp_c: '', qty: '', unit: '', tag_number: '', origin: '', note: '' }

export function ReceiveLotForm({ onSaved }: { onSaved: () => void }) {
  const run = useRun()
  const foods = useApi<FoodItem[]>('/lots/food-items')
  const suppliers = useApi<{ id: number; name: string }[]>('/lots/suppliers')
  const [locationId, setLocationId] = useState<number | null>(null)
  const [form, setForm] = useState(BLANK)
  const [now] = useState(nowLocal)  // the arrival time field shows the time of opening; it is sent only when it was changed
  const [made, setMade] = useState<Lot | null>(null)
  const [step, setStep] = useState<1 | 2 | 3>(1)  // 1 what and from whom, 2 dates and temperature, 3 check and confirm
  const set = (key: keyof typeof BLANK, value: string) => setForm((f) => ({ ...f, [key]: value }))
  // the shared picker searches by code and name; for food the "code" is its group, so typing a group narrows the list too
  const pickable = (foods.data ?? []).map((f) => ({ id: f.id, code: f.group_label, name: f.name, unit: '' }) as Item)
  const group = foods.data?.find((f) => String(f.id) === form.item)?.food_group
  const needsOrigin = group === 'poultry' || group === 'red_meat'  // the label must say where meat came from

  const motion = useStepMotion(step)
  const step1Done = !!form.item && !!form.supplier && !!form.supplier_lot.trim() && locationId !== null && (!needsOrigin || !!form.origin.trim())
  const step2Done = form.qty === '' || !!form.unit

  async function save(event: FormEvent) {
    event.preventDefault()
    if (step === 1) { if (step1Done) setStep(2); return }  // Enter in an earlier step moves on instead of saving
    if (step === 2) { if (step2Done) setStep(3); return }
    let lot: Lot | null = null
    const ok = await run(async () => {
      lot = await api<Lot>('/lots', { body: {
        ...(form.received_at ? { received_at: new Date(form.received_at).toISOString() } : {}),
        food_item_id: Number(form.item), location_id: locationId, condition: form.condition, supplier_id: Number(form.supplier),
        supplier_lot: form.supplier_lot, produced_on: form.produced_on || null, expiry_on: form.expiry_on || null,
        temp_c: form.temp_c !== '' ? Number(form.temp_c) : null, qty: form.qty !== '' ? Number(form.qty) : null, unit: form.unit || null,
        tag_number: form.tag_number || null, origin: form.origin || null, note: form.note || null,
      } })
    }, 'Lot created')
    if (ok && lot) {
      setMade(lot)
      onSaved()
    }
  }

  if (!foods.data) return <Skeleton className="h-48 w-full" />
  if (made) {
    return (
      <div className="space-y-4 rounded-xl border border-border bg-surface p-5">
        {made.status === 'on_hold' && (
          <p role="alert" className="rounded-lg bg-danger-soft p-3 text-sm font-semibold text-danger">
            This delivery arrived too warm and is on hold. Keep it apart and do not use it until a manager releases it.
          </p>
        )}
        <p className="flex items-center gap-3 text-3xl font-semibold tracking-wide"><CircleCheck aria-hidden className="motion-pop h-8 w-8 shrink-0 text-ok" />{made.code}</p>
        <p className="text-sm">{made.item}{made.supplier ? ` from ${made.supplier}` : ''}. Use by <span className="font-semibold">{made.use_by ? fmtDateTime(made.use_by) : 'not set'}</span>.</p>
        {!made.use_by && <p className="text-sm text-warn">No expiry date was entered and no shelf-life rule applies, so this lot has no use-by date.</p>}
        <LabelActions ids={[made.id]} />
        <Button type="button" variant="outline" onClick={() => { setMade(null); setForm(BLANK); setStep(1) }}>Receive another</Button>
      </div>
    )
  }
  if (foods.data.length === 0) return <p className="text-sm text-ink-muted">No food items yet. Ask a manager to add them under Food items.</p>

  const foodName = foods.data.find((f) => String(f.id) === form.item)?.name ?? ''
  const supplierName = suppliers.data?.find((x) => String(x.id) === form.supplier)?.name ?? ''
  const conditionName = RECEIVED_CONDITIONS.find(([key]) => key === form.condition)?.[1] ?? ''
  const when = form.received_at || now
  const summary: [string, string][] = [
    ['Food', foodName], ['How it arrived', conditionName], ['Supplier', supplierName], ['Supplier lot or batch', form.supplier_lot],
    ['Received on', fmtDateTime(new Date(when).toISOString())], ['Temperature on arrival', form.temp_c !== '' ? `${form.temp_c} C` : ''],
    ['Production date', form.produced_on], ['Expiry date', form.expiry_on], ['Quantity', form.qty !== '' ? `${form.qty} ${form.unit}` : ''],
    ['Origin', form.origin], ['Tag number', form.tag_number], ['Note', form.note],
  ]
  const TITLES = ['What arrived and from whom', 'Dates, temperature and amount', 'Check and confirm']

  return (
    <form onSubmit={save} className="max-w-3xl space-y-4 rounded-xl border border-border bg-surface p-5">
      <ol aria-label="Steps" className="flex flex-wrap gap-2 text-sm">
        {TITLES.map((title, n) => (
          <li key={title} aria-current={step === n + 1 ? 'step' : undefined} className={`rounded-full border px-3 py-1 ${step === n + 1 ? 'border-brand bg-brand-soft font-medium text-brand-deep' : 'border-border text-ink-muted'}`}>{n + 1}. {title}</li>
        ))}
      </ol>
      <div key={step} className={motion}>
      {step === 1 && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Food item">
            <ItemPicker label="Food item" placeholder="Type to search food items" items={pickable} value={form.item} onChange={(id) => set('item', id)} />
          </Field>
          <WorkLocationSelect label="Received at" fill value={locationId} onChange={setLocationId} />
          <Field label="How it arrived">
            <Select value={form.condition} onChange={(e) => set('condition', e.target.value)}>
              {RECEIVED_CONDITIONS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </Select>
          </Field>
          <Field label="Supplier">
            <Select required value={form.supplier} onChange={(e) => set('supplier', e.target.value)}>
              <option value="">{suppliers.data?.length === 0 ? 'No suppliers yet' : 'Select a supplier'}</option>
              {suppliers.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </Select>
          </Field>
          <Field label="Supplier lot or batch number"><Input required maxLength={60} value={form.supplier_lot} onChange={(e) => set('supplier_lot', e.target.value)} /></Field>
          <Field label={needsOrigin ? 'Origin (country the meat comes from)' : 'Origin (optional)'}><Input required={needsOrigin} maxLength={60} placeholder="e.g. Australia" value={form.origin} onChange={(e) => set('origin', e.target.value)} /></Field>
          {group === 'seafood' && <Field label="Shellfish or harvest tag number"><Input maxLength={60} value={form.tag_number} onChange={(e) => set('tag_number', e.target.value)} /></Field>}
        </div>
      )}
      {step === 2 && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Received on (date and time)"><Input type="datetime-local" max={now} value={form.received_at || now} onChange={(e) => set('received_at', e.target.value)} /></Field>
          <Field label="Temperature on arrival (C)"><SignedNumberInput value={form.temp_c} onChange={(v) => set('temp_c', v)} /></Field>
          <Field label="Production date"><Input type="date" value={form.produced_on} onChange={(e) => set('produced_on', e.target.value)} /></Field>
          <Field label="Expiry date"><Input type="date" min={form.produced_on || undefined} value={form.expiry_on} onChange={(e) => set('expiry_on', e.target.value)} /></Field>
          <Field label="Quantity received"><Input type="number" min={0} step="any" value={form.qty} onChange={(e) => set('qty', e.target.value)} /></Field>
          <Field label="Unit">
            <Select required={form.qty !== ''} value={form.unit} onChange={(e) => set('unit', e.target.value)}>
              <option value="">Select</option>
              {QTY_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
            </Select>
          </Field>
          <Field label="Note (optional)"><Input maxLength={500} value={form.note} onChange={(e) => set('note', e.target.value)} /></Field>
        </div>
      )}
      {step === 3 && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
          {summary.filter(([, v]) => v).map(([label, value]) => <div key={label}><dt className="text-xs text-ink-muted">{label}</dt><dd className="text-sm font-medium">{value}</dd></div>)}
        </dl>
      )}
      </div>
      <div className="sticky bottom-0 z-10 -mx-5 -mb-5 flex flex-wrap gap-2 rounded-b-xl border-t border-border bg-surface p-3 sm:static sm:z-auto sm:m-0 sm:border-0 sm:p-0">
        {step > 1 && <Button type="button" variant="outline" onClick={() => setStep((step - 1) as 1 | 2)}>Back</Button>}
        {step === 1 && <Button type="button" disabled={!step1Done} onClick={() => setStep(2)}>Next</Button>}
        {step === 2 && <Button type="button" disabled={!step2Done} onClick={() => setStep(3)}>Next</Button>}
        {step === 3 && <Button type="submit">Create lot and label</Button>}
      </div>
    </form>
  )
}
