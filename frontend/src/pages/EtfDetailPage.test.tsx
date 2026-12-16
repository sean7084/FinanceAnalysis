import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { EtfDetailPage } from './EtfDetailPage'

const apiMocks = vi.hoisted(() => ({
  fetchEtfUniverseByCode: vi.fn(),
  fetchEtfDailyByTsCode: vi.fn(),
  fetchEtfFeaturesByCode: vi.fn(),
  fetchEtfPositionsByCode: vi.fn(),
  fetchEtfSignals: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchEtfUniverseByCode: apiMocks.fetchEtfUniverseByCode,
    fetchEtfDailyByTsCode: apiMocks.fetchEtfDailyByTsCode,
    fetchEtfFeaturesByCode: apiMocks.fetchEtfFeaturesByCode,
    fetchEtfPositionsByCode: apiMocks.fetchEtfPositionsByCode,
    fetchEtfSignals: apiMocks.fetchEtfSignals,
  }
})

function renderPage(code = '512890.SH') {
  return render(
    <I18nProvider>
      <MemoryRouter initialEntries={[`/etf/detail/${code}`]}>
        <Routes>
          <Route path="/etf/detail/:code" element={<EtfDetailPage />} />
        </Routes>
      </MemoryRouter>
    </I18nProvider>,
  )
}

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  Object.values(apiMocks).forEach((mock) => mock.mockReset())
  apiMocks.fetchEtfUniverseByCode.mockResolvedValue({
    id: 12, ts_code: '512890.SH', symbol: '512890', name: 'Bank ETF',
    fund_type: '', invest_type: '', benchmark: 'H00905.CSI', management: '', custodian: '',
    list_date: null, delist_date: null, first_trade_date: null, effective_list_date: null,
    status: 'L', is_active: true, is_rankable: true, category: 'FINANCIAL', sub_category: '',
    m_fee: null, c_fee: null, metadata: {}, created_at: '',
  })
  apiMocks.fetchEtfDailyByTsCode.mockResolvedValue([
    { id: 1, etf: 12, etf_ts_code: '512890.SH', etf_name: 'Bank ETF', date: '2026-09-01',
      open: 1.2, high: 1.25, low: 1.19, close: 1.234, adj_close: 1.234, volume: 1, amount: 1, adj_factor: 1 },
  ])
  apiMocks.fetchEtfFeaturesByCode.mockResolvedValue([{ date: '2026-09-01' }])
  apiMocks.fetchEtfPositionsByCode.mockResolvedValue([
    { id: 441, signal: 9001, signal_date: '2026-08-20', etf: 12, etf_ts_code: '512890.SH',
      etf_name: 'Bank ETF', entry_date: '2026-08-21', exit_date: null, entry_price: '1.1',
      exit_price: null, weight: '0.4', shares: 100, pnl: null, return_pct: null, status: 'OPEN',
      exit_reason: '', metadata: {}, created_at: '' },
  ])
  apiMocks.fetchEtfSignals.mockResolvedValue([
    { id: 9001, date: '2026-09-01', signal_type: 'ROTATION', model_type: 'RULE',
      rankings: [{ ts_code: '512890.SH', name: 'Bank ETF', score: 1.2, rank: 2, category: 'FINANCIAL' }],
      selected_etfs: [], defensive_allocation: '0', defensive_asset: null, model_version: null,
      benchmark_return_20d: null, max_positions: 1, metadata: {}, created_at: '', updated_at: '' },
  ])
})

describe('EtfDetailPage', () => {
  it('renders the fund name and the latest close', async () => {
    renderPage()

    expect(await screen.findByText(/Bank ETF/)).toBeInTheDocument()
    expect(screen.getByText('1.234')).toBeInTheDocument()
  })

  it('renders the fund ledger legs and the recent ranking count', async () => {
    renderPage()

    expect(await screen.findByText('Ledger legs')).toBeInTheDocument()
    expect(screen.getByText('2026-08-21')).toBeInTheDocument()
    expect(apiMocks.fetchEtfUniverseByCode).toHaveBeenCalledWith('512890.SH')
  })
})
