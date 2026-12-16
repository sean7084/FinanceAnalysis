# Armillary Frontend

React 19 + TypeScript + Vite dashboard for the Armillary platform.

Django now serves the built bundle itself through `django-vite` +
`whitenoise` (see `../apps/core/views.py` and
`../apps/templates/frontend/index.html`), so the canonical dashboard URL is
`http://localhost:8000/`. The standalone Vite dev server on port 5173 remains
the HMR entry point for frontend-only work; both flows are documented in
[`../docs/how-to/local-setup.md`](../docs/how-to/local-setup.md) §12.

This replaces the original Vite scaffold README, which described the template
rather than this application.

---

## Commands

```bash
npm install
npm run dev        # http://localhost:5173
npm test           # vitest run — single pass
npm run lint       # eslint
npm run build      # tsc -b && vite build
npm run preview    # serve the production build
```

### Why the scripts call Node directly

`package.json` invokes binaries as `node ./node_modules/vite/bin/vite.js` rather
than `vite`. This is deliberate: it bypasses npm's platform shim layer, which is
where a class of Windows path-resolution failures originates in this environment.

Keep that form when adding scripts. Use `npm run <script>`, not `npx <binary>` —
`npx` reintroduces the shim.

To watch tests during development, call Vitest without the `run` argument:

```bash
node ./node_modules/vitest/vitest.mjs
```

---

## Dev server and proxy contract

`vite.config.ts`:

```ts
base: '/static/',            // align built asset URLs with Django STATIC_URL
server: {
  host: '0.0.0.0',
  port: 5173,
  strictPort: true,
  origin: 'http://localhost:5173',   // lets Django-rendered pages resolve HMR URLs
  proxy: {
    '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    '/ws':  { target: 'ws://127.0.0.1:8000',   changeOrigin: true, ws: true },
  },
},
build: {
  manifest: true,                    // writes dist/.vite/manifest.json
  outDir: 'dist',
  emptyOutDir: true,
  rollupOptions: {
    // Key the manifest entry as `src/main.tsx` instead of `index.html` so
    // django-vite's `{% vite_asset 'src/main.tsx' %}` resolves in prod mode.
    input: { main: fileURLToPath(new URL('./src/main.tsx', import.meta.url)) },
  },
},
```

`strictPort: true` means Vite **fails** rather than silently moving to 5174 when
the port is taken. That is intentional — `DJANGO_VITE_DEV_SERVER_PORT` and any
bookmarked HMR links assume 5173.

Because both `/api` and `/ws` are proxied, application code uses **relative**
paths and never hardcodes a backend origin. `lib/api.ts` defaults to
`import.meta.env.VITE_API_BASE_URL ?? '/api/v1'`. Relative paths keep working
unchanged when the SPA is served from Django's origin — same-origin requests
never hit the proxy.

The backend must be running on `127.0.0.1:8000`. See
[`../docs/how-to/local-setup.md`](../docs/how-to/local-setup.md).

---

## Serving from Django

`../apps/templates/frontend/index.html` renders the SPA shell and emits three
django-vite template tags: `{% vite_react_refresh %}`, `{% vite_hmr_client %}`,
and `{% vite_asset 'src/main.tsx' %}`. Which URLs those tags produce depends on
`DJANGO_VITE_DEV_MODE` (see `../config/settings/base.py`):

| Mode | URLs emitted | Requires |
| --- | --- | --- |
| `True` (dev) | `http://localhost:5173/@vite/client`, `http://localhost:5173/src/main.tsx`, React Refresh preamble | Vite dev server running |
| `False` (prod) | `/static/assets/main-<hash>.js`, `/static/assets/main-<hash>.css`, modulepreload links | `frontend/dist/.vite/manifest.json` (produced by `npm run build`) |

The default is `False`, so Django serves the built bundle and no Vite process is
needed. Set `DJANGO_VITE_DEV_MODE=True` in `.env` for a Django-served HMR session;
the setting lives in `../config/settings/base.py` rather than in a launcher script
so that a bare `manage.py runserver` and `scripts/restart_cold_stack.sh` agree with
`scripts/run_local_stack.sh`.

`../config/urls.py` mounts the shell at `/` and at a negative-lookahead
catch-all `^(?!api/|admin/|static/|media/|ws/).*$`, so every
client-side route (`/dashboard`, `/stock/<symbol>`, `/macro`, ...) resolves to
the same shell and `react-router-dom` picks up from there.

### Public assets

