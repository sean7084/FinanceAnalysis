# How to set up the local stack

Gets a Windows or WSL2 host from a clean checkout to a running backend, worker
fleet, and frontend. Assumes no Docker.

Time: ~20 minutes on a warm machine, longer if TA-Lib needs building.

**The normal working arrangement here is two clones of the same repository, one per
OS, sharing one PostgreSQL and one Redis.** Windows keeps the browser, the editor UI
and the NVIDIA driver; WSL2 runs the Python workloads, because Celery's prefork pool
works there while the Windows path is limited to `--pool solo`. If you intend to run
backtests, training, the worker fleet, or any long-lived migration runbook, set up
[§13](#13-wsl2-the-primary-backend-runtime) first and treat §5–§8 as reference.

> ### Which directory am I in?
>
> The two clones have **different virtual-environment layouts**, and mixing them up
> fails in a way that points at the wrong cause:
>
> | Clone | Path | venv layout | Activate with |
> | --- | --- | --- | --- |
> | Windows | `C:\Users\<you>\Documents\FinanceAnalysis` | `.venv\Scripts\` | `.\.venv\Scripts\Activate.ps1` |
> | WSL2 | `~/Armillary-wsl2` (ext4) | `.venv/bin/` | `source .venv/bin/activate` |
>
> The Windows clone is *also* visible from inside WSL at
> `/mnt/c/Users/<you>/Documents/FinanceAnalysis`. **Never work there from WSL.** It
> has no `.venv/bin/`, so `source .venv/bin/activate` fails with `No such file or
> directory`; `scripts/_native_env.sh` refuses to run from a `/mnt/*` root by design;
> and file I/O over the 9P mount is far slower than ext4.
>
> The Windows clone keeps its own directory name: the project was renamed to
> 璇玑 / Armillary, which moved the WSL2 checkout and the GitHub repo, but no
> rename was performed on the Windows machine. Its paths above are therefore
> still `FinanceAnalysis`, and that is accurate, not stale.
>
> The failure is confusing because activation failing does **not** stop the next
> command. `pip install -r requirements/local.txt` then runs against the *system*
> Python and dies with `error: externally-managed-environment` (PEP 668) — which
> reads like a pip or packaging problem but is really "you are in the wrong
> directory, so no venv was ever active". Check `pwd` first; the shell prompt is the
> only thing telling you which clone you are in.

---

## 1. Prerequisites

| Component | Version | Notes |
| --- | --- | --- |
| Python | 3.12 – 3.14 | CI pins 3.14; the WSL2 clone runs 3.12.3 and passes the full suite. Needs `venv` — on Ubuntu, `sudo apt install python3-venv python3-full` |
| PostgreSQL | 15 | Runs **outside** the repo — host service or another machine |
| `postgresql-client` | ≥ 15 | WSL2 only, and only for `pg_dump`. Not installed by default, and the CSI 500 runbook's backup step needs it |
| Redis | 7 | Runs **outside** the repo — same |
| MinIO *(optional)* | recent | S3 model-artifact store, only when `ARTIFACT_STORE_BACKEND=s3`. Runs **outside** the repo (NAS) — see [`artifact-store.md`](artifact-store.md) and `deploy/minio/` |
| Node.js + npm | current LTS | Frontend only |
| TA-Lib | C library | See §4 — the most common first-run failure |
| Git | any recent | |
| PowerShell 7 | `pwsh` | Windows launcher scripts |

**Do not `apt install python3-pip` in WSL2.** Ubuntu 24.04 marks its system Python
as externally managed, so a system-wide `pip install` is refused by design. The venv
created in §5 ships its own pip at `.venv/bin/pip`; a system one is never needed and
installing it makes the wrong-directory mistake above harder to diagnose, because you
get a packaging error instead of `command not found`.

The Compose stack in `docker-compose.yml` no longer starts PostgreSQL or Redis.
Those services must already be reachable at whatever `.env` points to.

---

## 2. Provision PostgreSQL

```sql
CREATE ROLE armillary WITH LOGIN PASSWORD 'armillary';
CREATE DATABASE armillary OWNER armillary;
```

Grant the role `CREATE` on the database — Django's test runner creates and
destroys a `test_armillary` database, which needs that privilege.

If the server is on another host, ensure `postgresql.conf` has a matching
`listen_addresses` and `pg_hba.conf` permits the client network with
`scram-sha-256`.

---

## 3. Provision Redis

`.env.example` uses credentialed URLs, so Redis needs authentication configured —
see "Getting the URL shape right" below before copying those URLs verbatim:

```conf
# redis.conf
requirepass <your-password>
maxmemory 2gb
maxmemory-policy noeviction
```

`noeviction` matters: Redis holds the Celery broker (db 0), the Django cache
(db 1), and the Channels layer. Silent key eviction under `allkeys-lru` causes
tasks to vanish and cached responses to be dropped mid-session.

### Getting the URL shape right

`.env.example` ships `redis://armillary:armillary@host:6379/1`. The
part before the colon is a Redis **ACL username**. Which form is correct depends
entirely on how the server was configured, and the two are not interchangeable:

| Server configuration | Correct URL |
| --- | --- |
| ACL user created (`ACL SETUSER armillary …`) | `redis://armillary:<pw>@host:6379/1` |
| `requirepass <pw>` only, no ACL user | `redis://:<pw>@host:6379/1` — **empty username** |

**This deployment uses a real ACL user.** Verified by probing all four forms
against the configured server:

| Form tried | Result |
| --- | --- |
| `armillary:<pw>@` | **PING OK** |
| `:<pw>@` (empty username) | AuthenticationError |
| `default:<pw>@` | AuthenticationError |
| no password | AuthenticationError |

So the empty-username form that works for a plain `requirepass` server **fails
here**. Do not "simplify" a working `REDIS_URL` by dropping the username.

Both failure modes produce the same message, which is why probing beats guessing:

```
redis.exceptions.AuthenticationError: invalid username-password pair or user is disabled.
```

An unauthenticated connection is *also* rejected, so seeing this error with no
credentials at all tells you the server requires auth rather than that your
username is wrong.

Always verify rather than reason about it:

```bash
./scripts/verify_local_stack.sh     # or .ps1 -- both probe through psycopg2 / redis-py
```

Both scripts now connect through the Python drivers and redact credentials from all
output, including failure messages. They previously shelled out to `pg_isready` and
`redis-cli`, which do not exist on Windows, so the PowerShell verifier skipped both
probes and still exited 0 — which is how a wrong Redis password survived
undetected while the documented verification step reported success.

A wrong credential is not a test-only concern. The same one backs the default
Django cache and the Channels layer, so a mismatch disables `cache_page`
responses and leaves the WebSocket alert stream without a functioning channel
layer. It accounted for 93 of the 109 failing backend tests before it was
corrected — see [`testing.md`](testing.md) §6.1.

Two related traps:

- `REDIS_URL` and `CELERY_BROKER_URL` are **separate variables** pointing at
  different logical databases. Updating one and not the other leaves the broker
  authenticating with a stale password.
- A malformed URL fails quietly in a confusing way. If the `:` separating username
  from password is mistyped as `/`, `urlparse` reads the *username* as the hostname
  and pushes the credential into the path — Django then tries to connect to a host
  literally named `armillary`. Percent-encode any password character that is
  significant in a URL (`:` → `%3A`, `/` → `%2F`, `@` → `%40`, also `#`, `?`, `%`).

Three logical databases are in use:

| URL setting | DB | Purpose |
| --- | --- | --- |
| `CELERY_BROKER_URL` | 0 | Celery broker **and** result backend |
| `REDIS_URL` | 1 | Django cache, `cache_page` responses, Channels layer |

`CELERY_RESULT_BACKEND` is **not** read from the environment — `config/settings/base.py`
assigns it from `CELERY_BROKER_URL`. Setting it in `.env` has no effect. See
[`../reference/env.md`](../reference/env.md).

---

## 4. Install TA-Lib

`requirements/base.txt` declares an unpinned `TA-Lib`, which is the Python
**wrapper**. It needs the underlying C library present at build or import time.
`scripts/verify_local_stack.sh` fails if `import talib` raises.

### Windows

Try the wheel first:

```powershell
.\.venv\Scripts\Activate.ps1
pip install TA-Lib
```

If that fails with a compiler error, install a prebuilt binary wheel matching
your Python version and architecture from the `cgohlke/talib-build` GitHub
releases, then:

```powershell
pip install .\ta_lib-<version>-cp314-cp314-win_amd64.whl
```

Verify:

```powershell
.\.venv\Scripts\python.exe -c "import talib; print(talib.__version__)"
```

### Linux / WSL2

Build the C library from source:

```bash
wget https://github.com/ta-lib/ta-lib/releases/download/v0.6.4/ta-lib-0.6.4-src.tar.gz
tar -xzf ta-lib-0.6.4-src.tar.gz
cd ta-lib-0.6.4
./configure --prefix=/usr
make
sudo make install
cd ..
pip install TA-Lib
```

Confirm the shared library is discoverable:

```bash
python -c "import talib; print(talib.__version__)"
```

If it imports under your login shell but not under the launcher scripts, the
`.venv` was created before the library was installed — recreate it.

---

## 5. Create the virtual environment

**One venv per clone.** Each of the two clones needs its own, created inside it.

```bash
# Linux / WSL2 -- from ~/Armillary-wsl2, NOT from /mnt/c/...
cd ~/Armillary-wsl2
python3 -m venv .venv
source .venv/bin/activate          # 'source' is required; ./.venv/bin/activate alone
                                   # fails with Permission denied
.venv/bin/pip install -r requirements/local.txt
```

```powershell
# Windows
python -m venv .venv
.\.venv\Scripts\Activate.ps1
.\.venv\Scripts\pip install -r requirements/local.txt
```

Invoking the venv's pip by path rather than relying on activation is worth the extra
typing: if activation silently failed, a bare `pip` resolves to the system one and
you get a PEP 668 `externally-managed-environment` error that says nothing about the
real problem. `.venv/bin/pip` either works or tells you the venv is missing.

**Re-run the install after every `git pull`.** `requirements/base.txt` moves — the
SPA merge added `django-vite` and `whitenoise`, and a stale venv fails at
`apps.populate()` with `ModuleNotFoundError: No module named 'django_vite'` before
any project code runs. The pull and the reinstall are one operation, not two.

Occasionally a pull also *downgrades* a package, because pins are added after a venv
was built from unpinned requirements. That is expected and correct — align to the
pin — but for `scikit-learn` it matters: `models/lightgbm/*/scaler.pkl` and
`calibrator.pkl` are pickled sklearn objects. Run the test suite after any sklearn
version change rather than assuming the artifacts still load:

```bash
python manage.py test --keepdb --settings=config.settings.test
```

**Never reuse a `.venv` copied from another OS.** The interpreter path is baked
into `pyvenv.cfg` and the console-script shims; `scripts/_native_env.*` detects
this and refuses to start rather than failing obscurely later.

`requirements/local.txt` is a single `-r base.txt` line; it is the only lockfile besides
`base.txt` (`production.in`/`.txt` were removed in #149 because nothing installed them).
There is no separate dev or test dependency set, and no ASGI/WSGI server is declared —
the local stack runs `manage.py runserver`. Both lockfiles are compiled for the CI
interpreter; see [`recompile-requirements.md`](recompile-requirements.md).

---

## 6. Configure `.env`

```powershell
Copy-Item .env.example .env      # Windows
cp .env.example .env             # bash
```

Minimum viable edits:

```dotenv
DJANGO_SECRET_KEY=<something-random>
DATABASE_URL=postgres://armillary:armillary@<db-host>:5432/armillary
REDIS_URL=redis://:<redis-password>@<redis-host>:6379/1
CELERY_BROKER_URL=redis://:<redis-password>@<redis-host>:6379/0
TUSHARE_TOKEN=<your-tushare-token>
```

There is no account or credential to configure for the API — every endpoint is
open; see [`../reference/api.md`](../reference/api.md) §2. The only outbound mail
left in the system is the alert **email** channel, which addresses the
comma-separated `ALERT_NOTIFY_EMAILS` list; empty by default, which leaves the
channel off. Leaving it off is not neutral: an event is marked `SENT` only when at
least one channel actually dispatched, so a rule whose only channel is `email`
records `FAILED` on every trigger, with no error raised. Both email backends
default to the console backend, so those messages are printed to the Django process
stdout rather than delivered.

To actually receive alert mail, do all three: set `ALERT_NOTIFY_EMAILS` and point
`EMAIL_BACKEND` at `django.core.mail.backends.smtp.EmailBackend`; run
`python manage.py refresh_alert_channels` once (the seeded `FEED_STALE` /
`DATA_STALE` rules store their channel list at seed time, so the env change alone
reaches nothing; `--dry-run` prints the diff first); then leave `check_alert_rules`
on its `*/5` beat entry — the next tick delivers and marks the event `SENT`. There
is no WebSocket channel: no startup path serves ASGI, so `/alerts` is a pure REST
history of what dispatched.

`manage.py` sets `DJANGO_READ_DOT_ENV_FILE=True` automatically when `.env`
exists. OS environment variables take precedence over `.env` values.

`.env.example` declares a subset of what settings actually reads. The complete
inventory, with defaults and the file:line of each read, is generated in
[`../reference/env.md`](../reference/env.md). Notably absent from the example:
`HISTORICAL_DATA_FLOOR` (defaults to `2010-01-01`), all `MACRO_*` and
`NEWS_BACKFILL_*` tuning keys, and the `EMAIL_*` group.

**Model artifact store (optional).** `ARTIFACT_STORE_BACKEND` defaults to `local`
(model files stay under `models/`), which needs no extra service. To externalize them
to S3/MinIO, set `ARTIFACT_STORE_BACKEND=s3` plus the `ARTIFACT_S3_*` keys (endpoint,
bucket, scoped access/secret) — all in `.env.example` and
[`artifact-store.md`](artifact-store.md). After the store is deployed:
`migrate_artifacts_to_store --execute` uploads existing families,
`sync_artifacts_from_store` populates a fresh clone's cache, and `verify_artifact_store`
confirms every active artifact resolves.

---

## 7. Verify before running anything else

```bash
./scripts/verify_local_stack.sh      # WSL2 / Linux
bash scripts/verify_local_stack.sh   # same thing, and works if the exec bit is missing
```

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify_local_stack.ps1
```

It probes PostgreSQL through `psycopg2` and both Redis databases through
`redis-py` — not through `pg_isready` / `redis-cli`, which a minimal WSL2 install
does not ship. Then it imports `celery, django, psycopg2, redis, talib`, runs
`manage.py check`, and prints the resolved database name/host/port plus the
redacted broker and cache URLs. All probing and redaction lives in
`scripts/_stack_probe.py`, shared by both scripts.

Any failure here is a configuration problem, not a code problem. Fix it before
continuing.

> **`Python dependencies: ok` is a weak signal — do not trust it alone.** That line
> imports five hardcoded modules. It cannot notice a dependency that was added to
> `requirements/base.txt` after the list was written, so it printed `ok` immediately
> before `manage.py check` died with `ModuleNotFoundError: No module named
> 'django_vite'`. The step that actually validates the installed set is
> `manage.py check`, which imports every `INSTALLED_APPS` entry. Read the two lines
> together, and treat §5's reinstall-after-pull as the real defence.

If `./scripts/verify_local_stack.sh` fails with `Permission denied`, the executable
bit is missing. The `.sh` files and the Compose entrypoints are committed as mode
`100755`; if a checkout lost that, restore it with
`git update-index --chmod=+x <paths>` and commit, or work around it locally with
`chmod +x scripts/*.sh compose/local/django/*`. Prefixing with `bash` also works and
is what CI does.

---

## 8. Migrate, and a superuser only if you want `/admin/`

```bash
python manage.py migrate
python manage.py createsuperuser   # optional — /admin/ access only
```

`createsuperuser` is no longer a setup step for anything else: the API requires
no account, and the admin is the only consumer of Django's auth. Skip it entirely
if you do not intend to browse `/admin/`.

The database starts empty. Populating it is a separate, long-running workflow —
see [`backfill.md`](backfill.md).

---

## 9. Settings module

Three names are in play, and the first two resolve to the same content:

| Entry point | `DJANGO_SETTINGS_MODULE` |
| --- | --- |
| `manage.py` | `config.settings` |
| `scripts/run_*.ps1` / `.sh` | `config.settings.local` |
| test suite, CI | `config.settings.test` |

`config/settings/__init__.py` is `from .local import *`, so they are equivalent.
`config/settings/production.py` exists but is not selected by any launcher and
has no deployment story behind it yet.

`config/settings/test.py` inherits `local.py` and replaces two things: `CACHES`
becomes `LocMemCache` and `CHANNEL_LAYERS` becomes `InMemoryChannelLayer`. Both
are Redis-backed in development, and the test suite ran against that same shared
instance — cache keys written by a test landed in the Redis that a running
development server reads, so a test could serve a stale dashboard payload to the
browser, and the real instance's contents were never reproducible. The database
is deliberately left pointing at the real PostgreSQL: these queries depend on
vendor-specific behaviour (`ArrayAgg`, `DistinctExpr`, window functions) and an
SQLite stand-in would pass a different suite than the one that ships.

Run the suite with it explicitly:

```bash
.venv/bin/python manage.py test --keepdb --settings=config.settings.test
```

### Timezone

`config/settings/base.py` declares `TIME_ZONE = "Asia/Shanghai"` exactly once, and
`CELERY_TIMEZONE = "Asia/Shanghai"` next to the Celery block. Both are required and
they must stay equal: celery does not fall back to Django's `TIME_ZONE`, so beat
reads its crontab hour numbers against `CELERY_TIMEZONE` and an unpaired flip moves
the nightly pipeline eight hours. `apps/core/tests_beat_schedule.py` asserts the
pair and the hour numbers together.

The host machine's clock no longer affects any result. That was the bug the
unification closed: a bare `date.today()` read the *host* clock while
`timezone.now().date()` read UTC, so the two disagreed on any machine not set to
UTC — a Beijing-hosted box was eight hours off, and a UTC-hosted one agreed only by
accident. Every clock read now goes through `django.utils.timezone`
(`now()` / `localdate()` / `localtime()`) or `apps.core.timez.session_today()`, which
resolve against `TIME_ZONE` regardless of where Python is running. The `DTZ003` /
`DTZ005` / `DTZ011` rules in `ruff.toml` fail the three bare calls that read the host
clock (tests are exempt), and CI adds a grep for `time.strftime`, which reads the
same clock and is outside those rules.

Zone data itself comes from `tzdata`, pinned in `requirements/base.txt`. Debian and
the CI runner ship an IANA database as a system package, but a Windows-native
checkout has no source for one, and there `ZoneInfo('Asia/Shanghai')` raises.
Installing the requirements is therefore the whole setup — no system package and no
fallback to WSL is needed for the zone to resolve.

---

## 10. Start the stack

Preferred on both platforms — VS Code tasks (`Terminal → Run Task`):

| Task | Windows | Linux / WSL2 |
| --- | --- | --- |
| Run backend | `scripts/run_backend.ps1` | `scripts/run_backend.sh` |
| Run celery worker | `scripts/run_celery_worker.ps1` | `scripts/run_celery_worker.sh` |
| Run celery beat | `scripts/run_celery_beat.ps1` | `scripts/run_celery_beat.sh` |
| Run frontend | `scripts/run_frontend.ps1` | `scripts/run_frontend.sh` |
| **Run local stack** | all four in parallel | all four in parallel |

Each task carries a `linux` override in `.vscode/tasks.json`, so opening the repo
in VS Code Remote - WSL routes to the shell launchers automatically.

Or run them directly in four separate terminals:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_backend.ps1
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_celery_worker.ps1
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_celery_beat.ps1
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_frontend.ps1
```

Then:

| Surface | URL |
| --- | --- |
| Frontend (Django-served) | `http://localhost:8000/` |
| Frontend (Vite HMR) | `http://localhost:5173/` |
| API root | `http://localhost:8000/api/v1/` |
| Admin | `http://localhost:8000/admin/` |
| Swagger | `http://localhost:8000/api/v1/schema/swagger-ui/` |

Both frontend URLs work; see §12 for when to use which.

The backend binds `0.0.0.0:8000` by default; override with `DJANGO_BIND`.

---

## 11. Celery workers — one per queue

**This is the step most often missed.** Tasks are routed to four queues, and a
worker only consumes the queues it is told to. A single default worker will run
daily syncs and predictions but will **never** execute a backtest or a retrain.

| Queue | Consumes | Needed for |
| --- | --- | --- |
| `ops` (default) | syncs, indicators, sentiment, daily predictions | Normal operation |
| `backtest` | `run_backtest` | Any queued backtest |
| `train-lightgbm` | `train_lightgbm_models` | Queued LightGBM retrain |
| `train-lstm` | `train_lstm_models` | Queued LSTM retrain |

Start each in its own terminal. The launcher derives a node name from the queue
list, so several workers coexist on one host without collision:

```bash
# ops (default — CELERY_WORKER_QUEUES may be omitted)
./scripts/run_celery_worker.sh

# backtests
CELERY_WORKER_QUEUES=backtest ./scripts/run_celery_worker.sh

# retrains
CELERY_WORKER_QUEUES=train-lightgbm,train-lstm ./scripts/run_celery_worker.sh
```

```powershell
$env:CELERY_WORKER_QUEUES = 'backtest'
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_celery_worker.ps1
```

### Launcher variables

| Variable | Default | Effect |
| --- | --- | --- |
| `CELERY_WORKER_QUEUES` | `ops` | Comma-separated `-Q` list |
| `CELERY_WORKER_NODE_SUFFIX` | queue list with non-alphanumerics → `__` | Node name prefix |
| `CELERY_WORKER_HOSTNAME` | `<suffix>@%h` | Full `-n` value |
| `CELERY_WORKER_POOL` | `solo` on Windows, prefork on Linux | `--pool` |
| `CELERY_WORKER_CONCURRENCY` | `1` when pool is `solo`, else unset | `--concurrency` |
| `CELERY_LOG_LEVEL` | `info` | `-l` |
| `VENV_BIN` | `.venv/Scripts` or `.venv/bin` | Override venv location |
| `PYTHON_BIN` / `CELERY_BIN` | derived from `VENV_BIN` | Override interpreters |
| `DJANGO_BIND` | `0.0.0.0:8000` | Backend bind address |

### Windows pool caveat

Windows defaults to `--pool solo --concurrency 1`, which serialises tasks inside
a worker, because `billiard` handle inheritance is unreliable there. To get
parallelism on Windows, run **several** solo workers rather than raising
concurrency, and cap native threading in each so they do not oversubscribe the
CPU:

```powershell
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:NUMEXPR_NUM_THREADS = '1'
```

### Time limits

Global soft/hard limits are 60s / 300s. `run_backtest` overrides them to
1800s / 2100s. If a task dies with `SoftTimeLimitExceeded`, check whether it is
one of the overriding tasks before assuming a hang. The authoritative table is
generated in [`../reference/celery.md`](../reference/celery.md).

### Docker Compose workers

`compose/local/django/start-celeryworker` consumes **all four** declared queues by
default, because the Compose stack runs a single worker container. Set
`CELERY_WORKER_QUEUES` in `.env` to narrow it.

This matters because a Celery worker started without `-Q` falls back to
`CELERY_TASK_DEFAULT_QUEUE`, which is `ops`. `run_backtest` and both retrain tasks
would then be published to queues nothing reads, and would sit there silently rather
than failing — the worst outcome, since nothing surfaces the problem.

The native launcher `scripts/run_celery_worker.sh` defaults to `ops` instead, because
it is designed to be started once per queue group, each with a distinct node name
(`CELERY_WORKER_NODE_SUFFIX`). Both honour the same `CELERY_WORKER_QUEUES` variable.

`start-celerybeat` needs no `-Q`: beat publishes to queues, it does not consume them.

---

## 12. Frontend

```bash
cd frontend
npm install
npm run dev        # Vite HMR on http://localhost:5173
npm run build      # writes frontend/dist for Django to serve
```

Scripts invoke the binaries through Node directly
(`node ./node_modules/vite/bin/vite.js`) rather than through npm's shim, which
avoids a class of Windows path-resolution failures. Use `npm run <script>`, not
`npx vite`.

### Two ways to reach the dashboard

Django now ships the SPA itself (see `apps/core/views.py`,
`apps/templates/frontend/index.html`, and `DJANGO_VITE` in
`config/settings/base.py`). Both flows below stay supported:

| Flow | URL | Vite needed? | HMR? | When to use |
| --- | --- | --- | --- | --- |
| Pure Vite (unchanged) | `http://localhost:5173/` | Yes | Yes | Frontend-only work; Vite serves `frontend/index.html` and proxies `/api` and `/ws` to Django on `:8000`. Reach it with `STACK_FRONTEND=1 ./scripts/run_local_stack.sh`, or `scripts/run_frontend.sh` alone. |
| Django-served, dev mode | `http://localhost:8000/` | Yes | Yes | You want HMR *and* one origin. Set `DJANGO_VITE_DEV_MODE=True` explicitly in `.env` — `config/settings/base.py` defaults it to `False` so the day-to-day stack needs no second port. Django renders the shell and the `<script>` tags point at Vite on `:5173`. |
| Django-served, prod mode | `http://localhost:8000/` | No | No | **The default now.** `config/settings/base.py` defaults `DJANGO_VITE_DEV_MODE=False`, so every launcher — `run_local_stack.sh`, `restart_cold_stack.sh`, a bare `manage.py runserver` — serves the SPA from `:8000` with no Vite at all. Requires `npm run build`; `run_local_stack.sh` refuses to start without `frontend/dist/.vite/manifest.json`. |

The local default moved to prod mode deliberately. Under Pure Vite, the proxy answered `/api`
with 502 and an empty body while Django was still starting, and the dashboard surfaced that as
"Failed to load dashboard data" — a message about the dashboard for a problem that was a port in
front of a process that had not come up. One origin makes that state unrepresentable: if the
backend is down, the page does not load either. See
[`wsl-services.md`](wsl-services.md) for the startup and teardown behaviour that changed with it.

In production (Docker), `DJANGO_VITE_DEV_MODE` is unset and the settings default
of `False` applies, exactly as it does locally. The multi-stage Dockerfile builds
`frontend/dist` in a `node:22-alpine` stage and copies it into the runtime
image; `entrypoint.sh` runs `collectstatic` so WhiteNoise serves the hashed
assets from `STATIC_ROOT`.

See [`../../frontend/README.md`](../../frontend/README.md) for the frontend
architecture.

---

## 13. WSL2: the primary backend runtime

Backtests, training, the worker fleet, and any long-running migration runbook belong
here rather than on the Windows path. Celery can use its normal prefork pool on Linux;
the Windows launcher is pinned to `--pool solo` with concurrency 1, so a Windows worker
processes one task at a time.

### One-time setup

```bash
# from PowerShell
wsl -d Ubuntu-24.04

# inside WSL
sudo apt-get update
sudo apt-get install -y python3-venv python3-full postgresql-client
#   postgresql-client is only for pg_dump, but the CSI 500 runbook's backup step needs
#   it and step 2 is destructive -- discover the gap before that step, not during it.
# TA-Lib C library: see §4, "Linux / WSL2".

cd ~
git clone https://github.com/sean7084/Armillary.git Armillary-wsl2
cd Armillary-wsl2
# .env is not tracked; copy it from an existing clone, or seed it from the template:
cp /mnt/c/Users/<you>/Documents/FinanceAnalysis/.env .env 2>/dev/null || cp .env.example .env

python3 -m venv .venv
.venv/bin/pip install -r requirements/local.txt
bash scripts/verify_local_stack.sh           # every service must report "ready"
.venv/bin/python manage.py test --keepdb --settings=config.settings.test   # full suite, expect OK
```

Cloning from GitHub makes `origin` point at GitHub directly, so the WSL clone syncs with no
intermediate hop. Confirm with `git remote -v`. GitHub is reached through the PassWall proxy
(`git config --local http.https://github.com.proxy http://localhost:10808`); writes authenticate
via `gh auth login` + `gh auth setup-git`, and reads are anonymous (the repo is public).

### Keeping the clone in sync

```bash
cd ~/Armillary-wsl2
git fetch origin
git status -sb                                      # confirm clean, and how far behind
git merge --ff-only origin/main
.venv/bin/pip install -r requirements/local.txt      # dependencies move; see §5
bash scripts/verify_local_stack.sh
```

Two rules, both learned the hard way:

- **Commit and push real work.** `origin` is GitHub, so a pushed branch is backed up off-machine.
  The old two-hop clone pushed nowhere and could sit months behind holding changes that existed
  on no other host; that failure mode is gone, but only if you actually push.
- **Use `--ff-only`, and check before forcing anything.** If it refuses, the clone has
  local commits — branch them, don't discard them. `git reset --hard` against a clone
  with uncommitted work is unrecoverable.

Both clones point at the same PostgreSQL and Redis. A migration applied from either one
migrates the shared database; there is no separate WSL dataset. That is convenient for
setup and unforgiving for runbooks — the destructive steps are destructive for both
hosts at once.

### Working in it

**To start the services, see [`wsl-services.md`](wsl-services.md)** — the day-to-day
procedure from `cd ~/Armillary-wsl2` to a running backend, beat, worker fleet and
dashboard. The rest of this section covers the surrounding habits.

Open `~/Armillary-wsl2` in VS Code Remote - WSL. The task labels in
`.vscode/tasks.json` carry `linux` overrides, so they route to the `.sh` launchers
automatically.

Run anything long-lived inside `tmux` (present in this install; `screen` is not). The
CSI 500 runbook's onboarding step alone is hours of backfill plus a full LightGBM and
LSTM retrain, and a terminal disconnect without it loses the run.

`torch` from `requirements/base.txt` resolves from the default index with no
`--index-url`, and on Linux that wheel is the **CUDA-flavoured** build: the hashed
closure carries `cuda-toolkit[...]`, `cuda-bindings`, fifteen `nvidia-*` packages and
`triton`. `torch.cuda.is_available()` is True on this WSL2 host (Windows keeps the
NVIDIA driver). The LightGBM wheel, by contrast, has no GPU device, so LightGBM
inference falls back to CPU and the runtime metrics record `used_gpu=False`. See
`docs/reference/ml-runtime.md` and `docs/how-to/backfill.md`.

---

## 14. First-run smoke check

```bash
python manage.py check
python manage.py showmigrations | grep -c '\[ \]'   # expect 0 unapplied
curl -s http://localhost:8000/api/v1/markets/ | head -c 400
```

The last call is read-only, and needs no credential — nothing in the API does —
so it exercises routing, pagination, and the cache. It returns an empty result
set until the database is populated — see [`backfill.md`](backfill.md).

---

## After changing Python code

Restart the processes that loaded it:

```bash
./scripts/run_backend.sh
./scripts/run_celery_worker.sh
./scripts/run_celery_beat.sh
```

`runserver` autoreloads, but Celery workers do not. Frontend changes are picked
up by Vite HMR without a restart.

---

## 15. Helper scripts

The `scripts/` directory contains several helper scripts that are not part of
the core startup flow but are useful for specific tasks:

### `run_local_stack.sh`

Runs the local services (backend, one Celery worker per queue group, and celery-beat) in
parallel with prefixed output, and serves the built SPA from the backend's own port. Useful
for development when you want everything running in a single terminal. This is the day-to-day
start command in WSL2 — see [`wsl-services.md`](wsl-services.md).

> **Vite is opt-in.** The day-to-day stack needs no second port: Django serves the built bundle
> from `frontend/dist`, so the script refuses to start without `frontend/dist/.vite/manifest.json`
> (`cd frontend && npm run build`). Set `STACK_FRONTEND=1` to also start the Vite dev server for
> an HMR session; it is then treated as optional, so if npm is missing or Vite exits, the backend
> and workers keep running. An earlier version started the frontend unconditionally:
> `run_frontend.sh` exited 1 where Node.js was absent, `wait -n` returned on that first exit, and
> the `EXIT` trap killed the backend and workers with it. That teardown no longer happens.

```bash
./scripts/run_local_stack.sh                     # backend + ops/backtest/train/etf workers + beat
STACK_ALL_QUEUES=0 ./scripts/run_local_stack.sh  # lighter: only the ops worker
STACK_FRONTEND=1 ./scripts/run_local_stack.sh    # also start Vite on :5173 for HMR
./scripts/run_local_stack.sh --check             # preflight only: report what would start
```

Each service runs in its own process group, with output prefixed by its name (e.g. `[backend]`,
`[celery-worker-ops]`) and appended to `tmp/cold_stack/<service>.log`. `Ctrl+C` signals every
group, waits up to `STACK_STOP_TIMEOUT` (15s) for them to drain, then escalates to `SIGKILL` —
so no orphan is left holding a port against the next start. By default it covers the `ops`,
`backtest`, `train-lightgbm`/`train-lstm` and `etf-rotation` queues; set `STACK_ALL_QUEUES=0` to
run only `ops` (see [`wsl-services.md`](wsl-services.md)).

### `smoke_api_check.sh`

Runs a smoke test against the API endpoints. It needs **no credentials**, because
the API has none: markets, assets, OHLCV, macro contexts, the bottom-candidate
screener, predictions, sentiment, and concept heat are all fetched anonymously,
verifying that routing, the main endpoints, and pagination work. It also asserts
that the removed auth surface stays gone — `POST /auth/login/` and
`GET /developer/keys/` must both return 404.

```bash
./scripts/smoke_api_check.sh
```

Requires the backend to be running. Set `API_BASE` to override the default
`http://localhost:8000/api/v1`.

### `run_staged_news_backfill.sh`

Helper for staged news backfill. Computes the backfill window from the earliest
existing `NewsArticle` row and runs the backfill in chunks. Useful for gradually
filling in historical news data without overwhelming provider rate limits.

```bash
./scripts/run_staged_news_backfill.sh
```

Environment variables:
- `PROVIDER`: News provider (default: `tushare_major`)
- `CHUNK_DAYS`: Days per chunk (default: `31`)
- `BACKFILL_FLOOR`: Earliest date to backfill (default: `2021-04-15 00:00:00`)
- `RUN_PIPELINE`: Run sentiment pipeline after ingest (default: `1`)

Requires at least one `NewsArticle` row to exist (seed current news first).
