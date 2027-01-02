# Changelog

### Unreleased

#### Fixed:

- **The slim fetch lockfile now pins `packaging==26.4` (kombu's redis transport imports `packaging.version` at startup).** The `requirements/fetch.txt` closure did not include it — base.txt receives it transitively via the heavy packages the fetch image drops — so the first NAS deploy crash-looped with `ModuleNotFoundError: No module named 'packaging'`. `requirements/fetch.in` pins it at the same version as base.txt and the lockfile was recompiled.

#### Added:

- **Full-market onboarding evidence: `docs/reports/stock/st-reconciliation-2027-01-02.md`.** The ST reconciliation produced by the 2027-01-02 `onboard_full_market_assets --with-namechanges` run (Asset 3,553 → 5,570 incl. 342 delisted; namechange 8,072 rows over 4,809 assets; reconcile 0 missing / 112 extra unexplained — the pre-existing B3 gate, untouched).

- **Fetch-only NAS deployment: the slim fetch image, the NAS compose stack, and local beat ownership handed to the NAS (PR4 of the full-market campaign).** New `compose/fetch/Dockerfile` builds `finance_fetch:local` from `python:3.15-slim` with only the hash-pinned `requirements/fetch.txt` (`pip install --no-cache-dir --require-hashes -i "$PIP_INDEX_URL"`, Aliyun mirror as an overridable ARG because Tsinghua returned 403 on 2027-01-01); TA-Lib installs from its manylinux wheel, which bundles the C library (the claim `.github/workflows/ci.yml` already pins the interpreter with — "no apt build step is needed"), with the comment naming the source-build stage in `compose/local/django/Dockerfile` as the fallback; there is no Node/frontend stage, no collectstatic and no migrate entrypoint. The image reuses `compose/local/django/start-celerybeat` and adds the fetch-specific `compose/fetch/start-celeryworker` (queue `sync`, concurrency `3`, both overridable via `CELERY_WORKER_QUEUES` / `CELERY_WORKER_CONCURRENCY`, and an `exec`'d celery worker as PID 1). New `deploy/fetch/docker-compose.yml` follows the minio house pattern: `finance_fetch_worker` (`mem_limit: 2g`) and `finance_beat` (`mem_limit: 512m`), both `finance_fetch:local`, `restart: always`, `env_file: .env` (0600, never committed), json-file logging capped at `50m` × 3 files, `network_mode: host` on both services after the 2027-01-01 preflight showed bridge-source packets to `192.168.31.8:5432`/`:6379` time out — host INPUT allows only `192.168.31.0/24` and `172.19.0.0/16` — while a host-network probe reaches both), and **no published ports** (outbound-only to TuShare/PostgreSQL/Redis, which stay external on the NAS host); the worker's command is `["sh","-c","exec /usr/local/bin/start-celeryworker"]` with `CELERY_WORKER_QUEUES=sync` / `CELERY_WORKER_CONCURRENCY=3` pinned in both `.env` and the compose environment. `deploy/fetch/README.md` and the new `docs/how-to/runbook-full-market-sync.md` are ≤10-line stubs listing the NAS `.env` variable names and pointing at the authoritative investment-kb `xuanji/runbooks/runbook-full-market-sync.md`; the deploy scripts live in the HomeServer repo. **WSL beat ownership handed to the NAS:** `scripts/run_local_stack.sh` and `scripts/restart_cold_stack.sh` start `celery-beat` only with `STACK_START_BEAT=1` (a rollback action), `STACK_SKIP_BEAT=1` keeps its old "explicitly no beat" meaning and wins over the opt-in, `restart_cold_stack.sh` gates `settle_beat_watermarks` with the same switch (so a restart no longer mutates the NAS beat's watermarks), and `scripts/run_celery_beat.sh` prints a loud ROLLBACK banner before its duplicate-scheduler guard; `apps/core/tests_scripts.py` gains six guards (beat off by default with the new hint printed, opt-in starts beat, SKIP still wins over START, both start paths share the gate, `restart_cold_stack.sh` gates `settle_beat_watermarks` with it, and the launcher's rollback banner run against a stub interpreter). `.dockerignore` now excludes `deploy/`, `tmp/`, `reports/`, `models/`, `*.dump`, `.env` and `.venv*/` so the NAS tarball build context stays small and cannot bake credentials; `docs/reference/env.md` regenerated for the new `CELERY_WORKER_QUEUES` consumer.

- **Full-market by-date sync: five TuShare cross-sections per session, derived capital flow, the nightly task and the history backfill command (PR3 of the full-market campaign).** New `apps/markets/full_market_sync.py` fetches `daily` / `adj_factor` / `daily_basic` / `moneyflow` / `margin_detail` by `trade_date` (paced and retried through `apps.core.tushare_client.call_with_retry` with the new `FULL_MARKET_REQUEST_SLEEP_SECONDS` / `FULL_MARKET_RETRY_SLEEP_SECONDS` / `FULL_MARKET_MAX_RETRIES` settings, a `FULL_MARKET_PAGE_CAP` = 6000 truncation guard that splits `margin_detail` by `exchange_id` and raises `FullMarketPageCapError` with a chunk-by-`ts_code` instruction for the other four, BSE `.BJ` and 900/200 B-share rows dropped), writes OHLCV through the PR1 `build_ohlcv_rows` / `latest_bars_by_asset` / `_rebase_pre_window_bars` helpers with one batched upsert per date, maps `daily_basic` onto `AssetDailyBasic`, and derives `CapitalFlowSnapshot` vectorized (`derive_capital_flow_for_date`) with the same provider-date lookback / formulas / Decimal conversion as the per-asset command path (row builders and upserts extracted to `apps/factors/capital_flow_io.py`; `backfill_capital_flow_snapshots` delegates and stays the reference oracle). New `apps.markets.tasks.sync_full_market_by_date` (900 s / 1000 s) resolves the newest open calendar session and returns family failures in the summary instead of raising; new `manage.py backfill_full_market_history` walks open calendar dates **DESCENDING** with an atomically rewritten checkpoint file (resume, `--limit-dates`, quota-free `--dry-run`), reproducing `sync_asset_history(force_floor_backfill=True)` row for row with zero rebases. Equivalence gates: `apps/markets/tests_full_market_sync.py` and `apps/factors/tests_capital_flow_by_date.py` (48 tests). **Wired into the running system:** the nightly `sync_daily_a_shares` dispatcher replaces its ~500-task per-asset chord with `sync_full_market_by_date` as the post-sync chain head (immutable so a warmup chord's header results cannot clobber `target_date`; the only remaining chord is the pre-floor warmup for new CSI 500 entrants, skipped entirely when empty), passes `derive_capital_flow=False` at the head and ends with the new provider-free `apps.factors.tasks.derive_capital_flow_step` so `calculate_factor_scores_step` keeps reading the previous session's `CapitalFlowSnapshot` exactly as before, refreshes suspensions whole-market (`ts_codes=None`) and handles both list and dict predecessors in `refresh_pit_benchmarks_step` / `_record_sync_shortfall` (family failures recorded as the `ohlcv_daily_dispatch` `CatchUpRun`, `status:'skipped'` ignored). Catch-up `ohlcv` and `capital_flow` repairs now walk `gap.missing_dates` through `backfill_dates` under the per-date budget (`CALLS_PER_DATE`=5 calls/date with `PARTIAL` on truncation; `capital_flow` 2 calls/date, its per-asset 40-call cap and cost shape switched to `per_date`; `sync_daily_a_shares` no longer invoked in-process), and a freshness regression test pins the prediction-coverage denominator to the effective CSI 500 PIT universe even when extra non-member assets have bars on the date. New Celery `sync` queue (NAS fetch worker) routes every provider-facing market/ETF sync task (`sync_daily_a_shares`, `sync_full_market_by_date`, `sync_asset_history`, `sync_monthly_index_memberships`, `sync_asset_suspensions_weekly`, `sync_official_benchmark_index_history`, `sync_etf_universe`, `refresh_etf_first_trade_dates`, `sync_etf_daily_by_date`, `sync_etf_daily_recent`, `sync_etf_fund_shares`, `sync_etf_benchmark_index`); indicators/signals/factors/predictions/catch-up/core/macro stay on `ops`, backtest on `backtest`, trainers on `train-*`, ETF compute/signal/ledger/backtest on `etf-rotation`; guards in `apps/core/tests_celery_backend.py`, `docs/reference/celery.md` regenerated.

- **Fetch-only dependency lockfile and torch-free task imports (PR2 of the full-market campaign).** LSTM modules (`apps/prediction/tasks_lstm.py`, `apps/etf_rotation/train_lstm.py`) now import torch/sklearn lazily through cached class factories, so every Celery-autodiscovered task module imports with torch/lightgbm/sklearn/mlflow blocked — pinned by a new AST + subprocess gate (`apps/core/tests_fetch_import_graph.py`, 9 tests). A new hash-pinned `requirements/fetch.txt` (59 packages vs base 167; `requirements/fetch.in` = base.in minus torch/lightgbm/scikit-learn/mlflow/akshare/boto3) is wired into `scripts/check_requirements_lockfile.py` (`PAIRS = ('base','local','fetch')`). Behaviour unchanged; `CELERY_IMPORTS` and settings untouched. Compiled via the Aliyun PyPI mirror (Tsinghua returned 403 from this host); two transitives resolve newer than base.txt (`attrs 26.2.0`, `wcwidth 0.9.7`).

- **Full-market sync primitives (PR1 of the full-market campaign): shared OHLCV adjustment helpers, the full-market onboarding command, `AssetDailyBasic`, and PIT-union scoping for derived backfills.** `build_ohlcv_rows` / `latest_bars_by_asset` lift the per-asset adjustment transform out of `sync_asset_history` (`apps/markets/tasks.py`) into pure helpers reused by the upcoming by-date path, with row-for-row equivalence tests; `manage.py onboard_full_market_assets` onboards all SSE/SZSE A-shares from `stock_basic` (explicitly excludes BSE and the 900/200 B-share prefixes, never touches `membership_tags`, idempotent); `AssetDailyBasic` (markets migration 0019) is the raw `daily_basic` cross-section store; `backfill_technical_indicators` / `backfill_signal_events` / `backfill_fundamental_snapshots` gain `--pit-union` (warn above 4000 unscoped assets) and the catch-up repairs pass it. Serving layer unchanged; migration 0019 not applied to the live DB.

#### Changed:

- **The runtime is unified on Python 3.15.3 and the dependency stack is bumped to latest.** The WSL venv, CI (`python-version: "3.15"`), the compose Dockerfile (`python:3.15-slim`), `requires-python = ">=3.15"` and `ruff.toml` (`py315`) now agree on one interpreter; both lockfiles were recompiled with `uv pip compile --generate-hashes --python-version 3.15` (base 175 → 167 packages, local 190 → 184). Key pins: torch 2.12.0 → 2.16.0 (CUDA 13.2, RTX 5070 sm_120 still available), numpy 2.4.6 → 2.5.5, pandas 2.3.3 → 3.1.2, TA-Lib 0.6.8 → 0.8.4, lightgbm 4.6.0 → 4.7.0, scikit-learn 1.8.0 → 1.10.0, mlflow 3.12.0 → 3.19.0, akshare 1.18.63 → 1.20.95, celery/kombu/redis → 5.7.0 / 5.7.0 / 8.2.1. Django is the one direct pin that could not take the latest: django-celery-beat 2.9.0 (latest) constrains `django<6.1`, so Django holds at 6.0.11 (noted in `requirements/base.in`). **pandas 3.x compatibility**: `pd.to_datetime` now infers the datetime64 unit from the input (date objects → `s`, format-parsed strings and datetime values → `us`) and `merge_asof` refuses mismatched units; every as-of merge key in `_create_feature_matrix` (tasks_lightgbm.py) and `fundamental_materialization.py` is pinned to `datetime64[ns]` via `MERGE_DATE_DTYPE`. `docs/reference/celery.md` regenerated (celery 5.7 exposes the global 60/300 s limits on task attributes, so default rows render the numbers instead of `global`). New `verify_stack_equivalence` management command (`--compare`, `--self-test`, unit suite) pins pre-declared tolerances for artifact loading, deterministic numerics, TA-Lib indicators, serving-path outputs and CUDA so the next runtime bump can be checked the same way.
- **The ledger gets its own 模拟持仓 page on both sides (`/etf/ledger`, `/stock/ledger`): a multi-year replay book beside the live forward book, YoY table included.** Each page shows, strictly separated and labelled: a **replay** panel — one backtest run rendered as the simulated book (`replay_config/` serves the preset cloned from the live production parameters, first-round defaults capital 400 000 and window 2026-01-01→2026-10-23; the form's capital/window stay editable and 「重算」 creates a new run through the existing create guards and polls it) with the comparison chart, a new `yearly_returns` action (calendar-year book vs benchmark vs excess, partial years flagged YTD against the benchmark's own calendar) and a trades table — and the **live forward** panel, reconstructed read-only (`positions/equity_curve/`): fixed capital, cash + holdings marked at the as-of close (never a future bar), SHADOW legs excluded, cash conservation pinned by tests; the empty stock book is an honest empty state. New pure helpers in `apps/core/finance_metrics.py` (`calendar_year_returns`, `yearly_comparison_rows`, `forward_fill_to_sessions`, `calendar_year_bounds`); new `replay_config` / `yearly_returns` / `equity_curve` read actions and a `seed_sim_replay_runs` management command (existing serializer/dedupe/concurrency guards, prints the env lines, dry-run). The ledger config card moved from `/stock/models` to the stock ledger page; the ETF dashboard's ledger/curve cards and the stock dashboard's positions table moved to the ledger pages (links left behind); the page-count gate, latency/browser harnesses and i18n updated (25 pages).
- **The stock side now has a simulated position ledger, and the two section dashboards plus an ETF fund-detail page round out the symmetric navigation.** New `apps.stock_ledger` (`StockSelectionSignal`, `StockPosition`, a singleton `StockLedgerConfig` with revision-guarded writes) drives a daily LightGBM top-N selection (carry-forward so a re-run cannot duplicate a leg, no leg booked without a price) and a daily mark-to-market with stock-side fees (commission both sides, stamp duty and transfer fee on sells). Two beat entries: 03:00 selection, 04:30 marking. The config is writable on `/stock/models` (409 on a stale revision). `EtfModelsPage` splits into `/etf/dashboard` (signal, selection, ledger, curve) and `/etf/models` (rankers + parameters); `/etf/detail/:code` shows a fund's bars, features, ledger legs and recent rankings; the ETF positions endpoint gained a `ts_code` filter. `/dashboard` and `/stock/dashboard` now show the ledger's open legs instead of the interim notice.
- **`/processes` can now remove stuck backtest rows, and a daily sweep deletes the ones that are provably dead.** The page gains a per-row action column (remove button gated exactly like the workbench's: `pendingAction !== 'DELETE' || hasStaleTaskOwner`), row checkboxes, a select-all and a bulk bar that dispatches sequentially and reports 202 "requested" and 204 "deleted" separately. Both list endpoints accept a comma-separated `status` (`?status=RUNNING,FAILED,PAUSED,PENDING`) so FAILED/PAUSED orphans are visible without adding mounts. `sweep_stale_backtest_runs --delete` deletes an orphaned RUNNING row only when its progress is also cold (`task_health` now exposes `progress_is_fresh`), re-checks under `select_for_update`, and clears the owner before deleting; `apps/core/tasks.py` runs it daily at 05:30 CST (`sweep-stale-backtest-runs-daily`), **reversing the 0.1.47 decision** that added no beat schedule. Production activation stays owner-gated. `BACKTEST_STALE_PROGRESS_MAX_AGE_SECONDS` is finally declared in settings and `.env.example`. `_persist_progress` now writes with a guarded `update()` so a deleted row cannot be resurrected by INSERT.

- **The SPA navigation now has one shape: a global `/dashboard`, symmetric stock and ETF sections, and the date contract on `/data-limits`.** The home page moved from `/` (now a `<Navigate replace>` redirect) to `/dashboard` and was slimmed to three blocks — data freshness, the ETF model summary, and a new stock model summary (model KPIs, today's `SignalEvent` rows, and an explicit "ledger not enabled yet" notice instead of invented position numbers). Candidate screening (filter form, carried-over backtest reminder fields, filtered candidate table) moved to a new `/stock/screener`; the backtest workbench's "send current config" handoff now points there. Stock routes became a namespace (`/stock/screener`, `/stock/indicator-board`, `/stock/models`, `/stock/backtest`, `/stock/detail/:symbol`) with redirects from every legacy path; the ETF ranker card moved from the stock model page to `/etf/models`. `SettingsPage` keeps only the display language, and the date contract renders on `DataLimitsPage` from the `/system/data-limits/` payload that already embeds it (no extra request; the redundant `date-contract` harness rows are gone). Redirects live in `src/routes/redirects.tsx` because a literal legacy `path:` in `App.tsx` derives a measured-route prefix (e.g. `/models`) that no renamed ROUTES entry can start with — two new gate tests (`test_redirect_module_declares_no_pages`, `test_every_redirect_target_is_a_routed_page`) close that escape hatch and pin the legacy path set. Two stale instruments fixed: the latency harness timed a decommissioned `/sentiment/` URL, and the browser harness's `/settings` zero-stamp special case is now actually true.

#### Added:

- **A research-only named feature-set switch makes the v4-vs-legacy A/B possible on one day's data (#144 follow-up).** `train_lightgbm_models(..., feature_set='v4')` now resolves `STOCK_FEATURE_SETS`: `v4` is the serving schema (31 base + 3 interactions = 34 columns) and `legacy-2026-11` is the pre-A5 **36-column** list the live fleet declares — v4 plus the constant `northbound_flow` and the redundant `0.5 × mom_5d` interaction, both of which the matrix builder still produces, so the comparison needs no code revert. The named set threads through `_create_feature_matrix` at **two** injection points — the base-list projection and the interaction specs; injecting only the base list would silently train **35** columns, so a missing-column guard raises **by name**, both call sites are pinned by a source-wiring test (dropping either wire turns it red while every helper test stays green — the exact blind spot that made an earlier fix look proven when it was not), `--feature-set legacy-2026-11` is refused without `--no-activate`, and the artifact metadata records the set name. Tests: default stays 34 columns, legacy builds 36 including `northbound_flow_x_mom_5d`, unknown names and missing columns refused by name, CLI guard; two mutations (each wire removed) confirmed red and restored byte-identically.
- **`markets_ohlcv` gains the measured date-leading index, applied non-atomically (#293).** The two consumers that constrain `date` alone — the catch-up detector's 60-session cross-section and the freshness probe's newest-date read — fell back to parallel sequential scans (382.9 / 500.7 ms in production). Measured before adding (PR #307): on a full-table replica the `(date)` index builds in 4.66 s, weighs 75 MB, and changes the plans to 105.7 ms (bitmap index scan) and 0.032 ms (index-only backward), at +19.7% on a 200k-row insert (~+7 ms/day). Migration `markets.0018` is hand-written with `atomic = False` + `SeparateDatabaseAndState` + `AddIndexConcurrently`, so the nightly write path is never blocked; rehearsed end-to-end on an empty scratch database (index created valid, scratch dropped before the production apply).
- **The full stock candidate cross-section is persisted before the top-n truncation (#147).** Every candidate builder sorted its list and then sliced `[:top_n]` (heuristic, LightGBM, trade_score and top-n-trade_score paths), so a rejected candidate left no record — "why was X not picked" had no data to answer it, and the losers of every backtest were unrecoverable. New `StockCandidateCrossSection` (one row per run and signal date, following `ETFRotationSignal.rankings`' one-row-per-day JSON shape) stores the ranked list with the metric values and a `candidate_selected` flag for the prefix the engine actually consumed; the trade logic still receives the identical truncated list. `_record_candidate_cross_section` writes at the four truncation points and is skipped when no run is bound (prediction previews). Unit tests: full list stored with ranks and flags, same-day rewrite updates instead of duplicating, no run ⇒ no row; the end-to-end LightGBM run test asserts its day's cross-section exists and the selected prefix never exceeds `top_n`. Observation only — execution behaviour is unchanged.
- **Training artifacts, ModelVersions and completed backtest runs now carry data provenance (#145).** `_reference_metadata_subset` (`apps/backtest/tasks.py`) had always *read* `schema_version`, `label_definition`, `data_snapshot_version` and `code_version`/`git_commit` — and nothing ever wrote them, so `report.model_references` silently omitted the missing four of its ten keys. Training now computes one provenance block and writes it onto the `LightGBMModelArtifact` metadata, the on-disk `metadata.json` and (through the shared dict) the `ModelVersion` row: `label_definition = 'stock-direction-up2-down2-v1'`, named beside the UP ≥ +2% / DOWN ≤ −2% rule in `_label_records_for_training`; `data_snapshot_version = '<training_start>..<training_end>'`; `schema_version` = sha1 over the exact ordered feature list, so two artifacts trained on different windows **or** feature sets are distinguishable from their rows alone; and `code_version`/`git_commit` from `git rev-parse HEAD` at `BASE_DIR` — **null when git cannot be read**, never a fabricated hash. A completed backtest run snapshots the same reference rows into `parameters.model_provenance` (the run row itself now carries the five fields), and `model_references.csv` gains the ten reader columns so the reference sheets display them. Tests: the block's exact key set, window and schema distinguishability, ordered-column sensitivity, and null commit fields on `OSError` and on a non-zero git exit. Historical rows are declared unattributable rather than backfilled (their metadata was never recorded).
- **A prediction audit that scores stored predictions against the trainer's own labels (#148).** `manage.py audit_prediction_outcomes` (horizons 3/7/30, an optional window, a markdown report) joins each stored `LightGBMPrediction` to the label `_label_records_for_training` computed for the **same** `(date, asset_id)` — the same builder training optimises, so the audit cannot drift from it and no second label definition (a look-ahead risk) exists. It reports directional hit rate (FLAT calls are counted but not scored), realised-return deciles of `up_probability`, and a calibration table (mean predicted P(up) vs realised up frequency), keyed to the model versions present in the window. Stored predictions only; no retraining. Tests pin the join — a label under another date or another asset never matches — the directional-only denominator, and decile ordering; **looking the label up one day forward fails three tests**. Registry and command sheet regenerated.

#### Added:

- **Catch-up now sees the non-RS signal events (#257).** `SignalEvent` had no series: `backfill_model_data` writes `HIGH_RS_SCORE` as a side effect, so `stock_signal_events`' freshness card looked healthy while every other signal type (GOLDEN_CROSS, BB_*, VOLUME_SPIKE, MOMENTUM_*, …) could freeze unobserved. A `signal_events` series at **priority 82** — between `technical_indicators` (80) and `model_data_rs_score` (85) — detects class A against the official calendar over `SignalEvent.objects.exclude(signal_type='HIGH_RS_SCORE')`, and its repair delegates to `backfill_signal_events`. The exclusion is the same design as `technical_indicators`' `RS_SCORE` exclusion: RS rows belong to `model_data_rs_score`, and a fresh RS row on a stale non-RS set is exactly the blind spot. Tests: watermark-level empty; a stale set reports exactly the missing sessions; an empty table is an empty gap; and a fresh `HIGH_RS_SCORE` row does **not** mask a stale non-RS set — removing the exclusion makes the class fail. The registry constraints (`tests_replay`: unique ordered priorities, resolvable `depends_on`, scheduled beat name), the series endpoint (`tests_views` follows `registry.ordered()`), and the derived-gap suite all pass (95 tests together).

#### Fixed:

- **Queued ETF backtests no longer die at the first chunk boundary on a missing `timezone` import.** `_persist_progress` (the guarded UPDATE that stages a chunk's output so a worker restart resumes) called `timezone.now()` while the module only imports `timezone` inside `_now()`; commit 839e5cf moved the UPDATE into that function, so every `persist_to` run raised `NameError` there — found when the first 模拟持仓 replay run #365 failed. Fixed by using `_now()`, with a regression test that raises without the fix.
- **The candidate cross-section now covers the last two paths, and the registry sheet tracks this round's artifacts (#147 follow-up / hygiene).** The BOTTOM_CANDIDATE path returned `qs[:top_n]` straight from `FactorScore`, and the inline-LSTM path sliced `rows[:top_n]` inside `_pick_candidates`; both now record the full ranked list through the existing `_record_candidate_cross_section` before the slice, so rejected candidates on those paths are traceable too (the helper gained a `bottom_probability_score` field for the factor-score rows). Tests drive each path through `_pick_candidates` and assert the stored list keeps the losers with `candidate_selected=false`; removing either record call turns its test red (both mutations confirmed, restored byte-identically). Also in this hygiene PR: `docs/reference/models.md` regenerated against the live registry (254 → **263** artifact rows, the six `ab-*` artifacts now listed, `FeatureImportanceSnapshot` 1,530 → 1,842), and the applied-index report gains a dated addendum on the write side — the dispatcher moved 11.096 → 11.236 s (noise), per-asset sub-task timings cannot resolve a ~4–7 ms/day marginal cost, and the report says so instead of reading a conclusion out of production logs. The netdata rollback-ratio check could not be executed from inside the repo (external monitoring) and is recorded as unverified.
- **A capture-mode LSTM run no longer reports `ok` while a fold has no predictor (#189 follow-up).** `train_walk_forward(capture_fold_predictors=True)` returned `status='ok'` unconditionally, so when `_train_fold` skipped a fold (`empty fold date range after purge`, `too few sequences in fold`, `non-finite validation loss`) the engine's error reduced to `fold 0: could not train a LSTM model on its training dates (ok).` — which is how the rev2 grid's LSTM cells died without saying why. The capture branch now delegates to `_capture_fold_result`: any fold missing from `fold_predictors` yields `status='incomplete_folds'` with a reason naming each fold, its skip reason, and — for empty ranges — the `ETF_TRAINING_START` floor that cut it off; `_fold_predictor` prefers the per-fold report's reason over the bare status. Tests: helper behaviour (a missing fold names its reason and the floor; all-present stays `ok`; a non-floor reason does not claim the floor), the consumer message (reason present, never a bare `(ok)`), and a source-wiring pin — reverting the capture branch turns the wiring test red while the behavioural tests stay green, which is exactly the blind spot the pin exists for.
- **Walk-forward ledger rows now carry their pre-registered verdict instead of an empty string (#283).** `run_cell` wrote `verdict=''` for every measurement, so the 60 rows of the CSI500-vs-CSI1000 campaign recorded metrics without ever stating whether a cell met its own pre-registered acceptance. `_verdict(results)` now returns PASS/FAIL over the four criteria the ledger actually records — executable alpha > 5%, OOS **and** IS mean Sharpe each > 0.5, at least 5 of 7 folds beating the executable benchmark, and rank-IC mean > 0.03 with ICIR > 0.3 — and `''` for any cell below the 7-fold plan (an unfinished cell must not receive a verdict). The prereg's fifth condition (no catastrophic fold per regime) has no recorded field; the comparison report carries that statement. Because the ledger is append-only, the backfill appended **60 new rows** with `supersedes: <original id>` (`record_stock_measurement` gained the parameter) rather than editing the originals; every one is **FAIL** (e.g. the `board_only` cell `ce811a89c9e7`: 1/7 folds beating, executable alpha −0.230, rank IC 0.0176, ICIR 0.125), consistent with the archived comparison's 0/5 starts clearing acceptance. Ledger 87 → 147 rows. Tests: PASS case; incomplete cell → `''`; each criterion failing alone → FAIL; 6/7 folds still PASS.
- **Six engineered features were silently blanked for every asset except the first (#144).** `_merge_same_day_indicator_frame` built `pd.Series(valid_mask, index=asset_df.index)` from a mask computed **before** `merge_asof` reset the frame index; the reindex-by-label turned every non-first asset's mask into NaN without an exception. Only assets whose groupby labels already started at 0 survived — 99.91% ≈ 1/1034, which is exactly what the v3 panel scan and the serving fleet's zero gain on those six columns were showing. The masks now ride through the merges as **columns** (the pattern `rsi`/`mom_5d` already used) and the helper takes the column name; the six helper columns are dropped with the existing `_rsi_window_valid` / `_mom_5d_window_valid`. Serving was never affected (its extractor is scalar-based), so training had been feeding NaN where live predictions see real values. Mutation restoring the old shape reproduces the bug exactly (asset A: 11 non-null per column, asset B: 0). An end-to-end rescan of the same panel shows the six columns at **1.07%–2.55%** missing, in the same band as their neighbours (rsi 2.14%, mom_5d 1.39%, rs_score 2.53%), with the reference columns unchanged. Whether the models exploit the recovered features is a retrain question; none was trained. Report: `docs/reports/stock/dead-columns-diagnosis-2026-12-07.md`.
- **The ST layer fails closed on an empty interval table, `--explain` makes the reconciliation re-runnable, and a named test pins ST out of the feature schema (#198).** Three gaps in the as-of ST layer's acceptance. (1) `apply_universe_policy` silently passed every asset through when `ST_LAYER_ENABLED` was on but the `AssetSTInterval` table held no rows at all — including the cached batch path, which pre-seeds `{date: set()}` for an empty table. It now raises `UniversePolicyError` on **global** emptiness only; a per-date empty set stays legitimate (early history, months with no ST names), so batch benchmarks and walk-forward keep working. (2) `reconcile_st_history` raised on any diff, so the archived report's 113 explained rows could not be re-run over. `--explain FILE` records investigated diffs (`<ts_code> <reason>` lines) under an `Explained` section and fails only on the unexplained remainder, naming unused codes. (3) A named test asserts that **ST source fields** (`AssetSTInterval` fields plus `is_st`/`st_flag`/`st_layer`) never enter the training schema or its interactions — the audit's flag that ST is a gate, not a ranking feature. Three mutations (guard off, a leaked `is_st` column, an ignored `--explain`) each turn the corresponding test red. With the guard in place and ST on by default, every legacy fixture with an empty interval table would now raise; `SentinelDiscoverRunner` (test settings only) seeds one closed out-of-window interval — a `SENTINEL` asset in no index, 1970-01-01..02 — once per test database, and the four suites that enumerate every asset (the list-date backfill, the data-quality report, the indicator/signal fan-outs and the fundamental-snapshot backfill) delete it inside their own transaction, rehoming the interval where the universe policy is consulted.

- **The lag-0 rollout is completed: the gate is scoped, the normaliser stamps provenance, and the release lags are counted from the data month (#281).** Three defects surfaced by the first production normalisation. (1) `macro_month_alignment` judged **every** row back to 2010, so the live DQ run reported hundreds of historical rows written under the old convention; it now takes a `start` and the command passes `MACRO_ALIGNMENT_START` (default 2026-04-01, the first normalised row). (2) The normaliser stamped `metadata['month']` but not `metadata['field_months']`, so every normalised row failed the very gate it was meant to satisfy; the write path now records the source month for each whitelisted non-yield column and drops the entry for a column it cannot prove. (3) `MACRO_RELEASE_LAG_DAYS` still counted from the publication month's start; under lag-0 the defaults become CPI/PPI 39 and PMI 31 days from the data month's start, bounded by observation (on 2026-12-06 the 202610 CPI was published while 202611 was not, and the 202611 PMI was published while 202612 was not) because `cn_pmi` no longer returns `CREATE_TIME`. Tests pin the scope (with a positive control proving the row is genuinely misaligned), the provenance stamping (including the drop case), and the calibrated lag defaults.

- **PMI stopped being written because the vendor re-cased the columns, and the mismatch was silent (#281).** `pro.cn_pmi` now answers with `pmi010000` / `pmi020100`; both macro write paths looked up `PMI010000` / `PMI020100`, and an exact-match lookup returns None rather than raising — so the row would be created, the month would be right, and the PMI columns would be NULL. The rehearsal dry-run for the 2026 normalisation would have blanked five months of PMI (2026-05/06/08/09/11) while the values existed. `_pick_value` gains a case-insensitive second pass, the backfill's PMI mapping goes through it instead of `row.get('PMI010000')`, and two tests seed lowercase frames (one live-sync, one command-level); removing the second pass fails both.

- **The macro backfill can no longer write another month's values into a row (#276).** On 2026-12-05 a stale-tree run rewrote six non-yield columns of the 2026-05 row, then failed at the yield step and left them behind: no transaction, no column whitelist, and `pro.cn_cpi/cn_ppi/cn_pmi(limit=5000)` fetched without a window. The command now: requests each series with `start_m/end_m` and fails closed when a returned row's own month falls outside the window; refuses any value whose provenance month is not the destination row's month (naming column, expected and fetched month); rejects the AkShare fallback's answers unless the payload proves the month (the fallback reads `iloc[-1]` and cannot be addressed to a month); wraps **each month** in its own `transaction.atomic()` so a failure rolls that month back whole and exits non-zero without attempting later months; writes with `save(update_fields=[changed columns, 'metadata', 'updated_at'])`; adds `--dry-run` (prints the per-row, per-column before → after and creates nothing, not even the row) and `--only-fields` (columns outside the whitelist are neither fetched, computed, nor written); and prints a per-column diff summary for real runs. `repair_macro_yields` passes `--disable-fallback` on the normalisation path. Ten tests cover the window, the neighbouring-month refusal, the rollback, the fallback rejection, dry-run's zero writes (with a positive control), and the whitelist's byte-identical treatment of other columns; ten mutations were each confirmed to turn a test red. `commands.md` regenerated.

- **The regime label no longer blanks a whole month when the newest snapshot's macro columns are unpublished (#281).** Once rows are keyed to their data month, the current month's CPI/PPI/PMI are legitimately NULL until their release dates. `regime._published` returned that row anyway, so `pmi_level` was None and `regime_label` answered `unknown` for every session in the month — the regime attribution would silently lose that month, and with it the `pmi_delta_3m` that separates `risk_on` from `risk_off`. It now steps over NULL rows exactly like `_recent` already did, so the release lag is a floor on where the search starts, not a precise row selector. Two tests use the 2026-12 production shape (November holds PMI but not CPI/PPI, December holds neither); removing the walk makes one fail and one error.

- **The wedge watchdog has a controlled true-positive end to end, not just rules and an action each tested in isolation (#142).** The pure classifier was pinned and `terminate()` was exercised against a real backend, but nothing drove `run_pass` over a backend the *server* reports as blocked writing to a client that is not reading — the path where the first live run failed (the classifier was right, the action threw). The new `WedgeEndToEndTests` makes `psql` the unreading client (a `COPY ... TO STDOUT` stream into an unread pipe parks the backend in `Client/ClientWrite` with a stable `query_start`), takes two real samples, and lets the real `pg_terminate_backend` run; a concurrent `pg_sleep` shares the same `application_name` and must survive — that is the false-positive control at the scale that matters. The DSN is built from Django's test-database settings, never `_database_url()`, so no `DATABASE_URL` or `.env` can point this test at production. The age floor is passed as 0 because a real client cannot be made 300 s old without sleeping the suite; the floor itself stays pinned by the existing classifier test. Fails if the terminate is skipped (no finding, process survives) or if the control query is condemned.

- **The stock engine judges limit-up/limit-down against the as-of ST band (#193).** `_session_fill_lock` hard-coded `is_st=False`, so a main-board ST name was tested against the **10%** board limit instead of **5%**: an open sitting exactly at the 5% limit looked tradable and the backtest filled on a day it could not have. The as-of ST intervals that card B2 built (`apps/markets/st_history.py`) are now resolved once per run with `st_asset_ids_by_dates(trading_dates)` and threaded into the lock, so the **date-scoped** state applies rather than today's name. The second implementation in `apps/prediction/simulator.py:is_limit_locked` already took `is_st`; it is unchanged. Four new tests pin the discriminating cases: an ST name exactly at the 5% limit is locked, the same open is **not** locked for a non-ST name (10% limit is 11.00), ST state on another date does not leak, and the 5% down-limit blocks a sell. Reverting `is_st` to `False` makes the first of those fail.
- **The data-quality gate's indicator replay joins on the canonical key instead of the raw payload.** `_technical_indicator_parameters_key` compared a `json.dumps` of the stored payload with a `json.dumps` of the inputs-only replay, so every row written by a payload-keyed writer (BBANDS and FIB_RET keep their computed outputs; the pre-fix STOCH/ADX rows did too) could never join and was reported `recompute_missing`. It now routes through `canonical_param_key(indicator_type, parameters)`, which strips the same outputs on both sides — this also fixes FIB_RET, whose replay side (`backfill_technical_indicators.py:587-598`) writes `{'lookback_days': 60}` while the celery writer stores `high/low/range/levels/close`. The join key is internal (the report's `field` column comes from `_technical_indicator_variant_name`, unchanged), so no output shape moves. The path is off by default (`--technical-indicator-reconciliation-sample-size` defaults to 0). New test stores a payload-keyed FIB_RET row and requires `audit_status=matched`; it fails on the previous code with `recompute_missing`. Refs #265.

- **The STOCH/ADX rows written between 2026-12-01 and 12-03 can now be repaired in place.** `repair_technical_indicator_param_keys` finds rows whose stored `param_key` no longer equals what `KEY_SQL` derives from their own payload — a predicate `backfill_indicator_param_key` cannot express, because its resume key is `param_key IS NULL` and these rows have keys. It rewrites both `param_key` and `parameters` so the row matches what the fixed writer produces, bounded per day with a per-statement timeout and no transaction spanning a chunk. A collision pre-check on `ti_session_variant_uniq` reports and writes nothing rather than ever merging two rows, `--verify-sample` cross-checks SQL against Python before any write, and dry-run is the default with `--execute` the owner-gated write. Measured scope: **2,994 rows** (STOCH 1,497 + ADX 1,497), confined to `timestamp` 2026-12-01..12-03, with **0 duplicate (asset, type, timestamp) groups** and **0 post-rewrite collisions**; the scan is a BitmapAnd of the `timestamp` and `indicator_type` indexes, not a table scan. The shared canonicalisation was extracted from `backfill_indicator_param_key` (`sql_param_keys` / `compare_sql_and_python`) so a fourth copy of the strip list cannot appear. Refs #265.

- **STOCH and ADX stopped embedding their own outputs in the uniqueness key, which aborted ~1,000 transactions per burst.** `TechnicalIndicator.param_key` is derived in `save()` from the full `parameters` payload and enforces `ti_session_variant_uniq (asset, indicator_type, timestamp, param_key)`. `COMPUTED_OUTPUT_KEYS` listed only BBANDS and FIB_RET, but `calculate_stochastic_for_asset` stored `slowk`/`slowd` and `calculate_adx_for_asset` stored `adx`/`plus_di`/`minus_di` alongside their inputs, so a row's key embedded its own computed values and was unique per row. The `get_or_create` lookup used `parameters={inputs only}`, which can never match a payload row, so every re-run over an already-written session inserted, produced the same key, and raised a duplicate-key `IntegrityError` in a transaction that aborted. Measured in the ops worker log on 2026-12-04: **1,996 IntegrityErrors, 998 STOCH + 998 ADX**, in two bursts of 499 assets x 2 tasks; netdata's rollback ratio spiked to 0.344/s and 0.306/s on the same buckets. Live rows mark the boundary cleanly: every sampled STOCH/ADX row dated <= 2026-11-30 carries an inputs-only key (`timeperiod=14`), every row >= 2026-12-01 carries output-laden values. Both writers now look up by `param_key=canonical_param_key(<type>, <inputs>)` (the BBANDS/FIB_RET pattern from `b16a1ed`) and store inputs only; `slowd`/`plus_di`/`minus_di` were never persisted by the bulk backfill (`backfill_technical_indicators.py:545` discards `_slowd`; `:567` never computes the DI pair) and have no reader, and dropping them also removes an unguarded NaN-into-jsonb path. STOCH/ADX were added to `COMPUTED_OUTPUT_KEYS` **and** to the SQL copy in `backfill_indicator_param_key.KEY_SQL` in the same change, because `_verify_sql_matches_python` raises on divergence; the 2,994 rows written between 12-01 and 12-03 are repaired by a separate bounded command. `models.py`'s help_text and migration 0020 record the wider strip list. Tests: stored-payload strip tests in `tests_indicator_params.py`, run-twice idempotency tests in `Phase8IndicatorTests`, and output-laden STOCH/ADX payloads in `tests_backfill_param_key.py` so the SQL/Python agreement check covers both types.

- **The wedge watchdog no longer books an aborted transaction every 15 seconds.** `_connect()` left psycopg2 in its default `autocommit=False`, so each `sample()` pass ran its `pg_stat_activity` SELECT inside an implicit transaction and `close()` dropped the connection without committing. PostgreSQL counts that as an aborted transaction: **4/minute, ~5,800/day**, independent of workload — measured as a 60 s window whose `xact_rollback` delta was exactly 4 while the only application backend sat `idle` in all 120 samples, and reproduced on the maintenance database (10 watcher-shaped passes: **+10 rollbacks** with autocommit off, **+0** with it on). That floor is what held netdata's `postgres_db_transactions_rollback_ratio` alarm (`$this > 2` over 5 minutes) in WARNING on an idle database. `_connect()` now sets `connection.autocommit = True`; `sample()` and `terminate()` share the factory, so the `pg_terminate_backend()` path stops leaving a transaction behind too. `apps/core/tests_db_wedge_watch.py` asserts the connection comes back in autocommit against the live server, in the same not-mocked class that caught the `RealDictCursor` action bug. Refs #142.

- **A nightly OHLCV sync that times out is no longer reported as a success (#258).** `sync_asset_history` ended with `except Exception` returning a string, so `SoftTimeLimitExceeded` — which subclasses `Exception` — became `"Error for 600001: ..."`, and the only consumer read `len(previous)`: a count of results, not of successes. Measured on the ops worker log over 2026-11-06..12-04: **302 swallowed failures, all 302 `SoftTimeLimitExceeded`, zero of any other kind**. The arithmetic closes exactly — 37,321 log lines = 2 x 18,498 succeeded + **325** tasks that logged `received` and never logged `succeeded`; 302 of those printed the error line and **23 printed nothing at all**, which is what a 300 s hard-limit kill looks like. So there were two silent channels, not one. The task now declares its own 120 s/150 s limits (it inherited the global 60 s/300 s while every sibling chain link declares its own) and `ignore_result=False`; returns a structured `{'ts_code','status',...}` result with `status` in ok/empty/skipped/failed/timeout; and `refresh_pit_benchmarks_step` — which already receives the header's list as `previous` — counts non-ok results and writes a `CatchUpRun` (`outcome=PARTIAL`, `cause=task_failure`, `units_done/units_remaining`), making the long-declared `TASK_FAILURE` cause reachable for the first time. The dispatch's own premise was also corrected: the nightly beat (exactly 500 tasks) showed 0/8/0/0 timeouts across the four nights it ran, and **263 of the 302 (87%) came from one backfill** on 2026-11-29/30, so this is a visibility fix, not evidence of a collapsing feed — per-date OHLCV coverage is exactly 500/500 after the 2026-11-30 narrowing to the configured CSI500 contract.
- **The docs stopped describing the deleted news pipeline, and `env.md` stopped calling live settings inert (#184, #187).** Two different ways for documentation to lie, fixed together. (1) `export_documentation_facts`' script scanner only read `.sh`/`.ps1` under `scripts/`, so the `.py` launchers that really consume `DB_WEDGE_CLIENT_WRITE_MAX_AGE_SECONDS`, `DB_WEDGE_IDLE_IN_TXN_MAX_AGE_SECONDS` and `DB_WEDGE_WATCH_INTERVAL_SECONDS` (`db_wedge_watch.py`, `_stack_probe.py`) were never scanned and `env.md` reported all three as **inert** — an operator reading that would delete a key a running watchdog needs. `.py` is now scanned; the docstring records that a hit is any occurrence **including comments**, which is why `DB_WEDGE_TERMINATE` had escaped via a shell comment, and that the loose side is deliberate. (2) `scripts/run_staged_news_backfill.sh` still imported `apps.sentiment.models.NewsArticle` and called `manage.py backfill_news`, both deleted with the module (#121) — it would `ImportError` on first run — and `local-setup.md`, `backfill.md` and `.env.example` still documented the pipeline. Deleted rather than frozen, per the existing decommission policy: the launcher, `docs/reference/sentiment-data-corrections.md`, the five `NEWS_BACKFILL_*` keys, and the prose that explained how to run them. `env.md`'s inert list went from eight entries to **zero**. Also fixed three PowerShell setup scripts that still posted to `sean7084/Armillary` (the repo was renamed) and live clone paths that said `~/Armillary-wsl2`; dated history that explains the rename is left intact. The generated-sheet gate caught neither of these classes — that is the point: it compares the sheets it generates, and nothing generated covers hand-written prose or a comment-only reference.
- **ETF nightly chain no longer races itself after a cold start.** `generate_etf_rotation_signal` now guards the date it resolves from the feature table: when the resolved cross-section trails the newest `ETFDaily` bar it raises `feature_lag` — or, with the shipping default, logs the lag and still writes — reproducing 2026-11-29, when beat published every overdue entry in one second after 9.6 days down and the signal ranked a cross-section six sessions stale. `ETF_SIGNAL_REQUIRE_FRESH_FEATURES` ships `False` (log-only, no run row: `REFUSED` keeps meaning "no signal was written") so the rollout observes three trading nights before flipping; `--allow-stale-features` overrides, and an explicit `--date` is never guarded. A new `settle_beat_watermarks` command advances `last_run_at` for the ETF entries whose catch-up series can repair the missed sessions from data (24 h minimum age, `--dry-run`/`--json`, old values printed before writing), and refuses any entry whose mapped series is not registered yet (`series_missing`) or is still beat-watermark-driven (`watermark_driven`, `detector_class == 'B'`) — settling those would hide the gap from the very detector meant to repair it, so `compute-etf-features-daily` waits for its data-level detector and `generate-etf-rotation-signal-daily` for its registered series. It is wired into `scripts/restart_cold_stack.sh` before beat starts so `catch_up --trigger startup` owns the repair in dependency order, and a failed settle warns loudly without aborting the restart (that start loses the ordering guarantee, not the stack). The other three ETF entries are deliberately not settled (feed health is observation, the shadow book has no consumer while `ETF_ML_SHADOW_MODEL` is empty, the position ledger must not be delayed).

#### Re-baselined metrics:

- **Index valuation (#157), gate denominator moved to the registered 20-code working set** (pre-registration digest `daf76ae70db4`). The old readings — 6/299 mapped indices (2.01%) as the QC coverage denominator and the ADV-eligible pool's 12.1% / 14.5% `has_index_valuation` — are invalid for this family and are not comparable with the new ones. Post-sync: working-set coverage 20/20 (100%), history depth min 540 pe/pb sessions (floor 250), null rate 0%, staleness 0 days, verdict **pass** (ledger `fce17902c599`); registration baseline before the sync is ledger `7c5fc9644460` (fail, 6/20). Stored coverage 6 → 20 codes and 17,168 → 74,176 rows. Pool coverage 20/299 mapped indices (6.69%) / 580/3009 ETFs is a declared limitation, not a gate.

#### Docs:

- **The index-valuation family is re-baselined to its registered 20-code working set and the sync has been run (#157).** The pre-registration (`docs/reports/preregistration/etf-valuation-working-set-2026-12-15.md`, digest `daf76ae70db4`, PR #330) froze the 20 mapped indices TuShare live-serves; the owner-approved sync (`sync_index_valuation --working-set --start 20040101`, 3000-row paging) moved the stored table from 6 codes / 17,168 rows to **20 codes / 74,176 rows** (history from 2004). Pre-sync registration baseline `docs/reports/etf-index-valuation-quality-2026-12-15-registration.md` (fail: coverage 6/20, ledger `7c5fc9644460`); post-sync `docs/reports/etf-index-valuation-quality-2026-12-15-post-sync.md` — **verdict pass** (20/20 coverage, depth min 540 pe/pb sessions, null rate 0%, staleness 0 days; ledger `fce17902c599`; two pre-existing vendor date-gap warnings remain). Declared limitations: pool coverage 20/299 mapped indices (6.69%) / 580/3009 ETFs; stored `has_index_valuation` flags stay 6-code-era until the nightly refresh; the 299-full-coverage goal is pending (mapping kept); `FEATURE_COLUMNS` untouched (the schema move is deferred to a retrain + registered A/B); the coverage-bias flag re-measure is scheduled once ≥20 post-sync sessions exist. A re-baseline notice is added to `TECHNICAL_GUIDE.md`.
- **#157's source survey is corrected and extended: TuShare's live `index_dailybasic` coverage is 38 indices, not the ~9 the documentation claims.** The owner challenged the original survey's enumeration; a full pass over the 指数专题 (doc 93) plus live API probes found: `index_dailybasic` returns 38 codes on 20261211 (including CSI codes with history back to 2015-01-05), of which **20 are in our 299-code ETF mapping** — our stored 6 reflect the vendor coverage at the last sync (2026-10-23), not a limit in `sync_index_valuation`, which iterates every mapped code. `sw_daily` does carry pe/pb but only for the 申万 `.SI` family (0/299 overlap) and our token lacks permission (40203); `ci_daily` and `idx_factor_pro` carry no valuation fields; the remaining index interfaces are price/metadata/market-level. Coverage is still 20/299 ≈ 6.7% against the 70% floor, so the family stays parked — but a free re-sync (production write, owner-gated) would lift stored coverage 6 → ~20 with full history. The stale "six broad indices / 12%" comment in `apps/etf_rotation/features.py` is corrected to the measured numbers. Addendum: `docs/reports/stock/index-valuation-source-survey-2026-12-09.md`.
- **#139 closed on measurement (owner decision 2026-12-14).** The candidate-day IO arc is complete: PR #170 replaced the per-asset indicator reads with one `ArraySubquery` per signature (5,490 → 3,001 queries/day, payload-hash and 2,495 ordered-id equivalence), and PR #325 primed the remaining decision-side reads (nine indicator signatures at the candidate date, the odds high/low window, the recent OHLCV window, the latest FactorScore) — on an 18-run replay window with one candidate day each, **147,987 → 55,836 queries (−62%)**, wall −37%, `asset_loop` 244 → 63 s, content-sorted payload digest identical. The residual (7,135 fallbacks ≈396/run, unattributed, output-identical) is accepted as-is. The remaining performance question — cold-cache read cost here and in #138 — is deferred to the planned **database migration to SSD**, not to further query-shape work on the current storage; reopen against post-migration measurements if it persists. The backlog loses the row; the #138 narrative keeps the shared measurement history.
- **The 2026-12-09/10 round is folded into the backlog and its no-action verdicts are recorded (#137/#138/#139/#150/#157).** The thin index now carries the round's outcomes: #138's gating idea is closed by measurement (per-asset never stably faster; interleaved pairs put it 1.5–2% behind bulk), #139's decision-side batching result (PR #325, −62% queries) replaces "untouched and now the majority", #137 records the power-analysis re-scope, #157 records the source survey's two viable paths, and #150 records the runtime-accelerator page with the reconciliation still open. A dated current-state bullet ties the round together; no prose was deleted beyond the claim the measurement falsified.
- **The DQ per-asset phase was re-measured against the bulk prefetch across three windows, and the pre-registered gating criterion failed — the production path is unchanged (#138).** The issue's long-window penalty (bulk `per_asset_scans` 105.05 → 115.67 s two-year A/B) suggested restoring the per-asset path above a session threshold. Six cells plus an interleaved A,B,B,A pair at two years, run on today's database: every warm-state cell is a tie within noise (6m 11.5 vs 11.7 s; 1y 21.2 vs 21.3 s; 2y 43.8 vs 42.4–43.5 s) and the interleaved pairs put per-asset consistently ~1.5–2% **slower** (43.75 / 43.64 vs 42.54 / 42.81 s), so per-asset is not stably faster anywhere measured and no gating was implemented. `bulk_2y_cold` reproduced the recorded 134.5 s at 134.82 s, so the instrument agrees with the round that produced the penalty. The residual — cold bulk reads costing 122–135 s at every window — remains #138's open item, now with the negative result recorded so the gating idea is not re-tried from the same premise. Report: `docs/reports/dq-bulk-vs-per-asset-2026-12-10.md`.
- **The ML runtime sheet now names every runtime's accelerator state, and records why #150's refusal bullet is still open (#150).** Per an owner statement dated 2026-12-09, every runtime is **assumed** to have a GPU with CUDA available; the sheet records that as a declaration, not a measurement, everywhere except this WSL2 venv (measured: `torch.cuda.is_available() = True`, CUDA 13.0, torch 2.12.0+cu130; LightGBM's wheel has **no OpenCL device**, so `device=gpu` errors). Rows for the NAS, GitHub CI and a Windows worker each name the verification command. On acceptance bullet 2: the code already answers an unservable `cuda` request with an **explicit, recorded fallback** (`used_gpu=false` + backend rewritten to `cpu_batched`, visible in the report), and its docstring plus two tests defend that as the honest design; forcing a refusal now would reverse it and contradict the owner's "CUDA everywhere" premise, since the missing accelerator is a property of the LightGBM wheel, not the GPU. The sheet therefore records the three options (keep the fallback / refuse at submission / refuse at run start) and leaves the bullet **open** pending the owner's choice.
- **Index valuation (#157): a source survey shows no free source can meet the 70% floor with history.** Measured locally: 299 mapped indices, **6** with valuation rows (2.0%), 17,168 rows spanning 2015-01-05..2026-10-23. The incumbent TuShare `index_dailybasic` covers only ≈9 broad indices (2004+, ≥2000 积分) — a product boundary, not a tier gate. Free alternatives fail differently: 中证官网估值 (via akshare) has only ≈20 recent sessions of history, and 韭圈儿's history is keyed to ≈12 index *names*, not our 299 codes. Two viable paths, neither executed: purchase a vendor with full coverage (price **未核实**), or collect forward from the csindex source with a declared re-baseline (free but ~1 year to a usable window, CSI-family only). Report: `docs/reports/stock/index-valuation-source-survey-2026-12-09.md`; #157 stays open for the owner's sourcing decision.
- **The rev3 ETF reading is not resolvable by any layout the instrument may use — #137's rematch half closes (#137).** A power analysis re-derived from the rev3 ledger (digest `2df8eb39e422`): the only cell near significance is `lstm-veto@2021-01-04` (paired diff +0.0837/day, NW t 1.7314 ⇒ implied SE 0.0483), which would need **n ≥ 943** daily IC observations — ×1.33 of its 707. The longest LSTM-capable panel is ≈970 sessions (floor 2020-01-02, panel end 2023-12-31; 2024+ is the released holdout), so 943 is arithmetically inside the window — but the *same instrument* measures +0.0258/day on the 950-session 2020 start (3.2× smaller), so the shortfall can only be closed by changing what is measured. Every other cell needs ×6–×51 (up to 48,748 observations), and DL pooling across the two starts gives t = 1.62. **Verdict: not reachable as a promise**; no layout inside the allowed window can be pre-registered with a defensible expectation of clearing t ≥ 2.0. #137 keeps items 2 (RULE-default re-arbitration) and 4 (Kelly sweep, dormant until an arm exists); items 1 and 3 close as done. Report: `docs/reports/sensitivity/etf-power-analysis-2026-12-09.md`. No grid was run and no data was changed.
- **Same-day A/B verdict: the 36-column legacy schema wins 7d/30d, v4 wins 3d — the schema switch is not justified, the dead-column fix is (digest `8a25227eabbf`).** Both arms trained today on identical data (R0 exact: holdout 2025-10-29, 250 dates, same samples per horizon), so the comparison isolates the feature list. **3d: v4 recommended** (rank IC 0.03430 vs 0.03196, t 3.320 vs 3.089, both clearing R2). **7d/30d: not recommended** (legacy 0.05384/0.06334 vs v4 0.04756/0.06190; t 5.259/4.709 vs 4.570/4.576). Both arms dwarf the live fleet (t 3.96 / 1.97 / 0.36) — that gain is the **dead-column fix**, present in both. R4: the six repaired features carry positive gain in both arms (`realized_volatility_5d` rank 1/2/4 in v4), while `northbound_flow` gains exactly 0.0 in legacy (the constant, as disclosed) and the legacy interaction ranks 34/35 (the disclosed redundancy). **No activation this round**; if the owner wants the fix live, the evidence favours a forward activation of the `ab-legacy` artifact (or a 3d-only v4 mix), each requiring a separate yes with backup, rollback anchor and rehearsal. Report: `docs/reports/stock/same-day-ab-verdict-2026-12-09.md`. (Process note: the legacy arm's first launch used a mis-typed tag and was stopped during matrix build; the rerun under `ab-legacy` registered the only rows.)
- **The stock same-day feature-schema A/B is pre-registered before either arm runs (write-once, digest `8a25227eabbf`).** `docs/reports/preregistration/stock-same-day-ab-2026-12-09.md` fixes the two arms — `v4` (34 columns) and `legacy-2026-11` (the pre-A5 36-column list, still producible via `--feature-set`, research-only) — both trained **today** on the same code, universe, window (2016-06-01..2026-11-09) and purged holdout, so the comparison isolates the feature list rather than the training date. Rules fixed before training: **R0** the arms must agree exactly on `holdout_start`/`purge_sessions`/`holdout_dates`/`training_samples` (else "not comparable", stop); **R1** v4 wins iff IC and t are not below legacy; **R2** a winner still needs t ≥ 2.0 and IC > 0; **R3** the activation guard; **R4** the six repaired features' gains in both arms plus the two northbound columns in the legacy arm — with the disclosure that `northbound_flow` is a constant and `northbound_flow_x_mom_5d` is `0.5 × mom_5d`, so a near-zero gain there is the expected outcome, not a discovery. Tags `ab-v4`/`ab-legacy` (never `v4-deadcol`); **no activation is authorized**.
- **Backlog consolidation after the 2026-12-08 round: five more issues closed, two follow-ups registered, both reference gates at zero.** Closed with evidence comments: #189 (rev3 grid ran, 6 cells, `2df8eb39e422`) and #136 (REJECT — no arm clears; instrument executable and adjudicated), #171 (2010 `fxcm_usdollar` declared unavailable; DQ history floor), #281 (lag-0 lineage complete), #293 (measured and applied; 415/556 ms → 93/0.073 ms). Removed their rows; updated #137 to "unblocked — a plain re-run buys nothing", and added two follow-ups: the stock v4 retrain activation decision (`docs/reports/stock/retrain-v4-adjudication-2026-12-08.md` — not comparable, three designs) and the candidate cross-section gap (LSTM inline / BOTTOM_CANDIDATE paths). M1 now #138/#139; M2 #137; M3 #160. `check-backlog-references --check-issue-state --check-missing-open`: 0 failures.
- **The date-leading OHLCV index is live in production, with before/after evidence (#293).** Migration `markets.0018` applied during a quiet window (`CREATE INDEX CONCURRENTLY`, `atomic = False`): the index exists and is valid at its measured size; the two date-only consumers changed from parallel sequential scans to a bitmap index scan and an index-only backward scan; `reltuples` unchanged before vs after. Report: `docs/reports/ohlcv-date-index-applied-2026-12-08.md` (execution timings, before/after `EXPLAIN (ANALYZE, BUFFERS)` key lines, `indisvalid`, rollback command, and the next-day check of the nightly sync duration). The measurement that justified it: `docs/reports/ohlcv-date-index-measurement-2026-12-07.md`.
- **v4 retrain adjudicated as NOT COMPARABLE against the serving fleet — no activation recommended (digest `b37823ed394a`).** The same-window v4 run (`lgb-{3,7,30}d-2026-11-09-v4-deadcol`, 34 features, `--no-activate --skip-backfill`) scored markedly better on its own holdout — rank IC 0.0041→0.0343 / 0.0234→0.0476 / 0.0559→0.0642, t 0.36→3.32 / 1.97→4.57 / 3.96→4.83 — and all six repaired engineered features carry positive gain, with `realized_volatility_5d` now rank 1/2/4. **But pre-registered rule 3 failed**: the 250-day purged holdout shifted later by ≈ one horizon (30d: 2025-09-18→2025-10-28, 7d: 10-21→10-29, 3d: 10-23→10-29) because the fleet trained on 2026-11-09, when the window's tail forward labels did not exist yet; and the universe differs (samples −12%) because the fleet predates the ST layer (B3, 2026-11-20) while this run trains the serving-default EXBOARD_ST universe. Two time-of-training confounds make the historical artifact irreproducible, so the control "only schema/code differ" cannot be satisfied; the report declares the comparison invalid and lists the three next designs (same-day A/B, forward experiment with rollback, or no switch). Report: `docs/reports/stock/retrain-v4-adjudication-2026-12-08.md`.
- **The revision-3 ETF grid ran and adjudicated: REJECT — no arm clears (digest `2df8eb39e422`, #189/#136).** Six cells (rule / lgb-veto / lstm-veto × 2020-01-02 / 2021-01-04, 3 blocks, 2023-12-31 end) completed; the pre-declared thin-block arithmetic held (blocks of 35/35/35 and 25/27/26 rebalances, all ≥ 20, no guardrail warning), and six ledger rows were appended. **Primary (REJECT-not-select): no cell avoids rejection** — the best Newey-West t is `lstm-veto@2021` at **0.894** (mean IC 0.0242), lgb-veto at 0.063 / −0.466, baseline rule negative. **Secondary Sharpe gate: only the baseline itself passes** (`rule@2020`, median 0.0117); every arm fails on both starts. The block-median robustness view shows `lgb-veto@2021` winning 3/3 blocks versus baseline, but its own median Sharpe is −0.1217 and the official gate fails — the view carries no adjudication authority by pre-registration. Paired differences are positive but small (largest `lstm-veto@2021`: +0.0837/day, t 1.73). rev3 readings are not comparable with rev2's single 2016-start cell. Verdict report: `docs/reports/sensitivity/etf-grid-rev3-verdict-2026-12-08.md`; machine report under `docs/reports/sensitivity/grid-2026-12-08/`.
- **Stock v4 retrain adjudication pre-registered before any run (digest `b37823ed394a`).** Two schema changes postdate the serving fleet: `yield_curve` is back (34-column v4 schema, PR #300) and the six engineered features that were 99.91% NaN are populated (PR #303). The registration fixes the only clean control — the **same window as the fleet, 2016-06-01..2026-11-09**, `--version-tag v4-deadcol --no-activate --skip-backfill` — and the serving baseline verbatim (30d rank_ic 0.055947/t 3.9600, 7d 0.023425/1.9680, 3d 0.004109/0.3638; holdout starts 2025-09-18/10-21/10-23). Five pre-declared rules, judged per horizon: rank_ic and t not below the serving row; identical `holdout_start`/`purge_sessions`/`holdout_dates` (else "not comparable", stop); all six repaired features with gain > 0 (else a new defect, stop); the existing activation guard. **Nothing here authorizes activation** — flipping `is_active` and refreshing ensemble weights is a separate owner decision with its own rollback.
- **ETF sensitivity grid, revision 3: LSTM-capable panel starts, 6 cells (digest `2df8eb39e422`, #189/#136).** rev2 declared 9 cells on 2016/2017/2018 starts, but the LSTM trainer floors its training panel at `ETF_TRAINING_START = 2020-01-02`, so the early validation folds are empty and the arm cannot run — which is why rev2 never produced its grid (only the `rule@2016-01-29` baseline cell exists on disk). rev3 keeps rev2's criteria, frozen constants (`NW_LAG=20`, `T_MIN=2.0`, `SHARPE_CI_Z=1.96`, `MIN_OBSERVATIONS=40`, `MIN_DISPERSION=1e-10`) and Newey-West decision **verbatim** and changes only what the floor forces: starts **2020-01-02 / 2021-01-04**, **3 blocks**, arms rule / lgb-veto / lstm-veto = **6 cells**. The thin-block arithmetic is declared before measurement: at 6 blocks every block would fall below `WALK_FORWARD_MIN_FOLD_REBALANCES = 20` (~17 and ~13 rebalances), and the 2022-01-04 start is excluded even at 3 blocks (~17); the remaining blocks hold ~35 and ~26 rebalances. rev2 is untouched and its historical rows stay governed by its own digest; rev3 readings are never compared with rev2 readings (different starts ⇒ different blocks).
- **Backlog consolidation after the 2026-12-07 round: nine issues closed, three rows re-stated, gates at zero.** Closed with evidence comments: #198 (ST-layer acceptance gaps, PR #301), #283 (walk-forward verdicts, PR #304), #145 (provenance, PR #305), #147 (candidate cross-section, PR #306 + production migration applied), #144 (audit + rulings + provenance), #148 (prediction audit, PR #298), #257 (signal-events series, PR #297), #154 (macro semantics: lag-0 shipped, northbound out of v4), #265 (data side falsified — whole-table check found **0** non-canonical STOCH/ADX keys; the repair is a no-op; full cold restart executed). Re-stated rather than closed: **#171** (only the 2010 `fxcm_usdollar` block remains — external source gap), **#189/#136** (the pre-registered 9-cell grid is **not executable as declared**: the LSTM training panel is floored at 2020-01-02 while the declared panel starts are 2016/2017/2018; owner decision needed), **#293** (measurement complete, meets the bar, production DDL awaits approval). `check-backlog-references --check-issue-state --check-missing-open`: 0 failures.
- **`markets_ohlcv.date` has no leading index — measured, and the index meets the bar (#293).** The catch-up detector's 60-session cross-section (`detectors.py`) and the freshness probe (`freshness.py:_probe_stock_ohlcv`) both fall back to parallel sequential scans on the 10.9M-row table (382.9 ms and 500.7 ms, production `EXPLAIN ANALYZE`). On a full-table replica (11.09M rows), a `(date)` index takes **4.66 s to build and 75 MB**, changing the two plans to a bitmap index scan (**105.7 ms, 3.1×**) and an index-only scan (**0.032 ms**); the marginal insert cost is **+19.7% on a 200k-row batch ≈ +7 ms/day** at the ~4.5k-row daily sync. Report: `docs/reports/ohlcv-date-index-measurement-2026-12-07.md`. **No DDL was executed** — a production `CREATE INDEX CONCURRENTLY (date)` needs separate owner approval, with the non-atomic (`SeparateDatabaseAndState` + `AddIndexConcurrently`) shape recorded in the report.
- **The pmi field semantics were corrected, and the correction is kept on the record (#281).** An earlier revision of the feature audit claimed that `pmi020100` was "a manufacturing sub-index" and that the vendor's non-manufacturing PMI was `pmi030000`. The official field list (TuShare `cn_pmi`, doc_id=325, read 2026-12-07) says the opposite: `pmi020100` is **非制造业PMI:商务活动** (non-manufacturing business activity), `pmi020200` is non-manufacturing new orders, and `pmi030000` is **中国综合PMI:产出指数** (the composite output index). The existing `pmi_non_manufacturing ← pmi020100` mapping is therefore **correct in value and only imprecise in name**; nothing in the schema changed. Both reports now carry the official field table plus a `Correction record` section that quotes the wrong claim rather than silently deleting it, and the BACKLOG rows for #281/#144 say "the name should be made precise" instead of "reads a manufacturing sub-index".

- **The #144 feature audit is published, and its answer is a schema question, not a feature ranking.** `docs/reports/stock/feature-audit-2026-12.md` combines two read-only instruments: the serving fleet's stored `FeatureImportanceSnapshot` (36 features × 3 horizons) and a v3 panel scan (`_create_feature_matrix` 2016-06-01..2026-11-30, 1,083,193 rows, 448.9 s, peak RSS 2.5 GB) with `degenerate_feature_columns` and per-column missingness. The instruments agree on the same seven names: `return_3d/5d/10d`, `relative_volume_5d/20d`, `rsi_x_relative_volume_5d` (plus `northbound_flow` in the served fleet, `realized_volatility_5d` in v3) are **99.91% missing** and **zero-gain on every horizon** — dead, not merely unhelpful, and invisible to `degenerate_feature_columns` because it judges only the values present. `yield_curve` is gain #1 on every horizon and `pmi_manufacturing` / `pmi_non_manufacturing` are #2–#3. Three owner rulings are named before any retrain: keep or drop `yield_curve` (v3 removed it on a rationale #273 falsified), `pmi020100` vs `pmi030000` (the #2 feature reads a manufacturing sub-index), and fix-or-drop the seven dead columns under a new pre-registration. The #144 backlog row now says exactly this. No model was trained and nothing was written.

- **The backlog index gained the five open issues it was missing, two filed follow-ups, and a reverse gate (#198, #200, #257, #281, #283, #293, #294).** The index had drifted the other way this time: `check-backlog-references.py` could catch a closed issue still listed as work, but not an open issue with no row — and five were absent (#198, #200, #257, #281, #283). They now have rows (#281 and #283 in M1, #198 in M2, #257 in M3, #200 under a new "Dated checkpoints" heading), the #144 row says provenance shipped while the feature audit remains, and the #270/#271 rows left with the issues closed. The two "recorded but not yet filed" follow-ups from the backfill page became **#293** (measure a date-leading index on `markets_ohlcv` before adding one) and **#294** (authenticate the catch-up trigger once the project-wide auth decision exists). The gate itself gains `--check-missing-open`: networked and opt-in like `--check-issue-state`, it requires every OPEN issue to **head** a table row — an incidental mention inside another row's prose does not count — and its `--self-test` has a fixture that must be caught plus two controls that must not. Both networked checks return 0 on the reconciled index.

- **The three serving LightGBM versions now record their holdout provenance (#144).** The artifacts already carried `holdout_start` / `purge_sessions` in `metrics_json`, and the writer had shipped in `3e36fa9`, but the matching `ModelVersion` rows (123/124/125) had empty metrics, so `models.md`'s ModelVersion table rendered `—`. The three rows were copied from their artifacts (2025-10-23 / 2025-10-21 / 2025-09-18, purge 3 / 7 / 30) and the sheet regenerated; exactly four lines change (the three rows and the table header's values), with no registry drift.

- **The macro snapshot convention now has a runbook and its first normalisation has an execution record (#281).** `docs/how-to/runbook-macro-lag0.md` records the owner ruling (row date = data month; the publication delay lives only in `release_lag_days`; an unpublished month keeps its row with NULL columns and is never carried forward), the two conventions that had mixed in the same table with the measured reconciliation, the invariant and its gate (`metadata['month']` / `field_months`, the three critical `macro_month_misalignment` classes, the lag-aware outage), the owner-gated normalisation procedure (backup → isolated-copy rehearsal → dry-run → apply → verify by effect → regime before/after with every flip explained), the expected-value table for the 2026 rows, and the four traps that produced or can re-produce the defect. `docs/reports/macro-lag0-normalisation-2026-12-06.md` records the execution itself: the rehearsal that caught `cn_pmi`'s re-cased column names before they could blank five months of PMI, the final live table with the gate returning `{}` for every row from 2026-04-01, the regime comparison (65 of 199 sessions changed label; both drivers — the eight corrected rows and the newly created 2026-07 row — are named and the full-table diff proves no other cell moved), and two disclosed changes beyond the expectation table: 2026-11's FX was corrected to the month's true last quote (the earlier yield-only pass had never updated it), and 2026-08/12 yields were filled because the gate flagged them as overdue.

- **CONTRIBUTING.md stops restating numbers it cannot keep current, and stops denying the ruff setup (#271).** Two claims had drifted from the repository they describe. (1) The test-floor paragraph said `MIN_TEST_COUNT` was "currently 1316 backend and 100 frontend"; `ci.yml` says **1878**/**121**. It now points at `.github/workflows/ci.yml` instead of repeating values, because the repetition is exactly what went stale. (2) The code-conventions section claimed "No formatter or linter is configured for Python -- there is no `pyproject.toml`, `ruff`, `flake8`, `mypy`, or `setup.cfg`", while both files exist and CI runs `ruff check apps config scripts` (`ruff.toml`: line length 119, currently the `DTZ` timezone rules). It now states what is actually configured, and keeps the true part: no formatter and no mypy.

- **The backlog index was reconciled to the 2026-12-05 closures, and the opt-in issue-state gate now passes (#142, #183, #184-#187).** Six rows left the file because their issues closed the same day (the watchdog true-positive, the yield-source switch, the env scanner, the index reconciliation that this line completes, the ignored docstring, and the sentiment residue), and the milestone lists M1/M3 no longer name them. Two rows kept their evidence but lost closed-issue numbers from prose where the gate reads any number in a row as open work: the #157 row now says "the earlier valuation probe" instead of "#66", and the #159 row says "the sentiment decommission" instead of "#52". `scripts/check-backlog-references.py --check-issue-state` went from 8 failures to 0; the CI-run portion of the gate was already green.

- **Three comments that had become wrong or silent now say what was measured (#186, #144, #142).** (1) `_iter_assets_with_scans`'s docstring claimed the bulk prefetch was "6.85 s CHEAPER" and that the cost lived in the loop body; that replay was wrong. The docstring now states the residual is in the reads -- the prefetch front-loads ~9.0 M row fetches and then leaves the link idle, while the per-asset queries it replaced interleaved I/O with the Python work -- and points at the module comment for the corrected numbers. (2) `db_wedge_watch` carried 300 s and 1800 s as bare defaults; they are now `CLIENT_WRITE_MAX_AGE_DEFAULT` / `IDLE_IN_TXN_MAX_AGE_DEFAULT` with the reasoning inline: `Client/ClientWrite` means the server is writing to a socket nobody is reading, so 300 s is far above a legitimately slow scan and well below the 1,068 s orphan that motivated the watcher, while `idle in transaction` holds a snapshot without doing work and mainly harms vacuum, so it gets 1800 s. The CLI flags and `classify_backend` share the constants. (3) `models.md`'s active-fleet table gains a reading rule: 3d t=0.364 and 7d t=1.968 are not distinguishable from zero at |t| >= 2, 30d t=3.960 clears it -- a small |t| is a weak signal, not an inverted one. The regeneration that carries the rule also records real drift: registry totals 44 -> 254 rows, the additions being the 2026-11-21/22 walk-forward campaign artifacts, with the three active rows documented and present in the local store.

- **Selection-score control backtest: `up_minus_down_7d` stays opt-in, serving default unchanged.** Run 1587 re-ran 1571's parameters verbatim except `top_n_metric` (and single-arm prediction universe) over 2018-01-02..2026-11-20, artifact 47 pinned, 15.40 h wall. B: annualized **16.18% vs 17.61%** (−1.44 pp), max drawdown **25.02% vs 27.03%** (−2.01 pp), trades **3,215 vs 3,251** (−1.1%). Pre-declared rule: **(a) failed, (b)(c) passed** → metric remains optional, default not flipped; G7 not exercised. Trade payloads prove the directional score was the ranking key (`rank_value == P(UP)−P(DOWN)` on first and last trades). Ledger 85→87 (`401088c82b94` A restatement, `d98113a3880d` B). Report: `docs/reports/stock/score-metric-control-2026-11-30.md`. Refs #240.

- **Index data gap investigated: the six missing series are unregistered and unbackfilled, not denied.** TuShare returns 2004-12-31..2026-11-30 daily bars for all six 国证全指行业 indices (000986/000987/000989/000991/000992/000993, 5,321 rows each, ~0.2 s per call, no rate limiting across six consecutive calls); the local `Asset` table has zero rows for them. Coverage start must come from `index_daily`'s first session — `index_basic.list_date` (20110802) is the publication date — and ETF listing dates are authoritatively available from `fund_basic.list_date`. `probe_tushare_entitlement` now carries `index_daily` and `fund_basic` probes and `commands.md` is regenerated. No registration or backfill was performed (separate gate). Report: `docs/reports/stock/index-data-gap-feasibility-2026-11-30.md`.

- **STK-10 strategy-level conclusion recorded, with its selection-score caveat.** The 18-cell matrix was produced under raw `P(UP)` ranking; the conclusion states that at the production h7 horizon the board-permission constraint costs ≈0 (+0.21/−0.12 pp), at h3 ≈+1.8 pp, and at h30 restricting to executable boards *improves* 3–4 pp — distinct from the benchmark-level 1.45 pp/year. The report now carries the caveat that the planned `up_minus_down_{h}d` metric makes these cells non-reproducible, plus measured runtime (66.5 h total wall; 59.58 h of prediction-surface builds) and 18 exported equity curves (2,155 points each) under `docs/reports/stock/stk10-equity-curves-2026-11-24/`; RSS is explicitly marked not captured. Refs #197.

- **STK-10 v3 matrix completed 18/18 and the result ledger is closed.** All 18 cells are `COMPLETED` under digest `504688d8bfb1`; superset cache hits are 0 on the first cell of each horizon and 2,140–2,150 on every later cell. Eighteen result rows and one separate benchmark descriptive row were appended (ledger id `4d7d3e02a753` for the latter). Reports: `docs/reports/stock/stk10-matrix-results-2026-11-24.md` and the refreshed `stk10-permission-price-2026-11-23.md`. D10 does **not** meet 1 bp: simulator +7.1045% vs engine +1.4413% over the 20-session sample, attributed to flat-start/single-rebalance simulator construction and omitted minimum/exchange fees; all strategy results use the full engine. See `stk10-d10-reconciliation-2026-11-24.md`.

- **STK-10 v3 pre-registration records the passed superset equivalence gate (digest `504688d8bfb1`).** The 60-session full-engine gate (h7/default/ST-on/next_day_open, `2025-01-02..2025-04-03`) produced identical arm and superset curves: runs 1565/1566, 60 points each, 38 trades each, maximum NAV difference 0.0 bp, both COMPLETED. v3 supersedes `d8b09eb37d91`, declares `prediction_universe=superset`, keeps the 18 cells, 2,150-session window, artifact pins 46/47/48, chunk 20, one-process inline, and the h7 cache-hit checkpoint. Evidence: `docs/reports/stock/stk10-superset-equivalence-2026-11-24.md`. Refs #197.

- **BACKLOG index reconciled to GitHub issue state (#185).** Closed issues lose their rows (#140/#141/#143 in M1, #151/#152/#153/#155/#156/#161 in M3, #149 in Owner decisions); stale assertions corrected (#141 closed via PR #174, #144's holdout already run with the 2026-11-09 fleet, #149 decided); the audit issues #183–#187 and the #189 grid-run tracker are indexed. `BACKLOG_ARCHIVE.md` untouched; reference gate rc=0. Universe-campaign evidence log opened at `docs/reports/stock/universe-campaign-evidence-2026.md`.

#### Changed:

- **Index valuation is re-baselined to a registered 20-code working set, with a frozen pre-registration and a non-vacuous gate (#157).** The family was terminated at 6/299 mapped indices (2.01%); the 2026-12-15 re-enumeration (PR #329) measured live `index_dailybasic` coverage at 38 codes, of which **20 are mapped and cover 580 ETFs**. Owner decision: gate the family on that working set, keep the rotation universe unchanged, mark the 299 goal pending, and re-baseline the 70% floor by declaration. First write-once pre-registration for this family (`docs/reports/preregistration/etf-valuation-working-set-2026-12-15.md`, digest `daf76ae70db4`): the fenced 20-code block is pinned against `valuation_qc.VALUATION_WORKING_SET` by test, and the digest is pinned against `evidence.preregistration_file_digest`. `valuation_qc.quality_report` now takes `working_set` (denominator swap; codes outside it are listed under `out_of_set`, not counted) and adds two rules: **history depth** (critical: every covered code ≥250 non-null pe/pb sessions and ≥120 turnover sessions — mirrors `attach_index_valuation`'s min_periods; min in W is 540) and **per-code staleness** (warning: a single code left behind at 2026-10-23 while the global latest is fresh). `validate_data_quality` and `report_etf_index_valuation_quality` use the working set; the report gains `--preregistration` (digest in the report and a `evidence.record_measurement` ledger row per run) and renders a Re-baseline section plus **Declared limitations** (pool coverage 20/299, 580/3009, 6-code-era snapshot flags) instead of the old termination section. `sync_index_valuation` gains `--working-set` and `--dry-run` and now pages backwards in 3000-row API windows (the API cap had silently truncated the stored 6-code history at ~2015). `FEATURE_COLUMNS` is **untouched** — moving the valuation columns into the model schema would change the schema hash and needs a retrain plus a registered A/B. Tests: 16 new/updated across `apps/core/tests.py` and `apps/etf_rotation/tests_sync_valuation.py`; eight mutations (caller denominator, W-code drift, depth threshold, per-code staleness, heading, sync flag, FEATURE_COLUMNS move, prereg edit) each red and restored byte-identically. The sync itself is a production write and is not part of this PR. `docs/reference/commands.md` regenerated.
- **The candidate-day decision reads are primed in bulk, and the replay proves byte-identical output (#139 follow-up).** After #170's `ArraySubquery` indicator prime, a candidate day still paid ~11 unprimed per-asset reads (odds BBANDS/SMA60/SMA50, RETURN/RELATIVE_VOLUME/REALIZED_VOLATILITY features, the odds high/low 60-row window, the 25-row recent window, and the latest `FactorScore`) plus the `latest_ohlcv` bar. Four classes now prime those reads for the whole eligible list: nine decision signatures at the candidate date only (the 18-date expansion was measured at 22.5 → 71.8 s in an earlier round), the odds high/low pair as two aligned ArraySubqueries under the odds reader's own cache key, the recent-row window per column under the keyed extractor reader, and `_latest_factor_score` — the extractor's raw `order_by('-date').first()` refactored into a cache-keyed helper. Measured on a real replay window (`2026-10-08..10-28`, 18 matrix runs, each with exactly one candidate day, `--execute-inline` inside a rolled-back transaction): **queries 147,987 → 55,836 (−62%)**, SQL 246.2 → 134.4 s, wall clock 474.5 → 298.6 s, `asset_loop_seconds` 244.3 → 62.7 s, fallback 71,286 → 7,135. Equivalence is a content-sorted sha256 over the window's `StockCandidateCrossSection` rows and `BacktestTrade` payloads: identical (`01aa8268acd2…`) for class A alone and for A+B+C/D (an earlier oracle that hashed every historical run was itself non-deterministic across identical runs and was replaced before any verdict). Seven tests compare each primed class to the exact read it replaces, pin the nine-signature set, and pin the call sites by source (dropping any prime turns a test red; three mutations confirmed red, restored byte-identically). Report: `docs/reports/stock/candidate-day-batching-2026-12-09.md`; ~7,135 residual fallbacks (≈396/run) are documented as unattributed, with the oracle showing they change nothing.
- **The candidate-day decision reads are primed in bulk, and the replay proves byte-identical output (#139 follow-up).** After #170's `ArraySubquery` indicator prime, a candidate day still paid ~11 unprimed per-asset reads (odds BBANDS/SMA60/SMA50, RETURN/RELATIVE_VOLUME/REALIZED_VOLATILITY features, the odds high/low 60-row window, the 25-row recent window, and the latest `FactorScore`) plus the `latest_ohlcv` bar. Four classes now prime those reads for the whole eligible list: nine decision signatures at the candidate date only (the 18-date expansion was measured at 22.5 → 71.8 s in an earlier round), the odds high/low pair as two aligned ArraySubqueries under the odds reader's own cache key, the recent-row window per column under the keyed extractor reader, and `_latest_factor_score` — the extractor's raw `order_by('-date').first()` refactored into a cache-keyed helper. Measured on a real replay window (`2026-10-08..10-28`, 18 matrix runs, each with exactly one candidate day, `--execute-inline` inside a rolled-back transaction): **queries 147,987 → 55,836 (−62%)**, SQL 246.2 → 134.4 s, wall clock 474.5 → 298.6 s, `asset_loop_seconds` 244.3 → 62.7 s, fallback 71,286 → 7,135. Equivalence is a content-sorted sha256 over the window's `StockCandidateCrossSection` rows and `BacktestTrade` payloads: identical (`01aa8268acd2…`) for class A alone and for A+B+C/D (an earlier oracle that hashed every historical run was itself non-deterministic across identical runs and was replaced before any verdict). Seven tests compare each primed class to the exact read it replaces, pin the nine-signature set, and pin the call sites by source (dropping any prime turns a test red; three mutations confirmed red, restored byte-identically). Report: `docs/reports/stock/candidate-day-batching-2026-12-09.md`; ~7,135 residual fallbacks (≈396/run) are documented as unattributed, with the oracle showing they change nothing.
- **The 2010 `fxcm_usdollar` gap is adjudicated as unavailable rather than left ambiguous (#171).** All 12 months of 2010 are NULL while 2011 onward is complete; a two-mode dry-run probe (TuShare `USDOLLAR.FXCM` alone, then with the AkShare fallback) returned nothing for any 2010 month, so the column is now documented as expected-NULL for that year (`help_text`), and the DQ per-date NULL scan starts this one field at a declared history floor (`MACRO_FIELD_HISTORY_STARTS = {'fxcm_usdollar': date(2011, 1, 1)}`) — 2010 stops producing `missing_macro_field` warnings, any NULL from 2011 on still reports. The remaining #171 items (the 2026-07 row, yield coverage) were already resolved; a migration updates the help_text. Test: a seeded 2010/2011 pair reports only the 2011 row; emptying the floor table turns it red (mutation-proven). Report: `docs/reports/macro/fxcm-2010-gap-adjudication-2026-12-08.md` — a verifiable 2010 source would reopen it for a separately approved backfill.
- **The non-manufacturing pmi column is named for what it is, and the two candidate columns were measured before any decision (#144).** `pmi_non_manufacturing` keeps its values and gets a precise verbose_name — `PMI Non-Manufacturing: Business Activity (pmi020100)` — plus a state-only `AlterField` migration (no DDL); the field name is unchanged. `docs/reports/macro/pmi-candidates-2026-12-07.md` measures the two candidates: `pmi020200` (非制造业PMI:新订单) and `pmi030000` (中国综合PMI:产出). All four columns are non-constant (std 2.6–4.1); `pmi030000` is **0.984-correlated** with the incumbent and has only 119 months of history; none of the four shows a linear next-month index-return signal (|ρ| ≤ 0.07). Recommendation recorded, not decided: do not add `pmi030000`; `pmi020200` is the only defensible candidate and would need a retrain-based case. **Nothing was introduced** — the training schema change this round is only the separately approved `yield_curve` reinstatement.

- **`yield_curve` is back in the training schema, with a pre-registration that records the reversal (#144).** A5 removed it because the `yc_cb` entitlement was denied; #273 restored the curve from its publisher (ChinaBond), and the serving fleet's own recorded gain table ranks it **first on every horizon** (`lgb-3d/7d/30d-2026-11-09`: 226,054.7 / 337,370.5 / 815,017.7). The schema is now 34 columns (31 base + 3 interactions); `northbound_flow` stays removed — it is the constant 0.5 by construction, so its zero gain was a property of the column, not of the feed. `docs/reports/preregistration/feature-schema-v4-yield-curve-2026-12-07.md` records the reversal, the 34-column list, and the boundary: **no model is trained in this round and the serving default does not move** (the active fleet remains the 36-feature 2026-11-09 artifacts). Tests pin the exact set (31/34), that `yield_curve` is absent from the interaction outputs, and that `_prepare_macro_dataframe` computes it as `cn10y − cn3y` under `native_nan`; removing it from the tuple fails four tests. The v4 registration also records that six engineered features were effectively absent from the v3 matrix (an index-alignment bug diagnosed separately), so a future retrain must be judged against the fixed builder.

- **The three indicator ranking endpoints rank the newest session, not all history (#270).** `trending_strong`, `overbought_stoch` and `oversold_stoch` ordered the whole `TechnicalIndicator` table (~179M rows) by value with no lower bound, so an ADX of 60 from 2019 outranked today's 26 and the query had nothing to push down. Each now reads only the **newest stored timestamp for its indicator type** — which is what "trending" and "overbought" mean on the dashboards — and returns an empty list when the type has no rows at all. This is a behaviour change (current extremes, not all-history extremes) and is stated in `docs/reference/api.md`. Tests seed an old extreme and a current moderate value in two sessions; the old one must not appear, and removing the timestamp bound brings it back.

- **The live macro sync writes the data's month, not the wall-clock month (#281).** `sync_macro_data_monthly` keyed the row by the month it happened to run in, while `cn_cpi(limit=1)` / `cn_ppi(limit=1)` / `cn_pmi(limit=1)` answered with whatever was newest published — so the 2026-05 row shipped March CPI/PPI/PMI and the 2026-11 row shipped September's, with nothing recording which month each value was. Every series is now requested for the target month explicitly (`m=YYYYMM`; comma-joined months are documented but return `[]` in practice, so one call per month), the row date is set once from the payload and never overwritten by a provider, and every populated column records its month in `metadata['field_months']`. A provider row whose month disagrees with the target is discarded and recorded as `{cpi,ppi,pmi}_month_mismatch`; an unpublished month leaves the column NULL with `release_pending` — never the previous month's value. The task derives the row key from `payload['date']`, refuses when `metadata['month']` disagrees with it, and asserts the pair after writing. The AkShare fallback had the same defect behind a different door (`iloc[-1]`, no month parameter): it now fills a column only when the frame's own month column proves the target month, records `fallback_month_unverifiable` otherwise, and its month-less spot quote can no longer fill `cny_usd`. Six mutations were run against the new guards (each turned a test red); 28 tests cover the published/unpublished/neighbouring-month paths end to end.
- **The retrain pipeline can train without switching the serving fleet (#144).** `rebuild_lightgbm_pipeline` had no way to avoid promotion: `train_lightgbm_models` deactivated the old artifact for a horizon, activated the new one, and refreshed the ensemble weights — all unconditionally. A `--no-activate` flag (and an `activate=False` kwarg on the task) now registers new artifacts and `ModelVersion` rows with `is_active=False`, leaves the previously active rows alone, and skips `_refresh_ensemble_weights` — weights computed while a wrong artifact is still serving would encode that artifact's inflated accuracy. The docstring records the two traps this does not fix: `artifact_path` is host-absolute (cold loads pull from MinIO under the s3 backend), and `(horizon_days, version)` is unique, so a same-cutoff retrain without a new `version_tag` overwrites the family. Tests drive the real training path with a mocked fit: with `activate=False` the trained artifact and version are inactive, the pre-seeded serving rows stay active, and the ensemble refresh is never called; the CLI flag is asserted to reach the trainer. Mutation: hard-coding the artifact's `is_active` back to `True` fails the test.

- **A retrain now says which training columns carry no ranking information (#195).** The v3 schema work already removed `northbound_flow` and `yield_curve` from the training matrix (33 columns: 26 base + 3 interactions, with `macro_phase` **kept** because it measured non-constant — 124 post-2016 rows across 4 phases). What was missing is the instrument: the repo had no generic constant-column detector, only a scalar `rank_a.std() == 0` guard and the ETF side's `MIN_DISPERSION`. `degenerate_feature_columns` classifies three shapes a naive "is it populated?" audit passes — `no values`, `constant` (the `sentiment_score` failure mode), and `numerically flat` — and is reported at retrain time. It judges a column on the values it **has**, so a legitimately sparse macro feature is not flagged; flagging those would train an operator to ignore the warning. Six tests; disabling the constant check makes one of them fail.
- **The yield curve is read from its publisher again, and a dead fallback stopped overwriting a success (#183).** TuShare's `yc_cb` entitlement was lost in 2026-09, so every yield column had been NULL since. The curve TuShare served is 中债国债收益率曲线, and `akshare.bond_china_yield` — already a dependency — reads it from 中国债券信息网. **Continuity was proven, not assumed:** the last stored row (2026-06-01) matches chinabond's same-day treasury curve on all seven tenors to the last decimal (1.1023 / 1.1588 / 1.2709 / 1.4194 / 1.551 / 1.7009 / 2.191), so this is a source change rather than a re-baseline. The fetch keeps only the treasury curve (akshare returns the AAA commercial-paper and mid-term-note curves alongside it), refuses windows of a year or longer, and **raises** on failure instead of returning an empty frame. Monthly points still come from the earliest `trade_date` in the month, because the frame is unpivoted into the existing `build_monthly_yield_points` rather than restating its rule. A second opinion from 东方财富 (`bond_zh_us_rate`, 5y/10y/30y) is recorded in `metadata['yield_cross_check']`; over the 42 sessions both sources cover in 2026-06 and 2026-11 the two were **identical in 126 of 126 tenor-days**, so the tolerance is 1 bp and a divergence surfaces as a DQ **warning**, never as a sync failure. Separately, the FX fallback walked `['USDOLLAR.FXCM', 'USDOLLAR']` with no `break` and no already-set guard, so a later provider overwrote an earlier success and provenance named whichever code ran last — first success now wins. The backfill band is window-outer (one fetch answers seven tenors) and clamped to 11 months, because the provider rejects a year and the configured default is 36. The production backfill is a separate, approval-gated step.
- **The ETF page is split into a dashboard summary plus two model/pool pages, and `/backfill` gains a read-only-plus-trigger surface.** `/` now opens with an eleven-domain freshness panel (`GET /api/v1/system/freshness/`, one card per domain *including the healthy ones* — a green card has to be visible or it is indistinguishable from "not checking") and an ETF summary carrying the signal KPIs, the open positions and the signal-to-newest-snapshot lag as a single `.metric-detail` line; `/etf/models` holds the selected-ETF and full-ranking tables, the strategy knobs, the realised simulated ledger and the equity comparison; `/etf/universe` holds the rankable pool with its search/chips/pagination; and `/etf` itself (`<Navigate to="/" replace />`, deliberately not `withSuspense`-wrapped) keeps old bookmarks working. The three old ETF alert banners are gone — their content lives in the freshness cards, with `etf_signal` rendering the failed `last_attempt` the old banner showed. The sidebar is grouped into 概览 / 股票 · 宏观 / ETF / 系统 (13 items, group titles hidden when the bar collapses under 980px). The new `/backfill` page surveys `catchup/runs/gaps/` (zero provider quota, cache age and `lock_holder` shown), renders the audit trail with client-side pagination and the series registry, and exposes the bounded trigger with its three outcomes (202 → task id plus effective budgets, 409 → live lock holder, 429 → throttle detail) beside an explicit quota warning. `App.tsx` moves from 11 to 13 routed pages, and the three coupled harness constants (`apps/core/tests_frontend.py` `EXPECTED_GROUPS`, `scripts/measure_page_api_latency.sh` `ENDPOINTS`, `scripts/measure_browser_time_to_data.sh` `ROUTES`) moved with it. One backend guard folded in: a survey-cache hit whose stored value is not a dict (a bare list from an intermediate build of this branch) is treated as a miss and overwritten, instead of 500ing `/catchup/runs/gaps/` for up to one TTL. Docs updated: `frontend/README.md` routes table (13 entries), `docs/reference/api.md` freshness + backfill sections, `docs/how-to/runbook-sync-failure.md` survey sample and per-series caps, `docs/how-to/backfill.md` page/trigger risk.

- **Every stored watermark now reports its freshness, and the stock chain can page when one stops advancing.** `apps/analytics/freshness.py` computes an eleven-domain report (stock bars/indicators/signals/factors/predictions/LightGBM, ETF bars/benchmark/features/signal, macro) against the exchange calendar and serves it at `GET /api/v1/system/freshness/`, cached under `STOCK_FRESHNESS_CACHE_SECONDS` (default 900) so the `*/5` alert poll does not re-run the unindexed `OHLCV.date` sort. It is computed on read, not stored, so a recovering feed goes green with no cleanup row. The due-instant gate anchors each due time to the morning *after* the expected session (every writer for session D runs on D+1, 00:10–04:15), so a watermark still on the previous session reads `not_due` rather than `stale` until its writer is actually late — removing both the old 01:35–03:45 nightly false positive and the 15:00-to-next-morning red window; a domain whose newest date is not a calendar session reports `unknown`, never `ok`. Prediction domains additionally measure coverage of their newest stored date once the lag check is level — never before the due instant, when the hourly reconcile may be part-way through a normal evening repair — and report `prediction_truncated` below `PREDICTION_MIN_COVERAGE_RATIO` (default 0.90), the 5/498-shaped sweep a lag check cannot see. `AlertRule.ConditionType` gains `DATA_STALE`; `check_alert_rules` seeds one rule per stock/macro domain (the four ETF domains keep paging through the `FEED_STALE` ledger) and creates one event per stale domain, and also one per domain with zero stored rows (`reason_code=missing_rows`, `lag_sessions=None`) — the total-loss case a lag check never sees. The ETF reason codes move into one shared class (`signal_runs` still writes byte-identical values).
- **Fix: catch-up detects the ETF derived layer from the data, not from the beat watermark (G1/G2/G4 of the 2026-11-29 outage).** `etf_features` (priority 92) swaps `watermark_detector` for a data-level detector comparing the newest `ETFFeatureSnapshot.date` against the newest `ETFDaily.date` — unfiltered on `is_eligible`, because the question is whether the job produced rows — since beat published `compute-etf-features-daily` at cold start and every catch-up returned `NO_GAP` while the snapshot table froze. New `etf_rotation_signal` series (priority 97, `COST_LOCAL`, `depends_on=('etf_features',)`) compares the newest eligible snapshot with the newest `ETFRotationSignal` and reports **one** as-of unit: replaying intermediate sessions would write a trade history that never happened. `SeriesDescriptor` gains `max_calls_per_run` (appended last, default `None`); `capital_flow` and `fundamentals` cap at 40 calls each, and `service._SeriesBudget` proxies `can_afford`/`spend`/`affordable_assets`/`take_dates` while debiting the parent budget, so a backlogged per-asset series can no longer spend the whole 200-call run and starve the derived layer. `backfill_capital_flow_snapshots` and `backfill_fundamental_snapshots` order uncovered/incomplete assets first (the fundamentals ordering reuses the command's own completeness judgment), so `--limit-assets` walks a backlog instead of re-processing the same `ts_code` head every run. No migrations, no settings, no beat-schedule change; `docs/reference/commands.md` regenerated. Tests: `apps/catchup/tests_derived_gaps.py` (12) and two ordering tests in `apps.factors`; all 14 fail on the previous code.

- **Candidate selection gains opt-in `up_minus_down_{3,7,30}d` metrics (#240, default unchanged).** The engine and the dashboard now rank by `P(UP)−P(DOWN)` when that metric is selected, while `up_prob_*` remains the default and stays selectable so historical runs (including STK-10's 1567–1584) remain expressible. `up_threshold` keeps its P(UP) semantics; a separate `directional_threshold` (default `None`, validated to [-1,1]) gates the directional score. `passed_up_threshold` is unchanged and `passed_directional_threshold` is added. `_macro_rank_multiplier` still takes P(UP), because its 0.50/0.55/0.60/0.65 breakpoints were calibrated on that scale. Metric choices now live in one module (`apps/backtest/metrics.py`), removing three duplicated literals and adding a drift-guard test. Frontend type/options/labels cover both families. **Serving default is not flipped**; that waits for the pre-declared control backtest.

- **Perf: four more #139 cache fixes for the prediction pass.** (1) Macro context is now resolved once per date instead of once per asset (`_macro_feature_context`, 2×N queries → 2). (2) The selected LightGBM artifact is cached by parameter identity, so the `is_active` fallback is not re-queried per asset. (3) `tasks_lightgbm._asset_trading_context` now reuses `historical_features._asset_trading_context`, removing a duplicated `markets_asset` query per asset/day. (4) `latest_rs_score` routes through `_matching_indicator_rows`, so RS_SCORE joins the candidate prefetch (same `pk` asserted). Same-date result: **9,762 → 6,705 queries**, **27.579 s → median 21.902 s** across three samples (−20.6%); cached-vs-uncached features are identical across 3 dates × 20 assets (60 comparisons, 0 differences). Expanding the prefetch signature set to BBANDS/SMA/RETURN/volume was measured and **rejected**: queries fell to 5,058 but the pass rose to 71.8 s, recorded in a code comment.

- **Fix: `backfill_asset_list_dates` no longer calls AkShare when TuShare already covers every asset.** The command unconditionally imported and queried AkShare's network helpers even when `tushare_basics` was complete; in the test suite that call hung for ~36 hours behind an external request with no timeout. AkShare is now fetched only when the requested asset set has codes absent from TuShare. New test asserts the fallback module is never touched when TuShare covers all assets; the two previously hanging backfill tests finish in 0.05 s.

- **Perf: prime LightGBM RSI/MOM indicator candidates over the 18-session lag window (#139).** The LightGBM extractor reads RSI/14 and MOM_5D/5 at `as_of` and at 3/5/10-session asset-specific lag dates. `_build_lightgbm_prediction_map` now calls the existing `prime_indicator_candidates` for the 18 sessions ending at the prediction date before the asset loop; unsupported direct queries such as `RS_SCORE` remain on their safe fallback. Three paired same-process rounds: median pass wall **30.236 s → 27.579 s (−8.79%)**, SQL **17.313 s → 14.836 s**, queries **12,786 → 9,762**, with identical candidate ids/ranks/payloads in 3/3 rounds. This follows the calendar cache fix that removed the overhead which previously made priming query-neutral.

- **Perf: cache ordered exchange trading dates and invalidate on calendar writes (#139).** `technical_staleness._ordered_trading_dates` previously issued one full calendar query per asset lookup. A bounded `lru_cache(maxsize=256)` keyed by `(exchange_code, end_date)` is cleared on `ExchangeTradingCalendar` save/delete and by `clear_backtest_process_caches`. Same-date measurement: calendar queries **1,935 → 8**, calendar SQL **9.614 s → 0.031 s**, total prediction pass **39.520 s → 29.980 s**, total queries **14,713 → 12,786**. Cached and uncached candidate ids, rank values, and full signal payloads are identical. Four regression tests cover query count, key separation, asset/exchange sharing, and write invalidation.

- **Fix: `run_stk10_matrix --execute` no longer doubles its chunk queue (STK-10 launch integrity).** At a chunk boundary `run_backtest` calls `queue_backtest_run`, which appends the continuation through the patched `run_backtest.delay`; `_execute_inline` then also re-appended the same id whenever the row was still `RUNNING`. The queue therefore grew by one entry per chunk and re-ran work, observed live during the 60-session equivalence gate as `current_index` cycling 20 ↔ 40 with no completion. The executor now treats `RUNNING` as "already enqueued" and records an outcome only on a terminal status; an unexpected queue drain leaves the cell without a terminal outcome and still raises. New regression test simulates the boundary enqueue and requires exactly two invocations. Found before spending matrix compute; full suite 1653 OK.

- **Backend test-discovery floor raised 1623 → 1682** for the A-4 superset tests (15), STK-10 launch-integrity tests (5), expanded regression coverage (7), merged #232 legacy-interaction tests (3), #139 calendar-cache tests (4), LightGBM indicator-priming test (1), AkShare lazy-fallback test (1), four-more #139 cache tests (8), and the directional metric/threshold tests (15). Frontend floor unchanged (100).
- **STK-10 A-4 regression coverage expanded before the full equivalence gate.** Seven tests now pin filter-before-top-N, arm-vs-superset full matrix keys, cache-bound env parsing/fallback, true LRU recency, cross-arm superset cache hits, and arm-mode non-sharing. Four temporary mutations were each detected by the intended test and restored; the targeted file is 54/54 green. Command comments and cost prose now use the measured 24.6 s/session / 24.9 s/build baseline instead of the retracted 71 s/session / 43-hour figures.
- **`run_stk10_matrix` reports per-cell outcomes and shows its registration in `--dry-run` (STK-10 launch integrity).** Two defects in the command added above, both of which would have produced a false green on a multi-day, 18-cell run. ① `_execute_inline` re-queued a cell only while its status was `RUNNING` and then printed `Executed STK-10 matrix inline to completion.` unconditionally, so a cell ending `FAILED` was dropped silently and the command exited 0. It now records each cell's terminal status, prints a per-cell table, and raises `CommandError` naming the offending run ids unless every cell reaches `COMPLETED` — the message also states that `report.runtime_state` survives a failure (it is cleared only on success), so each named cell is resumable via `run_backtest(run_id)` from its last chunk boundary. ② `preregistration_digest` and `prediction_universe` were stamped in the create loop *after* `--dry-run` returned, so the dry run — the human review artifact before 18 rows exist — displayed neither, and a reviewer could not confirm the registration digest or the prediction mode from it. Both are now part of `_cell_parameters`, so they appear in the dry-run dump and are asserted by test. 4 new tests, two mutation-proven (neutering the `not_completed` raise → 2 failures; dropping the two stamps → 1 error). `chunk_trading_days` stays a pinned module constant rather than a CLI flag on purpose: the pre-registration declares its value, so changing it must be a reviewed code edit plus a new digest, not a launch-time argument.
- **Backtests can predict over a shared superset universe and filter at candidate selection (STK-10 A-4, opt-in).** New `parameters.prediction_universe` (`arm` default, `superset` opt-in; `apps/markets/universe_policy.py`). In `superset` mode `_prediction_eligible_asset_ids` predicts the `research_full`/st-off universe once and `_build_lightgbm_candidates` intersects the mapping with the run's OWN eligible ids, so every arm nested inside the superset shares one signal surface and `_prediction_universe_cache_key` keys on the superset identity rather than the arm's. Valid because a per-asset prediction takes no cross-sectional input (LightGBM infers per asset row; `estimate_trade_decision` is per asset) and because the arms genuinely nest — verified against the live contract on five dates spanning 2018-2026 (`st-off ⊆ research_full`, `st-on ⊆ st-off`; board cut 500 → 358 = 28.4% at 2026-11-20, matching the TuShare figure STK-10 exists to price). For STK-10 this cuts 9 prediction surfaces to 3; at the measured 24.6 s/session and 24.9 s/build, the planning projection is ≈5.6 days → ≈1.9 days (estimates, not guarantees). Default stays `arm`, so no existing run changes behavior; `superset` is LightGBM-only and the serializer refuses it with `prediction_source=heuristic`, which has no signal surface to share and would make the flag a silent no-op. The report stamps `prediction_universe`. 15 new tests, four mutation-proven (candidate filter, eligibility condition, surface identity, serializer guard). `run_stk10_matrix` gains `--prediction-universe`; `docs/reference/commands.md` regenerated. **The end-to-end equivalence gate (arm vs superset equity curves <1bp on a short window) has NOT yet been run** — superset mode must not be used for a registered measurement until it passes. Refs #197.
- **Backend test-discovery floor raised** for the three new legacy-interaction tests; set to the measured count by `land_pr.sh`. Frontend floor unchanged (100).
- **Fix: the active LightGBM fleet can serve again — A5 removed an interaction the pre-A5 artifacts still declare.** A5 / #195 (2026-11-20) deleted `('northbound_flow_x_mom_5d', 'northbound_flow', 'mom_5d')` from `INTERACTION_FEATURE_SPECS` because `northbound_flow` is constant 0.5 by construction, making it an exact linear redundancy of `mom_5d`. Correct for the v3 **training** schema — but all three ACTIVE artifacts (`lgb-{3,7,30}d-2026-11-09`, ids 46/47/48) were trained 2026-11-10, declare 36 `feature_names` **including** that interaction, and carry `missing_value_strategy=native_nan`. Under `native_nan` `_resolve_prediction_feature_value` raises rather than neutral-fills (#146), so every prediction failed with `feature schema mismatch: 'northbound_flow_x_mom_5d'`. Measured, not inferred: a per-horizon diff of declared names against extractor output on 2026-11-20 gives declared 36 / produced 35 / missing exactly `['northbound_flow_x_mom_5d']` / `WOULD_RAISE True` for all three horizons. Both the daily 02:30 beat (`tasks_lightgbm.py:2550-2553`) and the backtest (`backtest/tasks.py`) resolve through that same helper, so this was a live serving outage waiting for the next trading session — predictions exist through 2026-11-20 (1500 rows/day) and the following two days were weekend. The comment above `TRAINING_BASE_FEATURES_V3` claims "the single-asset extractor still produces the legacy keys so v2 artifacts keep serving until the Wave-5 retrain"; that held for the legacy **base** keys (`northbound_flow`, `yield_curve`) but not for an interaction built from a spec list A5 edited. New `LEGACY_INTERACTION_FEATURE_SPECS` is applied only in `_augment_single_asset_features` (single caller, `:1147`, the serving path) and never in `_build_interaction_features` (single caller, `:1930`, the training matrix), so the v3 training schema stays at 33 and `test_removed_features_absent` still passes. **Why the gate missed it:** `test_legacy_extractor_keys_retained_for_v2_artifacts` asserts on the SOURCE TEXT of `_extract_features_for_asset` for the two base keys — a text assertion cannot cover a feature built from a spec list, so it stayed green while the invariant it guarded was broken. Replaced with three behavioral tests that exercise the builder, plus a coherence test that the legacy specs never leak into the training schema. Found by the STK-10 A-4 equivalence gate, whose own zero-coverage control reported `pass=false / "both curves empty -- the gate measured nothing"` instead of a false green; it cost about a minute and would otherwise have surfaced after ~13 days of NAS compute. Refs #195, #146, #183.
- **Fix: the backtest engine honors a per-run `st_layer`, and a cached signal surface can no longer cross universes (STK-10 enablement).** `grep st_layer apps/backtest` returned zero hits: the engine read only `universe_policy` and `pit_index_codes` from `run.parameters`, so `st_layer` was an inert key that the serializer accepted unvalidated (`parameters` is copied wholesale) while `resolve_st_layer` fell through to the global `ST_LAYER_ENABLED`. With B3 enabled that made `default` always resolve ST-on, so the pre-registered STK-10 ex-board/ST-off arms (digest `615f2853c82e`) were unreachable — 6 of the 18 declared cells could not be produced at all. `_st_layer_override` now threads the override into the eligibility cache key, `effective_universe_tradeable_asset_ids`, and `pit_benchmark_code_for`; the report stamps the resolved `st_layer` normalized `None → POLICY_DEFAULT` exactly as `pit_benchmark_code_for` does internally, so the reported ST state can never contradict the benchmark code stamped beside it. Separately, `_matrix_signal_cache_key` omitted the universe while the cached mapping is built from the policy-filtered eligible asset list — one process serving cells under different universes would hand every cell the FIRST cell's candidate pool, producing identical equity curves and no error. `_universe_cache_key` (policy, st_layer, index codes) is now part of the key; `execution_model` is deliberately excluded because it changes when a fill happens, not what was predicted, which is what lets the two execution models of one arm share a single surface. The serializer now validates `st_layer` as a boolean and runs it through `resolve_st_layer`, so requesting ST while the global switch is off fails closed at the API instead of being silently ignored. New `run_stk10_matrix` command creates the 18 cells (3 horizons × 3 arms × 2 execution models) create-only by default, pins the fleet by version and refuses to create rows if the active artifact has moved off the pre-registration, orders each arm's two execution models adjacently, and enforces the date contract with `allow_pre_contract=False` — the window starts exactly at `STOCK_BACKTEST_START`, so the override is unnecessary and would label every run research-only. 28 new tests in `apps/backtest/tests_stk10_universe.py`, four of them mutation-proven (contract threading, eligibility cache key, surface key, serializer type check). `docs/reference/commands.md` regenerated (64 → 65 project commands); the doccheck gate caught the drift. Refs #197, #145.

- **Backend test-discovery floor raised 1591 → 1623.** Local `--noinput` suite measured `Ran 1623 tests` (the 28 new STK-10 enablement tests). **Deliberate deviation from the historical measured−4 convention:** `land_pr.sh` sets the floor to the measured count and, for any PR that adds no tests, asserts `measured == committed` — so a −4 slack floor would fail the next test-neutral PR. Frontend floor unchanged (100).

- **Final universe-campaign test floor raised 1586 → 1591.** Local `--noinput` suite measured `Ran 1595 tests` (== CI discovered); the CMP fix series (#223–#226) added the reset-index, tuple-feature, training-window, per_date_ic, holding-amortization, board-level-matrix, and dup-date guards. 1595 − 4 = 1591 per the repo convention; frontend floor unchanged (100). Merged last in the campaign.

- **R1 verdict: both CSI500 and CSI1000 executable-universe arms fail → keep CSI500 (negative result archived).** The comparison (`docs/reports/stock/csi500-vs-csi1000-comparison-2026-11-22.md`, prereg `cabcf49a3c67`, 60 ledger rows) shows all four arms pass IC>0.03 / ICIR>0.3 but fail alpha>5% (α −3.75%…−5.37% vs executable), OOS Sharpe>0.5 (−0.32…−0.84), and folds≥5/7 (0/5); IS Sharpe ≈6–7 (severe overfit). Per the coexistence clause both indices fail ⇒ keep CSI500, archive the negative result; no universe switch (S1 not performed). Caveat: the vectorized simulator is not yet engine-reconciled (D10), so the verdict is provisional, but the alpha failure margin (needs +9% to pass) makes a flip unlikely. Refs R1 / CMP.

- **Fix: the CMP selection score aligns with the acceptance IC — P(UP)−P(DOWN), not raw P(UP) (P1 v3).** With the v2 holding simulator, the P(UP)-ranked top-N was anti-predictive: gross OOS ≈ −12%/yr (negative *before* cost) while the P(UP)−P(DOWN) rank IC was +0.047 — P(DOWN) carries the signal. `_up_prob` now returns `P(UP)−P(DOWN)` (the same score `_holdout_metrics` uses), and `up_threshold` moves to that score (0.0 = UP>DOWN). Corrected preregistration v3 (`...-2026-11-22-v3.md`, digest `cabcf49a3c67`, ledger id `fc2db8afbce2`; supersedes v2 `8a0dad13feec`; no valid result seen, S4/D11). The v2 CMP run is discarded and re-run. New score-alignment documented in the prereg amendment. Refs O4 / P1 / CMP.

- **Fix: the CMP simulator rebalances on the CORE_PROFILES holding period, not daily (P1 v2).** The v1 simulator rebalanced every session and applied the full round-trip cost daily (0.251%/day ≈ 63%/yr), over-applying cost ~holding-fold and driving OOS alpha to −20…−67%/yr while the gross strategy was +15.5%/yr. `simulate_topn_returns` gains `holding` (default 1 = prior per-day behavior); it now rebalances every `holding` sessions, pays ONE round-trip cost per period, and amortizes to a daily return. `holding` is declared per horizon (h3=5/h7=10/h30=20) in the corrected preregistration (`...-2026-11-22-v2.md`, digest `8a0dad13feec`, ledger id `08946fad08ea`; supersedes v1 `eabcd59d174e`; no valid result was seen before the correction, per S4/D11). The v1 CMP run is discarded and re-run. New holding-amortization test. Refs P1 / CMP.

- **Fix: the walk-forward provider builds the matrix at BOARD level (ST included) after B3 enabled ST.** `_create_feature_matrix` and `_label_records_for_training` gain a backward-compatible `st_layer=None` threaded to their union calls; `DBMatrixProvider` passes `st_layer=False` so the one board-level matrix includes ST rows and the `board_only`/`board_st` arms are meaningful row masks. Without this, B3's serving default (ex-board+ST) made the provider drop ST at build time, so the `board_only` arm silently lost its ST rows and the board_only-vs-board_st comparison was invalid (caught mid-CMP; the 5 already-run board_only cells' ledger rows were discarded, CMP restarted). Mutation/test: provider passes `st_layer=False` to both builders. Refs H2b / CMP.

- **Fix: the walk-forward runner resets the training frame index before fitting (H2b regression).** `run_cell` now passes `train_frame.reset_index()` to the fit core. `DBMatrixProvider.fold_frames` returns frames indexed by `(date, asset_id)`, but `_fit_lightgbm_horizon` (via `_purged_holdout_split`) reads `frame['date']`/`['label']`/`['fwd_return']` as columns — the indexed frame raised `KeyError: 'date'` on the first real CMP cell (the unit tests used a fake fit_fn that ignored columns, so they missed it). New regression test asserts the fit receives `date`/`label`/`fwd_return` as columns (mutation-proven: reverting the reset fails it). Found by the CMP smoke cell.

- **The ST layer is enabled (B3, plan D5/D6; the DR6 reconciliation gate passed).** `ST_LAYER_ENABLED = True` after the archived DR6 reconciliation (`docs/reports/stock/st-reconciliation-2026-11-20.md`): missing=0 (no blind spots), extra=113 fully explained (112 delisted 退 stocks per the D5 退市整理期 rule + 1 stale Asset.name whose namechange correctly shows current *ST). The serving default universe becomes ex-board + ex-ST. `ACTIVE_PIT_BENCHMARK_SPECS` gains the CSI1000 daily-maintenance spec so both indices maintain their ex-board+ST PIT benchmark (the `(None,None)` specs now derive `_EXBOARD_ST` via the enabled switch). Tests pinned to the st-off mechanism explicitly (mutation-proven: reverting the flip fails the provenance assertion). Full suite 1590 OK with ST on. The ex-board (st-off) series is historical from DR7 pass1 (frozen panel); DR7 pass2 builds the EXBOARD_ST series. Universe campaign card B3.

- **Backend test-discovery floor raised 1573 → 1586 for H2b.** Set from CI's own measured count: the H2b run (44737656582) reported `Ran 1590 tests in 107.224s`; 1590 − 4 = 1586 per the repo convention. Frontend floor unchanged (100). Merged after #218. Universe campaign floor PR.

- **The walk-forward harness completes its declared verdict schema (H2b, plan D7/D10/O3-O5).** `run_cell` now resolves per-horizon simulator params (manifest keyed "3"/"7"/"30" + "common" cost block; flat dict stays backward compatible — CORE_PROFILES base differs by horizon), computes IS-Sharpe from the train slice (sqrt(252)), and records the panel verdict metrics: alpha/beta vs official and executable benchmarks (OLS, annualized), Newey-West t on the per-date IC series (reusing `etf_rotation.verdict_stats.ic_stats`), folds beating the executable benchmark, and size beta. `_holdout_metrics` additionally exposes `per_date_ic` as a date-keyed dict (the form `ic_stats` consumes); existing keys unchanged. The simulator cost model adds the transfer fee (0.001%); the rate-based model deliberately omits the CNY-5 minimum commission (engine-level, captured by STK-10 + reconciliation). `DBMatrixProvider.benchmark_returns()` supplies official (index close) + executable (PIT daily_return) series; the command derives the executable benchmark code per arm and persists per-fold daily returns. The manifest `index_codes` are now gated. Mutation-proven: per-horizon resolution, index gating, alpha annualization, folds_beating. New tests across tests_walk_forward_runner / tests_holdout / tests_simulator. Universe campaign card H2b.

- **Backend test-discovery floor raised 1498 → 1573 for the Wave-2 H2 harness.** Set from CI's own measured count: the H2 run (44694141952) reported `Ran 1577 tests in 97.804s`, identical to the local --noinput suite; 1577 − 4 = 1573 per the repo convention (a floor above the real count breaks every CI run). The stale Wave-1 comment is kept and a Wave-2 measurement-source paragraph added. Frontend floor unchanged (100). Merged last in the wave, after #216. Universe campaign floor PR.

- **The walk-forward simulator is reconciled against the full engine without persisting (H2 part 9, plan D10).** New `apps/prediction/engine_reconciliation.py` compounds the simulator's daily returns to NAV, runs the injected engine collaborator inside `decision_replay.run_in_rolled_back_transaction` (every row the engine writes is discarded), aligns the two NAV series by date, and reports max/mean absolute difference with a 1bp tolerance and per-date breaches; a missing engine session is a coverage gap, never a silent pass. Named `engine_reconciliation` to leave the prediction-coverage `reconciliation` module untouched. Rollback mutation-proven (bypassing the rolled-back transaction persists the probe row and fails the test). 7 new tests in `apps/prediction/tests_engine_reconciliation.py`; apps.prediction 259 OK. The engine wiring runs `run_backtest` over sampled fold windows at STK-10/CMP time. Universe campaign card H2.

- **The stock walk-forward harness gains its orchestration core and command (H2 part 8, plan D7-D11).** `walk_forward_runner.run_cell` loops the expanding folds for one (arm, panel_start) cell: arm row-mask over the board-level matrix, per-fold pure H1 fit, OUT-OF-SAMPLE validation metrics (never the internal holdout), top-N simulator net value, and one append-only ledger row per horizon carrying the prereg digest; collaborators are injected so the orchestration is unit-tested without the DB build. `stock_matrix_provider.DBMatrixProvider` builds the matrix once via the production training functions (matrix + per-horizon labels + prices + aux frame) and slices purged fold frames. The `run_stock_walk_forward` command wires the real fit/predict/simulate/ledger, refuses a missing prereg / a panel-end drifting from the frozen manifest / an undeclared arm, and persists fold artifacts is_active=False (mutation-proven: flipping is_active fails the invariant test; disabling prereg gating fails 3 refusal tests). 22 new tests (runner 8, command 4, arm masks 10); apps.prediction 252 OK; commands.md regenerated. The campaign run itself stays gated on DR1-7 data and the signed P1 preregistration. Universe campaign card H2.

- **Universe arms are row masks over the board-level matrix (H2 part 7, plan D7).** New `apps/prediction/universe_arms.py` builds a parallel aux frame (`st_flag_asof` via the as-of ST intervals, `circ_mv_asof` via the latest FundamentalFactorSnapshot <= date) keyed by the matrix index — auxiliary columns only, never features (ST stays out of the model). `arm_row_mask` selects board_only (all rows) / board_st (drop as-of ST) / cap (drop the bottom 30% circ_mv per date, NaN fail-closed). The board_st and cap masks are equivalence-tested against `apply_universe_policy` rebuilds so the harness cannot drift from the serving filter; cap-direction mutation proven (2 tests fail when the sort flips). 10 new tests in `apps/prediction/tests_universe_arms.py`. Universe campaign card H2.

- **The LightGBM fit core is extracted as a pure function (H1, walk-forward foundation).** `_fit_lightgbm_horizon` performs the purged split, scaler fit, LightGBM training, calibration, and holdout metrics with zero database or disk writes, returning the full fit structure; `train_lightgbm_models` calls it and keeps all activation/registration side effects unchanged (behavior byte-identical, existing training tests pass). The walk-forward harness (H2) will call the core directly and persist fold artifacts with is_active=False. 3 new purity/structure tests in `apps/prediction/tests_fit_core.py`; apps.prediction 189 OK. Universe campaign card H1.

- **Backend test-discovery floor raised 1316 → 1498 for the Wave-1 universe campaign.** Measured from the local full suite (Ran 1500 tests, identical to CI's discovered count across prior campaigns) plus C2b's 2 command-flag tests = 1502, set to measured-minus-four per the repo convention. The stale 1306/1309 comment is replaced with the measurement source. Frontend floor unchanged (100). This is the last Wave-1 PR.

- **The standalone PIT benchmark build command accepts index / policy / code (C2b, #196).** `build_pit_union_benchmark` gains `--index-codes` / `--policy` / `--benchmark-code`, passed to `refresh_point_in_time_union_benchmark`, so DR7 can build each coexisting series explicitly (the daily loop already does via ACTIVE_PIT_BENCHMARK_SPECS). Defaults None keep the serving default. 2 new tests in `apps/markets/tests_pit_series.py` (flags reach refresh / defaults None); commands.md regenerated. Universe campaign card C2b.

- **The rebuild command exposes the universe policy, and the provenance reader surfaces it (B1b part 2b, #145/#197).** `rebuild_lightgbm_pipeline` gains `--universe-policy` / `--pit-index-codes` (comma-separated), passed to the trainer; defaults None keep the serving default. `_reference_metadata_subset` gains `pit_index_codes` / `pit_benchmark_code` (the policy/version keys were already present), completing the #145 reader/writer pair. The backfill commands deliberately get no flags: the batch helper already inherits the serving ex-board default, and the comparison arms hold RS/factors fixed-engine (plan D7). 4 new tests in `apps/prediction/tests_universe_flags.py` (flags reach trainer / defaults None / reader subset / non-dict empty). Universe campaign card B1b part 2b.

- **Training threads the universe policy and records universe provenance (B1b part 2 core, #145/#197).** `_create_feature_matrix`, `_label_records_for_training`, and `train_lightgbm_models` accept `universe_policy` / `pit_index_codes` and pass them through the PIT coverage check and the batch membership helper — the training path now honors the same executable-universe contract as serving and backtest. Every trained artifact's metadata (and, via the existing `**artifact_metadata` spread, the ModelVersion metadata) gains `effective_universe_policy`, `pit_index_codes`, `universe_version: v1`, and `pit_benchmark_code` — the writer side of the #145 provenance pair whose reader (`_reference_metadata_subset`) lands in part 2b alongside the rebuild/backfill command flags. Defaults are unchanged (None → serving default). The training-metadata test now asserts the four provenance fields, including the default ex-board benchmark code. apps.prediction suite: 182 OK. Universe campaign card B1b part 2.

- **The daily post-sync refresh maintains coexisting PIT benchmark series, and CSI1000 joins the official comparison specs (UNI-03, #196).** `ACTIVE_PIT_BENCHMARK_SPECS` drives `run_post_sync_universal_refresh`: the legacy full series (CSI500_PIT, research_full policy, historical continuity) and the serving-default executable series (CSI500_PIT_EXBOARD since B1) are each refreshed through `refresh_latest_point_in_time_union_benchmark` with their own policy and code — the per-series incremental seed (emit_seed_row=False) keeps each series' seed return intact. EXBOARD_ST joins the daily specs after B3 enables the ST layer; Wave 5 adjusts per the verdict. `BENCHMARK_SERIES_SPECS` gains 000852.SH (CSI 1000) so backtest comparison charts can show the official CSI1000 alongside CSI500. 4 new tests in `apps/markets/tests_pit_series.py`: full/default series coexist with independent constituent counts (2 vs 1 ex-board), per-series incremental seeding preserves the seed return, the daily loop refreshes every active spec, and the comparison specs include both indices. Mutation-proven: collapsing the loop to a single refresh fails the loop test. Universe campaign card C2.

- **Backtests accept a per-run universe policy and index codes (B1b part 1, #197/#145).** `parameters.universe_policy` (validated against VALID_POLICIES) and `parameters.pit_index_codes` (validated list) flow through the run cache into `_eligible_backtest_asset_ids` — the cache key includes both, so policies cannot cross-contaminate within a process — and into `effective_universe_tradeable_asset_ids`. `report.universe` records the resolved policy, index codes, and benchmark series code (`pit_benchmark_code_for`), the reader side of the #145 provenance pair. Default behavior is unchanged (None → the serving default policy). 5 new tests in `apps/backtest/tests_execution.py`: policy / index-codes validation, default excludes ChiNext, research_full includes it, and the cache key separates policies. Mutation-proven: dropping policy from the cache key fails the separation test. Training-side flags and artifact provenance writes follow in B1b part 2. Universe campaign card B1b.

- **As-of ST history from namechange: reconstruction, ingestion gate, reconciliation, daily refresh (STK-12, #198).** New `AssetNameChange` (raw changes) + `AssetSTInterval` (derived `[start, end)` intervals, markets/0017) and `apps/markets/st_history.py`: the transition state machine merges consecutive ST-state rows (ST / *ST / S*ST / SST / 从ST变为*ST / 撤消*ST并实行ST / 退市整理期 / 退$ names), closes intervals at the next non-ST row's start_date, leaves trailing spells open-ended; as-of resolution bisects interval starts per trading day (batch == single-day test-pinned). `sync_asset_namechanges` windows by ANNOUNCEMENT date (the API filters ann_date, measured W0-6; start_date is the as-of effective date), bisects full pages (7000 cap), raises on a single-day full page, and quarantines ann_date > start_date rows to a report — never stored (look-ahead gate). `reconcile_st_history` reports both diff directions between the reconstructed current-ST set and stock_basic names over the historical index union, exits non-zero on any diff, and writes the archived report that gates card B3 (ST_LAYER_ENABLED stays False until diff=0 or every diff explained, including the preregistered blind-spot sensitivity). The daily dispatcher gains a trailing-60-day namechange refresh + divergence check inside the existing beat task (no new beat row); divergences log a warning, never fail the dispatch. `universe_policy` now lazy-loads ST intervals when the layer is enabled. The derivation never reads listing_status / delist_date — delisted non-ST names keep their historical membership. 24 new tests in `apps/markets/tests_st_history.py`: transition matrix, as-of boundaries (start inclusive / end exclusive), batch equivalence, delisted-non-ST retention, idempotent rebuild, ingestion gate (lookahead / valid / unknown / missing), sync bisect + single-day raise, daily divergence + no-token noop. Mutation-proven: removing the quarantine gate fails the lookahead test. Universe campaign card B2.

- **Stock backtests gain a next-day-open execution model with limit-lock and suspension deferral (STK-05, #193).** Same-day-close fills were the only path, and limit-up/limit-down unfillability was unmodelled — both biases favor thin small caps (bias register D2/D3), so the CSI1000 comparison could not run without this. New run parameter `execution_model` (same_day_close default / next_day_open, serializer-validated and stamped into the report): under next_day_open, candidates rank at T's close and fill at T+1's open ± slippage; exits trigger at T's close and fill at T+1's open. Fills defer when the raw open sits at the board limit in the fill direction (exchange 0.01 half-up rounding on the RAW price, reconstructed as open × raw_close / close so the same-row adjustment factor cancels), when the asset is suspended (AssetSuspension), or when the bar is missing; entries drop after 3 retries, exits keep waiting (the engine never force-closes at a fabricated price). The as-of ST override (`limit_pct_for(is_st=...)`) is wired as a False placeholder until card B2 connects the ST intervals — main-board ST would narrow to 5%, ChiNext/STAR ST keep their board limit. Pending entries/exits persist through `runtime_state` (position spread carries pending_exit; pending_entries serialize Decimals to strings), so chunked runs resume identically — test-pinned at chunk_trading_days=1. New helpers: `_build_ohlcv_detail_map` (parallel to the scalar close map, legacy null raw_close yields None), `_session_fill_lock`, `_process_pending_fills`; deployable capital splits evenly across the entries filling a session (prereg-declared). The same_day_close path is byte-unchanged (existing suite pins it). 20 new tests in `apps/backtest/tests_execution.py`: as-of ST limit override / board precedence / new-listing free sessions, raw-open reconstruction / legacy nulls, execution_model validation, buy-at-next-open / limit-up deferral / limit-down exit deferral / suspension deferral / retry-drop / trigger-queues / same-day-still-immediate / open-queues / serialization roundtrips, plus engine-level next_day completion with fill_basis stamping and cross-chunk final-value invariance on the shared Phase15 fixture. Mutation-proven: removing the pending-exit trigger branch fails the trigger test. Universe campaign card A4.

- **The executable-universe policy lands at every PIT chokepoint, with ChiNext/STAR disabled by default (UNI-05 / STK-11, #197).** New `apps/markets/universe_policy.py`: `BOARD_TRADING_PERMISSIONS` (ChiNext / STAR / BSE all False — the main account has neither board permission; BSE measured zero constituents, disabled defensively, owner point O1), the independent `ST_LAYER_ENABLED` switch (False until the namechange reconciliation is archived, card B3), research presets (`research_full`, `research_cap`), and the single `apply_universe_policy` filter. The switch is a committed constant, not an env var: the v2 unlock is a dated PR after the 2027-07-01 UNI-V2A checkpoint (degraded ChiNext-only fallback if the STAR 500k threshold is unmet). Every `benchmarking.py` chokepoint — single-day, **batch** (`point_in_time_union_asset_ids_by_dates`, the training path that bypassed the single-day helpers), `effective_universe_*`, the PIT benchmark builder and both refresh paths — threads `policy` / `st_layer` / `policy_caches` through the same filter; coverage enforcement stays on raw membership (fail-closed unchanged). `required_pit_index_codes_for_date` gains per-index availability floors (000905.SH → 2010-01-01, 000852.SH → 2014-10-31, UNI-04) without touching `STOCK_TRAINING_START`; `pit_benchmark_code_for` derives the coexisting series codes (CSI500_PIT legacy full / _EXBOARD / _EXBOARD_ST / _EXBOARD_CAP, CSI1000 family). The filter never reads `listing_status` / `delist_date` — delisted non-ST names stay in the historical universe. Serving inherits the default (deploy = ex-board); caller-side overrides and provenance writes follow in card B1b. 13 new tests in `apps/markets/tests_universe_policy.py`: default-disable, research override, permission flip (v2 semantics), batch==single-day across a snapshot boundary under two policies, unknown policy / pre-enable ST / cap-without-mask fail-closed, ST exclusion with delisted-non-ST retention, coverage fail-closed, per-index floors, benchmark code scheme. Mutation-proven: removing the board filter branch fails the default-disable test. Universe campaign card B1 (core).

- **The stock training schema moves to v3: 33 features, and the macro join respects publication lags (STK-03 residual / STK-08, #195).** Measured audits (2026-11-20, campaign W0-4/W0-4b) drove three removals: `northbound_flow` is hardcoded 0.5 and its interaction `northbound_flow_x_mom_5d` was exactly `0.5 * mom_5d` (a linear redundancy, not an interaction); `yield_curve` cannot be computed live — the `yc_cb` entitlement has been lost since 2026-09 (#183) and stored yields stop at 2026-06-01. `macro_phase` **stays**: with the exact training filter (`context_key='current', is_active=True`) the panel carries 124 post-2016 rows across 4 phases, so it is not constant. The base selection is now the declarative `TRAINING_BASE_FEATURES_V3` tuple (30) plus 3 interactions = 33, and `engineered_feature_version` bumps to v3. The single-asset extractor deliberately keeps the legacy keys so the serving v2 fleet (36 features) sees the values it trained with until the Wave-5 retrain. STK-08 wiring: `_prepare_macro_dataframe` shifts the macro frame by the PMI release lag (1 day) and the context frame by the yield lag (2 days) before the backward as-of join, and single-asset inference filters snapshots/contexts by the same lags — the month-stamped mild look-ahead is gone from both paths (v2 artifacts see a ≤2-day month-boundary shift, recorded as a caveat). 7 new tests in `apps/prediction/tests_feature_schema_v3.py`: exact schema set, removed-name absence, interaction build on the v3 base, legacy extractor keys retained, version bump, and both lag shifts (plus empty-frame typing). Mutation-proven: re-adding northbound_flow to the base tuple fails the absence test. Universe campaign card A5; the exact 33-name list goes verbatim into the comparison preregistration.

- **CSI1000 (000852.SH) is accepted by the membership sync, and full pages can no longer truncate silently (UNI-01/02, #196).** `INDEX_CODE_SPECS` gains `000852.SH` (tag `CSI1000`); the default universe constants are unchanged (the switch is a later, verdict-gated card). `sync_index_constituent_universe` now fetches through `_fetch_index_weight_frames`: a response at the measured 7000-row `index_weight` cap bisects the window and re-fetches both halves until every piece is below the cap, and a single day still at the cap raises instead of syncing a partial month (the ETF-side `sync_index_weight` pattern, with the stock side's retry wrapper preserved). The stale "6000 rows" comment is corrected; CSI1000 gets a 5-day window override while the base `INDEX_WEIGHT_SYNC_WINDOW_DAYS` knob still governs CSI500 (kept patchable) — window size is a performance knob, with bisect as the correctness net. New read-only command `verify_index_membership_continuity` checks per-snapshot row-count bands (CSI1000 950–1050, CSI500 475–525) and calendar-month presence from each index's history floor (000852.SH → 2014-10, 000905.SH → 2009-12), exiting non-zero on any violation; bands apply per snapshot because recent months carry several. 9 new tests in `apps/markets/tests_index_sync.py`: acceptance, full-page bisect (3 calls, 2 frames), single-day-cap raise, below-cap passthrough, and the continuity analysis (missing month / thin snapshot / clean / multi-snapshot month). Mutation-proven: removing the bisect branch fails the bisect test. Universe campaign card C1.

- **Indicator storage: uniqueness moves off the jsonb payload, and the redundant indexes are gone (targets met: 51.2 GiB).** `analytics_technicalindicator` is **111 GiB of a 132.46 GiB database**, and **76 GiB of that is indexes against 35 GiB of heap**. Its `unique_together` included the `parameters` jsonb, and two writers put *computed outputs* into that payload — BBANDS (`upper/middle/lower`) and FIB_RET (`high/low/range/levels/close`) — so the `get_or_create` lookup key never matched the row it wrote: every run inserted, and the `if not created:` branch was **dead code**. Measured: one asset's 3,350 BBANDS rows carry **3,346 distinct parameter dicts averaging 110 B**, against 1 dict at 2–58 B for every other type; the live DQ report carries **602 spurious BBANDS `missing_pct=1.000000` gap rows** because the gate groups on the stored 6-key payload but expects the 3-key input. A canonical `param_key` (sorted `k=v` of inputs only) now carries uniqueness, `save()` derives it for all ten `get_or_create` writers, and both production `bulk_create` choke points set it explicitly. **Measured, not estimated:** heap bloat **2.00x** via `TABLESAMPLE SYSTEM(0.2)` (345,949 rows / 9,206 pages = 37.6 rows/page, `avg_data_bytes` 77.99 against a 108 B tuple ⇒ 75.6 rows/page ideal); exact row count **174,015,330** obtained as a backfill byproduct, so `reltuples` 179,093,920 was 2.9% high. `pg_database_size` **132.46 GiB → 78.2 GiB** so far, from dropping the OHLCV `(asset_id,date)` index that byte-duplicated its own unique constraint, two prefix-redundant FK indexes, the `indicator_type varchar_pattern_ops` index (zero `LIKE`/regex/`.extra()`/`RawSQL` consumers repo-wide), and the 40 GiB jsonb unique index. **Landed 2026-11-19 — the ≤66.23 GiB target is MET at 51.2 GiB.** The 174M-row backfill finished (`remaining_null=0`), after finding **87,422 rows still NULL on two assets (254, 486)** that the `--after-asset-id 668` resume had skipped and never revisited; both assets exist and their payloads are ordinary objects, so it was pure coverage, fixed with `--asset-id`. The duplicate-key check returned **0 groups**, scoped by proof rather than assumption: until 0015 dropped it, `UNIQUE(asset_id, indicator_type, timestamp, parameters)` already forbade collisions for every type whose payload holds only inputs, leaving BBANDS/FIB_RET (12.34 M rows) and `parameters IS NULL` (measured 0). Migrations **0016–0018 applied** in one run; the covering unique index took **~18 minutes**, not the hours the window was costed at. `VACUUM FULL` on the indicator table (48 min) plus the five never-manually-vacuumed tables took `pg_database_size` **83 GB → 55 GB = 51.2 GiB**, i.e. **132.46 GiB → 51.2 GiB (−58%)**. `VACUUM FULL` alone left `relallvisible = 0` with `Heap Fetches` equal to the row count — a plain `VACUUM (ANALYZE)` afterwards made it **100.00%** and `Heap Fetches: 0`. The round-2 A/B then ran under the only arm definition the repo has (`tmp/dq_run.sh`: A = `/tmp/baseline-indicator` at ff67842, B = main, same database) and returned **~1.0x on every registered arm** — DQ-6M 1.01x, DQ-2Y 0.998x, decision-day 0.98x — because `validate_data_quality.py` and `apps/backtest/tasks.py` are **byte-identical between the arms** and the decision-day path never calls `prime_indicator_candidates` (all three counters zero on every run). The 4.8x/2.4x the first runs showed was **cache warm-up**: the same baseline re-run warm fell from 182 s to 77 s. **The ≥2x per-phase criterion is therefore unmeasurable under that arm design, not failed by the change**, and that is recorded rather than papered over. Byte-identical equivalence was re-proven on the post-VACUUM database for both windows (`180b32d76bd30a1c`, `818b466caa2b0743`, four runs each). The schema-side evidence stands on its own: visibility map 100%, `Heap Fetches: 0`, the same full-table count 202 s → 78 s (2.6x), bounded index-only probes 21x/423x. Evidence: `docs/reports/indicator-storage-evidence-2026-11-18.md`. Read-path fixes that *are* landed and tested: `timestamp__date__lte` → a sargable `session_midnight` bound at the two `historical_features` sites (the ORM converts an aware datetime to the current timezone *before* taking its date, so a bare `.date()` is a day short for 16:00–24:00 UTC — a test at 15:30 UTC passed against that bug); implicit `Meta.ordering` removed, with an explicit order added to the screener's `macd_qs[:limit]` where losing it would select *different rows*, not just reorder them; and the trainer's eight projections now carry `param_key` instead of the jsonb so the read can be index-only, scoring from it while preserving the exact-match-beats-parameterless tie-break that `drop_duplicates(keep='last')` depends on. **Three plan premises were overturned by measurement and are recorded as retractions:** `NULLS NOT DISTINCT` made legitimate pre-backfill SMA/EMA rows conflict (six variants share one timestamp); a `NOT NULL` flip would make the pre-backfill state unconstructible in tests; and block-range chunking — chosen on EXPLAIN cost 6.4M vs 730M — measured **344 rows/s against 8,828** for asset-year chunks, because sequential heap reads scatter index inserts across assets while asset-year chunks keep one asset's index entries adjacent. **Index-write locality, not heap-read locality, is the bottleneck**, which is also why dropping the index responsible for 65% of physical reads bought only **1.16x**. An independent review caught two bugs the green suite missed: NULL keys scored as *parameterless* would let a wrong variant win the tie-break and silently corrupt features, and the timezone divergence above; both fixes are mutation-proven. Deployment order is a hard constraint — backfill → dedupe if any → writer fix → 0016 → 0017 — because the writer fix deployed early hits the still-live old constraint, and same-timestamp duplicates would make `get_or_create` raise `MultipleObjectsReturned`. **Uniqueness is absent between 0015 (applied) and 0016**, acceptable only with writers stopped. Full suite **1316 OK**. Backend discovery floor **1306 → 1316** (measured).

- **SMA-60 is computed and stored, the DQ variant key stops reading the computed outputs, and the dashboard stops losing SMA (campaign B).** Owner-approved output change; pre-registration `docs/reports/preregistration/technical-storage-campaign-b-2026-11-19.md`. (1) `SMA_PERIODS` gains 60. The historical catch-up uses two new options rather than the old delete-and-rewrite path: `--sma-periods` restricts which periods are built and `--insert-only` skips the per-chunk delete, letting the covering unique index turn already-stored rows into conflicts that `bulk_create(ignore_conflicts=True)` skips — `deleted_rows=0` for the whole run. Rewriting instead would have deleted and recomputed **~45 M** existing SMA rows for a **~7 M**-row addition; measured insert-only cost is **4.6 s per asset**. (2) `_write_technical_indicator_continuity_gaps` grouped stored rows by `(indicator_type, jsonb payload)`. BBANDS and FIB_RET keep their *computed outputs* in that payload, so a stored row can never equal the input-only expected payload and every expected date counted as missing — the source of the **602 BBANDS `missing_pct=1.000000`** rows. Grouping now uses `param_key` on both sides and the scan projects `param_key` instead of `parameters`, which also makes the prefetch index-only. The reconciliation audit (off by default) deliberately keeps the payload key: canonicalising it would fold multi-output indicator dict entries together. (3) The dashboard used `distinct('asset_id','indicator_type')`, which keeps ONE arbitrary SMA variant per session; when it was not 50 or 60 the `timeperiod not in {50,60}` gate dropped it and the board showed **no SMA at all**. `param_key` is now part of the `DISTINCT ON`, so each variant survives and the 50/60 preference can decide. Also fixed while making the suite deterministic: `_probe_lightgbm_gpu_predict_device` cached by `id(model)` for models without a `_handle`, and CPython reuses addresses after collection, so a dead model's verdict could be handed to an unrelated model — the CUDA-fallback test passed alone and failed in full-suite order. Handle-less models are no longer cached. **Measured:** the catch-up stored **6,134,680 SMA-60 rows** across 1,886 assets with **`deleted_rows=0`**, in 78 minutes; `param_key IS NULL` stayed **0**, the table went to **180,150,010** rows (174,015,330 + 6,134,680, matching the regenerated `metrics.md`), and `pg_database_size` 55 → **59 GB = 54.9 GiB**, still under the 66.23 GiB target. The declarative diff against the pre-change DQ code leaves **19 of 23 CSVs byte-identical**, and the continuity report changes in exactly the predicted way: **551 `missing_pct=1.000000` BBANDS rows removed** (the pre-registration predicted 602) and **499 BBANDS rows added carrying real partial gaps** (2.5–66.7%) that the all-or-nothing false alert had been hiding — e.g. `000009.SZ` is now correctly shown as 118 of 121 dates with 3 missing at 2026-11-04..06 — a net −52 detail rows, matching `detail_rows_written` 19,974 → 19,922. Speed is real but **short of the 2.0x bar and recorded as such**: warm medians `per_asset_prefetch` **15.664 → 10.528 s (1.49x)** and `per_asset_scans` **27.292 → 15.398 s (1.77x)**, with the untouched `null_field_scans` control steady at 2.704 → 2.811 s (0.96x) and same-arm repeats within 0.6%. The residual is dominated by moving ~2.5 M rows over the LAN link, which an index-only read cannot remove.

- **Scheduled, bounded suspension range backfill (#140).** The daily dispatcher writes only TODAY's suspensions for the CSI500 union, and the catch-up path replays gap windows event-driven from a watermark with a 1-day grace — neither guarantees that a window never detected as a gap gets walked. `sync_asset_suspensions_weekly` re-walks a **trailing 90-day range, whole market, idempotently**, every Sunday 03:00 Asia/Shanghai. 90 days is ~2 of the 60-day sync windows, i.e. a handful of paginated `suspend_d` calls — two orders of magnitude below `CATCHUP_MAX_CALLS_PER_RUN=200`. It uses its **own** PeriodicTask name and does not touch the dispatcher's watermark, so the event-driven path keeps its grace semantics. Seeded by markets `0015` (reversible; `DatabaseScheduler` dispatches from PeriodicTask rows, so a settings entry alone schedules nothing), with the pinned UTC beat baseline updated deliberately (Sat 19:00Z == Sun 03:00 CST). The `list_date` half of #140 needs no new code: the writer already exists and updates existing rows (`sync_index_constituent_universe`), it is simply universe-scoped, and `max(list_date)=2026-01-29` means no new listing has entered CSI500 since — not a dead writer. 4 new tests; full suite 1220 OK; floor 1179 → 1220.
- **The production lockfile pair is gone and the remaining lockfiles are compiled for the interpreter CI actually uses (#149).** `requirements/production.in`/`.txt` were installed nowhere — CI and the only Docker image both install `local.txt`, and no process invokes an ASGI/WSGI server (`config/asgi.py` defines a Channels app; nothing serves it, the only start path is `manage.py runserver`). So the `gunicorn`/`uvicorn` version divergence against mlflow's transitive pins was cosmetic, and the `daphne==4.1.2` pin described a deployment that does not happen; both go with the files. `production` is dropped from the checker's `PAIRS` and from `setup-python`'s `cache-dependency-path` in the same commit, because the checker iterates `PAIRS` and reports a missing side while `setup-python` fails outright on a listed path that does not exist. The live risk was the other half of the issue: the lockfiles were resolved on Python 3.12 while `ci.yml` sets `python-version: "3.14"`. Recompiled `base` and `local` for 3.14 — with **`uv pip compile`**, after a `pip-compile --generate-hashes` run for this same graph wedged on a stalled TLS read to the mirror CDN: **0.09 s of CPU in 70 minutes**, sleeping in `poll` on one ESTAB socket while the mirror answered a fresh request in 0.13 s. It was not backtracking and was never going to finish; uv resolved the same graph in 55 s. The pin-drift gate reports **zero movement** in `torch`, `mlflow`, `akshare`, `lightgbm`, `channels` and every `nvidia-*`, and no `daphne` re-addition. Verified on the target interpreter rather than the dev one: a fresh 3.14 venv installs `local.txt` under `--require-hashes`, `torch 2.12.0+cu130` reports `cuda_available True`, and the full suite passes there. New `scripts/check_pin_drift.py` (with `--self-test`, whose controls inject a torch move, an `nvidia-*` removal, a `daphne` re-addition and a wrong-version header and require each to be caught) and `docs/how-to/recompile-requirements.md`, which did not exist — there was no recompile runbook at all.
- **`windows_gpu` inference backend renamed to `cuda`, with no alias, and `used_gpu` now reaches the report (#150).** The owner chose a hard rename, so persisted `BacktestRun.parameters` are migrated by a reversible data migration (backtest `0005`) — `rerun_backtests_for_comparison` deep-copies parameters, and an unmigrated row would carry a value the serializer now rejects. Gitignored local report artifacts are deliberately not rewritten; the docs state that pre-rename artifacts carry the legacy string and are not directly replayable. **The probe already returned `used_gpu`/`gpu_device_type` and the caller discarded them**, so a run could report `cuda` while every prediction ran on CPU. Both fields now flow through the runtime-metric whitelist, defaults, serialize/deserialize, the matrix cache and the report, and the manifest stamps the requested backend alongside what actually ran. **Honest semantics:** the hashed `torch` closure is CUDA-flavoured and `torch.cuda.is_available()` is True on this WSL2 host, so torch/LSTM can use the GPU; but the LightGBM wheel ships no GPU device (`device=gpu` errors, `docs/reference/ml-runtime.md`), so the LightGBM probe fails and falls back to CPU — the report now shows `used_gpu=False` rather than hiding it. The stale "CPU-only torch on both platforms" claims in `backfill.md` and `local-setup.md` are corrected. 8 new tests; the rename touched 39 occurrences across 7 files.
- **ETF rotation verdict changes statistic, and the pre-registered grid can run again (#136).** Two things landed together. (1) **Reproducibility fix:** `measure_etf_rotation_sensitivity` never passed `allow_pre_contract_history`, so `enforce_date_contract` raised `ContractBoundaryError` for all three pre-registered starts (2016-01-29 / 2017-01-03 / 2018-01-02, all before `ETF_BACKTEST_START = 2021-01-13`) — the grid could not run at all. The override is now passed and a test drives the command with the engine call mocked to assert it reaches every cell, plus a test proving the contract really raises without it. Every cell is declared research-only pre-contract history. (2) **The verdict statistic:** the old verdict was a median of six block Sharpes, whose within-start sd is ~1.006 (SE ~0.411, worse for a median) — unable to resolve the 0.1–0.5 effects being chased, and unfixable by re-layout because `WALK_FORWARD_MIN_FOLD_REBALANCES = 20` would need ~500 rebalance events for 25 blocks while a panel holds ~210. `apps/etf_rotation/verdict_stats.py` ports the stock-side pattern (`tasks_lightgbm._holdout_metrics`) onto the `per_date_ic` that `rank_ic.block_rank_ic` already returns: ICIR, naive t, and a **Newey-West t with `NW_LAG = 20`** frozen as a module constant (20-session labels ⇒ MA(19) overlap; the √20 threshold-inflation alternative was rejected in the pre-registration). Primary criterion is **REJECT-not-select** (`NW t >= 2.0` and mean IC > 0). A **secondary Sharpe gate** requires point estimate > 0 and 95% CI lower bound > 0, with each block's SE computed from **session-level equity returns** (Lo 2002 + the same Bartlett autocorrelation inflation) — deliberately not the block median. `per_date_ic` and `sharpe_se` are now persisted per block so a verdict can be re-derived without spending the panel again. Paired arm-minus-baseline IC differences on shared blocks/dates (legitimate because `panel_tail_days` does not change the purge) and DerSimonian-Laird random-effects pooling across starts report **tau² and I²**, with the frozen caveat that pooling cannot manufacture independence when tau² dominates. The 36 existing block-median ledger rows are **demoted to a robustness view and lose adjudication authority**; the append-only ledger is untouched. P35 stays no-go; P38 becomes adjudicable rather than permanently closed. Write-once pre-registration: `docs/reports/preregistration/etf-icir-verdict-2026-11-18.md`. A degenerate-dispersion guard (`MIN_DISPERSION`) was added after a test caught a constant-growth equity curve producing a Sharpe of ~1e13 and an SE of ~1e11 from float rounding. 20 new tests; backend discovery floor raised 1179 → 1236 (measured).
- **`MacroSnapshot.dxy` renamed to `fxcm_usdollar` (#154).** The column holds the Dow Jones FXCM Dollar Index Basket (TuShare `USDOLLAR.FXCM`, legacy code `USDOLLAR`), never the ICE DXY: its 202 monthly values span 93.53–134.095 while the ICE DXY traded roughly 79–110 over the same years. The old name had already propagated into the regime feature `dxy_trend_3m` and the DQ field list, so documenting the mismatch in `help_text` alone would have let the lie keep breeding. `RenameField` (macro `0005`) moves the column; a reversible data migration (`0006`) rewrites the persisted JSON keys a column rename cannot reach — `metadata.fx_quote_sources`, `fx_sources`, `field_sources`, `errors`, and the `dxy_<code>` / `dxy_error` forms — applied to **190 rows**. The feature-schema hash is unchanged: `dxy_trend_3m` was computed per call, never stored, and explicitly barred from `FEATURE_COLUMNS`. **Deploy note:** `MACRO_RELEASE_LAG_DAYS` is read with `env.json`, which REPLACES the default dict rather than merging, and `release_lag_days()` falls back to a conservative 35 days for an unknown field — so a `.env` still carrying the old `dxy` key silently over-lags the renamed series. `MacroConfig.ready()` now warns when it sees the legacy key, and `.env.example` changed in the same commit. The frontend has zero consumers of the field, so this is not a UI-breaking change. Generated `env.md` / `metrics.md` regenerated; the latter is pinned by `tests_generated_sheets`.

- **The backtest engine reads a day's indicator candidates in one query per signature (#139).** Measured on run 1468, which died at `SoftTimeLimitExceeded` after 1,805.77 s: its window is **58 trading sessions** (not the 28 recorded in the backlog), so 31.1 s/day, and one cold candidate day is 20.72 s over **5,490 queries** — 11 per asset, of which 2,994 hit `analytics_technicalindicator`. `_build_heuristic_prediction_map` now calls `prime_indicator_candidates()` before the asset loop, issuing one `ArraySubquery`/`OuterRef` query per read signature (RSI/14, MOM_5D/5, BBANDS/20, SMA/60, SMA/50 — the last three come from `odds.py:99-101`, the *decision* path, which is why tracing only through `_feature_snapshot` saw just two). Chosen over a `ROW_NUMBER()` window because the window makes Postgres read every row below the bound and discard all but 12, while the current query descends the index and stops. **Queries per candidate day: 5,490 → 3,001.** Equivalence was proven, not assumed: the candidate payload hash for 2026-11-06 is `067fd96138d90882` both before and after this change, 2026-11-05 hashes `4ca3472d2df0f4ec` with the prefetch off and on in the same process, and **2,495 ordered-id comparisons across every eligible asset and signature matched exactly** (`fallback=0`). Ordered ids, not row counts — a hand-written JSONB predicate that only tests key presence was measured returning the same *count* with different *contents*, which is how an equivalence check can pass for the wrong reason, so the priming builds its queryset through the same `_indicator_candidate_queryset()` the single-asset path uses rather than restating it in SQL. Timing over three adjacent cold pairs: **-4.21 s, -4.63 s, -0.69 s** per day (16.4–25.9 s primed vs 20.9–26.6 s unprimed); same-day cold/cold is not obtainable without restarting Postgres, since whichever side runs second is server-side warm. That mean of ~3.1 s/day projects a 1468-shaped run from 1,806 s to ~1,626 s — inside the limit with ~10% headroom, not the order of magnitude the plan assumed, because these queries cost ~1.7 ms each rather than the ~99 ms the DQ profile implied. The remaining ~3,000 queries/day (OHLCV recent-rows, factors, calendar staleness) are untouched and are now the majority of the day. `INDICATOR_PREFETCH_STATS` counts installed / cache-hit / fallback so a prefetch that silently covers nothing is visible; an unprimed asset falls back to the old read rather than returning less. 296 tests across `apps.prediction`, `apps.backtest` and `apps.analytics` pass, and the 12 new prefetch tests are mutation-checked — dropping the JSONField value predicate fails 3 of them. Every measurement here ran with autocommit off, because the decision path reaches `_backfill_prediction_trade_decision` and a "read-only" probe of it is not read-only.
- **The data-quality gate's per-asset phase reads in bulk (#138).** Measured on `2026-05-01 .. 2026-11-06 --effective-universe-only`: `per_asset_scans` was **149.0 s of a 165 s run** — 90% of the gate, not the "at most half" the triage note assumed, because each of ~500 assets paid ten separate round trips over the WSL2↔NAS link. The loop now receives a chunked prefetch: 8 queries per 25-asset chunk replace ~10 per asset, and `per_asset_scans` drops to **34.1 s** (phase total 160.5 s → 38.4 s). Each asset's own `min_date`/`max_date` bounds are applied in Python to the prefetched rows, so the detail output is unchanged: **all 23 CSVs byte-identical** (`critical_issues=16`, `detail_rows_written=19987`, `detail_rows_dropped=0` before and after), which is the gate this kind of rewrite is checked against rather than the speed number. `TechnicalIndicator` is windowed on `timestamp__date`, and the whole-margin-history read stays window-independent. Chunked rather than one dict for the universe because the widest read is assets × sessions × indicator variants — the 22.9 GB failure mode `tasks_lightgbm.py:_query_frame` records.
- **The gate's bulk prefetch stopped carrying a column it never read (#138).** Replaying three SELECT shapes over the same rows at `2024-11-13 .. 2026-11-12 --effective-universe-only` — one query per asset, one bulk query per chunk, and the bulk query minus the raw `timestamp` — gave **8,994,707 identical rows** at **58.4 s / 66.4 s / 61.0 s**. The bulk read's own penalty is +8.0 s and **5.4 s of it is that one column** (~0.6 µs/row), which no consumer needed: `_write_technical_indicator_continuity_gaps` reads `timestamp__date` only. Dropping it is safe because `session_midnight` bounds and the `__date` lookup both resolve through `TIME_ZONE`, and `TechnicalWindowAxisTests` now computes the window both ways on instants at either side of a day boundary — mutation-checked, since re-adding the column or shortening the bound fails 1 and 2 tests respectively. This is also what attributes the two-year penalty: retention sizing and date-span over-fetch were each measured and refuted, and the population figure is corrected — the gate iterates the **687** assets in the point-in-time union, not 1,780, so its two-year technical read is ~9.0 M rows, not the 23,750,917 counted over all assets. Confirmed end to end: an isolated two-year `old` vs `new` A/B afterwards gave `per_asset_scans` **105.05 s → 115.67 s**, so the penalty went from ~+23 s to **~+10.6 s** — a ~12.6 s recovery against a 5.4 s prediction, with all 23 CSVs byte-identical again (`critical_issues=40`, `detail_rows_written=22737`). Two caveats are now on the record: the in-situ recovery exceeded the replay, whose mechanism (lower allocation pressure) is inferred and unmeasured, that the residual is **not** in the reads (a per-read replay put the shipped bulk prefetch at 67.18 s against 74.03 s for the per-asset queries it replaced — bulk is 6.85 s cheaper — and the three remaining candidates each measured too small: other seven reads 11.2 s with technical alone 56.0 s = 84% of read time, `values_list` tuples instead of per-row dicts 0.23 s, the per-asset `scans[...] =` block 0.88 s), and that replaying again could not find more, because the same shape measured twice came out 67.18 s and 72.82 s — a ~6 s noise floor the same order as the residual, so the next step is repeated in-process runs of the real phase; and `default_bucket_scans` — code neither side touches — has been observed at 206.7, 217.3, 326.6 and 387.3 s, a spread larger than the effect itself, so wall time cannot carry a claim here.

#### Fixed:

- **Backtests and daily inference now fill missing features identically, and a schema mismatch raises (STK-07 / #146).** All three active artifacts are `native_nan`, but the backtest's serial and batched LightGBM paths hardcoded `features_dict.get(name, 0.0)` and called the extractor with no strategy (legacy neutral-fill default) — a train/serve divergence under every backtest number. The daily precedence (on-disk artifact metadata → DB artifact metadata → legacy) is extracted into `_resolve_missing_value_strategy`, the backtest runtime resolves and carries it, and both backtest paths pass it to the extractor and assemble rows through the same `_resolve_prediction_feature_value` the daily path uses. Under `native_nan`, a feature listed in the artifact's `feature_names` that the extractor does not produce (and no legacy alias maps) now **raises naming the column** instead of neutral-filling; legacy artifacts keep the zero-fill. Training persists `feature_schema` (names / dtype / schema_version) in the artifact metadata alongside the existing size field. 10 new tests in `apps/backtest/tests_fill_consistency.py` (precedence ×3, runtime carriage, serial NaN preservation / legacy zero-fill / mismatch raise / strategy passthrough, batched NaN / zero-fill) plus a schema-persistence assertion in the existing training-metadata test. Mutation-proven: reverting the serial assembly to `.get(name, 0.0)` fails the NaN test; removing the strict raise fails the mismatch test. Universe campaign card A3.

- **models.md surfaces the holdout provenance, and ModelVersion.metrics carries it (#144 residual).** The generated model sheet rendered only an Accuracy column, so the purged-holdout readings the active fleet already carries (`evaluation_mode`, `rank_ic`, `rank_ic_tstat`, `icir`, `holdout_start` in `metrics_json`) were invisible to a reader of the sheet. The active-artifact table gains Eval mode / Rank IC / IC t-stat / ICIR / Holdout start columns; the ModelVersion registry gains Eval mode / Rank IC / IC t / Holdout start. The training call site now writes `holdout_start` and `purge_sessions` into `ModelVersion.metrics` as well (the artifact already had them), closing the provenance gap the 2026-11-19 issue audit measured. 4 new tests (`apps/core/tests_models_sheet.py` renders both tables and the absent-field dash; `apps/prediction/tests_holdout_provenance.py` pins the register preserving the fields). Mutation-proven: removing the artifact Eval mode cell fails the render test. `models.md` regenerated from the live registry. Universe campaign card A6.

- **The LightGBM artifact registry now carries the activation guard (STK-06, #194).** `LightGBMModelArtifact` is the per-horizon deployment authority the 02:30 beat actually loads, but it had no `save()` override: the plausible-metric bounds and the ARCHIVED-cannot-be-active rule lived only on `ModelVersion`. The artifact `save()` now mirrors `ModelVersion.save` — `is_active=True` on an ARCHIVED row raises, and any active write passes `validate_activation_metrics(metrics_json)` (accuracy <= 0.75, IC <= 0.30). Bypass audit: the only artifact write path is the training `update_or_create` (which calls `save()`); the queryset `.update(is_active=False)` calls are deactivations, the safe direction. 9 new tests in `apps/prediction/tests_artifact_guard.py`: archived refusal, implausible accuracy / rank_ic refusal, plausible activation, inactive rows skip validation, `update_or_create` activation guarded, and the backtest loader's fail-closed selection pinned (no artifact / archived-only raise, active READY selected). Mutation-proven: deleting the `save()` override fails the guard tests. Full `apps.prediction` suite 163 OK. Universe campaign card A2.

- **Stock backtests now enforce the date contract (STK-04, #192).** `STOCK_BACKTEST_START = 2018-01-02` was display-only: the serializer's `validate()` checked just `start_date <= end_date`, and the four backtest commands create `BacktestRun` rows directly, bypassing the serializer entirely — a stock strategy could be backtested on its own training window and the system would not stop it. Two guards now: `BacktestRunSerializer.validate()` calls `enforce_date_contract(asset_class=stocks, stage=backtest)` and maps `ContractBoundaryError` to a `start_date` validation error; the `run_backtest` task entry enforces the same contract before any chunk executes (covering every command-driven run and every resume), marking the run `FAILED` with the contract message rather than silently widening. The research override is a recorded boolean `parameters.allow_pre_contract_history` (validated, never silent), exposed as `--allow-pre-contract-history` on `run_core_backtest_matrix`, `run_validation_backtests`, `run_reference_benchmark_suite` (forwarded) and `rerun_backtests_for_comparison` (also inherited from the source run's parameters); the commands fail fast before creating any rows. 9 new tests in `apps/backtest/tests_date_contract.py`: serializer rejection / boundary acceptance / override recorded / non-boolean override refused, task-entry refusal (no trades written) / override and boundary runs proven past the guard via a sentinel, and command fail-fast (zero rows) / override flag recorded. Mutation-proven: deleting the task guard fails the refusal test. Full `apps.backtest` suite 96 OK, `apps.core.tests_date_contract` 24 OK. Universe campaign card A1; blocks the comparison verdict until landed (spec Gate A).

- **The ETF daily IC series is now actually daily, and the RULE baseline has one (#136).** `rank_ic.block_rank_ic` joined scores to labels on `ts_code` alone over a multi-date block. Both sides carry one row per `(date, ts_code)` — the predictor contract returns only `ts_code`/`score`, so the date was discarded before the join — which made it many-to-many across dates: every label row matched every date's score for that code, and the per-date Spearman then correlated one day's labels against the whole block's pooled scores. Demonstrated on synthetic data with a scorer that is **perfect on each date**: it measured **0.813 instead of 1.0**, with the sample inflated by the number of dates in the block (3 dates → 3×, so a ~250-session CPCV block inflates ~250×). Every existing test used a single-date block, where the join is accidentally correct, which is why this survived. The fix reattaches the date positionally — gated on an assertion that the predictor returned one row per input snapshot in the input's order, so a scorer that drops or reorders rows fails loudly instead of mis-aligning — and joins on `['date', 'ts_code']`. Second defect: the RULE arm set `predictor = None`, so its `per_date_ic` was empty, the primary criterion was unevaluable for the baseline, and the pre-registered arm-minus-baseline paired leg returned `shared_dates=0` for **every** arm. `rotation_engine.rule_predictor` now exposes the engine's own ranking: it calls `_rule_scores` **per date** (a percentile over a pooled frame is not the cross-section the engine ranks) and restores the rows `_rule_scores` drops for missing inputs as NaN to keep the row-aligned contract. `predictors={}` is unchanged, so **selection, sizing and execution are untouched** — this measures the baseline, it does not add a model to it. 13 new tests, both mutation-proven: restoring the `ts_code`-only join fails the perfect-scorer test, and pooling the RULE scorer across dates fails the per-date test. A new write-once pre-registration (`etf-icir-verdict-2026-11-18-rev2.md`) supersedes revision 1 **without editing it**, and discloses that one baseline cell (`rule@2016-01-29`, ledger row `d7ea558b0022`) was measured under digest `4af198d46063` before the fix — a plumbing smoke, not an arm comparison; no candidate arm has been measured under either revision. Frozen constants, criteria and the 9-cell grid are unchanged, and the owner confirmed the session-level Sharpe SE sampling unit. The 36 historical ledger rows were already demoted to a robustness view; that demotion now explicitly covers their `mean_ic` too, since it came through the same join. The ledger stays append-only and unedited.
- **`build_metrics` no longer drops a table's field coverage when the schema moved (#143).** The field-coverage loop caught `OperationalError` and `ProgrammingError` together and `continue`d — but those mean opposite things. A link fault on a hundred-million-row scan is worth retrying; a missing column means the sheet silently loses that table while the command still exits 0, and `--check` deliberately skips `metrics.md` without a database, so nothing compared the shrunk sheet to the schema. Link faults now go through the existing `_query_with_reconnect` retry, and a schema fault raises `CommandError` naming the table and the column. Four tests pin both halves, including the retry-recovery path; reverting the raise to a silent `return None` fails one of them, which is what makes the gate real rather than decorative.
- **The nightly pipeline's idle-link Redis resets stopped (#129).** A0 classified 10 post-deploy `ConnectionResetError` failures onto the **Django cache** (`catch_up_missed_runs`, `prewarm_dashboard_stocks_cache`) — not the broker or #50's result backend, both already hardened and showing zero. `CACHES['default']` had no `OPTIONS`, so its client never health-checked an idle connection; it now mirrors the broker (`health_check_interval=25`, `socket_keepalive`, `socket_connect_timeout=10`, `socket_timeout=30`, `retry_on_timeout`). Verified after the fleet restart: **0** cache resets over 3 hourly catch-up ticks.
- **`compute_etf_features_daily` stopped raising `NameError` (#130).** `ETFFeatureSnapshot` was missing from the `.models` import; a regression test exercises the exact failing return line.
- **Immortal `RUNNING` backtest rows are now sweepable (#131).** The orphan exemption granted immunity whenever a report merely *contained* a progress key, so two rows sat `RUNNING` for 171 days with no way to clear them. It now requires *fresh* progress (`BACKTEST_STALE_PROGRESS_MAX_AGE_SECONDS`, default 24h) — above the legitimate 2-hour chunked-continuation case, below the multi-day corpses.
- **`export_documentation_facts --check` prints its drift verdict last (#133).** stdout is block-buffered when redirected while the `CommandError` goes to stderr, so the verdict appeared above the per-sheet lines and `tail` read as clean. stdout is now flushed before raising.
- **`macro_eventimpactstat` removed (#132).** No production writer, and the news/policy feeder was deleted with #52; the model, endpoint, serializer, admin, URL and tests are gone (migration `macro/0004`). Alerts and screener stay, documented as user-provisioned.

Backend discovery floor **1175 → 1179** for the tests these add.

#### Removed:

- **News and sentiment module decommissioned (#52; #110-#119).** The `major_news` entitlement lapsed on 2026-06-13 and the hourly historical walk raised 24 times a day from then on. Measured before deletion: the per-asset feature it fed was non-zero on **151 of 181,130** `ASSET_7D` rows (0.083%) across **51 of 1,787** assets, and `FactorScore.sentiment_score` held exactly one distinct value (`0.500000`) on all 2,043,000 rows while `sentiment_weight` held `0.0000` -- a constant at the neutral midpoint, which is why an audit phrased as "is this populated" could never have flagged it. Gone: the module, its three tables (176,098 articles / 6,708,181 scores / 654 concept rows), both `FactorScore` columns, three LightGBM features, the heuristic's `sentiment_signal` term, the API endpoints, the dashboard surfaces, and the `jieba` dependency. The corpus was cold-backed up and the restore verified against pre-deletion counts first. Retrained 3/7/30 without the features: 30d `rank_ic` 0.0559 / t 3.96 against 0.0495 / t 3.58 with them, so no measurable skill was lost. #118 closed a gap the deletion itself left -- removing `CELERY_BEAT_SCHEDULE` entries does not stop beat, because `DatabaseScheduler` dispatches from `PeriodicTask` rows and `update_from_dict` never prunes -- now pruned by data migration and gated by a new `core.E002` system check.

#### Fixed:

- **The incremental PIT benchmark refresh no longer destroys the previous session's
  return.** `refresh_latest_point_in_time_union_benchmark` seeded the range builder from
  the previous stored row, so that row was re-emitted as the range's index-0 seed and
  upserted with `daily_return=0` while its nav was left untouched — and never revisited.
  Measured on the live series: 2026-11-02 holds nav 820833.13 against a 799248.52
  predecessor with a zero return, and it is the only row in 4,089 whose return disagrees
  with `nav/lag(nav)-1`. `build_point_in_time_union_benchmark_rows` now takes
  `emit_seed_row`; the incremental branch passes `False` while the seed date stays in
  `trading_dates` as the price/nav anchor. Whole-range builds keep their legitimate
  zero-return first row. Tests snapshot the seed row and assert both fields survive,
  plus a chain-invariant test over successive refreshes.
- **The sentiment lexicon fires on Chinese instead of scoring everything zero.** Every row
  in `sentiment_sentimentscore` was exactly `0.000000` — 6,349,798 ASSET_7D, 168,460 ARTICLE
  and 4,012 MARKET_7D, one distinct value across 6,522,270 rows. `_tokenize`'s fallback
  character class was double-escaped (`r'[\\w\\u4e00-\\u9fff]+'`), which matches a literal
  backslash, `w`, `u` and an ASCII range — and no Chinese at all. `jieba` is not declared in
  requirements and not installed, so that fallback was the only path in every environment
  including CI. Chinese text tokenized to `[]` and `_score_text` returned its empty-text
  signature; 74,139 ARTICLE rows still carry it. The class is corrected and CJK lexicon terms
  are counted as substrings, the way `_infer_concepts` already matches `CONCEPT_KEYWORDS`,
  so the existing vocabulary (增长/利好/亏损/利空) works without segmentation. ASCII terms stay
  token-equality so `buy` does not match inside `buyer`. A positive sample now scores +1 and
  a negative one −1. The module docstring no longer rationalises the defect as
  "neutral-heavy because the lexicon does not match", and a missing `jieba` logs a warning
  instead of degrading silently. **The stored scores still need a recompute** before the
  three sentiment-derived LightGBM features carry information.
- **`FactorScore.sentiment_score` being a constant 0.5 was a symptom, not the bug.** All
  2,043,000 COMPOSITE rows carry `metadata.source='phase11_scoring_with_sentiment'` — the
  daily path, whose sentiment link has worked since v0.1.12 — and 0.5 is arithmetically
  correct as `(0 + 1) / 2`. The earlier diagnosis blaming the historical fast path was wrong.
- **The ensemble basis is now bounded, and an ARCHIVED version cannot be active.**
  `ACCURACY_KEYS` covered only per-model names, so `lightgbm_accuracy`, `heuristic_accuracy`
  and `lstm_accuracy` reached both `EnsembleWeightSnapshot.basis_metrics` and the ENSEMBLE
  `ModelVersion` unguarded — snapshot id 1 carried `lightgbm_accuracy=0.916278`. The snapshot
  was also written *before* the ModelVersion, so a refused basis still left the leaked value
  behind. The basis is validated once before either write and the same dict feeds both.
  `ModelVersion.save` no longer exempts ARCHIVED rows from validation; it refuses
  `is_active=True` on them outright. Verified against the live registry: no active version
  violates the widened bound.
- **`catch_up --as-of` is parsed, and catch-up no longer repairs a session that has not
  closed.** The flag was forwarded as a raw string, survived `as_of or session_today()`
  because a non-empty string is truthy, and raised `TypeError` at `as_of - timedelta` before
  any detector ran; no test went through the command. Separately, `session_today()` names the
  in-progress session from 08:00 Beijing, so the hourly `:25` tick spent TuShare quota
  repairing a date that cannot have a bar yet and wrote a permanent `FAILED`/`PROVIDER_GAP`
  row each time. `apps/core/timez.session_has_closed` now guards the **repair** path and
  narrows the gap, so a real multi-day hole with today appended still repairs the real days;
  a gap of only today records deduped `SKIPPED`. `as_of` deliberately stays on
  `session_today()` — switching to `timezone.localdate()` would widen the exposure from ~7h
  to ~15h per day while looking more correct, and a test pins both windows hour by hour.

#### Changed:

- **The 250-session minimum training window and the ETF max-position count each have one
  source.** The window was seven duplicated literals, and `ETF_BACKTEST_START` is derived
  from it, so moving one copy silently broke the contract's coherence. It is now
  `MIN_TRAIN_SESSIONS` in `apps/core/date_contract.py`; `ETF_MIN_TRAIN_DAYS` is deleted rather
  than added to settings, because an env var could move the fold arithmetic away from the
  committed boundary without a reviewable change to that file. `WALK_FORWARD_MIN_TRAIN_SESSIONS`
  is gone, so `/data-limits` no longer imports a management command to read a constant; the
  `expanding_folds` signature row remains as a divergence cross-check.
  `train_lightgbm` read `ETF_ROTATION_MAX_POSITIONS`, which no settings module defines, and
  kept a fallback of 5 while `train_lstm` read the configured 3 — two serving models of one
  strategy sized different portfolios, invalidating every comparison between them. Both now
  read `ETF_MAX_POSITIONS` with the same fallback of 3. `/data-limits` reports one resolved
  value instead of a conflict pair; the frontend card, DTO and both dictionaries follow.
- **The database connection has timeouts and a selectable name.** `DATABASES` was two lines
  with no `OPTIONS` at all — no `connect_timeout`, no keepalives, no `statement_timeout`
  anywhere in the project. libpq client keepalives and a connect timeout are now set (only for
  the PostgreSQL backend, merged so URL-supplied options still win), with five `DB_*` env keys
  declared in `.env.example`. `CONN_MAX_AGE` stays 0 and is now explicit: under Celery a
  persistent connection lets one wedged query be inherited by every later task in the worker.
  `application_name='finance_analysis'` lets a watchdog select this project's backends, and two
  tests prove it reaches the server rather than sitting in the settings dict. **Keepalives do
  not interrupt the observed wedge** — both socket queues empty and ACKed means TCP sees a
  healthy connection — they recover the adjacent dead-link failure class.
- **`BACKLOG.md` was calibrated against the code.** Roughly a dozen entries listed as Open had
  been fixed, some by `5883eaf` in September: the mock-inspection shim, the gitignored macro
  fixture, non-hermetic sentiment tests, the `TECHNICAL_GUIDE` staleness disagreement,
  `BACKTEST_STALE_TASK_MAX_AGE_SECONDS`, and the activation bound itself. "No CI" contradicted
  two other entries in the same file describing the CI that exists; "No coverage measurement"
  was half stale (the dependency and `.coveragerc` exist, no step runs them). The OHLCV
  adjustment entry described a defect in present tense that the same file recorded as repaired
  300 lines earlier. The `TechnicalIndicator` `.date()` read-side claim has no surviving call
  sites. Resolved correctness narratives moved out of Open into their own section, keeping the
  reasoning that is the durable part.
- **Dependencies are locked, with a hash per wheel.** `requirements/*.in` now carry the direct
  intent and the matching `.txt` are `pip-compile` lockfiles holding the full transitive closure;
  CI installs `pip install --require-hashes -r requirements/local.txt`. Before this, every CI run
  re-resolved against whatever PyPI held that morning, which is how kombu 5.7.0 turned every
  branch red on 2026-11-03: celery only constrains it to `<6.0`, the fresh resolve floated it onto
  a version whose redis extra rejects `redis==5.0.4`, and the failure surfaced in unrelated PRs.
  `scripts/check_requirements_lockfile.py` runs before the install and fails if an `.in` and its
  `.txt` disagree, if any package line lacks a `--hash`, or if a `.txt` still carries a `-r`
  include — cheaply and offline, because a CI `pip-compile --dry-run` would re-resolve torch,
  mlflow and akshare (about twenty minutes per file here) to catch that same forgotten-recompile
  mistake. `jieba` is declared and pinned at last: it was imported behind a `try/except` but never
  listed, so every environment silently took the unsegmented sentiment fallback.
- **The frontend static-check ratchet is gone; `--max-warnings 0` replaces it.** The three
  remaining `react-hooks/exhaustive-deps` warnings are fixed, so
  `frontend/scripts/check-static-baseline.mjs` and `frontend/static-baseline.json` are
  deleted and CI calls `npm run build` and `npm run lint` directly. The ratchet existed so a
  fourth warning could not arrive silently; that guarantee is preserved in the `lint` script
  itself, which now passes `--max-warnings 0`, so it holds locally too and there is no
  baseline file to maintain. Two of the three were not the shape they looked like:
  `StockDetailPage` did **not** get `t` added to its dependency array — that made the loader
  effect re-run on the language switch and broke the "one load, one poll" test — instead its
  error is stored as a `{key, status}` descriptor and translated at render, so the message
  follows the locale with no refetch; `BacktestWorkbenchPage` reads the latest `loadRuns`
  through a ref inside its mount-only interval effect, and memoises
  `extraComparisonOptions` so the effect keys on the candidate set rather than a new array
  identity every render.

#### Added:

- **A data-quality gate for macro month alignment (#281).** `MacroSnapshot.date` is the month its data belongs to (owner ruling, lag-0), but nothing checked that the row agreed with its values. `macro_month_alignment(rows, today)` is a pure function returning three violation classes: `month_key_mismatch` (no `metadata['month']`, or it disagrees with the row), `field_month_mismatch` (a populated PMI/CPI/PPI column whose `metadata['field_months']` entry is missing or points at another month), and `release_overdue` (a NULL whose publication lag — `date + release_lag_days(field)` — has already passed, which separates "not published yet" from "the value never arrived"). `validate_data_quality` records each as a **critical** `macro_month_misalignment` issue. `macro_column_outage` becomes lag-aware: it judges the newest `consecutive` rows **that are due**, so a current-month row inside its release window cannot establish an outage and a genuinely dark column still reports. Tests use the production shapes that exposed the drift (March values on the May row, September values with no month recorded, the October CPI hole against a December row still inside its lag) plus a fully aligned dataset that must return `{}`; flipping the month comparison makes them red.
- **Four gates behind Phase 1 "evidence integrity" (#125, #126, #127, #128).** The
  decommission's real finding was not a bad module but a weak instrument: an outcome could be
  recorded wrongly, and a generated sheet could describe a schema that no longer existed, and
  neither was detectable from inside CI. Each gate below is derived from the thing it checks,
  so it survives the next change without needing that change's edit.
  - *Row shape as a contract* (#125). The dashboard's TS interface, its page fixtures and the
    serializer behind them had no relationship to each other. At `b830c8c`, `api.ts` declared
    `pe_percentile_score` for the field `DashboardStockRowSerializer` calls
    `pe_ttm_percentile_score`, and `IndicatorBoardPage.test.tsx`'s fixture asserted that same
    wrong name while naming none of the eight `lstm_*` fields the serializer declares -- so no
    change to the view's row could have failed it. A response-key assertion cannot catch this
    class either: DRF's plain `Serializer.to_representation` iterates `self.fields` and
    silently drops undeclared keys. The gate therefore compares *declared against assembled*,
    including the candidate path's optional pair, and aborts if fewer than 40 fields parse.
  - *Celery backend socket health* (#50, #126). The broker was already health-checked
    (`kombu` defaults `DEFAULT_HEALTH_CHECK_INTERVAL = 25`); the result backend never was, and
    that asymmetry is why delivery survived an idle WSL2↔NAS link while `mark_as_done` died.
    Set through the four `CELERY_REDIS_*` settings, **not** `result_backend_transport_options`
    -- checked against the installed source, that option feeds `retry_policy`, chord ordering
    and sentinel keys and is never merged into `connparams`, so the obvious fix is inert.
    `CELERY_TASK_IGNORE_RESULT=True` with exactly two opt-outs (both backtests, whose recorded
    terminal state is `task_health`'s orphan signal). A read-only probe found `noeviction`,
    `maxmemory 0`, `timeout 0` on the NAS Redis, so the result db was left in the broker's db 0
    rather than split for no gain. `CELERY_IMPORTS` also fixes a runtime defect, not a docs
    one: `train_etf_rotation_lstm` was routed to a queue and registered in no worker.
    **Merged on `main` but not yet live** -- it needs a worker restart to take effect.
  - *Truncated data-quality reports fail loudly* (#127). `validate_data_quality` writes CSVs
    progressively and `metadata.json` only in its final phase, so a killed 90-minute run left
    partial reports indistinguishable from a clean run that found nothing. `--verify-report
    DIR` now refuses a missing `metadata.json`, a missing `completed_at`, or a zero
    `asset_count`/`trading_date_count`; deliberately *not* `coverage_status`, which means "no
    critical issues" and is satisfied trivially by a scan that stopped early. Per-phase
    timings are recorded so the next run is a measurement rather than a guess.
  - *Generated sheets checked against the schema they claim* (#128). `metrics.md` still listed
    three dropped tables, a dropped breakdown and two dropped columns after the deletion,
    because `--check` skips both DB-gated sheets; `models.md` additionally still called the
    39-feature `post-p49-holdout` fleet ACTIVE when the database had been serving the
    36-feature `2026-11-09` fleet since the previous night. The gate is database-free, so CI
    has had this since the PR merged; row *counts* remain ungated by design, and the sheet is
    still a snapshot of a moving database.
  - Discovery floors moved with the tests: 1153 (#125) → 1162 (#126) → 1170 (#127) → 1175
    (#128). CI and local counts now agree exactly (1166 and 1174 measured in both), so the
    four-test margin is precautionary rather than compensating for a known CI shortfall.

### version 0.1.53

#### Changed:

- **Training and backtest windows are now policy, not whatever the database happens to
  hold oldest.** `apps/core/date_contract.py` defines per-asset-class boundaries as
  immutable module constants -- stocks train from `2016-06-01` and evaluate from
  `2018-01-02`; ETFs train from `2020-01-02` and evaluate from `2021-01-13` -- and every
  pipeline reads them. Previously one global `HISTORICAL_DATA_FLOOR` (`2010-01-01`)
  drove every default, so ingestion history, training history and evaluation history
  could not be set apart at all.
  The ETF boundary moved because the eligible universe was far thinner early: median
  eligible names per session was 24 in 2016 against 512 now, and a top-30% cross-sectional
  ranker trained across that discontinuity can learn universe development instead of
  alpha. `apps/etf_rotation/train_lightgbm.py:resolve_window` and the LSTM twin no longer
  take the earliest eligible snapshot as their start; the floor is applied *after* the
  DB-derived value with `max()`, so neither can ever ask for data that is not stored.
  `ETF_BACKTEST_START` is the 251st eligible session after the training start, not a month
  boundary, because `expanding_folds` reserves `min_train_days = 250` sessions before the
  first validation date -- `2021-01-04` would have named a date yielding zero folds.
- **`rebuild_lightgbm_pipeline` / `rebuild_lstm_pipeline` default to the contract.** Their
  `--start-date` defaulted to `2010-01-01`, which is *behind* the new boundary; the default
  and the guard had to move in the same change or every unflagged production run would
  have failed on its own default.
- **A new `/data-limits` page and a contract card on `/settings`.** `/settings` showed a
  language selector and nothing else; there was no API through which any Django setting
  had ever reached the browser. `apps/core/views.py:SystemInfoViewSet` adds
  `/api/v1/system/date-contract/` (constants, no queries) and `/api/v1/system/data-limits/`
  (stored extent plus model thresholds, cached).

#### Added:

- `--allow-pre-contract-history` on the five enforced commands, so the legacy
  `2016-01-29` ETF panel stays usable for RULE research and long-history stress testing.
- `/api/v1/system/data-limits/` reports the two ETF trainers' max-position settings
  side by side, because they disagree: `train_lstm.py` reads `ETF_MAX_POSITIONS` (3)
  while `train_lightgbm.py` reads an unset `ETF_ROTATION_MAX_POSITIONS` and keeps its
  fallback of 5. Surfaced rather than silently normalised; tracked in `BACKLOG.md`.
- Row counts on that page come from `pg_stat_user_tables.n_live_tup`, labelled as
  estimates. `Model.objects.count()` was measured at minutes on
  `analytics_technicalindicator` (~179M rows), which is not acceptable on a page-load
  path. The extent probes are index-only except `markets_ohlcv`, which has no
  date-leading index and is therefore cached (~0.7 s cold, ~0.02 s warm).

#### Docs:

- **The eight orphaned screener i18n keys are gone (#153).** Left behind when `ScreenerPage.tsx` was deleted: `screener.title|desc|loadError|sortBy|suggested|rr|tradeScore` and `nav.screener`, in both locales -- inert, because `t()` returns the key string and no call site asked for them. Removed from `frontend/src/i18n.tsx` (16 entries, 8 keys x 2 locales) with the four screener keys that ARE referenced by `IndicatorBoardPage` and `DashboardPage` (`symbol`, `name`, `comp`, `bottomProb`) left alone -- the interesting failure here is deleting a neighbour that is in use, and neither eslint nor `tsc` would notice, because `dict` is `Record<Locale, Record<string, string>>`: an absent key renders as its own name. Verified with a check that can fail instead: 408 key-shaped `t('...')` literals harvested from the app, every one resolving in both locales, and locale asymmetry 0 (451 keys each).
- **The backtest engine's four decision points are documented where they are implemented (#152), and the backlog's description of the gap was stale.** Measured over `apps/backtest/`: 8 non-test files and 3,639 lines (not "19 files, ~4,100"), 5 of 8 module docstrings already present, and 19 of 128 functions documented -- 15%, not zero. What was genuinely missing was the small mechanical layer around the decisions that were already written down: `_max_buy_amount_for_budget`, `_load_runtime_state`, `_save_runtime_state`, `_clear_runtime_state`, `_enable_stop_target_exit`. All five now state the rule and why it is that rule -- the piecewise commission floor (a CN A-share commission is `max(rate x amount, minimum)`, so the obvious `budget / (1 + levy + rate)` over-buys whenever the floor binds), the JSON-boundary re-coercion on resume, and the fact that `task_health.py:64` grants the chunked-continuation exemption on the *presence* of `runtime_state`/`progress` while `:94` requires recency, which is what ties a resumed run's progress write to what the orphan sweep may reap. The four big ones -- fee model, exit precedence, resume contract, candidate gate -- already had docstrings, including the exit rule that `STOP_LOSS` is checked before `TARGET_PRICE` because a daily close cannot reveal the intraday path. Residual, stated as a measurement: 109 functions still carry none.
- **Entitlement flags that outlive the entitlement (#155).** `catchup:macro_yields_entitlement_denied` is written with `timeout=None` on the first `yc_cb` permission error, which is correct while the denial holds and wrong permanently after a token upgrade — the flag short-circuits the yield refresh before the provider is ever called, so yields stay NULL with a valid token. Nothing in the code or the docs said so. The plan's other option was a TTL; it was declined because the flag exists precisely so each re-probe does not pay the provider sleep, and the condition changes only when the operator changes the token. So the eviction is now a documented step of the upgrade: `runbook-provider-blackout.md` §9 names the flag, gives the Django-cache-API delete (the stored key is `:1:catchup:...` because `KEY_PREFIX` is unset, so a hand-typed `redis-cli DEL` deletes nothing and reports success), and then asks for the two commands that prove the flag was the only thing blocking. `repairs.py:25` points back at it. Measured scope: this is the only `cache.set(..., timeout=None)` in production `apps/` code, so the list is complete rather than sampled.
- `TECHNICAL_GUIDE.md` section 8 records the contract, why each boundary sits where it
  does, and a re-baseline notice: ETF and stock metrics computed after this change are
  not comparable with numbers from the wider windows. The stock raw bound is documented
  as the observed `2008-07-02`, since 365,224 rows across 1,077 assets predate the floor.
- **`BACKLOG.md` is a thin index now, and its finished prose has a home.** The file had grown to
  1,825 lines with resolved work interleaved into live work, which is how a triage table came to
  sit above sixty entries whose status nobody could re-derive. Three destinations, one rule each:
  **26 GitHub issues** (#136–#161) for open actionable work, **`BACKLOG_ARCHIVE.md`** for
  measurement evidence and decision records — copied *verbatim*, never summarised, each block
  headed with a `Disposition:` line naming what closed it — and this file, 148 lines of index.
  Every item deleted rather than archived is logged line-by-line in archive §G with its reason,
  and each of those was checked against this file's Unreleased section or against the current tree
  first. Three dangling pointers found on the way and fixed by rewriting the text, not just the
  link: `runbook-sync-failure.md` claimed `BACKTEST_STALE_TASK_MAX_AGE_SECONDS` needed a code edit
  (it has been `env.int` at `base.py:533` all along, and `env.md` lists it as environment-readable),
  `runbook-stale-data.md` still described a `relative_volume` documentation defect the guide no
  longer contains, and `testing.md` §6.2 described non-hermetic sentiment tests in a module deleted
  with #52 — that last one is now a record of why green here proves nothing. The macro-fixture note
  in `testing.md` pointed at "an entry in BACKLOG.md" that never existed, so the work is filed
  (#161) instead of re-pointed.

#### Re-baselined metrics:

- **ETF rotation, LightGBM `rank_pct`, retrained from `2020-01-02`** (was
  `2016-01-29`): registered as `etf-lgb-20d-lambdarank-2026-10-08` and activated.
  Pooled holdout `rank_ic=0.0489`, `icir=0.1662`, `top5_hit=0.3296`, `ndcg@5=0.3960`
  over 1,343 dated observations and 307,554 validation rows; 6/6 folds trained,
  3 with positive IC, `mean_rank_ic=0.0490`.
- The fold plan is direct evidence the boundary is arithmetically right, not merely
  adopted: fold 0 trains `2020-01-02..2021-01-12` and validates from **`2021-01-13`**,
  exactly `ETF_BACKTEST_START`. Had the boundary been left at the original
  `2021-01-04` proposal, fold 0 would have had 243 training sessions against a
  250-session minimum and could not have been evaluated at all.
- These numbers supersede every `2016-01-29`-window ETF headline in this file and in
  `docs/reference/metrics.md`; they are not comparable with them.
- **The reference RULE configuration has no positive edge on the contract window.**
  Moving only `--start` while holding `--end 2023-12-31` fixed takes it from +7.04%
  / Sharpe +0.147 / alpha +1.13% to -37.93% / Sharpe -0.654 / alpha -12.49%; over the
  full contract window `2021-01-13 .. 2026-10-24` it is -58.07% / Sharpe -0.432.
  Essentially all of the previously reported Sharpe and alpha was earned in
  `2016-01-29 .. 2020-12-31` -- the thin-universe era the ETF boundary now excludes.
  The contract did not cause this; it removed the years that were hiding it. Recorded
  in `TECHNICAL_GUIDE.md` §8 and turned into open work in `BACKLOG.md`, because the
  RULE defaults are now unevidenced on the window production actually trains on.
- **Stock LightGBM retrained from `2016-06-01`** (was the `2010-01-01` floor), all three
  horizons, 39 features each, activated as `lgb-3d-2026-11-05`, `lgb-7d-2026-11-05`,
  `lgb-30d-2026-11-05`:

  | Horizon | Pre-contract (`2010-01-01 →`) | Contract (`2016-06-01 →`) |
  | :--- | ---: | ---: |
  | 3-day | 0.5226 (1,986,850) | **0.5492** (1,247,276) |
  | 7-day | 0.4835 (1,985,030) | **0.4874** (1,246,255) |
  | 30-day | 0.5984 (1,978,145) | **0.5744** (1,237,658) |

  The previous window is in parentheses with its own sample count, read from the
  superseded `lgb-*-2026-11-03-adj-fix` registry rows. Two things follow. Training
  samples fall ~37% by design, and accuracy does not collapse with them -- 3-day and
  7-day both **improve**, 30-day gives back 0.024. And the 7-day model was **already**
  below a coin flip (0.4835) on the wide pre-contract window, so its sub-random accuracy
  is a property of that horizon, not an artifact the boundary introduced.

  The 7-day model is **below a coin flip** on both windows, and it is the only horizon
  that is; a sub-random accuracy that predates the contract by three model versions is
  not something the boundary can be blamed for. Treat it as unusable until
  investigated, and note that `accuracy` here is the only reported stock-side metric --
  there is no time-based holdout in this path, so these numbers are in-sample and cannot
  be compared across windows the way the ETF rank-IC figures can.
- `docs/reference/metrics.md` and `models.md` have been regenerated and are committed,
  so their coverage tables and model registry now show the contract-window runs. Note
  for the next contributor: both are `DB_GATED_SHEETS`
  (`export_documentation_facts.py:1132`). CI renders them against a table-less service
  database because migrations have not run at that step, so a CI-fresh render is a wall
  of `UNAVAILABLE` rows that can never equal a developer's populated render in either
  direction, and `--check` deliberately skips them. A local refresh costs ~9 minutes
  warm and 40+ cold -- ~30 tables including ~174M rows of `analytics_technicalindicator`
  -- so run it detached. The three sheets that do gate CI -- `commands.md`, `env.md`,
  `celery.md` -- are regenerated and `--check` passes.
- Side effect to be aware of: the ETF retrain **activated** its new row
  (`etf-lgb-20d-lambdarank-2026-10-08`), because `train_etf_rotation_model` activates
  by default. Signals served today are therefore already computed on the
  `2020-01-02` training window. `--no-activate` is the flag for a future run that
  should not take effect immediately.

### version 0.1.52

#### Changed:

- **The local stack now stops and restarts without leaving orphans.** Each service ran in a
  pipeline subshell, so the pid the supervisor recorded was the subshell's, not the process
  group's. `kill` reached the wrapper and left the Celery workers and Vite running, holding
  8000 and 5173 against the next start -- which is why "restart the stack" never cleared the
  dashboard banner. Services now run under `setsid`, the recorded pid **is** the pgid, and
  teardown signals the group (TERM, `STACK_STOP_TIMEOUT`=15s, then KILL) and polls group
  membership through `ps -e -o pgid=` rather than the pid.
  - **Two design bugs were caught by running the teardown, not by reasoning about it.**
    Re-deriving the pgid from the recorded pid looked safer and left **four orphan workers
    alive**: the recorded pid is the group leader, the leader dies first, so `ps` returned
    nothing and the fallback signalled a dead pid. And `kill -0` on a wrapper reports gone
    while Celery is still draining a task, so the liveness probe had to become `group_alive`.
    `signal_groups` also skips `SELF_PGID`, because signalling the supervisor's own group
    kills it mid-teardown. Verified: **zero orphans after two consecutive teardowns**, the
    beat pidfile removed, both ports free.
  - **A dead service no longer reports exit 0.** The pipeline wrapper returned the status of
    its last element (`sed`), so a service that died at startup looked healthy and the
    supervisor's `kill -0` guessing loop named the wrong one. `bash -o pipefail` inside the
    `setsid` child and `wait -n -p` now report the real status and the real service. Vite is
    optional: killing it mid-run logged `status 143` and "optional, leaving the rest running"
    with the backend still answering 200.
- **The backend can start again: launcher variables now cross the process boundary.**
  `scripts/_native_env.sh` assigned `PYTHON_BIN` and `PROJECT_ROOT` without exporting them.
  `run_backend.sh` invokes `_check_migrations.sh` as a **child** bash, whose `${PYTHON_BIN:?}`
  aborted, whose caller's `set -e` aborted with it, so `exec runserver` was never reached --
  on **every** start, not only after a reboot. A parent-vs-child probe printed
  `child: PYTHON_BIN=[UNSET]`. This was masked for months because `restart_cold_stack.sh`
  starts runserver directly and bypasses `run_backend.sh` entirely, so the documented recovery
  path appeared to work while the day-to-day path could not. The same unexported variables
  broke `verify_local_stack.sh`.
- **The migration guard decides by exit code, not by grep.** It matched `'^\[ \]'` against
  `showmigrations --list`, but Django indents those rows (` [ ] 0002_add_column`), so the
  anchored pattern never matched and an unapplied migration passed the guard silently.
  `manage.py migrate --check` now decides; the grep only formats the list it reports.
  `showmigrations` is kept as the reachability probe, so an unreachable database warns and
  passes rather than blocking a start.
- **The SPA is served from Django's port by default, for every launcher.**
  `DJANGO_VITE_DEV_MODE` now defaults to `False` in `config/settings/base.py` instead of
  `DEBUG`. The first cut put that default in `_native_env.sh`, which only reaches scripts that
  source it: `restart_cold_stack.sh:105` starts `manage.py runserver` directly and sources only
  `.env`, so with `DJANGO_DEBUG=True` it still emitted `<script>` URLs against a Vite server the
  stack no longer starts -- the same dead-proxy page, on the operator recovery path and on a
  bare `runserver`. `.env.example` shipped `True` and would have given it to every fresh
  checkout. Verified under the env `restart_cold_stack.sh` actually uses: the setting and the
  loader's `dev_mode` are both `False`.
  - **Operator consequence: serving `/` now requires `npm run build`.** Without the manifest a
    bare runserver raises instead of emitting URLs for a port nothing answers, which is the
    louder and more honest failure; `run_local_stack.sh` already refuses to start without
    `frontend/dist/.vite/manifest.json`, and that guard runs **before** the port checks so a
    stale clone is told to build rather than to kill something. HMR is opt-in:
    `DJANGO_VITE_DEV_MODE=True` for the Django-served flow, `STACK_FRONTEND=1` for pure Vite on
    `:5173`. Docker is unchanged -- it already resolved `False` through `DEBUG=False`.
- **The dashboard survives a cold start and tells the truth when it cannot.**
  `useApiResource` asked once and latched the error permanently, so a page opened seconds before
  Django answered kept showing "Failed to load dashboard data" after the backend became healthy.
  First loads now retry a transport failure (`TypeError`) or a 5xx four times over ~15s
  (`[1, 2, 4, 8]s`). A 4xx is deliberately not retried -- it is the backend answering and
  refusing -- and neither is a bare `Error`, which no amount of waiting fixes.
  - **The copy was the other half of the defect.** `fetchDashboardData` went through
    `apiGetSafe`, which turns a failed summary into zeros, and zeros read as a measurement: no
    backtests ever run, no bottom probability. It now returns a `degraded` flag and the cards
    render `N/A`. When the rows endpoint is unreachable the banner names the backend and the
    script to check; Indicator Board reads the same endpoint through the same hook and gets the
    same distinction.
  - **Writing the page tests caught a defect in the first cut.** The cache subscription
    publishes the first failure as soon as it lands, which is *mid-retry*, so the page wore the
    generic banner for the whole backoff and only then swapped to the honest one. `error` is now
    null while `isRetrying` -- what the field already claimed, since a load still in progress has
    not failed. `release()` is likewise deferred until the budget is spent, so `data-tti` cannot
    stamp at the first 502 and understate the wait the latency harness exists to price.

#### Added:

- **`apps/core/tests_scripts.py` — 12 tests in four classes.** They run the *real* scripts
  against a stub interpreter rather than asserting on their text alone: the migration guard's
  verdict for unapplied, applied and unreachable databases (3); `run_backend.sh` actually
  reaching `exec runserver`, which is the reproduction of the export defect (1); the
  supervisor's teardown invariants (7); and the native-env exports (1). The handoff test stubs
  `CELERY_BIN` as well as `PYTHON_BIN`, because `_native_env.sh` refuses to run without it and
  CI has no `.venv` -- caught before it could fail on `ubuntu-latest`. The teardown assertions
  are on text because signalling a real process group cannot be done from inside the suite.
- **Eight frontend tests.** Four on the retry budget (recovery after a startup 502, no retry on
  a 4xx, a bounded budget then backend-unreachable, and no `data-tti` stamp at the first failure
  it intends to retry); three on the dashboard's failure states (a degraded summary renders
  `N/A` rather than zeros, the backend-down banner only after the budget is spent, the generic
  copy for a 4xx); one on Indicator Board's banner. The page tests reset the query cache,
  because a fresh entry is served without calling the loader at all and a failure test would
  otherwise assert against the previous test's healthy value.
- **CI discovery floors raised to the measured totals:** backend `941 -> 1023`, frontend
  `79 -> 87`.

#### Verified:

- **In a real browser, not inferred from curl.** Headless Chrome against the default-mode stack
  rendered live values -- 宏观阶段 `RECOVERY`, 热门概念 `芯片, AI, 银行`, 完成回测数 `431`,
  平均底部概率 `74.5%`, eight candidate rows with real prices -- with **no error banner**, and
  the app stamped `data-tti-path="/" data-tti-open="882" data-tti="10"`. `/`,
  `/api/v1/dashboard/stocks/` and `/api/v1/dashboard/stocks/summary/` all answered **200** while
  `:5173` was **not listening**. `API ready` precedes `started frontend` in the log, so Vite
  cannot proxy to a backend that has not come up. A held port is refused before anything starts,
  naming the pid, its elapsed time and the exact group-kill command.
- **Suites and gates:** backend **1023 tests, OK**; frontend **87 passed**; both static-baseline
  ratchet gates clean (0 errors, the same 3 pinned warnings); `ruff check`, `manage.py check`,
  `makemigrations --check` and `export_documentation_facts --check` all pass. `env.md`
  regenerates to a **one-row** diff because the comment above the setting keeps its line count
  and the generator records the AST line number of every env read.

#### Notes:

- The backend floor was already stale -- PR #79 measured 1011 against a floor of 941 -- so it is
  raised to the measured total rather than by the delta, as with `844 -> 939`, to make it bite
  again.
- `BACKLOG.md`'s claim that `run_local_stack.sh`, `smoke_api_check.sh` and
  `run_staged_news_backfill.sh` are referenced by no document was already false at HEAD:
  `docs/how-to/local-setup.md` documents all three. The bullet is removed.

### version 0.1.51

#### Changed:

- **OHLCV now stores the unadjusted close and the adjustment factor.** The writer fetched
  `ts.pro_bar(adj='qfq')` and put the forward-adjusted result in `open`/`high`/`low`/`close`,
  then set `adj_close = close` -- two columns holding one value, with the traded price and
  the factor both discarded. TuShare re-bases qfq to the **newest factor it knows at query
  time**, verified by asking for identical dates under two `end_date` values and watching
  every one of them move by a constant ratio. So after any ex-dividend event every price
  TuShare would return for an earlier date shifts, while the rows already in the database
  keep the basis they were written under -- and `bulk_create(ignore_conflicts=True)` plus
  `start_dt = latest.date + 1 day` meant those rows were never touched again. The series
  ends up on two bases with a step at the join, and nothing anywhere reported it.
  `apps/markets/migrations/0014_*` adds nullable `raw_close` (12,4) and `adj_factor`
  (12,6); `close`/`adj_close` keep their existing qfq meaning, because essentially every
  computation in the project reads `close` as the adjusted price
  (`apps/analytics/tasks.py`, `apps/backtest/tasks.py`, `apps/markets/benchmarking.py`,
  factors, prediction) and re-semanticking it would have been a change to all of them.
  Adding nullable columns without defaults is a metadata operation: **4.4 s on 6,299,867
  rows**, and `sqlmigrate` confirms the DDL is two `ADD COLUMN ... NULL` and three no-ops.
  - **`ignore_conflicts=True` became `update_conflicts=True` on the OHLCV upsert.** This is
    the behaviour change to be aware of: re-syncing a date now *overwrites* the stored row
    instead of leaving it alone. It is also the reason the defect was unfixable before --
    an append-only writer cannot correct a row it has already written. There is no
    manual price-editing workflow in this project, so "the provider is authoritative" is
    the correct semantics rather than a convenience.
  - **Re-basing an asset is all-or-nothing, deliberately.** `_rebase_pre_window_bars` moves
    rows the current sync did not rewrite onto the new basis with one uniform multiply by
    `prior_basis / basis` -- no provider call. It refuses entirely if any of those rows
    lacks `raw_close`. The tempting partial fix ("rescale what you can") makes things worse:
    forward adjustment is a whole-series property, so re-basing only the rows that carry the
    data adds a second seam instead of removing the first. Verified on live data: 603596.SH
    went from a 49.26% basis spread (1945 of 2065 rows off-basis) to 0.0007% with zero
    violations of `close == raw_close × adj_factor ÷ newest_factor`, and its phantom
    **−31.68% session on 2026-05-08 -- a bonus-issue ex-date, not a crash -- became +10.02%.**
    Locally recomputing qfq matches TuShare's published values to a maximum absolute error
    of 0.005 CNY on assets priced at 11, 40 and 1275 CNY alike. That flat residual is
    *TuShare rounding its own output to two decimals*, not a formula difference: an error
    that does not grow with price cannot be a scaling mistake. Our column keeps four, so
    stored values will not bit-match the website, and a re-implementation must not be
    judged against a tolerance tighter than the vendor's own.
- **The LightGBM feature matrix could not be built over the repaired window, and now can.**
  `_create_feature_matrix` fetched twelve result sets as `list(queryset.values())` and held every
  one of them for the whole build, because they were plain function locals. Over
  2010-01-01..2026-11-03 that is ~5.5M row-dicts per fetch — `parameters` is a JSON dict carried on
  *every* indicator row — measured at roughly 700 bytes/row, so the build needed ~38 GB against a
  23 GB host and was terminated at 22.9 GB, eight fetches of twelve in. Each fetch now narrows to
  the columns the caller keeps and releases its row list before returning, which brought the same
  build to **6.5 GB peak** and **29.8 minutes cold**.
  - **The obvious fix was a trap.** Streaming with `.iterator(chunk_size=100_000)` cut memory just as
    well and was catastrophically slower: the identical 5.7M-row RSI query returned in **86.1 s
    bulk** and had still not finished after **432 s** through the cursor. A chunked iterator makes
    Django open a named server-side cursor, and Postgres will not use a parallel plan through one;
    `pg_stat_activity` confirms the fix by showing the parallel workers of a single scan again. Buy
    memory by narrowing and releasing, never by cursoring.
- **Retraining is now observable.** `_create_feature_matrix` and `_create_labels_for_training` emit a
  `[label] elapsed peak_rss detail` heartbeat at every fetch and every 200 assets, flushed on each
  line. The previous canary ran 28 hours, died, and left nothing readable: output was block-buffered
  `print`, so a SIGKILL discarded the buffer, and the window from the version-tag print to the first
  per-horizon print covered the entire feature build in silence.

#### Added:

- `apps/markets/price_limits.py` -- per-board daily price limits, **date-aware**: main
  board ±10%, ChiNext ±20% only from the 2020-08-24 reform, STAR ±20% from its 2019-07-22
  opening, Beijing Exchange ±30% from 2021-11-15, main-board special treatment ±5% while
  ChiNext/STAR keep the board limit. `_market_code_for_ts_code` maps exchange suffixes only,
  so board is inferred from the symbol prefix. Where the rule is genuinely uncertain it
  returns "no limit" rather than guessing, because for an audit a skipped bar is cheap and an
  invented anomaly is not.
- `apps/markets/adjustment_basis.py` + `manage.py audit_adjustment_drift` -- censuses the
  universe for multi-basis assets. A price-limit test **cannot** find this defect and was
  tried first: a re-basing shifts the series by roughly the dividend yield, 1–3%, which is
  *smaller than the narrowest limit the market imposes* (±5%). The working test compares each
  row against one reference basis. Two traps, both encoded in the module: the reference must
  be the factor on the asset's newest **stored** row, not the provider's newest factor
  (otherwise a factor that moved after the last sync tilts every row and a clean asset reads
  as 100% contaminated); and **coverage must be dense** -- a seam is a step that both sides
  keep, so a sample lying entirely on one side of it sees perfect agreement. An evenly-spaced
  nine-date preview reported 5% on a universe a dense pass put at 38%. Cost is two calls per
  *trading day*, since `daily(trade_date=D)` and `adj_factor(trade_date=D)` each return every
  listed stock: 479 days over the whole universe for 958 calls, against ~3,500 walking assets
  individually. Measured 2026-11-03: **38% of 1,767 measurable assets carried a seam, and
  54% of the 500 assets in the index-tagged sync scope** -- the population the models read.
  Median basis spread 1.93%, p90 5.33%, max 71.4%, and 657 of the 679 had more than half
  their rows off-basis.
- `manage.py repair_ohlcv_adjustment_basis` -- pays down the backlog by re-fetching through
  the new writer. Each asset is repaired from **its own earliest stored date**, not from
  `HISTORICAL_DATA_FLOOR`: 212 assets hold 72,057 rows predating the floor, and leaving them
  without a `raw_close` would strand them permanently, because the all-or-nothing rule above
  then refuses to re-base them on every future ex-dividend event -- a one-way degradation
  that quietly re-creates the defect being fixed. Only assets still missing a `raw_close` are
  queued, so resuming an interrupted batch costs just the unfinished assets.
- `docs/reference/price-adjustment.md` -- the semantics, the measurements and the two failure
  modes. Nothing previously documented that `close` is an adjusted price; the column names
  read as if they were traded prices.

#### Notes:

- **Cascade recompute and retrain are done; the models in use are the repaired-data ones.** The
  stale-derived-rows consequence of the repair was paid down in `apps/catchup/registry.py`
  dependency order — technical indicators, signal events, the point-in-time benchmark, model data —
  and then every model was retrained on the repaired prices under `--version-tag adj-fix` over the
  full 2010-01-01..2026-11-03 window. The five rows now active are
  `lgb-3d/7d/30d-2026-11-03-adj-fix`, `lstm-2026-11-03-adj-fix` and `ensemble-2026-11-03`; the 45
  stock model versions trained before the repair are `ARCHIVED` by
  `apps/prediction/migrations/0008_*`, which is reversible in the same way `0007` is.
  - **Ordering was load-bearing, not stylistic.** `ModelVersion(ENSEMBLE)` is refreshed only by the
    LSTM path, which reads whichever `LightGBMModelArtifact` rows are active at that moment. Running
    LSTM first would have baked the *old* LightGBM accuracies into the ensemble weights permanently.
    Verified afterwards: the ensemble's `basis_metrics.lightgbm_accuracy` is the mean of the three new
    `adj-fix` accuracies.
  - Old predictions were **not** deleted, and cannot be: `PredictionResult`'s unique key includes
    `model_version` and its FK is `on_delete=SET_NULL`, so deleting a version would blank the
    reference on every prediction that records what was actually served. Archiving is the correct
    action, and `is_active=False` is what stops the contaminated generations being used.
- **The ETF track was contaminated by the same route and is now rebuilt too.**
  `apps/prediction/features.py` builds ETF features from the constituents' `adj_close`, so all
  2,647,301 `ETFFeatureSnapshot` rows inherited the mixed-basis prices; they were recomputed to
  2,649,487 rows spanning 2016-01-04..2026-11-03 (22 min), the ETF rotation models were retrained
  under `--version-tag adj-fix`, and `apps/prediction/migrations/0009_*` archives the 43 ETF
  versions trained before the repair. Registry after both archive migrations: 98 rows, **exactly 8
  active** (three stock LightGBM horizons, stock LSTM, ensemble, and the three ETF models), and
  zero rows left `READY` but inactive.
  - **Retraining the ETF models was impossible before this branch, for two unrelated bugs in the
    ETF trainers that only running them exposed.** `apps/etf_rotation/train_lightgbm.py` referenced
    `features.LABEL_SCHEMA_VERSION` at module level in a function where the file only ever imports
    `features` inside other functions -- a plain `NameError`. `apps/etf_rotation/train_lstm.py`
    guarded its feature/indicator pairing check with `panel['base_feature_names']`, a key
    `_assemble_windows` has never returned (it returns `feature_names`; the base list lives in
    `config`), so the guard raised `KeyError` on every non-empty panel and therefore **never once
    got to run** -- a correctness check that had been dead since it was written. Both fixed;
    452 ETF tests pass.
- **`OHLCV.amount` is in 千元 and `ETFDaily.amount` is in 元** -- 1000× apart, recorded
  because it was only discovered during this audit. Unchanged deliberately: converting would
  break every reader of `amount` for no cleaning benefit. The unit is now in the field's
  `help_text`. Do not join the two tables on `amount`.

### version 0.1.50

#### Changed:

- **Timezone unified on `Asia/Shanghai`.** The project models Beijing market time and
  read its own clock in UTC. `config/settings/base.py` declared `TIME_ZONE` **twice**:
  the intended value near the top, then a leftover cookiecutter block after the app
  definitions that silently won. Both halves said `'UTC'`. It is now declared exactly
  once, as `'Asia/Shanghai'`, and `CELERY_TIMEZONE = 'Asia/Shanghai'` was added beside
  the Celery block because celery 5.4 does *not* fall back to Django's `TIME_ZONE` --
  without it beat reads the crontab numbers as UTC while every task body computes a
  Beijing date, which is the failure the whole change exists to remove.
  `apps/core/tests_beat_schedule.py` asserts the two settings agree and that
  `TIME_ZONE` appears exactly once in the file.
  - **All 17 hour-bearing `CELERY_BEAT_SCHEDULE` entries were relabelled from UTC
    hours to Beijing hours. No firing instant moved** -- `16:10 UTC` *is* `00:10 CST`;
    only the clock you are looking at when you edit one changed. (Four entries carry no
    hour field and are untouched.) Two of the 17 roll past midnight with the +8 and so
    took their day constraint with them: `report-etf-rotation-live-track-monthly` from
    `21:00 UTC` on day 1 to `05:00 CST` on day **2**, and `sync-etf-fund-shares-weekly`
    from Saturday `18:10 UTC` to Sunday `02:10 CST` with `day_of_week='0'` -- celery
    rejects `'7'` outright (`ValueError: Invalid end range: 7 > 6`), which would have
    crashed beat at startup rather than misfiring. The proof is that both tables select
    the same minutes over a week-long window chosen to contain a Sunday, a month end and
    a month start, which is where a naive `hour + 8` goes silently wrong;
    `remaining_estimate` cannot be used for it, because it measures from the real wall
    clock and mixes two reference frames.
  - **`sentiment/0003_shift_legacy_published_at_to_beijing` corrects the history the old
    setting wrote.** The Chinese providers publish Beijing wall-clock strings and
    `providers._coerce_datetime` localises them with `make_aware()`, so under `'UTC'` an
    article published at 09:30 Beijing was stored as `09:30+00:00` -- an instant eight
    hours ahead of the truth. The flip fixes every row ingested from here on; this
    migration shifts the legacy ones back. It identifies its target set by *predicate*,
    not by a timestamp cutoff (a post-flip row is the same string read with a non-zero
    offset and so can never equal the UTC reading; a `created_at` cutoff would have
    "corrected" the `timezone.now()` fallback rows and missed rows an old-code worker
    inserts after `migrate`). Each touched row is marked
    `metadata['tz_shift'] = 'legacy-utc-minus-8h-v1'`, which is both the idempotency
    marker -- a shifted row no longer matches the forward predicate -- and the key the
    `reverse_code` works from, so the pass is reversible and re-runnable. It prints a
    row-count report (`shifted` / `already_marked` / `no_raw_payload` /
    `mismatch_untouched` / `total_scanned`, then per source) to capture in the deploy
    log. No `SentimentScore` recompute: the mis-stamped value's UTC date and the
    corrected value's Beijing date are the same day, so the daily bucket is invariant.
  - **`apps/core/timez.py` names the two "todays"** the codebase had been mixing.
    `session_today()` is the A-share session date -- the Beijing calendar day, minus one
    before 08:00 Beijing, which is exactly the old UTC day boundary, so every
    long-standing `timezone.now().date()` call site keeps its meaning. Django's
    `timezone.localdate()` is the Beijing calendar date. Nightly pipeline jobs and
    anything describing "the trading day that just closed" take the former; CLI defaults,
    freshness checks, "this month" and user-facing validation take the latter. Rewriting
    the existing `timezone.now().date()` call sites to the new name is a deferred
    readability pass, not a behaviour change.
  - **`ruff.toml` guards the boundary**, selecting only `DTZ003` (`datetime.utcnow()`),
    `DTZ005` (`datetime.now()` without a tzinfo) and `DTZ011` (`date.today()`) -- the
    three calls that read the *host* clock, which under a Beijing `TIME_ZONE` are allowed
    to disagree with Django's notion of today. Tests are exempt, since they pin fixtures to
    explicit instants. CI additionally greps for `time.strftime`, which reads the same
    clock and is outside those rules.
- **Project renamed to 璇玑 (Armillary).** The name comes from the *Shangshu*
  ("璇玑玉衡，以齐七政"): the rotating armillary ring of the ancient Chinese
  instrument. It was chosen because it carries both halves of what this system
  actually does -- rotation, and precision measurement with an instrument that is
  supposed to be honest rather than flattering -- which "FinanceAnalysis", a
  description of a generic market-analysis site, did not. Machine identifiers are
  now uniformly `armillary`: the PostgreSQL database and role, the Redis ACL user,
  the MinIO bucket (`armillary-artifacts`), the Celery app, the Docker image and
  three container names, the CI service database, the repository directory
  (`~/Armillary-wsl2`) and the GitHub repo (`sean7084/Armillary`).
  No Python import path changed: the project has no `pyproject.toml` or `setup.py`,
  the Django settings package is `config`, every app is under `apps/`, and
  `frontend/package.json` is named `frontend` -- so the 115 modules importing
  `apps.`/`config.` and both lockfiles are untouched by a brand rename.
- **Synthetic news URLs move to `synthetic.armillary.local`.** `NewsArticle.url` is
  `unique=True` and is the ingestion dedup identity, and `_synthetic_url()` derives
  it from `sha256(provider_name | payload_text)`. Flipping the prefix in code alone
  would therefore have re-ingested every linkless article as a duplicate under the
  new URL and double-counted its sentiment. **2109 stored rows** carry the old
  prefix (2009 `sina`, 100 `tushare_cctv`), so `sentiment/0002_rename_synthetic_news_urls`
  rewrites them in the same release. The digest suffix is unchanged by the rewrite,
  which is what makes it deterministic and uniqueness-preserving.
- **The sidebar `<h1>` is now i18n-driven** (`t('shell.brand')`) rather than a
  hardcoded string -- it was the only chrome in `AppShell` not going through the
  dictionary, which is why it stayed English in the Chinese UI. The subtitle slot,
  which read 前端 / "Frontend", now carries **宁拒不欺 / "Refuses rather than
  flatters"**: fail-closed is the project's actual behaviour, and the slot was
  doing nothing.
- **Deliberately NOT renamed.** `CHANGELOG.md` entries before this one,
  `docs/reports/*.canvas.tsx`, and `docs/how-to/csi500-migration-runbook.md` keep
  the old name verbatim: they record what happened under it, and rewriting them
  would make the history say something that was not true of the moment it
  describes. The same reasoning applies to
  `docs/reports/evidence/etf-rotation-measurements.jsonl`, which needed no change
  anyway (it contains zero brand or path matches) and to which nothing was
  appended -- a rename is not a measurement, and the ledger's rule is that a
  correction is a new line, not an edit. `deploy/minio`'s `finance_artifacts_minio`
  container name is also left alone: renaming it means restarting MinIO on the NAS,
  which is real risk for a cosmetic string. The Windows clone's paths
  (`C:\Users\<you>\Documents\FinanceAnalysis`) are left literal in
  `local-setup.md` / `wsl-services.md` because no rename was performed on that
  machine, so the old name is the accurate one.

#### Verified:

- Full backend suite: **913 tests, all green** (CI floor 844) under
  `--keepdb --settings=config.settings.test`; frontend `tsc --noEmit` clean,
  `npm run build` clean, **79 vitest tests green** (CI floor 79).
- `export_documentation_facts --check`: all non-DB-gated sheets current. Only
  `env.md` needed regeneration (it records the two changed `base.py` defaults);
  `commands.md` and `celery.md` never carried the brand string, so the Celery app
  rename does not touch them.
- `makemigrations --check --dry-run`: no pending model changes. `sentiment/0002`
  loads and is unapplied pending the infrastructure cutover.
- The migration's `Replace()` expression was checked read-only via `annotate`
  against a live row rather than by running it: the prefix swaps, the SHA-256
  suffix and the provider segment are byte-identical afterwards, and the length
  delta is exactly -6 (`financeanalysis` -> `armillary`). The test database is
  migrated from empty, so the suite alone would never have executed it.
- Blast radius measured, not assumed: **2109 rows** carry the old synthetic prefix
  (2009 `sina`, 100 `tushare_cctv`); article total unchanged at 175,640.
- Brand-string census: 142 occurrences before, 48 after, and every one of the 48
  is accounted for as deliberately preserved -- 42 in historical records
  (`CHANGELOG.md` 8, `docs/reports/*.canvas.tsx` 15,
  `docs/reference/models.md` 12 from live registry rows, the CSI 500 runbook 7),
  5 Windows-machine paths that were never renamed, and 1 sentence added here to
  say so. Zero remain in `config/`, `apps/`, `frontend/src/`, `docker-compose.yml`,
  `deploy/`, `scripts/`, `.github/` or `.env.example`.
- The append-only measurement ledger is unchanged: 36 lines, and it matched zero
  times before and after -- it never recorded a brand name or a path.
  `git status` on `docs/reports/` is empty.
- No import path, no lockfile and no migration of any schema changed.

### version 0.1.49

#### Added:

- **`apps/catchup`: repair the holes an outage leaves behind.** Beat never replays a missed
  occurrence, so on this shared box -- where the stack is stopped for days or weeks -- every
  series silently accumulates a hole over the outage window while consumers fall back to their
  documented neutrals (`RSI`→50, `RS_SCORE`→0.5, `relative_volume`→1.0). The new app scans 17
  series in dependency order (`trading_calendar` … `predictions`), oldest-hole-first, one unit
  per series per run, bounded by a call budget and a wall-clock budget, so it converges over
  repeated hourly ticks rather than in one unbounded job. Detection uses three classes: row
  presence where an open day must have rows, `PeriodicTask.last_run_at` watermarks where absence
  is legitimate (suspensions, index membership, `macro_yields`), and per-date cross-sectional
  counts against the median of the dates on *both* sides, which separates a fetch failure from
  the structural blackouts in `runbook-provider-blackout.md` §4 and from a universe-size step,
  neither of which may ever be retried.
- **`manage.py catch_up`** with `--dry-run` (detectors only: a per-series gap table, zero
  TuShare calls, no rows written), `--series`, `--max-calls`, `--max-seconds`, `--trigger
  {startup,beat,manual}`, `--as-of` and `--json`. Real runs write `CatchUpRun` rows (read-only
  in admin; `OK`/`PARTIAL`/`NO_GAP`/`BLOCKED_UPSTREAM`/`SKIPPED`/`FAILED` with a cause), deduped
  to one `NO_GAP`/`SKIPPED` row per (series, outcome, UTC date). `units_remaining` is reporting,
  not state: the database is the checkpoint and the next run re-detects. A series whose upstream
  still reports a gap is recorded `BLOCKED_UPSTREAM` and skipped, per `runbook-stale-data.md`
  §4.1; gating is disabled under `--dry-run` so a survey shows every hole.
- **Hourly beat entry `catch-up-missed-series-hourly`** (`crontab(minute='25')`, deliberately
  offset from the `:12` news backfill and `:45` prediction reconcile) running
  `apps.catchup.tasks.catch_up_missed_runs` on the default `ops` queue with **soft 1200s / hard
  1500s** -- an override of the global 60/300 pair, same convention as
  `run_post_sync_universal_refresh` and `reconcile_prediction_coverage`.
- **Two detached startup hooks.** `scripts/restart_cold_stack.sh` fires `manage.py catch_up`
  inside the readiness-poll success branch via the existing `start_detached` helper (catch-up
  needs Redis and the DB; `/assets/` returning 200 is the evidence both answer), logging to
  `tmp/cold_stack/catchup.log`. `scripts/run_local_stack.sh` fires it after `check_stack start`
  via `setsid nohup … & disown` and deliberately keeps it out of the `pids` array, whose
  `wait -n` + EXIT trap would otherwise tear the whole stack down when the catch-up exits. Both
  are detached so a kill mid-repair is harmless -- the run is resumable.
- **Five settings** (`config/settings/base.py`): `CATCHUP_LOOKBACK_TRADING_DAYS` (60),
  `CATCHUP_MAX_CALLS_PER_RUN` (200 -- far below the token tier's per-minute cap, because a
  throttled half-finished backfill looks like a blackout), `CATCHUP_MAX_SECONDS_PER_RUN` (900),
  `CATCHUP_LOCK_SECONDS` (1500, a *floor*: the service locks for `max(this, max_seconds + 300)`
  so the beat entry cannot stack a second pass on the startup hook and share its quota), and
  `CATCHUP_CROSS_SECTION_MIN_RATIO` (0.5).
- **Repair behaviours chosen for quota, not convenience.** `ohlcv` heals via a **single**
  `sync_daily_a_shares()` call whose `latest.date + 1` resume fills an arbitrarily long hole --
  per-date replay would spend N times the quota for the same rows. `index_membership` passes
  `skip_sync_dispatch=True` to avoid fanning out one `sync_asset_history` task per constituent.
  `macro_yields` fails fast: `yc_cb` is entitlement-denied and the yield phase sleeps 31s per
  call, so the first permission error is cached permanently and later runs report
  `SKIPPED`/`entitlement` without calling the provider. `predictions` only `.delay()`s
  `reconcile_prediction_coverage`, never `generate_predictions_for_date`, which would double-run
  against the existing hourly reconcile. Throttling or `SoftTimeLimitExceeded` stops the whole
  run, not one series. After a three-week outage the raw layer is essentially repaired in the
  first startup run; the derived layer converges at one trading day per series per run (~15
  hourly ticks), the same philosophy as `reconcile_prediction_coverage`.
- **`manage.py` refuses `test` against a live cache.** `config/settings/test.py` has always existed
  to put the cache in-process, but nothing enforced it: `manage.py` defaults
  `DJANGO_SETTINGS_MODULE='config.settings'`, and `config/settings/__init__.py` resolves that to
  `local.py`, whose default cache is the shared development Redis the running dashboard serves
  from. A bare `manage.py test` therefore wrote real keys into production's cache -- and the
  `cache.clear()` calls in `apps/analytics/tests.py` and `apps/backtest/tests.py` emptied that
  shared cache database outright. It also manufactured a fake intermittent failure:
  `PredictionEndpointInferenceGuardTests` asserted `already_queued: False` and sometimes got `True`,
  because the endpoint takes `cache.add('prediction_generation_lock:<scope>:<asset_id>:<date>',
  True, 120)` in `apps/prediction/reconciliation.py` and the rebuilt test database makes `asset_id`
  deterministic, so any run within 120 s of an earlier one inherited the leftover key. The guard
  reads the *resolved* backend rather than the settings module name, so it also refuses
  `--settings=config.settings.production` and any future module that forgets to isolate the cache;
  it resolves `--settings` from `argv` itself, because Django applies that flag only after this
  check would have run; `ALLOW_LIVE_CACHE_TESTS=1` overrides it with a loud warning; help paths and
  every non-test command are untouched. It lives in `manage.py`, so `django-admin test` bypasses it.
  Every command example in the docs now carries the flag: ten in `docs/how-to/testing.md` (§3, the
  §7 coverage line, the §9 quick reference), plus `docs/how-to/local-setup.md` and the
  `csi500-migration-runbook.md` pre-flight step. §3 explains the guard and §6 records the
  intermittency as an invocation artifact, so nobody re-diagnoses it as a product bug.

#### Changed:

- **Throttle matching unified.** `apps/core/tushare_client.py` now exposes
  `THROTTLE_MARKERS = ('频率超限', '每分钟最多访问该接口')` and `is_throttle_error(exc)`. Previously
  `call_with_retry` matched only the first string and
  `apps/sentiment/management/commands/backfill_news.py` only the second; both now use the
  helper. No existing sleep value was reduced (0.15 / 0.35 / 0.4 / 1.1 / 31s all unchanged).
- **`open_trading_dates` moved** out of `apps/prediction/reconciliation.py` into a new
  `apps/markets/calendar_utils.py` -- it queries markets' `ExchangeTradingCalendar` and
  `apps/catchup` needs it without depending on `apps/prediction`. The three importers were
  updated in place; there is no re-export shim.
- **The C-class cross-section baseline is local, not window-wide.** The first version compared
  each open date against `median(counts over the whole window)`. On the live database that read
  every date after a universe-size step (1758 -> 499 -> 388 -> 280 -> 259 -> 227 stored assets)
  as collapsed: 21 permanent false gaps that no repair can clear, because the assets that no
  longer exist cannot be re-fetched. `fundamentals`, `capital_flow` and the whole derived layer
  blocked upstream forever and the loop never converged. `cross_sectional_gap_dates` now
  compares against the median of the 3 open dates on *each* side and requires both sides to be
  higher, which tells a one-day fetch failure (low either way) from a regime shift (low only
  against the past); a date with zero rows stays an unambiguous gap regardless.

#### Verified:

- Live gates that need real quota and real writes, run against the production database:
  `catch_up --dry-run` named 42 absent SSE calendar days without spending a call; the repair
  pass wrote 242 calendar rows for 2 calls and both series then reported `NO_GAP`; `ohlcv`
  closed through **one** `sync_daily_a_shares()` dispatch (~25 s), which is the production
  proof of the no-per-date-replay rule; a second concurrent run returned `no work` against the
  real Redis lock; `fundamentals` repaired 21 collapsed dates in one budgeted pass; steady-state
  `macro_yields` costs 3.8 s and zero provider calls off the cached entitlement refusal.
  `check_prediction_coverage --lookback 10` and `validate_data_quality --effective-universe-only`
  both ran clean. Final live dry-run: 16 of 17 series `NO_GAP`, with only `predictions`
  converging one delegated date per tick.
- Backend 844 -> **913 tests, all green** (69 of them in the four new `apps/catchup` test
  modules: `tests_detectors`, `tests_service`, `tests_replay`, `tests_tasks`); frontend
  unchanged at 79. A real `--dry-run` survey on 2026-10-31 named 42 absent SSE calendar days,
  21 collapsed OHLCV/capital-flow/fundamentals dates and 4 missing prediction dates without
  spending a single call; it is reproduced in `docs/how-to/runbook-sync-failure.md` §9.
- The cache guard verified end to end on the live box. `manage.py test --keepdb
  --settings=config.settings.test` runs the whole suite green (913, `OK`); the bare invocation and
  `--settings=config.settings.production` both exit 2 with the refusal; the `--settings VALUE` and
  `--settings=VALUE` forms and an exported `DJANGO_SETTINGS_MODULE` are all honoured, which needed
  the flag resolved from `argv` because Django applies it only later; `ALLOW_LIVE_CACHE_TESTS=1`
  warns and proceeds; `manage.py --help`, `manage.py help test`, `manage.py test --help`,
  `manage.py catch_up --help`, `manage.py migrate --plan` and `manage.py shell` are untouched.
  `PredictionEndpointInferenceGuardTests` then passed four consecutive back-to-back runs under test
  settings, the condition that had reproduced the failure within 120 s against live Redis. A
  sentinel written into the live cache database before the full suite was still present afterwards,
  proving the analytics and backtest `cache.clear()` calls no longer reach shared state.

### version 0.1.48

#### Added:

- **Fourth ETF label backfilled.** `label_downside_rank` now covers the same 351,347 rows
  as the other three labels (2016-01-29..2026-09-18) after a single-process
  `compute_etf_features --recompute-labels-only` pass in 11 calendar chunks (779 s); the
  20-session tail stayed NULL. The labelled-row set hash, the sample windows and
  `label_horizon_days` are unchanged, and the feature columns were not touched (two tests
  pin the write path).
- **`--feature-set` on both ETF trainers.** `train_lightgbm` and `train_lstm` accept a
  named subset (`all` / `no_flow`); a subset gets its own schema hash (24 columns,
  `eab79996d610` vs 28 / `b6165919fbf3`). The CLI refuses it for `--type ensemble` and
  prints the resolved columns in `--dry-run`; `ModelVersion.metadata` and the ledger
  `measurement_context` record the name, with the default path still saying `all`.
  No `no_flow` reading exists yet; measuring it needs a pre-registered panel batch.

#### Verified:

- Full backend suite: **844 tests, all green**; frontend unchanged at 79. Backfill
  assertions: four labels at 351,347; labelled-row set sha256 unchanged; the 2019-06,
  2023-01 and 2026-06 windows bit-identical; tail 20 sessions NULL; active model set,
  backtest statuses (353 COMPLETED / 1 FAILED), artifact directories and the 36-row
  ledger unchanged. No production default changed.

### version 0.1.47

#### Added:

- **`sweep_stale_backtest_runs` (#6).** Reports `RUNNING` rows whose Celery task is missing
  for both `BacktestRun` and `ETFRotationBacktest`, reusing
  `apps/core/task_health.get_backtest_run_task_owner_state`. Dry-run is the default; `--fail`
  marks a row FAILED and `--restart` returns it to PENDING, both clearing `current_task_id`
  and `pending_control_action`. No beat schedule is added: automatic state changes on shared
  rows are a larger risk than the dead rows they would clean.

#### Verified:

- Full backend suite: **836 tests, all green**; frontend unchanged at 79. Earlier per-phase
  arithmetic in this batch is superseded by this full run. Six linked ledger rows; active
  model set unchanged; `ETFRotationBacktest` 353 COMPLETED / 1 FAILED.

### version 0.1.46

#### Added:

- **Activation sanity bound (#5).** `ModelVersion.save()` refuses `is_active=True` when a
  reported direction accuracy exceeds **0.75** or an IC exceeds **0.30**, naming the metric,
  the reading and the bound. Stock and ETF arms share the registry, so one guard covers both.
- **Archived artifacts cannot be pinned.** ETF `load_predictor_for_version` (LightGBM and
  LSTM) now refuses an `ARCHIVED` version with that word in the error, rather than the
  misleading "no READY row".
- **Migration `prediction.0007`** archives `lgb-3d-2026-04-11` (accuracy 0.9497) and
  `lgb-7d-2026-04-11` (0.8829). Both were `READY` but not active, so the serving set is
  unchanged: 3 LIGHTGBM + 1 LSTM + 1 ENSEMBLE.

#### Verified:

- Backend 841 -> 844 tests; frontend unchanged at 79.

### version 0.1.45

#### Added:

- **Pre-registered fold-shape adjudication (#70).** `gate.fold_shape_verdict` reads the
  per-fold ICs the ledger already stores, computes ICIR and the positive-IC fold share, and
  names the plan winner without using portfolio Sharpe. The six-cell batch (RULE/LGB/LSTM x
  rolling/expanding, panel 2016-01-29..2023-12-31, digest `7c7bb491bffb`) is in the ledger.
  Result: no ML arm passes ICIR >= 0.5; LGB prefers rolling, LSTM prefers expanding, and the
  difference between plans is smaller than the required effect.
- **Regime attribution (#68c).** `regime.py` builds the five declared macro inputs from the
  published snapshot with per-series lags, labels sessions with a data-available regime, and
  slices each measurement's fold blocks by regime. Yields stay `None` with
  `unavailable: yc_cb denied`; no recession/stagflation label is fabricated. All regimes in
  this batch hold >= 62 rebalances, so all are decidable; the numbers are descriptive only.
- **`report_etf_rotation_evidence --fold-shape --regime-table --preregistration`** render both
  tables from ledger rows; no panel run is repeated.

#### Changed:

- **`macro_risk_gate` gate-off path fixed.** The disabled branch referenced `lag_days` before
  assignment (introduced with the per-series lag change); it now returns the neutral
  `{'enabled': False, 'scale': 1.0}` unconditionally, with a regression test.

#### Verified:

- Backend 836 -> 841 tests; frontend unchanged at 79. Six linked ledger rows; active model set
  unchanged; `ETFRotationBacktest` 353 COMPLETED / 1 FAILED.

### version 0.1.44

#### Added:

- **IndexValuationDaily quality rules (#66).** `apps/etf_rotation/valuation_qc.py` runs exactly
  four checks -- PE/PB null rate, per-index date gaps against the ETF calendar, index coverage
  against the mapped universe, and staleness -- plus a spot-check table with a published
  plausibility range. `validate_data_quality` writes the findings to
  `etf_index_valuation_quality.csv`; `report_etf_index_valuation_quality` files the archivable
  report at `docs/reports/etf-index-valuation-quality-2026-10-27.md`.
- **Measured result:** 17,168 rows, 0 null PE/PB, 2 indices with date gaps, but only **6 of 299
  mapped indices** have valuation rows (2.01%). The values are plausible; the coverage is not.
  That is the checked reason the valuation family was terminated, not a remembered one.

#### Verified:

- Backend 834 -> 836 tests; frontend unchanged at 79.

### version 0.1.43

#### Added:

- **Three coverage denominators.** `build_etf_index_mapping` now reports coverage against
  (i) the ever-eligible pool (`is_eligible` snapshots -- the pre-registered denominator and the
  only one the 70% floor judges), (ii) names that ever entered a book (positions + signal
  selections), and (iii) today's rankable pool for continuity.
- **`measure_etf_coverage_bias`** measures the forward-return spread between funds that have
  each data flag and funds that do not, per date, and writes one evidence-ledger row plus
  `docs/reports/etf-coverage-bias.md`. On 2016-2023 (144,164 eligible snapshots): share-flow
  coverage 89.7% with a -0.10% spread on 51% of dates; valuation 14.5% / +0.02% / 53%;
  breadth 53.1% / +0.13% / 52% -- no systematic coverage bias, so the flow columns' null
  result is not an artefact of who has the data.

#### Verified:

- Backend 830 -> 834 tests; frontend unchanged at 79. One ledger row
  (`4f632932db70`); no model, backtest row or artifact written.

### version 0.1.42

#### Added:

- **Share-jump quality control.** `share_flow_qc` classifies each share change as `split`
  (adjustment factor moved), `unexplained` (no adjustment but >50% change) or `flow`.
  `ETF_SHARE_FLOW_ADJUST_FOR_SPLITS` (default **False**) drops split dates from the share
  history before the features are computed; with it off the features are bit-identical.
- **`report_etf_share_flow_quality`** files `docs/reports/etf-share-flow-quality.md`:
  854,170 rows across 811 funds, split **48**, unexplained **1,041** (0.12%), 169
  bar-without-share pairs, plus the per-month coverage table and empty-month list.

#### Verified:

- Backend 826 -> 830 tests; frontend unchanged at 79. The dividend channel (`fund_div` is now
  known to be available) is not wired yet; the issue stays open for that and the regime split.

### version 0.1.41

#### Added:

- **Per-series macro publication lag.** `MACRO_RELEASE_LAG_DAYS` (PMI 1d, CPI/PPI 9d, FX 1d,
  yields 2d) replaces the single 35-day constant in `macro_risk_gate`; an unknown series falls
  back to `MACRO_PUBLICATION_LAG_DAYS_FALLBACK=35`, which can only be too slow. The resolved
  lag is part of `to_parameters()`, so **the resume fingerprint changes** and old PAUSED rows
  restart; every `macro_history` entry carries `lag_days`.
- **A reusable TuShare entitlement probe.** `probe_tushare_entitlement` calls one tiny query
  per interface, classifies ok / ok-empty / denied / rate-limited / error, and writes a dated
  sheet. The 2026-10-27 run found `fund_div` and `shibor` available but **`yc_cb` and
  `monetary_policy` denied**, so bond yields stay NULL and no substitute is fabricated.
- **`macro_freshness()` and `sync_macro_rates`.** The helper reports the newest snapshot's age
  and whether it is stale (the dataset sat still for four months with no warning); the command
  writes the available SHIBOR fixings into `MacroSnapshot.metadata['shibor']` without adding
  fabricated yield columns.
- The shared `apps/core/tushare_client.py` now owns the client/retry seam; the ETF task keeps
  only its app-specific retry policy.

#### Verified:

- Backend 818 -> 826 tests; frontend unchanged at 79. Entitlement sheet:
  `docs/reports/tushare-entitlement-2026-10-27.md`. No database row is written by the probe.

### version 0.1.40

#### Added:

- **Artifacts record the stack that produced them.** `library_versions()` writes lightgbm,
  torch, numpy and scikit-learn versions into the LightGBM and LSTM artifact metadata, and
  every measurement ledger context carries the same block. A reading whose stack is unknown
  can no longer be compared with one whose stack is pinned by accident.
- `PinnedRuntimeTests` compares each pin in `requirements/base.txt` with the installed
  version and fails on a mismatch, so a rebuilt environment cannot drift silently.
- `docs/reference/ml-runtime.md` records the pinned set and the accelerator reality:
  LightGBM has no OpenCL device here (CPU only); torch in this WSL2 venv **has CUDA**
  (`torch.cuda.is_available()` is true, CUDA 13.0), so the LSTM can train on the GPU. A timing
  claim must name the accelerator it was measured on.

#### Verified:

- The nine ML/data packages were already pinned at the versions the venv resolves; this
  version makes that verifiable rather than assumed. Seed reproducibility and the 4-vs-14
  thread comparison still pass. Backend 816 -> 818 tests; frontend unchanged at 79.

### version 0.1.39

#### Added:

- **The P35 gate is read from the ledger, on its pre-registered criteria.** `--gate p35` on
  `report_etf_rotation_evidence` recomputes per-fold IC mean and ICIR from the per-block
  readings rows already store, keyed by (arm, label, fold plan, feature schema) so two schemas
  are never averaged together, and names the criterion that failed. No run is repeated.
- **`seed_variance_table`** reports Sharpe and IC mean/sd per (cell, seed count), so the
  seed-averaging claim has a table instead of a sentence.
- `_distribution` now carries `mean` and `sd` alongside the quantiles.

#### Numbers:

- Every ML cell fails the declared IC-mean threshold: the best is the 28-column LightGBM veto
  at **0.0424 / ICIR 0.6977**; the 24-column veto reads 0.0337/0.5937, the selectors
  -0.0183..0.0337, dd_rank -0.0177. The P35 no-go is now confirmed on the criteria written
  down in advance, not only on replication counts (report section 29; §17.2 carries a dated
  appendix, the old argument is left in place).
- Seed variance: the veto arm reads Sharpe 0.5400 at seeds=1 and 0.3372 at seeds=5 -- about
  0.2 of that pass was one lucky seed.

#### Verified:

- Backend 813 -> 816 tests; frontend unchanged at 79. No measurement was re-run and no curve
  changed.

### version 0.1.38

#### Added:

- **Fourth label: `label_downside_rank`.** Same safety ordering as `label_dd_rank` (least
  downside risk ranks 1.0) but built from `fwd_downside_deviation`, so a regression objective
  and a ranker no longer share one series. Migration `0021`; `--label` now accepts
  `rank_pct / top_bucket / dd_rank / downside_rank` on both the trainer and the CPCV path.
- **`LABEL_SCHEMA_VERSION`** joins artifact metadata and the ledger context. A label change
  moves it; the feature schema (a hash of the column list) does not move, and a test pins that
  the two are independent.
- **Ablation and label pivots.** `report_etf_rotation_evidence --label-table / --ablation-table`
  read `results.blocks[].mean_ic` and `results.sharpe.median` from ledger rows that already
  exist and print mean IC, ICIR and median Sharpe grouped by arm, label, feature set and
  schema. No run is repeated.
- Feature-set definitions (`FEATURE_SETS = {all, no_flow}`, `resolve_feature_set`): a subset
  gets its own schema hash automatically, so it can never share a table with the full set.

#### Known gap:

- The trainers and the CPCV path do **not** accept `--feature-set` yet -- training frames are
  assembled from `FEATURE_COLUMNS` internally -- so every ledger row carries
  `feature_set: 'all'` and the ablation matrix's feature-set axis has one column for now.
  #71 stays open for that wiring rather than shipping a flag that records but does not apply.

#### Verified:

- Backend 799 -> 813 tests; frontend unchanged at 79. Migration applied to the dev database;
  `makemigrations --check` clean. No curve changed: the new label is look-only and the pivots
  read existing rows.

### version 0.1.37

#### Fixed:

- **Every measurement path appends a ledger row.** The walk-forward and pinned-artifact CPCV
  paths wrote none, so they could not produce gate-admissible evidence and refused
  `--preregistration`. Both now build their context through one `measurement_context()` helper,
  record their blocks/folds, and accept a registration; `--grid` and single runs still refuse
  one because they still write nothing.
- A RULE walk-forward row records `ic_by_fold: [null, ...]` and says the IC is unmeasurable on
  that path. RULE fits no scorer, so zero would have been a fabricated reading.
- `report_etf_rotation_evidence` prints reads per panel start, so "how often has this panel been
  read" is answerable without counting rows by hand.

#### Verified:

- Backend 795 -> 799 tests; frontend unchanged at 79. No curve changed: this version only adds
  bookkeeping and makes `--preregistration` admissible where a row exists.

### version 0.1.36

研究计划收尾修正：台账接线、arm 隔离、折计划覆盖面，以及 §17.1 的可追溯性。

#### Fixed:

- **Two shadow arms shared one turnover book.** `previous_book` looked up the newest signal of a
  `signal_type` with no arm filter, so whichever arm ran second measured its turnover constraint
  against the other arm's holdings — the two books stopped being independent observations of the
  same panel, which is the only reason to run two. It now takes the arm; the production book
  (`arm=''`) reads exactly what it did before.
- **The pre-registration hash never reached the ledger.** `record_measurement` accepted one and
  nothing passed it, so all 29 rows said `preregistration: ""` and no verdict could be tied back
  to the criteria declared before the run — which is what the gate tightened in plan §9 requires.
  `--preregistration PATH` is now an option on `run_etf_rotation_backtest`, the sensitivity grid
  hands its file to every cell, and one shared digest helper keeps the ledger value and the
  report filename from disagreeing. A registration on a path that writes no ledger row is
  refused rather than silently dropped.
- **The ledger context did not describe the execution model.** A run behind a macro gate and a
  run without one shared a context, so the repeat counter — the only thing that shows how often
  this finite panel has been read — could not tell them apart. The context now carries the
  resolved `BacktestConfig` fields that move the curve (fee, band, capacity, Kelly, macro gate,
  selection knobs), resolved through the config so an unset flag and a default-valued flag are
  the same measurement. Rows written before this read as "defaults", so the count does not
  restart at the schema change.
- **`--fold-plan` only worked on the CPCV path.** `--walk-forward-steps` built expanding folds
  whatever was asked. It now accepts `expanding`/`rolling` and refuses `cpcv`, which means
  nothing on a path that selects parameters per fold; the flag defaults per path (`cpcv` for
  blocks, `expanding` for walk-forward) instead of one default serving both.

#### Changed:

- `report_etf_rotation_evidence` prints the pre-registration hash per row, warns how many rows
  carry none, and groups repeats with the same normalized context the writer uses.
- Report §17.1 is two tables split by feature schema (`eab79996d610` / `b6165919fbf3`), every
  row carrying its evidence-ledger id and pre-registration hash where one exists. The two
  selector rows with no ledger row are marked as untraceable instead of looking like the rest,
  and the cross-schema comparison the plan forbids is now impossible by construction.
- The BACKLOG "ML as a filter" entry is rewritten: it quoted the `purge=1` numbers (0.2906 vs
  0.2227) that §12 superseded and asked for the sensitivity round that has since run
  (`lgb-veto` 2/3, `lstm-veto` 1/3, failing at the 2018 start).

#### Added:

- Issues #65-#72, listed in BACKLOG under "research programme: what P18-P37 did not finish":
  coverage denominator and coverage bias, valuation quality gate, share-flow confounds, macro
  release dates and features, variance table and the P35 criteria, rolling per-fold IC, the
  remaining label options, and ledger coverage of the other measurement paths.

#### Verified:

- Backend 783 → 795 tests (twelve new: arm-scoped turnover incumbents, the execution-model
  context and its back-compatibility with rows that predate it, the registration digest and its
  three refusals and its forwarding from the sensitivity grid, rolling walk-forward folds, and
  the unregistered-row warning); frontend unchanged at 79.
- `manage.py check`, `makemigrations --check`, `export_documentation_facts --check` and
  `scripts/verify_local_stack.sh` clean; no migration in this version, so the dev database is
  unchanged.

### version 0.1.35

臂判别（P22）、标签 horizon 扫描（P25）、消融协议（P26）与成分广度数据层（P30）。

#### Added:

- **Arm discriminator (P22).** `ETFRotationSignal.arm` (migration 0018) joins the unique key,
  so two candidate books can publish on the same date instead of overwriting each other.
  `generate_etf_rotation_signal --arm`, `position_ledger.arm_of`, `live_track` books keyed
  `SHADOW:<arm>`, and `ETF_ML_SHADOW_ARMS` (one fail-closed entry per arm) make the shadow
  book able to observe several candidates without touching the production path.
- **Label-horizon sweep (P25).** `run_etf_rotation_backtest --cpcv-retrain --horizons 20,40,60`
  re-reads the same per-fold scores against price-based forward returns at each horizon
  (`rank_ic.forward_return_panel`), so IC decay is measurable without a second label column.
- **Constituent breadth (P30).** `IndexWeightSnapshot` (migration 0019) plus
  `sync_index_weight`, which splits a page that comes back at TuShare's cap instead of
  silently truncating. `features.attach_index_breadth` derives `idx_share_above_ma60`,
  `idx_ret_dispersion_20d`, `idx_mom_consistency` from `markets.OHLCV` as of D-1;
  `ETFFeatureSnapshot` gained the four columns (migration 0020).
- The valuation and breadth columns now actually reach the snapshot row: both are produced by
  an attach function after assembly, so `build_snapshot_models` and `_full_update_fields`
  read a shared `ATTACHED_FEATURE_COLUMNS` tuple instead of only `FEATURE_COLUMNS`.
- **LSTM capacity is configuration (P21).** `ETF_LSTM_{SEQUENCE_LENGTH,HIDDEN_SIZE,
  NUM_LAYERS,DROPOUT,EPOCHS,BATCH_SIZE,LEARNING_RATE,PATIENCE}` are real settings, resolved by
  `resolve_lstm_hyperparameters` (argument beats setting beats the old literal). Defaults
  reproduce the previous model exactly; an unusable value is refused by name.
- `ETF_ML_SHADOW_ARMS` is declared in `config/settings/base.py` (JSON list). It was read via
  `getattr` before, which meant a value in `.env` never reached the task.
- `scripts/verify_local_stack.sh` passes `PYTHON_BIN`/`PROJECT_ROOT` to the migration check;
  the child process only saw them unset, so the check always reported "PYTHON_BIN must be set".
- Threads buy time, not readings: the same `lgb-select` arm runs **92.3 s at 4 threads vs
  66.8 s at 14**, with identical per-block Sharpe and IC. A fixed seed is bit-reproducible
  (`LightgbmSeedReproducibilityTests`). GPU stays off -- the wheel/OpenCL probe fails.

#### Numbers:

- Label horizon, same scores: mean IC 0.0337 / 0.0308 / 0.0311 and **ICIR 0.5937 / 0.4561 /
  0.3952** at 20 / 40 / 60 sessions. Longer labels lose consistency, so the 20-session label
  stays and no training-label change is justified (report section 21).
- Constituent breadth: 116 indices / 2.97M weight rows, but only **53.2% of eligible rows**
  (53.1% inside 2016-2023) have breadth -- TuShare's `index_weight` has no 2016-2017 history
  for most thematic indices. Below the pre-registered 70% floor, so the three columns stay
  out of `FEATURE_COLUMNS`. On the covered rows `idx_share_above_ma60` correlates 0.83 with
  `ma60_ratio` (redundant), and the one orthogonal feature, `idx_mom_consistency`, has
  ICIR 0.13 against the 0.5 gate (report section 23).

### version 0.1.34

宏观 regime 闸门（报告 §20）。

#### Added:

- **Macro regime gate.** `BacktestConfig.macro_gate_pmi` / `macro_gate_scale` plus
  `macro_risk_gate`: while the latest *published* manufacturing PMI (a 35-day publication lag)
  sits below the threshold, risk-on exposure is multiplied by the scale and combined with the
  Kelly governor. Off by default (0), so earlier runs are bit-identical. CLI:
  `--macro-gate-pmi`, `--macro-gate-scale`. `state.macro_history` records every gated session.
- A test enforces that macro series never enter `FEATURE_COLUMNS`: a date-level value cannot
  rank funds, so it belongs in the gate and nowhere else.

#### Numbers:

- RULE with PMI<50 -> 0.5x exposure, same six blocks: median Sharpe 0.1881 -> 0.1283, positive
  blocks 83.33% -> **100%**, median maxDD 17.97% -> 16.95%, **worst block -6.31% -> -3.21%**.
  The gate does what a de-risking switch should; it fails R3' only because that criterion asks
  a risk control to beat the base strategy on return.

### version 0.1.33

份额流特征已启用并测量（报告 §19）。

#### Fixed:

- **`attach_index_valuation` served one ETF per index.** It mapped valuation rows through a
  reversed ``{index_code: etf}`` dict, so of the 170 ETFs tracking 沪深300 only one received a
  value. It now maps ETF -> index on the block and joins on ``index_code``; a test pins two
  ETFs sharing one index.
- **Background-run state misread.** Section 18 blamed a duplicate-key upsert on a pre-existing
  block defect; the real cause was two backfills running concurrently. Re-running a single
  process wrote 2,602,300 rows cleanly. Marker files must get unique names per run.

#### Changed:

- **Share-flow features are in the model input.** `share_growth_5d/20d`, `flow_x_mom` and
  `has_share_flow` joined `FEATURE_COLUMNS` (24 -> 28) after the backfill showed 95.8%
  coverage of eligible rows.

#### Numbers:

- Adding the flow features moved the LightGBM selector from -0.1041 to -0.3607 and the veto
  arm from 0.5400 to 0.3801 (median Sharpe, same blocks). Both changes sit inside the ~1
  Sharpe start-to-start noise band, so the honest reading is "no measurable gain", not
  "harmful". Per-block rank IC barely moved, i.e. the new columns are largely redundant with
  the existing momentum and turnover features.

### version 0.1.32

研究计划 Phase 31/33/34/35/36（份额流、滚动对比、seed 平均、决策门）。
数据：`docs/reports/etf-rotation-cpcv-model-comparison-2026-10-25.md` §15-§18。

#### Added:

- **`--fold-plan expanding`**, so a rolling-vs-expanding comparison shares one validation
  calendar and differs only in training-window shape.
- **`--seeds N`**: N boosters per fold with different seeds, scores averaged by
  `_mean_scorer`. Variance reduction, not a bigger model.
- **`ETFShareDaily` + `sync_etf_share` + `attach_share_flow`**: daily creation/redemption
  flow for 811/811 pool funds (854,170 rows, 100% coverage) with `share_growth_5d/20d`,
  `flow_x_mom` and a coverage flag, all lagged one session.

#### Fixed:

- **Two many-to-many joins in the feature attachments.** Both `attach_index_valuation` and
  `attach_share_flow` mapped dozens of history rows onto one sparse block session; without a
  per-session dedupe the merge was a cartesian product (a 2-row block returned 2,000 rows).
  Both now dedupe, validate and assert the row count. A regression test pins it.

#### Numbers:

- Rolling vs expanding, same blocks: RULE reads identically (0.0791) under both, LightGBM
  goes from -0.7320 (expanding) to +0.4945 (rolling) -- but the pre-registered grid across
  three panel starts passes only **1/3**, so that is a boundary artefact.
- Seed averaging on the veto arm: median Sharpe 0.5400 -> 0.3372 with consistency unchanged,
  i.e. roughly 0.2 Sharpe of the earlier result was one lucky seed.
- **The instrument is the bottleneck**: RULE, which has no learned parameters, reads 0.0791 /
  0.4460 / -0.5284 across three panel starts. Six blocks of ~20 rebalances cannot resolve a
  0.1-0.5 effect. P35 is therefore no-go for a reason that has nothing to do with models.
- Share-flow columns are **switched off** pending the duplicate-key defect those columns
  exposed in the assembled block (report section 18).

### version 0.1.31

研究计划 Phase 27-29（指数映射、估值接入、估值特征）。结果：
`docs/reports/etf-rotation-cpcv-model-comparison-2026-10-25.md` §14。

#### Added:

- **ETF -> tracked index mapping.** `ETFIndexMapping` plus `build_etf_index_mapping`,
  which matches `fund_basic`'s `benchmark` text against the 9,575-name `index_basic`
  catalogue (longest name wins, composite benchmarks marked `partial`). 1,474 of the 1,715
  pool ETFs resolve (85.9%), above the pre-registered 70% floor. Coverage report:
  `docs/reports/etf-index-mapping-coverage.md`.
- **Index valuation ingestion.** `IndexValuationDaily` plus `sync_index_valuation`: one call
  per mapped index, retries with backoff, `--only-missing` for resumes.
- **Valuation features (built, switched off).** `features.attach_index_valuation` adds
  `idx_pe_pct_3y`, `idx_pb_pct_3y`, `idx_turnover_z` and `has_index_valuation`, all as of
  D-1, with the rolling percentile on the index's own history. Migration `0015`.

#### Decided:

- **The valuation feature family stops here.** TuShare's `index_dailybasic` covers six broad
  indices only: 292 of the 298 mapped codes return empty frames (verified through the MCP
  client too, so it is coverage, not throttling), which reaches 207/1,715 = **12.1%** of the
  pool. A model trained on a column that is 88% missing learns whether a fund has a
  broad-benchmark mapping, not a valuation signal. The four columns stay on the model as
  NULL and out of `FEATURE_COLUMNS`; the mapping table and the attach path are kept because
  a source with real coverage (or the P30 breadth work) can reuse them.

### version 0.1.30

研究计划 Phase 20/24/33/37（敏感性格栅、下行标签、闸门收紧）。数据：
`docs/reports/etf-rotation-cpcv-model-comparison-2026-10-25.md` §13。

#### Added:

- **Pre-registered sensitivity harness.** `measure_etf_rotation_sensitivity` refuses to run
  without a pre-registration file, refuses any grid cell the file does not declare, and
  requires the baseline arm to be in the grid. Results are aggregated per arm with the
  pre-registered three legs and a "passed in k/n panel starts" verdict; the file's sha256 is
  written into the report name. First grid: `docs/reports/sensitivity/sensitivity-veto-2026-10-25-604e01283f7c.md`.
- **Downside labels.** `fwd_max_drawdown`, `fwd_downside_deviation` and `label_dd_rank` (the
  safety rank: smallest drawdown ranks 1.0) plus a `fwd_downside_deviation` builder that does
  not pad missing bars; `--label {rank_pct, dd_rank}` on both the trainer and the CPCV
  retrain path, LightGBM only. Migration `etf_rotation/0012`; the full panel was recomputed
  (2,602,300 rows, 350,851 labelled).

#### Changed:

- **The gate tightened (plan section 9).** A CV pass now needs replication across >= 2 veto
  models or >= 2 panel starts, a purge >= the label horizon, and a ledger record carrying a
  pre-registration hash. The older "all three legs and done" wording is marked superseded.

#### Numbers:

- Sensitivity grid, three panel starts, fixed 20% quantile: `lgb-veto` passes 2/3 (fails
  2018 at -0.4900 against RULE 0.2306), `lstm-veto` passes 1/3. **The veto effect does not
  replicate**, so the 2016 reading in section 12 was a boundary artefact and the arm does
  not qualify for forward observation.
- Downside-label veto arm: median Sharpe -0.2292, positive blocks 50%, median maxDD 13.26%
  (the lowest of any arm) against RULE's 0.1881 / 83.33% / 17.97%. Predicting risk does
  reduce drawdown and destroys return; the hypothesis is falsified on the return side.

### version 0.1.29

研究计划 Phase 18-23（证据修正与测量基础设施）。计划：
`docs/plans/etf-rotation-next-phases-2026-10-24.md` §8-§9；数据：
`docs/reports/etf-rotation-cpcv-model-comparison-2026-10-25.md` §12。

#### Fixed:

- **CPCV purged one session instead of the label window.** `CPCV_LABEL_HORIZON = 1` meant
  a training date up to 19 sessions before a held-out block carried a `fwd_return` computed
  from bars *inside* that block, so a fold model was fitted on the answer key.
  `resolve_cpcv_purge` now gives RULE a one-session purge and an ML arm its
  `ETF_LABEL_HORIZON_DAYS`, and `--cpcv-purge` may raise the value but never lower it.
- **The purge also moved the block boundaries.** `combinatorial_purged_folds` truncated the
  panel tail by `horizon_days`, so a different purge re-partitioned the data and two arms
  could not be read side by side. `panel_tail_days` pins the layout to the label window:
  RULE (purge 1) and an ML arm (purge 20) now land on identical blocks.

#### Added:

- **Rolling folds.** `walk_forward.rolling_folds` keeps the expanding plan's validation
  calendar but trains on a fixed-length window that slides (`--fold-plan rolling`,
  `--rolling-train-days`, default 750 sessions). No embargo parameter: every training date
  is before its block by construction.
- **Measurement ledger.** `apps/etf_rotation/evidence.py` appends one JSON line per
  measurement (panel, fold plan, purge, embargo, arm, model, feature schema, label horizon,
  results, preregistration hash) to `docs/reports/evidence/etf-rotation-measurements.jsonl`;
  `report_etf_rotation_evidence` renders it and counts how often a context has been read.
  The panel is finite, so a repeat has to be visible.
- **LightGBM thread setting.** `ETF_LGB_NUM_THREADS` (default `cpu_count - 2`, capped at 16)
  replaces the hard-coded `num_threads: 4`; `ETF_LGB_PARAMS` still wins. `device`,
  `device_type`, `gpu_use_dp`, `gpu_platform_id` and `gpu_device_id` joined the native
  parameter allow-list, so a GPU-capable wheel can be selected from settings. The installed
  wheel has no OpenCL device, so LightGBM stays on CPU.

#### Numbers (same six blocks, purge 20 for ML, purge 1 for RULE):

| arm | median Sharpe | positive blocks | median maxDD | worst block |
| :--- | ---: | ---: | ---: | ---: |
| RULE | 0.1881 | 83.33% | 17.97% | -6.31% |
| LightGBM selector | -0.1041 | 50.00% | 18.44% | -13.82% |
| LSTM selector | 0.1177 | 66.67% | 19.32% | -13.72% |
| RULE + LightGBM veto | 0.5400 | 83.33% | 16.78% | -17.62% |
| RULE + LSTM veto | 0.0841 | 66.67% | 19.09% | -21.93% |

Both selector arms still fail; the LightGBM veto arm still passes and is stronger than
under the leaky purge (0.2906 -> 0.5400); the LSTM veto arm still fails, so the "ML as a
filter" hypothesis remains unreplicated. RULE stays in production, no model is activated.
Rolling folds, 2016-2026 with a 750-session window: LightGBM median Sharpe -0.2640 over six
folds (a tuning reading - the panel reaches 2026).

### version 0.1.28

holdout 释放、按折重训与四臂复赛。记录：
`docs/plans/etf-rotation-next-phases-2026-10-24.md` §8；
数据：`docs/reports/etf-rotation-cpcv-model-comparison-2026-10-25.md` §11。

#### Changed:

- **The 2024-2026 holdout was released into the training pool (2026-10-25).** It had
  already been read twice (the §7.7 weighting adjudication and the Phase D gate), so it
  could no longer serve as a clean test set, and keeping it out of training bought
  nothing. `LOCKED_HOLDOUT_START` became `RELEASED_HOLDOUT_START` plus
  `HOLDOUT_RELEASED_ON` in both `run_etf_rotation_backtest` and
  `sweep_etf_rotation_lstm`: a window reaching 2024-01-01 is now **labelled** a tuning
  measurement instead of being refused, and the label is printed on every path. The
  `--allow-holdout-overlap` escape hatch was retired with the guard it escaped. What the
  release does not buy back is an out-of-sample claim: the sealed forward window
  (the live ledger, accruing from 2026-10-25) is the only honest one left.
- **`train_etf_rotation_model --no-activate`.** The trainer defaults to `activate=True`,
  so the first post-release retrain would have silently become the serving model -- the
  exact state the activation gate forbids. The flag reaches both trainers and
  `register_ensemble_version`, and the report prints the resulting activation state.

#### Added:

- **Pinned shadow signals.** `signals.pinned_predictors` loads a named READY artifact
  without touching `is_active`, `generate_rotation_signal(model_version=...)` scores with
  it and records the key in `metadata['model_versions']`, and
  `generate_etf_rotation_signal --model-version` exposes it. `ETF_ML_SHADOW_MODEL` now
  accepts `LSTM:<version>` (a bare model type still resolves the active row). Before this,
  starting a shadow and passing the activation gate were the same action -- so neither
  could happen first.
- **Per-fold retraining for the CPCV rematch.** `walk_forward.train_dates_for_any_fold` /
  `validation_blocks_for_any_fold` read the split from either fold shape;
  `train_lightgbm.train_fold_predictors` fits one booster per fold;
  `train_lstm.train_walk_forward(folds=..., capture_fold_predictors=True)` returns the
  per-fold scorers. `run_etf_rotation_backtest --cpcv-retrain` then scores each held-out
  block with a model trained on its complement and discards it: no `ModelVersion` row, no
  artifact, no activation. RULE is allowed in the same mode so the baseline is measured
  the same way. A leak assertion refuses a fold whose training dates touch its own block.
- **`scripts/_check_migrations.sh`**, called by `verify_local_stack.sh`/`.ps1` and by
  `run_backend.sh`: a committed-but-unapplied migration now fails startup. On 2026-10-25
  four migrations were merged and never applied locally; every test passed (the test
  database is built from them) and the SPA showed only "ETF data failed to load".

#### Numbers:

- Per-fold rematch, 2016-01-29..2023-12-31, six blocks, each scored by a model that never
  saw it: RULE median Sharpe 0.2227 / 83.33% positive blocks / median maxDD 17.97%;
  LightGBM -0.0136 / 50.00% / 9.35%; LSTM see the report. **RULE stays**: the ML arms lose
  on return and consistency and win only on drawdown.
- **Fourth arm (RULE selects, ML vetoes) measured.** `--cpcv-retrain --cpcv-hybrid --model X`
  plus `--ml-veto-quantile` (fixed 0.2) removes the names the fold model likes least before
  RULE's own selection: LightGBM veto -> median Sharpe 0.2906 / 83.33% positive blocks /
  median maxDD 15.62% (beats RULE's 0.2227 / 83.33% / 17.97%); LSTM veto -> 0.1515 /
  83.33% / 17.99% (**worse** Sharpe). Two veto models, opposite answers: the "ML as a
  filter" hypothesis is supported by one arm and contradicted by the other, so it does not
  justify a production change. The engine side is `RotationConfig.ml_veto_quantile` plus a
  `__ml_score` column the backtest engine attaches per session.
- Post-release artifacts, both registered **inactive**: `etf-lgb-20d-lambdarank-2026-09-17-post-release`
  (pooled rank IC 0.0648, 5/6 folds positive) and `etf-lstm-2026-09-17-post-release`
  (0.0318, 4/6).

### version 0.1.27

Phases 6-12 of the ETF rotation follow-on work. Plan and full record:
`docs/plans/etf-rotation-next-phases-2026-10-24.md`.

#### Added:

- **Capital-base share sizing for the live ledger.** `ETF_SIM_CAPITAL_BASE`
  (default 1,000,000) turns each new signal leg's target weight into a whole-lot
  share count (`floor(base x weight / price / 100) * 100`), so
  `mark_etf_rotation_positions_daily` can state a yuan `pnl` instead of only a
  price return. `0` restores the previous `shares=NULL` / `pnl=NULL` behaviour.
  A carried holding keeps the shares it was opened with: a carry-forward
  refreshes the target weight, not the position's history.
- **Combinatorial purged cross-validation.** `walk_forward.combinatorial_purged_folds`
  cuts the panel into blocks, holds out every combination of `test_blocks`, and
  builds each training set by purging label-window overlap and embargoing the
  sessions after a held-out block. `audit_combinatorial_folds` re-derives and
  checks the plan. The CLI surface is
  `run_etf_rotation_backtest --cpcv-blocks N --cpcv-test-blocks K --cpcv-embargo D`:
  ephemeral, single-configuration, and it refuses any window reaching 2024-01-01.
- **ML rematch shadow book.** `ETFRotationSignal.SignalType.SHADOW` plus
  `ETF_ML_SHADOW_MODEL` (empty by default). When set, a 19:50 beat task writes a
  second daily signal under `SHADOW`; the ledger tracks it as its own book. The
  signal and position endpoints hide it unless `?signal_type=SHADOW` is passed,
  so production reads cannot mix in rematch performance. The task is fail-closed:
  an ML type with no active `ModelVersion` writes `REFUSED/model_registry_missing`
  and raises rather than degrading to the RULE blend.
- **Forward-track report and drift alert.** `report_etf_rotation_live_track` is a
  read-only per-book summary (realised/unrealised pnl, win rate, mean return).
  With a declared reference (`ETF_LIVE_REFERENCE_BACKTEST_ID`) it compares the
  live closed-trade distribution against that row and can write an asset-less
  `LIVE_DRIFT` alert event; the monthly beat task is the only caller that passes
  `--alert`. The report has no write path for signals, positions or parameters.

#### Changed:

- **`max_positions` default 5 -> 3**, aligning the live default with the
  production reference row 256 (`p3`) and the §7.7 holdout book. This is an
  alignment, not evidence that p3 is better: the §7.12 walk-forward selected
  p3/p3/p5/p8 across its four folds. Five sites now agree -
  `ETF_MAX_POSITIONS`, `DEFAULT_MAX_POSITIONS`, `RotationConfig`,
  `BacktestConfig` (now reads settings) and both model columns; `train_lstm`'s
  Top-N fallback follows. A deployer's `ETF_MAX_POSITIONS` override still wins.
- **Kelly and cash-yield knobs are backtest columns** (`kelly_fraction`,
  `kelly_cap`, `kelly_floor`, `kelly_lookback_trades`, `cash_yield_annual`,
  migration `etf_rotation/0009`). `--queue` can now carry a sized book. Defaults
  `0 / 1.0 / 0 / 60 / 0` reproduce the pre-promotion engine bit for bit; the
  resume fingerprint changes, so old PAUSED rows restart from the beginning.
- **`/etf/backtests/` accepts `?dedup_track_index=true|false`.** The 2026-10 rows
  written while `--no-dedup-track-index` was silently applied self-describe in
  that column; `true` reads the production-rule rows alone without hiding the
  intended dedup-off control when no filter is passed.
- `position_fees_paid` on a closed trade now carries a reader caution at the
  point it is written: pre-0.1.23 rows hold commission only, so cross-generation
  comparisons should use `total_fees` / `total_slippage_cost`.

- **Pinned-version inference for the ML rematch.** `load_predictor_for_version`
  in both trainers loads a READY artifact by version string while ignoring
  `is_active`, so a candidate can be measured without being deployed, and
  `run_etf_rotation_backtest --cpcv-blocks --model LIGHTGBM --model-version <v>`
  scores with it. `apps/etf_rotation/rank_ic.py` reports per-block Spearman IC
  next to the portfolio metrics (IC is signal quality, not alpha). A load never
  flips `is_active`; the tests pin that.

- **LSTM backtests no longer look ahead.** `rotation_engine._call_predictor` used
  to drop the `date` column, so the LSTM scorer (whose contract needs each row's
  as-of date to assemble its trailing window) fell back to the newest eligible
  snapshot for every historical session. The as-of date now travels with the
  scoring frame; LightGBM reindexes to its trained columns, ignores the extra
  key, and produces identical numbers. The fix has a test, and the LSTM CPCV arm
  logs zero "no date column" warnings. Phase D's stored LSTM numbers (row 209)
  were produced through the old path and must not be quoted as valid
  measurements; re-measuring them would re-query the spent holdout.

#### Notes:

- Migrations `etf_rotation/0010` (default 3), `0011` (SHADOW choice) and
  `analytics/0009` (LIVE_DRIFT choice) are column-default/choice changes only;
  no data migration and no existing row is rewritten.
- **CPCV evidence is now on the record.** The row-256 distribution and the
  p3-vs-p5 comparison ran against the dev panel; both are in
  `docs/plans/etf-rotation-next-phases-2026-10-24.md` §7.9/§7.10. p3 stays the
  default: p5 wins on median Sharpe and median drawdown but loses positive-block
  share (66.67% vs 83.33%), so the pre-registered three-leg rule did not fire.
- **The ML rematch now has a verdict, and it is a loss.** LSTM was adjudicated and
  failed the CV leg: Sharpe median 0.1238 vs RULE 0.1620, positive blocks 66.67%
  vs 83.33%, median drawdown 15.93% vs 17.96% (only the drawdown leg won). Its
  serving artifact is fold 5, trained through 2022-10-21, so blocks 1–5 were
  in-sample and block 6 was genuinely out of sample — the loss stands despite the
  advantage. The LightGBM arm is not adjudicable: its artifact was trained
  through 2023-11-30, covering every measured block, so its Sharpe 1.5–3.3 is
  in-sample fit. No `ETF_*` model version was activated, and the Phase 5
  ML-via-API surface is still not built.
- **Consolidated CPCV report.** `docs/reports/etf-rotation-cpcv-model-comparison-2026-10-25.md`
  puts all four arms (RULE p3, RULE p5, LightGBM, LSTM) in one place with a validity
  verdict per arm, the pre-registered criteria and their outcomes, and a cross-check
  against the registry's own holdout `deployment_note` records — which is what settles
  "the LightGBM numbers look great": that same artifact scored alpha −0.0141 against
  RULE's +0.1821 on data it never saw.
- The next live signal run will write shares and a `p3` book; until it runs, the
  ledger keeps rendering `--` for realised pnl, which is expected.
- Backend suite 650 -> 704. Frontend 77 -> 79.

### version 0.1.26

#### Added:

- **Live simulated ledger.** A new `mark_etf_rotation_positions_daily` command,
  Celery task and beat entry (20:15 on trading days, after the 19:45 signal)
  marks every OPEN leg at the newest close on or before the mark date. A leg the
  newest signal of its type no longer selects is closed at that bar with
  `exit_date`, `exit_price`, `pnl`, `return_pct`, `status=CLOSED` and
  `exit_reason='DISPLACED_BY_SIGNAL'`; `pnl` is
  `(exit − entry) × shares − both commissions`, or null when the leg has no
  shares (price return is still recorded). Neither bars nor signals after the
  mark date are ever read, so a backdated `--date` cannot use a future signal.
- **Carry-forward in signal regeneration.** A fund the new signal still selects
  is updated in place (weight and metadata) instead of being deleted and
  reopened; the summary and diagnostics gain `positions_carried`.
- **Live ledger card on `/etf`.** Realised PnL (summed from CLOSED rows alone),
  win rate, closed count, closed-trade details and recent signals; the positions
  table shows the latest price and unrealised PnL from `metadata.live_mark`.

#### Changed:

- `ETFRotationPosition` gains `exit_reason` and a `(status, exit_date)` index
  (migration `0008`). Neither is part of `to_parameters()`, so the resume
  fingerprint is unchanged.
- Regeneration now deletes only OPEN rows of the same `signal_type`; CLOSED
  history is preserved across signal regeneration.

#### Verified:

- Backend 645 → 650 tests; the five new ones pin displaced-leg close arithmetic,
  carry-forward, closed-history preservation, cumulative PnL from CLOSED rows
  alone, and the absence of any post-mark-date read. Frontend 76 → 77.
- `makemigrations --check` clean; frontend `tsc --noEmit` and lint/build
  baselines clean. No manual browser click-through was performed.
- The 12 OPEN position rows in the dev database — including the duplicates that
  pre-carry-forward regeneration produced and two stale 2018-12-28 rows — were
  deleted; the table is empty until the next signal runs. CLOSED history is
  untouched (there was none).

### version 0.1.25

#### Added:

- **RULE walk-forward, CLI-only.** `--grid --walk-forward-steps N` builds
  expanding folds over the session calendar, scores the full 144-configuration
  grid on each fold's training window only, selects by Sharpe (lower turnover
  breaks a tie), and trades those parameters in the following validation block.
  Nothing is persisted: `--backtest-id`, `--queue`, cost flags and non-RULE
  models are refused, and `--grid-plan` prints the plan without executing it.
  A short panel loses folds rather than gaining invented boundaries, and each
  fold's own rebalance count is printed because it is the reading floor.

#### Verified:

- 2016–2023, four folds: every fold has at least 20 out-of-sample rebalances
  (20/21/21/20). The reference configuration (row 256: BIWEEKLY / p3 / mom120 /
  absolute momentum off / equal) was selected in **0 of 4** folds; all four
  winners were MONTHLY + mom120, varying positions 3/5/8, absolute filter 2 on /
  2 off and weighting 3 equal / 1 score. The reference parameter set is therefore
  window-specific; **no default was changed**.
- N=6 was attempted first and abandoned under the pre-declared guardrail: fold 1
  produced only 14 out-of-sample rebalances.
- Full table and reading in plan §7.12.
- Backend 641 → 645 tests; frontend unchanged at 76.

### version 0.1.24

#### Added:

- **No-trade band at execution.** `drift_band_fraction` leaves a rebalance delta
  alone when it is below `max(0.5% of equity, fraction x target notional)`, so a
  book is not churned back to target over noise. Mandatory exits (`rotated_out`)
  are never suppressed, and `report['counters']['band_suppressed_deltas']` counts
  what the band caught. On the reference configuration a 2% band suppresses 49
  drift fills (364 → 323) and 41 commissions; a 1% band never binds because its
  threshold sits below the 0.5% minimum-trade floor. **Default 0.0: no curve
  changes.**
- **Capacity scaling at plan time.** `liquidity_mode='scale'` clips each leg to
  `adv_participation_cap` times trailing daily turnover instead of rejecting it;
  the freed weight is reallocated to the other legs up to their own caps before
  the defensive fallback, and a leg with no measurable turnover is still
  rejected. `report['capacity_scalings']` records every clipped leg.
  **Default `reject` / cap 0.0: the historical floor screen, unchanged.**
- **CLI flags** `--drift-band-fraction`, `--liquidity-mode`,
  `--adv-participation-cap`. `--grid` refuses them, since a sweep must share one
  execution model.

#### Changed:

- `BacktestConfig` grows three fields and `to_parameters()` records them, so the
  resume fingerprint changes; a PAUSED row written before this version restarts
  from scratch. Migration `0007` adds the three columns with defaults that
  reproduce every earlier run bit for bit.
- The defensive sleeve's idle-cash check is now `_idle_defensive_check`, shared
  by both liquidity modes; its rejection record, counters and cash fallback are
  unchanged.

#### Verified:

- Row 256 rerun under the new defaults: equity curve (1,926 points) and all 597
  fills byte-identical to the persisted row.
- Band evidence on the tuning window, both fee models, is in plan §7.11: 2% band
  is error-level (+0.19pp/+0.22pp return, +0.07pp/+0.04pp drawdown,
  +0.0005/+0.0006 Sharpe), so no default was changed.
- Backend 636 → 641 tests; frontend unchanged at 76.

### version 0.1.23

#### Added:

- **The backtest report explains its own turnover.** `report['turnover']` splits
  filled BUY+SELL notional by fill reason — `rebalance_up/down` is drift,
  `rotated_out` is a discretionary swap — and annualises each bucket exactly like
  `turnover_annual`. On the reference row it is 11.60x drift / 11.25x
  discretionary (22.85x total), so roughly half of the headline turnover is the
  book drifting rather than the selection layer trading.
- **One rebalance record per built plan.** `report['rebalances']` carries the
  selection layer's own `mode`, `swaps_used`, entries, exits, refills and
  displacements for every plan, including plans that filled nothing (213 on the
  reference row). This is the only place a "kept the book" decision is visible.
- **Sub-window facets.** `report['sub_windows']` cuts the persisted equity curve
  into three equal, non-overlapping blocks, each with return, max drawdown,
  Sharpe and turnover, so a full-window Sharpe cannot hide a dead regime. The
  reference run's third block (2021-05-14..2023-12-29) is -4.99% with 34.33%
  drawdown and 29.19x turnover; block 2 supplies almost all of the +99.69%.
- **The report names the model that scored the run.**
  `report['model_versions']` is `{'RULE': None}` for a rule run. ML loaders attach
  their `ModelVersion` id, version and type to the predictor callable; the scoring
  metadata carries that into the report, so it names the version that actually
  ranked the run instead of re-querying "whichever row is active now". ENSEMBLE
  records every source, and a skipped source is an explicit `None`.
- **Counters for the commission floor and the future no-trade band.**
  `min_commission_bound_fills` (113 on the reference run) and
  `band_suppressed_deltas` (0 until Phase 3) are in `report['counters']`.
- **The cost model is a CLI surface.** `--commission-rate`, `--min-commission`,
  `--slippage`, `--liquidity-floor-multiple` and
  `--min-trade-notional-fraction` run one configuration under an explicit cost
  model. `--grid` refuses them because every grid row must share the same model,
  and `--backtest-id` refuses an explicit value that disagrees with the row.
- **`min_trade_notional_fraction` is a column.** The 0.5% delta threshold was
  hardcoded in `_execute_plan`; it is now a `BacktestConfig` field, an
  `ETFRotationBacktest` column (migration `0006`, default 0.005) and a CLI flag.
  The default reproduces the old behaviour bit-for-bit; changing it changes the
  resume fingerprint, so a paused legacy row restarts from scratch.

#### Changed:

- **A closed leg's `position_fees_paid` now includes slippage.** It used to sum
  commissions only while `pnl` already carried the slipped execution price. On
  the reference row the 233 closed legs now report 168,901.10 (39,243.23
  commission + 129,657.86 slippage) instead of 39,243.23. `pnl`, cash and the
  equity curve are bit-identical; only the fee line moved. Rows written before
  this version keep the old field and are **not backfilled** — the old value never
  stored the split, so use the `total_fees` and `total_slippage_cost` metric
  columns for cross-version comparisons.

#### Verified:

- The reference configuration (row 256) reruns bit-identically: 1926 equity
  points and 597 fills with the same SHA-256 digests, 213 rebalances, 113
  floor-bound fills, commission 39,524.03 and slippage 130,592.93. The only
  changed stored field is the closed-leg fee line described above.
- Fee sensitivity on the same configuration: 万三/免五 versus 万一/不免五 is
  39,524.03 versus 13,805.52 commission, 113 versus 128 floor-bound fills,
  Sharpe 0.5357 versus 0.5547, total return +99.69% versus +105.88%. A
  single-window observation, not a reason to change a default.

### version 0.1.22

#### Added:

- **Every signal attempt leaves a row.** `ETFRotationSignalRun` (migration
  `0005`) is append-only evidence with `outcome ∈ OK|REFUSED|FAILED|FEED_STALE`,
  `reason_code`, a JSON `diagnostics` block, `task_id` and `duration_ms`. The
  command writes exactly one row per attempt; a refusal is persisted **and then
  re-raised**, so Celery still reports the task as FAILED while the next operator
  can see *which* input was empty. `diagnostics` names the newest snapshot, bar
  and benchmark dates, the benchmark/feature lag in sessions, the eligible row
  count and the null count of every feature the scorers need, so
  `no_eligible_rows` is no longer a sentence without a cause. `--dry-run` writes
  nothing, and a ledger failure is logged rather than allowed to mask the signal
  error.
- **A feed-health watchdog.** `check_etf_rotation_feed_health` runs at 17:45Z
  (before the 19:45Z signal) and compares the benchmark and the newest eligible
  feature snapshot against the newest `ETFDaily` bar. A lag writes one
  `HEALTH/FEED_STALE` row naming the lagging feed; a current feed writes nothing.
  A completely absent benchmark or feature snapshot is also stale rather than
  "lag zero", so a feed that never synced cannot pass the check. The row is
  self-clearing in the API: it is only reported while its date equals the newest
  bar, so yesterday's defect does not alarm forever.
- **Feed alerts reuse the alert plumbing.** `AlertRule.asset` and
  `AlertEvent.asset` are nullable, `condition_type` gains `FEED_STALE`, and
  `check_alert_rules` seeds an asset-less `ETF data feed health` rule whose
  channels come from settings. Dispatch, cooldown and the serializers'
  `asset_symbol`/`asset_name` are null-safe; the alert center names such events
  "data feed health" instead of rendering a null asset.
- **The freshness endpoint reports the attempt, not only the row.**
  `/etf/signals/freshness/` now returns `last_attempt` and `feed_stale`
  alongside `is_stale`. The `/etf` card warns on any non-`OK` attempt — a refused
  job that wrote no signal is visible — and separately on a defect at the newest
  bar. The defensive-asset dropdown blanks its 20-day turnover once the
  underlying snapshot is more than five sessions behind the newest bar.

#### Fixed:

- **The beat schedule's entry formatting.** The ETF block in
  `config/settings/base.py` carried malformed indentation around the new
  watchdog entry; it is rewritten so both ETF jobs are plain `crontab(...)`
  dictionaries and `manage.py check` can read the schedule.

### version 0.1.21

#### Added:

- **The `/etf` page says what data it is standing on.** `GET
  /api/v1/etf/signals/freshness/` (`apps/etf_rotation/views.py:463`) compares the
  newest signal's `signal_date` against the newest **eligible**
  `ETFFeatureSnapshot` and answers `lag_sessions` / `is_stale`; the signal card
  renders the as-of date, the row's `created_at` as "generated" and `updated_at`,
  and a warning banner the moment the pool has moved on without it. This is the
  answer to the question the page used to invite: the date on the card was never
  the model's generation date -- it is the trading session the features stop at,
  and generation is a separate timestamp. Unknown freshness now degrades to
  "unknown" rather than to a confident date.
- **`metadata.config` is a panel, not a caption.**
  `frontend/src/pages/EtfRotationPage.tsx:260` renders
  `Object.entries(metadata.config)`, so the rebalance frequency, position count,
  lookback, absolute-momentum gate, weighting mode and the two selection
  constraints appear from whatever the engine actually recorded, and a knob added
  later needs no frontend edit. The `RULE` chip is derived from the same metadata
  instead of being a hardcoded string, so the tag and the parameters cannot drift
  apart the way they had.
- **One fund per tracked index, and a cap per category**
  (`apps/etf_rotation/etf_universe.py` `track_index_key`, migration `0004`).
  `ETFUniverse.track_index_key` normalises the seven benchmark spellings TuShare
  uses, `dedup_track_index` (default on) keeps one wrapper per index and
  `max_per_category` (default 2) bounds a single sector, and the tie-break is now
  score → shares outstanding → `ts_code` rather than score → ticker string. The
  trigger was the 2026-10-20 book, in which four of five legs were bank ETFs and
  two had byte-identical scores.
- **份额 is in the database.** `pro.fund_share` feeds
  `shares_outstanding` / `share_date`, refreshed by `sync_etf_fund_shares` on
  Sunday 18:10Z on the `ops` queue, so the tie-break and any later capacity
  reasoning have a real number instead of a guess.
- **`invvol` weighting** (`rotation_engine.allocate_weights`): legs get
  `w_i ∝ 1/max(vol_i, ε)` clamped to `[0.5x, 1.5x]` of equal weight, and the mode
  degrades to `equal` with the reason written into `weight_method` when the
  volatility column is missing -- the same no-silent-zero rule `_rule_scores`
  already follows. The choices are in sync in all four places that carry them
  (`models.Weighting`, the serializer, the engine, the workbench form).
- **A fractional-Kelly exposure governor, off by default**
  (`apps/core/finance_metrics.py:payoff_ratio`, `kelly_fraction` / `kelly_cap` /
  `kelly_floor` / `kelly_lookback_trades`). It sizes the *whole book*, not each
  leg, from trades closed strictly before the session being sized, and publishes
  its state in `report['counters']['exposure_governor']` (win rate, payoff,
  `kelly_full`, mean scale, scaled sessions). `kelly_fraction=0` is a bit-identical
  no-op: the reference rerun with `--kelly-fraction 0` returned
  +99.69% / 35.41% / Sharpe 0.5357 / 22.8514x, byte-for-byte the reference row.
- **The defensive sleeve is validated and can earn interest.**
  `defensive_asset_problem()` rejects a sleeve with no bars over the requested
  window at create time (`400`), `GET /api/v1/etf/defensive_assets/` publishes the
  tradable list, `cash_yield_annual` accrues on uninvested cash and
  `defensive_sleeve_uninvested` counts the sessions it could not be placed. The
  four independent hardcoded `'511880.SH'` defaults (rotation config, backtest
  config, model column, workbench form) are collapsed onto
  `settings.ETF_DEFENSIVE_ASSET`, default unchanged.
- **A blind cross-section is a feed gap, not a signal**: `signals.py` raises
  `SignalGenerationError` rather than persisting an all-defensive plan computed
  over rows with nothing to rank on.
- **New production reference row: id 256**
  `grid-dedup-rule-biweekly-p3-mom120-noabs-equal` -- +99.69% total, 35.41%
  maxDD, Sharpe 0.5357, alpha +9.39%, 22.85x/yr turnover over
  2016-01-29..2023-12-31. It replaces row 82 (+18.21%, 80% banks). Full
  verification record in `docs/plans/etf-rotation-selection-sizing-2026-10-23.md`
  §7.

#### Changed:

- **`weighting` has one default.** The column, `BacktestConfig` and the CLI banner
  all say `score`; the banner used to print `equal(default)` while the engine ran
  `score`, which is exactly the kind of label that survives review because nobody
  checks the console against the config. Measured at the reference config the
  ordering is equal (+99.69% / Sharpe 0.5357) ≥ invvol (+81.86% / 35.24% maxDD /
  0.4961) ≥ score (+71.73% / 44.53% / 0.4437), so the choice of default is
  genuinely arguable and is logged in `BACKLOG.md` rather than decided silently.
- **Kelly, tried and left disabled.** The plan's rule was "if a positive fraction
  is indistinguishable from zero, ship it off and say so". It is distinguishable,
  but not in the intended direction: on the reference book the realised edge is
  **negative** -- 51 closed trades, win rate 43.1%, payoff ratio 1.29, so
  `f* = W - (1-W)/b = -0.009` and the raw scale floors at zero. At the default
  `kelly_floor=0` the governor is a kill switch, not a throttle: it delivers
  Sharpe 0.967 and 6.84% maxDD by holding beta 0.03 and turning 22.85x of turnover
  into 2.13x. Raising the floor makes it a throttle with a readable trade
  (floor 0.75: +86.32% / 26.55% / Sharpe 0.5878), but that is a tuning-window
  observation and the holdout was not spent on it, so the default stays 0 and the
  honest answer to "why isn't size tied to odds?" is that the strategy's own odds
  say the edge is not there yet.

#### Fixed:

- **The 2026-10-22 19:45Z signal job wrote no row.** `H00905.CSI` (the total-return
  benchmark) stopped at 10-21 while `000905.SH` had advanced, so
  `rs_vs_benchmark_60d` was null across all 488 eligible snapshots, every fund was
  excluded, and `build_rotation_plan` answered `no_scored_candidates`. The job had
  no log line to say so: `PYTHONUNBUFFERED` was unset and the restart script
  truncated rather than appended, so `tmp/cold_stack/beat.log` held no dispatch
  history. Both are fixed, and `docs/how-to/runbook-sync-failure.md` §2.3 / §5.1
  now carry the diagnosis and the three-command recovery.
- **`--no-dedup-track-index` had never worked**, and neither did the API path.
  The two selection knobs were passed as top-level `run_rotation_backtest()`
  arguments -- a `TypeError` on the first invocation -- while `tasks.py` and
  `--backtest-id` silently omitted them, so a row created with
  `dedup_track_index=false` reported a configuration its worker never ran. They
  now travel through `config_overrides` on every path, guarded by
  `SingleRunKwargForwardingTests`.
- **`bool(None)` was read as "off".** `--no-dedup-track-index` is a tri-state
  (`action='store_false', default=None`), and `bool(None) is False`, so *every*
  command-line run without the flag silently selected the dedup-off book: +55.61%
  / 47.72% / Sharpe 0.3788 for the same configuration whose grid row returned
  +99.69% / 35.41% / 0.5357. CLI and grid numbers for one config were not
  comparable, and every Phase-3 measurement taken that way was retaken on the
  fixed path (`docs/plans/…-2026-10-23.md` §7.5).

### version 0.1.20

#### Added:

- **ETF rotation has a page.** `GET /etf` renders `EtfRotationPage.tsx` --
  signal-of-the-day card (the date, model type, average turnover and the selected
  funds with their weights and scores), an open-positions card, a
  strategy-versus-benchmark chart and a universe tab with server pagination and an
  `is_rankable` filter. Before this, `frontend/src` contained zero ETF code and the
  only trace was a bare `ETF_LIGHTGBM` string on `/models`, so every question about
  the strategy required a shell and a `--grid` re-run. `/etf/signals/latest/`
  answers **404** when the daily job has produced nothing; `fetchEtfLatestSignal`
  resolves `null` rather than throwing, and the page renders the empty state, which
  is the difference between "no signal yet" and a red error banner. The universe
  browser is a tab rather than a fourth page.
- **`GET /api/v1/etf/backtests/{id}/comparison_curve/`**
  (`apps/etf_rotation/views.py`, built by the new `apps/etf_rotation/comparison.py`)
  returns the stock payload shape -- `{run, series, available_series_keys,
  message}` -- so `BacktestComparisonChart.tsx` is reused rather than copied. The
  benchmark series is **recomputed from `BenchmarkIndexDaily` and rescaled to the
  row's opening equity**, because `_comparison_bundle` derives `benchmark_equity`
  and never persists it: reading `report` would have returned scalars only, and
  nothing in the API exposed an index time series at all. Recompute is what makes
  the endpoint work for all 168 rows already in the table without rerunning them --
  verified against row 82, run months before this change: 641 points per series,
  `H00905.CSI` +32.68% total return against the strategy's +77.56%. Caching mirrors
  the stock side (`BACKTEST_PAYLOAD_CACHE_SECONDS`, terminal statuses only); the
  second request answered from cache. `?extra_ids=` overlays other runs, and both
  that and the stock component's repeated `?extra_compare_run_id=` spelling are
  accepted. Detail-only, never in a list serializer.
- **ETF-aware model monitoring.** `ModelMonitoringPage` maps the three
  `ETF_*` model types to labels and renders a card for them in which each row's
  `deployment_note` is the headline, not a tooltip. That note is the honest record
  of why all three are `READY` and `is_active=False` (LightGBM and ENSEMBLE lost
  all three configs on the holdout; LSTM passed two of three at beta 1.08--1.19);
  a bare enum string made the page look uninformed when it was actually reporting
  a decision. No backend work was needed -- `ModelVersionSerializer` already
  carries `metadata`.
- **`POST /api/v1/etf/backtests/` launches a RULE backtest and answers 202.**
  `ETFRotationBacktestViewSet` is create-enabled, and the order inside `create` is
  the load-bearing part: validate, then look for an in-flight row with the same
  `BacktestConfig.fingerprint()`, then check the concurrency cap, then persist,
  then enqueue under `transaction.on_commit`. A duplicate therefore returns **200
  with the existing row** and consumes no slot -- a client that retries a POST it
  already has running gets something it can act on rather than a 429 it cannot.
  Exceeding the cap raises 429 with the count, the cap and the three ways out
  (`ETF_MAX_CONCURRENT_BACKTESTS`, default 2). Four guardrails bound the surface,
  all server-side, because these endpoints are public on an internal network and
  the threat is an accidental loop rather than an attacker: ML is refused with a
  400 that names `model_type` (a backtest needs a registered, non-bleeding
  booster, which the API cannot create), the date range is sanity-checked,
  identical in-flight configs dedupe, and the cap bounds blast radius. DRF
  throttling was deleted with the auth module, so an application semaphore is what
  was available without reintroducing it repo-wide. `http_method_names` stays
  without PUT/PATCH: a launched row is immutable, and `rerun`/`restart` are how you
  change one's outcome instead of its config.
- **ETF learned the stock backtest's lifecycle.** `ETFRotationBacktest` had no
  `PAUSED` status at all, so one migration adds it plus `pending_control_action`
  (NONE/PAUSE/RESTART/DELETE), `current_task_id` and **`weighting` promoted to a
  real column**, data-migrated out of `parameters['weighting']` (168 rows → 85
  `score` / 83 `equal`). The backfill uses `QuerySet.update()` deliberately:
  `updated_at` is `auto_now`, and a row-by-row save would have stamped every ETF
  backtest as just-modified and made the workbench's "last touched" column
  meaningless for the table's whole history. `backtest_engine` now reads
  `pending_control_action` at the 120-session chunk boundary it already persisted
  `runtime_state` on: PAUSE stores state, sets PAUSED and returns without
  finishing; RESTART discards `runtime_state` and starts clean; DELETE removes the
  row. `pause` on PENDING or a dead task owner sets PAUSED immediately, `pause` on
  RUNNING returns 202 and waits for the boundary, and `resume` is legal only from
  PAUSED. `get_backtest_run_task_owner_state` moved from `apps/backtest` to a new
  **`apps/core/task_health.py`** with a status-agnostic comparison -- on ETF the
  old code worked only because both enums happen to spell `'RUNNING'` the same
  way, and two consumers is the point to extract.
- **`/etf/workbench` (`EtfBacktestWorkbenchPage.tsx`) drives that lifecycle.** It
  is the first page to pass a **server-side** `sort=` param (`alpha`, `sharpe`,
  `return`, `drawdown`, `created`), so `useApiResource` is re-keyed on it, and
  `drawdown` sorts
  ascending because a smaller drawdown is the better row. Progress comes from
  `report.runtime_state.cursor`, which is **detail-only** -- the list serializer
  drops `equity_curve`/`trade_log`/`report`, so the panel polls the retrieve key
  every 5s while the row is non-terminal and stops otherwise. Lifecycle buttons
  are gated on `status` + `pending_control_action` under the same conditions the
  server enforces, so a disabled button and a 400 are not both reachable.
  Eight page tests, forty-nine backend tests (18 create guardrails, 15 lifecycle
  transitions, 7 chunk-boundary controls, 9 task lifecycle); CI floors rose to
  **514** backend and **66** frontend. `docs/reference/api.md` is hand-edited --
  it claimed the ETF routes are read-only, which this falsifies.
  **The lifecycle was then driven over real HTTP against the real worker, not only
  in tests.** Twenty-one checks pass across two runs; the single early failure was
  the script's own sequencing -- it re-POSTed a config the cap had already refused,
  so there was no row to dedupe against -- and it was rewritten as the adjacent
  cap probe described below. A POST answered 202 (`id=179`,
  PENDING) and the identical payload answered 200 with the same id; the cursor
  reached `120/2056 sessions` with `chunked run in progress: 120/2056 sessions`;
  `resume` on a PENDING row was rejected 400 ("Only paused ETF backtests can be
  resumed"); `pause` on a RUNNING row returned 202 "will pause after the current
  chunk" and the row landed in PAUSED at exactly `360/2056`, the chunk boundary,
  with the pause note persisted. `resume` then re-queued and the cursor ran 360 →
  600 -- **it continued rather than restarting**, which is the whole point: a
  restart would have shown 120 again -- and the equity curve grew 360 → 600 points
  through the pause. The resumed row finished COMPLETED with real metrics (alpha
  0.0441, beta 0.5704, 2056 points, 46s end to end). With the consumer parked, a
  distinct config was rejected 429 at the cap while a same-fingerprint POST in the
  same second returned 200 with its existing row, which is the dedupe-before-cap
  ordering observed rather than asserted; `pause` on PENDING became PAUSED
  immediately (202 "ETF backtest paused."), DELETE of a PAUSED row was 204 then
  404, and DELETE of a RUNNING row was the 202 intent ("It will be removed after
  the current chunk.") with the row gone at the next boundary. Three things worth
  knowing from doing it: the deterministic PENDING windows came from `celery
  control cancel_consumer/add_consumer etf-rotation`, which parks a queue without
  touching any process; the fingerprint covers **parameters, not `name`**, so two
  differently-named rows with identical parameters are the same run and the second
  POST gets the first row back; and a running sweep keeps one `tune-lstm-*` PENDING
  placeholder in flight, so those rows occupy slots in the cap and the workbench
  answers 429 until the sweep ends. That is the cap doing its stated job -- binding
  accidental load -- and it is self-clearing, but an operator should expect it.
- **`manage.py sweep_etf_rotation_lstm` is the tuning surface, and it is honest by
  construction.** One command runs a bounded, resumable 32-trial grid (2
  `hidden_size` x 2 `num_layers` x 2 `dropout` x 2 `loss` x 2
  (`learning_rate`, `epochs`)) through `train_walk_forward`'s keyword-only seam, on
  the tuning window ending **2023-12-31**, and the locked holdout is never read: an
  `--end` that reaches into 2024-01-01+ is refused unless `--allow-holdout-overlap`
  is passed, which exists for the operator and is not a default. Resumability is
  `get_or_create` on the trial name plus a fingerprint that covers the grid
  *and* the resolved window *and* every protocol knob, so a COMPLETED row is reused
  only when it is comparable; change `--folds` or `--sequence-length` and the stored
  digest no longer matches, the trial re-runs, and the command says so. A trial that
  raises or returns `insufficient_data` is marked FAILED and the sweep continues --
  one bad fold plan must not cost the other thirty-one.
  Contamination is closed at three points. Every ledger row is `tune-lstm-`prefixed
  and carries `report['tuning_only']` with the per-fold rank ICs and **no portfolio
  metrics at all**, because a mean rank IC is not alpha and the workbench must not be
  able to show it as one. Every trial registers with `activate=False` (Phase 0) and
  `sweep={...}`, and `train_lstm` now writes `metadata['pooled_holdout']` only when
  `sweep is None` -- so a sweep result cannot be read as out-of-sample evidence, and
  `_stamp_winner` raises if that ever stops being true. Then the command checks its
  own work: it snapshots the active `ETF_LSTM` set before training and raises
  `CommandError` if the set differs afterwards, on the success path and the
  mid-sweep-failure path alike. `_select_winner` ranks by mean fold rank IC then
  positive-fold count and prints the Phase D single-shot retrain command, with the
  training window stopped at the holdout boundary -- the overlap that produced the
  +513.76% row that had to be relabelled `INSAMPLE-`.
  **Two deliberate deviations from the plan.** The grid's fourth axis is
  `loss ∈ {bce_top_bucket, pairwise_rank}`, not `objective ∈ {binary, lambdarank}`:
  those are LightGBM's objective names, and `train_lstm` has no such parameter -- a
  test asserts the axis equals `train_lstm.LOSS_BCE`/`LOSS_PAIRWISE` so the two
  cannot drift apart silently. And the trials run **sequentially in-process**, not
  "through the `train-lstm` queue": a sweep needs to see each result before deciding
  the next, to hold one torch import rather than thirty-two, and to own its
  cancellation; the queue's 1-2-slot VRAM ceiling from Phase 0 was the reason for the
  sequential *schedule*, which in-process iteration satisfies without thirty-two
  serialized task payloads. A test asserts `_run_sweep` contains no `apply_async`,
  `delay(`, `queue_etf`, `send_task` or `chord`, so nobody reintroduces the dispatch
  without noticing. `--plan` and `--dry-run` read the grid and the panel without
  importing torch or writing a row, which is what CI can run. Thirty-five backend
  tests; the backend floor rose to **549**.
  **Measured on the WSL2 venv, not only asserted in tests.** A `--limit 2 --folds 2`
  smoke run wrote rows 174 and 175 in 1.7 min. Both carry the `tune-lstm-` prefix,
  `report['tuning_only']` with the tuning window and per-fold ICs, a `note` that says
  outright that no portfolio simulation ran, and **every metric column NULL** with an
  empty `equity_curve` and `trade_log` -- so the workbench cannot draw a curve that
  was never simulated. `ModelVersion` rows 66 and 67 came back `READY` with
  `is_active=False`, `metadata['sweep']` populated (`campaign`, `fingerprint`,
  `protocol`, `grid`, `tuning_window`, `per_trial_ic`, `selected_config`,
  `activated: False`) and no `pooled_holdout` key, which remained absent from every
  sweep row while still present on the four pre-existing oos/live rows. The active
  `ModelVersion` count was 5 before and 5 after, none of them ETF, and the command's
  own guard printed `activation guard: OK -- the active ETF_LSTM set is unchanged
  ((none))`. Then the full 32-trial x 6-fold run printed, on its first trial, `stored
  fingerprint fd4deb2197916c3b does not match cf1276f13897866f; the window or protocol
  changed, so this trial is re-run` -- the resumability rule is not merely covered by
  a test, it correctly refused to reuse the smoke run's rows for a different fold
  count.
  **The full 32-trial run: 32/32 trials produced results in 48.6 min, 0 reused from
  persisted rows, 0 that produced nothing.** Selected
  `tune-lstm-h64-l1-d020-pair-lr1e-3-e50` (row 176): mean fold rank IC **0.0650**,
  ICIR 0.1996, **5/6** folds positive, per-fold ICs
  `[0.134, 0.040, -0.082, 0.043, 0.142, 0.113]` -> `ModelVersion` 70
  `etf-lstm-2023-12-29-t-1becb8db`, `is_active=False` and stamped with the full
  32-trial provenance. Runner-up row 191 (`h64-l2-d035-pair`) is close: 0.0626 with a
  marginally *better* ICIR of 0.2017.
  **One trade-off the selection rule makes, stated plainly because the data does not
  settle it.** Row 184 (`h64-l2-d020-bce`) is the only config in the grid that is
  positive in **all 6** folds, yet it ranks 22nd: its mean IC is 0.0424, i.e.
  consistent but weak. `_select_winner` ranks by mean IC *then* positive-fold count,
  so breadth of signal beats consistency of sign. That is the plan's rule, and the
  Phase D gate asked for `>=5/6` folds -- not 6/6 -- so both candidates clear the fold
  leg and only the mean IC distinguishes them. A future sweep should consider a
  second-order tie-break on ICIR, which would have picked row 191.
  After the run, all **14** contamination checks re-passed on the full 32-row ledger:
  every row `tune-lstm-`prefixed with `report['tuning_only']`, **zero** non-null metric
  columns, empty `equity_curve` and `trade_log`, 34 `metadata['sweep']` `ModelVersion`
  rows all inactive and none carrying `pooled_holdout`, the `-t-` tag appearing exactly
  where `metadata['sweep']` does, the active ETF set empty while the 5 stock models
  (ids 55-59) stayed untouched, one single `training_window_end` of 2023-12-29 across
  the whole sweep, and no sweep row scored into the holdout window.

- **Phase D: the locked holdout was spent once, and the LSTM failed the gate.** The
  sweep-selected config was retrained as one shot over 2016-01-29..2023-12-31
  (`etf-lstm-2023-12-29-oos-lstm-v2`, `ModelVersion` 100, `activate=False`, 95 s, and
  it reproduced the sweep's tuning numbers exactly -- mean rank IC 0.06503 vs 0.0650,
  5/6 folds positive -- which is the replay determinism you want before spending an
  unrecoverable window). Then one backtest, `oos-lstm-v2-p3-mom20-monthly-abson-score`
  (row 209), over **2024-01-01..2026-10-20** with the portfolio rules held identical to
  the RULE reference on all ten config fields, checked before the run rather than
  assumed. Against RULE row 82: alpha **0.0888 vs 0.1821**, max drawdown **0.4567 vs
  0.2000**, beta **1.1038 vs 0.6070**, IR 0.4366 vs 0.4580, Sharpe 0.6685 vs 0.9080.
  Three gate legs fail, one passes (5/6 folds). `PHASE D GATE: FAIL` -> RULE stays
  production, the candidate is deactivated, and `deployment_note` plus `phase_d_gate`
  carry the numbers into `ModelVersion` 100's metadata, which `/models` renders.
  **The plan's gate bands did not contain the reference row's own values, so they were
  widened before scoring rather than after.** The plan specifies maxDD 0.18-0.20 and
  beta 0.61-0.69; row 82's actuals are 0.19998 and 0.60704, which sit *outside* those
  ranges. A literal reading would fail a model for matching RULE more closely than
  RULE matches the band. The gate therefore anchored each band on the reference +-0.01
  (0.170-0.210, 0.597-0.700) -- a fairness fix, not a softening: the widened beta band
  still rejected 1.1038 by a mile. Recorded here because a reviewer comparing the
  driver to the plan text should find the difference intentional.
  **Two caveats that travel with these numbers.** The serving artifact is the *last*
  fold's model, which trains through about 2022-10-21 rather than 2023-12-31
  (`train_lstm.py:1454` takes `payloads[-1]`) -- conservative, not leaky, but it means
  the deployed model saw less data than the aggregate metrics imply. And RULE's +18.21%
  was itself selected on this same holdout, so it is mildly optimistic in RULE's
  favour; that asymmetry is the reason Phase D is one shot, not a search.
  **The restore path is proven, not asserted.** The driver ran the temporary activation
  inside a `try` with an emergency deactivate in `finally`, and its last act is to
  re-read the authoritative active sets from the database rather than trust its own
  bookkeeping: it finished with `authoritative active ETF rows now: []` and the same 5
  stock rows as before. This mattered on the first attempt, which died in a `NameError`
  before any activation -- `json.dumps(None)` emits JSON `null`, which is not Python,
  so the replayed `horizon_days`/`min_train_days` arrived as bare `null` tokens. That
  abort was contained (no ETF row went live, the locked holdout stayed unspent), and the
  fix came with two durable artifacts: a helper that renders *Python* literals, and a
  separate render check that `compile()`s the generated shell source before GPU time is
  spent. The step-1 guards were also moved inside the `try`, because the
  "candidate registered active despite `activate=False`" abort -- the Phase 0
  regression guard -- sat outside it and would have escaped the emergency restore.
  Fallback deliverable stands as planned: Phases 0, A, B and C are the product here,
  not a consolation prize.

#### Changed:

- **A trainer can now register without activating.** `_register_model_version`
  gained `activate: bool = True` in both `train_lstm.py:1079` and
  `train_lightgbm.py:650`, threaded through each `train_walk_forward`. Until then
  it hardcoded `'is_active': True` and flipped every prior row of that type
  inactive, so the last trial of any hyperparameter sweep became the model
  `rotation_engine.load_active_predictor` serves -- regardless of its rank IC.
  That is precisely the contamination the `INSAMPLE-` relabelling (rows 153--161)
  cleaned up, and it was one argument away from happening again. `activate=False`
  writes the row inactive and touches no other row, which is now asserted by a
  test rather than reasoned about. This is a prerequisite for Phase C, not a
  follow-up to it.
- **The local stack pins the train worker to 2 slots and refuses to start a
  second beat.** `run_celery_worker.sh` leaves `CELERY_WORKER_CONCURRENCY` unset,
  so the train queue was getting 16 prefork slots (`nproc`) for jobs whose real
  ceiling is 12 GB of VRAM -- a second concurrent LSTM needs its own memory, so
  this is a hardware limit that GPU availability does not lift. `run_local_stack.sh`
  now passes `STACK_TRAIN_CONCURRENCY` (default 2) to that one service. Separately,
  this script had been run twice while the first stack was still up, producing two
  schedulers sharing `celerybeat.pid` and therefore **double-dispatching every
  entry in `CELERY_BEAT_SCHEDULE`** -- not just ETF ones. A pidfile check cannot
  catch it because `run_celery_beat.sh` deletes the pidfile on start, so a newer
  beat clears the older one's entry and both then look stopped; the guard matches
  the live command line (`pgrep -f '[-]A config\.celery beat'`) and refuses the
  start, with `STACK_SKIP_BEAT=1` for when a scheduler is deliberately running
  elsewhere. `--check` is unaffected: a live beat only blocks a real start. Both
  guards were then **relocated to the scripts that actually start the processes**
  -- `run_celery_beat.sh` and `run_celery_worker.sh` -- because a guard that lives
  in one caller is not a guard: `restart_cold_stack.sh` starts beat and the
  workers directly and walked straight past them.
- **Two things the cold-restart script does not do, both found verifying this
  lifecycle.** `restart_cold_stack.sh` never runs `migrate`, so a schema change
  can be green across 514 tests -- Django's runner builds its own database -- and
  still 500 in production. It did exactly that: `GET /etf/backtests/?page_size=1`
  returned `ProgrammingError: column ...weighting does not exist` until
  `0003_etfrotationbacktest_lifecycle_and_weighting` was applied. Probing with
  `?status=` hid it, because `count` compiles to `COUNT(*)` and an empty page never
  reaches the serializer. Separately, its stop sequence cannot stop a wedged beat:
  the old scheduler survived `kill -TERM` and the 30-iteration drain loop because
  SIGTERM is *caught* and the process was blocked in a futex with 32 threads, so
  the script reported a clean stop and restarted beside it -- which is how the
  double beat was born in the first place. Not fixed here; the beat guard is what
  turns it from silent double-dispatch into a refusal.
- **The lifecycle was verified against the running stack, not only in tests.**
  A 2,586-session RULE run (22 chunks) was created via `POST` (202), and the same
  fingerprint re-POSTed while it was in flight returned **200 with the same id**;
  the third distinct run was refused with **429** quoting the cap; `model_type`
  `LSTM` was refused with a 400 naming the field. `pause` on the running row landed
  at the chunk boundary within 2s (`paused by request at 120/2586 sessions`), and
  `resume` continued to **960** rather than restarting -- the persisted cursor is
  what the queue picks up, not a fresh run. `resume` on a RUNNING row and on a
  COMPLETED one both 400; `DELETE` on a RUNNING row returned 202 with the removal
  intent and the row was gone at the next boundary. `?weighting=` filtered the
  promoted column (83 `equal` / 85 `score`) and `sort=alpha` / `sort=drawdown`
  ordered server-side. One branch is test-only: pausing a row that is still
  PENDING, because on a live worker the queue took the row into RUNNING inside the
  round trip.
- **The page-load harnesses had to learn that `/etf` exists.** Adding a ninth
  routed page broke `apps/core/tests_frontend.PageLoadLatencyHarnessTests` in three
  places -- group count, an unmeasured route, and the browser harness's route list
  -- which is the intended behaviour of tests that derive coverage from `App.tsx`
  instead of restating it. Both scripts and `EXPECTED_GROUPS` now carry ETF, with
  the counts de-counted in prose so the comments cannot go stale the next time a
  page lands. Measured: ETF's four calls sum to 0.571s p50 with a 0.197s max p95,
  and a cold one-iteration browser pass over all nine routes put `/etf` at **649 ms
  (stamped, not a shell fallback)** against the 3.0s budget, worst page overall
  `/indicator-board` at 1597 ms; `FRONTEND_OVERHEAD_SECONDS` is now 0.588 rather
  than the 0.000 the previous release had to caveat.
- **`frontend/src/test/setup.ts` stubs `ResizeObserver`.** recharts'
  `ResponsiveContainer` reads it during effect, jsdom has none, and an exception
  there unmounts the whole tree -- so every chart test failed with an empty
  document rather than a chart assertion. The no-op is test-environment plumbing
  only.

### version 0.1.19

#### Changed:

- **A page-load request may read stored rows and Redis. It may not run model
  inference.** This is now the contract, not an aspiration, and it is the whole
  of why the cold numbers below moved. `GET /dashboard/stocks/` ranked its
  candidate list by *computing* predictions for the universe when rows were
  missing -- 45.6s measured for a cold Dashboard -- because the cache that hid
  that cost was `_MATRIX_SIGNAL_CACHE`, a process-local `OrderedDict` in
  `apps/backtest/tasks.py` that no external invalidation can reach and a worker
  cannot warm. Candidate ranking now reads `LightGBMPrediction` /
  `PredictionResult` and applies `candidate_mode`, `trade_score_scope`,
  `up_threshold`, `top_n_metric`, `max_positions` and the macro multiplier
  itself, mirroring `_pick_candidates` semantics. `apps/backtest/tasks.py` is
  untouched: backtests keep exact behaviour, and the matrix cache stays
  process-local and backtest-only on purpose -- sharing a universe-wide mapping
  through Redis would buy a large payload and an invalidation surface for nothing.
- **The three prediction stock endpoints queue instead of inferring.**
  `apps/prediction/views.py`, `views_lightgbm.py` and `views_lstm.py` each had
  `if not qs.exists(): generate_..._for_asset(...)` inline -- a cold Stock Detail
  paid for a model pass before answering. They now return **HTTP 200** with
  stored rows if present, else empty plus
  `generation: {'status': 'queued' | 'unavailable', 'scope': ..., 'already_queued': ...}`,
  dispatching the task under a Redis `SET NX` lock
  (`PREDICTION_GENERATION_LOCK_SECONDS`, 120) so a polling SPA cannot stack
  universe-sized jobs. A broker that is unreachable is caught, logged and
  reported as `unavailable` -- it does not fail the page. `StockDetailPage`
  renders a one-line "generating" notice in both locales and re-reads the two
  prediction endpoints until rows land, which is what makes "will appear
  shortly" true (see the refresh entry under Fixed).
- **`PREDICTION_RECONCILE_MAX_ASSETS_PER_RUN` 20 → 250.** Twenty assets per
  hourly run repairs 480 rows a day against an effective universe in the
  thousands, so gaps persisted for days and any read-stored-rows path quietly
  fell back to computing them. Reading stored rows is only a contract if the
  rows exist.
- **The dashboard payload reports coverage instead of hiding it.** A date with
  120 of 500 universes stored now returns the partial rows plus
  `prediction_coverage: {missing: n, prediction_coverage_incomplete: true}` and
  queues one `reconcile_prediction_coverage` pass, rather than spending 45
  seconds making the difference invisible.
- **`staticfiles/` is build output, so it is no longer source-controlled.** The 170
  tracked files were one past `collectstatic` run's admin and DRF statics, while the
  SPA's own hashed bundle was never committed -- a fresh clone already had no
  JavaScript to serve. The multi-stage Dockerfile builds `frontend/dist` in a node
  stage and `entrypoint.sh` runs `collectstatic`, so nothing ever deployed from the
  tracked copy. `/staticfiles/` is now gitignored and those files untracked, left on
  disk; regenerate with `npm run build` then `python manage.py collectstatic`.

#### Fixed:

- **The Indicator Board's indicator lookup left its index.** The per-asset
  technical-indicator query used `timestamp__date__lte`, a function-wrapped
  predicate Postgres cannot satisfy with the
  `(asset, indicator_type, timestamp)` index, so the `DISTINCT ON` sorted every
  historical indicator row for every asset on the page: 151.7s measured for a
  500-asset universe, and the whole cold-page timeout. It is now a plain
  timestamp range bounded by `DASHBOARD_INDICATOR_LOOKBACK_DAYS` (default 60).
  The window was chosen from measured staleness rather than guessed -- 14 days
  drops 5 of 2000 `(asset, indicator_type)` pairs, 30 days drops 4, 60 days
  drops none, so the window is indistinguishable from unbounded while staying
  inside the index. An asset whose backfill is older than the window reads as
  absent rather than as months stale.
- **A page-load payload assembled the whole universe before truncating.** Every
  per-asset lookup is a `DISTINCT ON` keyed on `asset_id`, so its cost is the number
  of ids handed to it; the unfiltered board materialized 500 assets to return 120.
  The page slice now happens in SQL when the row filters and the ordering can be
  answered there (no candidate filter, no `search`, no `suggested_only`, ordering on
  `composite_score`), cutting cold Indicator Board from 2.615s (`cold-all`) to 1.184s
  (`cold-head2`). The same
  fix applied to `/screener/bottom-candidates/`, whose default ordering is already
  the queryset's own, and to its macro-context branch, which had been left sorting
  in Python: the three weights are scalars, so the re-score is now one annotated
  expression ordered and sliced in SQL, and
  `Phase11FactorTests.test_bottom_candidates_macro_context_ranks_by_the_sql_weighted_sum`
  pins that the annotated figure still equals the same sum done in `Decimal`.
- **`docs/reference/env.md` no longer documents a setting that does not exist**
  (`DASHBOARD_MATRIX_SIGNAL_SCOPE`, removed with the request-time candidate
  inference it opted into).
- **The time-to-data instrument latched early and under-reported the wait.**
  `stampView` marked a view stamped at its first quiet moment, so a chained
  resource -- the stock page cannot ask for predictions until the asset request
  has returned its id -- was never waited for, and the page reported as ready
  while it was still filling in. A view now reopens when a key mounts after the
  stamp, which is the difference between a budget that can be trusted and one
  biased toward passing.
- **Two of the eight routes had no time-to-data at all.** `StockDetailPage` and
  `BacktestWorkbenchPage` compose their requests with `cachedGet` directly --
  status-specific error copy and a live progress feed -- so nothing registered
  them with the view, `data-tti` never appeared, and the browser pass could only
  report "no measurement" for the two heaviest pages. `useApiResource.ts` now
  exports the registering half of the hook as `trackViewResource`, both pages use
  it, and `PageLoadLatencyHarnessTests` fails if any page that reads
  `frontend/src/lib/api.ts` stops registering. The probe's `settle` rule would
  have hidden this behind an approximation; the guard is what keeps it visible.
- **The page promised a queued generation and never delivered it.** "Generation is
  queued and will appear shortly" is in both locales, and the endpoints honour it --
  200 with `generation.status='queued'` instead of a synchronous model run -- but
  nothing re-read the rows, so "shortly" meant "on the next navigation". The task
  writes rows; it does not push them. `StockDetailPage` now polls the two prediction
  endpoints every 5s while a queued payload has nothing to show, merges whatever
  landed back into the same composed cache entry the page reads from, and stops the
  moment rows arrive or after twelve ticks -- a cold sweep that outruns a minute
  should leave the notice up, not a background loop on the page. An `unavailable`
  queue is deliberately not polled: that status means the broker is down, and
  re-asking is not the fix.
- **`useApiResource` could lose the one number the browser budget is read from.**
  It called `performance.measure` before writing `document.body.dataset`, so an
  engine without UserTiming -- jsdom, which ships no `mark`/`measure` at all, or
  any engine that throws on the options form -- took the record down with the
  mark. The attributes are now written first and on their own, and
  `frontend/src/hooks/useApiResource.test.tsx` pins both halves.

#### Added:

- **A cold page-load measurement harness.** `scripts/measure_page_api_latency.sh`
  covers all eight routed pages with the request shapes the SPA actually sends,
  and `COLD=1` restarts the stack through `scripts/restart_cold_stack.sh` --
  Django, beat and all five worker pools, with Redis emptied through Django's
  `cache.clear()` so the `REDIS_URL` password never lands on a command line. It
  reports `sum(p50)` (total server work) and `max(p95)` (the realistic critical
  path, because a page fires its calls concurrently) against a 3.0s budget, and
  states rather than hides that at two or three iterations an interpolated p95 is
  the maximum.
- **A real-browser time-to-data pass.**
  `scripts/measure_browser_time_to_data.sh` plus
  `scripts/browser_time_to_data.mjs` load each of the 8 routes in a fresh Chrome
  profile against the production build and read the stamps the app writes, which
  is the term `curl` cannot see. It runs the browser that is already installed on
  the Windows host through WSL interop rather than adding Playwright: Chrome's
  DevTools port is unreachable from WSL in NAT networking and
  `--virtual-time-budget` distorts the `performance.now()` deltas being measured,
  so the probe proxies the prod build through a one-page server, injects an
  observer, and holds an `async` subresource open so the load event waits for the
  stamp. Without a discoverable browser the script exits rather than reporting an
  assumed overhead. Its output is the number
  `FRONTEND_OVERHEAD_SECONDS` in the API harness is filled from.
- **Two fallback rules in the probe, gated so they can only ever be late.** If no
  `data-tti` appears, the probe reports the end of the first `/api/` burst from
  Resource Timing (`settle`), or first paint for a page that asks for nothing
  (`shell`, which is Settings by design). Both add the settle window the probe
  actually waited, so a fallback figure can be late but never early -- and two
  guards hold that promise, because firing one early is the only way this harness
  could report a page faster than it is. Nothing may be in flight: the first warm
  run labelled `/indicator-board` `shell` while its one request was still open. And
  a fallback is only taken on a route the wrapper declares makes no page-load
  request -- on a route that does, a fallback cannot be told apart from a page whose
  first request had not started yet, so it waits for the deadline, exits non-zero,
  and the wrapper re-runs the iteration once (resetting the stack first in cold
  mode, since an attempt that navigated before hanging had already warmed Redis).
  A route with no number is reported as **no measurement** and fails the run rather
  than passing on a mixture of two probes' fields.
- **Browser-side timing hooks.** `lib/queryCache.ts` emits a
  `performance.measure` per resolve source, and `useApiResource` stamps
  `data-tti-open` (navigationStart to the view opening: bundle, route chunk and
  pre-fetch render), `data-tti` (that instant to the last first value, request
  included) and `data-tti-path` on `<body>`, plus a `page-data-ready` measure.
  Splitting the two intervals is what makes the browser term subtractable from an
  API number instead of billing the same round trip twice.
- **Page-load budget guards in CI** (`.github/workflows/ci.yml`, "Page-load
  budget guards", run ahead of the full suite because they take seconds): no
  request-time inference in `DashboardStocksCacheTests` /
  `PredictionEndpointInferenceGuardTests`, and `PageLoadLatencyHarnessTests`,
  which derives the harness's required coverage from `frontend/src` -- every
  route in `App.tsx` in both harnesses, every page-load endpoint in the curl one,
  every page that reads the API registered with the instrument -- so a new
  page-load call or an uninstrumented page fails CI instead of going unmeasured.
  The harness had already gone stale for a whole release: it kept timing the
  seven calls of `fetchDashboardDataLegacy` after the SPA moved to one summary
  endpoint.

#### Result: every page under 3s on a cold stack

`ITERATIONS=3 COLD=1 FRONTEND_OVERHEAD_SECONDS=0.583 LABEL=cold-head2`. `max(p95)` is
the API critical path; `+browser` charges it with the browser term measured in a real
browser against the production build, which is the quantity the budget is stated
in. 66 calls, 66 HTTP 200.

| Page | Cold before | Cold after (p95) | +browser | Warm (p95) |
| --- | --- | --- | --- | --- |
| Dashboard | 46.3s | 0.500s | 1.083s | 0.315s |
| Indicator Board | timed out (>151.7s in one query) | 1.184s | 1.767s | 0.192s |
| Stock Detail | inferred on missing rows | 0.393s | 0.976s | 0.401s |
| Macro Context | not measured | 0.169s | 0.752s | 0.125s |
| Models | not measured | 0.216s | 0.799s | 0.157s |
| Backtest | not measured | 0.397s | 0.980s | 0.324s |
| Alert Center | not measured | 0.115s | 0.698s | 0.073s |
| Settings | not measured | 0.048s | 0.631s | 0.086s |

**All eight PASS against 3.0s, and independently so in the browser itself**: the
cold pass over the eight routes -- two iterations each, full stack restart, fresh
Chrome profile, prod build, sixteen probes all of which stamped or were labelled as
Settings' shell -- put the worst page (`/indicator-board`) at **1652 ms**, so the
tightest margin is 1.35s of headroom rather than the 1.82s an API-only figure would
have claimed. Each cold API figure is three iterations of a restarted stack, and at
n=3 an interpolated p95 is the maximum. Full tables in
`docs/reports/page-load-latency-cold-2026-10-22.md` and
`docs/reports/page-load-latency-browser-2026-10-22.md`.

### version 0.1.18

#### Added:

- **ETF rotation module** (`apps/etf_rotation/`, ~10,800 lines) — a standalone
  cross-sectional rotation pipeline for exchange-traded funds. It deliberately
  does **not** reuse the `apps/prediction` stock pipeline: ETFs are not in
  `Asset`, and putting them there would have polluted the CSI 500 fan-out in
  `apps/markets/tasks.py:sync_daily_a_shares`. Six models — `ETFUniverse`,
  `ETFDaily`, `ETFFeatureSnapshot`, `ETFRotationSignal`,
  `ETFRotationPosition`, `ETFRotationBacktest` — plus `etf_universe.py`
  (classification + point-in-time pool), `features.py`, `walk_forward.py`,
  `train_lightgbm.py`, `train_lstm.py`, `rotation_engine.py`,
  `backtest_engine.py`, `signals.py`, `tasks.py`.
- **Ingestion by trade date, not by fund.** TuShare's `fund_daily(trade_date=)`
  returns the whole market in one call (~2,139 rows, 0.16 s), so the primary
  path is `sync_etf_daily_by_date()`; per-`ts_code` syncing survives only as a
  gap-filler. Backfill 2016-01-04 → 2026-10-20 wrote **2,606,858 `ETFDaily`
  rows** across 2,586 sessions and 2,727 funds. `sync_etf_universe` never
  filters on `status`, so delisted funds keep their history and the pool can be
  reconstructed point-in-time (25 of 40 sampled delisted funds still carry bars)
  — survivorship bias is designed out rather than adjusted for later.
- **Unit conversion at ingest.** `fund_daily` publishes `vol` in 手 and
  `amount` in 千元; both are converted on the way in (×100 → 份, ×1000 → 元) so
  the stored identity `amount / (volume / 100) ≈ close` holds (4.2168 vs 4.22 on
  510300.SH, 0.077%). `TuShareDailyIngestUnitTests` pins this permanently — a
  silent 1000× error here would have made the 50,000,000 元 liquidity floor
  either admit every fund or none.
- **Features** (`features.py`): 24 whitelisted columns — momentum 5/10/20/60/
  120/250d, momentum acceleration, volatility 20/60d, Sharpe, relative strength
  vs the total-return benchmark, cross-sectional `rank_pct`, RSI-14, MA ratios,
  Bollinger position, 20d average amount, volume ratio, drawdown from high,
  60d correlation. TA-Lib is called directly on DataFrames rather than through
  `apps/analytics/tasks.py`, whose wrappers are `asset_id`-bound. Cross-sectional
  ranks use only the day's eligible pool, and labels
  (`fwd_return`/`label_rank_pct`/`label_top_bucket`) are strictly forward-shifted.
  Full run: 359,236 eligible and 349,353 labelled snapshots in 429 s, with
  `benchmark_missing_sessions=0`. `PointInTimeFeatureLeakTests` recomputes
  date-`D` features from bars `<= D` only and asserts the labels come from `> D`.
- **Walk-forward framework** (`walk_forward.py`) — 100% new; there was no
  rolling-retrain code anywhere in the repo. Expanding window, 6 folds, with a
  purge of at least the 20-session label horizon between train and validation so
  adjacent folds cannot leak.
- **Celery queue `etf-rotation`** with per-task routes (the repo routes by exact
  task name, not by `tasks.*` wildcard), beat slots at **16:45** sync / **17:20**
  features / **19:45** signal — chosen to avoid the existing 17:00 sentiment
  pipeline and to land after the 19:15 cache warm. Every long task overrides the
  global `CELERY_TASK_SOFT_TIME_LIMIT = 60` / `TIME_LIMIT = 300`, which would
  otherwise have killed the backfill, backtest and training tasks silently.
  `compose/local/django/start-celeryworker` and `scripts/run_local_stack.sh`
  (+ `check_stack()`) were updated, because a queue with no consumer fails
  silently.
- **`apps/core/finance_metrics.py`** — shared Calmar, alpha/beta, information
  ratio, annualized turnover, win rate, max drawdown and Sharpe. Previously
  `_calc_max_drawdown` and `_calc_sharpe` existed only as module-private helpers
  in `apps/backtest/tasks.py`; they are not duplicated inside the ETF app.
- **ETF-specific backtest engine and fee model.** Commission 万三 with a ¥5
  minimum, 10 bps slippage, and **no stamp duty on sells** — copying
  `apps/backtest/tasks.py:_resolve_fee_config` verbatim would have
  systematically overstated cost and understated alpha, since ETF sales are
  stamp-duty exempt. A liquidity constraint rejects any signal whose trade value
  exceeds 1/10 of that day's turnover. Verified by hand on a single-config run:
  `total_return=-8.09%`, `sharpe=-1.1854`, `total_fees=1,724.23`,
  `slippage=5,699.56`, 64 trades over 243 sessions, `fee_model.stamp_duty=0.0`.
- **Read-only API** under `/etf/` — `universe`, `daily`, `features`, `signals`,
  `positions`, `backtests`, registered on the single `config/urls.py`
  `DefaultRouter` (no app-level `urls.py`, per repo convention). The `/etf/`
  prefix is not cosmetic: `signals` and `positions` are already taken by the
  analytics `SignalEventViewSet` and the prediction surface. Contracts the schema
  cannot express are documented in a new `docs/reference/api.md` section. The
  `backtests` leaderboard sorts (`alpha`, `sharpe`, `return`, `drawdown`) pin
  nulls last, because PostgreSQL defaults to `NULLS FIRST` for `DESC` and an
  aborted run would otherwise head the table as the best result ever recorded.
- **`ModelType` gains `ETF_LIGHTGBM` / `ETF_LSTM` / `ETF_ENSEMBLE`**
  (migration `prediction.0006`). Per the design decision, the shared
  `apps/prediction/models.py:ModelVersion` registry is reused instead of adding
  an `ETFRotationModelVersion` table; validation windows live in the existing
  `metadata` JSONField and artifacts under
  `BASE_DIR/models/etf_rotation/{model_type}/{version}/` via `artifact_store`.

#### Changed:

- **`H00905.CSI` (CSI 500 Total Return) is now synced and is the alpha
  benchmark**; the `000905.SH` price index is display-only. Measuring alpha
  against a price index would have credited the strategy with the dividend yield
  it never earned. Both series carry 4,076 rows (bounded by
  `HISTORICAL_DATA_FLOOR` 2010-01-01), cumulative total return 0.8376 vs price
  0.5168, 0 coverage violations.
- **`validate_data_quality` handles alpha benchmarks.** `INDEX_CODE_LABELS`
  learns `H00905.CSI`, and a new `ALPHA_BENCHMARK_INDEX_CODES` +
  `_required_benchmark_trade_dates_by_code()` require daily coverage for a
  total-return code from the moment ingestion writes its first row, so a
  half-synced benchmark surfaces as a named backfill gap instead of passing
  unnoticed. These codes stay **out** of
  `required_pit_index_codes_for_date()`: that set also drives the
  `IndexMembership` checks and TuShare publishes no constituents or weights for
  a total-return series, so requiring it there would report a critical gap that
  can never be closed. A scoped run (2026-09-01 → 2026-10-20, 1,783 assets,
  ~7 min) writes zero rows to `benchmark_index_daily_gaps.csv` and
  `pit_benchmark_daily_gaps.csv`, and no report mentions `H00905` — the change
  adds no new failures. The 51,633 criticals it does report are pre-existing
  stock-side gaps (`missing_factor_score` 34,239, `missing_ohlcv` 17,394).

#### Result: the rule baseline ships, the ML models do not

This is the part worth reading before trusting any number above.

The RULE grid ran 144 combinations (140 executed, 4 reused) in 1,116 s. The
winner — monthly rebalance, max 3 positions, `momentum_lookback=20`,
absolute-momentum filter on, score weighting — returns **+77.56%** over the
2024-01-01 → 2026-10-20 holdout: annualized **+25.37%**, alpha **+18.21%** vs
`H00905.CSI`, information ratio 0.458, Sharpe 0.908, max drawdown 20.0%, beta
0.607, ¥11,737 in fees.

**Neither ML ranker cleared the gates that were specified for it:**

- *Holdout rank IC* was required to be positive in **all 6** folds. LightGBM was
  positive in 4/6 (mean 0.0306), LSTM in 4/6 (mean 0.0384). Both fail.
- *Incremental alpha* — ML had to beat RULE on the same fold split, or not ship.
  LightGBM lost all 3 grid configs (alpha −0.0141 / −0.0026 / +0.0338 against
  RULE's +0.1821 / +0.1757 / +0.1752). ENSEMBLE lost all 3 (+0.0641 / +0.0712 /
  +0.0355) — the 0.3 LightGBM weight drags the 0.3 LSTM weight below the pure
  rule baseline. LSTM passed 2 of 3 but **lost the grid's #1 config** (+0.1646 vs
  +0.1821), and bought its two passes with beta 1.08–1.19 and max drawdown
  0.41–0.42 against RULE's 0.61–0.69 and 0.18–0.20. Its information ratio did
  improve (0.74/0.88/1.02 vs 0.458/0.483/0.460), which makes it a candidate for
  further work rather than a result to discard.

All three ETF `ModelVersion` rows are therefore `status=READY` but
**`is_active=False`**, each carrying a `deployment_note` recording exactly these
numbers. With nothing active, `rotation_engine` resolves no predictor and serves
RULE, and an ENSEMBLE request renormalises to `{'RULE': 1.0}` instead of
crashing — behaviour pinned by `RegistryFallbackScoringTests` (10 tests), so the
19:45 beat task cannot fail on a cold environment.

Backtest rows 153–161 are retained for audit but must **not** be quoted: their
models were trained through 2026-09-14, overlapping the holdout, so their
apparent +513.76% / alpha +68.55% is in-sample memorisation. The honest numbers
come from the `--end 2023-11-30` retrain (versions `*-oos23`, rows 162–170),
which also purges the 20-session label horizon. Deleting the contaminated rows
would be irreversible, so they are labelled instead: each of the nine carries an
`INSAMPLE-` name prefix and a `report.holdout_integrity` note, so sorting
`/etf/backtests/?sort=alpha` shows them as what they are rather than as the best
result the module ever produced.

Backend test count is 434 against a `MIN_TEST_COUNT` floor of 362.

### version 0.1.17

#### Removed:

- **The entire authentication module.** This is a single-user experimental project,
  so the JWT + HttpOnly-cookie refresh stack, registration, email verification,
  password reset, subscription tiers, usage metering and developer API keys had no
  second user to protect and were actively costing correctness. **Breaking API
  change**: `SPECTACULAR_SETTINGS['VERSION']` goes `0.1.13` → `0.2.0`.
  - **Endpoints deleted** (all now 404): `/api/v1/auth/token{,/refresh,/verify}/`,
    `/api/v1/auth/{login,refresh,logout,session}/`,
    `/api/v1/users/{register,verify-email,password-reset,password-reset-confirm}/`,
    `/api/v1/users/{profile,subscriptions,usage}/`, and `/api/v1/developer/keys/`.
    `/api-auth/` is no longer routed either, but it is **not** a 404: the SPA
    catch-all's negative lookahead no longer excludes that prefix, so the path
    renders the app shell. Nothing remains that issues or accepts a credential.
  - `REST_FRAMEWORK` is now `DEFAULT_PERMISSION_CLASSES = [AllowAny]` with
    `DEFAULT_AUTHENTICATION_CLASSES = []`. SessionAuthentication was deliberately
    left out rather than demoted to last: with JWT gone it would become the first
    authenticator to engage for a browser holding an `/admin/` session cookie, and
    its CSRF enforcement would 403 same-origin SPA writes — a new bug the removal
    would otherwise have introduced. All 23 per-route `IsAuthenticated` gates and the
    implicit `IsAuthenticatedOrReadOnly` default are gone. **This opens writes, not
    just reads**: twenty `@action` routes declared `methods=['post']` (model
    training, news and macro ingestion, screener and factor recalculation, backtest
    pause / resume / restart) plus every viewset's create/update/destroy used to
    refuse an anonymous caller and now accept one, with no throttling left to bound
    them. `docs/reference/api.md` §2 states the deployment consequence — keep this
    API on localhost or a trusted network.
  - `apps/users` deleted outright (`UserProfile`, `Subscription`, `APIUsage`,
    `APIUsageMiddleware`, the cookie/JWT view layer, signals, admin overrides) and
    `apps/developer` reduced to `ChangelogEntry` (`DeveloperAPIKey` +
    `APIKeyAuthentication` deleted). App count ten → nine. `django.contrib.auth` and
    `/admin/` stay, so `createsuperuser` still works — now for admin access only.
  - **All DRF throttling removed** (`apps/core/throttling.py` deleted, no
    `DEFAULT_THROTTLE_CLASSES`/`_RATES`). The tier throttles keyed on
    `request.user.profile.subscription_tier`, so they were the last consumer of the
    subscription model. No 429 responses anymore.
  - **User foreign keys dropped from domain models**: `ScreenerTemplate.owner`,
    `AlertRule.owner` (made nullable first, in its own commit, so the permission
    change and the schema change could land separately), `BacktestRun.user`.
    `AlertRule.__str__` returned `"{owner.username} - {name}"` and now returns the
    name. `owner`/`owner_username`/`user`/`user_username` leave the API payloads, and
    `run_summary.csv` loses its `user_id`/`user_email` columns.
  - **Alerting is now settings-driven**: new `ALERT_NOTIFY_EMAILS` replaces
    `rule.owner.email`; the SMS webhook payload carries `alert_rule_id` instead of
    `user_id`; the Channels fan-out collapses from per-user `alerts_user_{id}` to one
    global `alerts` group. `SIMPLE_JWT`, all `AUTH_COOKIE_*`, and `FRONTEND_URL`
    leave settings (only `DJANGO_SECRET_KEY` remains, still as Django's `SECRET_KEY`),
    and `djangorestframework-simplejwt` leaves `requirements/base.txt`.
    **Configure `ALERT_NOTIFY_EMAILS` or the email channel goes quiet**: it defaults
    to `[]`, and an event is only marked `SENT` when at least one channel actually
    dispatched, so a rule whose only channel is `email` now records `FAILED` instead
    of mailing its owner. Existing rules are affected silently — there is no error,
    just a `FAILED` row per trigger. `test_email_channel_without_recipients_records_failed_dispatch`
    asserts that outcome so it cannot be softened into a silent success by accident.
  - **WebSockets are open**: `AuthMiddlewareStack` removed from `config/asgi.py`, so
    `/ws/alerts/` needs no session and no `?token=` — which also drops a per-connection
    DB round-trip. `config/routing.py` was deleted: it duplicated this wiring and was
    imported by nothing, so edits to it had never had any effect.
  - **Frontend**: `lib/api.ts` sheds ~430 lines (in-memory access token,
    `BroadcastChannel('fa-auth')` cross-tab refresh mutex, proactive-refresh timer,
    hand-rolled `decodeJwtExp`, the 401→refresh→retry interceptor, login/logout/
    session-bootstrap, API-key minting) and stops sending `credentials: 'include'`,
    so the SPA no longer transmits `sessionid` to the API either. `main.tsx` renders
    synchronously instead of blocking first paint on a `/auth/session/` probe plus a
    possible `/auth/refresh/`. `AuthSettingsPanel.tsx` deleted; `/settings` is now
    just the language selector.
  - **Two silent bugs fixed as a side effect.** `useAlertsSocket.ts` suppressed
    reconnection when no credential was present, and `BacktestWorkbenchPage.tsx`
    early-returned from both `setInterval` callbacks on the same check — so an
    unauthenticated visitor's alert stream never reconnected and backtest progress
    never live-updated, with no console error either time. A test had even been
    written asserting the polling suppression as desired behaviour; it is deleted.
    Both paths are now asserted directly instead: `useAlertsSocket.test.ts` drives a
    fake socket through open → close → backoff → give-up (it had no tests at all),
    and the surviving workbench test covers unconditional polling.
  - `scripts/smoke_api_check.sh` and `scripts/measure_page_api_latency.sh` no longer
    require `SMOKE_USERNAME`/`SMOKE_PASSWORD` (both keys are now dead in `.env`).
    The smoke check gained two assertions: `/auth/login/` and `/developer/keys/`
    must return 404, and an **unauthenticated `POST /api/v1/alerts/` must return
    201 with no `owner` in the response body** — followed by a `DELETE` that must
    return 204, so the probe cleans up after itself. That write path had no
    automated coverage at all before, only a hand-run `curl`.
  - **Deliberately untouched**: `has_stale_task_owner` and its helpers. "Task owner"
    in `apps/backtest/task_health.py` means **Celery worker** ownership, not
    authentication, and is unrelated to this removal.

### version 0.1.16

#### Changed:

- **Model artifacts moved out of git into a MinIO S3 object store** — completing the
  git-bloat half of the artifact-storage backlog (the storage abstraction + the
  migrate/sync/verify commands were merged earlier). MinIO is deployed on the NAS
  (`finance_artifacts_minio` @ `192.168.31.8:9000`, ZFS dataset `DefaultMirror/minio`,
  LAN-scoped `DOCKER-USER` firewall, bucket `finance-analysis-artifacts` with versioning,
  a least-privilege scoped key). All 170 on-disk artifacts (38 families, ~86 MB) were
  migrated with `migrate_artifacts_to_store --execute --normalize-registry`; the app now
  runs `ARTIFACT_STORE_BACKEND=s3`, and `verify_artifact_store` confirms every ACTIVE
  artifact resolves in the store (cold-load from MinIO verified via `ensure_dir_local`).
  `models/` is untracked and gitignored — now a retrainable local cache; fresh clones
  repopulate via `sync_artifacts_from_store`. Forward-only: existing history keeps its
  ~58 MB of blobs, but `.git` stops growing one retained family per retrain (§6.2). The
  `models.md` reference column was renamed `Path resolves here?` -> `Present in store?`
  to match the store-aware check. Docs: `docs/how-to/artifact-store.md`; NAS runbook:
  HomeServer `docs/runbooks/minio.md`.

### version 0.1.15

#### Fixed:

- `apps/core/management/commands/validate_data_quality.py`: every order-independent streaming scan now calls `.order_by()` to clear its model's default `Meta.ordering` — the six `_write_effective_universe_daily_coverage` loops (OHLCV, TechnicalIndicator, SentimentScore, FundamentalFactorSnapshot, CapitalFlowSnapshot, FactorScore), the two `_write_cross_section_audit` scans (TechnicalIndicator `RS_SCORE`, FactorScore), and the `_validate_capital_flow_null_fields` AssetMoneyFlowSnapshot scan. Without it, `TechnicalIndicator.Meta.ordering = ['-timestamp', 'asset', 'indicator_type']` forced PostgreSQL to fully sort the ~140M rows matched by a 16-year scan of the ~99 GB / ~168M-row `analytics_technicalindicator` table before the server-side cursor could stream the first row. That multi-minute silent sort is what dropped the connection mid-run as `django.db.utils.OperationalError: server closed the connection unexpectedly` (the trigger behind the CSI 500 Step-4 validation failure). The loops only OR bits into per-date feature bitmaps, so row order is irrelevant and clearing it is result-equivalent — verified by `DataQualityValidationCommandTests` + `TechnicalIndicatorValidationRegressionTests` (18 tests) and a full-range live run that now streams past the coverage step. `EXPLAIN` confirms the Sort disappears: `Gather Merge` + `Sort` + `Parallel Seq Scan` (cost ~32.8M) becomes a plain streaming `Seq Scan` (cost ~7.3M). This complements the 2026-09-29 sargable-`timestamp` rewrite, which fixed the non-sargable WHERE clause but left this implicit ORDER BY.
- `validate_data_quality` also caps the validation session's PostgreSQL `work_mem` (`SET work_mem = '32MB'`, next to the existing `SET jit = off`) so a heavy step cannot balloon a single backend on the shared NAS host — defence-in-depth now that the coverage scans stream without sorting.
- The coverage + cross-section scans are also wrapped in `transaction.atomic()`. In autocommit, psycopg2 declares `.iterator()`'s server-side cursor `WITH HOLD`, so PostgreSQL materialised the entire ~100M-row TechnicalIndicator scan before the client received a row; the client sat app-idle for >10 min and the WSL2↔NAS connection timed out (server log: `could not receive data from client: Connection timed out`), orphaning the run and leaving the client blocked on a half-open socket. Inside a transaction psycopg2 uses a plain streaming cursor (`FETCH` per chunk), so rows flow continuously and the connection never goes idle long enough to drop. This — not the sort alone — was why the connection kept dying after the sargable + `.order_by()` fixes.

### version 0.1.14

#### Changed:

- Switched the effective stock-pool universe from the CSI 300 + CSI A500 point-in-time union to a single-index CSI 500 (`000905.SH`) universe, simplifying the cross-sectional contract and improving the risk/return balance.
- `apps/markets/benchmarking.py`: single-index contract from the `2010-01-01` floor; removed the CSI A500 launch-date branch; renamed the internal PIT benchmark to `CSI500_PIT` ("CSI 500 PIT").
- Ingestion (`apps/markets/tasks.py`) now syncs CSI 500 (`000905.SH`) constituents and benchmark history; the membership tag is `CSI500`.
- Backtest comparison curves now plot a single official `CSI 500` series (`csi500`).
- Retired `onboard_csi_a500_universe` / `rollout_csi_a500_universe`; added `onboard_csi500_universe` for the end-to-end universe onboarding + retrain workflow.
- Added migration `markets.0013` to purge legacy CSI 300 / CSI A500 membership rows, official benchmark series, the old PIT union benchmark rows, and the `CSI300`/`CSIA500` asset tags.
- Requires a data re-sync, raw backfill for CSI 500 constituents, PIT benchmark rebuild, and LightGBM/LSTM retrain (see `docs/how-to/backfill.md` and `docs/how-to/retrain.md`).

#### Fixed:

- Pure-Vite HMR flow restored at `http://localhost:5173/`: removed `base: '/static/'` from `frontend/vite.config.ts`. That base moved the entire dev server under `/static/`, where `createBrowserRouter` (which has no basename) matched no route and rendered the router's 404 error boundary — `http://<host>:5173/static/` showed "Unexpected Application Error! 404 Not Found". Production asset URLs never depended on `base`: django-vite resolves manifest paths through `staticfiles_storage.url()`, which prepends `STATIC_URL` itself, and `collectstatic` picks up `frontend/dist` via `STATICFILES_DIRS`.
- `config/settings/base.py`: `DJANGO_VITE['default']['app_client_class']` now points at the new `apps/core/vite_client.py::RootOriginDevClient`, which emits dev-mode asset URLs against the Vite origin root (`http://localhost:5173/src/main.tsx`, `http://localhost:5173/@vite/client`, `/@react-refresh`) instead of `STATIC_URL` + path — the only reason `base: '/static/'` existed. The Django-served dev mode (`DJANGO_VITE_DEV_MODE=True`) and the prod manifest mode are unchanged in behaviour.

### version 0.1.13

> **Note**: This entry is an audit checklist, not release notes. It documents the
> validation workflow used during the 0.1.13 development cycle. For proper release
> notes, see the structured entries in 0.1.12 and earlier. This section will be
> converted to standard release-note format before the 0.1.13 tag is created.

#### Frontend / Deployment: Django now serves the built SPA

**Objective**: collapse the two-origin dev/deploy topology into a single Django
origin without touching the React codebase.

**Implemented**:

- Django renders the SPA shell through `django-vite==3.1.0` +
  `whitenoise==6.8.2`. New files: `apps/core/views.py` (`SPAFallbackView`),
  `apps/templates/frontend/index.html`, `apps/core/tests_frontend.py`.
- `config/urls.py` mounts the shell at `/` and at a negative-lookahead
  catch-all `^(?!api/|admin/|api-auth/|static/|media/|ws/).*$` so every
  client-side route resolves to the SPA while DRF, admin, static, and Channels
  paths keep their own handlers.
- `frontend/vite.config.ts`: added `base: '/static/'`, `server.origin`,
  `build.manifest: true`, and `build.rollupOptions.input` pinned to
  `src/main.tsx` so the manifest keys match the Django template tag.
- `config/settings/base.py`: added `django_vite` to `INSTALLED_APPS`, inserted
  `whitenoise.middleware.WhiteNoiseMiddleware` after `SecurityMiddleware`,
  guarded-append `frontend/dist` to `STATICFILES_DIRS`, and introduced the
  `DJANGO_VITE` config block plus `DJANGO_VITE_DEV_MODE` env var (defaults to
  `DEBUG`).
- `config/settings/production.py`: enabled
  `whitenoise.storage.CompressedManifestStaticFilesStorage` so prod assets are
  pre-compressed and content-hashed.
- `compose/local/django/Dockerfile`: added a `node:22-alpine` `frontend-build`
  stage that runs `npm ci && npm run build`; the runtime stage overlays
  `/frontend/dist` onto `/app/frontend/dist`. `.dockerignore` excludes
  `frontend/node_modules`, `frontend/dist`, and `frontend/coverage`.
- `docker-compose.yml`: added an anonymous volume at `/app/frontend/dist` on
  the `django` service so the `.:/app` bind-mount does not hide the
  image-baked build.
- Mirrored `frontend/public/favicon.svg` and `frontend/public/icons.svg` into
  `apps/static/` so `{% static %}` resolves them in both dev and prod modes.

**Breaking change**:

- `FRONTEND_URL` default flipped from `http://localhost:5173` to
  `http://localhost:8000` in `config/settings/base.py` and `.env.example`.
  Verification and password-reset email links now land on Django's origin,
  which serves the SPA. **Operators who still run the pure-Vite HMR flow and
  want email links to open on `:5173` must set `FRONTEND_URL=http://localhost:5173`
  explicitly in their `.env`.**

**New env vars** (all optional; defaults shown):

- `DJANGO_VITE_DEV_MODE` = `DJANGO_DEBUG` -- when True, Django-rendered pages
  point `<script>` tags at the Vite dev server on `:5173` so HMR keeps working
  through the Django origin.
- `DJANGO_VITE_DEV_SERVER_HOST` = `localhost`.
- `DJANGO_VITE_DEV_SERVER_PORT` = `5173`.

**Unchanged**: every React component, hook, page, and `lib/api.ts` call. The
pure-Vite HMR flow at `http://localhost:5173/` still works exactly as before;
`scripts/run_frontend.ps1` / `.sh` remain the canonical entry point for it.
Same-origin serving means `fetch('/api/…')` and `ws://…/ws/alerts/` keep
working with no client-side changes.

#### Validation Checklist:

Workflow Audit Checklist

先定一条总规则

先把这条写进文档、代码注释、测试用例里：

effective_universe(date)

• overall date range: 2010-01-04 <= date < 2026-04-30
• 2010-01-04 <= date < 2024-09-23 → CSI300 only
• date >= 2024-09-23 → CSI300 ∪ A500
• 一切横截面计算、训练样本过滤、回测候选池、benchmark 构建、daily prediction，都必须调用同一套 universe 规则
• 禁止静默 fallback 到 all assets
• 如果发生 fallback，必须：
   • 打 warning

这条是总闸门。没有它，后面都容易脏。

一. fundamental data coverage

B. 因子/特征原始源

• [x] backfill pre-warmup ohlcv data for pre 2010-1-4 and pre index listing for calculation of ohlcv-derived data
1. backfill the pre 20100104 and pre index-listing data for 18 months for technical data calculation and rs_score calculation
• [x] fina_indicator 类季度财务指标是否正确 as-of 对齐，不用未来财报
• [x] 技术指标是否只用到当日及过去数据
• [x] macro snapshot validation and backfill: DXY, CNY/USD, China 6M/1Y/3Y/5Y/7Y/10Y/30Y Yield, PMI Manufacturing, PMI Non-Manufacturing, and CPI YoY
1. backfill the pre 201607 data from manually downloaded csv from gov site
2. switch from curve term = [10, 2] to [0.5, 1, 3, 5, 7, 10, 30]
3. switch runtime yield_curve to cn10y_yield - cn3y_yield
4. stick to curve type = 曲线类型：0-到期
5. rescheduled the syncing to the second day of each month at 0:10 am
6. maps the Yahoo monthly open onto month-start MacroSnapshot.cny_usd rows for 2010-01 through 2012-02 
• [x] market context validation and backfill 
• [x] Capital Flow Snapshots validation and backfill: 1311 gap periods due to upstream data source blackouts. otherwise the coverage should be complete since 2010-01-04 for CSI300 constituents, and since 2024-09-23 for A500 constituents.
• [x] technical indicator validation and backfill
• [x] fundamental snapshot validation and backfill
1. switched pe to pe_ttm
2. 55 assets have null pe_ttm rows due to TuShare upstream data source blackouts
• [x] added stale gate to localy computed indicators
1. refer to the updated technicalguide.md for the stale gate rules for each technical indicator
• [x] added calendar date validation if there are duplicated rows from the upstream
• [x] dispose pretrade_date from the system: `ExchangeTradingCalendar` stores TuShare `cal_date` as `trade_date` plus `is_open`; open-day consumers filter on `is_open=True`


要抽查

• [x] PE/PB/ROE 在 2010-2026 是否不是大面积空值
• [x] 任取一个日期，检查该日 snapshot 是否引用了未来季度财报或未来宏观值：抽查 2024-04-15，300 个 effective-universe assets 均未引用未来 `fina_indicator_ann_date` / report period / daily-basic source date；MacroContext 指向 2024-04-01 MacroSnapshot（当前 MacroSnapshot 尚未存 per-field release date）



───

C. 横截面特征

• [x] rs_score: missing values
• [x] factor score: Composite Score, Bottom Probability Score, Fundamental Score, Capital Flow Score, Technical Score

都必须确认：

• [x] 只在 当日 effective_universe 内计算
• [x] 不是拿全市场算
• [x] 不是拿未来扩大后的 universe 倒推过去
• [x] 不是 membership 缺失时直接退化成 all assets 且无告警

check random 10 dates, 每个日期核查：

• [x] universe size
• [x] rank 分位数分布
• [x] 参与横截面排名的股票清单
• [x] 是否与 membership 一致

抽查 10 个交易日：2010-01-04、2011-05-20、2013-12-31、2016-06-01、2020-03-16、2024-09-20、2024-09-23、2025-01-02、2025-12-31、2026-03-02。

结果：`FactorScore` 五个核心字段（`composite_score`、`bottom_probability_score`、`fundamental_score`、`capital_flow_score`、`technical_score`）在 10 个日期均与 `effective_universe(date)` 精确一致，`unexpected_outside_universe_count = 0`、`missing_from_universe_count = 0`；`RS_SCORE` 仍有少量 missing rows，但 10 个日期均无 outside-universe participants，且所有抽查字段取值均落在 `[0, 1]`。

D. 数据覆盖率输出

• [x] 每类 snapshot 都有 coverage report
• [x] 每类 snapshot 至少包含：
  • 日期
  • effective_universe_count
  • feature_non_null_count
  • usable_asset_count
  • dropped_asset_count
  • missing_by_feature

当前这些字段已统一出现在 `effective_universe_daily_coverage.csv` 中。

红灯项：

• [x] 未发现某关键日期 usable_asset_count 突然断崖式下降
• [x] 某大类特征在长时间段大量空值: `margin_balance_change_5d` 和 `pe_ttm_percentile_score` 主要来自 TuShare/source-side 缺口；抽查到的 `RS_SCORE` missing 则是停牌导致 exact-window 不成立
• [x] cross-sectional ranking 的母集和 effective_universe 不一致

当前 bundle 未出现 `usable_asset_count_cliff` 红灯；但 `margin_balance_change_5d` 仍存在长时间段稀疏覆盖，`null_reason_buckets.csv` 记录了 `820934` 条 `missing_margin_detail_source_row` 和总计 `826243` 条 `margin_balance_change_5d.expected_field_null`。这类缺口主要是原始 `margin_detail` 源缺失，5 日差分 warmup 已由单独的 `margin_diff_5_warmup_insufficient` reason 统计。`pe_ttm_percentile_score` 的抽查 missing 则来自最新 `FundamentalFactorSnapshot.pe_ttm = NULL`，对应 TuShare `daily_basic.pe_ttm` 的 source-side null / blackout。另一方面，当前抽查到的 `RS_SCORE` missing participants 不是 universe 泄漏，而是 full-day suspension 让 exact 20-trading-day window 不成立；这部分属于预期跳过而不是 TuShare blackout。

二、membership 层 audit

这一层查的是：谁在 universe 里、从什么时候开始在、你有没有把未来名单拿回过去用。

A. IndexMembership 数据完整性

• [x] CSI300 历史快照是否覆盖训练窗和回测窗
• [x] A500 历史快照是否只从真实发布时间开始使用
• [x] 每次成分调整是否能落到最近有效日期

你现在尤其要查

• [x] 2010-2026 期间，CSI300 是否连续可用
• [x] 2024-09-23 之后，A500 是否连续可用

当前 DB 审计结果（2026-05-16）：

• `000300.SH`：最早 snapshot = `2010-01-04`，最新 snapshot = `2026-05-06`，distinct snapshot dates = `725`
• `000510.CSI`：最早 snapshot = `2024-09-23`，最新 snapshot = `2026-04-30`，distinct snapshot dates = `20`，`2024-09-23` 之前 row count = `0`
• 对 `2010-01-04 .. 2026-04-30` 的官方开市日运行 `pit_membership_coverage_gaps(...)`，总 gap count = `0`
• 对 `2024-09-23 .. 2026-04-30` 的 A500 专项检查，gap count = `0`
• 所有 snapshot 日期都落在 SSE 开市日；resolver 使用 `latest snapshot <= target_date` 取最近有效快照；两条指数的最大快照 carry gap 均为 `22` 个交易日

因此，Section A 就“历史覆盖、A500 起始边界、连续可用性、最近有效快照可解析”这几个完整性问题可以先关闭。`公告日生效` vs `调样生效日` 的制度解释仍留到 Section B 处理。

───

B. membership 解释规则

• [x] 用的是“公告日生效”还是“调样生效日”
• [x] 对两次 snapshot 之间的日期，是否采用 forward fill 到下次变更前
• [x] 对 snapshot 缺失的日期，是 fail、skip，还是 fallback
• [x] 如果 fallback，是否记录并阻断主流程
• [x] 允许 forward fill 最近一次有效 snapshot
• [x] 不允许在没有历史起点的时期凭空 forward fill
• [x] A500 在 2024-09-23 之前应视为 不存在，不是“空表时默认今天名单”

当前实现规则（2026-05-16 代码审计）：

• `sync_index_constituent_universe()` 直接把 TuShare `index_weight.trade_date` 落到 `IndexMembership.trade_date`；系统没有单独存 `announcement_date` / `effective_date` 双字段。因此当前实现实际上是“按 provider 给出的 snapshot/trade_date 口径生效”，不是“先存公告日再另算生效日”的双口径模型。
• `resolve_effective_index_snapshot_dates()` 对每个指数执行 `trade_date <= target_date` 且取最新一条，所以两次 snapshot 之间采用“最近一次有效快照 forward fill，直到下一次 snapshot 替换”为止。
• `pit_membership_coverage_gaps()` / `ensure_pit_membership_coverage()` 的规则是：如果某个 required index 在目标日期之前从未出现过历史起点，则判为缺失并直接报错；canonical workflow 不是 skip，也不是 fallback 到 all assets。
• `backfill_model_data`、训练特征构建、backtest universe 选择等主流程都先调用 `ensure_pit_membership_coverage(...)`；缺历史时抛 `PITMembershipCoverageError`，命令层再转成 `CommandError` 终止流程。validator 会把 gap 写进 `index_membership_history_gaps`，但不会静默放大 universe。
• 允许 forward fill 最近一次有效 snapshot，但只允许在“已有历史起点”的前提下 forward fill；没有历史起点时，`point_in_time_union_asset_ids()` 最多返回空，而 canonical `effective_universe_asset_ids()` 会先做 coverage guard，不允许凭空造出母集。
• `required_pit_index_codes_for_date()` 明确规定：`2010-01-04 <= date < 2024-09-23` 只要求 `000300.SH`，`date >= 2024-09-23` 才额外要求 `000510.CSI`。因此 A500 在 `2024-09-23` 之前被视为“不存在/不要求”，不是“空表时默认今天名单”。

因此，Section B 可以先按当前实现关闭：规则是“provider `trade_date` 作为生效 snapshot date + 最近有效快照 forward fill + 缺历史即 fail fast”。如果后续要严格区分“中证公告日”与“调样正式生效日”，需要先引入独立字段和对应 source 证据，当前表结构还不支持这两种制度并存。

───

C. effective_universe 验证

• [x] 2024-09-22：只能有 CSI300
• [x] 2024-09-23：开始允许 CSI300 ∪ A500
• [x] 去重逻辑正确，同一股票不会在 union 中重复计数

要输出

• [x] 每个抽查日的 constituent_count
• [x] union_count
• [x] overlap_count
• [x] added_by_a500_count

当前 DB 抽查结果（2026-05-16）：

• `2024-09-22`：`CSI300 snapshot=2024-09-02`，`A500 snapshot=None`，`CSI300 constituent_count=300`，`A500 constituent_count=0`，`union_count=300`，`overlap_count=0`，`added_by_a500_count=0`；`union_equals_csi300=True`
• `2024-09-23`：`CSI300 snapshot=2024-09-02`，`A500 snapshot=2024-09-23`，`CSI300 constituent_count=300`，`A500 constituent_count=500`，`union_count=566`，`overlap_count=234`，`added_by_a500_count=266`
• `2025-01-02`（补一个 post-launch 抽查日）：`CSI300 snapshot=2025-01-02`，`A500 snapshot=2024-12-31`，`CSI300 constituent_count=300`，`A500 constituent_count=500`，`union_count=564`，`overlap_count=236`，`added_by_a500_count=264`
• 三个抽查日都满足 `duplicates=False`；A500 已存在的抽查日满足 `union_count = csi300_count + a500_count - overlap_count`

因此，Section C 可以先关闭：`2024-09-22` 的 effective universe 仍然严格等于 CSI300，`2024-09-23` 起开始并入 A500，且 union 去重逻辑工作正常，没有重复资产计数。

───

D. 禁止的behavior

• [x] 用 2024-09-23 的 A500 名单外推到 2010-2024
• [x] membership 缺失时静默回退到 all assets
• [x] benchmark 和 candidate pool 使用不同 universe 口径
• [x] training 用一个 universe，daily prediction 用另一个，但没有版本标记

当前代码/样本审计结果（2026-05-16）：

• “用 `2024-09-23` 的 A500 名单外推到 `2010-2024`” 这一红灯当前未发现：`required_pit_index_codes_for_date()` 在 `2024-09-23` 之前只要求 `000300.SH`，Section C 抽查也证明 `2024-09-22` 的 union 仍然严格等于 CSI300。
• “membership 缺失时静默回退到 all assets” 当前未发现：训练特征/标签构建、`backfill_model_data`、factor/RS 刷新、backtest candidate 选择都先调用 `ensure_pit_membership_coverage(...)`；缺历史时会抛 `PITMembershipCoverageError` / `CommandError`，validator 也会把 gap 写入 `index_membership_history_gaps`，不是 silent fallback。
• “benchmark 和 candidate pool 使用不同 universe 口径” 当前样本未发现：backtest candidate pool 先取 `point_in_time_union_asset_ids(dt)` 再与当日可交易 `OHLCV` 交集；PIT benchmark 行也基于同一个 `resolve_point_in_time_union_membership()` 生成。抽查 `2024-09-23`、`2025-01-02`、`2025-12-31` 时，benchmark `constituent_count` / `overlap_count` 与 live PIT resolver 完全一致；benchmark 额外记录的 `weighted_constituent_count` 和 `missing_prices` 只是价格可得性层，不是另一套 membership 规则。
• “training 用一个 universe，daily prediction 用另一个，但没有版本标记” 当前未发现“口径分叉”：训练的 `_create_feature_matrix()` / `_create_labels_for_training()` 用 `ensure_pit_membership_coverage(...) + point_in_time_union_asset_ids_by_dates(...)`，日常 heuristic / LightGBM / LSTM prediction 都用 `effective_universe_assets(as_of, ...)`。这几条路径都落在同一套 PIT helper 上。

当前可保留的 follow-up：

• LightGBM / generic `ModelVersion` metadata 里还没有显式的 `effective_universe_policy` / `universe_version` 字段，所以“当前没有观察到训练/日推 universe 分叉”可以关闭，但“把 universe policy 做成 artifact provenance” 仍应留到训练层 Section 3C 继续补。
• PIT benchmark builder 当前和 candidate pool 使用同一 membership resolver，但 benchmark build path 本身没有额外调用 `ensure_pit_membership_coverage()` 做对称 fail-fast；在当前数据完整时不会造成口径错位，但如果要把 guard 做到完全一致，后续可以再补这一层防线。

───

三、training 层 audit

这一层查的是：模型到底学了什么样本，标签是不是对的，训练时是否混入了不该进来的股票和未来信息。

A. 训练样本过滤

• [x] 每条训练样本 (asset, date) 在该日必须属于 effective_universe(date)
• [x] 对 pre-2024-09-23，不允许 A500-only 资产混入
• [x] 对 post-2024-09-23，允许 CSI300 ∪ A500

要抽查

• [x] 随机抽 50 条训练样本，验证资产是否属于当日 universe
• [x] 抽 10 条 2024-09-23 前的样本，确认没有 A500-only 资产
• [x] 抽 10 条 2024-09-23 后的样本，确认 union 生效

当前代码/样本审计结果（2026-05-16）：

• LightGBM 的 `_create_feature_matrix()` 会先对目标交易日执行 `ensure_pit_membership_coverage(...)`，再用 `point_in_time_union_asset_ids_by_dates(...)` 构造 `membership_by_date`，最后逐行执行 `pit_in_universe = asset_id in membership_by_date[date]` 并过滤非 PIT 成员行；`_create_labels_for_training()` 在写入 label 前也有同一条 `if asset_id not in membership_by_date[target_date]: continue` 守卫。LSTM 训练直接复用这两个 helper，因此样本口径一致。
• `rebuild_lightgbm_pipeline` / `rebuild_lstm_pipeline` 在进入训练前，会先对整个训练窗口做一次 `ensure_pit_membership_coverage(...)`；如果 membership 历史缺口覆盖到训练窗口，命令层会直接失败，不会带着坏 window 继续训练。
• 对当前 live 训练窗口 `2016-06-01 -> 2024-12-31` 抽取 7d 训练标签样本做 read-only 审计：`training_sample_count=635139`，`full_membership_violations=0`。
• 随机抽 50 条训练样本，结果 `random50_bad=0`；50/50 都属于各自日期的 `effective_universe(date)`。
• 抽 10 条 `2024-09-23` 前样本，结果 `pre10_bad=0`，且全量 pre-launch 样本满足 `pre_launch_non_csi300_violations=0`；也就是说 `2024-09-23` 前训练样本仍然严格等于 CSI300 口径，没有 A500-only 资产混入。
• 抽 10 条 `2024-09-23` 后样本时，专门从 “A500 新增而非 CSI300” 的 post-launch 样本里取样，结果 `post_added10_bad=0`；样本中可见 `000009.SZ`、`000690.SZ`、`688099.SH`、`600008.SH` 等 `in_union=True` 且 `in_csi300=False` 的资产。全量 post-launch 训练样本里共有 `post_launch_a500_added_sample_count=17801` 条这类记录，说明 union 已实际进入训练集，不只是代码层声明。

因此，Section 3A 的前三条样本过滤要求和三个抽查项可以先关闭

───

B. 标签生成

• [x] 3d / 7d / 14d / 30d 的标签逻辑分别明确
• [x] 标签窗口只使用未来收益本身，不带任何未来特征
• [x] label 与 feature date 对齐，没有 off-by-one
• [x] 停牌、退市、缺失价格样本如何处理有明文规则

要抽查

• [x] 任取一个 asset/date，手工算一次 3d 和 7d label
• [x] 对边界日（如年末、停牌前）检查 label 是否异常
• [x] 标签生成前后样本数变化是否合理

当前代码/样本审计结果（2026-05-16）：

• `_create_labels_for_training(start_date, end_date, horizon_days)` 的公式是统一的：先取 `(asset, target_date)` 当日 `close` 作为 `start_price`，再取该 asset 第一条满足 `date >= target_date + horizon_days` 的未来 `close` 作为 `end_price`，只用 `forward_return = (end_price - start_price) / start_price` 打标签：`>= +2% -> UP`，`<= -2% -> DOWN`，其余为 `FLAT`。因此 3d / 7d / 14d / 30d 的标签定义本质上是同一公式，只是 `horizon_days` 不同。
• 需要区分“helper 能算”与“当前训练入口支持”：直接调用 `_create_labels_for_training(..., 14)` 时，当前 DB 可生成 `635056` 条 14d label；但 `train_lightgbm_models()`、`train_lstm_models()`、`rebuild_lightgbm_pipeline`、`rebuild_lstm_pipeline` 以及当前 API / 推理入口都只 expose `3 / 7 / 30`，不接受 14d 作为 active horizon。
• 标签窗口只使用 future price 本身，不引用任何 future feature：LightGBM 训练先构造 `labels_df(date, asset_id, label)`，再用 `X_df.merge(labels_df, on=['date', 'asset_id'], how='left')` 对齐并丢掉 `label is null` 的行；LSTM `_build_sequences()` 则拿“以 `target_date` 结尾的历史 sequence”去查 `labels_dict[(target_date, asset_id, horizon)]`。因此 label key 与 feature row 使用的是同一个 `(date, asset_id)`，没有 off-by-one，也没有把未来特征拼进训练样本。
• 对 live 训练窗口 `2016-06-01 -> 2024-12-31` 做 read-only 审计，PIT feature rows 共 `635229` 条；对应标签数分别是 `3d=635185`、`7d=635139`、`30d=634850`。样本减少仅 `44 / 90 / 379` 条，占比约 `0.0069% / 0.0142% / 0.0597%`，随 horizon 变长而增加，变化量合理。
• 上述缺 label 的行，当前样本里本质上都属于“在 helper 查询窗口 `end_date + horizon_days + 7` 内找不到满足 `date >= target_date + horizon_days` 的 future OHLCV” 而被跳过；`start_price <= 0` 当前样本里为 `0`。因此对停牌、退市、缺失价格、以及训练窗口尾部靠近年末的样本，当前规则是：拿得到未来价格就按第一条满足阈值的 future price 打 label，拿不到就直接 drop，不会硬造 label。
• 手工抽查一个普通样本：`601899.SH` 在 `2016-06-01` 的 `start_price=2.51`。3d 标签使用 `future_threshold=2016-06-04` 之后第一条价格 `2016-06-06 -> 2.55`，`forward_return=+1.5936%`，所以是 `FLAT`；7d 标签使用 `future_threshold=2016-06-08 -> 2.54`，`forward_return=+1.1952%`，也是 `FLAT`。
• 年末边界抽查：`300308.SZ` 在 `2024-12-31` 的 `start_price=122.89`。3d 标签使用 `2025-01-03 -> 122.39`，`forward_return=-0.4069%`，为 `FLAT`；7d 标签使用 `2025-01-07 -> 127.71`，`forward_return=+3.9222%`，为 `UP`。跨年没有观察到 off-by-one 异常。
• 缺 future price 的边界样本也能对上代码规则：`002123.SZ` 在 `2024-12-30` 的 3d label 需要 `future_threshold=2025-01-02` 之后的价格，但该 asset 下一条 OHLCV 到 `2025-01-16` 才出现，已经超出 3d helper 的查询上界 `2025-01-10`；因此这条样本会被视为“无可用 future price”而跳过。7d 下同理，`2024-12-25` 到 `2024-12-30` 的几条末端样本也都会因下一条价格晚到 `2025-01-16` 而被 drop。

因此，Section 3B 当前可以先关闭：label 定义本身是“同日 feature + 未来第一条满足阈值的价格”的纯 future-return 规则，没有观察到 off-by-one 或 future-feature 泄漏；需要额外记住的实现细节只有两点，一是 active horizon 仍然只有 `3 / 7 / 30`，二是长停牌/退市/窗口尾部缺未来价时样本会被直接丢弃。

───

C. 特征 schema 一致性

• [x] 训练时 feature list 固化
• [x] 不允许 feature 缺失后静默补 0 而不记录

需要保存到 artifact 的信息
• [x] feature_names
• [x] feature_count
• [x] training_window_start/end

当前代码/实现状态（2026-05-16，null-handling 改造已落代码，但 active artifact 仍需重训才能完全切到新口径）：

• 对“训练时 feature list 固化”这一条，当前 real ML 训练路径可以先关闭：`_create_feature_matrix()` 在返回的 DataFrame attrs 里固定 `feature_names`；LightGBM 训练对 `selected_feature_names` 精确取列训练，并把同一份列表写进磁盘 `metadata.json`、`LightGBMModelArtifact.feature_names`、以及按 horizon 注册的 `ModelVersion.feature_schema`。当前 active `LightGBMModelArtifact` 的 `lgb-3d/7d/30d-2024-12-31` 三个 artifact 都是 `feature_name_count=39`，且都满足 `feature_schema_size=39`、`training_window_start=2016-06-01`、`training_window_end=2024-12-31`。
• LightGBM 新训练路径现在会显式使用 `missing_value_strategy='native_nan'`：upstream missing、财报未披露、warm-up gap、跨表 join miss、以及 stale technical value 不再被统一改写成 `0.0 / 0.5 / 1.0 / 50.0`，而是作为 `NaN` 留给树模型自己学 split direction。与此同时，artifact metadata / disk `metadata.json` 会记录 `missing_value_strategy`，因此新 artifact 已经具备缺失值口径的 provenance 字段。
• LSTM 训练不再直接吞 raw `NaN` tensor，而是复用同一份 raw-NaN feature matrix 后，把每个 base feature 扩成 `[feature, feature__is_missing]` 两列；numeric branch 在 scaler 之后才把 `NaN -> 0.0`，missingness 本身通过 mask 列保留下来。因此 LSTM 现在的 missingness contract 是“mask-and-zero-impute after scaling”，不是旧版的无区分 `0.0` / `0.5` neutral fill。
• LSTM 训练也因此不再只是复用“同一份 feature schema”，而是复用“同一份 base feature schema + 明确的 missingness mask 扩展”。新的 `ModelVersion.feature_schema` 会包含这些 `__is_missing` 列，metadata 里也会记录 `missing_value_strategy='mask_and_zero_impute'`。线上运行是否已经切到这套 schema，取决于环境里当前 active/READY 的真实 LSTM artifact；如果数据库里还残留历史 stub row，LSTM runtime 现在会优先跳过 stub，而 `train_prediction_models()` 也会在刷新 ensemble baseline 时把 active stub 退役。
• 因此，`feature_names` / `feature_count` / `training_window_start/end` / `horizon` 这些信息，在当前 real LightGBM / LSTM artifact surface 上已经实际落盘或落库；一个代表性 host 路径 `models/lightgbm/3d_lgb-3d-2024-12-31/metadata.json` 当前存在，键集至少包括 `feature_names`、`horizon_days`、`training_window_start`、`training_window_end`、`version`、`trained_at`、`lgb_params`、`pruning`。
• 但 “artifact 保存 feature schema、训练窗口、universe policy、horizon” 这一整条还不能关闭，因为 `effective_universe_policy` 还没有被显式保存；与此同时，`label_definition`、`code_version` / `git_commit`、`data_snapshot_version` 也都没有出现在当前 active `LightGBMModelArtifact` metadata 里。
• 推理侧仍然不满足 strict schema validation。新 LightGBM artifact 会按 `missing_value_strategy` 走 raw-NaN path，而 legacy artifact 仍保持旧 sentinel fallback；LSTM 新 artifact 会把缺失值编码成 mask + finite tensor，但这仍然不是“遇到 schema drift 直接报错”的 fail-fast contract。也就是说，“strictly validate schema” 这一条还不能关闭。
• “不允许 feature 缺失后静默补 0 而不记录” 这条目前也只能算部分修复：LightGBM 新 artifact 已不再把 genuine missingness 无差别补 `0.0`，LSTM 新 artifact 会显式记录 `missing_value_strategy` 并把 missingness 编进 `__is_missing` 列；但 legacy artifact 仍会沿用旧行为，而且当前代码还没有统一的 warning / audit event 去记录所有 runtime schema mismatch。
• registry split 的持续污染源已经移除：`train_prediction_models()` 不再生成 `phase14_training_stub` 的 generic LightGBM/LSTM `ModelVersion` 行，而是只刷新 ensemble baseline；同时，它会把历史 active stub 行退役。对于老数据库里残留的 inactive stub 历史记录，现在也可以用一次性管理命令 `python manage.py purge_prediction_model_stubs --apply` 直接清掉。因此，这个问题现在主要收缩成 provenance 字段仍不完整的审计问题，而不是 runtime 还会继续被新的假 registry 行污染。

因此，Section 3C 当前仍然只能部分关闭：真实训练 artifact 已经能固定并保存 feature list / feature count / training window，并且新代码已经把 genuine missingness 从“统一 sentinel fill”推进到了 “LightGBM raw NaN / LSTM mask-aware finite tensor” 的更合理契约；`train_prediction_models()` 这条 registry pollution 路径也已经被移除。但 strict schema validation、统一 warning/audit、以及 `effective_universe_policy` / `label_definition` / `code_version` / `data_snapshot_version` 等 provenance 字段都还没补齐。另一个实际落地动作仍然是：需要重训并切换 active artifact，才能让 live 预测全面采用这套新 missingness contract。

───

D. 模型质量

所以要查：

• [x] 训练集/验证集/样本外测试集是否严格分时: manually checked
• [x] 没有用 2025 的信息去选 2024 前的模型
• [x] 不同 horizon 没有共用错误标签或错误 artifact

如果前 3 个漂亮，第 4 个长期不行，问题大概率还是：

• 特征无效
• 标签不对
• 或横截面口径脏

当前代码/样本审计结果（2026-05-17）：

• LightGBM 当前不满足“训练集 / 验证集 / 样本外测试集严格分时”。`train_lightgbm_models()` 会先把整窗 `X_df` 与 `labels_df` 对齐成 `X_train_aligned`，随后直接对全量矩阵执行 `scaler.fit_transform(X_train)`、`lgb.train(...)`，最后再在同一份 `X_train_scaled` 上回算 `accuracy = mean(y_pred == y_train)`。代码里没有独立 validation split，也没有 out-of-sample test slice。因此当前 active `LightGBMModelArtifact.metrics_json['accuracy']` 本质上是 in-sample training accuracy，不是严格时间切分下的 validation / OOS 指标。
• LightGBM 的 calibration 也不是 time-aware validation：训练后直接 `CalibratedClassifierCV(model, method='sigmoid', cv=5)` 作用在同一份训练矩阵上，代码里没有传入任何基于日期的 splitter。也就是说，即使这里不一定显式 random shuffle，它仍然不是“按时间顺序切 train / val / test”的协议。
• LSTM 的 split 逻辑相对更干净：`_train_single_horizon_lstm()` 会先按 `sample_dates` 升序排序，再做前 80% 训练、后 20% 验证；scaler 也只在 `X_train` 上 fit，再 transform `X_train / X_val`。因此它满足“训练 / 验证严格先后切开”，但仍然没有独立样本外测试集，所以第一条在系统层面还不能关闭。
• LSTM 仍然存在训练阶段的随机打乱：虽然 train / val 边界是按时间切开的，但 `DataLoader(train_ds, batch_size=128, shuffle=True)` 会把训练切片内部的 batch 顺序打乱。因此如果 checklist 的要求是“整个训练过程完全不打乱时间顺序”，第二条也还不能关闭；当前最多只能说“没有观察到 train / val 穿越式泄漏”。
• “没有用 2025 的信息去选 2024 前的模型” 当前主路径未发现明显时间穿越：active LightGBM artifacts 是 `lgb-3d/7d/30d-2024-12-31`，训练窗口都结束于 `2024-12-31`；LSTM registry 虽然仍挂着 active stub `lstm-2026-05-16`，但 runtime `_resolve_lstm_model_version(2026-05-16)` 实际解析到真实训练行 `lstm-2024-12-31`，其 `training_window_end` 同样是 `2024-12-31`。因此“post-2024 data 直接参与当前 main ML runtime artifact selection” 这一条当前未观察到。
• “不同 horizon 没有共用错误 label / artifact” 这一条当前可以先关闭：LightGBM 每个 horizon 都单独调用 `_create_labels_for_training(..., horizon)`、单独生成 `lgb-{horizon}d-...` version、单独注册 `LightGBMModelArtifact(horizon_days=...)`；LSTM 则按 `labels_by_horizon[horizon]` 构造标签，并在同一 version 目录下分别落 `3d_model.pt`、`7d_model.pt`、`30d_model.pt`。当前 host 文件系统里也确实存在 `models/lstm/lstm-2024-12-31/3d_model.pt`、`7d_model.pt`、`30d_model.pt` 三套独立 artifact。

因此，Section 3D 当前只能部分关闭：`不同 horizon 串 label / 串 artifact` 这一类错误当前未发现，`post-2024 information 直接选 pre-2025 model` 在主路径上也未发现；但更根本的验证纪律仍然不达标，因为 LightGBM 还没有真正的时间切分 validation / OOS，LSTM 也还没有独立 OOS test，而且训练阶段仍有 batch shuffle。换句话说，Section 3D 现在暴露的主问题不是 horizon 混线，而是 validation protocol 还不够硬。

───

四、backtest 层 audit

这一层查的是：回测有没有按你以为的方式执行。

A. 候选池生成

• [x] 每个交易日的 candidate pool 只来自 effective_universe(date)
• [x] top_n_metric 与 horizon 一致
• [x] up_threshold 真正生效
• [x] candidate_mode=top_n 真正生效
• [x] trade_score_scope=independent 真正生效

要抽查

• [x] 随机抽 5 个交易日，导出候选股票清单
• [x] 检查候选股票是否都属于当日 universe
• [x] 检查排序分数是否来自对应模型输出

当前代码/样本审计结果（2026-05-17）：

• 候选池的总闸门是 `_eligible_backtest_asset_ids(dt, cache)`：先取当日有 `OHLCV` 的 `asset_id`，再执行 `ensure_pit_membership_coverage([dt], ...)`，最后只保留 `point_in_time_union_asset_ids(dt)` 内的资产。`_build_heuristic_prediction_map()`、`_build_lightgbm_prediction_map()`、`_build_lstm_prediction_map()` 三条 prediction-source 路径都逐个迭代这同一个 helper，因此 candidate pool 的 universe gate 在 heuristic / LightGBM / LSTM 三条路径上是一致的。
• `top_n_metric` / `horizon` 对齐当前可以关闭：serializer 层 `BacktestRunSerializer.validate()` 会把 `up_prob_3d/7d/30d` 对齐到对应 `horizon_days`；runtime 侧 `_top_n_metric(run, fallback_horizon)` 也会再次把 `metric_horizon` 解析成 `3 / 7 / 30`。已有 regression `Phase15BacktestTests.test_backtest_serializer_aligns_horizon_with_top_n_metric` 覆盖了这条规范化逻辑。
• `up_threshold` 当前确实生效：`_build_heuristic_candidates()`、`_build_lightgbm_candidates()`、LSTM top-n 分支、以及 `trade_score` 分支都会先过滤 `up_probability < up_threshold` 的资产。对 read-only 样本日 `2024-02-06`，同一套 heuristic top-n 配置在 `up_threshold=0.55` 时返回 `5` 个 candidate，而把阈值提高到 `0.80` 后只剩 `3` 个，说明阈值不是写在参数里但没执行。
• `candidate_mode=top_n` 当前也确实生效：top-n 路径直接按 `top_n` 截断，`_max_positions()` 只在 `trade_score` 模式下生效。已有 regression `Phase15BacktestTests.test_top_n_mode_ignores_max_positions_but_trade_score_mode_honors_it` 已经覆盖“`top_n=2`、`max_positions=1` 仍返回 2 笔 top-n candidate，而 trade_score 模式只保留 1 笔”的差异；对样本日 `2024-02-06` 的 unsaved run 复核也得到 `rows=2`、`candidate_mode=['top_n']`。
• `trade_score_scope=independent` 当前可以关闭：`_build_trade_score_candidates()` 在 `scope != 'combined'` 时会明确写入 `trade_score_scope='independent'`，并按单一 prediction source 的 `trade_score` 排序。已有 regression `Phase15BacktestTests.test_trade_score_mode_supports_runtime_lstm_candidates_without_stored_predictions` 明确断言 payload 里的 `trade_score_scope='independent'`；对样本日 `2024-02-06` 的 unsaved heuristic run 复核结果是 `rows=3`，且所有 payload scope 都等于 `independent`。
• 对 `2024-01-01 .. 2026-04-30` 的 distinct trading dates 设 `random.seed(42)` 做 read-only 抽样，得到 5 个样本日：`2024-02-06`、`2024-06-26`、`2024-12-12`、`2025-01-14`、`2025-03-06`。使用 unsaved heuristic run（`candidate_mode='top_n'`、`top_n_metric='up_prob_7d'`、`top_n=5`、`horizon_days=7`、`up_threshold=0.55`）直接调用 `_pick_candidates()`，各日结果分别是：
• `2024-02-06`：`candidate_count=5`，`eligible_universe_count=300`，`violations=0`；candidate list = `688041, 300308, 300896, 688036, 300760`
• `2024-06-26`：`candidate_count=5`，`eligible_universe_count=300`，`violations=0`；candidate list = `688041, 002594, 688008, 600941, 002371`
• `2024-12-12`：`candidate_count=5`，`eligible_universe_count=566`，`violations=0`；candidate list = `603236, 002607, 600115, 002292, 300442`
• `2025-01-14`：`candidate_count=5`，`eligible_universe_count=563`，`violations=0`；candidate list = `688099, 603986, 002050, 603129, 002625`
• `2025-03-06`：`candidate_count=5`，`eligible_universe_count=562`，`violations=0`；candidate list = `688041, 002195, 300454, 603882, 688072`
• 上述 25 条 sampled candidates 都满足 `rank_value == signal_payload.up_probability`，同时 `signal_payload.top_n_metric='up_prob_7d'`、`signal_payload.horizon_days=7`，说明排序分数确实来自对应模型输出而不是别的列。另做一条 mismatch 复核：在 `2024-02-06` 上显式传 `top_n_metric='up_prob_30d'`、`horizon_days=7` 的 unsaved run，返回 payload 明确是 `top_n_metric='up_prob_30d'` 且 `horizon_days=30`，说明 top-n 排序真正跟 metric 对应 horizon 走，不会悄悄退回 7d。
• 当前唯一还值得记住的限制不是 candidate picker 本身，而是 validation harness coverage：`run_validation_backtests` 命令默认只生成 `top_n + horizon_days + up_threshold + prediction_source` 这一条基本路径，不会主动覆盖 `candidate_mode='trade_score'` 或自定义 `top_n_metric` 组合。这些非默认分支当前是靠单元测试 + 上面的 read-only manual audit 兜住的，而不是默认验证命令每天都跑到。

───

B. 交易执行逻辑

• [x] 开仓日只在 entry_weekdays
• [x] 平仓优先级明确：先 TP/SL 还是先持有期结束
• [x] holding_period_days 真正生效
• [x] 仓位上限、单笔资金比例、手续费、滑点都生效
• [x] 停牌/无法成交的处理有规则
• [x] create a fee model for transaction fees replacing the current .1% flat fee

你之前已经踩过：

• [x] TP/SL 配置传下去了没有
• [x] LightGBM 路径和 heuristic 路径执行逻辑是否一致
• [x] 参数写进 report 但实际上没执行，这种假生效必须排除

当前代码/测试审计结果（2026-05-17）：

• `run_backtest()` 的日循环固定是“先平仓，再判断是否开仓”。开仓只经过 `_should_enter_position(current_date, entry_weekdays)`；`entry_weekdays` 由 `_normalize_entry_weekdays()` 统一成 weekday index。现有 regression `test_backtest_supports_tuesday_thursday_top3_seven_day_hold` 复核到 buy dates 只出现在 `2026-04-07`、`2026-04-09` 两个 Tue/Thu 日，report 里也记录 `entry_weekdays=[1, 3]`。
• `holding_period_days` 当前真实生效：`_resolve_exit_date()` 会取“第一条 `>= entry_date + holding_period_days` 的交易日”作为计划平仓日，而不是简单按自然日强平。上面的 Tue/Thu 样本里，`holding_period_days=7` 对应 sell dates 是 `2026-04-14`、`2026-04-16`，与计划持有天数一致。
• 平仓优先级当前可以明确关闭：`_close_positions_for_date()` 先读当日 close；若启用 `enable_stop_target_exit`，先判 `STOP_LOSS`，再判 `TARGET_PRICE`，最后才落到 `SCHEDULED`。因此 TP/SL 在计划平仓日也会优先于普通持有期卖出。已有/新增 regressions 分别覆盖了 `TARGET_PRICE` 和 `STOP_LOSS` 分支。
• “停牌/无法成交” 现在也有明确规则，而且这一轮刚修掉一个真实缺口：开仓日如果 `buy_close` 缺失或 `<= 0`，`_open_positions_for_date()` 会直接 skip，不造假成交；平仓扫描日如果 `sell_close` 缺失或 `<= 0`，仓位会继续保留，直到后续出现第一条可成交 close 再执行卖出。原先这里存在“错过 scheduled exit 后不再重试”的缺陷，现已修复，并由 focused regression `test_scheduled_exit_retries_on_next_tradeable_price_after_invalid_close` 锁住。
• 仓位/成本参数当前确实执行，但要区分“默认真实费率”与“legacy override”两层语义：默认 backtest fee model 现在按 A 股现货费率走，买入是 `max(佣金 0.1‰, 5)` 加上 `经手费 0.0341‰ + 监管费 0.02‰ + 过户费 0.01‰`，卖出则在此基础上额外加 `印花税 0.5‰`；如果显式传 `fee_rate`，则回退到旧的对称 flat-fee override 供历史实验兼容。`capital_fraction_per_entry` 仍然通过 `deployable_capital = min(cash, initial_capital * capital_fraction)` 生效；`max_positions` 只在 `candidate_mode='trade_score'` 时作为并发持仓上限生效，`top_n` 模式仍由 `top_n` 控制。focused regressions 现在同时覆盖了默认 A 股费率（含 `5` 元最低佣金与卖出单边印花税）和 `fee_rate=1%` 的 legacy flat-fee override；后者样本里单笔总买入成本约等于 `25000`，买入成交价从 `10.00` 变成 `10.10`，卖出成交价从 `11.00` 变成 `10.89`。
• “TP/SL 配置传下去了没有” 当前可以关闭：LightGBM / heuristic / LSTM 三条 candidate builder 都把 `target_price` / `stop_loss_price` / `trade_score` 归一到同一份 `signal_payload`，`_open_positions_for_date()` 在落 BUY 前还会调用 `_backfill_prediction_trade_decision()` 补齐缺字段。现有 regressions `test_lightgbm_top_n_stop_target_exit_uses_propagated_levels`、`test_lightgbm_top_n_applies_trade_decision_policy_to_payload`、`test_open_positions_backfills_missing_prediction_trade_decision_fields` 都覆盖了这一点。
• “LightGBM 路径和 heuristic 路径执行逻辑是否一致” 当前未发现分叉：source-specific 差异只在 candidate/prediction payload 生成，真正的成交、持仓、TP/SL、scheduled exit、fee/slippage 都走同一个 `_open_positions_for_date()` / `_close_positions_for_date()` 执行层。上面的 LightGBM target test 和 heuristic stop-loss / invalid-entry tests 实际都落在同一执行分支。
• “参数写进 report 但实际上没执行” 当前未观察到假生效：`entry_weekdays` / `holding_period_days` / `enable_stop_target_exit` 仍会写进 `run.report`；这一轮又把 `fee_model` 和 `fee_parameters` 也写进了 report，同时 BUY/SELL trade metadata 会保存 `fee_breakdown`。`capital_fraction_per_entry`、structured fee 参数、legacy `fee_rate`、以及 `slippage_bps` 仍然由 `run_backtest()` 直接读取执行，`export_backtest_runs` 也会把 fee 参数导出到 `run_config_results.csv`。上面的 focused regressions 已经直接验证这些参数会改变成交价、手续费组成、和平仓后的实际 PnL。

───

D. 结果可追溯性

每个 backtest run 最好都能追到：

• [x] compare_backtest_run_id
• [x] model artifact id / model version id
• [x] horizon

这样你以后看到结果变化，能知道是：

• 数据变了
• membership 变了
• 训练变了
• 还是回测逻辑变了

当前代码/测试审计结果（2026-05-17）：

• `compare_backtest_run_id` 当前可以关闭：serializer 已经强校验 compare target 必须存在、已完成、同 strategy type、且 prediction source 兼容；comparison payload 也会把它回传给前端。这一轮又把它补进了 `run.report['compare_backtest_run_id']`，并补进 `export_backtest_runs -> run_config_results.csv`，所以 run-level 和 export-level 两条 traceability 路径现在是一致的。
• `horizon` 当前可以关闭：`BacktestRun.parameters['horizon_days']` 仍是 canonical config，trade signal payload 里每笔 BUY/SELL 也都带 `horizon_days`；这一轮又把归一化后的 `run.report['horizon_days']` 固化下来，因此单看 run 本身也能知道这是 3d / 7d / 30d 的哪一档回测。
• “model artifact id” 这一条在当前系统里应该更准确地理解为 “model artifact / model version reference”：LightGBM 路径用 `model_artifact_id`，heuristic / LSTM 路径用 `model_version_id`。这两类 reference 原本就在 trade `signal_payload` 里、也会被 `model_references.csv` 导出；这一轮又新增了 `run.report['model_references']` + `model_reference_count`，把当前 run 实际打到的 registry reference、version、horizon、feature_count、training_window_start/end 聚合到 run-level summary 上。因此这条可以按“reference id 可追溯”关闭，而不是狭义地只盯 LightGBM artifact id。
• benchmark 侧当前只能算部分可追：`run.report['benchmark']` 已经会保存 `strategy`、`source`、`benchmark_code`、`weighting_method`，足以区分“预计算 PIT benchmark” vs “runtime equal-weight fallback”；但还没有独立的 `benchmark_build_version` / benchmark artifact id，所以“benchmark build version” 仍不能关闭。
• feature schema / universe policy 也仍是部分可追：新加的 `run.report['model_references']` 会尽量从 registry metadata 里带出 `schema_version`、`effective_universe_policy`、`universe_version`、`label_definition`、`data_snapshot_version`、`code_version` / `git_commit` 等字段；但这些键是否存在取决于上游 LightGBM / LSTM artifact metadata 本身。当前 active artifacts 还没有把这些 provenance 字段补齐到位，所以 4D 后三条仍应继续保持 open。
• focused regressions 已覆盖这轮 traceability 改动：`test_run_backtest_supports_lightgbm_prediction_source` 现在会断言 run report 里确实写入 `compare_backtest_run_id`、`horizon_days`、`model_references`；`test_export_backtest_runs_includes_compare_backtest_run_id` 会断言 compare target 真实导出到 `run_config_results.csv`。因此，Section 4D 当前可以按“基础比较/模型/周期 provenance 已落 run-level + export-level，schema/universe/benchmark version 仍未补齐”来收口。


───

五、daily prediction & backtest 层 audit

这一层查的是：你每天真正给出的信号，跟训练/回测是不是同一种东西。

A. 当日 universe

• [x] daily prediction 的输入 universe 使用 effective_universe(today)
• [x] pre-2024-09-23 和 post-2024-09-23 逻辑一致
• [x] 不允许 default all-assets 扩大推理池

要抽查

• [x] 随机选一个历史日重放 daily prediction
• [x] 检查该日输入股票池是否与 backtest 同口径

当前代码/测试审计结果（2026-05-17）：

• 这一轮先确认了 ownership：heuristic `generate_predictions_for_date()`、LightGBM `generate_lightgbm_predictions_for_date()`、LSTM `generate_lstm_predictions_for_date()` 原本都直接遍历 `effective_universe_assets(as_of, ...)`，因此 membership 口径本来就走的是同一套 `effective_universe(date)` / PIT helper，不存在 default all-assets 的显式 fallback。已有 regression `test_generate_predictions_task_raises_when_required_pit_membership_is_missing` 也证明缺历史覆盖时会抛 `PITMembershipCoverageError`，不是静默放大推理池。
• 但 5A 审计时发现了一个真实 drift：backtest candidate pool 用的是“PIT effective universe ∩ 当日有 OHLCV 可交易资产”，而 daily prediction 之前只用 membership gate，没有再扣同日可交易性，因此会比 backtest 多出少量当日无有效 OHLCV 的名字。边界抽查时，这个差异在 `2024-09-20` 是 `300 vs 298`，缺口资产为 `600837.SH`、`601211.SH`；在 `2024-09-23` 是 `566 vs 564`，仍是同两只；在 `2025-01-14` 是 `564 vs 563`，缺口资产为 `000408.SZ`。
• 这个 drift 已在代码层修正：新增共享 helper `effective_universe_tradeable_asset_ids()` / `effective_universe_tradeable_assets()`，先走 `effective_universe(date)` 的 PIT membership guard，再与当日 `OHLCV(date)` 交集。现在 backtest `_eligible_backtest_asset_ids()` 和三条 daily prediction generator 都委托给同一套 helper，因此 daily prediction 与 backtest 已经回到同口径。
• pre-launch / post-launch 边界逻辑当前可以关闭：read-only 抽查显示 `2024-09-20` 只要求 `000300.SH`，有效 snapshot=`2024-09-02`，member count=`300`；`2024-09-23` 起同时要求 `000300.SH + 000510.CSI`，snapshot 分别为 `2024-09-02` / `2024-09-23`，member count=`300 + 500`，union count=`566`；`2025-01-14` 则解析到 `2025-01-02` / `2024-12-31` 两个 snapshot，union count=`564`。这些数都远小于当前 `Asset` 总量 `962`，因此“默认回退到 all assets” 当前未发现。
• “随机选一个历史日重放 daily prediction” 这一条也已补验证：在事务里对 `2025-01-14` 重放一次 heuristic daily prediction（`horizon=7`，最后 rollback），实际生成 `563` 条 prediction row；同日 `effective_universe_tradeable_asset_ids(2025-01-14)` 也是 `563`，`matches=True`。因此重放结果已经与 backtest 入口股票池一致，而不会再比 backtest 多出停牌/缺当日价格资产。
• focused regressions 现在覆盖了这轮 5A 修复：`test_generate_predictions_task_skips_effective_universe_assets_without_same_day_ohlcv` 锁住“daily prediction 不再给当日无 OHLCV 的 PIT 成员写预测”；`test_generate_lstm_predictions_task_filters_to_point_in_time_effective_universe` 和 `test_generate_lightgbm_predictions_task_filters_to_point_in_time_effective_universe` 锁住 LSTM / LightGBM 也不会脱离同一套 PIT universe gate。配合现有的缺 coverage fail-fast test，Section 5A 当前可以先关闭。

───

B. 当日特征快照

• [x] 缺失值处理与训练一致: implementation completed, pending for runtime artifact audit
• [x] macro/factor 数据使用当日可得版本
• [x] 没有因为某列缺失而整批 silent fallback

当前代码/测试审计结果（2026-05-17）：

• `macro/factor 数据使用当日可得版本` 当前可以关闭。heuristic `_feature_snapshot()` 取 `FactorScore` / `SentimentScore` 都是 `date__lte=as_of` 的最近一条；technical side 的 `latest_rsi` / `latest_momentum` / `latest_rs_score` 也都是 `date<=as_of` 再叠 freshness guard。LightGBM 单资产推理 `_extract_features_for_asset()` 对 `FactorScore`、`MacroSnapshot`、`SentimentScore` 同样都取 `<= as_of`；LSTM 推理则通过 `_build_inference_sequence() -> _create_feature_matrix(start_date, target_date, ...)`，对 factor / macro / sentiment 全部走 backward `merge_asof`。这一轮发现的真实问题是 heuristic `_resolve_context()` 之前没有带 `target_date`，历史重放时会错误读取“最新 active MarketContext”而不是历史当日 context；现已修正为按 `starts_at/ends_at` 解析 as-of context，并由 regression `test_generate_predictions_task_uses_market_context_as_of_target_date` 锁住。
• `缺失值处理与训练一致` 目前还不能关闭，但原因已经收敛得很明确：代码路径本身已经支持新契约，live artifact 还没有完全切过去。LightGBM 训练 `_create_feature_matrix(..., missing_value_strategy='native_nan')` 与推理 `_extract_features_for_asset(..., missing_value_strategy=artifact_metadata)` 在代码上是对齐的，现有 regression `test_extract_features_for_asset_preserves_nan_for_gappy_recent_history_under_native_nan_strategy` 也证明 gappy recent history 在 native-NaN 模式下会保留真实缺失而不是硬补 `0/1/50`。LSTM 训练同样先用 raw-NaN feature matrix，再扩出 `__is_missing` mask，最后才在 scaler 后 `NaN -> 0.0`；这一轮新增 regression `test_build_inference_sequence_masks_missing_feature_columns_without_aborting` 也证明 inference 端会为缺列补 mask，而不是直接失败。
• 但 runtime artifact audit 说明“代码支持”还不等于“线上当前就在用”：对 `2026-05-17` 读当前 inference surface，LightGBM `lgb-3d-2024-12-31`、`lgb-7d-2024-12-31`、`lgb-30d-2024-12-31` 通过 `_load_model_artifacts()` 读出来的 metadata 里都没有 `missing_value_strategy`；LSTM runtime resolve 到的 artifact 也同样没有这个键。因此推理时会落回 `legacy_neutral_fill` / legacy 路径，而不是新约定的 `native_nan` / `mask_and_zero_impute`。换句话说，5B 的剩余问题已经不是“代码没有 missingness contract”，而是“当前 active artifact metadata 还没把 contract 带进 runtime”，所以这条仍应保持 open，直到重新训练/激活带完整 metadata 的 LightGBM / LSTM artifact。
• `没有因为某列缺失而整批 silent fallback` 当前可以关闭。LightGBM 推理对缺失 feature key 走的是 `_resolve_prediction_feature_value()` 的逐列补值 / `NaN` 路径，不会因为某一列不存在就让整只股票或整批预测退回另一套逻辑；LSTM 推理 `_build_inference_sequence()` 会对缺失 base feature 自动补列，并生成 `__is_missing` mask。新加的 `test_build_inference_sequence_masks_missing_feature_columns_without_aborting` 已经直接覆盖“缺一个 feature column 仍然能建 sequence”这条规则。因此当前 remaining risk 是 legacy artifact 的静默 neutral fill，不是“因为缺一列就整批不推理/偷偷 fallback 到别的批处理路径”。

───

C. 模型选择

• [x] daily prediction 使用的 artifact id 明确
• [x] 3d/7d/30d 不会串模型
• [x] LightGBM、LSTM 版本切换有 registry 记录
• [x] active model registry 与实际调用一致

要抽查

• [x] 一次 daily prediction 结果里打印：
  • model_version
  • artifact_id
  • horizon
  • feature_count
  • universe_size

当前代码/数据审计结果（2026-05-18）：

• `daily prediction 使用的 artifact id 明确` 当前可以关闭。`2026-05-15` 已刷新 reference daily prediction，tradeable universe 是 567。LightGBM 每个 horizon 都直接落到 `LightGBMPrediction.model_artifact_id`，对应 `16/17/18 -> lgb-3d/7d/30d-2024-12-31-sec5b-v1`；heuristic / LSTM 则通过 `PredictionResult.model_version_id` 明确绑定 registry，分别是 active ensemble `14 -> ensemble-2024-12-31` 与 active LSTM `37 -> lstm-2024-12-31-sec5b-v1`。LSTM 每行 metadata 还保留了 horizon-specific `artifact_path`，可直接回溯到 `3d_model.pt` / `7d_model.pt` / `30d_model.pt`。
• `3d/7d/30d 不会串模型` 当前可以关闭。`2026-05-15` 抽样结果里，heuristic 3/7/30d 全部落到同一个 ensemble registry `14`；LightGBM 3/7/30d 只分别落到 artifact `16/17/18`，row `horizon_days` 与 artifact `horizon_days` 一致；LSTM 虽共用 model version `37`，但 metadata `artifact_path` 分别指向 `.../3d_model.pt`、`.../7d_model.pt`、`.../30d_model.pt`，没有串 horizon。
• `LightGBM、LSTM 版本切换有 registry 记录` 当前可以关闭。LSTM registry 当前保留了 inactive `lstm-2024-12-31`、`lstm-2026-05-16` 和 active `lstm-2024-12-31-sec5b-v1`；LightGBM registry 也保留了多轮 inactive 版本（`...-2024-12-31`、`...-core80-v1`、`...-regstrong-v1`、`2026-04-*`）以及 active `sec5b-v1` family，因此版本切换是有留痕的，不是覆盖写入。
• `active model registry 与实际调用一致` 当前可以关闭。daily prediction `2026-05-15` 的落库结果与 active registry 完全一致：ensemble `14`、LSTM `37`、LightGBM `16/17/18`。backtest 559/564/566 的 `model_references` 都指向 active ensemble `14`；560/565/562/563 的 `model_references` 分别指向 active LightGBM `16/17/18`。LSTM rerun `561` 在 worker restart 后已完成，但因为整段回测 `0 trade`，当前 `_collect_run_model_references()` 只从成交 `signal_payload` 汇总 provenance，所以 report 里仍是 `model_reference_count=0`。这说明当前 remaining gap 是 zero-trade run 的报告盲点，不是 runtime 选错模型。
• 本轮 `daily prediction` sample 已补齐：heuristic `model_version=ensemble-2024-12-31`、`artifact_id=n/a`、`feature_count=6`、`universe_size=567`；LSTM `model_version=lstm-2024-12-31-sec5b-v1`、`artifact_id=metadata.artifact_path`、`feature_count=78`、`universe_size=567`；LightGBM `model_version=lgb-{3,7,30}d-2024-12-31-sec5b-v1`、`artifact_id=16/17/18`、`feature_count=39`、`universe_size=567`。

───

D. 输出结果与落库

• [x] 每只股票的预测分数落库
• [ ] 入选 top_n 的原因可解释
• [ ] 预测结果可回放
• [ ] 第二天可以对照真实收益做 prediction audit

最好额外保存

• [x] raw score
• [ ] rank
• [ ] threshold pass/fail
• [ ] candidate selected true/false
• [x] prediction timestamp
• [ ] input data version

当前代码/数据审计结果（2026-05-18）：

• `每只股票的预测分数落库` 当前可以关闭。daily prediction 三条主路径都已经把每只股票、每个 horizon 的输出写入库里：heuristic / LSTM 走 `PredictionResult`，LightGBM 走 `LightGBMPrediction`。`2026-05-15` reference refresh 已验证三套 surface 都达到 `567 * 3` rows。当前 row 级持久化内容已经包含 `up/flat/down/confidence/predicted_label`，以及 trade-decision 层的 `target_price/stop_loss_price/risk_reward_ratio/trade_score/suggested`。
• `入选 top_n 的原因可解释` 目前还不能完全关闭，但本轮已经补上最缺的一段：对真正成交的 backtest BUY trade，`signal_payload` 现在会保存 `candidate_rank`、`candidate_rank_value/rank_value`、`candidate_selected=True`、`up_threshold/passed_up_threshold`，以及 trade-score mode 下的阈值判断，`export_backtest_runs` 也会把这些字段导出。因此“为什么这只已成交股票进了 top_n/portfolio”现在可以解释；但未成交的候选、被阈值筛掉的名字、以及 daily prediction 全量横截面排名仍没有单独的 selection snapshot，所以这一条仍应保持 open。
• `预测结果可回放` 目前还不能关闭。storage 层已经保留了 date、horizon、model_version / model_artifact、feature snapshot 和 timestamp；heuristic 也有 regression `test_generate_predictions_ignores_future_ohlcv_rows` 锁住历史重放不读未来数据。但系统还缺一个正式的 replay/audit workflow，可以指定 historical date + model reference，重算 daily prediction 并自动对比已存 rows。现在更多是“可手工重放”，还不是“有标准 replay 流程”。
• `第二天可以对照真实收益做 prediction audit` 目前不能关闭。代码里还没有 dedicated prediction-audit model / command / report，去把 `T` 日 prediction 与 `T+1` 或 horizon 到期后的真实收益自动 join、打标签、输出命中率 / 分层收益 / 校准结果；现在只能临时用 shell / SQL 或借 backtest 间接观察。
• `raw score` 对 ML surfaces 当前可以关闭。LightGBM 直接存 `raw_scores` 与 `calibrated_scores`；LSTM 把 `raw_scores` / `calibrated_scores` 放在 `PredictionResult.metadata`。heuristic 是规则模型，没有同类 logit/raw score 概念。
• `rank` 目前还不能关闭。dashboard list 会 on-the-fly 计算 `candidate_rank/candidate_rank_value`，选中的 backtest BUY trade 现在也会持久化 rank；但 daily prediction rows 没有保存全市场横截面 rank，未入选股票也没有统一的 selection snapshot。
• `threshold pass/fail` 目前还不能关闭。已成交的 backtest BUY trade 现在会保存 `passed_up_threshold`，trade-score mode 也会保存 `passed_trade_score_threshold`；但 daily prediction rows 以及未入选股票还没有统一保存 pass/fail 状态。
• `candidate selected true/false` 目前还不能关闭。已成交的 backtest BUY trade 现在会写 `candidate_selected=True`，但系统没有全量 candidate snapshot 去保存那些未入选或未成交股票的 `False`。
• `prediction timestamp` 当前可以关闭。`PredictionResult` / `LightGBMPrediction` 都自带 `created_at` / `updated_at`，serializer 也已经暴露这些字段，因此每条预测都有明确落库时间。
• `input data version` 目前还不能关闭。虽然 row 里已经保留 feature snapshot 和 model/artifact reference，但还没有把 `schema_version`、`effective_universe_policy`、`label_definition`、`data_snapshot_version`、`code_version/git_commit` 作为 prediction/backtest output metadata 的强制字段落库。

### version 0.1.12

**Objective**: package the current release candidate around lifecycle-aware historical data governance, strict point-in-time universe enforcement, expanded data-quality audits, richer macro term-structure coverage, and Linux-native local operations.

**Implemented Features**:

- Added lifecycle-aware market data surfaces and repair tooling:
  - extended `Asset` with `delist_date`; added official `ExchangeTradingCalendar` and `AssetSuspension` models, admin surfaces, and API exposure
  - added `backfill_trading_calendar`, `backfill_asset_suspensions`, and `reconcile_suspension_ohlcv_overlaps`
  - updated `sync_daily_a_shares` and `sync_asset_history` to sync official trading calendars, suspension days, explicit repair windows, and asset lifecycle metadata
  - expanded `backfill_ohlcv_history` to support report-driven repair windows, technical-indicator warm-up prefills, and effective-universe-entry warm-up backfills

- Enforced one canonical point-in-time universe contract across scoring, training, prediction, and backtests:
  - documented and codified `effective_universe(date)` as `CSI300` from `2010-01-04` through `2024-09-22`, then `CSI300 ∪ CSI A500` from `2024-09-23` onward
  - added `ensure_pit_membership_coverage`, required-index resolution, and explicit PIT coverage gap helpers in `apps/markets/benchmarking.py`
  - removed silent fallback-to-all-assets behavior from daily RS score refresh, factor scoring, runtime prediction, backtest asset selection, model-data backfill, and LightGBM/LSTM training windows
  - routed daily prediction through date-aware `effective_universe_assets(...)` instead of current tag-based asset selection

- Expanded data-quality validation from simple gap scans into lifecycle and dependency audits:
  - rewrote `validate_data_quality` around official exchange calendars instead of inferring trading dates from OHLCV
  - added reports for index-membership history gaps, monthly blank membership windows, benchmark and PIT benchmark gaps, OHLCV excused gaps, price anomalies, lifecycle issues, feature dependency gaps, feature-source as-of issues, effective-universe daily coverage, cross-sectional participant audits, and optional report scoping
  - added sampled upstream fundamental reconciliation against shared TuShare `daily_basic` / `fina_indicator` materialization logic
  - distinguished expected vs suspicious capital-flow nulls and labeled continuity gap reasons for moneyflow- and margin-derived features

- Refined feature backfills and technical-indicator persistence:
  - extracted shared fundamental materialization helpers so backfill and audit paths recompute the same as-of rows
  - made capital-flow backfills reuse existing raw lookback windows for single-day reruns instead of losing derived 5-day calculations
  - added `backfill_technical_indicators` for non-`RS_SCORE` indicator history and widened `TechnicalIndicator.value` precision so large `OBV` rows persist without overflow
  - added indicator warm-up helpers, RS-score prefill logic, and checkpoint/resume support with stage timing summaries for long-running `backfill_model_data` runs

- Expanded macro history and runtime macro semantics:
  - replaced the old `10Y - 2Y` slope with a fuller China yield surface (`6M/1Y/3Y/5Y/7Y/10Y/30Y`) and runtime `10Y - 3Y` spread
  - backfilled pre-`2016-07` monthly government yields from ChinaBond CSV, and pre-`2012-03` `CNY/USD` month-start rows from Yahoo CSV before TuShare takes over
  - constrained TuShare yield ingestion to `curve_type=0`, persisted per-field source metadata, and normalized monthly macro rows onto month-start dates
  - updated admin, serializer, runtime phase inference, and regression tests to match the new yield fields

- Improved native local-dev and ops workflows outside Docker:
  - moved Django settings and env loading onto `.envs/.local` plus `.venv` defaults, including `TUSHARE_TOKEN` and localhost Redis broker/cache defaults
    > **Note (0.1.13)**: This was later reversed by the single-`.env` consolidation.
    > The project now uses a single `.env` file at the repository root instead of
    > `.envs/.local`. See `docs/reference/env.md` for the current configuration.
  - added native helper scripts for backend, Celery worker, Celery beat, environment bootstrapping, and local stack verification
  - updated Vite/API/WebSocket defaults to use relative `/api` and `/ws` paths with local proxying
  - rewired smoke and staged-news-backfill shell helpers to run against the native virtualenv stack instead of `docker compose exec`

- Refreshed operator documentation:
  - updated `README.md` for the Linux-native local stack, benchmark-aware system status, and validated command inventory for backfill, validation, and training flows
  - updated `TechnicalGuide.md` to reflect the canonical effective-universe rules and the expanded macro yield surface



**Current Notes**:

- `validate_data_quality` now treats `ExchangeTradingCalendar` as the official source of opening days; OHLCV continuity excludes pre-listing dates, on/after-delist dates, and suspension-covered dates instead of inferring expectations from stored bars.
- Normal PIT-aware workflows now fail fast when required `IndexMembership` history is missing rather than silently widening to the full asset table.
- Historical warm-up repairs may intentionally reach before the shared floor only when the command is explicitly running a bounded repair or feature warm-up window.
- Stored `PredictionResult` and `LightGBMPrediction` rows remain available as the live daily snapshot layer for stock-level prediction flows, but backtests continue to regenerate heuristic, `LightGBM`, and `LSTM` candidates at runtime and no longer rely on prediction-history list/admin surfaces.

**Key Files**:
- `apps/markets/benchmarking.py`
- `apps/markets/tasks.py`
- `apps/markets/models.py`
- `apps/markets/management/commands/backfill_ohlcv_history.py`
- `apps/core/management/commands/validate_data_quality.py`
- `apps/analytics/management/commands/backfill_technical_indicators.py`
- `apps/factors/fundamental_materialization.py`
- `apps/macro/management/commands/backfill_macro_snapshots.py`
- `apps/prediction/management/commands/backfill_model_data.py`
- `scripts/_native_env.sh`
- `README.md`
- `TechnicalGuide.md`

**Focused Coverage Added**:
- Added or expanded regression coverage across `apps.core.tests`, `apps.markets.tests`, `apps.analytics.tests`, `apps.factors.tests`, `apps.macro.tests`, `apps.prediction.tests`, `apps.prediction.tests_lightgbm`, `apps.backtest.tests`, and `apps.sentiment.tests` for lifecycle-aware validation, PIT coverage enforcement, macro backfills, technical-indicator backfills, capital-flow warmups, checkpointed model-data backfills, and native runtime behavior.


### version 0.1.11

**Objective**: package the current `80`-file release candidate into a commit-ready `v0.1.11` focused on dual-index benchmark operations, point-in-time benchmark infrastructure, benchmark-aware backtest comparison, historical data-floor hardening, and refreshed model artifacts.

**Implemented Features**:

- Expanded the runtime universe from a single CSI 300 path into a CSI 300 + CSI A500 operational workflow:
  - added `membership_tags` on assets plus historical `IndexMembership`, official `BenchmarkIndexDaily`, and internal `PointInTimeBenchmarkDaily` storage
  - added `sync_index_constituents`, `sync_benchmark_index_history`, `build_pit_union_benchmark`, `onboard_csi_a500_universe`, and `rollout_csi_a500_universe`
  - rewired `sync_daily_a_shares` so it refreshes benchmark history, fans out OHLCV syncs, and then runs a post-sync universal refresh for PIT benchmark, capital flow, factor scores, and signals
  - added a monthly membership refresh path so constituent changes can backfill only affected assets instead of replaying the full universe every time

- Made model inputs and backtests respect the effective benchmark universe instead of the broad stored asset table:
  - factor scoring, heuristic predictions, LightGBM/LSTM runtime inference, RS score generation, and model-data backfills now filter to active or point-in-time union assets when membership history exists
  - LightGBM feature-matrix and label generation now apply PIT membership filters by trade date
  - backtest candidate selection now routes through one eligible-asset helper so heuristic, LightGBM, LSTM, and bottom-candidate flows all exclude out-of-universe assets on historical dates
  - unified `HIGH_RS_SCORE` persistence so historical backfills generate the same indicator and signal pattern as the daily RS score task

- Added an end-to-end benchmark comparison workflow for backtests:
  - new `comparison_curve` payloads now combine the selected run, stored compare target, extra overlay runs, and official CSI 300 / CSI A500 benchmark series
  - serializer validation now enforces compatible `compare_backtest_run_id` targets before a rerun is created
  - added `rerun_backtests_for_comparison` and `run_reference_benchmark_suite` to clone comparison reruns and export rolling benchmark bundles under `reports/`
  - Backtest Workbench now renders comparison charts, keeps compare-target state derived from reused runs, and supports chart-only extra overlays without mutating the stored run config

- Hardened historical data governance around one shared project floor:
  - centralized `get_historical_data_floor()` with default `2010-01-01`
  - backfill, rebuild, validation, and macro helpers now clamp or reject pre-floor windows consistently
  - added `purge_pre_floor_historical_data` for dry-run or destructive cleanup of legacy rows before the floor date
  - extended `FundamentalFactorSnapshot` with free-float and market-cap fields so PIT benchmark weighting and reprocessing no longer depend on stale partial snapshots

- Refreshed tracked model artifacts and local reporting conventions:
  - updated checked-in LightGBM `3d/7d/30d` artifacts with richer metadata, explicit version fields, and the current `2016-06-01..2024-12-31` training window
  - refreshed LSTM `3d/7d/30d` metrics and summary outputs for the current `2024-12-31` artifact family
  - `reports/` remains the local output root for benchmark suites and exports, and is now treated as generated workspace output instead of committed source

**Current Notes**:

- When PIT benchmark coverage is complete, backtests now use the precomputed `CSI300_CSIA500_PIT_UNION` equity curve; otherwise they fall back to the equal-weight daily-return benchmark.
- The frontend comparison panel is chart-only for extra overlays: adding extra runs does not mutate the stored backtest configuration.
- The default historical floor is now `2010-01-01`; older rows can be audited and purged, but new backfill and retrain windows will not expand below that floor without code changes.

**Key Files**:
- `apps/markets/tasks.py`
- `apps/markets/benchmarking.py`
- `apps/markets/management/commands/onboard_csi_a500_universe.py`
- `apps/markets/management/commands/rollout_csi_a500_universe.py`
- `apps/backtest/tasks.py`
- `apps/backtest/comparison.py`
- `apps/backtest/management/commands/run_reference_benchmark_suite.py`
- `apps/backtest/management/commands/rerun_backtests_for_comparison.py`
- `apps/prediction/tasks_lightgbm.py`
- `apps/core/management/commands/purge_pre_floor_historical_data.py`
- `frontend/src/pages/BacktestWorkbenchPage.tsx`
- `frontend/src/components/charts/BacktestComparisonChart.tsx`

**Focused Coverage Added**:
- Added regressions across `apps.markets.tests`, `apps.backtest.tests`, `apps.prediction.tests`, `apps.analytics.tests`, `apps.factors.tests`, and `apps.core.tests` for index sync, PIT benchmark refresh, comparison payloads, PIT candidate filtering, RS-score backfill parity, fundamental market-cap backfills, and pre-floor purge behavior.


### version 0.1.10

**Objective**: package the current `97`-file release candidate into a commit-ready `v0.1.10` with deterministic LightGBM retrains, trade-decision policy experiments, operator-facing dashboard improvements, data-quality validation tooling, and refreshed validation/report artifacts.

**Implemented Features**:

- Strengthened the LightGBM retrain path for repeat experiments on the same data window:
  - tightened the default regularization profile to `num_leaves=15`, `min_data_in_leaf=50`, `feature_fraction=0.6`, `lambda_l1=1.0`, and `lambda_l2=1.0`
  - added `version_tag` support to rebuild/training flows so `2016-06-01..2024-12-31` can be retrained without overwriting earlier artifact families
  - persisted tagged retrain metadata and saved parallel `core80-v1` and `regstrong-v1` artifact families under `models/lightgbm/`
  - added snapshot-driven cumulative-importance pruning with the `latest_snapshot_cumulative_80_core20_25` rule, producing active `core80-v1` artifacts with `20` retained features per horizon

- Extended trade-decision experimentation through the full backtest stack:
  - added policy-aware TP/SL controls (`include_near_round_target`, `min_target_return_pct`, `min_stop_distance_pct`) to backtest parameters, candidate generation, and stored signal payloads
  - applied the same policy path across heuristic, LightGBM, and LSTM runtime candidates so policy experiments stay comparable across model families
  - tightened serializer validation and regression tests around propagated TP/SL payloads and policy bounds

- Expanded release validation and report artifacts for current experiments:
  - generated validation packs under `reports/backtests_113_116_lightgbm_core80_v1/`, `reports/backtests_113_128_tpsl_rerun_20260427/`, `reports/backtests_117_128_grid12_tpsl_rerun_20260427/`, and `reports/tpsl_policy_experiment_123_118_20260427/`
  - exported run summary/config, model references, active LightGBM artifact lineage, macro monthly rows, comparison CSVs, and trade-level detail where needed
  - aligned the checked-in `reports/backtests_89_112_v0_1_9/` folder with the current light-export default instead of keeping stale detail-export files there

- Added operational data-quality validation tooling:
  - new command `apps/core/management/commands/validate_data_quality.py` writes CSV/JSON audit reports under `reports/` without mutating model data
  - added `apps/core/tests.py` coverage for report generation, alert delivery, and fail-on-critical behavior
  - added `apps/factors/management/commands/audit_model_data_quality.py` for targeted factor/fundamental/capital-flow/default-bucket audits during model debugging

- Improved the operator-facing frontend workflow:
  - added `IndicatorBoardPage` with sortable/filterable all-stocks monitoring across factor, indicator, and heuristic/LightGBM trade-decision columns
  - extracted reusable dashboard/backtest filter helpers into `frontend/src/lib/dashboardCandidateFilters.ts`
  - refreshed dashboard/backtest routing, API glue, i18n labels, and test coverage so dashboard candidate views stay aligned with the current backtest configuration model

- Refreshed release documentation:
  - updated `TechnicalGuide.md` with the new Data Metrics Sheet structure, explicit TP/SL mechanism/formulas, current export semantics, and current model/input coverage
  - updated `README.md` system-status counts and release highlights for the current `v0.1.10` candidate

**Current Notes**:

- The active `core80-v1` LightGBM family prunes `northbound_flow` and `northbound_flow_x_mom_5d` from all horizons while preserving older artifact families for audit.
- `PredictionResult` is now effectively the generic stored prediction surface for heuristic-style and LSTM outputs; stored LightGBM history remains in `LightGBMPrediction`.
- `export_backtest_runs` now defaults to light export (`run_summary.csv`, `run_config_results.csv`, `model_references.csv`); detailed trade/macro/comparison CSVs are opt-in.

**Key Files**:
- `apps/prediction/tasks_lightgbm.py`
- `apps/prediction/management/commands/rebuild_lightgbm_pipeline.py`
- `apps/prediction/odds.py`
- `apps/backtest/tasks.py`
- `apps/backtest/serializers.py`
- `apps/backtest/tests.py`
- `apps/backtest/management/commands/export_backtest_runs.py`
- `apps/core/management/commands/validate_data_quality.py`
- `apps/core/tests.py`
- `apps/factors/management/commands/audit_model_data_quality.py`
- `frontend/src/pages/DashboardPage.tsx`
- `frontend/src/pages/IndicatorBoardPage.tsx`
- `frontend/src/lib/dashboardCandidateFilters.ts`
- `TechnicalGuide.md`
- `README.md`

**Test Coverage / Verification**:
- `docker exec -i finance_analysis_django python manage.py test apps.backtest.tests.Phase15BacktestTests.test_run_backtest_supports_lightgbm_prediction_source apps.backtest.tests.Phase15BacktestTests.test_lightgbm_top_n_stop_target_exit_uses_propagated_levels apps.backtest.tests.Phase15BacktestTests.test_open_positions_backfills_missing_prediction_trade_decision_fields`
- `docker exec -i finance_analysis_django python manage.py test apps.factors.tests`
- Live Django-shell coverage snapshots refreshed on `2026-04-27` for `README.md` and `TechnicalGuide.md`
- `git --no-pager diff --check -- TechnicalGuide.md`

### version 0.1.9: Full Backfill + Runtime Backtest Validation ✓
**Objective**: 收尾 backfill/backtest 阶段，让数据、模型、文档和导出报告与当前实现保持一致，准备 v0.1.9 提交

**Implemented Features**:

- Refreshed the production data surface after the latest backfill:
  - confirmed 300 active listed assets with complete `list_date` coverage
  - extended OHLCV to 1,145,611 rows through `2026-04-24`
  - populated fundamental, moneyflow, margin-detail, factor-score, macro, sentiment, and LightGBM prediction history
  - refreshed TechnicalGuide data ranges with usage and missing-data impact notes
- Cleaned stale per-stock northbound fields:
  - removed `northbound_net_5d`, `northbound_net_10d`, and `northbound_net_20d` from `CapitalFlowSnapshot`
  - removed `northbound_flow_score` from `FactorScore`, dashboard DTOs, fixtures, and factor/backfill code paths
  - added cleanup migration `apps/factors/migrations/0004_remove_northbound_fields.py`
  - kept LightGBM `northbound_flow=0.5` as a neutral artifact-compatibility placeholder until active artifacts are retrained without that feature name
- Hardened release migration state:
  - pinned existing `FeatureImportanceSnapshot` index names to avoid generated-name drift
  - applied the northbound cleanup migration successfully in the live Docker database
- Completed model/backtest validation reporting:
  - documented active LightGBM artifacts trained on `2016-06-01..2024-12-31` with 3d/7d/30d accuracies `0.569238`, `0.513034`, and `0.593609`
  - documented active LSTM registry metrics: aggregate `0.465278`, 3d `0.547333`, 7d `0.428000`, 30d `0.420500`
  - captured post-retrain validation backtests 107-112 and comparison deltas against 101-106
- Added detailed backtest CSV export tooling:
  - new command `export_backtest_runs` exports run summary, flattened config/results, trades, macro monthly rows, model references, and comparison deltas
  - generated `reports/backtests_89_112_v0_1_9/` with 6 CSV files for BacktestRun IDs 89-112
  - summary/config sheets explicitly mark missing IDs 95-100 instead of silently skipping them
- Updated release documentation:
  - removed stale admin error text and stale factor assumptions from TechnicalGuide
  - cleaned README scratch notes and refreshed release status/counts
  - added v0.1.9 changelog notes for commit readiness

**Current Notes**:
- Backtests now generate heuristic, LightGBM, and LSTM candidates at runtime; stored LightGBM prediction coverage remains useful for API/dashboard/history but is not required by the backtest runner.
- `FactorScore.sentiment_score` is still stored, but default composite weighting keeps sentiment at `0.0` unless weights are changed.
- `northbound_flow` in LightGBM features is deliberately neutral and should disappear after the next artifact family is trained on a schema that omits it.

**Key Files**:
- `TechnicalGuide.md`
- `README.md`
- `apps/factors/models.py`
- `apps/factors/tasks.py`
- `apps/factors/migrations/0004_remove_northbound_fields.py`
- `apps/backtest/management/commands/export_backtest_runs.py`
- `apps/prediction/tasks_lightgbm.py`
- `apps/prediction/models_lightgbm.py`
- `apps/prediction/management/commands/backfill_model_data.py`
- `frontend/src/lib/api.ts`
- `reports/backtests_89_112_v0_1_9/`

**Test Coverage / Verification**:
- `docker exec -i finance_analysis_django python manage.py makemigrations --check`: no changes detected after pinning existing prediction index names
- `docker exec -i finance_analysis_django python manage.py migrate --plan`: confirmed only `factors.0004_remove_northbound_fields`
- `docker exec -i finance_analysis_django python manage.py migrate`: applied `factors.0004_remove_northbound_fields` successfully
- Database introspection: confirmed removed northbound columns are absent from `factors_capitalflowsnapshot` and `factors_factorscore`
- `docker exec -i finance_analysis_django python manage.py export_backtest_runs --start-id 89 --end-id 112 --output-dir reports/backtests_89_112_v0_1_9`: generated 6 CSV files; summary/config 24 requested run rows, comparison 6 rows, trades 11,255 data rows
- `docker exec -i finance_analysis_django python manage.py test apps.factors.tests apps.prediction.tests apps.prediction.tests_lightgbm apps.backtest.tests apps.macro.tests apps.markets.tests`: ran 64 tests, OK
- `cd frontend && npm test`: 1 test file passed, 3 tests passed
- Broad app-label Django test discovery still hits a namespace-package loader issue, so release verification uses explicit test modules.

### version 0.1.8: LSTM Pipeline + Multi-Model Backtest ✓
**Objective**: 让 LSTM 成为可训练、可推理、可回测的一等模型，并完善回测与个股页面操作体验

**Implemented Features**:
- Delivered real LSTM training (not registry-only):
  - added PyTorch LSTM retrain task with temporal sequence samples
  - added memory-safe chunked feature extraction and sample caps for long windows
  - added end-to-end command `rebuild_lstm_pipeline` with date-window/horizon controls
  - activated LSTM model version on `2000-01-01..2024-12-31`
- Delivered LSTM inference path parallel to LightGBM:
  - added runtime artifact loading + sequence feature build + probability inference
  - persisted LSTM predictions into `PredictionResult` with trade-decision fields
  - added API route family `/api/v1/lstm-predictions/` (stock, batch, train, recalculate)
- Expanded backtest source system:
  - added `lstm` as valid `prediction_source`
  - added frontend source option `all-models` that fans out one submission into heuristic/lightgbm/lstm runs
  - wired LSTM candidate selection into backtest runtime and serializer validation
- Backtest page UX upgrades:
  - run history: 10-row pagination
  - run history columns: added max drawdown + win rate
  - trade history: 10-row pagination
  - selected run metrics: expanded to full summary set (initial/final capital, returns, drawdown, sharpe, win-rate, trades, benchmark)
- Stock detail page UX upgrade:
  - added searchable stock selector (symbol/name filter)
- Documentation updates:
  - refreshed technical guide for LSTM training/inference and backtest source options

**Current Notes**:
- LSTM now supports both training and inference in production code paths.
- Backtest runner default source is now `all-models`.

**Key Files**:
- `apps/prediction/tasks_lstm.py`
- `apps/prediction/management/commands/rebuild_lstm_pipeline.py`
- `apps/prediction/views_lstm.py`
- `config/urls.py`
- `apps/backtest/tasks.py`
- `apps/backtest/serializers.py`
- `frontend/src/pages/BacktestWorkbenchPage.tsx`
- `frontend/src/pages/StockDetailPage.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/i18n.tsx`
- `TechnicalGuide.md`

### version 0.1.7: LightGBM Monitoring & Model Comparison ✓
_Historical note: git history contains two distinct releases tagged as `0.1.7`; both entries are preserved below instead of being renumbered retroactively._
**Objective**: 完成 LightGBM 的可观测性闭环，并把模型对比结果带到日常使用页面

**Implemented Features**:
- Deepened the LightGBM monitoring stack:
  - added historical `FeatureImportanceSnapshot` storage and admin visibility
  - exposed feature-importance trend API for recent model artifacts
  - registered LightGBM runs into `ModelVersion`
  - refreshed `EnsembleWeightSnapshot` from live LightGBM training output
- Expanded frontend model visibility:
  - added the dedicated model-monitoring page for model versions, LightGBM artifacts, prediction snapshots, feature trends, and ensemble weights
  - added heuristic-vs-LightGBM comparison sections on the dashboard and stock detail page
- Added missing LightGBM API parity:
  - stock-symbol LightGBM prediction endpoint aligned with the heuristic stock endpoint shape
  - feature-importance trends endpoint for historical inspection instead of only artifact JSON summaries
- Hardened live LightGBM training/inference behavior:
  - fixed nullable live feature extraction fallbacks in LightGBM training
  - added safe calibration fallback for raw LightGBM booster models
  - prepared historical factor-score and sentiment rows so live 3-day and 7-day LightGBM models could train successfully
- Live data population completed:
  - trained active 3-day and 7-day LightGBM models
  - generated 600 LightGBM prediction rows for the current date
  - populated feature-importance snapshots and ensemble-weight history in the database

**Current Notes**:
- 30-day LightGBM training still requires a deeper historical factor-score and sentiment backfill window.
- Dashboard probability chart section was removed after the comparison rollout to keep the page focused on candidate tables and model comparison data.

**Key Files**:
- `apps/prediction/tasks_lightgbm.py`
- `apps/prediction/views_lightgbm.py`
- `apps/prediction/serializers_lightgbm.py`
- `apps/prediction/models_lightgbm.py`
- `apps/prediction/tests_lightgbm.py`
- `frontend/src/pages/ModelMonitoringPage.tsx`
- `frontend/src/pages/DashboardPage.tsx`
- `frontend/src/pages/StockDetailPage.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/i18n.tsx`

---

### version 0.1.7: Trade-Decision Engine, LightGBM Parity, and Dashboard Consolidation ✓
**Objective**: 把概率预测升级为可执行的交易决策，并把 Heuristic / LightGBM 的对比收敛到统一的日常操作界面

**Implemented Features**:
- Added a shared odds and trade-decision engine:
  - introduced `apps/prediction/odds.py` to estimate `target_price`, `stop_loss_price`, `risk_reward_ratio`, `trade_score`, and `suggested`
  - derived trade levels from OHLCV history, Bollinger Bands, SMA support, and simple resistance rounding rules
  - stabilized `trade_score` so near-1.0 `p_up` values do not create unusable rankings
- Extended heuristic prediction outputs end to end:
  - added persistent trade-decision fields to `PredictionResult`
  - added migration `apps/prediction/migrations/0004_predictionresult_trade_decision_fields.py`
  - integrated trade-decision generation into heuristic prediction tasks and stock/batch APIs
  - extended bottom-candidate screener responses to expose and sort by `trade_score` and `risk_reward_ratio`
- Extended LightGBM prediction outputs to the same contract:
  - added persistent trade-decision fields to `LightGBMPrediction`
  - added migration `apps/prediction/migrations/0005_lightgbmprediction_trade_decision_fields.py`
  - reused the same odds engine in `tasks_lightgbm.py` so heuristic and LightGBM setup quality remain directly comparable
  - updated LightGBM serializers and stock/batch endpoints with the same additive fields
- Consolidated the frontend stock-selection workflow around the dashboard:
  - stock detail now compares heuristic and LightGBM setup quality by horizon alongside probability comparison
  - dashboard now surfaces top-candidate comparison with model-family and suggested-only filtering
  - added a new all-stocks indicator board backed by a composite `dashboard/stocks` API
  - removed the dedicated screener page from routing and navigation
- Added the new dashboard aggregation API:
  - introduced `DashboardStockViewSet` and `DashboardStockRowSerializer`
  - new endpoint returns one row per asset with factor scores, key indicators, sentiment, and heuristic/LightGBM trade summaries

**Validation**:
- Applied both prediction migrations successfully.
- Backend tests passed:
  - `apps.prediction.tests` and `apps.factors.tests`
  - `apps.prediction.tests_lightgbm` with 12 tests passing
  - `apps.analytics.tests` with 22 tests passing
- Frontend production build passed after the dashboard consolidation.
- Regenerated live heuristic predictions for `2026-04-15` so the new trade fields are populated on current rows.
- Regenerated live LightGBM predictions for `2026-04-15` with 600 asset-horizon rows updated.
- Live smoke checks confirmed:
  - `/api/v1/prediction/600519/?date=2026-04-15` returns target/stop/R:R/trade-score/suggested fields
  - `/api/v1/lightgbm-predictions/600519/?date=2026-04-15` and the LightGBM batch endpoint return the same trade-decision fields
  - `/api/v1/dashboard/stocks/?prediction_horizon=7&ordering=-composite_score` returns 300 mixed-source dashboard rows with factor, indicator, sentiment, and dual-model trade fields

**Current Notes**:
- The dashboard is now the primary stock-selection surface; the dedicated screener page was removed from the frontend.
- 30-day LightGBM training still depends on a deeper historical factor-score and sentiment backfill window.
- Frontend build still warns that `StockDetailPage.tsx` exceeds the default chunk-size warning threshold.

**Key Files**:
- `apps/prediction/odds.py`
- `apps/prediction/models.py`
- `apps/prediction/models_lightgbm.py`
- `apps/prediction/tasks.py`
- `apps/prediction/tasks_lightgbm.py`
- `apps/prediction/views.py`
- `apps/prediction/views_lightgbm.py`
- `apps/factors/views.py`
- `apps/analytics/views.py`
- `apps/analytics/serializers.py`
- `frontend/src/pages/DashboardPage.tsx`
- `frontend/src/pages/StockDetailPage.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/App.tsx`
- `frontend/src/components/layout/AppShell.tsx`
- `frontend/src/i18n.tsx`

### version 0.1.6 Realtime Auth & Sentiment Availability Hardening ✓
**Objective**: 提升实时告警鉴权稳定性并消除个股情绪分缺失

**Implemented Features**:
- WebSocket auth compatibility enhancement:
  - backend alerts consumer now supports JWT query-token authentication fallback for `/ws/alerts/`
  - frontend socket URL now appends JWT token when available
- Sentiment data availability enhancement:
  - `calculate_daily_sentiment` now creates neutral fallback `ASSET_7D` entries for active assets without article aggregation
  - prevents stock detail sentiment from showing persistent `N/A` when source article coverage is sparse
- End-to-end checks completed:
  - frontend production build passed
  - Django system checks passed
  - target APIs returned `200` for OHLCV / sentiment / macro-current smoke checks

**Key Files**:
- `apps/analytics/consumers.py`
- `apps/sentiment/tasks.py`
- `frontend/src/hooks/useAlertsSocket.ts`
- `frontend/src/lib/api.ts`
- `frontend/src/pages/AlertCenterPage.tsx`

---

### version 0.1.5 Dashboard, Stock, Macro, Alerts UX Fixes ✓
**Objective**: 修复前端关键页面的可用性与数据可读性问题

**Implemented Features**:
- Dashboard UX updates:
  - moved `Top N Bottom Candidates` table above charts
  - replaced chart section title with formal title: `Top Candidate Probability Outlook`
- Stock Detail data fixes:
  - expanded OHLCV loading from single-page fetch to paginated aggregation for long-history K-line rendering
  - increased frontend OHLCV request limit for deeper historical chart coverage
- Macro Context display improvements:
  - upgraded list layout to table with explicit headers (`Macro Phase`, `Event Tag`, `Status`)
  - changed ambiguous `N/A` event display to explicit `No event tag configured`
- Alert Center connection-state UX:
  - introduced reconnecting state and exponential backoff reconnect behavior
  - status now distinguishes `Connected` / `Reconnecting...` / `Disconnected`

**Key Files**:
- `frontend/src/pages/DashboardPage.tsx`
- `frontend/src/pages/StockDetailPage.tsx`
- `frontend/src/pages/MacroContextPage.tsx`
- `frontend/src/pages/AlertCenterPage.tsx`
- `frontend/src/hooks/useAlertsSocket.ts`
- `frontend/src/lib/api.ts`
- `frontend/src/i18n.tsx`

### version 0.1.4 Data Sync & Coverage Recovery ✓
**Objective**: 恢复核心行情数据覆盖并完成阶段性全链路数据校准

**Implemented Features**:
- Added and verified TuShare-based incremental/backfill workflow in local Docker runtime
- Re-synced representative core symbols (e.g. `600519`, `000001`, `300750`) and completed broader constituent recovery runs
- Introduced throttled batch resume strategy to handle provider rate limits and improve long-run sync stability
- Re-ran model data dependencies for current date:
  - technical/signal recalculation
  - macro snapshot/context refresh
  - sentiment/concept-heat recalculation
  - factor score regeneration
  - prediction result regeneration
- Performed post-sync consistency checks for OHLCV/assets coverage and key feature tables

**Key Files / Modules**:
- `apps/markets/tasks.py` — market/asset history synchronization pipeline
- `apps/analytics/tasks.py` — technical indicator and signal recalculation tasks
- `apps/macro/tasks.py` — macro snapshot and context refresh tasks
- `apps/sentiment/tasks.py` — sentiment and concept heat recalculation
- `apps/factors/tasks.py` — factor score regeneration
- `apps/prediction/tasks.py` — prediction regeneration

### version 0.1.3: UX & Performance Enhancements ✓
  - Route-level code splitting via lazy-loaded page modules + `Suspense` fallback
  - Lightweight Auth Settings panel in sidebar:
    - JWT token input
    - API key input
    - Persistence mode selector (`local`, `session`, `none`)
    - Save/Clear controls wired to storage
  - Additional live dashboard aggregates:
    - completed backtest runs count
    - average bottom-candidate probability from screener endpoint
- Mobile-responsive layout and custom visual theme
- HGFS-compatible npm scripts (no `.bin` symlink dependency)

### version 0.1.2: Dynamic Series Completion ✓
  - Dashboard probability chart now uses live prediction series (top screener symbol fallback)
  - Stock Detail removed static fallback chart/probability data; now displays API-driven series only
  - Chart components now show explicit empty-state messages when API data is unavailable

### version 0.1.1: Real Backend Data Wiring ✓
  - Dashboard metrics now fetched from live endpoints (`macro`, `concept heat`, `signals`, `alert-events`)
  - Stock Detail page now fetches live asset lookup, OHLCV candles, prediction probabilities, and sentiment scores
  - Bottom Screener now renders live `/screener/bottom-candidates/` results
  - Macro Context page now renders live `/macro/contexts/` entries
  - Backtest Workbench now renders live `/backtest/` runs
  - Alert Center now combines live WebSocket stream + `/alert-events/` API history

### version 0.1.0: Frontend Dashboard ✓
**Objective**: 面向用户的可视化操作界面

**Implemented Features**:
- New `frontend/` app bootstrapped with **Vite + React + TypeScript**
- Dashboard routing and application shell with 6 pages:
  - Dashboard
  - Stock Detail
  - Bottom Screener
  - Macro Context
  - Backtest Workbench
  - Alert Center
- Charting integration:
  - **TradingView Lightweight Charts** for candlestick rendering
  - **Recharts** for multi-horizon probability visualization
- Real-time alert stream hook using **WebSocket** (`/ws/alerts/` configurable by env)
- API utility layer with JWT + API Key header support (`Authorization`, `X-API-Key`)
**Key Files**:
- `frontend/src/App.tsx` — route definitions and page composition
- `frontend/src/components/layout/AppShell.tsx` — nav shell
- `frontend/src/components/charts/CandlestickChart.tsx` — K-line chart
- `frontend/src/components/charts/ProbabilityChart.tsx` — prediction probability chart
- `frontend/src/pages/*.tsx` — page implementations
- `frontend/src/hooks/useAlertsSocket.ts` — real-time alert stream
- `frontend/src/lib/api.ts` — API client with auth headers
- `frontend/src/index.css` — responsive dashboard styling
- `frontend/package.json` — dependencies and HGFS-safe scripts

**Run Frontend**:
```bash
cd frontend
npm install --no-bin-links
npm run dev
```

Open: `http://localhost:5173`

### version 0.0.16: API Documentation & Developer Portal ✓
**Objective**: Complete API documentation ecosystem and developer portal

**Implemented Features**:
- **OpenAPI 3.0 schema auto-generation** via `drf-spectacular`:
  - Machine-readable schema: `GET /api/v1/schema/`
  - Interactive Swagger UI: `GET /api/v1/schema/swagger-ui/`
  - ReDoc interface: `GET /api/v1/schema/redoc/`
- **API Key management** — new `developer` app:
  - `DeveloperAPIKey` model with SHA-256-hashed keys (plain text never stored)
  - Key format: `fa-<40 hex chars>` with `key_prefix` stored for display
  - Sandbox mode flag for read-only / synthetic-data workflows
  - Configurable expiry (`expires_at`)
  - `POST /api/v1/developer/keys/` — mint new key (raw key returned once)
  - `GET /api/v1/developer/keys/` — list own keys
  - `DELETE /api/v1/developer/keys/{id}/` — soft-revoke (sets `is_active=False`)
  - `POST /api/v1/developer/keys/{id}/rotate/` — revoke + mint replacement
- **`X-API-Key` authentication** — `APIKeyAuthentication` class added to `DEFAULT_AUTHENTICATION_CLASSES`; works alongside JWT
- **API Changelog** — `ChangelogEntry` model:
  - `GET /api/v1/developer/changelog/` — public endpoint, no auth required
  - Filterable by `?version=`, `?change_type=`, `?is_breaking=true`
  - Change types: ADDED / CHANGED / DEPRECATED / REMOVED / FIXED / SECURITY
- **`SPECTACULAR_SETTINGS`** configured with title, description, version, Swagger UI persistence, and rate-limit documentation table

**Key Files**:
- `apps/developer/models.py` — `DeveloperAPIKey`, `ChangelogEntry`
- `apps/developer/authentication.py` — `APIKeyAuthentication`
- `apps/developer/views.py` — `DeveloperAPIKeyViewSet`, `ChangelogEntryViewSet`
- `apps/developer/serializers.py` — key create/read serializers
- `apps/developer/admin.py` — admin registrations
- `apps/developer/tests.py` — version 0.0.16 test coverage
- `apps/developer/migrations/0001_initial.py` — initial migration
- `config/settings/base.py` — `SPECTACULAR_SETTINGS`, `APIKeyAuthentication` in auth classes
- `config/urls.py` — schema + developer portal routes
- `requirements/base.txt` — `drf-spectacular==0.27.2`

**Test Coverage**: 16/16 tests passing (100%)

### version 0.0.15: Backtesting & Strategy Validation ✓
**Objective**: Validate strategy effectiveness and prediction quality with historical simulation

**Implemented Features**:
- New `backtest` app with execution and trade log models:
  - `BacktestRun` for strategy configuration, async lifecycle, and performance metrics
  - `BacktestTrade` for per-trade records (BUY/SELL, fee, slippage, realized PnL)
- Async backtest engine task:
  - `run_backtest(backtest_run_id)` processes historical OHLCV data by date range
  - Supports strategy modes: `PREDICTION_THRESHOLD`, `BOTTOM_CANDIDATE`, `MACRO_ROTATION`
  - Simulates fee/slippage and computes `total_return`, `annualized_return`, `max_drawdown`, `sharpe_ratio`, `win_rate`
- Backtest API endpoints:
  - `GET /api/v1/backtest/`
  - `POST /api/v1/backtest/` (create run and queue async execution)
  - `GET /api/v1/backtest/{id}/`
  - `POST /api/v1/backtest/{id}/rerun/`
  - `GET /api/v1/backtest/{id}/trades/`
  - `GET /api/v1/backtest-trades/?backtest_run={id}`
- Admin support for run monitoring and trade inspection

**Key Files**:
- `apps/backtest/models.py` — `BacktestRun`, `BacktestTrade`
- `apps/backtest/tasks.py` — async simulation and performance calculation pipeline
- `apps/backtest/views.py` — backtest run/trade APIs with rerun and trade-list actions
- `apps/backtest/serializers.py` — run/trade serializers and validations
- `apps/backtest/admin.py` — admin registrations
- `apps/backtest/tests.py` — version 0.0.15 test coverage
- `apps/backtest/migrations/0001_initial.py` — initial migration

**Test Coverage**: 4/4 tests passing (100%)

---

### version 0.0.14: ML Prediction Engine ✓
**Objective**: Build the core prediction engine to estimate direction probabilities for each stock



**Implemented Features**:

**Tier 1: Heuristic Baseline** (original version 0.0.14):
  - New `prediction` app with core models:
    - `ModelVersion` for prediction model registry and version lifecycle
    - `PredictionResult` for daily stock-level probability snapshots by horizon
  - Heuristic Prediction API endpoints:
    - `GET /api/v1/prediction/{stock_code}/`
    - `POST /api/v1/prediction/batch/`
    - `POST /api/v1/prediction/recalculate/`
    - `GET /api/v1/prediction-model-versions/`
  - Multi-horizon outputs for 3/7/30-day direction probabilities:
    - `up`, `flat`, `down`, `confidence`, and `predicted_label`
  - Feature fusion from prior phases (10-13):
    - technical momentum/relative-strength signals
    - multi-factor bottom-probability signals
    - macro context tags
    - sentiment scores
  - Baseline ensemble training workflow:
    - weekly model version refresh task (Saturday 04:00 UTC)
    - daily prediction generation task (18:00 UTC)
    - macro context/event tag override support

**Tier 2: LightGBM Parallel ML Engine** (version 0.0.14 Extension):
  - Production-ready parallel prediction pipeline alongside heuristic baseline
  - Dual-model architecture for side-by-side accuracy comparison and gradual adoption
  - Core Models:
    - `LightGBMModelArtifact` — model persistence registry with version tracking, metrics, and feature importance
    - `LightGBMPrediction` — daily predictions with raw and calibrated probability scores
    - `EnsembleWeightSnapshot` — historical weight tracking for accuracy-weighted ensemble
  - LightGBM Training Pipeline:
    - Automatic feature extraction from Phases 10–13 infrastructure (technical, factors, macro, sentiment)
    - StandardScaler normalization + CalibratedClassifierCV (Platt scaling) for probability calibration
    - Weekly retraining task (Sunday 05:00 UTC, offset from heuristic)
    - Disk-based model persistence (pickle + JSON) under `/models/lightgbm/`
  - LightGBM Inference & API:
    - Per-asset async inference (`generate_lightgbm_prediction_for_asset`)
    - Batch daily predictions (`generate_lightgbm_predictions_for_date`)
    - Three new endpoints:
      - `POST /api/v1/lightgbm-predictions/train/` — Queue model retraining
      - `POST /api/v1/lightgbm-predictions/recalculate/` — Queue daily prediction generation
      - `POST /api/v1/lightgbm-predictions/batch/` — Batch predictions for multiple stocks
      - `GET /api/v1/lightgbm-predictions/{stock_code}/` — Single-stock LightGBM predictions
      - `GET /api/v1/lightgbm-models/` — Model artifact registry (read-only)
      - `GET /api/v1/ensemble-weights/` — Ensemble weight history
  - Independent from heuristic: both systems run in parallel with own DB tables and schedules
  - Enables production risk-mitigation: fallback to heuristic if LightGBM underperforms

**Key Files**:
  - `apps/prediction/models.py` — `ModelVersion`, `PredictionResult` (heuristic baseline)
  - `apps/prediction/models_lightgbm.py` — `LightGBMModelArtifact`, `LightGBMPrediction`, `EnsembleWeightSnapshot`
  - `apps/prediction/tasks.py` — heuristic training and prediction generation
  - `apps/prediction/tasks_lightgbm.py` — LightGBM training, inference, and model persistence
  - `apps/prediction/views.py` — heuristic prediction endpoints
  - `apps/prediction/views_lightgbm.py` — LightGBM prediction endpoints
  - `apps/prediction/serializers.py` — heuristic serializers
  - `apps/prediction/serializers_lightgbm.py` — LightGBM serializers
  - `apps/prediction/tests.py` — version 0.0.14 heuristic tests (5 tests, all passing)
  - `apps/prediction/tests_lightgbm.py` — version 0.0.14 LightGBM tests (7 tests, all passing)
  - `apps/prediction/migrations/0001_initial.py` — initial heuristic schema
  - `apps/prediction/migrations/0002_ensembleweightsnapshot_lightgbmmodelartifact_and_more.py` — LightGBM schema (applied)

**Test Coverage**: 12/12 tests passing (100%)
  - Heuristic: 5/5 tests ✓
  - LightGBM: 7/7 tests ✓ (including routing fix for train endpoint)

### version 0.0.13: NLP Sentiment & News Intelligence ✓
**Objective**: Add sentiment intelligence from news and concept heat signals, and feed sentiment into multi-factor ranking

**Implemented Features**:
- New `sentiment` app with core models:
  - `NewsArticle` for finance news ingestion
  - `SentimentScore` for article-level and aggregated sentiment
  - `ConceptHeat` for concept/theme popularity tracking
- Sentiment API endpoints:
  - `GET /api/v1/sentiment/`
  - `GET /api/v1/sentiment/latest/`
  - `POST /api/v1/sentiment/recalculate/`
  - `GET /api/v1/sentiment/news/`
  - `POST /api/v1/sentiment/news/ingest/`
  - `GET /api/v1/sentiment/concepts/`
  - `GET /api/v1/sentiment/concepts/top/`
- Daily sentiment pipeline tasks:
  - News ingest task (`ingest_latest_news`)
  - Daily article/asset/market sentiment scoring (`calculate_daily_sentiment`)
  - Concept heat computation (`calculate_concept_heat`)
  - Unified daily dispatcher (`run_daily_sentiment_pipeline`)
- Sentiment factor integration into version 0.0.11:
  - `FactorScore` now stores `sentiment_score` and `sentiment_weight`
  - Factor scoring task supports `sentiment_weight`
  - Asset 7-day sentiment aggregate participates in composite score
- Daily Celery Beat schedule for sentiment pipeline

**Key Files**:
- `apps/sentiment/models.py` — NewsArticle, SentimentScore, ConceptHeat
- `apps/sentiment/tasks.py` — sentiment scoring and concept heat tasks
- `apps/sentiment/views.py` — sentiment/news/concept API viewsets
- `apps/sentiment/serializers.py` — sentiment serializers
- `apps/sentiment/tests.py` — version 0.0.13 test coverage
- `apps/sentiment/migrations/0001_initial.py` — initial migration
- `apps/factors/tasks.py` — sentiment factor integration in composite scoring
- `apps/factors/models.py` — sentiment fields on FactorScore

---

### version 0.0.12: Macro & Event-Driven Context Engine ✓
**Objective**: Introduce macro context and event-driven overlays as a global adjustment layer for model scoring

**Implemented Features**:
- New `macro` app with three core models:
  - `MacroSnapshot` for macro time-series snapshots
  - `MarketContext` for active environment labels
  - `EventImpactStat` for historical tagged-event return statistics
- Macro API endpoints:
  - `GET/POST /api/v1/macro/snapshots/`
  - `POST /api/v1/macro/snapshots/sync/`
  - `GET/POST /api/v1/macro/contexts/`
  - `GET /api/v1/macro/contexts/current/`
  - `POST /api/v1/macro/contexts/refresh/`
  - `GET/POST /api/v1/macro/event-impacts/`
- Macro phase inference task using PMI + yield-curve logic:
  - `RECOVERY`, `OVERHEAT`, `STAGFLATION`, `RECESSION`
- Context-aware weight service for downstream ranking models
- version 0.0.11 integration:
  - Bottom-candidates endpoint now accepts `macro_context` and `event_tag`
  - Recalculate endpoint applies context-adjusted weights before queuing scoring
  - List endpoint returns `adjusted_bottom_probability_score` and `context_applied`
- Monthly macro sync scheduled via Celery Beat

**Key Files**:
- `apps/macro/models.py` — MacroSnapshot, MarketContext, EventImpactStat
- `apps/macro/services.py` — macro/event weight adjustment logic
- `apps/macro/tasks.py` — monthly sync and context refresh tasks
- `apps/macro/views.py` — macro APIs and custom actions
- `apps/macro/serializers.py` — macro serializers
- `apps/macro/tests.py` — version 0.0.12 test coverage
- `apps/macro/migrations/0001_initial.py` — initial migration

---

### version 0.0.11: Multi-Factor Alpha Model ✓
**Objective**: Build a configurable multi-factor stock ranking engine for bottom-candidate screening

**Implemented Features**:
- New `factors` app with dedicated data models for factor ingestion and scoring
- Fundamental snapshot model (`PE`, `PB`, `ROE`, `ROE QoQ`)
- Capital flow snapshot model (northbound net flow, main-force net flow, margin-balance change)
- Composite `FactorScore` model storing normalized component scores and bottom-probability output
- Bottom-candidate screener endpoint:
  - `GET /api/v1/screener/bottom-candidates/`
  - `POST /api/v1/screener/bottom-candidates/recalculate/`
- Parameterized weighted scoring (`financial_weight`, `flow_weight`, `technical_weight`)
- Admin support for all version 0.0.11 models

**Scoring Engine**:
- Financial factors:
  - PE percentile score (lower PE -> higher score)
  - PB percentile score (lower PB -> higher score)
  - ROE trend score from `roe_qoq`
- Capital-flow factors:
  - northbound net flow rank
  - main-force net flow rank
  - margin-balance change rank
- Technical factors:
  - RSI oversold signal
  - close near Bollinger lower band
  - version 0.0.10 oversold signal (`OVERSOLD_COMBINATION`)
- Weighted aggregation into `composite_score` and `bottom_probability_score`

**Data / API Models**:
- `FundamentalFactorSnapshot`
- `CapitalFlowSnapshot`
- `FactorScore`

**Key Files**:
- `apps/factors/models.py` — factor data and scoring models
- `apps/factors/tasks.py` — daily factor scoring task
- `apps/factors/views.py` — factor ingestion and bottom-candidate APIs
- `apps/factors/serializers.py` — factor serializers
- `apps/factors/tests.py` — version 0.0.11 test coverage
- `apps/factors/migrations/0001_initial.py` — initial migration

---

### version 0.0.10: Advanced Technical Indicators Expansion ✓
**Objective**: Extend the analytics engine with signal detection across moving averages, Bollinger Bands, volume-price relationships, and momentum factors

**Implemented Signals** (`SignalEvent` model):

| Category | Signal Type | Trigger Condition |
|---|---|---|
| Moving Averages | `GOLDEN_CROSS` | MA5 crosses above MA20 |
| Moving Averages | `DEATH_CROSS` | MA5 crosses below MA20 |
| Moving Averages | `MA_BULL_ALIGN` | MA5 > MA10 > MA20 > MA60 |
| Moving Averages | `MA_BEAR_ALIGN` | MA5 < MA10 < MA20 < MA60 |
| Bollinger Bands | `BB_SQUEEZE` | Bandwidth < 5% (volatility compression) |
| Bollinger Bands | `BB_BREAKOUT_UP` | Close above upper band |
| Bollinger Bands | `BB_BREAKOUT_DOWN` | Close below lower band |
| Bollinger Bands | `BB_RSI_OVERBOUGHT` | Close ≥ upper band×0.98 AND RSI > 70 |
| Bollinger Bands | `BB_RSI_OVERSOLD` | Close ≤ lower band×1.02 AND RSI < 30 |
| Volume | `VOLUME_SPIKE` | Volume > 2× 20-day average |
| Volume | `VOLUME_PRICE_DIVERGENCE` | ≥3% price move with opposing OBV trend |
| Momentum | `MOMENTUM_UP_5D` | 5-day return > +5% |
| Momentum | `MOMENTUM_DOWN_5D` | 5-day return < -5% |
| Momentum | `HIGH_RS_SCORE` | Top 20% by 20-day return (cross-asset) |
| Reversal | `OVERSOLD_COMBINATION` | RSI < 30 + near lower BB + volume contraction |

**New Indicator Values** (stored as `TechnicalIndicator`):
- `MOM_5D`, `MOM_10D`, `MOM_20D` — period return as a decimal fraction
- `RS_SCORE` — normalized relative strength rank (0–1) vs. all assets

**API Endpoints**:
- `GET /api/v1/signals/` — paginated list, filterable by `asset` and `signal_type`
- `GET /api/v1/signals/recent/?days=7` — signals from the last N days
- `POST /api/v1/signals/recalculate/` — queue full signal recalculation (HTTP 202)

**Technical Implementation**:
- `SignalEvent` model with 15 `SignalType` choices, `unique_together` on `(asset, timestamp, signal_type)`
- 6 new Celery tasks: `calculate_ma_signals_for_asset`, `calculate_bollinger_signals_for_asset`, `calculate_volume_signals_for_asset`, `calculate_momentum_signals_for_asset`, `calculate_reversal_signals_for_asset`, `calculate_rs_scores_for_all_assets`
- Batch dispatcher: `calculate_signals_for_all_assets`
- Celery Beat: daily at 16:00 UTC (after A-share market close at 15:00 CST)

**Key Files**:
- `apps/analytics/models.py` — `SignalEvent` model
- `apps/analytics/tasks.py` — all version 0.0.10 signal tasks
- `apps/analytics/views.py` — `SignalEventViewSet` with `recent` and `recalculate` actions
- `apps/analytics/serializers.py` — `SignalEventSerializer`
- `apps/analytics/migrations/0004_phase10_signal_events.py` — migration
- `config/settings/base.py` — `calculate-signals-daily` Celery Beat schedule

---

### version 0.0.9: Stock Screeners & Alerts ✓
**Objective**: Automated screening and notification system

**Implemented Features**:
- Pre-built screener endpoints:
  - Overbought/Oversold stocks
  - Breakout candidates
  - High volume stocks
  - Trend reversal signals
- Saved screener templates API
- Alert rule management API (price + indicator conditions)
- Alert event history API
- Multi-channel notifications:
  - Email
  - SMS via webhook provider integration hook
  - WebSocket push notifications
- Celery periodic alert checks with configurable cooldown

**Technical Implementation**:
- `AlertRule`, `AlertEvent`, `ScreenerTemplate` models
- Celery tasks: `check_alert_rules`, `send_alert_notifications`
- WebSocket endpoint: `/ws/alerts/` (Channels + Redis channel layer)
- Router endpoints:
  - `/api/v1/screeners/`
  - `/api/v1/screener-templates/`
  - `/api/v1/alerts/`
  - `/api/v1/alert-events/`

**Key Files**:
- `apps/analytics/models.py` - version 0.0.9 data models
- `apps/analytics/tasks.py` - Alert evaluation and dispatch tasks
- `apps/analytics/views.py` - Screener and alert APIs
- `apps/analytics/consumers.py` - WebSocket alert consumer
- `config/asgi.py` - ASGI protocol routing for HTTP + WebSocket
- `config/settings/base.py` - Channels and periodic schedule config

---

### version 0.0.8: Advanced Technical Indicators ✓
**Objective**: Expand analytical capabilities

**Implemented Indicators**:
- **Bollinger Bands** (`BBANDS`) with upper/middle/lower levels
- **Moving Averages**: `SMA` and `EMA` (multi-period)
- **Stochastic Oscillator** (`STOCH`)
- **ADX** (trend strength with `plus_di` / `minus_di`)
- **OBV** (On-Balance Volume)
- **Fibonacci Retracement** (`FIB_RET`) levels

**Features**:
- Configurable indicator parameters via `/api/v1/indicators/recalculate/`
- Historical indicator values query support via date filters
- Indicator comparison API: `/api/v1/indicators/compare/`
- Specialized indicator endpoints for trend/overbought/oversold and Fibonacci levels

**Key Files**:
- `apps/analytics/tasks.py` - Indicator calculation tasks (including Fibonacci)
- `apps/analytics/views.py` - Indicator compare/recalculate/Fibonacci endpoints
- `apps/analytics/models.py` - Unified `TechnicalIndicator` storage model
---

### version 0.0.7: User Management & Subscriptions ✓
**Objective**: Multi-tenant user system with subscription tiers

**Implemented Features**:
- User registration with email verification flow
- Password reset via token-based email link
- User profile management (`phone_number`, `company`, subscription info)
- Subscription tier model: `FREE`, `PRO`, `PREMIUM` with Stripe-ready fields (`stripe_subscription_id`, `stripe_customer_id`)
- Subscription lifecycle: `is_active`, `start_date`, `end_date`, `auto_renew`, `cancel()` method
- API usage tracking via `APIUsageMiddleware` — records endpoint, method, status, IP for every `/api/v1/` call
- Usage stats dashboard — daily/monthly counts, top endpoints, tier-based daily limit
- Admin panel with `UserAdmin` inlines, `SubscriptionAdmin` with activate/deactivate bulk actions

**Technical Implementation**:
- `UserProfile` (OneToOne), `Subscription` (FK), `APIUsage` (FK, nullable for anonymous) models
- `UserProfile` auto-created on user save via Django signal
- `subscription_tier`, `is_pro`, `is_premium` computed properties on `UserProfile`
- Tier-aware daily limits (`FREE: 100`, `PRO: 1000`, `PREMIUM: 10000`)
- Router endpoints:
  - `POST /api/v1/users/register/`
  - `POST /api/v1/users/verify-email/`
  - `POST /api/v1/users/password-reset/`
  - `POST /api/v1/users/password-reset-confirm/`
  - `GET/PATCH /api/v1/users/profile/me/`
  - `GET /api/v1/users/subscriptions/current/`
  - `GET /api/v1/users/usage/stats/`

**Key Files**:
- `apps/users/models.py` — UserProfile, Subscription, APIUsage, SubscriptionTier
- `apps/users/views.py` — Registration, email/password, profile, subscription, usage viewsets
- `apps/users/serializers.py` — All serializers with validation
- `apps/users/middleware.py` — APIUsageMiddleware
- `apps/users/signals.py` — Auto-create UserProfile
- `apps/users/admin.py` — UserAdmin with inlines, SubscriptionAdmin with bulk actions

---

### version 0.0.6: Production Readiness & SaaS Features ✓
**Objective**: Authentication, authorization, and rate limiting

**Achievements**:
- **JWT Authentication**:
  - SimpleJWT integration
  - Access tokens (60-minute lifetime)
  - Refresh tokens (7-day lifetime with rotation)
  - Token blacklist for security
- **Authentication Endpoints**:
  - `POST /api/v1/auth/token/` - Obtain tokens
  - `POST /api/v1/auth/token/refresh/` - Refresh access token
  - `POST /api/v1/auth/token/verify/` - Verify token validity
- **Rate Limiting (SaaS Tiers)**:
  - Anonymous users: 100 requests/day
  - Authenticated users: 1,000 requests/day
  - Premium users: 10,000 requests/day (extensible)
- **Security**:
  - Redis-backed caching
  - Stateless authentication
  - Token rotation and blacklisting
  - Custom throttle classes for tier management

**API Security Model**:
- Read-only access for unauthenticated users
- Full access for authenticated users
- Tier-based rate limiting
- JWT bearer token authentication

**Key Files**:
- `config/settings/base.py` - JWT and throttling configuration
- `apps/core/throttling.py` - Custom throttle classes
- `config/urls.py` - Authentication endpoints


---

### version 0.0.5: REST API with Caching ✓
**Objective**: Expose data through secure, performant API

**Achievements**:
- **API Endpoints**:
  - `/api/v1/markets/` - List markets
  - `/api/v1/assets/` - Search and filter stocks
  - `/api/v1/ohlcv/` - Historical price data
  - `/api/v1/indicators/` - Technical indicators
  - `/api/v1/indicators/top_rsi/` - Top 20 overbought stocks
  - `/api/v1/indicators/bottom_rsi/` - Top 20 oversold stocks
- **Features**:
  - Pagination (50 items per page)
  - Advanced filtering with `django-filter`
  - Search functionality
  - Redis caching (2 hours for data, 5 minutes for dynamic endpoints)
  - Optimized queries with `select_related()`
  - Separate list/detail serializers for performance
- **Browsable API** for easy testing and documentation

**API Capabilities**:
- Filter assets by market: `?market__code=SSE`
- Search by name/symbol: `?search=平安`
- Date range filtering for OHLCV and indicators
- Custom aggregations (top/bottom RSI)

**Key Files**:
- `apps/markets/serializers.py` - Market/Asset/OHLCV serializers
- `apps/markets/views.py` - Market API ViewSets
- `apps/analytics/serializers.py` - Indicator serializers
- `apps/analytics/views.py` - Analytics API ViewSets
- `config/urls.py` - API routing

---

### version 0.0.4: Financial Analysis & Indicators ✓
**Objective**: Calculate technical indicators using TA-Lib

**Achievements**:
- TA-Lib C library compiled and installed in Docker container
- **TechnicalIndicator Model**: Stores calculated indicators with timestamps
- **Calculation Tasks**:
  - `calculate_rsi_for_asset()` - 14-period RSI calculation
  - `calculate_macd_for_asset()` - MACD calculation (12, 26, 9)
  - `calculate_indicators_for_all_assets()` - Batch processing dispatcher
- Pandas-based data pipeline for efficient computation
- Successfully calculated 668 indicators (334 RSI + 334 MACD)

**Indicators Calculated**:
- **RSI (Relative Strength Index)**: 14-period, identifies overbought/oversold conditions
- **MACD (Moving Average Convergence Divergence)**: 12/26/9 periods, trend indicator

**Key Files**:
- `apps/analytics/models.py` - TechnicalIndicator model
- `apps/analytics/tasks.py` - Indicator calculation tasks
- `compose/local/django/Dockerfile` - TA-Lib installation

---

### version 0.0.3: Data Ingestion Engine ✓
**Objective**: Automated data synchronization with AkShare

**Achievements**:
- Celery worker and beat services configured
- Distributed task architecture (dispatcher + workers)
- **Main Tasks**:
  - `sync_daily_a_shares()` - Dispatcher task for CSI 300 stocks
  - `sync_asset_history()` - Individual stock data processor
- Successfully imported 334 CSI 300 stocks with historical data
- Idempotent data handling (no duplicates on re-runs)
- Error handling and logging

**Data Coverage**:
- **Markets**: Shanghai (SSE), Shenzhen (SZSE), Beijing (BSE)
- **Stocks**: 334 CSI 300 constituents
- **Historical Data**: ~1 year of daily OHLCV data per stock

**Key Files**:
- `apps/markets/tasks.py` - Data ingestion tasks
- `config/celery.py` - Celery configuration
- `compose/local/django/start-celeryworker` - Worker startup script
- `compose/local/django/start-celerybeat` - Scheduler startup script

---

### version 0.0.2: Bilingual Data Modeling ✓
**Objective**: Create core financial data models with translation support

**Achievements**:
- **Market Model**: Stock exchanges (SSE, SZSE, BSE)
- **Asset Model**: Individual stocks with bilingual names
- **OHLCV Model**: Daily price data (Open, High, Low, Close, Volume)
- Integrated `django-modeltranslation` for field-level translations
- Django Admin interface with translation support
- Database migrations applied successfully

**Data Model**:
```
Market (3 exchanges)
  ├── Asset (334 CSI 300 stocks)
      └── OHLCV (Historical daily data)
```

**Key Files**:
- `apps/markets/models.py` - Core financial models
- `apps/markets/translation.py` - Translation configuration
- `apps/markets/admin.py` - Admin interface

---

### version 0.0.1: Foundation & Docker Setup ✓
**Objective**: Production-ready project structure with containerization

**Achievements**:
- Split settings architecture (`base.py`, `local.py`, `production.py`)
- Django project initialized with custom apps structure
- Docker Compose configuration:
  - Django application service
  - PostgreSQL 15 database
  - Redis for caching and Celery broker
  - Celery worker and beat services
- Environment variable management with `django-environ`
- Static files handling

**Key Files**:
- `config/settings/base.py` - Core Django settings
- `docker-compose.yml` - Service orchestration
- `compose/local/django/Dockerfile` - Django container build
- `compose/local/django/start*.sh` - Service startup scripts

---
