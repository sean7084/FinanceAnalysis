import { act, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { I18nProvider } from '../i18n'
import { ApiRequestError } from '../lib/api'
import { resetQueryCache } from '../lib/queryCache'
import { DashboardPage } from './DashboardPage'

const apiMocks = vi.hoisted(() => ({
  fetchDashboardData: vi.fn(),
  fetchSystemFreshness: vi.fn(),
  fetchEtfLatestSignal: vi.fn(),
  fetchEtfSignalFreshness: vi.fn(),
  fetchEtfOpenPositions: vi.fn(),
  fetchRecentSignals: vi.fn(),
  fetchStockPositions: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchDashboardData: apiMocks.fetchDashboardData,
    fetchSystemFreshness: apiMocks.fetchSystemFreshness,
    fetchEtfLatestSignal: apiMocks.fetchEtfLatestSignal,
    fetchEtfSignalFreshness: apiMocks.fetchEtfSignalFreshness,
    fetchEtfOpenPositions: apiMocks.fetchEtfOpenPositions,
    fetchRecentSignals: apiMocks.fetchRecentSignals,
    fetchStockPositions: apiMocks.fetchStockPositions,
  }
})

const signalEvent = {
  id: 71,
  signal_type: 'MA_CROSS',
  signal_type_display: 'Golden cross',
  asset_symbol: '600061',
  asset_name: 'Sample Asset',
  timestamp: '2026-10-30T09:31:00+08:00',
  description: 'MA5 crossed MA20',
}

// The signal row the ETF summary renders: seven KPI cards plus the open book.
const signalRow = {
  id: 9001,
  date: '2026-10-20',
  signal_type: 'ROTATION',
  model_type: 'RULE',
  rankings: [],
  selected_etfs: [
    { ts_code: '512890.SH', name: 'Bank ETF', weight: 0.4, reason: 'momentum' },
  ],
  defensive_allocation: '0.3400',
  defensive_asset: 'CASH',
  model_version: null,
  benchmark_return_20d: '0.0338',
  max_positions: 3,
  metadata: {},
  created_at: '2026-10-20T09:00:00Z',
  updated_at: '2026-10-20T09:00:00Z',
}

const positionRow = {
  id: 441,
  signal: 9001,
  signal_date: '2026-10-20',
  etf: 12,
  etf_ts_code: '512890.SH',
  etf_name: 'Bank ETF',
  entry_date: '2026-10-21',
  exit_date: null,
  entry_price: '1.2340',
  exit_price: null,
  weight: '0.4000',
  shares: 8200,
  pnl: null,
  return_pct: null,
  status: 'OPEN',
  exit_reason: '',
  // What the daily ledger stamps on a marked leg: newest close plus its unrealised pnl.
  metadata: {
    live_mark: {
      date: '2026-10-22',
      price: 1.3,
      market_value: 10660,
      unrealized_pnl: 541.2,
      unrealized_return_pct: 0.0535,
    },
  },
  created_at: '2026-10-21T09:00:00Z',
}

// `signal_date` is the data cut, so a fresh signal is one whose as-of date is already the
// newest eligible snapshot -- lag 0. The stale case is the same object with the lag and
// `is_stale` flipped, which is exactly how the backend computes it.
const freshEtfFreshness = {
  signal_date: '2026-10-20',
  latest_snapshot_date: '2026-10-20',
  latest_bar_date: '2026-10-20',
  lag_sessions: 0,
  is_stale: false,
  model_version: 'rule-v1:mom60-score',
  last_attempt: null,
  feed_stale: null,
}

const staleEtfFreshness = {
  ...freshEtfFreshness,
  latest_snapshot_date: '2026-10-22',
  latest_bar_date: '2026-10-22',
  lag_sessions: 2,
  is_stale: true,
}

// The eleven domains `/system/freshness/` reports, in the backend's stable order.
const FRESHNESS_DOMAINS: Array<[string, string]> = [
  ['stock_ohlcv', 'Stock daily bars'],
  ['stock_indicators', 'Technical indicators'],
  ['stock_signal_events', 'Signal events'],
  ['stock_factor_scores', 'Composite factor scores'],
  ['stock_predictions', 'Heuristic predictions'],
  ['stock_lightgbm_predictions', 'LightGBM predictions'],
  ['etf_bars', 'ETF daily bars'],
  ['etf_benchmark', 'ETF benchmark index'],
  ['etf_features', 'ETF feature snapshots'],
  ['etf_signal', 'ETF rotation signal'],
  ['stock_ledger', 'Stock ledger signal'],
  ['macro', 'Macro snapshots'],
]

function freshnessDomain(
  key: string,
  label: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    key,
    label,
    latest: '2026-10-30',
    expected: '2026-10-30',
    lag_sessions: 0,
    stale_after_sessions: 1,
    status: 'ok',
    reason_code: '',
    due_time: '03:00',
    due_at: '2026-10-31T03:00:00+08:00',
    beat_entry: 'generate-predictions-daily',
    detail: {},
    ...overrides,
  }
}

