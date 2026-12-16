import type { MacroSnapshotDto } from './api'

/**
 * Publication lags, mirrored from `settings.MACRO_RELEASE_LAG_DAYS`.
 *
 * `apps/core/tests_macro_contract.py` compares this table to the server dict and
 * fails on a miss, so the two cannot drift silently. Keep the numbers as bare
 * digits — the Python reader parses `name: number` pairs.
 */
export const MACRO_RELEASE_LAG_DAYS: Record<string, number> = {
  pmi_manufacturing: 31,
  pmi_non_manufacturing: 31,
  cpi_yoy: 39,
  ppi_yoy: 39,
  fxcm_usdollar: 1,
  cny_usd: 1,
  cn10y_yield: 2,
  cn3y_yield: 2,
}

export type MacroSeriesField =
  | 'pmi_manufacturing'
  | 'pmi_non_manufacturing'
  | 'cpi_yoy'
  | 'ppi_yoy'
  | 'fxcm_usdollar'
  | 'cny_usd'
  | 'cn6m_yield'
  | 'cn1y_yield'
  | 'cn3y_yield'
  | 'cn5y_yield'
  | 'cn7y_yield'
  | 'cn10y_yield'
  | 'cn30y_yield'

export const RATE_TENOR_FIELDS: MacroSeriesField[] = [
  'cn6m_yield',
  'cn1y_yield',
  'cn3y_yield',
  'cn5y_yield',
  'cn7y_yield',
  'cn10y_yield',
  'cn30y_yield',
]

export function toNumber(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === '') {
    return null
  }
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

export function releaseLagDays(field: string): number {
  return MACRO_RELEASE_LAG_DAYS[field] ?? 35
}

export function valueOf(row: MacroSnapshotDto, field: MacroSeriesField): number | null {
  const record = row as unknown as Record<string, string | null | undefined>
  return toNumber(record[field])
}

/** The newest row that actually carries a value; NULL rows are stepped over. */
export function latestValue(
  rows: MacroSnapshotDto[],
  field: MacroSeriesField,
): { date: string; value: number } | null {
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const value = valueOf(rows[index], field)
    if (value !== null) {
      return { date: rows[index].date, value }
    }
  }
  return null
}

/** `count` most recent non-null values, oldest first. */
export function recentValues(
  rows: MacroSnapshotDto[],
  field: MacroSeriesField,
  count = 4,
): number[] {
  const values: number[] = []
  for (let index = rows.length - 1; index >= 0 && values.length < count; index -= 1) {
    const value = valueOf(rows[index], field)
    if (value !== null) {
      values.unshift(value)
    }
  }
  return values
}

/** Newest minus the value three published rows earlier (mirrors `pmi_delta_3m`). */
export function pmiDelta3m(
  rows: MacroSnapshotDto[],
  field: MacroSeriesField = 'pmi_manufacturing',
): number | null {
  const values = recentValues(rows, field, 4)
  if (values.length < 4) {
    return null
  }
  return Math.round((values[values.length - 1] - values[0]) * 100) / 100
}

export function rowScissors(row: MacroSnapshotDto): number | null {
  const cpi = valueOf(row, 'cpi_yoy')
  const ppi = valueOf(row, 'ppi_yoy')
  if (cpi === null || ppi === null) {
    return null
  }
  return Math.round((cpi - ppi) * 100) / 100
}

export function cpiPpiScissors(rows: MacroSnapshotDto[]): { date: string; value: number } | null {
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const value = rowScissors(rows[index])
    if (value !== null) {
      return { date: rows[index].date, value }
    }
  }
  return null
}

export function rowYieldSlope(row: MacroSnapshotDto): number | null {
  const ten = valueOf(row, 'cn10y_yield')
  const three = valueOf(row, 'cn3y_yield')
  if (ten === null || three === null) {
    return null
  }
  return Math.round((ten - three) * 10000) / 10000
}

export function yieldSlope10y3y(rows: MacroSnapshotDto[]): { date: string; value: number } | null {
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const value = rowYieldSlope(rows[index])
    if (value !== null) {
      return { date: rows[index].date, value }
    }
  }
  return null
}

/** Newest / four-rows-ago − 1, the same shape as `regime.py`'s `_trend`. */
export function trend3m(rows: MacroSnapshotDto[], field: MacroSeriesField): number | null {
  const values = recentValues(rows, field, 4)
  if (values.length < 4 || values[0] === 0) {
    return null
  }
  return Math.round((values[values.length - 1] / values[0] - 1) * 10000) / 10000
}

/** Rows shaped for recharts: one object per snapshot, `null` where a value is missing. */
export function chartRows(
  rows: MacroSnapshotDto[],
  fields: MacroSeriesField[],
): Array<Record<string, string | number | null>> {
  return rows.map((row) => {
    const point: Record<string, string | number | null> = { date: row.date }
    for (const field of fields) {
      point[field] = valueOf(row, field)
    }
    return point
  })
}
