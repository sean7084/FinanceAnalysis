import { Link } from 'react-router-dom'
import {
  fetchDashboardData,
  fetchRecentSignals,
  fetchStockLatestSignal,
  fetchStockPositions,
  type SignalEventDto,
  type StockPositionDto,
  type StockSelectionSignalDto,
} from '../lib/api'
import { StockSummary } from '../components/stock/StockSummary'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

type DashboardSummaryPayload = Awaited<ReturnType<typeof fetchDashboardData>>

const EMPTY_SIGNALS: SignalEventDto[] = []
const EMPTY_POSITIONS: StockPositionDto[] = []

export function StockDashboardPage() {
  const { t } = useI18n()

  const summaryResource = useApiResource<DashboardSummaryPayload>(
    'dashboard/summary',
    () => fetchDashboardData(),
  )
  const signalsResource = useApiResource<SignalEventDto[]>(
    'signals/recent?days=1',
    () => fetchRecentSignals(1),
  )
  const positionsResource = useApiResource<StockPositionDto[]>(
    'stock/positions/open',
    () => fetchStockPositions('OPEN', 50),
  )
  const stockSignalResource = useApiResource<StockSelectionSignalDto | null>(
    'stock/signals/latest',
    () => fetchStockLatestSignal(),
  )

  const dashboard = summaryResource.data ?? {
    macroPhase: 'N/A',
    predictionSignals: 0,
    alertTriggers: 0,
    completedBacktests: 0,
    avgBottomProbability: 0,
    degraded: true,
  }
  const summaryPending = summaryResource.loading || summaryResource.isRetrying
  const loadFailed = summaryResource.error !== null || signalsResource.error !== null

  return (
    <section>
      <header className="page-header">
        <h2>{t('stock.dashboard.title')}</h2>
        <p>{t('stock.dashboard.desc')}</p>
      </header>

      {loadFailed && (
        <p className="status disconnected">
          {summaryResource.backendUnavailable ? t('dash.backendDown') : t('dash.loadError')}
        </p>
      )}

      {stockSignalResource.data !== null && (
        <div className="card">
          <h3>{t('stock.dashboard.latestSignalTitle')}</h3>
          <p className="subtitle">
            {stockSignalResource.data.date} · {stockSignalResource.data.driver} ·{' '}
            {stockSignalResource.data.horizon_days}D ·{' '}
            {t('stock.dashboard.selectedCount')} {stockSignalResource.data.selected_assets.length}
          </p>
        </div>
      )}

      <StockSummary
        summary={dashboard}
        signals={signalsResource.data ?? EMPTY_SIGNALS}
        positions={positionsResource.data ?? EMPTY_POSITIONS}
        loading={signalsResource.loading || positionsResource.loading}
        pending={summaryPending}
      />

      <div className="runner-actions">
        <Link className="chip" to="/stock/screener">{t('nav.stockScreener')}</Link>
        <Link className="chip" to="/stock/models">{t('nav.stockModels')}</Link>
        <Link className="chip" to="/stock/backtest">{t('nav.stockBacktest')}</Link>
      </div>
    </section>
  )
}
