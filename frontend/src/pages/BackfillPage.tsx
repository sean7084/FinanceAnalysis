import { useEffect, useRef, useState } from 'react'
import {
  ApiRequestError,
  fetchCatchUpCurrent,
  fetchCatchUpGaps,
  fetchCatchUpRuns,
  fetchCatchUpSeries,
  triggerCatchUp,
  type CatchUpCurrentPassDto,
  type CatchUpGapEntryDto,
  type CatchUpRunDto,
  type CatchUpSeriesDto,
} from '../lib/api'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { fmtDateTime, fmtNumber } from '../lib/format'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

// Module scope, so a render that has no payload yet does not create fresh arrays.
const EMPTY_RUNS: CatchUpRunDto[] = []
const EMPTY_DOMAINS: CatchUpGapEntryDto[] = []
const EMPTY_SERIES: CatchUpSeriesDto[] = []

// The live pass changes on the order of the rows it writes, so 10 s matches the
// server-side TTL of `runs/current/`; polling faster would only re-read the memo.
const CURRENT_PASS_POLL_MS = 10_000
// When the lock is idle there is nothing to watch minute to minute. One probe a
// minute still picks up a beat-started pass without keeping the page busy.
const CURRENT_PASS_IDLE_POLL_EVERY = 6

type TriggerState =
  | { kind: 'accepted'; taskId: string | null; maxCalls: number; maxSeconds: number }
  | { kind: 'conflict' }
  | { kind: 'throttled'; detail: string | null }
  | { kind: 'error'; detail: string | null }
  | null

/** The `status connected` / `status disconnected` badge, keyed by outcome. */
function outcomeBadgeClass(outcome: string): string {
  if (outcome === 'OK' || outcome === 'NO_GAP') {
    return 'status connected'
  }
  if (outcome === 'FAILED') {
    return 'status disconnected'
  }
  return 'status'
}

/**
 * Read-only backfill surface plus one bounded trigger.
 *
 * The survey (`runs/gaps/`) costs no provider quota; the button spends real
 * TuShare quota, which is why it is the only write here and why the warning sits
 * next to it.
 */
