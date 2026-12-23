import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { StockDashboardPage } from './StockDashboardPage'

const apiMocks = vi.hoisted(() => ({
  fetchDashboardData: vi.fn(),
  fetchRecentSignals: vi.fn(),
  fetchStockLatestSignal: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchDashboardData: apiMocks.fetchDashboardData,
    fetchRecentSignals: apiMocks.fetchRecentSignals,
    fetchStockLatestSignal: apiMocks.fetchStockLatestSignal,
  }
})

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
  apiMocks.fetchStockLatestSignal.mockResolvedValue({
    id: 3, date: '2026-09-01', driver: 'LIGHTGBM', horizon_days: 7,
    rankings: [], selected_assets: [{ asset_id: 1, symbol: '600519', name: 'Asset One' }],
    model_version: '', max_positions: 1, metadata: {}, created_at: '', updated_at: '',
  })
})

describe('StockDashboardPage', () => {
  it('renders the latest selection signal', async () => {
    renderPage()

    expect(await screen.findByText('Latest selection signal')).toBeInTheDocument()
    expect(screen.getByText(/LIGHTGBM/)).toBeInTheDocument()
  })

  it('links to the simulated ledger page instead of carrying the positions table', async () => {
    renderPage()

    const link = await screen.findByRole('link', { name: 'Simulated Ledger' })
    expect(link).toHaveAttribute('href', '/stock/ledger')
    expect(screen.queryByText('Current Positions')).not.toBeInTheDocument()
  })
})
