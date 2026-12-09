"""Backtest execution engine.

Turns a ``BacktestRun`` parameter set into an equity curve, a trade ledger, and a
report. The design decisions that are easy to get wrong when reading this module:

**Candidates are generated at runtime, never read from stored predictions.**
Heuristic, LightGBM, and LSTM candidates are recomputed per trading date from the
artifacts and feature tables that are active *now*. Depending on
``PredictionResult`` / ``LightGBMPrediction`` history would restrict which windows
can be tested and would freeze whichever artifact happened to be deployed when a
row was written, making runs incomparable.

**Each session closes before it opens.** Freeing capital and position slots on the
same date they are vacated, rather than a day later, is what makes
``capital_fraction_per_entry`` behave as configured.

**Long runs are chunked and resumable.** A run executes
``BACKTEST_CHUNK_TRADING_DAYS`` trading days at a time and persists its progress in
``BacktestRun.report.runtime_state``. Chunking is what lets a multi-year run survive
a worker restart or the 1800s soft time limit; the task re-queues its own
continuation, so a single ``run_backtest`` call rarely completes a long run.

**Exits prefer the conservative outcome.** Only a daily close is available, so the
intraday path is unknown. When both a stop and a target would trigger on the same
bar the stop wins. A position is never force-closed at a fabricated price: a
missing or non-positive close leaves it open and retries the scheduled exit later.

**Fees are asymmetric on purpose.** CN A-share stamp duty applies to sells only, so
a symmetric fee model understates the cost of turnover and flatters short holding
periods.

Process-level caches (trading dates, price maps, matrix signals) are bounded and
shared across runs in the same process; use ``clear_backtest_process_caches()``
between unrelated batches.

Semantics are specified in ``TECHNICAL_GUIDE.md`` section 7.
"""

import os
from bisect import bisect_left
from collections import OrderedDict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean, pstdev
from time import perf_counter

import numpy as np
from celery import current_app, shared_task
from django.db import connections, models, transaction
from django.db.utils import InterfaceError, OperationalError
from django.utils import timezone

from apps.analytics.technical_staleness import clear_ordered_trading_dates_cache
from apps.core.date_contract import (
    ASSET_STOCKS,
    STAGE_BACKTEST,
    ContractBoundaryError,
    enforce_date_contract,
)
from apps.factors.models import FactorScore
from apps.markets.benchmarking import (
    DEFAULT_PIT_INDEX_CODES,
    effective_universe_tradeable_asset_ids,
    pit_benchmark_code_for,
)
from apps.markets.st_history import st_asset_ids_by_dates
from apps.markets.models import OHLCV, Asset, AssetSuspension, ExchangeTradingCalendar
from apps.markets.price_limits import NEW_LISTING_FREE_SESSIONS, limit_pct_for
from apps.markets.universe_policy import (
    PREDICTION_UNIVERSE_ARM,
    PREDICTION_UNIVERSE_SUPERSET,
    POLICY_DEFAULT,
    POLICY_RESEARCH_FULL,
    VALID_PREDICTION_UNIVERSES,
    resolve_st_layer,
)
from apps.macro.models import MarketContext
from apps.prediction.historical_features import prime_indicator_candidates
from apps.prediction.odds import estimate_trade_decision
from apps.prediction.models import ModelVersion
from apps.prediction.tasks import _confidence, _feature_snapshot, _predicted_label, _probabilities_from_features
from apps.prediction.tasks_lightgbm import (
    _extract_features_for_asset,
    _load_model_artifacts,
    _predict_lightgbm_probabilities_for_scaled_matrix,
    _resolve_lightgbm_gpu_predict_device,
    _resolve_missing_value_strategy,
    _resolve_prediction_feature_value,
)
from apps.prediction.tasks_lstm import _predict_with_lstm, _prime_lstm_inference_asset_ids
from apps.prediction.models_lightgbm import LightGBMModelArtifact
from .metrics import (
    DEFAULT_TOP_N_METRIC_BY_HORIZON,
    DIRECTIONAL_METRIC_PREFIX,
    TOP_N_METRIC_HORIZON_MAP,
    VALID_TOP_N_METRICS,
)
from .models import BacktestRun, BacktestTrade, StockCandidateCrossSection


DECIMAL_0 = Decimal('0')
DECIMAL_1 = Decimal('1')
DECIMAL_100 = Decimal('100')
DECIMAL_1000 = Decimal('1000')
TRADING_DAYS = Decimal('252')
DEFAULT_COMMISSION_RATE_PER_MILLE = Decimal('0.1')
DEFAULT_COMMISSION_MIN = Decimal('5')
DEFAULT_TRANSACTION_HANDLING_RATE_PER_MILLE = Decimal('0.0341')
DEFAULT_REGULATORY_FEE_RATE_PER_MILLE = Decimal('0.02')
DEFAULT_STAMP_DUTY_RATE_PER_MILLE = Decimal('0.5')
DEFAULT_TRANSFER_FEE_RATE_PER_MILLE = Decimal('0.01')
WEEKDAY_NAME_TO_INDEX = {
    'MON': 0,
    'TUE': 1,
    'WED': 2,
    'THU': 3,
    'FRI': 4,
}
VALID_TRADE_SCORE_SCOPES = {'independent', 'combined'}
PREDICTION_PAYLOAD_SOURCES = {'heuristic', 'lightgbm', 'lstm'}


def _int_env(name, default):
    try:
        return max(1, int(os.getenv(name, default)))
    except (TypeError, ValueError):
        return default


BACKTEST_CHUNK_TRADING_DAYS = _int_env('BACKTEST_CHUNK_TRADING_DAYS', 10)
BACKTEST_RANGE_CACHE_MAX_ENTRIES = _int_env('BACKTEST_RANGE_CACHE_MAX_ENTRIES', 4)
BACKTEST_MATRIX_SIGNAL_CACHE_MAX_ENTRIES = _int_env('BACKTEST_MATRIX_SIGNAL_CACHE_MAX_ENTRIES', 2048)

_TRADING_DATES_CACHE = OrderedDict()
_PRICE_MAP_CACHE = OrderedDict()
_DETAIL_MAP_CACHE = OrderedDict()
_MATRIX_SIGNAL_CACHE = OrderedDict()

LIGHTGBM_RUNTIME_FLOAT_FIELDS = (
    'feature_extraction_seconds',
    'row_assembly_seconds',
    'scaler_transform_seconds',
    'probability_inference_seconds',
    'trade_decision_seconds',
    'asset_loop_seconds',
    'prediction_map_build_seconds',
)
LIGHTGBM_RUNTIME_BOOL_FIELDS = (
    'used_gpu',
)
LIGHTGBM_RUNTIME_STR_FIELDS = (
    'gpu_device_type',
)
LIGHTGBM_RUNTIME_INT_FIELDS = (
    'batch_prediction_calls',
    'batch_prediction_rows',
    'batch_size',
    'prediction_map_calls',
    'predicted_asset_count',
    'matrix_cache_hits',
)
DEFAULT_LIGHTGBM_BATCH_SIZE = _int_env('LIGHTGBM_BACKTEST_BATCH_SIZE', 256)


def _bounded_cache_get(cache, key):
    if key not in cache:
        return None
    cache.move_to_end(key)
    return cache[key]


def _bounded_cache_set(cache, key, value, max_entries):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > max_entries:
        cache.popitem(last=False)
    return value


def clear_backtest_process_caches():
    """Drop every process-level cache used during backtest execution.

    Callers running several unrelated batches in one process -- notably
    ``run_core_backtest_matrix --execute-inline`` -- use this between horizon
    groups so cached trading dates, price maps, and signal surfaces from one
    batch cannot be reused by the next, and so peak memory stays bounded.
    """
    _TRADING_DATES_CACHE.clear()
    _PRICE_MAP_CACHE.clear()
    _DETAIL_MAP_CACHE.clear()
    _MATRIX_SIGNAL_CACHE.clear()
    clear_ordered_trading_dates_cache()


def _default_lightgbm_runtime_metrics():
    metrics = {
        'inference_backend': 'cpu_serial',
        'used_gpu': False,
        'gpu_device_type': '',
    }
    for field in LIGHTGBM_RUNTIME_FLOAT_FIELDS:
        metrics[field] = 0.0
    for field in LIGHTGBM_RUNTIME_INT_FIELDS:
        metrics[field] = 0
    return metrics


def _deserialize_lightgbm_runtime_metrics(raw_metrics):
    if not raw_metrics:
        return None

    metrics = _default_lightgbm_runtime_metrics()
    metrics['inference_backend'] = str(raw_metrics.get('inference_backend') or 'cpu_serial')
    metrics['used_gpu'] = bool(raw_metrics.get('used_gpu'))
    metrics['gpu_device_type'] = str(raw_metrics.get('gpu_device_type') or '')

    for field in LIGHTGBM_RUNTIME_FLOAT_FIELDS:
        try:
            metrics[field] = float(raw_metrics.get(field, 0.0) or 0.0)
        except (TypeError, ValueError):
            metrics[field] = 0.0

    for field in LIGHTGBM_RUNTIME_INT_FIELDS:
        try:
            metrics[field] = int(raw_metrics.get(field, 0) or 0)
        except (TypeError, ValueError):
            metrics[field] = 0

    return metrics


def _serialize_lightgbm_runtime_metrics(metrics):
    if not metrics:
        return None

    serialized = {
        'inference_backend': str(metrics.get('inference_backend') or 'cpu_serial'),
        'used_gpu': bool(metrics.get('used_gpu')),
        'gpu_device_type': str(metrics.get('gpu_device_type') or ''),
    }
    for field in LIGHTGBM_RUNTIME_FLOAT_FIELDS:
        serialized[field] = round(float(metrics.get(field, 0.0) or 0.0), 6)
    for field in LIGHTGBM_RUNTIME_INT_FIELDS:
        serialized[field] = int(metrics.get(field, 0) or 0)
    return serialized


def _lightgbm_runtime_metrics(cache):
    raw_metrics = cache.get('lightgbm_runtime_metrics')
    metrics = _deserialize_lightgbm_runtime_metrics(raw_metrics)
    if metrics is None:
        metrics = _default_lightgbm_runtime_metrics()
    if raw_metrics is not metrics:
        cache['lightgbm_runtime_metrics'] = metrics
    return metrics


def _add_lightgbm_runtime_time(cache, field, elapsed_seconds):
    if field not in LIGHTGBM_RUNTIME_FLOAT_FIELDS:
        return
    metrics = _lightgbm_runtime_metrics(cache)
    metrics[field] += max(0.0, float(elapsed_seconds or 0.0))


def _increment_lightgbm_runtime_count(cache, field, amount=1):
    if field not in LIGHTGBM_RUNTIME_INT_FIELDS:
        return
    metrics = _lightgbm_runtime_metrics(cache)
    metrics[field] += int(amount)


def _matrix_signal_scope(run):
    return str((run.parameters or {}).get('matrix_signal_cache_key') or '').strip()


def _matrix_signal_cache_get(key):
    return _bounded_cache_get(_MATRIX_SIGNAL_CACHE, key)


def _matrix_signal_cache_set(key, value):
    return _bounded_cache_set(
        _MATRIX_SIGNAL_CACHE,
        key,
        value,
        BACKTEST_MATRIX_SIGNAL_CACHE_MAX_ENTRIES,
    )


def _matrix_signal_cache_mapping(entry):
    if isinstance(entry, dict) and 'mapping' in entry:
        return entry.get('mapping')
    return entry


def _matrix_signal_cache_runtime(entry):
    if isinstance(entry, dict) and 'mapping' in entry:
        runtime = entry.get('runtime')
        if isinstance(runtime, dict):
            return runtime
    return {}


def _lightgbm_matrix_signal_cache_entry(mapping, cache):
    metrics = _lightgbm_runtime_metrics(cache)
    return {
        'mapping': mapping,
        'runtime': {
            'inference_backend': str(metrics.get('inference_backend') or 'cpu_serial'),
            'batch_size': max(1, int(metrics.get('batch_size') or 1)),
        },
    }


def _universe_cache_key(cache):
    """Universe identity a cached signal surface was built over.

    The mapping holds one payload per *eligible* asset, so a surface built under
    one universe cannot serve a run under another -- the consumer would silently
    trade assets its own policy excludes. ``execution_model`` is deliberately
    absent: it changes when a fill happens, not what was predicted, which is what
    lets the two execution models of one cell share a single surface.
    """
    return (
        cache.get('universe_policy'),
        cache.get('st_layer'),
        tuple(cache.get('pit_index_codes') or ()),
    )


def _prediction_eligible_asset_ids(dt, cache):
    """Asset ids to PREDICT over, which in superset mode is wider than what may be traded.

    Superset mode predicts the research_full/st-off universe once so that every arm nested
    inside it shares one signal surface; the arm's own universe is then applied when
    candidates are selected. The superset eligibility is cached in a nested dict so it never
    collides with the arm's entry in the same run cache.
    """
    if cache.get('prediction_universe') != PREDICTION_UNIVERSE_SUPERSET:
        return _eligible_backtest_asset_ids(dt, cache)
    superset_cache = cache.setdefault('superset_universe_cache', {})
    superset_cache['universe_policy'] = POLICY_RESEARCH_FULL
    superset_cache['pit_index_codes'] = cache.get('pit_index_codes')
    superset_cache['st_layer'] = False
    return _eligible_backtest_asset_ids(dt, superset_cache)


def _prediction_universe_cache_key(cache):
    """Universe identity a cached signal surface was PREDICTED over.

    In superset mode every arm shares one surface, so the key must carry the superset
    identity rather than the arm's -- keying on the arm would defeat the sharing entirely.
    In arm mode the two coincide.
    """
    if cache.get('prediction_universe') == PREDICTION_UNIVERSE_SUPERSET:
        return (POLICY_RESEARCH_FULL, False, tuple(cache.get('pit_index_codes') or ()))
    return _universe_cache_key(cache)


def _matrix_signal_cache_key(run, prediction_source, dt, horizon, model_identity, policy_key,
                             universe_key=()):
    scope = _matrix_signal_scope(run)
    if not scope:
        return None
    return (
        'matrix_signal_surface',
        scope,
        prediction_source,
        dt.isoformat(),
        int(horizon),
        model_identity,
        tuple(policy_key or ()),
        tuple(universe_key or ()),
    )


def _backtest_chunk_trading_days(run):
    """Resolve how many trading days each Celery chunk covers for this run.

    A long backtest is split into chunks so it survives a worker restart: each
    chunk is small enough to fit the task time limit, and ``run.report`` records
    the last completed chunk so the next one resumes rather than restarting. The
    value comes from the run's parameters (``chunk_trading_days`` /
    ``backtest_chunk_trading_days``), falling back to
    ``BACKTEST_CHUNK_TRADING_DAYS`` when absent or malformed.
    """
    params = run.parameters or {}
    raw_value = params.get('chunk_trading_days', params.get('backtest_chunk_trading_days'))
    if raw_value in (None, ''):
        return BACKTEST_CHUNK_TRADING_DAYS
    try:
        return max(1, int(raw_value))
    except (TypeError, ValueError):
        return BACKTEST_CHUNK_TRADING_DAYS


def _to_decimal_or_none(value):
    if value in (None, ''):
        return None
    try:
        return _d(value)
    except Exception:
        return None


def _to_int_or_none(value):
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _d(value):
    return Decimal(str(value))


def _per_mille_to_ratio(value):
    return _d(value) / DECIMAL_1000


def _non_negative_decimal(name, value):
    resolved = _d(value)
    if resolved < 0:
        raise ValueError(f'{name} must be greater than or equal to 0.')
    return resolved


def _clamp(v, low=Decimal('-1'), high=Decimal('10')):
    return max(low, min(high, v))


