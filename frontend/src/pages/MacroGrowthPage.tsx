import { fetchMacroSnapshots, type MacroSnapshotDto } from '../lib/api'
import { MacroSeriesChart } from '../components/charts/MacroSeriesChart'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'
import { chartRows, pmiDelta3m } from '../lib/macroSeries'

const EMPTY_ROWS: MacroSnapshotDto[] = []

export function MacroGrowthPage() {
  const { t } = useI18n()
  const snapshots = useApiResource<MacroSnapshotDto[]>('macro/snapshots', () => fetchMacroSnapshots())
  const rows = snapshots.data ?? EMPTY_ROWS
  const delta = pmiDelta3m(rows)
  const data = chartRows(rows, ['pmi_manufacturing', 'pmi_non_manufacturing'])

  return (
    <section>
      <header className="page-header">
        <h2>{t('macro.growth.title')}</h2>
        <p>{t('macro.growth.desc')}</p>
      </header>

      <div className="card">
        <h3>{t('macro.delta3m')}</h3>
        <strong>{delta !== null ? delta.toFixed(2) : '--'}</strong>
      </div>

      <MacroSeriesChart
        title={t('macro.growth.chartTitle')}
        data={data}
        series={[
          { key: 'pmi_manufacturing', label: t('macro.series.pmiMfg') },
          { key: 'pmi_non_manufacturing', label: t('macro.series.pmiNonMfg') },
        ]}
        loading={snapshots.loading}
        error={snapshots.error ? t('macro.loadError') : null}
      />
    </section>
  )
}
