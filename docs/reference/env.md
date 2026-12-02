<!--
  GENERATED FILE - DO NOT EDIT BY HAND.
  Regenerate: python manage.py export_documentation_facts
  Source of truth: every env() read in config/settings/*.py, cross-checked against .env.example.
-->

# Environment Variable Reference

_Generated: 2026-12-02T02:11:01Z_

`.env` at the repository root is the only env file the native stack needs; `manage.py` sets `DJANGO_READ_DOT_ENV_FILE=True` when it exists. OS environment variables take precedence over `.env` values.

## Variables read by settings

| Variable | Type | Default | In `.env.example` | Read at |
| --- | --- | --- | --- | --- |
| `ALERTS_ENABLE_SMS` | `bool` | `False` | yes | base.py:893 |
| `ALERT_NOTIFY_EMAILS` | `list` | `[]` | yes | base.py:897 |
| `ARTIFACT_LOCAL_CACHE_ROOT` | `str` | `str(BASE_DIR)` | **no** | base.py:531 |
| `ARTIFACT_S3_ACCESS_KEY_ID` | `str` | `''` | yes | base.py:534 |
| `ARTIFACT_S3_ADDRESSING_STYLE` | `str` | `'path'` | yes | base.py:537 |
| `ARTIFACT_S3_BUCKET` | `str` | `'armillary-artifacts'` | yes | base.py:533 |
| `ARTIFACT_S3_ENDPOINT_URL` | `str` | `''` | yes | base.py:532 |
| `ARTIFACT_S3_REGION` | `str` | `'us-east-1'` | yes | base.py:536 |
| `ARTIFACT_S3_SECRET_ACCESS_KEY` | `str` | `''` | yes | base.py:535 |
| `ARTIFACT_STORE_BACKEND` | `str` | `'local'` | yes | base.py:530 |
| `BACKTEST_PAYLOAD_CACHE_SECONDS` | `int` | `3600` | yes | base.py:549 |
| `BACKTEST_STALE_TASK_MAX_AGE_SECONDS` | `int` | `2400` | yes | base.py:545 |
| `CAPITAL_FLOW_DAILY_SYNC_LOOKBACK_DAYS` | `int` | `20` | yes | base.py:411 |
| `CATCHUP_CROSS_SECTION_MIN_RATIO` | `float` | `0.5` | yes | base.py:618 |
| `CATCHUP_LOCK_SECONDS` | `int` | `1500` | yes | base.py:611 |
| `CATCHUP_LOOKBACK_TRADING_DAYS` | `int` | `60` | yes | base.py:605 |
| `CATCHUP_MAX_CALLS_PER_RUN` | `int` | `200` | yes | base.py:606 |
| `CATCHUP_MAX_SECONDS_PER_RUN` | `int` | `900` | yes | base.py:607 |
| `CATCHUP_SURVEY_CACHE_SECONDS` | `int` | `60` | yes | base.py:626 |
| `CELERY_BROKER_URL` | `str` | `'redis://localhost:6379/0'` | yes | base.py:235 |
| `CELERY_REDIS_BACKEND_HEALTH_CHECK_INTERVAL` | `int` | `25` | yes | base.py:263 |
| `CELERY_REDIS_RETRY_ON_TIMEOUT` | `bool` | `True` | yes | base.py:266 |
| `CELERY_REDIS_SOCKET_CONNECT_TIMEOUT` | `float` | `10` | yes | base.py:267 |
| `CELERY_REDIS_SOCKET_KEEPALIVE` | `bool` | `True` | yes | base.py:265 |
| `CELERY_RESULT_EXPIRES` | `int` | `86400` | yes | base.py:285 |
| `DASHBOARD_INDICATOR_LOOKBACK_DAYS` | `int` | `60` | yes | base.py:564 |
| `DASHBOARD_STOCKS_CACHE_SECONDS` | `int` | `86400` | yes | base.py:554 |
| `DASHBOARD_SUMMARY_CACHE_SECONDS` | `int` | `60` | yes | base.py:557 |
| `DATABASE_URL` | `db` | _required_ | yes | base.py:148 |
| `DB_CONNECT_TIMEOUT_SECONDS` | `int` | `10` | yes | base.py:173 |
| `DB_CONN_MAX_AGE` | `int` | `0` | yes | base.py:156 |
| `DB_TCP_KEEPALIVE_COUNT` | `int` | `3` | yes | base.py:177 |
| `DB_TCP_KEEPALIVE_IDLE_SECONDS` | `int` | `30` | yes | base.py:175 |
| `DB_TCP_KEEPALIVE_INTERVAL_SECONDS` | `int` | `10` | yes | base.py:176 |
| `DEFAULT_FROM_EMAIL` | `str` | `'noreply@armillary.local'` | yes | base.py:839 |
| `DJANGO_ALLOWED_HOSTS` | `list` | `['localhost', '0.0.0.0', '127.0.0.1', '192.168.31.30']` | yes | local.py:9 |
| `DJANGO_DEBUG` | `bool` | `False` | yes | base.py:45 |
| `DJANGO_EMAIL_BACKEND` | `str` | `'django.core.mail.backends.console.EmailBackend'` | yes | local.py:17 |
| `DJANGO_READ_DOT_ENV_FILE` | `bool` | `False` | yes | base.py:33 |
| `DJANGO_SECRET_KEY` | `str` | `'django-insecure-local-secret-key'` | yes | local.py:7 |
| `DJANGO_VITE_DEV_MODE` | `bool` | `False` | yes | base.py:876 |
| `DJANGO_VITE_DEV_SERVER_HOST` | `str` | `'localhost'` | yes | base.py:880 |
| `DJANGO_VITE_DEV_SERVER_PORT` | `int` | `5173` | yes | base.py:881 |
| `DQ_PREFETCH_CHUNK_ASSETS` | `int` | `25` | **no** | base.py:542 |
| `EMAIL_BACKEND` | `str` | `'django.core.mail.backends.console.EmailBackend'` | yes | base.py:835 |
| `EMAIL_HOST` | `str` | `'localhost'` | yes | base.py:860 |
| `EMAIL_HOST_PASSWORD` | `str` | `''` | yes | base.py:864 |
| `EMAIL_HOST_USER` | `str` | `''` | yes | base.py:863 |
| `EMAIL_PORT` | `str` | `587` | yes | base.py:861 |
| `EMAIL_USE_TLS` | `bool` | `True` | yes | base.py:862 |
| `ETF_BENCHMARK_CODE` | `str` | `'H00905.CSI'` | **no** | base.py:475 |
| `ETF_COMMISSION_RATE` | `float` | `0.0003` | **no** | base.py:512 |
| `ETF_DEDUP_TRACK_INDEX` | `bool` | `True` | **no** | base.py:438 |
| `ETF_DEFENSIVE_ASSET` | `str` | `'511880.SH'` | **no** | base.py:443 |
| `ETF_LABEL_HORIZON_DAYS` | `int` | `20` | **no** | base.py:482 |
| `ETF_LGB_NUM_THREADS` | `int` | `max(1, min(16, (os.cpu_count() or 4) - 2))` | yes | base.py:494 |
| `ETF_LIQUIDITY_FLOOR_MULTIPLE` | `float` | `10.0` | **no** | base.py:426 |
| `ETF_LIVE_DRIFT_MEAN_RETURN_TOLERANCE` | `float` | `0.03` | yes | base.py:472 |
| `ETF_LIVE_DRIFT_MIN_CLOSED_TRADES` | `int` | `10` | yes | base.py:473 |
| `ETF_LIVE_DRIFT_WIN_RATE_TOLERANCE` | `float` | `0.2` | yes | base.py:471 |
| `ETF_LIVE_REFERENCE_BACKTEST_ID` | `int` | `0` | yes | base.py:470 |
| `ETF_LSTM_BATCH_SIZE` | `int` | `256` | yes | base.py:508 |
| `ETF_LSTM_DROPOUT` | `float` | `0.2` | yes | base.py:506 |
| `ETF_LSTM_EPOCHS` | `int` | `50` | yes | base.py:507 |
| `ETF_LSTM_HIDDEN_SIZE` | `int` | `64` | yes | base.py:504 |
| `ETF_LSTM_LEARNING_RATE` | `float` | `0.001` | yes | base.py:509 |
| `ETF_LSTM_NUM_LAYERS` | `int` | `2` | yes | base.py:505 |
| `ETF_LSTM_PATIENCE` | `int` | `5` | yes | base.py:510 |
| `ETF_LSTM_SEQUENCE_LENGTH` | `int` | `20` | yes | base.py:503 |
| `ETF_MAX_CONCURRENT_BACKTESTS` | `int` | `2` | **no** | base.py:522 |
| `ETF_MAX_PER_CATEGORY` | `int` | `2` | **no** | base.py:441 |
| `ETF_MAX_POSITIONS` | `int` | `3` | **no** | base.py:431 |
| `ETF_MIN_AVG_AMOUNT_YUAN` | `int` | `50000000` | **no** | base.py:424 |
| `ETF_MIN_COMMISSION` | `int` | `5` | **no** | base.py:514 |
| `ETF_MIN_LISTING_AGE_DAYS` | `int` | `183` | **no** | base.py:421 |
| `ETF_ML_SHADOW_ARMS` | `json` | `[]` | yes | base.py:460 |
| `ETF_ML_SHADOW_MODEL` | `str` | `''` | yes | base.py:455 |
| `ETF_SECONDARY_BENCHMARK_CODES` | `list` | `['000905.SH']` | **no** | base.py:480 |
| `ETF_SHARE_FLOW_ADJUST_FOR_SPLITS` | `bool` | `False` | yes | base.py:464 |
| `ETF_SIGNAL_REQUIRE_FRESH_FEATURES` | `bool` | `False` | yes | base.py:489 |
| `ETF_SIM_CAPITAL_BASE` | `int` | `1000000` | yes | base.py:448 |
| `ETF_SLIPPAGE` | `float` | `0.001` | **no** | base.py:516 |
| `ETF_SYNC_MAX_RETRIES` | `int` | `5` | **no** | base.py:419 |
| `ETF_SYNC_REQUEST_SLEEP_SECONDS` | `float` | `0.15` | **no** | base.py:417 |
| `ETF_SYNC_RETRY_SLEEP_SECONDS` | `float` | `65.0` | **no** | base.py:418 |
| `ETF_WEIGHTING` | `str` | `'score'` | **no** | base.py:436 |
| `HISTORICAL_DATA_FLOOR` | `str` | `'2010-01-01'` | yes | base.py:388 |
| `MACRO_PUBLICATION_LAG_DAYS_FALLBACK` | `int` | `35` | yes | base.py:396 |
| `MACRO_RELEASE_LAG_DAYS` | `json` | `{'pmi_manufacturing': 1, 'pmi_non_manufacturing': 1, 'cpi_yoy': 9, 'ppi_yoy': 9, 'fxcm_usdollar': 1, 'cny_usd': 1, 'cn10y_yield': 2, 'cn3y_yield': 2}` | yes | base.py:397 |
| `MACRO_SYNC_FALLBACK_PROVIDER` | `str` | `'akshare'` | yes | base.py:390 |
| `MACRO_SYNC_PRIMARY_PROVIDER` | `str` | `'tushare'` | yes | base.py:389 |
| `MACRO_SYNC_PROVIDER_SLEEP_SECONDS` | `float` | `0.2` | yes | base.py:391 |
| `MACRO_YIELD_BACKFILL_CALL_SLEEP_SECONDS` | `float` | `31.0` | yes | base.py:410 |
| `MACRO_YIELD_BACKFILL_MAX_RETRIES` | `int` | `3` | yes | base.py:408 |
| `MACRO_YIELD_BACKFILL_RETRY_SLEEP_SECONDS` | `float` | `65.0` | yes | base.py:409 |
| `MACRO_YIELD_BACKFILL_WINDOW_MONTHS` | `int` | `36` | yes | base.py:407 |
| `PREDICTION_GENERATION_LOCK_SECONDS` | `int` | `120` | yes | base.py:585 |
| `PREDICTION_MIN_COVERAGE_RATIO` | `float` | `0.9` | yes | base.py:591 |
| `PREDICTION_RECONCILE_LOOKBACK_TRADING_DAYS` | `int` | `5` | yes | base.py:574 |
| `PREDICTION_RECONCILE_MAX_ASSETS_PER_RUN` | `int` | `250` | yes | base.py:581 |
| `REDIS_URL` | `str` | `'redis://localhost:6379/1'` | yes | base.py:806, base.py:828 |
| `SMS_WEBHOOK_URL` | `str` | `''` | yes | base.py:894 |
| `STOCK_FRESHNESS_CACHE_SECONDS` | `int` | `900` | yes | base.py:596 |
| `TUSHARE_TOKEN` | `str` | `None` | yes | base.py:38 |

**20** variables are env-overridable but absent from `.env.example`: `ARTIFACT_LOCAL_CACHE_ROOT`, `DQ_PREFETCH_CHUNK_ASSETS`, `ETF_BENCHMARK_CODE`, `ETF_COMMISSION_RATE`, `ETF_DEDUP_TRACK_INDEX`, `ETF_DEFENSIVE_ASSET`, `ETF_LABEL_HORIZON_DAYS`, `ETF_LIQUIDITY_FLOOR_MULTIPLE`, `ETF_MAX_CONCURRENT_BACKTESTS`, `ETF_MAX_PER_CATEGORY`, `ETF_MAX_POSITIONS`, `ETF_MIN_AVG_AMOUNT_YUAN`, `ETF_MIN_COMMISSION`, `ETF_MIN_LISTING_AGE_DAYS`, `ETF_SECONDARY_BENCHMARK_CODES`, `ETF_SLIPPAGE`, `ETF_SYNC_MAX_RETRIES`, `ETF_SYNC_REQUEST_SLEEP_SECONDS`, `ETF_SYNC_RETRY_SLEEP_SECONDS`, `ETF_WEIGHTING`. They all have defaults, so nothing breaks -- but they cannot be discovered from the example file.


## Keys in `.env.example` that settings never read

These are not Django settings. A key consumed by a launcher under `scripts/` or a Compose entrypoint under `compose/` still works; a key with no consumer anywhere has no effect at all and should be wired up or removed.

| Key | Status |
| --- | --- |
| `CELERY_RESULT_BACKEND` | read by `scripts/_native_env.ps1`, `scripts/_native_env.sh` |
| `CELERY_WORKER_QUEUES` | read by `scripts/restart_cold_stack.sh`, `scripts/run_celery_worker.ps1`, `scripts/run_celery_worker.sh`, `scripts/run_local_stack.sh`, `compose/local/django/start-celeryworker` |
| `DB_WEDGE_CLIENT_WRITE_MAX_AGE_SECONDS` | **no consumer found -- inert** |
| `DB_WEDGE_IDLE_IN_TXN_MAX_AGE_SECONDS` | **no consumer found -- inert** |
| `DB_WEDGE_TERMINATE` | read by `scripts/run_local_stack.sh` |
| `DB_WEDGE_WATCH_INTERVAL_SECONDS` | **no consumer found -- inert** |
| `NEWS_BACKFILL_CHUNK_DAYS` | **no consumer found -- inert** |
| `NEWS_BACKFILL_ENABLED` | **no consumer found -- inert** |
| `NEWS_BACKFILL_FLOOR` | **no consumer found -- inert** |
| `NEWS_BACKFILL_LIMIT_PER_PROVIDER` | **no consumer found -- inert** |
| `NEWS_BACKFILL_PROVIDER` | **no consumer found -- inert** |
