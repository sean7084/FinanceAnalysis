<!--
  GENERATED FILE - DO NOT EDIT BY HAND.
  Regenerate: python manage.py export_documentation_facts
  Source of truth: every env() read in config/settings/*.py, cross-checked against .env.example.
-->

# Environment Variable Reference

_Generated: 2027-01-01T16:58:27Z_

`.env` at the repository root is the only env file the native stack needs; `manage.py` sets `DJANGO_READ_DOT_ENV_FILE=True` when it exists. OS environment variables take precedence over `.env` values.

## Variables read by settings

| Variable | Type | Default | In `.env.example` | Read at |
| --- | --- | --- | --- | --- |
| `ALERTS_ENABLE_SMS` | `bool` | `False` | yes | base.py:974 |
| `ALERT_NOTIFY_EMAILS` | `list` | `[]` | yes | base.py:978 |
| `ARTIFACT_LOCAL_CACHE_ROOT` | `str` | `str(BASE_DIR)` | **no** | base.py:588 |
| `ARTIFACT_S3_ACCESS_KEY_ID` | `str` | `''` | yes | base.py:591 |
| `ARTIFACT_S3_ADDRESSING_STYLE` | `str` | `'path'` | yes | base.py:594 |
| `ARTIFACT_S3_BUCKET` | `str` | `'armillary-artifacts'` | yes | base.py:590 |
| `ARTIFACT_S3_ENDPOINT_URL` | `str` | `''` | yes | base.py:589 |
| `ARTIFACT_S3_REGION` | `str` | `'us-east-1'` | yes | base.py:593 |
| `ARTIFACT_S3_SECRET_ACCESS_KEY` | `str` | `''` | yes | base.py:592 |
| `ARTIFACT_STORE_BACKEND` | `str` | `'local'` | yes | base.py:587 |
| `BACKTEST_PAYLOAD_CACHE_SECONDS` | `int` | `3600` | yes | base.py:611 |
| `BACKTEST_STALE_PROGRESS_MAX_AGE_SECONDS` | `int` | `86400` | yes | base.py:606 |
| `BACKTEST_STALE_TASK_MAX_AGE_SECONDS` | `int` | `2400` | yes | base.py:602 |
| `CAPITAL_FLOW_DAILY_SYNC_LOOKBACK_DAYS` | `int` | `20` | yes | base.py:449 |
| `CATCHUP_CROSS_SECTION_MIN_RATIO` | `float` | `0.5` | yes | base.py:680 |
| `CATCHUP_LOCK_SECONDS` | `int` | `1500` | yes | base.py:673 |
| `CATCHUP_LOOKBACK_TRADING_DAYS` | `int` | `60` | yes | base.py:667 |
| `CATCHUP_MAX_CALLS_PER_RUN` | `int` | `200` | yes | base.py:668 |
| `CATCHUP_MAX_SECONDS_PER_RUN` | `int` | `900` | yes | base.py:669 |
| `CATCHUP_SURVEY_CACHE_SECONDS` | `int` | `60` | yes | base.py:688 |
| `CELERY_BROKER_URL` | `str` | `'redis://localhost:6379/0'` | yes | base.py:236 |
| `CELERY_REDIS_BACKEND_HEALTH_CHECK_INTERVAL` | `int` | `25` | yes | base.py:264 |
| `CELERY_REDIS_RETRY_ON_TIMEOUT` | `bool` | `True` | yes | base.py:267 |
| `CELERY_REDIS_SOCKET_CONNECT_TIMEOUT` | `float` | `10` | yes | base.py:268 |
| `CELERY_REDIS_SOCKET_KEEPALIVE` | `bool` | `True` | yes | base.py:266 |
| `CELERY_RESULT_EXPIRES` | `int` | `86400` | yes | base.py:286 |
| `DASHBOARD_INDICATOR_LOOKBACK_DAYS` | `int` | `60` | yes | base.py:626 |
| `DASHBOARD_STOCKS_CACHE_SECONDS` | `int` | `86400` | yes | base.py:616 |
| `DASHBOARD_SUMMARY_CACHE_SECONDS` | `int` | `60` | yes | base.py:619 |
| `DATABASE_URL` | `db` | _required_ | yes | base.py:149 |
| `DB_CONNECT_TIMEOUT_SECONDS` | `int` | `10` | yes | base.py:174 |
| `DB_CONN_MAX_AGE` | `int` | `0` | yes | base.py:157 |
| `DB_TCP_KEEPALIVE_COUNT` | `int` | `3` | yes | base.py:178 |
| `DB_TCP_KEEPALIVE_IDLE_SECONDS` | `int` | `30` | yes | base.py:176 |
| `DB_TCP_KEEPALIVE_INTERVAL_SECONDS` | `int` | `10` | yes | base.py:177 |
| `DEFAULT_FROM_EMAIL` | `str` | `'noreply@armillary.local'` | yes | base.py:920 |
| `DJANGO_ALLOWED_HOSTS` | `list` | `['localhost', '0.0.0.0', '127.0.0.1', '192.168.31.30']` | yes | local.py:9 |
| `DJANGO_DEBUG` | `bool` | `False` | yes | base.py:45 |
| `DJANGO_EMAIL_BACKEND` | `str` | `'django.core.mail.backends.console.EmailBackend'` | yes | local.py:17 |
| `DJANGO_READ_DOT_ENV_FILE` | `bool` | `False` | yes | base.py:33 |
| `DJANGO_SECRET_KEY` | `str` | `'django-insecure-local-secret-key'` | yes | local.py:7 |
| `DJANGO_VITE_DEV_MODE` | `bool` | `False` | yes | base.py:957 |
| `DJANGO_VITE_DEV_SERVER_HOST` | `str` | `'localhost'` | yes | base.py:961 |
| `DJANGO_VITE_DEV_SERVER_PORT` | `int` | `5173` | yes | base.py:962 |
| `DQ_PREFETCH_CHUNK_ASSETS` | `int` | `25` | **no** | base.py:599 |
| `EMAIL_BACKEND` | `str` | `'django.core.mail.backends.console.EmailBackend'` | yes | base.py:916 |
| `EMAIL_HOST` | `str` | `'localhost'` | yes | base.py:941 |
| `EMAIL_HOST_PASSWORD` | `str` | `''` | yes | base.py:945 |
| `EMAIL_HOST_USER` | `str` | `''` | yes | base.py:944 |
| `EMAIL_PORT` | `str` | `587` | yes | base.py:942 |
| `EMAIL_USE_TLS` | `bool` | `True` | yes | base.py:943 |
| `ETF_BENCHMARK_CODE` | `str` | `'H00905.CSI'` | **no** | base.py:532 |
| `ETF_COMMISSION_RATE` | `float` | `0.0003` | **no** | base.py:569 |
| `ETF_DEDUP_TRACK_INDEX` | `bool` | `True` | **no** | base.py:485 |
| `ETF_DEFENSIVE_ASSET` | `str` | `'511880.SH'` | **no** | base.py:490 |
| `ETF_LABEL_HORIZON_DAYS` | `int` | `20` | **no** | base.py:539 |
| `ETF_LGB_NUM_THREADS` | `int` | `max(1, min(16, (os.cpu_count() or 4) - 2))` | yes | base.py:551 |
| `ETF_LIQUIDITY_FLOOR_MULTIPLE` | `float` | `10.0` | **no** | base.py:473 |
| `ETF_LIVE_DRIFT_MEAN_RETURN_TOLERANCE` | `float` | `0.03` | yes | base.py:519 |
| `ETF_LIVE_DRIFT_MIN_CLOSED_TRADES` | `int` | `10` | yes | base.py:520 |
| `ETF_LIVE_DRIFT_WIN_RATE_TOLERANCE` | `float` | `0.2` | yes | base.py:518 |
| `ETF_LIVE_REFERENCE_BACKTEST_ID` | `int` | `0` | yes | base.py:517 |
| `ETF_LSTM_BATCH_SIZE` | `int` | `256` | yes | base.py:565 |
| `ETF_LSTM_DROPOUT` | `float` | `0.2` | yes | base.py:563 |
| `ETF_LSTM_EPOCHS` | `int` | `50` | yes | base.py:564 |
| `ETF_LSTM_HIDDEN_SIZE` | `int` | `64` | yes | base.py:561 |
| `ETF_LSTM_LEARNING_RATE` | `float` | `0.001` | yes | base.py:566 |
| `ETF_LSTM_NUM_LAYERS` | `int` | `2` | yes | base.py:562 |
| `ETF_LSTM_PATIENCE` | `int` | `5` | yes | base.py:567 |
| `ETF_LSTM_SEQUENCE_LENGTH` | `int` | `20` | yes | base.py:560 |
| `ETF_MAX_CONCURRENT_BACKTESTS` | `int` | `2` | **no** | base.py:579 |
| `ETF_MAX_PER_CATEGORY` | `int` | `2` | **no** | base.py:488 |
| `ETF_MAX_POSITIONS` | `int` | `3` | **no** | base.py:478 |
| `ETF_MIN_AVG_AMOUNT_YUAN` | `int` | `50000000` | **no** | base.py:471 |
| `ETF_MIN_COMMISSION` | `int` | `5` | **no** | base.py:571 |
| `ETF_MIN_LISTING_AGE_DAYS` | `int` | `183` | **no** | base.py:468 |
| `ETF_ML_SHADOW_ARMS` | `json` | `[]` | yes | base.py:507 |
| `ETF_ML_SHADOW_MODEL` | `str` | `''` | yes | base.py:502 |
| `ETF_SECONDARY_BENCHMARK_CODES` | `list` | `['000905.SH']` | **no** | base.py:537 |
| `ETF_SHARE_FLOW_ADJUST_FOR_SPLITS` | `bool` | `False` | yes | base.py:511 |
| `ETF_SIGNAL_REQUIRE_FRESH_FEATURES` | `bool` | `False` | yes | base.py:546 |
| `ETF_SIM_CAPITAL_BASE` | `int` | `1000000` | yes | base.py:495 |
| `ETF_SIM_REPLAY_BACKTEST_ID` | `int` | `0` | yes | base.py:526 |
| `ETF_SLIPPAGE` | `float` | `0.001` | **no** | base.py:573 |
| `ETF_SYNC_MAX_RETRIES` | `int` | `5` | **no** | base.py:466 |
| `ETF_SYNC_REQUEST_SLEEP_SECONDS` | `float` | `0.15` | **no** | base.py:464 |
| `ETF_SYNC_RETRY_SLEEP_SECONDS` | `float` | `65.0` | **no** | base.py:465 |
| `ETF_WEIGHTING` | `str` | `'score'` | **no** | base.py:483 |
| `FULL_MARKET_MAX_RETRIES` | `int` | `5` | yes | base.py:457 |
| `FULL_MARKET_PAGE_CAP` | `int` | `6000` | yes | base.py:458 |
| `FULL_MARKET_REQUEST_SLEEP_SECONDS` | `float` | `0.35` | yes | base.py:455 |
| `FULL_MARKET_RETRY_SLEEP_SECONDS` | `float` | `65.0` | yes | base.py:456 |
| `HISTORICAL_DATA_FLOOR` | `str` | `'2010-01-01'` | yes | base.py:413 |
| `MACRO_ALIGNMENT_START` | `str` | `'2026-04-01'` | **no** | base.py:444 |
| `MACRO_PUBLICATION_LAG_DAYS_FALLBACK` | `int` | `35` | yes | base.py:421 |
| `MACRO_RELEASE_LAG_DAYS` | `json` | `{'pmi_manufacturing': 31, 'pmi_non_manufacturing': 31, 'cpi_yoy': 39, 'ppi_yoy': 39, 'fxcm_usdollar': 1, 'cny_usd': 1, 'cn10y_yield': 2, 'cn3y_yield': 2}` | yes | base.py:430 |
| `MACRO_SYNC_FALLBACK_PROVIDER` | `str` | `'akshare'` | yes | base.py:415 |
| `MACRO_SYNC_PRIMARY_PROVIDER` | `str` | `'tushare'` | yes | base.py:414 |
| `MACRO_SYNC_PROVIDER_SLEEP_SECONDS` | `float` | `0.2` | yes | base.py:416 |
| `MACRO_YIELD_BACKFILL_CALL_SLEEP_SECONDS` | `float` | `31.0` | yes | base.py:448 |
| `MACRO_YIELD_BACKFILL_MAX_RETRIES` | `int` | `3` | yes | base.py:446 |
| `MACRO_YIELD_BACKFILL_RETRY_SLEEP_SECONDS` | `float` | `65.0` | yes | base.py:447 |
| `MACRO_YIELD_BACKFILL_WINDOW_MONTHS` | `int` | `36` | yes | base.py:445 |
| `PREDICTION_GENERATION_LOCK_SECONDS` | `int` | `120` | yes | base.py:647 |
| `PREDICTION_MIN_COVERAGE_RATIO` | `float` | `0.9` | yes | base.py:653 |
| `PREDICTION_RECONCILE_LOOKBACK_TRADING_DAYS` | `int` | `5` | yes | base.py:636 |
| `PREDICTION_RECONCILE_MAX_ASSETS_PER_RUN` | `int` | `250` | yes | base.py:643 |
| `REDIS_URL` | `str` | `'redis://localhost:6379/1'` | yes | base.py:887, base.py:909 |
| `SIM_REPLAY_CAPITAL_DEFAULT` | `int` | `400000` | yes | base.py:528 |
| `SIM_REPLAY_END_DEFAULT` | `str` | `'2026-10-23'` | yes | base.py:530 |
| `SIM_REPLAY_START_DEFAULT` | `str` | `'2026-01-01'` | yes | base.py:529 |
| `SMS_WEBHOOK_URL` | `str` | `''` | yes | base.py:975 |
| `STOCK_FRESHNESS_CACHE_SECONDS` | `int` | `900` | yes | base.py:658 |
| `STOCK_SIM_REPLAY_BACKTEST_ID` | `int` | `0` | yes | base.py:527 |
| `TUSHARE_TOKEN` | `str` | `None` | yes | base.py:38 |

**21** variables are env-overridable but absent from `.env.example`: `ARTIFACT_LOCAL_CACHE_ROOT`, `DQ_PREFETCH_CHUNK_ASSETS`, `ETF_BENCHMARK_CODE`, `ETF_COMMISSION_RATE`, `ETF_DEDUP_TRACK_INDEX`, `ETF_DEFENSIVE_ASSET`, `ETF_LABEL_HORIZON_DAYS`, `ETF_LIQUIDITY_FLOOR_MULTIPLE`, `ETF_MAX_CONCURRENT_BACKTESTS`, `ETF_MAX_PER_CATEGORY`, `ETF_MAX_POSITIONS`, `ETF_MIN_AVG_AMOUNT_YUAN`, `ETF_MIN_COMMISSION`, `ETF_MIN_LISTING_AGE_DAYS`, `ETF_SECONDARY_BENCHMARK_CODES`, `ETF_SLIPPAGE`, `ETF_SYNC_MAX_RETRIES`, `ETF_SYNC_REQUEST_SLEEP_SECONDS`, `ETF_SYNC_RETRY_SLEEP_SECONDS`, `ETF_WEIGHTING`, `MACRO_ALIGNMENT_START`. They all have defaults, so nothing breaks -- but they cannot be discovered from the example file.


## Keys in `.env.example` that settings never read

These are not Django settings. A key consumed by a launcher under `scripts/` or a Compose entrypoint under `compose/` still works; a key with no consumer anywhere has no effect at all and should be wired up or removed.

| Key | Status |
| --- | --- |
| `CELERY_RESULT_BACKEND` | read by `scripts/_native_env.ps1`, `scripts/_native_env.sh` |
| `CELERY_WORKER_QUEUES` | read by `scripts/restart_cold_stack.sh`, `scripts/run_celery_worker.ps1`, `scripts/run_celery_worker.sh`, `scripts/run_local_stack.sh`, `compose/fetch/start-celeryworker`, `compose/local/django/start-celeryworker` |
| `DB_WEDGE_CLIENT_WRITE_MAX_AGE_SECONDS` | read by `scripts/_stack_probe.py`, `scripts/db_wedge_watch.py` |
| `DB_WEDGE_IDLE_IN_TXN_MAX_AGE_SECONDS` | read by `scripts/_stack_probe.py`, `scripts/db_wedge_watch.py` |
| `DB_WEDGE_TERMINATE` | read by `scripts/db_wedge_watch.py`, `scripts/run_local_stack.sh` |
| `DB_WEDGE_WATCH_INTERVAL_SECONDS` | read by `scripts/db_wedge_watch.py` |
