import { useEffect, useRef } from 'react'

/** Terminal run statuses: polling stops once the run reaches one of them. */
export const TERMINAL_RUN_STATUSES: ReadonlySet<string> = new Set(['COMPLETED', 'FAILED'])

/**
 * Poll `refresh` on a fixed interval while the run is not terminal.
 *
 * Mirrors the ETF workbench DetailPanel loop: no status yet counts as active, a
 * hidden tab skips the tick (the poll resumes when the tab is visible again), and
 * `refresh` travels through a ref so a fresh callback identity never resets the
 * interval. PAUSED is deliberately not terminal -- a paused run can be resumed.
 */
export function useRunPolling(
  refresh: () => void,
  status: string | null | undefined,
  intervalMs: number,
  terminalStatuses: ReadonlySet<string> = TERMINAL_RUN_STATUSES,
): void {
  const refreshRef = useRef(refresh)

  useEffect(() => {
    refreshRef.current = refresh
  })

  const active = !status || !terminalStatuses.has(status)

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return
      refreshRef.current()
    }, intervalMs)
    return () => window.clearInterval(timer)
  }, [active, intervalMs])
}
