import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { I18nProvider } from '../i18n'
import { ApiRequestError } from '../lib/api'
import { resetQueryCache } from '../lib/queryCache'
import { DashboardPage } from './DashboardPage'

const apiMocks = vi.hoisted(() => ({
  fetchDashboardData: vi.fn(),
  fetchDashboardStocks: vi.fn(),
  fetchSystemFreshness: vi.fn(),
  fetchEtfLatestSignal: vi.fn(),
  fetchEtfSignalFreshness: vi.fn(),
  fetchEtfOpenPositions: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchDashboardData: apiMocks.fetchDashboardData,
    fetchDashboardStocks: apiMocks.fetchDashboardStocks,
    fetchSystemFreshness: apiMocks.fetchSystemFreshness,
    fetchEtfLatestSignal: apiMocks.fetchEtfLatestSignal,
    fetchEtfSignalFreshness: apiMocks.fetchEtfSignalFreshness,
    fetchEtfOpenPositions: apiMocks.fetchEtfOpenPositions,
  }
})

const dashboardRow = {
  asset_id: 1,
  asset_symbol: '600061',
  asset_name: 'Sample Asset',
  date: '2026-04-24',
  candidate_rank: 1,
  candidate_rank_value: 0.358172,
  composite_score: 0.82,
  bottom_probability_score: 0.41,
  fundamental_score: 0.6,
  capital_flow_score: 0.52,
  technical_score: 0.57,
  pe_ttm_percentile_score: 0.3,
  pb_percentile_score: 0.25,
  roe_trend_score: 0.44,
  main_force_flow_score: 0.51,
  margin_flow_score: 0.32,
  technical_reversal_score: 0.55,
  current_close: 18.4,
  rsi: 55.2,
  macd: 0.18,
  bb_upper: 20.1,
  bb_lower: 16.2,
  sma_60: 17.8,
  heuristic_label: 'UP',
  heuristic_up_probability: 0.31,
  heuristic_confidence: 0.61,
  heuristic_trade_score: 1.21,
  heuristic_target_price: 20.4,
  heuristic_stop_loss_price: 17.2,
  heuristic_risk_reward_ratio: 1.63,
  heuristic_suggested: true,
  lightgbm_label: 'UP',
  lightgbm_up_probability: 0.358172,
  lightgbm_confidence: 0.66,
  lightgbm_trade_score: 1.42,
  lightgbm_target_price: 21.1,
  lightgbm_stop_loss_price: 17.1,
  lightgbm_risk_reward_ratio: 1.74,
  lightgbm_suggested: true,
  lstm_label: 'UP',
  lstm_up_probability: 0.71,
  lstm_confidence: 0.71,
  lstm_trade_score: 1.84,
  lstm_target_price: 21.8,
  lstm_stop_loss_price: 16.9,
  lstm_risk_reward_ratio: 2.08,
  lstm_suggested: true,
}

