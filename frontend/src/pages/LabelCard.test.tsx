import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { LabelCard } from './LabelCard'

vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { locations: [{ id: 1, timezone: 'Asia/Dubai' }], modules: [] } }) }))
const step = { code: 'B2610-1', kind: 'received', item: 'Salmon fillet', condition_label: 'Chilled', location: 'Main kitchen', at: '2026-03-02T08:00:00Z', produced_on: null, expiry_on: '2026-03-05', use_by: '2026-03-04T08:00:00Z', supplier: 'Sea Co', pack_description: null, thawed_at: null, refrozen: false }
const extra = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('@/lib/useApi', () => ({ useApi: () => ({ data: { ...step, ...extra.value, group_label: 'Seafood', origin: null, status: 'active', past_use_by: false, pack_count: null, blocked: null, journey: [step, { ...step, code: 'B2610-1-P1', kind: 'portion' }] }, loading: false, error: null }) }))

describe('LabelCard', () => {
  it('shows the item, dates and journey without any lot-system controls', () => {
    render(<MemoryRouter initialEntries={['/l/B2610-1']}><Routes><Route path="l/:code" element={<LabelCard />} /></Routes></MemoryRouter>)
    expect(screen.getByRole('heading', { name: 'Salmon fillet' })).toBeInTheDocument()
    expect(screen.getByText('OK to use')).toBeInTheDocument()
    expect(screen.getByText(/Received: Salmon fillet/)).toBeInTheDocument()
    expect(screen.getByText(/Portioned: Salmon fillet/)).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('says how many times the lot was defrosted and that it was frozen again', () => {
    extra.value = { refrozen: true, defrost_count: 2 }
    render(<MemoryRouter initialEntries={['/l/B2610-1']}><Routes><Route path="l/:code" element={<LabelCard />} /></Routes></MemoryRouter>)
    expect(screen.getByText('Defrosted 2 times')).toBeInTheDocument()
    expect(screen.getByText('Possibly refrozen')).toBeInTheDocument()
    extra.value = {}
  })
})
