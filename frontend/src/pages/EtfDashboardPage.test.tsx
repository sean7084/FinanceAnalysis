import { render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { EtfDashboardPage } from './EtfDashboardPage'

const apiMocks = vi.hoisted(() => ({
  fetchEtfLatestSignal: vi.fn(),
  fetchEtfSignals: vi.fn(),
  fetchEtfClosedPositions: vi.fn(),
  fetchEtfBacktests: vi.fn(),
  fetchEtfComparisonCurve: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchEtfLatestSignal: apiMocks.fetchEtfLatestSignal,
    fetchEtfSignals: apiMocks.fetchEtfSignals,
    fetchEtfClosedPositions: apiMocks.fetchEtfClosedPositions,
    fetchEtfBacktests: apiMocks.fetchEtfBacktests,
    fetchEtfComparisonCurve: apiMocks.fetchEtfComparisonCurve,
  }
})

const signalRow = {
  id: 9001,
  date: '2026-10-20',
  signal_type: 'ROTATION',
  model_type: 'RULE',
  rankings: [
    { ts_code: '512890.SH', name: 'Bank ETF', score: 1.234567, rank: 1, category: 'FINANCIAL' },
  ],
  selected_etfs: [
    { ts_code: '512890.SH', name: 'Bank ETF', weight: 0.4, reason: 'momentum' },
    { ts_code: '510500.SH', name: 'CSI 500 ETF', weight: 0.26, reason: 'momentum' },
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

const closedPositionRow = {
  id: 442,
  signal: 8999,
  signal_date: '2026-10-10',
  etf: 13,
  etf_ts_code: '510500.SH',
  etf_name: 'CSI 500 ETF',
  entry_date: '2026-10-12',
  exit_date: '2026-10-20',
  entry_price: '2.0000',
  exit_price: '2.2410',
  weight: '0.3000',
  shares: 5000,
  pnl: 120.5,
  return_pct: 0.1205,
  status: 'CLOSED',
  exit_reason: 'DISPLACED_BY_SIGNAL',
  metadata: {},
  created_at: '2026-10-12T09:00:00Z',
}

const losingClosedPositionRow = {
  ...closedPositionRow,
  id: 443,
  etf: 14,
  etf_ts_code: '515980.SH',
  etf_name: 'Chip ETF',
  entry_date: '2026-10-13',
  entry_price: '1.0000',
  exit_price: '0.9795',
  pnl: -20.5,
  return_pct: -0.0205,
  created_at: '2026-10-13T09:00:00Z',
}

const backtestRow = {
  id: 82,
  name: 'grid-rule-monthly-p3-mom20-abs-score',
  status: 'COMPLETED',
  model_type: 'RULE',
  benchmark_code: 'H00905.CSI',
  alpha_vs_benchmark: '0.1821',
  start_date: '2024-01-01',
  end_date: '2026-10-20',
  parameters: {},
}

const comparisonPayload = {
  run: {
    id: 82,
    name: 'grid-rule-monthly-p3-mom20-abs-score',
    status: 'COMPLETED',
    start_date: '2024-01-01',
    end_date: '2026-10-20',
    initial_capital: 480000,
    benchmark_code: 'H00905.CSI',
  },
  series: [
    {
      key: 'selected_run',
      label: 'Strategy Equity',
      kind: 'backtest',
      total_return: 0.7756,
      max_drawdown: -0.19998,
      points: [
        { date: '2024-01-02', value: 480000, drawdown: 0 },
        { date: '2024-01-03', value: 492000, drawdown: 0 },
      ],
    },
    {
      key: 'h00905_csi',
      label: 'CSI 500 Total Return (H00905.CSI)',
      kind: 'benchmark',
      total_return: 0.3268,
      max_drawdown: -0.2472,
      points: [
        { date: '2024-01-02', value: 480000, drawdown: 0 },
        { date: '2024-01-03', value: 486000, drawdown: -0.0041 },
      ],
    },
  ],
  compare_target: null,
  available_series_keys: ['selected_run', 'h00905_csi'],
  message: null,
}

function renderPage() {
  return render(
    <I18nProvider>
      <EtfDashboardPage />
    </I18nProvider>,
  )
}

async function cardByTitle(title: string): Promise<HTMLElement> {
  const heading = await screen.findByRole('heading', { name: title })
  const card = heading.closest('.card')
  if (!card) {
    throw new Error(`No .card rendered for "${title}"`)
  }
  return card as HTMLElement
}

describe('EtfDashboardPage', () => {
  beforeEach(() => {
    localStorage.setItem('finance_locale', 'en-US')
    resetQueryCache()
    Object.values(apiMocks).forEach((mock) => mock.mockReset())
    apiMocks.fetchEtfLatestSignal.mockResolvedValue(signalRow)
    apiMocks.fetchEtfSignals.mockResolvedValue([signalRow])
    apiMocks.fetchEtfClosedPositions.mockResolvedValue([closedPositionRow, losingClosedPositionRow])
    apiMocks.fetchEtfBacktests.mockResolvedValue({ count: 1, next: null, previous: null, results: [backtestRow] })
    apiMocks.fetchEtfComparisonCurve.mockResolvedValue(comparisonPayload)
  })

  it('renders the selected ETFs and the full ranking', async () => {
    renderPage()

    const selectionCard = await cardByTitle("Today's Selection and Ranking")
    const [selectedTable, rankingTable] = within(selectionCard).getAllByRole('table')
    expect(within(selectedTable).getByText('Bank ETF')).toBeInTheDocument()
    expect(within(selectedTable).getByText('40.00%')).toBeInTheDocument()
    expect(within(rankingTable).getByText('1.2346')).toBeInTheDocument()
  })

  it('builds the live ledger from closed legs and recent signals', async () => {
    renderPage()

    const ledger = await cardByTitle('Live Simulated Ledger')
    expect(within(ledger).getByText('100.00')).toBeInTheDocument()
    expect(within(ledger).getByText('50.00%')).toBeInTheDocument()
    expect(within(ledger).getByText('120.50')).toBeInTheDocument()
    expect(within(ledger).getByText('-20.50')).toBeInTheDocument()
    expect(apiMocks.fetchEtfSignals).toHaveBeenCalledWith(10)
    expect(apiMocks.fetchEtfClosedPositions).toHaveBeenCalledWith(20)
  })

  it('renders -- for realised pnl when no closed row carries a share count', async () => {
    apiMocks.fetchEtfClosedPositions.mockResolvedValue([
      { ...closedPositionRow, pnl: null },
      { ...losingClosedPositionRow, pnl: null },
    ])
    renderPage()

    const ledger = await cardByTitle('Live Simulated Ledger')
    expect(within(ledger).getAllByText('--').length).toBeGreaterThanOrEqual(3)
    expect(within(ledger).queryByText('0.00')).not.toBeInTheDocument()
  })

  it('plots the alpha-leading run against its benchmark without a click', async () => {
    renderPage()

    await waitFor(() => {
      expect(apiMocks.fetchEtfComparisonCurve).toHaveBeenCalledWith(82)
    })
    expect(apiMocks.fetchEtfBacktests).toHaveBeenCalledWith({ limit: 5, sort: 'alpha' })

    const comparisonCard = await cardByTitle('Strategy versus Benchmark')
    expect(within(comparisonCard).getAllByText('Strategy Equity').length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: /18\.21%/ })).toBeInTheDocument()
  })

  it('falls back to the empty state when the latest signal endpoint has nothing to return', async () => {
    apiMocks.fetchEtfLatestSignal.mockResolvedValue(null)
    renderPage()

    expect(
      await screen.findByText('No rotation signal yet — the daily signal job has not produced one.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Selected ETFs and Weights')).not.toBeInTheDocument()
  })
})
