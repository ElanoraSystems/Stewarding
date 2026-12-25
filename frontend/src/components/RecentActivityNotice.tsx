import { useEffect, useState } from 'react'
import { api } from '@/lib/api'

interface Recent { kind: 'defrost' | 'cut'; code: string; when: string; by: string | null; detail: string | null; packs?: number | null; qty?: number | null; unit?: string | null }

/** What was done to a lot in the last quarter hour, to question a second save of the same thing. `ok` is true when nothing was done or the person says it really is another one. */
export function useRecentActivity(lotId: number | null | undefined, kind: 'defrost' | 'cut' | 'both') {
  const [found, setFound] = useState<Recent[]>([])
  const [confirmed, setConfirmed] = useState(false)
  useEffect(() => {
    setConfirmed(false)
    if (!lotId) { setFound([]); return }
    let live = true
    api<Recent[]>(`/lots/${lotId}/recent`).then((r) => { if (live) setFound(Array.isArray(r) ? r.filter((x) => kind === 'both' || x.kind === kind) : []) }).catch(() => { if (live) setFound([]) })
    return () => { live = false }
  }, [lotId, kind])
  const notice = found.length === 0 ? null : (
    <div role="alert" className="space-y-2 rounded-xl border border-warn/40 bg-warn/10 p-3 text-sm">
      <p className="font-semibold">{kind === 'cut' ? 'Portions were just cut from this lot.' : 'Looks like you just recorded this.'}</p>
      <ul className="list-disc pl-5">
        {found.map((x) => (
          <li key={x.code}>{x.kind === 'defrost' ? `${x.code} went into defrosting at ${x.when}` : `${x.code}${x.detail ? `, ${x.detail}` : ''}${x.packs ? `, ${x.packs} pack${x.packs === 1 ? '' : 's'}` : ''} was saved at ${x.when}`}{x.by ? ` by ${x.by}` : ''}.</li>
        ))}
      </ul>
      <label className="flex items-center gap-2 font-medium">
        <input type="checkbox" className="h-4 w-4" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
        {kind === 'cut' ? 'Yes, this is a second batch' : 'This is another one, not the same'}
      </label>
    </div>
  )
  return { notice, ok: found.length === 0 || confirmed }
}
