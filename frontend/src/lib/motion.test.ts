import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { useStepMotion } from '@/lib/motion'

describe('useStepMotion', () => {
  it('slides forward when the step goes up and back when it goes down', () => {
    const { result, rerender } = renderHook(({ step }) => useStepMotion(step), { initialProps: { step: 1 } })
    expect(result.current).toBe('motion-step-next')
    rerender({ step: 2 })
    expect(result.current).toBe('motion-step-next')
    rerender({ step: 1 })
    expect(result.current).toBe('motion-step-back')
  })
})