Files under `public/` are copied into `frontend/dist/` by `npm run build` and
are also served by Vite at `/static/<name>` in dev. The Django-rendered shell
references `favicon.svg` through `{% static 'favicon.svg' %}`, so a copy of
every file in `public/` must also live in `../apps/static/`. Currently:
`favicon.svg` and `icons.svg`. When you add a new public asset, mirror it to
`../apps/static/` or the Django-served shell will 404 on it.

### Production image

The `frontend-build` stage in `../compose/local/django/Dockerfile` runs
`npm ci && npm run build` on `node:22-alpine`, and the runtime stage copies
`/frontend/dist` into `/app/frontend/dist`. `.dockerignore` excludes
`frontend/node_modules` and `frontend/dist` so a stale host copy can never
shadow the built assets. `docker-compose.yml` adds an anonymous volume at
`/app/frontend/dist` on the `django` service so the `.:/app` bind-mount does
not hide the image-baked build.

---

## Routes

Defined in `App.tsx` with `createBrowserRouter`, all nested under an `AppShell`
layout and lazy-loaded through `React.lazy` + `Suspense`.

| Path | Page | Purpose |
| --- | --- | --- |
| `/dashboard` | `DashboardPage` | Freshness panel, ETF summary, stock model summary: KPIs, today's signal events, the not-yet-enabled ledger notice |
| `/stock/dashboard` | `StockDashboardPage` | Stock model KPIs, today signals and open simulated positions |
| `/stock/screener` | `StockScreenerPage` | Candidate filter configuration, carried-over backtest reminder fields, filtered candidate table |
| `/stock/indicator-board` | `IndicatorBoardPage` | All-stocks technical indicator board |
| `/stock/models` | `StockModelsPage` | Stock model registry, artifacts, ensemble weights, feature importance |
| `/stock/backtest` | `BacktestWorkbenchPage` | Run creation, rolling batches, comparison curves, trade detail |
| `/stock/detail/:symbol` | `StockDetailPage` | Single-asset detail with candlestick and probability charts |
| `/macro` | `MacroOverviewPage` | Latest value of each macro series and the current phase |
| `/macro/growth` | `MacroGrowthPage` | Manufacturing / non-manufacturing PMI and the 3-month delta |
| `/macro/inflation` | `MacroInflationPage` | CPI, PPI and the scissors between them |
| `/macro/rates` | `MacroRatesPage` | Seven treasury tenors and the 10Y-3Y slope |
| `/macro/fx` | `MacroFxPage` | FXCM dollar index basket and CNY per USD |
| `/macro/regime` | `MacroRegimePage` | Macro phase and event-tag history |
| `/etf/dashboard` | `EtfDashboardPage` | Rotation signal, selection and ranking, simulated ledger, equity comparison |
| `/etf/detail/:code` | `EtfDetailPage` | Per-fund detail: bars, features, ledger legs, recent rankings |
| `/etf/models` | `EtfModelsPage` | ETF model status: ETF ranker card, strategy parameters |
| `/etf/universe` | `EtfUniversePage` | The rankable ETF directory with search and paging |
| `/etf/backtest` | `EtfBacktestWorkbenchPage` | ETF rule-backtest creation, progress, pause/resume, server-side sorting |
| `/backfill` | `BackfillPage` | Catch-up gap survey, the live pass, run history, series registry, one bounded trigger |
| `/processes` | `ProcessesPage` | Current catch-up pass, running backtests, the next 48 h of beat work, and the tasks the workers are executing |
| `/alerts` | `AlertCenterPage` | Live WebSocket stream plus `/alert-events/` history |
| `/settings` | `SettingsPage` | Display language only |
| `/data-limits` | `DataLimitsPage` | Stored data extents, the date contract, model thresholds, ETF coverage counts |

Twenty-three routes render a page (each wrapped in `withSuspense`), and the table
lists those twenty-three pages. Redirects live outside `App.tsx` in
`src/routes/redirects.tsx`: `/` -> `/dashboard`, `/models` -> `/stock/models`,
`/backtest` -> `/stock/backtest`, `/indicator-board` -> `/stock/indicator-board`,
`/stock` -> `/stock/dashboard`, `/stock/<symbol>` -> `/stock/detail/<symbol>`,
and `/etf`, `/etf/<typo>`, `/etf/<typo>/<more>` -> `/etf/dashboard`. They are
`<Navigate replace>` elements and deliberately not wrapped, because
`apps/core/tests_frontend.py` counts page wrappers rather than URL entries — and
a legacy `path:` literal in `App.tsx` would derive a measured-route prefix that
no RENAMED harness entry could satisfy.

