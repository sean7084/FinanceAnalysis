import { act, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useRunPolling } from './useRunPolling'

interface Timer {
  id: number
  callback: () => void
  delay: number
  cleared: boolean
}

function installTimerSpies(): Timer[] {
  const timers: Timer[] = []
  let nextId = 0
  vi.spyOn(window, 'setInterval').mockImplementation((handler, timeout) => {
    const id = ++nextId
    timers.push({
      id,
      callback: handler as unknown as () => void,
      delay: timeout ?? 0,
      cleared: false,
    })
    return id as unknown as ReturnType<typeof window.setInterval>
  })
  vi.spyOn(window, 'clearInterval').mockImplementation((handle) => {
    const timer = timers.find((item) => item.id === handle)
    if (timer) timer.cleared = true
  })
  return timers
}

function Probe({ refresh, status, intervalMs }: {
  refresh: () => void
  status: string | null | undefined
  intervalMs: number
}) {
  useRunPolling(refresh, status, intervalMs)
  return null
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useRunPolling', () => {
  it('polls on the interval while the run is not terminal', () => {
    const timers = installTimerSpies()
    const refresh = vi.fn()
    render(<Probe refresh={refresh} status="RUNNING" intervalMs={5000} />)
    expect(timers.filter((timer) => timer.delay === 5000 && !timer.cleared)).toHaveLength(1)
    act(() => { timers[0].callback() })
    expect(refresh).toHaveBeenCalledTimes(1)
  })

  it('schedules nothing once the run is terminal', () => {
    const timers = installTimerSpies()
    render(<Probe refresh={vi.fn()} status="COMPLETED" intervalMs={5000} />)
    render(<Probe refresh={vi.fn()} status="FAILED" intervalMs={5000} />)
    expect(timers).toHaveLength(0)
  })

  it('skips a tick while the tab is hidden', () => {
    const timers = installTimerSpies()
    const refresh = vi.fn()
    render(<Probe refresh={refresh} status="PENDING" intervalMs={5000} />)
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    act(() => { timers[0].callback() })
    expect(refresh).not.toHaveBeenCalled()
    visibility.mockReturnValue('visible')
    act(() => { timers[0].callback() })
    expect(refresh).toHaveBeenCalledTimes(1)
  })

  it('clears the timer on unmount', () => {
    const timers = installTimerSpies()
    const { unmount } = render(<Probe refresh={vi.fn()} status="RUNNING" intervalMs={5000} />)
    unmount()
    expect(timers[0].cleared).toBe(true)
  })

  it('treats a missing status as active', () => {
    const timers = installTimerSpies()
    render(<Probe refresh={vi.fn()} status={null} intervalMs={5000} />)
    expect(timers.filter((timer) => !timer.cleared)).toHaveLength(1)
  })
})
