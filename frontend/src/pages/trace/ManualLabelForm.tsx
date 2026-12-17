import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { LabelActions, type CustomLabel } from '@/pages/trace/LabelActions'

const local = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
const iso = (value: string) => (value ? new Date(value).toISOString() : undefined)

/** A label typed by hand, the same 75 x 50 mm size as the lot labels, for food that was not received as a lot. It has no QR code and links to nothing. */
export function ManualLabelForm() {
  const [item, setItem] = useState('')
  const [detail, setDetail] = useState('')
  const [storage, setStorage] = useState('')
  const [made, setMade] = useState(() => local(new Date()))
  const [useBy, setUseBy] = useState('')
  const days = (n: number) => { const start = made ? new Date(made) : new Date(); start.setDate(start.getDate() + n); setUseBy(local(start)) }
  const ready = item.trim().length >= 2 && (!useBy || !made || new Date(useBy) > new Date(made))
  const custom: CustomLabel = { item: item.trim(), detail: detail.trim(), storage: storage.trim(), made_at: iso(made), use_by: iso(useBy) }

  return (
    <div className="space-y-4 rounded-xl border border-border bg-surface p-5">
      <div className="space-y-1">
        <h2 className="text-lg font-semibold">Manual label</h2>
        <p className="text-sm text-ink-muted">For food that was not received as a lot. It prints at the same size as the lot labels, with no QR code, and nothing is recorded against a lot.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Food name"><Input maxLength={120} placeholder="e.g. Staff meal, chicken and rice" value={item} onChange={(e) => setItem(e.target.value)} /></Field>
        <Field label="Description (optional)"><Input maxLength={120} value={detail} onChange={(e) => setDetail(e.target.value)} /></Field>
        <Field label="Storage note (optional)"><Input maxLength={60} placeholder="e.g. Keep chilled" value={storage} onChange={(e) => setStorage(e.target.value)} /></Field>
        <Field label="Made on"><Input type="datetime-local" value={made} onChange={(e) => setMade(e.target.value)} /></Field>
        <Field label="Use by (optional)"><Input type="datetime-local" value={useBy} onChange={(e) => setUseBy(e.target.value)} /></Field>
        <div className="flex flex-wrap items-end gap-2" role="group" aria-label="Use-by shortcuts">
          {[1, 2, 3].map((n) => <Button key={n} type="button" variant="outline" onClick={() => days(n)}>{n} day{n === 1 ? '' : 's'} after made</Button>)}
        </div>
      </div>
      {useBy && made && new Date(useBy) <= new Date(made) && <p role="alert" className="text-sm font-medium text-danger">The use-by must be after the time it was made.</p>}
      {ready ? <LabelActions ids={[]} custom={custom} /> : <p className="text-sm text-ink-muted">Type the food name to print.</p>}
    </div>
  )
}
