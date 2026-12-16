import { fetchMacroSnapshots, type MacroSnapshotDto } from '../lib/api'
import { MacroSeriesChart } from '../components/charts/MacroSeriesChart'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'
import { chartRows, latestValue } from '../lib/macroSeries'

const EMPTY_ROWS: MacroSnapshotDto[] = []

export function MacroFxPage() {
  const { t } = useI18n()
  const snapshots = useApiResource<MacroSnapshotDto[]>('macro/snapshots', () => fetchMacroSnapshots())
  const rows = snapshots.data ?? EMPTY_ROWS
  const data = chartRows(rows, ['fxcm_usdollar', 'cny_usd'])
  const fxcm = latestValue(rows, 'fxcm_usdollar')
  const cny = latestValue(rows, 'cny_usd')

  return (
    <section>
      <header className="page-header">
        <h2>{t('macro.fx.title')}</h2>
        <p>{t('macro.fx.desc')}</p>
      </header>

      <div className="metric-grid">
        <article className="card metric-card">
          <span>{t('macro.series.fxcm')}</span>
          <strong>{fxcm ? fxcm.value.toFixed(2) : '--'}</strong>
          {fxcm ? <small className="metric-detail">{fxcm.date}</small> : null}
        </article>
        <article className="card metric-card">
          <span>{t('macro.series.cny')}</span>
          <strong>{cny ? cny.value.toFixed(3) : '--'}</strong>
          {cny ? <small className="metric-detail">{cny.date}</small> : null}
        </article>
      </div>

      <MacroSeriesChart
        title={t('macro.fx.chartTitle')}
        data={data}
        series={[
          { key: 'fxcm_usdollar', label: t('macro.series.fxcm') },
          { key: 'cny_usd', label: t('macro.series.cny') },
        ]}
        loading={snapshots.loading}
        error={snapshots.error ? t('macro.loadError') : null}
      />

      <p className="subtitle">{t('macro.fx.gapNote')}</p>
    </section>
  )
}
