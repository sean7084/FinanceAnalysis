import { render, screen, within } from '@testing-library/react'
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

  it('renders every knob in metadata.config, including one the frontend has never heard of', async () => {
    apiMocks.fetchEtfLatestSignal.mockResolvedValue({
      ...signalRow,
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

  it('does not render the ledger card (it lives on the ETF dashboard)', async () => {
    renderPage()

    await cardByTitle('Model and Strategy Parameters')
    expect(screen.queryByText('Live Simulated Ledger')).not.toBeInTheDocument()
  })
})
