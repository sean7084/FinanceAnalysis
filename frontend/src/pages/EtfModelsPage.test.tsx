import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { EtfModelsPage } from './EtfModelsPage'

const apiMocks = vi.hoisted(() => ({
  fetchEtfLatestSignal: vi.fn(),
  fetchModelVersions: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchEtfLatestSignal: apiMocks.fetchEtfLatestSignal,
    fetchModelVersions: apiMocks.fetchModelVersions,
  }
})

const signalRow = {
  id: 9001,
  date: '2026-10-20',
  signal_type: 'ROTATION',
  model_type: 'RULE',
  rankings: [],
  selected_etfs: [{ ts_code: '512890.SH', name: 'Bank ETF', weight: 0.4, reason: 'momentum' }],
  defensive_allocation: '0.3400',
  defensive_asset: 'CASH',
  model_version: 'rule-v1:mom60-score',
  benchmark_return_20d: '0.0338',
  max_positions: 3,
  metadata: {},
  created_at: '2026-10-20T09:00:00Z',
  updated_at: '2026-10-20T09:00:00Z',
}

function renderPage() {
  return render(
    <I18nProvider>
      <EtfModelsPage />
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

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  Object.values(apiMocks).forEach((mock) => mock.mockReset())
  apiMocks.fetchEtfLatestSignal.mockResolvedValue(signalRow)
  apiMocks.fetchModelVersions.mockResolvedValue([
    {
      id: 1, model_type: 'ETF_RULE', version: 'rule-v1', status: 'ACTIVE', is_active: true,
      training_window_start: null, training_window_end: null, feature_schema: [],
      metrics: { sharpe: 1.2 }, metadata: {},
    },
  ])
})

describe('EtfModelsPage', () => {
  it('renders the ETF ranker card', async () => {
    renderPage()

    const card = await cardByTitle('ETF Rotation Rankers')
    expect(card.textContent).toContain('ETF Rule Engine')
  })

  it('renders the model parameters card', async () => {
    apiMocks.fetchEtfLatestSignal.mockResolvedValue({
      ...signalRow,
      metadata: { config: { max_positions: 3, brand_new_backend_knob: 'surprise' } },
    })
    renderPage()

    const card = await cardByTitle('Model and Strategy Parameters')
    expect(card.textContent).toContain('brand_new_backend_knob')
  })

  it('does not render the ledger card (it lives on the ETF dashboard)', async () => {
    renderPage()

    await cardByTitle('Model and Strategy Parameters')
    expect(screen.queryByText('Live Simulated Ledger')).not.toBeInTheDocument()
  })
})
