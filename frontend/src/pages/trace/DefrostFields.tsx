import { DateInput } from '@/components/ui/date-input'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { SignedNumberInput } from '@/components/ui/signed-number-input'
import { BACK_DATED_REASONS, DEFROST_METHODS, type DefrostLimits } from '@/pages/trace/DefrostModals'

export interface DefrostDraft { temp: string; method: string; methodOther: string; startedAt: string; reason: string; finishedAt: string; core: string }
export const blankDefrost = (): DefrostDraft => ({ temp: '', method: '', methodOther: '', startedAt: '', reason: 'forgot', finishedAt: '', core: '' })

const nowLocal = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)

export const defrostDone = (d: DefrostDraft) =>
  d.temp !== '' && Number.isFinite(Number(d.temp)) && d.method !== '' && (d.method !== 'other' || d.methodOther.trim() !== '') && d.finishedAt !== '' && d.core !== '' && Number.isFinite(Number(d.core))

/** What the server needs for the defrost step of "Defrost and portion": time in and time out are both recorded, as in the Defrosting log. */
export function defrostBody(d: DefrostDraft) {
  return {
    temp_c: Number(d.temp), method: d.method, ...(d.method === 'other' ? { method_other: d.methodOther.trim() } : {}),
    started_at: new Date(d.startedAt || nowLocal()).toISOString(), back_dated_reason: d.reason,
    finished_at: new Date(d.finishedAt).toISOString(), core_temp_c: Number(d.core),
  }
}

/** The defrosting details asked for in the same window as the portions, for a lot that is still frozen. */
export function DefrostFields({ value, onChange, limits }: { value: DefrostDraft; onChange: (next: DefrostDraft) => void; limits: DefrostLimits }) {
  const set = (change: Partial<DefrostDraft>) => onChange({ ...value, ...change })
  const t = Number(value.temp)
  const outside = value.temp !== '' && Number.isFinite(t) && (t < limits.in_min || t > limits.in_max)
  return (
    <fieldset className="space-y-3 rounded-lg border border-border p-3">
      <legend className="px-1 text-sm font-semibold">Defrost it now, then portion it</legend>
      <p className="text-sm text-ink-muted">Record the defrosting time in and time out here. It is saved together with the portions, or not at all. The defrosted shelf life counts from the time out.</p>
      <Field label={`Temperature going in (C), frozen is ${limits.in_min} to ${limits.in_max}`}><SignedNumberInput value={value.temp} onChange={(temp) => set({ temp })} required /></Field>
      {outside && <p role="alert" className="text-sm text-danger">This is outside {limits.in_min} to {limits.in_max} C. It will be recorded with a warning.</p>}
      <Field label="Method of defrosting">
        <Select value={value.method} onChange={(e) => set({ method: e.target.value })} required>
          <option value="">Choose how it is defrosted</option>
          {DEFROST_METHODS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
        </Select>
      </Field>
      {value.method === 'other' && <Field label="Describe the method"><Input maxLength={30} value={value.methodOther} onChange={(e) => set({ methodOther: e.target.value })} required /></Field>}
      <Field label="Time in (date and time)"><DateInput withTime value={value.startedAt || nowLocal()} max={nowLocal()} onChange={(startedAt) => set({ startedAt })} /></Field>
      <Field label="Time out (date and time)"><DateInput withTime max={nowLocal()} value={value.finishedAt} onChange={(finishedAt) => set({ finishedAt })} /></Field>
      <Field label="Core temperature at the time out (C)"><SignedNumberInput value={value.core} onChange={(core) => set({ core })} required /></Field>
      {value.startedAt !== '' && (
        <Field label="If it is entered late, why? (used when the defrosted use-by has already passed)">
          <Select value={value.reason} onChange={(e) => set({ reason: e.target.value })}>
            {BACK_DATED_REASONS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </Select>
        </Field>
      )}
    </fieldset>
  )
}
