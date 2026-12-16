import { useState } from 'react'
import {
  fetchEtfBacktests,
  fetchEtfClosedPositions,
  fetchEtfComparisonCurve,
  fetchEtfLatestSignal,
  fetchEtfSignals,
  fetchModelVersions,
  fmtPct,
  type EtfBacktestDto,
  type EtfComparisonPayloadDto,
  type EtfPositionDto,
  type EtfSignalDto,
  type ModelVersionDto,
} from '../lib/api'
import { BacktestComparisonChart } from '../components/charts/BacktestComparisonChart'
import { ParamTable } from '../components/layout/ParamTable'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import {
  EMPTY_OBJECT,
  EMPTY_POSITIONS,
  EMPTY_RANKINGS,
  EMPTY_RUNS,
  EMPTY_SIGNAL,
  EMPTY_SIGNALS,
} from '../lib/emptyValues'
import { firstPresent, fmtNumber, fmtParamValue, readPath } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

/**
 * The model and every concrete knob behind the signal on screen.
 *
 * `metadata.config` is rendered from `Object.entries`, not a hardcoded list: the backend
 * is still adding knobs (`dedup_track_index`, `max_per_category`, `kelly_fraction`), and
 * an operator reading the dashboard has to see the ones that exist today plus the ones
 * that arrive next week, without this file changing.
 */
function ModelParamsCard({ signal }: { signal: EtfSignalDto }) {
  const { t } = useI18n()
  const metadata = signal.metadata ?? EMPTY_OBJECT
  const config = (readPath(metadata, ['config']) ?? EMPTY_OBJECT) as Record<string, unknown>
  const ruleWeights = (readPath(metadata, ['scoring_metadata', 'rule_weights']) ?? EMPTY_OBJECT) as Record<string, unknown>

  const configRows = Object.entries(config).map(([key, value]) => ({
    key,
    label: key,
    value: fmtParamValue(value, t),
  }))

  const detailRows = [
    {
      key: 'momentum_column',
      label: t('etf.dash.momentumColumn'),
      value: fmtParamValue(firstPresent(readPath(metadata, ['scoring_metadata', 'momentum_column']), metadata['momentum_column']), t),
    },
    {
      key: 'relative_strength_column',
      label: t('etf.dash.relativeStrengthColumn'),
      value: fmtParamValue(readPath(metadata, ['scoring_metadata', 'relative_strength_column']), t),
    },
    {
      key: 'available_momentum_lookbacks',
      label: t('etf.dash.availableLookbacks'),
      value: fmtParamValue(readPath(metadata, ['scoring_metadata', 'available_momentum_lookbacks']), t),
    },
    {
      key: 'weight_momentum',
      label: t('etf.dash.weightMomentum'),
      value: fmtParamValue(ruleWeights['momentum'], t),
    },
    {
      key: 'weight_relative_strength',
      label: t('etf.dash.weightRelativeStrength'),
      value: fmtParamValue(ruleWeights['relative_strength'], t),
    },
    {
      key: 'weight_volatility_penalty',
      label: t('etf.dash.weightVolatilityPenalty'),
      value: fmtParamValue(ruleWeights['volatility_penalty'], t),
    },
    {
      key: 'weight_method',
      label: t('etf.dash.weightMethod'),
      value: fmtParamValue(firstPresent(metadata['weight_method'], config['weighting'], metadata['weighting']), t),
    },
    {
      key: 'qualified_count',
      label: t('etf.dash.qualifiedCount'),
      value: fmtParamValue(metadata['qualified_count'], t),
    },
    {
      key: 'absolute_momentum_excluded_count',
      label: t('etf.dash.absExcludedCount'),
      value: fmtParamValue(metadata['absolute_momentum_excluded_count'], t),
    },
    {
      key: 'defensive_reason',
      label: t('etf.dash.defensiveReason'),
      value: fmtParamValue(metadata['defensive_reason'], t),
    },
    {
      key: 'model_versions',
      label: t('etf.dash.modelVersions'),
      value: fmtParamValue(firstPresent(metadata['model_versions'], signal.model_version), t),
    },
  ]

  return (
    <div className="card">
      <h3>{t('etf.dash.paramsTitle')}</h3>
      <p className="subtitle">{t('etf.dash.paramsDesc')}</p>
      <div className="metric-grid">
        <article className="metric-card">
          <span>{t('etf.dash.modelType')}</span>
          <strong>{String(firstPresent(metadata['model_type'], signal.model_type) ?? '--')}</strong>
        </article>
        <article className="metric-card">
          <span>{t('etf.dash.modelVersion')}</span>
          <strong>{fmtParamValue(signal.model_version, t)}</strong>
        </article>
      </div>
      <ParamTable caption={t('etf.dash.configTitle')} rows={configRows} />
      <ParamTable caption={t('etf.dash.scoringTitle')} rows={detailRows} />
    </div>
  )
}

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
 * The ETF model and ledger page: today's selection and ranking, the strategy
 * parameters behind them, the realised simulated book, and the equity comparison.
 *
 * The signal's KPI cards and the open positions are the dashboard's summary; the
 * rankable pool is `/etf/universe`.
 */

