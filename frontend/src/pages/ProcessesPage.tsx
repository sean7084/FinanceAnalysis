import { useMemo, useState } from 'react'
import {
  deleteBacktestRun,
  deleteEtfBacktest,
  fetchBacktestRunsByStatus,
  fetchBeatForecast,
  fetchCatchUpCurrent,
  fetchCeleryActive,
  fetchEtfBacktests,
  type BacktestRunDto,
  type CatchUpCurrentPassDto,
  type CeleryActiveDto,
  type CeleryActiveWorkerDto,
  type EtfBacktestDto,
} from '../lib/api'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { fmtDateTime } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

// Module scope, so a render that has no payload yet does not create fresh arrays.
const NO_PROGRESS_ROWS: CatchUpCurrentPassDto['progress'] = []
const NO_BACKTEST_RUNS: BacktestRunDto[] = []
const NO_ETF_RUNS: EtfBacktestDto[] = []

// One request per side: the endpoints accept a comma-separated status list, so
// FAILED/PAUSED/PENDING orphans are visible without mounting four more reads.
const ACTIVE_STATUSES = 'RUNNING,FAILED,PAUSED,PENDING'

type RunningBacktests = {
  stocks: BacktestRunDto[]
  etfs: EtfBacktestDto[]
}

interface RunningRunRow {
  key: string
  kind: 'stock' | 'etf'
  runId: number
  label: string
  statusLabel: string
  taskState: string
  age: number | null
  pendingAction: string
  hasStaleTaskOwner: boolean
}

/**
 * A run status rendered in the workbench's bracket convention.
 *
 * The same shape as `formatBacktestRunStatus` in `BacktestWorkbenchPage.tsx` --
 * `RUNNING (42% · owner gone)` -- but not imported from there: importing one page
 * from another would pull the whole workbench chunk (charts, runner form) into this
 * route for two string helpers. The ETF list serializer drops `report`, so an ETF row
 * simply carries fewer details, never a fabricated percentage.
 */
function runStatusLabel(
  run: { status: string; pending_control_action: string; has_stale_task_owner: boolean },
  progress: unknown,
  t: (key: string) => string,
): string {
  const details: string[] = []
  const completion = tradingDayCompletion(progress)
  if (completion) {
    details.push(completion)
  }
  if (run.has_stale_task_owner) {
    details.push(t('processes.ownerGone'))
  }
  const action = String(run.pending_control_action || '').trim().toUpperCase()
  if (action === 'PAUSE') {
    details.push(t('processes.pendingPause'))
  } else if (action === 'RESTART') {
    details.push(t('processes.pendingRestart'))
  } else if (action === 'DELETE') {
    details.push(t('processes.pendingRemove'))
  }
  return details.length ? `${run.status} (${details.join(' · ')})` : run.status
}

/** Processed trading days as a share of the plan, when the row reports both. */
function tradingDayCompletion(progress: unknown): string | null {
  if (typeof progress !== 'object' || progress === null) {
    return null
  }
  const record = progress as Record<string, unknown>
  const processed = Number(record.processed_trading_days)
  const total = Number(record.total_trading_days)
  if (!Number.isFinite(processed) || !Number.isFinite(total) || total <= 0) {
    return null
  }
  const percent = Math.round(Math.min(100, Math.max(0, (processed / total) * 100)) * 10) / 10
  return `${Number.isInteger(percent) ? percent.toFixed(0) : percent.toFixed(1)}%`
}

/** Whole minutes since a task claimed the row, or '--' when it has no stamp. */
function formatAge(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return '--'
  }
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) {
    return `${minutes}m`
  }
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
}

function normalizePendingAction(value: string | null | undefined): string {
  return String(value || '').trim().toUpperCase() || 'NONE'
}

// The workbench's gating expression, verbatim: a DELETE intent only blocks a live
// row; a stale owner unblocks it.
function canRemoveRow(row: RunningRunRow): boolean {
  return row.pendingAction !== 'DELETE' || row.hasStaleTaskOwner
}

