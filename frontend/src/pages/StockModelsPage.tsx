import { useMemo, useState } from 'react'
import {
  fetchEnsembleWeights,
  fetchLightGBMFeatureImportanceTrends,
  fetchLightGBMModels,
  fetchModelVersions,
  type FeatureImportanceTrendGroupDto,
  type EnsembleWeightSnapshotDto,
  type LightGBMModelArtifactDto,
  type ModelVersionDto,
  fetchStockLedgerConfig,
  saveStockLedgerConfig,
  type StockLedgerConfigDto,
} from '../lib/api'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

interface StockModelMonitoringData {
  modelVersions: ModelVersionDto[]
  lightgbmModels: LightGBMModelArtifactDto[]
  ensembleWeights: EnsembleWeightSnapshotDto[]
  featureTrends: FeatureImportanceTrendGroupDto[]
}

// Module scope so the "no rows yet" value keeps one identity, and so the label map
// is one object rather than a literal rebuilt per render.
const EMPTY_MONITORING: StockModelMonitoringData = {
  modelVersions: [],
  lightgbmModels: [],
  ensembleWeights: [],
  featureTrends: [],
}

// `model_type` is a Django enum, so the page would otherwise show `ETF_LIGHTGBM`
// to a user who has never seen that string anywhere else in the app.
const MODEL_TYPE_LABELS: Record<string, string> = {
  HEURISTIC: 'Heuristic',
  LIGHTGBM: 'LightGBM',
  LSTM: 'LSTM',
  ENSEMBLE: 'Ensemble',
  ETF_RULE: 'ETF Rule Engine',
  ETF_LIGHTGBM: 'ETF LightGBM',
  ETF_LSTM: 'ETF LSTM',
  ETF_ENSEMBLE: 'ETF Ensemble',
}

function modelTypeLabel(value: string): string {
  return MODEL_TYPE_LABELS[value] ?? value
}

function topFeatureSummary(featureImportance: Record<string, number>) {
  const entries = Object.entries(featureImportance)
    .sort((left, right) => right[1] - left[1])
    .slice(0, 3)

  if (entries.length === 0) {
    return '--'
  }

  return entries.map(([name, value]) => `${name} (${value.toFixed(2)})`).join(', ')
}

/**
 * Stock model status: registry, LightGBM artifacts, feature importance and
 * ensemble weights. The ETF ranker card moved to the ETF section.
 */

/**
 * The stock ledger's writable config: model source and exit rules.
 *
 * A write never rewrites history: it affects the next signal run. With no auth,
 * the optimistic-concurrency revision is the guard -- a 409 surfaces the conflict
 * and reloads the stored row instead of silently clobbering it.
 */
