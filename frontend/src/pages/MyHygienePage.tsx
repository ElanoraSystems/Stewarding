import { EmptyState, Skeleton } from '@/components/ui/table'
import { useApi } from '@/lib/useApi'
import { CheckCard, type Check } from '@/pages/HygienePage'

/** The signed hygiene checks of the person logged in: their own copy, with the PDF to download. */
export function MyHygienePage() {
  const { data, loading, reload } = useApi<Check[]>('/hygiene/mine')
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">My hygiene checks</h1>
      <p className="max-w-2xl text-sm text-ink-muted">Your weekly personal hygiene check is done with a supervisor. You either both sign on the screen, or the supervisor records it and you acknowledge it here, or say you do not agree. Your copy and a PDF are kept here.</p>
      {loading && !data ? <Skeleton className="h-24 w-full" /> : (data ?? []).length === 0 ? <EmptyState title="No checks signed yet." hint="Your supervisor checks you once a week. Your copy and a PDF appear here, and if it needs your answer you will see Acknowledge and I do not agree buttons." /> : <ul className="space-y-2">{data!.map((c) => <CheckCard key={c.id} c={c} mine onChanged={reload} />)}</ul>}
    </div>
  )
}