const healthyFreshness = {
  generated_at: '2026-10-30T16:00:00+08:00',
  as_of: '2026-10-30',
  domains: FRESHNESS_DOMAINS.map(([key, label]) => freshnessDomain(key, label)),
}

function renderDashboard(initialEntry = '/dashboard') {
  return render(
    <I18nProvider>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/dashboard" element={<DashboardPage />} />
        </Routes>
      </MemoryRouter>
    </I18nProvider>,
  )
}

// A fresh (<60s) cache entry is served without calling the loader at all, so a
// failure test that inherits the previous test's healthy summary would assert
// against a value it never asked for.
beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  Object.values(apiMocks).forEach((mock) => mock.mockReset())
  apiMocks.fetchDashboardData.mockResolvedValue({
    macroPhase: 'RECOVERY',
    predictionSignals: 12,
    alertTriggers: 3,
    completedBacktests: 21,
    avgBottomProbability: 0.22,
  })
  apiMocks.fetchSystemFreshness.mockResolvedValue(healthyFreshness)
  apiMocks.fetchEtfLatestSignal.mockResolvedValue(signalRow)
  apiMocks.fetchEtfSignalFreshness.mockResolvedValue(freshEtfFreshness)
  apiMocks.fetchEtfOpenPositions.mockResolvedValue([positionRow])
  apiMocks.fetchRecentSignals.mockResolvedValue([signalEvent])
  apiMocks.fetchStockPositions.mockResolvedValue([
    {
      id: 7, signal: 3, asset: 1, asset_symbol: "600519", asset_name: "Asset One",
      entry_date: "2026-09-01", exit_date: null, entry_price: "20.0000", exit_price: null,
      weight: 1, shares: 5000, pnl: null, return_pct: null, status: "OPEN", exit_reason: "",
      metadata: { live_mark: { date: "2026-09-02", price: 22, unrealized_return_pct: 0.1 } },
      created_at: "2026-09-01T09:00:00Z",
    },
  ])
})

describe('DashboardPage', () => {
  it('renders the stock model summary with today signals and an honest empty book', async () => {
    renderDashboard()

    const summary = await screen.findByText('Stock Model Summary')
    const card = summary.closest('.card') as HTMLElement
    expect(within(card).getByText('RECOVERY')).toBeInTheDocument()
    expect(within(card).getByText('12 today')).toBeInTheDocument()

    expect(await screen.findByText("Today's Signals")).toBeInTheDocument()
    expect(screen.getByText('600061')).toBeInTheDocument()
    expect(screen.getByText('Golden cross')).toBeInTheDocument()

    // The simulated ledger open legs render in the positions card.
    expect(screen.getByText('600519')).toBeInTheDocument()
  })

  it('renders the KPI cards as soon as the summary lands, without waiting for signals', async () => {
    apiMocks.fetchRecentSignals.mockReturnValue(new Promise(() => {}))
    renderDashboard()

    await waitFor(() => {
      expect(screen.getByText('RECOVERY')).toBeInTheDocument()
    })
    expect(screen.queryByText('Golden cross')).not.toBeInTheDocument()
  })
})

