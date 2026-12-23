import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  createBacktestRun,
  fetchBacktestComparisonCurve,
  fetchBacktestRun,
  fetchBacktestRuns,
  fetchBacktestTrades,
  fetchBacktestYearlyReturns,
  fetchStockLiveEquityCurve,
  fetchStockPositions,
  fetchStockReplayConfig,
  fmtPct,
  type BacktestComparisonPayloadDto,
  type BacktestCreatePayload,
  type BacktestRunDto,
  type BacktestTradeDto,
  type LiveEquityPayloadDto,
  type ReplayConfigDto,
  type StockPositionDto,
  type YearlyReturnsPayloadDto,
} from '../lib/api'
import { BacktestComparisonChart } from '../components/charts/BacktestComparisonChart'
import { YearlyReturnsTable } from '../components/ledger/YearlyReturnsTable'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { LedgerConfigCard } from '../components/stock/LedgerConfigCard'
import { fmtNumber, readPath } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useRunPolling } from '../hooks/useRunPolling'
import { useI18n } from '../useI18n'

const REPLAY_NAME_PREFIX = 'sim-replay-stock-'
const REPLAY_POLL_MS = 10000
const EMPTY_POSITIONS: StockPositionDto[] = []
const EMPTY_RUNS: BacktestRunDto[] = []
const EMPTY_TRADES: BacktestTradeDto[] = []
const TRADE_DISPLAY_LIMIT = 200

function MetricCard({ label, value }: { label: string; value: string }) {
  return (
    <article className="metric-card">
      <span>{label}</span>
      <strong>{value}</strong>
    </article>
  )
}