const secondDashboardRow = {
  ...dashboardRow,
  asset_id: 2,
  asset_symbol: '600099',
  asset_name: 'Zeta Asset',
  candidate_rank: 2,
  candidate_rank_value: 0.341111,
  lightgbm_trade_score: 2.2,
  lightgbm_up_probability: 0.341111,
  lightgbm_suggested: false,
  lstm_trade_score: 2.55,
  lstm_up_probability: 0.62,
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

function renderDashboard(initialEntry = '/') {
  return render(
    <I18nProvider>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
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
  apiMocks.fetchDashboardStocks.mockResolvedValue([dashboardRow])
  apiMocks.fetchSystemFreshness.mockResolvedValue(healthyFreshness)
  apiMocks.fetchEtfLatestSignal.mockResolvedValue(signalRow)
  apiMocks.fetchEtfSignalFreshness.mockResolvedValue(freshEtfFreshness)
  apiMocks.fetchEtfOpenPositions.mockResolvedValue([positionRow])
})

function cardByTitle(title: string): HTMLElement {
  const card = screen.getByText(title).closest('.card')
  if (!card) {
    throw new Error(`No .card rendered for "${title}"`)
  }
  return card as HTMLElement
}

function candidateTable(): HTMLElement {
  return within(cardByTitle('Filtered Candidates')).getByRole('table')
}

describe('DashboardPage', () => {
  it('hydrates dashboard filters and reminders from URL params', async () => {
    renderDashboard('/?prediction_source=lightgbm&horizon_days=7&candidate_mode=top_n&top_n=5&top_n_metric=up_prob_30d&up_threshold=0.45&trade_score_scope=independent&trade_score_threshold=1&max_positions=5&use_macro_context=true&source_run_id=84&source_run_name=Validation-lightgbm-2023-01-01-2024-12-31&reminder_holding_period_days=14&reminder_enable_stop_target_exit=true&reminder_capital_fraction_per_entry=0.2&reminder_initial_capital=200000.00&reminder_entry_weekdays=TUE,THU')

    await waitFor(() => {
      expect(apiMocks.fetchDashboardStocks).toHaveBeenCalledWith({
        predictionHorizon: 30,
        pageSize: 5,
        candidateFilters: {
          predictionSource: 'lightgbm',
          horizonDays: 7,
          upThreshold: 0.45,
          candidateMode: 'top_n',
          topN: 5,
          topNMetric: 'up_prob_30d',
          tradeScoreScope: 'independent',
          tradeScoreThreshold: 1,
          maxPositions: 5,
          useMacroContext: true,
        },
      })
    })

    expect(screen.getByText('Applied Backtest Reminder Fields')).toBeInTheDocument()
    expect(screen.getByText('#84 Validation-lightgbm-2023-01-01-2024-12-31')).toBeInTheDocument()
    expect(screen.getByText('TUE, THU')).toBeInTheDocument()
    expect(screen.queryByText('All Stocks Indicator Board')).not.toBeInTheDocument()
  })

  it('applies trade-score mode filters from the dashboard form', async () => {
    const user = userEvent.setup()
    renderDashboard()

    await waitFor(() => {
      expect(apiMocks.fetchDashboardStocks).toHaveBeenCalled()
    })

    apiMocks.fetchDashboardStocks.mockClear()

    await user.selectOptions(screen.getByLabelText('Candidate Selection Mode'), 'trade_score')

    expect(screen.queryByLabelText('Candidate Pool Size (Top N)')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Max Concurrent Positions')).toBeInTheDocument()

    await user.clear(screen.getByLabelText('Max Concurrent Positions'))
    await user.type(screen.getByLabelText('Max Concurrent Positions'), '6')
    await user.click(screen.getByRole('button', { name: 'Apply Dashboard Filters' }))

    await waitFor(() => {
      expect(apiMocks.fetchDashboardStocks).toHaveBeenLastCalledWith({
        predictionHorizon: 7,
        pageSize: 6,
        candidateFilters: {
          predictionSource: 'lightgbm',
          horizonDays: 7,
          upThreshold: 0.45,
          candidateMode: 'trade_score',
          topN: 8,
          topNMetric: 'up_prob_7d',
          tradeScoreScope: 'independent',
          tradeScoreThreshold: 1,
          maxPositions: 6,
          useMacroContext: true,
        },
      })
    })
  })

  it('renders only the selected prediction source columns', async () => {
    renderDashboard('/?prediction_source=lstm&horizon_days=7&candidate_mode=top_n&top_n=4&top_n_metric=up_prob_7d&up_threshold=0.45&trade_score_scope=independent&trade_score_threshold=1&max_positions=5&use_macro_context=true')

    await waitFor(() => expect(screen.getByText('Sample Asset')).toBeInTheDocument())
    const table = candidateTable()

    expect(within(table).getByRole('button', { name: 'LSTM' })).toBeInTheDocument()
    expect(within(table).queryByRole('button', { name: 'LightGBM' })).not.toBeInTheDocument()
    expect(within(table).queryByRole('button', { name: 'Heuristic' })).not.toBeInTheDocument()
    expect(screen.getByText('Filtered Candidates')).toBeInTheDocument()
  })

  it('renders the KPI cards as soon as the summary lands, without waiting for candidates', async () => {
    apiMocks.fetchDashboardStocks.mockReturnValue(new Promise(() => {}))
    renderDashboard()

    await waitFor(() => {
      expect(screen.getByText('RECOVERY')).toBeInTheDocument()
    })
    expect(screen.queryByText('Sample Asset')).not.toBeInTheDocument()
  })

  it('sorts the filtered candidate list from sortable headers', async () => {
    const user = userEvent.setup()
    apiMocks.fetchDashboardStocks.mockResolvedValue([dashboardRow, secondDashboardRow])
    renderDashboard()

    await waitFor(() => expect(screen.getByText('Zeta Asset')).toBeInTheDocument())
    const table = candidateTable()
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('600061')

    await user.click(within(table).getByRole('button', { name: 'Trade Score' }))

    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('600099')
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
    expect(container.querySelectorAll('.freshness-panel .metric-card')).toHaveLength(11)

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
    // The KPI cards and the candidates are driven by their own resources.
    expect(await screen.findByText('RECOVERY')).toBeInTheDocument()
    expect(await screen.findByText('Sample Asset')).toBeInTheDocument()
    expect(screen.queryByText('Filtered Candidates')).toBeInTheDocument()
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
    // so the candidates still render and no banner is claimed.
    expect(screen.getByText('Sample Asset')).toBeInTheDocument()
    expect(screen.queryByText(LOAD_ERROR)).not.toBeInTheDocument()
    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
  })

  it('shows the backend-down banner after the retry budget is spent', async () => {
    apiMocks.fetchDashboardData.mockResolvedValue(degradedSummary)
    apiMocks.fetchDashboardStocks.mockRejectedValue(new TypeError('Failed to fetch'))
    renderDashboard()
    await flush(0)

    // A page opened while Django is still starting must not accuse the backend of
    // being down on the first refused connection: it retries for ~15s first.
    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
    expect(screen.queryByText(LOAD_ERROR)).not.toBeInTheDocument()
    expect(metricCard('Suggested Setups').getByText('Loading...')).toBeInTheDocument()
    expect(apiMocks.fetchDashboardStocks).toHaveBeenCalledTimes(1)

    await flush(20_000)

    expect(screen.getByText(BACKEND_DOWN)).toBeInTheDocument()
    expect(apiMocks.fetchDashboardStocks).toHaveBeenCalledTimes(5)
    expect(apiMocks.fetchDashboardData).toHaveBeenCalledTimes(1)
    expect(metricCard('Completed Backtests').getByText('N/A')).toBeInTheDocument()
  })

  it('keeps the generic load-error copy for a 4xx refusal', async () => {
    // A 404 is the backend answering and refusing. Retrying it only delays the
    // error, and telling the reader to go start a stack that is already running
    // sends them after the wrong problem.
    apiMocks.fetchDashboardStocks.mockRejectedValue(
      new ApiRequestError('GET /api/v1/dashboard/stocks/ failed: 404', 404),
    )
    renderDashboard()
    await flush(0)

    expect(screen.getByText(LOAD_ERROR)).toBeInTheDocument()
    expect(screen.queryByText(BACKEND_DOWN)).not.toBeInTheDocument()
    expect(apiMocks.fetchDashboardStocks).toHaveBeenCalledTimes(1)
  })
})
