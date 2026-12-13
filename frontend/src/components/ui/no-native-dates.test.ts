import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return sources(path)
    return /\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) ? [path] : []
  })
}

describe('dates', () => {
  it('are entered with DateInput (dd/mm/yyyy), never a native date picker that follows the phone language', () => {
    const offenders = sources('src').filter((f) => !f.endsWith('date-input.tsx') && /type=["']date(time-local)?["']/.test(readFileSync(f, 'utf8')))
    expect(offenders).toEqual([])
  })
})
