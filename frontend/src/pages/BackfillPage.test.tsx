import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { ApiRequestError } from '../lib/api'
import { resetQueryCache } from '../lib/queryCache'
import { BackfillPage } from './BackfillPage'

const apiMocks = vi.hoisted(() => ({
  fetchCatchUpCurrent: vi.fn(),
  fetchCatchUpGaps: vi.fn(),
  fetchCatchUpRuns: vi.fn(),
  fetchCatchUpSeries: vi.fn(),
  triggerCatchUp: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchCatchUpCurrent: apiMocks.fetchCatchUpCurrent,
    fetchCatchUpGaps: apiMocks.fetchCatchUpGaps,
    fetchCatchUpRuns: apiMocks.fetchCatchUpRuns,
    fetchCatchUpSeries: apiMocks.fetchCatchUpSeries,
    triggerCatchUp: apiMocks.triggerCatchUp,
  }
})

const gapSurvey = {
  as_of: '2026-10-30',
  generated_at: '2026-10-30T08:00:00+00:00',
  served_at: '2026-10-30T08:00:05+00:00',
  cached: true,
  lock_holder: null,
  domains: [
    {
      series: 'trading_calendar',
      priority: 10,
      layer: 'raw',
      depends_on: [],
      outcome: 'NO_GAP',
      gap_start: null,
      gap_end: null,
      units_remaining: 0,
      estimated_calls: 0,
      detail: 'complete',
    },
    {
      series: 'ohlcv',
      priority: 30,
      layer: 'raw',
      depends_on: ['trading_calendar'],
      outcome: 'PARTIAL',
      gap_start: '2026-10-27',
      gap_end: '2026-10-29',
      units_remaining: 3,
      estimated_calls: 3,
      detail: '3 dates with a collapsed cross-section',
    },
    {
      series: 'predictions',
      priority: 95,
      layer: 'derived',
      depends_on: ['factor_scores'],
      outcome: 'PROBE_FAILED',
      gap_start: null,
      gap_end: null,
      units_remaining: null,
      estimated_calls: 0,
      detail: 'PITMembershipCoverageError: no membership history',
    },
  ],
}

const runRow = {
  id: 501,
  series: 'ohlcv',
  triggered_by: 'beat',
  outcome: 'PARTIAL',
  cause: 'provider_gap',
  gap_start: '2026-10-27',
  gap_end: '2026-10-29',
  repaired_dates: ['2026-10-27'],
  units_done: 1,
  units_remaining: 3,
  estimated_calls: 5,
  detail: 'budget exhausted',
  started_at: '2026-10-30T02:00:00Z',
  finished_at: '2026-10-30T02:05:00Z',
}

const olderRunRow = {
  ...runRow,
  id: 500,
  series: 'trading_calendar',
  outcome: 'NO_GAP',
  cause: '',
  gap_start: null,
  gap_end: null,
  repaired_dates: [],
  units_done: 0,
  units_remaining: 0,
  estimated_calls: 0,
  detail: 'complete',
  started_at: '2026-10-30T01:00:00Z',
  finished_at: '2026-10-30T01:00:02Z',
}

const seriesPayload = [
  {
    name: 'trading_calendar',
    priority: 10,
    layer: 'raw',
    depends_on: [],
    cost_shape: 'fixed',
    calls_per_unit: 2,
    detector_class: 'A',
    beat_task_name: 'sync-a-shares-daily-from-tushare',
    max_calls_per_run: null,
  },
  {
    name: 'capital_flow',
    priority: 50,
    layer: 'raw',
    depends_on: ['trading_calendar', 'ohlcv'],
    cost_shape: 'per_asset',
    calls_per_unit: 2,
    detector_class: 'C',
    beat_task_name: null,
    max_calls_per_run: 40,
  },
]

// The live pass, idle: a budget, a beat attempt, and no evidence row to claim.
const idleCurrentPass = {
  in_flight: false,
  lock_holder: null,
  progress: [],
  current_series: null,
  budget: { max_calls: 200, max_seconds: 900, lock_seconds: 1500 },
  next_beat_fire: '2026-10-30T09:25:00+08:00',
  generated_at: '2026-10-30T09:05:00+08:00',
}

