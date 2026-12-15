import csv
import json
import random
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from time import perf_counter
import time

import pandas as pd
import tushare as ts
from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections
from django.db.models import Max, Q
from django.db.utils import InterfaceError, OperationalError
from django.utils import timezone

from apps.analytics.management.commands.backfill_technical_indicators import (
    Command as TechnicalIndicatorBackfillCommand,
    EMA_PERIODS as BACKFILL_TECHNICAL_EMA_PERIODS,
    SMA_PERIODS as BACKFILL_TECHNICAL_SMA_PERIODS,
)
from apps.analytics.indicator_params import canonical_param_key
from apps.analytics.indicator_warmup import technical_indicator_variant_warmup_lookback
from apps.analytics.models import TechnicalIndicator
from apps.core.date_floor import get_historical_data_floor, session_midnight
from apps.core.db_scans import iter_windowed, windowed_rows
from apps.factors.fundamental_materialization import (
    iter_date_windows,
    materialize_fundamental_snapshot_rows,
    normalize_daily_basic_frame,
    normalize_fina_indicator_frame,
)
from apps.factors.models import (
    AssetMarginDetailSnapshot,
    AssetMoneyFlowSnapshot,
    CapitalFlowSnapshot,
    FactorScore,
    FundamentalFactorSnapshot,
)
from apps.macro.models import MacroSnapshot, MarketContext
from apps.markets.benchmarking import (
    PIT_BENCHMARK_CODE,
    PIT_BENCHMARK_NAME,
    pit_membership_coverage_gaps,
    point_in_time_union_asset_ids_by_dates,
    required_pit_index_codes_for_date,
)
from apps.markets.models import (
    Asset,
    AssetSuspension,
    BenchmarkIndexDaily,
    ExchangeTradingCalendar,
    IndexMembership,
    OHLCV,
    PointInTimeBenchmarkDaily,
)
from apps.etf_rotation import valuation_qc
from apps.etf_rotation.models import IndexValuationDaily


#: Distinct from ``None``, which is a real answer ("the factor table is empty"). Lets the
#: pipeline watermark be computed once per run instead of once per asset.
_UNSET = object()

DEFAULT_TECHNICAL_INDICATORS = (
    'ADX',
    'BBANDS',
    'EMA',
    'FIB_RET',
    'MACD',
    'REALIZED_VOLATILITY_5D',
    'RELATIVE_VOLUME_20D',
    'RELATIVE_VOLUME_5D',
    'MOM_10D',
    'MOM_20D',
    'MOM_5D',
    'OBV',
    'RETURN_10D',
    'RETURN_3D',
    'RETURN_5D',
    'RSI',
    'RS_SCORE',
    'SMA',
    'STOCH',
)
DEFAULT_CROSS_SECTION_AUDIT_DATES = (
    '2024-09-20',
    '2024-09-23',
    '2025-01-02',
    '2025-12-31',
)
DAILY_COVERAGE_REQUIRED_FAMILIES = (
    'rs_score',
    'factor_score',
    'fundamental_snapshot',
    'capital_flow_snapshot',
)
DAILY_COVERAGE_FIELDS = (
    'ohlcv',
    'rs_score',
    'factor_score',
    'fundamental_snapshot',
    'capital_flow_snapshot',
    'pe',
    'pe_ttm',
    'pb',
    'roe',
    'roe_qoq',
    'main_force_net_5d',
    'margin_balance_change_5d',
    'pe_ttm_percentile_score',
    'pb_percentile_score',
    'composite_score',
)
SECTION_ONE_LIMITATIONS = (
    'MacroSnapshot does not yet store per-field release/available dates, so macro as-of validation is still a recency check rather than a publication-date audit.',
    'Any suspend_d-covered date is excluded from OHLCV continuity expectations; only full-day suspension overlaps with OHLCV are surfaced as dedicated lifecycle warnings.',
    'No dedicated stored z-score/quantile cross-sectional feature surface exists yet, so section-one cross-sectional audits cover RS_SCORE and stored factor/composite ranks only.',
    'TechnicalIndicator rows do not expose full intermediate state, so the default validator checks stored historical completeness for configured indicator variants and uses an optional sampled OHLCV replay audit for direct formula reconciliation.',
)
REPORT_DESCRIPTIONS = {
    'index_membership_history_gaps.csv': 'Required CSI 500 membership coverage gaps on PIT trading dates.',
    'index_membership_monthly_blanks.csv': 'Warning months where required CSI 500 membership snapshots are completely blank in the required portion of the month.',
    'benchmark_index_daily_gaps.csv': 'Missing official benchmark daily rows on PIT-required trading dates.',
    'pit_benchmark_daily_gaps.csv': 'Missing PIT benchmark daily rows on PIT-required trading dates.',
    'macro_snapshot_gaps.csv': 'Missing or NULL macro snapshot and market-context rows relative to required trade-date context rows.',
    'etf_index_valuation_quality.csv': 'IndexValuationDaily quality rules (#66): PE/PB null rate, per-index date gaps, index coverage against the mapped universe, and staleness.',
    'factor_score_gaps.csv': 'Missing FactorScore rows relative to existing OHLCV-backed asset dates.',
    'ohlcv_continuity_gaps.csv': 'Missing OHLCV on official exchange open days after listing and before delisting, excluding suspend_d-covered dates.',
    'fundamental_snapshot_continuity_gaps.csv': 'Missing or NULL PE/PE_TTM/PB/ROE/ROE_QOQ windows relative to OHLCV-backed baseline dates.',
    'capital_flow_snapshot_continuity_gaps.csv': 'Missing or NULL Main Force Net 5D / Margin Balance Change 5D windows relative to OHLCV-backed baseline dates, including source-derived gap_reason labels.',
    'technical_indicator_snapshot_continuity_gaps.csv': 'Missing configured TechnicalIndicator variants on OHLCV-backed dates plus stored bounded-value anomalies for indicators like RSI, STOCH, ADX, and RS_SCORE.',
    'ohlcv_excused_gaps.csv': 'Missing OHLCV dates excluded from continuity expectations because they fall before list_date, on or after delist_date, or on suspend_d-covered dates.',
    'ohlcv_price_anomalies.csv': 'Per-row OHLCV price and volume anomaly checks.',
    'asset_lifecycle_issues.csv': 'Asset lifecycle checks for list_date, delist_date, exchange calendar coverage, and suspension overlaps.',
    'feature_source_asof_issues.csv': 'Feature-source as-of alignment issues such as future financial announcement references.',
    'fundamental_reconciliation_audit.csv': 'Sampled second-layer audit that recomputes stored fundamental values from upstream TuShare daily_basic and fina_indicator rows.',
    'technical_indicator_reconciliation_audit.csv': 'Sampled second-layer audit that recomputes stored TechnicalIndicator values from historical OHLCV using the same formulas as the backfill command.',
    'effective_universe_daily_coverage.csv': 'Daily PIT effective-universe coverage counts by feature family.',
    'cross_section_metric_audit.csv': 'Sample-date cross-sectional audit of participants and distributions against effective_universe(date).',
    'cross_section_metric_participants.csv': 'Participant lists for sampled cross-sectional metrics.',
    'official_trading_calendar.csv': 'Official exchange open-day calendar sourced from trade_cal.',
    'summary.csv': 'Issue counts aggregated by issue_type and severity.',
    'missing_by_table.csv': 'Issue counts aggregated by owning table.',
    'missing_fields.csv': 'Issue counts aggregated by table, field, issue_type, and severity.',
    'null_reason_buckets.csv': 'Null/default buckets grouped by table, field, and inferred reason.',
    'metadata.json': 'Run metadata, limitations, and report descriptions.',
}
INDEX_CODE_LABELS = {
    '000905.SH': 'CSI 500',
    'H00905.CSI': 'CSI 500 Total Return',
}
# Total-return alpha benchmarks (ETF rotation) consumed as a daily series but defining no
# membership universe. They stay out of required_pit_index_codes_for_date() because that set
# also drives the IndexMembership checks and TuShare publishes no weights for these codes, so
# requiring it there would report a critical gap that can never be closed. They are required for
# benchmark-daily coverage instead, from the moment ingestion writes their first row, so a
# half-synced benchmark surfaces as a backfill gap rather than going unchecked.
# Sync list: apps/markets/tasks.py DEFAULT_INDEX_CODES.
ALPHA_BENCHMARK_INDEX_CODES = ('H00905.CSI',)
USABLE_ASSET_CLIFF_DROP_RATIO = 0.2
FACTOR_SCORE_FIELDS = (
    'pe_ttm_percentile_score',
    'pb_percentile_score',
    'roe_trend_score',
    'main_force_flow_score',
    'margin_flow_score',
    'technical_reversal_score',
    'fundamental_score',
    'capital_flow_score',
    'technical_score',
    'composite_score',
    'bottom_probability_score',
)
FACTOR_NEUTRAL_DEFAULT_FIELDS = (
    'technical_score',
    'technical_reversal_score',
    'fundamental_score',
    'capital_flow_score',
    'roe_trend_score',
)
FUNDAMENTAL_FIELDS = ('pe', 'pe_ttm', 'pb', 'total_share', 'float_share', 'free_share', 'total_mv', 'circ_mv', 'roe', 'roe_qoq')
FUNDAMENTAL_CONTINUITY_FIELDS = ('pe', 'pe_ttm', 'pb', 'roe', 'roe_qoq')
CAPITAL_FLOW_FIELDS = ('main_force_net_5d', 'margin_balance_change_5d')

#: Assets per bulk prefetch in the per-asset validation phase, unless
#: ``settings.DQ_PREFETCH_CHUNK_ASSETS`` overrides it.
#:
#: Sized from the widest prefetched read, not from a guess: ``TechnicalIndicator`` rows come
#: as assets x sessions x indicator variants, and holding that for the whole effective
#: universe at once is the failure mode ``apps/prediction/tasks_lightgbm.py:_query_frame``
#: records at 22.9 GB peak RSS. A quarter of the universe keeps one chunk's row sets in tens
#: of megabytes while still cutting ~10 queries per asset down to 8 per chunk.
#:
#: It is a default rather than a constant because the measurement says the trade-off moves
#: with the window: at six months the chunked read cut the per-asset phase 149.0 s -> 34.1 s,
#: while at two years the same chunk size made it *slower* (106.8 s -> 239.2 s) even though
#: total wall time fell. Retention, not round trips, is what scales with the window, so the
#: knob has to be tunable by a run rather than by a commit.
DEFAULT_PREFETCH_CHUNK_ASSETS = 25

#: Sessions at which ``DEFAULT_PREFETCH_CHUNK_ASSETS`` was chosen.
#:
#: The prefetch trades round trips for retention: a chunk holds its assets' rows for
#: every session in the window and across every requested indicator variant, so retained
#: volume is assets x sessions x variants. At a six-month window (~120 sessions,
#: ~57k rows per chunk) that trade is strongly favourable: the per-asset phase went
#: 149.0 s -> 34.1 s. At two years (~490 sessions) it is mildly unfavourable -- 107.5 s
#: of old code against 134.5 s of chunked code, measured in isolation with byte-identical
#: output, and the earlier 106.8 -> 239.2 pair quoted here was contaminated by other
#: database jobs sharing the link at the time.
#:
#: So the chunk shrinks as the window grows, which keeps retention per chunk roughly flat.
#:
#: Measured, retention is NOT where the two-year penalty comes from. On an isolated adjacent
#: trio over 2024-11-13 .. 2026-11-12, output byte-identical in all three runs and nothing
#: else on the link: old code 107.5 s, fixed chunk of 25 134.5 s, adaptive chunk of 6
#: 130.7 s. Sizing recovered about 4 s of a ~27 s penalty, so it is a minor term.
#:
#: Over-fetch was the next candidate and it is also refuted: joined against each asset's
#: own first/last OHLCV date inside the window, the tables this prefetch reads are
#: 0.0% outside that span (median asset occupies 99% of a 729-day window), so bounding the
#: bulk read per asset would save nothing. That check ran over all 1,780 assets; the gate
#: iterates the 687 in the point-in-time union, which is a weaker population than claimed.
#:
#: Attributed 2026-11-12 by replaying three SELECT shapes over the same rows -- one query
#: per asset (old), one bulk query per chunk (shipped), and the bulk query with the raw
#: ``timestamp`` column dropped -- over 2024-11-13 .. 2026-11-12 on the 687-asset union:
#: 8,994,707 identical rows in all three, 58.4 s / 66.4 s / 61.0 s. The bulk read's own
#: penalty is +8.0 s and 5.4 s of it is that single column, which the callers never needed:
#: ``_write_technical_indicator_continuity_gaps`` reads only ``timestamp__date``. Row
#: materialisation per extra column, at ~0.6 us/row, is the term that scales with the
#: window -- not retention, not round trips, not date span. Confirmed end to end: an
#: isolated old-vs-new two-year A/B afterwards measured `per_asset_scans` 105.05 s vs
#: 115.67 s, so the penalty went from ~+23 s to ~+10.6 s -- a recovery of ~12.6 s against
#: a 5.4 s prediction, i.e. the column cost more in the real phase than in the replay,
#: most plausibly because 9.0 M fewer parsed datetimes also lowers allocation pressure for
#: everything else in the loop. That mechanism is inferred, not measured.
#:
#: The residual +10.6 s IS in the reads, and the replay that said otherwise was wrong.
#: Isolated SELECT shapes put the bulk prefetch at 67.18 s against 74.03 s for the per-asset
#: queries it replaced -- a saving that does not exist in the real run. The replay has no
#: ReportWriter, no validators and no competing phase: the prefetch front-loads ~9.0 M row
#: fetches and then leaves the link idle during the Python work that follows, while per-asset
#: queries interleave I/O with computation and hide their latency inside it.
#:
#: In-process sub-timers (`per_asset_prefetch` / `per_asset_loop_body`), two adjacent cold
#: passes at this window: prefetch 77.2 s and 86.6 s, loop body 39.1 s and 40.7 s. The I/O term
#: is the unstable one (spread 9.4 s against 1.6 s), which is also why single-run A/B pairs of
#: this phase disagreed by more than the effect they were measuring. Subtracting a stable
#: ~40 s body from the old code's 105.1-107.5 s puts its per-asset queries near 64-66 s, so
#: the bulk read costs roughly 13-21 s MORE at two years. Caveat that travels with that
#: number: unchanged phases swing up to 10x between sessions here -- `universe_and_audit_writes`
#: measured 7.4 s in the earlier pair and 77.8-83.5 s in these runs -- so 64-66 s is arithmetic
#: across conditions, not a measurement. The in-run split is the measurement.
#:
#: Consequence for anyone reading this before changing the layout: disabling bulk prefetch above
#: some session count is what the numbers support, but the per-asset read path was deleted by
#: this rewrite, so it is not a config flip -- it needs that path restored and proven equal
#: again, with a threshold carrying evidence at both ends.
#:
#: Timing caveat for anyone re-running this comparison: `default_bucket_scans` is code both
#: sides share, and it has been observed at 206.7, 217.3, 326.6 and 387.3 s across four
#: runs. That spread is bigger than the whole effect above, so total wall time cannot carry
#: a claim about this change -- only `per_asset_scans`, and only between adjacent runs.
PREFETCH_CHUNK_REFERENCE_SESSIONS = 120

#: Floor for the adaptive size. Below this the round-trip saving collapses: the chunk
#: exists to amortise 8 queries across a set of assets, and a chunk of 1 is the old
#: per-asset pattern with the prefetch's memory cost on top.
PREFETCH_CHUNK_MIN_ASSETS = 4


def _chunked(items, size):
    """Contiguous slices of ``items``, ``size`` at a time."""
    for start in range(0, len(items), size):
        yield items[start:start + size]
FUNDAMENTAL_RECONCILIATION_FINA_LOOKBACK_DAYS = 400
SNAPSHOT_ROW_FIELD = 'snapshot_row'
MACRO_FIELDS = (
    'fxcm_usdollar',
    'cny_usd',
    'cn6m_yield',
    'cn1y_yield',
    'cn3y_yield',
    'cn5y_yield',
    'cn7y_yield',
    'cn10y_yield',
    'cn30y_yield',
    'pmi_manufacturing',
    'pmi_non_manufacturing',
    'cpi_yoy',
    'ppi_yoy',
)
#: Fields whose documented history starts later than the snapshot table. ``fxcm_usdollar``
#: has no integrated source before 2011 — probed 2026-12-08, TuShare and the AkShare
#: fallback both return nothing for 2010 — so its NULLs there are expected, not gaps.
#: The per-date warning scan starts at this floor; nothing after it is excused.
MACRO_FIELD_HISTORY_STARTS = {'fxcm_usdollar': date(2011, 1, 1)}
EXPECTED_FIELD_NULL_ISSUE_TYPE = 'expected_field_null'
#: How many of the newest snapshots a column must be NULL on before it is an outage
#: rather than a per-date gap. Two would trip on one skipped fetch; three is a trend.
MACRO_OUTAGE_CONSECUTIVE_MONTHS = 3
SUSPICIOUS_FIELD_NULL_ISSUE_TYPE = 'suspicious_field_null'
FUNDAMENTAL_RECONCILIATION_FIELDNAMES = [
    'metric_family', 'metric_name', 'rule_name', 'report_scope', 'audit_status',
    'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name', 'date',
    'stored_daily_basic_trade_date', 'recomputed_daily_basic_trade_date',
    'stored_fina_indicator_ann_date', 'recomputed_fina_indicator_ann_date',
    'stored_fina_indicator_end_date', 'recomputed_fina_indicator_end_date',
    'mismatch_fields',
    'stored_pe', 'recomputed_pe',
    'stored_pe_ttm', 'recomputed_pe_ttm',
    'stored_pb', 'recomputed_pb',
    'stored_total_share', 'recomputed_total_share',
    'stored_float_share', 'recomputed_float_share',
    'stored_free_share', 'recomputed_free_share',
    'stored_total_mv', 'recomputed_total_mv',
    'stored_circ_mv', 'recomputed_circ_mv',
    'stored_roe', 'recomputed_roe',
    'stored_roe_qoq', 'recomputed_roe_qoq',
    'details',
]
TECHNICAL_INDICATOR_RECONCILIATION_FIELDNAMES = [
    'metric_family', 'metric_name', 'rule_name', 'report_scope', 'audit_status',
    'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name', 'date',
    'indicator_type', 'parameters', 'stored_value', 'recomputed_value', 'details',
]
TECHNICAL_INDICATOR_EXPECTED_PARAMETERS = {
    'ADX': ({'timeperiod': 14},),
    'BBANDS': ({'timeperiod': 20, 'nbdevup': 2, 'nbdevdn': 2},),
    'EMA': tuple({'timeperiod': period} for period in BACKFILL_TECHNICAL_EMA_PERIODS),
    'FIB_RET': ({'lookback_days': 60},),
    'MACD': ({'fastperiod': 12, 'slowperiod': 26, 'signalperiod': 9},),
    'MOM_10D': ({'n_days': 10},),
    'MOM_20D': ({'n_days': 20},),
    'MOM_5D': ({'n_days': 5},),
    'OBV': ({},),
    'REALIZED_VOLATILITY_5D': ({'window': 5},),
    'RELATIVE_VOLUME_20D': ({'n_days': 20},),
    'RELATIVE_VOLUME_5D': ({'n_days': 5},),
    'RETURN_10D': ({'n_days': 10},),
    'RETURN_3D': ({'n_days': 3},),
    'RETURN_5D': ({'n_days': 5},),
    'RSI': ({'timeperiod': 14},),
    'RS_SCORE': ({},),
    'SMA': tuple({'timeperiod': period} for period in BACKFILL_TECHNICAL_SMA_PERIODS),
    'STOCH': ({'fastk_period': 14, 'slowk_period': 3, 'slowd_period': 3},),
}
TECHNICAL_INDICATOR_BOUNDED_RANGES = {
    'ADX': (Decimal('0'), Decimal('100')),
    'RSI': (Decimal('0'), Decimal('100')),
    'RS_SCORE': (Decimal('0'), Decimal('1')),
    'STOCH': (Decimal('0'), Decimal('100')),
}


def _cell(value):
    if value is None:
        return ''
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return value


