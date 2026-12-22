import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ChecklistTaskCard, type Instance } from '@/pages/ChecklistTaskCard'

const mocks = vi.hoisted(() => ({ calls: [] as { path: string; body: unknown }[], geofence: false }))

vi.mock('@/lib/api', () => ({ api: vi.fn(async (path: string, init: { body: unknown }) => { mocks.calls.push({ path, body: init.body }); return {} }), uploadFile: vi.fn() }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { id: 1, geofence_checklists: mocks.geofence, permissions: ['checklist.complete'] } }) }))
vi.mock('@/lib/geo', () => ({ currentPosition: async () => ({ latitude: 29.376, longitude: 47.9775, accuracy: 12 }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => { await action(); return true } }))

const task = (extra: Partial<Instance>) => ({
  id: 7, task_id: 3, location_id: 1, local_date: '2026-11-01', status: 'in_progress', effective_status: 'overdue', due_at: '2026-11-01T09:00:00Z', assigned_employee_id: null,
  completed_by: null, comment: null, description: 'Clean drains', instructions: null, priority: 'normal', requires_photo: false, requires_reading: false,
  requires_verification: false, category: 'Safety', frequency: 'daily', waive_reason: null, ...extra,
}) as Instance

describe('ChecklistTaskCard late tasks', () => {
  beforeEach(() => { mocks.calls.length = 0; mocks.geofence = false })

  it('asks why an overdue task is late from a list, or a typed reason, and will not submit without one', async () => {
    const user = userEvent.setup()
    render(<ChecklistTaskCard item={task({})} staff={[]} onChanged={() => undefined} timezone="UTC" />)
    await user.click(screen.getByRole('button', { name: /Complete/ }))
    const submit = screen.getByRole('button', { name: 'Submit' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    await user.selectOptions(screen.getByLabelText('Reason it is late'), 'other')
    await user.type(screen.getByLabelText(/Type the reason/), 'abc')
    expect(submit.disabled).toBe(true)
    await user.type(screen.getByLabelText(/Type the reason/), 'de')
    expect(submit.disabled).toBe(false)
    await user.click(submit)
    expect(mocks.calls[0].path).toBe('/checklists/instances/7/complete')
    expect((mocks.calls[0].body as { late_reason: string }).late_reason).toBe('abcde')
  })

  it('sends a listed reason as its words', async () => {
    const user = userEvent.setup()
    mocks.calls.length = 0
    render(<ChecklistTaskCard item={task({})} staff={[]} onChanged={() => undefined} timezone="UTC" />)
    await user.click(screen.getByRole('button', { name: /Complete/ }))
    await user.selectOptions(screen.getByLabelText('Reason it is late'), 'Opening or closing time changed')
    expect(screen.queryByLabelText(/Type the reason/)).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Submit' }))
    expect((mocks.calls[0].body as { late_reason: string }).late_reason).toBe('Opening or closing time changed')
  })

  it('does not ask a task that is not overdue for a reason', async () => {
    const user = userEvent.setup()
    render(<ChecklistTaskCard item={task({ effective_status: 'in_progress' })} staff={[]} onChanged={() => undefined} timezone="UTC" />)
    await user.click(screen.getByRole('button', { name: /Complete/ }))
    expect(screen.queryByLabelText('Reason it is late')).toBeNull()
    expect((screen.getByRole('button', { name: 'Submit' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('shows a heads-up in the Complete dialog only when one is given', async () => {
    const user = userEvent.setup()
    const { unmount } = render(<ChecklistTaskCard item={task({ effective_status: 'in_progress' })} staff={[]} onChanged={() => undefined} timezone="UTC" headsUp="Yesterday's tasks are still open." />)
    await user.click(screen.getByRole('button', { name: /Complete/ }))
    expect(screen.getByRole('note').textContent).toContain("Yesterday's tasks are still open")
    unmount()
    render(<ChecklistTaskCard item={task({ effective_status: 'in_progress' })} staff={[]} onChanged={() => undefined} timezone="UTC" />)
    await user.click(screen.getByRole('button', { name: /Complete/ }))
    expect(screen.queryByRole('note')).toBeNull()
  })

  it('tags a task completed late with how late it was and why', () => {
    render(<ChecklistTaskCard item={task({ status: 'verified', effective_status: 'verified', late_minutes: 75, late_reason: 'Delivery kept the team busy' })} staff={[]} onChanged={() => undefined} timezone="UTC" />)
    expect(screen.getByText('Late by 1 h 15 min')).toBeTruthy()
    expect(screen.getByText(/Delivery kept the team busy/)).toBeTruthy()
    expect(screen.getByText('Approved, recorded late').className).toMatch(/danger/)    // red, not the green of an on-time approval
  })
  it('keeps the green badges for a task done on time', () => {
    render(<ChecklistTaskCard item={task({ status: 'verified', effective_status: 'verified' })} staff={[]} onChanged={() => undefined} timezone="UTC" />)
    expect(screen.getByText('Verified').className).toMatch(/ok/)
    expect(screen.queryByText('Approved, recorded late')).toBeNull()
  })
  it('sends where the task was completed when the organization has a work area, and not when it has none', async () => {
    const user = userEvent.setup()
    for (const geofence of [true, false]) {
      mocks.calls.length = 0
      mocks.geofence = geofence
      const { unmount } = render(<ChecklistTaskCard item={task({ effective_status: 'in_progress' })} staff={[]} onChanged={() => undefined} timezone="UTC" />)
      await user.click(screen.getByRole('button', { name: /Complete/ }))
      await user.click(screen.getByRole('button', { name: 'Submit' }))
      expect((mocks.calls[0].body as { latitude?: number }).latitude).toBe(geofence ? 29.376 : undefined)
      unmount()
    }
  })
})
