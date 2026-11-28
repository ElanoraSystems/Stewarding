import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'

import { QUESTIONS, next, type Answer } from '@/pages/settings/ccpQuestions'

/** The question each recorded answer was given to, found by replaying the answers from the start. */
function questionOf(trail: Answer[], index: number): number {
  let q = 0
  for (let i = 0; i < index; i++) q = next(q, trail[i]) as number
  return q
}

export function CcpTree({ step, onUse, onClose }: { step: string; onUse: (control: 'CCP' | 'OPRP' | '', note: string) => void; onClose: () => void }) {
  const [trail, setTrail] = useState<Answer[]>([])
  const [at, setAt] = useState<number | 'ccp' | 'not'>(0)
  const answer = (a: Answer) => {
    if (typeof at !== 'number') return
    setTrail([...trail, a])
    setAt(next(at, a))
  }
  const note = typeof at === 'number' ? '' : `Decision tree: ${trail.map((a, i) => `Q${i + 1} ${a}`).join(', ')}: ${at === 'ccp' ? 'CCP' : 'not a CCP'}.`
  return (
    <Modal open title={`Is ${step || 'this step'} a critical control point?`} onClose={onClose} footer={<Button variant="outline" onClick={onClose}>Close</Button>}>
      <div className="space-y-4 text-sm">
        <p className="text-ink-muted">Four questions about one significant hazard at this step. It is guidance: the HACCP team makes the decision.</p>
        {trail.length > 0 && (
          <ol className="list-inside list-decimal text-ink-muted">
            {trail.map((a, i) => <li key={i}>{QUESTIONS[questionOf(trail, i)].text} <span className="font-medium text-ink">{a === 'yes' ? 'Yes' : 'No'}</span></li>)}
          </ol>
        )}
        {typeof at === 'number' ? (
          <div className="space-y-3 rounded-lg border border-border p-3">
            <p className="font-medium">{QUESTIONS[at].text}</p>
            <p className="text-ink-muted">{QUESTIONS[at].help}</p>
            <div className="flex gap-2"><Button onClick={() => answer('yes')}>Yes</Button><Button variant="outline" onClick={() => answer('no')}>No</Button></div>
          </div>
        ) : (
          <div className="space-y-3 rounded-lg border border-border p-3">
            {at === 'ccp' ? <p className="font-medium text-danger">This is a critical control point (CCP).</p> : <p className="font-medium">This is not a CCP at this step.</p>}
            <p className="text-ink-muted">{at === 'ccp'
              ? 'The step needs a critical limit, monitoring and a corrective action.'
              : 'If the hazard is still controlled by something you monitor and record, mark the step as an operational prerequisite programme (OPRP). Otherwise leave it as a prerequisite programme. If no control exists, change the step or the process.'}</p>
            <div className="flex flex-wrap gap-2">
              {at === 'ccp'
                ? <Button onClick={() => onUse('CCP', note)}>Mark the step as CCP</Button>
                : <><Button onClick={() => onUse('OPRP', note)}>Mark the step as OPRP</Button><Button variant="outline" onClick={() => onUse('', note)}>Leave it as a prerequisite programme</Button></>}
              <Button variant="outline" onClick={() => { setTrail([]); setAt(0) }}>Start again</Button>
            </div>
          </div>
        )}
      </div>
    </Modal>
  )
}