--- | --- | --- |
| `/` | `DashboardPage` | Freshness panel, ETF summary, composite stock board: factors, indicators, sentiment, dual-model trade decisions |
| `/indicator-board` | `IndicatorBoardPage` | All-stocks technical indicator board |
| `/stock/:symbol` | `StockDetailPage` | Single-asset detail with candlestick and probability charts |
| `/macro` | `MacroContextPage` | Macro snapshots and inferred market regime |
| `/models` | `ModelMonitoringPage` | Model registry, artifacts, ensemble weights, feature importance |
| `/backtest` | `BacktestWorkbenchPage` | Run creation, rolling batches, comparison curves, trade detail |
| `/etf` | — | Redirect to `/`; the ETF page was split into the two routes below |
| `/etf/models` | `EtfModelsPage` | Selected ETFs, full ranking, strategy parameters, realised ledger, equity comparison |
| `/etf/universe` | `EtfUniversePage` | The rankable ETF directory with search and paging |
| `/etf/backtest` | `EtfBacktestWorkbenchPage` | ETF rule-backtest creation, progress, pause/resume, server-side sorting |
| `/backfill` | `BackfillPage` | Catch-up gap survey, the live pass, run history, series registry, one bounded trigger |
| `/processes` | `ProcessesPage` | Current catch-up pass, running backtests, the next 48 h of beat work, and the tasks the workers are executing |
| `/alerts` | `AlertCenterPage` | Live WebSocket stream plus `/alert-events/` history |
| `/settings` | `SettingsPage` | Display language and the date contract |
| `/data-limits` | `DataLimitsPage` | Stored data extents, model thresholds, ETF coverage counts |

Fourteen routes render a page (each wrapped in `withSuspense`), and the table
lists those fourteen pages plus the `/etf` redirect row. `/etf` is a
`<Navigate to="/" replace />` and deliberately not wrapped, because
`apps/core/tests_frontend.py` counts page wrappers rather than URL entries.

> `pages/ScreenerPage.tsx` was removed in v0.1.17. It was never routed — nothing
> imported it — and its only live code was a credential-presence check, so the
> screener workflow stays where it was absorbed: the dashboard.

---

## Layout

```
src/
  App.tsx                     Router + lazy page loading
  main.tsx                    Entry point
  i18n.tsx                    Bilingual dictionary and useI18n()
  types.ts                    Shared DTO types
  App.css / index.css         Styling (no CSS framework)
  lib/
    api.ts                    HTTP client and all endpoint calls
    dashboardCandidateFilters.ts   Dashboard filter bundle <-> URL search params
    emptyValues.ts            Module-level empty DTO constants (stable identity for memos)
    format.ts                 Shared number / timestamp / path formatting for pages
  hooks/
    useApiResource.ts         TTL cache wrapper for page data
  components/
    layout/AppShell.tsx           Chrome, grouped navigation
    layout/ParamTable.tsx         Caption + key/value table for strategy knobs
    freshness/FreshnessPanel.tsx  One card per freshness domain
    etf/EtfSummary.tsx            Dashboard ETF KPIs and open positions
    charts/CandlestickChart.tsx        lightweight-charts
    charts/ProbabilityChart.tsx        recharts
    charts/BacktestComparisonChart.tsx recharts
  pages/                      One file per route, plus *.test.tsx siblings
  test/setup.ts               Vitest setup, registered by vite.config.ts
```

Two chart libraries, deliberately: `lightweight-charts` for the candlestick view
(it is built for financial time series and handles large bar counts), `recharts`
for everything else.

---

## HTTP transport

There is no authentication anywhere in the frontend. The backend serves every
endpoint anonymously, so `lib/api.ts` holds no credentials, reads none from
storage, and attaches no `Authorization` or `X-API-Key` header. It also passes no
`credentials` option, which leaves `fetch`'s `same-origin` default in place: a
browser logged into `/admin/` therefore *does* send its `sessionid` on same-origin
API calls. That is harmless — `DEFAULT_AUTHENTICATION_CLASSES` is empty in the
Django settings, so no authenticator ever reads it. That setting, not anything in
this file, is what keeps an admin session from affecting the SPA.

Generic transport is `apiGet` / `apiPost` / `apiDelete`, all typed and all
funnelling through the same error handling:

| Function | Sends | Returns |
| --- | --- | --- |
| `apiGet<T>(path)` | `GET`, `Content-Type: application/json` | parsed JSON as `T` |
| `apiPost<T>(path, body)` | `POST` with `JSON.stringify(body)` | parsed JSON as `T` |
| `apiDelete<T>(path)` | `DELETE` | `T`, or `null` on 204 / empty body |

