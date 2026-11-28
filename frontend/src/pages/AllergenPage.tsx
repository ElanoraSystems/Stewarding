import { Plus, Printer } from 'lucide-react'
import { useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { fmtDate } from '@/lib/format'
import { useRun } from '@/lib/toast'
import { useApi } from '@/lib/useApi'

type Level = 'contains' | 'may_contain'
interface Dish { id: number; name: string; category: string; ingredients: string; allergens: Record<string, Level>; active: boolean; reviewed_on: string | null; reviewed_by: string; review_due: boolean }
interface Matrix { allergens: { key: string; label: string }[]; dishes: Dish[]; review_days: number }

const textarea = 'w-full rounded-lg border border-border-strong bg-surface p-2 text-sm focus-visible:outline-2 focus-visible:outline-brand'

/** Every dish against the 14 allergens a menu must declare. Anyone can look a dish up; reviewers keep it right. */
export function AllergenPage() {
  const { me } = useAuth()
  const { data, loading, reload } = useApi<Matrix>('/allergens')
  const [editing, setEditing] = useState<Dish | 'new' | null>(null)
  const [query, setQuery] = useState('')
  const canEdit = me?.permissions.includes('temp.review') ?? false
  const dishes = (data?.dishes ?? []).filter((d) => d.active && d.name.toLowerCase().includes(query.trim().toLowerCase()))
  const due = (data?.dishes ?? []).filter((d) => d.active && d.review_due).length

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Allergen matrix</h1>
        <div className="flex flex-wrap items-center gap-2">
          <Input aria-label="Find a dish" className="w-48" placeholder="Find a dish" value={query} onChange={(e) => setQuery(e.target.value)} />
          <Button variant="outline" onClick={() => window.print()}><Printer aria-hidden className="mr-2 h-4 w-4" />Print</Button>
          {canEdit && <Button onClick={() => setEditing('new')}><Plus className="h-4 w-4" /> Add a dish</Button>}
        </div>
      </div>
      <p className="text-sm text-ink-muted">The 14 allergens that must be declared. <span className="font-semibold text-danger">C</span> means the dish contains it, <span className="font-semibold text-warn">M</span> means it may contain it. A blank means none is used. If you are not sure, ask the kitchen before serving.</p>
      {due > 0 && <p role="status" className="rounded-md bg-warn-soft px-3 py-2 text-sm">{due} dish{due === 1 ? '' : 'es'} not checked in the last {data?.review_days} days. Open each one and confirm it is still right.</p>}

      {loading && !data ? <Skeleton className="h-40 w-full" /> : dishes.length === 0 ? <EmptyState title={query ? 'No dish matches.' : 'No dishes yet. Add each dish with its allergens.'} /> : (
        <div className="overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[900px] text-sm">
            <thead>
              <tr className="border-b border-border bg-surface-muted text-left text-xs">
                <th className="sticky left-0 bg-surface-muted px-3 py-2">Dish</th>
                {data?.allergens.map((a) => <th key={a.key} className="px-1.5 py-2 text-center font-medium [writing-mode:vertical-rl] rotate-180">{a.label}</th>)}
                <th className="px-3 py-2">Checked</th>
              </tr>
            </thead>
            <tbody>
              {dishes.map((d) => (
                <tr key={d.id} className="border-b border-border last:border-0">
                  <th scope="row" className="sticky left-0 bg-surface px-3 py-2 text-left font-medium">
                    {canEdit ? <button className="text-left underline-offset-2 hover:underline" onClick={() => setEditing(d)}>{d.name}</button> : d.name}
                    {d.category && <span className="block text-xs font-normal text-ink-muted">{d.category}</span>}
                  </th>
                  {data?.allergens.map((a) => {
                    const level = d.allergens[a.key]
                    return <td key={a.key} className="px-1.5 py-2 text-center" aria-label={`${d.name}, ${a.label}: ${level === 'contains' ? 'contains' : level === 'may_contain' ? 'may contain' : 'none'}`}>
                      {level === 'contains' ? <span className="font-semibold text-danger">C</span> : level === 'may_contain' ? <span className="font-semibold text-warn">M</span> : <span className="text-ink-muted/40">.</span>}
                    </td>
                  })}
                  <td className="whitespace-nowrap px-3 py-2 text-xs text-ink-muted">{d.reviewed_on ? fmtDate(d.reviewed_on) : 'Never'}{d.review_due && <Badge tone="warn">Review due</Badge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && data && <EditDish dish={editing === 'new' ? null : editing} allergens={data.allergens} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload() }} />}
    </div>
  )
}

function EditDish({ dish, allergens, onClose, onSaved }: { dish: Dish | null; allergens: Matrix['allergens']; onClose: () => void; onSaved: () => void }) {
  const run = useRun()
  const [name, setName] = useState(dish?.name ?? '')
  const [category, setCategory] = useState(dish?.category ?? '')
  const [ingredients, setIngredients] = useState(dish?.ingredients ?? '')
  const [levels, setLevels] = useState<Record<string, Level>>(dish?.allergens ?? {})
  const set = (key: string, value: string) => setLevels((l) => { const next = { ...l }; if (value) next[key] = value as Level; else delete next[key]; return next })
  const body = { name: name.trim(), category: category.trim(), ingredients: ingredients.trim(), allergens: levels }
  const done = async (action: () => Promise<unknown>, message: string) => { if (await run(action, message)) onSaved() }
  return (
    <Modal open wide title={dish ? `Edit ${dish.name}` : 'Add a dish'} onClose={onClose}
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        {dish && <Button variant="outline" onClick={() => done(() => api(`/allergens/${dish.id}`, { method: 'PUT', body: { active: false } }), 'Removed from the menu')}>Remove from the menu</Button>}
        {dish && <Button variant="outline" onClick={() => done(() => api(`/allergens/${dish.id}/review`, { body: {} }), 'Confirmed')}>Still correct</Button>}
        <Button disabled={name.trim().length < 2} onClick={() => done(() => (dish ? api(`/allergens/${dish.id}`, { method: 'PUT', body }) : api('/allergens', { body })), 'Saved')}>Save</Button>
      </>}>
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Dish"><Input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Category (optional)"><Input value={category} maxLength={60} placeholder="Starter" onChange={(e) => setCategory(e.target.value)} /></Field>
        </div>
        <Field label="Ingredients (optional)"><textarea className={textarea} rows={2} maxLength={2000} value={ingredients} onChange={(e) => setIngredients(e.target.value)} /></Field>
        <div className="grid gap-2 sm:grid-cols-2">
          {allergens.map((a) => (
            <Field key={a.key} label={a.label}>
              <Select value={levels[a.key] ?? ''} onChange={(e) => set(a.key, e.target.value)}><option value="">None</option><option value="contains">Contains</option><option value="may_contain">May contain</option></Select>
            </Field>
          ))}
        </div>
        <p className="text-sm text-ink-muted">Saving counts as checking the recipe today.</p>
      </div>
    </Modal>
  )
}
