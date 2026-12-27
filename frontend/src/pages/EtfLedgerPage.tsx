import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  createEtfBacktest,
  fetchEtfBacktest,
  fetchEtfBacktests,
  fetchEtfClosedPositions,
  fetchEtfComparisonCurve,
  fetchEtfLiveEquityCurve,
  fetchEtfReplayConfig,
  fetchEtfYearlyReturns,
  fmtPct,
  type EtfBacktestCreatePayload,
  type EtfBacktestDto,
  type EtfComparisonPayloadDto,
  type EtfPositionDto,
  type LiveEquityPayloadDto,
  type ReplayConfigDto,
  type YearlyReturnsPayloadDto,
} from '../lib/api'
import { BacktestComparisonChart } from '../components/charts/BacktestComparisonChart'
import { YearlyReturnsTable } from '../components/ledger/YearlyReturnsTable'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { EMPTY_POSITIONS, EMPTY_RUNS } from '../lib/emptyValues'
import { fmtNumber, readPath } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useRunPolling } from '../hooks/useRunPolling'
import { useI18n } from '../useI18n'

const REPLAY_NAME_PREFIX = 'sim-replay-etf-'
const REPLAY_POLL_MS = 5000

interface ClosedTradeRow {
  ts_code?: string
  name?: string
  entry_date?: string
  exit_date?: string | null
  pnl?: number | null
  return_pct?: number | null
  holding_sessions?: number | null
}

function closedTradesOf(run: EtfBacktestDto | null): ClosedTradeRow[] {
  const report = (run?.report ?? {}) as Record<string, unknown>
  const raw = report.closed_trades
  return Array.isArray(raw) ? (raw as ClosedTradeRow[]) : []
}

function MetricCard({ label, value }: { label: string; value: string }) {
  return (
    <article className="metric-card">
      <span>{label}</span>
      <strong>{value}</strong>
    </article>
  )
}

function ReplayMetrics({ run }: { run: EtfBacktestDto }) {
  const { t } = useI18n()
  return (
    <div className="metric-grid">
      <MetricCard label={t('etf.wb.colReturn')} value={fmtPct(run.total_return)} />
      <MetricCard label={t('backtest.annualizedReturn')} value={fmtPct(run.annualized_return)} />
      <MetricCard label={t('backtest.benchmarkReturn')} value={fmtPct(run.benchmark_return)} />
      <MetricCard label={t('ledger.stats.alpha')} value={fmtPct(run.alpha_vs_benchmark)} />
      <MetricCard label={t('backtest.maxDrawdown')} value={fmtPct(run.max_drawdown)} />
      <MetricCard label={t('backtest.sharpe')} value={fmtNumber(run.sharpe_ratio, 2)} />
      <MetricCard label={t('backtest.winRate')} value={fmtPct(run.win_rate)} />
      <MetricCard label={t('ledger.stats.fees')} value={fmtNumber(run.total_fees, 2)} />
    </div>
  )
}

function LiveStatsGrid({ live }: { live: LiveEquityPayloadDto }) {
  const { t } = useI18n()
  const stats = live.stats
  return (
    <div className="metric-grid">
      <MetricCard label={t('ledger.stats.equity')} value={fmtNumber(stats.equity_end, 2)} />
      <MetricCard label={t('ledger.stats.totalReturn')} value={fmtPct(stats.total_return)} />
      <MetricCard label={t('ledger.stats.benchmarkReturn')} value={fmtPct(stats.benchmark_return)} />
      <MetricCard label={t('ledger.stats.excessReturn')} value={fmtPct(stats.excess_return)} />
      <MetricCard label={t('ledger.stats.realisedPnl')} value={fmtNumber(stats.realised_pnl, 2)} />
      <MetricCard label={t('ledger.stats.unrealisedPnl')} value={fmtNumber(stats.open_unrealised_pnl, 2)} />
      <MetricCard label={t('ledger.stats.winRate')} value={fmtPct(stats.win_rate)} />
      <MetricCard label={t('ledger.stats.closedCount')} value={String(stats.closed_count)} />
      <MetricCard label={t('ledger.stats.openCount')} value={String(stats.open_count)} />
      <MetricCard label={t('backtest.maxDrawdown')} value={fmtPct(stats.max_drawdown)} />
      <MetricCard label={t('backtest.sharpe')} value={fmtNumber(stats.sharpe_ratio, 2)} />
      <MetricCard label={t('ledger.stats.fees')} value={fmtNumber(stats.total_fees, 2)} />
      <MetricCard label={t('ledger.stats.cash')} value={fmtNumber(stats.cash_end, 2)} />
      <MetricCard label={t('ledger.stats.deployed')} value={fmtPct(stats.deployed_pct)} />
    </div>
  )
}

