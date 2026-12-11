import { CalendarDays } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Input } from '@/components/ui/input'

/** A date (or date and time) typed and shown as dd/mm/yyyy whatever the browser or phone language is. The value going in and out is always ISO: YYYY-MM-DD, or YYYY-MM-DDTHH:mm. */
const PARTS = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?:[ T]+(\d{1,2}):(\d{2}))?$/
const ISO = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/

const pad = (n: number | string) => String(n).padStart(2, '0')

export function toDisplay(iso: string, withTime: boolean): string {
  const m = ISO.exec(iso ?? '')
  if (!m) return ''
  return `${m[3]}/${m[2]}/${m[1]}${withTime && m[4] ? ` ${m[4]}:${m[5]}` : ''}`
}

/** The ISO value for what was typed, or '' when it is not a whole, real date (and time). Typed ISO is accepted too. */
export function toIso(text: string, withTime: boolean): string {
  const t = text.trim()
  let y: number, mo: number, d: number, h = 0, mi = 0, hasTime = false
  const p = PARTS.exec(t)
  const i = ISO.exec(t)
  if (p) { d = +p[1]; mo = +p[2]; y = +p[3]; if (p[4] !== undefined) { h = +p[4]; mi = +p[5]; hasTime = true } }
  else if (i && t.length === (i[4] ? 16 : 10)) { y = +i[1]; mo = +i[2]; d = +i[3]; if (i[4]) { h = +i[4]; mi = +i[5]; hasTime = true } }
  else return ''
  const real = new Date(Date.UTC(y, mo - 1, d))
  if (real.getUTCFullYear() !== y || real.getUTCMonth() !== mo - 1 || real.getUTCDate() !== d || h > 23 || mi > 59) return ''
  if (withTime && !hasTime) return ''
  return `${y}-${pad(mo)}-${pad(d)}${withTime ? `T${pad(h)}:${pad(mi)}` : ''}`
}

/** Adds the slashes, space and colon as digits are typed. */
function shape(next: string, before: string, withTime: boolean): string {
  next = next.replace(/\/{2,}/g, '/').replace(/ {2,}/g, ' ').replace(/:{2,}/g, ':')  // the person typed the slash that was already added
  if (next.length <= before.length || /[-T]/.test(next)) return next  // deleting, or an ISO date being typed
  if (/^\d{2}$/.test(next) || /^\d{2}\/\d{2}$/.test(next)) return `${next}/`
  if (withTime && /^\d{2}\/\d{2}\/\d{4}$/.test(next)) return `${next} `
  if (withTime && /^\d{2}\/\d{2}\/\d{4} \d{2}$/.test(next)) return `${next}:`
  return next
}

interface Props { value: string; onChange: (iso: string) => void; withTime?: boolean; min?: string; max?: string; required?: boolean; disabled?: boolean; className?: string; 'aria-label'?: string }

export function DateInput({ value, onChange, withTime = false, min, max, required, disabled, className, ...rest }: Props) {
  const [text, setText] = useState(toDisplay(value, withTime))
  const native = useRef<HTMLInputElement>(null)
  const box = useRef<HTMLInputElement>(null)
  useEffect(() => { setText((t) => (toIso(t, withTime) === value ? t : toDisplay(value, withTime))) }, [value, withTime])
  const typed = toIso(text, withTime)
  const wrong = text.trim() !== '' && !typed ? 'Enter the date as dd/mm/yyyy' + (withTime ? ' hh:mm' : '') : typed && min && typed < min.slice(0, typed.length) ? 'This is too early' : typed && max && typed > max.slice(0, typed.length) ? 'This is too late' : ''
  useEffect(() => { box.current?.setCustomValidity(wrong) }, [wrong])
  const change = (raw: string) => {
    const next = shape(raw, text, withTime)
    setText(next)
    const iso = toIso(next, withTime)
    if (iso) onChange(iso)
    else if (next.trim() === '') onChange('')
  }
  const pick = () => { try { native.current?.showPicker() } catch { native.current?.focus() } }
  return (
    <div className="relative">
      <Input ref={box} type="text" inputMode="numeric" autoComplete="off" placeholder={withTime ? 'dd/mm/yyyy hh:mm' : 'dd/mm/yyyy'} value={text} required={required} disabled={disabled} aria-invalid={wrong ? true : undefined}
        className={`pr-10 ${className ?? ''}`} onChange={(e) => change(e.target.value)} onBlur={() => setText(toDisplay(typed || value, withTime) || text)} {...rest} />
      <button type="button" tabIndex={-1} disabled={disabled} aria-label="Pick from a calendar" onClick={pick} className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-ink-muted hover:text-ink"><CalendarDays className="h-4 w-4" aria-hidden /></button>
      <input ref={native} type={withTime ? 'datetime-local' : 'date'} tabIndex={-1} aria-hidden value={value} min={min} max={max} disabled={disabled} className="pointer-events-none absolute inset-0 opacity-0" onChange={(e) => { if (e.target.value) { onChange(e.target.value); setText(toDisplay(e.target.value, withTime)) } }} />
    </div>
  )
}
