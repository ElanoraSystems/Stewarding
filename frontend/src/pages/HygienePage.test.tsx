import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HygienePage } from '@/pages/HygienePage'
import { MyHygienePage } from '@/pages/MyHygienePage'

const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown), upload: vi.fn(async () => 'sig.png'), download: vi.fn(async () => true) }))
const week = { week_start: '2026-11-23', counts: { pending: 1, pass: 0, fail: 1 }, rows: [
  { employee_id: 4, employee: 'Sid Steward', job_title: 'Steward', status: 'pending', check_id: null },
  { employee_id: 5, employee: 'Bina Steward', job_title: 'Steward', status: 'fail', check_id: 9 }] }
const items = [{ id: 1, label: 'Clean uniform', critical: false, active: true }, { id: 2, label: 'Hands washed', critical: true, active: true }]
const checks = [{ id: 9, employee: 'Bina Steward', checked_on: '2026-11-25', result: 'fail', notes: '', checker: 'Sam Supervisor', answers: [{ label: 'Hands washed', critical: true, ok: false, note: 'Dirty nails' }] }]

vi.mock('@/lib/api', () => ({ api: mocks.api, uploadFile: mocks.upload }))
vi.mock('@/lib/download', () => ({ downloadFile: mocks.download }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['temp.review'] } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/components/SignaturePad', () => ({ SignaturePad: ({ onChange }: { onChange: (b: Blob | null) => void }) => <button onClick={() => onChange(new Blob(['x']))}>Draw signature</button> }))
vi.mock('@/lib/useApi', () => ({ qs: () => '', useApi: (path: string) => ({ data: path.startsWith('/hygiene/week') ? week : path.startsWith('/hygiene/items') ? items : checks, loading: false, reload: () => undefined }) }))

describe('HygienePage', () => {
  beforeEach(() => { mocks.api.mockClear(); mocks.download.mockClear() })

  it('shows who is still to do and who failed this week', () => {
    render(<HygienePage />)
    expect(screen.getByText(/1 failed, 1 still to do/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Check now' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Check again' })).toBeTruthy()
  })

  it('cannot be saved until every point is answered, a No has its reason and both have signed', async () => {
    render(<HygienePage />)
    await userEvent.click(screen.getByRole('button', { name: 'Check now' }))
    const save = screen.getByRole('button', { name: 'Sign and save' }) as HTMLButtonElement
    const yes = screen.getAllByRole('button', { name: 'Yes' })
    await userEvent.click(yes[0])
    await userEvent.click(screen.getAllByRole('button', { name: 'No' })[1])
    for (const sign of screen.getAllByText('Draw signature')) await userEvent.click(sign)
    expect(save.disabled).toBe(true)  // the No has no reason yet
    await userEvent.type(screen.getByLabelText('What was wrong: Hands washed'), 'Dirty nails')
    expect(save.disabled).toBe(false)
    await userEvent.click(save)
    const [path, options] = mocks.api.mock.calls[0] as [string, { body: { employee_id: number; employee_signature: string; checker_signature: string; answers: { item_id: number; ok: boolean; note: string }[] } }]
    expect(path).toBe('/hygiene/checks')
    expect(options.body.employee_id).toBe(4)
    expect(options.body.answers).toEqual([{ item_id: 1, ok: true, note: '' }, { item_id: 2, ok: false, note: 'Dirty nails' }])
    expect(options.body.employee_signature).toBe('sig.png')
  })

  it("gives the employee their own copy to download", async () => {
    render(<MyHygienePage />)
    expect(screen.getByText(/No: Hands washed \(critical\)/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /PDF/ }))
    expect(mocks.download).toHaveBeenCalledWith('/api/hygiene/checks/9/pdf', 'hygiene-check.pdf')
  })
})
