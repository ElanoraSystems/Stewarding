import { useEffect, useState, type FormEvent } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { DateInput } from '@/components/ui/date-input'
import { SignedNumberInput } from '@/components/ui/signed-number-input'
import { Input } from '@/components/ui/input'
import { DefrostLotPicker } from '@/components/DefrostLotPicker'
import { LotPicker, type LotChoice } from '@/components/LotPicker'
import { SignaturePad } from '@/components/SignaturePad'
import { Select } from '@/components/ui/select'
import { api, uploadFile } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { currentPosition } from '@/lib/geo'
import { label } from '@/lib/format'
import { cycleOf } from '@/lib/monitoring'
import { useRun } from '@/lib/toast'
import { qs, useApi } from '@/lib/useApi'
import { useLookup } from '@/lib/useLookups'

export interface Schedule {
  id: number
  stage: string
  parameter: string
  unit: string | null
  value_type: 'number' | 'yes_no' | 'text' | 'choice' | 'date' | 'time' | 'signature' | 'image'
  options: string[] | null
  fail_options: string[] | null
  max_length: number | null
  require_reference: boolean
  trace_lots?: boolean
  food_limits?: { name: string; min_value: number | null; max_value: number | null }[] | null  // limits by type of food: the person recording chooses the type
  required: boolean
  reference_label: string | null
  phase: 'start' | 'finish' | null
  source: string
  timing: string
  min_value: number | string | null
  max_value: number | string | null
  warn_min?: number | string | null
  max_open_minutes?: number | null
  warn_max?: number | string | null
  time_of_day: string | null
  interval_minutes: number | null
  weekdays: number[]
  day_of_month: number | null
  active: boolean
}

interface CookedItem { id: number; reference: string; value: number; unit: string | null; passed: boolean; point: string; recorded_at: string; cooling_started: boolean }
interface Batch { label: string; reading_id?: number; point: string; location_id: number; cooked_at: string; cooled: boolean; reheated: boolean }

export interface EquipmentItem {
  id: number
  code: string
  name: string
  kind: string
  location_id: number
  status: string
  active: boolean
  supervisor_id: number | null
  procedure_reference: string | null
  maintenance_notes: string | null
  visible_to: string[] | null
  approvers?: number[] | null
  approver_names?: string[]
  control_level?: 'prp' | 'oprp' | 'ccp'
  schedules: Schedule[]
  needs_attention: boolean
  recent_failures: number
}

export interface Prefill {
  equipmentId: number
  scheduleId: number
  retestOf?: number
  startReadingId?: number
  item?: string | null
}

interface RecordFormProps {
  equipment: EquipmentItem[]
  prefill: Prefill | null
  onSaved: () => void
  onClearRetest: () => void
  doneSchedules?: Set<number>
  closedSchedules?: Set<number>
}

const num = (v: number | string | null) => (v === null ? null : Number(v))

/** The answer in the form the server expects: a number for measurements and yes or no, words for text and choices. */
const nowLocal = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)

function answerOf(s: Schedule | undefined, raw: string | undefined) {
  return s && ['text', 'choice', 'date', 'time'].includes(s.value_type) ? { answer: raw ?? '' } : { value: Number(raw) }
}

function verdict(value: string, schedule?: Schedule): 'pass' | 'warn' | 'fail' | null {
  if (value === '' || !schedule) return null
  if (schedule.value_type === 'yes_no') return value === '1' ? 'pass' : 'fail'
  if (['text', 'date', 'time', 'signature', 'image'].includes(schedule.value_type)) return 'pass'
  if (schedule.value_type === 'choice') return schedule.fail_options?.includes(value) ? 'fail' : 'pass'
  const amount = Number(value)
  if (Number.isNaN(amount)) return null  // a lone minus sign or a point is not a number yet
  const low = num(schedule.min_value)
  const high = num(schedule.max_value)
  if ((low !== null && amount < low) || (high !== null && amount > high)) return 'fail'
  const warnLow = num(schedule.warn_min ?? null)
  const warnHigh = num(schedule.warn_max ?? null)
  return (warnHigh !== null && amount >= warnHigh) || (warnLow !== null && amount <= warnLow) ? 'warn' : 'pass'  // still a pass, but close to a limit
}

/** One schedule per group of checks that are due together. */
function firstOfEachCycle(schedules: Schedule[]): Schedule[] {
  return schedules.filter((s) => s.phase !== 'finish' && cycleOf(s, schedules)[0] === s)
}

