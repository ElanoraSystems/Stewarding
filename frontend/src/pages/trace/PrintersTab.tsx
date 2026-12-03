import { Pencil, Plus, Power, Printer as PrinterIcon, Trash2 } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { CardGrid, RecordCard, SectionHeader } from '@/components/ui/record-card'
import { Select } from '@/components/ui/select'
import { EmptyState, Skeleton } from '@/components/ui/table'
import { api } from '@/lib/api'
import { fetchText, openPdf } from '@/lib/download'
import { getFlip, getShape, setFlip, setShape, type LabelShape } from '@/lib/labelFlip'
import { printOnLocalZebra, scanLocalZebra, type ZebraScan } from '@/lib/zebraLocal'
import { useRun, useToast } from '@/lib/toast'
import { useApi } from '@/lib/useApi'

interface Printer {
  id: number
  name: string
  host: string
  port: number
  dpi: number
  active: boolean
}

interface Draft {
  id: number | null
  name: string
  host: string
  port: string
  dpi: string
}

const BLANK: Draft = { id: null, name: '', host: '', port: '9100', dpi: '203' }

/** A Zebra plugged into this computer by USB is not added here: it is reached through Zebra Browser Print, and can be checked and test-printed from this panel. */
function UsbZebra() {
  const run = useRun()
  const [scan, setScan] = useState<ZebraScan | null | undefined>(undefined)  // undefined: looking
  const [uid, setUid] = useState('')
  const [sent, setSent] = useState<string | null>(null)  // name of the printer a test label went to, until the person says how it went
  const [outcome, setOutcome] = useState<'ok' | 'bad' | null>(null)

  const look = () => {
    setScan(undefined)
    // a long wait: the browser may ask whether this site can reach devices on the local network, and that answer takes a moment
    scanLocalZebra(8000).then((found) => {
      setScan(found)
      setUid(found.chosen?.uid ?? '')
    })
  }
  useEffect(look, [])

  const toast = useToast()
  const [flip, setFlipState] = useState(getFlip)
  const [shape, setShapeState] = useState<LabelShape>(getShape)
  // no helper needed: the browser's own print dialog lists every printer installed on this computer, a USB Zebra included
  const preview = async () => {
    if (!(await openPdf(`/api/label-printers/test-html?layout=${shape}${flip ? '&flip=true' : ''}`))) toast('error', 'Could not make the test label')
  }

  const printer = scan?.printers.find((p) => p.uid === uid) ?? scan?.chosen ?? null

  async function test() {
    if (!scan?.helper || !printer) return
    const helper = { base: scan.helper, printer }
    setOutcome(null)
    if (await run(async () => printOnLocalZebra(helper, await fetchText(`/api/label-printers/test-zpl${flip ? '?flip=true' : ''}`)), `Test label sent to ${printer.name}`)) setSent(printer.name)
  }

  return (
    <section aria-label="Zebra connected by USB" className="space-y-3 rounded-xl border border-border bg-surface p-4 text-sm">
      <h3 className="font-semibold">Zebra connected by USB</h3>
      <p className="text-ink-muted">A USB printer is not added to the list below, which is only for printers on the network. It is reached through the free Zebra Browser Print app, running on the computer the printer is plugged into. Then &quot;Print on this computer&apos;s Zebra&quot; appears wherever labels are printed.</p>
      <div className="space-y-1 rounded-lg bg-surface-muted p-3">
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" size="sm" onClick={preview}><PrinterIcon className="h-4 w-4" aria-hidden /> Open test label to print</Button>
          <span className="text-ink-muted">Works without any extra app.</span>
        </div>
        <label className="flex items-center gap-2 text-xs">
          Label shape
          <Select aria-label="Label shape" className="h-9 w-auto" value={shape} onChange={(e) => { setShapeState(e.target.value as LabelShape); setShape(e.target.value as LabelShape) }}>
            <option value="portrait">Portrait 50 x 75 mm</option>
            <option value="landscape">Landscape 75 x 50 mm</option>
          </Select>
        </label>
        <label className="flex items-center gap-2 text-xs">
          <input type="checkbox" checked={flip} onChange={(e) => { setFlipState(e.target.checked); setFlip(e.target.checked) }} /> The label comes out upside down: turn it 180 degrees (remembered on this computer, for every label printed here)
        </label>
        <p className="text-xs text-ink-muted">The label opens and the print dialog starts at the label size (portrait 50 x 75 mm unless you change the shape) with no margins. Choose your Zebra from the printer list and print. If the dialog is not open, press Ctrl+P (Cmd+P on a Mac). The same &quot;Print from browser&quot; button is beside every lot label.</p>
      </div>
      {scan === undefined && <p role="status" className="text-ink-muted">Looking for a Zebra on this computer. If your browser asks to allow access to devices on your network, choose Allow…</p>}
      {scan && scan.helper === null && (
        <div role="status" className="space-y-2">
          <p className="font-semibold text-warn">This page cannot reach Zebra Browser Print. If your browser says 127.0.0.1 refused to connect, Zebra Browser Print is not installed or not running on this computer. The printer itself may be fine: your other apps print through the Windows driver, not through Browser Print.</p>
          <ol className="list-decimal space-y-1 pl-5 text-ink-muted">
            <li>Install Zebra Browser Print from Zebra&apos;s website if you have not, and make sure it is running (its icon is in the taskbar tray). Its own settings page showing your printer does not mean the browser can reach it.</li>
            <li>If the browser asked to allow this site to access devices on your network, choose Allow. To change it later, click the icon at the left of the address bar, then Site settings, then set Local network access to Allow.</li>
            <li>Open <span className="font-mono">https://127.0.0.1:9101/ssl_support</span> in a new tab once and accept the certificate, then come back.</li>
            <li>Use Chrome or Edge. Safari blocks this kind of connection.</li>
          </ol>
          {scan.errors.length > 0 && <p className="text-xs text-ink-muted">Details: {scan.errors.join('; ')}</p>}
        </div>
      )}
      {scan && scan.helper !== null && scan.printers.length === 0 && (
        <p role="status" className="font-semibold text-warn">Zebra Browser Print answered, but it lists no printer. Open its settings, check the printer is on and plugged in, and add or select it there.</p>
      )}
      {scan && printer && (
        <div className="space-y-2">
          <p role="status" className="font-semibold text-ok">Connected to Zebra Browser Print. Printer found: {printer.name}</p>
          <div className="flex flex-wrap items-center gap-3">
            {scan.printers.length > 1 && (
              <Select aria-label="Zebra on this computer" className="h-9 w-auto" value={printer.uid} onChange={(e) => setUid(e.target.value)}>
                {scan.printers.map((p) => <option key={p.uid} value={p.uid}>{p.name}</option>)}
              </Select>
            )}
            <Button type="button" variant="outline" size="sm" onClick={test}><PrinterIcon className="h-4 w-4" aria-hidden /> Print a test label</Button>
          </div>
        </div>
      )}
      {sent && outcome === null && (
        <div role="status" className="flex flex-wrap items-center gap-3 rounded-lg bg-surface-muted p-3">
          <span>A test label was sent to {sent}. Did it print?</span>
          <Button type="button" size="sm" onClick={() => setOutcome('ok')}>Yes, it printed</Button>
          <Button type="button" size="sm" variant="outline" onClick={() => setOutcome('bad')}>No</Button>
        </div>
      )}
      {outcome === 'ok' && <p role="status" className="font-semibold text-ok">Confirmed: labels will print on {sent}.</p>}
      {outcome === 'bad' && (
        <p role="status" className="text-warn">The label reached Zebra Browser Print but did not print. Check the printer has 75 x 50 mm labels loaded and its light is steady green (not red), press Feed once so it finds the label gap, and that the printer is the one chosen above.</p>
      )}
      {scan !== undefined && <Button type="button" variant="ghost" size="sm" onClick={look}>Check again</Button>}
    </section>
  )
}

