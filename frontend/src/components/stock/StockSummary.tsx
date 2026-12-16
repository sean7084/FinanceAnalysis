import { Link } from 'react-router-dom'
import type { SignalEventDto } from '../../lib/api'
import { fmtDateTime } from '../../lib/format'
import { useI18n } from '../../useI18n'

export interface StockSummaryData {
  macroPhase: string
  predictionSignals: number
  alertTriggers: number
  completedBacktests: number
  avgBottomProbability: number
  degraded: boolean
}

interface StockSummaryProps {
  summary: StockSummaryData
  signals: SignalEventDto[]
  loading: boolean
  pending: boolean
}

/**
 * The stock side of the dashboard summary: model KPIs plus today's signal events.
 *
 * There is no stock position book yet, so the positions block says so instead of
 * inventing zeros. It becomes a real book when the simulated ledger ships.
 * Props-only, like EtfSummary: the page owns every fetch so the latency harness
 * can see the route from `pages/*Page.tsx`.
 */
export function StockSummary({ summary, signals, loading, pending }: StockSummaryProps) {
  const { t } = useI18n()
  const summaryValue = (value: string) => (summary.degraded ? t('common.na') : value)

  return (
    <>
      <div className="card">
        <h3>{t('stock.summary.title')}</h3>
        <p className="subtitle">{t('stock.summary.desc')}</p>
        <div className="metric-grid">
          <article className="card metric-card">
            <span>{t('dash.macro')}</span>
            <strong>{pending ? t('common.loading') : summaryValue(summary.macroPhase)}</strong>
          </article>
          <article className="card metric-card">
            <span>{t('dash.predSignals')}</span>
            <strong>
              {pending
                ? t('common.loading')
                : summaryValue(`${summary.predictionSignals} ${t('dash.today')}`)}
            </strong>
          </article>
          <article className="card metric-card">
            <span>{t('dash.avgBottomProb')}</span>
            <strong>
              {pending
                ? t('common.loading')
                : summaryValue(`${(summary.avgBottomProbability * 100).toFixed(1)}%`)}
            </strong>
          </article>
          <article className="card metric-card">
            <span>{t('dash.completedBacktests')}</span>
            <strong>
              {pending ? t('common.loading') : summaryValue(String(summary.completedBacktests))}
            </strong>
          </article>
        </div>
      </div>

      <div className="card">
        <h3>{t('stock.summary.signalsTitle')}</h3>
        <p className="subtitle">{t('stock.summary.signalsDesc')}</p>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{t('stock.summary.colSymbol')}</th>
                <th>{t('stock.summary.colName')}</th>
                <th>{t('stock.summary.colType')}</th>
                <th>{t('stock.summary.colTime')}</th>
                <th>{t('stock.summary.colDescription')}</th>
              </tr>
            </thead>
            <tbody>
              {signals.map((row) => (
                <tr key={row.id}>
                  <td>
                    {row.asset_symbol
                      ? <Link to={`/stock/detail/${row.asset_symbol}`}>{row.asset_symbol}</Link>
                      : '--'}
                  </td>
                  <td>{row.asset_name ?? '--'}</td>
                  <td>{row.signal_type_display ?? row.signal_type}</td>
                  <td>{row.timestamp ? fmtDateTime(row.timestamp) : '--'}</td>
                  <td>{row.description || '--'}</td>
                </tr>
              ))}
              {signals.length === 0 && !loading && (
                <tr>
                  <td colSpan={5}>{t('stock.summary.signalsEmpty')}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h3>{t('stock.summary.positionsTitle')}</h3>
        <p className="status">{t('stock.summary.ledgerNotEnabled')}</p>
        <div className="runner-actions">
          <Link className="chip" to="/stock/models">{t('stock.summary.ledgerLink')}</Link>
        </div>
      </div>
    </>
  )
}
