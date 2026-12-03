import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PrintersTab } from '@/pages/trace/PrintersTab'

const mocks = vi.hoisted(() => ({ scan: vi.fn(), print: vi.fn(async () => {}), fetchText: vi.fn(async () => '^XA^XZ'), openPdf: vi.fn(async () => true) }))
vi.mock('@/lib/zebraLocal', () => ({ scanLocalZebra: mocks.scan, printOnLocalZebra: mocks.print }))
vi.mock('@/lib/download', () => ({ fetchText: mocks.fetchText, openPdf: mocks.openPdf }))
vi.mock('@/lib/api', () => ({ api: vi.fn() }))
vi.mock('@/lib/toast', () => ({ useToast: () => vi.fn(), useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', () => ({ useApi: () => ({ data: [], reload: vi.fn() }) }))

const ZD = { uid: 'u', name: 'ZDesigner ZD220-203dpi ZPL' }

describe('PrintersTab USB Zebra', () => {
  beforeEach(() => vi.clearAllMocks())

  it('shows the printer found, prints a test label and asks whether it printed', async () => {
    mocks.scan.mockResolvedValue({ helper: 'http://127.0.0.1:9100', printers: [ZD], chosen: ZD, errors: [] })
    const user = userEvent.setup()
    render(<PrintersTab />)
    expect(await screen.findByText(/Printer found: ZDesigner ZD220-203dpi ZPL/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /Print a test label/ }))
    expect(mocks.print).toHaveBeenCalledWith({ base: 'http://127.0.0.1:9100', printer: ZD }, '^XA^XZ')
    await user.click(await screen.findByRole('button', { name: /Yes, it printed/ }))
    expect(screen.getByText(/Confirmed: labels will print on/)).toBeTruthy()
  })

  it('explains what to check when the browser cannot reach Zebra Browser Print', async () => {
    mocks.scan.mockResolvedValue({ helper: null, printers: [], chosen: null, errors: ['http://127.0.0.1:9100: blocked or not running'] })
    const user = userEvent.setup()
    render(<PrintersTab />)
    expect(await screen.findByText(/cannot reach Zebra Browser Print/)).toBeTruthy()
    expect(screen.getByText(/ssl_support/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Check again' }))
    expect(mocks.scan).toHaveBeenCalledTimes(2)
  })

  it('opens the test label like a print preview without needing Browser Print', async () => {
    mocks.scan.mockResolvedValue({ helper: null, printers: [], chosen: null, errors: [] })
    const user = userEvent.setup()
    render(<PrintersTab />)
    await user.click(screen.getByRole('button', { name: /Open test label to print/ }))
    expect(mocks.openPdf).toHaveBeenCalledWith('/api/label-printers/test-html?layout=portrait')
  })

  it('turns the test label upside down when asked and remembers the choice', async () => {
    mocks.scan.mockResolvedValue({ helper: null, printers: [], chosen: null, errors: [] })
    const user = userEvent.setup()
    render(<PrintersTab />)
    await user.click(screen.getByLabelText(/comes out upside down/))
    await user.click(screen.getByRole('button', { name: /Open test label to print/ }))
    expect(mocks.openPdf).toHaveBeenLastCalledWith('/api/label-printers/test-html?layout=portrait&flip=true')
    expect(localStorage.getItem('label_upside_down')).toBe('1')
    localStorage.clear()
  })

  it('says when Browser Print answers but lists no printer', async () => {
    mocks.scan.mockResolvedValue({ helper: 'http://127.0.0.1:9100', printers: [], chosen: null, errors: [] })
    render(<PrintersTab />)
    expect(await screen.findByText(/lists no printer/)).toBeTruthy()
  })
})
