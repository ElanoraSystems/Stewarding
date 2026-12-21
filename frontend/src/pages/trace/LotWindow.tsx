import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { useAuth } from '@/lib/auth'
import { LotDetail, type LotSection } from '@/pages/trace/LotDetail'

const SECTIONS: { key: LotSection; label: string; permission?: string[] }[] = [
  { key: 'overview', label: 'Overview' },
  { key: 'actions', label: 'Actions', permission: ['lot.split', 'lot.manage'] },
  { key: 'labels', label: 'Labels and trace' },
  { key: 'history', label: 'Journey and history' },
]

/** One lot in a window: its sections down the side (a row of tabs on a phone), so everything about it is in one place. */
export function LotWindow({ id, code, onOpen, onClose, onChanged }: { id: number; code?: string; onOpen: (id: number) => void; onClose: () => void; onChanged: () => void }) {
  const { me } = useAuth()
  const navigate = useNavigate()
  const [section, setSection] = useState<LotSection>('overview')
  const sections = SECTIONS.filter((s) => !s.permission || s.permission.some((p) => me?.permissions.includes(p)))
  return (
    <Modal open size="xl" title={code ? `Lot ${code}` : 'Lot'} onClose={onClose}
      footer={<Button type="button" variant="outline" onClick={() => navigate(`/traceability/lot/${id}`)}>Open on its own page</Button>}>
      <div className="flex flex-col gap-4 sm:flex-row">
        <nav aria-label="Lot sections" className="flex shrink-0 gap-1 overflow-x-auto sm:w-48 sm:flex-col">
          {sections.map((s) => (
            <button key={s.key} type="button" aria-current={section === s.key ? 'page' : undefined} onClick={() => setSection(s.key)}
              className={`min-h-10 whitespace-nowrap rounded-lg px-3 text-left text-sm font-medium ${section === s.key ? 'bg-brand-soft text-brand-deep' : 'text-ink-muted hover:bg-surface-muted'}`}>{s.label}</button>
          ))}
        </nav>
        <div className="min-w-0 flex-1">
          <LotDetail key={id} id={id} section={section} onOpen={(next) => { setSection('overview'); onOpen(next) }} onChanged={onChanged} />
        </div>
      </div>
    </Modal>
  )
}
