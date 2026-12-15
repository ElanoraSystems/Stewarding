import { Link, useParams } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { useApi } from '@/lib/useApi'
import { useAuth } from '@/lib/auth'
import { fmtDateTime } from '@/lib/format'

interface Step {
  code: string
  kind: string
  item: string | null
  condition_label: string
  location: string | null
  at: string | null
  produced_on: string | null
  expiry_on: string | null
  use_by: string | null
  supplier: string | null
  pack_description: string | null
  thawed_at: string | null
  refrozen: boolean
}
interface Card extends Step { defrost_count?: number; group_label: string; origin: string | null; status: string; past_use_by: boolean; pack_count: number | null; blocked: string | null; journey: Step[] }

const KINDS: Record<string, string> = { received: 'Received', portion: 'Portioned', defrosted: 'Defrosted', issued: 'Issued' }

function day(text: string | null) {
  if (!text) return ''
  const [y, m, d] = text.slice(0, 10).split('-')
  return `${d}/${m}/${y}`
}

/** What a label's QR code shows to kitchen and outlet staff: the item, its dates and where it has been. It is read-only and has nothing from the lot system. */
export function LabelCard() {
  const { code = '' } = useParams()
  const { me } = useAuth()
  const { data, error, loading } = useApi<Card>(`/lots/card/${encodeURIComponent(code)}`)
  const timezone = me?.locations[0]?.timezone
  if (loading) return <div className="p-8 text-sm text-ink-muted">Loading...</div>
  if (error || !data) return <div className="mx-auto max-w-md p-6 text-sm"><p className="font-medium">This label could not be found.</p><p className="mt-1 text-ink-muted">Check the code, or ask the person who sent the food.</p></div>
  return (
    <main className="mx-auto max-w-md space-y-4 p-4">
      <header className="space-y-1">
        <p className="text-xs uppercase tracking-wide text-ink-muted">{data.group_label} · {data.code}</p>
        <h1 className="text-2xl font-semibold">{data.item}</h1>
        <p className="text-sm text-ink-muted">{data.condition_label}{data.pack_description ? ` · ${data.pack_description}` : ''}{data.pack_count && data.pack_count > 1 ? ` · ${data.pack_count} packs` : ''}</p>
        {data.blocked ? <Badge tone="critical">Do not use: {data.blocked}</Badge> : <Badge tone="ok">OK to use</Badge>}
      </header>
      <dl className="grid grid-cols-2 gap-3 rounded-xl border border-border bg-surface p-3 text-sm">
        <div><dt className="text-xs text-ink-muted">Use by</dt><dd className={data.past_use_by ? 'font-medium text-danger' : 'font-medium'}>{data.use_by ? fmtDateTime(data.use_by, timezone) : '-'}</dd></div>
        <div><dt className="text-xs text-ink-muted">Where</dt><dd>{data.location ?? '-'}</dd></div>
        {data.origin && <div><dt className="text-xs text-ink-muted">Origin</dt><dd>{data.origin}</dd></div>}
        {data.supplier && <div><dt className="text-xs text-ink-muted">Supplier</dt><dd>{data.supplier}</dd></div>}
        {data.expiry_on && <div><dt className="text-xs text-ink-muted">Supplier expiry</dt><dd>{day(data.expiry_on)}</dd></div>}
        {(data.refrozen || (data.defrost_count ?? 0) > 1) && (
          <div className="col-span-2 flex flex-wrap gap-1.5">
            {data.refrozen && <Badge tone="warn">Possibly refrozen</Badge>}
            {(data.defrost_count ?? 0) > 1 && <Badge tone="warn">Defrosted {data.defrost_count} times</Badge>}
          </div>
        )}
      </dl>
      <section aria-label="Where it has been">
        <h2 className="mb-2 text-sm font-semibold">Where it has been</h2>
        <ol className="space-y-0 border-l-2 border-border pl-4">
          {data.journey.map((s, i) => (
            <li key={s.code} className="relative pb-4 last:pb-0">
              <span className={`absolute -left-[1.4rem] top-1 h-3 w-3 rounded-full ${i === data.journey.length - 1 ? 'bg-brand' : 'bg-border'}`} />
              <p className="text-sm font-medium">{KINDS[s.kind] ?? s.kind}{s.item ? `: ${s.item}` : ''}</p>
              <p className="text-xs text-ink-muted">{s.code}{s.at ? ` · ${fmtDateTime(s.at, timezone)}` : ''}{s.location ? ` · ${s.location}` : ''}</p>
              {s.thawed_at && <p className="text-xs text-ink-muted">Defrosted {fmtDateTime(s.thawed_at, timezone)}</p>}
            </li>
          ))}
        </ol>
      </section>
      <p className="text-center text-xs text-ink-muted"><Link to="/">Back to the app</Link></p>
    </main>
  )
}
