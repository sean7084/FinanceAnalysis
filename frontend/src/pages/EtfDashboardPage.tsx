import { useState } from 'react'
import {
  fetchEtfBacktests,
  fetchEtfClosedPositions,
  fetchEtfComparisonCurve,
  fetchEtfLatestSignal,
  fetchEtfSignals,
  fmtPct,
  type EtfBacktestDto,
  type EtfComparisonPayloadDto,
  type EtfPositionDto,
  type EtfSignalDto,
} from '../lib/api'
import { BacktestComparisonChart } from '../components/charts/BacktestComparisonChart'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import {
  EMPTY_POSITIONS,
  EMPTY_RANKINGS,
  EMPTY_RUNS,
  EMPTY_SIGNALS,
} from '../lib/emptyValues'
import { fmtNumber } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

/**
 * The live simulated book: what the signals told us, and what the daily ledger realised.
 *
 * Signals and closed legs are separate endpoints on purpose. The signal list says what the
 * strategy wanted; the CLOSED rows are the only source of realised pnl, so the summary here
 * is computed from them alone and never from OPEN marks.
 */
function LiveLedgerCard({
  signals,
  closedPositions,
}: {
  signals: EtfSignalDto[]
  closedPositions: EtfPositionDto[]
}) {
  const { t } = useI18n()
  const priced = closedPositions.filter(
    (row) => row.pnl !== null && row.pnl !== undefined && Number.isFinite(Number(row.pnl)),
  )
  // A leg booked without shares closes with a price return and no yuan pnl. Summing the
  // empty set would draw 0.00 and read as break-even, so "unknown" stays unknown.
  const realisedPnl = priced.length
    ? priced.reduce((total, row) => total + Number(row.pnl), 0)
    : null
  const wins = priced.filter((row) => Number(row.pnl) > 0).length
  const winRate = priced.length ? wins / priced.length : null

  return (
    <div className="card">
      <h3>{t('etf.dash.ledgerTitle')}</h3>
      <p className="subtitle">{t('etf.dash.ledgerDesc')}</p>
      <div className="metric-grid">
        <article className="metric-card">
          <span>{t('etf.dash.realisedPnl')}</span>
          <strong>{fmtNumber(realisedPnl, 2)}</strong>
        </article>
        <article className="metric-card">
          <span>{t('etf.dash.winRate')}</span>
          <strong>{fmtPct(winRate)}</strong>
        </article>
        <article className="metric-card">
          <span>{t('etf.dash.closedCount')}</span>
          <strong>{closedPositions.length}</strong>
        </article>
      </div>

      <div className="table-wrap">
        <table className="data-table">
          <caption className="subtitle">{t('etf.dash.ledgerClosedTitle')}</caption>
          <thead>
            <tr>
              <th>{t('etf.dash.colEtf')}</th>
              <th>{t('etf.dash.colEntryDate')}</th>
              <th>{t('etf.dash.colExitDate')}</th>
              <th>{t('etf.dash.colPnl')}</th>
              <th>{t('etf.dash.colReturn')}</th>
              <th>{t('etf.dash.colExitReason')}</th>
            </tr>
          </thead>
          <tbody>
            {closedPositions.map((row) => (
              <tr key={row.id}>
                <td>{row.etf_name} <span className="subtitle">{row.etf_ts_code}</span></td>
                <td>{row.entry_date}</td>
                <td>{row.exit_date ?? '--'}</td>
                <td>{fmtNumber(row.pnl, 2)}</td>
                <td>{fmtPct(row.return_pct)}</td>
                <td>{row.exit_reason || '--'}</td>
              </tr>
            ))}
            {closedPositions.length === 0 && (
              <tr>
                <td colSpan={6}>{t('etf.dash.ledgerEmpty')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="table-wrap">
        <table className="data-table">
          <caption className="subtitle">{t('etf.dash.ledgerSignalsTitle')}</caption>
          <thead>
            <tr>
              <th>{t('etf.dash.signalDate')}</th>
              <th>{t('etf.dash.colSignalType')}</th>
              <th>{t('etf.dash.signalModel')}</th>
              <th>{t('etf.dash.ledgerSelectedCount')}</th>
              <th>{t('etf.dash.defensive')}</th>
            </tr>
          </thead>
          <tbody>
            {signals.map((row) => (
              <tr key={row.id}>
                <td>{row.date}</td>
                <td>{row.signal_type}</td>
                <td>{row.model_type}</td>
                <td>{row.selected_etfs.length}</td>
                <td>{fmtPct(row.defensive_allocation)}</td>
              </tr>
            ))}
            {signals.length === 0 && (
              <tr>
                <td colSpan={5}>{t('common.noData')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function ComparisonCard({ runs }: { runs: EtfBacktestDto[] }) {
  const { t } = useI18n()
  // Null means "whatever the leaderboard puts first", so the chart has a curve on
  // the first paint instead of waiting for a click; picking a run only overrides it.
  const [pickedRunId, setPickedRunId] = useState<number | null>(null)
  const activeRun = runs.find((run) => run.id === pickedRunId) ?? runs[0] ?? null
  const activeRunId = activeRun?.id ?? null

  const curveResource = useApiResource<EtfComparisonPayloadDto | null>(
    `etf/backtests/${activeRunId}/comparison_curve`,
    () => (activeRunId === null ? Promise.resolve(null) : fetchEtfComparisonCurve(activeRunId)),
  )

  if (runs.length === 0) {
    return (
      <div className="card">
        <h3>{t('etf.dash.curveTitle')}</h3>
        <p className="status">{t('etf.dash.curveEmpty')}</p>
      </div>
    )
  }

  return (
    <div className="card">
      <h3>{t('etf.dash.curveTitle')}</h3>
      <p className="subtitle">{t('etf.dash.curveDesc')}</p>
      <div className="runner-weekday-chips">
        {runs.map((run) => (
          <button
            key={run.id}
            type="button"
            className="chip"
            disabled={activeRunId === run.id}
            onClick={() => setPickedRunId(run.id)}
          >
            #{run.id} {run.name} · {fmtPct(run.alpha_vs_benchmark)}
          </button>
        ))}
      </div>
      <BacktestComparisonChart
        payload={curveResource.data}
        loading={curveResource.loading}
        error={curveResource.error}
        unavailableMessage={t('etf.dash.curveEmpty')}
      />
    </div>
  )
}

/**
 * The ETF dashboard: today's rotation signal, the selection and ranking, the
 * realised simulated ledger and the equity comparison. The model parameters and
 * the ranker registry live on `/etf/models`; the rankable pool is `/etf/universe`.
 */
export function EtfDashboardPage() {
  const { t } = useI18n()

  const signalResource = useApiResource<EtfSignalDto | null>('etf/signals/latest', () => fetchEtfLatestSignal())
  const signalHistoryResource = useApiResource<EtfSignalDto[]>('etf/signals?limit=10', () => fetchEtfSignals(10))
  const closedPositionsResource = useApiResource<EtfPositionDto[]>(
    'etf/positions/closed',
    () => fetchEtfClosedPositions(20),
  )
  const runsResource = useApiResource('etf/backtests?sort=alpha&n=5', () => fetchEtfBacktests({ limit: 5, sort: 'alpha' }))

  const signal = signalResource.data ?? null
  const signalHistory = signalHistoryResource.data ?? EMPTY_SIGNALS
  const closedPositions = closedPositionsResource.data ?? EMPTY_POSITIONS
  const runs = runsResource.data?.results ?? EMPTY_RUNS
  const rankings = signal?.rankings ?? EMPTY_RANKINGS

  const loadFailed = signalResource.error
    || signalHistoryResource.error
    || closedPositionsResource.error
    || runsResource.error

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

      {(signalHistoryResource.loading || closedPositionsResource.loading) && (
        <TableSkeleton columns={6} rows={3} />
      )}
      {!signalHistoryResource.loading && !closedPositionsResource.loading && (
        <LiveLedgerCard signals={signalHistory} closedPositions={closedPositions} />
      )}

      {runsResource.loading && <TableSkeleton columns={4} rows={2} />}
      {!runsResource.loading && <ComparisonCard runs={runs} />}
    </section>
  )
}
