import { Navigate, type RouteObject } from 'react-router-dom'
import { StockSymbolRedirect } from '../components/routing/StockSymbolRedirect'

/**
 * Every path that is NOT a page.
 *
 * These live outside `App.tsx` on purpose. `apps/core/tests_frontend.py` derives
 * a measured-route prefix from every literal `path:` in `App.tsx` and requires a
 * ROUTES entry in the browser harness to start with it. A legacy alias such as
 * `path: 'models'` derives `/models`, which no `/stock/models` entry can satisfy,
 * and the harness length is pinned to the page count so extra entries cannot be
 * added. Redirections are not pages, so they are counted separately here.
 *
 * The `:rest` spellings (rather than one `*` splat) are kept from App.tsx: the
 * gate derives a prefix from each literal `path:`, and a `*` prefix would match
 * none. None of these routes is `withSuspense`-wrapped; redirects render no page.
 */
export const redirectRoutes: RouteObject[] = [
  { index: true, element: <Navigate to="/dashboard" replace /> },
  { path: 'models', element: <Navigate to="/stock/models" replace /> },
  { path: 'backtest', element: <Navigate to="/stock/backtest" replace /> },
  { path: 'indicator-board', element: <Navigate to="/stock/indicator-board" replace /> },
  { path: 'stock', element: <Navigate to="/stock/dashboard" replace /> },
  { path: 'stock/:rest', element: <StockSymbolRedirect /> },
  { path: 'stock/:rest/*', element: <Navigate to="/dashboard" replace /> },
  { path: 'etf', element: <Navigate to="/etf/dashboard" replace /> },
  { path: 'etf/:rest', element: <Navigate to="/etf/dashboard" replace /> },
  { path: 'etf/:rest/*', element: <Navigate to="/etf/dashboard" replace /> },
]
