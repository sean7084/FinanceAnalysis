import { Link } from 'react-router-dom'
import { fmtPct, type EtfPositionDto, type EtfSignalDto, type EtfSignalFreshnessDto } from '../../lib/api'
import { fmtDateTime, fmtNumber, readPath } from '../../lib/format'
import { TableSkeleton } from '../layout/TableSkeleton'
import { useI18n } from '../../useI18n'

interface EtfSummaryProps {
  signal: EtfSignalDto | null
  positions: EtfPositionDto[]
  // The signal-to-newest-snapshot lag. It is a different question from the
  // `etf_signal` freshness domain (signal vs expected session), and the only
  // place it can be answered is `/etf/signals/freshness/`.
  freshness: EtfSignalFreshnessDto | null
  loading: boolean
}

/**
 * The ETF rotation summary on the dashboard: the signal's KPIs and the open book.
 *
 * The full ranking, the strategy knobs, the realised ledger and the comparison
 * curve live on `/etf/models`; the rankable pool lives on `/etf/universe`.
 */
export function EtfSummary({ signal, positions, freshness, loading }: EtfSummaryProps) {
  const { t } = useI18n()

  // One composed detail line, so a stale signal is visible without the three
  // separate alert banners the old page carried -- those moved into the
  // freshness panel, which shows the ETF domains beside every other one.
  const signalDetail = freshness?.is_stale
    ? [
        `${t('etf.dash.staleWarning')} ${fmtNumber(freshness.lag_sessions, 0)} ${t('etf.dash.staleSessions')}`,
        `${t('etf.dash.latestSnapshot')} ${freshness.latest_snapshot_date ?? '--'}`,
      ].join(' · ')
    : freshness?.feed_stale
      ? `${t('etf.dash.feedStaleWarning')} · ${freshness.feed_stale.reason_code}`
      : null

  return (
    <>
      <div className="card">
        <div className="comparison-header">
          <div>
            <h3>{t('etf.summary.title')}</h3>
            <p className="subtitle">{t('etf.summary.desc')}</p>
          </div>
          <div className="runner-actions">
            <Link className="chip" to="/etf/dashboard">{t('etf.summary.modelsLink')}</Link>
            <Link className="chip" to="/etf/universe">{t('nav.etfUniverse')}</Link>
          </div>
        </div>

        {loading && signal === null && <TableSkeleton columns={3} rows={2} />}
        {!loading && signal === null && <p className="status">{t('etf.dash.signalEmpty')}</p>}

        {signal !== null && (
          <div className="metric-grid">
            <article className="metric-card">
              {/* The as-of date is the data cut, not a generation time: a signal built from a
                  2026-10-20 snapshot says nothing about when the row was written. */}
              <span>{t('etf.dash.asOfDate')}</span>
              <strong>{signal.date}</strong>
              {signalDetail ? <small className="metric-detail">{signalDetail}</small> : null}
            </article>
            <article className="metric-card">
              <span>{t('etf.dash.generatedAt')}</span>
              <strong>{fmtDateTime(signal.created_at)}</strong>
            </article>
            <article className="metric-card">
              <span>{t('etf.dash.updatedAt')}</span>
              <strong>{fmtDateTime(signal.updated_at)}</strong>
            </article>
            <article className="metric-card">
              <span>{t('etf.dash.signalModel')}</span>
              <strong>{signal.model_type}</strong>
            </article>
            <article className="metric-card">
              <span>{t('etf.dash.signalPositions')}</span>
              <strong>{signal.max_positions}</strong>
            </article>
            <article className="metric-card">
              <span>{t('etf.dash.defensive')}</span>
              <strong>{fmtPct(signal.defensive_allocation)}</strong>
              <span className="subtitle">{signal.defensive_asset ?? '--'}</span>
            </article>
            <article className="metric-card">
              <span>{t('etf.dash.benchmark20d')}</span>
              <strong>{fmtPct(signal.benchmark_return_20d)}</strong>
            </article>
          </div>
        )}
      </div>

      <div className="card">
        <h3>{t('etf.dash.positionsTitle')}</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{t('etf.dash.colEtf')}</th>
                <th>{t('etf.dash.colEntryDate')}</th>
                <th>{t('etf.dash.colEntryPrice')}</th>
                <th>{t('etf.dash.colWeight')}</th>
                <th>{t('etf.dash.colLivePrice')}</th>
                <th>{t('etf.dash.colUnrealizedPnl')}</th>
                <th>{t('etf.dash.colSignalDate')}</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((row) => {
                // The daily ledger stamps ``live_mark`` on every leg it can price; a leg
                // opened after the last beat has none, and ``--`` is the honest answer.
                const liveMark = readPath(row.metadata, ['live_mark'])
                return (
                  <tr key={row.id}>
                    <td>{row.etf_name} <span className="subtitle">{row.etf_ts_code}</span></td>
                    <td>{row.entry_date}</td>
                    <td>{fmtNumber(row.entry_price, 3)}</td>
                    <td>{fmtPct(row.weight)}</td>
                    <td>{fmtNumber(readPath(liveMark, ['price']), 4)}</td>
                    <td>{fmtNumber(readPath(liveMark, ['unrealized_pnl']), 2)}</td>
                    <td>{row.signal_date ?? '--'}</td>
                  </tr>
                )
              })}
              {positions.length === 0 && !loading && (
                <tr>
                  <td colSpan={7}>{t('etf.dash.positionsEmpty')}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
