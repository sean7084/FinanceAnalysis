import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { ProcessesPage } from './ProcessesPage'

const apiMocks = vi.hoisted(() => ({
  fetchBacktestRunsByStatus: vi.fn(),
  fetchBeatForecast: vi.fn(),
  fetchCatchUpCurrent: vi.fn(),
  fetchCeleryActive: vi.fn(),
  fetchEtfBacktests: vi.fn(),
  deleteBacktestRun: vi.fn(),
  deleteEtfBacktest: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchBacktestRunsByStatus: apiMocks.fetchBacktestRunsByStatus,
    fetchBeatForecast: apiMocks.fetchBeatForecast,
    fetchCatchUpCurrent: apiMocks.fetchCatchUpCurrent,
    fetchCeleryActive: apiMocks.fetchCeleryActive,
    fetchEtfBacktests: apiMocks.fetchEtfBacktests,
    deleteBacktestRun: apiMocks.deleteBacktestRun,
    deleteEtfBacktest: apiMocks.deleteEtfBacktest,
  }
})

const catchupPass = {
  in_flight: true,
  lock_holder: 'startup',
  progress: [
    {
      series: 'ohlcv',
      priority: 30,
      outcome: 'PARTIAL',
      units_done: 2,
      units_remaining: 1,
      estimated_calls: 2,
      finished_at: '2026-12-03T09:02:00+08:00',
    },
  ],
  current_series: {
    series: 'ohlcv',
    priority: 30,
    sequence: ['trading_calendar', 'suspensions', 'ohlcv', 'capital_flow'],
  },
  budget: { max_calls: 200, max_seconds: 900, lock_seconds: 1500 },
  next_beat_fire: '2026-12-03T09:25:00+08:00',
  generated_at: '2026-12-03T09:05:00+08:00',
}

const stockRun = {
  id: 42,
  name: 'Validation batch',
  status: 'RUNNING',
  pending_control_action: 'NONE',
  task_state: 'STARTED',
  task_age_seconds: 720,
  has_stale_task_owner: false,
  report: { progress: { processed_trading_days: 21, total_trading_days: 50 } },
}

// Every instant distinct, so a truncated occurrence list can be told apart from a
// complete one by what is on screen.
const occurrences = Array.from(
  { length: 20 },
  (_, index) => `2026-12-03T${String(10 + Math.floor(index / 12)).padStart(2, '0')}:${String((index * 5) % 60).padStart(2, '0')}:00+00:00`,
)

const schedulePayload = {
  window: {
    start: '2026-12-03T10:01:00+00:00',
    end: '2026-12-05T10:01:00+00:00',
    hours: 48,
  },
  generated_at: '2026-12-03T10:00:00+00:00',
  occurrence_limit: 20,
  total_occurrences: 705,
  entries: [
    {
      name: 'check-alert-rules-every-5-min',
      task: 'apps.analytics.tasks.check_alert_rules',
      schedule: '*/5 (m/h/d/dM/MY) Asia/Shanghai',
      predicted: true,
      never_ran: false,
      last_run_at: '2026-12-03T09:55:00+00:00',
      next_fire: occurrences[0],
      occurrence_count: 576,
      occurrences,
      occurrences_truncated: true,
    },
    {
      name: 'never-run-monthly',
      task: 'apps.markets.tasks.sync_monthly_index_memberships',
      schedule: '15 10 1 (m/h/d/dM/MY) Asia/Shanghai',
      predicted: true,
      never_ran: true,
      last_run_at: null,
      next_fire: null,
      occurrence_count: 0,
      occurrences: [],
      occurrences_truncated: false,
    },
  ],
}

