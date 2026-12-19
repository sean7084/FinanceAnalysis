<!--
  GENERATED FILE - DO NOT EDIT BY HAND.
  Regenerate: python manage.py export_documentation_facts
  Source of truth: row counts and date ranges queried from the configured database.
-->

# Data Coverage Metrics

_Generated: 2026-12-18T14:12:00Z_

Table-level coverage for every concrete model in `apps/`. `Assets` is the distinct count of the `asset` foreign key where the table has one. Prose about what each metric *means* and what a gap *implies* lives in `TECHNICAL_GUIDE.md`; this sheet only states the measured facts.

## Table coverage

| Table | Model | Rows | Assets | Date column | Earliest | Latest |
| --- | --- | --- | --- | --- | --- | --- |
| `analytics_alertevent` | `analytics.AlertEvent` | 116 | 1 | created_at | 2026-11-19 | 2026-12-16 |
| `analytics_alertrule` | `analytics.AlertRule` | 9 | 1 | created_at | 2026-10-24 | 2026-12-16 |
| `analytics_screenertemplate` | `analytics.ScreenerTemplate` | 0 | &mdash; | created_at | &mdash; | &mdash; |
| `analytics_signalevent` | `analytics.SignalEvent` | 7,095,669 | 1,886 | timestamp | 2010-01-03 | 2026-12-17 |
| `analytics_technicalindicator` | `analytics.TechnicalIndicator` | 180,815,857 | 3,444 | timestamp | 2010-01-03 | 2026-12-17 |
| `backtest_backtestrun` | `backtest.BacktestRun` | 453 | &mdash; | created_at | 2026-04-16 | 2026-11-30 |
| `backtest_backtesttrade` | `backtest.BacktestTrade` | 347,410 | 1,292 | trade_date | 2018-02-02 | 2026-11-20 |
| `backtest_stockcandidatecrosssection` | `backtest.StockCandidateCrossSection` | 0 | &mdash; | date | &mdash; | &mdash; |
| `catchup_catchuprun` | `catchup.CatchUpRun` | 1,743 | &mdash; | &mdash; | &mdash; | &mdash; |
| `etf_rotation_etfdaily` | `etf_rotation.ETFDaily` | 2,722,009 | &mdash; | date | 2016-01-04 | 2026-12-18 |
| `etf_rotation_etffeaturesnapshot` | `etf_rotation.ETFFeatureSnapshot` | 2,722,009 | &mdash; | date | 2016-01-04 | 2026-12-18 |
| `etf_rotation_etfindexmapping` | `etf_rotation.ETFIndexMapping` | 1,966 | &mdash; | &mdash; | &mdash; | &mdash; |
| `etf_rotation_etfrotationbacktest` | `etf_rotation.ETFRotationBacktest` | 355 | &mdash; | created_at | 2026-10-20 | 2026-11-12 |
| `etf_rotation_etfrotationposition` | `etf_rotation.ETFRotationPosition` | 23 | &mdash; | created_at | 2026-10-25 | 2026-12-18 |
| `etf_rotation_etfrotationpositionmark` | etf_rotation.ETFRotationPositionMark | UNAVAILABLE |  |  |  | relation "etf_rotation_etfrotationpositionmark" does not exist
LINE 1: SELECT CO |
| `etf_rotation_etfrotationsignal` | `etf_rotation.ETFRotationSignal` | 27 | &mdash; | date | 2018-12-28 | 2026-12-18 |
| `etf_rotation_etfrotationsignalrun` | `etf_rotation.ETFRotationSignalRun` | 48 | &mdash; | date | 2026-10-23 | 2026-12-18 |
| `etf_rotation_etfsharedaily` | `etf_rotation.ETFShareDaily` | 854,170 | &mdash; | date | 2015-10-08 | 2026-10-23 |
| `etf_rotation_etfuniverse` | `etf_rotation.ETFUniverse` | 3,011 | &mdash; | created_at | 2026-10-20 | 2026-12-17 |
| `etf_rotation_indexvaluationdaily` | `etf_rotation.IndexValuationDaily` | 74,176 | &mdash; | date | 2004-01-02 | 2026-12-15 |
| `etf_rotation_indexweightsnapshot` | `etf_rotation.IndexWeightSnapshot` | 2,971,264 | &mdash; | trade_date | 2016-01-04 | 2026-09-30 |
| `factors_assetmargindetailsnapshot` | `factors.AssetMarginDetailSnapshot` | 3,773,792 | 2,621 | date | 2010-03-31 | 2026-12-14 |
| `factors_assetmoneyflowsnapshot` | `factors.AssetMoneyFlowSnapshot` | 5,993,534 | 3,445 | date | 2010-01-04 | 2026-12-18 |
| `factors_capitalflowsnapshot` | `factors.CapitalFlowSnapshot` | 5,996,529 | 3,445 | date | 2010-01-04 | 2026-12-18 |
| `factors_factorscore` | `factors.FactorScore` | 2,055,530 | 1,678 | date | 2010-01-04 | 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `factors.FundamentalFactorSnapshot` | 5,926,855 | 1,900 | date | 2010-01-04 | 2026-12-18 |
| `macro_macrosnapshot` | `macro.MacroSnapshot` | 204 | &mdash; | date | 2010-01-01 | 2026-12-01 |
| `macro_marketcontext` | `macro.MarketContext` | 209 | &mdash; | created_at | 2026-04-15 | 2026-12-02 |
| `markets_asset` | `markets.Asset` | 3,552 | &mdash; | &mdash; | &mdash; | &mdash; |
| `markets_assetnamechange` | `markets.AssetNameChange` | 5,349 | 2,909 | created_at | 2026-11-20 | 2026-12-12 |
| `markets_assetstinterval` | `markets.AssetSTInterval` | 920 | 720 | created_at | 2026-11-20 | 2026-12-18 |
| `markets_assetsuspension` | `markets.AssetSuspension` | 144,287 | 941 | trade_date | 2001-01-02 | 2026-12-18 |
| `markets_benchmarkindexdaily` | `markets.BenchmarkIndexDaily` | 11,169 | &mdash; | trade_date | 2010-01-04 | 2026-12-18 |
| `markets_exchangetradingcalendar` | `markets.ExchangeTradingCalendar` | 18,952 | &mdash; | trade_date | 2001-01-01 | 2026-12-18 |
| `markets_indexmembership` | `markets.IndexMembership` | 247,000 | 3,362 | trade_date | 2009-12-31 | 2026-11-30 |
| `markets_market` | `markets.Market` | 5 | &mdash; | &mdash; | &mdash; | &mdash; |
| `markets_ohlcv` | `markets.OHLCV` | 11,098,370 | 3,535 | date | 2008-07-02 | 2026-12-18 |
| `markets_pointintimebenchmarkdaily` | `markets.PointInTimeBenchmarkDaily` | 18,253 | &mdash; | trade_date | 2010-01-04 | 2026-12-18 |
| `prediction_ensembleweightsnapshot` | `prediction.EnsembleWeightSnapshot` | 10 | &mdash; | date | 2020-01-01 | 2026-11-09 |
| `prediction_featureimportancesnapshot` | `prediction.FeatureImportanceSnapshot` | 1,842 | &mdash; | created_at | 2026-04-15 | 2026-12-09 |
| `prediction_lightgbmmodelartifact` | `prediction.LightGBMModelArtifact` | 263 | &mdash; | created_at | 2026-04-15 | 2026-12-09 |
| `prediction_lightgbmprediction` | `prediction.LightGBMPrediction` | 97,882 | 897 | date | 2025-01-14 | 2026-12-18 |
| `prediction_modelversion` | `prediction.ModelVersion` | 123 | &mdash; | created_at | 2026-04-15 | 2026-12-09 |
| `prediction_predictionresult` | `prediction.PredictionResult` | 113,438 | 898 | date | 2025-01-14 | 2026-12-18 |
| `stock_ledger_stockledgerconfig` | `stock_ledger.StockLedgerConfig` | 1 | &mdash; | &mdash; | &mdash; | &mdash; |
| `stock_ledger_stockposition` | `stock_ledger.StockPosition` | 0 | &mdash; | created_at | &mdash; | &mdash; |
| `stock_ledger_stockselectionsignal` | `stock_ledger.StockSelectionSignal` | 2 | &mdash; | date | 2026-12-16 | 2026-12-17 |