const limitsText = (s: { min_value?: string | number | null; max_value?: string | number | null }) =>
  s.min_value != null && s.max_value != null ? ` ${Number(s.min_value)} to ${Number(s.max_value)}` : s.max_value != null ? ` max ${s.max_value}` : s.min_value != null ? ` min ${s.min_value}` : ''

/** When a dish was cooked, kept short: "Today, 4:18 PM", "Yesterday, 9:15 PM", or "10 Dec, 5:14 PM". */
function cookedWhen(iso: string, now = new Date()): string {
  const at = new Date(iso)
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const gap = Math.round((day(now) - day(at)) / 86400000)
  const time = at.toLocaleTimeString('en-GB', { hour: 'numeric', minute: '2-digit', hour12: true })
  return `${gap === 0 ? 'Today' : gap === 1 ? 'Yesterday' : at.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}, ${time}`
}

export function MonitoringRecordForm({ equipment, prefill, onSaved, onClearRetest, doneSchedules, closedSchedules }: RecordFormProps) {
  const run = useRun()
  const { me } = useAuth()
  const standardActions = useLookup('corrective_action')
  const [equipmentId, setEquipmentId] = useState('')
  const [scheduleId, setScheduleId] = useState('')
  const [values, setValues] = useState<Record<number, string>>({})
  const [reference, setReference] = useState('')
  const [cookedFrom, setCookedFrom] = useState<number | null>(null)  // a cooling time in picked from the Cooking log
  const [foodType, setFoodType] = useState('')
  const [lots, setLots] = useState<LotChoice[]>([])
  const [readyHours, setReadyHours] = useState('')  // a time in: how long this item takes, empty for the check's standard
  const [doneAt, setDoneAt] = useState('')  // defrosting and cooling: the time in (or out) as shown; sent only when it was changed from now
  const [doneAtChanged, setDoneAtChanged] = useState(false)
  const [outs, setOuts] = useState<Record<number, { at: string; temp: string; yes: string }>>({})  // defrosting and cooling: optional time outs (time and core temperature, by stage) entered together with the time in
  const setOut = (id: number, part: Partial<{ at: string; temp: string; yes: string }>) => setOuts((o) => ({ ...o, [id]: { ...(o[id] ?? { at: '', temp: '', yes: '' }), ...part } }))
  const [comment, setComment] = useState('')
  const [action, setAction] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [blobs, setBlobs] = useState<Record<number, Blob>>({})
  const [probeId, setProbeId] = useState('')  // the thermometer in use is kept between checks

  useEffect(() => {
    if (!prefill) return
    setEquipmentId(String(prefill.equipmentId))
    setScheduleId(String(prefill.scheduleId))
    setValues({})
  }, [prefill])

  const selected = equipment.find((e) => String(e.id) === equipmentId)
  const schedules = selected?.schedules.filter((s) => s.active) ?? []
  const schedule = schedules.find((s) => String(s.id) === scheduleId)
  const fullCycle = schedule ? (prefill?.retestOf ? [schedule] : cycleOf(schedule, schedules)) : []
  const outstanding = prefill?.retestOf || prefill?.startReadingId ? fullCycle : fullCycle.filter((s) => !doneSchedules?.has(s.id))
  const cycle = outstanding.length > 0 ? outstanding : fullCycle
  const cycles = availableCycles(schedules)
  const foods = cycle.find((s) => s.food_limits?.length)?.food_limits ?? null
  const pick = foods?.find((f) => f.name === foodType)
  const judgedBy = (s: Schedule): Schedule | undefined => (s.food_limits?.length ? (pick ? { ...s, min_value: pick.min_value, max_value: pick.max_value, warn_min: null, warn_max: null } : undefined) : s)  // the limits of the food type chosen; none until one is
  const results = cycle.map((s) => verdict(values[s.id] ?? '', judgedBy(s)))
  const anyFail = results.includes('fail')
  const filled = (s: Schedule) => (values[s.id] ?? '') !== '' && (s.value_type !== 'number' || !Number.isNaN(Number(values[s.id])))  // a lone minus sign is not an answer
  const complete = cycle.length > 0 && cycle.every((s) => !s.required || filled(s))
  const title = (s: Schedule) => `${fullCycle.length > 1 && label(s.stage) !== s.parameter ? `${label(s.stage)}: ${s.parameter}` : s.parameter}${s.required ? '' : ' (optional)'}`
  const setBlob = (s: Schedule, blob: Blob | null) => {
    setBlobs((b) => ({ ...b, ...(blob ? { [s.id]: blob } : {}) }))
    setValues((v) => ({ ...v, [s.id]: blob ? 'file' : '' }))
  }
  const needsReference = cycle.some((s) => s.require_reference && !s.trace_lots)
  const timeInCheck = cycle.find((s) => s.phase === 'start')
  const needsLots = !prefill?.startReadingId && !prefill?.retestOf && cycle.some((s) => s.trace_lots)
  const usesProbe = cycle.some((s) => s.source === 'independent_probe' && s.value_type === 'number')
  const found = useApi<{ id: number; code: string; name: string; status: string }[]>(usesProbe && selected ? `/calibration/probes${qs({ location_id: selected.location_id })}` : null).data
  const probes = Array.isArray(found) ? found : []
  const untimed = selected?.kind === 'Defrosting' || selected?.kind === 'Cooling'
  const dated = untimed || selected?.kind === 'Reheating'  // the time in and the time out can be given as they really were
  const outStages = untimed && timeInCheck && !prefill?.startReadingId ? schedules.filter((x) => x.phase === 'finish' && (x.value_type === 'number' || x.value_type === 'yes_no')) : []  // the steps after the time in that can be entered together with it
  const outGroups = outStages.reduce<Schedule[][]>((groups, c) => { const g = groups.find((x) => x[0].stage === c.stage); if (g) g.push(c); else groups.push([c]); return groups }, [])  // a time out is one entry (one time, one core temperature, whether it is fully defrosted), even when it is made of several checks
  const outDone = (g: Schedule[]) => { const o = outs[g[0].id]; return !!o?.at && (!g.some((c) => c.value_type === 'number') || (o.temp ?? '') !== '') && (!g.some((c) => c.value_type === 'yes_no') || (o.yes ?? '') !== '') }
  const reheated = selected?.kind === 'Reheating' && timeInCheck && !prefill?.startReadingId ? schedules.find((x) => x.phase === 'finish' && x.value_type === 'number') : undefined  // reheating: the core temperature after reheating is entered on the same page
  useEffect(() => {
    if (dated && !doneAtChanged) setDoneAt(nowLocal())
  }, [dated, doneAtChanged, equipmentId, scheduleId])
  const picksBatch = needsLots && !!selected && (selected.kind === 'Reheating' || selected.kind === 'Defrosting')  // food cooked in the kitchen is chosen from the cooling log, not typed again
  const cooked = useApi<Batch[]>(picksBatch && selected ? `/monitoring/batches${qs({ location_id: selected.location_id, days: selected.kind === 'Defrosting' ? 90 : 5 })}` : null).data
  const batches = Array.isArray(cooked) ? cooked : []
  const picksCooked = needsLots && !!selected && selected.kind === 'Cooling'  // a dish going into the cooling log is chosen from what was cooked today, so the two records stay joined
  const cookedList = useApi<CookedItem[]>(picksCooked && selected ? `/monitoring/cooked${qs({ location_id: selected.location_id, days: 2 })}` : null).data
  const cookedItems = Array.isArray(cookedList) ? cookedList : []
  const chosenBatch = batches.find((b) => b.reading_id === cookedFrom && lots.length === 0 && b.label === reference)  // the cooling record a tapped batch comes from; typing something else drops the link
  const chosenCooked = cookedItems.find((c) => c.id === cookedFrom && lots.length === 0 && c.reference === reference)  // typing something else afterwards drops the link
  const unmatched = picksBatch && Array.isArray(cooked) && lots.length === 0 && reference.trim() !== '' && !batches.some((b) => b.label.toLowerCase() === reference.trim().toLowerCase())  // a typed name that is no cooled batch: its history cannot follow it
  const inDate = (p: { status: string }) => p.status === 'ok' || p.status === 'due_soon'
  const chosenProbe = probes.find((p) => String(p.id) === probeId && inDate(p))  // only one that is in calibration is ever sent
  const alreadyDone = !prefill?.retestOf && cycle.length > 0 && cycle.every((s) => doneSchedules?.has(s.id))

  function availableCycles(list: Schedule[]): Schedule[] {
    return firstOfEachCycle(list).filter((c) => {
      const group = cycleOf(c, list)
      return !group.every((s) => closedSchedules?.has(s.id)) && !group.every((s) => doneSchedules?.has(s.id))
    })
  }

  /** The check that is due now: the latest one that has opened, so nobody can record the afternoon reading in the morning or the other way round. */
  function currentCheck(list: Schedule[]): Schedule | undefined {
    const open = availableCycles(list)
    if (open.length > 1 && open.some((c) => !c.time_of_day)) return undefined  // checks with no time of day cannot be told apart by the clock, so the person chooses
    return [...open].sort((a, b) => (a.time_of_day ?? '').localeCompare(b.time_of_day ?? '') || a.id - b.id).at(-1)
  }

  const nameOf = (s: Schedule, list: Schedule[] = schedules) => `${cycleOf(s, list).map((c) => label(c.stage)).join(' and ')}${s.time_of_day ? ` at ${s.time_of_day.slice(0, 5)}` : ''}`

  /** A point as the drop-down lists it: its name and the check that is due now, as on the Monitoring page. */
  function pointLabel(point: EquipmentItem): string {
    const list = point.schedules.filter((s) => s.active)
    const open = availableCycles(list)
    if (open.length === 0) return `${point.name} - nothing due now`
    const due = currentCheck(list)
    return due ? `${point.name} - ${nameOf(due, list)}${open.length > 1 ? ` (+${open.length - 1} more)` : ''}` : `${point.name} - ${open.length} checks, choose one`
  }

  function pickPoint(id: string) {
    const list = equipment.find((e) => String(e.id) === id)?.schedules.filter((s) => s.active) ?? []
    setEquipmentId(id)
    setScheduleId(currentCheck(list) ? String(currentCheck(list)!.id) : '')
    setValues({})
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    const ok = await run(async () => {
      const evidence = file ? await uploadFile(file) : null
      const where = me?.geofence_monitoring ? await currentPosition() : {}  // logs are made inside the organization's work area, so the server needs the position
      const common = { ...where, comment: comment || null, evidence_path: evidence, corrective_action: action || null, reference: reference || null, food_type: foods ? foodType : null, lot_ids: lots.map((l) => l.id), ...(doneAt && doneAtChanged && dated ? { recorded_at: new Date(doneAt).toISOString() } : {}) }
      const body = { equipment_id: Number(equipmentId), start_reading_id: prefill?.startReadingId ?? null, cooked_from_id: chosenCooked?.id ?? chosenBatch?.reading_id ?? null, probe_id: chosenProbe?.id ?? null }
      if (prefill?.retestOf) {
        await api('/monitoring/readings', { body: { equipment_id: Number(equipmentId), schedule_id: Number(scheduleId), ...answerOf(schedule, values[Number(scheduleId)]), retest_of_id: prefill.retestOf, probe_id: chosenProbe?.id ?? null, ...common } })
      } else {
        const readings = []
        for (const s of cycle.filter((c) => (values[c.id] ?? '') !== '')) {
          const answer = s.value_type === 'signature' || s.value_type === 'image' ? { answer: await uploadFile(blobs[s.id] instanceof File ? (blobs[s.id] as File) : new File([blobs[s.id]], 'signature.png', { type: 'image/png' })) } : answerOf(s, values[s.id])
          readings.push({ schedule_id: s.id, ...answer, ...common, ...(s.phase === 'start' && readyHours ? { ready_after_minutes: Number(readyHours) * 60 } : {}) })
        }
        const made = await api<{ id: number }[]>('/monitoring/readings/batch', { body: { ...body, ...where, readings } })
        if (reheated && made?.[0] && (outs[reheated.id]?.temp ?? '') !== '') {  // reheating: the core temperature entered with the time in is recorded straight after it
          await api('/monitoring/readings/batch', { body: { equipment_id: Number(equipmentId), start_reading_id: made[0].id, probe_id: chosenProbe?.id ?? null, ...where, readings: [{ schedule_id: reheated.id, value: Number(outs[reheated.id].temp), ...(outs[reheated.id].at ? { recorded_at: new Date(outs[reheated.id].at as string).toISOString() } : {}) }] } })
        }
        if (untimed && timeInCheck && !prefill?.startReadingId && made?.[0]) {  // time outs given together with the time in, one stage after the other and only while each earlier one is complete
          for (const g of outGroups) {
            if (!outDone(g)) break
            const out = outs[g[0].id]
            await api('/monitoring/readings/batch', { body: { equipment_id: Number(equipmentId), start_reading_id: made[0].id, probe_id: chosenProbe?.id ?? null, ...where, readings: g.map((c) => ({ schedule_id: c.id, value: c.value_type === 'yes_no' ? Number(out.yes) : Number(out.temp), recorded_at: new Date(out.at).toISOString() })) } })
          }
        }
      }
    }, anyFail ? 'Failed check recorded - supervisor notified' : cycle.length > 1 ? 'Checks recorded' : 'Check recorded')
    setBusy(false)
    if (ok) {
      setValues({})
      setReference('')
      setLots([])
      setReadyHours('')
      setDoneAtChanged(false)
      setOuts({})
      setComment('')
      setAction('')
      setFile(null)
      setEquipmentId('')
      setScheduleId('')
      onClearRetest()
      onSaved()
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      {prefill?.retestOf && (
        <p className="flex items-center justify-between rounded-md bg-warn-soft px-3 py-2 text-sm text-warn">
          Retest of reading #{prefill.retestOf}
          <button type="button" className="underline" onClick={onClearRetest}>Cancel retest</button>
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Monitoring point">
          <Select required value={equipmentId} disabled={!!prefill?.retestOf}
            onChange={(e) => pickPoint(e.target.value)}>
            <option value="">Select monitoring point</option>
            {equipment.map((e) => <option key={e.id} value={e.id}>{pointLabel(e)}</option>)}
          </Select>
        </Field>
        {cycles.length > 1 && cycles.some((c) => !c.time_of_day) && !prefill?.retestOf && (
          <Field label="Check">
            <Select required value={scheduleId} onChange={(e) => { setScheduleId(e.target.value); setValues({}) }}>
              <option value="">Select check</option>
              {cycles.map((c) => <option key={c.id} value={c.id}>{nameOf(c)}</option>)}
            </Select>
          </Field>
        )}
        {schedule && !untimed && !prefill?.retestOf && !prefill?.startReadingId && !(cycles.length > 1 && cycles.some((c) => !c.time_of_day)) && (
          <div>
            <p className="mb-1 text-sm font-medium">Check</p>
            <p className="flex min-h-10 items-center rounded-md border border-border bg-surface-muted px-3 text-sm font-semibold">{nameOf(schedule)}</p>
            {cycles.filter((c) => c.id !== schedule.id).length > 0 && (
              <p className="mt-1 text-xs text-ink-muted">Also waiting: {cycles.filter((c) => c.id !== schedule.id).map((c) => nameOf(c)).join(', ')}. Record those from the list on the Monitoring page, so each goes in at the right time.</p>
            )}
          </div>
        )}
      </div>
      {selected && !prefill?.retestOf && cycles.length === 0 && <p className="rounded-md bg-surface-muted px-3 py-2 text-sm">Nothing is open for this point right now. Checks open shortly before they are due.</p>}
      {prefill?.startReadingId && <p className="rounded-md bg-surface-muted px-3 py-2 text-sm">Time out for <span className="font-medium">{prefill.item ?? 'this entry'}</span>. {untimed ? 'Enter the time out below.' : 'The time out is stamped when you save.'}</p>}
      {alreadyDone && <p role="alert" className="rounded-md bg-ok-soft px-3 py-2 text-sm text-ok">This check is already recorded for this time. It is due again at the next scheduled time.</p>}
      <div className="space-y-3">
        {foods && (
          <Field label="Type of food">
            <Select required className="w-64" value={foodType} onChange={(e) => setFoodType(e.target.value)}>
              <option value="">Choose the type of food</option>
              {foods.map((f) => <option key={f.name} value={f.name}>{f.name} (min {f.min_value ?? '-'} °C)</option>)}
            </Select>
          </Field>
        )}
        {cycle.map((s, i) => (
          <div key={s.id} className="flex flex-wrap items-end gap-3">
            {s.value_type === 'yes_no' ? (
              <Field label={title(s)}>
                <Select required={s.required} className="w-36" value={values[s.id] ?? ''} onChange={(e) => setValues((v) => ({ ...v, [s.id]: e.target.value }))}>
                  <option value="">Select</option>
                  <option value="1">Yes</option>
                  <option value="0">No</option>
                </Select>
              </Field>
            ) : s.value_type === 'choice' ? (
              <Field label={title(s)}>
                <Select required={s.required} className="w-52" value={values[s.id] ?? ''} onChange={(e) => setValues((v) => ({ ...v, [s.id]: e.target.value }))}>
                  <option value="">Select</option>
                  {s.options?.map((o) => <option key={o} value={o}>{o}</option>)}
                </Select>
              </Field>
            ) : s.value_type === 'signature' ? (
              <Field label={title(s)}><SignaturePad onChange={(png) => setBlob(s, png)} /></Field>
            ) : s.value_type === 'image' ? (
              <Field label={title(s)}>
                <Input type="file" accept="image/jpeg,image/png,image/webp" capture="environment" onChange={(e) => setBlob(s, e.target.files?.[0] ?? null)} />
              </Field>
            ) : s.value_type === 'date' || s.value_type === 'time' ? (
              <Field label={title(s)}>
                <Input required={s.required} type={s.value_type} className="w-44" value={values[s.id] ?? ''} onChange={(e) => setValues((v) => ({ ...v, [s.id]: e.target.value }))} />
              </Field>
            ) : s.value_type === 'text' ? (
              <Field label={title(s)}>
                <Input required={s.required} maxLength={s.max_length ?? 200} className="w-72" value={values[s.id] ?? ''} onChange={(e) => setValues((v) => ({ ...v, [s.id]: e.target.value }))} />
              </Field>
            ) : (
              <Field label={`${fullCycle.length > 1 ? `${label(s.stage)}: ` : ''}${s.parameter}${s.unit ? ` (${s.unit})` : ''}${limitsText(judgedBy(s) ?? {})}`}>
                <SignedNumberInput required={s.required} className="w-44" aria-label={s.parameter} value={values[s.id] ?? ''} onChange={(value) => setValues((v) => ({ ...v, [s.id]: value }))} />
              </Field>
            )}
            {results[i] && !['text', 'date', 'time', 'signature', 'image'].includes(s.value_type) && <Badge tone={results[i] === 'pass' ? 'ok' : results[i] === 'warn' ? 'warn' : 'critical'}>{results[i] === 'pass' ? (s.value_type === 'number' ? 'Within limits' : 'OK') : results[i] === 'warn' ? 'Approaching the limit' : s.value_type === 'number' ? 'Out of range' : 'Fails'}</Badge>}
          </div>
        ))}
        {usesProbe && probes.length > 0 && (
          <Field label="Thermometer used">
            <Select value={chosenProbe ? probeId : ''} onChange={(e) => setProbeId(e.target.value)}>
              <option value="">Choose the thermometer</option>
              {probes.map((p) => <option key={p.id} value={p.id} disabled={!inDate(p)}>{p.name} ({p.code}){inDate(p) ? '' : p.status === 'overdue' ? ' - check overdue' : p.status === 'failed' ? ' - failed, do not use' : ' - never checked'}</option>)}
            </Select>
          </Field>
        )}
        {needsReference && (
          <div className="space-y-1.5">
            <p className="text-sm font-medium">{cycle.find((s) => s.reference_label)?.reference_label ?? 'Batch, lot or product'}</p>
            <LotPicker value={lots} onChange={setLots} allowCustom={{ value: reference, onChange: setReference }} />
          </div>
        )}
        {dated && (
          <Field label={prefill?.startReadingId ? 'Time out (date and time)' : 'Time in (date and time)'}>
            <DateInput withTime required max={nowLocal()} value={doneAt} onChange={(v) => { setDoneAt(v); setDoneAtChanged(true) }} />
            <p className="mt-1 text-xs text-ink-muted">{selected?.kind === 'Reheating' && !prefill?.startReadingId ? 'Filled with now. Change it to the time it came out of refrigeration if that was earlier.' : 'Filled with now. Change it if it was done earlier, because it was busy.'}</p>
          </Field>
        )}
        {outStages.length > 0 && (
          <div className="space-y-2 rounded-md border border-border p-3">
            <p className="text-sm font-medium">{outGroups.length > 1 ? 'Time outs (optional)' : 'Time out (optional)'}</p>
            <p className="text-xs text-ink-muted">{selected?.kind === 'Cooling' ? (outGroups.length > 1 ? 'Leave empty while it is still cooling: you record each step from the open entry when it is done. Fill them in only if they are already done.' : 'Leave empty while it is still cooling: record the time out from the open entry when it is cooled.') : 'Leave empty while it is still defrosting: it shows as defrosting with the time so far, and you record the time out when it is done.'}</p>
            {outGroups.map((g, i) => {
              const lead = g[0]
              const number = g.find((c) => c.value_type === 'number')
              const yesNo = g.find((c) => c.value_type === 'yes_no')
              const ready = i === 0 || outDone(outGroups[i - 1])
              const out = outs[lead.id]
              const many = outGroups.length > 1
              return (
                <div key={lead.id} className="space-y-2">
                  {many && <p className="text-sm font-medium">{lead.stage}{number && (number.min_value != null || number.max_value != null) ? ` (${number.min_value ?? ''} to ${number.max_value ?? ''} ${number.unit ?? '°C'})` : ''}</p>}
                  <Field label={many ? `${lead.stage}: time (date and time)` : 'Time out (date and time)'}>
                    <DateInput withTime max={nowLocal()} disabled={!ready} value={out?.at ?? ''} onChange={(v) => setOut(lead.id, { at: v })} />
                  </Field>
                  {out?.at && number && <Field label={many ? `${lead.stage}: core temperature (C)` : 'Core temperature at the time out (C)'}><SignedNumberInput required value={out.temp} onChange={(v) => setOut(lead.id, { temp: v })} /></Field>}
                  {out?.at && yesNo && (
                    <Field label={yesNo.parameter}>
                      <Select required className="w-36" value={out.yes} onChange={(e) => setOut(lead.id, { yes: e.target.value })}>
                        <option value="">Select</option>
                        <option value="1">Yes</option>
                        <option value="0">No</option>
                      </Select>
                    </Field>
                  )}
                </div>
              )
            })}
          </div>
        )}
        {timeInCheck && !untimed && !reheated && !prefill?.startReadingId && selected?.kind !== 'Reheating' && (
          <Field label="Ready after (when its time out is due)">
            <Select value={readyHours} onChange={(e) => setReadyHours(e.target.value)}>
              <option value="">{timeInCheck.max_open_minutes ? `Standard: ${timeInCheck.max_open_minutes / 60} hours` : 'Standard'}</option>
              {[12, 24, 36, 48, 72].map((h) => <option key={h} value={h}>{h} hours</option>)}
            </Select>
          </Field>
        )}
        {reheated && (
          <Field label={`Core temperature after reheating (C)${reheated.min_value != null || reheated.max_value != null ? `, ${reheated.min_value ?? ''} to ${reheated.max_value ?? ''}` : ''}`}>
            <SignedNumberInput value={outs[reheated.id]?.temp ?? ''} onChange={(v) => setOut(reheated.id, { temp: v })} />
            <p className="mt-1 text-xs text-ink-muted">Leave empty if it is still being reheated: record it later from the open entry.</p>
          </Field>
        )}
        {reheated && (outs[reheated.id]?.temp ?? '') !== '' && (
          <Field label="Time out (date and time)">
            <DateInput withTime max={nowLocal()} value={outs[reheated.id]?.at ?? ''} onChange={(v) => setOut(reheated.id, { at: v })} />
            <p className="mt-1 text-xs text-ink-muted">Leave empty for now. Fill it in if the core temperature was taken earlier. It cannot be before the time in.</p>
          </Field>
        )}
        {needsLots && (
          <div role="group" aria-labelledby="lots-label" className="space-y-1.5 text-sm font-medium">{/* a div, not a Field: a label around the picker hands taps on its list to the first control inside it, which loses the tap on a phone */}
            <span id="lots-label">{selected?.kind === 'Defrosting' ? 'Which frozen lot is being defrosted' : 'Food lot or lots, or type what it is'}</span>
            {selected?.kind === 'Defrosting' && !!selected
              ? <DefrostLotPicker locationId={selected.location_id} value={lots} onChange={(l) => { setLots(l); if (l.length) { setCookedFrom(null) } }} noLot={{ name: reference, onName: (t) => { setReference(t); if (t) setLots([]); setCookedFrom(null) }, reason: comment, onReason: setComment }} />
              : <LotPicker value={lots} onChange={setLots} allowCustom={{ value: reference, onChange: setReference }} />}
            {picksBatch && batches.length > 0 && (
              <div className="mt-2 space-y-1">
                <p className="text-xs text-ink-muted">Cooked in the kitchen ({selected?.kind === 'Defrosting' ? 'last 90 days' : 'last 5 days'}). Tap one to use it:</p>
                <ul className="flex flex-wrap gap-2" aria-label="Cooked in the kitchen">
                  {batches.map((b) => (
                    <li key={b.label}>
                      <button type="button" aria-pressed={reference === b.label} onClick={() => { setLots([]); setReference(b.label); setCookedFrom(b.reading_id ?? null) }}
                        className={`flex flex-wrap items-center gap-1.5 rounded-full border px-3 py-1 text-sm ${reference === b.label ? 'border-brand bg-brand-soft font-medium text-brand' : 'border-border bg-surface hover:bg-surface-muted'}`}>
                        {b.label}
                        {!b.cooled && <Badge tone="warn">Still cooling</Badge>}
                        {b.reheated && <Badge tone="warn">Reheated already</Badge>}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {picksCooked && cookedItems.length > 0 && (
              <div className="mt-2 space-y-1">
                <p className="text-xs text-ink-muted">Recorded in the Cooking log (last 2 days). Tap one to use it, so the cooking and cooling records stay joined:</p>
                <ul className="flex flex-wrap gap-2" aria-label="Recorded in the Cooking log">
                  {cookedItems.map((c) => (
                    <li key={c.id}>
                      <button type="button" aria-pressed={chosenCooked?.id === c.id} onClick={() => { setLots([]); setReference(c.reference); setCookedFrom(c.id) }}
                        className={`flex flex-wrap items-center gap-1.5 rounded-full border px-3 py-1 text-sm ${chosenCooked?.id === c.id ? 'border-brand bg-brand-soft font-medium text-brand' : 'border-border bg-surface hover:bg-surface-muted'}`}>
                        {c.reference}
                        <span className="text-xs text-ink-muted">{c.value} {c.unit ?? '°C'}, {cookedWhen(c.recorded_at)}</span>
                        {c.cooling_started && <Badge tone="warn">Cooling started</Badge>}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {unmatched && (
              <p role="alert" className="mt-2 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-sm text-warn">
                &quot;{reference.trim()}&quot; does not match any dish cooled in the kitchen in the last {selected?.kind === 'Defrosting' ? '90' : '5'} days{batches.length > 0 ? ', so it will not be linked to its cooling record. Tap one of the dishes above, or check the spelling' : ', so it will not be linked to a cooling record. Check it was cooled and recorded, or carry on if it came from elsewhere'}.
              </p>
            )}
            {selected?.kind === 'Cooling' && <p className="mt-1 text-xs text-ink-muted">A name you type gets today&apos;s date and a number added, for example &quot;Chicken curry · 3 Dec 2026 · #1&quot;, so two batches of the same dish are never mixed up.</p>}
          </div>
        )}
      </div>
      {anyFail && (
        <div className="space-y-2 rounded-xl border border-danger/20 border-l-4 border-l-danger bg-danger-soft p-3">
          <p className="text-sm font-medium text-danger">A failed check will be recorded as failed and your supervisor alerted.</p>
          <Field label="Corrective action taken">
            <Input list="standard-actions" value={action} onChange={(e) => setAction(e.target.value)} />
            <datalist id="standard-actions">{standardActions.map((a) => <option key={a} value={a} />)}</datalist>
          </Field>
        </div>
      )}
      {!(selected?.kind === 'Defrosting' && needsLots && lots.length === 0 && reference.trim() !== '') && <Field label="Comments (optional)"><Input value={comment} onChange={(e) => setComment(e.target.value)} /></Field>}
      <Field label="Photo evidence (optional)">
        <Input type="file" accept="image/jpeg,image/png,image/webp" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </Field>
      <div className="sticky -bottom-5 -mx-6 -mb-5 border-t border-border bg-surface px-6 py-4">
        <Button type="submit" className="w-full sm:w-auto" disabled={busy || alreadyDone || !complete || (foods !== null && !pick) || (needsReference && reference.trim() === '' && lots.length === 0) || (needsLots && lots.length === 0 && reference.trim() === '') || (selected?.kind === 'Defrosting' && needsLots && lots.length === 0 && !chosenBatch && comment.trim().length < 5)}>
          {busy ? 'Saving...' : prefill?.retestOf ? 'Record retest' : cycle.length > 1 ? 'Record all' : 'Record check'}
        </Button>
      </div>
    </form>
  )
}
