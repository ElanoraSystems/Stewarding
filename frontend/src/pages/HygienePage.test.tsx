import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HygienePage } from '@/pages/HygienePage'
import { MyHygienePage } from '@/pages/MyHygienePage'

const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown), upload: vi.fn(async () => 'sig.png'), download: vi.fn(async () => true), paths: [] as string[], digital: false, permissions: ['temp.review', 'settings.manage', 'hygiene.check'] }))
const none = { has_login: true, response: null, late: false, waiver_id: null, waiver_reason: null, waiver_note: null, waived_by: null, weeks_behind: 0, behind_weeks: [] }
const week = { week_start: '2026-11-23', week_end: '2026-11-29', today: '2026-11-26', mode: 'current', digital: false, remind_from: '2026-11-26', weeks_back: 12, weeks_ahead: 12, counts: { pending: 1, pass: 0, fail: 1, waived: 1, missed: 0, upcoming: 0, behind: 1 }, rows: [
  { ...none, employee_id: 4, employee: 'Sid Steward', job_title: 'Steward', status: 'pending', check_id: null, weeks_behind: 2, behind_weeks: ['2026-11-09', '2026-11-16'] },
  { ...none, employee_id: 7, employee: 'Nia Nologin', job_title: 'Steward', status: 'pending', check_id: null, has_login: false },
  { ...none, employee_id: 5, employee: 'Bina Steward', job_title: 'Steward', status: 'fail', check_id: 9 },
  { ...none, employee_id: 6, employee: 'Raj Cook', job_title: 'Cook', status: 'waived', waiver_id: 3, waiver_reason: 'On leave', waiver_note: 'Annual leave', waived_by: 'Sam Supervisor' }] }
const pastWeek = { ...week, week_start: '2026-11-09', week_end: '2026-11-15', mode: 'past', counts: { pending: 0, pass: 0, fail: 0, waived: 0, missed: 1, upcoming: 0, behind: 1 }, rows: [{ ...none, employee_id: 4, employee: 'Sid Steward', job_title: 'Steward', status: 'missed', check_id: null, weeks_behind: 2, behind_weeks: ['2026-11-09', '2026-11-16'] }] }
const items = [{ id: 1, label: 'Clean uniform', critical: false, active: true }, { id: 2, label: 'Hands washed', critical: true, active: true }]
const base = { week_start: '2026-11-23', late: false, checker_code: 'E002', checker_title: 'Supervisor', signoff: 'signature', response: 'signed', responded_at: null, response_note: '', resolved_by: null, resolved_at: null, resolution_note: '' }
const checks = [{ ...base, id: 9, employee: 'Bina Steward', checked_on: '2026-11-25', result: 'fail', notes: '', checker: 'Sam Supervisor', answers: [{ label: 'Hands washed', critical: true, ok: false, note: 'Dirty nails' }] }]

const mine = [{ ...base, id: 11, employee: 'Sid Steward', checked_on: '2026-11-26', result: 'pass', notes: '', checker: 'Sam Supervisor', signoff: 'digital', response: 'pending', answers: [] }]
const disputed = [{ ...base, id: 12, employee: 'Sid Steward', checked_on: '2026-11-26', result: 'pass', notes: '', checker: 'Sam Supervisor', signoff: 'digital', response: 'disputed', response_note: 'My nails were fine', answers: [] }]

vi.mock('@/lib/api', () => ({ api: mocks.api, uploadFile: mocks.upload }))
vi.mock('@/lib/download', () => ({ downloadFile: mocks.download }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: mocks.permissions } }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => (await action(), true) }))
vi.mock('@/components/SignaturePad', () => ({ SignaturePad: ({ onChange }: { onChange: (b: Blob | null) => void }) => <button onClick={() => onChange(new Blob(['x']))}>Draw signature</button> }))
vi.mock('@/lib/useApi', () => ({
  qs: (p: Record<string, unknown>) => { const e = Object.entries(p).filter(([, v]) => v != null && v !== ''); return e.length ? `?${e.map(([k, v]) => `${k}=${v}`).join('&')}` : '' },
  useApi: (path: string) => { mocks.paths.push(path); return { data: path.startsWith('/hygiene/week') ? { ...(path.includes('day=') ? pastWeek : week), digital: mocks.digital } : path.startsWith('/hygiene/items') ? items : path.startsWith('/hygiene/mine') ? mine : mocks.digital ? disputed : checks, loading: false, reload: () => undefined } },
}))