def _resolve_fee_config(run):
    """Resolve the fee model for a run from ``BacktestRun.parameters``.

    Two mutually exclusive modes:

    ``structured`` (default)
        CN A-share schedule -- commission at ``0.1 permille`` with a 5 cash
        minimum on both sides, exchange/transaction handling, regulatory and
        transfer fees on both sides, and stamp duty on **sells only**. Each
        component is overridable via its own ``*_per_mille`` parameter.

    ``legacy_flat_fee``
        A single symmetric ``fee_rate`` applied to both sides, retained for older
        experiments.

    Supplying ``fee_rate`` alongside any structured parameter raises
    ``ValueError`` rather than silently preferring one, because the two models
    price turnover differently and a mixed configuration would make results
    uninterpretable.
    """
    params = run.parameters or {}
    structured_keys = {
        'commission_rate_per_mille',
        'commission_min',
        'exchange_fee_rate_per_mille',
        'regulatory_fee_rate_per_mille',
        'stamp_duty_rate_per_mille',
        'transfer_fee_rate_per_mille',
    }

    if 'fee_rate' in params and any(key in params for key in structured_keys):
        raise ValueError('fee_rate cannot be combined with structured fee parameters.')

    if 'fee_rate' in params:
        legacy_rate = _non_negative_decimal('fee_rate', params.get('fee_rate', '0'))
        return {
            'mode': 'legacy_flat_fee',
            'commission_rate': DECIMAL_0,
            'commission_min': DECIMAL_0,
            'exchange_fee_rate': DECIMAL_0,
            'regulatory_fee_rate': DECIMAL_0,
            'stamp_duty_rate': DECIMAL_0,
            'transfer_fee_rate': DECIMAL_0,
            'buy_levy_rate': legacy_rate,
            'sell_levy_rate': legacy_rate,
            'summary': {
                'fee_rate': float(legacy_rate),
            },
        }

    commission_rate_per_mille = _non_negative_decimal(
        'commission_rate_per_mille',
        params.get('commission_rate_per_mille', DEFAULT_COMMISSION_RATE_PER_MILLE),
    )
    commission_min = _non_negative_decimal(
        'commission_min',
        params.get('commission_min', DEFAULT_COMMISSION_MIN),
    )
    transaction_handling_rate_per_mille = _non_negative_decimal(
        'exchange_fee_rate_per_mille',
        params.get('exchange_fee_rate_per_mille', DEFAULT_TRANSACTION_HANDLING_RATE_PER_MILLE),
    )
    regulatory_fee_rate_per_mille = _non_negative_decimal(
        'regulatory_fee_rate_per_mille',
        params.get('regulatory_fee_rate_per_mille', DEFAULT_REGULATORY_FEE_RATE_PER_MILLE),
    )
    stamp_duty_rate_per_mille = _non_negative_decimal(
        'stamp_duty_rate_per_mille',
        params.get('stamp_duty_rate_per_mille', DEFAULT_STAMP_DUTY_RATE_PER_MILLE),
    )
    transfer_fee_rate_per_mille = _non_negative_decimal(
        'transfer_fee_rate_per_mille',
        params.get('transfer_fee_rate_per_mille', DEFAULT_TRANSFER_FEE_RATE_PER_MILLE),
    )

    commission_rate = _per_mille_to_ratio(commission_rate_per_mille)
    transaction_handling_rate = _per_mille_to_ratio(transaction_handling_rate_per_mille)
    regulatory_fee_rate = _per_mille_to_ratio(regulatory_fee_rate_per_mille)
    stamp_duty_rate = _per_mille_to_ratio(stamp_duty_rate_per_mille)
    transfer_fee_rate = _per_mille_to_ratio(transfer_fee_rate_per_mille)

    return {
        'mode': 'cn_a_share_default',
        'commission_rate': commission_rate,
        'commission_min': commission_min,
        'exchange_fee_rate': transaction_handling_rate,
        'regulatory_fee_rate': regulatory_fee_rate,
        'stamp_duty_rate': stamp_duty_rate,
        'transfer_fee_rate': transfer_fee_rate,
        'buy_levy_rate': transaction_handling_rate + regulatory_fee_rate + transfer_fee_rate,
        'sell_levy_rate': transaction_handling_rate + regulatory_fee_rate + transfer_fee_rate + stamp_duty_rate,
        'summary': {
            'commission_rate_per_mille': float(commission_rate_per_mille),
            'commission_min': float(commission_min),
            'exchange_fee_rate_per_mille': float(transaction_handling_rate_per_mille),
            'regulatory_fee_rate_per_mille': float(regulatory_fee_rate_per_mille),
            'stamp_duty_rate_per_mille': float(stamp_duty_rate_per_mille),
            'transfer_fee_rate_per_mille': float(transfer_fee_rate_per_mille),
            'buy_total_rate_per_mille_ex_commission': float(
                transaction_handling_rate_per_mille + regulatory_fee_rate_per_mille + transfer_fee_rate_per_mille
            ),
            'sell_total_rate_per_mille_ex_commission': float(
                transaction_handling_rate_per_mille
                + regulatory_fee_rate_per_mille
                + stamp_duty_rate_per_mille
                + transfer_fee_rate_per_mille
            ),
        },
    }


def _trade_fee_breakdown(amount, fee_config, *, is_sell):
    """Itemise one trade's fees into the component lines the ledger stores.

    ``_resolve_fee_config`` decides the model and this applies it. The legacy
    flat mode charges a single ``buy_levy_rate`` / ``sell_levy_rate`` and reports
    the component lines as zero. The structured A-share mode itemises commission,
    exchange, regulatory and transfer fees, plus stamp duty on sells only. Every
    component is aggregated into ``total_fee`` so callers never re-sum by hand.
    """
    if fee_config['mode'] == 'legacy_flat_fee':
        legacy_rate = fee_config['sell_levy_rate'] if is_sell else fee_config['buy_levy_rate']
        total_fee = amount * legacy_rate
        return {
            'commission': DECIMAL_0,
            'exchange_fee': DECIMAL_0,
            'regulatory_fee': DECIMAL_0,
            'transfer_fee': DECIMAL_0,
            'stamp_duty': DECIMAL_0,
            'total_fee': total_fee,
        }

    commission = amount * fee_config['commission_rate']
    if fee_config['commission_min'] > 0:
        commission = max(commission, fee_config['commission_min'])

    exchange_fee = amount * fee_config['exchange_fee_rate']
    regulatory_fee = amount * fee_config['regulatory_fee_rate']
    transfer_fee = amount * fee_config['transfer_fee_rate']
    stamp_duty = amount * fee_config['stamp_duty_rate'] if is_sell else DECIMAL_0
    total_fee = commission + exchange_fee + regulatory_fee + transfer_fee + stamp_duty
    return {
        'commission': commission,
        'exchange_fee': exchange_fee,
        'regulatory_fee': regulatory_fee,
        'transfer_fee': transfer_fee,
        'stamp_duty': stamp_duty,
        'total_fee': total_fee,
    }


def _fee_breakdown_payload(breakdown):
    return {key: float(value) for key, value in breakdown.items()}


def _max_buy_amount_for_budget(total_budget, fee_config):
    """Largest gross buy amount whose fees still fit ``total_budget``.

    The affordability equation is piecewise because a CN A-share commission is
    ``max(rate x amount, commission_min)``, not a flat rate. Dividing the budget by
    ``1 + levy + rate`` -- the obvious formula -- over-buys whenever the minimum
    floor applies, because then the fee stops scaling with the amount and the
    surplus has nowhere to come from.

    Three cases, in order:

    - No minimum configured: the variable-rate branch is the whole answer.
    - Rate-based commission already clears the minimum: same, the floor is inert.
    - Otherwise the floor dominates: subtract it as a fixed cost and divide what is
      left by ``1 + levy``. If the budget cannot even cover the minimum, the answer
      is zero -- an order that cannot be paid for is not a small order.
    """
    if total_budget <= 0:
        return DECIMAL_0

    variable_denom = DECIMAL_1 + fee_config['buy_levy_rate'] + fee_config['commission_rate']
    variable_amount = (total_budget / variable_denom) if variable_denom > 0 else DECIMAL_0

    if fee_config['commission_min'] <= 0:
        return max(DECIMAL_0, variable_amount)

    if fee_config['commission_rate'] > 0 and variable_amount * fee_config['commission_rate'] >= fee_config['commission_min']:
        return max(DECIMAL_0, variable_amount)

    if total_budget <= fee_config['commission_min']:
        return DECIMAL_0

    fixed_denom = DECIMAL_1 + fee_config['buy_levy_rate']
    return max(DECIMAL_0, (total_budget - fee_config['commission_min']) / fixed_denom)


def _ohlcv_range_signature(start_date, end_date):
    aggregate = OHLCV.objects.filter(date__gte=start_date, date__lte=end_date).aggregate(
        row_count=models.Count('id'),
        latest_row_id=models.Max('id'),
        asset_id_sum=models.Sum('asset_id'),
        close_sum=models.Sum('close'),
    )
    return (
        int(aggregate['row_count'] or 0),
        int(aggregate['latest_row_id'] or 0),
        str(aggregate['asset_id_sum'] or 0),
        str(aggregate['close_sum'] or 0),
    )


def _get_trading_dates(start_date, end_date):
    cache_key = (start_date.isoformat(), end_date.isoformat(), _ohlcv_range_signature(start_date, end_date))
    cached_dates = _bounded_cache_get(_TRADING_DATES_CACHE, cache_key)
    if cached_dates is not None:
        return list(cached_dates)

    dates = tuple(
        OHLCV.objects.filter(date__gte=start_date, date__lte=end_date)
        .values_list('date', flat=True)
        .distinct()
        .order_by('date')
    )
    _bounded_cache_set(_TRADING_DATES_CACHE, cache_key, dates, BACKTEST_RANGE_CACHE_MAX_ENTRIES)
    return list(dates)


def _build_price_map(start_date, end_date):
    cache_key = (start_date.isoformat(), end_date.isoformat(), _ohlcv_range_signature(start_date, end_date))
    cached_price_map = _bounded_cache_get(_PRICE_MAP_CACHE, cache_key)
    if cached_price_map is not None:
        return cached_price_map

    rows = OHLCV.objects.filter(date__gte=start_date, date__lte=end_date).values_list('asset_id', 'date', 'close')
    price_map = {(asset_id, dt): _d(close) for asset_id, dt, close in rows}
    return _bounded_cache_set(_PRICE_MAP_CACHE, cache_key, price_map, BACKTEST_RANGE_CACHE_MAX_ENTRIES)


def _build_ohlcv_detail_map(start_date, end_date):
    """Per-(asset, date) open / close / raw_close / adj_factor for execution realism (A4).

    Kept separate from _build_price_map so the scalar-close consumers are
    untouched. raw_open reconstructs as open * raw_close / close (the same-row
    adjustment factor cancels, exact across ex-div days because the previous
    raw close comes from the previous row). Legacy rows without raw_close yield
    None so callers fall back to the adjusted series rather than invent prices.
    """
    cache_key = (start_date.isoformat(), end_date.isoformat(), _ohlcv_range_signature(start_date, end_date))
    cached = _bounded_cache_get(_DETAIL_MAP_CACHE, cache_key)
    if cached is not None:
        return cached
    rows = OHLCV.objects.filter(date__gte=start_date, date__lte=end_date).values_list(
        'asset_id', 'date', 'open', 'close', 'raw_close', 'adj_factor',
    )
    detail_map = {}
    for asset_id, dt, open_, close, raw_close, adj_factor in rows:
        detail_map[(asset_id, dt)] = {
            'open': _d(open_) if open_ is not None else None,
            'close': _d(close) if close is not None else None,
            'raw_close': _d(raw_close) if raw_close is not None else None,
            'adj_factor': _d(adj_factor) if adj_factor is not None else None,
        }
    return _bounded_cache_set(_DETAIL_MAP_CACHE, cache_key, detail_map, BACKTEST_RANGE_CACHE_MAX_ENTRIES)


def _eligible_backtest_asset_ids(dt, cache):
    """Return the asset ids tradable on ``dt``.

    Applies the point-in-time effective-universe contract and excludes assets
    outside their listing window or covered by a full-day suspension. Fails closed
    when required membership coverage is missing rather than widening to all
    assets. See ``TECHNICAL_GUIDE.md`` section 1.
    """
    cache_key = (
        'eligible_backtest_asset_ids',
        dt.isoformat(),
        cache.get('universe_policy'),
        cache.get('st_layer'),
        tuple(cache.get('pit_index_codes') or ()),
    )
    if cache_key in cache:
        return cache[cache_key]

    eligible_asset_ids = effective_universe_tradeable_asset_ids(
        dt,
        context=f'Backtest universe selection for {dt}',
        index_codes=cache.get('pit_index_codes') or None,
        policy=cache.get('universe_policy') or None,
        st_layer=cache.get('st_layer'),
    )
    cache[cache_key] = eligible_asset_ids
    return eligible_asset_ids


def _resolve_macro_context_for_date(dt, cache):
    cache_key = ('macro_context', dt.isoformat())
    if cache_key in cache:
        return cache[cache_key]

    context = (
        MarketContext.objects.filter(
            context_key='current',
            is_active=True,
            starts_at__lte=dt,
        )
        .filter(models.Q(ends_at__isnull=True) | models.Q(ends_at__gte=dt))
        .order_by('-starts_at', '-updated_at')
        .first()
    )

    if context is None:
        context = (
            MarketContext.objects.filter(context_key='current', is_active=True, starts_at__lte=dt)
            .order_by('-starts_at', '-updated_at')
            .first()
        )

    result = {
        'macro_phase': getattr(context, 'macro_phase', None),
        'event_tag': getattr(context, 'event_tag', ''),
    }
    cache[cache_key] = result
    return result


def _macro_rank_multiplier(macro_phase, up_probability):
    if up_probability is None:
        return DECIMAL_1

    up = _d(up_probability)
    if macro_phase == MarketContext.MacroPhase.RECOVERY:
        return Decimal('1.00') + max(DECIMAL_0, up - Decimal('0.50')) * Decimal('0.40')
    if macro_phase == MarketContext.MacroPhase.OVERHEAT:
        return Decimal('0.98') + max(DECIMAL_0, up - Decimal('0.55')) * Decimal('0.25')
    if macro_phase == MarketContext.MacroPhase.STAGFLATION:
        return Decimal('0.90') + max(DECIMAL_0, up - Decimal('0.60')) * Decimal('0.30')
    if macro_phase == MarketContext.MacroPhase.RECESSION:
        return Decimal('0.85') + max(DECIMAL_0, up - Decimal('0.65')) * Decimal('0.25')
    return DECIMAL_1


def _trade_score_scope(run):
    scope = str((run.parameters or {}).get('trade_score_scope', 'independent')).lower()
    return scope if scope in VALID_TRADE_SCORE_SCOPES else 'independent'


def _candidate_mode(run):
    mode = str((run.parameters or {}).get('candidate_mode', 'top_n')).lower()
    return mode if mode in {'top_n', 'trade_score'} else 'top_n'


def _top_n_metric(run, fallback_horizon):
    params = run.parameters or {}
    metric = str(params.get('top_n_metric') or '').lower()
    if metric not in VALID_TOP_N_METRICS:
        metric = DEFAULT_TOP_N_METRIC_BY_HORIZON.get(int(fallback_horizon), 'up_prob_7d')
    metric_horizon = TOP_N_METRIC_HORIZON_MAP.get(metric, int(fallback_horizon))
    return metric, metric_horizon


def _is_directional_metric(metric):
    return str(metric or '').startswith(DIRECTIONAL_METRIC_PREFIX)


def _directional_threshold(run):
    raw = (run.parameters or {}).get('directional_threshold')
    if raw is None:
        return None
    try:
        value = Decimal(str(raw))
    except Exception:
        return None
    return value if Decimal('-1') <= value <= Decimal('1') else None


def _candidate_rank_value(payload, directional):
    up_probability = _to_decimal_or_none(payload.get('up_probability')) or DECIMAL_0
    if not directional:
        return up_probability
    down_probability = _to_decimal_or_none(payload.get('down_probability')) or DECIMAL_0
    return up_probability - down_probability


def _max_positions(run):
    params = run.parameters or {}
    if _candidate_mode(run) == 'trade_score':
        return max(1, int(params.get('max_positions', params.get('top_n', 5))))
    return 10 ** 6


def _trade_score_threshold(run):
    return _d((run.parameters or {}).get('trade_score_threshold', '1.0'))


def _use_macro_context(run):
    return bool((run.parameters or {}).get('use_macro_context', False))


def _enable_stop_target_exit(run):
    """Whether early ``STOP_LOSS`` / ``TARGET_PRICE`` exits are on for this run.

    Off by default, and the default is a measurement choice rather than a caution:
    with only a daily close there is no intraday path, so a stop that would have
    triggered mid-session cannot be distinguished from one that did. Enabling it lets
    the engine exit early on a condition it cannot actually observe, which changes
    which positions are open on the scheduled exit day -- so results across the flag
    are not comparable and a run must state which mode produced them.
    """
    return bool((run.parameters or {}).get('enable_stop_target_exit', False))


def _prediction_universe(run):
    """What this run PREDICTS over: its own arm, or a shared superset.

    Defaults to ``arm``, so every existing run keeps predicting exactly what it may trade.
    """
    raw_value = str((run.parameters or {}).get('prediction_universe') or PREDICTION_UNIVERSE_ARM).lower()
    return raw_value if raw_value in VALID_PREDICTION_UNIVERSES else PREDICTION_UNIVERSE_ARM


def _st_layer_override(run):
    """Per-run ST-exclusion override, or ``None`` to inherit the policy default.

    ``None`` means "resolve from the policy and the global switch"; an explicit
    boolean is honored by ``resolve_st_layer``, which fails closed when ST is
    requested while ``ST_LAYER_ENABLED`` is False.
    """
    raw_value = (run.parameters or {}).get('st_layer')
    if raw_value is None:
        return None
    return bool(raw_value)