class ReportWriter:
    def __init__(self, output_dir, max_detail_rows, selected_reports=None):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.max_detail_rows = max(0, int(max_detail_rows or 0))
        self.selected_reports = set(selected_reports or []) or None
        self.detail_rows_written = 0
        self.detail_rows_dropped = 0
        self.handles = []
        self.writers = {}
        self.specs = {}
        self._open_writers()

    def _is_selected(self, name):
        return self.selected_reports is None or name in self.selected_reports

    def _open_writers(self):
        dependency_gap_fieldnames = [
            'metric_family', 'metric_name', 'rule_name', 'report_scope',
            'issue_type', 'severity', 'required_table', 'field', 'asset_id', 'asset_symbol',
            'asset_ts_code', 'asset_name', 'date', 'details',
        ]
        self.specs = {
            'index_membership_history_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'severity', 'index_code', 'index_name', 'expected_start', 'expected_end',
                'expected_trade_dates_count', 'gap_start', 'gap_end', 'gap_missing_count', 'details',
            ],
            'index_membership_monthly_blanks': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'severity', 'index_code', 'index_name', 'calendar_month', 'first_expected_trade_date',
                'last_expected_trade_date', 'expected_trade_dates_count', 'actual_snapshot_count', 'details',
            ],
            'benchmark_index_daily_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'severity', 'index_code', 'index_name', 'expected_start', 'expected_end',
                'expected_trade_dates_count', 'gap_start', 'gap_end', 'gap_missing_count', 'details',
            ],
            'pit_benchmark_daily_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'severity', 'benchmark_code', 'benchmark_name', 'expected_start', 'expected_end',
                'expected_trade_dates_count', 'gap_start', 'gap_end', 'gap_missing_count', 'details',
            ],
            'macro_snapshot_gaps': dependency_gap_fieldnames,
            'etf_index_valuation_quality': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'issue_type', 'severity', 'index_code', 'field', 'date', 'value',
                'expected', 'details',
            ],
            'factor_score_gaps': dependency_gap_fieldnames,
            'ohlcv_continuity_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name', 'list_date', 'delist_date',
                'expected_start', 'expected_end', 'first_observed_date', 'last_observed_date',
                'expected_count', 'actual_count', 'missing_count', 'missing_pct', 'gap_start',
                'gap_end', 'gap_missing_count',
            ],
            'fundamental_snapshot_continuity_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'table', 'field', 'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name',
                'list_date', 'delist_date', 'expected_start', 'expected_end', 'first_non_null_date', 'last_non_null_date',
                'expected_count', 'actual_count', 'snapshot_row_count', 'missing_count', 'missing_pct',
                'gap_start', 'gap_end', 'gap_missing_count',
            ],
            'capital_flow_snapshot_continuity_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'table', 'field', 'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name',
                'list_date', 'delist_date', 'expected_start', 'expected_end', 'first_non_null_date', 'last_non_null_date',
                'expected_count', 'actual_count', 'snapshot_row_count', 'missing_count', 'missing_pct',
                'gap_start', 'gap_end', 'gap_missing_count', 'gap_reason',
            ],
            'technical_indicator_snapshot_continuity_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'table', 'field', 'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name',
                'parameters', 'issue_type', 'severity', 'list_date', 'delist_date',
                'expected_start', 'expected_end', 'first_non_null_date', 'last_non_null_date',
                'expected_count', 'actual_count', 'snapshot_row_count', 'missing_count', 'missing_pct',
                'gap_start', 'gap_end', 'gap_missing_count', 'date', 'value',
                'expected_min_value', 'expected_max_value', 'details',
            ],
            'ohlcv_excused_gaps': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name', 'list_date', 'delist_date',
                'exclusion_cause', 'window_start', 'window_end', 'excluded_count',
                'full_day_excluded_count', 'timed_excluded_count', 'details',
            ],
            'ohlcv_price_anomalies': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'issue_type', 'severity', 'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name',
                'date', 'field', 'open', 'high', 'low', 'close', 'adj_close', 'volume', 'amount', 'details',
            ],
            'asset_lifecycle_issues': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'issue_type', 'severity', 'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name',
                'listing_status', 'list_date', 'delist_date', 'field_name', 'first_observed_date', 'last_observed_date', 'details',
            ],
            'feature_source_asof_issues': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'issue_type', 'severity', 'table', 'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name',
                'date', 'source_field', 'source_date', 'details',
            ],
            'effective_universe_daily_coverage': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'date', 'effective_universe_count', 'feature_non_null_count', 'usable_asset_count', 'dropped_asset_count',
                'ohlcv_count', 'rs_score_count', 'factor_score_count',
                'fundamental_snapshot_count', 'capital_flow_snapshot_count', 'pe_non_null_count', 'pe_ttm_non_null_count', 'pb_non_null_count',
                'roe_non_null_count', 'roe_qoq_non_null_count', 'main_force_net_5d_non_null_count',
                'margin_balance_change_5d_non_null_count', 'pe_ttm_percentile_score_count', 'pb_percentile_score_count',
                'composite_score_count', 'missing_by_feature', 'coverage_status', 'red_flags',
            ],
            'cross_section_metric_audit': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'date', 'feature_name', 'effective_universe_count', 'participant_count', 'missing_from_universe_count',
                'unexpected_outside_universe_count', 'min_value', 'p10', 'p25', 'p50', 'p75', 'p90', 'max_value',
                'bucket_0_20', 'bucket_20_40', 'bucket_40_60', 'bucket_60_80', 'bucket_80_100',
                'coverage_status', 'details',
            ],
            'cross_section_metric_participants': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'date', 'feature_name', 'asset_id', 'asset_symbol', 'asset_ts_code', 'asset_name',
                'in_effective_universe', 'value',
            ],
            'official_trading_calendar': [
                'metric_family', 'metric_name', 'rule_name', 'report_scope',
                'exchange_code', 'trade_date', 'is_open', 'calendar_gap_days',
            ],
        }
        for name, fieldnames in self.specs.items():
            if not self._is_selected(name):
                continue
            handle = (self.output_dir / f'{name}.csv').open('w', newline='', encoding='utf-8')
            writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction='ignore')
            writer.writeheader()
            self.handles.append(handle)
            self.writers[name] = writer

    def fieldnames_for(self, name):
        return self.specs[name]

    def write_detail(self, name, row):
        if name not in self.writers:
            return
        if self.max_detail_rows and self.detail_rows_written >= self.max_detail_rows:
            self.detail_rows_dropped += 1
            return
        self.writers[name].writerow({key: _cell(value) for key, value in row.items()})
        self.detail_rows_written += 1

    def write_csv(self, name, fieldnames, rows):
        if not self._is_selected(name):
            return
        path = self.output_dir / f'{name}.csv'
        with path.open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction='ignore')
            writer.writeheader()
            for row in rows:
                writer.writerow({field: _cell(row.get(field)) for field in fieldnames})

    def write_json(self, name, payload):
        path = self.output_dir / f'{name}.json'
        with path.open('w', encoding='utf-8') as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False, sort_keys=True, default=str)

    def close(self):
        for handle in self.handles:
            handle.close()


