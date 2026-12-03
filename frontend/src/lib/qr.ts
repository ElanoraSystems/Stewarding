import jsQR from 'jsqr'

export interface Frame {
  data: Uint8ClampedArray
  width: number
  height: number
}

/** The text of the QR code in a camera frame, or null when there is none; light-on-dark codes are tried too. */
export function decodeQr(frame: Frame): string | null {
  return jsQR(frame.data, frame.width, frame.height, { inversionAttempts: 'attemptBoth' })?.data ?? null
}

/** The lot code in what a label's QR holds: the code itself, or the address of a lot's page (/l/CODE or ?lot=CODE). */
export function codeFromScan(text: string): string {
  const value = text.trim()
  if (!/^https?:\/\//i.test(value)) return value
  try {
    const url = new URL(value)
    const fromPath = url.pathname.match(/\/l\/([^/]+)\/?$/)
    return fromPath ? decodeURIComponent(fromPath[1]) : (url.searchParams.get('lot') ?? value)
  } catch {
    return value
  }
}
