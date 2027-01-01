<!--
  GENERATED FILE - DO NOT EDIT BY HAND.
  Regenerate: python manage.py export_documentation_facts
  Source of truth: the Celery app registry, CELERY_TASK_ROUTES, and CELERY_BEAT_SCHEDULE.
-->

# Celery Task and Queue Reference

_Generated: 2027-01-01T16:42:00Z_

Operational guidance -- which worker to start, how to scale backtests, what to do when a task times out -- lives in `docs/how-to/local-setup.md` and `docs/how-to/runbook-sync-failure.md`.

## Queue topology

| Queue | Role |
| --- | --- |
| `ops` | derived steps, catch-up, daily predictions and misc periodic tasks (default) |
| `sync` | provider-facing market/ETF syncs on the NAS fetch worker |
| `backtest` | `run_backtest`; long-running and CPU-heavy |
| `train-lightgbm` | `train_lightgbm_models` and `train_etf_rotation_lightgbm` |
| `train-lstm` | `train_lstm_models` and `train_etf_rotation_lstm` |
| `etf-rotation` | ETF features, signals, ledger marking and the rotation backtest |

Default queue: `ops`.


## Time limits

| Scope | Soft limit (s) | Hard limit (s) |
| --- | --- | --- |
| Global default | 60 | 300 |

A task decorated with its own `soft_time_limit` / `time_limit` overrides the global pair. Overrides are listed per task below and are the usual explanation for a task that ran far longer than 60s without being killed.


## Beat schedule

| Entry | Task | Crontab in Asia/Shanghai (min hour dow dom moy) | Options |
| --- | --- | --- | --- |
| `catch-up-missed-series-hourly` | `apps.catchup.tasks.catch_up_missed_runs` | `25 * * * *` | &mdash; |
| `check-alert-rules-every-5-min` | `apps.analytics.tasks.check_alert_rules` | `*/5 * * * *` | &mdash; |
| `check-etf-rotation-feed-health-daily` | `apps.etf_rotation.tasks.check_etf_rotation_feed_health` | `45 1 * * *` | &mdash; |
| `compute-etf-features-daily` | `apps.etf_rotation.tasks.compute_etf_features_daily` | `20 1 * * *` | &mdash; |
| `generate-etf-rotation-shadow-signal-daily` | `apps.etf_rotation.tasks.generate_etf_rotation_shadow_signal` | `50 3 * * *` | &mdash; |
| `generate-etf-rotation-signal-daily` | `apps.etf_rotation.tasks.generate_etf_rotation_signal_daily` | `45 3 * * *` | &mdash; |
| `generate-lightgbm-predictions-daily` | `apps.prediction.tasks_lightgbm.generate_lightgbm_predictions_for_date` | `30 2 * * *` | &mdash; |
| `generate-predictions-daily` | `apps.prediction.tasks.generate_predictions_for_date` | `0 2 * * *` | &mdash; |
| `generate-stock-selection-signal-daily` | `apps.stock_ledger.tasks.generate_stock_selection_signal_daily` | `0 3 * * *` | &mdash; |
| `mark-etf-rotation-positions-daily` | `apps.etf_rotation.tasks.mark_etf_rotation_positions_daily` | `15 4 * * *` | &mdash; |
| `mark-stock-positions-daily` | `apps.stock_ledger.tasks.mark_stock_positions_daily` | `30 4 * * *` | &mdash; |
| `prewarm-dashboard-stocks-cache` | `apps.analytics.tasks.prewarm_dashboard_stocks_cache` | `15 3 * * *` | &mdash; |
| `reconcile-prediction-coverage-hourly` | `apps.prediction.tasks.reconcile_prediction_coverage` | `45 * * * *` | &mdash; |
| `report-etf-rotation-live-track-monthly` | `apps.etf_rotation.tasks.report_etf_rotation_live_track` | `0 5 * 2 *` | &mdash; |
| `sweep-stale-backtest-runs-daily` | `apps.core.tasks.sweep_stale_backtest_runs` | `30 5 * * *` | &mdash; |
| `sync-a-shares-daily-from-tushare` | `apps.markets.tasks.sync_daily_a_shares` | `10 0 * * *` | &mdash; |
| `sync-asset-suspensions-weekly` | `apps.markets.tasks.sync_asset_suspensions_weekly` | `0 3 0 * *` | &mdash; |
| `sync-etf-benchmark-index-daily` | `apps.etf_rotation.tasks.sync_etf_benchmark_index` | `5 1 * * *` | &mdash; |
| `sync-etf-daily-bars-daily` | `apps.etf_rotation.tasks.sync_etf_daily_recent` | `45 0 * * *` | &mdash; |
| `sync-etf-fund-shares-weekly` | `apps.etf_rotation.tasks.sync_etf_fund_shares` | `10 2 0 * *` | &mdash; |
| `sync-index-memberships-monthly` | `apps.markets.tasks.sync_monthly_index_memberships` | `15 10 * 1 *` | &mdash; |
| `sync-macro-data-monthly` | `apps.macro.tasks.sync_macro_data_monthly` | `10 8 * 2-8 *` | &mdash; |