/** Network Zebra printers the server sends labels to; a manager adds each by its address and checks it with a test label. */
export function PrintersTab() {
  const run = useRun()
  const { data, reload } = useApi<Printer[]>('/label-printers')
  const [form, setForm] = useState<Draft | null>(null)
  const [removing, setRemoving] = useState<Printer | null>(null)

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!form) return
    const body = { name: form.name, host: form.host, port: Number(form.port), dpi: Number(form.dpi) }
    const ok = await run(() => form.id ? api(`/label-printers/${form.id}`, { method: 'PUT', body: { ...body, active: data?.find((p) => p.id === form.id)?.active ?? true } }) : api('/label-printers', { body }), form.id ? 'Printer updated' : 'Printer added')
    if (ok) {
      setForm(null)
      reload()
    }
  }

  const setActive = async (p: Printer) => {
    if (await run(() => api(`/label-printers/${p.id}`, { method: 'PUT', body: { name: p.name, host: p.host, port: p.port, dpi: p.dpi, active: !p.active } }), p.active ? 'Printer switched off' : 'Printer switched on')) reload()
  }
  const remove = async () => {
    if (!removing) return
    const done = await run(() => api(`/label-printers/${removing.id}`, { method: 'DELETE' }), 'Printer deleted')
    setRemoving(null)
    if (done) reload()
  }
  const test = (p: Printer) => run(() => api(`/label-printers/${p.id}/test`, { method: 'POST', body: {} }), `Test label sent to ${p.name}`)

  if (!data) return <Skeleton className="h-48 w-full" />
  return (
    <div className="space-y-6">
      <UsbZebra />
      <SectionHeader title="Label printers (on the network)" count={data.length} action={<Button onClick={() => setForm({ ...BLANK })}><Plus className="h-4 w-4" /> Add printer</Button>} />

      {data.length === 0 ? <EmptyState title="No network printers yet" /> : (
        <CardGrid>
          {data.map((p) => (
            <RecordCard
              key={p.id}
              title={p.name}
              subtitle={`${p.host}:${p.port}`}
              inactive={!p.active}
              badges={<Badge tone={p.active ? 'ok' : 'neutral'}>{p.active ? 'On' : 'Off'}</Badge>}
              facts={[{ label: 'Resolution', value: `${p.dpi} dpi` }]}
              actions={[
                { label: 'Test label', icon: PrinterIcon, onClick: () => test(p), disabled: !p.active, title: p.active ? undefined : 'Switch the printer on first' },
                { label: 'Edit', icon: Pencil, onClick: () => setForm({ id: p.id, name: p.name, host: p.host, port: String(p.port), dpi: String(p.dpi) }) },
                { label: p.active ? 'Switch off' : 'Switch on', icon: Power, onClick: () => setActive(p) },
                { label: 'Delete', icon: Trash2, tone: 'danger', onClick: () => setRemoving(p) },
              ]}
            />
          ))}
        </CardGrid>
      )}

      <Modal
        open={form !== null}
        size="md"
        title={form?.id ? 'Edit printer' : 'Add printer'}
        description="A Zebra printer on your network, found by its address."
        onClose={() => setForm(null)}
        footer={<>
          <Button type="button" variant="outline" onClick={() => setForm(null)}>Cancel</Button>
          <Button type="submit" form="printer-form">Save printer</Button>
        </>}
      >
        {form && (
          <form id="printer-form" onSubmit={save} className="space-y-5">
            <Field label="Name"><Input required minLength={2} maxLength={60} placeholder="Butchery Zebra" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
            <Field label="IP address or network name"><Input required maxLength={120} placeholder="192.168.1.50" value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} /></Field>
            <div className="grid gap-5 sm:grid-cols-2">
              <Field label="Port"><Input required type="number" min={1} max={65535} value={form.port} onChange={(e) => setForm({ ...form, port: e.target.value })} /></Field>
              <Field label="Resolution">
                <Select value={form.dpi} onChange={(e) => setForm({ ...form, dpi: e.target.value })}>
                  <option value="203">203 dpi</option>
                  <option value="300">300 dpi</option>
                  <option value="600">600 dpi</option>
                </Select>
              </Field>
            </div>
          </form>
        )}
      </Modal>

      <ConfirmDialog open={removing !== null} title="Delete printer" confirmLabel="Delete printer"
        message={`Delete ${removing?.name ?? 'this printer'}? Labels can no longer be sent to it. You can add it again later.`}
        onConfirm={remove} onCancel={() => setRemoving(null)} />
    </div>
  )
}
