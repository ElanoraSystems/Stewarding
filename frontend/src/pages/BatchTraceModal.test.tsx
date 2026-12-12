import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { BatchTraceModal, LABELLED } from './BatchTraceModal'

vi.mock('@/lib/useApi', () => ({
  qs: (o: Record<string, unknown>) => '?' + Object.entries(o).map(([k, v]) => `${k}=${v}`).join('&'),
  useApi: () => ({ loading: false, data: { label: 'Tomato sauce · 2 Mar 2026 · #1', summary: { cooked: true, cooled: true, defrosted: 0, reheated: 1, failed: 1, by_name_only: 1 },
    steps: [
      { id: 1, kind: 'Cooking', point: 'Cooking', stage: 'Lunch core temperature', phase: null, at: '2026-03-02T08:30:00Z', value: 80, unit: '°C', passed: true, joined_by: 'link', recorded_by_name: 'Sam' },
      { id: 2, kind: 'Reheating', point: 'Reheating', stage: 'Core temperature after reheating', phase: 'finish', at: '2026-03-03T08:30:00Z', value: 60, unit: '°C', passed: false, joined_by: 'name', recorded_by_name: 'Ana' }] } }),
}))

describe('BatchTraceModal', () => {
  it('lists the steps in order with temperatures and flags name-only joins and failures', () => {
    render(<BatchTraceModal label="Tomato sauce · 2 Mar 2026 · #1" locationId={1} onClose={() => {}} />)
    expect(screen.getByText(/Cooking: Lunch core temperature/)).toBeInTheDocument()
    expect(screen.getByText(/Reheating: Core temperature after reheating/)).toBeInTheDocument()
    expect(screen.getByText(/1 step was joined to this batch by its name only/)).toBeInTheDocument()
    expect(screen.getByText('1 failed')).toBeInTheDocument()
    expect(screen.getByText(/joined by name/)).toBeInTheDocument()
  })
  it('only labelled names get a trace', () => {
    expect(LABELLED.test('Chicken curry · 3 Dec 2026 · #12')).toBe(true)
    expect(LABELLED.test('Chicken curry')).toBe(false)
  })
})
