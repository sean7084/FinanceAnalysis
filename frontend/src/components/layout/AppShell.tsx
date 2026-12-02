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
      { to: '/', key: 'nav.dashboard', exact: true },
      { to: '/processes', key: 'nav.processes', exact: true },
    ],
  },
  {
    key: 'nav.group.markets',
    items: [
      { to: '/indicator-board', key: 'nav.indicatorBoard', exact: true },
      { to: '/stock/600519', key: 'nav.stock', exact: true },
      { to: '/models', key: 'nav.models', exact: true },
      { to: '/backtest', key: 'nav.backtest', exact: true },
      { to: '/macro', key: 'nav.macro', exact: true },
    ],
  },
  {
    key: 'nav.group.etf',
    items: [
      // `/etf/models`, `/etf/universe` and `/etf/backtest` are siblings under a
      // prefix that is itself only a redirect (`/etf` -> `/`), so each still needs
      // `end`: without it every `/etf/...` link lights up all three.
      { to: '/etf/models', key: 'nav.etfModels', exact: true },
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
