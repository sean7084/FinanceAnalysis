import { Link, useParams } from 'react-router-dom'
import {
  fetchEtfDailyByTsCode,
  fetchEtfFeaturesByCode,
  fetchEtfPositionsByCode,
  fetchEtfSignals,
  fetchEtfUniverseByCode,
  fmtPct,
  type EtfDailyDto,
  type EtfPositionDto,
  type EtfSignalDto,
  type EtfUniverseDto,
} from '../lib/api'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { fmtNumber } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

const EMPTY_DAILY: EtfDailyDto[] = []
const EMPTY_POSITIONS: EtfPositionDto[] = []
const EMPTY_SIGNALS: EtfSignalDto[] = []
const EMPTY_FEATURES: Array<Record<string, unknown>> = []

/**
 * ETF per-fund detail: the fund record, its recent bars, its feature snapshots,
 * its ledger legs, and whether it appears in the recent signal rankings.
 */
export function EtfDetailPage() {
  const { t } = useI18n()
  const { code = '' } = useParams<{ code: string }>()

  const fundResource = useApiResource<EtfUniverseDto | null>(
    `etf/universe/${code}`,
    () => fetchEtfUniverseByCode(code),
  )
  const dailyResource = useApiResource<EtfDailyDto[]>(
    `etf/daily/${code}`,
    () => fetchEtfDailyByTsCode(code, 120),
  )
  const featuresResource = useApiResource<Array<Record<string, unknown>>>(
    `etf/features/${code}`,
    () => fetchEtfFeaturesByCode(code, 5),
  )
  const positionsResource = useApiResource<EtfPositionDto[]>(
    `etf/positions/${code}`,
    () => fetchEtfPositionsByCode(code, 20),
  )
  // The signal endpoint has no per-code filter (rankings are JSON); read a page
  // and filter client-side, and say "no recent ranking" rather than drawing a blank.
  const signalsResource = useApiResource<EtfSignalDto[]>(
    'etf/signals?limit=60',
    () => fetchEtfSignals(60),
  )

  const fund = fundResource.data ?? null
  const daily = dailyResource.data ?? EMPTY_DAILY
  const features = featuresResource.data ?? EMPTY_FEATURES
  const positions = positionsResource.data ?? EMPTY_POSITIONS
  const signals = signalsResource.data ?? EMPTY_SIGNALS
  const lastBar = daily[0] ?? null

  const rankedSignals = signals.filter((signal) =>
    (signal.rankings ?? []).some((entry) => entry.ts_code === code),
  )

  return (
    <section>
      <header className="page-header">
        <h2>
          {t('etf.detail.title')} · {fund?.name ?? code}
        </h2>
        <p className="subtitle">
          {code}
          {fund ? ` · ${fund.category || '--'} · ${fund.benchmark || '--'}` : ''}
        </p>
      </header>

      {fundResource.loading && <TableSkeleton columns={4} rows={3} />}
      {fundResource.error && <p className="status disconnected">{t('etf.detail.loadError')}</p>}

      <div className="metric-grid">
        <article className="card metric-card">
          <span>{t('etf.detail.latestClose')}</span>
          <strong>{lastBar ? fmtNumber(lastBar.close, 3) : '--'}</strong>
          {lastBar ? <small className="metric-detail">{lastBar.date}</small> : null}
        </article>
        <article className="card metric-card">
          <span>{t('etf.detail.barCount')}</span>
          <strong>{daily.length}</strong>
        </article>
        <article className="card metric-card">
          <span>{t('etf.detail.featureCount')}</span>
          <strong>{features.length}</strong>
        </article>
        <article className="card metric-card">
          <span>{t('etf.detail.recentRankings')}</span>
          <strong>{rankedSignals.length}</strong>
        </article>
      </div>

      <div className="card">
        <h3>{t('etf.detail.positionsTitle')}</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{t('etf.dash.colEntryDate')}</th>
                <th>{t('etf.dash.colExitDate')}</th>
                <th>{t('etf.dash.colWeight')}</th>
                <th>{t('etf.dash.colPnl')}</th>
                <th>{t('etf.dash.colReturn')}</th>
                <th>{t('etf.dash.colExitReason')}</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((row) => (
                <tr key={row.id}>
                  <td>{row.entry_date}</td>
                  <td>{row.exit_date ?? '--'}</td>
                  <td>{fmtPct(row.weight)}</td>
                  <td>{fmtNumber(row.pnl, 2)}</td>
                  <td>{fmtPct(row.return_pct)}</td>
                  <td>{row.exit_reason || '--'}</td>
                </tr>
              ))}
              {positions.length === 0 && !positionsResource.loading && (
                <tr>
                  <td colSpan={6}>{t('etf.detail.positionsEmpty')}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h3>{t('etf.detail.rankingsTitle')}</h3>
        {rankedSignals.length === 0 && !signalsResource.loading ? (
          <p className="status">{t('etf.detail.noRecentRanking')}</p>
        ) : (
          <ul className="subtitle">
            {rankedSignals.slice(0, 10).map((signal) => {
              const entry = (signal.rankings ?? []).find((row) => row.ts_code === code)
              return (
                <li key={signal.id}>
                  {signal.date} · #{entry?.rank ?? '--'} · {fmtNumber(entry?.score, 4)}
                </li>
              )
            })}
          </ul>
        )}
      </div>

      <div className="runner-actions">
        <Link className="chip" to="/etf/dashboard">{t('nav.etfDashboard')}</Link>
        <Link className="chip" to="/etf/universe">{t('nav.etfUniverse')}</Link>
      </div>
    </section>
  )
}
