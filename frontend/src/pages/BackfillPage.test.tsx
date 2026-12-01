import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { ApiRequestError } from '../lib/api'
import { resetQueryCache } from '../lib/queryCache'
import { BackfillPage } from './BackfillPage'

const apiMocks = vi.hoisted(() => ({
  fetchCatchUpGaps: vi.fn(),
  fetchCatchUpRuns: vi.fn(),
  fetchCatchUpSeries: vi.fn(),
  triggerCatchUp: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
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
