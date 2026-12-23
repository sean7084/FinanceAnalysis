import { fmtPct } from '../../lib/api'
import type { YearlyReturnRowDto } from '../../lib/api'
import { useI18n } from '../../useI18n'

interface YearlyReturnsTableProps {
  rows: YearlyReturnRowDto[]
  loading?: boolean
  error?: string | null
  emptyMessage?: string
}

/**
 * Calendar-year YoY table: book return, benchmark return and excess per year.
 *
 * A year whose book sessions do not span the benchmark's own trading calendar is
 * flagged YTD -- the partial first year of a window and the running year both read
 * as fragments instead of as whole-year comparables.
 */
export function YearlyReturnsTable({ rows, loading, error, emptyMessage }: YearlyReturnsTableProps) {
  const { t } = useI18n()

  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="subtitle">{t('ledger.yearly.title')}</caption>
        <thead>
          <tr>
            <th>{t('ledger.yearly.colYear')}</th>
            <th>{t('ledger.yearly.colBook')}</th>
            <th>{t('ledger.yearly.colBenchmark')}</th>
            <th>{t('ledger.yearly.colExcess')}</th>
            <th>{t('ledger.yearly.colScope')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.year}>
              <td>{row.year}</td>
              <td>{fmtPct(row.book_return)}</td>
              <td>{fmtPct(row.benchmark_return)}</td>
              <td>{fmtPct(row.excess)}</td>
              <td>
                <span className="chip">
                  {row.partial ? t('ledger.yearly.partialYtd') : t('ledger.yearly.wholeYear')}
                </span>
              </td>
            </tr>
          ))}
          {rows.length === 0 && !loading && (
            <tr>
              <td colSpan={5}>{error ?? emptyMessage ?? t('ledger.yearly.empty')}</td>
            </tr>
          )}
          {rows.length === 0 && loading && (
            <tr>
              <td colSpan={5}>{t('common.loading')}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
