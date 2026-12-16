import { fetchMacroSnapshots, type MacroSnapshotDto } from '../lib/api'
import { MacroSeriesChart } from '../components/charts/MacroSeriesChart'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'
import { cpiPpiScissors, rowScissors, valueOf } from '../lib/macroSeries'

const EMPTY_ROWS: MacroSnapshotDto[] = []

export function MacroInflationPage() {
  const { t } = useI18n()
  const snapshots = useApiResource<MacroSnapshotDto[]>('macro/snapshots', () => fetchMacroSnapshots())
  const rows = snapshots.data ?? EMPTY_ROWS
  const scissors = cpiPpiScissors(rows)
  const data = rows.map((row) => ({
    date: row.date,
    cpi_yoy: valueOf(row, 'cpi_yoy'),
    ppi_yoy: valueOf(row, 'ppi_yoy'),
    scissors: rowScissors(row),
  }))

  return (
    <section>
      <header className="page-header">
        <h2>{t('macro.inflation.title')}</h2>
        <p>{t('macro.inflation.desc')}</p>
      </header>

      <div className="card">
        <h3>{t('macro.series.scissors')}</h3>
        <strong>{scissors ? scissors.value.toFixed(2) : '--'}</strong>
        {scissors ? <small className="metric-detail">{scissors.date}</small> : null}
      </div>

      <MacroSeriesChart
        title={t('macro.inflation.chartTitle')}
        data={data}
        series={[
          { key: 'cpi_yoy', label: t('macro.series.cpi') },
          { key: 'ppi_yoy', label: t('macro.series.ppi') },
          { key: 'scissors', label: t('macro.series.scissors') },
        ]}
        loading={snapshots.loading}
        error={snapshots.error ? t('macro.loadError') : null}
      />
    </section>
  )
}