function ReplayMetrics({ run }: { run: BacktestRunDto }) {
  const { t } = useI18n()
  return (
    <div className="metric-grid">
      <MetricCard label={t('etf.wb.colReturn')} value={fmtPct(run.total_return)} />
      <MetricCard label={t('backtest.annualizedReturn')} value={fmtPct(run.annualized_return)} />
      <MetricCard label={t('backtest.maxDrawdown')} value={fmtPct(run.max_drawdown)} />
      <MetricCard label={t('backtest.sharpe')} value={fmtNumber(run.sharpe_ratio, 2)} />
      <MetricCard label={t('backtest.winRate')} value={fmtPct(run.win_rate)} />
      <MetricCard label={t('ledger.stats.trades')} value={String(run.total_trades)} />
      <MetricCard label={t('ledger.stats.equity')} value={fmtNumber(run.final_value, 2)} />
      <MetricCard label={t('ledger.replay.capital')} value={fmtNumber(run.initial_capital, 0)} />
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

function StockPositionsTable({ rows, caption, empty }: {
  rows: StockPositionDto[]
  caption: string
  empty: string
}) {
  const { t } = useI18n()
  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="subtitle">{caption}</caption>
        <thead>
          <tr>
            <th>{t('stock.summary.colSymbol')}</th>
            <th>{t('stock.summary.colName')}</th>
            <th>{t('stock.summary.colEntryDate')}</th>
            <th>{t('stock.summary.colEntryPrice')}</th>
            <th>{t('ledger.col.shares')}</th>
            <th>{t('stock.summary.colWeight')}</th>
            <th>{t('ledger.col.livePrice')}</th>
            <th>{t('ledger.col.liveReturn')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const mark = readPath(row.metadata, ['live_mark'])
            return (
              <tr key={row.id}>
                <td>
                  <Link to={`/stock/detail/${row.asset_symbol}`}>{row.asset_symbol}</Link>
                </td>
                <td>{row.asset_name}</td>
                <td>{row.entry_date}</td>
                <td>{fmtNumber(row.entry_price, 3)}</td>
                <td>{row.shares ?? '--'}</td>
                <td>{fmtNumber(row.weight ? row.weight * 100 : null, 1)}%</td>
                <td>{fmtNumber(readPath(mark, ['price']), 3)}</td>
                <td>{fmtPct(readPath(mark, ['unrealized_return_pct']) as number | null | undefined)}</td>
              </tr>
            )
          })}
          {rows.length === 0 && (
            <tr>
              <td colSpan={8}>{empty}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

function ReplayTradesTable({ trades }: { trades: BacktestTradeDto[] }) {
  const { t } = useI18n()
  const visible = trades.slice(0, TRADE_DISPLAY_LIMIT)
  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="subtitle">
          {t('ledger.replay.trades')} ({trades.length})
        </caption>
        <thead>
          <tr>
            <th>{t('ledger.col.date')}</th>
            <th>{t('stock.summary.colSymbol')}</th>
            <th>{t('ledger.col.side')}</th>
            <th>{t('ledger.col.quantity')}</th>
            <th>{t('ledger.col.price')}</th>
            <th>{t('ledger.col.amount')}</th>
            <th>{t('etf.dash.colPnl')}</th>
            <th>{t('ledger.col.fee')}</th>
          </tr>
        </thead>
        <tbody>
          {visible.map((row) => (
            <tr key={row.id}>
              <td>{row.trade_date}</td>
              <td>{row.asset_symbol} <span className="subtitle">{row.asset_name}</span></td>
              <td>{row.side}</td>
              <td>{fmtNumber(row.quantity, 0)}</td>
              <td>{fmtNumber(row.price, 3)}</td>
              <td>{fmtNumber(row.amount, 2)}</td>
              <td>{fmtNumber(row.pnl, 2)}</td>
              <td>{fmtNumber(row.fee, 2)}</td>
            </tr>
          ))}
          {trades.length === 0 && (
            <tr>
              <td colSpan={8}>{t('ledger.replay.noTrades')}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

/**
 * The stock 模拟持仓 page: the multi-year replay book (backtest caliber) and the live
 * forward ledger (out-of-sample, reconstructed read-only), plus the ledger config that
 * moved here from the stock models page.
 */
export function StockLedgerPage() {
  const { t } = useI18n()

  const configResource = useApiResource<ReplayConfigDto>('stock/replay-config', () => fetchStockReplayConfig())
  const liveResource = useApiResource<LiveEquityPayloadDto>(
    'stock/live-equity',
    () => fetchStockLiveEquityCurve(),
  )
  const closedResource = useApiResource<StockPositionDto[]>(
    'stock/positions/closed',
    () => fetchStockPositions('CLOSED', 50),
  )
  const runsResource = useApiResource<BacktestRunDto[]>('stock/replay-runs', async () => {
    const rows = await fetchBacktestRuns(100)
    return rows.filter((row) => row.name.startsWith(REPLAY_NAME_PREFIX))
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
  const detailResource = useApiResource<BacktestRunDto | null>(
    `backtest/${activeRunId ?? 'none'}/detail`,
    () => (activeRunId === null ? Promise.resolve(null) : fetchBacktestRun(activeRunId)),
  )
  const run = detailResource.data ?? null
  useRunPolling(detailResource.refresh, run?.status, REPLAY_POLL_MS)

  const completed = run?.status === 'COMPLETED'
  const curveResource = useApiResource<BacktestComparisonPayloadDto | null>(
    `backtest/${activeRunId ?? 'none'}/curve/${completed ? 'done' : 'pending'}`,
    () => (activeRunId === null || !completed
      ? Promise.resolve(null)
      : fetchBacktestComparisonCurve(activeRunId)),
  )
  const yearlyResource = useApiResource<YearlyReturnsPayloadDto | null>(
    `backtest/${activeRunId ?? 'none'}/yearly/${completed ? 'done' : 'pending'}`,
    () => (activeRunId === null || !completed
      ? Promise.resolve(null)
      : fetchBacktestYearlyReturns(activeRunId)),
  )
  const tradesResource = useApiResource<BacktestTradeDto[]>(
    `backtest/${activeRunId ?? 'none'}/trades/${completed ? 'done' : 'pending'}`,
    () => (activeRunId === null || !completed
      ? Promise.resolve(EMPTY_TRADES)
      : fetchBacktestTrades(activeRunId)),
  )

  const submitReplay = async () => {
    if (!config || !config.preset_parameters) return
    setSubmitting(true)
    setMessage(null)
    setSubmitError(null)
    try {
      const payload: BacktestCreatePayload = {
        name: `${REPLAY_NAME_PREFIX}${startDate}-${endDate}`,
        strategy_type: 'PREDICTION_THRESHOLD',
        start_date: startDate,
        end_date: endDate,
        initial_capital: String(capital),
        parameters: config.preset_parameters as unknown as BacktestCreatePayload['parameters'],
      }
      const created = await createBacktestRun(payload)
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
  const liveOpen = (live?.open_positions ?? []) as unknown as StockPositionDto[]

  return (
    <section>
      <header className="page-header">
        <h2>{t('ledger.stock.title')}</h2>
        <p>{t('ledger.stock.desc')}</p>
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
        {config?.message && <p className="status">{config.message}</p>}
        <div className="runner-actions">
          <button
            type="button"
            disabled={submitting || !config || !config.preset_parameters}
            onClick={() => { void submitReplay() }}
          >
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
                <ReplayTradesTable trades={tradesResource.data ?? EMPTY_TRADES} />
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
            <StockPositionsTable
              rows={liveOpen}
              caption={t('ledger.live.positions')}
              empty={t('ledger.live.noOpen')}
            />
            <StockPositionsTable
              rows={closedPositions}
              caption={t('ledger.live.closed')}
              empty={t('ledger.live.noClosed')}
            />
          </>
        )}
      </div>

      <LedgerConfigCard />

      <div className="runner-actions">
        <Link className="chip" to="/stock/backtest">{t('nav.stockBacktest')}</Link>
        <Link className="chip" to="/stock/models">{t('nav.stockModels')}</Link>
      </div>
    </section>
  )
}