def _trade_decision_policy(run):
    raw_policy = (run.parameters or {}).get('trade_decision_policy') or {}
    if not isinstance(raw_policy, dict):
        return {}
    policy = {}
    if 'include_near_round_target' in raw_policy:
        policy['include_near_round_target'] = bool(raw_policy['include_near_round_target'])
    for key in ('min_target_return_pct', 'min_stop_distance_pct'):
        value = _to_decimal_or_none(raw_policy.get(key))
        if value is not None:
            policy[key] = value
    return policy


def _trade_decision_policy_cache_key(policy):
    return tuple(sorted((key, str(value)) for key, value in (policy or {}).items()))


def _payload_trade_decision_policy(policy):
    payload = {}
    for key, value in (policy or {}).items():
        payload[key] = float(value) if isinstance(value, Decimal) else value
    return payload


def _predict_lightgbm_for_asset(asset_id, dt, horizon, cache, trade_decision_policy=None, run=None):
    cache_key = _lightgbm_prediction_cache_key(asset_id, dt, horizon, trade_decision_policy)
    if cache_key in cache:
        return cache[cache_key]

    runtime = _get_lightgbm_runtime(run, horizon, cache)
    model_artifact = runtime['model_artifact']
    artifacts = runtime['artifacts']
    feature_names = runtime['feature_names']

    _set_lightgbm_runtime_execution(cache, 'cpu_serial', 1)

    features_started = perf_counter()
    missing_value_strategy = runtime['missing_value_strategy']
    features_dict = _extract_features_for_asset(
        asset_id, dt, missing_value_strategy=missing_value_strategy, cache=cache,
    )
    _add_lightgbm_runtime_time(cache, 'feature_extraction_seconds', perf_counter() - features_started)

    row_assembly_started = perf_counter()
    X = np.array([
        _resolve_prediction_feature_value(features_dict, name, missing_value_strategy=missing_value_strategy)
        for name in feature_names
    ]).reshape(1, -1)
    _add_lightgbm_runtime_time(cache, 'row_assembly_seconds', perf_counter() - row_assembly_started)

    scaler_started = perf_counter()
    X_scaled = artifacts['scaler'].transform(X)
    _add_lightgbm_runtime_time(cache, 'scaler_transform_seconds', perf_counter() - scaler_started)

    inference_started = perf_counter()
    prediction_result = _predict_lightgbm_probabilities_for_scaled_matrix(artifacts, X_scaled)
    calibrated_probs = prediction_result['calibrated_probabilities'][0]
    _add_lightgbm_runtime_time(cache, 'probability_inference_seconds', perf_counter() - inference_started)
    payload = _build_lightgbm_prediction_payload(
        asset_id,
        dt,
        horizon,
        calibrated_probs,
        cache,
        model_artifact,
        trade_decision_policy=trade_decision_policy,
    )
    cache[cache_key] = payload
    return payload


def _build_lightgbm_prediction_map(dt, horizon, cache, trade_decision_policy=None, run=None):
    build_started = perf_counter()
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    cache_key = ('lightgbm_prediction_map', dt.isoformat(), int(horizon), policy_key)
    if cache_key in cache:
        return cache[cache_key]

    _increment_lightgbm_runtime_count(cache, 'prediction_map_calls')

    matrix_cache_key = None
    if run is not None and _matrix_signal_scope(run):
        runtime = _get_lightgbm_runtime(run, horizon, cache)
        model_artifact = runtime['model_artifact']
        matrix_cache_key = _matrix_signal_cache_key(
            run,
            'lightgbm',
            dt,
            horizon,
            ('LightGBMModelArtifact', model_artifact.id, model_artifact.version),
            policy_key,
            _prediction_universe_cache_key(cache),
        )
        cached_entry = _matrix_signal_cache_get(matrix_cache_key) if matrix_cache_key else None
        cached_mapping = _matrix_signal_cache_mapping(cached_entry)
        cached_runtime = _matrix_signal_cache_runtime(cached_entry)
        if cached_mapping is not None:
            _increment_lightgbm_runtime_count(cache, 'matrix_cache_hits')
            if cached_runtime:
                _set_lightgbm_runtime_execution(
                    cache,
                    cached_runtime.get('inference_backend'),
                    cached_runtime.get('batch_size'),
                )
            cache[cache_key] = cached_mapping
            return cached_mapping

    runtime = _get_lightgbm_runtime(run, horizon, cache)
    resolved_backend = _resolved_lightgbm_inference_backend(
        run,
        horizon=horizon,
        cache=cache,
        runtime=runtime,
    )
    if resolved_backend == 'cpu_batched':
        _set_lightgbm_runtime_execution(cache, 'cpu_batched', _lightgbm_batch_size(run))
    elif resolved_backend == 'cuda':
        _set_lightgbm_runtime_execution(cache, 'cuda', _lightgbm_batch_size(run))
    else:
        _set_lightgbm_runtime_execution(cache, 'cpu_serial', 1)

    asset_ids = _prediction_eligible_asset_ids(dt, cache)
    for prime_date in _lightgbm_indicator_prime_dates(dt):
        prime_indicator_candidates(asset_ids, prime_date, LIGHTGBM_INDICATOR_SIGNATURES, cache)
    _prime_extractor_feature_cache(asset_ids, dt, cache)
    _prime_decision_ohlcv_cache(asset_ids, dt, cache)
    prime_indicator_candidates(asset_ids, dt, LIGHTGBM_DECISION_INDICATOR_SIGNATURES, cache)
    asset_loop_started = perf_counter()
    if resolved_backend == 'cpu_batched':
        mapping = _predict_lightgbm_for_assets_batched(
            asset_ids,
            dt,
            horizon,
            cache,
            trade_decision_policy=trade_decision_policy,
            run=run,
            inference_backend='cpu_batched',
        )
    elif resolved_backend == 'cuda':
        mapping = _predict_lightgbm_for_assets_batched(
            asset_ids,
            dt,
            horizon,
            cache,
            trade_decision_policy=trade_decision_policy,
            run=run,
            inference_backend='cuda',
        )
    else:
        mapping = {}
        for asset_id in asset_ids:
            mapping[asset_id] = _predict_lightgbm_for_asset(
                asset_id,
                dt,
                horizon,
                cache,
                trade_decision_policy,
                run=run,
            )
    _add_lightgbm_runtime_time(cache, 'asset_loop_seconds', perf_counter() - asset_loop_started)
    _add_lightgbm_runtime_time(cache, 'prediction_map_build_seconds', perf_counter() - build_started)

    cache[cache_key] = mapping
    if matrix_cache_key:
        _matrix_signal_cache_set(matrix_cache_key, _lightgbm_matrix_signal_cache_entry(mapping, cache))
    return mapping


def _predict_heuristic_for_asset(asset_id, dt, horizon, cache, trade_decision_policy=None):
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    cache_key = ('heuristic_prediction', int(asset_id), dt.isoformat(), int(horizon), policy_key)
    if cache_key in cache:
        return cache[cache_key]

    model_context = _get_heuristic_model_context(cache)
    features = _feature_snapshot(asset_id, dt, cache=cache)
    up, flat, down = _probabilities_from_features(features, horizon, '')
    predicted_label = _predicted_label(up, flat, down)
    confidence = _confidence(up, flat, down)
    trade_decision = estimate_trade_decision(
        asset_id=asset_id,
        as_of=dt,
        horizon_days=horizon,
        up_probability=up,
        predicted_label=predicted_label,
        policy_options=trade_decision_policy,
        cache=cache,
    )

    payload = {
        'up_probability': up,
        'flat_probability': flat,
        'down_probability': down,
        'confidence': confidence,
        'predicted_label': predicted_label,
        'trade_score': trade_decision.get('trade_score'),
        'target_price': trade_decision.get('target_price'),
        'stop_loss_price': trade_decision.get('stop_loss_price'),
        'risk_reward_ratio': trade_decision.get('risk_reward_ratio'),
        'suggested': bool(trade_decision.get('suggested') or False),
        'model_version_id': model_context['model_version_id'],
        'model_version': model_context['model_version'],
        'generated_on_demand': True,
    }
    if trade_decision_policy:
        payload['trade_decision_policy'] = _payload_trade_decision_policy(trade_decision_policy)
    cache[cache_key] = payload
    return payload


#: The indicator reads one heuristic candidate day performs, as
#: `(indicator_type, parameter_key, parameter_value, limit)`.
#:
#: Listed here rather than discovered because the alternative is priming whatever a probe
#: happened to see: `_feature_snapshot` alone asks for RSI/14 and MOM_5D/5, while
#: `estimate_trade_decision` (`apps/prediction/odds.py:99-101`) adds BBANDS/20 and SMA/60 and
#: SMA/50 -- and the SMA pair is the most expensive part of the day. A signature missing from
#: this list is not a wrong answer: it falls back to the old per-asset read and shows up in
#: `INDICATOR_PREFETCH_STATS['fallback']`, which is how staleness becomes visible instead of
#: silent.
HEURISTIC_INDICATOR_SIGNATURES = (
    ('RSI', 'timeperiod', 14, 1),
    ('MOM_5D', 'n_days', 5, 1),
    ('BBANDS', 'timeperiod', 20, 1),
    ('SMA', 'timeperiod', 60, 1),
    ('SMA', 'timeperiod', 50, 1),
)

# Derived from the LightGBM single-asset extractor: latest_rsi(timeperiod=14) and
# latest_momentum(n_days=5), each read at as_of and at the 3/5/10-session lag dates,
# plus latest_rs_score (RS_SCORE, no parameter filter) at the same dates. RS_SCORE now
# goes through _matching_indicator_rows so the candidate prefetch can serve it.
#
# Do NOT expand this set without re-measuring. Adding RETURN_3/5/10D,
# RELATIVE_VOLUME_5/20D, REALIZED_VOLATILITY_5D, BBANDS/20 and SMA/50/60 cut the
# same-date query count 8,217 -> 5,058 but raised the pass 22.5 s -> 71.8 s
# (BBANDS/SMA alone: 28.3 s), because every signature runs a correlated
# ArraySubquery over the whole eligible list for each of the 18 prime dates.
LIGHTGBM_INDICATOR_SIGNATURES = (
    ('RSI', 'timeperiod', 14, 1),
    ('MOM_5D', 'n_days', 5, 1),
    ('RS_SCORE', None, None, 1),
)


def _prime_extractor_feature_cache(asset_ids, dt, cache):
    """Preload the extractor's recent-row window and latest FactorScore, one query each.

    ``_get_recent_ohlcv_rows(limit=25)`` is a plain ordered slice with no gate, and
    ``_latest_factor_score`` is a plain ``order_by('-date').first()``; both are installed
    under the exact cache keys their cache-keyed readers use, so the primed path returns
    the same row objects the single-asset queries would.
    """
    from django.contrib.postgres.expressions import ArraySubquery
    from django.db.models import OuterRef

    from apps.prediction import tasks_lightgbm as tl

    asset_ids = list(asset_ids)
    if not asset_ids:
        return 0
    columns = {}
    for field in ('date', 'close', 'volume'):
        correlated = (
            OHLCV.objects.filter(asset_id=OuterRef('pk'), date__lte=dt)
            .order_by('-date')
            .values(field)[:25]
        )
        columns[field] = dict(
            Asset.objects.filter(id__in=asset_ids)
            .annotate(values=ArraySubquery(correlated))
            .values_list('id', 'values')
        )
    factor_pks = dict(
        Asset.objects.filter(id__in=asset_ids)
        .annotate(values=ArraySubquery(
            FactorScore.objects.filter(
                asset_id=OuterRef('pk'),
                date__lte=dt,
                mode=FactorScore.FactorMode.COMPOSITE,
            ).order_by('-date').values('pk')[:1]
        ))
        .values_list('id', 'values')
    )
    wanted = sorted({pk for pks in factor_pks.values() for pk in (pks or [])})
    hydrated = {row.pk: row for row in FactorScore.objects.filter(pk__in=wanted)} if wanted else {}
    primed = 0
    for asset_id in asset_ids:
        dates = columns['date'].get(asset_id) or []
        closes = columns['close'].get(asset_id) or []
        volumes = columns['volume'].get(asset_id) or []
        cache[tl._runtime_cache_key('recent_ohlcv_rows', int(asset_id), str(dt), 25)] = [
            {'date': row_date, 'close': close, 'volume': volume}
            for row_date, close, volume in zip(dates, closes, volumes)
        ]
        pk_list = factor_pks.get(asset_id) or []
        factor = hydrated.get(pk_list[0]) if pk_list else None
        cache[tl._runtime_cache_key('latest_factor_score', int(asset_id), str(dt))] = factor
        primed += 1
    return primed
LIGHTGBM_INDICATOR_PRIME_SESSIONS = 18


def _prime_decision_ohlcv_cache(asset_ids, dt, cache):
    """Install the odds decision read (last 60 high/low rows) for every asset in two queries.

    The single-asset read in ``odds.estimate_trade_decision`` has no freshness gate --
    it is a plain ``values('high', 'low')[:60]`` -- so priming the same ordered slice is
    equivalent by construction. High and low arrive as two aligned ArraySubqueries (same
    filter, same ordering, same limit), zipped back into the dict rows the read caches.
    """
    from django.contrib.postgres.expressions import ArraySubquery
    from django.db.models import OuterRef

    from apps.prediction.odds import _cache_key as odds_cache_key

    asset_ids = list(asset_ids)
    if not asset_ids:
        return 0
    columns = {}
    for field in ('high', 'low'):
        correlated = (
            OHLCV.objects.filter(asset_id=OuterRef('pk'), date__lte=dt)
            .order_by('-date')
            .values(field)[:60]
        )
        columns[field] = dict(
            Asset.objects.filter(id__in=asset_ids)
            .annotate(values=ArraySubquery(correlated))
            .values_list('id', 'values')
        )
    primed = 0
    for asset_id in asset_ids:
        highs = columns['high'].get(asset_id) or []
        lows = columns['low'].get(asset_id) or []
        cache[odds_cache_key('recent_rows', int(asset_id), str(dt))] = [
            {'high': high, 'low': low} for high, low in zip(highs, lows)
        ]
        primed += 1
    return primed

# The decision-side reads are not covered by the 18-date prime above: odds.py
# estimate_trade_decision reads BBANDS/SMA60/SMA50, and the extractor reads the
# RETURN/RELATIVE_VOLUME/REALIZED_VOLATILITY indicators, all unprimed. Expanding the
# 18-date set to include them was measured at 22.5 s -> 71.8 s (comment above), so they
# are primed at the candidate date only -- one date's ArraySubquery per signature instead
# of eighteen.
LIGHTGBM_DECISION_INDICATOR_SIGNATURES = (
    ('BBANDS', 'timeperiod', 20, 1),
    ('SMA', 'timeperiod', 60, 1),
    ('SMA', 'timeperiod', 50, 1),
    ('RETURN_3D', 'n_days', 3, 1),
    ('RETURN_5D', 'n_days', 5, 1),
    ('RETURN_10D', 'n_days', 10, 1),
    ('RELATIVE_VOLUME_5D', 'n_days', 5, 1),
    ('RELATIVE_VOLUME_20D', 'n_days', 20, 1),
    ('REALIZED_VOLATILITY_5D', 'window', 5, 1),
)


def _lightgbm_indicator_prime_dates(dt):
    return list(
        ExchangeTradingCalendar.objects.filter(trade_date__lte=dt, is_open=True)
        .values_list('trade_date', flat=True)
        .distinct()
        .order_by('-trade_date')[:LIGHTGBM_INDICATOR_PRIME_SESSIONS]
    )[::-1]


def _build_heuristic_prediction_map(dt, horizon, cache, trade_decision_policy=None):
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    cache_key = ('heuristic_prediction_map', dt.isoformat(), int(horizon), policy_key)
    if cache_key in cache:
        return cache[cache_key]

    model_context = _get_heuristic_model_context(cache)
    matrix_cache_key = None
    scope_run = cache.get('matrix_signal_scope_run')
    if scope_run is not None:
        matrix_cache_key = _matrix_signal_cache_key(
            scope_run,
            'heuristic',
            dt,
            horizon,
            ('ModelVersion', model_context.get('model_version_id'), model_context.get('model_version')),
            policy_key,
        )
        cached_mapping = _matrix_signal_cache_get(matrix_cache_key) if matrix_cache_key else None
        if cached_mapping is not None:
            cache[cache_key] = cached_mapping
            return cached_mapping

    mapping = {}
    eligible_asset_ids = list(_eligible_backtest_asset_ids(dt, cache))
    prime_indicator_candidates(eligible_asset_ids, dt, HEURISTIC_INDICATOR_SIGNATURES, cache)
    _prime_decision_ohlcv_cache(eligible_asset_ids, dt, cache)
    for asset_id in eligible_asset_ids:
        mapping[asset_id] = _predict_heuristic_for_asset(asset_id, dt, horizon, cache, trade_decision_policy)

    cache[cache_key] = mapping
    if matrix_cache_key:
        _matrix_signal_cache_set(matrix_cache_key, mapping)
    return mapping


