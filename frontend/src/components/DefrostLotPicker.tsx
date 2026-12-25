import { useEffect, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { fmtDateTime } from '@/lib/format'
import type { LotChoice } from '@/components/LotPicker'

interface Row { id: number; code: string; item: string | null; pack: string | null; packs: number | null; qty: number | null; unit: string | null; use_by: string | null; past_use_by: boolean; location: string | null; supplier_lot: string | null; started_at: string | null; blocked?: string | null }
interface Found { frozen: Row[]; defrosting: Row[] }

const detail = (x: Row) => [x.qty != null ? `${x.qty} ${x.unit ?? ''}`.trim() : null, x.packs && x.packs > 1 ? `${x.packs} packs` : null, x.pack, x.supplier_lot ? `batch ${x.supplier_lot}` : null, x.location].filter(Boolean).join(' · ')

interface Props {
  locationId: number
  value: LotChoice[]
  onChange: (lots: LotChoice[]) => void
  /** Food that is not a lot: its name and the reason, both typed, only after "Record without a lot" is chosen. */
  noLot: { name: string; onName: (text: string) => void; reason: string; onReason: (text: string) => void }
}

/** The Defrosting log's time in: frozen lots to tap, found by typing part of a code or the food. Lots already defrosting are shown greyed so one is never put in twice. */
export function DefrostLotPicker({ locationId, value, onChange, noLot }: Props) {
  const [text, setText] = useState('')
  const [found, setFound] = useState<Found | null>(null)
  const [without, setWithout] = useState(noLot.name !== '')
  useEffect(() => {
    const timer = setTimeout(() => {
      api<Found>(`/lots/defrostable?location_id=${locationId}${text.trim() ? `&q=${encodeURIComponent(text.trim())}` : ''}`).then(setFound).catch(() => setFound({ frozen: [], defrosting: [] }))
    }, text ? 200 : 0)
    return () => clearTimeout(timer)
  }, [text, locationId])
  const chosen = (id: number) => value.some((v) => v.id === id)
  const toggle = (x: Row) => {
    if (x.blocked) return
    if (chosen(x.id)) onChange(value.filter((v) => v.id !== x.id))
    else { noLot.onName(''); onChange([...value, { id: x.id, code: x.code, label: x.item ?? undefined }].slice(0, 20)) }
  }
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Input aria-label="Find a frozen lot" className="min-w-60 flex-1" placeholder="Type part of the lot code or the food" value={text} onChange={(e) => setText(e.target.value)} />
        <Badge>Frozen lots only</Badge>
      </div>
      {found && found.frozen.length === 0 && found.defrosting.length === 0 && <p className="text-sm text-ink-muted">No frozen lot matches{text.trim() ? ` "${text.trim()}"` : ' here'}. {text.trim() ? 'Check the code, or ' : 'If the food is not a lot, '}use &quot;Record without a lot&quot;.</p>}
      {found && found.frozen.length > 0 && (
        <ul aria-label="Frozen lots" className="max-h-72 space-y-2 overflow-y-auto">
          {found.frozen.map((x) => (
            <li key={x.id} className={`flex items-center justify-between gap-3 rounded-xl border p-3 ${chosen(x.id) ? 'border-brand bg-brand-soft' : 'border-border bg-surface'}`}>
              <span className="min-w-0 text-sm">
                <span className="block font-semibold">{x.item} <span className="font-normal text-ink-muted">{x.code}</span></span>
                <span className="block text-xs text-ink-muted">{detail(x)}{x.use_by ? ` · Use by ${fmtDateTime(x.use_by)}` : ''}</span>
                {x.blocked && <span className="block text-xs text-danger">{x.blocked}</span>}
              </span>
              <Button type="button" size="sm" variant={chosen(x.id) ? 'default' : 'outline'} aria-pressed={chosen(x.id)} aria-label={`${chosen(x.id) ? 'Chosen' : 'Choose'} ${x.code}`} disabled={!!x.blocked} onClick={() => toggle(x)}>{chosen(x.id) ? 'Chosen' : 'Choose'}</Button>
            </li>
          ))}
        </ul>
      )}
      {found && found.defrosting.length > 0 && (
        <ul aria-label="Already defrosting" className="space-y-2">
          {found.defrosting.map((x) => (
            <li key={x.id} className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-surface-muted/60 p-3 text-sm text-ink-muted">
              <span className="font-medium">{x.item} {x.code}</span>
              <Badge tone="warn">Already defrosting since {fmtDateTime(x.started_at)}</Badge>
              <span className="text-xs">Record its time out instead.</span>
            </li>
          ))}
        </ul>
      )}
      {value.length > 0 && <p className="text-sm font-medium">Chosen: {value.map((v) => v.code).join(', ')}</p>}
      {!without && value.length === 0 && (
        <button type="button" className="text-sm text-ink-muted underline" onClick={() => setWithout(true)}>Not a listed lot? Record without a lot</button>
      )}
      {without && value.length === 0 && (
        <div className="space-y-2 rounded-xl border border-warn/40 bg-warn/10 p-3">
          <p className="text-sm font-medium">Without a lot (a manager will see this entry and can link it later)</p>
          <Input aria-label="Food name" placeholder="What is it, for example Prawns, shop-bought" maxLength={120} value={noLot.name} onChange={(e) => noLot.onName(e.target.value)} />
          <Input aria-label="Why is there no lot" placeholder="Why there is no lot, for example made in the kitchen" maxLength={200} value={noLot.reason} onChange={(e) => noLot.onReason(e.target.value)} />
        </div>
      )}
    </div>
  )
}
