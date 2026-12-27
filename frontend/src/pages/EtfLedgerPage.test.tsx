import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { EtfLedgerPage } from './EtfLedgerPage'

const apiMocks = vi.hoisted(() => ({
  fetchEtfReplayConfig: vi.fn(),
  fetchEtfLiveEquityCurve: vi.fn(),
  fetchEtfClosedPositions: vi.fn(),
  fetchEtfBacktests: vi.fn(),
  fetchEtfBacktest: vi.fn(),
  fetchEtfComparisonCurve: vi.fn(),
  fetchEtfYearlyReturns: vi.fn(),
  createEtfBacktest: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchEtfReplayConfig: apiMocks.fetchEtfReplayConfig,
    fetchEtfLiveEquityCurve: apiMocks.fetchEtfLiveEquityCurve,
    fetchEtfClosedPositions: apiMocks.fetchEtfClosedPositions,
    fetchEtfBacktests: apiMocks.fetchEtfBacktests,
    fetchEtfBacktest: apiMocks.fetchEtfBacktest,
    fetchEtfComparisonCurve: apiMocks.fetchEtfComparisonCurve,
    fetchEtfYearlyReturns: apiMocks.fetchEtfYearlyReturns,
    createEtfBacktest: apiMocks.createEtfBacktest,
  }
})

const replayConfig = {
  asset: 'etf',
  preset_source: { kind: 'live_signal', signal_id: 29, date: '2026-12-18', signal_type: 'MONTHLY', model_type: 'RULE' },
  preset_parameters: {
    rebalance_frequency: 'MONTHLY', max_positions: 3, momentum_lookback: 60,
    absolute_momentum_filter: true, weighting: 'score', defensive_asset: '511880.SH',
    dedup_track_index: true, max_per_category: 2, model_type: 'RULE',
  },
  defaults: { initial_capital: 400000, start_date: '2026-01-01', end_date: '2026-10-23' },
  benchmark_code: 'H00905.CSI',
  default_run_id: 55,
  date_contract_floor: '2021-01-13',
  live_capital_base: 1000000,
  message: null,
}

const openPosition = {
  id: 1, signal: null, signal_date: null, etf: 1, etf_ts_code: '159887.SZ', etf_name: 'ETF One',
  entry_date: '2026-12-18', exit_date: null, entry_price: '1.4600', exit_price: null,
  weight: 0.2, shares: 148200, pnl: null, return_pct: null, status: 'OPEN', exit_reason: '',
  metadata: { live_mark: { price: 1.455, unrealized_return_pct: -0.007 } },
  created_at: '2026-12-18T09:00:00Z',
}

const closedPosition = {
  ...openPosition, id: 9, etf_ts_code: '510300.SH', etf_name: 'ETF Closed',
  entry_date: '2026-11-02', exit_date: '2026-11-20', exit_price: '2.1000',
  status: 'CLOSED', exit_reason: 'DISPLACED_BY_SIGNAL', pnl: 90.0, return_pct: 0.09,
  metadata: {},
}

const liveStats = {
  closed_count: 20, open_count: 3, win_rate: 0.45, mean_return: 0.02,
  realised_pnl: 5719.04, open_market_value: 872273, open_unrealised_pnl: -11626.09,
  equity_end: 994092.95, total_return: -0.0059, annualized_return: null, max_drawdown: 0.048,
  sharpe_ratio: null, alpha_annualized: null, beta: null, benchmark_return: -0.047,
  excess_return: 0.041, total_fees: 4737.45, cash_end: 121819.95, deployed_pct: 0.877,
  unpriced_legs: 0,
}

const livePayload = {
  book: { asset: 'etf', scope: 'production', inception: '2026-10-23', end_date: '2026-12-22', capital_base: 1000000, unpriced_legs: 0 },
  series: [
    { key: 'selected_run', label: 'Live book', kind: 'backtest', points: [{ date: '2026-10-23', value: 999995, drawdown: 0 }, { date: '2026-10-26', value: 1000085, drawdown: 0 }], total_return: -0.0059, max_drawdown: -0.048 },
    { key: 'h00905_csi', label: 'Benchmark H00905.CSI', kind: 'benchmark', points: [{ date: '2026-10-23', value: 1000000, drawdown: 0 }, { date: '2026-10-26', value: 990000, drawdown: -0.01 }], total_return: -0.047, max_drawdown: -0.06 },
  ],
  available_series_keys: ['selected_run', 'h00905_csi'],
  compare_target: null,
  message: null,
  yearly: [{ year: 2026, start_date: '2026-10-23', end_date: '2026-12-22', book_return: -0.0059, benchmark_return: -0.047, excess: 0.041, partial: true }],
  stats: liveStats,
  open_positions: [openPosition],
}

