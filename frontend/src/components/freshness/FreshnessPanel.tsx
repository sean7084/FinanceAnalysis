import type { FreshnessDomainDto, FreshnessReportDto } from '../../lib/api'
import { fmtDateTime, readPath } from '../../lib/format'
import { useI18n } from '../../useI18n'

// Module scope so a render that has no report yet does not create a fresh array.
const EMPTY_DOMAINS: FreshnessDomainDto[] = []

const STATUS_CLASSES: Record<string, string> = {
  ok: 'fresh-ok',
  stale: 'fresh-stale',
  missing: 'fresh-missing',
  not_due: 'fresh-not-due',
  unknown: 'fresh-unknown',
}

type Translate = (key: string) => string

function statusText(domain: FreshnessDomainDto, t: Translate): string {
  if (domain.status === 'ok') {
    return domain.latest ?? '--'
  }
  if (domain.status === 'stale') {
    // The expected date rides in the value as well as the detail line: on a red
    // card the pair "how far behind" and "behind what" is the actionable half.
    return [
      `${t('freshness.lagPrefix')} ${domain.lag_sessions ?? '--'} ${t('freshness.lagDays')}`,
      `${t('freshness.expected')} ${domain.expected ?? '--'}`,
    ].join(' · ')
  }
  if (domain.status === 'missing') {
    return t('freshness.missing')
  }
  if (domain.status === 'not_due') {
    return t('freshness.notDue')
  }
  return t('freshness.unknown')
}

/** The `last_attempt` block an `etf_signal` domain carries, when it failed. */
function lastAttemptLine(domain: FreshnessDomainDto, t: Translate): string | null {
  if (domain.key !== 'etf_signal') {
    return null
  }
  const attempt = readPath(domain.detail, ['last_attempt'])
  if (!attempt || typeof attempt !== 'object') {
    return null
  }
  const record = attempt as Record<string, unknown>
  // A successful attempt says nothing; the old banner only warned on a refusal,
  // and a green line on every card would train the reader to ignore it.
  if (!record.outcome || record.outcome === 'OK') {
    return null
  }
  return [
    t('freshness.lastAttempt'),
    String(record.outcome),
    String(record.reason_code ?? ''),
    fmtDateTime(record.created_at as string | null | undefined),
  ].filter(Boolean).join(' · ')
}

/**
 * The domain's expected production slot, rendered whatever the status is.
 *
 * A separate `<small>` rather than a suffix on `detail`: `.metric-detail` clamps
 * to one visual line, so anything appended would be truncated without a trace. The
 * bare `due_time` plus the explicit zone label, never `due_at` through
 * `fmtDateTime` -- that helper formats in the browser's zone, and a UTC+9 browser
 * would render 04:00 for a slot every runbook calls 03:00. `due_at` (the concrete
 * instant) rides in the line's `title` only.
 */
function dueLine(domain: FreshnessDomainDto, t: Translate): string | null {
  if (!domain.due_time) {
    return null
  }
  const slot = `${t('freshness.expectedAt')} ${domain.due_time} (${t('freshness.dueZone')})`
  return domain.beat_entry
    ? `${slot} · ${t('freshness.beatEntry')} ${domain.beat_entry}`
    : slot
}

/**
 * One card per freshness domain, including the healthy ones.
 *
 * A green beat entry is not evidence that anything ran, which is why the panel
 * shows every domain rather than only the red ones: "healthy" has to be visible
 * and distinguishable from "nothing is being checked".
 */
export function FreshnessPanel({ report }: { report: FreshnessReportDto | null }) {
  const { t } = useI18n()
  const domains = report?.domains ?? EMPTY_DOMAINS

  if (!report) {
    return null
  }

  return (
    <section className="freshness-panel">
      <h3>{t('freshness.title')}</h3>
      <p className="subtitle">{t('freshness.desc')}</p>
      <div className="metric-grid">
        {domains.map((domain) => {
          const labelKey = `freshness.domain.${domain.key}`
          const translated = t(labelKey)
          const label = translated === labelKey ? domain.label : translated
          const statusClass = STATUS_CLASSES[domain.status] ?? 'fresh-unknown'
          const detail = [
            `${t('freshness.expected')} ${domain.expected ?? '--'}`,
            `${t('freshness.threshold')} ${domain.stale_after_sessions}`,
            domain.reason_code,
          ].filter(Boolean).join(' · ')
          const attempt = lastAttemptLine(domain, t)
          const due = dueLine(domain, t)

          return (
            <article key={domain.key} className={`card metric-card ${statusClass}`}>
              <span>{label}</span>
              <strong>{statusText(domain, t)}</strong>
              <small className="metric-detail">{detail}</small>
              {attempt ? <small className="metric-detail">{attempt}</small> : null}
              {due ? <small className="metric-detail" title={domain.due_at ?? undefined}>{due}</small> : null}
            </article>
          )
        })}
        {domains.length === 0 && <p className="status">{t('common.noData')}</p>}
      </div>
    </section>
  )
}