## Breakdowns


### `analytics_signalevent` by `signal_type`

| signal_type | Rows | Share | Earliest | Latest |
| --- | --- | --- | --- | --- |
| `BB_BREAKOUT_DOWN` | 325,082 | 4.6% | 2010-01-04 | 2026-12-17 |
| `BB_BREAKOUT_UP` | 397,395 | 5.6% | 2010-01-03 | 2026-12-17 |
| `BB_RSI_OVERBOUGHT` | 216,942 | 3.1% | 2010-01-03 | 2026-12-17 |
| `BB_RSI_OVERSOLD` | 172,798 | 2.4% | 2010-01-12 | 2026-12-17 |
| `BB_SQUEEZE` | 251,157 | 3.5% | 2010-01-05 | 2026-12-17 |
| `DEATH_CROSS` | 180,638 | 2.5% | 2010-01-03 | 2026-12-17 |
| `GOLDEN_CROSS` | 180,412 | 2.5% | 2010-01-03 | 2026-12-17 |
| `HIGH_RS_SCORE` | 370,024 | 5.2% | 2010-01-03 | 2026-12-17 |
| `MA_BEAR_ALIGN` | 1,271,366 | 17.9% | 2010-01-03 | 2026-12-17 |
| `MA_BULL_ALIGN` | 1,148,856 | 16.2% | 2010-01-03 | 2026-12-17 |
| `MOMENTUM_DOWN_5D` | 923,589 | 13.0% | 2010-01-03 | 2026-12-17 |
| `MOMENTUM_UP_5D` | 984,918 | 13.9% | 2010-01-03 | 2026-12-17 |
| `OVERSOLD_COMBINATION` | 52,898 | 0.7% | 2010-01-20 | 2026-12-16 |
| `VOLUME_PRICE_DIVERGENCE` | 209,913 | 3.0% | 2010-01-03 | 2026-12-17 |
| `VOLUME_SPIKE` | 409,681 | 5.8% | 2010-01-03 | 2026-12-17 |

