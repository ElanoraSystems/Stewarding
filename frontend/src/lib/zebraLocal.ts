/** Zebra Browser Print runs on the computer a USB or driver-installed Zebra is plugged into and listens on these local addresses. */
const BASES = ['http://127.0.0.1:9100', 'https://127.0.0.1:9101']

export interface LocalPrinter {
  uid: string
  name: string
  connection?: string
  deviceType?: string
  [key: string]: unknown
}

export interface LocalHelper {
  base: string
  printer: LocalPrinter
}

async function ask(base: string, path: string, init?: RequestInit, wait = 1500): Promise<Response> {
  const control = new AbortController()
  const timer = setTimeout(() => control.abort(), wait)
  try {
    return await fetch(`${base}${path}`, { ...init, signal: control.signal })
  } finally {
    clearTimeout(timer)
  }
}

export interface ZebraScan {
  helper: string | null  // the address that answered, or null when the browser could not reach Browser Print at all
  printers: LocalPrinter[]
  chosen: LocalPrinter | null  // the computer's default Zebra, else the first one listed
  errors: string[]  // one line per address that failed, for the person checking the setup
}

/** Looks for Zebra Browser Print and the printers it lists. A wait of several seconds lets the browser's own "allow access to devices on your network" question be answered. */
export async function scanLocalZebra(wait = 1500): Promise<ZebraScan> {
  const errors: string[] = []
  for (const base of BASES) {
    let reached = false
    let chosen: LocalPrinter | null = null
    let printers: LocalPrinter[] = []
    try {
      const response = await ask(base, '/default?type=printer', undefined, wait)
      reached = true
      const text = response.ok ? (await response.text()).trim() : ''
      if (text) {
        try {
          const found = JSON.parse(text) as LocalPrinter
          if (found?.uid) chosen = found
        } catch {
          /* no usable default: the list below is tried next */
        }
      }
    } catch (err) {
      errors.push(`${base}: ${err instanceof DOMException && err.name === 'AbortError' ? 'no answer in time' : 'blocked or not running'}`)
    }
    try {
      const response = await ask(base, '/available', undefined, wait)
      reached = true
      if (response.ok) printers = ((await response.json()) as { printer?: LocalPrinter[] }).printer ?? []
    } catch {
      if (!reached) continue
    }
    if (reached) {
      if (chosen && !printers.some((p) => p.uid === chosen!.uid)) printers = [chosen, ...printers]
      return { helper: base, printers, chosen: chosen ?? printers[0] ?? null, errors }
    }
  }
  return { helper: null, printers: [], chosen: null, errors }
}

/** The helper and this computer's default Zebra, or null when the helper is not running or has no printer. */
export async function findLocalZebra(): Promise<LocalHelper | null> {
  const scan = await scanLocalZebra()
  return scan.helper && scan.chosen ? { base: scan.helper, printer: scan.chosen } : null
}

/** Sends ZPL to the printer through the helper; the body is plain text so the browser needs no pre-flight check. */
export async function printOnLocalZebra(found: LocalHelper, zpl: string): Promise<void> {
  const response = await ask(found.base, '/write', { method: 'POST', body: JSON.stringify({ device: found.printer, data: zpl }) })
  if (!response.ok) throw new Error((await response.text()) || 'The printer did not accept the labels')
}