def _predict_lstm_for_asset(asset_id, dt, horizon, cache, trade_decision_policy=None, run=None):
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    cache_key = ('lstm_prediction', int(asset_id), dt.isoformat(), int(horizon), policy_key)
    if cache_key in cache:
        return cache[cache_key]

    runtime_cache = cache.setdefault('lstm_runtime_cache', {})
    model_version = _get_selected_lstm_model_version(run, runtime_cache)
    prediction = _predict_with_lstm(
        asset_id=asset_id,
        target_date=dt,
        horizon_days=horizon,
        model_version=model_version,
        cache=runtime_cache,
    )
    if prediction is None:
        cache[cache_key] = None
        return None

    if trade_decision_policy:
        trade_decision = estimate_trade_decision(
            asset_id=asset_id,
            as_of=dt,
            horizon_days=horizon,
            up_probability=_d(prediction.get('up_probability', 0)),
            predicted_label=prediction.get('predicted_label') or '',
            policy_options=trade_decision_policy,
            cache=cache,
        )
    else:
        trade_decision = prediction.get('trade_decision') or {}
    model_version = prediction.get('model_version')
    payload = {
        'up_probability': _d(prediction.get('up_probability', 0)),
        'flat_probability': _d(prediction.get('flat_probability', 0)),
        'down_probability': _d(prediction.get('down_probability', 0)),
        'confidence': _d(prediction.get('confidence', 0)),
        'predicted_label': prediction.get('predicted_label') or '',
        'trade_score': trade_decision.get('trade_score'),
        'target_price': trade_decision.get('target_price'),
        'stop_loss_price': trade_decision.get('stop_loss_price'),
        'risk_reward_ratio': trade_decision.get('risk_reward_ratio'),
        'suggested': bool(trade_decision.get('suggested') or False),
        'model_version_id': getattr(model_version, 'id', None),
        'model_version': getattr(model_version, 'version', None),
        'generated_on_demand': True,
    }
    if trade_decision_policy:
        payload['trade_decision_policy'] = _payload_trade_decision_policy(trade_decision_policy)
    cache[cache_key] = payload
    return payload


def _build_lstm_prediction_map(dt, horizon, cache, trade_decision_policy=None, run=None):
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    cache_key = ('lstm_prediction_map', dt.isoformat(), int(horizon), policy_key)
    if cache_key in cache:
        return cache[cache_key]

    asset_ids = _eligible_backtest_asset_ids(dt, cache)
    runtime_cache = cache.setdefault('lstm_runtime_cache', {})
    _prime_lstm_inference_asset_ids(runtime_cache, dt, asset_ids)

    mapping = {}
    for asset_id in asset_ids:
        payload = _predict_lstm_for_asset(
            asset_id,
            dt,
            horizon,
            cache,
            trade_decision_policy,
            run=run,
        )
        if payload is not None:
            mapping[asset_id] = payload

    cache[cache_key] = mapping
    return mapping


def _record_candidate_cross_section(run, dt, ranked_rows, selected_count):
    """Persist one day's full ranked candidate list before it is truncated (#147).

    Observation only: the caller keeps returning ``ranked_rows[:selected_count]`` to
    the trade logic exactly as before. Losers are stored with
    ``candidate_selected = False`` so a rejected candidate can be re-examined later,
    which was impossible while the truncation was the only record of the ranking.
    """
    if run is None or getattr(run, 'pk', None) is None:
        # No bound run (prediction previews) or an unsaved one (ranking unit tests):
        # there is no run row to attach the observation to.
        return
    rankings = []
    for position, row in enumerate(ranked_rows, start=1):
        payload = row.get('signal_payload') or {}
        rankings.append({
            'asset_id': row.get('asset_id'),
            'rank': position,
            'rank_value': float(row['rank_value']) if row.get('rank_value') is not None else None,
            'up_probability': payload.get('up_probability'),
            'combined_up_probability': payload.get('combined_up_probability'),
            'trade_score': payload.get('trade_score'),
            'bottom_probability_score': payload.get('bottom_probability_score'),
            'candidate_selected': position <= selected_count,
        })
    StockCandidateCrossSection.objects.update_or_create(
        run=run, date=dt,
        defaults={'rankings': rankings, 'candidate_count': len(rankings)},
    )


def _build_trade_score_candidates(run, dt, horizon, up_threshold, max_positions, cache):
    scope = _trade_score_scope(run)
    threshold = _trade_score_threshold(run)
    prediction_source = _prediction_source(run)
    trade_decision_policy = _trade_decision_policy(run)
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)

    cache_key = ('trade_score_candidates', scope, prediction_source, dt.isoformat(), horizon, str(up_threshold), str(threshold), max_positions, policy_key)
    if cache_key in cache:
        return cache[cache_key]

    heuristic_map = _build_heuristic_prediction_map(dt, horizon, cache, trade_decision_policy)
    lightgbm_map = _build_lightgbm_prediction_map(dt, horizon, cache, trade_decision_policy, run=run) if scope == 'combined' or prediction_source == 'lightgbm' else {}
    lstm_map = _build_lstm_prediction_map(dt, horizon, cache, trade_decision_policy, run=run) if prediction_source == 'lstm' else {}
    selected_rows = []

    if scope == 'combined':
        for asset_id in sorted(set(heuristic_map.keys()) | set(lightgbm_map.keys())):
            h_row = heuristic_map.get(asset_id)
            l_row = lightgbm_map.get(asset_id)
            scores = [x for x in [_to_decimal_or_none(h_row.get('trade_score') if h_row else None), _to_decimal_or_none(l_row.get('trade_score') if l_row else None)] if x is not None]
            up_probs = [x for x in [_to_decimal_or_none(h_row.get('up_probability') if h_row else None), _to_decimal_or_none(l_row.get('up_probability') if l_row else None)] if x is not None]
            if not scores or not up_probs:
                continue

            combined_trade_score = sum(scores, DECIMAL_0) / _d(len(scores))
            combined_up_prob = sum(up_probs, DECIMAL_0) / _d(len(up_probs))
            if combined_trade_score < threshold or combined_up_prob < up_threshold:
                continue

            selected_rows.append({
                'asset_id': asset_id,
                'rank_value': combined_trade_score,
                'signal_payload': {
                    'strategy': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
                    'prediction_source': prediction_source,
                    'candidate_mode': 'trade_score',
                    'trade_score_scope': 'combined',
                    'combined_trade_score': float(combined_trade_score),
                    'combined_up_probability': float(combined_up_prob),
                    'horizon_days': horizon,
                    'heuristic_trade_score': float(h_row['trade_score']) if h_row and h_row.get('trade_score') is not None else None,
                    'lightgbm_trade_score': float(l_row['trade_score']) if l_row and l_row.get('trade_score') is not None else None,
                    'target_price': float(h_row['target_price']) if h_row and h_row.get('target_price') is not None else (float(l_row['target_price']) if l_row and l_row.get('target_price') is not None else None),
                    'stop_loss_price': float(h_row['stop_loss_price']) if h_row and h_row.get('stop_loss_price') is not None else (float(l_row['stop_loss_price']) if l_row and l_row.get('stop_loss_price') is not None else None),
                    'generated_on_demand': True,
                },
            })
    else:
        if prediction_source == 'lightgbm':
            source_map = lightgbm_map
        elif prediction_source == 'lstm':
            source_map = lstm_map
        else:
            source_map = heuristic_map
        for asset_id, row in source_map.items():
            up_prob = _to_decimal_or_none(row.get('up_probability'))
            trade_score = _to_decimal_or_none(row.get('trade_score'))
            if up_prob is None or trade_score is None:
                continue
            if up_prob < up_threshold or trade_score < threshold:
                continue

            payload = {
                'strategy': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
                'prediction_source': prediction_source,
                'candidate_mode': 'trade_score',
                'trade_score_scope': 'independent',
                'horizon_days': horizon,
                'up_probability': float(up_prob),
                'flat_probability': float(row.get('flat_probability') or 0),
                'down_probability': float(row.get('down_probability') or 0),
                'confidence': float(row.get('confidence') or 0),
                'predicted_label': row.get('predicted_label') or '',
                'trade_score': float(trade_score),
                'target_price': float(row['target_price']) if row.get('target_price') is not None else None,
                'stop_loss_price': float(row['stop_loss_price']) if row.get('stop_loss_price') is not None else None,
                'risk_reward_ratio': float(row['risk_reward_ratio']) if row.get('risk_reward_ratio') is not None else None,
                'suggested': bool(row.get('suggested') or False),
                'model_version_id': row.get('model_version_id'),
                'model_version': row.get('model_version'),
                'model_artifact_id': row.get('model_artifact_id'),
                'generated_on_demand': bool(row.get('generated_on_demand', False)),
            }
            selected_rows.append({
                'asset_id': asset_id,
                'rank_value': trade_score,
                'signal_payload': payload,
            })

    selected_rows.sort(key=lambda row: row['rank_value'], reverse=True)
    _record_candidate_cross_section(run, dt, selected_rows, max_positions)
    rows = selected_rows[:max_positions]
    cache[cache_key] = rows
    return rows


def _build_top_n_trade_score_candidates(run, dt, horizon, up_threshold, top_n, cache):
    prediction_source = _prediction_source(run)
    trade_decision_policy = _trade_decision_policy(run)
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    cache_key = ('top_n_trade_score_candidates', prediction_source, dt.isoformat(), horizon, str(up_threshold), top_n, policy_key)
    if cache_key in cache:
        return cache[cache_key]

    if prediction_source == 'lightgbm':
        source_map = _build_lightgbm_prediction_map(dt, horizon, cache, trade_decision_policy, run=run)
    elif prediction_source == 'lstm':
        source_map = _build_lstm_prediction_map(dt, horizon, cache, trade_decision_policy, run=run)
    else:
        source_map = _build_heuristic_prediction_map(dt, horizon, cache, trade_decision_policy)

    selected_rows = []
    for asset_id, row in source_map.items():
        up_prob = _to_decimal_or_none(row.get('up_probability'))
        trade_score = _to_decimal_or_none(row.get('trade_score'))
        if up_prob is None or trade_score is None:
            continue
        if up_prob < up_threshold:
            continue

        selected_rows.append({
            'asset_id': asset_id,
            'rank_value': trade_score,
            'signal_payload': {
                'strategy': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
                'prediction_source': prediction_source,
                'candidate_mode': 'top_n',
                'top_n_metric': 'trade_score',
                'horizon_days': horizon,
                'up_probability': float(up_prob),
                'flat_probability': float(row.get('flat_probability') or 0),
                'down_probability': float(row.get('down_probability') or 0),
                'confidence': float(row.get('confidence') or 0),
                'predicted_label': row.get('predicted_label') or '',
                'trade_score': float(trade_score),
                'target_price': float(row['target_price']) if row.get('target_price') is not None else None,
                'stop_loss_price': float(row['stop_loss_price']) if row.get('stop_loss_price') is not None else None,
                'risk_reward_ratio': float(row['risk_reward_ratio']) if row.get('risk_reward_ratio') is not None else None,
                'suggested': bool(row.get('suggested') or False),
                'model_artifact_id': row.get('model_artifact_id'),
                'model_version': row.get('model_version'),
                'generated_on_demand': bool(row.get('generated_on_demand', False)),
            },
        })

    selected_rows.sort(key=lambda row: row['rank_value'], reverse=True)
    _record_candidate_cross_section(run, dt, selected_rows, top_n)
    rows = selected_rows[:top_n]
    cache[cache_key] = rows
    return rows


def _normalize_entry_weekdays(raw_value):
    if raw_value in (None, '', []):
        return None

    if isinstance(raw_value, str):
        values = [part.strip().upper() for part in raw_value.split(',') if part.strip()]
    elif isinstance(raw_value, (list, tuple)):
        values = list(raw_value)
    else:
        raise ValueError('entry_weekdays must be a list or comma-separated string.')

    normalized = []
    for item in values:
        if isinstance(item, int):
            weekday = item
        else:
            key = str(item).strip().upper()[:3]
            if key not in WEEKDAY_NAME_TO_INDEX:
                raise ValueError(f'Unsupported weekday value: {item}')
            weekday = WEEKDAY_NAME_TO_INDEX[key]
        if weekday < 0 or weekday > 6:
            raise ValueError(f'Weekday index out of range: {weekday}')
        if weekday not in normalized:
            normalized.append(weekday)
    return normalized or None


def _holding_period_days(run):
    params = run.parameters or {}
    raw_value = params.get('holding_period_days')
    if raw_value is None:
        return 1
    holding_period_days = int(raw_value)
    if holding_period_days <= 0:
        raise ValueError('holding_period_days must be greater than 0.')
    return holding_period_days


def _entry_weekdays(run):
    params = run.parameters or {}
    return _normalize_entry_weekdays(params.get('entry_weekdays'))


def _capital_fraction_per_entry(run, entry_weekdays):
    params = run.parameters or {}
    raw_value = params.get('capital_fraction_per_entry')
    if raw_value is not None:
        fraction = _d(raw_value)
    else:
        fraction = DECIMAL_1

    if fraction <= 0:
        raise ValueError('capital_fraction_per_entry must be greater than 0.')
    return min(fraction, DECIMAL_1)


def _should_enter_position(_dt, _entry_weekdays):
    return True


def _resolve_exit_date(trading_dates, entry_date, holding_period_days):
    """Return the scheduled exit trading date for an entry.

    Resolves to the first trading day on or after ``holding_period_days`` sessions
    past ``entry_date`` using the official calendar, so suspensions and holidays
    shift the exit rather than shortening the hold.
    """
    target_exit_date = entry_date + timedelta(days=holding_period_days)
    position = bisect_left(trading_dates, target_exit_date)
    if position >= len(trading_dates):
        return None
    return trading_dates[position]


