import { useI18n } from '../../useI18n'

/**
 * A caption + key/value table for one group of strategy knobs.
 *
 * Shared by the ETF model panel and the backfill registry; a knob the backend
 * adds later arrives as a row rather than as a frontend change.
 */
export function ParamTable({
  caption,
  rows,
}: {
  caption: string
  rows: Array<{ key: string; label: string; value: string }>
}) {
  const { t } = useI18n()

  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="subtitle">{caption}</caption>
        <thead>
          <tr>
            <th>{t('etf.dash.colParam')}</th>
            <th>{t('etf.dash.colValue')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}>
              <td>{row.label}</td>
              <td>{row.value}</td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={2}>{t('common.noData')}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
