import { CircleCheck } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { ItemPicker } from '@/components/ItemPicker'
import type { Item } from '@/lib/useItems'
import { LotPicker, type LotChoice } from '@/components/LotPicker'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { api } from '@/lib/api'
import { fmtDateTime } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { useApi } from '@/lib/useApi'
import { LabelActions } from '@/pages/trace/LabelActions'
import type { Lot, Trace } from '@/pages/trace/types'

interface FoodItem { id: number; name: string; group_label: string }
interface Source { qty: string; finish: boolean }

const UNITS = ['g', 'kg', 'ml', 'l', 'pcs']
const STORAGE = [['chilled_raw', 'Chilled, raw'], ['frozen', 'Frozen'], ['thawed', 'Defrosted (use now)']] as const

/** One lot going into the mix: how much of it, and whether that was all that was left. */
function SourceRow({ choice, value, onChange }: { choice: LotChoice; value: Source; onChange: (next: Source) => void }) {
  const { data } = useApi<Trace>(`/lots/${choice.id}`)
  const left = data?.balance?.left
  const unit = data?.balance?.unit ?? data?.lot.unit ?? ''
  const over = left !== undefined && Number(value.qty) > left
  return (
    <li className="space-y-2 rounded-lg border border-border p-3">
      <p className="text-sm"><span className="font-semibold">{choice.code}</span> <span className="text-ink-muted">{data ? `${data.lot.item}, ${data.lot.condition_label}${data.lot.origin ? `, ${data.lot.origin}` : ''}` : ''}</span></p>
      {data && !data.balance && <p role="alert" className="text-sm font-medium text-danger">This lot has no quantity recorded, so it cannot go into a mix. A manager can correct the delivery.</p>}
      {data?.lot.condition === 'frozen' && <p role="alert" className="text-sm font-medium text-danger">This lot is frozen. Defrost it first, then use it.</p>}
      <div className="flex flex-wrap items-end gap-3">
        <Field label={`How much goes in${unit ? ` (${unit})` : ''}`}>
          <Input inputMode="decimal" className="w-32" aria-label={`Amount of ${choice.code}`} value={value.qty} onChange={(e) => onChange({ ...value, qty: e.target.value })} />
        </Field>
        {left !== undefined && <p className="pb-2 text-sm text-ink-muted">{left} {unit} left</p>}
      </div>
      {over && <p role="alert" className="text-sm font-medium text-danger">That is more than is left of {choice.code}.</p>}
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={value.finish} onChange={(e) => onChange({ ...value, finish: e.target.checked })} /> That is all that was left (mark {choice.code} used up)</label>
    </li>
  )
}

/** Make one new lot from several lots, for example burger patties from different beef: each lot gives an amount, the mix has its own code and label. */
export function MixForm({ onSaved }: { onSaved: () => void }) {
  const run = useRun()
  const foods = useApi<FoodItem[]>('/lots/food-items')
  const [chosen, setChosen] = useState<LotChoice[]>([])
  const [amounts, setAmounts] = useState<Record<number, Source>>({})
  const [item, setItem] = useState('')
  const [name, setName] = useState('')
  const [size, setSize] = useState('')
  const [unit, setUnit] = useState('g')
  const [count, setCount] = useState('')
  const [storage, setStorage] = useState('chilled_raw')
  const [made, setMade] = useState<{ lot: Lot; made_from: string } | null>(null)
  const pickable = (foods.data ?? []).map((f) => ({ id: f.id, code: f.group_label, name: f.name, unit: '' }) as Item)
  const get = (id: number): Source => amounts[id] ?? { qty: '', finish: false }
  const ready = chosen.length >= 2 && chosen.every((c) => Number(get(c.id).qty) > 0) && item !== '' && name.trim().length >= 2 && Number(size) > 0 && Number(count) >= 1

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!ready) return
    let result: { lot: Lot; made_from: string } | undefined
    const ok = await run(async () => {
      result = await api(`/lots/mix`, { body: {
        food_item_id: Number(item), description: name.trim(), size: Number(size), unit, count: Number(count), condition: storage,
        sources: chosen.map((c) => ({ lot_id: c.id, qty: Number(get(c.id).qty), finish: get(c.id).finish })),
      } })
    }, 'Mix made')
    if (ok && result) { setMade(result); onSaved() }
  }

  if (made) {
    const lot = made.lot
    return (
      <div className="space-y-4 rounded-xl border border-border bg-surface p-5">
        <p className="flex items-center gap-2 text-sm font-semibold text-ok"><CircleCheck aria-hidden className="h-6 w-6 shrink-0" />Mix {lot.code} made</p>
        <p className="text-sm">{lot.pack_count} x {lot.pack_description} ({lot.condition_label}). Made from {made.made_from}. Use by <span className="font-semibold">{lot.use_by ? fmtDateTime(lot.use_by) : '-'}</span>, the earliest of the lots that went in.</p>
        <LabelActions ids={[lot.id]} packs={lot.pack_count ?? 0} />
        <Button type="button" variant="outline" onClick={() => { setMade(null); setChosen([]); setAmounts({}); setItem(''); setName(''); setSize(''); setCount('') }}>Make another mix</Button>
      </div>
    )
  }

  return (
    <form onSubmit={save} className="space-y-5 rounded-xl border border-border bg-surface p-5">
      <div className="space-y-1">
        <h2 className="text-lg font-semibold">Make a mix</h2>
        <p className="text-sm text-ink-muted">For food made from several lots, such as burger patties from different beef. Choose the lots that go in and how much of each. The mix gets its own code and label, and the trace follows every lot that went in.</p>
      </div>
      <section className="space-y-2" aria-label="What goes in">
        <h3 className="text-sm font-semibold">1. What goes in (at least two lots)</h3>
        <LotPicker value={chosen} onChange={setChosen} max={12} />
        <ul className="space-y-2">{chosen.map((c) => <SourceRow key={c.id} choice={c} value={get(c.id)} onChange={(next) => setAmounts((a) => ({ ...a, [c.id]: next }))} />)}</ul>
      </section>
      <section className="space-y-2" aria-label="What comes out">
        <h3 className="text-sm font-semibold">2. What it makes</h3>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Food item"><ItemPicker label="Food item" placeholder="Type to search food items, e.g. Burger patty" items={pickable} value={item} onChange={setItem} /></Field>
          <Field label="Pack name"><Input maxLength={120} placeholder="e.g. burger patties" value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Size of each pack"><Input inputMode="decimal" value={size} onChange={(e) => setSize(e.target.value)} /></Field>
          <Field label="Unit"><Select value={unit} onChange={(e) => setUnit(e.target.value)}>{UNITS.map((u) => <option key={u}>{u}</option>)}</Select></Field>
          <Field label="Number of packs"><Input inputMode="numeric" value={count} onChange={(e) => setCount(e.target.value)} /></Field>
          <Field label="Stored as"><Select value={storage} onChange={(e) => setStorage(e.target.value)}>{STORAGE.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
        </div>
        <p className="text-xs text-ink-muted">The use-by is worked out from the shelf-life rule and is never later than the earliest use-by of the lots that go in.</p>
      </section>
      <Button type="submit" disabled={!ready}>Make the mix</Button>
    </form>
  )
}