describe('HygienePage', () => {
  beforeEach(() => { mocks.api.mockClear(); mocks.download.mockClear(); mocks.paths.length = 0; mocks.digital = false; mocks.permissions = ['temp.review', 'settings.manage', 'hygiene.check'] })

  it('shows who is still to do and who failed this week', () => {
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
    expect(screen.getByText(/1 failed, 1 still to do, 1 skipped/)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Check now' })[0]).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Check again' })).toBeTruthy()
  })

  it('shows the deadline and finds a person by part of their name', async () => {
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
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
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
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
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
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

  it('lets a checker who cannot review do the checks but not skip weeks or undo a skip', async () => {
    mocks.permissions = ['hygiene.check']  // a chef de partie
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
    expect(screen.getAllByRole('button', { name: 'Check now' }).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: 'Skip weeks' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Undo skip' })).toBeNull()
    expect(screen.queryByRole('tab', { name: 'What is checked' })).toBeNull()
  })

  it('says how many weeks someone is behind and lets a skip be undone', async () => {
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
    expect(screen.getByText('Behind 2 weeks')).toBeTruthy()
    expect(screen.getByText(/1 person is behind on earlier weeks/)).toBeTruthy()
    expect(screen.getByText('Skipped: On leave')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Undo skip' }))
    expect(mocks.api).toHaveBeenCalledWith('/hygiene/waivers/3/undo', { body: {} })
  })

  it('skips the weeks someone missed with a reason', async () => {
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Skip weeks' })[0])
    expect(screen.getByRole('button', { name: 'Skip 3 weeks' })).toBeTruthy()  // the two missed weeks and this one
    await userEvent.selectOptions(screen.getByLabelText('Why'), 'sick')
    await userEvent.click(screen.getByRole('button', { name: 'Skip 3 weeks' }))
    expect(mocks.api).toHaveBeenCalledWith('/hygiene/waivers', { body: { employee_id: 4, week_start: '2026-11-09', weeks: 3, reason: 'sick', note: '' } })
  })

  it('cannot be saved until every point is answered, a No has its reason and both have signed', async () => {
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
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
    expect(screen.getByText(/recorded digitally by Sam Supervisor \(ID E002\)/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /PDF/ }))
    expect(mocks.download).toHaveBeenCalledWith('/api/hygiene/checks/11/pdf', 'hygiene-check.pdf')
  })

  it('lets the employee acknowledge a digital check', async () => {
    render(<MyHygienePage />)
    await userEvent.click(screen.getByRole('button', { name: 'Acknowledge' }))
    expect(mocks.api).toHaveBeenCalledWith('/hygiene/checks/11/respond', { body: { action: 'acknowledge' } })
  })

  it('lets the employee say they do not agree, with a reason', async () => {
    render(<MyHygienePage />)
    await userEvent.click(screen.getByRole('button', { name: 'I do not agree' }))
    const send = screen.getByRole('button', { name: 'Send to the managers' }) as HTMLButtonElement
    expect(send.disabled).toBe(true)
    await userEvent.type(screen.getByRole('textbox'), 'I had just washed my hands')
    await userEvent.click(send)
    expect(mocks.api).toHaveBeenCalledWith('/hygiene/checks/11/respond', { body: { action: 'dispute', note: 'I had just washed my hands' } })
  })

  it('records a digital check under the checker without a drawn signature, and asks someone with no login to sign', async () => {
    mocks.digital = true
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Check now' })[0])
    expect(screen.getByText(/recorded as the checker from your login/)).toBeTruthy()
    expect(screen.queryByText('Draw signature')).toBeNull()
    for (const yes of screen.getAllByRole('button', { name: 'Yes' })) await userEvent.click(yes)
    await userEvent.click(screen.getByRole('button', { name: 'Save and send to Sid' }))
    const [path, options] = mocks.api.mock.calls[0] as [string, { body: Record<string, unknown> }]
    expect(path).toBe('/hygiene/checks')
    expect(options.body.employee_id).toBe(4)
    expect('employee_signature' in options.body || 'checker_signature' in options.body).toBe(false)
  })

  it('asks for the employee signature only when they have no login to acknowledge on', async () => {
    mocks.digital = true
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
    await userEvent.click(screen.getAllByRole('button', { name: 'Check now' })[1])
    expect(screen.getAllByText('Draw signature')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Sign and save' })).toBeTruthy()
  })

  it('lets a manager resolve a dispute with what was decided', async () => {
    mocks.digital = true
    render(<MemoryRouter><HygienePage /></MemoryRouter>)
    await userEvent.click(screen.getByRole('tab', { name: 'Signed checks' }))
    expect(screen.getByText(/does not agree: My nails were fine/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Resolve the dispute' }))
    await userEvent.type(screen.getByRole('textbox'), 'Rechecked and cleared')
    await userEvent.click(screen.getByRole('button', { name: 'Resolve' }))
    expect(mocks.api).toHaveBeenCalledWith('/hygiene/checks/12/resolve', { body: { note: 'Rechecked and cleared' } })
  })
})