describe('DashboardPage freshness panel', () => {
  it('shows every domain, with ok / stale / missing / not_due / unknown all distinct', async () => {
    apiMocks.fetchSystemFreshness.mockResolvedValue({
      generated_at: '2026-10-30T16:00:00+08:00',
      as_of: '2026-10-30',
      domains: [
        freshnessDomain('stock_ohlcv', 'Stock daily bars'),
        freshnessDomain('stock_indicators', 'Technical indicators', {
          latest: '2026-10-28', lag_sessions: 2, stale_after_sessions: 2,
          status: 'stale', reason_code: 'indicator_lag',
        }),
        freshnessDomain('stock_signal_events', 'Signal events', {
          latest: null, status: 'missing', reason_code: 'missing_rows',
        }),
        freshnessDomain('stock_factor_scores', 'Composite factor scores', {
          latest: '2026-10-29', lag_sessions: 0, status: 'not_due',
        }),
        freshnessDomain('stock_predictions', 'Heuristic predictions', {
          latest: null, lag_sessions: null, status: 'unknown', reason_code: 'calendar_unknown',
        }),
        freshnessDomain('stock_lightgbm_predictions', 'LightGBM predictions'),
        freshnessDomain('etf_bars', 'ETF daily bars'),
        freshnessDomain('etf_benchmark', 'ETF benchmark index'),
        freshnessDomain('etf_features', 'ETF feature snapshots'),
        freshnessDomain('stock_ledger', 'Stock ledger signal'),
        freshnessDomain('etf_signal', 'ETF rotation signal', {
          latest: '2026-10-29', lag_sessions: 1, status: 'stale', reason_code: 'signal_lag',
          detail: {
            model_version: 'rule-v1:mom60-score',
            last_attempt: {
              date: '2026-10-30',
              signal_type: 'MONTHLY',
              outcome: 'REFUSED',
              reason_code: 'blind_cross_section',
              message: 'no candidate could be scored',
              created_at: '2026-10-30T11:45:00Z',
            },
          },
        }),
        freshnessDomain('macro', 'Macro snapshots', {
          lag_sessions: 12, stale_after_sessions: 45, status: 'ok',
          due_time: null, due_at: null, beat_entry: null,
          detail: { basis: 'natural_days' },
        }),
      ],
    })
    const { container } = renderDashboard()

    expect(await screen.findByText('Data Freshness')).toBeInTheDocument()
    // Every domain gets a card, including the healthy ones: "green" has to be
    // visible or it is indistinguishable from "not checking".
    expect(container.querySelectorAll('.freshness-panel .metric-card')).toHaveLength(12)

    const okCard = screen.getByText('Stock daily bars').closest('article')!
    expect(okCard).toHaveClass('fresh-ok')
    expect(within(okCard).getByText('2026-10-30')).toBeInTheDocument()

    const staleCard = screen.getByText('Technical indicators').closest('article')!
    expect(staleCard).toHaveClass('fresh-stale')
    expect(within(staleCard).getByText('trailing 2 session(s) · expected 2026-10-30')).toBeInTheDocument()
    expect(within(staleCard).getByText(/indicator_lag/)).toBeInTheDocument()
    expect(staleCard).not.toHaveClass('fresh-not-due')

    const missingCard = screen.getByText('Signal events').closest('article')!
    expect(missingCard).toHaveClass('fresh-missing')
    expect(within(missingCard).getByText('No data')).toBeInTheDocument()

    const notDueCard = screen.getByText('Composite factor scores').closest('article')!
    expect(notDueCard).toHaveClass('fresh-not-due')
    expect(within(notDueCard).getByText('Not due yet')).toBeInTheDocument()
    // The expected slot is its own detail line, not appended to the clamped detail
    // string, so the waiting card can say when the domain actually becomes late.
    expect(
      within(notDueCard).getByText(
        'expected by 03:00 (Asia/Shanghai) · beat entry generate-predictions-daily',
      ),
    ).toBeInTheDocument()

    const unknownCard = screen.getByText('Heuristic predictions').closest('article')!
    expect(unknownCard).toHaveClass('fresh-unknown')
    expect(within(unknownCard).getByText('Unknown')).toBeInTheDocument()

    // The failed signal attempt rides on the etf_signal card, the way the old
    // stand-alone banner reported it.
    const etfSignalCard = screen.getByText('ETF rotation signal').closest('article')!
    const attempt = within(etfSignalCard).getByText(/Last attempt · REFUSED · blind_cross_section/)
    expect(attempt).toHaveClass('metric-detail')
  })

  it('leaves the rest of the dashboard intact when the freshness report fails', async () => {
    apiMocks.fetchSystemFreshness.mockRejectedValue(
      new ApiRequestError('GET /api/v1/system/freshness/ failed: 404', 404),
    )
    renderDashboard()

    await waitFor(() => expect(screen.getByText('Failed to load the freshness report.')).toBeInTheDocument())
    // The stock summary is driven by its own resources.
    expect(await screen.findByText('RECOVERY')).toBeInTheDocument()
    expect(screen.getByText('Stock Model Summary')).toBeInTheDocument()
  })
})

