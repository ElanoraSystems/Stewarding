import { useState } from 'react'
import { DateInput } from '@/components/ui/date-input'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { fmtDateTime } from '@/lib/format'
import { useApi } from '@/lib/useApi'
import { LabelActions, type CustomLabel } from '@/pages/trace/LabelActions'
import type { PortionName } from '@/pages/trace/PortionNamesTab'
import type { Rules } from '@/pages/trace/types'

interface FoodItem { id: number; name: string; food_group: string }

const local = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
const iso = (value: string) => (value ? new Date(value).toISOString() : undefined)
const OTHER = 'other'

/** A label typed by hand, the same 75 x 50 mm size as the lot labels, for food that was not received as a lot. It has no QR code and links to nothing.
 *  Pick a portion name (or type one), say chilled or frozen, and the use-by comes from the shelf-life rules for that food and the made time. */
export function ManualLabelForm() {
  const names = (useApi<PortionName[]>('/lots/portion-names').data ?? []).filter((n) => n.active)
  const foods = useApi<FoodItem[]>('/lots/food-items').data ?? []
  const groups = useApi<Rules>('/lots/rules').data?.groups ?? []
  const [pick, setPick] = useState('')  // a portion name's id, or OTHER for a typed name
  const [typed, setTyped] = useState('')
  const [group, setGroup] = useState('')  // the food type, when the portion name does not already say it
  const [kept, setKept] = useState<'chilled_raw' | 'frozen'>('chilled_raw')
  const [vacuum, setVacuum] = useState(false)
  const [detail, setDetail] = useState('')
  const [made, setMade] = useState(() => local(new Date()))
  const [byHand, setByHand] = useState('')

  const chosen = names.find((n) => String(n.id) === pick)
  const item = (chosen ? chosen.name : typed).trim()
  const known = chosen?.food_item_id ? foods.find((f) => f.id === chosen.food_item_id)?.food_group : undefined
  const foodGroup = known ?? group
  const condition = kept === 'chilled_raw' && vacuum ? 'vacuum_chilled' : kept
  const rule = useApi<{ use_by: string | null; problem: string | null; vacuum_rule: boolean }>(foodGroup && made ? `/lots/shelf-life-preview?food_group=${foodGroup}&condition=${condition}&vacuum_packed=${vacuum}&made_at=${encodeURIComponent(iso(made) ?? '')}` : null).data
  const useBy = rule?.use_by ?? (rule?.problem || !foodGroup ? iso(byHand) : undefined)
  const bad = !!byHand && !rule?.use_by && !!made && new Date(byHand) <= new Date(made)
  const ready = item.length >= 2 && !bad
  const note = [kept === 'frozen' ? 'Frozen' : 'Chilled', vacuum ? 'vacuum packed' : ''].filter(Boolean).join(', ')
  const custom: CustomLabel = { item, detail: detail.trim(), storage: note, made_at: iso(made), use_by: useBy, chilled: kept === 'chilled_raw' }

  return (
    <div className="space-y-4 rounded-xl border border-border bg-surface p-5">
      <div className="space-y-1">
        <h2 className="text-lg font-semibold">Manual label</h2>
        <p className="text-sm text-ink-muted">For food that was not received as a lot. It prints at the same size as the lot labels, with no QR code, and nothing is recorded against a lot. Choose a portion name or type your own, say whether it is chilled or frozen, and the use-by is worked out from the shelf-life rules.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Food (portion name)">
          <Select value={pick} onChange={(e) => setPick(e.target.value)}>
            <option value="">Choose a portion name</option>
            {names.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
            <option value={OTHER}>Other: type a name</option>
          </Select>
        </Field>
        {pick === OTHER && <Field label="Name"><Input maxLength={120} placeholder="e.g. Staff meal, chicken and rice" value={typed} onChange={(e) => setTyped(e.target.value)} /></Field>}
        {pick !== '' && !known && (
          <Field label="Food type (for the shelf life)">
            <Select value={group} onChange={(e) => setGroup(e.target.value)}>
              <option value="">Choose the food type</option>
              {groups.map((g) => <option key={g.key} value={g.key}>{g.label}</option>)}
            </Select>
          </Field>
        )}
        <Field label="Kept">
          <div role="group" aria-label="Chilled or frozen" className="inline-flex rounded-lg border border-border bg-surface p-0.5">
            {([['chilled_raw', 'Chilled'], ['frozen', 'Frozen']] as const).map(([key, text]) => (
              <button key={key} type="button" aria-pressed={kept === key} onClick={() => setKept(key)} className={`min-h-9 rounded-md px-4 text-sm font-medium ${kept === key ? 'bg-brand text-brand-ink' : 'text-ink-muted hover:text-ink'}`}>{text}</button>
            ))}
          </div>
        </Field>
        <label className="flex items-center gap-2 self-end pb-2 text-sm font-medium"><input type="checkbox" checked={vacuum} onChange={(e) => setVacuum(e.target.checked)} /> Vacuum packed</label>
        <Field label="Made on"><DateInput withTime value={made} onChange={setMade} /></Field>
        <Field label="Description (optional)"><Input maxLength={120} value={detail} onChange={(e) => setDetail(e.target.value)} /></Field>
      </div>
      {rule?.use_by && <p role="status" className="rounded-lg bg-surface-muted p-3 text-sm">Use by <span className="font-semibold">{fmtDateTime(rule.use_by)}</span><span className="text-ink-muted"> (from the shelf-life rule for this food, {kept === 'frozen' ? 'frozen' : 'chilled'})</span></p>}
      {vacuum && rule?.use_by && !rule.vacuum_rule && <p role="alert" className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-sm font-medium text-warn">No vacuum packed shelf life is set for this food, so the normal {kept === 'frozen' ? 'frozen' : 'chilled'} shelf life is used. A manager can set it under Food Traceability &gt; Shelf life.</p>}
      {kept === 'chilled_raw' && <p className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-sm font-medium text-warn">The label will say "Do not refreeze".</p>}
      {foodGroup && rule?.problem && <p role="alert" className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-sm font-medium text-warn">{rule.problem}. You can type a use-by yourself below, or ask a manager to set the rule.</p>}
      {pick !== '' && !foodGroup && <p className="text-sm text-ink-muted">Choose the food type and the use-by is filled in from the shelf-life rules. Or type one yourself.</p>}
      {(!foodGroup || rule?.problem) && pick !== '' && (
        <Field label="Use by (optional)"><DateInput withTime value={byHand} onChange={setByHand} /></Field>
      )}
      {bad && <p role="alert" className="text-sm font-medium text-danger">The use-by must be after the time it was made.</p>}
      {ready ? <LabelActions ids={[]} custom={custom} /> : <p className="text-sm text-ink-muted">{pick === '' ? 'Choose a portion name to print.' : 'Type the name to print.'}</p>}
    </div>
  )
}
