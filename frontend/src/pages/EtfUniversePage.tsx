import { Link } from 'react-router-dom'
import { useState } from 'react'
import { fetchEtfUniverse } from '../lib/api'
import { TableSkeleton } from '../components/layout/TableSkeleton'
import { EMPTY_UNIVERSE_ROWS } from '../lib/emptyValues'
import { useApiResource } from '../hooks/useApiResource'
import { useI18n } from '../useI18n'

function UniverseCard() {
  const { t } = useI18n()
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [rankableOnly, setRankableOnly] = useState(true)
  const [draftSearch, setDraftSearch] = useState('')
  const [search, setSearch] = useState('')

  // The key spells out every filter, so a filter change is a new cache entry and
  // `deps` would only restate what the key already encodes.
  const resource = useApiResource(
    `etf/universe?p=${page}&n=${pageSize}&rankable=${rankableOnly ? 1 : 0}&q=${search}`,
    () => fetchEtfUniverse({ page, pageSize, search, isRankable: rankableOnly }),
  )
  const payload = resource.data
  const rows = payload?.results ?? EMPTY_UNIVERSE_ROWS
  const totalPages = Math.max(1, Math.ceil((payload?.count ?? 0) / pageSize))
  const clampedPage = Math.min(page, totalPages)

  return (
    <div className="card">
      <h3>{t('etf.dash.universeTitle')}</h3>
      <div className="runner-weekday-chips">
        <input
          value={draftSearch}
          placeholder={t('etf.dash.searchPlaceholder')}
          onChange={(event) => setDraftSearch(event.target.value)}
        />
        <button
          type="button"
          className="chip"
          onClick={() => {
            setSearch(draftSearch.trim())
            setPage(1)
          }}
        >
          {t('etf.dash.apply')}
        </button>
        <button
          type="button"
          className="chip"
          disabled={!rankableOnly}
          onClick={() => {
            setRankableOnly(false)
            setPage(1)
          }}
        >
          {t('etf.dash.showAll')}
        </button>
        <button
          type="button"
          className="chip"
          disabled={rankableOnly}
          onClick={() => {
            setRankableOnly(true)
            setPage(1)
          }}
        >
          {t('etf.dash.rankableOnly')}
        </button>
      </div>

      {resource.error && <p className="status disconnected">{t('etf.dash.loadError')}</p>}

      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>{t('etf.dash.colEtf')}</th>
              <th>{t('etf.dash.colCategory')}</th>
              <th>{t('etf.dash.colBenchmark')}</th>
              <th>{t('etf.dash.colListDate')}</th>
              <th>{t('etf.dash.colRankable')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  <Link to={`/etf/detail/${row.ts_code}`}>{row.name}</Link>
                  {' '}<span className="subtitle">{row.ts_code}</span>
                </td>
                <td>{row.category}{row.sub_category ? ` / ${row.sub_category}` : ''}</td>
                <td>{row.benchmark || '--'}</td>
                <td>{row.effective_list_date ?? row.list_date ?? '--'}</td>
                <td>{row.is_rankable ? t('common.yes') : t('common.no')}</td>
              </tr>
            ))}
            {rows.length === 0 && resource.loading && (
              <tr>
                <td colSpan={5}><TableSkeleton columns={5} rows={6} /></td>
              </tr>
            )}
            {rows.length === 0 && !resource.loading && (
              <tr>
                <td colSpan={5}>{t('common.noData')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="table-pagination">
        <label>
          {t('etf.dash.entriesPerPage')}
          <select
            value={pageSize}
            onChange={(event) => {
              setPageSize(Number(event.target.value))
              setPage(1)
            }}
          >
            <option value={10}>10</option>
            <option value={20}>20</option>
            <option value={50}>50</option>
            <option value={100}>100</option>
          </select>
        </label>
        <button type="button" disabled={clampedPage <= 1} onClick={() => setPage((value) => Math.max(1, value - 1))}>
          {t('etf.dash.prev')}
        </button>
        <span>{t('etf.dash.page')} {clampedPage}/{totalPages}</span>
        <button
          type="button"
          disabled={clampedPage >= totalPages}
          onClick={() => setPage((value) => Math.min(totalPages, value + 1))}
        >
          {t('etf.dash.next')}
        </button>
      </div>
    </div>
  )
}

/** The rankable ETF pool: search, rankable/all chips, the directory table and paging. */
export function EtfUniversePage() {
  const { t } = useI18n()

  return (
    <section>
      <header className="page-header">
        <h2>{t('etf.universe.title')}</h2>
        <p>{t('etf.universe.desc')}</p>
      </header>
      <UniverseCard />
    </section>
  )
}