### `analytics_technicalindicator` by `indicator_type`

| indicator_type | Rows | Share | Earliest | Latest |
| --- | --- | --- | --- | --- |
| `ADX` | 6,179,441 | 3.4% | 2010-01-03 | 2026-12-17 |
| `BBANDS` | 6,186,059 | 3.4% | 2010-01-03 | 2026-12-17 |
| `EMA` | 36,884,324 | 20.4% | 2010-01-03 | 2026-12-17 |
| `FIB_RET` | 6,200,745 | 3.4% | 2010-01-03 | 2026-12-17 |
| `MACD` | 6,174,467 | 3.4% | 2010-01-03 | 2026-12-17 |
| `MOM_10D` | 6,193,461 | 3.4% | 2010-01-03 | 2026-12-17 |
| `MOM_20D` | 6,185,245 | 3.4% | 2010-01-03 | 2026-12-17 |
| `MOM_5D` | 6,197,543 | 3.4% | 2010-01-03 | 2026-12-17 |
| `OBV` | 6,200,765 | 3.4% | 2010-01-03 | 2026-12-17 |
| `REALIZED_VOLATILITY_5D` | 6,192,163 | 3.4% | 2010-01-03 | 2026-12-03 |
| `RELATIVE_VOLUME_20D` | 6,180,695 | 3.4% | 2010-01-03 | 2026-12-03 |
| `RELATIVE_VOLUME_5D` | 6,192,975 | 3.4% | 2010-01-03 | 2026-12-03 |
| `RETURN_10D` | 6,188,081 | 3.4% | 2010-01-03 | 2026-12-03 |
| `RETURN_3D` | 6,193,787 | 3.4% | 2010-01-03 | 2026-12-03 |
| `RETURN_5D` | 6,192,163 | 3.4% | 2010-01-03 | 2026-12-03 |
| `RSI` | 6,190,159 | 3.4% | 2010-01-03 | 2026-12-17 |
| `RS_SCORE` | 1,858,101 | 1.0% | 2010-01-03 | 2026-12-17 |
| `SMA` | 43,037,987 | 23.8% | 2010-01-03 | 2026-12-17 |
| `STOCH` | 6,187,696 | 3.4% | 2010-01-03 | 2026-12-17 |

### `backtest_backtestrun` by `status`

| status | Rows | Share | Earliest | Latest |
| --- | --- | --- | --- | --- |
| `COMPLETED` | 453 | 100.0% | 2026-04-16 | 2026-11-30 |

### `markets_asset` by `listing_status`

| listing_status | Rows | Share | Earliest | Latest |
| --- | --- | --- | --- | --- |
| `A` | 3,336 | 93.9% | &mdash; | &mdash; |
| `D` | 215 | 6.1% | &mdash; | &mdash; |
| `L` | 1 | 0.0% | &mdash; | &mdash; |

### `markets_indexmembership` by `index_code`

| index_code | Rows | Share | Earliest | Latest |
| --- | --- | --- | --- | --- |
| `000852.SH` | 145,000 | 58.7% | 2014-10-31 | 2026-10-30 |
| `000905.SH` | 102,000 | 41.3% | 2009-12-31 | 2026-11-30 |

### `prediction_modelversion` by `model_type`

| model_type | Rows | Share | Earliest | Latest |
| --- | --- | --- | --- | --- |
| `ENSEMBLE` | 14 | 11.4% | 2026-04-15 | 2026-11-10 |
| `ETF_ENSEMBLE` | 3 | 2.4% | 2026-10-20 | 2026-11-06 |
| `ETF_LIGHTGBM` | 5 | 4.1% | 2026-10-20 | 2026-11-06 |
| `ETF_LSTM` | 39 | 31.7% | 2026-10-20 | 2026-11-06 |
| `LIGHTGBM` | 54 | 43.9% | 2026-04-15 | 2026-12-09 |
| `LSTM` | 8 | 6.5% | 2026-04-18 | 2026-11-05 |

