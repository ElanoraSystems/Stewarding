import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'

/** GET `path` (skipped while null) and refetch on path change or `reload()`. */
export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(path !== null)
  const [error, setError] = useState<string | null>(null)
  const [tick, setTick] = useState(0)
  const lastGood = useRef<string | null>(null)

  useEffect(() => {
    if (path === null) return
    let live = true
    setLoading(true)
    setError(null)
    api<T>(path)
      .then((result) => {
        if (!live) return
        setData(result)
        lastGood.current = path
      })
      .catch((err: Error) => {
        if (!live) return
        setError(err.message)
        if (lastGood.current !== path) setData(null)  // results of another request do not sit beside this one's error
      })
      .finally(() => live && setLoading(false))
    return () => {
      live = false
    }
  }, [path, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, loading, error, reload }
}

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== '') search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}
