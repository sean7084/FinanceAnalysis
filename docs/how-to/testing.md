# How to run the tests

Two independent suites: Django's built-in runner for the backend, Vitest for the
frontend. Both are wired into CI — `.github/workflows/ci.yml` runs them in parallel
jobs, each guarded by a `MIN_TEST_COUNT` discovery floor.

---

## 1. Suite inventory

### Backend — 13 modules

Per-module counts are from Django's suite discovery; the total is whatever the
run's `Ran N tests` line says, and is deliberately not restated here.

| Module | Tests |
| --- | --- |
| `apps/backtest/tests.py` | 75 |
| `apps/analytics/tests.py` | 49 |
| `apps/markets/tests.py` | 43 |
| `apps/prediction/tests.py` | 40 |
| `apps/prediction/tests_lightgbm.py` | 27 |
| `apps/prediction/tests_artifact_store.py` | 26 |
| `apps/core/tests.py` | 23 |
| `apps/factors/tests.py` | 19 |
| `apps/macro/tests.py` | 19 |
| `apps/prediction/tests_reconciliation.py` | 19 |
| ~~`apps/sentiment/tests.py`~~ | removed with the news module (#52, 2026-11-11) |
| `apps/core/tests_frontend.py` | 6 |
| `apps/developer/tests.py` | 5 |

`apps/users/tests.py` is gone, with the app it tested.
`apps/prediction/tests_lstm.py` does not exist. LSTM coverage lives inside
`apps/prediction/tests.py` (sequence building, ensemble refresh, registry
resolution) and `apps/backtest/tests.py` (LSTM as a prediction source).

### Frontend — 45 tests across 6 files

| File | Tests |
| --- | --- |
| `src/pages/BacktestWorkbenchPage.test.tsx` | 21 |
| `src/lib/queryCache.test.ts` | 10 |
| ~~`src/hooks/useAlertsSocket.test.ts`~~ | removed with the WebSocket hook; `/alerts` is REST-only now |
| `src/pages/DashboardPage.test.tsx` | 5 |
| `src/lib/api.test.ts` | 5 |
| `src/pages/IndicatorBoardPage.test.tsx` | 1 |

Run with `npm test`, which invokes `vitest run` (single pass, no watch).
Environment is `jsdom`; the setup file is `frontend/src/test/setup.ts`,
registered by `vite.config.ts`.

---

## 2. Prerequisites

The backend suite needs:

- A reachable PostgreSQL with `CREATE` privilege for the configured role —
  Django builds and tears down `test_armillary`.
- A `.env` present, or the equivalent variables exported.
- Nothing else. `config.settings.test` puts the cache and the channel layer
  in-process, so no test can read from or write to the development Redis.

The frontend suite needs only `npm install`. It does not touch the backend.

---

## 3. Running backend tests

Always run from the activated `.venv` at the repository root. Docker is not part
of the test path.

Pass `--settings=config.settings.test` (or export `DJANGO_SETTINGS_MODULE`):

```bash
python manage.py test --settings=config.settings.test
```

CI sets the same module in its environment, and `manage.py` now enforces it: a `test` run whose
resolved default cache backend is neither `LocMemCache` nor `DummyCache` is refused with exit 2,
before `--settings` parsing, test-database creation or any Redis contact. The check is on the
*resolved backend*, not the settings module name, so `--settings=config.settings.production` is
refused too and a future settings module that forgets to isolate the cache cannot pass silently.
`ALLOW_LIVE_CACHE_TESTS=1` overrides the refusal with a loud warning, for the rare deliberate
case. The guard lives in `manage.py`, so `django-admin test` bypasses it; every documented path
here and in CI uses `manage.py`.

This is not cosmetic. Under `config.settings.local` the cache is the shared development Redis the
running dashboard serves from, so a test run can hand production a cache entry built from fixture
rows, and the `cache.clear()` calls in `apps/analytics/tests.py` and `apps/backtest/tests.py`
empty that shared cache database. A cache-dependent test can also pass or fail depending on what
the previous run left behind — see §6.

```bash
# Everything
python manage.py test --settings=config.settings.test

# One app
python manage.py test --settings=config.settings.test apps.backtest

# One module
python manage.py test --settings=config.settings.test apps.backtest.tests

# One class
python manage.py test --settings=config.settings.test apps.backtest.tests.BacktestManagementCommandTests

# One test
python manage.py test --settings=config.settings.test apps.backtest.tests.BacktestManagementCommandTests.test_run_core_backtest_matrix_inline_scheduler_round_robins_continuations

# Several specific tests in one invocation
python manage.py test --settings=config.settings.test apps.factors.tests apps.prediction.tests_lightgbm
```

### Use `--keepdb`

```bash
python manage.py test --keepdb --settings=config.settings.test apps.backtest
```

Without it, Django drops and recreates the test database on every run. Two
consequences matter here:

1. **It is slow.** This schema has many migrations across nine apps, and the
   backtest and analytics tables carry large indexes.
2. **It prompts interactively.** If a stale `test_armillary` exists —
   common after an interrupted run — Django asks
   `Type 'yes' if you would like to try deleting the test database…`. In a
   non-interactive shell that read hits EOF and the run aborts:

   ```
   django.db.backends.base.creation: confirm = input(...)
   EOFError: EOF when reading a line
   ```

   `--keepdb` reuses the existing database and runs pending migrations instead
   of prompting. This is the correct default for repeated local runs and for any
   scripted or agent-driven invocation.

If you genuinely need a clean database, drop it deliberately rather than
answering a prompt:

```bash
psql "$DATABASE_URL" -c 'DROP DATABASE IF EXISTS test_armillary;'
```

### Useful flags

| Flag | Effect |
| --- | --- |
| `--keepdb` | Reuse the test database; migrate instead of recreate |
| `-v 2` | Print each test name as it runs |
| `--failfast` | Stop on the first failure |
| `--parallel N` | Run across `N` processes (each gets its own `test_…_N` clone) |
| `--debug-sql` | Print SQL for failing tests |
| `--tag` / `--exclude-tag` | Filter by `@tag(...)` |

---

## 4. Running frontend tests

```bash
cd frontend
npm test                      # single pass
npm run lint                  # eslint
npm run build                 # tsc -b && vite build
```

To watch during development, call Vitest directly without the `run` argument:

```bash
node ./node_modules/vitest/vitest.mjs
```

The `package.json` scripts invoke binaries through Node rather than through
npm's shim. Keep that form when adding scripts; `npx vitest` reintroduces the
Windows path-resolution problems the current form avoids.

---

## 5. App-label discovery used to fail — and why it no longer does

Historically `python manage.py test apps.sentiment` failed while
`python manage.py test apps.sentiment.tests` worked, with:

```
ImportError: attempted relative import with no known parent package
```

**Root cause.** `apps/__init__.py` did not exist, so `apps` was a PEP 420
implicit namespace package. Django's app-label discovery hands unittest a module
path whose parent package is never resolved, and every `apps/*/tests.py` opens
with relative imports (`from .models import …`), which then fail.

**Fix.** `apps/__init__.py` now exists as a regular-package marker carrying a
docstring that explains why it must not be deleted. Both invocation forms now
behave identically. Do not remove that file to "clean up an empty module".

**The worse half of this bug.** Without that file, bare `python manage.py test`
— the command previously documented as the way to run the suite — discovered
**zero** tests and exited successfully:

```
Ran 0 tests in 0.000s
```

Verified against a pristine checkout of the commit before the fix: `Ran 0 tests`,
exit code 0. With the marker in place the same command discovers the whole suite —
every module in §1's table. So the suite was not merely awkward to invoke by app
label; the default invocation was a silent no-op that reported success, and every
failure documented in §6 had been invisible.

**Always read the `Ran N tests` line, never just the exit code.** A green run that
executed nothing is the most dangerous possible outcome, and this repository
produced one by default.

---

## 6. Known failures and how to read them

A full run currently ends **OK**, with no known failures. The `Ran N tests` count
is read from the run rather than quoted here — it moves as modules are added and
removed, and §1 lists what is in the suite right now.

**One failure class that is not a product bug: running without `--settings=config.settings.test`.**
`PredictionEndpointInferenceGuardTests` intermittently asserted `already_queued: False` and got
`True`. The endpoint under test takes a guard lock in the cache —
`cache.add('prediction_generation_lock:<scope>:<asset_id>:<date>', True, 120)` in
`apps/prediction/reconciliation.py` — and under `config.settings.local` that cache is the shared
development Redis. The test database is rebuilt per test, so `asset_id` is deterministic and the
target date is today: a run less than 120 seconds after a previous one finds the leftover key and
fails, while the identical command minutes later passes. The test and the endpoint are both
correct; the invocation was wrong. `manage.py` now refuses that invocation outright (§3), so the
symptom cannot reappear as a mystery. Read any intermittent cache-dependent failure the same way —
check the settings module before digging into the code under test.

That was not true until recently: the count was **109**, and before that the suite was
silently discovering *zero* tests, so it reported success while checking nothing. The
shape of the reduction is worth keeping because it is reusable.

| Stage | Failing | What changed |
| --- | --- | --- |
| As discovered | 109 | Bare `manage.py test` had been finding **0** tests, so none of this was visible |
| After the Redis credential fix | 17 | One environment value; 92 tests recovered |
| After the analytics calendar fixture fix | 10 | One test helper; 7 more recovered |
| After the RS_SCORE fixture fix | 7 | Same helper applied to a second location; 3 more |
| After the backtest artifact/backend fix | 6 | Two stacked defects in one test |
| After the remaining analytics fixes | 3 | Calendar seeding, two date-set assertions, one stale stub signature |
| After the data-quality fixes | 0 | One real validator bug plus two stale fixture expectations |

Three lessons, in the order they applied:

**Categorise by exception type before investigating any individual test.** 93 of the 109
shared one cause and most of the remainder shared another, so a handful of structural
fixes accounted for 97% of the total. Cheap structural fixes remove the noise that hides
the real defects, so they always come first.

**Expect stacked defects.** Fixing the missing LightGBM artifact fixture revealed that
the mocked function was never called at all, because the default inference backend routes
around it. A second failure behind the first is not a regression.

**A failing test may be right and the code wrong.** The last three failures were all in
the data-quality validator, and one of them — a planted `RSI` of 120 that was never
reported — was a genuine production bug: the value-range check sat behind the continuity
expectation, so it was silently skipped on every date excused for warmup, suspension or
recent listing. Static reading narrowed it to three candidate causes; instrumenting the
fixture (dump every row the validator emits, then re-run without `--only-report`)
identified the actual one in a single run. **When reading stops converging, instrument.**

Note that this fix changes what `validate_data_quality` reports: it will now surface
`value_out_of_range` findings it previously suppressed. They were always present and
invisible. The record is §B of [`BACKLOG_ARCHIVE.md`](../../BACKLOG_ARCHIVE.md).

### 6.1 Case study: the Redis failure (93 tests, resolved)

Every test that made an API request failed, because the API views go through the
default cache — `cache_page` decorators plus the dashboard's explicit cache reads —
and that cache was the Redis instance named in `.env`. At the time DRF also ran
`check_throttles` during `initial()`, and throttle counters lived in that same
cache, which is where the traceback surfaced:

```
rest_framework/views.py, in check_throttles
  -> redis/client.py, in execute_command
  -> redis.exceptions.AuthenticationError: invalid username-password pair or user is disabled.
```

Two things have changed since, and neither weakens the lesson. Throttling was
removed along with the auth module, so `check_throttles` no longer runs and the
same stale credential now surfaces on the first cache get or set inside the view
rather than in that DRF frame. And `config.settings.test` pins the cache to
`LocMemCache` and the channel layer to `InMemoryChannelLayer` (§2, §3), so a test
run cannot reach the development Redis at all — this failure is only reproducible
against `config.settings.local`.

**Diagnosis:** the password in `.env` had gone stale and the server rejected it.
Tested directly, both with and without a username in the URL:

```python
redis.Redis.from_url(REDIS_URL).ping()                 # AuthenticationError
redis.Redis(host=..., password=<same>, ...).ping()     # AuthenticationError
```

So it is **not** an ACL-username-versus-`requirepass` URL-shape problem; the
credential itself does not match the server. Confirm before changing anything:

```bash
./scripts/verify_local_stack.sh    # pings both Redis databases
```

The blast radius is far wider than the test suite. Redis still backs the default
Django cache and the Channels layer, so while the credential is wrong:

- server-side response caching does not work, and any view that reads through the
  cache fails instead of degrading;
- the WebSocket alert stream has no functioning channel layer.

Resolved by correcting the credential in `REDIS_URL`, `CELERY_BROKER_URL`, and
`CELERY_RESULT_BACKEND`; 92 tests recovered at once. Probing settled the URL shape
definitively — this server uses a real ACL user, so the empty-username form fails
here. See `local-setup.md` §3 before changing a working `REDIS_URL`.

The general point stands: tests that avoid the API client — management-command,
task-level, and model tests — keep passing while the cache is unreachable, so a
partially green suite can hide a completely broken one.

### 6.2 Non-hermetic sentiment tests — resolved by deletion

`apps/sentiment/tests.py` used to emit real provider traffic (`Total fetched: 1 items from
providers: eastmoney`) instead of mocking it, so those tests varied run to run. The app is gone —
deleted with #52, the package removed in #121 — so the section is green because the tests no longer
exist rather than because they were fixed. The lesson outlives the module: a test that makes
provider calls is not hermetic, and deleting the suite is not evidence that the pattern was solved.

### 6.3 Tests needing a gitignored local fixture — resolved

`apps/macro/tests.py` exercises `backfill_macro_snapshots`, which also loads a ChinaBond yield
CSV. It used to read `source_data/CGBYieldCurve_2010to2016.csv`, and `source_data/` is
**gitignored**, so on a fresh clone the test failed with:

```
CommandError: Historical yield CSV not found: .../source_data/CGBYieldCurve_2010to2016.csv
```

and passed only on a machine that happened to have the file. The module now builds the fixture in
a temp file and injects it through `override_settings(MACRO_CNYUSD_CSV_PATH=…, MACRO_YIELD_CSV_PATH=…)`,
the way the CNY/USD case in the same module already did.

Verified 2026-11-12 rather than inferred from the code: this host has **no `source_data/` directory
at all**, and the pre-2016 yield case still reports `csv_yield_updates=21` from the temp fixture. A
test that needed the untracked file could not have run. The earlier version of this section described
that dependency as open work tracked in `BACKLOG.md`, where no such entry existed; the issue filed
from that claim (#161) was closed once measured.

The general rule still stands: a test whose outcome depends on an untracked local file is not
reproducible, and green on one machine is not evidence.

---

## 7. Coverage

No coverage tooling is configured. There is no `coverage` dependency in
`requirements/`, no `.coveragerc`, and no `--coverage` flag anywhere. `.gitignore`
anticipates `.coverage`, `htmlcov/`, and `.pytest_cache/`, but nothing generates
them.

To measure ad hoc:

```bash
pip install coverage
coverage run --source=apps manage.py test --keepdb --settings=config.settings.test
coverage report -m
```

`coverage` is not in `requirements/local.txt`, so this is a throwaway
environment change rather than a supported workflow.

---

## 8. Conventions the suite follows

Worth matching when adding tests:

- **`TestCase`, not `pytest`.** Everything is `django.test.TestCase` with
  `unittest.mock.patch`. There is no pytest configuration and no fixtures
  framework.
- **Class names encode the delivery phase** — `Phase13SentimentTests`,
  `Phase15BacktestTests`, `BacktestManagementCommandTests`. New tests go into
  the class matching their area.
- **Settings assertions read `django.conf.settings`** rather than re-declaring
  expected values, so configuration tests track the real module. See
  `test_celery_queue_split_routes_backtest_and_training_tasks`.
- **Expensive collaborators are patched at the import site**, e.g.
  `@patch('apps.backtest.management.commands.run_core_backtest_matrix.run_backtest')`
  — not at the defining module. Patching the definition site does not affect an
  already-imported reference.
- **Rows are created through the ORM** with explicit `Decimal(...)` values for
  money and probability fields, never floats.
- **Test databases are seeded per test**, not per class, so ordering is not
  significant.
- **The suite runs under `Asia/Shanghai`.** `config/settings/test.py` inherits
  `TIME_ZONE` from `base.py` and nothing overrides it on the way, so
  `timezone.now()`, `timezone.localdate()` and `session_today()` resolve in Beijing
  time — the same frame production uses, which is the point. The consequence for
  fixtures: when the code under test opens a **day-granularity** window, seed an
  explicit midday instant rather than the live clock —
  `timezone.make_aware(datetime.combine(d, time(12)))`. A fixture built from
  `timezone.now()` lands in a different Beijing day depending on what time of day
  the suite runs, so the same test passes at 10:00 and fails at 03:00. That is not a
  theoretical window: 00:00–08:00 is exactly when `session_today()` reports the
  *previous* day, so a now()-derived fixture straddles the very boundary most of
  these tests exist to pin. Naive datetimes are fine in tests, which is why
  `ruff.toml` exempts them from the DTZ rules — the helpers localise them.

---

## 9. Quick reference

```bash
# Backend, fast iteration
python manage.py test --keepdb --settings=config.settings.test -v 2 apps.backtest

# Backend, single test
python manage.py test --keepdb --settings=config.settings.test apps.core.tests.<Class>.<test_name>

# Frontend
cd frontend && npm test

# Both, from the repo root
python manage.py test --keepdb --settings=config.settings.test; (cd frontend; npm test)
```