A non-2xx response becomes an `ApiRequestError` carrying the HTTP status and,
when DRF returned one, the `detail` string — so pages can distinguish "no data"
from "backend down" without inspecting a raw `Response`. Paths are relative to
`API_BASE` (`VITE_API_BASE_URL`, default `/api/v1`) and each helper's `path`
argument starts with its own `/`.

Pagination is the shared `Paginated<T>` shape (`count` / `next` / `previous` /
`results`); list helpers page through it themselves where a board needs more
than one page.

---

## WebSocket alerts

The backend still mounts `/ws/alerts/` (`apps/analytics/consumers.py`,
`apps/analytics/routing.py`, `config/asgi.py`), but no supported startup path
serves ASGI — every launcher runs `manage.py runserver`, and `daphne` is kept
out by `scripts/check_pin_drift.py` — so the route answers 404 in practice.
The SPA therefore no longer opens a socket: `/alerts` reads
`/alert-events/` over REST, and `send_alert_notifications` records `FAILED`
when no configured channel dispatched.

Frames, for the day an ASGI server runs, are JSON:

```json
{
  "type": "alert",
  "event_id": 123,
  "asset_symbol": "600519",
  "alert_name": "RSI oversold",
  "message": "RSI(14) crossed below 30",
  "created_at": "2026-06-30T08:15:00Z"
}
```

The socket is receive-only. Alert events are persisted for history at
`/api/v1/alert-events/`, which is what `/alerts` reads — see
[`../docs/reference/metrics.md`](../docs/reference/metrics.md).

---

## Internationalisation

`i18n.tsx` is a self-contained bilingual dictionary (English and Simplified
Chinese) exposed through `useI18n()`, which returns `{ t, locale, ... }`. There is
no external i18n library and no lazy-loaded locale bundles.

Every user-facing string goes through `t('some.key')`. Keys are dotted and grouped
by area (`common.loading`, `backtest.*`, `dashboard.*`). When adding UI, add both
translations — a missing key renders the key itself, which is visible but ugly.

The backend is bilingual too: `django-modeltranslation` translates model fields,
and `LANGUAGES` is `en` + `zh-hans`. Frontend `t()` keys and backend translated
fields are independent systems; do not assume a key exists on both sides.

---

## Dashboard filter state

`lib/dashboardCandidateFilters.ts` serialises the dashboard's candidate filters to
and from URL search params, so a filtered view is shareable and survives a reload.

It owns the weekday label mapping (`MON`…`FRI` ↔ ISO 1–5), the mapping from a
top-N metric to its implied horizon (`topNMetricHorizon`), candidate limit and
horizon resolution, the default filter bundle, and the
`buildDashboardFilterBundleFromRunnerConfig` bridge that lets a backtest runner
configuration pre-populate the dashboard.

This is the module to change when adding a dashboard filter — the URL contract
lives here, not in the page component.

---

## Testing

Vitest with `jsdom`, setup file `src/test/setup.ts`, `@testing-library/react` plus
`@testing-library/user-event` and `@testing-library/jest-dom`.

| File | Focus |
| --- | --- |
| `pages/BacktestWorkbenchPage.test.tsx` | Runner form behaviour, parameter submission, horizon/metric coupling |
| `lib/queryCache.test.ts` | Shared cache hits, invalidation by prefix and in total |
| `pages/DashboardPage.test.tsx` | Filter application, candidate rendering |
| `lib/api.test.ts` | HTTP transport and error handling |
| `pages/IndicatorBoardPage.test.tsx` | Board rendering |

Tests colocate with their subject as `<Name>.test.tsx`. Page and library tests mock
`lib/api.ts` rather than the network. Neither needs a backend.

Run the whole suite with `npm test`. There is no watch-mode script and no coverage
configuration.

---

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `/api/v1` | API base; leave relative so the proxy handles it |

Vite exposes only variables prefixed `VITE_`, and they are inlined at build time —
a change requires a rebuild, not just a restart. Set them in `frontend/.env.local`
(gitignored) rather than editing `vite.config.ts`.

---

## Related documentation

| Topic | Location |
| --- | --- |
| API contracts, pagination, WebSocket protocol | [`../docs/reference/api.md`](../docs/reference/api.md) |
| Backend setup and services | [`../docs/how-to/local-setup.md`](../docs/how-to/local-setup.md) |
| Backtest parameter semantics | [`../TECHNICAL_GUIDE.md`](../TECHNICAL_GUIDE.md) §7 |
| Model registry facts | [`../docs/reference/models.md`](../docs/reference/models.md) |