/**
 * The live-state page: what runs now, what ran, and what will run.
 *
 * Four independent resources, all loaded here rather than in the helper components
 * the latency harness cannot see (`apps/core/tests_frontend.py` globs
 * `pages/*Page.tsx`). The page is a snapshot, not a monitor: only the manual button
 * re-probes the broker, because a Celery control broadcast on a refresh loop is the
 * one read here that can take the page down with the broker. Removing a row calls
 * the same DELETE the workbench uses: a live run only gets a delete request (202),
 * a dead row is deleted outright (204).
 */
export function ProcessesPage() {
  const { t } = useI18n()
  const [celeryNonce, setCeleryNonce] = useState(0)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [selected, setSelected] = useState<Record<string, boolean>>({})
  const [actionMessage, setActionMessage] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const catchupResource = useApiResource('catchup/runs/current', () => fetchCatchUpCurrent())
  // One hook, two list reads: `useApiResource` takes a single loader, so the stock
  // and ETF questions are combined here instead of mounting two sections that could
  // disagree about being loaded.
  const backtestsResource = useApiResource<RunningBacktests>(
    'processes/running-backtests',
    async () => {
      const [stocks, etfs] = await Promise.all([
        fetchBacktestRunsByStatus(ACTIVE_STATUSES, 50),
        fetchEtfBacktests({ status: ACTIVE_STATUSES, limit: 50 }),
      ])
      return { stocks: stocks.results, etfs: etfs.results }
    },
  )
  const scheduleResource = useApiResource('system/schedule', () => fetchBeatForecast())
  // The nonce is part of the key so the button starts a genuinely new request; the
  // loader then also asks the server to bypass its cache, or the answer would be the
  // same payload the previous click produced.
  const celeryResource = useApiResource<CeleryActiveDto>(
    `system/celery-active#${celeryNonce}`,
    () => fetchCeleryActive({ refresh: celeryNonce > 0 }),
  )

  const catchup = catchupResource.data
  const progressRows = catchup?.progress ?? NO_PROGRESS_ROWS
  const running = backtestsResource.data
  const stockRuns = running?.stocks ?? NO_BACKTEST_RUNS
  const etfRuns = running?.etfs ?? NO_ETF_RUNS
  const schedule = scheduleResource.data
  const celery = celeryResource.data

  const stockRows = useMemo<RunningRunRow[]>(() => stockRuns.map((run) => ({
    key: `stock-${run.id}`,
    kind: 'stock',
    runId: run.id,
    label: `#${run.id} ${run.name}`,
    statusLabel: runStatusLabel(run, run.report?.progress, t),
    taskState: run.task_state,
    age: run.task_age_seconds,
    pendingAction: normalizePendingAction(run.pending_control_action),
    hasStaleTaskOwner: Boolean(run.has_stale_task_owner),
  })), [stockRuns, t])

  const etfRows = useMemo<RunningRunRow[]>(() => etfRuns.map((run) => ({
    key: `etf-${run.id}`,
    kind: 'etf',
    runId: run.id,
    label: `#${run.id} ${run.name}`,
    statusLabel: runStatusLabel(run, undefined, t),
    taskState: run.task_state,
    age: run.task_age_seconds,
    pendingAction: normalizePendingAction(run.pending_control_action),
    hasStaleTaskOwner: Boolean(run.has_stale_task_owner),
  })), [etfRuns, t])

  const allRows = useMemo(() => [...stockRows, ...etfRows], [stockRows, etfRows])
  const selectedRows = allRows.filter((row) => selected[row.key])

  const deleteRun = async (row: RunningRunRow): Promise<'deleted' | 'requested'> => {
    const response = row.kind === 'etf'
      ? await deleteEtfBacktest(row.runId)
      : await deleteBacktestRun(row.runId)
    return response === null ? 'deleted' : 'requested'
  }

  const handleRemove = async (row: RunningRunRow) => {
    const confirmed = window.confirm(t('backtest.confirmRemove').replace('{run}', row.label))
    if (!confirmed) {
      return
    }
    setBusyKey(row.key)
    setActionMessage(null)
    setActionError(null)
    try {
      const outcome = await deleteRun(row)
      setActionMessage(
        outcome === 'deleted'
          ? t('processes.removeDone').replace('{run}', row.label)
          : t('processes.removeRequested').replace('{run}', row.label),
      )
      setSelected((current) => {
        const next = { ...current }
        delete next[row.key]
        return next
      })
      backtestsResource.refresh()
    } catch (error) {
      const detail = error instanceof Error ? error.message : t('processes.backtestsLoadError')
      setActionError(`${t('backtest.controlError')}: ${detail}`)
    } finally {
      setBusyKey(null)
    }
  }

  const handleBulkRemove = async () => {
    const targets = selectedRows.filter(canRemoveRow)
    if (targets.length === 0) {
      return
    }
    const confirmed = window.confirm(t('processes.bulkConfirm').replace('{count}', String(targets.length)))
    if (!confirmed) {
      return
    }
    setActionMessage(null)
    setActionError(null)
    let deleted = 0
    let requested = 0
    let failed = 0
    for (const row of targets) {
      setBusyKey(row.key)
      try {
        const outcome = await deleteRun(row)
        if (outcome === 'deleted') {
          deleted += 1
        } else {
          requested += 1
        }
      } catch {
        failed += 1
      }
    }
    setBusyKey(null)
    setSelected({})
    setActionMessage(
      t('processes.bulkResult')
        .replace('{deleted}', String(deleted))
        .replace('{requested}', String(requested))
        .replace('{failed}', String(failed)),
    )
    backtestsResource.refresh()
  }

  const tableProps = {
    selected,
    onToggle: (key: string) => setSelected((current) => ({ ...current, [key]: !current[key] })),
    onToggleAll: (rows: RunningRunRow[], next: boolean) => setSelected((current) => {
      const updated = { ...current }
      for (const row of rows) {
        if (next) {
          updated[row.key] = true
        } else {
          delete updated[row.key]
        }
      }
      return updated
    }),
    onRemove: handleRemove,
    busyKey,
    t,
  }

  const reachedIndex = catchup?.current_series
    ? catchup.current_series.sequence.indexOf(catchup.current_series.series)
    : -1

  return (
    <section>
      <header className="page-header">
        <h2>{t('processes.title')}</h2>
        <p>{t('processes.desc')}</p>
      </header>

      <div className="card">
        <h3>{t('processes.catchupTitle')}</h3>
        {catchupResource.loading && <TableSkeleton columns={4} rows={4} />}
        {catchupResource.error && (
          <p className="status disconnected">{t('processes.catchupLoadError')}</p>
        )}
        {catchup && (
          <>
            <div className="metric-grid">
              <article className="metric-card">
                <span>{t('processes.catchupLock')}</span>
                <strong>
                  {catchup.in_flight
                    ? `${t('processes.catchupInFlight')} · ${catchup.lock_holder}`
                    : t('processes.catchupIdle')}
                </strong>
                <small className="metric-detail">{fmtDateTime(catchup.generated_at)}</small>
              </article>
              <article className="metric-card">
                <span>{t('processes.catchupReached')}</span>
                <strong>{catchup.current_series?.series ?? '--'}</strong>
                <small className="metric-detail">
                  {catchup.current_series && reachedIndex >= 0
                    ? `${t('processes.catchupPosition')} ${reachedIndex + 1}/${catchup.current_series.sequence.length}`
                    : t('processes.catchupNoPosition')}
                </small>
              </article>
              <article className="metric-card">
                <span>{t('processes.catchupBudget')}</span>
                <strong>
                  {catchup.budget.max_calls} / {catchup.budget.max_seconds}s / {catchup.budget.lock_seconds}s
                </strong>
              </article>
              <article className="metric-card">
                <span>{t('processes.catchupNextBeat')}</span>
                <strong>{catchup.next_beat_fire ? fmtDateTime(catchup.next_beat_fire) : '--'}</strong>
                <small className="metric-detail">
                  {catchup.next_beat_fire ? '' : t('processes.catchupNextBeatNone')}
                </small>
              </article>
            </div>
            {catchup.current_series && (
              <p className="subtitle">
                {t('processes.catchupRegistry')}{' '}
                {catchup.current_series.sequence.map((name, index) => (
                  <span key={name}>
                    {index > 0 ? ' → ' : ''}
                    {name === catchup.current_series?.series ? <strong>{name}</strong> : name}
                  </span>
                ))}
              </p>
            )}
            <h4>{t('processes.catchupEvidenceTitle')}</h4>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>{t('processes.colSeries')}</th>
                    <th>{t('processes.colOutcome')}</th>
                    <th>{t('processes.colUnitsDone')}</th>
                    <th>{t('processes.colUnitsRemaining')}</th>
                    <th>{t('processes.colFinishedAt')}</th>
                  </tr>
                </thead>
                <tbody>
                  {progressRows.map((row) => (
                    <tr key={`${row.series}-${row.finished_at ?? ''}`}>
                      <td>{row.series}</td>
                      <td>{row.outcome}</td>
                      <td>{row.units_done}</td>
                      <td>{row.units_remaining}</td>
                      <td>{fmtDateTime(row.finished_at)}</td>
                    </tr>
                  ))}
                  {progressRows.length === 0 && (
                    <tr>
                      <td colSpan={5}>{t('processes.catchupNoEvidence')}</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>

      <div className="card">
        <h3>{t('processes.backtestsTitle')}</h3>
        <p className="subtitle">
          {t('processes.autoCleanupTitle')}: {t('processes.autoCleanupPolicy')}
        </p>
        <div className="runner-actions">
          <button type="button" onClick={backtestsResource.refresh}>
            {t('processes.refresh')}
          </button>
          <button
            type="button"
            disabled={busyKey !== null || selectedRows.length === 0}
            onClick={() => { void handleBulkRemove() }}
          >
            {t('processes.bulkRemove').replace('{count}', String(selectedRows.length))}
          </button>
        </div>
        {actionMessage && <p className="status">{actionMessage}</p>}
        {actionError && <p className="status disconnected">{actionError}</p>}
        {backtestsResource.loading && <TableSkeleton columns={6} rows={4} />}
        {backtestsResource.error && (
          <p className="status disconnected">{t('processes.backtestsLoadError')}</p>
        )}
        {running && (
          <>
            <h4>{t('processes.backtestsStocks')}</h4>
            <RunningRunTable
              rows={stockRows}
              empty={t('processes.backtestsNone')}
              {...tableProps}
            />
            <h4>{t('processes.backtestsEtf')}</h4>
            <RunningRunTable
              rows={etfRows}
              empty={t('processes.backtestsNone')}
              {...tableProps}
            />
          </>
        )}
      </div>

      <div className="card">
        <h3>{t('processes.scheduleTitle')}</h3>
        {scheduleResource.loading && <TableSkeleton columns={5} rows={6} />}
        {scheduleResource.error && (
          <p className="status disconnected">{t('processes.scheduleLoadError')}</p>
        )}
        {schedule && (
          <>
            <p className="subtitle">
              {t('processes.scheduleWindow')} {fmtDateTime(schedule.window.start)} →{' '}
              {fmtDateTime(schedule.window.end)} · {t('processes.scheduleTotal')}{' '}
              {schedule.total_occurrences}
            </p>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>{t('processes.scheduleColNext')}</th>
                    <th>{t('processes.scheduleColEntry')}</th>
                    <th>{t('processes.scheduleColCount')}</th>
                    <th>{t('processes.scheduleColLast')}</th>
                  </tr>
                </thead>
                <tbody>
                  {schedule.entries.map((entry) => (
                    <tr key={entry.name}>
                      <td>{entry.next_fire ? fmtDateTime(entry.next_fire) : t('processes.scheduleNoneShort')}</td>
                      <td>
                        {entry.name}
                        {!entry.predicted && (
                          <small className="metric-detail"> {t('processes.scheduleNotPredicted')}</small>
                        )}
                      </td>
                      <td>
                        {entry.occurrence_count}
                        {entry.occurrences_truncated && (
                          <small className="metric-detail"> {t('processes.scheduleTruncated')}</small>
                        )}
                      </td>
                      <td>
                        {entry.never_ran
                          ? t('processes.scheduleNeverRan')
                          : fmtDateTime(entry.last_run_at)}
                        {entry.occurrences.length > 0 && (
                          <small className="metric-detail">
                            {' '}
                            {t('processes.scheduleOccurrences')}:{' '}
                            {entry.occurrences.slice(0, 3).map((instant) => fmtDateTime(instant)).join(' · ')}
                          </small>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>

      <div className="card">
        <h3>{t('processes.celeryTitle')}</h3>
        <div className="runner-actions">
          <button
            type="button"
            disabled={celeryResource.loading || celeryResource.isRefreshing}
            onClick={() => setCeleryNonce((value) => value + 1)}
          >
            {celeryResource.isRefreshing ? t('processes.celeryRefreshing') : t('processes.celeryRefresh')}
          </button>
        </div>
        {celeryResource.loading && <TableSkeleton columns={4} rows={3} />}
        {celeryResource.error && (
          <p className="status disconnected">{t('processes.celeryLoadError')}</p>
        )}
        {celery && !celery.available && (
          <p className="status disconnected">
            {t('processes.celeryUnavailable')}
            {celery.reason ? ` · ${celery.reason}` : ''}
          </p>
        )}
        {celery && celery.available && <CeleryActiveTable payload={celery} t={t} />}
      </div>
    </section>
  )
}

function RunningRunTable({
  rows,
  empty,
  selected,
  onToggle,
  onToggleAll,
  onRemove,
  busyKey,
  t,
}: {
  rows: RunningRunRow[]
  empty: string
  selected: Record<string, boolean>
  onToggle: (key: string) => void
  onToggleAll: (rows: RunningRunRow[], next: boolean) => void
  onRemove: (row: RunningRunRow) => Promise<void>
  busyKey: string | null
  t: (key: string) => string
}) {
  const allSelected = rows.length > 0 && rows.every((row) => Boolean(selected[row.key]))
  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            <th>
              <input
                type="checkbox"
                aria-label={t('processes.selectAll')}
                checked={allSelected}
                onChange={(event) => onToggleAll(rows, event.target.checked)}
              />
            </th>
            <th>{t('processes.colRun')}</th>
            <th>{t('processes.colStatus')}</th>
            <th>{t('processes.colTask')}</th>
            <th>{t('processes.colOwnerAge')}</th>
            <th>{t('processes.colActions')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const removable = canRemoveRow(row)
            return (
              <tr key={row.key}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`${t('processes.selectRow')} ${row.label}`}
                    checked={Boolean(selected[row.key])}
                    onChange={() => onToggle(row.key)}
                  />
                </td>
                <td>{row.label}</td>
                <td>{row.statusLabel}</td>
                <td>{row.taskState || '--'}</td>
                <td>{formatAge(row.age)}</td>
                <td>
                  <button
                    type="button"
                    className="chip"
                    disabled={busyKey !== null || !removable}
                    onClick={() => { void onRemove(row) }}
                  >
                    {t('backtest.actionRemove')}
                  </button>
                </td>
              </tr>
            )
          })}
          {rows.length === 0 && (
            <tr>
              <td colSpan={6}>{empty}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

function CeleryActiveTable({
  payload,
  t,
}: {
  payload: CeleryActiveDto
  t: (key: string) => string
}) {
  const workers: CeleryActiveWorkerDto[] = payload.workers ?? []
  const taskCount = payload.task_count ?? 0
  return (
    <>
      <p className="subtitle">
        {t('processes.celeryWorkers')} {workers.length} · {t('processes.celeryTaskCount')} {taskCount}
        {payload.generated_at ? ` · ${fmtDateTime(payload.generated_at)}` : ''}
      </p>
      {taskCount === 0 && <p className="subtitle">{t('processes.celeryNoTasks')}</p>}
      {taskCount > 0 && (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{t('processes.celeryColWorker')}</th>
                <th>{t('processes.celeryColTask')}</th>
                <th>{t('processes.celeryColQueue')}</th>
                <th>{t('processes.celeryColStarted')}</th>
              </tr>
            </thead>
            <tbody>
              {workers.flatMap((worker) =>
                worker.tasks.map((task) => (
                  <tr key={`${worker.name}-${task.id}`}>
                    <td>{worker.name}</td>
                    <td>{task.name || task.id}</td>
                    <td>{task.queue ?? '--'}</td>
                    <td>
                      {task.time_start === null || task.time_start === undefined
                        ? '--'
                        : fmtDateTime(task.time_start * 1000)}
                    </td>
                  </tr>
                )),
              )}
            </tbody>
          </table>
        </div>
      )}
      {(payload.limits ?? []).length > 0 && (
        <>
          <p className="subtitle">{t('processes.celeryLimits')}</p>
          <ul className="subtitle">
            {(payload.limits ?? []).map((limit) => (
              <li key={limit}>{limit}</li>
            ))}
          </ul>
        </>
      )}
    </>
  )
}
