# 璇玑 Armillary

A Django-based platform for analysing Chinese A-share markets over the CSI 500
benchmark universe. It ingests market, fundamental and macro data; derives
technical and factor features; runs three prediction models; and
backtests trading strategies against point-in-time benchmarks.

The daily stock feed is scoped to that contract: roughly 499 OHLCV rows per session,
one per current CSI 500 constituent. The ~1,912 assets in `markets_asset` are the
historical union accumulated since the 2010 onboarding, not a feed target — so a
per-session row count near 500 is the expected state, not a coverage gap.

Bilingual (English / Simplified Chinese). REST API plus a React dashboard and a
live WebSocket alert stream.

---

## Documentation map

This README is orientation only. Everything else is split by purpose.

**Documentation authority is split (2026-12-25).** Generated sheets, preregistrations and
evidence ledgers stay in this repo — CI and import-time tests depend on them. Hand-written
reference and runbooks now live in the owner's investment knowledge base
(`investment-kb/xuanji/`); the paths below are kept as compatibility stubs so existing
pointers in generated sheets, docstrings and `BACKLOG.md` still resolve. **Edit the KB copy,
not the stub.** The `Authority` column says which is which.

| I want to… | Read | Authority |
| --- | --- | --- |
| Understand *why* the system works the way it does | [`TECHNICAL_GUIDE.md`](TECHNICAL_GUIDE.md) | this repo |
| Set up a machine | [`docs/how-to/local-setup.md`](docs/how-to/local-setup.md) | investment-kb `xuanji/runbooks/local-setup.md` (stub) |
| Run the services in WSL2 | [`docs/how-to/wsl-services.md`](docs/how-to/wsl-services.md) | investment-kb `xuanji/runbooks/wsl-services.md` (stub) |
| Populate or repair the database | [`docs/how-to/backfill.md`](docs/how-to/backfill.md) | investment-kb `xuanji/runbooks/backfill.md` (stub) |
| Run the one-time CSI 500 universe migration | [`docs/how-to/csi500-migration-runbook.md`](docs/how-to/csi500-migration-runbook.md) | investment-kb `xuanji/runbooks/csi500-migration-runbook.md` (stub) |
| Retrain, promote, or roll back a model | [`docs/how-to/retrain.md`](docs/how-to/retrain.md) | investment-kb `xuanji/runbooks/retrain.md` (stub) |
| Configure the model artifact store (MinIO/S3) | [`docs/how-to/artifact-store.md`](docs/how-to/artifact-store.md) | investment-kb `xuanji/runbooks/artifact-store.md` (stub) |
| Run the tests | [`docs/how-to/testing.md`](docs/how-to/testing.md) | investment-kb `xuanji/runbooks/testing.md` (stub) |
| Call the API | [`docs/reference/api.md`](docs/reference/api.md) | investment-kb `xuanji/reference/api.md` (stub) |
| Look up a command's options | [`docs/reference/commands.md`](docs/reference/commands.md) *(generated)* | this repo (generated) |
| Look up a Celery task or queue | [`docs/reference/celery.md`](docs/reference/celery.md) *(generated)* | this repo (generated) |
| Look up an environment variable | [`docs/reference/env.md`](docs/reference/env.md) *(generated)* | this repo (generated) |
| Look up current data coverage | [`docs/reference/metrics.md`](docs/reference/metrics.md) *(generated)* | this repo (generated) |
| Look up the deployed model registry | [`docs/reference/models.md`](docs/reference/models.md) *(generated)* | this repo (generated) |
| Understand a historical data correction that is no longer in the code | [`docs/reference/sentiment-data-corrections.md`](docs/reference/sentiment-data-corrections.md) | this repo |
| Diagnose a failed sync or stuck task | [`docs/how-to/runbook-sync-failure.md`](docs/how-to/runbook-sync-failure.md) | investment-kb `xuanji/runbooks/runbook-sync-failure.md` (stub) |
| Diagnose missing provider data | [`docs/how-to/runbook-provider-blackout.md`](docs/how-to/runbook-provider-blackout.md) | investment-kb `xuanji/runbooks/runbook-provider-blackout.md` (stub) |
| Diagnose stale derived data | [`docs/how-to/runbook-stale-data.md`](docs/how-to/runbook-stale-data.md) | investment-kb `xuanji/runbooks/runbook-stale-data.md` (stub) |
| Deploy the fetch-only NAS stack and run the full-market sync | [`docs/how-to/runbook-full-market-sync.md`](docs/how-to/runbook-full-market-sync.md) | investment-kb `xuanji/runbooks/runbook-full-market-sync.md` (stub) |
| Work on the frontend | [`frontend/README.md`](frontend/README.md) | this repo |
| Contribute | [`CONTRIBUTING.md`](CONTRIBUTING.md) | this repo |
| See what shipped | [`CHANGELOG.md`](CHANGELOG.md) | this repo |
| See what is open | [`BACKLOG.md`](BACKLOG.md) — index of issues, then [`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md) for the evidence | this repo |

The five *generated* sheets are produced from the live database and repository
configuration, never hand-edited:

```bash
python manage.py export_documentation_facts          # regenerate
python manage.py export_documentation_facts --check   # fail if stale
```

---

## Architecture

Eight Django apps with a strict upstream → derived ordering. `sentiment` is gone entirely:
#117 deleted its models, tasks, providers and surfaces, and #121 deleted the package and its
migrations once production had applied them -- so the honest count here is eight, not the
nine this campaign started from.

| App | Responsibility |
| --- | --- |
| `core` | Pagination, historical floor, data-quality validation, docs generation |
| `markets` | Universe and price foundation: assets, OHLCV, trading calendar, suspensions, index membership, benchmarks |
| `analytics` | Stored technical indicators, signal events, alerts, screeners, dashboard DTO |
| `factors` | Fundamentals, money flow, margin detail, capital flow, factor scores |
| `macro` | Monthly macro surface and inferred market regime |
| `sentiment` | *deleted* (#52, 2026-11-11) — not an installed app; its corrections history is in docs/reference/sentiment-data-corrections.md |
| `prediction` | Heuristic, LightGBM, and LSTM models; trade decisions; model registry |
| `backtest` | Run engine, trades, comparison curves, benchmark export |
| `developer` | Public API changelog |

### Data flow

```
TuShare / AkShare
        │
        ▼
    markets ──── OHLCV · trading calendar · suspensions · index membership
        │
        ├──────────────┬───────────────┐
        ▼              ▼               ▼
   analytics        factors          macro
  indicators,     fundamentals,    yields, PMI,
  signals, RS     capital flow,    CPI, regime
        │              │               │
        └──────────────┴───────┬───────┘
                               ▼
                          prediction
              heuristic · LightGBM · LSTM · trade decisions
                               │
                               ▼
                            backtest
        runtime candidate generation · TP/SL exits · fee model
                               │
                               ▼
              REST API · WebSocket · React dashboard · reports/
```

### Cross-cutting contract

One rule governs every cross-sectional calculation, training-sample filter,
backtest candidate pool, benchmark build, and daily prediction:

```
date >= 2010-01-01   ->  CSI 500 (000905.SH)
```

Silent fallback to "all assets" is prohibited — workflows fail closed when
point-in-time membership coverage is missing. The canonical implementation is
`apps/markets/benchmarking.py`. A shared `2010-01-01` historical floor
(`HISTORICAL_DATA_FLOOR`) bounds routine backfills.

### Runtime components

Django + DRF serve the REST API, admin, OpenAPI schema, and -- since the SPA
merge -- the built React dashboard itself through `django-vite` +
`whitenoise`. Channels over Redis carries the WebSocket alert stream through
ASGI. PostgreSQL is the primary store; Redis holds the cache, the Celery broker,
and the Channels layer. Celery Beat drives the daily schedule across four queues
(`ops`, `backtest`, `train-lightgbm`, `train-lstm`). The React 19 + Vite
dashboard is built once and served from Django's origin; the standalone Vite dev
server on port 5173 (proxying `/api` and `/ws` to the backend) remains available
for HMR-driven frontend work.

---

## Quickstart

Full detail, including TA-Lib and service provisioning, is in
[`docs/how-to/local-setup.md`](docs/how-to/local-setup.md).

```bash
# 1. Environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1              # or: source .venv/bin/activate
pip install -r requirements/local.txt

# 2. Configuration
Copy-Item .env.example .env               # or: cp .env.example .env
#    then edit DATABASE_URL, REDIS_URL, CELERY_BROKER_URL, TUSHARE_TOKEN

# 3. Verify PostgreSQL, Redis, and Python dependencies
.\scripts\verify_local_stack.ps1          # or: ./scripts/verify_local_stack.sh

# 4. Schema
python manage.py migrate
python manage.py createsuperuser          # optional: /admin/ only, the API needs no account

# 5. Frontend
cd frontend && npm install && cd ..

# 6. Run everything — VS Code task "Run local stack", or four terminals
```

| Surface | URL |
| --- | --- |
| Dashboard | `http://localhost:8000/` (Django-served SPA) |
| Dashboard (HMR) | `http://localhost:5173/` (pure Vite dev server) |
| API | `http://localhost:8000/api/v1/` |
| Admin | `http://localhost:8000/admin/` |
| Swagger | `http://localhost:8000/api/v1/schema/swagger-ui/` |

The database starts empty. Populating it is a separate multi-stage workflow —
[`docs/how-to/backfill.md`](docs/how-to/backfill.md).

**Celery workers consume only the queues they are told to.** A single default
worker will never run a backtest or a retrain. See
[`docs/how-to/local-setup.md`](docs/how-to/local-setup.md) §11.

---

## Tests

```bash
python manage.py test --keepdb      # backend, 339 tests
cd frontend && npm test             # frontend, 31 tests
```

Always pass `--keepdb`. Without it a stale test database triggers an interactive
drop prompt that fails in any non-interactive shell. Detail in
[`docs/how-to/testing.md`](docs/how-to/testing.md).

---

## Deployment

**Not implemented.** There is no infrastructure-as-code and no cloud deployment. The
local stack runs `manage.py runserver` (`compose/local/django/start.sh`,
`scripts/run_backend.sh`), and **no process invokes an ASGI/WSGI server**. `config/asgi.py`
does define a Channels/websocket ASGI app, but nothing serves it.

`requirements/production.txt` and its `.in` have been **removed** (#149): they were
installed nowhere — CI and the only Docker image both install `local.txt` — so their
`daphne` / `gunicorn` / `uvicorn` pins described a deployment that does not happen.
`gunicorn` and `uvicorn` still appear in `local.txt` as mlflow transitive dependencies;
that is a closure fact, not a deployment claim. `channels` remains a direct pin in
`base.in` because the ASGI app and the channel layer use it.

`.github/workflows/ci.yml` runs a blocking backend job and a blocking frontend job. If a
real server is ever wired up, that is a deployment project: serve the existing ASGI app,
pin the server by intent in `base.in`, and recompile (see
[`docs/how-to/recompile-requirements.md`](docs/how-to/recompile-requirements.md)).

A cloud deployment (managed PostgreSQL and Redis, container orchestration, CI/CD,
metrics, error tracking, and the artifact object store already in use locally) is a
plan, not a capability. The deployment-hygiene decisions that have to be made first are under
owner decisions in [`BACKLOG.md`](BACKLOG.md).

---

## Licence

Private and proprietary — all rights reserved. See [`LICENSE`](LICENSE).
