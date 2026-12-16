import {
  fetchEtfLatestSignal,
  fetchModelVersions,
  type EtfSignalDto,
  type ModelVersionDto,
} from '../lib/api'
import { ParamTable } from '../components/layout/ParamTable'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { EMPTY_OBJECT } from '../lib/emptyValues'
import { firstPresent, fmtParamValue, readPath } from '../lib/format'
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

const EMPTY_ETF_VERSIONS: ModelVersionDto[] = []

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

/**
 * ETF model status: the ranker registry and the strategy parameters behind the
 * latest signal. The signal, the ledger and the equity curve live on
 * `/etf/dashboard`; the rankable pool is `/etf/universe`.
 */
export function EtfModelsPage() {
  const { t } = useI18n()

  const signalResource = useApiResource<EtfSignalDto | null>('etf/signals/latest', () => fetchEtfLatestSignal())
  const signal = signalResource.data ?? null

  return (
    <section>
      <header className="page-header">
        <h2>{t('etf.models.title')}</h2>
        <p>{t('etf.models.desc')}</p>
      </header>

      {signalResource.error && <p className="status disconnected">{t('etf.dash.loadError')}</p>}

      <EtfRankersCard />

      {signalResource.loading && <TableSkeleton columns={3} rows={4} />}
      {!signalResource.loading && signal === null && (
        <div className="card">
          <h3>{t('etf.dash.signalTitle')}</h3>
          <p className="status">{t('etf.dash.signalEmpty')}</p>
        </div>
      )}
      {signal !== null && <ModelParamsCard signal={signal} />}
    </section>
  )
}
