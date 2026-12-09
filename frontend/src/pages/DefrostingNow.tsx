import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useAuth } from '@/lib/auth'
import { fmtDateTime } from '@/lib/format'
import { useApi } from '@/lib/useApi'
import { DefrostDoneModal, type DefrostLimits } from '@/pages/trace/DefrostModals'
import type { Lot } from '@/pages/trace/types'

interface Item { id: number; code: string; item: string | null; location: string | null; qty: number | null; unit: string | null; started_at: string; minutes: number; limits: DefrostLimits }
interface Entry { start_reading_id: number; item: string | null; equipment: string; started_at: string; minutes: number }

export const elapsed = (minutes: number) => (minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`)

/** What is defrosting right now and for how long. Display only: nothing here is overdue or alarmed. A lot leaves the list when its time out is recorded. */
export function DefrostingNow() {
  const { me } = useAuth()
  const { data, reload } = useApi<{ total: number; items: Item[]; entries: Entry[] }>(me?.permissions.includes('lot.view') ? '/lots/defrosting' : null)
  const [finishing, setFinishing] = useState<Item | null>(null)
  const canFinish = me?.permissions.includes('lot.split') ?? false
  if (!data || data.total === 0) return null
  return (
    <Card>
      <CardHeader><CardTitle>Defrosting now ({data.total})</CardTitle></CardHeader>
      <CardContent>
        <ul className="divide-y divide-border text-sm">
          {data.items.map((x) => (
            <li key={`lot-${x.id}`} className="flex items-center justify-between gap-2 py-2">
              <Link to="/traceability" className="min-w-0 hover:underline">
                <span className="block truncate font-medium">{x.item} <span className="font-normal text-ink-muted">{x.code}{x.qty != null ? `, ${x.qty} ${x.unit ?? ''}` : ''}</span></span>
                <span className="text-xs text-ink-muted">Time in {fmtDateTime(x.started_at)}{x.location ? ` - ${x.location}` : ''}</span>
              </Link>
              <span className="flex shrink-0 items-center gap-2">
                <span className="font-medium tabular-nums">{elapsed(x.minutes)}</span>
                {canFinish && <Button type="button" size="sm" variant="outline" onClick={() => setFinishing(x)}>Record time out</Button>}
              </span>
            </li>
          ))}
          {data.entries.map((e) => (
            <li key={`entry-${e.start_reading_id}`} className="flex items-center justify-between gap-2 py-2">
              <Link to="/monitoring" className="min-w-0 hover:underline">
                <span className="block truncate font-medium">{e.item ?? 'Entry'} <span className="font-normal text-ink-muted">{e.equipment}</span></span>
                <span className="text-xs text-ink-muted">Time in {fmtDateTime(e.started_at)}. Record the time out on the Monitoring page</span>
              </Link>
              <span className="shrink-0 font-medium tabular-nums">{elapsed(e.minutes)}</span>
            </li>
          ))}
        </ul>
      </CardContent>
      {finishing && <DefrostDoneModal lot={{ id: finishing.id, code: finishing.code, condition: 'thawed' } as unknown as Lot} limits={finishing.limits} onClose={() => setFinishing(null)} onDone={reload} />}
    </Card>
  )
}
