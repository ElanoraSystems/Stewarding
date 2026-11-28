export type Answer = 'yes' | 'no'
type Outcome = 'ccp' | 'not'

interface Question { text: string; help: string }

/** The four questions of the classic Codex-style decision tree, asked of one significant hazard at one step. Guidance for the HACCP team, who make the decision. */
export const QUESTIONS: Question[] = [
  { text: 'Is there a control measure for this hazard at this step?', help: 'For example a temperature to reach, a time limit, a check on the delivery.' },
  { text: 'Is this step specifically designed to eliminate the hazard or reduce it to an acceptable level?', help: 'Cooking to a core temperature is. Storing food is not.' },
  { text: 'Could the hazard rise above an acceptable level, or increase to an unacceptable level, at this step?', help: 'Think of contamination arriving here, or bacteria growing here.' },
  { text: 'Will a later step eliminate the hazard or reduce it to an acceptable level?', help: 'For example the food is cooked afterwards.' },
]

/** Where an answer leads: the next question to ask, or the result. */
export function next(question: number, answer: Answer): number | Outcome {
  if (question === 0) return answer === 'yes' ? 1 : 'not'
  if (question === 1) return answer === 'yes' ? 'ccp' : 2
  if (question === 2) return answer === 'yes' ? 3 : 'not'
  return answer === 'yes' ? 'not' : 'ccp'
}

