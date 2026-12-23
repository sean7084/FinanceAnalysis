import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { EtfDashboardPage } from './EtfDashboardPage'

const apiMocks = vi.hoisted(() => ({
  fetchEtfLatestSignal: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchEtfLatestSignal: apiMocks.fetchEtfLatestSignal,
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

function renderPage() {
  return render(
    <I18nProvider>
      <MemoryRouter>
        <EtfDashboardPage />
      </MemoryRouter>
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
    apiMocks.fetchEtfLatestSignal.mockReset()
    apiMocks.fetchEtfLatestSignal.mockResolvedValue(signalRow)
  })

  it('renders the selected ETFs and the full ranking', async () => {
    renderPage()

    const selectionCard = await cardByTitle("Today's Selection and Ranking")
    const [selectedTable, rankingTable] = selectionCard.querySelectorAll('table')
    expect(selectedTable.textContent).toContain('Bank ETF')
    expect(selectedTable.textContent).toContain('40.00%')
    expect(rankingTable.textContent).toContain('1.2346')
  })

  it('links to the simulated ledger page instead of carrying the ledger itself', async () => {
    renderPage()

    await cardByTitle("Today's Selection and Ranking")
    const link = screen.getByRole('link', { name: 'Simulated Ledger' })
    expect(link).toHaveAttribute('href', '/etf/ledger')
    expect(screen.queryByText('Live Simulated Ledger')).not.toBeInTheDocument()
    expect(screen.queryByText('Strategy versus Benchmark')).not.toBeInTheDocument()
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
