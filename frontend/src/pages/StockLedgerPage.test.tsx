import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { StockLedgerPage } from './StockLedgerPage'

const apiMocks = vi.hoisted(() => ({
  fetchStockReplayConfig: vi.fn(),
  fetchStockLiveEquityCurve: vi.fn(),
  fetchStockPositions: vi.fn(),
  fetchBacktestRuns: vi.fn(),
  fetchBacktestRun: vi.fn(),
  fetchBacktestComparisonCurve: vi.fn(),
  fetchBacktestYearlyReturns: vi.fn(),
  fetchBacktestTrades: vi.fn(),
  createBacktestRun: vi.fn(),
  fetchStockLedgerConfig: vi.fn(),
  saveStockLedgerConfig: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchStockReplayConfig: apiMocks.fetchStockReplayConfig,
    fetchStockLiveEquityCurve: apiMocks.fetchStockLiveEquityCurve,
    fetchStockPositions: apiMocks.fetchStockPositions,
    fetchBacktestRuns: apiMocks.fetchBacktestRuns,
    fetchBacktestRun: apiMocks.fetchBacktestRun,
    fetchBacktestComparisonCurve: apiMocks.fetchBacktestComparisonCurve,
    fetchBacktestYearlyReturns: apiMocks.fetchBacktestYearlyReturns,
    fetchBacktestTrades: apiMocks.fetchBacktestTrades,
    createBacktestRun: apiMocks.createBacktestRun,
    fetchStockLedgerConfig: apiMocks.fetchStockLedgerConfig,
    saveStockLedgerConfig: apiMocks.saveStockLedgerConfig,
  }
})

const presetParameters = {
  top_n: 5, horizon_days: 7, up_threshold: 0.45,
  lightgbm_model_artifact_id: 47, execution_model: 'next_day_open',
}

const stockReplayConfig = {
  asset: 'stock',
  preset_source: { kind: 'backtest_run', run_id: 1587, name: 'anchor', status: 'COMPLETED' },
  preset_parameters: presetParameters,
  defaults: { initial_capital: 400000, start_date: '2026-01-01', end_date: '2026-10-23' },
  benchmark_code: '000905.SH',
  default_run_id: 88,
  date_contract_floor: '2018-01-02',
  live_capital_base: 400000,
  message: null,
}

const ledgerConfig = {
  driver: 'LIGHTGBM',
  horizon_days: 7,
  rank_metric: 'UP_PROBABILITY',
  top_n: 10,
  min_up_probability: 0.5,
  max_positions: 5,
  capital_base: 400000,
  exit_mode: 'DISPLACED_BY_SIGNAL',
  holding_period_days: 20,
  stop_loss_pct: null,
  take_profit_pct: null,
  enable_stop_target_exit: false,
  commission_rate_per_mille: 0.1,
  commission_min: 5,
  stamp_duty_rate_per_mille: 0.5,
  transfer_fee_rate_per_mille: 0.01,
  revision: 3,
  updated_at: '2026-12-16T00:00:00Z',
}

const stockStats = {
  closed_count: 0, open_count: 0, win_rate: null, mean_return: null, realised_pnl: null,
  open_market_value: null, open_unrealised_pnl: null, equity_end: null, total_return: null,
  annualized_return: null, max_drawdown: null, sharpe_ratio: null, alpha_annualized: null,
  beta: null, benchmark_return: null, excess_return: null, total_fees: null, cash_end: null,
  deployed_pct: null, unpriced_legs: 0,
}

function makeStockLivePayload(overrides: Record<string, unknown> = {}) {
  return {
    book: { asset: 'stock', scope: 'live', inception: null, end_date: null, capital_base: 400000, unpriced_legs: 0 },
    series: [],
    available_series_keys: [],
    compare_target: null,
    message: 'No live stock positions yet.',
    yearly: [],
    stats: stockStats,
    open_positions: [],
    ...overrides,
  }
}

function makeStockRun(overrides: Record<string, unknown> = {}) {
  return {
    id: 88, name: 'sim-replay-stock-2026-01-01-2026-10-23', strategy_type: 'PREDICTION_THRESHOLD',
    status: 'COMPLETED', pending_control_action: '', task_state: '', task_age_seconds: null,
    has_stale_task_owner: false, start_date: '2026-01-01', end_date: '2026-10-23',
    initial_capital: 400000, final_value: 448000, total_return: 0.12, annualized_return: 0.2,
    max_drawdown: 0.1, sharpe_ratio: 1.1, win_rate: 0.55, total_trades: 40, winning_trades: 22,
    parameters: {}, report: { equity_curve: [] }, error_message: '',
    started_at: null, completed_at: null, created_at: '', ...overrides,
  }
}

const tradeRow = {
  id: 1, asset_symbol: '600519', asset_name: 'Asset One', trade_date: '2026-02-02',
  side: 'BUY', quantity: 100, price: 20, fee: 5, slippage: 0, amount: 2000, pnl: 0,
  signal_payload: {},
}

const stockYearlyPayload = {
  run_id: 88,
  window: { start: '2026-01-01', end: '2026-10-23' },
  benchmark_code: '000905.SH',
  yearly: [{
    year: 2026, start_date: '2026-01-01', end_date: '2026-10-23',
    book_return: 0.12, benchmark_return: 0.05, excess: 0.07, partial: true,
  }],
  message: null,
}

