
import { lazy, type ComponentType } from 'react'

const KEY = 'plato.chunk-reload'

/**
 * React.lazy for a page file. After a new version is deployed, a tab that was opened before still points at page files that no longer exist
 * ("Failed to fetch dynamically imported module"). The first time that happens the app reloads itself once to pick up the new version;
 * if it still fails right after, the error is shown as before (so a real outage cannot loop).
 */
export function lazyPage<T extends ComponentType<any>>(load: () => Promise<{ default: T }>) {
  return lazy(() => load().catch((error: unknown) => {
    try {
      const last = Number(sessionStorage.getItem(KEY) ?? 0)
      if (Date.now() - last > 30000) {
        sessionStorage.setItem(KEY, String(Date.now()))
        window.location.reload()
        return new Promise<never>(() => undefined)  // the page is reloading: show nothing in the meantime
      }
    } catch {
      // storage is blocked: fall through and show the error
    }
    throw error
  }))
}
