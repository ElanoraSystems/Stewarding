import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useRecentActivity } from '@/components/RecentActivityNotice'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: mocks.api }))

function Probe({ id }: { id: number }) {
  const recent = useRecentActivity(id, 'cut')
  return <>{recent.notice}<output aria-label="ok">{String(recent.ok)}</output></>
}

describe('questioning a second save a moment after the first', () => {
  beforeEach(() => mocks.api.mockReset())

  it('says nothing and allows saving when nothing was done lately', async () => {
    mocks.api.mockResolvedValue([])
    render(<Probe id={5} />)
    expect((await screen.findByLabelText('ok')).textContent).toBe('true')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('shows what was just cut and holds the save until the person says it is another batch', async () => {
    const user = userEvent.setup()
    mocks.api.mockResolvedValue([{ kind: 'cut', code: '2026102-1-1', when: '22 Dec 2026 11:50', by: 'AA', detail: '180 g breast', packs: 20 }, { kind: 'defrost', code: 'X', when: 'x', by: null, detail: null }])
    render(<Probe id={5} />)
    expect(await screen.findByText(/2026102-1-1, 180 g breast, 20 packs was saved at 22 Dec 2026 11:50 by AA/)).toBeTruthy()
    expect(screen.queryByText(/went into defrosting/)).toBeNull()                          // only cuts are shown for a cut
    expect(screen.getByLabelText('ok').textContent).toBe('false')
    await user.click(screen.getByRole('checkbox', { name: 'Yes, this is a second batch' }))
    expect(screen.getByLabelText('ok').textContent).toBe('true')
  })
})
