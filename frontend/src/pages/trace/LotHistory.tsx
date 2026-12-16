import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { LotStory, LogToggle } from '@/pages/trace/LotStory'
import { LotTree } from '@/pages/trace/LotTree'
import type { Lot, TimelineItem, Trace } from '@/pages/trace/types'

/** The lot's history, as the stage list or as the journey tree. Both come from the same lots and events and share the log-entries switch. */
export function LotHistory({ lot, family, items, onOpen }: { lot: Lot; family?: Trace['family']; items: TimelineItem[]; onOpen: (id: number) => void }) {
  const [view, setView] = useState<'stages' | 'tree'>('stages')
  const [showLog, setShowLog] = useState(false)
  const logCount = items.filter((i) => i.folded).length
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">History</h3>
        <Button type="button" variant="outline" aria-pressed={view === 'tree'} onClick={() => setView((v) => (v === 'tree' ? 'stages' : 'tree'))}>{view === 'tree' ? 'Show the stages' : 'Show the journey tree'}</Button>
      </div>
      {view === 'tree'
        ? <><LotTree lot={lot} family={family} items={items} onOpen={onOpen} showLog={showLog} />{logCount > 0 && <LogToggle count={logCount} showLog={showLog} onToggle={() => setShowLog((s) => !s)} />}</>
        : <LotStory lot={lot} family={family} items={items} onOpen={onOpen} showLog={showLog} onToggleLog={() => setShowLog((s) => !s)} />}
    </div>
  )
}
