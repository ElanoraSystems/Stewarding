import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PrintersTab } from '@/pages/trace/PrintersTab'

const mocks = vi.hoisted(() => ({ find: vi.fn(), print: vi.fn(async () => {}), fetchText: vi.fn(async () => '^XA^XZ') }))
vi.mock('@/lib/zebraLocal', () => ({ findLocalZebra: mocks.find, printOnLocalZebra: mocks.print }))
vi.mock('@/lib/download', () => ({ fetchText: mocks.fetchText }))
vi.mock('@/lib/api', () => ({ api: vi.fn() }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/lib/useApi', () => ({ useApi: () => ({ data: [], reload: vi.fn() }) }))

describe('PrintersTab USB Zebra', () => {
  beforeEach(() => vi.clearAllMocks())

  it('explains USB printers and offers a test label when one is found on this computer', async () => {
    mocks.find.mockResolvedValue({ base: 'http://127.0.0.1:9100', printer: { uid: 'u', name: 'ZD421' } })
    const user = userEvent.setup()
    render(<PrintersTab />)
    expect(screen.getByText(/Zebra Browser Print/)).toBeTruthy()
    expect(await screen.findByText(/Found on this computer: ZD421/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /Test label/ }))
    expect(mocks.print).toHaveBeenCalledWith(expect.objectContaining({ printer: expect.objectContaining({ name: 'ZD421' }) }), '^XA^XZ')
  })

  it('says so when no Zebra is found', async () => {
    mocks.find.mockResolvedValue(null)
    render(<PrintersTab />)
    expect(await screen.findByText(/No Zebra found on this computer/)).toBeTruthy()
  })
})