function LedgerConfigCard() {
  const { t } = useI18n()
  const resource = useApiResource<StockLedgerConfigDto>(
    'stock/ledger-config',
    () => fetchStockLedgerConfig(),
  )
  const [draft, setDraft] = useState<Partial<StockLedgerConfigDto> | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const config = resource.data ?? null
  const current = config ? { ...config, ...(draft ?? {}) } : null

  if (!current) {
    return (
      <div className="card">
        <h3>{t('stock.ledger.title')}</h3>
        {resource.loading && <TableSkeleton columns={4} rows={2} />}
        {resource.error && <p className="status disconnected">{t('stock.ledger.error')}</p>}
      </div>
    )
  }

  const update = (patchValue: Partial<StockLedgerConfigDto>) => setDraft({ ...(draft ?? {}), ...patchValue })

  const save = async () => {
    if (!config) {
      return
    }
    setSaving(true)
    setMessage(null)
    setError(null)
    try {
      await saveStockLedgerConfig({ ...current, revision: config.revision })
      setDraft(null)
      setMessage(t('stock.ledger.saved'))
      resource.refresh()
    } catch (saveError) {
      const status = (saveError as { status?: number })?.status
      if (status === 409) {
        setDraft(null)
        setError(t('stock.ledger.conflict'))
        resource.refresh()
      } else {
        setError(t('stock.ledger.error'))
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="card">
      <h3>{t('stock.ledger.title')}</h3>
      <p className="subtitle">{t('stock.ledger.desc')}</p>
      <div className="runner-grid">
        <label>
          {t('stock.ledger.driver')}
          <select value={current.driver} onChange={(e) => update({ driver: e.target.value })}>
            <option value="LIGHTGBM">LIGHTGBM</option>
            <option value="HEURISTIC">HEURISTIC</option>
            <option value="ENSEMBLE">ENSEMBLE</option>
          </select>
        </label>
        <label>
          {t('stock.ledger.horizon')}
          <select
            value={current.horizon_days}
            onChange={(e) => update({ horizon_days: Number(e.target.value) })}
          >
            <option value={3}>3</option>
            <option value={7}>7</option>
            <option value={30}>30</option>
          </select>
        </label>
        <label>
          {t('stock.ledger.topN')}
          <input type="number" min={1} max={50} value={current.top_n}
            onChange={(e) => update({ top_n: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.maxPositions')}
          <input type="number" min={1} max={50} value={current.max_positions}
            onChange={(e) => update({ max_positions: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.minUpProbability')}
          <input type="number" min={0} max={1} step={0.01} value={current.min_up_probability}
            onChange={(e) => update({ min_up_probability: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.capitalBase')}
          <input type="number" min={1} value={current.capital_base}
            onChange={(e) => update({ capital_base: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.exitMode')}
          <select value={current.exit_mode} onChange={(e) => update({ exit_mode: e.target.value })}>
            <option value="DISPLACED_BY_SIGNAL">DISPLACED_BY_SIGNAL</option>
            <option value="HOLDING_PERIOD">HOLDING_PERIOD</option>
            <option value="STOP_TARGET">STOP_TARGET</option>
          </select>
        </label>
        <label>
          {t('stock.ledger.holdingPeriod')}
          <input type="number" min={1} max={120} value={current.holding_period_days}
            onChange={(e) => update({ holding_period_days: Number(e.target.value) })} />
        </label>
      </div>
      <div className="runner-actions">
        <button type="button" disabled={saving} onClick={() => { void save() }}>
          {t('stock.ledger.save')}
        </button>
      </div>
      {message && <p className="status">{message}</p>}
      {error && <p className="status disconnected">{error}</p>}
    </div>
  )
}

export function StockModelsPage() {
  const { t } = useI18n()
  // One resource whose loader keeps the four calls in flight together: they all
  // describe the same thing (current model state), so they share one cache key
  // and one revalidation instead of four independent page-level effects.
  const resource = useApiResource<StockModelMonitoringData>('models/monitoring', async () => {
    const [versions, models, weights, trends] = await Promise.all([
      fetchModelVersions(undefined, 20),
      fetchLightGBMModels(20),
      fetchEnsembleWeights(20),
      fetchLightGBMFeatureImportanceTrends(undefined, 5, 5),
    ])
    return {
      modelVersions: versions,
      lightgbmModels: models,
      ensembleWeights: weights,
      featureTrends: trends.results,
    }
  })

  const { modelVersions, lightgbmModels, ensembleWeights, featureTrends } = resource.data ?? EMPTY_MONITORING

  const featureTrendRows = useMemo(() => {
    return featureTrends.flatMap((group) => {
      return group.feature_trends.map((trend) => {
        const latestSnapshot = trend.snapshots[trend.snapshots.length - 1]
        return {
          key: `${group.horizon_days}-${trend.feature_name}`,
          horizon: `${group.horizon_days}D`,
          feature: trend.feature_name,
          modelVersion: latestSnapshot?.model_version ?? '--',
          importance: latestSnapshot ? Number(latestSnapshot.importance_score).toFixed(3) : '--',
          rank: latestSnapshot?.importance_rank ?? '--',
          trainedAt: latestSnapshot?.trained_at?.slice(0, 10) ?? '--',
        }
      })
    })
  }, [featureTrends])

  return (
    <section>
      <header className="page-header">
        <h2>{t('models.title')}</h2>
        <p>{t('models.desc')}</p>
      </header>

      {resource.loading && <TableSkeleton columns={5} rows={4} />}
      {resource.error && (
        <p className="status disconnected">
          {t('models.loadError')}
        </p>
      )}

      <div className="card">
        <h3>{t('models.versions')}</h3>
        <table className="data-table">
          <thead>
            <tr>
              <th>{t('models.modelType')}</th>
              <th>{t('models.version')}</th>
              <th>{t('models.status')}</th>
              <th>{t('models.window')}</th>
              <th>{t('models.featureCount')}</th>
            </tr>
          </thead>
          <tbody>
            {modelVersions.map((row) => (
              <tr key={`${row.model_type}-${row.version}`}>
                <td>{modelTypeLabel(row.model_type)}</td>
                <td>{row.version}{row.is_active ? ` · ${t('models.active')}` : ''}</td>
                <td>{row.status}</td>
                <td>{row.training_window_start ?? '--'} → {row.training_window_end ?? '--'}</td>
                <td>{row.feature_schema.length}</td>
              </tr>
            ))}
            {modelVersions.length === 0 && !resource.loading && (
              <tr>
                <td colSpan={5}>{t('common.noData')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3>{t('models.lightgbmArtifacts')}</h3>
        <table className="data-table">
          <thead>
            <tr>
              <th>{t('models.horizon')}</th>
              <th>{t('models.version')}</th>
              <th>{t('models.accuracy')}</th>
              <th>{t('models.featureCount')}</th>
              <th>{t('models.topFeatures')}</th>
            </tr>
          </thead>
          <tbody>
            {lightgbmModels.map((row) => (
              <tr key={row.id}>
                <td>{row.horizon_days}D</td>
                <td>{row.version}{row.is_active ? ` · ${t('models.active')}` : ''}</td>
                <td>{Number(row.metrics_json.accuracy ?? 0).toFixed(3)}</td>
                <td>{row.feature_names.length}</td>
                <td>{topFeatureSummary(row.feature_importance)}</td>
              </tr>
            ))}
            {lightgbmModels.length === 0 && !resource.loading && (
              <tr>
                <td colSpan={5}>{t('common.noData')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3>{t('models.featureTrends')}</h3>
        <table className="data-table">
          <thead>
            <tr>
              <th>{t('models.horizon')}</th>
              <th>{t('models.feature')}</th>
              <th>{t('models.model')}</th>
              <th>{t('models.importance')}</th>
              <th>{t('models.rank')}</th>
              <th>{t('models.trainedAt')}</th>
            </tr>
          </thead>
          <tbody>
            {featureTrendRows.map((row) => (
              <tr key={row.key}>
                <td>{row.horizon}</td>
                <td>{row.feature}</td>
                <td>{row.modelVersion}</td>
                <td>{row.importance}</td>
                <td>{row.rank}</td>
                <td>{row.trainedAt}</td>
              </tr>
            ))}
            {featureTrendRows.length === 0 && !resource.loading && (
              <tr>
                <td colSpan={6}>{t('common.noData')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3>{t('models.ensembleWeights')}</h3>
        <table className="data-table">
          <thead>
            <tr>
              <th>{t('models.date')}</th>
              <th>{t('models.lightgbmWeight')}</th>
              <th>{t('models.heuristicWeight')}</th>
              <th>{t('models.lstmWeight')}</th>
              <th>{t('models.basisMetrics')}</th>
            </tr>
          </thead>
          <tbody>
            {ensembleWeights.map((row) => (
              <tr key={row.id}>
                <td>{row.date}</td>
                <td>{Number(row.lightgbm_weight).toFixed(4)}</td>
                <td>{Number(row.heuristic_weight).toFixed(4)}</td>
                <td>{Number(row.lstm_weight).toFixed(4)}</td>
                <td>{Object.entries(row.basis_metrics).map(([key, value]) => `${key}: ${Number(value).toFixed(3)}`).join(', ') || '--'}</td>
              </tr>
            ))}
            {ensembleWeights.length === 0 && !resource.loading && (
              <tr>
                <td colSpan={5}>{t('common.noData')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <LedgerConfigCard />
    </section>
  )
}