def _serialize_provenance_value(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


def _compact_provenance_row(row):
    return {
        key: _serialize_provenance_value(value)
        for key, value in row.items()
        if value not in (None, '', [], {})
    }


def _reference_metadata_subset(metadata):
    if not isinstance(metadata, dict):
        return {}

    row = {}
    for key in (
        'schema_version',
        'effective_universe_policy',
        'universe_version',
        'pit_index_codes',
        'pit_benchmark_code',
        'label_definition',
        'data_snapshot_version',
        'code_version',
        'git_commit',
        'missing_value_strategy',
    ):
        value = metadata.get(key)
        if value not in (None, '', [], {}):
            row[key] = value
    return row


def _collect_run_model_references(run):
    """Collect the model provenance behind a run's executed trades.

    Provenance is read from the ``signal_payload`` of trades that actually
    executed, so a run that opened no positions reports no model references even
    though it did resolve models. That is a known reporting blind spot rather than
    evidence that no model was used.
    """
    version_payloads = {}
    artifact_payloads = {}

    for trade in run.trades.only('signal_payload').all():
        payload = trade.signal_payload or {}
        prediction_source = str(payload.get('prediction_source') or '').lower()
        try:
            horizon_days = int(payload['horizon_days']) if payload.get('horizon_days') is not None else None
        except (TypeError, ValueError):
            horizon_days = None

        if payload.get('model_version_id'):
            try:
                model_version_id = int(payload['model_version_id'])
            except (TypeError, ValueError):
                model_version_id = None
            if model_version_id is not None and model_version_id not in version_payloads:
                version_payloads[model_version_id] = {
                    'prediction_source': prediction_source,
                    'horizon_days': horizon_days,
                }

        if payload.get('model_artifact_id'):
            try:
                model_artifact_id = int(payload['model_artifact_id'])
            except (TypeError, ValueError):
                model_artifact_id = None
            if model_artifact_id is not None and model_artifact_id not in artifact_payloads:
                artifact_payloads[model_artifact_id] = {
                    'prediction_source': prediction_source,
                    'horizon_days': horizon_days,
                }

    references = []
    for model_version in ModelVersion.objects.filter(id__in=version_payloads.keys()).order_by('model_type', 'version'):
        payload_context = version_payloads.get(model_version.id, {})
        references.append(_compact_provenance_row({
            'prediction_source': payload_context.get('prediction_source') or model_version.model_type.lower(),
            'reference_type': 'ModelVersion',
            'reference_id': model_version.id,
            'version': model_version.version,
            'horizon_days': payload_context.get('horizon_days'),
            'status': model_version.status,
            'is_active': model_version.is_active,
            'feature_count': len(model_version.feature_schema or []),
            'training_window_start': model_version.training_window_start,
            'training_window_end': model_version.training_window_end,
            'trained_at': model_version.trained_at,
            **_reference_metadata_subset(model_version.metadata),
        }))

    for artifact in LightGBMModelArtifact.objects.filter(id__in=artifact_payloads.keys()).order_by('horizon_days', 'version'):
        payload_context = artifact_payloads.get(artifact.id, {})
        references.append(_compact_provenance_row({
            'prediction_source': payload_context.get('prediction_source') or 'lightgbm',
            'reference_type': 'LightGBMModelArtifact',
            'reference_id': artifact.id,
            'version': artifact.version,
            'horizon_days': payload_context.get('horizon_days') or artifact.horizon_days,
            'status': artifact.status,
            'is_active': artifact.is_active,
            'feature_count': len(artifact.feature_names or []),
            'training_window_start': artifact.training_window_start,
            'training_window_end': artifact.training_window_end,
            'trained_at': artifact.trained_at,
            **_reference_metadata_subset(artifact.metadata),
        }))

    return references


def _prediction_source(run):
    params = run.parameters or {}
    return str(params.get('prediction_source', 'heuristic')).lower()


def _requested_lightgbm_inference_backend(run):
    params = run.parameters or {}
    return str(params.get('lightgbm_inference_backend', 'auto')).lower()


def _lightgbm_batch_size(run):
    params = run.parameters or {}
    try:
        batch_size = int(params.get('lightgbm_batch_size', DEFAULT_LIGHTGBM_BATCH_SIZE))
    except (TypeError, ValueError):
        batch_size = DEFAULT_LIGHTGBM_BATCH_SIZE
    return max(1, batch_size)


def _resolved_lightgbm_gpu_device_type(runtime):
    if runtime is None:
        return None

    if not runtime.get('cuda_device_resolved'):
        runtime['cuda_device_type'] = _resolve_lightgbm_gpu_predict_device(
            runtime['artifacts'],
            feature_count=len(runtime['feature_names']),
        )
        runtime['cuda_device_resolved'] = True

    return runtime.get('cuda_device_type')


def _resolved_lightgbm_inference_backend(run, horizon=None, cache=None, runtime=None):
    requested = _requested_lightgbm_inference_backend(run)
    if requested in {'auto', 'cpu_batched'}:
        return 'cpu_batched'

    if requested == 'cuda':
        resolved_runtime = runtime
        if resolved_runtime is None and horizon is not None and cache is not None:
            resolved_runtime = _get_lightgbm_runtime(run, horizon, cache)
        if _resolved_lightgbm_gpu_device_type(resolved_runtime):
            return 'cuda'
    return 'cpu_serial'


def _set_lightgbm_runtime_execution(cache, backend, batch_size):
    metrics = _lightgbm_runtime_metrics(cache)
    metrics['inference_backend'] = str(backend or 'cpu_serial')
    metrics['batch_size'] = max(1, int(batch_size or 1))


def _set_lightgbm_runtime_gpu(cache, prediction_result):
    """Record what the runtime ACTUALLY used, not what was requested.

    The probe returns used_gpu/gpu_device_type and the caller used to discard them, so a
    report could say 'cuda' while every prediction ran on CPU. The LightGBM wheel in this
    environment has no GPU device (docs/reference/ml-runtime.md), so the honest expectation
    is used_gpu=False with a CPU fallback -- and the report must show that, not hide it.
    """
    metrics = _lightgbm_runtime_metrics(cache)
    metrics['used_gpu'] = bool((prediction_result or {}).get('used_gpu'))
    metrics['gpu_device_type'] = str((prediction_result or {}).get('gpu_device_type') or '')


def _get_selected_lightgbm_artifact(run, horizon):
    params = run.parameters or {}
    artifact_id = _to_int_or_none(params.get('lightgbm_model_artifact_id'))
    artifact_version = str(params.get('lightgbm_model_artifact_version') or '').strip()

    queryset = LightGBMModelArtifact.objects.filter(
        horizon_days=horizon,
        status=LightGBMModelArtifact.Status.READY,
    )
    if artifact_id is not None:
        model_artifact = queryset.filter(id=artifact_id).first()
        if model_artifact is None:
            raise ValueError(f'Configured LightGBM artifact id {artifact_id} is not READY for horizon {horizon}.')
        return model_artifact

    if artifact_version:
        model_artifact = queryset.filter(version=artifact_version).order_by('-trained_at').first()
        if model_artifact is None:
            raise ValueError(f'Configured LightGBM artifact version {artifact_version} is not READY for horizon {horizon}.')
        return model_artifact

    model_artifact = queryset.filter(is_active=True).order_by('-trained_at').first()
    if model_artifact is None:
        raise ValueError(f'No active LightGBM artifact available for horizon {horizon}.')
    return model_artifact


def _get_selected_lstm_model_version(run, cache):
    params = run.parameters or {}
    version_id = _to_int_or_none(params.get('lstm_model_version_id'))
    version_name = str(params.get('lstm_model_version') or '').strip()
    if version_id is None and not version_name:
        return None

    cache_key = ('selected_lstm_model_version', version_id, version_name)
    if cache_key in cache:
        return cache[cache_key]

    queryset = ModelVersion.objects.filter(
        model_type=ModelVersion.ModelType.LSTM,
        status=ModelVersion.Status.READY,
    )
    if version_id is not None:
        version = queryset.filter(id=version_id).first()
        if version is None:
            raise ValueError(f'Configured LSTM model version id {version_id} is not READY.')
    else:
        version = queryset.filter(version=version_name).order_by('-trained_at', '-created_at').first()
        if version is None:
            raise ValueError(f'Configured LSTM model version {version_name} is not READY.')

    cache[cache_key] = version
    return version


def _get_lightgbm_runtime(run, horizon, cache):
    params = run.parameters or {}
    artifact_id = _to_int_or_none(params.get('lightgbm_model_artifact_id'))
    artifact_version = str(params.get('lightgbm_model_artifact_version') or '').strip()
    # Key on the parameters, not the resolved id: the is_active fallback is itself
    # a DB lookup, so resolving first would still query once per asset.
    selection_key = (
        'lightgbm_runtime_selection', horizon, artifact_id, artifact_version,
        artifact_id is None and not artifact_version,
    )
    if selection_key in cache:
        model_artifact = cache[selection_key]
    else:
        model_artifact = _get_selected_lightgbm_artifact(run, horizon)
        cache[selection_key] = model_artifact

    runtime_key = ('lightgbm_runtime', horizon, model_artifact.id)
    if runtime_key in cache:
        return cache[runtime_key]

    artifacts = _load_model_artifacts(horizon, model_artifact.version)
    if not artifacts:
        raise ValueError(f'Unable to load LightGBM artifacts for horizon {horizon}.')

    runtime = {
        'model_artifact': model_artifact,
        'artifacts': artifacts,
        'feature_names': artifacts['metadata']['feature_names'],
        'missing_value_strategy': _resolve_missing_value_strategy(model_artifact, artifacts),
    }
    cache[runtime_key] = runtime
    return runtime


def _lightgbm_prediction_cache_key(asset_id, dt, horizon, trade_decision_policy=None):
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    return ('lightgbm_prediction', int(asset_id), dt.isoformat(), int(horizon), policy_key)


def _build_lightgbm_prediction_payload(
    asset_id,
    dt,
    horizon,
    calibrated_probs,
    cache,
    model_artifact,
    trade_decision_policy=None,
):
    down_prob, flat_prob, up_prob = [Decimal(str(value)) for value in calibrated_probs]
    confidence = max(up_prob, flat_prob, down_prob)
    predicted_label = ['DOWN', 'FLAT', 'UP'][int(np.argmax(calibrated_probs))]

    trade_decision_started = perf_counter()
    trade_decision = estimate_trade_decision(
        asset_id=asset_id,
        as_of=dt,
        horizon_days=horizon,
        up_probability=up_prob,
        predicted_label=predicted_label,
        policy_options=trade_decision_policy,
        cache=cache,
    )
    _add_lightgbm_runtime_time(cache, 'trade_decision_seconds', perf_counter() - trade_decision_started)
    _increment_lightgbm_runtime_count(cache, 'predicted_asset_count')

    payload = {
        'up_probability': up_prob,
        'flat_probability': flat_prob,
        'down_probability': down_prob,
        'confidence': confidence,
        'predicted_label': predicted_label,
        'trade_score': trade_decision.get('trade_score'),
        'target_price': trade_decision.get('target_price'),
        'stop_loss_price': trade_decision.get('stop_loss_price'),
        'risk_reward_ratio': trade_decision.get('risk_reward_ratio'),
        'suggested': bool(trade_decision.get('suggested') or False),
        'model_artifact_id': model_artifact.id,
        'model_version': model_artifact.version,
        'generated_on_demand': True,
    }
    if trade_decision_policy:
        payload['trade_decision_policy'] = _payload_trade_decision_policy(trade_decision_policy)
    return payload


def _predict_lightgbm_for_assets_batched(
    asset_ids,
    dt,
    horizon,
    cache,
    trade_decision_policy=None,
    run=None,
    inference_backend='cpu_batched',
):
    runtime = _get_lightgbm_runtime(run, horizon, cache)
    model_artifact = runtime['model_artifact']
    artifacts = runtime['artifacts']
    feature_names = runtime['feature_names']
    missing_value_strategy = runtime['missing_value_strategy']
    batch_size = _lightgbm_batch_size(run)

    _set_lightgbm_runtime_execution(cache, inference_backend, batch_size)

    mapping = {}
    uncached_asset_ids = []
    uncached_rows = []
    for asset_id in asset_ids:
        asset_cache_key = _lightgbm_prediction_cache_key(asset_id, dt, horizon, trade_decision_policy)
        cached_payload = cache.get(asset_cache_key)
        if cached_payload is not None:
            mapping[asset_id] = cached_payload
            continue

        features_started = perf_counter()
        features_dict = _extract_features_for_asset(
            asset_id, dt, missing_value_strategy=missing_value_strategy, cache=cache,
        )
        _add_lightgbm_runtime_time(cache, 'feature_extraction_seconds', perf_counter() - features_started)

        row_assembly_started = perf_counter()
        uncached_rows.append([
            _resolve_prediction_feature_value(features_dict, name, missing_value_strategy=missing_value_strategy)
            for name in feature_names
        ])
        _add_lightgbm_runtime_time(cache, 'row_assembly_seconds', perf_counter() - row_assembly_started)
        uncached_asset_ids.append(asset_id)

    if not uncached_asset_ids:
        return mapping

    for batch_start in range(0, len(uncached_asset_ids), batch_size):
        batch_asset_ids = uncached_asset_ids[batch_start:batch_start + batch_size]
        batch_rows = uncached_rows[batch_start:batch_start + batch_size]
        X = np.array(batch_rows)

        scaler_started = perf_counter()
        X_scaled = artifacts['scaler'].transform(X)
        _add_lightgbm_runtime_time(cache, 'scaler_transform_seconds', perf_counter() - scaler_started)

        inference_started = perf_counter()
        prediction_result = _predict_lightgbm_probabilities_for_scaled_matrix(
            artifacts,
            X_scaled,
            prefer_gpu=inference_backend == 'cuda',
        )
        calibrated_probs = prediction_result['calibrated_probabilities']
        _set_lightgbm_runtime_gpu(cache, prediction_result)
        _add_lightgbm_runtime_time(cache, 'probability_inference_seconds', perf_counter() - inference_started)
        if inference_backend == 'cuda' and not prediction_result['used_gpu']:
            _set_lightgbm_runtime_execution(cache, 'cpu_batched', batch_size)
        _increment_lightgbm_runtime_count(cache, 'batch_prediction_calls')
        _increment_lightgbm_runtime_count(cache, 'batch_prediction_rows', len(batch_asset_ids))

        for asset_id, probability_row in zip(batch_asset_ids, calibrated_probs):
            payload = _build_lightgbm_prediction_payload(
                asset_id,
                dt,
                horizon,
                probability_row,
                cache,
                model_artifact,
                trade_decision_policy=trade_decision_policy,
            )
            asset_cache_key = _lightgbm_prediction_cache_key(asset_id, dt, horizon, trade_decision_policy)
            cache[asset_cache_key] = payload
            mapping[asset_id] = payload

    return mapping


def _get_heuristic_model_context(cache):
    context_key = 'heuristic_model_context'
    if context_key in cache:
        return cache[context_key]

    model_version = ModelVersion.objects.filter(
        model_type=ModelVersion.ModelType.ENSEMBLE,
        is_active=True,
        status=ModelVersion.Status.READY,
    ).order_by('-trained_at', '-created_at').first()

    context = {
        'model_version_id': model_version.id if model_version else None,
        'model_version': model_version.version if model_version else 'heuristic-baseline',
    }
    cache[context_key] = context
    return context


def _build_heuristic_candidates(dt, horizon, up_threshold, top_n, cache, trade_decision_policy=None,
                                run=None, top_n_metric=None):
    directional = _is_directional_metric(top_n_metric)
    directional_threshold = _directional_threshold(run) if run is not None and directional else None
    rows = []
    for asset_id, payload in _build_heuristic_prediction_map(dt, horizon, cache, trade_decision_policy).items():
        up = _to_decimal_or_none(payload.get('up_probability')) or DECIMAL_0
        if up < up_threshold:
            continue
        rank_value = _candidate_rank_value(payload, directional)
        if directional_threshold is not None and rank_value < directional_threshold:
            continue
        rows.append({
            'asset_id': asset_id,
            'rank_value': rank_value,
            'signal_payload': {
                'strategy': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
                'prediction_source': 'heuristic',
                'horizon_days': horizon,
                'up_probability': float(up),
                'flat_probability': float(payload.get('flat_probability') or 0),
                'down_probability': float(payload.get('down_probability') or 0),
                'confidence': float(payload.get('confidence') or 0),
                'predicted_label': payload.get('predicted_label') or '',
                'trade_score': float(payload['trade_score']) if payload.get('trade_score') is not None else None,
                'target_price': float(payload['target_price']) if payload.get('target_price') is not None else None,
                'stop_loss_price': float(payload['stop_loss_price']) if payload.get('stop_loss_price') is not None else None,
                'risk_reward_ratio': float(payload['risk_reward_ratio']) if payload.get('risk_reward_ratio') is not None else None,
                'suggested': bool(payload.get('suggested') or False),
                'model_version_id': payload.get('model_version_id'),
                'model_version': payload.get('model_version'),
                'trade_decision_policy': payload.get('trade_decision_policy'),
                'generated_on_demand': True,
            },
        })

    rows.sort(key=lambda row: row['rank_value'], reverse=True)
    _record_candidate_cross_section(run, dt, rows, top_n)
    return rows[:top_n]


def _build_lightgbm_candidates(dt, horizon, up_threshold, top_n, cache, trade_decision_policy=None, run=None,
                               top_n_metric=None):
    mapping = _build_lightgbm_prediction_map(dt, horizon, cache, trade_decision_policy, run=run)
    directional = _is_directional_metric(top_n_metric)
    directional_threshold = _directional_threshold(run) if run is not None and directional else None
    # In superset mode the mapping is wider than this run may trade, so the arm's own
    # universe is applied here. Skipping this filter would let a run trade assets its
    # policy excludes -- the exact failure the surface cache key exists to prevent.
    allowed_asset_ids = None
    if cache.get('prediction_universe') == PREDICTION_UNIVERSE_SUPERSET:
        allowed_asset_ids = set(_eligible_backtest_asset_ids(dt, cache))
    rows = []
    for asset_id, payload in mapping.items():
        if allowed_asset_ids is not None and asset_id not in allowed_asset_ids:
            continue
        up_prob = _to_decimal_or_none(payload.get('up_probability')) or DECIMAL_0
        if up_prob < up_threshold:
            continue
        rank_value = _candidate_rank_value(payload, directional)
        if directional_threshold is not None and rank_value < directional_threshold:
            continue
        rows.append({
            'asset_id': asset_id,
            'rank_value': rank_value,
            'signal_payload': {
                'strategy': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
                'prediction_source': 'lightgbm',
                'horizon_days': horizon,
                'up_probability': float(up_prob),
                'flat_probability': float(payload.get('flat_probability') or 0),
                'down_probability': float(payload.get('down_probability') or 0),
                'confidence': float(payload.get('confidence') or 0),
                'predicted_label': payload.get('predicted_label') or '',
                'trade_score': float(payload['trade_score']) if payload.get('trade_score') is not None else None,
                'target_price': float(payload['target_price']) if payload.get('target_price') is not None else None,
                'stop_loss_price': float(payload['stop_loss_price']) if payload.get('stop_loss_price') is not None else None,
                'risk_reward_ratio': float(payload['risk_reward_ratio']) if payload.get('risk_reward_ratio') is not None else None,
                'suggested': bool(payload.get('suggested') or False),
                'model_artifact_id': payload.get('model_artifact_id'),
                'model_version': payload.get('model_version'),
                'trade_decision_policy': payload.get('trade_decision_policy'),
                'generated_on_demand': bool(payload.get('generated_on_demand') or False),
            },
        })
        if directional_threshold is not None:
            rows[-1]['signal_payload']['directional_threshold'] = float(directional_threshold)
            rows[-1]['signal_payload']['passed_directional_threshold'] = True

    rows.sort(key=lambda row: row['rank_value'], reverse=True)
    _record_candidate_cross_section(run, dt, rows, top_n)
    return rows[:top_n]


def _pick_candidates(run, dt, cache):
    """Select and rank entry candidates for ``dt`` under the run's parameters.

    Generates predictions at runtime for the eligible universe, applies
    ``up_threshold``, then ranks according to ``candidate_mode``:

    ``top_n``
        Rank by ``up_probability`` for ``horizon_days`` and keep ``top_n``.

    ``trade_score``
        Filter on ``trade_score_threshold`` and cap at ``max_positions``. With
        ``trade_score_scope='combined'`` the heuristic and LightGBM scores are
        averaged per asset; ``'independent'`` uses the selected source alone.

    Optional macro-aware ranking multiplies scores by the market-regime factor.
    Each returned candidate carries a ``signal_payload`` recording rank, the
    metric it ranked on, threshold pass/fail, selection state, and model
    provenance -- which is what makes an executed entry explainable after the fact.
    """
    params = run.parameters or {}
    top_n = int(params.get('top_n', 5))

    if run.strategy_type == BacktestRun.StrategyType.BOTTOM_CANDIDATE:
        threshold = _d(params.get('bottom_threshold', '0.60'))
        eligible_asset_ids = _eligible_backtest_asset_ids(dt, cache)
        qs = (
            FactorScore.objects.filter(
                asset_id__in=eligible_asset_ids,
                date=dt,
                mode=FactorScore.FactorMode.COMPOSITE,
                bottom_probability_score__gte=threshold,
            )
            .order_by('-bottom_probability_score')
            .values_list('asset_id', 'bottom_probability_score')
        )
        ranked_rows = [
            {
                'asset_id': asset_id,
                'rank_value': score,
                'signal_payload': {
                    'strategy': BacktestRun.StrategyType.BOTTOM_CANDIDATE,
                    'prediction_source': 'factor_score',
                    'bottom_probability_score': float(score),
                    'generated_on_demand': False,
                },
            }
            for asset_id, score in qs
        ]
        _record_candidate_cross_section(run, dt, ranked_rows, top_n)
        return ranked_rows[:top_n]

    horizon = int(params.get('horizon_days', 7))
    up_threshold = _d(params.get('up_threshold', '0.55'))
    candidate_mode = _candidate_mode(run)
    max_positions = _max_positions(run)
    macro_context_enabled = _use_macro_context(run)
    macro_context = _resolve_macro_context_for_date(dt, cache) if macro_context_enabled else {'macro_phase': None, 'event_tag': ''}

    if candidate_mode == 'trade_score':
        rows = _build_trade_score_candidates(run, dt, horizon, up_threshold, max_positions, cache)
        if macro_context_enabled and rows:
            adjusted_rows = []
            for row in rows:
                up_prob = row['signal_payload'].get('up_probability')
                if up_prob is None:
                    up_prob = row['signal_payload'].get('combined_up_probability')
                multiplier = _macro_rank_multiplier(macro_context.get('macro_phase'), up_prob)
                signal_payload = {
                    **row['signal_payload'],
                    'macro_phase': macro_context.get('macro_phase'),
                    'event_tag': macro_context.get('event_tag') or '',
                    'macro_rank_multiplier': float(multiplier),
                }
                adjusted_rows.append({
                    'asset_id': row['asset_id'],
                    'rank_value': row['rank_value'] * multiplier,
                    'signal_payload': signal_payload,
                })
            adjusted_rows.sort(key=lambda item: item['rank_value'], reverse=True)
            return adjusted_rows[:max_positions]
        return rows

    prediction_source = _prediction_source(run)
    top_n_metric, metric_horizon = _top_n_metric(run, horizon)
    trade_decision_policy = _trade_decision_policy(run)
    policy_key = _trade_decision_policy_cache_key(trade_decision_policy)
    cache_key = ('prediction_candidates', prediction_source, top_n_metric, dt.isoformat(), metric_horizon, str(up_threshold), top_n, policy_key)
    if cache_key in cache:
        rows = cache[cache_key]
    elif top_n_metric == 'trade_score':
        rows = _build_top_n_trade_score_candidates(run, dt, metric_horizon, up_threshold, top_n, cache)
        cache[cache_key] = rows
    elif prediction_source == 'lightgbm':
        rows = _build_lightgbm_candidates(dt, metric_horizon, up_threshold, top_n, cache, trade_decision_policy,
                                          run=run, top_n_metric=top_n_metric)
        for row in rows:
            row['signal_payload']['top_n_metric'] = top_n_metric
            row['signal_payload']['candidate_mode'] = 'top_n'
        cache[cache_key] = rows
    elif prediction_source == 'lstm':
        directional = _is_directional_metric(top_n_metric)
        directional_threshold = _directional_threshold(run) if directional else None
        rows = []
        for asset_id, payload in _build_lstm_prediction_map(dt, metric_horizon, cache, trade_decision_policy, run=run).items():
            up_probability = _to_decimal_or_none(payload.get('up_probability')) or DECIMAL_0
            if up_probability < up_threshold:
                continue
            rank_value = _candidate_rank_value(payload, directional)
            if directional_threshold is not None and rank_value < directional_threshold:
                continue
            rows.append({
                'asset_id': asset_id,
                'rank_value': rank_value,
                'signal_payload': {
                    'strategy': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
                    'prediction_source': 'lstm',
                    'candidate_mode': 'top_n',
                    'top_n_metric': top_n_metric,
                    'horizon_days': metric_horizon,
                    'up_probability': float(payload.get('up_probability') or 0),
                    'flat_probability': float(payload.get('flat_probability') or 0),
                    'down_probability': float(payload.get('down_probability') or 0),
                    'confidence': float(payload.get('confidence') or 0),
                    'predicted_label': payload.get('predicted_label') or '',
                    'trade_score': float(payload['trade_score']) if payload.get('trade_score') is not None else None,
                    'target_price': float(payload['target_price']) if payload.get('target_price') is not None else None,
                    'stop_loss_price': float(payload['stop_loss_price']) if payload.get('stop_loss_price') is not None else None,
                    'risk_reward_ratio': float(payload['risk_reward_ratio']) if payload.get('risk_reward_ratio') is not None else None,
                    'suggested': bool(payload.get('suggested') or False),
                    'model_version_id': payload.get('model_version_id'),
                    'model_version': payload.get('model_version'),
                    'trade_decision_policy': payload.get('trade_decision_policy'),
                    'generated_on_demand': True,
                },
            })
        rows.sort(key=lambda row: row['rank_value'], reverse=True)
        _record_candidate_cross_section(run, dt, rows, top_n)
        rows = rows[:top_n]
        cache[cache_key] = rows
    else:
        rows = _build_heuristic_candidates(dt, metric_horizon, up_threshold, top_n, cache, trade_decision_policy,
                                           run=run, top_n_metric=top_n_metric)
        for row in rows:
            row['signal_payload']['top_n_metric'] = top_n_metric
            row['signal_payload']['candidate_mode'] = 'top_n'
        cache[cache_key] = rows

    if not macro_context_enabled or not rows:
        return rows

    adjusted_rows = []
    for row in rows:
        up_prob = row['signal_payload'].get('up_probability')
        multiplier = _macro_rank_multiplier(macro_context.get('macro_phase'), up_prob)
        signal_payload = {
            **row['signal_payload'],
            'macro_phase': macro_context.get('macro_phase'),
            'event_tag': macro_context.get('event_tag') or '',
            'macro_rank_multiplier': float(multiplier),
        }
        adjusted_rows.append({
            'asset_id': row['asset_id'],
            'rank_value': row['rank_value'] * multiplier,
            'signal_payload': signal_payload,
        })
    adjusted_rows.sort(key=lambda item: item['rank_value'], reverse=True)
    return adjusted_rows[:top_n]


def _backfill_prediction_trade_decision(asset_id, current_date, signal_payload, cache=None):
    if signal_payload.get('strategy') != BacktestRun.StrategyType.PREDICTION_THRESHOLD:
        return signal_payload
    if signal_payload.get('prediction_source') not in PREDICTION_PAYLOAD_SOURCES:
        return signal_payload

    missing_trade_fields = any(
        signal_payload.get(field) is None
        for field in ('trade_score', 'target_price', 'stop_loss_price')
    )
    missing_suggested = signal_payload.get('suggested') is None
    if not missing_trade_fields and not missing_suggested:
        return signal_payload

    horizon = signal_payload.get('horizon_days')
    up_probability = _to_decimal_or_none(signal_payload.get('up_probability'))
    predicted_label = signal_payload.get('predicted_label') or ''
    if horizon is None or up_probability is None or not predicted_label:
        return signal_payload

    try:
        horizon_days = int(horizon)
    except (TypeError, ValueError):
        return signal_payload

    trade_decision = estimate_trade_decision(
        asset_id=asset_id,
        as_of=current_date,
        horizon_days=horizon_days,
        up_probability=up_probability,
        predicted_label=predicted_label,
        policy_options=signal_payload.get('trade_decision_policy'),
        cache=cache,
    )

    for field in ('trade_score', 'target_price', 'stop_loss_price'):
        if signal_payload.get(field) is None and trade_decision.get(field) is not None:
            signal_payload[field] = float(trade_decision[field])
    if signal_payload.get('suggested') is None:
        signal_payload['suggested'] = bool(trade_decision.get('suggested') or False)

    return signal_payload


def _selection_audit_payload(run, row, candidate_rank):
    params = run.parameters or {}
    signal_payload = row.get('signal_payload') or {}
    rank_value = row.get('rank_value')
    payload = {
        'candidate_rank': int(candidate_rank),
        'rank_value': float(rank_value) if rank_value is not None else None,
        'candidate_rank_value': float(rank_value) if rank_value is not None else None,
        'candidate_selected': True,
    }

    up_threshold = params.get('up_threshold')
    if up_threshold is not None:
        payload['up_threshold'] = float(up_threshold)
        up_probability = signal_payload.get('up_probability')
        if up_probability is None:
            up_probability = signal_payload.get('combined_up_probability')
        if up_probability is not None:
            payload['passed_up_threshold'] = float(up_probability) >= float(up_threshold)

    directional_threshold = params.get('directional_threshold')
    if _is_directional_metric(params.get('top_n_metric')) and directional_threshold is not None and rank_value is not None:
        payload['directional_threshold'] = float(directional_threshold)
        payload['passed_directional_threshold'] = float(rank_value) >= float(directional_threshold)

    if str(signal_payload.get('candidate_mode') or '').lower() == 'trade_score':
        trade_score_threshold = params.get('trade_score_threshold')
        if trade_score_threshold is not None:
            payload['trade_score_threshold'] = float(trade_score_threshold)
            trade_score = signal_payload.get('trade_score')
            if trade_score is None:
                trade_score = signal_payload.get('combined_trade_score')
            if trade_score is not None:
                payload['passed_trade_score_threshold'] = float(trade_score) >= float(trade_score_threshold)

    return payload


def _append_or_create_trade(trade_buffer, **trade_kwargs):
    if trade_buffer is None:
        BacktestTrade.objects.create(**trade_kwargs)
        return
    trade_buffer.append(BacktestTrade(**trade_kwargs))


def _flush_trade_buffer(trade_buffer):
    if trade_buffer:
        BacktestTrade.objects.bulk_create(trade_buffer)
        trade_buffer.clear()


EXECUTION_MODEL_SAME_DAY = 'same_day_close'
EXECUTION_MODEL_NEXT_DAY = 'next_day_open'
LIMIT_LOCK_MAX_RETRIES = 3


def _execution_model(run):
    return str((run.parameters or {}).get('execution_model', EXECUTION_MODEL_SAME_DAY)).lower()


def _serialize_pending_entries(entries):
    rows = []
    for entry in entries or []:
        signal = {
            key: (str(value) if isinstance(value, Decimal) else value)
            for key, value in (entry.get('signal_payload') or {}).items()
        }
        rows.append({
            'asset_id': entry['asset_id'],
            'entry_date': entry['entry_date'],
            'exit_date': entry['exit_date'],
            'candidate_rank': entry.get('candidate_rank', 0),
            'retries': int(entry.get('retries', 0)),
            'signal_payload': signal,
        })
    return rows


def _deserialize_pending_entries(rows):
    entries = []
    for entry in rows or []:
        entries.append({
            'asset_id': int(entry['asset_id']),
            'entry_date': entry['entry_date'],
            'exit_date': entry['exit_date'],
            'candidate_rank': int(entry.get('candidate_rank', 0)),
            'retries': int(entry.get('retries', 0)),
            'signal_payload': dict(entry.get('signal_payload') or {}),
        })
    return entries


def _session_fill_lock(
    detail_map, asset_id, current_date, trading_dates, current_index,
    ts_code_map, first_bar_map, suspension_set, st_by_date, side,
):
    """(locked, detail, raw_open) for a fill attempt at ``current_date``'s open.

    Locked when the bar is missing, the asset is suspended, or the raw open sits
    at the board's limit in the fill direction (buy: limit-up; sell: limit-down).
    Limits apply to the RAW price (exchange rounding 0.01, half-up).

    ``st_by_date`` is the **as-of** ST state (``{date: asset_ids}``), not today's name:
    an ST name trades against a 5% board limit instead of 10%, so judging it with the
    wide limit under-locks and the backtest fills on a day it could not have.
    """
    detail = detail_map.get((asset_id, current_date))
    if detail is None or detail['open'] is None or detail['open'] <= 0:
        return True, detail, None
    if (asset_id, current_date) in suspension_set:
        return True, detail, None
    raw_open = None
    if detail['raw_close'] is not None and detail['close'] is not None and detail['close'] > 0:
        raw_open = detail['open'] * detail['raw_close'] / detail['close']
    prev_raw = None
    if current_index > 0:
        prev_detail = detail_map.get((asset_id, trading_dates[current_index - 1]))
        if prev_detail is not None:
            prev_raw = prev_detail['raw_close']
    sessions = None
    first_bar = first_bar_map.get(asset_id)
    if first_bar is not None:
        if first_bar < trading_dates[0]:
            # Listed before the run window: treated as past the new-listing free
            # period. Conservative approximation (a window opening within 5
            # sessions of an IPO would over-lock, never under-lock); the exact
            # count would need full-history sessions per fill.
            sessions = NEW_LISTING_FREE_SESSIONS
        else:
            sessions = current_index - bisect_left(trading_dates, first_bar)
    limit = limit_pct_for(
        ts_code_map.get(asset_id, ''), current_date,
        is_st=asset_id in (st_by_date.get(current_date) or ()),
        sessions_since_listing=sessions,
    )
    if limit is not None and prev_raw is not None and prev_raw > 0 and raw_open is not None:
        if side == 'buy':
            limit_price = (prev_raw * (DECIMAL_1 + limit)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if raw_open >= limit_price:
                return True, detail, raw_open
        else:
            limit_price = (prev_raw * (DECIMAL_1 - limit)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if raw_open <= limit_price:
                return True, detail, raw_open
    return False, detail, raw_open


def _process_pending_fills(
    run, current_date, trading_dates, current_index,
    pending_entries, open_positions, cash,
    detail_map, price_map, fee_config, slippage_bps,
    closed_pnls, max_positions, suspension_set, st_by_date, first_bar_map, ts_code_map,
    trade_buffer=None,
):
    """Fill queued entries/exits at today's open under next_day_open (A4 / STK-05).

    Entries ranked at T's close fill at T+1's open; exits triggered at T's close
    fill at T+1's open. Deployable capital is split evenly across the entries
    filling this session (prereg-declared). Limit-locked or suspended sessions
    defer: entries drop after LIMIT_LOCK_MAX_RETRIES, exits keep waiting (the
    engine never force-closes at a fabricated price).
    """
    initial_capital = _d(run.initial_capital)
    capital_fraction = _capital_fraction_per_entry(run, _entry_weekdays(run))

    fillable = []
    deferred = []
    for entry in pending_entries:
        locked, _detail, _raw_open = _session_fill_lock(
            detail_map, entry['asset_id'], current_date, trading_dates, current_index,
            ts_code_map, first_bar_map, suspension_set, st_by_date, 'buy',
        )
        if locked:
            entry['retries'] = int(entry.get('retries', 0)) + 1
            if entry['retries'] <= LIMIT_LOCK_MAX_RETRIES:
                deferred.append(entry)
            continue
        if len(open_positions) + len(fillable) >= int(max_positions):
            continue
        fillable.append(entry)

    allocation_budget = (
        min(cash, initial_capital * capital_fraction) / _d(len(fillable))
        if fillable else DECIMAL_0
    )
    for entry in fillable:
        asset_id = entry['asset_id']
        detail = detail_map[(asset_id, current_date)]
        buy_close = detail['open']
        slippage_buy = buy_close * slippage_bps / DECIMAL_100 / DECIMAL_100
        buy_price = buy_close + slippage_buy
        buy_amount = _max_buy_amount_for_budget(allocation_budget, fee_config)
        if buy_amount <= 0:
            continue
        quantity = buy_amount / buy_price
        if quantity <= 0:
            continue
        buy_amount = quantity * buy_price
        buy_fee_breakdown = _trade_fee_breakdown(buy_amount, fee_config, is_sell=False)
        buy_fee = buy_fee_breakdown['total_fee']
        total_cost = buy_amount + buy_fee
        if total_cost > cash:
            continue
        cash -= total_cost
        signal_payload = dict(entry.get('signal_payload') or {})
        signal_payload['entry_date'] = entry['entry_date']
        signal_payload['scheduled_exit_date'] = entry['exit_date']
        open_positions.append({
            'asset_id': asset_id,
            'quantity': quantity,
            'buy_amount': buy_amount,
            'buy_fee': buy_fee,
            'buy_price': buy_price,
            'signal_payload': signal_payload,
            'exit_date': date.fromisoformat(entry['exit_date']),
            'target_price': _to_decimal_or_none(signal_payload.get('target_price')),
            'stop_loss_price': _to_decimal_or_none(signal_payload.get('stop_loss_price')),
        })
        _append_or_create_trade(
            trade_buffer,
            backtest_run=run,
            asset_id=asset_id,
            trade_date=current_date,
            side=BacktestTrade.Side.BUY,
            quantity=quantity,
            price=buy_price,
            fee=buy_fee,
            slippage=slippage_buy,
            amount=buy_amount,
            pnl=DECIMAL_0,
            signal_payload=signal_payload,
            metadata={
                'fee_model': fee_config['mode'],
                'fee_breakdown': _fee_breakdown_payload(buy_fee_breakdown),
                'fill_basis': EXECUTION_MODEL_NEXT_DAY,
                'limit_locked': False,
                'retry_count': int(entry.get('retries', 0)),
                'trigger_date': entry['entry_date'],
            },
        )

    remaining_positions = []
    for position in open_positions:
        pending_exit = position.get('pending_exit')
        if not pending_exit:
            remaining_positions.append(position)
            continue
        asset_id = position['asset_id']
        locked, detail, _raw_open = _session_fill_lock(
            detail_map, asset_id, current_date, trading_dates, current_index,
            ts_code_map, first_bar_map, suspension_set, st_by_date, 'sell',
        )
        if locked or detail is None:
            pending_exit['retries'] = int(pending_exit.get('retries', 0)) + 1
            remaining_positions.append(position)
            continue
        sell_close = detail['open']
        slippage_sell = sell_close * slippage_bps / DECIMAL_100 / DECIMAL_100
        sell_price = sell_close - slippage_sell
        sell_amount = position['quantity'] * sell_price
        sell_fee_breakdown = _trade_fee_breakdown(sell_amount, fee_config, is_sell=True)
        sell_fee = sell_fee_breakdown['total_fee']
        pnl = sell_amount - sell_fee - position['buy_amount'] - position['buy_fee']
        cash += sell_amount - sell_fee
        closed_pnls.append(pnl)
        _append_or_create_trade(
            trade_buffer,
            backtest_run=run,
            asset_id=asset_id,
            trade_date=current_date,
            side=BacktestTrade.Side.SELL,
            quantity=position['quantity'],
            price=sell_price,
            fee=sell_fee,
            slippage=slippage_sell,
            amount=sell_amount,
            pnl=pnl,
            signal_payload=position['signal_payload'],
            metadata={
                'exit_reason': pending_exit.get('reason', 'SCHEDULED'),
                'fee_model': fee_config['mode'],
                'fee_breakdown': _fee_breakdown_payload(sell_fee_breakdown),
                'fill_basis': EXECUTION_MODEL_NEXT_DAY,
                'limit_locked': False,
                'retry_count': int(pending_exit.get('retries', 0)),
                'trigger_date': pending_exit.get('trigger_date'),
            },
        )

    return cash, remaining_positions, deferred


def _close_positions_for_date(run, current_date, open_positions, cash, price_map, fee_config, slippage_bps, closed_pnls, enable_stop_target_exit, trade_buffer=None, execution_model=EXECUTION_MODEL_SAME_DAY):
    """Close every open position that should exit on ``current_date``.

    Exit precedence, using the **raw daily close** rather than the
    slippage-adjusted fill price -- the trigger is a market condition, the fill is
    a transaction:

    1. ``close <= stop_loss_price`` -> ``STOP_LOSS`` (checked first: with only a
       daily close the intraday path is unknown, so the conservative exit wins when
       both would trigger).
    2. ``close >= target_price`` -> ``TARGET_PRICE``.
    3. Scheduled exit date reached -> ``SCHEDULED``.
    4. Otherwise the position stays open.

    A missing or non-positive close leaves the position open and retries the
    scheduled exit on the next later date with a usable price; a position is never
    force-closed at a fabricated price. Early exits only apply when
    ``enable_stop_target_exit`` is set.

    Returns ``(cash, remaining_positions)`` and appends realised PnL to
    ``closed_pnls``.
    """
    remaining_positions = []
    for position in open_positions:
        sell_close = price_map.get((position['asset_id'], current_date))
        if not sell_close or sell_close <= 0:
            remaining_positions.append(position)
            continue

        exit_reason = None
        if enable_stop_target_exit:
            stop_loss_price = position.get('stop_loss_price')
            target_price = position.get('target_price')
            if stop_loss_price is not None and sell_close <= stop_loss_price:
                exit_reason = 'STOP_LOSS'
            elif target_price is not None and sell_close >= target_price:
                exit_reason = 'TARGET_PRICE'

        # If the scheduled exit day had no valid close, retry the scheduled sell
        # on the next later tradable date with a usable price.
        if exit_reason is None and current_date < position['exit_date']:
            remaining_positions.append(position)
            continue

        if exit_reason is None:
            exit_reason = 'SCHEDULED'

        if execution_model == EXECUTION_MODEL_NEXT_DAY:
            # Trigger at T's close; fill at T+1's open via _process_pending_fills.
            position['pending_exit'] = {
                'reason': exit_reason,
                'trigger_date': current_date.isoformat(),
                'retries': 0,
            }
            remaining_positions.append(position)
            continue

        slippage_sell = sell_close * slippage_bps / DECIMAL_100 / DECIMAL_100
        sell_price = sell_close - slippage_sell
        sell_amount = position['quantity'] * sell_price
        sell_fee_breakdown = _trade_fee_breakdown(sell_amount, fee_config, is_sell=True)
        sell_fee = sell_fee_breakdown['total_fee']
        pnl = sell_amount - sell_fee - position['buy_amount'] - position['buy_fee']
        cash += sell_amount - sell_fee
        closed_pnls.append(pnl)

        _append_or_create_trade(
            trade_buffer,
            backtest_run=run,
            asset_id=position['asset_id'],
            trade_date=current_date,
            side=BacktestTrade.Side.SELL,
            quantity=position['quantity'],
            price=sell_price,
            fee=sell_fee,
            slippage=slippage_sell,
            amount=sell_amount,
            pnl=pnl,
            signal_payload=position['signal_payload'],
            metadata={
                'exit_reason': exit_reason,
                'fee_model': fee_config['mode'],
                'fee_breakdown': _fee_breakdown_payload(sell_fee_breakdown),
            },
        )

    return cash, remaining_positions


def _open_positions_for_date(
    run,
    current_date,
    exit_date,
    candidate_rows,
    cash,
    initial_capital,
    capital_fraction,
    price_map,
    fee_config,
    slippage_bps,
    open_positions,
    max_positions,
    runtime_cache=None,
    trade_buffer=None,
    execution_model=EXECUTION_MODEL_SAME_DAY,
    pending_entries=None,
):
    """Open positions for ``current_date`` from the ranked candidates.

    Runs after ``_close_positions_for_date`` so capital and position slots freed
    this session are available to reuse. Deployable capital for the entry cycle is
    ``min(cash, initial_capital * capital_fraction_per_entry)``, split evenly
    across the selected candidates; each buy amount is solved against that budget
    **net of** the applicable buy-side fee model, including the minimum-commission
    branch when it binds, so the budget is respected after costs rather than
    before.

    Entry is restricted to the run's ``entry_weekdays`` when supplied. Buy fills
    are ``close + slippage``. Each position records the ``target_price``,
    ``stop_loss_price``, and ``signal_payload`` that ``_close_positions_for_date``
    later consumes; missing trade-decision fields are backfilled from the
    prediction payload by ``_backfill_prediction_trade_decision``.

    Returns the updated cash balance.
    """
    if not candidate_rows:
        return cash

    available_slots = max(0, int(max_positions) - len(open_positions))
    if available_slots <= 0:
        return cash

    candidate_rows = candidate_rows[:available_slots]

    deployable_capital = min(cash, initial_capital * capital_fraction)
    if deployable_capital <= 0:
        return cash

    allocation_budget = deployable_capital / _d(len(candidate_rows))
    for candidate_rank, row in enumerate(candidate_rows, start=1):
        asset_id = row['asset_id']
        signal_payload = {
            **row['signal_payload'],
            **_selection_audit_payload(run, row, candidate_rank),
            'entry_date': current_date.isoformat(),
            'scheduled_exit_date': exit_date.isoformat(),
        }
        buy_close = price_map.get((asset_id, current_date))
        if not buy_close or buy_close <= 0:
            continue
        signal_payload = _backfill_prediction_trade_decision(
            asset_id,
            current_date,
            signal_payload,
            cache=runtime_cache,
        )

        if execution_model == EXECUTION_MODEL_NEXT_DAY:
            # Rank at T's close; queue the fill at T+1's open (A4 / STK-05).
            if pending_entries is not None:
                pending_entries.append({
                    'asset_id': asset_id,
                    'entry_date': current_date.isoformat(),
                    'exit_date': exit_date.isoformat(),
                    'candidate_rank': candidate_rank,
                    'retries': 0,
                    'signal_payload': signal_payload,
                })
            continue

        slippage_buy = buy_close * slippage_bps / DECIMAL_100 / DECIMAL_100
        buy_price = buy_close + slippage_buy
        buy_amount = _max_buy_amount_for_budget(allocation_budget, fee_config)
        if buy_amount <= 0:
            continue
        quantity = buy_amount / buy_price
        if quantity <= 0:
            continue

        buy_amount = quantity * buy_price
        buy_fee_breakdown = _trade_fee_breakdown(buy_amount, fee_config, is_sell=False)
        buy_fee = buy_fee_breakdown['total_fee']
        total_cost = buy_amount + buy_fee
        if total_cost > cash:
            continue

        cash -= total_cost
        open_positions.append({
            'asset_id': asset_id,
            'quantity': quantity,
            'buy_amount': buy_amount,
            'buy_fee': buy_fee,
            'buy_price': buy_price,
            'signal_payload': signal_payload,
            'exit_date': exit_date,
            'target_price': _to_decimal_or_none(signal_payload.get('target_price')),
            'stop_loss_price': _to_decimal_or_none(signal_payload.get('stop_loss_price')),
        })

        _append_or_create_trade(
            trade_buffer,
            backtest_run=run,
            asset_id=asset_id,
            trade_date=current_date,
            side=BacktestTrade.Side.BUY,
            quantity=quantity,
            price=buy_price,
            fee=buy_fee,
            slippage=slippage_buy,
            amount=buy_amount,
            pnl=DECIMAL_0,
            signal_payload=signal_payload,
            metadata={
                'fee_model': fee_config['mode'],
                'fee_breakdown': _fee_breakdown_payload(buy_fee_breakdown),
            },
        )

    return cash


def _portfolio_equity(current_date, cash, open_positions, price_map):
    equity = cash
    for position in open_positions:
        latest_close = price_map.get((position['asset_id'], current_date), position['buy_price'])
        equity += position['quantity'] * latest_close
    return equity


def _calc_max_drawdown(equity_curve):
    if not equity_curve:
        return DECIMAL_0
    peak = equity_curve[0]
    max_dd = DECIMAL_0
    for val in equity_curve:
        if val > peak:
            peak = val
        if peak > 0:
            dd = (peak - val) / peak
            if dd > max_dd:
                max_dd = dd
    return _clamp(max_dd, DECIMAL_0, DECIMAL_1)


def _calc_sharpe(daily_returns):
    if len(daily_returns) < 2:
        return DECIMAL_0
    mu = mean(daily_returns)
    sigma = pstdev(daily_returns)
    if sigma == 0:
        return DECIMAL_0
    sharpe = (Decimal(str(mu)) / Decimal(str(sigma))) * Decimal(str(float(TRADING_DAYS) ** 0.5))
    return _clamp(sharpe, Decimal('-10'), Decimal('10'))


def _serialize_open_positions(open_positions):
    rows = []
    for position in open_positions:
        rows.append({
            **position,
            'quantity': str(position['quantity']),
            'buy_amount': str(position['buy_amount']),
            'buy_fee': str(position['buy_fee']),
            'buy_price': str(position['buy_price']),
            'exit_date': position['exit_date'].isoformat(),
            'target_price': str(position['target_price']) if position.get('target_price') is not None else None,
            'stop_loss_price': str(position['stop_loss_price']) if position.get('stop_loss_price') is not None else None,
        })
    return rows


def _deserialize_open_positions(rows):
    positions = []
    for position in rows or []:
        positions.append({
            **position,
            'quantity': _d(position['quantity']),
            'buy_amount': _d(position['buy_amount']),
            'buy_fee': _d(position['buy_fee']),
            'buy_price': _d(position['buy_price']),
            'exit_date': date.fromisoformat(position['exit_date']),
            'target_price': _d(position['target_price']) if position.get('target_price') is not None else None,
            'stop_loss_price': _d(position['stop_loss_price']) if position.get('stop_loss_price') is not None else None,
        })
    return positions


def _load_runtime_state(run):
    """Rebuild the resumable engine state from ``BacktestRun.report.runtime_state``.

    Returns ``None`` when there is nothing to resume, which is how the caller
    distinguishes a fresh run from a chunked continuation. Every value is re-coerced
    rather than trusted: the state crosses a JSON boundary, so decimals arrive as
    strings and a ``current_index`` that fails to parse would otherwise silently
    restart the run from a wrong day -- resuming from the middle of a window and
    reporting it as a whole run.
    """
    raw_state = (run.report or {}).get('runtime_state')
    if not raw_state:
        return None

    return {
        'current_index': int(raw_state.get('current_index', 0)),
        'cash': _d(raw_state.get('cash', run.initial_capital)),
        'equity_curve': [_d(value) for value in raw_state.get('equity_curve', [])],
        'closed_pnls': [_d(value) for value in raw_state.get('closed_pnls', [])],
        'open_positions': _deserialize_open_positions(raw_state.get('open_positions', [])),
        'pending_entries': _deserialize_pending_entries(raw_state.get('pending_entries', [])),
        'macro_monthly_report': raw_state.get('macro_monthly_report', {}),
        'lightgbm_runtime': _deserialize_lightgbm_runtime_metrics(raw_state.get('lightgbm_runtime')),
    }


def _save_runtime_state(run, state, total_trading_days):
    """Persist the engine state, and the progress counters, into ``run.report``.

    Two fields, one purpose each, and the second is load-bearing for something other
    than the resume: ``apps/core/task_health.py:64`` grants a stalled-looking run the
    chunked-continuation exemption when the report carries ``runtime_state`` or
    ``progress``, and ``:94`` then requires that progress to be *recent* rather than
    merely present. So writing here is what keeps a legitimately running chunk off the
    reap list -- and a run that resumes without refreshing it is a run the orphan
    sweep is entitled to clear.

    Assigns a new dict rather than mutating in place, so a concurrent read of the old
    report cannot observe a half-written state.
    """
    report = dict(run.report or {})
    report['runtime_state'] = {
        'current_index': state['current_index'],
        'cash': str(state['cash']),
        'equity_curve': [str(value) for value in state['equity_curve']],
        'closed_pnls': [str(value) for value in state['closed_pnls']],
        'open_positions': _serialize_open_positions(state['open_positions']),
        'pending_entries': _serialize_pending_entries(state.get('pending_entries', [])),
        'macro_monthly_report': state['macro_monthly_report'],
        'lightgbm_runtime': _serialize_lightgbm_runtime_metrics(state.get('lightgbm_runtime')),
    }
    report['progress'] = {
        'processed_trading_days': state['current_index'],
        'total_trading_days': total_trading_days,
    }
    run.report = report


def _clear_runtime_state(report):
    """Drop the resume scratch from a finished run's report.

    Both keys are engine bookkeeping: ``runtime_state`` is only meaningful while a run
    is mid-chunk, and a stale ``progress`` left behind after completion is what makes a
    finished run look resumable -- and look freshly progressing to the orphan sweep.
    Returns a copy; the caller swaps it in.
    """
    cleaned_report = dict(report or {})
    cleaned_report.pop('runtime_state', None)
    cleaned_report.pop('progress', None)
    return cleaned_report


def revoke_backtest_task(run, *, terminate=False):
    task_id = (run.current_task_id or '').strip()
    if not task_id:
        return False

    current_app.control.revoke(task_id, terminate=terminate)
    return True


def queue_backtest_run(run):
    """Enqueue ``run`` on the ``backtest`` queue and record its task id.

    The task id is persisted on the run so ``apps.core.task_health`` can later
    tell a genuinely executing run from one whose worker disappeared.
    """
    result = run_backtest.delay(run.id)
    next_task_id = getattr(result, 'id', '') or ''
    run.current_task_id = str(next_task_id) if next_task_id else ''
    run.pending_control_action = BacktestRun.ControlAction.NONE
    run.save(update_fields=['current_task_id', 'pending_control_action', 'updated_at'])
    return result


def reset_backtest_run_for_restart(run):
    with transaction.atomic():
        run.trades.all().delete()
        run.status = BacktestRun.Status.PENDING
        run.cash = run.initial_capital
        run.final_value = DECIMAL_0
        run.total_return = DECIMAL_0
        run.annualized_return = DECIMAL_0
        run.max_drawdown = DECIMAL_0
        run.sharpe_ratio = DECIMAL_0
        run.win_rate = DECIMAL_0
        run.total_trades = 0
        run.winning_trades = 0
        run.report = {}
        run.error_message = ''
        run.current_task_id = ''
        run.pending_control_action = BacktestRun.ControlAction.NONE
        run.started_at = None
        run.completed_at = None
        run.save(
            update_fields=[
                'status', 'cash', 'final_value', 'total_return', 'annualized_return',
                'max_drawdown', 'sharpe_ratio', 'win_rate', 'total_trades',
                'winning_trades', 'report', 'error_message', 'current_task_id',
                'pending_control_action', 'started_at', 'completed_at', 'updated_at',
            ]
        )


def _mark_backtest_run_failed(backtest_run_id, error_message):
    last_error = None
    for attempt in range(2):
        try:
            run = BacktestRun.objects.filter(id=backtest_run_id).first()
            if run is None:
                return False
            run.status = BacktestRun.Status.FAILED
            run.error_message = str(error_message)
            run.pending_control_action = BacktestRun.ControlAction.NONE
            run.current_task_id = ''
            run.completed_at = timezone.now()
            run.save(update_fields=['status', 'error_message', 'pending_control_action', 'current_task_id', 'completed_at', 'updated_at'])
            return True
        except (OperationalError, InterfaceError) as exc:
            last_error = exc
            connections.close_all()
            if attempt == 1:
                raise
    if last_error is not None:
        raise last_error
    return False


@shared_task(bind=True, soft_time_limit=1800, time_limit=2100, ignore_result=False)
def run_backtest(self, backtest_run_id):
    """Execute one chunk of a backtest run, re-queueing itself until complete.

    Decorated with ``soft_time_limit=1800`` and ``time_limit=2100``, overriding the
    global 60s / 300s pair: a backtest legitimately runs for tens of minutes, while
    the short global limits exist to protect the ``ops`` queue from a stuck sync.

    Progress is persisted in ``BacktestRun.report.runtime_state``, so a soft-timeout
    or a worker restart resumes from the last completed chunk rather than
    restarting. Because the task catches its own exceptions and records the failure
    on the run, Celery may report ``succeeded`` for a run that actually failed --
    read the returned value and ``BacktestRun.status``, not the Celery state.
    """
    run = BacktestRun.objects.filter(id=backtest_run_id).first()
    if not run:
        return f'Backtest run not found: {backtest_run_id}'

    task_id = getattr(getattr(self, 'request', None), 'id', '') or ''
    if task_id and run.current_task_id and run.current_task_id != task_id:
        return f'Skipped stale backtest task for run_id={run.id}: {task_id}'

    early_update_fields = []
    if task_id and run.current_task_id != task_id:
        run.current_task_id = task_id
        early_update_fields.append('current_task_id')

    if run.pending_control_action == BacktestRun.ControlAction.DELETE:
        run_id = run.id
        run.delete()
        return f'Backtest deleted for run_id={run_id}'

    if run.status == BacktestRun.Status.PAUSED and run.pending_control_action in {
        BacktestRun.ControlAction.NONE,
        BacktestRun.ControlAction.PAUSE,
    }:
        run.current_task_id = ''
        run.pending_control_action = BacktestRun.ControlAction.NONE
        run.save(update_fields=['current_task_id', 'pending_control_action', 'updated_at'])
        return f'Backtest remains paused for run_id={run.id}'

    if early_update_fields:
        run.save(update_fields=[*early_update_fields, 'updated_at'])

    try:
        enforce_date_contract(
            asset_class=ASSET_STOCKS,
            stage=STAGE_BACKTEST,
            requested_start=run.start_date,
            allow_pre_contract=bool((run.parameters or {}).get('allow_pre_contract_history', False)),
        )
    except ContractBoundaryError as exc:
        run.status = BacktestRun.Status.FAILED
        run.error_message = str(exc)
        run.save(update_fields=['status', 'error_message', 'updated_at'])
        return f'Backtest run {run.id} refused by the date contract: {exc}'

    runtime_state = _load_runtime_state(run)
    if runtime_state is None:
        run.status = BacktestRun.Status.RUNNING
        run.error_message = ''
        run.started_at = timezone.now()
        run.completed_at = None
        run.save(update_fields=['status', 'error_message', 'started_at', 'completed_at', 'updated_at'])
    elif run.status != BacktestRun.Status.RUNNING or run.completed_at is not None:
        run.status = BacktestRun.Status.RUNNING
        run.completed_at = None
        run.save(update_fields=['status', 'completed_at', 'updated_at'])

    try:
        if runtime_state is None:
            with transaction.atomic():
                run.trades.all().delete()

        trading_dates = _get_trading_dates(run.start_date, run.end_date)
        if len(trading_dates) < 2:
            raise ValueError('Not enough OHLCV data in selected date range.')

        price_map = _build_price_map(run.start_date, run.end_date)
        execution_model = _execution_model(run)
        detail_map = {}
        suspension_set = set()
        st_by_date = {}
        first_bar_map = {}
        ts_code_map = {}
        if execution_model == EXECUTION_MODEL_NEXT_DAY:
            detail_map = _build_ohlcv_detail_map(run.start_date, run.end_date)
            suspension_set = set(
                AssetSuspension.objects.filter(
                    trade_date__gte=run.start_date, trade_date__lte=run.end_date,
                ).values_list('asset_id', 'trade_date')
            )
            st_by_date = st_asset_ids_by_dates(trading_dates)
            first_bar_map = dict(
                OHLCV.objects.values('asset_id').annotate(first=models.Min('date')).values_list('asset_id', 'first')
            )
            ts_code_map = dict(Asset.objects.values_list('id', 'ts_code'))
        fee_config = _resolve_fee_config(run)
        slippage_bps = _non_negative_decimal('slippage_bps', (run.parameters or {}).get('slippage_bps', '5'))
        entry_weekdays = _entry_weekdays(run)
        holding_period_days = _holding_period_days(run)
        capital_fraction = _capital_fraction_per_entry(run, entry_weekdays)
        max_positions = _max_positions(run)
        candidate_cache = {}
        candidate_cache['universe_policy'] = (run.parameters or {}).get('universe_policy') or None
        candidate_cache['pit_index_codes'] = (run.parameters or {}).get('pit_index_codes') or None
        candidate_cache['st_layer'] = _st_layer_override(run)
        candidate_cache['prediction_universe'] = _prediction_universe(run)
        if _matrix_signal_scope(run):
            candidate_cache['matrix_signal_scope_run'] = run
        macro_monthly_report = {}
        stop_target_exit_enabled = _enable_stop_target_exit(run)
        trade_buffer = []

        if runtime_state is None:
            current_index = 0
            cash = _d(run.initial_capital)
            equity_curve = []
            closed_pnls = []
            open_positions = []
            pending_entries = []
        else:
            current_index = runtime_state['current_index']
            cash = runtime_state['cash']
            equity_curve = runtime_state['equity_curve']
            closed_pnls = runtime_state['closed_pnls']
            open_positions = runtime_state['open_positions']
            pending_entries = runtime_state['pending_entries']
            macro_monthly_report = runtime_state['macro_monthly_report']
            if runtime_state.get('lightgbm_runtime'):
                candidate_cache['lightgbm_runtime_metrics'] = runtime_state['lightgbm_runtime']

        chunk_trading_days = _backtest_chunk_trading_days(run)
        chunk_end = min(current_index + chunk_trading_days, len(trading_dates))

        for loop_offset, current_date in enumerate(trading_dates[current_index:chunk_end]):
            session_index = current_index + loop_offset
            if execution_model == EXECUTION_MODEL_NEXT_DAY:
                cash, open_positions, pending_entries = _process_pending_fills(
                    run, current_date, trading_dates, session_index,
                    pending_entries, open_positions, cash,
                    detail_map, price_map, fee_config, slippage_bps,
                    closed_pnls, max_positions, suspension_set, st_by_date, first_bar_map, ts_code_map,
                    trade_buffer=trade_buffer,
                )
            cash, open_positions = _close_positions_for_date(
                run,
                current_date,
                open_positions,
                cash,
                price_map,
                fee_config,
                slippage_bps,
                closed_pnls,
                stop_target_exit_enabled,
                trade_buffer=trade_buffer,
                execution_model=execution_model,
            )

            if _should_enter_position(current_date, entry_weekdays):
                exit_date = _resolve_exit_date(trading_dates, current_date, holding_period_days)
                if exit_date is not None and exit_date > current_date:
                    candidate_rows = _pick_candidates(run, current_date, candidate_cache)
                    if _use_macro_context(run):
                        macro_info = _resolve_macro_context_for_date(current_date, candidate_cache)
                        month_key = current_date.strftime('%Y-%m')
                        month_state = macro_monthly_report.setdefault(
                            month_key,
                            {
                                'macro_phase': macro_info.get('macro_phase') or '',
                                'event_tag': macro_info.get('event_tag') or '',
                                'entry_days': 0,
                                'selected_assets': 0,
                            },
                        )
                        month_state['entry_days'] += 1
                        month_state['selected_assets'] += len(candidate_rows)

                    cash = _open_positions_for_date(
                        run,
                        current_date,
                        exit_date,
                        candidate_rows,
                        cash,
                        _d(run.initial_capital),
                        capital_fraction,
                        price_map,
                        fee_config,
                        slippage_bps,
                        open_positions,
                        max_positions,
                        runtime_cache=candidate_cache,
                        trade_buffer=trade_buffer,
                        execution_model=execution_model,
                        pending_entries=pending_entries,
                    )

            equity_curve.append(_portfolio_equity(current_date, cash, open_positions, price_map))

        _flush_trade_buffer(trade_buffer)

        if chunk_end < len(trading_dates):
            _save_runtime_state(
                run,
                {
                    'current_index': chunk_end,
                    'cash': cash,
                    'equity_curve': equity_curve,
                    'closed_pnls': closed_pnls,
                    'open_positions': open_positions,
                    'pending_entries': pending_entries,
                    'macro_monthly_report': macro_monthly_report,
                    'lightgbm_runtime': candidate_cache.get('lightgbm_runtime_metrics'),
                },
                len(trading_dates),
            )
            run.cash = cash
            run.save(update_fields=['cash', 'report', 'updated_at'])
            run.refresh_from_db(fields=['status', 'pending_control_action', 'current_task_id'])

            if run.pending_control_action == BacktestRun.ControlAction.DELETE:
                run_id = run.id
                run.delete()
                return f'Backtest deleted for run_id={run_id} after current chunk'

            if run.pending_control_action == BacktestRun.ControlAction.RESTART:
                reset_backtest_run_for_restart(run)
                queue_backtest_run(run)
                return f'Backtest restart queued for run_id={run.id}'

            if run.pending_control_action == BacktestRun.ControlAction.PAUSE or run.status == BacktestRun.Status.PAUSED:
                run.status = BacktestRun.Status.PAUSED
                run.pending_control_action = BacktestRun.ControlAction.NONE
                run.current_task_id = ''
                run.completed_at = None
                run.save(update_fields=['status', 'pending_control_action', 'current_task_id', 'completed_at', 'updated_at'])
                return f'Backtest paused for run_id={run.id}: {chunk_end}/{len(trading_dates)} trading days processed'

            queue_backtest_run(run)
            return f'Backtest chunk queued for run_id={run.id}: {chunk_end}/{len(trading_dates)} trading days processed'

        run.refresh_from_db(fields=['pending_control_action', 'current_task_id'])
        if run.pending_control_action == BacktestRun.ControlAction.DELETE:
            run_id = run.id
            run.delete()
            return f'Backtest deleted for run_id={run_id} after current chunk'

        if run.pending_control_action == BacktestRun.ControlAction.RESTART:
            reset_backtest_run_for_restart(run)
            queue_backtest_run(run)
            return f'Backtest restart queued for run_id={run.id}'

        final_mark_to_market = equity_curve[-1] if equity_curve else cash
        final_value = final_mark_to_market
        total_return = (final_value - _d(run.initial_capital)) / _d(run.initial_capital) if run.initial_capital else DECIMAL_0

        n_days = max(1, (run.end_date - run.start_date).days)
        annualized = ((DECIMAL_1 + total_return) ** (Decimal('365') / _d(n_days))) - DECIMAL_1 if (DECIMAL_1 + total_return) > 0 else Decimal('-1')
        max_dd = _calc_max_drawdown(equity_curve)

        daily_returns = []
        for i in range(1, len(equity_curve)):
            prev = equity_curve[i - 1]
            if prev > 0:
                daily_returns.append(float((equity_curve[i] - prev) / prev))
        sharpe = _calc_sharpe(daily_returns)

        total_trades = len(closed_pnls)
        winning = len([p for p in closed_pnls if p > 0])
        win_rate = (_d(winning) / _d(total_trades)) if total_trades else DECIMAL_0
        resolved_horizon_days = int((run.parameters or {}).get('horizon_days', 7))
        compare_backtest_run_id = (run.parameters or {}).get('compare_backtest_run_id')
        model_references = _collect_run_model_references(run)
        lightgbm_runtime = _serialize_lightgbm_runtime_metrics(candidate_cache.get('lightgbm_runtime_metrics'))

        report = {
            'equity_curve': [float(v) for v in equity_curve],
            'num_trading_days': len(trading_dates),
            'strategy': run.strategy_type,
            'prediction_source': _prediction_source(run),
            'execution_model': execution_model,
            'universe': {
                'policy': (run.parameters or {}).get('universe_policy') or 'default',
                'index_codes': (run.parameters or {}).get('pit_index_codes') or list(DEFAULT_PIT_INDEX_CODES),
                # Normalize None -> POLICY_DEFAULT exactly as pit_benchmark_code_for
                # does, so the reported ST state can never contradict the benchmark
                # code stamped beside it.
                'st_layer': resolve_st_layer(
                    (run.parameters or {}).get('universe_policy') or POLICY_DEFAULT,
                    _st_layer_override(run),
                ),
                'prediction_universe': _prediction_universe(run),
                'benchmark_code': pit_benchmark_code_for(
                    (run.parameters or {}).get('pit_index_codes') or None,
                    policy=(run.parameters or {}).get('universe_policy') or None,
                    st_layer=_st_layer_override(run),
                ),
            },
            'candidate_mode': _candidate_mode(run),
            'trade_score_scope': _trade_score_scope(run),
            'use_macro_context': _use_macro_context(run),
            'compare_backtest_run_id': compare_backtest_run_id,
            'horizon_days': resolved_horizon_days,
            'entry_weekdays': entry_weekdays,
            'holding_period_days': holding_period_days,
            'enable_stop_target_exit': stop_target_exit_enabled,
            'fee_model': fee_config['mode'],
            'fee_parameters': {
                **fee_config['summary'],
                'slippage_bps': float(slippage_bps),
            },
            'model_reference_count': len(model_references),
            'model_references': model_references,
            'macro_context_monthly': [
                {
                    'month': month,
                    **payload,
                }
                for month, payload in sorted(macro_monthly_report.items())
            ],
        }
        if lightgbm_runtime is not None:
            report['lightgbm_runtime'] = lightgbm_runtime

        run.status = BacktestRun.Status.COMPLETED
        run.cash = final_value
        run.final_value = final_value
        run.total_return = _clamp(total_return)
        run.annualized_return = _clamp(annualized)
        run.max_drawdown = _clamp(max_dd, DECIMAL_0, DECIMAL_1)
        run.sharpe_ratio = sharpe
        run.win_rate = _clamp(win_rate, DECIMAL_0, DECIMAL_1)
        run.total_trades = total_trades
        run.winning_trades = winning
        # #145: the run snapshots the provenance its trades' models declared, so the
        # result can be attributed from its own row. ``report.model_references`` keeps
        # the same list for display; ``parameters`` persists it with the configuration.
        run.parameters = {**(run.parameters or {}), 'model_provenance': model_references}
        run.report = _clear_runtime_state(report)
        run.pending_control_action = BacktestRun.ControlAction.NONE
        run.current_task_id = ''
        run.completed_at = timezone.now()
        run.save()
        return f'Backtest completed for run_id={run.id}'

    except Exception as exc:
        try:
            _mark_backtest_run_failed(run.id, str(exc))
        except Exception as failure_exc:
            return f'Backtest failed for run_id={run.id}: {exc}; failed to persist failure state: {failure_exc}'
        return f'Backtest failed for run_id={run.id}: {exc}'
