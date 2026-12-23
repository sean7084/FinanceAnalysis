import { Suspense, lazy, type ReactElement } from 'react'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import { AppShell } from './components/layout/AppShell'
import { TableSkeleton } from './components/layout/TableSkeleton'
import { redirectRoutes } from './routes/redirects'
import { useI18n } from './useI18n'

const DashboardPage = lazy(() => import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage })))
const StockDashboardPage = lazy(() => import('./pages/StockDashboardPage').then((m) => ({ default: m.StockDashboardPage })))
const StockScreenerPage = lazy(() => import('./pages/StockScreenerPage').then((m) => ({ default: m.StockScreenerPage })))
const IndicatorBoardPage = lazy(() => import('./pages/IndicatorBoardPage').then((m) => ({ default: m.IndicatorBoardPage })))
const StockDetailPage = lazy(() => import('./pages/StockDetailPage').then((m) => ({ default: m.StockDetailPage })))
const StockModelsPage = lazy(() => import('./pages/StockModelsPage').then((m) => ({ default: m.StockModelsPage })))
const StockLedgerPage = lazy(() => import('./pages/StockLedgerPage').then((m) => ({ default: m.StockLedgerPage })))
const BacktestWorkbenchPage = lazy(() => import('./pages/BacktestWorkbenchPage').then((m) => ({ default: m.BacktestWorkbenchPage })))
const MacroOverviewPage = lazy(() => import('./pages/MacroOverviewPage').then((m) => ({ default: m.MacroOverviewPage })))
const MacroGrowthPage = lazy(() => import('./pages/MacroGrowthPage').then((m) => ({ default: m.MacroGrowthPage })))
const MacroInflationPage = lazy(() => import('./pages/MacroInflationPage').then((m) => ({ default: m.MacroInflationPage })))
const MacroRatesPage = lazy(() => import('./pages/MacroRatesPage').then((m) => ({ default: m.MacroRatesPage })))
const MacroFxPage = lazy(() => import('./pages/MacroFxPage').then((m) => ({ default: m.MacroFxPage })))
const MacroRegimePage = lazy(() => import('./pages/MacroRegimePage').then((m) => ({ default: m.MacroRegimePage })))
const EtfModelsPage = lazy(() => import('./pages/EtfModelsPage').then((m) => ({ default: m.EtfModelsPage })))
const EtfLedgerPage = lazy(() => import('./pages/EtfLedgerPage').then((m) => ({ default: m.EtfLedgerPage })))
const EtfDashboardPage = lazy(() => import('./pages/EtfDashboardPage').then((m) => ({ default: m.EtfDashboardPage })))
const EtfDetailPage = lazy(() => import('./pages/EtfDetailPage').then((m) => ({ default: m.EtfDetailPage })))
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
      { path: 'stock/dashboard', element: withSuspense(<StockDashboardPage />) },
      { path: 'stock/screener', element: withSuspense(<StockScreenerPage />) },
      { path: 'stock/indicator-board', element: withSuspense(<IndicatorBoardPage />) },
      { path: 'stock/models', element: withSuspense(<StockModelsPage />) },
      { path: 'stock/ledger', element: withSuspense(<StockLedgerPage />) },
      { path: 'stock/backtest', element: withSuspense(<BacktestWorkbenchPage />) },
      { path: 'stock/detail/:symbol', element: withSuspense(<StockDetailPage />) },
      { path: 'macro', element: withSuspense(<MacroOverviewPage />) },
      { path: 'macro/growth', element: withSuspense(<MacroGrowthPage />) },
      { path: 'macro/inflation', element: withSuspense(<MacroInflationPage />) },
      { path: 'macro/rates', element: withSuspense(<MacroRatesPage />) },
      { path: 'macro/fx', element: withSuspense(<MacroFxPage />) },
      { path: 'macro/regime', element: withSuspense(<MacroRegimePage />) },
      { path: 'etf/dashboard', element: withSuspense(<EtfDashboardPage />) },
      { path: 'etf/detail/:code', element: withSuspense(<EtfDetailPage />) },
      { path: 'etf/models', element: withSuspense(<EtfModelsPage />) },
      { path: 'etf/ledger', element: withSuspense(<EtfLedgerPage />) },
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