const stockComparisonPayload = {
  run: {
    id: 88, name: 'sim-replay-stock-2026-01-01-2026-10-23', status: 'COMPLETED',
    start_date: '2026-01-01', end_date: '2026-10-23', initial_capital: 400000,
    prediction_source: 'lightgbm',
  },
  series: [{
    key: 'selected_run', label: '#88 sim', kind: 'backtest',
    points: [{ date: '2026-01-05', value: 400000, drawdown: 0 }],
    total_return: 0.12, max_drawdown: -0.1,
  }],
  compare_target: null,
  available_series_keys: ['selected_run'],
  message: null,
}

function renderPage() {
  return render(
    <I18nProvider>
      <MemoryRouter>
        <StockLedgerPage />
      </MemoryRouter>
    </I18nProvider>,
  )
}

describe('StockLedgerPage', () => {
  beforeEach(() => {
    localStorage.setItem('finance_locale', 'en-US')
    resetQueryCache()
    Object.values(apiMocks).forEach((mock) => mock.mockReset())
    apiMocks.fetchStockReplayConfig.mockResolvedValue(stockReplayConfig)
    apiMocks.fetchStockLiveEquityCurve.mockResolvedValue(makeStockLivePayload())
    apiMocks.fetchStockPositions.mockResolvedValue([])
    apiMocks.fetchBacktestRuns.mockResolvedValue([makeStockRun()])
    apiMocks.fetchBacktestRun.mockResolvedValue(makeStockRun())
    apiMocks.fetchBacktestComparisonCurve.mockResolvedValue(stockComparisonPayload)
    apiMocks.fetchBacktestYearlyReturns.mockResolvedValue(stockYearlyPayload)
    apiMocks.fetchBacktestTrades.mockResolvedValue([tradeRow])
    apiMocks.fetchStockLedgerConfig.mockResolvedValue(ledgerConfig)
    apiMocks.saveStockLedgerConfig.mockReset()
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

  it('submits a replay run with a string capital and the cloned preset, then follows it', async () => {
    const user = userEvent.setup()
    apiMocks.createBacktestRun.mockResolvedValue(makeStockRun({ id: 99, status: 'PENDING' }))
    apiMocks.fetchBacktestRun.mockImplementation(async (id: number) => (
      id === 99 ? makeStockRun({ id: 99, status: 'PENDING' }) : makeStockRun()
    ))
    renderPage()

    const capital = await screen.findByLabelText('Replay capital') as HTMLInputElement
    await waitFor(() => expect(capital.value).toBe('400000'))
    await user.clear(capital)
    await user.type(capital, '500000')
    await user.click(screen.getByRole('button', { name: 'Recompute' }))

    await waitFor(() => expect(apiMocks.createBacktestRun).toHaveBeenCalledTimes(1))
    const payload = apiMocks.createBacktestRun.mock.calls[0][0]
    expect(payload).toMatchObject({
      name: 'sim-replay-stock-2026-01-01-2026-10-23',
      strategy_type: 'PREDICTION_THRESHOLD',
      start_date: '2026-01-01',
      end_date: '2026-10-23',
      initial_capital: '500000',
    })
    expect(payload.parameters).toEqual(presetParameters)
    await waitFor(() => expect(apiMocks.fetchBacktestRun).toHaveBeenCalledWith(99))
    expect(await screen.findByText(/in flight, progress refreshes/)).toBeInTheDocument()
  })

  it('renders the completed replay metrics, yearly table and trades', async () => {
    renderPage()

    expect(await screen.findByText('Asset One')).toBeInTheDocument()
    // Both the replay table and the live table can show a partial-year chip.
    expect(screen.getAllByText('YTD · partial year').length).toBeGreaterThan(0)
    expect(screen.getAllByText('12.00%').length).toBeGreaterThan(0)
    await waitFor(() => expect(apiMocks.fetchBacktestTrades).toHaveBeenCalledWith(88))
    expect(apiMocks.fetchBacktestYearlyReturns).toHaveBeenCalledWith(88)
  })

  it('shows the honest empty state for the live book when no stock position exists', async () => {
    renderPage()

    expect(await screen.findByText('Live forward ledger')).toBeInTheDocument()
    expect(await screen.findByText('No live stock positions yet.')).toBeInTheDocument()
  })

  it('renders the migrated ledger config card and saves it with the current revision', async () => {
    const user = userEvent.setup()
    apiMocks.saveStockLedgerConfig.mockResolvedValue({ ...ledgerConfig, revision: 4 })
    renderPage()

    const topN = await screen.findByLabelText('Candidate pool (top N)') as HTMLInputElement
    expect(topN.value).toBe('10')
    expect((screen.getByLabelText('Max positions') as HTMLInputElement).value).toBe('5')
    await user.clear(topN)
    await user.type(topN, '8')
    await user.click(screen.getByRole('button', { name: 'Save config' }))

    await waitFor(() => expect(apiMocks.saveStockLedgerConfig).toHaveBeenCalledTimes(1))
    const payload = apiMocks.saveStockLedgerConfig.mock.calls[0][0]
    expect(payload.top_n).toBe(8)
    expect(payload.revision).toBe(3)
    expect(await screen.findByText('Config saved.')).toBeInTheDocument()
  })

  it('surfaces a 409 conflict instead of silently clobbering the stored row', async () => {
    const user = userEvent.setup()
    apiMocks.saveStockLedgerConfig.mockRejectedValue({ status: 409 })
    renderPage()

    await screen.findByLabelText('Candidate pool (top N)')
    await user.click(screen.getByRole('button', { name: 'Save config' }))

    expect(
      await screen.findByText('Config was changed in another tab; reloaded the stored values.'),
    ).toBeInTheDocument()
  })
})