const celeryPayload = {
  available: true,
  workers: [
    {
      name: 'celery@nas',
      tasks: [
        {
          id: 'task-1',
          name: 'apps.backtest.tasks.run_backtest',
          queue: 'backtest',
          time_start: 1764745200,
        },
      ],
    },
  ],
  queues: ['backtest', 'etf-rotation', 'ops', 'train-lightgbm', 'train-lstm'],
  task_count: 1,
  limits: [
    'The cold-start catch-up pass runs under setsid, not as a Celery task, so it never appears here.',
    'CELERY_TASK_IGNORE_RESULT is on: AsyncResult carries no state for any task, so only what a worker is executing right now is visible.',
  ],
  generated_at: '2026-12-03T10:00:05+00:00',
}

function renderPage() {
  return render(
    <I18nProvider>
      <ProcessesPage />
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

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  Object.values(apiMocks).forEach((mock) => mock.mockReset())
  apiMocks.fetchCatchUpCurrent.mockResolvedValue(catchupPass)
  apiMocks.fetchBacktestRunsByStatus.mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [stockRun],
  })
  apiMocks.fetchEtfBacktests.mockResolvedValue({ count: 0, next: null, previous: null, results: [] })
  apiMocks.fetchBeatForecast.mockResolvedValue(schedulePayload)
  apiMocks.fetchCeleryActive.mockResolvedValue(celeryPayload)
})