const ETF_MODEL_TYPES = new Set(['ETF_RULE', 'ETF_LIGHTGBM', 'ETF_LSTM', 'ETF_ENSEMBLE'])

const ETF_MODEL_TYPE_LABELS: Record<string, string> = {
  ETF_RULE: 'ETF Rule Engine',
  ETF_LIGHTGBM: 'ETF LightGBM',
  ETF_LSTM: 'ETF LSTM',
  ETF_ENSEMBLE: 'ETF Ensemble',
}

function etfModelTypeLabel(value: string): string {
  return ETF_MODEL_TYPE_LABELS[value] ?? value
}

// `deployment_note` lives in the JSON `metadata` column, so its type is whatever
// the writer put there; anything that is not a string is not a note.
function deploymentNoteOf(row: ModelVersionDto): string {
  const note = row.metadata['deployment_note']
  return typeof note === 'string' ? note : ''
}

/**
 * The ETF ranker card. It used to sit on the stock model page, which rendered
 * ETF rows out of the shared ModelVersion table; it belongs on the ETF side.
 */
function EtfRankersCard() {
  const { t } = useI18n()
  const resource = useApiResource<ModelVersionDto[]>('models/etf-rankers', async () => {
    const versions = await fetchModelVersions(undefined, 20)
    return versions.filter((row) => ETF_MODEL_TYPES.has(row.model_type))
  })
  const etfVersions = resource.data ?? EMPTY_ETF_VERSIONS

  return (
    <div className="card">
      <h3>{t('models.etfRankers')}</h3>
      <p className="subtitle">{t('models.etfRankersDesc')}</p>
      {etfVersions.map((row) => {
        const note = deploymentNoteOf(row)
        return (
          <article className="runner-card" key={row.id}>
            <h3>
              {etfModelTypeLabel(row.model_type)} · {row.version}
              {' · '}
              <span className={row.is_active ? 'status connected' : 'status disconnected'}>
                {row.is_active ? t('models.active') : t('models.inactive')}
              </span>
            </h3>
            {note && <p className="status disconnected">{note}</p>}
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>{t('models.status')}</th>
                    <th>{t('models.window')}</th>
                    <th>{t('models.metric')}</th>
                    <th>{t('models.metricValue')}</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(row.metrics).map(([metric, value], index) => (
                    <tr key={metric}>
                      <td>{index === 0 ? row.status : ''}</td>
                      <td>
                        {index === 0
                          ? `${row.training_window_start ?? '--'} → ${row.training_window_end ?? '--'}`
                          : ''}
                      </td>
                      <td>{metric}</td>
                      <td>{String(value)}</td>
                    </tr>
                  ))}
                  {Object.keys(row.metrics).length === 0 && (
                    <tr>
                      <td colSpan={4}>{t('common.noData')}</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </article>
        )
      })}
      {etfVersions.length === 0 && !resource.loading && (
        <p className="subtitle">{t('models.etfRankersEmpty')}</p>
      )}
    </div>
  )
}

const EMPTY_ETF_VERSIONS: ModelVersionDto[] = []

export function EtfModelsPage() {
  const { t } = useI18n()

  const signalResource = useApiResource<EtfSignalDto | null>('etf/signals/latest', () => fetchEtfLatestSignal())
  // The ledger's two reads: what the strategy recently said, and the only rows that carry
  // realised pnl. Neither is derived from the other, so both are fetched independently.
  const signalHistoryResource = useApiResource<EtfSignalDto[]>('etf/signals?limit=10', () => fetchEtfSignals(10))
  const closedPositionsResource = useApiResource<EtfPositionDto[]>(
    'etf/positions/closed',
    () => fetchEtfClosedPositions(20),
  )
  // `sort=alpha` is server-side, and the leaderboard is a page of it rather than a
  // re-sort of a truncated page -- an aborted run with no metric must not head it.
  const runsResource = useApiResource('etf/backtests?sort=alpha&n=5', () => fetchEtfBacktests({ limit: 5, sort: 'alpha' }))

  const signal = signalResource.data ?? EMPTY_SIGNAL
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
        <h2>{t('etf.models.title')}</h2>
        <p>{t('etf.models.desc')}</p>
      </header>

      {loadFailed && <p className="status disconnected">{t('etf.dash.loadError')}</p>}

      <EtfRankersCard />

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
      {signal !== null && <ModelParamsCard signal={signal} />}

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
