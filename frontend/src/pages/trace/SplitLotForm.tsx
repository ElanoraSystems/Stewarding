import { CircleCheck, Plus, Trash2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { LotPicker, type LotChoice } from '@/components/LotPicker'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { SignedNumberInput } from '@/components/ui/signed-number-input'
import { Select } from '@/components/ui/select'
import { api } from '@/lib/api'
import { fmtDate, fmtDateTime } from '@/lib/format'
import { useStepMotion } from '@/lib/motion'
import { useRun } from '@/lib/toast'
import { amountText, cutTotal, cutsUse } from '@/lib/units'
import { useApi } from '@/lib/useApi'
import { blankDefrost, DefrostFields, defrostBody, defrostDone } from '@/pages/trace/DefrostFields'
import { ThawModal } from '@/pages/trace/DefrostModals'
import { useRecentActivity } from '@/components/RecentActivityNotice'
import { LabelActions } from '@/pages/trace/LabelActions'
import type { PortionName } from '@/pages/trace/PortionNamesTab'
import { RECEIVED_CONDITIONS, type Lot, type Trace } from '@/pages/trace/types'

const SIZE_UNITS = ['g', 'kg', 'ml', 'l', 'pcs']

const blank = () => ({ name: '', size: '', unit: 'g', count: '1', condition: 'vacuum_chilled', waste: '', vacuum: false, marinated: false })

function Stat({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-lg bg-surface-muted px-3 py-2">
      <dt className="text-xs text-ink-muted">{label}</dt>
      <dd className={`text-base font-semibold tabular-nums ${tone ?? ''}`}>{value}</dd>
    </div>
  )
}


/** What this portion's use-by will be, from the same rules the server applies on save, and what limits it. */
function UseByPreview({ lotId, condition, vacuum, marinated }: { lotId: number; condition: string; vacuum: boolean; marinated: boolean }) {
  const { data } = useApi<{ use_by: string | null; limited_by: 'supplier' | 'lot' | null; supplier_date: string | null; problem: string | null }>(
    `/lots/${lotId}/use-by-preview?condition=${condition}&vacuum_packed=${vacuum}&marinated=${marinated}`)
  if (!data) return null
  if (data.problem) return <p role="status" className="text-sm font-medium text-warn">{data.problem}</p>
  if (!data.use_by) return null
  const why = data.limited_by === 'supplier' ? ` (limited by the supplier's date${data.supplier_date ? `, ${fmtDate(data.supplier_date)}` : ''})` : data.limited_by === 'lot' ? ' (limited by the use-by of the lot it is cut from)' : ''
  return <p key={data.use_by} className="motion-fade text-sm">Use by <span className="font-semibold">{fmtDateTime(data.use_by)}</span><span className="text-ink-muted">{why}</span></p>
}

export function SplitLotForm({ onSaved, initialLot }: { onSaved: () => void; initialLot?: LotChoice }) {
  const run = useRun()
  const [chosen, setChosen] = useState<LotChoice[]>(initialLot ? [initialLot] : [])  // the lot page's Portion this lot button arrives with its lot chosen
  const [parts, setParts] = useState([blank()])
  const [finish, setFinish] = useState(false)
  const [temp, setTemp] = useState('')
  const [minutesOut, setMinutesOut] = useState('')
  const [made, setMade] = useState<Lot[] | null>(null)
  const [warnings, setWarnings] = useState<string[]>([])  // for example: defrosting of this lot is not finished yet
  const [defrosting, setDefrosting] = useState(false)
  const [defrost, setDefrost] = useState(blankDefrost())  // a frozen lot is defrosted and portioned in this one window
  const [step, setStep] = useState<1 | 2 | 3>(1)  // 1 the lot, 2 the portions, 3 check and confirm
  const { data: trace, reload } = useApi<Trace>(chosen[0] ? `/lots/${chosen[0].id}` : null)
  const parent = trace?.lot
  const portionNames = useApi<PortionName[]>('/lots/portion-names').data ?? []
  const suggested = portionNames.filter((n) => n.food_item_id === null || n.food_item_id === parent?.food_item_id)
  const balance = trace?.balance ?? null
  const thawed = parent?.condition === 'thawed'
  const using = balance ? cutsUse(balance, parts) : null
  const over = balance && using ? using.portions + using.waste > balance.left : false
  const stillFrozen = parent?.condition === 'frozen'  // defrosted in this same window, with its time in and time out, before it is portioned
  const viaDefrost = thawed || stillFrozen
  const recent = useRecentActivity(chosen[0]?.id, 'cut')  // the same cut saved twice a moment apart is questioned first
  const storedAs = (p: { condition: string }) => (viaDefrost && p.condition !== 'frozen' ? 'thawed' : p.condition)  // a defrosted lot's portions are defrosted unless frozen again
  const defrostReady = !stillFrozen || defrostDone(defrost)
  const chilledPart = parts.some((p) => storedAs(p) !== 'frozen')
  const tooWarm = temp !== '' && Number(temp) > 5 && chilledPart  // the usual chilled limit; the server applies the configured one
  const tooLong = minutesOut !== '' && Number(minutesOut) > 120 && chilledPart
  const motion = useStepMotion(step)
  const partsDone = parts.every((p) => p.name.trim() !== '' && Number(p.size) > 0 && Number(p.count) >= 1)
  const patch = (index: number, change: Partial<ReturnType<typeof blank>>) => setParts((all) => all.map((p, n) => (n === index ? { ...p, ...change } : p)))

  async function save(event: FormEvent) {
    event.preventDefault()
    if (step === 1) { if (chosen.length > 0 && defrostReady) setStep(2); return }  // Enter in an earlier step moves on instead of saving
    if (step === 2) { if (partsDone) setStep(3); return }
    let lots: Lot[] = []
    let notes: string[] = []
    const ok = await run(async () => {
      const splitBody = {
        finish_parent: finish && !stillFrozen,
        temp_c: temp !== '' ? Number(temp) : null, minutes_out: minutesOut !== '' ? Number(minutesOut) : null,
        parts: parts.map((p) => ({
          description: p.name, count: Number(p.count), condition: storedAs(p),
          size: Number(p.size), unit: p.unit, waste: p.waste !== '' ? Number(p.waste) : null,
          vacuum_packed: p.condition === 'frozen' && p.vacuum,
          marinated: p.marinated,
        })),
      }
      const taken = balance && using ? Math.round((using.portions + using.waste) * 1000) / 1000 : null  // defrost just what is portioned; the rest stays frozen
      const result = stillFrozen
        ? await api<{ lots: Lot[]; warnings?: string[] }>(`/lots/${chosen[0].id}/defrost-and-portion`, { body: { thaw: { ...defrostBody(defrost), ...(balance && taken !== null && taken > 0 && taken < balance.left - 1e-9 ? { qty: taken } : {}) }, split: splitBody } })
        : await api<{ lots: Lot[]; warnings?: string[] }>(`/lots/${chosen[0].id}/split`, { body: splitBody })
      lots = result.lots
      notes = result.warnings ?? []
    }, 'Portion lots created')
    if (ok) {
      setMade(lots)
      setWarnings(notes)
      onSaved()
    }
  }

  if (made) {
    return (
      <div className="space-y-4 rounded-xl border border-border bg-surface p-5">
        <p className="flex items-center gap-2 text-sm font-semibold text-ok"><CircleCheck aria-hidden className="motion-pop h-6 w-6 shrink-0" />{made.length} portion lot{made.length === 1 ? '' : 's'} created</p>
        {warnings.map((w) => <p key={w} role="alert" className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-sm font-medium text-warn">{w}</p>)}
        {made.some((l) => l.status === 'on_hold') && (
          <p role="alert" className="rounded-lg bg-danger-soft p-3 text-sm font-semibold text-danger">
            Some portions were cut too warm or after too long out of refrigeration and are on hold. Keep them apart and do not use them until a manager releases them.
          </p>
        )}
        <ul className="divide-y divide-border rounded-lg border border-border text-sm">
          {made.map((l) => (
            <li key={l.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
              <span><span className="font-semibold">{l.code}</span> <span className="text-ink-muted">{l.pack_count} x {l.pack_description} ({l.condition_label})</span></span>
              <span>Use by <span className="font-semibold">{l.use_by ? fmtDateTime(l.use_by) : '-'}</span></span>
            </li>
          ))}
        </ul>
        <LabelActions ids={made.map((l) => l.id)} packs={made.reduce((n, l) => n + (l.pack_count ?? 0), 0)} />
        <Button type="button" variant="outline" onClick={() => { setMade(null); setWarnings([]); setChosen([]); setParts([blank()]); setFinish(false); setTemp(''); setMinutesOut(''); setDefrost(blankDefrost()); setStep(1) }}>Split another lot</Button>
      </div>
    )
  }

  return (
    <form onSubmit={save} className="max-w-3xl space-y-4 rounded-xl border border-border bg-surface p-5">
      <ol aria-label="Steps" className="flex flex-wrap gap-2 text-sm">
        {['Choose the lot', 'Add the portions', 'Check and confirm'].map((title, n) => (
          <li key={title} aria-current={step === n + 1 ? 'step' : undefined} className={`rounded-full border px-3 py-1 ${step === n + 1 ? 'border-brand bg-brand-soft font-medium text-brand-deep' : 'border-border text-ink-muted'}`}>{n + 1}. {title}</li>
        ))}
      </ol>
      <div key={step} className={motion}>
      {step === 1 && (
        <div className="space-y-4">
      {/* a div, not a Field: a label around the whole picker hands taps on the list to the first control inside it */}
      <div role="group" aria-labelledby="split-lot-label" className="space-y-1.5 text-sm font-medium">
        <span id="split-lot-label">Lot being opened</span>
        <LotPicker max={1} value={chosen} onChange={setChosen} />
      </div>
      {parent && (
        <p className="rounded-lg bg-surface-muted p-3 text-sm">
          <span className="font-semibold">{parent.item}</span> from {parent.supplier ?? 'unknown supplier'}, supplier lot {parent.supplier_lot ?? '-'}. Produced {parent.produced_on ? fmtDate(parent.produced_on) : '-'},
          expiry {parent.expiry_on ? fmtDate(parent.expiry_on) : '-'}, use by {parent.use_by ? fmtDateTime(parent.use_by) : '-'}.
        </p>
      )}
      {parent && balance && (
        <div className="space-y-2">
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Received" value={`${balance.qty} ${balance.unit}`} />
            <Stat label="Already portioned" value={`${balance.portioned} ${balance.unit}`} />
            <Stat label="Waste" value={`${balance.waste} ${balance.unit}`} />
            <Stat label="Left to portion" value={`${balance.left} ${balance.unit}`} tone={balance.left <= 0 ? 'text-danger' : 'text-ok'} />
          </dl>
          {balance.unmeasured > 0 && <p className="text-xs text-ink-muted">{balance.unmeasured === 1 ? '1 earlier portion lot has' : `${balance.unmeasured} earlier portion lots have`} no comparable quantity and {balance.unmeasured === 1 ? 'is' : 'are'} not counted.</p>}
        </div>
      )}
      {parent && !balance && <p className="text-sm text-ink-muted">No quantity was recorded when this lot was received, so no balance is shown.</p>}
      {stillFrozen && trace?.defrost && (
        <div className="space-y-3">
          <p className="rounded-lg bg-surface-muted p-3 text-sm">This lot is frozen. Fill in the defrosting here and it is defrosted and portioned in one save. Portions can be kept defrosted, or frozen again (flagged as refrozen). If the defrosted use-by has already passed, they can still be frozen again and the label and history say so.</p>
          <DefrostFields value={defrost} onChange={setDefrost} limits={trace.defrost.limits} />
          <Button type="button" variant="outline" onClick={() => setDefrosting(true)}>Defrost only, portion later</Button>
        </div>
      )}
      {thawed && <p className="text-sm text-ink-muted">This lot is defrosted. Portions stay defrosted, or can be frozen again: they are then flagged as refrozen, with the frozen shelf life counted from now.</p>}
        </div>
      )}
      {step === 2 && (
        <div className="space-y-4">
      <div className="space-y-3">
        {parts.map((p, i) => {
          const total = cutTotal(p)
          return (
            <div key={i} className="space-y-3 rounded-lg border border-border p-3">
              <div className="grid gap-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
                {/* a div with a label only around the box: a label around the tappable names would hand taps on them to the box */}
                <div className="space-y-1.5 text-sm font-medium">
                  <label className="block space-y-1.5">Portion name
                  <Input required maxLength={100} placeholder="Pick a name or type a new one" value={p.name} onChange={(e) => patch(i, { name: e.target.value })} />
                  </label>
                  {/* tappable names instead of a browser datalist, which phones do not let people pick from reliably */}
                  {suggested.filter((n) => n.name.toLowerCase() !== p.name.trim().toLowerCase() && n.name.toLowerCase().includes(p.name.trim().toLowerCase())).slice(0, 8).length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-2" aria-label="Portion names">
                      {suggested.filter((n) => n.name.toLowerCase() !== p.name.trim().toLowerCase() && n.name.toLowerCase().includes(p.name.trim().toLowerCase())).slice(0, 8).map((n) => (
                        <button key={n.id} type="button" className="rounded-full border border-border px-3 py-1.5 text-sm hover:bg-surface-muted" onClick={() => patch(i, { name: n.name })}>{n.name}</button>
                      ))}
                    </div>
                  )}
                </div>
                <Field label="Stored as">
                  <Select value={storedAs(p)} onChange={(e) => patch(i, { condition: e.target.value })}>
                    {viaDefrost ? <><option value="thawed">Defrosted</option><option value="frozen">Frozen again (flagged as refrozen)</option></> : RECEIVED_CONDITIONS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
                  </Select>
                </Field>
              </div>
              <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={p.marinated} onChange={(e) => patch(i, { marinated: e.target.checked })} /> Marinated (keeps for a shorter time when not frozen)</label>
              {p.condition === 'frozen' && (
                <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={p.vacuum} onChange={(e) => patch(i, { vacuum: e.target.checked })} /> Vacuum packed (keeps longer when frozen)</label>
              )}
              {parent && p.name.trim() !== '' && !stillFrozen && <UseByPreview lotId={parent.id} condition={storedAs(p)} vacuum={p.condition === 'frozen' && p.vacuum} marinated={p.marinated} />}
              {viaDefrost && p.condition === 'frozen' && <p className="text-xs text-ink-muted">Frozen again: the frozen shelf life counts from the moment of portioning. The label shows it was refrozen.</p>}
              {parent?.expiry_on && (p.condition === 'frozen' && parent.condition !== 'frozen' && parent.condition !== 'thawed'
                ? <p className="text-xs text-ink-muted">Frozen in-house: the frozen shelf life counts from now, and the supplier&apos;s chilled date no longer limits it.</p>
                : <p className="text-xs text-ink-muted">Cutting a portion opens the pack: the in-house limit counts from now, and never goes past the supplier&apos;s date ({fmtDate(parent.expiry_on)}).</p>)}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                <Field label="Size of one portion"><Input required type="number" min={0.01} step="any" value={p.size} onChange={(e) => patch(i, { size: e.target.value })} /></Field>
                <Field label="Unit">
                  <Select value={p.unit} onChange={(e) => patch(i, { unit: e.target.value })}>
                    {SIZE_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
                  </Select>
                </Field>
                <Field label="Number of portions"><Input required type="number" min={1} step={1} value={p.count} onChange={(e) => patch(i, { count: e.target.value })} /></Field>
                <Field label="Total">
                  <output aria-label="Total of this cut" className="flex h-10 items-center rounded-lg bg-surface-muted px-3 text-sm font-semibold tabular-nums">{total === null ? '-' : amountText(total, p.unit)}</output>
                </Field>
                <Field label="Waste (optional)"><Input type="number" min={0} step="any" placeholder={`in ${p.unit}`} value={p.waste} onChange={(e) => patch(i, { waste: e.target.value })} /></Field>
              </div>
              {parts.length > 1 && (
                <Button type="button" variant="ghost" size="sm" onClick={() => setParts((all) => all.filter((_, n) => n !== i))}><Trash2 className="h-4 w-4" aria-hidden /> Remove this cut</Button>
              )}
            </div>
          )
        })}
        <Button type="button" variant="outline" size="sm" onClick={() => setParts((all) => [...all, blank()])}><Plus className="h-4 w-4" aria-hidden /> Add another cut</Button>
      </div>
        </div>
      )}
      {step === 3 && (
        <div className="space-y-4">
        {recent.notice}
        <ul aria-label="Portions to create" className="divide-y divide-border rounded-lg border border-border text-sm">
          {parts.map((p, i) => (
            <li key={i} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
              <span className="font-medium">{p.name}{p.marinated ? ' (marinated)' : ''}</span>
              <span className="text-ink-muted">{p.count} x {p.size} {p.unit}, stored as {({ thawed: 'defrosted', frozen: 'frozen', vacuum_chilled: 'vacuum chilled', chilled_raw: 'chilled' } as Record<string, string>)[storedAs(p)] ?? storedAs(p)}</span>
            </li>
          ))}
        </ul>
      {balance && using && using.portions + using.waste > 0 && (
        <p className="text-sm text-ink-muted">This split uses {using.portions} {balance.unit} in portions and {using.waste} {balance.unit} in waste.</p>
      )}
      {over && balance && <p role="status" className="text-sm font-semibold text-warn">That is more than the {balance.left} {balance.unit} left. Check the sizes and numbers before you save.</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Temperature while portioning (C, optional)"><SignedNumberInput value={temp} onChange={setTemp} /></Field>
        <Field label="Time out of refrigeration (minutes, optional)"><Input type="number" min={0} max={1440} step={1} value={minutesOut} onChange={(e) => setMinutesOut(e.target.value)} /></Field>
      </div>
      {(tooWarm || tooLong) && (
        <p role="alert" className="text-sm font-semibold text-danger">
          {tooWarm && 'That is warmer than chilled food should be while portioning. '}{tooLong && 'More than 2 hours out of refrigeration. '}These portions may be put on hold when you save.
        </p>
      )}
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={finish} onChange={(e) => setFinish(e.target.checked)} /> Nothing is left of the original pack (mark it used up)</label>
        </div>
      )}
      </div>
      <div className="sticky bottom-0 z-10 -mx-5 -mb-5 flex flex-wrap gap-2 rounded-b-xl border-t border-border bg-surface p-3 sm:static sm:z-auto sm:m-0 sm:border-0 sm:p-0">
        {step > 1 && <Button type="button" variant="outline" onClick={() => setStep((step - 1) as 1 | 2)}>Back</Button>}
        {step === 1 && <Button type="button" disabled={chosen.length === 0 || !defrostReady} onClick={() => setStep(2)}>Next</Button>}
        {step === 2 && <Button type="button" disabled={!partsDone} onClick={() => setStep(3)}>Next</Button>}
        {step === 3 && <Button type="submit" disabled={chosen.length === 0 || !defrostReady || !recent.ok}>{stillFrozen ? 'Defrost and create portion lots and labels' : 'Create portion lots and labels'}</Button>}
      </div>
      {defrosting && parent && trace?.defrost && <ThawModal lot={parent} limits={trace.defrost.limits} left={trace.balance?.left} unit={trace.balance?.unit} onClose={() => setDefrosting(false)} onDone={() => reload()} />}
    </form>
  )
}
