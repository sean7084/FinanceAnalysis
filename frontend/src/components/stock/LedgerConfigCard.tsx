import { useState } from 'react'
import {
  fetchStockLedgerConfig,
  saveStockLedgerConfig,
  type StockLedgerConfigDto,
} from '../../lib/api'
import { TableSkeleton } from '../layout/TableSkeleton'
import { useApiResource } from '../../hooks/useApiResource'
import { useI18n } from '../../useI18n'

/**
 * The stock ledger's writable config: model source and exit rules.
 *
 * Moved from the stock models page to the 模拟持仓 page when the ledger got its own
 * page. A write never rewrites history: it affects the next signal run. With no auth,
 * the optimistic-concurrency revision is the guard -- a 409 surfaces the conflict
 * and reloads the stored row instead of silently clobbering it.
 */
export function LedgerConfigCard() {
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