describe('ProcessesPage', () => {
  it('mounts all four sections and their resources on open', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Current catch-up pass')).toBeInTheDocument())
    expect(screen.getByText('Running backtests')).toBeInTheDocument()
    expect(screen.getByText('Scheduled work in the next 48 hours')).toBeInTheDocument()
    expect(screen.getByText('Tasks the workers are executing')).toBeInTheDocument()

    expect(apiMocks.fetchCatchUpCurrent).toHaveBeenCalledTimes(1)
    expect(apiMocks.fetchBacktestRunsByStatus).toHaveBeenCalledWith(
      'RUNNING,FAILED,PAUSED,PENDING', 50,
    )
    expect(apiMocks.fetchEtfBacktests).toHaveBeenCalledWith({
      status: 'RUNNING,FAILED,PAUSED,PENDING', limit: 50,
    })
    expect(apiMocks.fetchBeatForecast).toHaveBeenCalledTimes(1)
    // The broker probe is read-only and stays on mount: no polling effect exists.
    expect(apiMocks.fetchCeleryActive).toHaveBeenCalledTimes(1)
  })

  it('renders the live catch-up pass as evidence, with no percentage', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Current catch-up pass')).toBeInTheDocument())
    const card = cardByTitle('Current catch-up pass')

    expect(within(card).getByText('In flight · startup')).toBeInTheDocument()
    expect(within(card).getByText('position 3/4')).toBeInTheDocument()
    // The reached series appears in the metric and again in the registry walk.
    expect(within(card).getAllByText('ohlcv').length).toBeGreaterThan(0)
    expect(within(card).getByText('PARTIAL')).toBeInTheDocument()
    expect(within(card).queryByText(/%/)).not.toBeInTheDocument()
  })

  it('renders running backtests in the workbench bracket convention', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Running backtests')).toBeInTheDocument())
    const card = cardByTitle('Running backtests')

    expect(within(card).getByText('#42 Validation batch')).toBeInTheDocument()
    // Bracketed details: the trading-day share the row reports, then the owner age.
    expect(within(card).getByText('RUNNING (42%)')).toBeInTheDocument()
    expect(within(card).getByText('STARTED')).toBeInTheDocument()
    expect(within(card).getByText('12m')).toBeInTheDocument()
    expect(within(card).getByText('No run is in RUNNING.')).toBeInTheDocument()
  })

  it('folds a high-frequency beat entry and labels a never-run row', async () => {
    renderPage()

    await waitFor(() => expect(
      screen.getByText('Scheduled work in the next 48 hours'),
    ).toBeInTheDocument())
    const card = cardByTitle('Scheduled work in the next 48 hours')

    const row = within(card).getByText('check-alert-rules-every-5-min').closest('tr') as HTMLElement
    expect(within(row).getByText('576')).toBeInTheDocument()
    // The list is capped, and the row says so; twenty formats would bury the table.
    expect(within(row).getByText('(first few listed)')).toBeInTheDocument()
    expect(
      within(card).getAllByText(new Date(occurrences[0]).toLocaleString(), { exact: false }).length,
    ).toBeGreaterThan(0)
    expect(
      within(card).queryByText(new Date(occurrences[5]).toLocaleString(), { exact: false }),
    ).not.toBeInTheDocument()

    const neverRunRow = within(card).getByText('never-run-monthly').closest('tr') as HTMLElement
    expect(within(neverRunRow).getByText('NEVER_RAN')).toBeInTheDocument()
    expect(within(neverRunRow).getByText('none')).toBeInTheDocument()
  })

  it('renders the worker tasks and publishes the probe limits', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Tasks the workers are executing')).toBeInTheDocument())
    const card = cardByTitle('Tasks the workers are executing')

    expect(within(card).getByText('celery@nas')).toBeInTheDocument()
    expect(within(card).getByText('apps.backtest.tasks.run_backtest')).toBeInTheDocument()
    expect(within(card).getByText('backtest')).toBeInTheDocument()
    expect(within(card).getByText(/The cold-start catch-up pass runs under setsid/)).toBeInTheDocument()
    expect(within(card).getByText(/CELERY_TASK_IGNORE_RESULT is on/)).toBeInTheDocument()
  })

  it('degrades the celery block without blanking the page', async () => {
    apiMocks.fetchCeleryActive.mockResolvedValue({
      available: false,
      reason: 'RuntimeError: redis: connection reset by peer',
    })
    renderPage()

    await waitFor(() => expect(screen.getByText('Tasks the workers are executing')).toBeInTheDocument())
    const celeryCard = cardByTitle('Tasks the workers are executing')

    const message = within(celeryCard).getByText(/Unavailable/)
    expect(message).toHaveClass('status', 'disconnected')
    expect(message.textContent).toContain('RuntimeError: redis: connection reset by peer')
    // The other three sections are unaffected: this endpoint's failure is its own.
    expect(screen.getByText('Scheduled work in the next 48 hours')).toBeInTheDocument()
    expect(screen.getByText('check-alert-rules-every-5-min')).toBeInTheDocument()
  })

  it('re-probes the broker on the manual refresh button, bypassing the cache', async () => {
    const user = userEvent.setup()
    renderPage()

    await waitFor(() => expect(screen.getByText('Tasks the workers are executing')).toBeInTheDocument())
    expect(apiMocks.fetchCeleryActive).toHaveBeenLastCalledWith({ refresh: false })

    await user.click(screen.getByRole('button', { name: 'Probe again' }))

    await waitFor(() => expect(apiMocks.fetchCeleryActive).toHaveBeenCalledTimes(2))
    expect(apiMocks.fetchCeleryActive).toHaveBeenLastCalledWith({ refresh: true })
  })
})

