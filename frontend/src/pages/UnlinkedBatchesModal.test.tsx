import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { UnlinkedBatchesModal } from './UnlinkedBatchesModal'

vi.mock('@/lib/useApi', () => ({
  qs: () => '?x=1',
  useApi: () => ({ loading: false, data: [
    { id: 1, kind: 'Reheating', point: 'Reheating', reference: 'Tomatto sauce', at: '2026-03-03T08:30:00Z', recorded_by_name: 'Ana', maybe: 'Tomato sauce · 2 Mar 2026 · #1' },
    { id: 2, kind: 'Defrosting', point: 'Defrost', reference: 'Bought-in soup', at: '2026-03-03T09:30:00Z', recorded_by_name: null, maybe: null }] }),
}))

describe('UnlinkedBatchesModal', () => {
  it('lists unlinked entries with the batch they may have meant', () => {
    render(<UnlinkedBatchesModal open locationId={1} onClose={() => {}} onTrace={() => {}} />)
    expect(screen.getByText('Tomatto sauce')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Tomato sauce · 2 Mar 2026 · #1' })).toBeTruthy()
    expect(screen.getByText(/No similar cooled batch/)).toBeTruthy()
  })
})
