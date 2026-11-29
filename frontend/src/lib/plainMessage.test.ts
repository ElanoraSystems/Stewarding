import { describe, expect, it } from 'vitest'
import { plainMessage } from '@/lib/api'

describe('plainMessage', () => {
  it('keeps the words the server chose', () => {
    expect(plainMessage(422, 'Say what was wrong for every item marked No')).toBe('Say what was wrong for every item marked No')
  })
  it('replaces a bare status with words that say what to do', () => {
    expect(plainMessage(403, 'Forbidden')).toMatch(/not allowed/)
    expect(plainMessage(429, 'Request failed')).toMatch(/Wait a few minutes/)
    expect(plainMessage(500, 'Internal Server Error')).toMatch(/our side/)
    expect(plainMessage(404, 'Not Found')).toMatch(/could not be found/)
  })
})