function makeRun(overrides: Record<string, unknown> = {}) {
  return {
    id: 55, name: 'sim-replay-etf-2026-01-01-2026-10-23', status: 'COMPLETED',
    pending_control_action: '', task_state: '', task_age_seconds: null, has_stale_task_owner: false,
    start_date: '2026-01-01', end_date: '2026-10-23', rebalance_frequency: 'MONTHLY',
    max_positions: 3, momentum_lookback: 60, defensive_asset: '511880.SH', absolute_momentum_filter: true,
    weighting: 'score', initial_capital: 400000, commission_rate: 0.0003, min_commission: 5,
    slippage: 0.001, liquidity_floor_multiple: 10, model_type: 'RULE', walk_forward_steps: 0,
    benchmark_code: 'H00905.CSI', total_return: 0.12, annualized_return: 0.2, max_drawdown: 0.1,
    sharpe_ratio: 1.2, calmar_ratio: 2, win_rate: 0.55, turnover_annual: 3, alpha_vs_benchmark: 0.06,
    beta_vs_benchmark: 0.8, information_ratio: 0.5, benchmark_return: 0.05, total_fees: 100,
    equity_curve: [], trade_log: [], parameters: {},
    report: {
      closed_trades: [{
        ts_code: '510300.SH', name: 'ETF A', entry_date: '2026-01-05', exit_date: '2026-02-02',
        pnl: 1200, return_pct: 0.05, holding_sessions: 18,
      }],
    },
    error_message: '', started_at: null, completed_at: null, created_at: '', updated_at: '',
    ...overrides,
  }
}

const comparisonPayload = {
  run: {
    id: 55, name: 'sim-replay-etf-2026-01-01-2026-10-23', status: 'COMPLETED',
    start_date: '2026-01-01', end_date: '2026-10-23', initial_capital: 400000,
    model_type: 'RULE', benchmark_code: 'H00905.CSI',
  },
  series: [{
    key: 'selected_run', label: '#55 sim', kind: 'backtest',
    points: [{ date: '2026-01-05', value: 400000, drawdown: 0 }],
    total_return: 0.12, max_drawdown: -0.1,
  }],
  compare_target: null,
  available_series_keys: ['selected_run'],
  message: null,
}

const yearlyPayload = {
  run_id: 55,
  window: { start: '2026-01-01', end: '2026-10-23' },
  benchmark_code: 'H00905.CSI',
  yearly: [{
    year: 2026, start_date: '2026-01-01', end_date: '2026-10-23',
    book_return: 0.12, benchmark_return: 0.05, excess: 0.07, partial: true,
  }],
  message: null,
}

function renderPage() {
  return render(
    <I18nProvider>
      <MemoryRouter>
        <EtfLedgerPage />
      </MemoryRouter>
    </I18nProvider>,
  )
}

