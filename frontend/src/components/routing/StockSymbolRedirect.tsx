import { Navigate, useParams } from 'react-router-dom'

/**
 * `/stock/<symbol>` was the detail URL before the stock section got its own
 * namespace. A bare `<Navigate>` cannot read the matched param, so the redirect
 * lives in a component. It is deliberately not under `pages/`: the latency
 * harness scans `pages/*Page.tsx` for page-load API reads, and this is not a page.
 */
export function StockSymbolRedirect() {
  const { rest } = useParams()
  return <Navigate to={`/stock/detail/${rest ?? ''}`} replace />
}
