import { useEffect, useRef } from 'react'

/** The class that slides a step in from the right when moving forward and from the left when going back; both are short and off under "reduce motion". */
export function useStepMotion(step: number): string {
  const previous = useRef(step)
  const cls = step >= previous.current ? 'motion-step-next' : 'motion-step-back'
  useEffect(() => { previous.current = step }, [step])
  return cls
}
