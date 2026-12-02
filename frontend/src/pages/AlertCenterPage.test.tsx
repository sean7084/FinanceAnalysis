import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { AlertCenterPage } from './AlertCenterPage'

const apiMocks = vi.hoisted(() => ({ apiGet: vi.fn() }))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return { ...actual, apiGet: apiMocks.apiGet }
})

// Feed-level alerts carry no asset: the serializer resolves ``asset_symbol`` to null
// instead of traversing a missing relation, and the page must still name the event.
const feedEvent = {
  id: 41,
  alert_rule: 9,
  alert_name: 'ETF data feed health',
  status: 'SENT',
  asset: null,
  asset_symbol: null,
  trigger_value: null,
  message: 'The benchmark H00905.CSI is 1 session behind the newest ETF bar.',
  metadata: { condition_type: 'FEED_STALE', reason_code: 'benchmark_lag' },
  dispatched_channels: ['websocket'],
  notified_at: '2026-10-24T09:00:01Z',
  created_at: '2026-10-24T09:00:00Z',
}

const assetEvent = {
  ...feedEvent,
  id: 42,
  alert_name: 'Price breakout',
  asset: 3,
  asset_symbol: '600000',
  trigger_value: '10.20000000',
  message: 'Price breakout: 600000 price 10.20 met condition PRICE_ABOVE with threshold 10.00.',
  metadata: { condition_type: 'PRICE_ABOVE' },
  dispatched_channels: ['email'],
}

// The seven fresh domains page as asset-less DATA_STALE events; the domain column is
// what tells them apart from the FEED_STALE row.
const dataStaleEvent = {
  ...feedEvent,
  id: 43,
  alert_name: 'Data freshness: Composite factor scores',
  status: 'FAILED',
  trigger_value: '2',
  message: 'Data freshness: Composite factor scores is 2 session(s) behind 2026-12-01.',
  metadata: {
    condition_type: 'DATA_STALE',
    domain: 'stock_factor_scores',
    reason_code: 'factor_score_lag',
  },
  dispatched_channels: [],
  notified_at: null,
}

describe('AlertCenterPage', () => {
  it('renders the history row fields instead of discarding them', async () => {
    apiMocks.apiGet.mockResolvedValue({
      count: 3,
      next: null,
      previous: null,
      results: [feedEvent, assetEvent, dataStaleEvent],
    })

    render(
      <I18nProvider>
        <AlertCenterPage />
      </I18nProvider>,
    )

    expect(await screen.findByText(/ETF data feed health/)).toBeInTheDocument()
    // Asset-less events name their bucket rather than rendering a null asset ...
    expect(screen.getAllByText(/数据源健康/).length).toBe(2)
    expect(screen.getAllByText(/600000/).length).toBeGreaterThan(0)
    expect(screen.queryByText(/null/)).toBeNull()

    // ... and the domain column distinguishes the DATA_STALE rows from the feed row.
    expect(screen.getByText('stock_factor_scores')).toBeInTheDocument()

    // Delivery is evidence: channels render what actually dispatched, and the
    // undelivered event says so through its status and empty channel cell.
    expect(screen.getByText('email')).toBeInTheDocument()
    expect(screen.getByText('websocket')).toBeInTheDocument()
    expect(screen.getByText('FAILED')).toBeInTheDocument()

    // The message cell truncates visually but carries the full text in `title`.
    expect(screen.getByTitle(feedEvent.message)).toBeInTheDocument()
  })
})