// In flight: the newest evidence row decides "reached", and the progress table is
// newest-first -- never a completion ratio.
const inFlightCurrentPass = {
  ...idleCurrentPass,
  in_flight: true,
  lock_holder: 'beat',
  progress: [
    {
      series: 'capital_flow',
      priority: 50,
      outcome: 'OK',
      units_done: 40,
      units_remaining: 0,
      estimated_calls: 40,
      finished_at: '2026-10-30T09:04:00+08:00',
    },
    {
      series: 'ohlcv',
      priority: 30,
      outcome: 'PARTIAL',
      units_done: 2,
      units_remaining: 1,
      estimated_calls: 2,
      finished_at: '2026-10-30T09:02:00+08:00',
    },
  ],
  current_series: {
    series: 'capital_flow',
    priority: 50,
    sequence: ['trading_calendar', 'suspensions', 'ohlcv', 'capital_flow'],
  },
}

function setVisibility(value: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => value,
  })
}

function renderPage() {
  return render(
    <I18nProvider>
      <BackfillPage />
    </I18nProvider>,
  )
}

function cardByTitle(title: string): HTMLElement {
  const card = screen.getByText(title).closest('.card')
  if (!card) {
    throw new Error(`No .card rendered for "${title}"`)
  }
  return card as HTMLElement
}

function overviewMetric(label: string): HTMLElement {
  const overview = cardByTitle('Overview')
  const metric = within(overview).getByText(label).closest('article')
  if (!metric) {
    throw new Error(`No metric card rendered for "${label}"`)
  }
  return metric as HTMLElement
}

const BACKEND_DOWN =
  'The backend is not answering. Check that ./scripts/run_local_stack.sh is running (the SPA and the API are both on http://localhost:8000/).'
const LOAD_ERROR = 'Failed to load the backfill data.'

const flush = async (ms: number) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  Object.values(apiMocks).forEach((mock) => mock.mockReset())
  apiMocks.fetchCatchUpGaps.mockResolvedValue(gapSurvey)
  apiMocks.fetchCatchUpRuns.mockResolvedValue({
    count: 2,
    next: null,
    previous: null,
    results: [runRow, olderRunRow],
  })
  apiMocks.fetchCatchUpSeries.mockResolvedValue(seriesPayload)
  apiMocks.fetchCatchUpCurrent.mockResolvedValue(idleCurrentPass)
})

afterEach(() => {
  Reflect.deleteProperty(document, 'visibilityState')
})