Hour numbers are wall clock in `Asia/Shanghai` -- the value of `CELERY_TIMEZONE`, which beat reads them against and which must equal `TIME_ZONE`. Celery does not fall back to Django's `TIME_ZONE`, so a deploy that flips one without the other shifts the whole nightly pipeline eight hours and still looks healthy until the data lands late. `apps/core/tests_beat_schedule.py` is the gate.

**66** registered project tasks, **22** beat entries, **44** reachable only through management commands, API actions, or other tasks.


## Task inventory

| Task | Queue | Routing | Soft limit | Hard limit | Beat entries |
| --- | --- | --- | --- | --- | --- |
| `apps.analytics.tasks.calculate_adx_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_bollinger_bands_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_bollinger_signals_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_ema_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_fibonacci_retracement_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_indicators_for_all_assets` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_indicators_step` | `ops` | default | **600** | **660** | &mdash; |
| `apps.analytics.tasks.calculate_ma_signals_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_macd_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_momentum_signals_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_obv_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_reversal_signals_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_rs_scores_for_all_assets` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_rsi_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_signals_for_all_assets` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_signals_step` | `ops` | default | **600** | **660** | &mdash; |
| `apps.analytics.tasks.calculate_sma_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_stochastic_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.calculate_volume_signals_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.analytics.tasks.check_alert_rules` | `ops` | default | 60 | 300 | `check-alert-rules-every-5-min` |
| `apps.analytics.tasks.prewarm_dashboard_stocks_cache` | `ops` | default | **300** | **330** | `prewarm-dashboard-stocks-cache` |
| `apps.analytics.tasks.send_alert_notifications` | `ops` | default | 60 | 300 | &mdash; |
| `apps.backtest.tasks.run_backtest` | `backtest` | explicit | **1800** | **2100** | &mdash; |
| `apps.catchup.tasks.catch_up_missed_runs` | `ops` | default | **1200** | **1500** | `catch-up-missed-series-hourly` |
| `apps.core.tasks.sweep_stale_backtest_runs` | `ops` | default | 60 | 300 | `sweep-stale-backtest-runs-daily` |
| `apps.etf_rotation.tasks.check_etf_rotation_feed_health` | `ops` | default | **120** | **180** | `check-etf-rotation-feed-health-daily` |
| `apps.etf_rotation.tasks.compute_etf_features_daily` | `etf-rotation` | explicit | **1800** | **2000** | `compute-etf-features-daily` |
| `apps.etf_rotation.tasks.generate_etf_rotation_shadow_signal` | `etf-rotation` | explicit | **900** | **1000** | `generate-etf-rotation-shadow-signal-daily` |
| `apps.etf_rotation.tasks.generate_etf_rotation_signal_daily` | `etf-rotation` | explicit | **900** | **1000** | `generate-etf-rotation-signal-daily` |
| `apps.etf_rotation.tasks.mark_etf_rotation_positions_daily` | `etf-rotation` | explicit | **300** | **360** | `mark-etf-rotation-positions-daily` |
| `apps.etf_rotation.tasks.refresh_etf_first_trade_dates` | `sync` | explicit | **900** | **1000** | &mdash; |
| `apps.etf_rotation.tasks.report_etf_rotation_live_track` | `etf-rotation` | explicit | **300** | **360** | `report-etf-rotation-live-track-monthly` |
| `apps.etf_rotation.tasks.run_etf_rotation_backtest` | `etf-rotation` | explicit | **3600** | **3900** | &mdash; |
| `apps.etf_rotation.tasks.sync_etf_benchmark_index` | `sync` | explicit | **300** | **360** | `sync-etf-benchmark-index-daily` |
| `apps.etf_rotation.tasks.sync_etf_daily_by_date` | `sync` | explicit | **300** | **360** | &mdash; |
| `apps.etf_rotation.tasks.sync_etf_daily_recent` | `sync` | explicit | **600** | **660** | `sync-etf-daily-bars-daily` |
| `apps.etf_rotation.tasks.sync_etf_fund_shares` | `sync` | explicit | **600** | **700** | `sync-etf-fund-shares-weekly` |
| `apps.etf_rotation.tasks.sync_etf_universe` | `sync` | explicit | **900** | **1000** | &mdash; |
| `apps.etf_rotation.tasks.train_etf_rotation_lightgbm` | `train-lightgbm` | explicit | **3600** | **3900** | &mdash; |
| `apps.etf_rotation.tasks.train_etf_rotation_lstm` | `train-lstm` | explicit | **5400** | **5700** | &mdash; |
| `apps.factors.tasks.calculate_factor_scores_for_date` | `ops` | default | 60 | 300 | &mdash; |
| `apps.factors.tasks.calculate_factor_scores_step` | `ops` | default | **600** | **660** | &mdash; |
| `apps.factors.tasks.derive_capital_flow_step` | `ops` | default | **600** | **660** | &mdash; |
| `apps.factors.tasks.sync_capital_flow_step` | `ops` | default | **3000** | **3300** | &mdash; |
| `apps.factors.tasks.sync_daily_capital_flow_snapshots` | `ops` | default | 60 | 300 | &mdash; |
| `apps.macro.tasks.refresh_current_market_context` | `ops` | default | 60 | 300 | &mdash; |
| `apps.macro.tasks.sync_macro_data_monthly` | `ops` | default | 60 | 300 | `sync-macro-data-monthly` |
| `apps.markets.tasks.refresh_pit_benchmarks_step` | `ops` | default | **600** | **660** | &mdash; |
| `apps.markets.tasks.sync_asset_history` | `sync` | explicit | **120** | **150** | &mdash; |
| `apps.markets.tasks.sync_asset_suspensions_weekly` | `sync` | explicit | 60 | 300 | `sync-asset-suspensions-weekly` |
| `apps.markets.tasks.sync_daily_a_shares` | `sync` | explicit | 60 | 300 | `sync-a-shares-daily-from-tushare` |
| `apps.markets.tasks.sync_full_market_by_date` | `sync` | explicit | **900** | **1000** | &mdash; |
| `apps.markets.tasks.sync_monthly_index_memberships` | `sync` | explicit | 60 | 300 | `sync-index-memberships-monthly` |
| `apps.markets.tasks.sync_official_benchmark_index_history` | `sync` | explicit | 60 | 300 | &mdash; |
| `apps.prediction.tasks.generate_prediction_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.prediction.tasks.generate_predictions_for_date` | `ops` | default | **3600** | **3900** | `generate-predictions-daily` |
| `apps.prediction.tasks.reconcile_prediction_coverage` | `ops` | default | **1500** | **1800** | `reconcile-prediction-coverage-hourly` |
| `apps.prediction.tasks.train_prediction_models` | `ops` | default | 60 | 300 | &mdash; |
| `apps.prediction.tasks_lightgbm.generate_lightgbm_prediction_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.prediction.tasks_lightgbm.generate_lightgbm_predictions_for_date` | `ops` | default | **3600** | **3900** | `generate-lightgbm-predictions-daily` |
| `apps.prediction.tasks_lightgbm.train_lightgbm_models` | `train-lightgbm` | explicit | 60 | 300 | &mdash; |
| `apps.prediction.tasks_lstm.generate_lstm_prediction_for_asset` | `ops` | default | 60 | 300 | &mdash; |
| `apps.prediction.tasks_lstm.generate_lstm_predictions_for_date` | `ops` | default | 60 | 300 | &mdash; |
| `apps.prediction.tasks_lstm.train_lstm_models` | `train-lstm` | explicit | 60 | 300 | &mdash; |
| `apps.stock_ledger.tasks.generate_stock_selection_signal_daily` | `ops` | default | 60 | 300 | `generate-stock-selection-signal-daily` |
| `apps.stock_ledger.tasks.mark_stock_positions_daily` | `ops` | default | 60 | 300 | `mark-stock-positions-daily` |

### Tasks overriding the global time limits

| Task | Soft limit | Hard limit |
| --- | --- | --- |
| `apps.analytics.tasks.calculate_indicators_step` | **600** | **660** |
| `apps.analytics.tasks.calculate_signals_step` | **600** | **660** |
| `apps.analytics.tasks.prewarm_dashboard_stocks_cache` | **300** | **330** |
| `apps.backtest.tasks.run_backtest` | **1800** | **2100** |
| `apps.catchup.tasks.catch_up_missed_runs` | **1200** | **1500** |
| `apps.etf_rotation.tasks.check_etf_rotation_feed_health` | **120** | **180** |
| `apps.etf_rotation.tasks.compute_etf_features_daily` | **1800** | **2000** |
| `apps.etf_rotation.tasks.generate_etf_rotation_shadow_signal` | **900** | **1000** |
| `apps.etf_rotation.tasks.generate_etf_rotation_signal_daily` | **900** | **1000** |
| `apps.etf_rotation.tasks.mark_etf_rotation_positions_daily` | **300** | **360** |
| `apps.etf_rotation.tasks.refresh_etf_first_trade_dates` | **900** | **1000** |
| `apps.etf_rotation.tasks.report_etf_rotation_live_track` | **300** | **360** |
| `apps.etf_rotation.tasks.run_etf_rotation_backtest` | **3600** | **3900** |
| `apps.etf_rotation.tasks.sync_etf_benchmark_index` | **300** | **360** |
| `apps.etf_rotation.tasks.sync_etf_daily_by_date` | **300** | **360** |
| `apps.etf_rotation.tasks.sync_etf_daily_recent` | **600** | **660** |
| `apps.etf_rotation.tasks.sync_etf_fund_shares` | **600** | **700** |
| `apps.etf_rotation.tasks.sync_etf_universe` | **900** | **1000** |
| `apps.etf_rotation.tasks.train_etf_rotation_lightgbm` | **3600** | **3900** |
| `apps.etf_rotation.tasks.train_etf_rotation_lstm` | **5400** | **5700** |
| `apps.factors.tasks.calculate_factor_scores_step` | **600** | **660** |
| `apps.factors.tasks.derive_capital_flow_step` | **600** | **660** |
| `apps.factors.tasks.sync_capital_flow_step` | **3000** | **3300** |
| `apps.markets.tasks.refresh_pit_benchmarks_step` | **600** | **660** |
| `apps.markets.tasks.sync_asset_history` | **120** | **150** |
| `apps.markets.tasks.sync_full_market_by_date` | **900** | **1000** |
| `apps.prediction.tasks.generate_predictions_for_date` | **3600** | **3900** |
| `apps.prediction.tasks.reconcile_prediction_coverage` | **1500** | **1800** |
| `apps.prediction.tasks_lightgbm.generate_lightgbm_predictions_for_date` | **3600** | **3900** |

These overrides exist because the global soft limit is short enough to protect the `ops` queue from a stuck sync, while any job that legitimately runs for minutes to hours -- a backtest chunk, a universe refresh, a model retrain -- would be killed by it. Each is declared on the task rather than raised globally, so the default stays tight. The longest pair in the table below is the current ceiling.

