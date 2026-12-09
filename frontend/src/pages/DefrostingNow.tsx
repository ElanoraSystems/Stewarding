import { Link } from 'react-router-dom'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useAuth } from '@/lib/auth'
import { fmtDateTime } from '@/lib/format'
import { useApi } from '@/lib/useApi'

interface Item { id: number; code: string; item: string | null; location: string | null; qty: number | null; unit: string | null; started_at: string; minutes: number }

export const elapsed = (minutes: number) => (minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`)

/** Lots that are defrosting right now and how long for. Display only: nothing here is overdue or alarmed, and a lot leaves the list when its defrosting is recorded as finished. */
export function DefrostingNow() {
  const { me } = useAuth()
  const { data } = useApi<{ total: number; items: Item[] }>(me?.permissions.includes('lot.view') ? '/lots/defrosting' : null)
  if (!data || data.total === 0) return null
  return (
    <Card>
      <CardHeader><CardTitle>Defrosting now ({data.total})</CardTitle></CardHeader>
      <CardContent>
        <ul className="divide-y divide-border text-sm">
          {data.items.map((x) => (
            <li key={x.id} className="flex items-start justify-between gap-2 py-2">
              <Link to="/traceability" className="min-w-0 hover:underline">
                <span className="block truncate font-medium">{x.item} <span className="font-normal text-ink-muted">{x.code}{x.qty != null ? `, ${x.qty} ${x.unit ?? ''}` : ''}</span></span>
                <span className="text-xs text-ink-muted">Started {fmtDateTime(x.started_at)}{x.location ? ` - ${x.location}` : ''}</span>
              </Link>
              <span className="shrink-0 font-medium tabular-nums">{elapsed(x.minutes)}</span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}
