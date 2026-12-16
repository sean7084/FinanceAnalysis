import {
  fetchDashboardData,
  fetchEtfLatestSignal,
  fetchEtfOpenPositions,
  fetchEtfSignalFreshness,
  fetchRecentSignals,
  fetchStockPositions,
  fetchSystemFreshness,
  type EtfPositionDto,
  type EtfSignalDto,
  type EtfSignalFreshnessDto,
  type FreshnessReportDto,
  type SignalEventDto,
  type StockPositionDto,
} from '../lib/api'
import { EtfSummary } from '../components/etf/EtfSummary'
import { FreshnessPanel } from '../components/freshness/FreshnessPanel'
import { StockSummary } from '../components/stock/StockSummary'
import { EMPTY_POSITIONS } from '../lib/emptyValues'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

type DashboardSummaryPayload = Awaited<ReturnType<typeof fetchDashboardData>>

// Module scope, so the "no rows yet" value keeps one identity.
const EMPTY_SIGNALS: SignalEventDto[] = []
const EMPTY_STOCK_POSITIONS: StockPositionDto[] = []

/**
 * The global overview: data freshness, the ETF model summary and the stock model
 * summary. Candidate screening moved to `/stock/screener`; detail pages live
 * under their own section.
 */
export function DashboardPage() {
  const { t } = useI18n()

  // The ETF summary's three reads are mounted here, not inside the component,
  // because the latency harness derives measured routes by grepping
  // `pages/*Page.tsx` only -- a fetch hidden in a component would escape it.
  const summaryResource = useApiResource<DashboardSummaryPayload>(
    'dashboard/summary',
    () => fetchDashboardData(),
  )
  const freshnessResource = useApiResource<FreshnessReportDto>(
    'system/freshness',
    () => fetchSystemFreshness(),
  )
  const etfSignalResource = useApiResource<EtfSignalDto | null>(
    'etf/signals/latest',
    () => fetchEtfLatestSignal(),
  )
  const etfPositionsResource = useApiResource<EtfPositionDto[]>(
    'etf/positions/open',
    () => fetchEtfOpenPositions(50),
  )
  // Freshness is a second, cheap endpoint because the signal row alone cannot say how far
  // its as-of date trails the newest eligible feature snapshot.
  const etfFreshnessResource = useApiResource<EtfSignalFreshnessDto | null>(
    'etf/signals/freshness',
    () => fetchEtfSignalFreshness(),
  )
  const signalsResource = useApiResource<SignalEventDto[]>(
    'signals/recent?days=1',
    () => fetchRecentSignals(1),
  )
  const stockPositionsResource = useApiResource<StockPositionDto[]>(
    'stock/positions/open',
    () => fetchStockPositions('OPEN', 50),
  )

  const etfLoading = etfSignalResource.loading || etfPositionsResource.loading
  const etfLoadFailed = etfSignalResource.error !== null || etfPositionsResource.error !== null

  const dashboard = summaryResource.data ?? {
    macroPhase: 'N/A',
    predictionSignals: 0,
    alertTriggers: 0,
    completedBacktests: 0,
    avgBottomProbability: 0,
    degraded: true,
  }
  const loadFailed = summaryResource.error !== null || signalsResource.error !== null
  const failedResource = summaryResource.error !== null ? summaryResource : signalsResource
  const summaryPending = summaryResource.loading || summaryResource.isRetrying

  return (
    <section>
      <header className="page-header">
        <h2>{t('dash.title')}</h2>
        <p>{t('dash.desc')}</p>
      </header>

      <FreshnessPanel report={freshnessResource.data} />
      {freshnessResource.error && (
        <p className="status disconnected">{t('freshness.loadError')}</p>
      )}

      <EtfSummary
        signal={etfSignalResource.data ?? null}
        positions={etfPositionsResource.data ?? EMPTY_POSITIONS}
        freshness={etfFreshnessResource.data ?? null}
        loading={etfLoading}
      />
      {etfLoadFailed && (
        <p className="status disconnected">{t('etf.dash.loadError')}</p>
      )}

      <StockSummary
        summary={dashboard}
        signals={signalsResource.data ?? EMPTY_SIGNALS}
        positions={stockPositionsResource.data ?? EMPTY_STOCK_POSITIONS}
        loading={signalsResource.loading || stockPositionsResource.loading}
        pending={summaryPending}
      />

      {loadFailed && (
        <p className="status disconnected">
          {failedResource.backendUnavailable ? t('dash.backendDown') : t('dash.loadError')}
        </p>
      )}
    </section>
  )
}