export function BackfillPage() {
  const { t } = useI18n()
  const [runPage, setRunPage] = useState(1)
  const [runPageSize, setRunPageSize] = useState(20)
  const [triggerPending, setTriggerPending] = useState(false)
  const [triggerState, setTriggerState] = useState<TriggerState>(null)

  // All four loaders live in the page file on purpose: the latency harness only
  // greps `pages/*Page.tsx`, so a fetch hidden in a component would escape it.
  const gapsResource = useApiResource('catchup/runs/gaps', () => fetchCatchUpGaps())
  const runsResource = useApiResource('catchup/runs?page_size=200', () => fetchCatchUpRuns({ pageSize: 200 }))
  const seriesResource = useApiResource('catchup/series', () => fetchCatchUpSeries())
  const currentResource = useApiResource('catchup/runs/current', () => fetchCatchUpCurrent())

  const gaps = gapsResource.data
  const domains = gaps?.domains ?? EMPTY_DOMAINS
  const runs = runsResource.data?.results ?? EMPTY_RUNS
  const series = seriesResource.data ?? EMPTY_SERIES
  const current = currentResource.data

  // The poll effect mounts once, so it reads the newest payload and refresh closure
  // through refs instead of closing over a stale snapshot. Writing them in an effect
  // (not during render) keeps the interval's phase independent of re-renders.
  const currentRef = useRef<CatchUpCurrentPassDto | null>(null)
  const refreshCurrentRef = useRef(currentResource.refresh)
  useEffect(() => {
    currentRef.current = current
    refreshCurrentRef.current = currentResource.refresh
  })

  useEffect(() => {
    let idleTicks = 0
    const intervalId = window.setInterval(() => {
      // A hidden tab has no observer, and each tick spends a request.
      if (document.visibilityState !== 'visible') {
        return
      }
      if (!currentRef.current?.lock_holder) {
        idleTicks += 1
        if (idleTicks < CURRENT_PASS_IDLE_POLL_EVERY) {
          return
        }
      }
      idleTicks = 0
      refreshCurrentRef.current()
    }, CURRENT_PASS_POLL_MS)

    return () => {
      window.clearInterval(intervalId)
    }
  }, [])

  const lastRun = runs[0] ?? null
  const gapSeriesCount = domains.filter((entry) => entry.outcome === 'PARTIAL').length
  const totalUnits = domains.reduce(
    (total, entry) => total + (entry.units_remaining ?? 0), 0,
  )
  const totalEstimatedCalls = domains.reduce((total, entry) => total + entry.estimated_calls, 0)
  // The position of the newest evidence row in the registry, for the "reached X"
  // label. It is an index into an ordered list, never a share of the work done.
  const currentPosition = current?.current_series
    ? current.current_series.sequence.indexOf(current.current_series.series)
    : -1

  const totalRunPages = Math.max(1, Math.ceil(runs.length / runPageSize))
  const clampedRunPage = Math.min(runPage, totalRunPages)
  const pagedRuns = runs.slice((clampedRunPage - 1) * runPageSize, clampedRunPage * runPageSize)

  const loadError = gapsResource.error || runsResource.error || seriesResource.error
  const backendUnavailable = gapsResource.backendUnavailable
    || runsResource.backendUnavailable
    || seriesResource.backendUnavailable

  const handleTrigger = async () => {
    setTriggerPending(true)
    setTriggerState(null)
    try {
      const accepted = await triggerCatchUp()
      setTriggerState({
        kind: 'accepted',
        taskId: accepted.task_id,
        maxCalls: accepted.max_calls,
        maxSeconds: accepted.max_seconds,
      })
    } catch (caught) {
      const status = caught instanceof ApiRequestError ? caught.status : null
      const detail = caught instanceof ApiRequestError ? (caught.detail ?? null) : null
      if (status === 409) {
        // The 409 body names the holder, but `ApiRequestError` only keeps the
        // detail string; re-reading the survey is the documented way to see the
        // live lock without a second parsing path.
        gapsResource.refresh()
        setTriggerState({ kind: 'conflict' })
      } else if (status === 429) {
        setTriggerState({ kind: 'throttled', detail })
      } else {
        setTriggerState({ kind: 'error', detail })
      }
    } finally {
      setTriggerPending(false)
    }
  }

  return (
    <section>
      <header className="page-header">
        <h2>{t('backfill.title')}</h2>
        <p>{t('backfill.desc')}</p>
      </header>

      {gapsResource.loading && <TableSkeleton columns={6} rows={8} />}
      {loadError && (
        <div className="card">
          <p className="status disconnected">
            {backendUnavailable ? t('dash.backendDown') : t('backfill.loadError')}
          </p>
        </div>
      )}

      {gaps && (
        <div className="card">
          <h3>{t('backfill.overviewTitle')}</h3>
          <div className="metric-grid">
            <article className="metric-card">
              <span>{t('backfill.lastRun')}</span>
              <strong>
                {lastRun
                  ? `${lastRun.triggered_by} · ${lastRun.outcome}`
                  : t('backfill.lastRunNone')}
              </strong>
              <small className="metric-detail">
                {lastRun ? fmtDateTime(lastRun.started_at) : '--'}
              </small>
            </article>
            <article className="metric-card">
              <span>{t('backfill.gapSeries')}</span>
              <strong>{gapSeriesCount}</strong>
            </article>
            <article className="metric-card">
              <span>{t('backfill.unitsRemaining')}</span>
              <strong>{totalUnits}</strong>
            </article>
            <article className="metric-card">
              <span>{t('backfill.estimatedCalls')}</span>
              <strong>{totalEstimatedCalls}</strong>
            </article>
            <article className="metric-card">
              <span>{t('backfill.lockState')}</span>
              <strong>{gaps.lock_holder ?? t('backfill.lockIdle')}</strong>
            </article>
          </div>
        </div>
      )}

      <div className="card">
        <h3>{t('backfill.currentTitle')}</h3>
        {currentResource.error && (
          <p className="status disconnected">{t('backfill.currentLoadError')}</p>
        )}
        {!current && !currentResource.error && <TableSkeleton columns={5} rows={3} />}
        {current && (
          <>
            <div className="metric-grid">
              <article className="metric-card">
                <span>{t('backfill.lockState')}</span>
                <strong>
                  {current.in_flight
                    ? `${t('backfill.currentInFlight')} · ${current.lock_holder}`
                    : t('backfill.lockIdle')}
                </strong>
                <small className="metric-detail">{fmtDateTime(current.generated_at)}</small>
              </article>
              <article className="metric-card">
                <span>{t('backfill.currentReached')}</span>
                <strong>{current.current_series?.series ?? '--'}</strong>
                <small className="metric-detail">
                  {current.current_series && currentPosition >= 0
                    ? `${t('backfill.currentPosition')} ${currentPosition + 1}/${current.current_series.sequence.length}`
                    : t('backfill.currentNoPosition')}
                </small>
              </article>
              <article className="metric-card">
                <span>{t('backfill.currentBudget')}</span>
                <strong>
                  {fmtNumber(current.budget.max_calls, 0)} / {current.budget.max_seconds}s /{' '}
                  {current.budget.lock_seconds}s
                </strong>
              </article>
              <article className="metric-card">
                <span>{t('backfill.currentNextBeat')}</span>
                <strong>
                  {current.next_beat_fire
                    ? fmtDateTime(current.next_beat_fire)
                    : t('backfill.currentNextBeatNone')}
                </strong>
              </article>
            </div>

            {current.current_series && (
              <p className="subtitle">
                {t('backfill.currentSequence')}{' '}
                {current.current_series.sequence.map((name, index) => (
                  <span key={name}>
                    {index > 0 ? ' → ' : ''}
                    {name === current.current_series?.series ? <strong>{name}</strong> : name}
                  </span>
                ))}
              </p>
            )}

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>{t('backfill.colSeries')}</th>
                    <th>{t('backfill.colOutcome')}</th>
                    <th>{t('backfill.currentColUnitsDone')}</th>
                    <th>{t('backfill.colUnitsRemaining')}</th>
                    <th>{t('backfill.colEstimatedCalls')}</th>
                    <th>{t('backfill.currentColFinishedAt')}</th>
                  </tr>
                </thead>
                <tbody>
                  {current.progress.map((row) => (
                    <tr key={`${row.series}-${row.finished_at ?? ''}`}>
                      <td>{row.series}</td>
                      <td>{row.outcome}</td>
                      <td>{row.units_done}</td>
                      <td>{row.units_remaining}</td>
                      <td>{row.estimated_calls}</td>
                      <td>{fmtDateTime(row.finished_at)}</td>
                    </tr>
                  ))}
                  {current.progress.length === 0 && (
                    <tr>
                      <td colSpan={6}>{t('backfill.currentNoEvidence')}</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            <p className="subtitle">{t('backfill.currentUnavailableTitle')}</p>
            <ul className="subtitle">
              <li>{t('backfill.currentTimeUnknown')}</li>
              <li>{t('backfill.currentTaskUnknown')}</li>
            </ul>
          </>
        )}
      </div>

      {gaps && (
        <div className="card">
          <h3>{t('backfill.gapsTitle')}</h3>
          <p className="subtitle">
            {t('backfill.asOf')} {gaps.as_of} · {t('backfill.generatedAt')} {fmtDateTime(gaps.generated_at)}
            {' · '}{t('backfill.servedAt')} {fmtDateTime(gaps.served_at)}
            {gaps.cached ? ` · ${t('backfill.cachedNote')}` : ''}
          </p>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>{t('backfill.colSeries')}</th>
                  <th>{t('backfill.colPriority')}</th>
                  <th>{t('backfill.colLayer')}</th>
                  <th>{t('backfill.colOutcome')}</th>
                  <th>{t('backfill.colGapWindow')}</th>
                  <th>{t('backfill.colUnitsRemaining')}</th>
                  <th>{t('backfill.colDetail')}</th>
                </tr>
              </thead>
              <tbody>
                {domains.map((entry) => (
                  <tr key={entry.series}>
                    <td>{entry.series}</td>
                    <td>{entry.priority}</td>
                    <td>{entry.layer}</td>
                    <td>
                      <span className={entry.outcome === 'NO_GAP' ? 'status connected' : 'status disconnected'}>
                        {entry.outcome}
                      </span>
                    </td>
                    <td>
                      {entry.gap_start && entry.gap_end
                        ? `${entry.gap_start} → ${entry.gap_end}`
                        : '--'}
                    </td>
                    {/* PROBE_FAILED reports `null`, which reads as "unknown", never
                        as "0 remaining". */}
                    <td>
                      {entry.units_remaining === null
                        ? t('backfill.unitsUnknown')
                        : entry.units_remaining}
                    </td>
                    <td>{entry.detail}</td>
                  </tr>
                ))}
                {domains.length === 0 && (
                  <tr>
                    <td colSpan={7}>{t('common.noData')}</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <h3>{t('backfill.historyTitle')}</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{t('backfill.colSeries')}</th>
                <th>{t('backfill.colTriggeredBy')}</th>
                <th>{t('backfill.colOutcome')}</th>
                <th>{t('backfill.colCause')}</th>
                <th>{t('backfill.colGapStart')}</th>
                <th>{t('backfill.colGapEnd')}</th>
                <th>{t('backfill.colUnitsRemaining')}</th>
                <th>{t('backfill.colEstimatedCalls')}</th>
                <th>{t('backfill.colStartedAt')}</th>
                <th>{t('backfill.colFinishedAt')}</th>
              </tr>
            </thead>
            <tbody>
              {pagedRuns.map((row) => (
                <tr key={row.id}>
                  <td>{row.series}</td>
                  <td>{row.triggered_by}</td>
                  <td><span className={outcomeBadgeClass(row.outcome)}>{row.outcome}</span></td>
                  <td>{row.cause || '--'}</td>
                  <td>{row.gap_start ?? '--'}</td>
                  <td>{row.gap_end ?? '--'}</td>
                  <td>{row.units_remaining}</td>
                  <td>{row.estimated_calls}</td>
                  <td>{fmtDateTime(row.started_at)}</td>
                  <td>{fmtDateTime(row.finished_at)}</td>
                </tr>
              ))}
              {runs.length === 0 && !runsResource.loading && (
                <tr>
                  <td colSpan={10}>{t('common.noData')}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="table-pagination">
          <label>
            {t('backfill.entriesPerPage')}
            <select
              value={runPageSize}
              onChange={(event) => {
                setRunPageSize(Number(event.target.value))
                setRunPage(1)
              }}
            >
              <option value={10}>10</option>
              <option value={20}>20</option>
              <option value={50}>50</option>
              <option value={100}>100</option>
            </select>
          </label>
          <button
            type="button"
            disabled={clampedRunPage <= 1}
            onClick={() => setRunPage((value) => Math.max(1, value - 1))}
          >
            {t('backfill.prev')}
          </button>
          <span>{t('backfill.page')} {clampedRunPage}/{totalRunPages}</span>
          <button
            type="button"
            disabled={clampedRunPage >= totalRunPages}
            onClick={() => setRunPage((value) => Math.min(totalRunPages, value + 1))}
          >
            {t('backfill.next')}
          </button>
        </div>
      </div>

      <div className="card">
        <h3>{t('backfill.registryTitle')}</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{t('backfill.colName')}</th>
                <th>{t('backfill.colPriority')}</th>
                <th>{t('backfill.colLayer')}</th>
                <th>{t('backfill.colDependsOn')}</th>
                <th>{t('backfill.colCostShape')}</th>
                <th>{t('backfill.colDetectorClass')}</th>
                <th>{t('backfill.colBeatTask')}</th>
              </tr>
            </thead>
            <tbody>
              {series.map((row) => (
                <tr key={row.name}>
                  <td>{row.name}</td>
                  <td>{row.priority}</td>
                  <td>{row.layer}</td>
                  <td>{row.depends_on.length ? row.depends_on.join(', ') : '--'}</td>
                  <td>{row.cost_shape}</td>
                  <td>{row.detector_class}</td>
                  <td>{row.beat_task_name ?? '--'}</td>
                </tr>
              ))}
              {series.length === 0 && !seriesResource.loading && (
                <tr>
                  <td colSpan={7}>{t('common.noData')}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h3>{t('backfill.triggerTitle')}</h3>
        <p className="subtitle">{t('backfill.triggerQuotaWarning')}</p>
        <div className="runner-actions">
          <button type="button" disabled={triggerPending} onClick={handleTrigger}>
            {triggerPending ? t('backfill.triggerRunning') : t('backfill.triggerButton')}
          </button>
        </div>

        {triggerState?.kind === 'accepted' && (
          <p className="status connected">
            {t('backfill.triggerAccepted')} · {t('backfill.triggerTaskId')} {triggerState.taskId ?? '--'}
            {' · '}{t('backfill.triggerBudget')} {fmtNumber(triggerState.maxCalls, 0)} / {triggerState.maxSeconds}s
          </p>
        )}
        {triggerState?.kind === 'conflict' && (
          <p className="status disconnected">
            {t('backfill.triggerConflict')}
            {' · '}{t('backfill.triggerLockHolder')} {gaps?.lock_holder ?? '--'}
          </p>
        )}
        {triggerState?.kind === 'throttled' && (
          <p className="status disconnected">
            {t('backfill.triggerThrottled')}
            {triggerState.detail ? ` · ${triggerState.detail}` : ''}
          </p>
        )}
        {triggerState?.kind === 'error' && (
          <p className="status disconnected">
            {t('backfill.triggerFailed')}
            {triggerState.detail ? ` · ${triggerState.detail}` : ''}
          </p>
        )}
      </div>
    </section>
  )
}