function EtfOpenPositionsTable({ rows }: { rows: EtfPositionDto[] }) {
  const { t } = useI18n()
  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="subtitle">{t('ledger.live.positions')}</caption>
        <thead>
          <tr>
            <th>{t('etf.dash.colEtf')}</th>
            <th>{t('etf.dash.colEntryDate')}</th>
            <th>{t('etf.dash.colEntryPrice')}</th>
            <th>{t('ledger.col.shares')}</th>
            <th>{t('etf.dash.colWeight')}</th>
            <th>{t('ledger.col.livePrice')}</th>
            <th>{t('ledger.col.liveReturn')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const mark = readPath(row.metadata, ['live_mark'])
            return (
              <tr key={row.id}>
                <td>{row.etf_name} <span className="subtitle">{row.etf_ts_code}</span></td>
                <td>{row.entry_date}</td>
                <td>{fmtNumber(row.entry_price, 3)}</td>
                <td>{row.shares ?? '--'}</td>
                <td>{fmtPct(row.weight)}</td>
                <td>{fmtNumber(readPath(mark, ['price']), 3)}</td>
                <td>{fmtPct(readPath(mark, ['unrealized_return_pct']) as number | null | undefined)}</td>
              </tr>
            )
          })}
          {rows.length === 0 && (
            <tr>
              <td colSpan={7}>{t('ledger.live.noOpen')}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

function EtfClosedPositionsTable({ rows }: { rows: EtfPositionDto[] }) {
  const { t } = useI18n()
  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="subtitle">{t('ledger.live.closed')}</caption>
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
          {rows.map((row) => (
            <tr key={row.id}>
              <td>{row.etf_name} <span className="subtitle">{row.etf_ts_code}</span></td>
              <td>{row.entry_date}</td>
              <td>{row.exit_date ?? '--'}</td>
              <td>{fmtNumber(row.pnl, 2)}</td>
              <td>{fmtPct(row.return_pct)}</td>
              <td>{row.exit_reason || '--'}</td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={6}>{t('etf.dash.ledgerEmpty')}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

function ReplayTradesTable({ run }: { run: EtfBacktestDto }) {
  const { t } = useI18n()
  const trades = closedTradesOf(run)
  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="subtitle">{t('ledger.replay.trades')}</caption>
        <thead>
          <tr>
            <th>{t('etf.dash.colEtf')}</th>
            <th>{t('etf.dash.colEntryDate')}</th>
            <th>{t('etf.dash.colExitDate')}</th>
            <th>{t('etf.dash.colPnl')}</th>
            <th>{t('etf.dash.colReturn')}</th>
            <th>{t('ledger.col.holding')}</th>
          </tr>
        </thead>
        <tbody>
          {trades.map((row, index) => (
            <tr key={`${row.ts_code}-${row.entry_date}-${index}`}>
              <td>{row.name} <span className="subtitle">{row.ts_code}</span></td>
              <td>{row.entry_date}</td>
              <td>{row.exit_date ?? '--'}</td>
              <td>{fmtNumber(row.pnl, 2)}</td>
              <td>{fmtPct(row.return_pct)}</td>
              <td>{row.holding_sessions ?? '--'}</td>
            </tr>
          ))}
          {trades.length === 0 && (
            <tr>
              <td colSpan={6}>{t('ledger.replay.noTrades')}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

/**
 * The ETF 模拟持仓 page: a multi-year replay book (backtest caliber, clearly labelled as
 * containing in-sample components) and the live forward ledger (the out-of-sample record,
 * reconstructed read-only from the legs), strictly separated.
 */
export function EtfLedgerPage() {
  const { t } = useI18n()

  const configResource = useApiResource<ReplayConfigDto>('etf/replay-config', () => fetchEtfReplayConfig())
  const liveResource = useApiResource<LiveEquityPayloadDto>('etf/live-equity', () => fetchEtfLiveEquityCurve())
  const closedResource = useApiResource<EtfPositionDto[]>(
    'etf/positions/closed',
    () => fetchEtfClosedPositions(20),
  )
  const runsResource = useApiResource<EtfBacktestDto[]>('etf/replay-runs', async () => {
    const page = await fetchEtfBacktests({ limit: 20, name: REPLAY_NAME_PREFIX })
    return page.results
  })

  const config = configResource.data ?? null
  const live = liveResource.data ?? null
  const closedPositions = closedResource.data ?? EMPTY_POSITIONS
  const runs = runsResource.data ?? EMPTY_RUNS

  const [selectedRunId, setSelectedRunId] = useState<number | null>(null)
  const [capital, setCapital] = useState('')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [formReady, setFormReady] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    if (!config || formReady) return
    setCapital(String(config.defaults.initial_capital))
    setStartDate(config.defaults.start_date)
    setEndDate(config.defaults.end_date)
    setFormReady(true)
    if (selectedRunId === null && config.default_run_id !== null) {
      setSelectedRunId(config.default_run_id)
    }
  }, [config, formReady, selectedRunId])

  const activeRunId = selectedRunId
  const detailResource = useApiResource<EtfBacktestDto | null>(
    `etf/backtests/${activeRunId ?? 'none'}`,
    () => (activeRunId === null ? Promise.resolve(null) : fetchEtfBacktest(activeRunId)),
  )
  const run = detailResource.data ?? null
  useRunPolling(detailResource.refresh, run?.status, REPLAY_POLL_MS)

  const completed = run?.status === 'COMPLETED'
  const curveResource = useApiResource<EtfComparisonPayloadDto | null>(
    `etf/backtests/${activeRunId ?? 'none'}/curve/${completed ? 'done' : 'pending'}`,
    () => (activeRunId === null || !completed ? Promise.resolve(null) : fetchEtfComparisonCurve(activeRunId)),
  )
  const yearlyResource = useApiResource<YearlyReturnsPayloadDto | null>(
    `etf/backtests/${activeRunId ?? 'none'}/yearly/${completed ? 'done' : 'pending'}`,
    () => (activeRunId === null || !completed ? Promise.resolve(null) : fetchEtfYearlyReturns(activeRunId)),
  )

  const submitReplay = async () => {
    if (!config) return
    setSubmitting(true)
    setMessage(null)
    setSubmitError(null)
    try {
      const preset = config.preset_parameters ?? {}
      const payload: EtfBacktestCreatePayload = {
        name: `${REPLAY_NAME_PREFIX}${startDate}-${endDate}`,
        start_date: startDate,
        end_date: endDate,
        rebalance_frequency:
          (preset.rebalance_frequency as EtfBacktestCreatePayload['rebalance_frequency']) ?? 'MONTHLY',
        max_positions: Number(preset.max_positions ?? 3),
        momentum_lookback: Number(preset.momentum_lookback ?? 60),
        absolute_momentum_filter: Boolean(preset.absolute_momentum_filter ?? true),
        weighting: (preset.weighting as EtfBacktestCreatePayload['weighting']) ?? 'score',
        defensive_asset: typeof preset.defensive_asset === 'string' ? preset.defensive_asset : undefined,
        dedup_track_index: typeof preset.dedup_track_index === 'boolean' ? preset.dedup_track_index : undefined,
        max_per_category: typeof preset.max_per_category === 'number' ? preset.max_per_category : undefined,
        initial_capital: Number(capital),
        model_type: 'RULE',
      }
      const created = await createEtfBacktest(payload)
      setSelectedRunId(created.id)
      setMessage(t('ledger.replay.recomputeAccepted'))
      runsResource.refresh()
    } catch (caught) {
      const apiError = caught as { detail?: string; message?: string }
      setSubmitError(apiError?.detail || apiError?.message || t('ledger.replay.submitError'))
    } finally {
      setSubmitting(false)
    }
  }

  const runChoices = activeRunId !== null && run !== null && !runs.some((row) => row.id === activeRunId)
    ? [run, ...runs]
    : runs
  const presetEntries = Object.entries(config?.preset_parameters ?? {})
  const liveSeries = live?.series ?? []

  return (
    <section>
      <header className="page-header">
        <h2>{t('ledger.etf.title')}</h2>
        <p>{t('ledger.etf.desc')}</p>
      </header>

      <div className="card">
        <p className="subtitle">{t('ledger.freezeNote')}</p>
      </div>

      {/* ---- Replay book (backtest caliber) ---- */}
      <div className="card">
        <h3>{t('ledger.replay.title')} <span className="chip">{t('ledger.badge.replay')}</span></h3>
        <p className="subtitle">{t('ledger.replay.desc')}</p>
        <div className="runner-grid">
          <label>
            {t('ledger.replay.capital')}
            <input
              type="number"
              min={1}
              value={capital}
              onChange={(e) => setCapital(e.target.value)}
            />
          </label>
          <label>
            {t('ledger.replay.start')}
            <input
              type="date"
              min={config?.date_contract_floor}
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
            />
          </label>
          <label>
            {t('ledger.replay.end')}
            <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
          </label>
        </div>
        <p className="subtitle">
          {t('ledger.replay.preset')}：{presetEntries.length
            ? presetEntries.map(([key, value]) => `${key}=${String(value)}`).join(' · ')
            : '--'}
        </p>
        {config && startDate < config.date_contract_floor && (
          <p className="status disconnected">{t('ledger.replay.beforeFloor')}</p>
        )}
        <div className="runner-actions">
          <button type="button" disabled={submitting || !config} onClick={() => { void submitReplay() }}>
            {t('ledger.replay.recompute')}
          </button>
        </div>
        {message && <p className="status">{message}</p>}
        {submitError && <p className="status disconnected">{submitError}</p>}

        <div className="runner-weekday-chips">
          {runChoices.map((row) => (
            <button
              key={row.id}
              type="button"
              className="chip"
              disabled={activeRunId === row.id}
              onClick={() => setSelectedRunId(row.id)}
            >
              #{row.id} {row.name} · {row.status}
            </button>
          ))}
        </div>
        {runChoices.length === 0 && <p className="status">{t('ledger.replay.empty')}</p>}

        {detailResource.loading && !run && <TableSkeleton columns={4} rows={2} />}
        {run !== null && (
          <>
            <p className="subtitle">
              {t('ledger.replay.status')}：{run.status}
              {run.status !== 'COMPLETED' && run.status !== 'FAILED' && (
                <> · {t('ledger.replay.inFlight')}</>
              )}
            </p>
            {run.status === 'FAILED' && (
              <p className="status disconnected">{run.error_message || t('ledger.replay.failed')}</p>
            )}
            {completed && (
              <>
                <ReplayMetrics run={run} />
                <BacktestComparisonChart
                  payload={curveResource.data}
                  loading={curveResource.loading}
                  error={curveResource.error}
                  unavailableMessage={t('ledger.replay.curveUnavailable')}
                />
                <YearlyReturnsTable
                  rows={yearlyResource.data?.yearly ?? []}
                  loading={yearlyResource.loading}
                  error={yearlyResource.error}
                  emptyMessage={t('ledger.yearly.empty')}
                />
                <ReplayTradesTable run={run} />
              </>
            )}
          </>
        )}
      </div>

      {/* ---- Live forward book (out-of-sample) ---- */}
      <div className="card">
        <h3>{t('ledger.live.title')} <span className="chip">{t('ledger.badge.live')}</span></h3>
        <p className="subtitle">{t('ledger.live.desc')}</p>
        {live === null && liveResource.loading && <TableSkeleton columns={4} rows={3} />}
        {live === null && liveResource.error && (
          <p className="status disconnected">{t('ledger.live.loadError')}</p>
        )}
        {live !== null && (
          <>
            <p className="subtitle">
              {t('ledger.live.inception')}：{live.book.inception ?? '--'} ·{' '}
              {t('ledger.live.capitalBase')}：{fmtNumber(live.book.capital_base, 0)}
            </p>
            <LiveStatsGrid live={live} />
            {liveSeries.length > 0 ? (
              <BacktestComparisonChart
                payload={live}
                loading={liveResource.loading}
                error={liveResource.error}
                unavailableMessage={t('ledger.live.curveUnavailable')}
              />
            ) : (
              <p className="status">{live.message || t('ledger.live.empty')}</p>
            )}
            <YearlyReturnsTable rows={live.yearly} emptyMessage={t('ledger.yearly.empty')} />
            <EtfOpenPositionsTable rows={live.open_positions as unknown as EtfPositionDto[]} />
            <EtfClosedPositionsTable rows={closedPositions} />
          </>
        )}
      </div>

      <div className="runner-actions">
        <Link className="chip" to="/etf/backtest">{t('nav.etfBacktest')}</Link>
        <Link className="chip" to="/etf/models">{t('nav.etfModels')}</Link>
      </div>
    </section>
  )
}