describe('ProcessesPage backtest removal', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  function stockResults(results: unknown[]) {
    return { count: results.length, next: null, previous: null, results }
  }

  it('enables remove on a live row and on a stale row', async () => {
    const staleRun = {
      ...stockRun, id: 43, name: 'Dead batch', status: 'FAILED', has_stale_task_owner: true,
    }
    apiMocks.fetchBacktestRunsByStatus.mockResolvedValue(stockResults([stockRun, staleRun]))
    renderPage()

    await waitFor(() => expect(screen.getByText('Running backtests')).toBeInTheDocument())
    const card = cardByTitle('Running backtests')
    const liveRow = within(card).getByText('#42 Validation batch').closest('tr') as HTMLElement
    expect(within(liveRow).getByRole('button', { name: 'Remove' })).toBeEnabled()
    const deadRow = within(card).getByText('#43 Dead batch').closest('tr') as HTMLElement
    expect(within(deadRow).getByRole('button', { name: 'Remove' })).toBeEnabled()
  })

  it('disables remove while a delete intent is pending on a live row', async () => {
    const deletingRun = {
      ...stockRun, id: 44, name: 'Deleting batch',
      pending_control_action: 'DELETE', has_stale_task_owner: false,
    }
    apiMocks.fetchBacktestRunsByStatus.mockResolvedValue(stockResults([deletingRun]))
    renderPage()

    await waitFor(() => expect(screen.getByText('#44 Deleting batch')).toBeInTheDocument())
    const row = screen.getByText('#44 Deleting batch').closest('tr') as HTMLElement
    expect(within(row).getByRole('button', { name: 'Remove' })).toBeDisabled()
  })

  it('re-enables remove when a pending delete belongs to a stale owner', async () => {
    const staleDeleting = {
      ...stockRun, id: 45, name: 'Stale deleting',
      pending_control_action: 'DELETE', has_stale_task_owner: true,
    }
    apiMocks.fetchBacktestRunsByStatus.mockResolvedValue(stockResults([staleDeleting]))
    renderPage()

    await waitFor(() => expect(screen.getByText('#45 Stale deleting')).toBeInTheDocument())
    const row = screen.getByText('#45 Stale deleting').closest('tr') as HTMLElement
    expect(within(row).getByRole('button', { name: 'Remove' })).toBeEnabled()
  })

  it('does not dispatch when the confirm dialog is cancelled', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderPage()

    await waitFor(() => expect(screen.getByText('#42 Validation batch')).toBeInTheDocument())
    const row = screen.getByText('#42 Validation batch').closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'Remove' }))

    expect(apiMocks.deleteBacktestRun).not.toHaveBeenCalled()
  })

  it('reports a 204 delete and a 202 request differently', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    apiMocks.deleteBacktestRun.mockResolvedValue(null)
    renderPage()

    await waitFor(() => expect(screen.getByText('#42 Validation batch')).toBeInTheDocument())
    const row = screen.getByText('#42 Validation batch').closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'Remove' }))

    await waitFor(() => expect(apiMocks.deleteBacktestRun).toHaveBeenCalledWith(42))
    expect(await screen.findByText('Removed #42 Validation batch.')).toBeInTheDocument()
  })

  it('reports a 202 delete request as requested', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    apiMocks.deleteBacktestRun.mockResolvedValue({ message: 'delete requested' })
    renderPage()

    await waitFor(() => expect(screen.getByText('#42 Validation batch')).toBeInTheDocument())
    const row = screen.getByText('#42 Validation batch').closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'Remove' }))

    expect(await screen.findByText('Removal requested for #42 Validation batch.')).toBeInTheDocument()
  })

  it('dispatches the bulk remove sequentially and reports mixed outcomes', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const staleRun = {
      ...stockRun, id: 43, name: 'Dead batch', status: 'FAILED', has_stale_task_owner: true,
    }
    apiMocks.fetchBacktestRunsByStatus.mockResolvedValue(stockResults([stockRun, staleRun]))
    apiMocks.deleteBacktestRun.mockResolvedValueOnce(null)
    apiMocks.deleteBacktestRun.mockResolvedValueOnce({ message: 'delete requested' })
    renderPage()

    await waitFor(() => expect(screen.getByText('Running backtests')).toBeInTheDocument())
    const card = cardByTitle('Running backtests')
    await user.click(within(card).getAllByLabelText('Select all')[0])
    await user.click(within(card).getByRole('button', { name: 'Remove selected (2)' }))

    await waitFor(() => expect(apiMocks.deleteBacktestRun).toHaveBeenCalledTimes(2))
    expect(apiMocks.deleteBacktestRun).toHaveBeenNthCalledWith(1, 42)
    expect(apiMocks.deleteBacktestRun).toHaveBeenNthCalledWith(2, 43)
    expect(await screen.findByText('Deleted 1, requested 1, failed 0.')).toBeInTheDocument()
  })
})
