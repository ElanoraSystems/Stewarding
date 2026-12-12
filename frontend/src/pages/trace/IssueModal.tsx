import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { fmtDateTime } from '@/lib/format'
import { useAuth } from '@/lib/auth'
import { useRun } from '@/lib/toast'
import { useApi } from '@/lib/useApi'
import { LabelActions } from '@/pages/trace/LabelActions'
import type { Lot } from '@/pages/trace/types'

/** Sends all or part of a lot to another location (an outlet). The amount becomes its own lot there, linked to this one, and gets its own label. */
export function IssueModal({ lot, left, unit, onClose, onDone }: { lot: Lot; left?: number | null; unit?: string | null; onClose: () => void; onDone: () => void }) {
  const run = useRun()
  const { me } = useAuth()
  const listed = useApi<{ id: number; name: string }[]>('/lots/outlets')  // every active outlet, not only the user's own locations
  const failed = !listed.loading && (listed.error !== null || (listed.data ?? []).length === 0)
  const outlets = failed ? (me?.locations ?? []).map((l) => ({ id: l.id, name: l.name })) : listed.data ?? []  // if the list cannot be loaded, the user's own locations still work
  const measured = left != null && left > 0 && !!unit
  const [locationId, setLocationId] = useState<number | null>(null)
  const packSize = lot.pack_count && lot.pack_count > 1 && lot.qty ? lot.qty / lot.pack_count : null  // a lot counted in packs: the weight of one
  const packsLeft = measured && packSize ? Math.floor(left! / packSize + 1e-6) : 0
  const [by, setBy] = useState<'packs' | 'weight'>(packSize && packsLeft > 0 ? 'packs' : 'weight')
  const [packsText, setPacksText] = useState(String(packsLeft))
  const [splitText, setSplitText] = useState('')  // by weight: cut what is issued into this many packs
  const packsMode = by === 'packs' && !!packSize && packsLeft > 0
  const nPacks = Number(packsText)
  const [amount, setAmount] = useState(measured ? String(left) : '')
  const [note, setNote] = useState('')
  const [made, setMade] = useState<(Lot & { parent_used_up?: boolean }) | null>(null)
  const qty = packsMode ? Math.round(nPacks * packSize! * 1000) / 1000 : Number(amount)
  const split = Number(splitText)
  const badSplit = !packsMode && splitText !== '' && (!Number.isInteger(split) || split < 1 || split > 1000)
  const badAmount = measured && (packsMode ? !Number.isInteger(nPacks) || nPacks < 1 || nPacks > packsLeft : !Number.isFinite(qty) || qty <= 0 || qty > left!)
  const partial = measured && !badAmount && qty < left! - 1e-9
  const packsOut = packsMode ? nPacks : split > 1 ? split : 0

  async function save(event: FormEvent) {
    event.preventDefault()
    let got: (Lot & { parent_used_up?: boolean }) | null = null
    const ok = await run(async () => {
      got = await api<Lot & { parent_used_up?: boolean }>(`/lots/${lot.id}/issue`, { body: { location_id: locationId, ...(packsMode ? (partial ? { packs: nPacks } : {}) : { ...(partial || split > 1 ? { qty: partial ? qty : left } : {}), ...(split > 1 ? { packs: split } : {}) }), ...(note.trim() ? { note: note.trim() } : {}) } })
    }, 'Issued: print the label for the outlet')
    if (ok && got) {
      setMade(got)
      onDone()
    }
  }

  if (made) {
    return (
      <Modal open onClose={onClose} size="md" title={`Issued as ${made.code}`} description={`${made.pack_count && made.pack_count > 1 ? `${made.pack_count} x ` : ''}${made.pack_description ?? ''}. Use by ${made.use_by ? fmtDateTime(made.use_by) : '-'}.${made.parent_used_up ? ` ${lot.code} is now used up.` : ''}`}
        footer={<Button type="button" onClick={onClose}>Done</Button>}>
        <p className="mb-3 text-sm text-ink-muted">Print the label and send it with the food.</p>
        <LabelActions ids={[made.id]} packs={made.pack_count && made.pack_count > 1 ? made.pack_count : 0} />
      </Modal>
    )
  }

  return (
    <Modal open onClose={onClose} size="md" title={`Issue ${lot.code} to an outlet`}
      description="The amount becomes its own lot at the outlet, with the same storage and use-by, and a label of its own."
      footer={<><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" form="issue-form" disabled={locationId === null || badAmount || badSplit}>Issue</Button></>}>
      <form id="issue-form" onSubmit={save} className="space-y-3">
        <Field label="Issue to">
          <Select required value={locationId ?? ''} onChange={(e) => setLocationId(e.target.value ? Number(e.target.value) : null)}>
            <option value="">Select an outlet</option>
            {outlets.filter((o) => o.id !== lot.location_id).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </Select>
        </Field>
        {measured && packSize && packsLeft > 0 && (
          <div className="flex gap-1 rounded-lg border border-border p-1" role="group" aria-label="Issue by">
            {([['packs', 'By number of packs'], ['weight', 'By weight']] as const).map(([key, text]) => (
              <button key={key} type="button" aria-pressed={by === key} onClick={() => setBy(key)} className={`min-h-9 flex-1 rounded-md px-3 text-sm font-medium ${by === key ? 'bg-brand text-brand-ink' : 'text-ink-muted hover:text-ink'}`}>{text}</button>
            ))}
          </div>
        )}
        {measured && packsMode && (
          <Field label={`How many packs? ${packsLeft} left, ${Math.round(packSize! * 1000) / 1000} ${unit} each`}>
            <Input type="number" min={1} step={1} max={packsLeft} required value={packsText} onChange={(e) => setPacksText(e.target.value)} />
          </Field>
        )}
        {measured && !packsMode && (
          <Field label={`How much (${unit}), ${left} ${unit} left`}>
            <Input type="number" min={0} step="any" max={left!} required value={amount} onChange={(e) => setAmount(e.target.value)} />
          </Field>
        )}
        {measured && !packsMode && (
          <Field label="Cut into packs (optional): how many packs?">
            <Input type="number" min={1} step={1} value={splitText} onChange={(e) => setSplitText(e.target.value)} placeholder="Leave empty for one container" />
          </Field>
        )}
        {badSplit && <p role="alert" className="text-sm text-danger">Enter a whole number of packs, or leave it empty.</p>}
        {!badAmount && !badSplit && packsOut > 1 && <p className="text-sm text-ink-muted">{packsOut} packs of {Math.round((qty / packsOut) * 1000) / 1000} {unit} are issued, with a label for each pack.</p>}
        <Field label="Note (optional)"><Input maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {failed && <p role="status" className="text-sm text-warn">The full list of outlets could not be loaded, so only your own locations are shown. Reload the page and try again, or tell your administrator if it keeps happening.</p>}
        {!measured && <p className="text-sm text-ink-muted">This lot has no recorded quantity, so the whole lot is issued.</p>}
        {partial && <p className="text-sm text-ink-muted">The rest stays here.</p>}
      </form>
    </Modal>
  )
}
