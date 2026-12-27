import { Link } from 'react-router-dom'
import {
  fetchEtfLatestSignal,
  fmtPct,
  type EtfSignalDto,
} from '../lib/api'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { EMPTY_RANKINGS } from '../lib/emptyValues'
import { fmtNumber } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

/**
 * The ETF dashboard: today's rotation signal, the selection and ranking.
 * The live ledger, the replay book and the equity comparison moved to
 * `/etf/ledger` (模拟持仓); the model parameters and the ranker registry live
 * on `/etf/models`; the rankable pool is `/etf/universe`.
 */
export function EtfDashboardPage() {
  const { t } = useI18n()

  const signalResource = useApiResource<EtfSignalDto | null>('etf/signals/latest', () => fetchEtfLatestSignal())

  const signal = signalResource.data ?? null
  const rankings = signal?.rankings ?? EMPTY_RANKINGS

  const loadFailed = signalResource.error

  return (
    <section>
      <header className="page-header">
        <h2>{t('etf.dashboard.title')}</h2>
        <p>{t('etf.dashboard.desc')}</p>
      </header>

      {loadFailed && <p className="status disconnected">{t('etf.dash.loadError')}</p>}

      {signalResource.loading && <TableSkeleton columns={3} rows={4} />}
      {!signalResource.loading && signal === null && (
        <div className="card">
          <h3>{t('etf.dash.signalTitle')}</h3>
          <p className="status">{t('etf.dash.signalEmpty')}</p>
        </div>
      )}
      {signal !== null && (
        <div className="card">
          <h3>{t('etf.models.selectionTitle')}</h3>
          <div className="table-wrap">
            <table className="data-table">
              <caption className="subtitle">{t('etf.dash.selectedTitle')}</caption>
              <thead>
                <tr>
                  <th>{t('etf.dash.colEtf')}</th>
                  <th>{t('etf.dash.colWeight')}</th>
                  <th>{t('etf.dash.colReason')}</th>
                </tr>
              </thead>
              <tbody>
                {signal.selected_etfs.map((entry) => (
                  <tr key={entry.ts_code}>
                    <td>{entry.name} <span className="subtitle">{entry.ts_code}</span></td>
                    <td>{fmtPct(entry.weight)}</td>
                    <td>{entry.reason}</td>
                  </tr>
                ))}
                {signal.selected_etfs.length === 0 && (
                  <tr>
                    <td colSpan={3}>{t('common.noData')}</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {rankings.length > 0 && (
            <div className="table-wrap">
              <table className="data-table">
                <caption className="subtitle">{t('etf.dash.rankingsTitle')}</caption>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>{t('etf.dash.colEtf')}</th>
                    <th>{t('etf.dash.colScore')}</th>
                    <th>{t('etf.dash.colCategory')}</th>
                  </tr>
                </thead>
                <tbody>
                  {rankings.map((entry) => (
                    <tr key={entry.ts_code}>
                      <td>{entry.rank}</td>
                      <td>{entry.name} <span className="subtitle">{entry.ts_code}</span></td>
                      <td>{fmtNumber(entry.score)}</td>
                      <td>{entry.category}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <div className="runner-actions">
        <Link className="chip" to="/etf/ledger">{t('nav.etfLedger')}</Link>
      </div>
    </section>
  )
}
