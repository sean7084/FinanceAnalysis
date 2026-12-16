import { Link } from 'react-router-dom'
import {
  fetchMacroCurrentContext,
  fetchMacroSnapshots,
  type MacroContextDto,
  type MacroSnapshotDto,
} from '../lib/api'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'
import { latestValue, type MacroSeriesField } from '../lib/macroSeries'

const EMPTY_ROWS: MacroSnapshotDto[] = []

const OVERVIEW_FIELDS: { key: string; field: MacroSeriesField; digits: number }[] = [
  { key: 'macro.series.pmiMfg', field: 'pmi_manufacturing', digits: 1 },
  { key: 'macro.series.pmiNonMfg', field: 'pmi_non_manufacturing', digits: 1 },
  { key: 'macro.series.cpi', field: 'cpi_yoy', digits: 1 },
  { key: 'macro.series.ppi', field: 'ppi_yoy', digits: 1 },
  { key: 'macro.series.cn10y', field: 'cn10y_yield', digits: 3 },
  { key: 'macro.series.cny', field: 'cny_usd', digits: 3 },
  { key: 'macro.series.fxcm', field: 'fxcm_usdollar', digits: 2 },
]

const TOPIC_LINKS = [
  { to: '/macro/growth', key: 'nav.macroGrowth' },
  { to: '/macro/inflation', key: 'nav.macroInflation' },
  { to: '/macro/rates', key: 'nav.macroRates' },
  { to: '/macro/fx', key: 'nav.macroFx' },
  { to: '/macro/regime', key: 'nav.macroRegime' },
]

export function MacroOverviewPage() {
  const { t } = useI18n()
  const snapshots = useApiResource<MacroSnapshotDto[]>('macro/snapshots', () => fetchMacroSnapshots())
  const context = useApiResource<MacroContextDto | null>(
    'macro/contexts/current',
    () => fetchMacroCurrentContext(),
  )
  const rows = snapshots.data ?? EMPTY_ROWS

  return (
    <section>
      <header className="page-header">
        <h2>{t('macro.overview.title')}</h2>
        <p>{t('macro.overview.desc')}</p>
      </header>

      {snapshots.loading && <TableSkeleton columns={4} rows={2} />}
      {snapshots.error && <p className="status disconnected">{t('macro.loadError')}</p>}

      <div className="card">
        <h3>{t('macro.currentPhase')}</h3>
        <strong>{context.data?.macro_phase ?? '--'}</strong>
      </div>

      <div className="metric-grid">
        {OVERVIEW_FIELDS.map((item) => {
          const latest = latestValue(rows, item.field)
          return (
            <article key={item.field} className="card metric-card">
              <span>{t(item.key)}</span>
              <strong>{latest ? latest.value.toFixed(item.digits) : '--'}</strong>
              {latest ? <small className="metric-detail">{latest.date}</small> : null}
            </article>
          )
        })}
      </div>

      <div className="runner-actions">
        {TOPIC_LINKS.map((link) => (
          <Link key={link.to} className="chip" to={link.to}>
            {t(link.key)}
          </Link>
        ))}
      </div>
    </section>
  )
}