class Command(BaseCommand):
    help = 'Validate historical data quality and write actionable reports under reports/ without mutating model data.'

    DATABASE_OPERATION_RETRIES = 8
    DATABASE_OPERATION_RETRY_DELAY_SECONDS = 5.0

    def add_arguments(self, parser):
        parser.add_argument('--start-date', default=get_historical_data_floor().isoformat())
        parser.add_argument('--end-date', default=timezone.localdate().isoformat())
        parser.add_argument('--symbols', default='', help='Comma-separated symbols or TuShare ts_codes. Default validates active assets.')
        parser.add_argument('--include-delisted', action='store_true')
        parser.add_argument('--effective-universe-only', action='store_true', help='Restrict validation to assets/dates present in the PIT effective universe during the requested window.')
        parser.add_argument('--output-dir', default='')
        parser.add_argument('--technical-indicators', default=','.join(DEFAULT_TECHNICAL_INDICATORS))
        parser.add_argument('--cross-section-audit-dates', default=','.join(DEFAULT_CROSS_SECTION_AUDIT_DATES), help='Comma-separated trading dates to audit RS_SCORE/factor/composite cross-sectional participants against effective_universe(date).')
        parser.add_argument('--macro-max-age-days', type=int, default=45)
        parser.add_argument('--max-detail-rows', type=int, default=0, help='0 means write all affected asset/date rows.')
        parser.add_argument('--only-report', default='', help='Comma-separated report filenames to write, for example ohlcv_continuity_gaps.csv.')
        parser.add_argument('--fundamental-reconciliation-sample-size', type=int, default=0, help='0 disables second-layer upstream reconciliation. Positive values sample stored FundamentalFactorSnapshot rows and recompute them from TuShare daily_basic/fina_indicator.')
        parser.add_argument('--fundamental-reconciliation-seed', type=int, default=17, help='Deterministic seed for sampled fundamental reconciliation rows when the sample size is positive.')
        parser.add_argument('--technical-indicator-reconciliation-sample-size', type=int, default=0, help='0 disables sampled TechnicalIndicator replay. Positive values sample stored TechnicalIndicator rows and recompute them from OHLCV using the backfill formulas.')
        parser.add_argument('--technical-indicator-reconciliation-seed', type=int, default=29, help='Deterministic seed for sampled TechnicalIndicator replay rows when the sample size is positive.')
        parser.add_argument('--alert', action='store_true', help='Email a summary when critical data-quality issues are found.')
        parser.add_argument('--alert-recipients', default='', help='Comma-separated alert recipients. Falls back to settings.')
        parser.add_argument('--fail-on-critical', action='store_true')
        parser.add_argument(
            '--verify-report',
            metavar='DIR',
            default='',
            help='Judge an existing report directory for completeness instead of scanning: '
                 'exit non-zero when metadata.json is absent or when the run covered nothing. '
                 'Performs no queries.',
        )

    def _run_with_database_retry(self, operation, *, action):
        last_error = None
        for attempt in range(self.DATABASE_OPERATION_RETRIES):
            try:
                return operation()
            except (OperationalError, InterfaceError) as exc:
                last_error = exc
                connections.close_all()
                if attempt + 1 >= self.DATABASE_OPERATION_RETRIES:
                    raise
                delay_seconds = self.DATABASE_OPERATION_RETRY_DELAY_SECONDS * (attempt + 1)
                self.stderr.write(
                    f'Database operation failed during {action}: {exc}. '
                    f'Retrying in {delay_seconds:.1f}s '
                    f'({attempt + 1}/{self.DATABASE_OPERATION_RETRIES - 1}).'
                )
                time.sleep(delay_seconds)
        if last_error is not None:
            raise last_error

    def handle(self, *args, **options):
        run_started_at = timezone.now()
        run_started_perf = perf_counter()

        verify_dir = options.get('verify_report')
        if verify_dir:
            self._verify_report_completeness(Path(verify_dir))
            return

        floor_date = get_historical_data_floor()
        start_date = max(self._parse_date(options['start_date'], 'start-date'), floor_date)
        end_date = self._parse_date(options['end_date'], 'end-date')
        if end_date < start_date:
            raise CommandError('end-date must be on or after start-date.')

        technical_indicators = tuple(dict.fromkeys(
            item.strip().upper() for item in str(options['technical_indicators'] or '').split(',') if item.strip()
        ))
        if not technical_indicators:
            raise CommandError('technical-indicators must include at least one indicator type.')
        default_bucket_technical_indicators = technical_indicators

        output_dir = options['output_dir'] or self._default_output_dir()
        writer = ReportWriter(
            output_dir,
            options['max_detail_rows'],
            selected_reports=self._parse_selected_reports(options.get('only_report')),
        )
        counters = Counter()
        table_counters = Counter()
        field_counters = Counter()
        reason_counters = Counter()
        # Where the wall clock actually goes. Recorded per phase rather than inferred, because
        # the only previous evidence about a 90-minute run was a pg_stat_activity sample taken
        # by hand, and the fix for the run time depends on knowing which phase owns it.
        phase_timings = {}

        try:
            # Session guards for the big analytical scans on the (shared) database host:
            #  - jit off: JIT-compiling these scans spikes CPU/memory and buys nothing now
            #    that the timestamp filters below are sargable index scans.
            #  - work_mem capped: bounds per-backend sort/hash memory for this batch session
            #    so one heavy step cannot balloon a single PG backend (the global 128 MB is
            #    OLTP-sized, not sized for a 16-year scan). Defence-in-depth now that the
            #    coverage scans below stream without sorting (see .order_by()).
            # Caveat: _run_with_database_retry() calls connections.close_all(), so a retry
            # reopens the connection and loses these session GUCs; acceptable because the
            # .order_by() fix already removes the sort that made them matter.
            with connection.cursor() as cursor:
                cursor.execute('SET jit = off')
                cursor.execute("SET work_mem = '32MB'")

            calendar_rows, trading_calendar_by_exchange, trading_dates = self._load_official_trading_calendar(start_date, end_date)
            if not trading_dates:
                raise CommandError('No official ExchangeTradingCalendar rows found in the requested validation range.')

            self._write_trading_calendar_report(calendar_rows, writer)
            effective_universe_by_date = point_in_time_union_asset_ids_by_dates(trading_dates)
            cross_section_audit_dates = self._resolve_cross_section_audit_dates(
                options['cross_section_audit_dates'],
                start_date,
                end_date,
            )

            expected_dates_by_asset = None
            if options['effective_universe_only']:
                assets, expected_dates_by_asset = self._effective_universe_assets_and_dates(options, effective_universe_by_date)
            else:
                assets = list(self._asset_queryset(options).order_by('ts_code'))

            trading_calendar_sets_by_exchange = {
                exchange_code: set(dates)
                for exchange_code, dates in trading_calendar_by_exchange.items()
            }
            trading_date_history_by_exchange = self._load_exchange_trading_date_history(
                end_date,
                trading_calendar_by_exchange.keys(),
            )
            suspension_start_date = start_date
            if 'RS_SCORE' in technical_indicators:
                suspension_start_date = self._rs_score_anchor_prefill_start_date(
                    start_date,
                    trading_date_history_by_exchange,
                )
            suspensions_by_asset = self._suspensions_by_asset(
                [asset.id for asset in assets],
                suspension_start_date,
                end_date,
            )

            macro_dates = list(MacroSnapshot.objects.filter(date__lte=end_date).values_list('date', flat=True).order_by('date'))
            contexts = list(
                MarketContext.objects.filter(context_key='current', is_active=True, starts_at__lte=end_date)
                .values('id', 'starts_at', 'ends_at', 'macro_phase')
                .order_by('starts_at', 'id')
            )

            self._validate_macro_dates(
                trading_dates,
                macro_dates,
                contexts,
                options['macro_max_age_days'],
                writer,
                counters,
                table_counters,
                field_counters,
            )
            self._validate_macro_null_fields(
                start_date,
                end_date,
                writer,
                counters,
                table_counters,
                field_counters,
                reason_counters,
            )
            self._validate_index_and_benchmark_history(
                trading_dates,
                writer,
                counters,
                table_counters,
                field_counters,
            )
            self._validate_etf_index_valuation(
                trading_dates,
                start_date,
                end_date,
                writer,
                counters,
                table_counters,
                field_counters,
            )

            phase_started = perf_counter()
            for asset, scans in self._iter_assets_with_scans(
                assets, start_date, end_date, technical_indicators, len(trading_dates)
            ):
                actual_rows = scans['ohlcv_rows']
                actual_dates = {row['date'] for row in actual_rows}
                asset_suspensions = suspensions_by_asset.get(asset.id, {})
                full_day_suspension_dates = {
                    trade_date
                    for trade_date, suspension_row in asset_suspensions.items()
                    if suspension_row['is_full_day']
                }
                self._validate_listing_coverage(asset, actual_rows, full_day_suspension_dates, writer, counters, table_counters, field_counters)

                exchange_calendar_dates = trading_calendar_by_exchange.get(asset.market.code, [])
                if not exchange_calendar_dates:
                    self._record_listing_issue(
                        writer,
                        counters,
                        table_counters,
                        field_counters,
                        issue_type='missing_exchange_trading_calendar',
                        severity='critical',
                        asset=asset,
                        first_observed=actual_rows[0]['date'] if actual_rows else None,
                        last_observed=actual_rows[-1]['date'] if actual_rows else None,
                        details=f'No official trading calendar rows were found for exchange {asset.market.code}.',
                        field='market.code',
                        trading_date=actual_rows[0]['date'] if actual_rows else None,
                    )
                    self._validate_ohlcv_price_anomalies(asset, actual_rows, writer, counters, table_counters, field_counters)
                    continue

                if options['effective_universe_only']:
                    candidate_dates = [
                        trading_date
                        for trading_date in (expected_dates_by_asset or {}).get(asset.id, [])
                        if trading_date in trading_calendar_sets_by_exchange.get(asset.market.code, set())
                    ]
                else:
                    candidate_dates = [trading_date for trading_date in exchange_calendar_dates if start_date <= trading_date <= end_date]

                before_list_dates = set()
                if asset.list_date is not None:
                    before_list_dates = {trading_date for trading_date in candidate_dates if trading_date < asset.list_date}

                on_or_after_delist_dates = set()
                if asset.delist_date is not None:
                    on_or_after_delist_dates = {trading_date for trading_date in candidate_dates if trading_date >= asset.delist_date}

                bounded_candidate_dates = [
                    trading_date
                    for trading_date in candidate_dates
                    if trading_date not in before_list_dates and trading_date not in on_or_after_delist_dates
                ]
                suspension_dates = {trading_date for trading_date in bounded_candidate_dates if trading_date in asset_suspensions}
                self._write_excused_ohlcv_gaps(
                    asset,
                    candidate_dates,
                    actual_dates,
                    before_list_dates,
                    on_or_after_delist_dates,
                    suspension_dates,
                    asset_suspensions,
                    writer,
                )
                expected_dates = [trading_date for trading_date in bounded_candidate_dates if trading_date not in suspension_dates]

                if expected_dates:
                    self._validate_continuity(asset, expected_dates, actual_dates, writer, counters, table_counters)
                self._validate_ohlcv_price_anomalies(asset, actual_rows, writer, counters, table_counters, field_counters)
                baseline_dates = actual_dates.intersection(set(expected_dates))
                self._validate_cross_tables(
                    asset,
                    baseline_dates,
                    writer,
                    counters,
                    table_counters,
                    field_counters,
                    scans,
                )
                self._write_feature_continuity_gaps(
                    asset,
                    baseline_dates,
                    technical_indicators,
                    trading_date_history_by_exchange.get(asset.market.code, []),
                    asset_suspensions,
                    writer,
                    counters,
                    table_counters,
                    field_counters,
                    scans,
                )

            per_asset_total = perf_counter() - phase_started
            phase_timings['per_asset_scans'] = round(per_asset_total, 3)
            prefetch_total = getattr(self, '_prefetch_seconds', 0.0)
            phase_timings['per_asset_prefetch'] = round(prefetch_total, 3)
            phase_timings['per_asset_loop_body'] = round(per_asset_total - prefetch_total, 3)
            phase_started = perf_counter()
            self._validate_null_fields(assets, start_date, end_date, writer, counters, field_counters, reason_counters)
            self._audit_fundamental_reconciliation(
                assets,
                start_date,
                end_date,
                floor_date,
                options['fundamental_reconciliation_sample_size'],
                options['fundamental_reconciliation_seed'],
                writer,
                counters,
                table_counters,
                field_counters,
            )
            self._audit_technical_indicator_reconciliation(
                assets,
                start_date,
                end_date,
                technical_indicators,
                options['technical_indicator_reconciliation_sample_size'],
                options['technical_indicator_reconciliation_seed'],
                writer,
                counters,
                table_counters,
                field_counters,
            )
            phase_timings['null_field_scans'] = round(perf_counter() - phase_started, 3)
            phase_started = perf_counter()
            self._validate_default_buckets(
                assets,
                start_date,
                end_date,
                default_bucket_technical_indicators,
                writer,
                counters,
                field_counters,
                reason_counters,
            )
            phase_timings['default_bucket_scans'] = round(perf_counter() - phase_started, 3)
            phase_started = perf_counter()
            # No enclosing transaction. It used to be load-bearing: in autocommit psycopg2
            # declares .iterator()'s server-side cursor WITH HOLD, so PostgreSQL materialised
            # the whole result before the client saw a row, the client sat app-idle for
            # >10 min on the ~100M-row TechnicalIndicator scan, and the WSL2<->NAS link
            # dropped. Every scan here is now a windowed bulk fetch (apps/core/db_scans.py),
            # so there is no named cursor to declare WITH HOLD -- and keeping a 30-60 minute
            # read transaction would pin xmin on the NAS and bloat vacuum for no benefit.
            self._write_effective_universe_daily_coverage(
                writer,
                start_date,
                end_date,
                trading_dates,
                effective_universe_by_date,
                technical_indicators,
                counters,
                table_counters,
                field_counters,
            )
            self._write_cross_section_audit(
                writer,
                cross_section_audit_dates,
                effective_universe_by_date,
            )
            phase_timings['universe_and_audit_writes'] = round(perf_counter() - phase_started, 3)
            self._write_summary_reports(
                writer,
                counters,
                table_counters,
                field_counters,
                reason_counters,
                assets,
                trading_dates,
                start_date,
                end_date,
                floor_date,
                technical_indicators,
                options,
                run_started_at,
                run_started_perf,
                phase_timings,
            )
        finally:
            writer.close()

        critical_count = self._critical_count(counters)
        self.stdout.write(self.style.SUCCESS(f'Data quality validation report written to {output_dir}'))
        self.stdout.write(f'critical_issues={critical_count} detail_rows_written={writer.detail_rows_written} detail_rows_dropped={writer.detail_rows_dropped}')

        if options['alert'] and critical_count:
            self._send_alert(options, output_dir, counters, critical_count)

        if options['fail_on_critical'] and critical_count:
            raise CommandError(f'Data quality validation found {critical_count} critical issues. Report: {output_dir}')

    def _parse_date(self, value, label):
        try:
            return date.fromisoformat(str(value))
        except ValueError as exc:
            raise CommandError(f'Invalid {label}: {value}. Expected YYYY-MM-DD.') from exc

    def _parse_selected_reports(self, raw_value):
        tokens = [token.strip() for token in str(raw_value or '').split(',') if token.strip()]
        if not tokens:
            return None

        valid_names = {
            filename[:-4]: filename
            for filename in REPORT_DESCRIPTIONS
            if filename.endswith('.csv')
        }
        normalized = set()
        invalid = []
        for token in tokens:
            base_name = token[:-4] if token.endswith('.csv') else token
            if base_name not in valid_names:
                invalid.append(token)
                continue
            normalized.add(base_name)

        if invalid:
            allowed = ', '.join(sorted(REPORT_DESCRIPTIONS.keys()))
            raise CommandError(
                f'Unsupported only-report value(s): {", ".join(invalid)}. Supported reports: {allowed}'
            )
        return normalized

    def _default_output_dir(self):
        stamp = timezone.now().strftime('%Y%m%d_%H%M%S')
        return str(Path(settings.BASE_DIR) / 'reports' / f'data_quality_{stamp}')

    def _asset_queryset(self, options):
        queryset = Asset.objects.all()
        if not options['include_delisted']:
            queryset = queryset.filter(listing_status=Asset.ListingStatus.ACTIVE)
        symbols = [item.strip() for item in str(options['symbols'] or '').split(',') if item.strip()]
        if symbols:
            queryset = queryset.filter(Q(symbol__in=symbols) | Q(ts_code__in=symbols))
        return queryset

    def _validate_macro_dates(self, trading_dates, macro_dates, contexts, macro_max_age_days, writer, counters, table_counters, field_counters):
        for trading_date in trading_dates:
            latest_macro_date = self._latest_date_lte(macro_dates, trading_date)
            if latest_macro_date is None:
                self._record_date_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='missing_macro_snapshot', severity='critical', table='macro_snapshot',
                    field='', trading_date=trading_date, details='No MacroSnapshot on or before trading date.'
                )
            elif (trading_date - latest_macro_date).days > macro_max_age_days:
                self._record_date_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='stale_macro_snapshot', severity='critical', table='macro_snapshot',
                    field='date', trading_date=trading_date,
                    details=f'Latest MacroSnapshot is {latest_macro_date}, older than {macro_max_age_days} days.'
                )

            matching_contexts = [
                context for context in contexts
                if context['starts_at'] <= trading_date and (context['ends_at'] is None or context['ends_at'] >= trading_date)
            ]
            if not matching_contexts:
                self._record_date_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='missing_market_context', severity='critical', table='market_context',
                    field='', trading_date=trading_date, details='No active MarketContext range covers trading date.'
                )
            elif len(matching_contexts) > 1:
                self._record_date_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='overlapping_market_context', severity='critical', table='market_context',
                    field='', trading_date=trading_date, details=f'{len(matching_contexts)} active ranges cover trading date.'
                )

    def _validate_etf_index_valuation(self, trading_dates, start_date, end_date, writer, counters, table_counters, field_counters):
        """#66: exactly four rules, plus the spot-check rows that justify the verdict."""
        working_set = set(valuation_qc.VALUATION_WORKING_SET)
        rows = list(
            IndexValuationDaily.objects
            .filter(date__gte=start_date, date__lte=end_date,
                    index_code__in=valuation_qc.VALUATION_WORKING_SET)
            .order_by('index_code', 'date')
            .values('index_code', 'date', 'pe_ttm', 'pb', 'turnover_rate')
        )
        expected = [day for day in trading_dates if start_date <= day <= end_date]
        report = valuation_qc.quality_report(
            rows, working_set=working_set,
            expected_dates_by_index={code: expected for code in working_set},
            as_of=end_date,
        )
        for issue in report['issues']:
            issue_type = issue['issue_type']
            severity = issue['severity']
            field = issue.get('field') or ''
            self._increment(counters, issue_type, severity, 1)
            table_counters[('etf_index_valuation', severity, issue_type)] += 1
            field_counters[('etf_index_valuation', field, issue_type, severity)] += 1
            writer.write_detail('etf_index_valuation_quality', {
                **self._metric_columns(
                    'etf_index_valuation', field or 'index_code', issue_type, 'index',
                ),
                'issue_type': issue_type,
                'severity': severity,
                'index_code': issue.get('index_code', ''),
                'field': field,
                'date': report['staleness']['latest'],
                'details': issue['details'],
            })
        coverage = report['coverage']
        self.stdout.write(
            f"  ETF valuation: {report['total']} row(s), working-set coverage "
            f"{coverage['covered']}/{coverage['expected']}, {len(report['issues'])} issue(s)"
        )
        for row in report['spot_check']:
            self.stdout.write(
                f"    spot {row['index_code']} {row['date']} pe={row['pe_ttm']} "
                f"pb={row['pb']} plausible={'yes' if row['plausible'] else 'no'}"
            )

    def _validate_index_and_benchmark_history(self, trading_dates, writer, counters, table_counters, field_counters):
        required_trade_dates_by_code = self._required_index_trade_dates_by_code(trading_dates)
        self._validate_index_membership_history(
            trading_dates,
            required_trade_dates_by_code,
            writer,
            counters,
            table_counters,
            field_counters,
        )
        self._validate_index_membership_monthly_blanks(
            required_trade_dates_by_code,
            writer,
            counters,
            table_counters,
            field_counters,
        )
        self._validate_benchmark_index_daily_history(
            self._required_benchmark_trade_dates_by_code(trading_dates, required_trade_dates_by_code),
            writer,
            counters,
            table_counters,
            field_counters,
        )
        self._validate_pit_benchmark_daily_history(
            trading_dates,
            writer,
            counters,
            table_counters,
            field_counters,
        )

    def _latest_date_lte(self, sorted_dates, target_date):
        index = bisect_right(sorted_dates, target_date)
        if index == 0:
            return None
        return sorted_dates[index - 1]

    def _load_exchange_trading_date_history(self, end_date, exchange_codes):
        history_by_exchange = defaultdict(list)
        if not exchange_codes:
            return history_by_exchange
        for exchange_code, trade_date in ExchangeTradingCalendar.objects.filter(
            exchange_code__in=exchange_codes,
            trade_date__lte=end_date,
            is_open=True,
        ).order_by('exchange_code', 'trade_date').values_list('exchange_code', 'trade_date'):
            history_by_exchange[exchange_code].append(trade_date)
        return history_by_exchange

    def _nth_prior_trading_date(self, ordered_dates, target_date, periods):
        if not ordered_dates:
            return None
        index = bisect_right(ordered_dates, target_date) - 1
        if index < periods:
            return None
        return ordered_dates[index - periods]

    def _should_skip_missing_rs_score(self, asset, trading_date, actual_dates, ordered_trading_dates, asset_suspensions):
        anchor_date = self._nth_prior_trading_date(ordered_trading_dates, trading_date, 20)
        if anchor_date is None:
            return False
        if asset.list_date is not None and anchor_date < asset.list_date:
            return True
        if anchor_date in actual_dates:
            return False
        if anchor_date in asset_suspensions:
            return True
        return False

    def _should_skip_missing_technical_indicator(self, asset, trading_date, actual_dates, ordered_trading_dates, asset_suspensions, indicator_type, parameters):
        if indicator_type == 'RS_SCORE':
            return self._should_skip_missing_rs_score(
                asset,
                trading_date,
                actual_dates,
                ordered_trading_dates,
                asset_suspensions,
            )
        # Deliberately still strict when list_date is unknown: an absent indicator row for
        # a date we do hold prices for is a fact about the data, not an artefact of an
        # assumption. The asymmetry with _validate_continuity is intentional -- the two
        # checks make opposite kinds of claim, so "cannot know" points in opposite
        # directions. Excusing here would hide real gaps.
        if asset.list_date is None or not ordered_trading_dates:
            return False
        if asset.list_date < ordered_trading_dates[0]:
            return False

        lookback = technical_indicator_variant_warmup_lookback(indicator_type, parameters)
        if lookback <= 0:
            return False

        anchor_date = self._nth_prior_trading_date(ordered_trading_dates, trading_date, lookback)
        if anchor_date is None:
            return True
        return anchor_date < asset.list_date

    def _rs_score_anchor_prefill_start_date(self, start_date, trading_date_history_by_exchange):
        del trading_date_history_by_exchange
        return start_date - timedelta(days=40)

    def _required_index_trade_dates_by_code(self, trading_dates):
        required_dates_by_code = defaultdict(list)
        for trading_date in trading_dates:
            for index_code in required_pit_index_codes_for_date(trading_date):
                required_dates_by_code[index_code].append(trading_date)
        return {index_code: dates for index_code, dates in required_dates_by_code.items()}

    def _required_benchmark_trade_dates_by_code(self, trading_dates, required_trade_dates_by_code):
        """Return the index codes whose daily rows BenchmarkIndexDaily must carry.

        Starts from the PIT-universe codes, then adds any ALPHA_BENCHMARK_INDEX_CODES code that
        already has a row in the validated window: once ingestion promises the series, a partial
        history is a gap worth reporting rather than something to skip while waiting for it.
        """
        benchmark_dates_by_code = dict(required_trade_dates_by_code)
        alpha_dates = [trading_date for trading_date in trading_dates if required_pit_index_codes_for_date(trading_date)]
        if not alpha_dates:
            return benchmark_dates_by_code

        synced_alpha_codes = BenchmarkIndexDaily.objects.filter(
            index_code__in=ALPHA_BENCHMARK_INDEX_CODES,
            trade_date__gte=alpha_dates[0],
            trade_date__lte=alpha_dates[-1],
        ).values_list('index_code', flat=True).distinct()
        for index_code in synced_alpha_codes:
            benchmark_dates_by_code[index_code] = alpha_dates
        return benchmark_dates_by_code

    def _validate_index_membership_history(self, trading_dates, required_trade_dates_by_code, writer, counters, table_counters, field_counters):
        if not required_trade_dates_by_code:
            return

        missing_by_date = pit_membership_coverage_gaps(trading_dates)
        missing_dates_by_code = defaultdict(set)
        for trading_date, missing_codes in missing_by_date.items():
            for index_code in missing_codes:
                missing_dates_by_code[index_code].add(trading_date)

        issue_type = 'missing_index_membership_history'
        severity = 'critical'
        for index_code, required_dates in required_trade_dates_by_code.items():
            missing_dates = sorted(missing_dates_by_code.get(index_code, set()))
            if not missing_dates:
                continue

            self._increment(counters, issue_type, severity, len(missing_dates))
            table_counters[('index_membership', severity, issue_type)] += len(missing_dates)
            field_counters[('index_membership', 'trade_date', issue_type, severity)] += len(missing_dates)

            for gap_start, gap_end, window_dates in self._iter_target_date_windows(required_dates, missing_dates):
                writer.write_detail('index_membership_history_gaps', {
                    **self._metric_columns('membership', index_code, 'pit_membership_history_gap', 'trade_date_window'),
                    'severity': severity,
                    'index_code': index_code,
                    'index_name': INDEX_CODE_LABELS.get(index_code, index_code),
                    'expected_start': required_dates[0],
                    'expected_end': required_dates[-1],
                    'expected_trade_dates_count': len(required_dates),
                    'gap_start': gap_start,
                    'gap_end': gap_end,
                    'gap_missing_count': len(window_dates),
                    'details': 'No IndexMembership snapshot exists on or before these required PIT trading dates.',
                })

    def _validate_index_membership_monthly_blanks(self, required_trade_dates_by_code, writer, counters, table_counters, field_counters):
        if not required_trade_dates_by_code:
            return

        min_required_date = min(required_dates[0] for required_dates in required_trade_dates_by_code.values() if required_dates)
        max_required_date = max(required_dates[-1] for required_dates in required_trade_dates_by_code.values() if required_dates)
        snapshot_dates_by_code = defaultdict(set)
        for index_code, trade_date in IndexMembership.objects.filter(
            index_code__in=required_trade_dates_by_code.keys(),
            trade_date__gte=min_required_date,
            trade_date__lte=max_required_date,
        ).values_list('index_code', 'trade_date').distinct():
            snapshot_dates_by_code[index_code].add(trade_date)

        issue_type = 'blank_index_membership_month'
        severity = 'warning'
        for index_code, required_dates in required_trade_dates_by_code.items():
            for _month_key, month_dates in self._iter_required_months(required_dates):
                first_expected = month_dates[0]
                last_expected = month_dates[-1]
                actual_snapshot_count = sum(
                    1
                    for trade_date in snapshot_dates_by_code.get(index_code, set())
                    if first_expected <= trade_date <= last_expected
                )
                if actual_snapshot_count:
                    continue

                self._increment(counters, issue_type, severity, 1)
                table_counters[('index_membership', severity, issue_type)] += 1
                field_counters[('index_membership', 'calendar_month', issue_type, severity)] += 1

                writer.write_detail('index_membership_monthly_blanks', {
                    **self._metric_columns('membership', index_code, 'monthly_snapshot_blank', 'calendar_month'),
                    'severity': severity,
                    'index_code': index_code,
                    'index_name': INDEX_CODE_LABELS.get(index_code, index_code),
                    'calendar_month': first_expected.strftime('%Y-%m'),
                    'first_expected_trade_date': first_expected,
                    'last_expected_trade_date': last_expected,
                    'expected_trade_dates_count': len(month_dates),
                    'actual_snapshot_count': actual_snapshot_count,
                    'details': 'No raw IndexMembership snapshot dates were found in the required portion of this month.',
                })

    def _validate_benchmark_index_daily_history(self, required_trade_dates_by_code, writer, counters, table_counters, field_counters):
        if not required_trade_dates_by_code:
            return

        min_required_date = min(required_dates[0] for required_dates in required_trade_dates_by_code.values() if required_dates)
        max_required_date = max(required_dates[-1] for required_dates in required_trade_dates_by_code.values() if required_dates)
        actual_dates_by_code = defaultdict(set)
        for index_code, trade_date in BenchmarkIndexDaily.objects.filter(
            index_code__in=required_trade_dates_by_code.keys(),
            trade_date__gte=min_required_date,
            trade_date__lte=max_required_date,
        ).values_list('index_code', 'trade_date'):
            actual_dates_by_code[index_code].add(trade_date)

        issue_type = 'missing_benchmark_index_daily'
        severity = 'warning'
        for index_code, required_dates in required_trade_dates_by_code.items():
            missing_dates = [trading_date for trading_date in required_dates if trading_date not in actual_dates_by_code.get(index_code, set())]
            if not missing_dates:
                continue

            # Say which contract is broken: an alpha-benchmark gap is our own sync promise, not
            # the PIT universe contract, and naming the backfill command keeps the row actionable
            # instead of reading like a universe defect.
            if index_code in ALPHA_BENCHMARK_INDEX_CODES:
                details = (
                    f'BenchmarkIndexDaily is missing required PIT trading dates for this alpha benchmark; '
                    f'the code is in the sync list but its history is incomplete. Run '
                    f'sync_benchmark_index_history --index-codes {index_code} over the full window.'
                )
            else:
                details = 'BenchmarkIndexDaily is missing required PIT trading dates for this index.'

            self._increment(counters, issue_type, severity, len(missing_dates))
            table_counters[('benchmark_index_daily', severity, issue_type)] += len(missing_dates)
            field_counters[('benchmark_index_daily', 'trade_date', issue_type, severity)] += len(missing_dates)

            for gap_start, gap_end, window_dates in self._iter_target_date_windows(required_dates, missing_dates):
                writer.write_detail('benchmark_index_daily_gaps', {
                    **self._metric_columns('benchmark', index_code, 'benchmark_index_daily_gap', 'trade_date_window'),
                    'severity': severity,
                    'index_code': index_code,
                    'index_name': INDEX_CODE_LABELS.get(index_code, index_code),
                    'expected_start': required_dates[0],
                    'expected_end': required_dates[-1],
                    'expected_trade_dates_count': len(required_dates),
                    'gap_start': gap_start,
                    'gap_end': gap_end,
                    'gap_missing_count': len(window_dates),
                    'details': details,
                })

    def _validate_pit_benchmark_daily_history(self, trading_dates, writer, counters, table_counters, field_counters):
        expected_dates = [trading_date for trading_date in trading_dates if required_pit_index_codes_for_date(trading_date)]
        if not expected_dates:
            return

        actual_dates = set(
            PointInTimeBenchmarkDaily.objects.filter(
                benchmark_code=PIT_BENCHMARK_CODE,
                trade_date__gte=expected_dates[0],
                trade_date__lte=expected_dates[-1],
            ).values_list('trade_date', flat=True)
        )
        missing_dates = [trading_date for trading_date in expected_dates if trading_date not in actual_dates]
        if not missing_dates:
            return

        issue_type = 'missing_pit_benchmark_daily'
        severity = 'warning'
        self._increment(counters, issue_type, severity, len(missing_dates))
        table_counters[('pit_benchmark_daily', severity, issue_type)] += len(missing_dates)
        field_counters[('pit_benchmark_daily', 'trade_date', issue_type, severity)] += len(missing_dates)

        for gap_start, gap_end, window_dates in self._iter_target_date_windows(expected_dates, missing_dates):
            writer.write_detail('pit_benchmark_daily_gaps', {
                **self._metric_columns('benchmark', PIT_BENCHMARK_CODE, 'pit_union_benchmark_gap', 'trade_date_window'),
                'severity': severity,
                'benchmark_code': PIT_BENCHMARK_CODE,
                'benchmark_name': PIT_BENCHMARK_NAME,
                'expected_start': expected_dates[0],
                'expected_end': expected_dates[-1],
                'expected_trade_dates_count': len(expected_dates),
                'gap_start': gap_start,
                'gap_end': gap_end,
                'gap_missing_count': len(window_dates),
                'details': 'PointInTimeBenchmarkDaily is missing required PIT trading dates.',
            })

    def _effective_universe_assets_and_dates(self, options, trading_dates):
        expected_dates_by_asset = defaultdict(list)
        for trading_date, asset_ids in trading_dates.items():
            for asset_id in asset_ids:
                expected_dates_by_asset[asset_id].append(trading_date)

        assets = list(
            self._asset_queryset(options)
            .filter(id__in=expected_dates_by_asset.keys())
            .order_by('ts_code')
        )
        return assets, expected_dates_by_asset

    def _resolve_cross_section_audit_dates(self, raw_value, start_date, end_date):
        resolved = []
        for token in [item.strip() for item in str(raw_value or '').split(',') if item.strip()]:
            try:
                target_date = date.fromisoformat(token)
            except ValueError:
                continue
            if start_date <= target_date <= end_date and target_date not in resolved:
                resolved.append(target_date)
        return sorted(resolved)

    def _iter_required_months(self, ordered_dates):
        current_key = None
        month_dates = []
        for trading_date in ordered_dates:
            month_key = (trading_date.year, trading_date.month)
            if current_key is not None and month_key != current_key and month_dates:
                yield current_key, list(month_dates)
                month_dates = []
            current_key = month_key
            month_dates.append(trading_date)
        if month_dates:
            yield current_key, list(month_dates)

    def _load_official_trading_calendar(self, start_date, end_date):
        calendar_rows = list(
            ExchangeTradingCalendar.objects.filter(trade_date__gte=start_date, trade_date__lte=end_date)
            .values('exchange_code', 'trade_date', 'is_open')
            .order_by('exchange_code', 'trade_date')
        )
        calendar_by_exchange = defaultdict(list)
        trading_dates = set()
        for row in calendar_rows:
            if not row['is_open']:
                continue
            calendar_by_exchange[row['exchange_code']].append(row['trade_date'])
            trading_dates.add(row['trade_date'])
        return calendar_rows, dict(calendar_by_exchange), sorted(trading_dates)

    def _suspensions_by_asset(self, asset_ids, start_date, end_date):
        suspension_rows = defaultdict(dict)
        if not asset_ids:
            return suspension_rows
        for row in AssetSuspension.objects.filter(
            asset_id__in=asset_ids,
            trade_date__gte=start_date,
            trade_date__lte=end_date,
        ).values('asset_id', 'trade_date', 'suspend_type', 'suspend_timing', 'is_full_day'):
            suspension_rows[row['asset_id']][row['trade_date']] = {
                'suspend_type': row['suspend_type'],
                'suspend_timing': row['suspend_timing'],
                'is_full_day': row['is_full_day'],
            }
        return suspension_rows

    def _write_trading_calendar_report(self, calendar_rows, writer):
        rows = []
        previous_open_by_exchange = {}
        for row in calendar_rows:
            actual_previous_open_date = previous_open_by_exchange.get(row['exchange_code'])
            calendar_gap_days = ''
            if row['is_open']:
                if actual_previous_open_date:
                    calendar_gap_days = (row['trade_date'] - actual_previous_open_date).days
                previous_open_by_exchange[row['exchange_code']] = row['trade_date']
            rows.append({
                **self._metric_columns('trading_calendar', 'official_open_day', 'trade_cal_open_day', 'exchange_trade_date'),
                'exchange_code': row['exchange_code'],
                'trade_date': row['trade_date'],
                'is_open': row['is_open'],
                'calendar_gap_days': calendar_gap_days,
            })
        writer.write_csv('official_trading_calendar', writer.fieldnames_for('official_trading_calendar'), rows)

    def _validate_listing_coverage(self, asset, actual_rows, full_day_suspension_dates, writer, counters, table_counters, field_counters):
        first_observed = actual_rows[0]['date'] if actual_rows else None
        last_observed = actual_rows[-1]['date'] if actual_rows else None
        actual_dates = {row['date'] for row in actual_rows}

        if asset.list_date is None:
            self._record_listing_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='missing_list_date',
                severity='warning',
                asset=asset,
                first_observed=first_observed,
                last_observed=last_observed,
                details='Asset has no list_date, so listing-age validation is incomplete.',
                field='list_date',
            )

        if asset.listing_status == Asset.ListingStatus.DELISTED and asset.delist_date is None:
            self._record_listing_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='missing_delist_date',
                severity='warning',
                asset=asset,
                first_observed=first_observed,
                last_observed=last_observed,
                details='Asset is marked delisted but delist_date is missing.',
                field='delist_date',
                trading_date=last_observed,
            )

        if asset.list_date is not None and first_observed is not None and first_observed < asset.list_date:
            self._record_listing_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='pre_listing_ohlcv',
                severity='critical',
                asset=asset,
                first_observed=first_observed,
                last_observed=last_observed,
                details=f'First OHLCV row {first_observed} predates list_date {asset.list_date}.',
                field='list_date',
                trading_date=first_observed,
            )

        if asset.delist_date is not None:
            post_delist_dates = sorted(trading_date for trading_date in actual_dates if trading_date > asset.delist_date)
            if post_delist_dates:
                self._record_listing_issue(
                    writer,
                    counters,
                    table_counters,
                    field_counters,
                    issue_type='post_delist_ohlcv',
                    severity='critical',
                    asset=asset,
                    first_observed=first_observed,
                    last_observed=last_observed,
                    details=(
                        f'OHLCV exists after delist_date {asset.delist_date}: '
                        f'{post_delist_dates[0]}..{post_delist_dates[-1]} ({len(post_delist_dates)} rows).'
                    ),
                    field='delist_date',
                    trading_date=post_delist_dates[0],
                )

        suspension_overlap_dates = sorted(actual_dates.intersection(full_day_suspension_dates or set()))
        if suspension_overlap_dates:
            self._record_listing_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='ohlcv_on_full_day_suspension',
                severity='warning',
                asset=asset,
                first_observed=first_observed,
                last_observed=last_observed,
                details=(
                    'OHLCV exists on full-day suspension dates: '
                    f'{suspension_overlap_dates[0]}..{suspension_overlap_dates[-1]} ({len(suspension_overlap_dates)} rows).'
                ),
                field='trade_date',
                trading_date=suspension_overlap_dates[0],
            )

    def _write_excused_ohlcv_gaps(
        self,
        asset,
        candidate_dates,
        actual_dates,
        before_list_dates,
        on_or_after_delist_dates,
        suspension_dates,
        suspension_rows_by_date,
        writer,
    ):
        before_list_missing_dates = set(before_list_dates).difference(actual_dates)
        for gap_start, gap_end, window_dates in self._iter_target_date_windows(candidate_dates, before_list_missing_dates):
            writer.write_detail('ohlcv_excused_gaps', {
                **self._metric_columns('ohlcv', 'daily_bar', 'excused_before_list_date_window', 'asset_window'),
                'asset_id': asset.id,
                'asset_symbol': asset.symbol,
                'asset_ts_code': asset.ts_code,
                'asset_name': asset.name,
                'list_date': asset.list_date,
                'delist_date': asset.delist_date,
                'exclusion_cause': 'before_list_date',
                'window_start': gap_start,
                'window_end': gap_end,
                'excluded_count': len(window_dates),
                'full_day_excluded_count': 0,
                'timed_excluded_count': 0,
                'details': f'Missing OHLCV excluded because these trade dates fall before list_date {asset.list_date}.',
            })

        on_or_after_delist_missing_dates = set(on_or_after_delist_dates).difference(actual_dates)
        for gap_start, gap_end, window_dates in self._iter_target_date_windows(candidate_dates, on_or_after_delist_missing_dates):
            writer.write_detail('ohlcv_excused_gaps', {
                **self._metric_columns('ohlcv', 'daily_bar', 'excused_on_or_after_delist_date_window', 'asset_window'),
                'asset_id': asset.id,
                'asset_symbol': asset.symbol,
                'asset_ts_code': asset.ts_code,
                'asset_name': asset.name,
                'list_date': asset.list_date,
                'delist_date': asset.delist_date,
                'exclusion_cause': 'on_or_after_delist_date',
                'window_start': gap_start,
                'window_end': gap_end,
                'excluded_count': len(window_dates),
                'full_day_excluded_count': 0,
                'timed_excluded_count': 0,
                'details': f'Missing OHLCV excluded because these trade dates fall on or after delist_date {asset.delist_date}.',
            })

        suspension_missing_dates = set(suspension_dates).difference(actual_dates)
        for gap_start, gap_end, window_dates in self._iter_target_date_windows(candidate_dates, suspension_missing_dates):
            full_day_count = sum(1 for trading_date in window_dates if suspension_rows_by_date[trading_date]['is_full_day'])
            timed_count = len(window_dates) - full_day_count
            timing_values = sorted({
                suspension_rows_by_date[trading_date]['suspend_timing']
                for trading_date in window_dates
                if suspension_rows_by_date[trading_date]['suspend_timing']
            })
            details = 'Missing OHLCV excluded because suspend_d covers these trade dates.'
            if timing_values:
                preview = ', '.join(timing_values[:3])
                if len(timing_values) > 3:
                    preview = f'{preview} (+{len(timing_values) - 3} more)'
                details = f'{details} suspend_timing={preview}.'
            writer.write_detail('ohlcv_excused_gaps', {
                **self._metric_columns('ohlcv', 'daily_bar', 'excused_suspension_window', 'asset_window'),
                'asset_id': asset.id,
                'asset_symbol': asset.symbol,
                'asset_ts_code': asset.ts_code,
                'asset_name': asset.name,
                'list_date': asset.list_date,
                'delist_date': asset.delist_date,
                'exclusion_cause': 'suspension',
                'window_start': gap_start,
                'window_end': gap_end,
                'excluded_count': len(window_dates),
                'full_day_excluded_count': full_day_count,
                'timed_excluded_count': timed_count,
                'details': details,
            })

    def _validate_continuity(self, asset, expected_dates, actual_dates, writer, counters, table_counters):
        expected_count = len(expected_dates)
        actual_expected_count = len(actual_dates.intersection(expected_dates))
        missing_dates = [trading_date for trading_date in expected_dates if trading_date not in actual_dates]
        if not missing_dates:
            return

        # When list_date is unknown the expected window starts at HISTORICAL_DATA_FLOOR,
        # so most of this "gap" is the pre-listing period measured against an assumption
        # the gate cannot justify. Reporting that as critical is how a release gate ends up
        # ignored: a bare run returns 5.3M critical issues dominated by it. Downgrade to a
        # warning that names the reason, and let the separate missing_list_date warning
        # point at the cause.
        if asset.list_date is None:
            issue_type, severity = 'missing_ohlcv_unknown_list_date', 'warning'
        else:
            # A known listing date means the window is real, so an absent row is a genuine
            # hole in a series the models read.
            issue_type, severity = 'missing_ohlcv', 'critical'

        self._increment(counters, issue_type, severity, len(missing_dates))
        table_counters[('ohlcv', severity, issue_type)] += len(missing_dates)
        first_observed = min(actual_dates) if actual_dates else None
        last_observed = max(actual_dates) if actual_dates else None
        missing_pct = (len(missing_dates) / expected_count) if expected_count else 0
        for gap_start, gap_end, gap_count in self._iter_contiguous_gaps(expected_dates, actual_dates):
            writer.write_detail('ohlcv_continuity_gaps', {
                **self._metric_columns('ohlcv', 'daily_bar', 'continuity_gap', 'asset_window'),
                'asset_id': asset.id,
                'asset_symbol': asset.symbol,
                'asset_ts_code': asset.ts_code,
                'asset_name': asset.name,
                'list_date': asset.list_date,
                'delist_date': asset.delist_date,
                'expected_start': expected_dates[0],
                'expected_end': expected_dates[-1],
                'first_observed_date': first_observed,
                'last_observed_date': last_observed,
                'expected_count': expected_count,
                'actual_count': actual_expected_count,
                'missing_count': len(missing_dates),
                'missing_pct': f'{missing_pct:.6f}',
                'gap_start': gap_start,
                'gap_end': gap_end,
                'gap_missing_count': gap_count,
            })

    def _write_feature_continuity_gaps(self, asset, baseline_dates, technical_indicators, ordered_trading_dates, asset_suspensions, writer, counters, table_counters, field_counters, scans):
        if not baseline_dates:
            return

        ordered_baseline_dates = sorted(baseline_dates)
        min_date = ordered_baseline_dates[0]
        max_date = ordered_baseline_dates[-1]

        fundamental_rows = [
            row for row in scans['fundamental_rows'] if min_date <= row['date'] <= max_date
        ]
        self._write_feature_family_continuity_gaps(
            report_name='fundamental_snapshot_continuity_gaps',
            table='fundamental_factor_snapshot',
            fields=FUNDAMENTAL_CONTINUITY_FIELDS,
            asset=asset,
            expected_dates=ordered_baseline_dates,
            rows=fundamental_rows,
            writer=writer,
        )

        capital_flow_rows = [
            row for row in scans['capital_flow_rows'] if min_date <= row['date'] <= max_date
        ]
        moneyflow_dates = {
            source_date for source_date in scans['moneyflow_dates'] if min_date <= source_date <= max_date
        }
        margin_source_dates = [
            source_date for source_date in scans['margin_window_dates'] if min_date <= source_date <= max_date
        ]
        margin_history_rows = [pair for pair in scans['margin_history'] if pair[0] <= max_date]
        self._write_capital_flow_continuity_gaps(
            report_name='capital_flow_snapshot_continuity_gaps',
            table='capital_flow_snapshot',
            asset=asset,
            expected_dates=ordered_baseline_dates,
            rows=capital_flow_rows,
            moneyflow_dates=moneyflow_dates,
            margin_source_dates=margin_source_dates,
            margin_history_rows=margin_history_rows,
            writer=writer,
        )

        technical_rows = [
            row for row in scans['technical_rows'] if min_date <= row['timestamp__date'] <= max_date
        ]
        self._write_technical_indicator_continuity_gaps(
            report_name='technical_indicator_snapshot_continuity_gaps',
            asset=asset,
            expected_dates=ordered_baseline_dates,
            technical_indicators=technical_indicators,
            ordered_trading_dates=ordered_trading_dates,
            asset_suspensions=asset_suspensions,
            rows=technical_rows,
            writer=writer,
            counters=counters,
            table_counters=table_counters,
            field_counters=field_counters,
        )

    def _write_feature_family_continuity_gaps(self, report_name, table, fields, asset, expected_dates, rows, writer):
        if not expected_dates:
            return

        expected_date_set = set(expected_dates)
        snapshot_row_dates = {row['date'] for row in rows if row['date'] in expected_date_set}
        for field in fields:
            non_null_dates = {
                row['date']
                for row in rows
                if row['date'] in expected_date_set and row.get(field) is not None
            }
            missing_dates = [trading_date for trading_date in expected_dates if trading_date not in non_null_dates]
            if not missing_dates:
                continue

            expected_count = len(expected_dates)
            actual_count = len(non_null_dates)
            missing_pct = (len(missing_dates) / expected_count) if expected_count else 0
            first_non_null_date = min(non_null_dates) if non_null_dates else None
            last_non_null_date = max(non_null_dates) if non_null_dates else None
            for gap_start, gap_end, gap_count in self._iter_contiguous_gaps(expected_dates, non_null_dates):
                writer.write_detail(report_name, {
                    **self._metric_columns('feature', field, 'continuity_gap', 'asset_field_window'),
                    'table': table,
                    'field': field,
                    'asset_id': asset.id,
                    'asset_symbol': asset.symbol,
                    'asset_ts_code': asset.ts_code,
                    'asset_name': asset.name,
                    'list_date': asset.list_date,
                    'delist_date': asset.delist_date,
                    'expected_start': expected_dates[0],
                    'expected_end': expected_dates[-1],
                    'first_non_null_date': first_non_null_date,
                    'last_non_null_date': last_non_null_date,
                    'expected_count': expected_count,
                    'actual_count': actual_count,
                    'snapshot_row_count': len(snapshot_row_dates),
                    'missing_count': len(missing_dates),
                    'missing_pct': f'{missing_pct:.6f}',
                    'gap_start': gap_start,
                    'gap_end': gap_end,
                    'gap_missing_count': gap_count,
                })

    def _write_capital_flow_continuity_gaps(
        self,
        report_name,
        table,
        asset,
        expected_dates,
        rows,
        moneyflow_dates,
        margin_source_dates,
        margin_history_rows,
        writer,
    ):
        if not expected_dates:
            return

        expected_date_set = set(expected_dates)
        snapshot_row_dates = {row['date'] for row in rows if row['date'] in expected_date_set}
        margin_history_index_by_date = {
            trading_date: index
            for index, (trading_date, _rzrqye) in enumerate(margin_history_rows)
        }
        margin_history_values = [rzrqye for _trading_date, rzrqye in margin_history_rows]
        margin_source_date_set = set(margin_source_dates)
        first_margin_source_date = margin_source_dates[0] if margin_source_dates else None
        last_margin_source_date = margin_source_dates[-1] if margin_source_dates else None

        for field in CAPITAL_FLOW_FIELDS:
            non_null_dates = {
                row['date']
                for row in rows
                if row['date'] in expected_date_set and row.get(field) is not None
            }
            missing_dates = [trading_date for trading_date in expected_dates if trading_date not in non_null_dates]
            if not missing_dates:
                continue

            expected_count = len(expected_dates)
            actual_count = len(non_null_dates)
            missing_pct = (len(missing_dates) / expected_count) if expected_count else 0
            first_non_null_date = min(non_null_dates) if non_null_dates else None
            last_non_null_date = max(non_null_dates) if non_null_dates else None
            gap_reasons_by_date = {}
            for trading_date in missing_dates:
                gap_reasons_by_date[trading_date] = self._capital_flow_gap_reason(
                    field=field,
                    trading_date=trading_date,
                    moneyflow_dates=moneyflow_dates,
                    margin_source_dates=margin_source_dates,
                    margin_source_date_set=margin_source_date_set,
                    first_margin_source_date=first_margin_source_date,
                    last_margin_source_date=last_margin_source_date,
                    margin_history_index_by_date=margin_history_index_by_date,
                    margin_history_values=margin_history_values,
                )

            for gap_start, gap_end, gap_count, gap_reason in self._iter_reasoned_contiguous_gaps(expected_dates, gap_reasons_by_date):
                writer.write_detail(report_name, {
                    **self._metric_columns('feature', field, 'continuity_gap', 'asset_field_window'),
                    'table': table,
                    'field': field,
                    'asset_id': asset.id,
                    'asset_symbol': asset.symbol,
                    'asset_ts_code': asset.ts_code,
                    'asset_name': asset.name,
                    'list_date': asset.list_date,
                    'delist_date': asset.delist_date,
                    'expected_start': expected_dates[0],
                    'expected_end': expected_dates[-1],
                    'first_non_null_date': first_non_null_date,
                    'last_non_null_date': last_non_null_date,
                    'expected_count': expected_count,
                    'actual_count': actual_count,
                    'snapshot_row_count': len(snapshot_row_dates),
                    'missing_count': len(missing_dates),
                    'missing_pct': f'{missing_pct:.6f}',
                    'gap_start': gap_start,
                    'gap_end': gap_end,
                    'gap_missing_count': gap_count,
                    'gap_reason': gap_reason,
                })

    def _write_technical_indicator_continuity_gaps(
        self,
        report_name,
        asset,
        expected_dates,
        technical_indicators,
        ordered_trading_dates,
        asset_suspensions,
        rows,
        writer,
        counters,
        table_counters,
        field_counters,
    ):
        if not expected_dates:
            return

        expected_date_set = set(expected_dates)
        rows_by_variant = defaultdict(list)
        for row in rows:
            trading_date = row['timestamp__date']
            if trading_date not in expected_date_set:
                continue
            indicator_type = row['indicator_type']
            # Group by the canonical key, not the raw jsonb payload. BBANDS and FIB_RET
            # store their computed outputs inside ``parameters``, so a stored payload can
            # never equal the expected input-only payload and every expected date used to
            # look missing (602 rows of missing_pct=1.000000 that were pure false alerts).
            variant_key = (indicator_type, row.get('param_key'))
            rows_by_variant[variant_key].append({
                'date': trading_date,
                'value': row.get('value'),
            })

        expected_variants = self._technical_indicator_expected_variants(technical_indicators)
        for indicator_type, parameters in expected_variants:
            variant_name = self._technical_indicator_variant_name(indicator_type, parameters)
            variant_key = (indicator_type, canonical_param_key(indicator_type, parameters))
            variant_rows = rows_by_variant.get(variant_key, [])
            bounded_range = TECHNICAL_INDICATOR_BOUNDED_RANGES.get(indicator_type)

            # Value-range validation runs before the continuity guard below and
            # deliberately does not depend on it. A date can be legitimately excused
            # from continuity -- insufficient warmup, suspension, newly listed -- while
            # still carrying a stored row. Gating the range check behind
            # variant_expected_dates silently skipped it on exactly those partial-window
            # dates, which is where an out-of-range stored value is both most likely and
            # most worth catching. variant_rows is already restricted to OHLCV-backed
            # baseline dates, so this validates what exists without inventing
            # expectations about what should exist.
            if bounded_range:
                min_value, max_value = bounded_range
                for variant_row in variant_rows:
                    value = variant_row['value']
                    if value is None or (min_value <= value <= max_value):
                        continue

                    issue_type = 'technical_indicator_value_out_of_range'
                    details = (
                        f'Stored {variant_name} value {value} is outside the expected range '
                        f'[{min_value}, {max_value}].'
                    )
                    self._increment(counters, issue_type, 'warning', 1)
                    table_counters[('technical_indicator', 'warning', issue_type)] += 1
                    field_counters[('technical_indicator', variant_name, issue_type, 'warning')] += 1
                    writer.write_detail(report_name, {
                        **self._metric_columns('feature', variant_name, 'value_bounds', 'asset_date'),
                        'table': 'technical_indicator',
                        'field': variant_name,
                        'asset_id': asset.id,
                        'asset_symbol': asset.symbol,
                        'asset_ts_code': asset.ts_code,
                        'asset_name': asset.name,
                        'parameters': parameters,
                        'issue_type': 'value_out_of_range',
                        'severity': 'warning',
                        'list_date': asset.list_date,
                        'delist_date': asset.delist_date,
                        'date': variant_row['date'],
                        'value': value,
                        'expected_min_value': min_value,
                        'expected_max_value': max_value,
                        'details': details,
                    })

            variant_expected_dates = [
                trading_date
                for trading_date in expected_dates
                if not self._should_skip_missing_technical_indicator(
                    asset,
                    trading_date,
                    expected_date_set,
                    ordered_trading_dates,
                    asset_suspensions,
                    indicator_type,
                    parameters,
                )
            ]
            if not variant_expected_dates:
                continue

            variant_expected_date_set = set(variant_expected_dates)
            non_null_dates = {row['date'] for row in variant_rows if row['date'] in variant_expected_date_set}
            missing_dates = [trading_date for trading_date in variant_expected_dates if trading_date not in non_null_dates]

            if missing_dates:
                issue_type = 'technical_indicator_continuity_gap'
                self._increment(counters, issue_type, 'warning', len(missing_dates))
                table_counters[('technical_indicator', 'warning', issue_type)] += len(missing_dates)
                field_counters[('technical_indicator', variant_name, issue_type, 'warning')] += len(missing_dates)
                expected_count = len(variant_expected_dates)
                actual_count = len(non_null_dates)
                missing_pct = (len(missing_dates) / expected_count) if expected_count else 0
                first_non_null_date = min(non_null_dates) if non_null_dates else None
                last_non_null_date = max(non_null_dates) if non_null_dates else None
                for gap_start, gap_end, gap_count in self._iter_contiguous_gaps(variant_expected_dates, non_null_dates):
                    writer.write_detail(report_name, {
                        **self._metric_columns('feature', variant_name, 'continuity_gap', 'asset_field_window'),
                        'table': 'technical_indicator',
                        'field': variant_name,
                        'asset_id': asset.id,
                        'asset_symbol': asset.symbol,
                        'asset_ts_code': asset.ts_code,
                        'asset_name': asset.name,
                        'parameters': parameters,
                        'issue_type': 'continuity_gap',
                        'severity': 'warning',
                        'list_date': asset.list_date,
                        'delist_date': asset.delist_date,
                        'expected_start': variant_expected_dates[0],
                        'expected_end': variant_expected_dates[-1],
                        'first_non_null_date': first_non_null_date,
                        'last_non_null_date': last_non_null_date,
                        'expected_count': expected_count,
                        'actual_count': actual_count,
                        'snapshot_row_count': len(variant_rows),
                        'missing_count': len(missing_dates),
                        'missing_pct': f'{missing_pct:.6f}',
                        'gap_start': gap_start,
                        'gap_end': gap_end,
                        'gap_missing_count': gap_count,
                        'expected_min_value': bounded_range[0] if bounded_range else None,
                        'expected_max_value': bounded_range[1] if bounded_range else None,
                        'details': f'Expected one {variant_name} row on every OHLCV-backed baseline date.',
                    })

    def _technical_indicator_expected_variants(self, technical_indicators):
        variants = []
        for indicator_type in technical_indicators:
            for parameters in TECHNICAL_INDICATOR_EXPECTED_PARAMETERS.get(indicator_type, ({},)):
                variants.append((indicator_type, dict(parameters or {})))
        return variants

    def _technical_indicator_parameters_key(self, indicator_type, parameters):
        # Canonical, not raw jsonb: a payload-keyed writer (BBANDS/FIB_RET keep their
        # computed outputs) and the inputs-only replay would otherwise never join, and
        # every such row was reported as recompute_missing.
        return canonical_param_key(indicator_type, parameters)

    def _technical_indicator_variant_name(self, indicator_type, parameters):
        normalized_parameters = dict(parameters or {})
        if not normalized_parameters:
            return indicator_type
        parts = ','.join(f'{key}={normalized_parameters[key]}' for key in sorted(normalized_parameters))
        return f'{indicator_type}[{parts}]'

    def _capital_flow_gap_reason(
        self,
        field,
        trading_date,
        moneyflow_dates,
        margin_source_dates,
        margin_source_date_set,
        first_margin_source_date,
        last_margin_source_date,
        margin_history_index_by_date,
        margin_history_values,
    ):
        if field == 'main_force_net_5d':
            return 'missing_moneyflow_source_row'

        if not margin_source_dates:
            return 'missing_margin_detail_source_row'

        if trading_date in margin_source_date_set:
            row_index = margin_history_index_by_date.get(trading_date)
            if row_index is None or row_index < 5:
                return 'margin_diff_5_warmup_insufficient'

            same_day_balance = margin_history_values[row_index]
            fifth_prior_balance = margin_history_values[row_index - 5]
            if same_day_balance is None or fifth_prior_balance is None:
                return 'missing_margin_detail_source_row'

            return 'missing_margin_detail_source_row'

        if last_margin_source_date is not None and trading_date > last_margin_source_date:
            return 'trailing_margin_source_lag'

        if first_margin_source_date is None or trading_date < first_margin_source_date:
            return 'missing_margin_detail_source_row'

        return 'mid_history_margin_blackout'

    def _iter_reasoned_contiguous_gaps(self, ordered_dates, reasons_by_date):
        previous_index = None
        previous_date = None
        previous_reason = None
        gap_start = None
        gap_end = None
        gap_count = 0

        for index, trading_date in enumerate(ordered_dates):
            reason = reasons_by_date.get(trading_date)
            if reason is None:
                continue

            if (
                gap_start is not None
                and previous_index is not None
                and index == previous_index + 1
                and reason == previous_reason
            ):
                gap_end = trading_date
                gap_count += 1
                previous_index = index
                previous_date = trading_date
                continue

            if gap_start is not None:
                yield gap_start, gap_end, gap_count, previous_reason

            gap_start = trading_date
            gap_end = trading_date
            gap_count = 1
            previous_index = index
            previous_date = trading_date
            previous_reason = reason

        if gap_start is not None:
            yield gap_start, gap_end, gap_count, previous_reason

    def _validate_ohlcv_price_anomalies(self, asset, rows, writer, counters, table_counters, field_counters):
        for row in rows:
            trade_date = row['date']
            open_value = row['open']
            high_value = row['high']
            low_value = row['low']
            close_value = row['close']
            adj_close_value = row['adj_close']
            volume_value = row['volume']

            if high_value is not None and low_value is not None and high_value < low_value:
                self._record_ohlcv_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='ohlcv_high_below_low', severity='critical', field='high/low',
                    asset=asset, row=row, trading_date=trade_date,
                    details='OHLCV high is below low.',
                )

            for field_name, field_value in (
                ('open', open_value),
                ('high', high_value),
                ('low', low_value),
                ('close', close_value),
                ('adj_close', adj_close_value),
            ):
                if field_value is not None and field_value <= 0:
                    self._record_ohlcv_issue(
                        writer, counters, table_counters, field_counters,
                        issue_type='non_positive_ohlcv_price', severity='critical', field=field_name,
                        asset=asset, row=row, trading_date=trade_date,
                        details=f'OHLCV {field_name} is non-positive.',
                    )

            if high_value is not None and low_value is not None:
                for field_name, field_value in (('open', open_value), ('close', close_value)):
                    if field_value is None:
                        continue
                    if field_value < low_value or field_value > high_value:
                        self._record_ohlcv_issue(
                            writer, counters, table_counters, field_counters,
                            issue_type=f'ohlcv_{field_name}_outside_range', severity='critical', field=field_name,
                            asset=asset, row=row, trading_date=trade_date,
                            details=f'OHLCV {field_name} is outside the [{low_value}, {high_value}] range.',
                        )

            if volume_value is not None and volume_value < 0:
                self._record_ohlcv_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='negative_volume', severity='critical', field='volume',
                    asset=asset, row=row, trading_date=trade_date,
                    details='OHLCV volume is negative.',
                )

            if volume_value == 0 and high_value is not None and low_value is not None and high_value != low_value:
                self._record_ohlcv_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='zero_volume_with_price_range', severity='warning', field='volume',
                    asset=asset, row=row, trading_date=trade_date,
                    details='OHLCV volume is zero but the trading range is non-flat.',
                )

            if volume_value == 0 and open_value == high_value == low_value == close_value:
                self._record_ohlcv_issue(
                    writer, counters, table_counters, field_counters,
                    issue_type='suspension_like_flat_zero_volume_day', severity='info', field='volume',
                    asset=asset, row=row, trading_date=trade_date,
                    details='OHLCV row looks like a suspension-style flat day with zero volume.',
                )

    def _iter_contiguous_gaps(self, expected_dates, actual_dates):
        gap_start = None
        previous_missing = None
        count = 0
        for trading_date in expected_dates:
            if trading_date not in actual_dates:
                if gap_start is None:
                    gap_start = trading_date
                previous_missing = trading_date
                count += 1
                continue
            if gap_start is not None:
                yield gap_start, previous_missing, count
                gap_start = None
                previous_missing = None
                count = 0
        if gap_start is not None:
            yield gap_start, previous_missing, count

    def _iter_target_date_windows(self, ordered_dates, target_dates):
        target_dates = set(target_dates)
        window_dates = []
        for trading_date in ordered_dates:
            if trading_date in target_dates:
                window_dates.append(trading_date)
                continue
            if window_dates:
                yield window_dates[0], window_dates[-1], list(window_dates)
                window_dates = []
        if window_dates:
            yield window_dates[0], window_dates[-1], list(window_dates)

    def _prefetch_chunk_assets(self):
        """Chunk size for the bulk prefetch, read per run so tuning needs no code change.

        Falls back to ``DEFAULT_PREFETCH_CHUNK_ASSETS`` for anything unusable rather than
        silently running with a chunk of zero or a string: a prefetch that fetched one asset
        at a time would be the slow path wearing a fast path's clothes, and it would still
        produce byte-identical output, so no equivalence check would notice.
        """
        raw = getattr(settings, 'DQ_PREFETCH_CHUNK_ASSETS', DEFAULT_PREFETCH_CHUNK_ASSETS)
        try:
            size = int(raw)
        except (TypeError, ValueError):
            return DEFAULT_PREFETCH_CHUNK_ASSETS
        return size if size > 0 else DEFAULT_PREFETCH_CHUNK_ASSETS

    def _prefetch_chunk_size(self, total_sessions):
        """Assets per prefetch chunk, scaled so retained rows stay roughly constant.

        ``DEFAULT_PREFETCH_CHUNK_ASSETS`` is calibrated at
        ``PREFETCH_CHUNK_REFERENCE_SESSIONS``; a window four times as long gets a quarter
        of the assets per chunk, because the chunk holds one row set per session. At or
        below the reference window the default is returned unchanged, so the measured
        six-month behaviour is what the six-month run produced.

        The session count is passed in from the run's already-loaded trading calendar --
        computing it here would put another scan inside the phase this tunes.
        """
        base = self._prefetch_chunk_assets()
        sessions = max(int(total_sessions or 0), 1)
        if sessions <= PREFETCH_CHUNK_REFERENCE_SESSIONS:
            return base
        scaled = base * PREFETCH_CHUNK_REFERENCE_SESSIONS // sessions
        return max(PREFETCH_CHUNK_MIN_ASSETS, min(base, scaled))

    def _iter_assets_with_scans(self, assets, start_date, end_date, technical_indicators, total_sessions):
        """Yield ``(asset, scans)`` with one bulk prefetch per chunk of assets.

        A generator rather than a prefetch dict for the whole universe, so one chunk's row
        sets are released before the next is fetched: the loop body below stays exactly as
        it was, and peak memory stays one chunk instead of one history.

        Prefetch time is accumulated here because the two-year penalty could not be
        attributed from outside. **The residual is in the reads, not the loop body** -- the
        replay that reported the bulk read as 6.85 s cheaper was wrong, and its own noise
        floor was the same order as the effect. The corrected numbers, the sub-timer split
        and the caveats are in the module comment above this class; the short version is that
        the bulk prefetch front-loads ~9.0 M row fetches and then leaves the link idle while
        the per-asset queries it replaced interleaved I/O with the Python work that follows.
        """
        self._prefetch_seconds = 0.0
        for chunk in _chunked(assets, self._prefetch_chunk_size(total_sessions)):
            chunk_started = perf_counter()
            scans_by_asset = self._prefetch_asset_scans(chunk, start_date, end_date, technical_indicators)
            self._prefetch_seconds += perf_counter() - chunk_started
            for asset in chunk:
                yield asset, scans_by_asset[asset.id]

    def _prefetch_asset_scans(self, assets, start_date, end_date, technical_indicators):
        """Read in bulk what the per-asset loop used to query ~10 times per asset.

        Measured 2026-11-12 on ``2026-05-01 .. 2026-11-06 --effective-universe-only``: the
        per-asset phase was **149.0 s of a 165 s run** -- 90% of the gate, not the "at most
        half" an earlier triage note assumed. Each asset paid one OHLCV read, three
        cross-table reads and six feature-continuity reads, every one of them a separate
        round trip over the WSL2-to-NAS link, which the ``db_scans`` profile puts at ~99 ms
        per query. Chunked bulk reads turn ~10 queries per asset into 8 per chunk of
        ``PREFETCH_CHUNK_ASSETS`` assets.

        The per-asset date bounds stay exactly as they were, applied in Python to the rows
        this returns: the callers filter to each asset's own ``min_date``/``max_date``, so
        the detail rows must come out byte-identical -- which is the gate this rewrite is
        checked against, not a speed number. ``TechnicalIndicator`` is filtered on
        ``timestamp__date`` rather than a raw ``timestamp`` column: the two bounds are
        equivalent because both resolve through ``TIME_ZONE`` (``apps/core/date_floor.py``),
        and carrying the instant as well cost a measured 5.4 s over 9.0 M rows -- two thirds
        of the whole bulk-side penalty at a two-year window.

        Not ``.iterator()`` and not one unbounded ``list()``: see ``apps/core/db_scans.py``
        for both measurements.
        """
        asset_ids = [asset.id for asset in assets]

        def _grouped(queryset):
            grouped = defaultdict(list)
            for row in self._run_with_database_retry(
                lambda: list(queryset), action='bulk prefetch for the per-asset phase'
            ):
                grouped[row['asset_id']].append(row)
            return grouped

        scans_by_ohlcv = _grouped(
            OHLCV.objects.filter(asset_id__in=asset_ids, date__gte=start_date, date__lte=end_date)
            .order_by('asset_id', 'date')
            .values('asset_id', 'date', 'open', 'high', 'low', 'close', 'adj_close', 'volume', 'amount'),
        )
        scans_by_factor_date = _grouped(
            FactorScore.objects.filter(
                asset_id__in=asset_ids,
                date__gte=start_date,
                date__lte=end_date,
                mode=FactorScore.FactorMode.COMPOSITE,
            ).order_by('asset_id', 'date').values('asset_id', 'date'),
        )
        scans_by_fundamental = _grouped(
            FundamentalFactorSnapshot.objects.filter(
                asset_id__in=asset_ids, date__gte=start_date, date__lte=end_date
            ).order_by('asset_id', 'date').values('asset_id', 'date', *FUNDAMENTAL_CONTINUITY_FIELDS),
        )
        scans_by_capital_flow = _grouped(
            CapitalFlowSnapshot.objects.filter(
                asset_id__in=asset_ids, date__gte=start_date, date__lte=end_date
            ).order_by('asset_id', 'date').values('asset_id', 'date', *CAPITAL_FLOW_FIELDS),
        )
        scans_by_moneyflow = _grouped(
            AssetMoneyFlowSnapshot.objects.filter(
                asset_id__in=asset_ids, date__gte=start_date, date__lte=end_date
            ).order_by('asset_id', 'date').values('asset_id', 'date'),
        )
        scans_by_margin_window = _grouped(
            AssetMarginDetailSnapshot.objects.filter(
                asset_id__in=asset_ids, date__gte=start_date, date__lte=end_date
            ).order_by('asset_id', 'date').values('asset_id', 'date'),
        )
        scans_by_margin_history = _grouped(
            AssetMarginDetailSnapshot.objects.filter(
                asset_id__in=asset_ids, date__lte=end_date
            ).order_by('asset_id', 'date').values('asset_id', 'date', 'rzrqye'),
        )
        scans_by_technical = _grouped(
            TechnicalIndicator.objects.filter(
                asset_id__in=asset_ids,
                timestamp__gte=session_midnight(start_date),
                timestamp__lt=session_midnight(end_date + timedelta(days=1)),
                indicator_type__in=technical_indicators,
            ).order_by('asset_id', 'timestamp').values(
                'asset_id', 'timestamp__date', 'indicator_type', 'param_key', 'value'
            ),
        )

        ohlcv_fields = ('date', 'open', 'high', 'low', 'close', 'adj_close', 'volume', 'amount')
        scans = {}
        for asset_id in asset_ids:
            scans[asset_id] = {
                'ohlcv_rows': [
                    {name: row[name] for name in ohlcv_fields}
                    for row in scans_by_ohlcv.get(asset_id, [])
                ],
                'factor_dates': {row['date'] for row in scans_by_factor_date.get(asset_id, [])},
                'fundamental_rows': scans_by_fundamental.get(asset_id, []),
                'fundamental_dates': {row['date'] for row in scans_by_fundamental.get(asset_id, [])},
                'capital_flow_rows': scans_by_capital_flow.get(asset_id, []),
                'capital_flow_dates': {row['date'] for row in scans_by_capital_flow.get(asset_id, [])},
                'moneyflow_dates': {row['date'] for row in scans_by_moneyflow.get(asset_id, [])},
                'margin_window_dates': [row['date'] for row in scans_by_margin_window.get(asset_id, [])],
                'margin_history': [
                    (row['date'], row['rzrqye']) for row in scans_by_margin_history.get(asset_id, [])
                ],
                'technical_rows': scans_by_technical.get(asset_id, []),
            }
        return scans

    def _validate_cross_tables(self, asset, baseline_dates, writer, counters, table_counters, field_counters, scans):
        if not baseline_dates:
            return
        min_date = min(baseline_dates)
        max_date = max(baseline_dates)

        factor_dates = {gap_date for gap_date in scans['factor_dates'] if min_date <= gap_date <= max_date}
        fundamental_dates = {
            gap_date for gap_date in scans['fundamental_dates'] if min_date <= gap_date <= max_date
        }
        capital_flow_dates = {
            gap_date for gap_date in scans['capital_flow_dates'] if min_date <= gap_date <= max_date
        }

        checks = (
            (
                'missing_factor_score',
                'critical',
                'factor_score',
                '',
                factor_dates,
                'OHLCV exists for asset/date but required FactorScore row is missing.',
            ),
            (
                'missing_fundamental_snapshot',
                'warning',
                'fundamental_factor_snapshot',
                SNAPSHOT_ROW_FIELD,
                fundamental_dates,
                'OHLCV exists for asset/date but required FundamentalFactorSnapshot row is missing.',
            ),
            (
                'missing_capital_flow_snapshot',
                'warning',
                'capital_flow_snapshot',
                SNAPSHOT_ROW_FIELD,
                capital_flow_dates,
                'OHLCV exists for asset/date but required CapitalFlowSnapshot row is missing.',
            ),
        )
        # The newest date ANY asset carries a composite score for. A row missing after this
        # date means the factor pipeline simply has not reached that session yet, which is the
        # normal state of a gate run before the nightly chain finishes -- not a defect in the
        # data. Measured 2026-11-08: 499 assets x the last three sessions were reported as
        # critical for exactly this reason, and a gate that fires on the ordinary daily state
        # is a gate that gets ignored. A hole *before* the watermark stays critical.
        watermark = getattr(self, '_factor_score_watermark', _UNSET)
        if watermark is _UNSET:
            watermark = FactorScore.objects.filter(
                mode=FactorScore.FactorMode.COMPOSITE,
            ).aggregate(newest=Max('date'))['newest']
            self._factor_score_watermark = watermark

        for trading_date in sorted(baseline_dates):
            for issue_type, severity, table, field, available_dates, details in checks:
                if trading_date in available_dates:
                    continue
                issue_details = details
                if (issue_type == 'missing_factor_score'
                        and watermark is not None and trading_date > watermark):
                    issue_type = 'missing_factor_score_pipeline_lag'
                    severity = 'warning'
                    issue_details = (
                        f'No FactorScore row, and no asset has one after {watermark}: the '
                        'factor pipeline has not reached this session yet.'
                    )
                self._record_asset_cross_gap(
                    writer, counters, table_counters, field_counters,
                    issue_type=issue_type, severity=severity, table=table, field=field,
                    asset=asset, trading_date=trading_date,
                    details=issue_details,
                )

    def _validate_null_fields(self, assets, start_date, end_date, writer, counters, field_counters, reason_counters):
        asset_ids = [asset.id for asset in assets]
        self._validate_model_null_fields(
            FundamentalFactorSnapshot.objects.filter(asset_id__in=asset_ids, date__gte=start_date, date__lte=end_date).select_related('asset'),
            'fundamental_factor_snapshot', FUNDAMENTAL_FIELDS, 'warning', writer, counters, field_counters, reason_counters,
        )
        self._validate_capital_flow_null_fields(
            asset_ids,
            start_date,
            end_date,
            writer,
            counters,
            field_counters,
            reason_counters,
        )
        self._validate_model_null_fields(
            FactorScore.objects.filter(
                asset_id__in=asset_ids,
                date__gte=start_date,
                date__lte=end_date,
                mode=FactorScore.FactorMode.COMPOSITE,
            ).select_related('asset'),
            'factor_score', FACTOR_SCORE_FIELDS, 'warning', writer, counters, field_counters, reason_counters,
        )

    def _audit_fundamental_reconciliation(self, assets, start_date, end_date, floor_date, sample_size, sample_seed, writer, counters, table_counters, field_counters):
        sample_size = max(0, int(sample_size or 0))
        if sample_size == 0:
            return

        token = getattr(settings, 'TUSHARE_TOKEN', None)
        if not token:
            raise CommandError('TUSHARE_TOKEN is required when fundamental-reconciliation-sample-size is greater than 0.')

        asset_ids = [asset.id for asset in assets]
        numeric_field_filter = Q()
        for field in FUNDAMENTAL_FIELDS:
            numeric_field_filter |= Q(**{f'{field}__isnull': False})

        base_queryset = FundamentalFactorSnapshot.objects.filter(
            asset_id__in=asset_ids,
            date__gte=start_date,
            date__lte=end_date,
        ).filter(numeric_field_filter).select_related('asset').order_by('date', 'asset_id')

        sample_ids = self._reservoir_sample_queryset_ids(base_queryset, sample_size, sample_seed)
        if not sample_ids:
            writer.write_csv('fundamental_reconciliation_audit', FUNDAMENTAL_RECONCILIATION_FIELDNAMES, [])
            return

        sampled_rows = list(base_queryset.filter(pk__in=sample_ids).order_by('date', 'asset_id'))
        sampled_rows_by_asset = defaultdict(list)
        for row in sampled_rows:
            sampled_rows_by_asset[row.asset.id].append(row)

        pro = ts.pro_api(token)
        audit_rows = []
        for sampled_asset_rows in sampled_rows_by_asset.values():
            asset = sampled_asset_rows[0].asset
            sampled_dates = [row.date for row in sampled_asset_rows]
            expected_rows_by_date = {}
            fetch_error = None
            try:
                daily_df = self._fetch_fundamental_reconciliation_daily_basic(pro, asset.ts_code, floor_date, max(sampled_dates))
                fina_df = self._fetch_fundamental_reconciliation_fina_indicator(pro, asset.ts_code, floor_date, max(sampled_dates))
                expected_rows_by_date = {
                    payload['date']: payload
                    for payload in materialize_fundamental_snapshot_rows(sampled_dates, daily_df, fina_df)
                }
            except Exception as exc:
                fetch_error = str(exc)

            for row in sampled_asset_rows:
                stored_metadata = row.metadata or {}
                stored_values = {field: getattr(row, field) for field in FUNDAMENTAL_FIELDS}
                expected_payload = self._normalize_fundamental_audit_payload(expected_rows_by_date.get(row.date))
                mismatch_fields = []
                audit_status = 'matched'
                details = 'All audited fundamental fields match the upstream recomputation.'

                if fetch_error is not None:
                    audit_status = 'fetch_failed'
                    details = f'Upstream reconciliation fetch failed: {fetch_error}'
                    self._increment(counters, 'fundamental_reconciliation_fetch_failed', 'warning', 1)
                    table_counters[('fundamental_factor_snapshot', 'warning', 'fundamental_reconciliation_fetch_failed')] += 1
                    field_counters[('fundamental_factor_snapshot', SNAPSHOT_ROW_FIELD, 'fundamental_reconciliation_fetch_failed', 'warning')] += 1
                elif expected_payload is None:
                    audit_status = 'recompute_missing'
                    details = 'No recomputed FundamentalFactorSnapshot row was produced for this sampled date.'
                    self._increment(counters, 'fundamental_reconciliation_missing_recomputed_row', 'warning', 1)
                    table_counters[('fundamental_factor_snapshot', 'warning', 'fundamental_reconciliation_missing_recomputed_row')] += 1
                    field_counters[('fundamental_factor_snapshot', SNAPSHOT_ROW_FIELD, 'fundamental_reconciliation_missing_recomputed_row', 'warning')] += 1
                else:
                    for field in FUNDAMENTAL_FIELDS:
                        if stored_values[field] != expected_payload[field]:
                            mismatch_fields.append(field)
                    if mismatch_fields:
                        audit_status = 'mismatch'
                        self._increment(counters, 'fundamental_reconciliation_mismatch', 'warning', len(mismatch_fields))
                        table_counters[('fundamental_factor_snapshot', 'warning', 'fundamental_reconciliation_mismatch')] += len(mismatch_fields)
                        mismatch_detail_parts = []
                        for field in mismatch_fields:
                            field_counters[('fundamental_factor_snapshot', field, 'fundamental_reconciliation_mismatch', 'warning')] += 1
                            mismatch_detail_parts.append(f'{field}: stored={stored_values[field]} recomputed={expected_payload[field]}')
                        details = '; '.join(mismatch_detail_parts)

                audit_rows.append({
                    **self._metric_columns('feature_source', 'fundamental_snapshot', 'fundamental_upstream_reconciliation', 'sampled_asset_date'),
                    'audit_status': audit_status,
                    'asset_id': row.asset.id,
                    'asset_symbol': row.asset.symbol,
                    'asset_ts_code': row.asset.ts_code,
                    'asset_name': row.asset.name,
                    'date': row.date,
                    'stored_daily_basic_trade_date': stored_metadata.get('daily_basic_trade_date'),
                    'recomputed_daily_basic_trade_date': expected_payload['daily_basic_trade_date'] if expected_payload else None,
                    'stored_fina_indicator_ann_date': stored_metadata.get('fina_indicator_ann_date'),
                    'recomputed_fina_indicator_ann_date': expected_payload['fina_indicator_ann_date'] if expected_payload else None,
                    'stored_fina_indicator_end_date': stored_metadata.get('fina_indicator_end_date'),
                    'recomputed_fina_indicator_end_date': expected_payload['fina_indicator_end_date'] if expected_payload else None,
                    'mismatch_fields': ','.join(mismatch_fields),
                    'stored_pe': row.pe,
                    'recomputed_pe': expected_payload['pe'] if expected_payload else None,
                    'stored_pe_ttm': row.pe_ttm,
                    'recomputed_pe_ttm': expected_payload['pe_ttm'] if expected_payload else None,
                    'stored_pb': row.pb,
                    'recomputed_pb': expected_payload['pb'] if expected_payload else None,
                    'stored_total_share': row.total_share,
                    'recomputed_total_share': expected_payload['total_share'] if expected_payload else None,
                    'stored_float_share': row.float_share,
                    'recomputed_float_share': expected_payload['float_share'] if expected_payload else None,
                    'stored_free_share': row.free_share,
                    'recomputed_free_share': expected_payload['free_share'] if expected_payload else None,
                    'stored_total_mv': row.total_mv,
                    'recomputed_total_mv': expected_payload['total_mv'] if expected_payload else None,
                    'stored_circ_mv': row.circ_mv,
                    'recomputed_circ_mv': expected_payload['circ_mv'] if expected_payload else None,
                    'stored_roe': row.roe,
                    'recomputed_roe': expected_payload['roe'] if expected_payload else None,
                    'stored_roe_qoq': row.roe_qoq,
                    'recomputed_roe_qoq': expected_payload['roe_qoq'] if expected_payload else None,
                    'details': details,
                })

        writer.write_csv('fundamental_reconciliation_audit', FUNDAMENTAL_RECONCILIATION_FIELDNAMES, audit_rows)

    def _audit_technical_indicator_reconciliation(self, assets, start_date, end_date, technical_indicators, sample_size, sample_seed, writer, counters, table_counters, field_counters):
        sample_size = max(0, int(sample_size or 0))
        if sample_size == 0:
            return

        auditable_indicator_types = tuple(
            indicator_type
            for indicator_type in technical_indicators
            if indicator_type != 'RS_SCORE'
        )
        if not auditable_indicator_types:
            writer.write_csv('technical_indicator_reconciliation_audit', TECHNICAL_INDICATOR_RECONCILIATION_FIELDNAMES, [])
            return

        asset_ids = [asset.id for asset in assets]
        base_queryset = TechnicalIndicator.objects.filter(
            asset_id__in=asset_ids,
            timestamp__gte=session_midnight(start_date),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
            indicator_type__in=auditable_indicator_types,
        ).select_related('asset').order_by('timestamp', 'asset_id', 'indicator_type', 'pk')

        sample_ids = self._reservoir_sample_queryset_ids(base_queryset, sample_size, sample_seed)
        if not sample_ids:
            writer.write_csv('technical_indicator_reconciliation_audit', TECHNICAL_INDICATOR_RECONCILIATION_FIELDNAMES, [])
            return

        sampled_rows = list(base_queryset.filter(pk__in=sample_ids).order_by('timestamp', 'asset_id', 'indicator_type', 'pk'))
        sampled_rows_by_asset = defaultdict(list)
        for row in sampled_rows:
            sampled_rows_by_asset[row.asset.id].append(row)

        recompute_command = TechnicalIndicatorBackfillCommand()
        audit_rows = []
        for sampled_asset_rows in sampled_rows_by_asset.values():
            asset = sampled_asset_rows[0].asset
            sampled_dates = [timezone.localtime(row.timestamp).date() for row in sampled_asset_rows]
            sampled_indicator_types = tuple(sorted({row.indicator_type for row in sampled_asset_rows}))
            recomputed_values = {}
            recompute_error = None
            try:
                df = recompute_command._load_ohlcv_df(asset.id, max(sampled_dates))
                if not df.empty:
                    recomputed_rows = recompute_command._build_rows(
                        asset,
                        df,
                        min(sampled_dates),
                        max(sampled_dates),
                        sampled_indicator_types,
                    )
                    recomputed_values = {
                        (
                            timezone.localtime(technical_row.timestamp).date(),
                            technical_row.indicator_type,
                            self._technical_indicator_parameters_key(
                                technical_row.indicator_type, technical_row.parameters
                            ),
                        ): technical_row.value
                        for technical_row in recomputed_rows
                    }
            except Exception as exc:
                recompute_error = str(exc)

            for row in sampled_asset_rows:
                parameters = dict(row.parameters or {})
                variant_name = self._technical_indicator_variant_name(row.indicator_type, parameters)
                recomputed_value = None
                audit_status = 'matched'
                details = 'Stored TechnicalIndicator matches the OHLCV replay.'
                if recompute_error is not None:
                    audit_status = 'recompute_failed'
                    details = f'OHLCV replay failed: {recompute_error}'
                    issue_type = 'technical_indicator_reconciliation_recompute_failed'
                    self._increment(counters, issue_type, 'warning', 1)
                    table_counters[('technical_indicator', 'warning', issue_type)] += 1
                    field_counters[('technical_indicator', variant_name, issue_type, 'warning')] += 1
                else:
                    recomputed_value = recomputed_values.get(
                        (
                            timezone.localtime(row.timestamp).date(),
                            row.indicator_type,
                            self._technical_indicator_parameters_key(
                                row.indicator_type, parameters
                            ),
                        )
                    )
                    if recomputed_value is None:
                        audit_status = 'recompute_missing'
                        details = 'No recomputed TechnicalIndicator row was produced for this sampled indicator variant.'
                        issue_type = 'technical_indicator_reconciliation_missing_recomputed_row'
                        self._increment(counters, issue_type, 'warning', 1)
                        table_counters[('technical_indicator', 'warning', issue_type)] += 1
                        field_counters[('technical_indicator', variant_name, issue_type, 'warning')] += 1
                    elif row.value != recomputed_value:
                        audit_status = 'mismatch'
                        details = f'OHLCV replay mismatch: stored={row.value} recomputed={recomputed_value}.'
                        issue_type = 'technical_indicator_reconciliation_mismatch'
                        self._increment(counters, issue_type, 'warning', 1)
                        table_counters[('technical_indicator', 'warning', issue_type)] += 1
                        field_counters[('technical_indicator', variant_name, issue_type, 'warning')] += 1

                audit_rows.append({
                    **self._metric_columns('feature_source', variant_name, 'technical_indicator_reconciliation', 'sampled_indicator_row'),
                    'audit_status': audit_status,
                    'asset_id': row.asset.id,
                    'asset_symbol': row.asset.symbol,
                    'asset_ts_code': row.asset.ts_code,
                    'asset_name': row.asset.name,
                    'date': timezone.localtime(row.timestamp).date(),
                    'indicator_type': row.indicator_type,
                    'parameters': parameters,
                    'stored_value': row.value,
                    'recomputed_value': recomputed_value,
                    'details': details,
                })

        writer.write_csv('technical_indicator_reconciliation_audit', TECHNICAL_INDICATOR_RECONCILIATION_FIELDNAMES, audit_rows)

    def _normalize_fundamental_audit_payload(self, payload):
        if payload is None:
            return None

        normalized_payload = dict(payload)
        for field in FUNDAMENTAL_FIELDS:
            normalized_payload[field] = self._round_fundamental_audit_value(field, normalized_payload.get(field))
        return normalized_payload

    def _round_fundamental_audit_value(self, field, value):
        if value is None:
            return None

        decimal_places = getattr(FundamentalFactorSnapshot._meta.get_field(field), 'decimal_places', None)
        if decimal_places is None:
            return value

        quantizer = Decimal('1').scaleb(-decimal_places)
        return Decimal(str(value)).quantize(quantizer)

    def _reservoir_sample_queryset_ids(self, queryset, sample_size, sample_seed):
        sample = []
        rng = random.Random(sample_seed)
        for index, pk in enumerate(queryset.values_list('pk', flat=True).iterator(chunk_size=5000), start=1):
            if len(sample) < sample_size:
                sample.append(pk)
                continue
            replacement_index = rng.randint(1, index)
            if replacement_index <= sample_size:
                sample[replacement_index - 1] = pk
        return sample

    def _fetch_fundamental_reconciliation_daily_basic(self, pro, ts_code, start_date, end_date):
        fields = 'trade_date,pe,pe_ttm,pb,total_share,float_share,free_share,total_mv,circ_mv'
        daily_df = self._call_reconciliation_tushare(
            lambda: pro.daily_basic(
                ts_code=ts_code,
                start_date=start_date.strftime('%Y%m%d'),
                end_date=end_date.strftime('%Y%m%d'),
                fields=fields,
            ),
            f'fundamental_reconciliation_daily_basic:{ts_code}:{start_date}:{end_date}',
        )
        return normalize_daily_basic_frame(daily_df)

    def _fetch_fundamental_reconciliation_fina_indicator(self, pro, ts_code, start_date, end_date):
        frames = []
        fetch_start = start_date - timedelta(days=FUNDAMENTAL_RECONCILIATION_FINA_LOOKBACK_DAYS)
        for window_start, window_end in iter_date_windows(fetch_start, end_date):
            frame = self._call_reconciliation_tushare(
                lambda ws=window_start, we=window_end: pro.fina_indicator(
                    ts_code=ts_code,
                    start_date=ws.strftime('%Y%m%d'),
                    end_date=we.strftime('%Y%m%d'),
                    fields='ann_date,end_date,roe',
                ),
                f'fundamental_reconciliation_fina_indicator:{ts_code}:{window_start}:{window_end}',
            )
            if frame is not None and not frame.empty:
                frames.append(frame)
        if not frames:
            return None
        return pd.concat(frames, ignore_index=True)

    def _call_reconciliation_tushare(self, fn, label):
        attempts = 0
        request_sleep_seconds = float(getattr(settings, 'FUNDAMENTAL_BACKFILL_REQUEST_SLEEP_SECONDS', 0.35))
        retry_sleep_seconds = float(getattr(settings, 'FUNDAMENTAL_BACKFILL_RETRY_SLEEP_SECONDS', 65.0))
        while True:
            try:
                result = fn()
                if request_sleep_seconds > 0:
                    time.sleep(request_sleep_seconds)
                return result
            except Exception as exc:
                attempts += 1
                if '频率超限' not in str(exc) or attempts >= 5:
                    raise
                self.stdout.write(
                    self.style.WARNING(
                        f'{label}: TuShare rate limit encountered, sleeping {retry_sleep_seconds:.0f}s before retry {attempts}/5.'
                    )
                )
                time.sleep(retry_sleep_seconds)

    def _validate_capital_flow_null_fields(self, asset_ids, start_date, end_date, writer, counters, field_counters, reason_counters):
        # _classify_capital_flow_null reads only asset_id and date, so neither the join
        # nor the full model rows are needed. Bulk list() rather than .iterator(): the
        # loops below retain every row in a dict anyway, so a chunked iterator saved no
        # memory and only cost PostgreSQL the parallel plan.
        queryset = CapitalFlowSnapshot.objects.filter(
            asset_id__in=asset_ids,
            date__gte=start_date,
            date__lte=end_date,
        )
        if not queryset.filter(Q(main_force_net_5d__isnull=True) | Q(margin_balance_change_5d__isnull=True)).exists():
            return

        moneyflow_dates_by_asset = defaultdict(set)
        moneyflow_rows = list(AssetMoneyFlowSnapshot.objects.filter(
            asset_id__in=asset_ids,
            date__gte=start_date,
            date__lte=end_date,
        ).order_by().values_list('asset_id', 'date'))
        for asset_id, trading_date in moneyflow_rows:
            moneyflow_dates_by_asset[asset_id].add(trading_date)
        del moneyflow_rows

        margin_history_by_asset = defaultdict(lambda: {'index_by_date': {}, 'rzrqye': []})
        # order_by('asset_id', 'date') is semantic here, not Meta.ordering: the history
        # list is appended in date order and index_by_date maps to positions in it.
        margin_rows = list(AssetMarginDetailSnapshot.objects.filter(
            asset_id__in=asset_ids,
            date__lte=end_date,
        ).order_by('asset_id', 'date').values_list('asset_id', 'date', 'rzrqye'))
        for asset_id, trading_date, rzrqye in margin_rows:
            history = margin_history_by_asset[asset_id]
            history['index_by_date'][trading_date] = len(history['rzrqye'])
            history['rzrqye'].append(rzrqye)
        del margin_rows

        for field in CAPITAL_FLOW_FIELDS:
            null_rows = list(queryset.filter(**{f'{field}__isnull': True}).values('asset_id', 'date'))
            for row in null_rows:
                issue_type, reason, details = self._classify_capital_flow_null(
                    field,
                    row['asset_id'],
                    row['date'],
                    moneyflow_dates_by_asset,
                    margin_history_by_asset,
                )
                self._increment(counters, f'capital_flow_snapshot.{field}.{issue_type}', 'warning', 1)
                field_counters[('capital_flow_snapshot', field, issue_type, 'warning')] += 1
                reason_counters[('capital_flow_snapshot', field, reason, 'warning')] += 1
            del null_rows

    def _classify_capital_flow_null(self, field, asset_id, trading_date, moneyflow_dates_by_asset, margin_history_by_asset):
        if field == 'main_force_net_5d':
            if trading_date not in moneyflow_dates_by_asset.get(asset_id, set()):
                return (
                    EXPECTED_FIELD_NULL_ISSUE_TYPE,
                    'missing_moneyflow_source_row',
                    'main_force_net_5d is NULL because no same-day AssetMoneyFlowSnapshot exists.',
                )
            return (
                SUSPICIOUS_FIELD_NULL_ISSUE_TYPE,
                'unexpected_null_with_moneyflow_source_row',
                'main_force_net_5d is NULL despite a same-day AssetMoneyFlowSnapshot being present.',
            )

        margin_history = margin_history_by_asset.get(asset_id)
        if not margin_history or trading_date not in margin_history['index_by_date']:
            return (
                EXPECTED_FIELD_NULL_ISSUE_TYPE,
                'missing_margin_detail_source_row',
                'margin_balance_change_5d is NULL because no same-day AssetMarginDetailSnapshot exists.',
            )

        row_index = margin_history['index_by_date'][trading_date]
        if row_index < 5:
            return (
                EXPECTED_FIELD_NULL_ISSUE_TYPE,
                'margin_diff_5_warmup_insufficient',
                f'margin_balance_change_5d is NULL because only {row_index + 1} AssetMarginDetailSnapshot observations exist by this date; diff(5) requires at least 6.',
            )

        same_day_balance = margin_history['rzrqye'][row_index]
        if same_day_balance is None:
            return (
                EXPECTED_FIELD_NULL_ISSUE_TYPE,
                'same_day_margin_balance_null',
                'margin_balance_change_5d is NULL because same-day AssetMarginDetailSnapshot.rzrqye is NULL.',
            )

        fifth_prior_balance = margin_history['rzrqye'][row_index - 5]
        if fifth_prior_balance is None:
            return (
                EXPECTED_FIELD_NULL_ISSUE_TYPE,
                'fifth_prior_margin_balance_null',
                'margin_balance_change_5d is NULL because the 5th prior AssetMarginDetailSnapshot.rzrqye is NULL.',
            )

        return (
            SUSPICIOUS_FIELD_NULL_ISSUE_TYPE,
            'unexpected_null_with_margin_source_inputs',
            'margin_balance_change_5d is NULL despite same-day and 5th-prior AssetMarginDetailSnapshot.rzrqye inputs being present.',
        )

    def _validate_macro_null_fields(self, start_date, end_date, writer, counters, table_counters, field_counters, reason_counters):
        earliest_relevant_snapshot_date = (
            MacroSnapshot.objects.filter(date__lte=start_date)
            .order_by('-date')
            .values_list('date', flat=True)
            .first()
        ) or start_date
        queryset = MacroSnapshot.objects.filter(
            date__gte=earliest_relevant_snapshot_date,
            date__lte=end_date,
        ).order_by('date')
        for field in MACRO_FIELDS:
            field_rows = queryset
            history_start = MACRO_FIELD_HISTORY_STARTS.get(field)
            if history_start is not None:
                field_rows = field_rows.filter(date__gte=history_start)
            missing_dates = list(field_rows.filter(**{f'{field}__isnull': True}).values_list('date', flat=True))
            if not missing_dates:
                continue
            reason_counters[('macro_snapshot', field, 'field_null', 'warning')] += len(missing_dates)
            for trading_date in missing_dates:
                self._record_date_issue(
                    writer,
                    counters,
                    table_counters,
                    field_counters,
                    issue_type='missing_macro_field',
                    severity='warning',
                    table='macro_snapshot',
                    field=field,
                    trading_date=trading_date,
                    details=f'{field} is NULL on MacroSnapshot {trading_date}.',
                )

        # A column NULL on the newest N snapshots is not a per-date gap: the feed has stopped
        # delivering it. Per-date warnings above cannot say that, and stale_macro_snapshot only
        # looks at the snapshot DATE -- a row that arrives with NULL yields passes it.
        # MacroSnapshot is already a module-level import; re-importing it here would make
        # it local to this function and break the method's very first line.
        from apps.macro.models import macro_column_outage, macro_month_alignment
        from apps.macro.providers import (
            CRITICAL_MACRO_FIELDS,
            YIELD_TENOR_SPECS,
            yield_cross_check_failures,
        )

        tenor_error_keys = {field: error_key for _, field, error_key in YIELD_TENOR_SPECS}
        fields = list(dict.fromkeys(
            [*CRITICAL_MACRO_FIELDS, *[field for _, field, _ in YIELD_TENOR_SPECS]]
        ))
        dark = macro_column_outage(fields, consecutive=MACRO_OUTAGE_CONSECUTIVE_MONTHS)
        newest_row = (
            MacroSnapshot.objects.order_by('-date').values('date', 'metadata').first()
        )
        newest = (newest_row or {}).get('date')
        # The second opinion is recorded at sync time; surfacing it here is what makes a
        # divergence visible instead of sitting in metadata that nobody reads.
        cross_check_reason = yield_cross_check_failures((newest_row or {}).get('metadata'))
        if cross_check_reason:
            self._record_date_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='yield_cross_check_mismatch',
                severity='warning',
                table='macro_snapshot',
                field='yield_curve',
                trading_date=newest,
                details=f'{cross_check_reason}.',
            )
        for field, metadata in dark.items():
            error_key = tenor_error_keys.get(field, field)
            error_class = (metadata.get('error_classes') or {}).get(error_key)
            note = ''
            if error_class == 'entitlement':
                note = (f'; the provider recorded an entitlement error for {error_key} '
                        '(the token tier cannot read this interface)')
            self._record_date_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='macro_column_outage',
                severity='critical',
                table='macro_snapshot',
                field=field,
                trading_date=newest,
                details=(
                    f'{field} is NULL on the {MACRO_OUTAGE_CONSECUTIVE_MONTHS} most recent '
                    f'MacroSnapshot rows (through {newest}){note}.'
                ),
            )

        # Lag-0 alignment: the row date names the data month and metadata['month'] /
        # metadata['field_months'] must say so (the live sync writes both). Before this,
        # a row silently carried whatever month the provider returned -- 2026-05 shipped
        # March CPI and nothing recorded it -- and a NULL past its publication lag looked
        # identical to "not published yet".
        alignment_start_raw = getattr(settings, 'MACRO_ALIGNMENT_START', None)
        alignment_start = (
            date.fromisoformat(alignment_start_raw)
            if isinstance(alignment_start_raw, str) and alignment_start_raw else None
        )
        alignment = macro_month_alignment(
            queryset.values('date', 'metadata', *MACRO_FIELDS),
            today=timezone.localdate(),
            start=alignment_start,
        )
        for day_key, mismatch in alignment.get('month_key_mismatch', {}).items():
            self._record_date_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='macro_month_misalignment',
                severity='critical',
                table='macro_snapshot',
                field='metadata.month',
                trading_date=date.fromisoformat(day_key),
                details=(
                    f'month_key_mismatch: MacroSnapshot {day_key} records '
                    f'metadata.month={mismatch["recorded"]!r}; expected '
                    f'{mismatch["expected"]} (the row date is the data month).'
                ),
            )
        for row_field_key, mismatch in alignment.get('field_month_mismatch', {}).items():
            day_key, field = row_field_key.split(':', 1)
            self._record_date_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='macro_month_misalignment',
                severity='critical',
                table='macro_snapshot',
                field=field,
                trading_date=date.fromisoformat(day_key),
                details=(
                    f'field_month_mismatch: {field} on MacroSnapshot {day_key} records '
                    f'field_months={mismatch["recorded"]!r}; expected '
                    f'{mismatch["expected"]} (the row date is the data month).'
                ),
            )
        for row_field_key, overdue in alignment.get('release_overdue', {}).items():
            day_key, field = row_field_key.split(':', 1)
            self._record_date_issue(
                writer,
                counters,
                table_counters,
                field_counters,
                issue_type='macro_month_misalignment',
                severity='critical',
                table='macro_snapshot',
                field=field,
                trading_date=date.fromisoformat(day_key),
                details=(
                    f'release_overdue: {field} is NULL on MacroSnapshot {day_key} although '
                    f'the {overdue["lag_days"]}-day publication lag has passed; the value '
                    f'is missing, not unpublished.'
                ),
            )

    def _validate_default_buckets(self, assets, start_date, end_date, technical_indicators, writer, counters, field_counters, reason_counters):
        asset_ids = [asset.id for asset in assets]
        factor_queryset = FactorScore.objects.filter(
            asset_id__in=asset_ids,
            date__gte=start_date,
            date__lte=end_date,
            mode=FactorScore.FactorMode.COMPOSITE,
        ).select_related('asset')
        self._validate_model_value_fields(
            factor_queryset,
            'factor_score',
            FACTOR_NEUTRAL_DEFAULT_FIELDS,
            Decimal('0.5'),
            'neutral_default_value',
            'info',
            writer,
            counters,
            field_counters,
            reason_counters,
            'neutral_default_or_fallback',
        )

        technical_queryset = TechnicalIndicator.objects.filter(
            asset_id__in=asset_ids,
            timestamp__gte=session_midnight(start_date),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
            indicator_type__in=technical_indicators,
            value=Decimal('0.5'),
        ).select_related('asset')
        technical_count = self._run_with_database_retry(
            technical_queryset.count,
            action='counting neutral-default technical indicators',
        )
        if technical_count:
            self._increment(counters, 'technical_indicator.neutral_default_value', 'info', technical_count)
            field_counters[('technical_indicator', ','.join(technical_indicators), 'neutral_default_value', 'info')] += technical_count
            reason_counters[('technical_indicator', ','.join(technical_indicators), 'neutral_default_or_fallback', 'info')] += technical_count


    def _validate_model_null_fields(self, queryset, table, fields, severity, writer, counters, field_counters, reason_counters):
        for field in fields:
            null_queryset = queryset.filter(**{f'{field}__isnull': True})
            count = null_queryset.count()
            if not count:
                continue
            self._increment(counters, f'{table}.{field}.null', severity, count)
            field_counters[(table, field, 'field_null', severity)] += count
            reason_counters[(table, field, self._null_reason(table, field), severity)] += count

    def _validate_model_value_fields(self, queryset, table, fields, value, issue_type, severity, writer, counters, field_counters, reason_counters, reason):
        for field in fields:
            value_queryset = queryset.filter(**{field: value})
            count = value_queryset.count()
            if not count:
                continue
            self._increment(counters, f'{table}.{field}.{issue_type}', severity, count)
            field_counters[(table, field, issue_type, severity)] += count
            reason_counters[(table, field, reason, severity)] += count

    def _null_reason(self, table, field):
        if table == 'fundamental_factor_snapshot' and field in {'roe', 'roe_qoq'}:
            return 'missing_or_not_yet_disclosed_financial_report'
        if table == 'factor_score':
            return 'missing_component_input_or_uncomputed_score'
        return 'field_null'

    def _dependency_gap_report_name(self, table):
        return {
            'factor_score': 'factor_score_gaps',
        }.get(table)

    def _record_asset_cross_gap(self, writer, counters, table_counters, field_counters, issue_type, severity, table, field, asset, trading_date, details):
        self._increment(counters, issue_type, severity, 1)
        table_counters[(table, severity, issue_type)] += 1
        field_counters[(table, field, issue_type, severity)] += 1
        report_name = self._dependency_gap_report_name(table)
        if report_name is None:
            return
        metric_name = table if field == SNAPSHOT_ROW_FIELD else field or table
        writer.write_detail(report_name, {
            **self._metric_columns(table, metric_name, issue_type, 'asset_date'),
            'issue_type': issue_type,
            'severity': severity,
            'required_table': table,
            'field': field,
            'asset_id': asset.id,
            'asset_symbol': asset.symbol,
            'asset_ts_code': asset.ts_code,
            'asset_name': asset.name,
            'date': trading_date,
            'details': details,
        })

    def _record_date_issue(self, writer, counters, table_counters, field_counters, issue_type, severity, table, field, trading_date, details):
        self._increment(counters, issue_type, severity, 1)
        table_counters[(table, severity, issue_type)] += 1
        field_counters[(table, field, issue_type, severity)] += 1
        writer.write_detail('macro_snapshot_gaps', {
            **self._metric_columns('macro_snapshot', field or table, issue_type, 'trade_date'),
            'issue_type': issue_type,
            'severity': severity,
            'required_table': table,
            'field': field,
            'date': trading_date,
            'details': details,
        })

    def _record_ohlcv_issue(self, writer, counters, table_counters, field_counters, issue_type, severity, field, asset, row, trading_date, details):
        self._increment(counters, issue_type, severity, 1)
        table_counters[('ohlcv', severity, issue_type)] += 1
        field_counters[('ohlcv', field, issue_type, severity)] += 1
        writer.write_detail('ohlcv_price_anomalies', {
            **self._metric_columns('ohlcv', 'daily_bar', issue_type, 'asset_date'),
            'issue_type': issue_type,
            'severity': severity,
            'asset_id': asset.id,
            'asset_symbol': asset.symbol,
            'asset_ts_code': asset.ts_code,
            'asset_name': asset.name,
            'date': trading_date,
            'field': field,
            'open': row.get('open'),
            'high': row.get('high'),
            'low': row.get('low'),
            'close': row.get('close'),
            'adj_close': row.get('adj_close'),
            'volume': row.get('volume'),
            'amount': row.get('amount'),
            'details': details,
        })

    def _record_listing_issue(self, writer, counters, table_counters, field_counters, issue_type, severity, asset, first_observed, last_observed, details, field='list_date', trading_date=None):
        self._increment(counters, issue_type, severity, 1)
        table_counters[('asset', severity, issue_type)] += 1
        field_counters[('asset', field, issue_type, severity)] += 1
        writer.write_detail('asset_lifecycle_issues', {
            **self._metric_columns('asset_lifecycle', field or 'asset', issue_type, 'asset_lifecycle'),
            'issue_type': issue_type,
            'severity': severity,
            'asset_id': asset.id,
            'asset_symbol': asset.symbol,
            'asset_ts_code': asset.ts_code,
            'asset_name': asset.name,
            'listing_status': asset.listing_status,
            'list_date': asset.list_date,
            'delist_date': asset.delist_date,
            'field_name': field,
            'first_observed_date': first_observed,
            'last_observed_date': last_observed,
            'details': details,
        })

    def _record_source_asof_issue(self, writer, counters, table_counters, field_counters, issue_type, severity, table, asset, trading_date, source_field, source_date, details):
        self._increment(counters, issue_type, severity, 1)
        table_counters[(table, severity, issue_type)] += 1
        field_counters[(table, source_field, issue_type, severity)] += 1
        writer.write_detail('feature_source_asof_issues', {
            **self._metric_columns('feature_source_alignment', f'{table}.{source_field}', issue_type, 'asset_date'),
            'issue_type': issue_type,
            'severity': severity,
            'table': table,
            'asset_id': asset.id,
            'asset_symbol': asset.symbol,
            'asset_ts_code': asset.ts_code,
            'asset_name': asset.name,
            'date': trading_date,
            'source_field': source_field,
            'source_date': source_date,
            'details': details,
        })

    def _build_effective_universe_bitmaps(self, effective_universe_by_date):
        asset_ids = sorted({asset_id for asset_ids in effective_universe_by_date.values() for asset_id in asset_ids})
        bit_positions = {asset_id: index for index, asset_id in enumerate(asset_ids)}
        bitmaps = {}
        for trading_date, asset_ids_for_date in effective_universe_by_date.items():
            mask = 0
            for asset_id in asset_ids_for_date:
                mask |= 1 << bit_positions[asset_id]
            bitmaps[trading_date] = mask
        return asset_ids, bit_positions, bitmaps

    def _set_feature_presence(self, feature_bitmaps, feature_name, trading_date, asset_id, bit_positions):
        position = bit_positions.get(asset_id)
        if position is None:
            return
        feature_bitmaps[feature_name][trading_date] |= 1 << position

    def _percentile_from_sorted(self, values, ratio):
        if not values:
            return ''
        index = int(round((len(values) - 1) * ratio))
        return values[index]

    def _distribution_buckets(self, values):
        buckets = {
            'bucket_0_20': 0,
            'bucket_20_40': 0,
            'bucket_40_60': 0,
            'bucket_60_80': 0,
            'bucket_80_100': 0,
        }
        for value in values:
            if value <= 0.2:
                buckets['bucket_0_20'] += 1
            elif value <= 0.4:
                buckets['bucket_20_40'] += 1
            elif value <= 0.6:
                buckets['bucket_40_60'] += 1
            elif value <= 0.8:
                buckets['bucket_60_80'] += 1
            else:
                buckets['bucket_80_100'] += 1
        return buckets

    def _write_effective_universe_daily_coverage(self, writer, start_date, end_date, trading_dates, effective_universe_by_date, technical_indicators, counters, table_counters, field_counters):
        union_asset_ids, bit_positions, membership_bitmaps = self._build_effective_universe_bitmaps(effective_universe_by_date)
        feature_bitmaps = {field: defaultdict(int) for field in DAILY_COVERAGE_FIELDS}
        if not union_asset_ids:
            writer.write_csv('effective_universe_daily_coverage', writer.fieldnames_for('effective_universe_daily_coverage'), [])
            return

        asset_map = Asset.objects.in_bulk(union_asset_ids)

        # Each scan below is a windowed BULK fetch, not .iterator(chunk_size=...). A chunked
        # iterator opens a named server-side cursor and PostgreSQL will not use a parallel
        # plan through one: the same 5.7M-row RSI query measured 86.1s bulk against still
        # unfinished at 432s through a cursor (apps/core/db_scans.py records both). Windowing
        # bounds peak RSS to one quarter rather than one 16-year frame.
        #
        # .order_by() still CLEARS the model's default Meta.ordering. These loops only OR
        # bits into feature_bitmaps (order-independent), so an ORDER BY buys nothing and
        # forces PostgreSQL to fully sort the matched set before returning a row.
        for rows in windowed_rows(
            lambda lo, hi: OHLCV.objects.filter(
                asset_id__in=union_asset_ids,
                date__gte=lo,
                date__lte=hi,
            ).order_by().values_list('date', 'asset_id'),
            start_date, end_date,
        ):
            for row_date, asset_id in rows:
                if asset_id not in effective_universe_by_date.get(row_date, set()):
                    continue
                self._set_feature_presence(feature_bitmaps, 'ohlcv', row_date, asset_id, bit_positions)

        # Only RS_SCORE is consumed here, so filter on it in SQL. The previous filter was
        # indicator_type__in=technical_indicators, which matched ~140M rows over a 16-year
        # range and then discarded every one that was not RS_SCORE -- roughly 96% of the
        # largest scan in this command transferred for nothing.
        if 'RS_SCORE' in technical_indicators:
            for rows in windowed_rows(
                lambda lo, hi: TechnicalIndicator.objects.filter(
                    asset_id__in=union_asset_ids,
                    timestamp__gte=session_midnight(lo),
                    timestamp__lt=session_midnight(hi + timedelta(days=1)),
                    indicator_type='RS_SCORE',
                ).order_by().values('timestamp__date', 'asset_id'),
                start_date, end_date,
            ):
                for row in rows:
                    row_date = row['timestamp__date']
                    asset_id = row['asset_id']
                    if asset_id not in effective_universe_by_date.get(row_date, set()):
                        continue
                    self._set_feature_presence(feature_bitmaps, 'rs_score', row_date, asset_id, bit_positions)

        # select_related('asset') was a no-op on a .values() queryset; the asset lookup
        # below already goes through asset_map.
        for row in iter_windowed(
            lambda lo, hi: FundamentalFactorSnapshot.objects.filter(
                asset_id__in=union_asset_ids,
                date__gte=lo,
                date__lte=hi,
            ).order_by().values('date', 'asset_id', 'pe', 'pe_ttm', 'pb', 'roe', 'roe_qoq', 'metadata'),
            start_date, end_date,
        ):
            row_date = row['date']
            asset_id = row['asset_id']
            if asset_id not in effective_universe_by_date.get(row_date, set()):
                continue

            self._set_feature_presence(feature_bitmaps, 'fundamental_snapshot', row_date, asset_id, bit_positions)
            for field in ('pe', 'pe_ttm', 'pb', 'roe', 'roe_qoq'):
                if row.get(field) is not None:
                    self._set_feature_presence(feature_bitmaps, field, row_date, asset_id, bit_positions)

            metadata = row.get('metadata') or {}
            asset = asset_map.get(asset_id)
            ann_date_raw = metadata.get('fina_indicator_ann_date')
            if ann_date_raw:
                ann_date = date.fromisoformat(str(ann_date_raw))
                if row_date < ann_date and asset is not None:
                    self._record_source_asof_issue(
                        writer,
                        counters,
                        table_counters,
                        field_counters,
                        issue_type='future_financial_announcement_reference',
                        severity='critical',
                        table='fundamental_factor_snapshot',
                        asset=asset,
                        trading_date=row_date,
                        source_field='fina_indicator_ann_date',
                        source_date=ann_date,
                        details=f'Fundamental snapshot on {row_date} references announcement date {ann_date}.',
                    )
            report_end_raw = metadata.get('fina_indicator_end_date')
            if report_end_raw:
                report_end_date = date.fromisoformat(str(report_end_raw))
                if row_date < report_end_date and asset is not None:
                    self._record_source_asof_issue(
                        writer,
                        counters,
                        table_counters,
                        field_counters,
                        issue_type='future_financial_report_reference',
                        severity='critical',
                        table='fundamental_factor_snapshot',
                        asset=asset,
                        trading_date=row_date,
                        source_field='fina_indicator_end_date',
                        source_date=report_end_date,
                        details=f'Fundamental snapshot on {row_date} references report end date {report_end_date} in the future.',
                    )

        for row in iter_windowed(
            lambda lo, hi: CapitalFlowSnapshot.objects.filter(
                asset_id__in=union_asset_ids,
                date__gte=lo,
                date__lte=hi,
            ).order_by().values('date', 'asset_id', 'main_force_net_5d', 'margin_balance_change_5d'),
            start_date, end_date,
        ):
            row_date = row['date']
            asset_id = row['asset_id']
            if asset_id not in effective_universe_by_date.get(row_date, set()):
                continue

            self._set_feature_presence(feature_bitmaps, 'capital_flow_snapshot', row_date, asset_id, bit_positions)
            if row.get('main_force_net_5d') is not None:
                self._set_feature_presence(feature_bitmaps, 'main_force_net_5d', row_date, asset_id, bit_positions)
            if row.get('margin_balance_change_5d') is not None:
                self._set_feature_presence(feature_bitmaps, 'margin_balance_change_5d', row_date, asset_id, bit_positions)

        for row in iter_windowed(
            lambda lo, hi: FactorScore.objects.filter(
                asset_id__in=union_asset_ids,
                date__gte=lo,
                date__lte=hi,
                mode=FactorScore.FactorMode.COMPOSITE,
            ).order_by().values('date', 'asset_id', 'pe_ttm_percentile_score', 'pb_percentile_score', 'composite_score'),
            start_date, end_date,
        ):
            row_date = row['date']
            asset_id = row['asset_id']
            if asset_id not in effective_universe_by_date.get(row_date, set()):
                continue

            self._set_feature_presence(feature_bitmaps, 'factor_score', row_date, asset_id, bit_positions)
            if row.get('pe_ttm_percentile_score') is not None:
                self._set_feature_presence(feature_bitmaps, 'pe_ttm_percentile_score', row_date, asset_id, bit_positions)
            if row.get('pb_percentile_score') is not None:
                self._set_feature_presence(feature_bitmaps, 'pb_percentile_score', row_date, asset_id, bit_positions)
            if row.get('composite_score') is not None:
                self._set_feature_presence(feature_bitmaps, 'composite_score', row_date, asset_id, bit_positions)

        previous_usable_count = None
        rows = []
        for trading_date in trading_dates:
            membership_mask = membership_bitmaps.get(trading_date, 0)
            effective_count = membership_mask.bit_count()
            if effective_count == 0:
                continue

            feature_non_null_mask = membership_mask
            for family in DAILY_COVERAGE_REQUIRED_FAMILIES:
                feature_non_null_mask &= feature_bitmaps[family].get(trading_date, 0)
            feature_non_null_count = feature_non_null_mask.bit_count()

            usable_mask = feature_non_null_mask & feature_bitmaps['ohlcv'].get(trading_date, 0)
            usable_count = usable_mask.bit_count()
            dropped_count = effective_count - usable_count

            missing_by_feature = {
                feature_name: effective_count - (feature_bitmaps[feature_name].get(trading_date, 0) & membership_mask).bit_count()
                for feature_name in DAILY_COVERAGE_FIELDS
            }
            red_flags = []
            if previous_usable_count not in (None, 0):
                usable_drop_ratio = (previous_usable_count - usable_count) / previous_usable_count
                if usable_drop_ratio >= USABLE_ASSET_CLIFF_DROP_RATIO:
                    red_flags.append(f'usable_asset_count_cliff:{usable_drop_ratio:.2%}')
                    self._increment(counters, 'usable_asset_count_cliff', 'critical', 1)
                    table_counters[('effective_universe_daily_coverage', 'critical', 'usable_asset_count_cliff')] += 1

            if any(missing_count > 0 for missing_count in missing_by_feature.values()):
                red_flags.append('missing_feature_coverage')

            rows.append({
                **self._metric_columns('coverage', 'effective_universe_daily', 'daily_feature_coverage', 'trade_date'),
                'date': trading_date,
                'effective_universe_count': effective_count,
                'feature_non_null_count': feature_non_null_count,
                'usable_asset_count': usable_count,
                'dropped_asset_count': dropped_count,
                'ohlcv_count': (feature_bitmaps['ohlcv'].get(trading_date, 0) & membership_mask).bit_count(),
                'rs_score_count': (feature_bitmaps['rs_score'].get(trading_date, 0) & membership_mask).bit_count(),
                'factor_score_count': (feature_bitmaps['factor_score'].get(trading_date, 0) & membership_mask).bit_count(),
                'fundamental_snapshot_count': (feature_bitmaps['fundamental_snapshot'].get(trading_date, 0) & membership_mask).bit_count(),
                'capital_flow_snapshot_count': (feature_bitmaps['capital_flow_snapshot'].get(trading_date, 0) & membership_mask).bit_count(),
                'pe_non_null_count': (feature_bitmaps['pe'].get(trading_date, 0) & membership_mask).bit_count(),
                'pe_ttm_non_null_count': (feature_bitmaps['pe_ttm'].get(trading_date, 0) & membership_mask).bit_count(),
                'pb_non_null_count': (feature_bitmaps['pb'].get(trading_date, 0) & membership_mask).bit_count(),
                'roe_non_null_count': (feature_bitmaps['roe'].get(trading_date, 0) & membership_mask).bit_count(),
                'roe_qoq_non_null_count': (feature_bitmaps['roe_qoq'].get(trading_date, 0) & membership_mask).bit_count(),
                'main_force_net_5d_non_null_count': (feature_bitmaps['main_force_net_5d'].get(trading_date, 0) & membership_mask).bit_count(),
                'margin_balance_change_5d_non_null_count': (feature_bitmaps['margin_balance_change_5d'].get(trading_date, 0) & membership_mask).bit_count(),
                'pe_ttm_percentile_score_count': (feature_bitmaps['pe_ttm_percentile_score'].get(trading_date, 0) & membership_mask).bit_count(),
                'pb_percentile_score_count': (feature_bitmaps['pb_percentile_score'].get(trading_date, 0) & membership_mask).bit_count(),
                'composite_score_count': (feature_bitmaps['composite_score'].get(trading_date, 0) & membership_mask).bit_count(),
                'missing_by_feature': missing_by_feature,
                'coverage_status': 'complete' if not red_flags and dropped_count == 0 else 'issues_detected',
                'red_flags': red_flags,
            })
            previous_usable_count = usable_count

        writer.write_csv('effective_universe_daily_coverage', writer.fieldnames_for('effective_universe_daily_coverage'), rows)

    def _write_cross_section_audit(self, writer, audit_dates, effective_universe_by_date):
        if not audit_dates:
            writer.write_csv('cross_section_metric_audit', writer.fieldnames_for('cross_section_metric_audit'), [])
            writer.write_csv('cross_section_metric_participants', writer.fieldnames_for('cross_section_metric_participants'), [])
            return

        audit_dates_set = set(audit_dates)
        effective_asset_ids = {target_date: set(effective_universe_by_date.get(target_date, set())) for target_date in audit_dates}
        participant_payload = defaultdict(lambda: defaultdict(dict))

        # Same Meta.ordering trap as the coverage scans above: these cross-section scans
        # only populate participant_payload dicts (order-independent), so clear the default
        # ordering to avoid a full sort. Windowed bulk rather than a server-side cursor, so
        # no named cursor remains anywhere in this command and the enclosing atomic() --
        # which existed only to stop psycopg2 declaring one WITH HOLD -- is gone.
        for row in iter_windowed(
            lambda lo, hi: TechnicalIndicator.objects.filter(
                timestamp__gte=session_midnight(lo),
                timestamp__lt=session_midnight(hi + timedelta(days=1)),
                indicator_type='RS_SCORE',
            ).order_by().values('timestamp__date', 'asset_id', 'asset__symbol', 'asset__ts_code', 'asset__name', 'value'),
            min(audit_dates), max(audit_dates),
        ):
            if row['timestamp__date'] not in audit_dates_set:
                continue
            participant_payload[row['timestamp__date']]['RS_SCORE'][row['asset_id']] = {
                'asset_id': row['asset_id'],
                'symbol': row['asset__symbol'],
                'ts_code': row['asset__ts_code'],
                'name': row['asset__name'],
                'value': float(row['value']),
            }

        for row in list(FactorScore.objects.filter(
            date__in=audit_dates,
            mode=FactorScore.FactorMode.COMPOSITE,
        ).order_by().values(
            'date', 'asset_id', 'asset__symbol', 'asset__ts_code', 'asset__name',
            'pe_ttm_percentile_score', 'pb_percentile_score', 'composite_score',
        )):
            payload = {
                'asset_id': row['asset_id'],
                'symbol': row['asset__symbol'],
                'ts_code': row['asset__ts_code'],
                'name': row['asset__name'],
            }
            if row['pe_ttm_percentile_score'] is not None:
                participant_payload[row['date']]['pe_ttm_percentile_score'][row['asset_id']] = {
                    **payload,
                    'value': float(row['pe_ttm_percentile_score']),
                }
            if row['pb_percentile_score'] is not None:
                participant_payload[row['date']]['pb_percentile_score'][row['asset_id']] = {
                    **payload,
                    'value': float(row['pb_percentile_score']),
                }
            if row['composite_score'] is not None:
                participant_payload[row['date']]['composite_score'][row['asset_id']] = {
                    **payload,
                    'value': float(row['composite_score']),
                }

        audit_rows = []
        participant_rows = []
        for target_date in audit_dates:
            universe_asset_ids = effective_asset_ids.get(target_date, set())
            effective_count = len(universe_asset_ids)
            for feature_name in ('RS_SCORE', 'pe_ttm_percentile_score', 'pb_percentile_score', 'composite_score'):
                participants = participant_payload.get(target_date, {}).get(feature_name, {})
                participant_ids = set(participants.keys())
                missing_ids = sorted(universe_asset_ids - participant_ids)
                unexpected_ids = sorted(participant_ids - universe_asset_ids)
                values = sorted(item['value'] for item in participants.values())
                buckets = self._distribution_buckets(values)
                if unexpected_ids:
                    coverage_status = 'outside_universe_mismatch'
                elif missing_ids:
                    coverage_status = 'incomplete'
                else:
                    coverage_status = 'complete'

                audit_rows.append({
                    **self._metric_columns('cross_section', feature_name, 'effective_universe_alignment', 'sample_trade_date'),
                    'date': target_date,
                    'feature_name': feature_name,
                    'effective_universe_count': effective_count,
                    'participant_count': len(participant_ids),
                    'missing_from_universe_count': len(missing_ids),
                    'unexpected_outside_universe_count': len(unexpected_ids),
                    'min_value': values[0] if values else '',
                    'p10': self._percentile_from_sorted(values, 0.10),
                    'p25': self._percentile_from_sorted(values, 0.25),
                    'p50': self._percentile_from_sorted(values, 0.50),
                    'p75': self._percentile_from_sorted(values, 0.75),
                    'p90': self._percentile_from_sorted(values, 0.90),
                    'max_value': values[-1] if values else '',
                    **buckets,
                    'coverage_status': coverage_status,
                    'details': {
                        'missing_asset_ids': missing_ids[:50],
                        'unexpected_asset_ids': unexpected_ids[:50],
                    },
                })

                for asset_id, payload in sorted(participants.items(), key=lambda item: item[1]['ts_code']):
                    participant_rows.append({
                        **self._metric_columns('cross_section', feature_name, 'participant_list', 'sample_trade_date'),
                        'date': target_date,
                        'feature_name': feature_name,
                        'asset_id': asset_id,
                        'asset_symbol': payload['symbol'],
                        'asset_ts_code': payload['ts_code'],
                        'asset_name': payload['name'],
                        'in_effective_universe': asset_id in universe_asset_ids,
                        'value': payload['value'],
                    })

        writer.write_csv('cross_section_metric_audit', writer.fieldnames_for('cross_section_metric_audit'), audit_rows)
        writer.write_csv('cross_section_metric_participants', writer.fieldnames_for('cross_section_metric_participants'), participant_rows)

    def _metric_columns(self, metric_family, metric_name, rule_name, report_scope):
        return {
            'metric_family': metric_family,
            'metric_name': metric_name,
            'rule_name': rule_name,
            'report_scope': report_scope,
        }

    def _increment(self, counters, issue_type, severity, count):
        counters[(issue_type, severity)] += count

    def _severity_count(self, counters, severity):
        return sum(count for (_issue_type, current_severity), count in counters.items() if current_severity == severity)

    def _critical_count(self, counters):
        return self._severity_count(counters, 'critical')

    @staticmethod
    def _report_completeness_problems(metadata):
        """Reasons a report directory must not be read as a full scan. Kept pure for testing."""
        problems = []
        # metadata.json is written only by _write_summary_reports, i.e. after every phase has
        # finished, so its absence is the signature of a run that was killed mid-scan while its
        # CSVs were already partly on disk. That is the state a 90-minute timeout leaves behind,
        # and until now nothing distinguished it from a clean run that found nothing.
        if 'completed_at' not in metadata:
            problems.append('completed_at is missing, so the run never reached its final phase')
        if not metadata.get('asset_count'):
            problems.append(
                f"asset_count={metadata.get('asset_count')!r}: the scan covered no assets, "
                "which cannot support any statement about coverage"
            )
        if not metadata.get('trading_date_count'):
            problems.append(
                f"trading_date_count={metadata.get('trading_date_count')!r}: the calendar "
                "resolved to no trading days inside the requested window"
            )
        return problems

    def _verify_report_completeness(self, directory):
        metadata_path = directory / 'metadata.json'
        if not metadata_path.exists():
            raise CommandError(
                f'{metadata_path} not found. metadata.json is written only after every phase '
                'completes, so a directory without one is a killed or interrupted run -- the '
                'CSVs in it are partial and must not be read as a verdict.'
            )
        try:
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        except json.JSONDecodeError as exc:
            raise CommandError(f'{metadata_path} is not valid JSON: {exc}') from exc

        problems = self._report_completeness_problems(metadata)
        if problems:
            raise CommandError(
                f'{directory} is not a complete run: ' + '; '.join(problems)
            )
        self.stdout.write(
            f'{directory} is complete: {metadata["asset_count"]} assets x '
            f'{metadata["trading_date_count"]} trading dates in '
            f'{metadata.get("total_elapsed_seconds")}s '
            f'({metadata.get("critical_issues", "?")} critical issues reported).'
        )

    def _write_summary_reports(self, writer, counters, table_counters, field_counters, reason_counters, assets, trading_dates, start_date, end_date, floor_date, technical_indicators, options, run_started_at, run_started_perf, phase_timings):
        calendar_max_gap_days = 0
        if len(trading_dates) > 1:
            calendar_max_gap_days = max(
                (current - previous).days
                for previous, current in zip(trading_dates, trading_dates[1:])
            )

        completed_at = timezone.now()
        total_elapsed_seconds = round(max(0.0, perf_counter() - run_started_perf), 3)
        if phase_timings:
            ranked = sorted(phase_timings.items(), key=lambda item: item[1], reverse=True)
            self.stdout.write(
                'phase timings (s): ' + ', '.join(f'{name}={seconds}' for name, seconds in ranked)
            )

        summary_rows = [
            {'issue_type': issue_type, 'severity': severity, 'count': count}
            for (issue_type, severity), count in sorted(counters.items())
        ]
        writer.write_csv('summary', ['issue_type', 'severity', 'count'], summary_rows)

        table_rows = [
            {'table': table, 'severity': severity, 'issue_type': issue_type, 'count': count}
            for (table, severity, issue_type), count in sorted(table_counters.items())
        ]
        writer.write_csv('missing_by_table', ['table', 'severity', 'issue_type', 'count'], table_rows)

        field_rows = [
            {'table': table, 'field': field, 'issue_type': issue_type, 'severity': severity, 'count': count}
            for (table, field, issue_type, severity), count in sorted(field_counters.items())
        ]
        writer.write_csv('missing_fields', ['table', 'field', 'issue_type', 'severity', 'count'], field_rows)

        reason_rows = [
            {'table': table, 'field': field, 'reason': reason, 'severity': severity, 'count': count}
            for (table, field, reason, severity), count in sorted(reason_counters.items())
        ]
        writer.write_csv('null_reason_buckets', ['table', 'field', 'reason', 'severity', 'count'], reason_rows)

        optional_sampled_reports = {
            'fundamental_reconciliation_audit.csv': int(options.get('fundamental_reconciliation_sample_size') or 0) > 0,
            'technical_indicator_reconciliation_audit.csv': int(options.get('technical_indicator_reconciliation_sample_size') or 0) > 0,
        }

        writer.write_json('metadata', {
            'generated_at': completed_at.isoformat(),
            'started_at': run_started_at.isoformat(),
            'completed_at': completed_at.isoformat(),
            'total_elapsed_seconds': total_elapsed_seconds,
            'start_date': start_date,
            'end_date': end_date,
            'global_floor_date': floor_date,
            'coverage_status': 'complete' if self._critical_count(counters) == 0 else 'issues_detected',
            'phase_timings': dict(phase_timings),
            'asset_count': len(assets),
            'effective_universe_only': bool(options.get('effective_universe_only')),
            'trading_date_count': len(trading_dates),
            'trading_calendar_start': trading_dates[0] if trading_dates else None,
            'trading_calendar_end': trading_dates[-1] if trading_dates else None,
            'trading_calendar_max_gap_days': calendar_max_gap_days,
            'technical_indicators': list(technical_indicators),
            'macro_max_age_days': options['macro_max_age_days'],
            'max_detail_rows': options['max_detail_rows'],
            'detail_rows_written': writer.detail_rows_written,
            'detail_rows_dropped': writer.detail_rows_dropped,
            'critical_issues': self._critical_count(counters),
            'warning_issues': self._severity_count(counters, 'warning'),
            'cross_section_audit_dates': self._resolve_cross_section_audit_dates(options.get('cross_section_audit_dates'), start_date, end_date),
            'section_one_limitations': list(SECTION_ONE_LIMITATIONS),
            'report_descriptions': {
                filename: description
                for filename, description in REPORT_DESCRIPTIONS.items()
                if (
                    filename == 'metadata.json'
                    or (
                        filename not in optional_sampled_reports
                        and (writer.selected_reports is None or filename[:-4] in writer.selected_reports)
                    )
                    or (
                        filename in optional_sampled_reports
                        and optional_sampled_reports[filename]
                        and (writer.selected_reports is None or filename[:-4] in writer.selected_reports)
                    )
                )
            },
        })

    def _send_alert(self, options, output_dir, counters, critical_count):
        recipients = self._alert_recipients(options)
        if not recipients:
            self.stdout.write(self.style.WARNING('Data quality alert requested, but no recipients were configured.'))
            return

        top_issues = sorted(counters.items(), key=lambda item: item[1], reverse=True)[:8]
        lines = [
            f'Data quality validation found {critical_count} critical issue(s).',
            f'Report: {output_dir}',
            '',
            'Top issue buckets:',
        ]
        for (issue_type, severity), count in top_issues:
            lines.append(f'- {severity} {issue_type}: {count}')

        send_mail(
            subject='Armillary data quality validation alert',
            message='\n'.join(lines),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipients,
            fail_silently=False,
        )
        self.stdout.write(f'Data quality alert sent to {", ".join(recipients)}')

    def _alert_recipients(self, options):
        explicit = [item.strip() for item in str(options.get('alert_recipients') or '').split(',') if item.strip()]
        if explicit:
            return explicit
        configured = getattr(settings, 'DATA_QUALITY_ALERT_EMAILS', None)
        if configured:
            return list(configured)
        return [email for _, email in getattr(settings, 'ADMINS', []) if email]