describe('DashboardPage ETF summary', () => {
  it('renders the signal KPIs and the open positions', async () => {
    renderDashboard()

    const summary = await screen.findByText('ETF Rotation Summary')
    const summaryCard = summary.closest('.card') as HTMLElement
    expect(within(summaryCard).getByText('RULE')).toBeInTheDocument()
    expect(within(summaryCard).getByText('2026-10-20')).toBeInTheDocument()
    expect(within(summaryCard).getByText('34.00%')).toBeInTheDocument()
    expect(within(summaryCard).getByText('3.38%')).toBeInTheDocument()
    expect(apiMocks.fetchEtfLatestSignal).toHaveBeenCalled()
    expect(apiMocks.fetchEtfOpenPositions).toHaveBeenCalledWith(50)

    const positionsCard = await screen.findByText('Open Positions')
    const positions = positionsCard.closest('.card') as HTMLElement
    expect(within(positions).getByText('2026-10-21')).toBeInTheDocument()
    expect(within(positions).getByText('1.234')).toBeInTheDocument()
    expect(within(positions).getByText('40.00%')).toBeInTheDocument()
    // The daily ledger's mark is shown beside the entry price, not folded into it.
    expect(within(positions).getByText('1.3000')).toBeInTheDocument()
    expect(within(positions).getByText('541.20')).toBeInTheDocument()
  })

  it('falls back to the empty state when the latest signal endpoint has nothing to return', async () => {
    // /etf/signals/latest/ answers 404 and the fetcher resolves null, not throws.
    apiMocks.fetchEtfLatestSignal.mockResolvedValue(null)
    renderDashboard()

    expect(
      await screen.findByText('No rotation signal yet — the daily signal job has not produced one.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Selected ETFs and Weights')).not.toBeInTheDocument()
  })

  it('labels the data as-of date apart from the generated and updated timestamps', async () => {
    apiMocks.fetchEtfLatestSignal.mockResolvedValue({
      ...signalRow,
      created_at: '2026-10-21T02:00:00Z',
      updated_at: '2026-10-22T08:30:00Z',
    })
    renderDashboard()

    const summary = (await screen.findByText('ETF Rotation Summary')).closest('.card') as HTMLElement
    // Timestamps are shown in the browser's own zone, so the expectation formats them the
    // way the page does instead of hardcoding one machine's UTC offset.
    const generatedAt = new Date('2026-10-21T02:00:00Z').toLocaleString()
    const updatedAt = new Date('2026-10-22T08:30:00Z').toLocaleString()
    expect(generatedAt).not.toBe(updatedAt)

    // The as-of date stays the bare session; only the two write times are localised.
    expect(within(summary).getByText('Data as-of')).toBeInTheDocument()
    expect(within(summary).getByText('2026-10-20')).toBeInTheDocument()
    expect(within(summary).getByText('Generated at')).toBeInTheDocument()
    expect(within(summary).getByText(generatedAt)).toBeInTheDocument()
    expect(within(summary).getByText('Last updated')).toBeInTheDocument()
    expect(within(summary).getByText(updatedAt)).toBeInTheDocument()

    // lag 0 is not stale, so the card says nothing about freshness at all.
    expect(within(summary).queryByText(/trails the newest eligible feature snapshot/)).not.toBeInTheDocument()
  })

  it('falls back to a dash when the signal row carries no write timestamps', async () => {
    apiMocks.fetchEtfLatestSignal.mockResolvedValue({ ...signalRow, created_at: null, updated_at: undefined })
    renderDashboard()

    const summary = (await screen.findByText('ETF Rotation Summary')).closest('.card') as HTMLElement
    expect(within(summary).getAllByText('--')).toHaveLength(2)
    expect(within(summary).getByText('2026-10-20')).toBeInTheDocument()
  })

  it('shows the signal-to-snapshot lag as one detail line under the as-of date', async () => {
    apiMocks.fetchEtfSignalFreshness.mockResolvedValue(staleEtfFreshness)
    renderDashboard()

    const summary = (await screen.findByText('ETF Rotation Summary')).closest('.card') as HTMLElement
    const detail = await within(summary).findByText(/trails the newest eligible feature snapshot by 2 trading session/)
    expect(detail).toHaveClass('metric-detail')
    expect(detail.textContent).toContain('newest snapshot 2026-10-22')
  })

  it('shows the feed warning as a detail line even when the signal date is current', async () => {
    apiMocks.fetchEtfSignalFreshness.mockResolvedValue({
      ...freshEtfFreshness,
      feed_stale: {
        date: '2026-10-20',
        reason_code: 'benchmark_lag',
        message: 'The benchmark H00905.CSI is 1 session behind the newest ETF bar.',
        created_at: '2026-10-22T09:45:00Z',
      },
    })
    renderDashboard()

    const summary = (await screen.findByText('ETF Rotation Summary')).closest('.card') as HTMLElement
    const detail = await within(summary).findByText(/Data feed alert: benchmark or feature history is lagging/)
    expect(detail).toHaveClass('metric-detail')
    expect(detail.textContent).toContain('benchmark_lag')
    // is_stale is false in this payload: the two conditions are independent.
    expect(within(summary).queryByText(/it trails the newest eligible feature snapshot/)).not.toBeInTheDocument()
  })
})

