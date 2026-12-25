import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ReportPreview, type RecordDoc } from '@/pages/ReportPreview'

const doc = (cells: Record<string, unknown>): RecordDoc => ({
  title: 'Checklist chart', period: { label: 'March' }, locations: ['Main'],
  groups: [{ title: 'Main - Daily', layout: 'chart', legend: 'Key', meta: [], columns: [['task', 'Task'], ['d0', 'Mon 2'], ['d1', 'Tue 3'], ['d2', 'Wed 4']], rows: [{ task: 'Clean drains', ...cells }] as never, totals: [] }],
} as unknown as RecordDoc)

describe('the completion chart', () => {
  it('draws a task recorded late as a red tick, apart from the green approved and amber awaiting ones', () => {
    render(<ReportPreview doc={doc({ d0: { s: 'ok', by: 'AA' }, d1: { s: 'pending', by: 'AA' }, d2: { s: 'late', by: 'AA' } })} />)
    expect(screen.getByLabelText('Done and approved').getAttribute('class')).toMatch(/text-ok/)
    expect(screen.getByLabelText('Done, awaiting approval').getAttribute('class')).toMatch(/text-warn/)
    expect(screen.getByLabelText('Recorded late').getAttribute('class')).toMatch(/text-danger/)
  })
})
