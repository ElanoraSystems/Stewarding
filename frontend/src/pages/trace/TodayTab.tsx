import { PackagePlus, ScanLine } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/table'
import { useAuth } from '@/lib/auth'
import { useApi } from '@/lib/useApi'

interface Summary { expiring: number; on_hold: number; defrosting: number; received_today: number }

const CARDS: { key: keyof Summary; label: string; hint: string; to: string; tone: string }[] = [
  { key: 'expiring', label: 'Use-by within 48 hours', hint: 'Use or discard soon', to: '/traceability?tab=lots&filter=soon', tone: 'border-warn/50 bg-warn-soft' },
  { key: 'on_hold', label: 'On hold', hint: 'Waiting for a manager decision', to: '/traceability?tab=lots&filter=hold', tone: 'border-danger/40 bg-danger-soft' },
  { key: 'defrosting', label: 'Defrosting now', hint: 'No time out recorded yet', to: '/traceability?tab=defrosted', tone: 'border-border bg-surface' },
  { key: 'received_today', label: 'Received today', hint: 'Deliveries booked in today', to: '/traceability?tab=lots&kind=received', tone: 'border-border bg-surface' },
]

/** The start screen: what needs attention now, and the two things people do most. Counts only, each one opens the list already filtered. */
export function TodayTab() {
  const { me } = useAuth()
  const { data, loading } = useApi<Summary>('/lots/today')
  const can = (p: string) => me?.permissions.includes(p)
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-3">
        {can('lot.receive') && <Link to="/traceability?tab=receive"><Button type="button"><PackagePlus className="mr-2 h-4 w-4" aria-hidden />Receive food</Button></Link>}
        <Link to="/traceability?tab=lots&find=1"><Button type="button" variant="outline"><ScanLine className="mr-2 h-4 w-4" aria-hidden />Find or scan a lot</Button></Link>
      </div>
      {loading && !data && <Skeleton className="h-28 w-full" />}
      {data && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {CARDS.map((c) => (
            <Link key={c.key} to={c.to} className={`block min-h-24 rounded-xl border p-4 hover:shadow-sm ${data[c.key] > 0 && c.key !== 'received_today' && c.key !== 'defrosting' ? c.tone : 'border-border bg-surface'}`}>
              <div className="text-3xl font-semibold">{data[c.key]}</div>
              <div className="text-sm font-medium">{c.label}</div>
              <div className="text-xs text-ink-muted">{c.hint}</div>
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}