## Field-level non-null coverage

Restricted to the tables whose individual columns feed model features. A low non-null count with a short span usually means an upstream provider floor or blackout rather than a bug; see `docs/how-to/runbook-provider-blackout.md`.

| Table | Field | Non-null rows | Min | Max | Non-null range |
| --- | --- | --- | --- | --- | --- |
| `factors_fundamentalfactorsnapshot` | `pe` | 5,204,517 | 0.3864 | 30364.0753 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `pe_ttm` | 5,001,954 | 0.3389 | 661439.6060 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `pb` | 5,761,587 | 0.0226 | 45723.5682 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `total_share` | 5,789,937 | 4000.0000 | 35640625.7089 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `float_share` | 5,789,937 | 605.5189 | 31924421.0777 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `free_share` | 5,788,738 | 33.5694 | 5564157.9186 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `total_mv` | 5,789,937 | 36211.1282 | 326737047.7800 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `circ_mv` | 5,789,937 | 14860.0000 | 326737047.7800 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `roe` | 5,812,269 | -0.999900 | 0.999900 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_fundamentalfactorsnapshot` | `roe_qoq` | 5,805,049 | -1.855400 | 1.892900 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_capitalflowsnapshot` | `main_force_net_5d` | 5,987,575 | -2160582.7500 | 1195457.1800 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_capitalflowsnapshot` | `margin_balance_change_5d` | 3,703,679 | -15711445144.0000 | 8996340592.0000 | 2010-04-08 &rarr; 2026-12-14 |
| `factors_factorscore` | `pe_percentile_score` | 1,890,670 | 0.000000 | 0.997925 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `pe_ttm_percentile_score` | 1,823,274 | 0.000000 | 0.997895 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `pb_percentile_score` | 2,005,523 | 0.000000 | 0.997992 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `roe_trend_score` | 2,029,509 | 0.000000 | 1.000000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `main_force_flow_score` | 2,054,127 | 0.002000 | 1.000000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `margin_flow_score` | 1,307,447 | 0.002008 | 1.000000 | 2011-12-12 &rarr; 2026-12-01 |
| `factors_factorscore` | `technical_reversal_score` | 2,055,530 | 0.000000 | 1.000000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `fundamental_score` | 2,055,530 | 0.000000 | 1.000000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `capital_flow_score` | 2,055,530 | 0.002000 | 1.000000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `technical_score` | 2,055,530 | 0.000000 | 1.000000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `financial_weight` | 2,055,530 | 0.4000 | 0.4000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `flow_weight` | 2,055,530 | 0.3000 | 0.3000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `technical_weight` | 2,055,530 | 0.3000 | 0.3000 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `composite_score` | 2,055,530 | 0.002405 | 0.985900 | 2010-01-04 &rarr; 2026-12-18 |
| `factors_factorscore` | `bottom_probability_score` | 2,055,530 | 0.002405 | 0.985900 | 2010-01-04 &rarr; 2026-12-18 |
| `macro_macrosnapshot` | `fxcm_usdollar` | 192 | 93.5300 | 134.0950 | 2011-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cny_usd` | 204 | 0.1363 | 0.1656 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cn6m_yield` | 204 | 1.0065 | 4.1864 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cn1y_yield` | 204 | 1.0693 | 4.2251 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cn3y_yield` | 204 | 1.1694 | 4.4538 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cn5y_yield` | 204 | 1.3075 | 4.5068 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cn7y_yield` | 204 | 1.3833 | 4.6111 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cn10y_yield` | 204 | 1.5626 | 4.6018 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `cn30y_yield` | 204 | 1.8270 | 5.1435 | 2010-01-01 &rarr; 2026-12-01 |
| `macro_macrosnapshot` | `pmi_manufacturing` | 203 | 35.700 | 55.800 | 2010-01-01 &rarr; 2026-11-01 |
| `macro_macrosnapshot` | `pmi_non_manufacturing` | 203 | 29.600 | 59.200 | 2010-01-01 &rarr; 2026-11-01 |
| `macro_macrosnapshot` | `cpi_yoy` | 202 | -0.800 | 6.500 | 2010-01-01 &rarr; 2026-10-01 |
| `macro_macrosnapshot` | `ppi_yoy` | 202 | -5.950 | 13.500 | 2010-01-01 &rarr; 2026-10-01 |
