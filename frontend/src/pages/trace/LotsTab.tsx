import { Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Pagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { useAuth } from '@/lib/auth'
import { FOOD_GROUPS } from '@/lib/reportCatalog'
import { qs, useApi } from '@/lib/useApi'
import { BulkStatusModal } from '@/pages/trace/BulkStatusModal'
import { UsedSomeModal } from '@/pages/trace/UsedSomeModal'
import { LotCard } from '@/pages/trace/LotCard'
import { LotWindow } from '@/pages/trace/LotWindow'
import { STATUS_LABEL, type Lot } from '@/pages/trace/types'

const SIZE = 15
const dayKey = (iso?: string) => (iso ? new Date(iso).toLocaleDateString('en-CA') : '')
const dayHeading = (iso: string) => {
  const key = dayKey(iso)
  if (key === dayKey(new Date().toISOString())) return 'Today'
  if (key === dayKey(new Date(Date.now() - 86400000).toISOString())) return 'Yesterday'
  return new Date(iso).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
}

/** Deliveries (listed together by food group) or the portion lots cut from them, each on its own tab. */
export function LotsTab({ kind: initialKind }: { kind: 'received' | 'portion' | 'all' }) {
  const [params] = useSearchParams()
  const [kind, setKind] = useState<'received' | 'portion' | 'all'>(() => { const k = params.get('kind'); return k === 'received' || k === 'portion' ? k : initialKind })
  const [search, setSearch] = useState('')
  const [view, setView] = useState<'live' | 'history'>('live')  // used up and discarded lots live in History so they never mix with what is on the shelves
  const [status, setStatus] = useState(() => (params.get('filter') === 'hold' ? 'on_hold' : ''))
  const [group, setGroup] = useState('')
  const [storage, setStorage] = useState('')
  const [supplier, setSupplier] = useState('')
  const [soon, setSoon] = useState(() => params.get('filter') === 'soon')
  const [page, setPage] = useState(1)
  const { me } = useAuth()
  const canClear = !!me && (me.permissions.includes('lot.split') || me.permissions.includes('lot.manage'))
  const [picked, setPicked] = useState<number[]>([])  // ticked lots, cleared together
  const [usingSome, setUsingSome] = useState<Lot | null>(null)
  const [clearing, setClearing] = useState<{ ids: number[]; status: 'used_up' | 'discarded' } | null>(null)
  const navigate = useNavigate()
  const [openId, setOpen] = useState<number | null>(null)  // the lot whose window is open
  // a label's QR code opens its lot: /l/CODE leads here with ?lot=CODE
  const wanted = params.get('lot')
  const linked = useApi<{ id: number }>(wanted ? `/lots/by-code/${encodeURIComponent(wanted)}` : null)
  useEffect(() => {
    if (linked.data) {
      navigate(`/traceability/lot/${linked.data.id}`, { replace: true })  // a label's QR code lands on the lot's own page
    }
  }, [linked.data, navigate])
  const suppliers = useApi<{ id: number; name: string }[]>('/lots/suppliers')
  const { data, loading, reload } = useApi<{ total: number; items: Lot[] }>(`/lots${qs({ kind: kind === 'all' ? '' : kind, storage, q: search, status: status || view, food_group: group, supplier_id: supplier, expiring_hours: soon ? 48 : '', page, size: SIZE })}`)
  // a ticked lot that is no longer on the page (another page, filter or search) is unticked, so nothing out of sight is cleared
  useEffect(() => { if (data) setPicked((p) => (p.every((id) => data.items.some((l) => l.id === id)) ? p : p.filter((id) => data.items.some((l) => l.id === id)))) }, [data])

  return (
    <div className="space-y-4">
      <div role="group" aria-label="Deliveries or portions" className="inline-flex overflow-hidden rounded-lg border border-border">
        {([['all', 'All'], ['received', 'Deliveries'], ['portion', 'Portions']] as const).map(([key, text]) => (
          <button key={key} type="button" aria-pressed={kind === key} onClick={() => { setKind(key); setPage(1) }}
            className={`min-h-10 px-4 text-sm font-medium ${kind === key ? 'bg-brand-soft text-brand-deep' : 'bg-surface text-ink-muted hover:bg-surface-muted'}`}>{text}</button>
        ))}
      </div>
      <div role="group" aria-label="Live or history" className="flex gap-2">
        {([['live', 'Live'], ['history', 'History (used up or discarded)']] as const).map(([key, text]) => (
          <button key={key} type="button" aria-pressed={view === key} onClick={() => { setView(key); setStatus(''); setSoon(false); setPage(1) }}
            className={`min-h-10 rounded-full border px-4 text-sm font-medium ${view === key ? 'border-brand bg-brand-soft text-brand-deep' : 'border-border bg-surface text-ink-muted hover:bg-surface-muted'}`}>{text}</button>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface p-4">
        <div className="relative min-w-52 flex-1">
          <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-ink-muted" aria-hidden />
          <Input aria-label="Search lots" autoFocus={params.get('find') === '1'} className="pl-9" placeholder="Lot code, food, portion name or supplier lot" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1) }} />
        </div>
        <Select aria-label="Status" className="w-auto" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
          <option value="">{view === 'live' ? 'Active or on hold' : 'Used up or discarded'}</option>
          {Object.entries(STATUS_LABEL).filter(([key]) => (view === 'live' ? key === 'active' || key === 'on_hold' : key === 'used_up' || key === 'discarded')).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
        </Select>
        <Select aria-label="Food group" className="w-auto" value={group} onChange={(e) => { setGroup(e.target.value); setPage(1) }}>
          <option value="">Any food group</option>
          {FOOD_GROUPS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </Select>
        {(suppliers.data?.length ?? 0) > 0 && (
          <Select aria-label="Supplier" className="w-auto" value={supplier} onChange={(e) => { setSupplier(e.target.value); setPage(1) }}>
            <option value="">Any supplier</option>
            {suppliers.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
        )}
        {view === 'live' && <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={soon} onChange={(e) => { setSoon(e.target.checked); setPage(1) }} /> Use-by within 48 hours
        </label>}
      </div>
      <div role="group" aria-label="Storage" className="flex flex-wrap gap-2">
        {[['', 'All'], ['chilled', 'Chilled'], ['frozen', 'Frozen'], ['thawed', 'Defrosted']].map(([key, text]) => (
          <button key={key} type="button" aria-pressed={storage === key} onClick={() => { setStorage(key); setPage(1) }}
            className={`min-h-10 rounded-full border px-4 text-sm font-medium ${storage === key ? 'border-brand bg-brand-soft text-brand-deep' : 'border-border bg-surface text-ink-muted hover:bg-surface-muted'}`}>{text}</button>
        ))}
      </div>
      {canClear && view === 'live' && (data?.items.some((l) => l.status === 'active') ?? false) && (
        <div className="sticky top-0 z-10 flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface p-3">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="h-5 w-5" checked={!!data && picked.length > 0 && data.items.filter((l) => l.status === 'active').every((l) => picked.includes(l.id))}
              onChange={(e) => setPicked(e.target.checked ? (data?.items ?? []).filter((l) => l.status === 'active').map((l) => l.id) : [])} /> Select all on this page
          </label>
          {picked.length > 0 && (
            <>
              <span className="text-sm font-medium">{picked.length} selected</span>
              <Button type="button" size="sm" onClick={() => setClearing({ ids: picked, status: 'used_up' })}>Mark as used up</Button>
              <Button type="button" size="sm" variant="outline" onClick={() => setClearing({ ids: picked, status: 'discarded' })}>Discard</Button>
              <Button type="button" size="sm" variant="ghost" onClick={() => setPicked([])}>Clear selection</Button>
            </>
          )}
        </div>
      )}
      {loading && !data && <Skeleton className="h-32 w-full" />}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {data?.items.map((l, i) => (
          <div key={l.id} className="contents">
            {dayKey(l.created_at) !== dayKey(data.items[i - 1]?.created_at) && <h3 className="col-span-full pt-2 text-sm font-semibold uppercase tracking-wide text-ink-muted">{dayHeading(l.created_at)}{l.kind === 'received' ? ' - received' : ' - portioned'}</h3>}
            <div className="flex min-w-0 flex-col gap-1.5">
              <div className="min-h-0 flex-1"><LotCard lot={l} onOpen={setOpen} /></div>
              {canClear && view === 'live' && l.status === 'active' && (
                <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                  <label className="flex min-h-10 items-center gap-2 text-sm">
                    <input type="checkbox" aria-label={`Select ${l.code}`} className="h-5 w-5 shrink-0" checked={picked.includes(l.id)}
                      onChange={(e) => setPicked((all) => (e.target.checked ? [...all, l.id] : all.filter((id) => id !== l.id)))} /> Select
                  </label>
                  <div className="flex flex-wrap justify-end gap-2">
                    {l.kind === 'portion' && (l.packs_left ?? 0) > 1 && <Button type="button" size="sm" variant="outline" onClick={() => setUsingSome(l)}>Used some</Button>}
                    <Button type="button" size="sm" variant="outline" onClick={() => setClearing({ ids: [l.id], status: 'used_up' })}>Used up</Button>
                  </div>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
      {data?.items.length === 0 && <EmptyState title={view === 'history' ? 'Nothing used up or discarded yet' : kind === 'received' ? 'No deliveries found' : kind === 'portion' ? 'No portioned lots found' : 'No lots found'} />}
      {openId !== null && <LotWindow id={openId} code={data?.items.find((l) => l.id === openId)?.code} onOpen={setOpen} onClose={() => setOpen(null)} onChanged={reload} />}
      {usingSome && <UsedSomeModal lot={usingSome} onClose={() => setUsingSome(null)} onDone={reload} />}
      {clearing && <BulkStatusModal ids={clearing.ids} status={clearing.status} onClose={() => setClearing(null)} onDone={() => { setPicked([]); reload() }} />}
      {data && <Pagination page={page} size={SIZE} total={data.total} onPage={setPage} />}
    </div>
  )
}
