import { Suspense, lazy, type ReactElement } from 'react'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import { AppShell } from './components/layout/AppShell'
import { TableSkeleton } from './components/layout/TableSkeleton'
import { redirectRoutes } from './routes/redirects'
import { useI18n } from './useI18n'

const DashboardPage = lazy(() => import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage })))
const StockScreenerPage = lazy(() => import('./pages/StockScreenerPage').then((m) => ({ default: m.StockScreenerPage })))
const IndicatorBoardPage = lazy(() => import('./pages/IndicatorBoardPage').then((m) => ({ default: m.IndicatorBoardPage })))
const StockDetailPage = lazy(() => import('./pages/StockDetailPage').then((m) => ({ default: m.StockDetailPage })))
const StockModelsPage = lazy(() => import('./pages/StockModelsPage').then((m) => ({ default: m.StockModelsPage })))
const BacktestWorkbenchPage = lazy(() => import('./pages/BacktestWorkbenchPage').then((m) => ({ default: m.BacktestWorkbenchPage })))
const MacroContextPage = lazy(() => import('./pages/MacroContextPage').then((m) => ({ default: m.MacroContextPage })))
const EtfModelsPage = lazy(() => import('./pages/EtfModelsPage').then((m) => ({ default: m.EtfModelsPage })))
const EtfUniversePage = lazy(() => import('./pages/EtfUniversePage').then((m) => ({ default: m.EtfUniversePage })))
const EtfBacktestWorkbenchPage = lazy(() => import('./pages/EtfBacktestWorkbenchPage').then((m) => ({ default: m.EtfBacktestWorkbenchPage })))
const AlertCenterPage = lazy(() => import('./pages/AlertCenterPage').then((m) => ({ default: m.AlertCenterPage })))
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const DataLimitsPage = lazy(() => import('./pages/DataLimitsPage').then((m) => ({ default: m.DataLimitsPage })))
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
      // Redirects live in their own module: they are not pages, and the latency
      // harness must not count them or derive a measured prefix from them.
      ...redirectRoutes,
      { path: 'dashboard', element: withSuspense(<DashboardPage />) },
      { path: 'stock/screener', element: withSuspense(<StockScreenerPage />) },
      { path: 'stock/indicator-board', element: withSuspense(<IndicatorBoardPage />) },
      { path: 'stock/models', element: withSuspense(<StockModelsPage />) },
      { path: 'stock/backtest', element: withSuspense(<BacktestWorkbenchPage />) },
      { path: 'stock/detail/:symbol', element: withSuspense(<StockDetailPage />) },
      { path: 'macro', element: withSuspense(<MacroContextPage />) },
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