describe('EtfLedgerPage', () => {
  beforeEach(() => {
    localStorage.setItem('finance_locale', 'en-US')
    resetQueryCache()
    Object.values(apiMocks).forEach((mock) => mock.mockReset())
    apiMocks.fetchEtfReplayConfig.mockResolvedValue(replayConfig)
    apiMocks.fetchEtfLiveEquityCurve.mockResolvedValue(livePayload)
    apiMocks.fetchEtfClosedPositions.mockResolvedValue([closedPosition])
    apiMocks.fetchEtfBacktests.mockResolvedValue({ count: 1, next: null, previous: null, results: [makeRun()] })
    apiMocks.fetchEtfBacktest.mockResolvedValue(makeRun())
    apiMocks.fetchEtfComparisonCurve.mockResolvedValue(comparisonPayload)
    apiMocks.fetchEtfYearlyReturns.mockResolvedValue(yearlyPayload)
  })

  it('opens with the replay form defaults from the replay config', async () => {
    renderPage()

    const capital = await screen.findByLabelText('Replay capital') as HTMLInputElement
    await waitFor(() => expect(capital.value).toBe('400000'))
    expect((screen.getByLabelText('Start date') as HTMLInputElement).value).toBe('2026-01-01')
    expect((screen.getByLabelText('End date') as HTMLInputElement).value).toBe('2026-10-23')
    expect(screen.getByText('Backtest caliber · contains in-sample components')).toBeInTheDocument()
    expect(screen.getByText('Out-of-sample · forward ledger')).toBeInTheDocument()
  })

  it('submits a replay run with the preset and the edited capital and follows it', async () => {
    const user = userEvent.setup()
    apiMocks.createEtfBacktest.mockResolvedValue(makeRun({ id: 77, status: 'PENDING' }))
    apiMocks.fetchEtfBacktest.mockImplementation(async (id: number) => (
      id === 77 ? makeRun({ id: 77, status: 'PENDING' }) : makeRun()
    ))
    renderPage()

    const capital = await screen.findByLabelText('Replay capital') as HTMLInputElement
    await waitFor(() => expect(capital.value).toBe('400000'))
    await user.clear(capital)
    await user.type(capital, '500000')
    await user.click(screen.getByRole('button', { name: 'Recompute' }))

    await waitFor(() => expect(apiMocks.createEtfBacktest).toHaveBeenCalledTimes(1))
    const payload = apiMocks.createEtfBacktest.mock.calls[0][0]
    expect(payload).toMatchObject({
      name: 'sim-replay-etf-2026-01-01-2026-10-23',
      start_date: '2026-01-01',
      end_date: '2026-10-23',
      rebalance_frequency: 'MONTHLY',
      max_positions: 3,
      momentum_lookback: 60,
      absolute_momentum_filter: true,
      weighting: 'score',
      defensive_asset: '511880.SH',
      initial_capital: 500000,
      model_type: 'RULE',
    })
    await waitFor(() => expect(apiMocks.fetchEtfBacktest).toHaveBeenCalledWith(77))
    expect(await screen.findByText(/in flight, progress refreshes/)).toBeInTheDocument()
  })

  it('renders the completed replay metrics, curve, yearly table and trades', async () => {
    renderPage()

    expect(await screen.findByText('ETF A')).toBeInTheDocument()
    // Both the replay table and the live table can show a partial-year chip.
    expect(screen.getAllByText('YTD · partial year').length).toBeGreaterThan(0)
    expect(screen.getAllByText('12.00%').length).toBeGreaterThan(0)
    expect(await screen.findByText('1200.00')).toBeInTheDocument()
    await waitFor(() => expect(apiMocks.fetchEtfComparisonCurve).toHaveBeenCalledWith(55))
    expect(apiMocks.fetchEtfYearlyReturns).toHaveBeenCalledWith(55)
  })

  it('renders the live forward ledger stats, yearly table and open positions', async () => {
    renderPage()

    expect(await screen.findByText('Live forward ledger')).toBeInTheDocument()
    expect(await screen.findByText('994092.95')).toBeInTheDocument()
    expect(screen.getByText('ETF One')).toBeInTheDocument()
    expect(screen.getByText('159887.SZ')).toBeInTheDocument()
    expect(screen.getByText('ETF Closed')).toBeInTheDocument()
    expect(screen.getAllByText('YTD · partial year').length).toBeGreaterThan(0)
    expect(apiMocks.fetchEtfClosedPositions).toHaveBeenCalledWith(20)
  })

  it('shows the honest empty state when the live book has no positions', async () => {
    apiMocks.fetchEtfLiveEquityCurve.mockResolvedValue({
      book: { asset: 'etf', scope: 'production', inception: null, end_date: null, capital_base: 1000000, unpriced_legs: 0 },
      series: [],
      available_series_keys: [],
      compare_target: null,
      message: 'No live ETF positions yet.',
      yearly: [],
      stats: {
        ...liveStats, closed_count: 0, open_count: 0, win_rate: null, mean_return: null,
        realised_pnl: null, open_market_value: null, open_unrealised_pnl: null, equity_end: null,
        total_return: null, max_drawdown: null, benchmark_return: null, excess_return: null,
        total_fees: null, cash_end: null, deployed_pct: null,
      },
      open_positions: [],
    })
    renderPage()

    expect(await screen.findByText('No live ETF positions yet.')).toBeInTheDocument()
  })
})
