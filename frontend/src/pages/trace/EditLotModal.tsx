import { useState, type FormEvent } from 'react'
import { ItemPicker } from '@/components/ItemPicker'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { SignedNumberInput } from '@/components/ui/signed-number-input'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useRun } from '@/lib/toast'
import type { Item } from '@/lib/useItems'
import { useApi } from '@/lib/useApi'
import { RECEIVED_CONDITIONS, type Lot } from '@/pages/trace/types'

const QTY_UNITS = ['kg', 'g', 'l', 'ml', 'pcs', 'cases', 'packs']

/** Corrects a delivery that was entered wrongly; allowed until the lot is portioned or used in a check. */
export function EditLotModal({ lot, onClose, onSaved }: { lot: Lot; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const { me } = useAuth()
  const manager = me?.permissions.includes('lot.manage') ?? false  // only a manager can correct the received date
  const local = (iso: string) => new Date(new Date(iso).getTime() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)
  const nowLocal = local(new Date().toISOString())
  const foods = useApi<{ id: number; name: string; food_group: string; group_label: string }[]>('/lots/food-items').data ?? []
  const suppliers = useApi<{ id: number; name: string }[]>('/lots/suppliers').data ?? []
  const [form, setForm] = useState({
    item: String(lot.food_item_id), condition: lot.condition, supplier: String(lot.supplier_id ?? ''), supplier_lot: lot.supplier_lot ?? '',
    produced_on: lot.produced_on ?? '', expiry_on: lot.expiry_on ?? '', temp_c: lot.temp_c != null ? String(lot.temp_c) : '',
    qty: lot.qty != null ? String(lot.qty) : '', unit: lot.unit ?? '', tag_number: lot.tag_number ?? '', origin: lot.origin ?? '', note: lot.note ?? '', reason: '', received_at: local(lot.created_at),
  })
  const set = (key: keyof typeof form, value: string) => setForm((f) => ({ ...f, [key]: value }))
  const pickable = foods.map((f) => ({ id: f.id, code: f.group_label, name: f.name, unit: '' }) as Item)
  const group = foods.find((f) => String(f.id) === form.item)?.food_group ?? lot.food_group
  const needsOrigin = group === 'poultry' || group === 'red_meat'
  const ready = form.item && form.supplier && form.supplier_lot.trim() && form.reason.trim().length >= 3 && (!needsOrigin || form.origin.trim())

  async function save(event: FormEvent) {
    event.preventDefault()
    const ok = await run(() => api(`/lots/${lot.id}`, { method: 'PUT', body: {
      food_item_id: Number(form.item), condition: form.condition, supplier_id: Number(form.supplier), supplier_lot: form.supplier_lot,
      produced_on: form.produced_on || null, expiry_on: form.expiry_on || null, temp_c: form.temp_c !== '' ? Number(form.temp_c) : null,
      qty: form.qty !== '' ? Number(form.qty) : null, unit: form.unit || null, pack_count: lot.pack_count, tag_number: form.tag_number || null,
      origin: form.origin || null, note: form.note || null, reason: form.reason,
      ...(manager && form.received_at && form.received_at !== local(lot.created_at) ? { received_at: new Date(form.received_at).toISOString() } : {}),
    } }), 'Lot corrected. Reprint its label')
    if (ok) {
      onSaved()
      onClose()
    }
  }

  return (
    <Modal open size="lg" title={`Correct lot ${lot.code}`} description="Fix a mistake made when the delivery was entered. This is possible until the lot is portioned. A new supplier lot number renumbers the lot, so reprint its label." onClose={onClose}
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="edit-lot-form" disabled={!ready}>Save correction</Button></>}>
      <form id="edit-lot-form" onSubmit={save} className="grid gap-3 sm:grid-cols-2">
        {manager && <Field label="Received on (date and time)"><Input type="datetime-local" max={nowLocal} value={form.received_at} onChange={(e) => set('received_at', e.target.value)} /></Field>}
        <Field label="Food item"><ItemPicker label="Food item" items={pickable} value={form.item} onChange={(id) => set('item', id)} /></Field>
        <Field label="How it arrived">
          <Select value={form.condition} onChange={(e) => set('condition', e.target.value)}>
            {RECEIVED_CONDITIONS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </Select>
        </Field>
        <Field label="Supplier">
          <Select value={form.supplier} onChange={(e) => set('supplier', e.target.value)}>
            <option value="">Select a supplier</option>
            {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
        </Field>
        <Field label="Supplier lot or batch number"><Input maxLength={30} value={form.supplier_lot} onChange={(e) => set('supplier_lot', e.target.value)} /></Field>
        <Field label="Temperature on arrival (C)"><SignedNumberInput value={form.temp_c} onChange={(v) => set('temp_c', v)} /></Field>
        <Field label={needsOrigin ? 'Origin (country the meat comes from)' : 'Origin (optional)'}><Input maxLength={60} value={form.origin} onChange={(e) => set('origin', e.target.value)} /></Field>
        <Field label="Production date"><Input type="date" value={form.produced_on} onChange={(e) => set('produced_on', e.target.value)} /></Field>
        <Field label="Expiry date"><Input type="date" min={form.produced_on || undefined} value={form.expiry_on} onChange={(e) => set('expiry_on', e.target.value)} /></Field>
        <Field label="Quantity received"><Input type="number" min={0} step="any" value={form.qty} onChange={(e) => set('qty', e.target.value)} /></Field>
        <Field label="Unit">
          <Select value={form.unit} onChange={(e) => set('unit', e.target.value)}>
            <option value="">Select</option>
            {QTY_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
          </Select>
        </Field>
        {group === 'seafood' && <Field label="Shellfish or harvest tag number"><Input maxLength={60} value={form.tag_number} onChange={(e) => set('tag_number', e.target.value)} /></Field>}
        <Field label="Note (optional)"><Input maxLength={500} value={form.note} onChange={(e) => set('note', e.target.value)} /></Field>
        <div className="sm:col-span-2"><Field label="What is being corrected and why"><Input required minLength={3} maxLength={200} value={form.reason} onChange={(e) => set('reason', e.target.value)} /></Field></div>
      </form>
    </Modal>
  )
}
