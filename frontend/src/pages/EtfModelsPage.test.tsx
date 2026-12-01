import { render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { EtfModelsPage } from './EtfModelsPage'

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

// Realised history only exists because the ledger closed a leg. The two rows below
// straddle break-even so the win-rate assertion cannot pass on a hardcoded 100%.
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
  metadata: { exit: { displacing_signal: 9001 } },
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

// The shape the backend returns for a row that predates the recompute path: the
// strategy curve plus its benchmark, rescaled to the opening equity.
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
      <EtfModelsPage />
    </I18nProvider>,
  )
}

// 'Bank ETF', '40.00%' and the signal date each appear in more than one card, and
// `getByText` throws on an ambiguous match, so every assertion is scoped to the
// card that owns it. A card is a `.card` whose leading child is its `h3`.
async function cardByTitle(title: string): Promise<HTMLElement> {
  const heading = await screen.findByRole('heading', { name: title })
  const card = heading.closest('.card')
  if (!card) {
    throw new Error(`No .card rendered for "${title}"`)
  }
  return card as HTMLElement
}

// Several knobs share a value ('2' is both `max_per_category` and the excluded count), so
// a parameter is read off its own row rather than searched for anywhere in the card.
function paramValue(card: HTMLElement, label: string): string {
  const cell = within(card).getByText(label)
  const tr = cell.closest('tr')
  if (!tr) {
    throw new Error(`No row rendered for parameter "${label}"`)
  }
  const value = within(tr as HTMLElement).getAllByRole('cell')[1]
  return (value?.textContent ?? '').trim()
}

describe('EtfModelsPage', () => {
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

  it('renders the selected ETFs and the full ranking with fractional metrics converted', async () => {
    renderPage()

    const selectionCard = await cardByTitle("Today's Selection and Ranking")
    // Selected ETFs renders first, the full ranking second.
    const [selectedTable, rankingTable] = within(selectionCard).getAllByRole('table')
    expect(within(selectedTable).getByText('Bank ETF')).toBeInTheDocument()
    expect(within(selectedTable).getByText('40.00%')).toBeInTheDocument()
    expect(within(selectedTable).getByText('26.00%')).toBeInTheDocument()
    expect(within(rankingTable).getByText('1.2346')).toBeInTheDocument()
  })

  it('builds the live ledger from closed legs and recent signals', async () => {
    renderPage()

    const ledger = await cardByTitle('Live Simulated Ledger')
    // +120.50 and -20.50 net to 100.00, one winner out of two.
    expect(within(ledger).getByText('100.00')).toBeInTheDocument()
    expect(within(ledger).getByText('50.00%')).toBeInTheDocument()
    expect(within(ledger).getByText('120.50')).toBeInTheDocument()
    expect(within(ledger).getByText('-20.50')).toBeInTheDocument()
    expect(within(ledger).getAllByText('DISPLACED_BY_SIGNAL')).toHaveLength(2)
    // Recent-signal history is the same DTO the signal card uses.
    expect(within(ledger).getByText('ROTATION')).toBeInTheDocument()
    expect(apiMocks.fetchEtfSignals).toHaveBeenCalledWith(10)
    expect(apiMocks.fetchEtfClosedPositions).toHaveBeenCalledWith(20)
  })

  it('renders -- for realised pnl when no closed row carries a share count', async () => {
    // A leg booked without shares closes with a price return and no yuan pnl. Summing it
    // as 0.00 would report a loss that never happened, which is the failure this pins.
    apiMocks.fetchEtfClosedPositions.mockResolvedValue([
      { ...closedPositionRow, pnl: null },
      { ...losingClosedPositionRow, pnl: null },
    ])
    renderPage()

    const ledger = await cardByTitle('Live Simulated Ledger')
    // The summary card and both per-row pnl cells fall back to the placeholder.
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
    // Both series arrive in one payload, so the summary cards and the two lines
    // are driven by the same list; recharts' legend may or may not render in jsdom.
    expect(within(comparisonCard).getAllByText('Strategy Equity').length).toBeGreaterThan(0)
    expect(within(comparisonCard).getAllByText('CSI 500 Total Return (H00905.CSI)').length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: /18\.21%/ })).toBeInTheDocument()
  })

  it('falls back to the empty state when the latest signal endpoint has nothing to return', async () => {
    // /etf/signals/latest/ answers 404 and the fetcher resolves null, not throws.
    apiMocks.fetchEtfLatestSignal.mockResolvedValue(null)
    renderPage()

    expect(
      await screen.findByText('No rotation signal yet — the daily signal job has not produced one.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Selected ETFs and Weights')).not.toBeInTheDocument()
  })

  it('renders every knob in metadata.config, including one the frontend has never heard of', async () => {
    apiMocks.fetchEtfLatestSignal.mockResolvedValue({
      ...signalRow,
      model_version: 'rule-v1:mom60-score',
      metadata: {
        model_type: 'RULE',
        momentum_column: 'mom_60',
        weight_method: 'score',
        qualified_count: 14,
        absolute_momentum_excluded_count: 2,
        defensive_reason: 'all_negative_to_defensive',
        model_versions: { rule: 'rule-v1:mom60-score' },
        config: {
          max_positions: 3,
          dedup_track_index: true,
          max_per_category: 2,
          kelly_fraction: 0.125,
          brand_new_backend_knob: 'surprise',
        },
        scoring_metadata: {
          rule_weights: { momentum: 0.5, relative_strength: 0.3, volatility_penalty: 0.2 },
          momentum_column: 'mom_60',
          relative_strength_column: 'rs_60',
          available_momentum_lookbacks: [20, 60, 120],
        },
      },
    })
    renderPage()

    const paramsCard = await cardByTitle('Model and Strategy Parameters')
    expect(within(paramsCard).getByText('RULE')).toBeInTheDocument()
    expect(within(paramsCard).getByText('rule-v1:mom60-score')).toBeInTheDocument()

    // The table walks Object.entries, so a knob added on the backend arrives under the
    // key the backend chose, with no label of its own and no frontend change.
    expect(within(paramsCard).getByText('brand_new_backend_knob')).toBeInTheDocument()
    expect(paramValue(paramsCard, 'brand_new_backend_knob')).toBe('surprise')
    expect(paramValue(paramsCard, 'dedup_track_index')).toBe('Yes')
    expect(paramValue(paramsCard, 'max_positions')).toBe('3')
    expect(paramValue(paramsCard, 'kelly_fraction')).toBe('0.1250')

    expect(paramValue(paramsCard, 'Momentum Weight')).toBe('0.5000')
    expect(paramValue(paramsCard, 'Relative Strength Weight')).toBe('0.3000')
    expect(paramValue(paramsCard, 'Volatility Penalty Weight')).toBe('0.2000')
    expect(paramValue(paramsCard, 'Momentum Column')).toBe('mom_60')
    expect(paramValue(paramsCard, 'Relative Strength Column')).toBe('rs_60')
    expect(paramValue(paramsCard, 'Weight Method')).toBe('score')
    expect(paramValue(paramsCard, 'Qualified Count')).toBe('14')
    expect(paramValue(paramsCard, 'Absolute Momentum Excluded Count')).toBe('2')
    expect(paramValue(paramsCard, 'Defensive Reason')).toBe('all_negative_to_defensive')
    expect(paramValue(paramsCard, 'Available Momentum Lookbacks')).toBe('20, 60, 120')
    expect(paramValue(paramsCard, 'Model Version Tags')).toBe('{"rule":"rule-v1:mom60-score"}')
  })
})
