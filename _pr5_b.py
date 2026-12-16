"""PR5 step B wiring: dashboard stock positions, config card, routes, nav, i18n, harness."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def patch(rel, pairs):
    path = ROOT / rel
    text = path.read_text(encoding="utf-8")
    for old, new in pairs:
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"{'MISSING' if n == 0 else 'AMBIGUOUS'} in {rel} ({n}): {old[:90]!r}")
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


# ------------------------------------------------------------ DashboardPage
patch("frontend/src/pages/DashboardPage.tsx", [
    ("  fetchRecentSignals,\n", "  fetchRecentSignals,\n  fetchStockPositions,\n"),
    ("  type SignalEventDto,\n", "  type SignalEventDto,\n  type StockPositionDto,\n"),
    ("const EMPTY_SIGNALS: SignalEventDto[] = []\n",
     "const EMPTY_SIGNALS: SignalEventDto[] = []\nconst EMPTY_STOCK_POSITIONS: StockPositionDto[] = []\n"),
    ("  const signalsResource = useApiResource<SignalEventDto[]>(\n"
     "    'signals/recent?days=1',\n"
     "    () => fetchRecentSignals(1),\n"
     "  )\n",
     "  const signalsResource = useApiResource<SignalEventDto[]>(\n"
     "    'signals/recent?days=1',\n"
     "    () => fetchRecentSignals(1),\n"
     "  )\n"
     "  const stockPositionsResource = useApiResource<StockPositionDto[]>(\n"
     "    'stock/positions/open',\n"
     "    () => fetchStockPositions('OPEN', 50),\n"
     "  )\n"),
    ("      <StockSummary\n"
     "        summary={dashboard}\n"
     "        signals={signalsResource.data ?? EMPTY_SIGNALS}\n"
     "        loading={signalsResource.loading}\n"
     "        pending={summaryPending}\n"
     "      />\n",
     "      <StockSummary\n"
     "        summary={dashboard}\n"
     "        signals={signalsResource.data ?? EMPTY_SIGNALS}\n"
     "        positions={stockPositionsResource.data ?? EMPTY_STOCK_POSITIONS}\n"
     "        loading={signalsResource.loading || stockPositionsResource.loading}\n"
     "        pending={summaryPending}\n"
     "      />\n"),
])

# ------------------------------------------------------------ StockModelsPage config card
sm = ROOT / "frontend/src/pages/StockModelsPage.tsx"
st = sm.read_text(encoding="utf-8")

st = st.replace(
    "import { useMemo } from 'react'\n",
    "import { useMemo, useState } from 'react'\n",
    1,
)
st = st.replace(
    "  type ModelVersionDto,\n} from '../lib/api'\n",
    "  type ModelVersionDto,\n  fetchStockLedgerConfig,\n  saveStockLedgerConfig,\n"
    "  type StockLedgerConfigDto,\n} from '../lib/api'\n",
    1,
)

CONFIG_CARD = '''
/**
 * The stock ledger's writable config: model source and exit rules.
 *
 * A write never rewrites history: it affects the next signal run. With no auth,
 * the optimistic-concurrency revision is the guard -- a 409 surfaces the conflict
 * and reloads the stored row instead of silently clobbering it.
 */
function LedgerConfigCard() {
  const { t } = useI18n()
  const resource = useApiResource<StockLedgerConfigDto>(
    'stock/ledger-config',
    () => fetchStockLedgerConfig(),
  )
  const [draft, setDraft] = useState<Partial<StockLedgerConfigDto> | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const config = resource.data ?? null
  const current = config ? { ...config, ...(draft ?? {}) } : null

  if (!current) {
    return (
      <div className="card">
        <h3>{t('stock.ledger.title')}</h3>
        {resource.loading && <TableSkeleton columns={4} rows={2} />}
        {resource.error && <p className="status disconnected">{t('stock.ledger.error')}</p>}
      </div>
    )
  }

  const update = (patchValue: Partial<StockLedgerConfigDto>) => setDraft({ ...(draft ?? {}), ...patchValue })

  const save = async () => {
    if (!config) {
      return
    }
    setSaving(true)
    setMessage(null)
    setError(null)
    try {
      await saveStockLedgerConfig({ ...current, revision: config.revision })
      setDraft(null)
      setMessage(t('stock.ledger.saved'))
      resource.refresh()
    } catch (saveError) {
      const status = (saveError as { status?: number })?.status
      if (status === 409) {
        setDraft(null)
        setError(t('stock.ledger.conflict'))
        resource.refresh()
      } else {
        setError(t('stock.ledger.error'))
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="card">
      <h3>{t('stock.ledger.title')}</h3>
      <p className="subtitle">{t('stock.ledger.desc')}</p>
      <div className="runner-grid">
        <label>
          {t('stock.ledger.driver')}
          <select value={current.driver} onChange={(e) => update({ driver: e.target.value })}>
            <option value="LIGHTGBM">LIGHTGBM</option>
            <option value="HEURISTIC">HEURISTIC</option>
            <option value="ENSEMBLE">ENSEMBLE</option>
          </select>
        </label>
        <label>
          {t('stock.ledger.horizon')}
          <select
            value={current.horizon_days}
            onChange={(e) => update({ horizon_days: Number(e.target.value) })}
          >
            <option value={3}>3</option>
            <option value={7}>7</option>
            <option value={30}>30</option>
          </select>
        </label>
        <label>
          {t('stock.ledger.topN')}
          <input type="number" min={1} max={50} value={current.top_n}
            onChange={(e) => update({ top_n: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.maxPositions')}
          <input type="number" min={1} max={50} value={current.max_positions}
            onChange={(e) => update({ max_positions: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.minUpProbability')}
          <input type="number" min={0} max={1} step={0.01} value={current.min_up_probability}
            onChange={(e) => update({ min_up_probability: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.capitalBase')}
          <input type="number" min={1} value={current.capital_base}
            onChange={(e) => update({ capital_base: Number(e.target.value) })} />
        </label>
        <label>
          {t('stock.ledger.exitMode')}
          <select value={current.exit_mode} onChange={(e) => update({ exit_mode: e.target.value })}>
            <option value="DISPLACED_BY_SIGNAL">DISPLACED_BY_SIGNAL</option>
            <option value="HOLDING_PERIOD">HOLDING_PERIOD</option>
            <option value="STOP_TARGET">STOP_TARGET</option>
          </select>
        </label>
        <label>
          {t('stock.ledger.holdingPeriod')}
          <input type="number" min={1} max={120} value={current.holding_period_days}
            onChange={(e) => update({ holding_period_days: Number(e.target.value) })} />
        </label>
      </div>
      <div className="runner-actions">
        <button type="button" disabled={saving} onClick={() => { void save() }}>
          {t('stock.ledger.save')}
        </button>
      </div>
      {message && <p className="status">{message}</p>}
      {error && <p className="status disconnected">{error}</p>}
    </div>
  )
}
'''
st = st.replace("export function StockModelsPage() {", CONFIG_CARD + "\nexport function StockModelsPage() {", 1)
if "<LedgerConfigCard />" not in st:
    anchor = "    </section>\n  )\n}"
    if st.count(anchor) != 1:
        raise SystemExit("StockModelsPage end anchor missing")
    st = st.replace(anchor, "      <LedgerConfigCard />\n    </section>\n  )\n}", 1)
sm.write_text(st, encoding="utf-8")
print("StockModelsPage config card added")

# ------------------------------------------------------------ App.tsx
patch("frontend/src/App.tsx", [
    ("const StockScreenerPage = lazy(",
     "const StockDashboardPage = lazy(() => import('./pages/StockDashboardPage').then((m) => ({ default: m.StockDashboardPage })))\n"
     "const StockScreenerPage = lazy("),
    ("const EtfUniversePage = lazy(",
     "const EtfDashboardPage = lazy(() => import('./pages/EtfDashboardPage').then((m) => ({ default: m.EtfDashboardPage })))\n"
     "const EtfDetailPage = lazy(() => import('./pages/EtfDetailPage').then((m) => ({ default: m.EtfDetailPage })))\n"
     "const EtfUniversePage = lazy("),
    ("      { path: 'stock/screener', element: withSuspense(<StockScreenerPage />) },\n",
     "      { path: 'stock/dashboard', element: withSuspense(<StockDashboardPage />) },\n"
     "      { path: 'stock/screener', element: withSuspense(<StockScreenerPage />) },\n"),
    ("      { path: 'etf/models', element: withSuspense(<EtfModelsPage />) },\n",
     "      { path: 'etf/dashboard', element: withSuspense(<EtfDashboardPage />) },\n"
     "      { path: 'etf/detail/:code', element: withSuspense(<EtfDetailPage />) },\n"
     "      { path: 'etf/models', element: withSuspense(<EtfModelsPage />) },\n"),
])

# ------------------------------------------------------------ redirects
patch("frontend/src/routes/redirects.tsx", [
    ("  { path: 'stock', element: <Navigate to=\"/stock/screener\" replace /> },",
     "  { path: 'stock', element: <Navigate to=\"/stock/dashboard\" replace /> },"),
    ("  { path: 'etf', element: <Navigate to=\"/dashboard\" replace /> },\n"
     "  { path: 'etf/:rest', element: <Navigate to=\"/dashboard\" replace /> },\n"
     "  { path: 'etf/:rest/*', element: <Navigate to=\"/dashboard\" replace /> },",
     "  { path: 'etf', element: <Navigate to=\"/etf/dashboard\" replace /> },\n"
     "  { path: 'etf/:rest', element: <Navigate to=\"/etf/dashboard\" replace /> },\n"
     "  { path: 'etf/:rest/*', element: <Navigate to=\"/etf/dashboard\" replace /> },"),
])

# ------------------------------------------------------------ AppShell
patch("frontend/src/components/layout/AppShell.tsx", [
    ("      { to: '/stock/screener', key: 'nav.stockScreener', exact: true },",
     "      { to: '/stock/dashboard', key: 'nav.stockDashboard', exact: true },\n"
     "      { to: '/stock/screener', key: 'nav.stockScreener', exact: true },"),
    ("      { to: '/etf/models', key: 'nav.etfModels', exact: true },",
     "      { to: '/etf/dashboard', key: 'nav.etfDashboard', exact: true },\n"
     "      { to: '/etf/models', key: 'nav.etfModels', exact: true },"),
])

# ------------------------------------------------------------ i18n
ZH_ADD = (
    "    'nav.stockDashboard': '股票 Dashboard',\n"
    "    'nav.etfDashboard': 'ETF Dashboard',\n"
    "    'etf.dashboard.title': 'ETF Dashboard',\n"
    "    'etf.dashboard.desc': '轮动信号、实盘模拟账本与净值对比。',\n"
    "    'stock.dashboard.title': '股票 Dashboard',\n"
    "    'stock.dashboard.desc': '股票模型 KPI、今日信号与模拟持仓。',\n"
    "    'stock.dashboard.latestSignalTitle': '最新选股信号',\n"
    "    'stock.dashboard.selectedCount': '入选',\n"
    "    'stock.summary.colEntryDate': '建仓日',\n"
    "    'stock.summary.colEntryPrice': '建仓价',\n"
    "    'stock.summary.colWeight': '权重%',\n"
    "    'stock.summary.colLivePrice': '最新价',\n"
    "    'stock.summary.colLiveReturn': '浮动收益',\n"
    "    'stock.summary.positionsEmpty': '当前没有持仓。',\n"
    "    'etf.detail.title': '个基详情',\n"
    "    'etf.detail.loadError': '加载个基详情失败。',\n"
    "    'etf.detail.latestClose': '最新收盘',\n"
    "    'etf.detail.barCount': 'K 线行数',\n"
    "    'etf.detail.featureCount': '特征快照',\n"
    "    'etf.detail.recentRankings': '近期上榜次数',\n"
    "    'etf.detail.positionsTitle': '该基金的账本腿',\n"
    "    'etf.detail.positionsEmpty': '该基金没有账本记录。',\n"
    "    'etf.detail.rankingsTitle': '近期排名',\n"
    "    'etf.detail.noRecentRanking': '近期信号中没有该基金。',\n"
    "    'stock.ledger.title': '模拟账本配置',\n"
    "    'stock.ledger.desc': '只影响下一次信号；不会改写历史。',\n"
    "    'stock.ledger.driver': '模型来源',\n"
    "    'stock.ledger.horizon': '预测周期',\n"
    "    'stock.ledger.topN': '候选池大小',\n"
    "    'stock.ledger.maxPositions': '最大持仓数',\n"
    "    'stock.ledger.minUpProbability': '最低上涨概率',\n"
    "    'stock.ledger.capitalBase': '本金',\n"
    "    'stock.ledger.exitMode': '退出规则',\n"
    "    'stock.ledger.holdingPeriod': '持有期',\n"
    "    'stock.ledger.save': '保存配置',\n"
    "    'stock.ledger.saved': '配置已保存。',\n"
    "    'stock.ledger.conflict': '配置已被其他标签页修改，已刷新为最新值。',\n"
    "    'stock.ledger.error': '保存配置失败。',\n"
)
EN_ADD = (
    "    'nav.stockDashboard': 'Stock Dashboard',\n"
    "    'nav.etfDashboard': 'ETF Dashboard',\n"
    "    'etf.dashboard.title': 'ETF Dashboard',\n"
    "    'etf.dashboard.desc': 'Rotation signal, simulated ledger and equity comparison.',\n"
    "    'stock.dashboard.title': 'Stock Dashboard',\n"
    "    'stock.dashboard.desc': 'Stock model KPIs, today signals and simulated positions.',\n"
    "    'stock.dashboard.latestSignalTitle': 'Latest selection signal',\n"
    "    'stock.dashboard.selectedCount': 'selected',\n"
    "    'stock.summary.colEntryDate': 'Entry date',\n"
    "    'stock.summary.colEntryPrice': 'Entry price',\n"
    "    'stock.summary.colWeight': 'Weight%',\n"
    "    'stock.summary.colLivePrice': 'Live price',\n"
    "    'stock.summary.colLiveReturn': 'Unrealised return',\n"
    "    'stock.summary.positionsEmpty': 'No open positions.',\n"
    "    'etf.detail.title': 'ETF Detail',\n"
    "    'etf.detail.loadError': 'Failed to load the fund detail.',\n"
    "    'etf.detail.latestClose': 'Latest close',\n"
    "    'etf.detail.barCount': 'Bars',\n"
    "    'etf.detail.featureCount': 'Feature snapshots',\n"
    "    'etf.detail.recentRankings': 'Recent rankings',\n"
    "    'etf.detail.positionsTitle': 'Ledger legs',\n"
    "    'etf.detail.positionsEmpty': 'No ledger rows for this fund.',\n"
    "    'etf.detail.rankingsTitle': 'Recent rankings',\n"
    "    'etf.detail.noRecentRanking': 'This fund is not in the recent signals.',\n"
    "    'stock.ledger.title': 'Simulated ledger config',\n"
    "    'stock.ledger.desc': 'Affects the next signal only; history is never rewritten.',\n"
    "    'stock.ledger.driver': 'Model source',\n"
    "    'stock.ledger.horizon': 'Horizon',\n"
    "    'stock.ledger.topN': 'Candidate pool (top N)',\n"
    "    'stock.ledger.maxPositions': 'Max positions',\n"
    "    'stock.ledger.minUpProbability': 'Min up probability',\n"
    "    'stock.ledger.capitalBase': 'Capital base',\n"
    "    'stock.ledger.exitMode': 'Exit mode',\n"
    "    'stock.ledger.holdingPeriod': 'Holding period',\n"
    "    'stock.ledger.save': 'Save config',\n"
    "    'stock.ledger.saved': 'Config saved.',\n"
    "    'stock.ledger.conflict': 'Config was changed in another tab; reloaded the stored values.',\n"
    "    'stock.ledger.error': 'Failed to save the config.',\n"
)
i18n_path = ROOT / "frontend/src/i18n.tsx"
it = i18n_path.read_text(encoding="utf-8")
zh_anchor = "    'stock.summary.ledgerLink': '前往模型状态',\n"
en_anchor = "    'stock.summary.ledgerLink': 'Open Stock Models',\n"
if zh_anchor not in it or en_anchor not in it:
    raise SystemExit("i18n anchors missing")
it = it.replace(zh_anchor, zh_anchor + ZH_ADD, 1).replace(en_anchor, en_anchor + EN_ADD, 1)
i18n_path.write_text(it, encoding="utf-8")
print("i18n patched")

# ------------------------------------------------------------ harness
patch("scripts/measure_page_api_latency.sh", [
    (
        "\t'Dashboard|summary|/dashboard/stocks/summary/'\n"
        "\t'Dashboard|recent stock signals|/signals/recent/?days=1'\n",
        "\t'Dashboard|summary|/dashboard/stocks/summary/'\n"
        "\t'Dashboard|recent stock signals|/signals/recent/?days=1'\n"
        "\t'Dashboard|open stock positions|/stock/positions/?status=OPEN&page_size=50'\n"
        "\t'Dashboard|latest stock signal|/stock/signals/latest/'\n",
    ),
    (
        "\t'Stock Screener|stocks (candidate filters)|$DASHBOARD_STOCKS'\n",
        "\t'Stock Dashboard|summary|/dashboard/stocks/summary/'\n"
        "\t'Stock Dashboard|open stock positions|/stock/positions/?status=OPEN&page_size=50'\n"
        "\t'Stock Dashboard|latest stock signal|/stock/signals/latest/'\n"
        "\t'Stock Dashboard|recent stock signals|/signals/recent/?days=1'\n"
        "\t'Stock Models|ledger config|/stock/ledger-config/'\n"
        "\t'Stock Screener|stocks (candidate filters)|$DASHBOARD_STOCKS'\n",
    ),
    (
        "\t'ETF Models|latest signal|/etf/signals/latest/'\n"
        "\t'ETF Models|signal history|/etf/signals/?page_size=10'\n"
        "\t'ETF Models|closed positions|/etf/positions/?status=CLOSED&page_size=20'\n"
        "\t'ETF Models|runs (alpha sort)|/etf/backtests/?page_size=5&sort=alpha'\n",
        "\t'ETF Dashboard|latest signal|/etf/signals/latest/'\n"
        "\t'ETF Dashboard|signal history|/etf/signals/?page_size=10'\n"
        "\t'ETF Dashboard|closed positions|/etf/positions/?status=CLOSED&page_size=20'\n"
        "\t'ETF Dashboard|runs (alpha sort)|/etf/backtests/?page_size=5&sort=alpha'\n"
        "\t'ETF Dashboard|signal history|/etf/signals/?page_size=10'\n"
        "\t'ETF Detail|universe by code|/etf/universe/?ts_code=$ETF_CODE&page_size=1'\n"
        "\t'ETF Detail|daily by code|/etf/daily/?ts_code=$ETF_CODE&page_size=120'\n"
        "\t'ETF Detail|features by code|/etf/features/?ts_code=$ETF_CODE&page_size=5'\n"
        "\t'ETF Detail|positions by code|/etf/positions/?ts_code=$ETF_CODE&page_size=20'\n"
        "\t'ETF Detail|signal history|/etf/signals/?page_size=60'\n"
        "\t'ETF Models|latest signal|/etf/signals/latest/'\n",
    ),
    (
        "    'Dashboard', 'Stock Screener', 'Indicator Board', 'Stock Detail',\n"
        "    'Macro Overview', 'Macro Growth', 'Macro Inflation', 'Macro Rates', 'Macro FX', 'Macro Regime',\n"
        "    'Stock Models', 'Stock Backtest', 'ETF Models', 'ETF Universe', 'ETF Backtest',\n"
        "    'Alert Center', 'Settings', 'Data Limits', 'Backfill', 'Processes',\n",
        "    'Dashboard', 'Stock Dashboard', 'Stock Screener', 'Indicator Board', 'Stock Detail',\n"
        "    'Macro Overview', 'Macro Growth', 'Macro Inflation', 'Macro Rates', 'Macro FX', 'Macro Regime',\n"
        "    'Stock Models', 'Stock Backtest', 'ETF Dashboard', 'ETF Detail', 'ETF Models', 'ETF Universe', 'ETF Backtest',\n"
        "    'Alert Center', 'Settings', 'Data Limits', 'Backfill', 'Processes',\n",
    ),
])
print("latency harness patched")

# browser harness: ETF_CODE discovery + ROUTES
mb = ROOT / "scripts/measure_browser_time_to_data.sh"
bt = mb.read_text(encoding="utf-8")
if "ETF_CODE" not in bt:
    anchor = "ROUTES=("
    idx = bt.index(anchor)
    DISCOVERY = '''ETF_CODE=$("$PYTHON" - <<'PY'
import json, urllib.request
try:
    with urllib.request.urlopen("http://localhost:8000/api/v1/etf/universe/?page_size=1&is_rankable=true") as r:
        rows = json.load(r)["results"]
except Exception:
    rows = []
print(rows[0]["ts_code"] if rows else "")
PY
)
if [[ -z "$ETF_CODE" ]]; then
\techo "no rankable ETF rows to build an ETF Detail route from; is the database reachable?" >&2
\texit 1
fi

'''
    bt = bt[:idx] + DISCOVERY + bt[idx:]
old_routes_prefix = 'ROUTES=("/dashboard" "/stock/screener"'
new_routes_prefix = 'ROUTES=("/dashboard" "/stock/dashboard" "/stock/screener"'
if old_routes_prefix not in bt:
    raise SystemExit("ROUTES prefix missing")
bt = bt.replace(old_routes_prefix, new_routes_prefix, 1)
bt = bt.replace('"/etf/models"', '"/etf/dashboard" "/etf/detail/$ETF_CODE" "/etf/models"', 1)
mb.write_text(bt, encoding="utf-8")
print("browser harness patched")

# ------------------------------------------------------------ gate test
tf = ROOT / "apps/core/tests_frontend.py"
tt = tf.read_text(encoding="utf-8")
tt = tt.replace("# The twenty routed pages", "# The twenty-three routed pages", 1)
tt = tt.replace('        "Dashboard",\n        "Stock Screener",\n',
                '        "Dashboard",\n        "Stock Dashboard",\n        "Stock Screener",\n', 1)
tt = tt.replace('        "ETF Models",\n        "ETF Universe",\n        "ETF Backtest",\n',
                '        "ETF Dashboard",\n        "ETF Detail",\n        "ETF Models",\n        "ETF Universe",\n        "ETF Backtest",\n', 1)
old_loop = 'for path in ("/dashboard", "/stock/models", "/stock/detail/600519", "/macro", "/macro/rates", "/etf/models"):'
if old_loop not in tt:
    raise SystemExit("deep-link loop missing")
tt = tt.replace(old_loop,
                'for path in ("/dashboard", "/stock/dashboard", "/stock/models", "/stock/detail/600519", "/macro", "/macro/rates", "/etf/dashboard", "/etf/detail/510300.SH", "/etf/models"):', 1)
tf.write_text(tt, encoding="utf-8")
print("gate test patched")
print("PR5 STEP B WIRED")
