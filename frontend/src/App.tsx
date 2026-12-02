import { Suspense, lazy, type ReactElement } from 'react'
import { createBrowserRouter, Navigate, RouterProvider } from 'react-router-dom'
import { AppShell } from './components/layout/AppShell'
import { TableSkeleton } from './components/layout/TableSkeleton'
import { useI18n } from './useI18n'

const DashboardPage = lazy(() => import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage })))
const StockDetailPage = lazy(() => import('./pages/StockDetailPage').then((m) => ({ default: m.StockDetailPage })))
const MacroContextPage = lazy(() => import('./pages/MacroContextPage').then((m) => ({ default: m.MacroContextPage })))
const BacktestWorkbenchPage = lazy(() => import('./pages/BacktestWorkbenchPage').then((m) => ({ default: m.BacktestWorkbenchPage })))
const IndicatorBoardPage = lazy(() => import('./pages/IndicatorBoardPage').then((m) => ({ default: m.IndicatorBoardPage })))
const AlertCenterPage = lazy(() => import('./pages/AlertCenterPage').then((m) => ({ default: m.AlertCenterPage })))
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const DataLimitsPage = lazy(() => import('./pages/DataLimitsPage').then((m) => ({ default: m.DataLimitsPage })))
const ModelMonitoringPage = lazy(() => import('./pages/ModelMonitoringPage').then((m) => ({ default: m.ModelMonitoringPage })))
const EtfModelsPage = lazy(() => import('./pages/EtfModelsPage').then((m) => ({ default: m.EtfModelsPage })))
const EtfUniversePage = lazy(() => import('./pages/EtfUniversePage').then((m) => ({ default: m.EtfUniversePage })))
const EtfBacktestWorkbenchPage = lazy(() => import('./pages/EtfBacktestWorkbenchPage').then((m) => ({ default: m.EtfBacktestWorkbenchPage })))
const BackfillPage = lazy(() => import('./pages/BackfillPage').then((m) => ({ default: m.BackfillPage })))
const ProcessesPage = lazy(() => import('./pages/ProcessesPage').then((m) => ({ default: m.ProcessesPage })))

function withSuspense(element: ReactElement) {
  return <Suspense fallback={<RouteLoadingFallback />}>{element}</Suspense>
}

function RouteLoadingFallback() {
  const { t } = useI18n()
  return (
    <div className="card">
      <p>{t('common.loading')}</p>
      <TableSkeleton columns={6} rows={5} />
    </div>
  )
}

const router = createBrowserRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      { index: true, element: withSuspense(<DashboardPage />) },
      { path: 'indicator-board', element: withSuspense(<IndicatorBoardPage />) },
      { path: 'stock/:symbol', element: withSuspense(<StockDetailPage />) },
      { path: 'macro', element: withSuspense(<MacroContextPage />) },
      { path: 'models', element: withSuspense(<ModelMonitoringPage />) },
      { path: 'backtest', element: withSuspense(<BacktestWorkbenchPage />) },
      // `/etf` is a prefix of three real routes and no longer a page itself, so a
      // bare `/etf` (a bookmark, a typo) redirects to the dashboard. The two
      // parameter routes below catch `/etf/<typo>` and `/etf/<typo>/<more>`; the
      // real `/etf/...` pages outrank them because static segments score higher.
      // They are spelled as parameters rather than one `etf/*` splat because
      // apps/core/tests_frontend.py derives a measured-route prefix from every
      // literal `path:` and a `*` prefix would match none. None of the three is
      // wrapped in `withSuspense`: the route count there counts page wrappers.
      { path: 'etf', element: <Navigate to="/" replace /> },
      { path: 'etf/:rest', element: <Navigate to="/" replace /> },
      { path: 'etf/:rest/*', element: <Navigate to="/" replace /> },
      { path: 'etf/models', element: withSuspense(<EtfModelsPage />) },
      { path: 'etf/universe', element: withSuspense(<EtfUniversePage />) },
      { path: 'etf/backtest', element: withSuspense(<EtfBacktestWorkbenchPage />) },
      { path: 'alerts', element: withSuspense(<AlertCenterPage />) },
      { path: 'backfill', element: withSuspense(<BackfillPage />) },
      { path: 'processes', element: withSuspense(<ProcessesPage />) },
      { path: 'settings', element: withSuspense(<SettingsPage />) },
      { path: 'data-limits', element: withSuspense(<DataLimitsPage />) },
    ],
  },
])

function App() {
  return <RouterProvider router={router} />
}

export default App
