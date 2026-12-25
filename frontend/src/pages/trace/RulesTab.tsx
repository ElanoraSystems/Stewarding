import { useState } from 'react'
import { Input } from '@/components/ui/input'
import { Skeleton, Table, Td, Th } from '@/components/ui/table'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useRun } from '@/lib/toast'
import { useApi } from '@/lib/useApi'
import { RECEIVED_CONDITIONS, type Rules } from '@/pages/trace/types'

type Unit = 'days' | 'hours'
const UNIT_KEY = 'shelf-life-unit'
const initialUnit = (): Unit => { try { return localStorage.getItem(UNIT_KEY) === 'hours' ? 'hours' : 'days' } catch { return 'days' } }
const round2 = (n: number) => Math.round(n * 100) / 100
/** The shelf life is stored in hours; this is how it is shown and typed: hours as they are, or days (hours / 24, up to two decimals so 36 hours reads 1.5). */
const shown = (hours: number | undefined, unit: Unit) => (hours === undefined ? '' : String(unit === 'days' ? round2(hours / 24) : hours))
const toHours = (typed: string, unit: Unit) => Math.max(1, Math.round(unit === 'days' ? Number(typed) * 24 : Number(typed)))

/** How long each kind of food keeps in each condition, shown in days or hours (kept in hours); the use-by date of a lot is worked out from these. */
export function RulesTab() {
  const { me } = useAuth()
  const run = useRun()
  const { data, reload } = useApi<Rules>('/lots/rules')
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [limits, setLimits] = useState<Record<string, string>>({})
  const [unit, setUnitState] = useState<Unit>(initialUnit)
  const setUnit = (next: Unit) => { setUnitState(next); setDraft({}); try { localStorage.setItem(UNIT_KEY, next) } catch { /* the choice just is not remembered */ } }
  const canEdit = me?.permissions.includes('lot.manage') ?? false

  if (!data) return <Skeleton className="h-48 w-full" />
  const current = (group: string, condition: string) => data.rules.find((r) => r.food_group === group && r.condition === condition)
  const key = (group: string, condition: string) => `${group}:${condition}`

  async function save(group: string, condition: string) {
    const typed = draft[key(group, condition)]
    const existing = current(group, condition)
    setDraft((d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== key(group, condition))))
    if (typed === undefined || typed === shown(existing?.hours, unit)) return
    const ok = typed === ''
      ? existing && await run(() => api(`/lots/rules/${existing.id}`, { method: 'DELETE' }), 'Rule removed')
      : await run(() => api('/lots/rules', { method: 'PUT', body: { food_group: group, condition, hours: toHours(typed, unit) } }), 'Rule saved')
    if (ok) reload()
  }

  async function saveLimit(condition: string) {
    const typed = limits[condition]
    setLimits((d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== condition)))
    if (typed === undefined || typed === '' || Number(typed) === data?.cold_chain[condition]) return
    if (await run(() => api('/lots/cold-chain', { method: 'PUT', body: { condition, max_c: Number(typed) } }), 'Limit saved')) reload()
  }

  return (
    <div className="space-y-8">
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold">Shelf life</h2>
          <div role="group" aria-label="Show shelf life in" className="inline-flex rounded-lg border border-border bg-surface p-0.5">
            {(['days', 'hours'] as const).map((u) => (
              <button key={u} type="button" aria-pressed={unit === u} onClick={() => setUnit(u)}
                className={`min-h-9 rounded-md px-3 text-sm font-medium ${unit === u ? 'bg-brand text-brand-ink' : 'text-ink-muted hover:text-ink'}`}>{u === 'days' ? 'Days' : 'Hours'}</button>
            ))}
          </div>
        </div>
        <Table>
          <thead><tr><Th>Food</Th>{data.conditions.map((c) => <Th key={c.key} className="text-right">{c.label} ({unit})</Th>)}</tr></thead>
          <tbody>
            {data.groups.map((g) => (
              <tr key={g.key}>
                <Td className="font-medium">{g.label}</Td>
                {data.conditions.map((c) => (
                  <Td key={c.key} className="text-right">
                    <Input
                      aria-label={`${g.label}, ${c.label}, ${unit}`}
                      type="number"
                      min={unit === 'days' ? 0.05 : 1}
                      max={unit === 'days' ? 365 : 8760}
                      step={unit === 'days' ? 0.5 : 1}
                      disabled={!canEdit}
                      className="ml-auto h-9 w-24 text-right tabular-nums"
                      placeholder="not set"
                      value={draft[key(g.key, c.key)] ?? shown(current(g.key, c.key)?.hours, unit)}
                      onChange={(e) => setDraft((d) => ({ ...d, [key(g.key, c.key)]: e.target.value }))}
                      onBlur={() => save(g.key, c.key)}
                      onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
                    />
                  </Td>
                ))}
              </tr>
            ))}
          </tbody>
        </Table>
      </div>
      <div className="space-y-3">
        <h2 className="text-base font-semibold">Warmest arrival temperature</h2>
        <div className="flex flex-wrap gap-4">
          {RECEIVED_CONDITIONS.map(([condition, text]) => (
            <label key={condition} className="text-sm">
              <span className="block pb-1 font-medium">{text} (&deg;C)</span>
              <Input
                aria-label={`${text}, warmest arrival temperature in C`}
                type="number"
                step="0.5"
                min={-60}
                max={30}
                disabled={!canEdit}
                className="h-9 w-28 tabular-nums"
                value={limits[condition] ?? String(data.cold_chain[condition])}
                onChange={(e) => setLimits((d) => ({ ...d, [condition]: e.target.value }))}
                onBlur={() => saveLimit(condition)}
                onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
              />
            </label>
          ))}
        </div>
      </div>
    </div>
  )
}
