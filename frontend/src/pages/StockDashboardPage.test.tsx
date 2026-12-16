import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { StockDashboardPage } from './StockDashboardPage'

const apiMocks = vi.hoisted(() => ({
  fetchDashboardData: vi.fn(),
  fetchRecentSignals: vi.fn(),
  fetchStockPositions: vi.fn(),
  fetchStockLatestSignal: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchDashboardData: apiMocks.fetchDashboardData,
    fetchRecentSignals: apiMocks.fetchRecentSignals,
    fetchStockPositions: apiMocks.fetchStockPositions,
    fetchStockLatestSignal: apiMocks.fetchStockLatestSignal,
  }
})

const positionRow = {
  id: 7,
  signal: 3,
  asset: 1,
  asset_symbol: '600519',
  asset_name: 'Asset One',
  entry_date: '2026-09-01',
  exit_date: null,
  entry_price: '20.0000',
  exit_price: null,
  weight: 1.0,
  shares: 5000,
  pnl: null,
  return_pct: null,
  status: 'OPEN',
  exit_reason: '',
  metadata: { live_mark: { date: '2026-09-02', price: 22.0, unrealized_return_pct: 0.1 } },
  created_at: '2026-09-01T09:00:00Z',
}

function renderPage() {
  return render(
    <I18nProvider>
      <MemoryRouter>
        <StockDashboardPage />
      </MemoryRouter>
    </I18nProvider>,
  )
}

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
  apiMocks.fetchRecentSignals.mockResolvedValue([])
  apiMocks.fetchStockPositions.mockResolvedValue([positionRow])
  apiMocks.fetchStockLatestSignal.mockResolvedValue({
    id: 3, date: '2026-09-01', driver: 'LIGHTGBM', horizon_days: 7,
    rankings: [], selected_assets: [{ asset_id: 1, symbol: '600519', name: 'Asset One' }],
    model_version: '', max_positions: 1, metadata: {}, created_at: '', updated_at: '',
  })
})

describe('StockDashboardPage', () => {
  it('renders the latest signal and the open simulated positions', async () => {
    renderPage()

    expect(await screen.findByText('Latest selection signal')).toBeInTheDocument()
    expect(screen.getByText(/LIGHTGBM/)).toBeInTheDocument()
    expect(await screen.findByText('Asset One')).toBeInTheDocument()
    expect(screen.getByText('22.0000')).toBeInTheDocument()
  })

  it('shows the empty positions state when the ledger has no open leg', async () => {
    apiMocks.fetchStockPositions.mockResolvedValue([])
    renderPage()

    expect(await screen.findByText('No open positions.')).toBeInTheDocument()
  })
})