const BACKEND_DOWN = 'The backend is not answering. Check that ./scripts/run_local_stack.sh is running (the SPA and the API are both on http://localhost:8000/).'
const LOAD_ERROR = 'Failed to load dashboard data.'

const degradedSummary = {
  macroPhase: 'N/A',
  predictionSignals: 0,
  alertTriggers: 0,
  completedBacktests: 0,
  avgBottomProbability: 0,
  degraded: true,
}

function metricCard(label: string) {
  return within(screen.getByText(label).closest('article')!)
}

// The retry backoff is real setTimeout, so the budget has to be driven rather than
// waited out. RTL's waitFor polls on those same timers and would never advance.
const flush = async (ms: number) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

describe('DashboardPage failure states', () => {
  beforeEach(() => {
    apiMocks.fetchDashboardData.mockResolvedValue({ ...degradedSummary, degraded: false })
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('renders N/A on the KPI cards when the summary endpoint degrades', async () => {
    // The old apiGetSafe path turned a failed summary into zeros, which read as a
    // real measurement: no backtests ever run, no bottom probability. N/A is the
    // honest answer, and it is the only thing separating the two on screen.
    apiMocks.fetchDashboardData.mockResolvedValue(degradedSummary)
    renderDashboard()
    await flush(0)

    expect(metricCard('Completed Backtests').getByText('N/A')).toBeInTheDocument()
    expect(metricCard('Completed Backtests').queryByText('0')).not.toBeInTheDocument()
    expect(metricCard('Avg Bottom Probability').getByText('N/A')).toBeInTheDocument()
    expect(metricCard('Avg Bottom Probability').queryByText('0.0%')).not.toBeInTheDocument()

    // Degradation is card-scoped. fetchDashboardData resolves rather than rejects,
    // so the summary renders and no banner is claimed.
    expect(screen.getByText('Stock Model Summary')).toBeInTheDocument()
    expect(screen.queryByText(LOAD_ERROR)).not.toBeInTheDocument()
    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
  })

  it('shows the backend-down banner when the signals read cannot reach the API', async () => {
    apiMocks.fetchRecentSignals.mockRejectedValue(new TypeError('Failed to fetch'))
    apiMocks.fetchDashboardData.mockResolvedValue(degradedSummary)
    renderDashboard()
    await flush(0)

    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
    expect(screen.queryByText(LOAD_ERROR)).not.toBeInTheDocument()

    await flush(20_000)

    expect(screen.getByText(BACKEND_DOWN)).toBeInTheDocument()
    expect(apiMocks.fetchRecentSignals).toHaveBeenCalledTimes(5)
  })

  it('keeps the generic load-error copy for a 4xx refusal', async () => {
    apiMocks.fetchRecentSignals.mockRejectedValue(
      new ApiRequestError('GET /api/v1/signals/recent/ failed: 404', 404),
    )
    renderDashboard()
    await flush(0)

    expect(screen.getByText(LOAD_ERROR)).toBeInTheDocument()
    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
  })
})
