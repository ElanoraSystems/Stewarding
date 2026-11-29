import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HygienePage } from '@/pages/HygienePage'
import { MyHygienePage } from '@/pages/MyHygienePage'

const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown), upload: vi.fn(async () => 'sig.png'), download: vi.fn(async () => true), paths: [] as string[] }))
const none = { late: false, waiver_id: null, waiver_reason: null, waiver_note: null, waived_by: null, weeks_behind: 0, behind_weeks: [] }
const week = { week_start: '2026-11-23', week_end: '2026-11-29', today: '2026-11-26', mode: 'current', remind_from: '2026-11-26', weeks_back: 12, weeks_ahead: 12, counts: { pending: 1, pass: 0, fail: 1, waived: 1, missed: 0, upcoming: 0, behind: 1 }, rows: [
  { ...none, employee_id: 4, employee: 'Sid Steward', job_title: 'Steward', status: 'pending', check_id: null, weeks_behind: 2, behind_weeks: ['2026-11-09', '2026-11-16'] },
  { ...none, employee_id: 5, employee: 'Bina Steward', job_title: 'Steward', status: 'fail', check_id: 9 },
  { ...none, employee_id: 6, employee: 'Raj Cook', job_title: 'Cook', status: 'waived', waiver_id: 3, waiver_reason: 'On leave', waiver_note: 'Annual leave', waived_by: 'Sam Supervisor' }] }
const pastWeek = { ...week, week_start: '2026-11-09', week_end: '2026-11-15', mode: 'past', counts: { pending: 0, pass: 0, fail: 0, waived: 0, missed: 1, upcoming: 0, behind: 1 }, rows: [{ ...none, employee_id: 4, employee: 'Sid Steward', job_title: 'Steward', status: 'missed', check_id: null, weeks_behind: 2, behind_weeks: ['2026-11-09', '2026-11-16'] }] }
const items = [{ id: 1, label: 'Clean uniform', critical: false, active: true }, { id: 2, label: 'Hands washed', critical: true, active: true }]
const checks = [{ id: 9, employee: 'Bina Steward', checked_on: '2026-11-25', result: 'fail', notes: '', checker: 'Sam Supervisor', answers: [{ label: 'Hands washed', critical: true, ok: false, note: 'Dirty nails' }] }]

vi.mock('@/lib/api', () => ({ api: mocks.api, uploadFile: mocks.upload }))
vi.mock('@/lib/download', () => ({ downloadFile: mocks.download }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: ['temp.review'] } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/components/SignaturePad', () => ({ SignaturePad: ({ onChange }: { onChange: (b: Blob | null) => void }) => <button onClick={() => onChange(new Blob(['x']))}>Draw signature</button> }))
vi.mock('@/lib/useApi', () => ({
  qs: (p: Record<string, unknown>) => { const e = Object.entries(p).filter(([, v]) => v != null && v !== ''); return e.length ? `?${e.map(([k, v]) => `${k}=${v}`).join('&')}` : '' },
  useApi: (path: string) => { mocks.paths.push(path); return { data: path.startsWith('/hygiene/week') ? (path.includes('day=') ? pastWeek : week) : path.startsWith('/hygiene/items') ? items : checks, loading: false, reload: () => undefined } },
}))

describe('HygienePage', () => {
  beforeEach(() => { mocks.api.mockClear(); mocks.download.mockClear(); mocks.paths.length = 0 })

  it('shows who is still to do and who failed this week', () => {
    render(<HygienePage />)
    expect(screen.getByText(/1 failed, 1 still to do, 1 skipped/)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Check now' })[0]).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Check again' })).toBeTruthy()
  })

  it('shows the deadline and finds a person by part of their name', async () => {
    render(<HygienePage />)
    expect(screen.getByText(/Due by the end of Sunday 29 Nov/)).toBeTruthy()
    expect(screen.getByText('3 days left')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Search by name'), 'raj')
    expect(screen.getByText('Raj Cook')).toBeTruthy()
    expect(screen.queryByText('Sid Steward')).toBeNull()
    await userEvent.clear(screen.getByLabelText('Search by name'))
    await userEvent.click(screen.getByRole('button', { name: /^Failed/ }))
    expect(screen.getByText('Bina Steward')).toBeTruthy()
    expect(screen.queryByText('Sid Steward')).toBeNull()
  })

  it('moves between weeks and shows a past week as missed with a late check offered', async () => {
    render(<HygienePage />)
    await userEvent.click(screen.getByRole('button', { name: 'Previous week' }))
    expect(mocks.paths.at(-1)).toBe('/hygiene/week?day=2026-11-16')
    await userEvent.click(screen.getByRole('button', { name: 'Previous week' }))
    expect(mocks.paths.at(-1)).toBe('/hygiene/week?day=2026-11-02')  // one week before the week now shown
    expect(screen.getByText('Past week')).toBeTruthy()
    expect(screen.getByText('Missed')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Check now' })).toBeNull()  // a past week is only ever checked late
    await userEvent.click(screen.getByRole('button', { name: 'This week' }))
    expect(mocks.paths.at(-1)).toBe('/hygiene/week')
  })

  it('opens the first missed week of someone who is behind and records the check late for that week', async () => {
    render(<HygienePage />)
    await userEvent.click(screen.getByText('Behind 2 weeks'))
    expect(mocks.paths.at(-1)).toBe('/hygiene/week?day=2026-11-09')
    expect((screen.getByLabelText('Search by name') as HTMLInputElement).value).toBe('Sid Steward')
    await userEvent.click(screen.getByRole('button', { name: 'Record late check' }))
    expect(screen.getByText(/which has ended. It is recorded today and marked late/)).toBeTruthy()
    await userEvent.click(screen.getAllByRole('button', { name: 'Yes' })[0])
    await userEvent.click(screen.getAllByRole('button', { name: 'Yes' })[1])
    for (const sign of screen.getAllByText('Draw signature')) await userEvent.click(sign)
    await userEvent.click(screen.getByRole('button', { name: 'Sign and save' }))
    const [path, options] = mocks.api.mock.calls[0] as [string, { body: { week_start: string; employee_id: number } }]
    expect(path).toBe('/hygiene/checks')
    expect(options.body.week_start).toBe('2026-11-09')
    expect(options.body.employee_id).toBe(4)
  })

  it('says how many weeks someone is behind and lets a skip be undone', async () => {
    render(<HygienePage />)
    expect(screen.getByText('Behind 2 weeks')).toBeTruthy()
    expect(screen.getByText(/1 person is behind on earlier weeks/)).toBeTruthy()
    expect(screen.getByText('Skipped: On leave')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Undo skip' }))
    expect(mocks.api).toHaveBeenCalledWith('/hygiene/waivers/3/undo', { body: {} })
  })

  it('skips the weeks someone missed with a reason', async () => {
    render(<HygienePage />)
    await userEvent.click(screen.getByRole('button', { name: 'Skip weeks' }))
    expect(screen.getByRole('button', { name: 'Skip 3 weeks' })).toBeTruthy()  // the two missed weeks and this one
    await userEvent.selectOptions(screen.getByLabelText('Why'), 'sick')
    await userEvent.click(screen.getByRole('button', { name: 'Skip 3 weeks' }))
    expect(mocks.api).toHaveBeenCalledWith('/hygiene/waivers', { body: { employee_id: 4, week_start: '2026-11-09', weeks: 3, reason: 'sick', note: '' } })
  })

  it('cannot be saved until every point is answered, a No has its reason and both have signed', async () => {
    render(<HygienePage />)
    await userEvent.click(screen.getAllByRole('button', { name: 'Check now' })[0])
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
