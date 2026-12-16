import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { StockModelsPage } from './StockModelsPage'

const apiMocks = vi.hoisted(() => ({
  fetchModelVersions: vi.fn(),
  fetchLightGBMModels: vi.fn(),
  fetchEnsembleWeights: vi.fn(),
  fetchLightGBMFeatureImportanceTrends: vi.fn(),
  fetchStockLedgerConfig: vi.fn(),
  saveStockLedgerConfig: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchModelVersions: apiMocks.fetchModelVersions,
    fetchLightGBMModels: apiMocks.fetchLightGBMModels,
    fetchEnsembleWeights: apiMocks.fetchEnsembleWeights,
    fetchLightGBMFeatureImportanceTrends: apiMocks.fetchLightGBMFeatureImportanceTrends,
    fetchStockLedgerConfig: apiMocks.fetchStockLedgerConfig,
    saveStockLedgerConfig: apiMocks.saveStockLedgerConfig,
  }
})


const ledgerConfig = {
  driver: 'LIGHTGBM',
  horizon_days: 7,
  rank_metric: 'UP_PROBABILITY',
  top_n: 10,
  min_up_probability: 0.5,
  max_positions: 5,
  capital_base: 100000,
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

function renderPage() {
  return render(
    <I18nProvider>
      <MemoryRouter>
        <StockModelsPage />
      </MemoryRouter>
    </I18nProvider>,
  )
}

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  Object.values(apiMocks).forEach((mock) => mock.mockReset())
  apiMocks.fetchModelVersions.mockResolvedValue([
    {
      id: 1,
      model_type: 'LIGHTGBM',
      version: 'v4',
      status: 'ACTIVE',
      is_active: true,
      training_window_start: '2016-06-01',
      training_window_end: '2026-11-01',
      feature_schema: ['a', 'b'],
      metrics: {},
      metadata: {},
    },
  ])
  apiMocks.fetchLightGBMModels.mockResolvedValue([])
  apiMocks.fetchEnsembleWeights.mockResolvedValue([])
  apiMocks.fetchLightGBMFeatureImportanceTrends.mockResolvedValue({ results: [] })
  apiMocks.fetchStockLedgerConfig.mockResolvedValue(ledgerConfig)
  apiMocks.saveStockLedgerConfig.mockReset()
})

describe('StockModelsPage', () => {
  it('renders the stock model sections', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Model Versions')).toBeInTheDocument())
    expect(screen.getByText('LightGBM Artifacts')).toBeInTheDocument()
    expect(screen.getByText('Feature Importance Trends')).toBeInTheDocument()
    expect(screen.getByText('Ensemble Weights')).toBeInTheDocument()
  })

  it('no longer renders the ETF ranker card', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Model Versions')).toBeInTheDocument())
    expect(screen.queryByText('ETF Rotation Rankers')).not.toBeInTheDocument()
  })
})

describe('StockModelsPage ledger config', () => {
  it('renders the stored ledger config', async () => {
    renderPage()

    const heading = await screen.findByRole('heading', { name: 'Simulated ledger config' })
    expect(heading).toBeInTheDocument()
    expect((screen.getByLabelText('Candidate pool (top N)') as HTMLInputElement).value).toBe('10')
    expect((screen.getByLabelText('Max positions') as HTMLInputElement).value).toBe('5')
  })

  it('saves the config with the current revision', async () => {
    const user = userEvent.setup()
    apiMocks.saveStockLedgerConfig.mockResolvedValue({ ...ledgerConfig, revision: 4 })
    renderPage()

    const topN = await screen.findByLabelText('Candidate pool (top N)')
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
