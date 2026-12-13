import { describe, expect, it } from 'vitest'
import { plural } from '@/lib/format'

describe('plural', () => {
  it('puts the word in the right number', () => {
    expect(plural(0, 'task')).toBe('0 tasks')
    expect(plural(1, 'task')).toBe('1 task')
    expect(plural(14, 'overdue task')).toBe('14 overdue tasks')
    expect(plural(1, 'delivery', 'deliveries')).toBe('1 delivery')
    expect(plural(2, 'delivery', 'deliveries')).toBe('2 deliveries')
  })
})
