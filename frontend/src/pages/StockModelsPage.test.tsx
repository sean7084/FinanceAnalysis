import { render, screen, waitFor } from '@testing-library/react'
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
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchModelVersions: apiMocks.fetchModelVersions,
    fetchLightGBMModels: apiMocks.fetchLightGBMModels,
    fetchEnsembleWeights: apiMocks.fetchEnsembleWeights,
    fetchLightGBMFeatureImportanceTrends: apiMocks.fetchLightGBMFeatureImportanceTrends,
  }
})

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

  it('links to the simulated ledger page instead of rendering the config card', async () => {
    renderPage()

    await waitFor(() => expect(screen.getByText('Model Versions')).toBeInTheDocument())
    const link = screen.getByRole('link', { name: 'Simulated Ledger' })
    expect(link).toHaveAttribute('href', '/stock/ledger')
    expect(screen.queryByRole('button', { name: 'Save config' })).not.toBeInTheDocument()
  })
})
