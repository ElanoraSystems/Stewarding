import { useNavigate } from 'react-router-dom'
import { Search } from 'lucide-react'
import { useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/lib/auth'
import { UnlinkedDefrostsModal } from '@/pages/UnlinkedDefrostsModal'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Pagination } from '@/components/ui/pagination'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { fmtDateTime } from '@/lib/format'
import { qs, useApi } from '@/lib/useApi'
import { amountText } from '@/lib/units'
import { Facts } from '@/pages/trace/LotFamily'
import { STATUS_LABEL, STATUS_TONE, type Lot } from '@/pages/trace/types'

type Row = Lot & { finished_at: string | null; finish_note: string | null; from_lot: string | null; minutes: number | null; portions?: string[]; over_limit?: boolean }
const STATES = [['all', 'All'], ['progress', 'Defrosting now'], ['finished', 'Defrosted']] as const
const SIZE = 15
const dayKey = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString('en-CA') : '')
const dayHeading = (iso: string) => {
  const key = dayKey(iso)
  if (key === dayKey(new Date().toISOString())) return 'Today'
  if (key === dayKey(new Date(Date.now() - 86400000).toISOString())) return 'Yesterday'
  return new Date(iso).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
}
const since = (m: number) => (m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`)

/** Every lot that was defrosted, whole lots and portions together, with time in, time out and use-by. */
export function DefrostedTab() {
  const [state, setState] = useState<'all' | 'progress' | 'finished'>('all')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const { me } = useAuth()
  const [linking, setLinking] = useState(false)
  const unlinked = useApi<unknown[]>(me?.permissions.includes('lot.manage') ? '/lots/unlinked-defrosts' : null)
  const waiting = Array.isArray(unlinked.data) ? unlinked.data.length : 0
  const navigate = useNavigate()
  const setOpen = (id: number) => navigate(`/traceability/lot/${id}`)
  const { data, loading } = useApi<{ total: number; items: Row[] }>(`/lots/defrosted${qs({ state, q: search, page, size: SIZE })}`)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface p-4">
        <div className="relative min-w-52 flex-1">
          <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-ink-muted" aria-hidden />
          <Input aria-label="Search defrosted lots" className="pl-9" placeholder="Lot code, food or supplier lot" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1) }} />
        </div>
        {waiting > 0 && <Button type="button" variant="outline" onClick={() => setLinking(true)}>Entries with no lot ({waiting})</Button>}
        <div role="group" aria-label="Defrosting state" className="flex flex-wrap gap-2">
          {STATES.map(([key, text]) => (
            <button key={key} type="button" aria-pressed={state === key} onClick={() => { setState(key); setPage(1) }}
              className={`min-h-10 rounded-full border px-4 text-sm font-medium ${state === key ? 'border-brand bg-brand-soft text-brand-deep' : 'border-border bg-surface text-ink-muted hover:bg-surface-muted'}`}>{text}</button>
          ))}
        </div>
      </div>
      {loading && !data ? <Skeleton className="h-32 w-full" /> : !data?.items.length ? <EmptyState title="Nothing defrosted yet"  /> : (
        <ul className="space-y-4">
          {data.items.map((x, i) => (
            <li key={x.id} className="space-y-2">
              {dayKey(x.thawed_at) !== dayKey(data.items[i - 1]?.thawed_at) && <h3 className="pt-2 text-sm font-semibold uppercase tracking-wide text-ink-muted">{dayHeading(x.thawed_at ?? x.created_at)} - defrosting started</h3>}
              <Card className="overflow-hidden">
                <button type="button" onClick={() => setOpen(x.id)} className="block w-full space-y-1 p-4 text-left hover:bg-surface-muted/60">
                  <span className="flex flex-wrap items-center justify-between gap-2">
                    <span className="break-all text-base font-semibold">{x.code}</span>
                    <span className="flex flex-wrap items-center gap-1.5">
                      <Badge>{x.kind === 'portion' ? 'Portion lot' : 'Whole lot'}</Badge>
                      <Badge tone={x.finished_at ? 'ok' : 'warn'}>{x.finished_at ? 'Defrosted' : 'Defrosting now'}</Badge>
                      {x.over_limit && <Badge tone="critical">Past the longest defrost</Badge>}
                      <Badge tone={STATUS_TONE[x.status]}>{STATUS_LABEL[x.status]}</Badge>
                    </span>
                  </span>
                  <span className="block text-sm"><span className="font-medium">{x.item}</span>
                    {x.qty !== null && <span className="text-ink-muted"> - {amountText(x.qty, x.unit ?? '')}</span>}
                    {x.from_lot && <span className="text-ink-muted"> - taken from {x.from_lot}</span>}</span>
                  <Facts lot={x} />
                  <span className="flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-ink-muted">
                    <span>Time in {x.thawed_at ? fmtDateTime(x.thawed_at) : '-'}</span>
                    <span>{x.finished_at ? `Time out ${fmtDateTime(x.finished_at)}` : `Waiting for the time out, ${since(x.minutes ?? 0)} so far`}</span>
                    {x.finish_note && <span>{x.finish_note}</span>}
                  </span>
                  {!!x.portions?.length && <span className="block text-xs text-ink-muted">Portions cut from it: {x.portions.join(', ')}</span>}
                </button>
              </Card>
            </li>
          ))}
        </ul>
      )}
      <UnlinkedDefrostsModal open={linking} onClose={() => setLinking(false)} onChanged={unlinked.reload} />
      <Pagination page={page} size={SIZE} total={data?.total ?? 0} onPage={setPage} />
    </div>
  )
}
