/**
 * Shared display formatting for the ETF pages and the dashboard.
 *
 * These helpers were extracted from ``EtfRotationPage`` when it was split into
 * the dashboard summary, ``/etf/models`` and ``/etf/universe``: the three pages
 * render the same DTOs, so the rules for turning a value into text have to live
 * in one module rather than drift apart.
 */

export type Translate = (key: string) => string

export function fmtNumber(value: unknown, digits = 4): string {
  if (value === null || value === undefined || value === '') {
    return '--'
  }
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed.toFixed(digits) : String(value)
}

/**
 * A snapshot timestamp rendered for a human, in the browser's zone.
 *
 * `date` is the data cut the signal was computed from; `created_at` is when the row was
 * written. Only the first is a trading session, so the two get different labels and
 * different formats -- an ISO date stays an ISO date, a timestamp becomes local.
 */
export function fmtDateTime(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') {
    return '--'
  }
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString()
}

/** Walk a dict-by-dict path, stopping at the first segment that is not an object. */
export function readPath(source: unknown, path: readonly string[]): unknown {
  let cursor: unknown = source
  for (const segment of path) {
    if (typeof cursor !== 'object' || cursor === null) {
      return undefined
    }
    cursor = (cursor as Record<string, unknown>)[segment]
  }
  return cursor
}

export function firstPresent(...values: unknown[]): unknown {
  return values.find((value) => value !== undefined && value !== null)
}

/**
 * A strategy knob rendered as text, whatever its type.
 *
 * The panel iterates `Object.entries(metadata.config)`, so a knob the backend adds later
 * arrives here with no frontend change and no label of its own -- which is why booleans
 * and numbers are formatted by type rather than by a per-key switch.
 */
export function fmtParamValue(value: unknown, t: Translate): string {
  if (value === null || value === undefined || value === '') {
    return '--'
  }
  if (typeof value === 'boolean') {
    return value ? t('common.yes') : t('common.no')
  }
  if (typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : fmtNumber(value)
  }
  if (typeof value === 'string') {
    return value
  }
  if (Array.isArray(value)) {
    return value.length ? value.map((item) => fmtParamValue(item, t)).join(', ') : '--'
  }
  try {
    // An empty dict means the backend stamped nothing yet, which reads as "--" rather
    // than as the braces the operator would otherwise try to interpret.
    return Object.keys(value as object).length ? JSON.stringify(value) : '--'
  } catch {
    return '--'
  }
}
