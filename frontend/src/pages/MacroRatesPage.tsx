import { fetchMacroSnapshots, type MacroSnapshotDto } from '../lib/api'
import { MacroSeriesChart } from '../components/charts/MacroSeriesChart'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'
import { RATE_TENOR_FIELDS, rowYieldSlope, valueOf, yieldSlope10y3y } from '../lib/macroSeries'

const EMPTY_ROWS: MacroSnapshotDto[] = []

const TENOR_LABELS: Record<string, string> = {
  cn6m_yield: 'macro.series.cn6m',
  cn1y_yield: 'macro.series.cn1y',
  cn3y_yield: 'macro.series.cn3y',
  cn5y_yield: 'macro.series.cn5y',
  cn7y_yield: 'macro.series.cn7y',
  cn10y_yield: 'macro.series.cn10y',
  cn30y_yield: 'macro.series.cn30y',
}

export function MacroRatesPage() {
  const { t } = useI18n()
  const snapshots = useApiResource<MacroSnapshotDto[]>('macro/snapshots', () => fetchMacroSnapshots())
  const rows = snapshots.data ?? EMPTY_ROWS
  const slope = yieldSlope10y3y(rows)
  const data = rows.map((row) => {
    const point: Record<string, string | number | null> = { date: row.date }
    for (const field of RATE_TENOR_FIELDS) {
      point[field] = valueOf(row, field)
    }
    point.yield_slope = rowYieldSlope(row)
    return point
  })

  return (
    <section>
      <header className="page-header">
        <h2>{t('macro.rates.title')}</h2>
        <p>{t('macro.rates.desc')}</p>
      </header>

      <div className="card">
        <h3>{t('macro.series.slope')}</h3>
        <strong>{slope ? slope.value.toFixed(3) : '--'}</strong>
        {slope ? <small className="metric-detail">{slope.date}</small> : null}
      </div>

      <MacroSeriesChart
        title={t('macro.rates.chartTitle')}
        data={data}
        series={[
          ...RATE_TENOR_FIELDS.map((field) => ({
            key: field,
            label: t(TENOR_LABELS[field]),
          })),
          { key: 'yield_slope', label: t('macro.series.slope') },
        ]}
        loading={snapshots.loading}
        error={snapshots.error ? t('macro.loadError') : null}
      />
    </section>
  )
}
