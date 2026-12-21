import { FileText, Printer } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { api } from '@/lib/api'
import { fetchText, openPdf } from '@/lib/download'
import { useRun, useToast } from '@/lib/toast'
import { useApi } from '@/lib/useApi'
import { getFlip, getShape, setFlip, setShape, type LabelShape } from '@/lib/labelFlip'
import { findLocalZebra, printOnLocalZebra, type LocalHelper } from '@/lib/zebraLocal'

interface NetworkPrinter {
  id: number
  name: string
  dpi: number
}

const CHOICE = 'lot_label_printer'

// a Zebra helper that was found is remembered for the page load, not looked for each time a label panel opens
let helperSearch: Promise<LocalHelper | null> | undefined

/** Prints the 75 x 50 mm labels for some lots: straight to a network Zebra, to a Zebra on this computer, or as a PDF. */
export interface CustomLabel { item: string; detail?: string; storage?: string; made_at?: string; use_by?: string; chilled?: boolean }

/** `custom` prints a hand-typed label that belongs to no lot instead of the labels of `ids`. */
export function LabelActions({ ids, copies: start = 1, packs = 0, custom }: { ids: number[]; copies?: number; packs?: number; custom?: CustomLabel }) {
  const toast = useToast()
  const run = useRun()
  const printers = useApi<NetworkPrinter[]>('/label-printers').data ?? []
  const [local, setLocal] = useState<LocalHelper | null>(null)
  const [copies, setCopies] = useState(String(start))
  const [dpi, setDpi] = useState('203')
  const [flip, setFlipState] = useState(getFlip)
  const [shape, setShapeState] = useState<LabelShape>(getShape)
  const [style, setStyle] = useState<'container' | 'pack'>('container')
  const [chosen, setChosen] = useState<string>(() => {
    try {
      return localStorage.getItem(CHOICE) ?? ''
    } catch {
      return ''
    }
  })
  const count = Math.min(50, Math.max(1, Number(copies) || 1))
  const typed = custom ? new URLSearchParams(Object.entries(custom).filter(([, v]) => v).map(([k, v]) => [k, String(v)]) as [string, string][]).toString() : ''
  const path = custom ? '/api/lots/custom-labels' : '/api/lots/labels'
  const query = custom ? `${typed}&copies=${count}${flip ? '&flip=true' : ''}` : `ids=${ids.join(',')}&copies=${count}&style=${style}${flip ? '&flip=true' : ''}`
  const printer = printers.find((p) => String(p.id) === chosen) ?? printers[0]

  useEffect(() => {
    let live = true
    helperSearch ??= findLocalZebra().then((found) => {
      if (!found) helperSearch = undefined  // a miss is not remembered: starting Browser Print or answering the browser's question fixes it
      return found
    })
    helperSearch.then((found) => live && setLocal(found))
    return () => {
      live = false
    }
  }, [])

  function choose(id: string) {
    setChosen(id)
    try {
      localStorage.setItem(CHOICE, id)
    } catch {
      /* the choice is only a convenience */
    }
  }

  const toNetwork = () => run(() => api('/label-printers/print', { body: custom ? { printer_id: printer.id, custom: { ...custom, copies: count }, flip } : { printer_id: printer.id, lot_ids: ids, copies: count, style, flip } }), `Sent to ${printer?.name}`)

  async function onThisComputer() {
    if (!local) return
    try {
      await printOnLocalZebra(local, await fetchText(`${path}?${query}&fmt=zpl&dpi=${dpi}`))
      toast('ok', `Sent to ${local.printer.name}`)
    } catch (err) {
      toast('error', err instanceof Error ? err.message : 'Could not print')
    }
  }

  // a page that asks the browser for 75 x 50 mm paper with no margins, then opens the print dialog: works with any printer installed on this computer
  async function browserPrint() {
    if (!(await openPdf(`${path}?${query}&fmt=html&layout=${shape}`))) toast('error', 'Could not make the labels')
  }

  async function pdf() {
    if (!(await openPdf(`${path}?${query}`))) toast('error', 'Could not make the labels')
  }

  const first = printer ? 'network' : local ? 'local' : 'pdf'
  return (
    <div className="space-y-2">
      {packs > 0 && (
        <div className="space-y-1">
          <div role="group" aria-label="Label type" className="inline-flex flex-wrap rounded-lg border border-border bg-surface p-0.5">
            {([['container', 'One label for the container'], ['pack', `A label for each pack (${packs})`]] as const).map(([key, text]) => (
              <button key={key} type="button" aria-pressed={style === key} onClick={() => setStyle(key)}
                className={`min-h-9 rounded-md px-3 text-sm font-medium ${style === key ? 'bg-brand text-brand-ink' : 'text-ink-muted hover:text-ink'}`}>{text}</button>
            ))}
          </div>
          {style === 'pack' && <p className="text-xs text-ink-muted">{packs * count} label{packs * count === 1 ? '' : 's'} will print, numbered Pack 1 of {packs}, Pack 2 of {packs} and so on, each with the weight of one pack, the origin and the lot code. Copies repeat each numbered label.</p>}
        </div>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <label className="w-full text-xs text-ink-muted sm:w-auto">
          Copies of each
          <Input aria-label="Copies of each label" type="number" min={1} max={50} className="mt-1 h-9 w-20" value={copies} onChange={(e) => setCopies(e.target.value)} />
        </label>
        {printers.length > 1 && (
          <Select aria-label="Label printer" className="h-9 w-auto" value={String(printer?.id ?? '')} onChange={(e) => choose(e.target.value)}>
            {printers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
        )}
        {printer && <Button type="button" className="w-full sm:w-auto" onClick={toNetwork}><Printer className="h-4 w-4" aria-hidden /> Print to {printer.name}</Button>}
        {local && <Button type="button" className="w-full sm:w-auto" variant={first === 'local' ? 'default' : 'outline'} onClick={onThisComputer}><Printer className="h-4 w-4" aria-hidden /> Print on this computer&apos;s Zebra</Button>}
        <Button type="button" className="w-full sm:w-auto" variant={first === 'pdf' ? 'default' : 'outline'} onClick={browserPrint}><Printer className="h-4 w-4" aria-hidden /> Print from browser (any printer)</Button>
        <Button type="button" className="w-full sm:w-auto" variant="outline" onClick={pdf}><FileText className="h-4 w-4" aria-hidden /> Labels as PDF</Button>
        <Select aria-label="Label shape" className="h-9 w-auto" value={shape} onChange={(e) => { setShapeState(e.target.value as LabelShape); setShape(e.target.value as LabelShape) }}>
          <option value="portrait">Browser label: portrait 50 x 75 mm</option>
          <option value="landscape">Browser label: landscape 75 x 50 mm</option>
        </Select>
        <label className="flex h-9 items-center gap-2 text-xs text-ink-muted">
          <input type="checkbox" checked={flip} onChange={(e) => { setFlipState(e.target.checked); setFlip(e.target.checked) }} /> Labels come out upside down: turn them
        </label>
        {!printer && local && (
          <Select aria-label="Printer resolution" className="h-9 w-auto" value={dpi} onChange={(e) => setDpi(e.target.value)}>
            <option value="203">203 dpi</option>
            <option value="300">300 dpi</option>
          </Select>
        )}
      </div>
    </div>
  )
}
