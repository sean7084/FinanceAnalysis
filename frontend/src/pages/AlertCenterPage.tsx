import { apiGet, type AlertEventDto, type Paginated } from '../lib/api'
import { useApiResource } from '../hooks/useApiResource'
import { fmtDateTime } from '../lib/format'
import { useI18n } from '../useI18n'

/** The first `max` characters of a message; the full text stays in the `title`. */
function truncate(value: string | undefined, max = 120): string {
  if (!value) {
    return '--'
  }
  return value.length > max ? `${value.slice(0, max - 1)}…` : value
}

/**
 * Alert history, read over REST.
 *
 * The page used to mount a WebSocket hook and a live-stream list beside this table.
 * No startup path serves ASGI (every launcher runs `manage.py runserver`), so the
 * socket could only 404 and reconnect forever; the alert events themselves are the
 * record. Every column below answers a question the old two-field row could not:
 * when it fired, what it was about (asset or data domain), the value that tripped
 * the rule, whether anything dispatched, and the full text behind the truncated
 * message.
 */
export function AlertCenterPage() {
  const { t } = useI18n()
  const historyResource = useApiResource<AlertEventDto[]>(
    'alerts/history?limit=20',
    async () => (await apiGet<Paginated<AlertEventDto>>('/alert-events/?page_size=20')).results,
    [],
    { ttlMs: 30_000 },
  )
  const history = historyResource.data ?? []

  return (
    <section>
      <header className="page-header">
        <h2>{t('alerts.title')}</h2>
        <p>{t('alerts.desc')}</p>
      </header>
      <div className="card">
        {historyResource.error && (
          <p className="status disconnected">
            {t('alerts.historyError')}
          </p>
        )}
        {historyResource.loading && <p className="status">{t('common.loading')}</p>}
        {historyResource.isRefreshing && <p className="status">{t('common.updating')}</p>}
        <h3>{t('alerts.history')}</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>{t('alerts.colTime')}</th>
                <th>{t('alerts.colStatus')}</th>
                <th>{t('alerts.colAlert')}</th>
                <th>{t('alerts.colTarget')}</th>
                <th>{t('alerts.colDomain')}</th>
                <th>{t('alerts.colTriggerValue')}</th>
                <th>{t('alerts.colMessage')}</th>
                <th>{t('alerts.colChannels')}</th>
              </tr>
            </thead>
            <tbody>
              {history.map((item) => {
                const conditionType = item.metadata?.condition_type
                // Both health conditions are asset-less. Matching only FEED_STALE left
                // DATA_STALE events with a null target; the seven fresh domains page as
                // DATA_STALE, so they ride the same "data feed health" bucket here.
                const isAssetless = conditionType === 'FEED_STALE' || conditionType === 'DATA_STALE'
                const target = item.asset_symbol ?? (isAssetless ? t('alerts.feedStale') : '--')
                const domain = typeof item.metadata?.domain === 'string' ? item.metadata.domain : '--'
                return (
                  <tr key={item.id}>
                    <td>{fmtDateTime(item.created_at)}</td>
                    <td>{item.status}</td>
                    <td>{item.alert_name ?? `Alert Event #${item.id}`}</td>
                    <td>{target}</td>
                    <td>{domain}</td>
                    <td>{item.trigger_value ?? '--'}</td>
                    <td title={item.message ?? undefined}>{truncate(item.message)}</td>
                    <td>
                      {item.dispatched_channels?.length
                        ? item.dispatched_channels.join(', ')
                        : '--'}
                    </td>
                  </tr>
                )
              })}
              {history.length === 0 && !historyResource.loading && (
                <tr>
                  <td colSpan={8}>{t('common.noData')}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  )
}
