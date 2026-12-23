import { NavLink, Outlet } from 'react-router-dom'
import { useI18n } from '../../useI18n'

interface NavItem {
  to: string
  key: string
  exact: boolean
}

interface NavGroup {
  key: string
  items: NavItem[]
}

const navGroups: NavGroup[] = [
  {
    key: 'nav.group.overview',
    items: [
      { to: '/dashboard', key: 'nav.dashboard', exact: true },
      { to: '/processes', key: 'nav.processes', exact: true },
    ],
  },
  {
    key: 'nav.group.stock',
    items: [
      // Every route under `/stock/...` is a flat sibling, so each item still
      // needs `end`: without it every `/stock/...` link lights up together.
      { to: '/stock/dashboard', key: 'nav.stockDashboard', exact: true },
      { to: '/stock/screener', key: 'nav.stockScreener', exact: true },
      { to: '/stock/indicator-board', key: 'nav.stockIndicatorBoard', exact: true },
      { to: '/stock/models', key: 'nav.stockModels', exact: true },
      { to: '/stock/ledger', key: 'nav.stockLedger', exact: true },
      { to: '/stock/backtest', key: 'nav.stockBacktest', exact: true },
    ],
  },
  {
    key: 'nav.group.macro',
    items: [
      // Flat siblings: the overview is a sibling page, not a parent layout,
      // so each item keeps `end`.
      { to: '/macro', key: 'nav.macroOverview', exact: true },
      { to: '/macro/growth', key: 'nav.macroGrowth', exact: true },
      { to: '/macro/inflation', key: 'nav.macroInflation', exact: true },
      { to: '/macro/rates', key: 'nav.macroRates', exact: true },
      { to: '/macro/fx', key: 'nav.macroFx', exact: true },
      { to: '/macro/regime', key: 'nav.macroRegime', exact: true },
    ],
  },
  {
    key: 'nav.group.etf',
    items: [
      // `/etf/models`, `/etf/universe` and `/etf/backtest` are siblings under a
      // prefix that is itself only a redirect (`/etf` -> the global overview), so
      // each still needs `end`.
      { to: '/etf/dashboard', key: 'nav.etfDashboard', exact: true },
      { to: '/etf/models', key: 'nav.etfModels', exact: true },
      { to: '/etf/ledger', key: 'nav.etfLedger', exact: true },
      { to: '/etf/universe', key: 'nav.etfUniverse', exact: true },
      { to: '/etf/backtest', key: 'nav.etfBacktest', exact: true },
    ],
  },
  {
    key: 'nav.group.system',
    items: [
      { to: '/alerts', key: 'nav.alerts', exact: true },
      { to: '/backfill', key: 'nav.backfill', exact: true },
      { to: '/data-limits', key: 'nav.dataLimits', exact: true },
      { to: '/settings', key: 'nav.settings', exact: true },
    ],
  },
]

export function AppShell() {
  const { t } = useI18n()

  return (
    <div className="app-shell">
      <aside className="side-nav">
        <h1>{t('shell.brand')}</h1>
        <p className="subtitle">{t('shell.phase')}</p>
        <nav>
          {navGroups.map((group) => (
            <div key={group.key} className="nav-group">
              <p className="nav-group-title">{t(group.key)}</p>
              {group.items.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}
                  end={item.exact}
                >
                  {t(item.key)}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
      </aside>
      <main className="content-area">
        <Outlet />
      </main>
    </div>
  )
}
