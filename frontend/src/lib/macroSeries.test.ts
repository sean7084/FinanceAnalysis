import { describe, expect, it } from 'vitest'

import type { MacroSnapshotDto } from './api'
import {
  chartRows,
  cpiPpiScissors,
  latestValue,
  pmiDelta3m,
  trend3m,
  yieldSlope10y3y,
} from './macroSeries'

function row(date: string, values: Record<string, string | null> = {}): MacroSnapshotDto {
  return {
    id: 0,
    date,
    fxcm_usdollar: null,
    cny_usd: null,
    cn6m_yield: null,
    cn1y_yield: null,
    cn3y_yield: null,
    cn5y_yield: null,
    cn7y_yield: null,
    cn10y_yield: null,
    cn30y_yield: null,
    pmi_manufacturing: null,
    pmi_non_manufacturing: null,
    cpi_yoy: null,
    ppi_yoy: null,
    metadata: {},
    created_at: '',
    updated_at: '',
    ...values,
  } as unknown as MacroSnapshotDto
}

describe('macroSeries', () => {
  it('skips NULL rows when finding the latest value', () => {
    const rows = [
      row('2026-09-01', { pmi_manufacturing: '50.1' }),
      row('2026-10-01', { pmi_manufacturing: '50.5' }),
      row('2026-11-01', { pmi_manufacturing: null }),
    ]
    expect(latestValue(rows, 'pmi_manufacturing')).toEqual({ date: '2026-10-01', value: 50.5 })
  })

  it('computes the 3-month PMI delta from four published values', () => {
    const rows = [
      row('2026-06-01', { pmi_manufacturing: '50.0' }),
      row('2026-07-01', { pmi_manufacturing: '50.4' }),
      row('2026-08-01', { pmi_manufacturing: '50.9' }),
      row('2026-09-01', { pmi_manufacturing: '51.2' }),
    ]
    expect(pmiDelta3m(rows)).toBe(1.2)
  })

  it('returns null when there are fewer than four values', () => {
    const rows = [
      row('2026-08-01', { pmi_manufacturing: '50.0' }),
      row('2026-09-01', { pmi_manufacturing: '51.2' }),
    ]
    expect(pmiDelta3m(rows)).toBeNull()
  })

  it('computes the CPI-PPI scissors from the newest complete row', () => {
    const rows = [
      row('2026-08-01', { cpi_yoy: '1.2', ppi_yoy: '-1.4' }),
      row('2026-09-01', { cpi_yoy: '1.5', ppi_yoy: '-1.0' }),
      row('2026-10-01', { cpi_yoy: '1.7', ppi_yoy: null }),
    ]
    expect(cpiPpiScissors(rows)).toEqual({ date: '2026-09-01', value: 2.5 })
  })

  it('computes the 10y-3y slope', () => {
    const rows = [row('2026-09-01', { cn10y_yield: '2.5', cn3y_yield: '2.0' })]
    expect(yieldSlope10y3y(rows)).toEqual({ date: '2026-09-01', value: 0.5 })
  })

  it('computes the 3-month trend as newest over oldest minus one', () => {
    const rows = [
      row('2026-06-01', { cny_usd: '100' }),
      row('2026-07-01', { cny_usd: '102' }),
      row('2026-08-01', { cny_usd: '105' }),
      row('2026-09-01', { cny_usd: '110' }),
    ]
    expect(trend3m(rows, 'cny_usd')).toBe(0.1)
  })

  it('keeps a missing value as null in the chart rows instead of zero', () => {
    // The 2010 FXCM gap is adjudicated unavailable; a zero line would fabricate data.
    const rows = [
      row('2010-06-01', { fxcm_usdollar: null }),
      row('2011-01-01', { fxcm_usdollar: '93.53' }),
    ]
    const points = chartRows(rows, ['fxcm_usdollar'])
    expect(points[0].fxcm_usdollar).toBeNull()
    expect(points[1].fxcm_usdollar).toBe(93.53)
  })
})
