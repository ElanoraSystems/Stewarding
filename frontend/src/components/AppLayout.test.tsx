import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AppLayout } from '@/components/AppLayout'

const keys = ['dashboard', 'tasks', 'check-in', 'my-schedule', 'employees', 'checklists', 'monitoring', 'capa', 'pest', 'hygiene', 'inventory', 'stock-movements', 'breakage', 'reports']
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { permissions: [], modules: keys.map((key) => ({ key, label: key })), locations: [] } }) }))
vi.mock('@/lib/useApi', () => ({ qs: () => '', useApi: () => ({ data: { name: 'Plato', logo: null, timezone: 'UTC', currency: '' }, loading: false, reload: () => undefined }) }))
vi.mock('@/components/NotificationBell', () => ({ NotificationBell: () => null }))
vi.mock('@/components/UserMenu', () => ({ UserMenu: () => null }))
vi.mock('@/lib/theme', () => ({ useTheme: () => ['light', () => undefined] }))

const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><AppLayout /></MemoryRouter>)
const links = () => screen.queryAllByRole('link').map((a) => a.textContent)

describe('AppLayout menu', () => {
  beforeEach(() => localStorage.clear())

  it('with many modules keeps open only the group in use, and a group can be opened and is remembered', async () => {
    open('/capa')
    expect(links()).toContain('capa')  // Food safety is in use
    expect(links()).not.toContain('inventory')  // Stock is folded
    await userEvent.click(screen.getByRole('button', { name: /Stock/ }))
    expect(links()).toContain('inventory')
    expect(JSON.parse(localStorage.getItem('menu-groups') ?? '{}')).toEqual({ Stock: false })
  })

  it('a group the person folded stays folded even when it is in use', async () => {
    open('/capa')
    await userEvent.click(screen.getByRole('button', { name: /Food safety/ }))
    expect(links()).not.toContain('pest')
  })
})