describe('BackfillPage', () => {
  it('renders the skeleton until the survey lands, then the overview', async () => {
    const { container } = renderPage()

    expect(container.querySelector('.table-skeleton')).not.toBeNull()

    await waitFor(() => expect(screen.getByText('Overview')).toBeInTheDocument())
    expect(within(overviewMetric('Last run')).getByText('beat · PARTIAL')).toBeInTheDocument()
    expect(within(overviewMetric('Series still gapped')).getByText('1')).toBeInTheDocument()
    expect(within(overviewMetric('Units remaining')).getByText('3')).toBeInTheDocument()
    expect(within(overviewMetric('Estimated calls')).getByText('3')).toBeInTheDocument()
    expect(within(overviewMetric('Repair lock')).getByText('Idle')).toBeInTheDocument()
  })

  it('renders the survey with PROBE_FAILED distinct from a zero-gap verdict', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Current gaps')).toBeInTheDocument())
    const gapsCard = cardByTitle('Current gaps')

    expect(within(gapsCard).getByText('2026-10-27 → 2026-10-29')).toBeInTheDocument()
    expect(within(gapsCard).getByText('3 dates with a collapsed cross-section')).toBeInTheDocument()

    const probeOutcome = within(gapsCard).getByText('PROBE_FAILED')
    // Red on purpose: an exception is not a verdict, and the page must not show it
    // as complete.
    expect(probeOutcome).toHaveClass('status', 'disconnected')
    expect(within(gapsCard).getByText('unknown')).toBeInTheDocument()
    expect(within(gapsCard).getByText('PITMembershipCoverageError: no membership history')).toBeInTheDocument()

    expect(within(gapsCard).getByText(/served from the survey cache/)).toBeInTheDocument()
    expect(within(gapsCard).getByText(/2026-10-30/)).toBeInTheDocument()
  })

  it('renders the run history and the registry', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Run history')).toBeInTheDocument())
    const historyCard = cardByTitle('Run history')
    expect(within(historyCard).getByText('provider_gap')).toBeInTheDocument()
    // The audit table carries the admin's columns, not the free-text detail.
    expect(within(historyCard).queryByText('budget exhausted')).not.toBeInTheDocument()
    expect(within(historyCard).getByText(new Date(runRow.started_at).toLocaleString())).toBeInTheDocument()

    const registryCard = cardByTitle('Series registry')
    expect(within(registryCard).getByText('capital_flow')).toBeInTheDocument()
    expect(within(registryCard).getByText('trading_calendar, ohlcv')).toBeInTheDocument()
    expect(within(registryCard).getByText('sync-a-shares-daily-from-tushare')).toBeInTheDocument()
  })

  it('surfaces a load failure', async () => {
    apiMocks.fetchCatchUpGaps.mockRejectedValue(new ApiRequestError('GET /api/v1/catchup/runs/gaps/ failed: 404', 404))
    renderPage()

    await waitFor(() => expect(screen.getByText(LOAD_ERROR)).toBeInTheDocument())
    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
  })

  it('queues a pass and shows the effective budgets the server reports', async () => {
    const user = userEvent.setup()
    apiMocks.triggerCatchUp.mockResolvedValue({ task_id: 'task-123', max_calls: 200, max_seconds: 900 })
    renderPage()

    await waitFor(() => expect(screen.getByText('Run history')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Trigger now' }))

    const message = await screen.findByText(/Queued/)
    expect(message).toHaveClass('status', 'connected')
    expect(message.textContent).toContain('task-123')
    expect(message.textContent).toContain('200 / 900s')
    expect(apiMocks.triggerCatchUp).toHaveBeenCalledTimes(1)
  })

  it('explains the 409 with the live lock holder and re-reads the survey', async () => {
    const user = userEvent.setup()
    apiMocks.triggerCatchUp.mockRejectedValue(
      new ApiRequestError('POST /api/v1/catchup/runs/trigger/ failed: 409', 409, 'a catch-up pass is already in flight'),
    )
    renderPage()

    await waitFor(() => expect(screen.getByText('Run history')).toBeInTheDocument())
    apiMocks.fetchCatchUpGaps.mockResolvedValue({ ...gapSurvey, lock_holder: 'beat' })
    await user.click(screen.getByRole('button', { name: 'Trigger now' }))

    const message = await screen.findByText(/A catch-up pass is already running/)
    expect(message).toHaveClass('status', 'disconnected')
    await waitFor(() => expect(message.textContent).toContain('beat'))
    expect(apiMocks.fetchCatchUpGaps).toHaveBeenCalledTimes(2)
  })

  it('reports a throttled trigger with the server detail', async () => {
    const user = userEvent.setup()
    apiMocks.triggerCatchUp.mockRejectedValue(
      new ApiRequestError(
        'POST /api/v1/catchup/runs/trigger/ failed: 429',
        429,
        'Request was throttled. Expected available in 42 seconds.',
      ),
    )
    renderPage()

    await waitFor(() => expect(screen.getByText('Run history')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Trigger now' }))

    const message = await screen.findByText(/Throttled/)
    expect(message).toHaveClass('status', 'disconnected')
    expect(message.textContent).toContain('Expected available in 42 seconds.')
  })

  it('disables the button while the trigger request is in flight', async () => {
    const user = userEvent.setup()
    let release: (value: { task_id: string | null; max_calls: number; max_seconds: number }) => void = () => undefined
    apiMocks.triggerCatchUp.mockReturnValue(new Promise((resolve) => {
      release = resolve
    }))
    renderPage()

    await waitFor(() => expect(screen.getByText('Run history')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Trigger now' }))

    const pending = screen.getByRole('button', { name: 'Triggering…' })
    expect(pending).toBeDisabled()

    await act(async () => {
      release({ task_id: null, max_calls: 200, max_seconds: 900 })
    })
    await screen.findByText(/Queued/)
  })
})

describe('BackfillPage current pass', () => {
  it('renders the idle pass with its budget and the next beat attempt', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Current pass')).toBeInTheDocument())
    const card = cardByTitle('Current pass')

    expect(within(card).getByText('Idle')).toBeInTheDocument()
    expect(within(card).getByText('200 / 900s / 1500s')).toBeInTheDocument()
    expect(
      within(card).getByText(new Date(idleCurrentPass.next_beat_fire).toLocaleString()),
    ).toBeInTheDocument()
    expect(
      within(card).getByText('This pass has not written an evidence row yet.'),
    ).toBeInTheDocument()
  })

  it('shows the reached series, its registry position and the evidence rows', async () => {
    apiMocks.fetchCatchUpCurrent.mockResolvedValue(inFlightCurrentPass)
    renderPage()

    await waitFor(() => expect(screen.getByText('Current pass')).toBeInTheDocument())
    const card = cardByTitle('Current pass')

    expect(within(card).getByText('In flight · beat')).toBeInTheDocument()
    expect(within(card).getByText('Reached series')).toBeInTheDocument()
    // 4th of four in the registry: an index into an ordered list, not a share of work.
    expect(within(card).getByText('position 4/4')).toBeInTheDocument()

    const rows = within(card).getAllByRole('row')
    // Header first, then newest evidence first.
    expect(within(rows[1]).getByText('capital_flow')).toBeInTheDocument()
    expect(within(rows[2]).getByText('ohlcv')).toBeInTheDocument()
    expect(within(rows[2]).getByText('PARTIAL')).toBeInTheDocument()
  })

  it('labels the things it cannot know instead of inventing them', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Current pass')).toBeInTheDocument())
    const card = cardByTitle('Current pass')

    expect(within(card).getByText(/Time remaining: unavailable/)).toBeInTheDocument()
    expect(within(card).getByText(/Task id and percentage: unavailable/)).toBeInTheDocument()
  })
})

describe('BackfillPage current pass polling', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('sends one probe a minute while the lock is idle', async () => {
    renderPage()
    await flush(0)
    expect(apiMocks.fetchCatchUpCurrent).toHaveBeenCalledTimes(1)

    // Five 10 s ticks pass without a request: an idle lock cannot change that fast.
    await flush(50_000)
    expect(apiMocks.fetchCatchUpCurrent).toHaveBeenCalledTimes(1)

    await flush(10_000)
    expect(apiMocks.fetchCatchUpCurrent).toHaveBeenCalledTimes(2)
  })

  it('polls every interval while a pass is in flight', async () => {
    apiMocks.fetchCatchUpCurrent.mockResolvedValue(inFlightCurrentPass)
    renderPage()
    await flush(0)
    expect(apiMocks.fetchCatchUpCurrent).toHaveBeenCalledTimes(1)

    await flush(10_000)
    expect(apiMocks.fetchCatchUpCurrent).toHaveBeenCalledTimes(2)
  })

  it('does not poll a hidden tab', async () => {
    setVisibility('hidden')
    apiMocks.fetchCatchUpCurrent.mockResolvedValue(inFlightCurrentPass)
    renderPage()
    await flush(0)

    await flush(60_000)

    expect(apiMocks.fetchCatchUpCurrent).toHaveBeenCalledTimes(1)
  })
})

describe('BackfillPage failure states', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('retries a cold-start refusal before claiming the backend is down', async () => {
    apiMocks.fetchCatchUpGaps.mockRejectedValue(new TypeError('Failed to fetch'))
    renderPage()
    await flush(0)

    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
    expect(screen.queryByText(LOAD_ERROR)).not.toBeInTheDocument()
    expect(apiMocks.fetchCatchUpGaps).toHaveBeenCalledTimes(1)

    await flush(20_000)

    expect(screen.getByText(BACKEND_DOWN)).toBeInTheDocument()
    expect(apiMocks.fetchCatchUpGaps).toHaveBeenCalledTimes(5)
  })
})
