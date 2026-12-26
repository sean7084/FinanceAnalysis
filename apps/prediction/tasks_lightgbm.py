import hashlib
import json
import os
import pickle
import re
import resource
import subprocess
import time
from bisect import bisect_left
from collections import OrderedDict
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
from celery import shared_task
from django.conf import settings
from django.db.models import Avg
from django.utils import timezone

from apps.core.date_contract import STOCK_TRAINING_START
from apps.core.date_floor import get_historical_data_floor, session_midnight
from apps.core.timez import SESSION_TZ
try:
    import lightgbm as lgb
    from sklearn.preprocessing import StandardScaler
    from sklearn.calibration import CalibratedClassifierCV
    LIGHTGBM_AVAILABLE = True
except ImportError:
    LIGHTGBM_AVAILABLE = False

from apps.factors.models import FactorScore
from apps.markets.benchmarking import DEFAULT_PIT_INDEX_CODES, effective_universe_tradeable_assets, ensure_pit_membership_coverage, pit_benchmark_code_for, point_in_time_union_asset_ids_by_dates
from apps.markets.models import Asset, OHLCV
from apps.macro.models import MacroSnapshot, MarketContext, release_lag_days
from apps.analytics.indicator_params import canonical_param_key
from apps.analytics.models import TechnicalIndicator
from apps.analytics.technical_staleness import (
    asset_exchange_code,
    exact_trading_window_available,
    latest_official_trade_date,
    ordered_trading_dates_for_asset,
    ordered_trading_dates_for_exchange,
    technical_indicator_max_gap_trading_days,
    trading_date_positions,
)
from apps.prediction.historical_features import (
    _asset_trading_context,
    latest_momentum,
    latest_realized_volatility,
    latest_relative_volume,
    latest_return,
    latest_rs_score,
    latest_rsi,
)
from .models import ModelVersion
from .models_lightgbm import LightGBMModelArtifact, LightGBMPrediction, EnsembleWeightSnapshot, FeatureImportanceSnapshot
from .odds import estimate_trade_decision
from .artifact_store import get_artifact_store, to_store_key


# ============================================================================
# Model Persistence Utilities
# ============================================================================

MODELS_DIR = os.path.join(settings.BASE_DIR, 'models', 'lightgbm')
os.makedirs(MODELS_DIR, exist_ok=True)

# Relative path prefix for storing artifact paths in the database.
# Paths are stored relative to BASE_DIR so they remain portable across hosts.
MODELS_RELATIVE_PREFIX = os.path.join('models', 'lightgbm')


def _to_relative_artifact_path(absolute_path):
    """Convert an absolute artifact path to a BASE_DIR-relative path for storage."""
    if not absolute_path:
        return absolute_path
    base_dir = str(settings.BASE_DIR)
    path_str = str(absolute_path)
    # Normalize separators for cross-platform comparison
    if path_str.startswith(base_dir):
        relative = path_str[len(base_dir):].lstrip(os.sep).lstrip('/')
        return relative
    # Already relative or from a different root -- store as-is
    return path_str


def _resolve_artifact_path(stored_path):
    """Resolve a stored artifact path to an absolute path.

    Handles both relative paths (preferred) and legacy absolute paths.
    """
    if not stored_path:
        return stored_path
    path_str = str(stored_path)
    if os.path.isabs(path_str):
        # Legacy absolute path -- return as-is for backward compatibility
        return path_str
    # Relative path -- resolve against BASE_DIR
    return os.path.join(settings.BASE_DIR, path_str)


def _positive_int_env(name, default):
    try:
        return max(1, int(os.getenv(name, default)))
    except (TypeError, ValueError):
        return default


LIGHTGBM_ARTIFACT_CACHE_MAX_ENTRIES = _positive_int_env('LIGHTGBM_ARTIFACT_CACHE_MAX_ENTRIES', 12)
_LIGHTGBM_ARTIFACT_CACHE = OrderedDict()

PRUNING_RULE_LATEST_SNAPSHOT_CORE80 = 'latest_snapshot_cumulative_80_core20_25'
PRUNING_TARGET_CUMULATIVE_IMPORTANCE = 0.80
PRUNING_MIN_RETAINED_FEATURES = 20
PRUNING_MAX_RETAINED_FEATURES = 25


def _get_model_path(horizon_days, version):
    """Return the absolute path for model artifacts (used for file I/O)."""
    return os.path.join(MODELS_DIR, f'{horizon_days}d_{version}')


def _get_model_relative_path(horizon_days, version):
    """Return the BASE_DIR-relative path for storing in the database."""
    return os.path.join(MODELS_RELATIVE_PREFIX, f'{horizon_days}d_{version}')


def _normalize_version_tag(version_tag):
    token = re.sub(r'[^A-Za-z0-9._-]+', '-', str(version_tag or '').strip())
    return token.strip('-._')


def _build_lightgbm_model_version(horizon_days, training_end, version_tag=''):
    base_version = f'lgb-{horizon_days}d-{training_end.isoformat()}'
    normalized_tag = _normalize_version_tag(version_tag)
    if not normalized_tag:
        return base_version
    return f'{base_version}-{normalized_tag}'


#: Identity of the stock direction label (UP >= +2%, DOWN <= -2%, else FLAT) defined in
#: ``_label_records_for_training``. Travels in artifact metadata so a metric can be
#: attributed to the label set that produced it; bump when the thresholds change.
LABEL_DEFINITION_VERSION = 'stock-direction-up2-down2-v1'


def _code_version_info():
    """Resolved git HEAD of the running checkout; nulls when it cannot be read.

    Never invented — a deployment without ``.git`` (a container) must record nulls so a
    reader can tell "built from an unknown commit" apart from a real hash.
    """
    commit = ''
    try:
        result = subprocess.run(
            ['git', 'rev-parse', 'HEAD'],
            cwd=str(settings.BASE_DIR), capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            commit = result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = ''
    return {'code_version': commit[:12] or None, 'git_commit': commit or None}


def _feature_schema_version(feature_names):
    """Short stable hash of the ordered feature list, so schema drift is visible."""
    return hashlib.sha1('|'.join(feature_names).encode('utf-8')).hexdigest()[:12]


def _model_provenance(training_start, training_end, feature_names):
    """The #145 provenance block recorded on artifacts, ModelVersions and backtest runs.

    ``data_snapshot_version`` names the training window (the as-of of the panel);
    ``schema_version`` hashes the exact ordered feature list, so two artifacts trained on
    different windows or feature sets are distinguishable from their rows alone.
    """
    return {
        'label_definition': LABEL_DEFINITION_VERSION,
        'data_snapshot_version': f'{training_start.isoformat()}..{training_end.isoformat()}',
        **_code_version_info(),
        'schema_version': _feature_schema_version(list(feature_names)),
    }


def _save_model_artifacts(model_dict, horizon_days, version, extra_metadata=None):
    """Save trained model, scaler, calibrator to disk."""
    path = _get_model_path(horizon_days, version)
    os.makedirs(path, exist_ok=True)

    with open(os.path.join(path, 'model.pkl'), 'wb') as f:
        pickle.dump(model_dict['model'], f)

    with open(os.path.join(path, 'scaler.pkl'), 'wb') as f:
        pickle.dump(model_dict['scaler'], f)

    with open(os.path.join(path, 'calibrator.pkl'), 'wb') as f:
        pickle.dump(model_dict['calibrator'], f)

    with open(os.path.join(path, 'metadata.json'), 'w') as f:
        metadata = {
            'horizon_days': horizon_days,
            'version': version,
            'feature_names': model_dict['feature_names'],
            'trained_at': timezone.now().isoformat(),
        }
        if extra_metadata:
            metadata.update(extra_metadata)
        json.dump(metadata, f, indent=2)

    # Mirror the freshly written family to the artifact store. No-op under the
    # default local backend; under S3 this uploads the local cache dir to the bucket.
    get_artifact_store().upload_dir(path, to_store_key(path))


def _load_model_artifacts(horizon_days, version):
    """Load trained model, scaler, calibrator from disk."""
    cache_key = (int(horizon_days), str(version))
    if cache_key in _LIGHTGBM_ARTIFACT_CACHE:
        _LIGHTGBM_ARTIFACT_CACHE.move_to_end(cache_key)
        return _LIGHTGBM_ARTIFACT_CACHE[cache_key]

    path = _get_model_path(horizon_days, version)

    # Cold cache + remote store: pull the family down before reading it. Under the
    # local backend is_remote is False, so this is skipped and behaviour is unchanged.
    store = get_artifact_store()
    if not os.path.exists(path) and store.is_remote:
        store.ensure_dir_local(to_store_key(path), path)

    if not os.path.exists(path):
        return None

    try:
        with open(os.path.join(path, 'model.pkl'), 'rb') as f:
            model = pickle.load(f)
        with open(os.path.join(path, 'scaler.pkl'), 'rb') as f:
            scaler = pickle.load(f)
        with open(os.path.join(path, 'calibrator.pkl'), 'rb') as f:
            calibrator = pickle.load(f)
        with open(os.path.join(path, 'metadata.json'), 'r') as f:
            metadata = json.load(f)

        artifacts = {
            'model': model,
            'scaler': scaler,
            'calibrator': calibrator,
            'metadata': metadata,
        }
        _LIGHTGBM_ARTIFACT_CACHE[cache_key] = artifacts
        _LIGHTGBM_ARTIFACT_CACHE.move_to_end(cache_key)
        while len(_LIGHTGBM_ARTIFACT_CACHE) > LIGHTGBM_ARTIFACT_CACHE_MAX_ENTRIES:
            _LIGHTGBM_ARTIFACT_CACHE.popitem(last=False)
        return artifacts
    except Exception as e:
        print(f'Error loading model artifacts: {e}')
        return None


# ============================================================================
# Feature Engineering
# ============================================================================

LAG_WINDOWS = (3, 5, 10)

MISSING_VALUE_STRATEGY_LEGACY = 'legacy_neutral_fill'
MISSING_VALUE_STRATEGY_NATIVE_NAN = 'native_nan'
MISSING_VALUE_STRATEGY_METADATA_KEY = 'missing_value_strategy'


class IdentityCalibrator:
    """Fallback calibrator for LightGBM boosters that already emit class probabilities."""

    def __init__(self, model):
        self.model = model

    def fit(self, matrix, labels=None):
        return self

    def predict_proba(self, matrix):
        return np.asarray(self.model.predict(matrix))


_LIGHTGBM_GPU_PREDICT_DEVICE_CACHE = {}


def _coerce_lightgbm_probability_matrix(probabilities):
    matrix = np.asarray(probabilities, dtype=np.float64)
    if matrix.ndim == 1:
        return matrix.reshape(1, -1)
    return matrix


def _lightgbm_gpu_predict_cache_key(model):
    model_handle = getattr(model, '_handle', None)
    if model_handle is not None:
        model_handle = getattr(model_handle, 'value', model_handle)
    if model_handle is None:
        model_handle = id(model)
    return (type(model).__module__, type(model).__qualname__, model_handle or id(model))


def _probe_lightgbm_gpu_predict_device(model, sample_matrix):
    # Only a real booster (which carries ``_handle``) gets a cache entry. Without a handle
    # the key degenerates to id(model), and CPython reuses addresses once an earlier model
    # is collected -- so a dead model's verdict was handed to an unrelated model that
    # landed on the same address. That is how a CUDA-fallback test failed only in
    # full-suite order while passing on its own.
    cache_key = _lightgbm_gpu_predict_cache_key(model)
    cacheable = getattr(model, '_handle', None) is not None
    if cacheable and cache_key in _LIGHTGBM_GPU_PREDICT_DEVICE_CACHE:
        return _LIGHTGBM_GPU_PREDICT_DEVICE_CACHE[cache_key]

    resolved_device = None
    probe_matrix = np.asarray(sample_matrix, dtype=np.float64)
    if probe_matrix.ndim == 1:
        probe_matrix = probe_matrix.reshape(1, -1)
    if len(probe_matrix) > 1:
        probe_matrix = probe_matrix[:1]

    if hasattr(model, 'predict'):
        for device_type in ('cuda', 'gpu'):
            try:
                _coerce_lightgbm_probability_matrix(model.predict(probe_matrix, device_type=device_type))
            except Exception:
                continue
            resolved_device = device_type
            break

    if cacheable:
        _LIGHTGBM_GPU_PREDICT_DEVICE_CACHE[cache_key] = resolved_device
    return resolved_device


def _resolve_lightgbm_gpu_predict_device(artifacts, feature_count=None):
    calibrator = artifacts.get('calibrator')
    if not isinstance(calibrator, IdentityCalibrator):
        return None

    resolved_feature_count = feature_count
    if resolved_feature_count in (None, 0):
        model = artifacts.get('model')
        num_feature = getattr(model, 'num_feature', None)
        if callable(num_feature):
            try:
                resolved_feature_count = int(num_feature())
            except Exception:
                resolved_feature_count = None

    if resolved_feature_count in (None, 0):
        return None

    probe_matrix = np.zeros((1, int(resolved_feature_count)), dtype=np.float64)
    return _probe_lightgbm_gpu_predict_device(artifacts['model'], probe_matrix)


def _predict_lightgbm_probabilities_for_scaled_matrix(artifacts, X_scaled, prefer_gpu=False):
    model = artifacts['model']
    calibrator = artifacts['calibrator']

    if prefer_gpu and isinstance(calibrator, IdentityCalibrator):
        gpu_device_type = _probe_lightgbm_gpu_predict_device(model, X_scaled)
        if gpu_device_type is not None:
            gpu_probabilities = _coerce_lightgbm_probability_matrix(
                model.predict(X_scaled, device_type=gpu_device_type)
            )
            return {
                'raw_probabilities': gpu_probabilities,
                'calibrated_probabilities': gpu_probabilities,
                'used_gpu': True,
                'gpu_device_type': gpu_device_type,
            }

    calibrated_probabilities = _coerce_lightgbm_probability_matrix(calibrator.predict_proba(X_scaled))
    raw_probabilities = calibrated_probabilities
    if hasattr(model, 'predict'):
        try:
            raw_probabilities = _coerce_lightgbm_probability_matrix(model.predict(X_scaled))
        except Exception:
            raw_probabilities = calibrated_probabilities
    return {
        'raw_probabilities': raw_probabilities,
        'calibrated_probabilities': calibrated_probabilities,
        'used_gpu': False,
        'gpu_device_type': None,
    }


def _preserves_true_missing(missing_value_strategy):
    return missing_value_strategy == MISSING_VALUE_STRATEGY_NATIVE_NAN


def _default_numeric(default, missing_value_strategy=MISSING_VALUE_STRATEGY_LEGACY, preserve_missing=False):
    if preserve_missing and _preserves_true_missing(missing_value_strategy):
        return np.nan
    return float(default)


def _is_nan_like(value):
    try:
        return np.isnan(float(value))
    except (TypeError, ValueError):
        return False


def _safe_float(value, default=0.0, missing_value_strategy=MISSING_VALUE_STRATEGY_LEGACY, preserve_missing=False):
    fallback = _default_numeric(
        default,
        missing_value_strategy=missing_value_strategy,
        preserve_missing=preserve_missing,
    )
    if value is None:
        return fallback
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return fallback
    if np.isnan(parsed):
        return fallback
    return parsed


def _get_recent_ohlcv_rows(asset_id, as_of, limit=30):
    return list(
        OHLCV.objects.filter(asset_id=asset_id, date__lte=as_of)
        .order_by('-date')
        .values('date', 'close', 'volume')[:limit]
    )


def _runtime_cache_key(*parts):
    return ('prediction_tasks_lightgbm', *parts)


def _latest_factor_score(asset_id, as_of, cache=None):
    cache_entry = _runtime_cache_key('latest_factor_score', int(asset_id), str(as_of))
    if cache is not None and cache_entry in cache:
        return cache[cache_entry]
    factor = FactorScore.objects.filter(
        asset_id=asset_id,
        date__lte=as_of,
        mode=FactorScore.FactorMode.COMPOSITE,
    ).order_by('-date').first()
    if cache is not None:
        cache[cache_entry] = factor
    return factor


def _get_recent_ohlcv_rows(asset_id, as_of, limit=30, cache=None):
    cache_entry = _runtime_cache_key('recent_ohlcv_rows', int(asset_id), str(as_of), int(limit))
    if cache is not None and cache_entry in cache:
        return cache[cache_entry]

    rows = list(
        OHLCV.objects.filter(asset_id=asset_id, date__lte=as_of)
        .order_by('-date')
        .values('date', 'close', 'volume')[:limit]
    )
    if cache is not None:
        cache[cache_entry] = rows
    return rows


def _rolling_gap_valid_mask(trade_positions, required_points, max_gap):
    resolved_points = max(int(required_points or 0), 0)
    if resolved_points <= 1:
        return trade_positions.notna()
    rolling_max_gap = trade_positions.diff().rolling(
        window=resolved_points - 1,
        min_periods=resolved_points - 1,
    ).max()
    return trade_positions.notna() & rolling_max_gap.le(float(max_gap)).fillna(False)


def _exact_window_valid_mask(trade_positions, periods):
    resolved_periods = max(int(periods or 0), 0)
    if resolved_periods <= 0:
        return trade_positions.notna()
    lagged_positions = trade_positions.shift(resolved_periods)
    return (
        trade_positions.notna()
        & lagged_positions.notna()
        & (trade_positions - lagged_positions == float(resolved_periods))
    )


#: v4 training schema (2026-12-07). A5 (2026-11-20) removed northbound_flow and
#: yield_curve; northbound_flow stays removed — it is the constant 0.5 by construction,
#: and its gain was zero because it carries no information. yield_curve is **reinstated**:
#: A5 removed it because ``yc_cb`` was denied, but #273 restored the curve from its
#: publisher and the serving fleet's own gain table ranks it #1 on all three horizons
#: (docs/reports/preregistration/feature-schema-v4-yield-curve-2026-12-07.md). macro_phase
#: stays — measured non-constant on the training panel (124 post-2016 rows, 4 phases).
#: The single-asset extractor still produces the legacy keys so pre-A5 artifacts keep
#: serving until a comparison retrain.
TRAINING_BASE_FEATURES_V3 = (
    'rsi', 'mom_5d', 'rs_score',
    'rsi_lag_3d', 'rsi_delta_3d', 'mom_5d_delta_3d', 'rs_score_delta_3d',
    'rsi_lag_5d', 'rsi_delta_5d', 'mom_5d_delta_5d', 'rs_score_delta_5d',
    'rsi_lag_10d', 'rsi_delta_10d', 'mom_5d_delta_10d', 'rs_score_delta_10d',
    'return_3d', 'return_5d', 'return_10d',
    'relative_volume_5d', 'relative_volume_20d', 'realized_volatility_5d',
    'pe_ttm_percentile', 'pb_percentile', 'roe_trend',
    'main_force_flow', 'margin_flow', 'factor_composite',
    'macro_phase', 'pmi_manufacturing', 'pmi_non_manufacturing', 'yield_curve',
)
INTERACTION_FEATURE_SPECS = (
    ('rsi_x_relative_volume_5d', 'rsi', 'relative_volume_5d'),
    ('rsi_x_macro_phase', 'rsi', 'macro_phase'),
    # 'factor_composite_x_sentiment' was here until the news module was decommissioned
    # (#52); 'northbound_flow_x_mom_5d' until A5 — it was 0.5 * mom_5d, an exact
    # linear redundancy of mom_5d, not an interaction.
    ('pe_ttm_percentile_x_macro_phase', 'pe_ttm_percentile', 'macro_phase'),
)
LEGACY_PREDICTION_FEATURE_ALIASES = {
    'pe_percentile': 'pe_ttm_percentile',
    'pe_percentile_x_macro_phase': 'pe_ttm_percentile_x_macro_phase',
}

#: Interactions A5 removed from the v3 TRAINING schema that pre-A5 artifacts still
#: declare in ``feature_names``. Serving must keep producing them or those artifacts fail
#: the #146 schema guard under ``native_nan`` -- and the active fleet
#: (``lgb-*-2026-11-09``, 36 declared names, strategy ``native_nan``) is pre-A5, so this
#: is what actually delivers the promise made above ``TRAINING_BASE_FEATURES_V3`` that
#: "the single-asset extractor still produces the legacy keys so v2 artifacts keep
#: serving until the Wave-5 retrain". That claim held for the legacy BASE keys but not
#: for this interaction, which is built from a spec list A5 edited -- so the fleet could
#: not serve at all. Applied only via ``_augment_single_asset_features`` (the single-asset
#: serving path, one caller) and never via ``_build_interaction_features`` (the training
#: matrix path), so the v3 training schema stays at 33.
LEGACY_INTERACTION_FEATURE_SPECS = (
    ('northbound_flow_x_mom_5d', 'northbound_flow', 'mom_5d'),
)

#: Named (base, interaction-specs) pairs for the research-only feature-set switch.
#: ``v4`` is the serving schema (31 base + 3 interactions = 34). ``legacy-2026-11`` is
#: the pre-A5 36-column list the serving fleet (``lgb-*-2026-11-09``) declared — v4 plus
#: the constant ``northbound_flow`` (0.5, no data dependency) and the legacy interaction
#: (0.5 * mom_5d, an exact linear redundancy). Both legacy columns are still produced by
#: the matrix builder, which makes a same-day A/B (same code, universe and holdout,
#: differing only in the feature list) possible without reverting code. The legacy arm is
#: research-only and must never activate — the command refuses it without ``--no-activate``.
STOCK_FEATURE_SETS = {
    'v4': (TRAINING_BASE_FEATURES_V3, INTERACTION_FEATURE_SPECS),
    'legacy-2026-11': (
        TRAINING_BASE_FEATURES_V3 + ('northbound_flow',),
        INTERACTION_FEATURE_SPECS + LEGACY_INTERACTION_FEATURE_SPECS,
    ),
}


def resolve_stock_feature_set(name):
    """The named ``(base, interaction_specs)`` pair; an unknown name is refused by name."""
    try:
        return STOCK_FEATURE_SETS[name]
    except KeyError:
        raise ValueError(
            f'unknown stock feature set {name!r}; known: {sorted(STOCK_FEATURE_SETS)}'
        ) from None


def _ensure_feature_columns_present(columns, requested):
    """Refuse a named feature list the builder cannot produce, by name.

    Silently training fewer columns than the set declares (or dying inside pandas with a
    bare KeyError) would hide a schema change behind a valid-looking artifact.
    """
    missing = [name for name in requested if name not in columns]
    if missing:
        raise ValueError(
            'feature set columns missing from the built matrix: ' + ', '.join(missing)
        )


def _build_interaction_features(df, feature_names, specs=None):
    created = []
    for output_name, left_name, right_name in (
        specs if specs is not None else INTERACTION_FEATURE_SPECS
    ):
        if left_name in df.columns and right_name in df.columns:
            df[output_name] = df[left_name] * df[right_name]
            created.append(output_name)
    return df, feature_names + created


def _augment_single_asset_features(features):
    for output_name, left_name, right_name in (
        INTERACTION_FEATURE_SPECS + LEGACY_INTERACTION_FEATURE_SPECS
    ):
        if left_name in features and right_name in features:
            features[output_name] = features[left_name] * features[right_name]
    return features


def _resolve_prediction_feature_value(
    features_dict,
    feature_name,
    missing_value_strategy=MISSING_VALUE_STRATEGY_LEGACY,
):
    if feature_name in features_dict:
        return features_dict[feature_name]

    alias_name = LEGACY_PREDICTION_FEATURE_ALIASES.get(feature_name)
    if alias_name is not None:
        return features_dict.get(
            alias_name,
            _default_numeric(
                0.0,
                missing_value_strategy=missing_value_strategy,
                preserve_missing=True,
            ),
        )

    if _preserves_true_missing(missing_value_strategy):
        raise ValueError(
            f'feature schema mismatch: {feature_name!r} is in the artifact feature_names '
            'but the extractor produced no such column (and no legacy alias maps it). '
            'Refusing to neutral-fill a missing column under native_nan (#146).'
        )
    return _default_numeric(
        0.0,
        missing_value_strategy=missing_value_strategy,
        preserve_missing=True,
    )


def _resolve_missing_value_strategy(model_artifact, artifacts):
    """Single precedence for train/serve/backtest: on-disk metadata, then the DB
    artifact metadata, then the legacy neutral-fill default (#146 / STK-07)."""
    artifact_metadata = dict((artifacts or {}).get('metadata') or {})
    return (
        artifact_metadata.get(MISSING_VALUE_STRATEGY_METADATA_KEY)
        or (model_artifact.metadata or {}).get(MISSING_VALUE_STRATEGY_METADATA_KEY)
        or MISSING_VALUE_STRATEGY_LEGACY
    )


def _sanitize_feature_snapshot(features_dict):
    payload = {}
    for key, value in (features_dict or {}).items():
        if value is None or _is_nan_like(value):
            payload[key] = None
        else:
            payload[key] = float(value)
    return payload


def _coverage_at_count(ranked_features, keep_count):
    if not ranked_features:
        return 0.0
    index = min(max(keep_count, 1), len(ranked_features)) - 1
    return ranked_features[index]['cumulative_importance']


def _threshold_keep_count(ranked_features, target):
    for index, row in enumerate(ranked_features, start=1):
        if row['cumulative_importance'] >= target:
            return index
    return len(ranked_features)


def _build_noop_feature_pruning_plan(horizon_days, feature_names):
    return {
        'kept_features': list(feature_names),
        'pruned_features': [],
        'audit': {
            'rule': 'none',
            'horizon_days': horizon_days,
            'engineered_feature_count': len(feature_names),
            'final_keep_count': len(feature_names),
            'pruned_feature_count': 0,
            'kept_features': list(feature_names),
            'pruned_features': [],
        },
    }


def _build_snapshot_feature_pruning_plan(horizon_days, feature_names):
    source_artifact = (
        LightGBMModelArtifact.objects.filter(
            status=LightGBMModelArtifact.Status.READY,
            horizon_days=horizon_days,
            is_active=True,
        )
        .order_by('-trained_at', '-created_at')
        .first()
    )
    if source_artifact is None:
        raise ValueError(f'No active LightGBM artifact available for {horizon_days}-day snapshot pruning.')

    feature_name_set = set(feature_names)
    snapshot_rows = list(
        FeatureImportanceSnapshot.objects.filter(model_artifact=source_artifact)
        .order_by('importance_rank', '-importance_score')
        .values('feature_name', 'importance_score', 'importance_rank')
    )
    if not snapshot_rows:
        raise ValueError(f'No feature importance snapshots available for artifact {source_artifact.version}.')

    seen = set()
    scored_rows = []
    for row in snapshot_rows:
        feature_name = row['feature_name']
        if feature_name in seen or feature_name not in feature_name_set:
            continue
        importance_score = max(0.0, float(row['importance_score'] or 0.0))
        scored_rows.append({
            'feature_name': feature_name,
            'importance_score': importance_score,
            'source_rank': row['importance_rank'],
        })
        seen.add(feature_name)

    if not scored_rows:
        raise ValueError(f'No snapshot features from artifact {source_artifact.version} match the current feature schema.')

    total_importance = sum(row['importance_score'] for row in scored_rows)
    if total_importance <= 0:
        raise ValueError(f'No positive feature importance available for artifact {source_artifact.version}.')

    cumulative = 0.0
    ranked_features = []
    for row in scored_rows:
        cumulative += row['importance_score']
        ranked_features.append({
            **row,
            'cumulative_importance': cumulative / total_importance,
        })

    target_keep_count = _threshold_keep_count(ranked_features, PRUNING_TARGET_CUMULATIVE_IMPORTANCE)
    if target_keep_count < PRUNING_MIN_RETAINED_FEATURES:
        final_keep_count = min(PRUNING_MIN_RETAINED_FEATURES, len(ranked_features))
    elif target_keep_count > PRUNING_MAX_RETAINED_FEATURES:
        final_keep_count = min(PRUNING_MAX_RETAINED_FEATURES, len(ranked_features))
    else:
        final_keep_count = target_keep_count

    ranked_kept_features = [row['feature_name'] for row in ranked_features[:final_keep_count]]
    keep_set = set(ranked_kept_features)
    kept_feature_names = [feature_name for feature_name in feature_names if feature_name in keep_set]
    pruned_feature_names = [feature_name for feature_name in feature_names if feature_name not in keep_set]
    missing_from_source = [feature_name for feature_name in feature_names if feature_name not in seen]

    audit = {
        'rule': PRUNING_RULE_LATEST_SNAPSHOT_CORE80,
        'source_artifact_id': source_artifact.id,
        'source_artifact_version': source_artifact.version,
        'source_artifact_trained_at': source_artifact.trained_at.isoformat() if source_artifact.trained_at else None,
        'target_cumulative_importance': PRUNING_TARGET_CUMULATIVE_IMPORTANCE,
        'min_retained_features': PRUNING_MIN_RETAINED_FEATURES,
        'max_retained_features': PRUNING_MAX_RETAINED_FEATURES,
        'source_feature_count': len(ranked_features),
        'engineered_feature_count': len(feature_names),
        'target_keep_count': target_keep_count,
        'final_keep_count': len(kept_feature_names),
        'pruned_feature_count': len(pruned_feature_names),
        'retained_cumulative_importance': _coverage_at_count(ranked_features, final_keep_count),
        'top20_cumulative_importance': _coverage_at_count(ranked_features, PRUNING_MIN_RETAINED_FEATURES),
        'top25_cumulative_importance': _coverage_at_count(ranked_features, PRUNING_MAX_RETAINED_FEATURES),
        'threshold_keep_counts': {
            '80': target_keep_count,
            '85': _threshold_keep_count(ranked_features, 0.85),
            '90': _threshold_keep_count(ranked_features, 0.90),
        },
        'kept_features': kept_feature_names,
        'ranked_kept_features': ranked_kept_features,
        'pruned_features': pruned_feature_names,
        'missing_from_source_features': missing_from_source,
    }
    return {
        'kept_features': kept_feature_names,
        'pruned_features': pruned_feature_names,
        'audit': audit,
    }


def _get_feature_pruning_plan(horizon_days, feature_names, use_snapshot_pruning=False):
    if not use_snapshot_pruning:
        return _build_noop_feature_pruning_plan(horizon_days, feature_names)
    return _build_snapshot_feature_pruning_plan(horizon_days, feature_names)


def _get_pruned_feature_names(horizon_days, feature_names):
    return _get_feature_pruning_plan(horizon_days, feature_names, use_snapshot_pruning=True)['pruned_features']


def _register_lightgbm_model_version(horizon_days, model_version, training_start, training_end, metrics, feature_names, metadata, activate=True):
    horizon_prefix = f'lgb-{int(horizon_days)}d-'
    if activate:
        ModelVersion.objects.filter(
            model_type=ModelVersion.ModelType.LIGHTGBM,
            is_active=True,
            version__startswith=horizon_prefix,
        ).exclude(version=model_version).update(is_active=False)

    version_row, _ = ModelVersion.objects.update_or_create(
        model_type=ModelVersion.ModelType.LIGHTGBM,
        version=model_version,
        defaults={
            'status': ModelVersion.Status.READY,
            'artifact_path': _get_model_relative_path(horizon_days, model_version),
            'metrics': metrics,
            'feature_schema': feature_names,
            'training_window_start': training_start,
            'training_window_end': training_end,
            'trained_at': timezone.now(),
            'is_active': activate,
            'metadata': metadata,
        },
    )
    return version_row


def _store_feature_importance_snapshots(artifact, feature_names, importance_values):
    ordered = sorted(
        [(feature_name, float(importance_score)) for feature_name, importance_score in zip(feature_names, importance_values)],
        key=lambda item: item[1],
        reverse=True,
    )
    FeatureImportanceSnapshot.objects.bulk_create([
        FeatureImportanceSnapshot(
            model_artifact=artifact,
            horizon_days=artifact.horizon_days,
            feature_name=feature_name,
            importance_score=importance_score,
            importance_rank=index + 1,
        )
        for index, (feature_name, importance_score) in enumerate(ordered)
    ])
    return ordered


def _refresh_ensemble_weights(snapshot_date, lightgbm_results):
    heuristic_version = ModelVersion.objects.filter(
        model_type=ModelVersion.ModelType.ENSEMBLE,
        is_active=True,
    ).order_by('-trained_at').first()
    lstm_version = ModelVersion.objects.filter(
        model_type=ModelVersion.ModelType.LSTM,
        is_active=True,
    ).order_by('-trained_at').first()

    success_accuracies = [
        _safe_float(result.get('accuracy'), 0.0)
        for result in (lightgbm_results or {}).values()
        if result.get('status') == 'success'
    ]
    success_accuracies = [value for value in success_accuracies if np.isfinite(value)]
    lightgbm_accuracy = float(np.mean(success_accuracies)) if success_accuracies else 0.0
    heuristic_accuracy = _safe_float((heuristic_version.metrics if heuristic_version else {}).get('accuracy'), 0.5)
    lstm_accuracy = _safe_float((lstm_version.metrics if lstm_version else {}).get('accuracy'), 0.0)

    if not np.isfinite(lightgbm_accuracy):
        lightgbm_accuracy = 0.0
    if not np.isfinite(heuristic_accuracy):
        heuristic_accuracy = 0.5
    if not np.isfinite(lstm_accuracy):
        lstm_accuracy = 0.0

    total = lightgbm_accuracy + heuristic_accuracy + lstm_accuracy
    if total <= 0:
        weights = (Decimal('0.3333'), Decimal('0.3333'), Decimal('0.3334'))
    else:
        weights = (
            Decimal(str(lightgbm_accuracy / total)).quantize(Decimal('0.0001')),
            Decimal(str(lstm_accuracy / total)).quantize(Decimal('0.0001')),
            Decimal(str(heuristic_accuracy / total)).quantize(Decimal('0.0001')),
        )

    basis_metrics = {
        'lightgbm_accuracy': lightgbm_accuracy,
        'heuristic_accuracy': heuristic_accuracy,
        'lstm_accuracy': lstm_accuracy,
    }
    # Validate before EITHER write. The snapshot used to be persisted first and the
    # ENSEMBLE ModelVersion second, so a basis the registry refused still left a
    # snapshot carrying the leaked value behind -- and EnsembleWeightSnapshot has no
    # save() hook of its own to catch it.
    from apps.prediction.activation import validate_activation_metrics

    validate_activation_metrics(basis_metrics)

    EnsembleWeightSnapshot.objects.update_or_create(
        date=snapshot_date,
        defaults={
            'lightgbm_weight': weights[0],
            'lstm_weight': weights[1],
            'heuristic_weight': weights[2],
            'basis_lookback_days': 60,
            'basis_metrics': basis_metrics,
        },
    )

    active_artifacts = LightGBMModelArtifact.objects.filter(is_active=True).order_by('training_window_start', 'training_window_end')
    if active_artifacts.exists():
        training_window_start = active_artifacts.first().training_window_start
        training_window_end = active_artifacts.last().training_window_end
    else:
        training_window_start = snapshot_date - timedelta(days=365 * 5)
        training_window_end = snapshot_date

    ModelVersion.objects.filter(
        model_type=ModelVersion.ModelType.ENSEMBLE,
        is_active=True,
    ).exclude(version=f'ensemble-{snapshot_date.isoformat()}').update(is_active=False)

    ModelVersion.objects.update_or_create(
        model_type=ModelVersion.ModelType.ENSEMBLE,
        version=f'ensemble-{snapshot_date.isoformat()}',
        defaults={
            'status': ModelVersion.Status.READY,
            'artifact_path': 'models/ensemble/latest.json',
            'metrics': basis_metrics,
            'feature_schema': [
                'rsi',
                'mom_5d',
                'rs_score',
                'factor_composite',
                'factor_bottom_prob',
            ],
            'training_window_start': training_window_start,
            'training_window_end': training_window_end,
            'trained_at': timezone.now(),
            'is_active': True,
            'metadata': {
                'source': 'lightgbm_pipeline_refresh',
                'snapshot_date': snapshot_date.isoformat(),
                'weights': {
                    'lightgbm': str(weights[0]),
                    'lstm': str(weights[1]),
                    'heuristic': str(weights[2]),
                },
            },
        },
    )

def _macro_feature_context(as_of, cache=None):
    cache_entry = _runtime_cache_key('macro_feature_context', str(as_of))
    if cache is not None and cache_entry in cache:
        return cache[cache_entry]

    current_context = MarketContext.objects.filter(
        context_key='current',
        is_active=True,
        starts_at__lte=as_of - timedelta(days=release_lag_days('cn10y_yield')),
    ).order_by('-starts_at').first()
    macro_snap = MacroSnapshot.objects.filter(
        date__lte=as_of - timedelta(days=release_lag_days('pmi_manufacturing')),
    ).order_by('-date').first()
    resolved = (current_context, macro_snap)
    if cache is not None:
        cache[cache_entry] = resolved
    return resolved


def _extract_features_for_asset(
    asset_id,
    as_of,
    missing_value_strategy=MISSING_VALUE_STRATEGY_LEGACY,
    cache=None,
):
    """Extract all available features for a single asset on a given date."""
    features = {}
    preserve_true_missing = _preserves_true_missing(missing_value_strategy)
    _asset, current_trade_date, position_map = _asset_trading_context(asset_id, as_of, cache=cache)
    recent_rows = _get_recent_ohlcv_rows(asset_id, as_of, limit=25, cache=cache)
    recent_actual_dates = [row['date'] for row in reversed(recent_rows)]

    # Phase 10: Technical Indicators
    features['rsi'] = _safe_float(
        latest_rsi(asset_id, as_of, default=None if preserve_true_missing else Decimal('50'), cache=cache),
        50.0,
        missing_value_strategy=missing_value_strategy,
        preserve_missing=True,
    )
    features['mom_5d'] = _safe_float(
        latest_momentum(
            asset_id,
            as_of,
            n_days=5,
            default=None if preserve_true_missing else Decimal('0'),
            cache=cache,
        ),
        0.0,
        missing_value_strategy=missing_value_strategy,
        preserve_missing=True,
    )
    features['rs_score'] = _safe_float(
        latest_rs_score(asset_id, as_of, default=None if preserve_true_missing else Decimal('0.5'), cache=cache),
        0.5,
        missing_value_strategy=missing_value_strategy,
        preserve_missing=True,
    )

    for lag_window in LAG_WINDOWS:
        lag_date = None
        if exact_trading_window_available(recent_actual_dates, current_trade_date, position_map, lag_window):
            lag_index = len(recent_actual_dates) - 1 - lag_window
            if lag_index >= 0:
                lag_date = recent_actual_dates[lag_index]
        lagged_rsi = _safe_float(
            latest_rsi(
                asset_id,
                lag_date,
                default=None if preserve_true_missing else Decimal(str(features['rsi'])),
                cache=cache,
            ) if lag_date is not None else None,
            features['rsi'],
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        lagged_momentum = _safe_float(
            latest_momentum(
                asset_id,
                lag_date,
                n_days=5,
                default=None if preserve_true_missing else Decimal(str(features['mom_5d'])),
                cache=cache,
            ) if lag_date is not None else None,
            features['mom_5d'],
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        lagged_rs = _safe_float(
            latest_rs_score(
                asset_id,
                lag_date,
                default=None if preserve_true_missing else Decimal(str(features['rs_score'])),
                cache=cache,
            ) if lag_date is not None else None,
            features['rs_score'],
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        features[f'rsi_lag_{lag_window}d'] = lagged_rsi
        features[f'rsi_delta_{lag_window}d'] = features['rsi'] - lagged_rsi
        features[f'mom_5d_delta_{lag_window}d'] = features['mom_5d'] - lagged_momentum
        features[f'rs_score_delta_{lag_window}d'] = features['rs_score'] - lagged_rs

    missing_numeric = _default_numeric(
        0.0,
        missing_value_strategy=missing_value_strategy,
        preserve_missing=True,
    )
    features['return_3d'] = (
        _safe_float(
            latest_return(
                asset_id,
                as_of,
                n_days=3,
                default=None if preserve_true_missing else Decimal('0'),
                cache=cache,
            ),
            0.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if exact_trading_window_available(recent_actual_dates, current_trade_date, position_map, 3)
        else missing_numeric
    )
    features['return_5d'] = (
        _safe_float(
            latest_return(
                asset_id,
                as_of,
                n_days=5,
                default=None if preserve_true_missing else Decimal('0'),
                cache=cache,
            ),
            0.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if exact_trading_window_available(recent_actual_dates, current_trade_date, position_map, 5)
        else missing_numeric
    )
    features['return_10d'] = (
        _safe_float(
            latest_return(
                asset_id,
                as_of,
                n_days=10,
                default=None if preserve_true_missing else Decimal('0'),
                cache=cache,
            ),
            0.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if exact_trading_window_available(recent_actual_dates, current_trade_date, position_map, 10)
        else missing_numeric
    )
    volume_5_fresh = exact_trading_window_available(recent_actual_dates, current_trade_date, position_map, 4)
    volume_20_fresh = exact_trading_window_available(recent_actual_dates, current_trade_date, position_map, 19)
    features['relative_volume_5d'] = (
        _safe_float(
            latest_relative_volume(
                asset_id,
                as_of,
                n_days=5,
                default=None if preserve_true_missing else Decimal('1'),
                cache=cache,
            ),
            1.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if volume_5_fresh
        else _default_numeric(1.0, missing_value_strategy, preserve_missing=True)
    )
    features['relative_volume_20d'] = (
        _safe_float(
            latest_relative_volume(
                asset_id,
                as_of,
                n_days=20,
                default=None if preserve_true_missing else Decimal('1'),
                cache=cache,
            ),
            1.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if volume_20_fresh
        else _default_numeric(1.0, missing_value_strategy, preserve_missing=True)
    )
    features['realized_volatility_5d'] = (
        _safe_float(
            latest_realized_volatility(
                asset_id,
                as_of,
                window=5,
                default=None if preserve_true_missing else Decimal('0'),
                cache=cache,
            ),
            0.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if exact_trading_window_available(recent_actual_dates, current_trade_date, position_map, 5)
        else missing_numeric
    )

    # Phase 11: Multi-Factor Scores
    factor = _latest_factor_score(asset_id, as_of, cache=cache)

    features['pe_ttm_percentile'] = (
        _safe_float(
            getattr(factor, 'pe_ttm_percentile_score', None),
            0.5,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if factor else _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
    )
    features['pb_percentile'] = (
        _safe_float(
            getattr(factor, 'pb_percentile_score', None),
            0.5,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if factor else _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
    )
    features['roe_trend'] = (
        _safe_float(
            getattr(factor, 'roe_trend_score', None),
            0.5,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if factor else _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
    )
    # Legacy v2 artifact compatibility (A5): excluded from the v3 training schema,
    # still extracted so serving v2 artifacts sees the constant they trained with.
    features['northbound_flow'] = 0.5
    features['main_force_flow'] = (
        _safe_float(
            getattr(factor, 'main_force_flow_score', None),
            0.5,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if factor else _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
    )
    features['margin_flow'] = (
        _safe_float(
            getattr(factor, 'margin_flow_score', None),
            0.5,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if factor else _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
    )
    features['factor_composite'] = (
        _safe_float(
            getattr(factor, 'composite_score', None),
            0.5,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        if factor else _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
    )

    # Phase 12: Macro Context
    current_context, macro_snap = _macro_feature_context(as_of, cache=cache)

    phase_to_int = {'RECOVERY': 1, 'OVERHEAT': 2, 'STAGFLATION': 3, 'RECESSION': 0}
    if current_context is None:
        features['macro_phase'] = _default_numeric(1.0, missing_value_strategy, preserve_missing=True)
    else:
        features['macro_phase'] = _safe_float(
            phase_to_int.get(getattr(current_context, 'macro_phase', None)),
            1.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )

    # Legacy v2 artifact compatibility (A5): yield_curve left the v3 training schema
    # (yc_cb entitlement lost, #183) but v2 artifacts still list it.
    if macro_snap is None:
        features['pmi_manufacturing'] = _default_numeric(50.0, missing_value_strategy, preserve_missing=True)
        features['pmi_non_manufacturing'] = _default_numeric(50.0, missing_value_strategy, preserve_missing=True)
        features['yield_curve'] = _default_numeric(0.0, missing_value_strategy, preserve_missing=True)
    else:
        features['pmi_manufacturing'] = _safe_float(
            getattr(macro_snap, 'pmi_manufacturing', None),
            50.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        features['pmi_non_manufacturing'] = _safe_float(
            getattr(macro_snap, 'pmi_non_manufacturing', None),
            50.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        cn10y = _safe_float(
            getattr(macro_snap, 'cn10y_yield', None),
            2.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        cn3y = _safe_float(
            getattr(macro_snap, 'cn3y_yield', None),
            2.0,
            missing_value_strategy=missing_value_strategy,
            preserve_missing=True,
        )
        features['yield_curve'] = (
            cn10y - cn3y
            if not _is_nan_like(cn10y) and not _is_nan_like(cn3y)
            else _default_numeric(0.0, missing_value_strategy, preserve_missing=True)
        )

    # The sentiment block that stood here was the Phase 13 feature pair
    # ``sentiment_7d`` / ``sentiment_7d_avg_20d``. It reads nothing now because the news
    # module it depended on was decommissioned (#52). Measured 2026-11-10, the last day the
    # tables existed: of the 181,130 ASSET_7D rows dated on or after 2026-06-13, when the
    # ``major_news`` walk died, 151 were non-zero (0.083%) spread over 51 of the 1,787
    # assets the daily neutral fallback wrote for -- against 8,866 non-zero across 587
    # assets before June. A row per asset per day kept landing either way.

    return _augment_single_asset_features(features)


def _query_frame(queryset, columns):
    """Build a DataFrame from a QuerySet, releasing the row list when the call returns.

    Written as `list(qs.values())` at the call site, the row dicts stay bound to a function
    local for the rest of `_create_feature_matrix`, and it holds twelve of them at once. For
    the 2010..2026 window that is ~5.5M dicts per fetch at ~700 bytes each: measured 2026-11-05
    in tmp/retrain/probe-full-run2.log, peak RSS reached 22.9GB at fetch 8 of 12 on a 23GB host
    and the run had to be terminated. Narrowing to the columns the caller actually keeps is
    what makes the full window fit.
    """
    rows = list(queryset)
    if not rows:
        return pd.DataFrame(columns=columns)
    frame = pd.DataFrame.from_records(rows, columns=columns)
    del rows
    return frame


MERGE_DATE_DTYPE = 'datetime64[ns]'


def _indicator_frame_from_queryset(
    queryset,
    value_column,
    *,
    parameter_key=None,
    parameter_value=None,
):
    """Stream an indicator query into the feature frame the trainer needs.

    Keeps the semantics the feature matrix depends on -- parameter scoring, the
    (asset_id, timestamp) de-duplication that lets an exact parameter match win over a
    parameterless row, the Beijing-session date derivation, and the final
    ['asset_id', date, value] shape.

    Deliberately a plain bulk fetch rather than `.iterator(chunk_size=...)`. A chunked
    iterator makes Django open a named server-side cursor, which costs Postgres the parallel
    plan on the 172M-row TechnicalIndicator table: measured 2026-11-05
    (tmp/retrain/iterator-ab.log), the same RSI query returned 5,703,455 rows in 86.1s in bulk
    and had still not finished after 432s through the cursor. Memory is bounded instead by
    releasing the row list before returning. The projection carries ``param_key`` rather than
    the jsonb payload, which keeps every projected column inside the covering index so the
    read can be index-only.
    """
    rows = list(queryset)
    if not rows:
        return pd.DataFrame({'asset_id': [], 'date': [], value_column: []})

    if parameter_key:
        # Score from param_key rather than the jsonb payload: param_key is in the covering
        # index, so the read can be index-only. The 1-vs-2 distinction is preserved because
        # drop_duplicates(keep='last') below relies on an exact match outranking a
        # parameterless row for the same (asset_id, timestamp).
        expected = canonical_param_key(None, {parameter_key: parameter_value})
        kept = []
        for row in rows:
            resolved = row['param_key']
            if resolved is None:
                # Unbackfilled row: its variant cannot be verified. Exclude it rather than
                # treating it as parameterless -- score 1 would let a WRONG variant survive
                # and win the drop_duplicates tie-break, silently corrupting the matrix.
                score = -1
            elif resolved == '':
                score = 1
            elif resolved == expected:
                score = 2
            else:
                score = -1
            if score > 0:
                kept.append((row['asset_id'], row['timestamp'], row['value'], score))
        del rows
        if not kept:
            return pd.DataFrame({'asset_id': [], 'date': [], value_column: []})
        frame = pd.DataFrame.from_records(
            kept,
            columns=['asset_id', 'timestamp', 'value', 'parameter_score'],
        )
        del kept
        frame = frame.sort_values(['asset_id', 'timestamp', 'parameter_score'])
        frame = frame.drop_duplicates(['asset_id', 'timestamp'], keep='last')
    else:
        kept = [(row['asset_id'], row['timestamp'], row['value']) for row in rows]
        del rows
        frame = pd.DataFrame.from_records(
            kept,
            columns=['asset_id', 'timestamp', 'value'],
        )
        del kept

    frame['date'] = (pd.to_datetime(frame['timestamp'], utc=True)
         .dt.tz_convert(SESSION_TZ)
         .dt.tz_localize(None).dt.normalize()
         .astype(MERGE_DATE_DTYPE))
    frame[value_column] = frame['value'].astype(float)
    return frame[['asset_id', 'date', value_column]].sort_values(['asset_id', 'date'])


def _merge_same_day_indicator_frame(
    asset_df,
    indicator_df,
    feature_name,
    source_prefix,
    position_map,
    valid_mask_column,
    default_value,
    missing_value_strategy,
    preserve_true_missing,
):
    # ``valid_mask_column`` names a boolean column computed **before** the merges below.
    # It must not arrive as a Series: those masks carry the groupby's original index labels,
    # while ``merge_asof`` resets the frame index to 0..n-1 -- reindexing by label there
    # blanked six engineered features for every asset except the first (2026-12-07 diagnosis).
    if indicator_df.empty:
        asset_df[feature_name] = _default_numeric(
            default_value,
            missing_value_strategy,
            preserve_missing=True,
        )
        return asset_df

    source_date_column = f'{source_prefix}_source_date'
    source_position_column = f'{source_prefix}_source_position'
    indicator_frame = indicator_df.rename(columns={'date': source_date_column})
    asset_df = pd.merge_asof(
        asset_df.sort_values('date'),
        indicator_frame.sort_values(source_date_column),
        left_on='date',
        right_on=source_date_column,
        direction='backward',
    )
    asset_df[source_position_column] = asset_df[source_date_column].dt.date.map(position_map).astype('float64')
    resolved_valid_mask = asset_df[valid_mask_column]
    age_valid = (asset_df['trade_position'] - asset_df[source_position_column]).eq(0.0)
    if preserve_true_missing:
        asset_df[feature_name] = asset_df[feature_name].where(resolved_valid_mask & age_valid)
    else:
        asset_df[feature_name] = asset_df[feature_name].where(
            resolved_valid_mask & age_valid,
            default_value,
        ).fillna(default_value)
    return asset_df


def _prepare_macro_dataframe(end_date, missing_value_strategy=MISSING_VALUE_STRATEGY_LEGACY):
    macro_rows = list(
        MacroSnapshot.objects.filter(date__lte=end_date)
        .values('date', 'pmi_manufacturing', 'pmi_non_manufacturing', 'cn10y_yield', 'cn3y_yield')
        .order_by('date')
    )
    macro_df = pd.DataFrame.from_records(macro_rows)
    if macro_df.empty:
        macro_df = pd.DataFrame({'date': [], 'pmi_manufacturing': [], 'pmi_non_manufacturing': [], 'yield_curve': []})
    else:
        macro_df['date'] = pd.to_datetime(macro_df['date']).astype(MERGE_DATE_DTYPE)
        macro_df['cn10y_yield'] = pd.to_numeric(macro_df['cn10y_yield'], errors='coerce')
        macro_df['cn3y_yield'] = pd.to_numeric(macro_df['cn3y_yield'], errors='coerce')
        macro_df['pmi_manufacturing'] = pd.to_numeric(macro_df['pmi_manufacturing'], errors='coerce')
        macro_df['pmi_non_manufacturing'] = pd.to_numeric(macro_df['pmi_non_manufacturing'], errors='coerce')
        if _preserves_true_missing(missing_value_strategy):
            macro_df['yield_curve'] = macro_df['cn10y_yield'] - macro_df['cn3y_yield']
        else:
            macro_df['yield_curve'] = macro_df['cn10y_yield'].fillna(2.0) - macro_df['cn3y_yield'].fillna(2.0)
            macro_df['pmi_manufacturing'] = macro_df['pmi_manufacturing'].fillna(50.0)
            macro_df['pmi_non_manufacturing'] = macro_df['pmi_non_manufacturing'].fillna(50.0)
        macro_df = macro_df[['date', 'pmi_manufacturing', 'pmi_non_manufacturing', 'yield_curve']]

    phase_map = {'RECOVERY': 1.0, 'OVERHEAT': 2.0, 'STAGFLATION': 3.0, 'RECESSION': 0.0}
    context_rows = list(
        MarketContext.objects.filter(context_key='current', is_active=True, starts_at__lte=end_date)
        .values('starts_at', 'macro_phase')
        .order_by('starts_at')
    )
    context_df = pd.DataFrame.from_records(context_rows)
    if context_df.empty:
        context_df = pd.DataFrame({'date': [], 'macro_phase': []})
    else:
        context_df['date'] = pd.to_datetime(context_df['starts_at']).dt.normalize().astype(MERGE_DATE_DTYPE)
        context_df['macro_phase'] = context_df['macro_phase'].map(phase_map)
        if not _preserves_true_missing(missing_value_strategy):
            context_df['macro_phase'] = context_df['macro_phase'].fillna(1.0)
        context_df = context_df[['date', 'macro_phase']]

    # STK-08 / A5: month-stamped macro rows were treated as known on the 1st.
    # Shift each frame by its publication lag before the backward as-of join so
    # training (and the lag-filtered inference path) see only published values.
    # Empty frames keep their object-dtype date column; there is nothing to shift.
    if not macro_df.empty:
        macro_df['date'] = macro_df['date'] + pd.Timedelta(days=release_lag_days('pmi_manufacturing'))
    if not context_df.empty:
        context_df['date'] = context_df['date'] + pd.Timedelta(days=release_lag_days('cn10y_yield'))

    return macro_df.sort_values('date'), context_df.sort_values('date')


class _BuildTimer:
    """Liveness heartbeat for a training build that is otherwise silent for hours.

    `ru_maxrss` is kilobytes on Linux. Every line is flushed because the 2026-11 retrain
    died 28 hours in with nothing recoverable to read: `print` block-buffers, and a
    SIGKILL loses the buffer, so an unflushed heartbeat is no heartbeat at all.
    """

    def __init__(self, label):
        self.label = label
        self.started_at = time.perf_counter()

    def tick(self, detail):
        elapsed = time.perf_counter() - self.started_at
        peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print(
            f'[{self.label}] {elapsed:8.1f}s peak_rss={peak_mb:7.0f}MB {detail}',
            flush=True,
        )


#: A column whose existing values do not vary by more than this cannot rank anything.
#: Same threshold and the same stance as apps/etf_rotation/verdict_stats.MIN_DISPERSION: below
#: it, report nothing rather than a fabricated number.
MIN_FEATURE_DISPERSION = 1e-10


def degenerate_feature_columns(matrix) -> dict:
    """``{column: reason}`` for columns that carry no ranking information.

    Three shapes, all of which a "is it populated?" audit would pass:
      * ``no values``          -- every row NaN;
      * ``constant``           -- one distinct value (the sentiment_score failure mode);
      * ``numerically flat``   -- values differ only by float noise.

    A column is judged on the values it **has**, not on how many it has: a feature that is
    legitimately sparse still varies where it exists, and flagging it would train an operator
    to ignore this warning.
    """
    findings = {}
    for column in matrix.columns:
        values = pd.to_numeric(matrix[column], errors='coerce').dropna()
        if values.empty:
            findings[str(column)] = 'no values'
        elif values.nunique() <= 1:
            findings[str(column)] = 'constant'
        elif float(values.std(ddof=1)) <= MIN_FEATURE_DISPERSION:
            findings[str(column)] = 'numerically flat'
    return findings


def _create_feature_matrix(
    start_date,
    end_date,
    asset_ids=None,
    missing_value_strategy=MISSING_VALUE_STRATEGY_LEGACY,
    universe_policy=None,
    pit_index_codes=None,
    st_layer=None,
    base_features=None,
    interaction_specs=None,
):
    """
    Create a feature matrix for all assets over a date range.
    Used for training.

    Returns:
        DataFrame with shape (n_samples, n_features)
        Index: (date, asset_id)
    """
    timer = _BuildTimer('feature-matrix')
    timer.tick(f'start window={start_date}..{end_date}')

    if asset_ids is None:
        asset_ids = list(Asset.objects.values_list('id', flat=True))
    else:
        asset_ids = [int(asset_id) for asset_id in asset_ids]

    target_trade_dates = list(
        OHLCV.objects.filter(asset_id__in=asset_ids, date__gte=start_date, date__lte=end_date)
        .values_list('date', flat=True)
        .distinct()
        .order_by('date')
    )
    timer.tick(f'trade_dates={len(target_trade_dates)} assets={len(asset_ids)}')
    if not target_trade_dates:
        df = pd.DataFrame(columns=['date', 'asset_id'])
        df.attrs['feature_names'] = []
        return df

    ensure_pit_membership_coverage(
        target_trade_dates,
        index_codes=pit_index_codes,
        context=f'Training feature matrix for {start_date}..{end_date}',
    )
    timer.tick('pit membership coverage ensured')

    membership_by_date = point_in_time_union_asset_ids_by_dates(
        target_trade_dates, index_codes=pit_index_codes, policy=universe_policy, st_layer=st_layer,
    )
    asset_id_set = set(asset_ids)
    eligible_asset_ids = sorted({
        asset_id
        for member_asset_ids in membership_by_date.values()
        for asset_id in member_asset_ids
        if asset_id in asset_id_set
    })
    timer.tick(f'pit union resolved eligible_assets={len(eligible_asset_ids)}')
    if not eligible_asset_ids:
        df = pd.DataFrame(columns=['date', 'asset_id'])
        df.attrs['feature_names'] = []
        return df

    warmup_start = start_date - timedelta(days=40)
    ohlcv_df = _query_frame(
        OHLCV.objects.filter(asset_id__in=eligible_asset_ids, date__gte=warmup_start, date__lte=end_date)
        .values('asset_id', 'date', 'close', 'volume')
        .order_by('asset_id', 'date'),
        ['asset_id', 'date', 'close', 'volume'],
    )
    timer.tick(f'ohlcv rows={len(ohlcv_df)} warmup_start={warmup_start}')
    if ohlcv_df.empty:
        df = pd.DataFrame(columns=['date', 'asset_id'])
        df.attrs['feature_names'] = []
        return df

    ohlcv_df['date'] = pd.to_datetime(ohlcv_df['date']).astype(MERGE_DATE_DTYPE)
    ohlcv_df['close'] = ohlcv_df['close'].astype(float)
    ohlcv_df['volume'] = ohlcv_df['volume'].astype(float)

    factor_df = _query_frame(
        FactorScore.objects.filter(
            asset_id__in=eligible_asset_ids,
            mode=FactorScore.FactorMode.COMPOSITE,
            date__gte=warmup_start,
            date__lte=end_date,
        ).values(
            'asset_id',
            'date',
            'pe_ttm_percentile_score',
            'pb_percentile_score',
            'roe_trend_score',
            'main_force_flow_score',
            'margin_flow_score',
            'composite_score',
        ).order_by('asset_id', 'date'),
        [
            'asset_id',
            'date',
            'pe_ttm_percentile_score',
            'pb_percentile_score',
            'roe_trend_score',
            'main_force_flow_score',
            'margin_flow_score',
            'composite_score',
        ],
    )
    timer.tick(f'factor_score rows={len(factor_df)}')
    if not factor_df.empty:
        factor_df['date'] = pd.to_datetime(factor_df['date']).astype(MERGE_DATE_DTYPE)
        for column in [
            'pe_ttm_percentile_score', 'pb_percentile_score', 'roe_trend_score',
            'main_force_flow_score', 'margin_flow_score', 'composite_score',
        ]:
            factor_df[column] = factor_df[column].astype(float)

    rsi_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='RSI',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'rsi',
        parameter_key='timeperiod',
        parameter_value=14,
    )
    timer.tick(f'RSI kept={len(rsi_df)}')

    mom_5d_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='MOM_5D',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'mom_5d',
        parameter_key='n_days',
        parameter_value=5,
    )
    timer.tick(f'MOM_5D kept={len(mom_5d_df)}')

    rs_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='RS_SCORE',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value').order_by('asset_id', 'timestamp'),
        'rs_score',
    )
    timer.tick(f'RS_SCORE kept={len(rs_df)}')

    return_3d_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='RETURN_3D',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'return_3d',
        parameter_key='n_days',
        parameter_value=3,
    )
    timer.tick(f'RETURN_3D kept={len(return_3d_df)}')

    return_5d_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='RETURN_5D',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'return_5d',
        parameter_key='n_days',
        parameter_value=5,
    )
    timer.tick(f'RETURN_5D kept={len(return_5d_df)}')

    return_10d_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='RETURN_10D',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'return_10d',
        parameter_key='n_days',
        parameter_value=10,
    )
    timer.tick(f'RETURN_10D kept={len(return_10d_df)}')

    relative_volume_5d_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='RELATIVE_VOLUME_5D',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'relative_volume_5d',
        parameter_key='n_days',
        parameter_value=5,
    )
    timer.tick(f'RELATIVE_VOLUME_5D kept={len(relative_volume_5d_df)}')

    relative_volume_20d_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='RELATIVE_VOLUME_20D',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'relative_volume_20d',
        parameter_key='n_days',
        parameter_value=20,
    )
    timer.tick(f'RELATIVE_VOLUME_20D kept={len(relative_volume_20d_df)}')

    realized_volatility_5d_df = _indicator_frame_from_queryset(
        TechnicalIndicator.objects.filter(
            asset_id__in=eligible_asset_ids,
            indicator_type='REALIZED_VOLATILITY_5D',
            timestamp__gte=session_midnight(warmup_start),
            timestamp__lt=session_midnight(end_date + timedelta(days=1)),
        ).values('asset_id', 'timestamp', 'value', 'param_key').order_by('asset_id', 'timestamp'),
        'realized_volatility_5d',
        parameter_key='window',
        parameter_value=5,
    )
    timer.tick(f'REALIZED_VOLATILITY_5D kept={len(realized_volatility_5d_df)}')

    preserve_true_missing = _preserves_true_missing(missing_value_strategy)
    macro_df, context_df = _prepare_macro_dataframe(
        end_date,
        missing_value_strategy=missing_value_strategy,
    )
    timer.tick(f'macro rows={len(macro_df)} context rows={len(context_df)}')

    asset_map = {
        asset.id: asset
        for asset in Asset.objects.select_related('market').filter(id__in=eligible_asset_ids)
    }
    exchange_codes = {asset_exchange_code(asset) for asset in asset_map.values()}
    ordered_trading_dates_by_exchange = {
        exchange_code: ordered_trading_dates_for_exchange(exchange_code, end_date)
        for exchange_code in exchange_codes
    }
    position_maps_by_exchange = {
        exchange_code: trading_date_positions(ordered_dates)
        for exchange_code, ordered_dates in ordered_trading_dates_by_exchange.items()
    }

    frames = []
    target_start_ts = pd.Timestamp(start_date)
    target_end_ts = pd.Timestamp(end_date)

    grouped_assets = ohlcv_df.groupby('asset_id', sort=False)
    total_grouped_assets = grouped_assets.ngroups
    timer.tick(f'per-asset masking start assets={total_grouped_assets}')

    for asset_index, (asset_id, asset_df) in enumerate(grouped_assets, start=1):
        if asset_index % 200 == 0:
            timer.tick(f'per-asset masking {asset_index}/{total_grouped_assets} assets, frames={len(frames)}')
        asset_df = asset_df.sort_values('date').copy()
        asset = asset_map.get(int(asset_id))
        if asset is None:
            continue
        exchange_code = asset_exchange_code(asset)
        position_map = position_maps_by_exchange.get(exchange_code, {})
        asset_df['trade_position'] = asset_df['date'].dt.date.map(position_map).astype('float64')

        rsi_valid = _rolling_gap_valid_mask(
            asset_df['trade_position'],
            required_points=15,
            max_gap=technical_indicator_max_gap_trading_days('RSI', {'timeperiod': 14}),
        )
        mom_5d_valid = _exact_window_valid_mask(asset_df['trade_position'], 5)
        return_3d_valid = _exact_window_valid_mask(asset_df['trade_position'], 3)
        return_5d_valid = _exact_window_valid_mask(asset_df['trade_position'], 5)
        return_10d_valid = _exact_window_valid_mask(asset_df['trade_position'], 10)
        relative_volume_5d_valid = _rolling_gap_valid_mask(
            asset_df['trade_position'],
            required_points=5,
            max_gap=technical_indicator_max_gap_trading_days('SMA', {'timeperiod': 5}),
        )
        relative_volume_20d_valid = _rolling_gap_valid_mask(
            asset_df['trade_position'],
            required_points=20,
            max_gap=technical_indicator_max_gap_trading_days('SMA', {'timeperiod': 20}),
        )
        volatility_5d_valid = _exact_window_valid_mask(asset_df['trade_position'], 5)
        asset_df['_rsi_window_valid'] = rsi_valid
        asset_df['_mom_5d_window_valid'] = mom_5d_valid
        # Same pattern for the six engineered features: their masks must ride through the
        # merges as columns, not be reindexed afterwards (see the merge helper's comment).
        asset_df['_return_3d_window_valid'] = return_3d_valid
        asset_df['_return_5d_window_valid'] = return_5d_valid
        asset_df['_return_10d_window_valid'] = return_10d_valid
        asset_df['_relative_volume_5d_window_valid'] = relative_volume_5d_valid
        asset_df['_relative_volume_20d_window_valid'] = relative_volume_20d_valid
        asset_df['_volatility_5d_window_valid'] = volatility_5d_valid

        asset_rsi_df = rsi_df[rsi_df['asset_id'] == asset_id][['date', 'rsi']].sort_values('date')
        if asset_rsi_df.empty:
            asset_df['rsi'] = _default_numeric(50.0, missing_value_strategy, preserve_missing=True)
        else:
            asset_rsi_df = asset_rsi_df.rename(columns={'date': 'rsi_source_date'})
            asset_df = pd.merge_asof(
                asset_df.sort_values('date'),
                asset_rsi_df,
                left_on='date',
                right_on='rsi_source_date',
                direction='backward',
            )
            asset_df['rsi_source_position'] = asset_df['rsi_source_date'].dt.date.map(position_map).astype('float64')
            rsi_age = asset_df['trade_position'] - asset_df['rsi_source_position']
            rsi_age_valid = rsi_age.le(float(technical_indicator_max_gap_trading_days('RSI', {'timeperiod': 14})))
            if preserve_true_missing:
                asset_df['rsi'] = asset_df['rsi'].where(asset_df['_rsi_window_valid'] & rsi_age_valid)
            else:
                asset_df['rsi'] = asset_df['rsi'].where(asset_df['_rsi_window_valid'] & rsi_age_valid, 50.0).fillna(50.0)

        asset_mom_5d_df = mom_5d_df[mom_5d_df['asset_id'] == asset_id][['date', 'mom_5d']].sort_values('date')
        if asset_mom_5d_df.empty:
            asset_df['mom_5d'] = _default_numeric(0.0, missing_value_strategy, preserve_missing=True)
        else:
            asset_mom_5d_df = asset_mom_5d_df.rename(columns={'date': 'mom_5d_source_date'})
            asset_df = pd.merge_asof(
                asset_df.sort_values('date'),
                asset_mom_5d_df,
                left_on='date',
                right_on='mom_5d_source_date',
                direction='backward',
            )
            asset_df['mom_5d_source_position'] = asset_df['mom_5d_source_date'].dt.date.map(position_map).astype('float64')
            mom_5d_age = asset_df['trade_position'] - asset_df['mom_5d_source_position']
            mom_5d_age_valid = mom_5d_age.eq(0.0)
            if preserve_true_missing:
                asset_df['mom_5d'] = asset_df['mom_5d'].where(asset_df['_mom_5d_window_valid'] & mom_5d_age_valid)
            else:
                asset_df['mom_5d'] = asset_df['mom_5d'].where(asset_df['_mom_5d_window_valid'] & mom_5d_age_valid, 0.0).fillna(0.0)

        asset_return_3d_df = return_3d_df[return_3d_df['asset_id'] == asset_id][['date', 'return_3d']].sort_values('date')
        asset_df = _merge_same_day_indicator_frame(
            asset_df,
            asset_return_3d_df,
            'return_3d',
            'return_3d',
            position_map,
            '_return_3d_window_valid',
            0.0,
            missing_value_strategy,
            preserve_true_missing,
        )

        asset_return_5d_df = return_5d_df[return_5d_df['asset_id'] == asset_id][['date', 'return_5d']].sort_values('date')
        asset_df = _merge_same_day_indicator_frame(
            asset_df,
            asset_return_5d_df,
            'return_5d',
            'return_5d',
            position_map,
            '_return_5d_window_valid',
            0.0,
            missing_value_strategy,
            preserve_true_missing,
        )

        asset_return_10d_df = return_10d_df[return_10d_df['asset_id'] == asset_id][['date', 'return_10d']].sort_values('date')
        asset_df = _merge_same_day_indicator_frame(
            asset_df,
            asset_return_10d_df,
            'return_10d',
            'return_10d',
            position_map,
            '_return_10d_window_valid',
            0.0,
            missing_value_strategy,
            preserve_true_missing,
        )

        asset_relative_volume_5d_df = relative_volume_5d_df[
            relative_volume_5d_df['asset_id'] == asset_id
        ][['date', 'relative_volume_5d']].sort_values('date')
        asset_df = _merge_same_day_indicator_frame(
            asset_df,
            asset_relative_volume_5d_df,
            'relative_volume_5d',
            'relative_volume_5d',
            position_map,
            '_relative_volume_5d_window_valid',
            1.0,
            missing_value_strategy,
            preserve_true_missing,
        )

        asset_relative_volume_20d_df = relative_volume_20d_df[
            relative_volume_20d_df['asset_id'] == asset_id
        ][['date', 'relative_volume_20d']].sort_values('date')
        asset_df = _merge_same_day_indicator_frame(
            asset_df,
            asset_relative_volume_20d_df,
            'relative_volume_20d',
            'relative_volume_20d',
            position_map,
            '_relative_volume_20d_window_valid',
            1.0,
            missing_value_strategy,
            preserve_true_missing,
        )

        asset_realized_volatility_5d_df = realized_volatility_5d_df[
            realized_volatility_5d_df['asset_id'] == asset_id
        ][['date', 'realized_volatility_5d']].sort_values('date')
        asset_df = _merge_same_day_indicator_frame(
            asset_df,
            asset_realized_volatility_5d_df,
            'realized_volatility_5d',
            'realized_volatility_5d',
            position_map,
            '_volatility_5d_window_valid',
            0.0,
            missing_value_strategy,
            preserve_true_missing,
        )

        asset_rs_df = rs_df[rs_df['asset_id'] == asset_id][['date', 'rs_score']].sort_values('date')
        if asset_rs_df.empty:
            asset_df['rs_score'] = _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
        else:
            asset_rs_df = asset_rs_df.rename(columns={'date': 'rs_source_date'})
            asset_df = pd.merge_asof(
                asset_df.sort_values('date'),
                asset_rs_df,
                left_on='date',
                right_on='rs_source_date',
                direction='backward',
            )
            asset_df['rs_source_position'] = asset_df['rs_source_date'].dt.date.map(position_map).astype('float64')
            rs_age = asset_df['trade_position'] - asset_df['rs_source_position']
            if preserve_true_missing:
                asset_df['rs_score'] = asset_df['rs_score'].where(
                    rs_age.le(float(technical_indicator_max_gap_trading_days('RS_SCORE'))),
                )
            else:
                asset_df['rs_score'] = asset_df['rs_score'].where(
                    rs_age.le(float(technical_indicator_max_gap_trading_days('RS_SCORE'))),
                    0.5,
                ).fillna(0.5)

        for lag_window in LAG_WINDOWS:
            lag_valid = _exact_window_valid_mask(asset_df['trade_position'], lag_window)
            lag_rsi = asset_df['rsi'].shift(lag_window)
            lag_mom = asset_df['mom_5d'].shift(lag_window)
            lag_rs = asset_df['rs_score'].shift(lag_window)
            if preserve_true_missing:
                asset_df[f'rsi_lag_{lag_window}d'] = lag_rsi.where(lag_valid)
                asset_df[f'rsi_delta_{lag_window}d'] = (asset_df['rsi'] - lag_rsi).where(lag_valid)
                asset_df[f'mom_5d_delta_{lag_window}d'] = (asset_df['mom_5d'] - lag_mom).where(lag_valid)
                asset_df[f'rs_score_delta_{lag_window}d'] = (asset_df['rs_score'] - lag_rs).where(lag_valid)
            else:
                asset_df[f'rsi_lag_{lag_window}d'] = lag_rsi.where(lag_valid, asset_df['rsi']).fillna(asset_df['rsi'])
                asset_df[f'rsi_delta_{lag_window}d'] = (asset_df['rsi'] - lag_rsi).where(lag_valid, 0.0).fillna(0.0)
                asset_df[f'mom_5d_delta_{lag_window}d'] = (asset_df['mom_5d'] - lag_mom).where(lag_valid, 0.0).fillna(0.0)
                asset_df[f'rs_score_delta_{lag_window}d'] = (asset_df['rs_score'] - lag_rs).where(lag_valid, 0.0).fillna(0.0)

        asset_factor_df = factor_df[factor_df['asset_id'] == asset_id][[
            'date',
            'pe_ttm_percentile_score',
            'pb_percentile_score',
            'roe_trend_score',
            'main_force_flow_score',
            'margin_flow_score',
            'composite_score',
        ]].sort_values('date')
        if asset_factor_df.empty:
            asset_df['pe_ttm_percentile'] = _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
            asset_df['pb_percentile'] = _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
            asset_df['roe_trend'] = _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
            asset_df['northbound_flow'] = 0.5
            asset_df['main_force_flow'] = _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
            asset_df['margin_flow'] = _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
            asset_df['factor_composite'] = _default_numeric(0.5, missing_value_strategy, preserve_missing=True)
        else:
            asset_df = pd.merge_asof(asset_df.sort_values('date'), asset_factor_df, on='date', direction='backward')
            if preserve_true_missing:
                asset_df['pe_ttm_percentile'] = asset_df['pe_ttm_percentile_score']
                asset_df['pb_percentile'] = asset_df['pb_percentile_score']
                asset_df['roe_trend'] = asset_df['roe_trend_score']
                asset_df['main_force_flow'] = asset_df['main_force_flow_score']
                asset_df['margin_flow'] = asset_df['margin_flow_score']
                asset_df['factor_composite'] = asset_df['composite_score']
            else:
                asset_df['pe_ttm_percentile'] = asset_df['pe_ttm_percentile_score'].fillna(0.5)
                asset_df['pb_percentile'] = asset_df['pb_percentile_score'].fillna(0.5)
                asset_df['roe_trend'] = asset_df['roe_trend_score'].fillna(0.5)
                asset_df['main_force_flow'] = asset_df['main_force_flow_score'].fillna(0.5)
                asset_df['margin_flow'] = asset_df['margin_flow_score'].fillna(0.5)
                asset_df['factor_composite'] = asset_df['composite_score'].fillna(0.5)
        asset_df['northbound_flow'] = 0.5

        if not macro_df.empty:
            asset_df = pd.merge_asof(asset_df.sort_values('date'), macro_df, on='date', direction='backward')
        else:
            asset_df['pmi_manufacturing'] = _default_numeric(50.0, missing_value_strategy, preserve_missing=True)
            asset_df['pmi_non_manufacturing'] = _default_numeric(50.0, missing_value_strategy, preserve_missing=True)
            asset_df['yield_curve'] = _default_numeric(0.0, missing_value_strategy, preserve_missing=True)

        if not context_df.empty:
            asset_df = pd.merge_asof(asset_df.sort_values('date'), context_df, on='date', direction='backward')
        else:
            asset_df['macro_phase'] = _default_numeric(1.0, missing_value_strategy, preserve_missing=True)

        if 'pmi_manufacturing' not in asset_df:
            asset_df['pmi_manufacturing'] = _default_numeric(50.0, missing_value_strategy, preserve_missing=True)
        else:
            if not preserve_true_missing:
                asset_df['pmi_manufacturing'] = asset_df['pmi_manufacturing'].fillna(50.0)
        if 'pmi_non_manufacturing' not in asset_df:
            asset_df['pmi_non_manufacturing'] = _default_numeric(50.0, missing_value_strategy, preserve_missing=True)
        else:
            if not preserve_true_missing:
                asset_df['pmi_non_manufacturing'] = asset_df['pmi_non_manufacturing'].fillna(50.0)
        if 'yield_curve' not in asset_df:
            asset_df['yield_curve'] = _default_numeric(0.0, missing_value_strategy, preserve_missing=True)
        else:
            if not preserve_true_missing:
                asset_df['yield_curve'] = asset_df['yield_curve'].fillna(0.0)
        if 'macro_phase' not in asset_df:
            asset_df['macro_phase'] = _default_numeric(1.0, missing_value_strategy, preserve_missing=True)
        else:
            if not preserve_true_missing:
                asset_df['macro_phase'] = asset_df['macro_phase'].fillna(1.0)

        asset_df = asset_df[(asset_df['date'] >= target_start_ts) & (asset_df['date'] <= target_end_ts)].copy()
        if asset_df.empty:
            continue
        asset_df['pit_in_universe'] = asset_df['date'].dt.date.map(
            lambda current_date: int(asset_id) in membership_by_date.get(current_date, set())
        )
        asset_df = asset_df[asset_df['pit_in_universe']].copy()
        asset_df = asset_df.drop(columns=['pit_in_universe'])
        if asset_df.empty:
            continue
        asset_df['asset_id'] = int(asset_id)
        asset_df['date'] = asset_df['date'].dt.date
        asset_df = asset_df.drop(
            columns=[
                '_rsi_window_valid',
                '_mom_5d_window_valid',
                '_return_3d_window_valid',
                '_return_5d_window_valid',
                '_return_10d_window_valid',
                '_relative_volume_5d_window_valid',
                '_relative_volume_20d_window_valid',
                '_volatility_5d_window_valid',
                'rsi_source_date',
                'rsi_source_position',
                'mom_5d_source_date',
                'mom_5d_source_position',
                'rs_source_date',
                'rs_source_position',
                'return_3d_source_date',
                'return_3d_source_position',
                'return_5d_source_date',
                'return_5d_source_position',
                'return_10d_source_date',
                'return_10d_source_position',
                'relative_volume_5d_source_date',
                'relative_volume_5d_source_position',
                'relative_volume_20d_source_date',
                'relative_volume_20d_source_position',
                'realized_volatility_5d_source_date',
                'realized_volatility_5d_source_position',
            ],
            errors='ignore',
        )

        requested_base = base_features or TRAINING_BASE_FEATURES_V3
        _ensure_feature_columns_present(asset_df.columns, requested_base)
        frames.append(asset_df[['date', 'asset_id', *requested_base]])

    if not frames:
        timer.tick('per-asset masking produced no frames')
        df = pd.DataFrame(columns=['date', 'asset_id'])
        df.attrs['feature_names'] = []
        return df

    timer.tick(f'per-asset masking done assets={total_grouped_assets} frames={len(frames)}, concatenating')
    df = pd.concat(frames, ignore_index=True)
    base_feature_names = [col for col in df.columns if col not in ['date', 'asset_id']]
    timer.tick(f'concatenated shape={df.shape}, building interaction features')
    df, feature_names = _build_interaction_features(
        df, base_feature_names, specs=interaction_specs,
    )
    df.attrs['feature_names'] = feature_names
    timer.tick(f'done shape={df.shape} features={len(feature_names)}')
    return df


def _label_records_for_training(start_date, end_date, horizon_days, universe_policy=None, pit_index_codes=None, st_layer=None):
    """Direction label *and* forward return for each trainable (date, asset).

    UP:   forward_return >= +2%
    DOWN: forward_return <= -2%
    FLAT: -2% < return < +2%

    The return is carried alongside the label because an out-of-sample rank IC has to be
    measured against the realised return; a three-class bucket is a coarse lossy view of
    it. ``_create_labels_for_training`` is the label-only view for existing callers.
    """
    labels = {}
    timer = _BuildTimer(f'labels-{horizon_days}d')
    timer.tick(f'start window={start_date}..{end_date}')

    target_trade_dates = list(
        OHLCV.objects.filter(date__gte=start_date, date__lte=end_date)
        .values_list('date', flat=True)
        .distinct()
        .order_by('date')
    )
    if not target_trade_dates:
        timer.tick('no trade dates in window')
        return labels

    ensure_pit_membership_coverage(
        target_trade_dates,
        index_codes=pit_index_codes,
        context=f'Training labels for {start_date}..{end_date}',
    )

    membership_by_date = point_in_time_union_asset_ids_by_dates(
        target_trade_dates, index_codes=pit_index_codes, policy=universe_policy, st_layer=st_layer,
    )
    eligible_asset_ids = sorted({
        asset_id
        for member_asset_ids in membership_by_date.values()
        for asset_id in member_asset_ids
    })
    if not eligible_asset_ids:
        return labels

    rows = list(
        OHLCV.objects.filter(
            date__gte=start_date,
            date__lte=end_date + timedelta(days=horizon_days + 7),
            asset_id__in=eligible_asset_ids,
        )
        .values_list('asset_id', 'date', 'close')
        .order_by('asset_id', 'date')
    )
    timer.tick(f'ohlcv rows={len(rows)} assets={len(eligible_asset_ids)}')

    grouped = {}
    for asset_id, session_date, close in rows:
        payload = grouped.setdefault(asset_id, {'dates': [], 'closes': []})
        payload['dates'].append(session_date)
        payload['closes'].append(float(close))
    del rows
    if not grouped:
        return labels

    for asset_id, payload in grouped.items():
        dates = payload['dates']
        closes = payload['closes']
        for index, target_date in enumerate(dates):
            if target_date < start_date or target_date > end_date:
                continue
            if int(asset_id) not in membership_by_date.get(target_date, set()):
                continue
            future_threshold = target_date + timedelta(days=horizon_days)
            future_index = bisect_left(dates, future_threshold)
            if future_index >= len(dates):
                continue

            start_price = closes[index]
            end_price = closes[future_index]
            if start_price <= 0:
                continue
            forward_return = (end_price - start_price) / start_price

            if forward_return >= 0.02:
                label = 'UP'
            elif forward_return <= -0.02:
                label = 'DOWN'
            else:
                label = 'FLAT'

            labels[(target_date, asset_id, horizon_days)] = (label, forward_return)

    timer.tick(f'done labels={len(labels)}')
    return labels


def _create_labels_for_training(start_date, end_date, horizon_days):
    """Label-only view of :func:`_label_records_for_training`, for existing callers."""
    return {
        key: record[0]
        for key, record in _label_records_for_training(
            start_date, end_date, horizon_days).items()
    }


# ============================================================================
# LightGBM Training
# ============================================================================

HOLDOUT_SESSIONS = 250


def _purged_holdout_split(frame, horizon_days, holdout_sessions=HOLDOUT_SESSIONS):
    """Carve a time-ordered holdout tail out of ``frame``, purging label overlap.

    A sample dated ``holdout_start - 1`` has a label built from prices at
    ``holdout_start + horizon - 1``, i.e. from inside the holdout. So the last
    ``horizon_days`` training sessions are dropped: without that purge the 30-day horizon
    leaks up to 30 sessions across the boundary and the holdout measures a model that has
    seen its own future.

    No embargo is needed on the other side: every feature here is strictly backward
    looking -- each window closes on the row's own session, and the interaction terms are
    same-row products. If a forward-looking feature is ever added, this is the place that
    must be revisited.

    Returns ``(train, holdout, holdout_start)`` or ``None`` when the window is too short
    to hold out anything after the purge.
    """
    dates = sorted(frame['date'].unique())
    holdout_index = len(dates) - holdout_sessions
    if holdout_index - horizon_days <= 0:
        return None
    purge_cutoff = dates[holdout_index - horizon_days]
    holdout_start = dates[holdout_index]
    train = frame[frame['date'] < purge_cutoff]
    holdout = frame[frame['date'] >= holdout_start]
    if train.empty or holdout.empty:
        return None
    return train, holdout, holdout_start


def _rankdata(values):
    """Average ranks, 1-based, matching scipy.stats.rankdata's default."""
    order = np.argsort(values, kind='mergesort')
    ranks = np.empty(len(values), dtype=float)
    ranks[order] = np.arange(1, len(values) + 1)
    # Average ties so a constant or heavily repeated score does not imply an ordering.
    sorted_values = values[order]
    start = 0
    while start < len(sorted_values):
        end = start + 1
        while end < len(sorted_values) and sorted_values[end] == sorted_values[start]:
            end += 1
        if end - start > 1:
            ranks[order[start:end]] = (start + 1 + end) / 2.0
        start = end
    return ranks


def _spearman(a, b):
    if len(a) < 3:
        return None
    rank_a, rank_b = _rankdata(np.asarray(a, dtype=float)), _rankdata(np.asarray(b, dtype=float))
    if rank_a.std() == 0 or rank_b.std() == 0:
        return None
    return float(np.corrcoef(rank_a, rank_b)[0, 1])


def _holdout_metrics(y_true, proba, dates, forward_returns):
    """Out-of-sample metrics that can tell noise from an inverted signal.

    ``accuracy`` alone cannot: 0.4874 is either sampling noise around 0.5 or a model whose
    ordering is backwards, and those imply opposite responses. ``rank_ic_tstat`` separates
    them -- |t| < 2 is indistinguishable from noise, a significantly negative t means the
    score ranks outcomes in reverse.

    The score is ``P(UP) - P(DOWN)``, and IC is computed per session and averaged, never
    pooled across dates: pooling would measure cross-sectional scale differences between
    days rather than within-day ranking skill.
    """
    y_true = np.asarray(y_true)
    proba = np.asarray(proba, dtype=float)
    score = proba[:, 2] - proba[:, 0]
    metrics = {
        'accuracy': float(np.mean(np.argmax(proba, axis=1) == y_true)),
        'holdout_samples': int(len(y_true)),
        'holdout_dates': int(len(set(dates))),
    }

    by_date = {}
    for index, session_date in enumerate(dates):
        by_date.setdefault(session_date, []).append(index)
    daily_ic = []
    ic_by_date = {}
    for session_date, indices in by_date.items():
        ic = _spearman(score[indices], np.asarray(forward_returns)[indices])
        if ic is not None:
            daily_ic.append(ic)
            ic_by_date[session_date.isoformat()] = float(ic)

    if daily_ic:
        daily = np.asarray(daily_ic, dtype=float)
        metrics['rank_ic'] = float(daily.mean())
        metrics['rank_ic_dates'] = int(len(daily))
        metrics['per_date_ic'] = ic_by_date
        if len(daily) > 1 and daily.std(ddof=1) > 0:
            metrics['icir'] = float(daily.mean() / daily.std(ddof=1))
            metrics['rank_ic_tstat'] = float(
                daily.mean() / (daily.std(ddof=1) / np.sqrt(len(daily))))
    return metrics


def _fit_lightgbm_horizon(X_train_aligned, horizon, selected_feature_names):
    """Pure per-horizon fit: purged split, scaler, LightGBM, calibrator, metrics.

    No database or disk writes — the walk-forward harness (H2) calls this directly
    and persists fold artifacts itself (is_active=False). train_lightgbm_models maps
    the returned dict into its results and handles activation/registration. Behavior
    is identical to the inline code it replaces (pinned by the training tests).
    """
    split = _purged_holdout_split(X_train_aligned, horizon)
    holdout_frame = None
    holdout_start = None
    if split is None:
        train_frame = X_train_aligned
        holdout_status = 'unavailable_window_too_short'
    else:
        train_frame, holdout_frame, holdout_start = split
        holdout_status = 'purged_tail'

    X_train = train_frame[selected_feature_names].values
    y_train = train_frame['label'].map({'DOWN': 0, 'FLAT': 1, 'UP': 2}).values

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)

    lgb_params = {
        'objective': 'multiclass',
        'num_class': 3,
        'num_leaves': 15,
        'learning_rate': 0.05,
        'feature_fraction': 0.6,
        'bagging_fraction': 0.8,
        'bagging_freq': 5,
        'lambda_l1': 1.0,
        'lambda_l2': 1.0,
        'min_data_in_leaf': 50,
        'random_state': 42,
        'verbose': -1,
    }

    train_data = lgb.Dataset(X_train_scaled, label=y_train)
    model = lgb.train(lgb_params, train_data, num_boost_round=200)

    if hasattr(model, 'fit') and (hasattr(model, 'predict_proba') or hasattr(model, 'decision_function')):
        calibrator = CalibratedClassifierCV(model, method='sigmoid', cv=5)
        calibrator.fit(X_train_scaled, y_train)
        calibration_method = 'sigmoid'
    else:
        calibrator = IdentityCalibrator(model)
        calibration_method = 'identity'

    y_pred_proba = calibrator.predict_proba(X_train_scaled)
    y_pred = np.argmax(y_pred_proba, axis=1)
    train_accuracy = float(np.mean(y_pred == y_train))

    if holdout_frame is not None:
        X_holdout_scaled = scaler.transform(holdout_frame[selected_feature_names].values)
        y_holdout = holdout_frame['label'].map({'DOWN': 0, 'FLAT': 1, 'UP': 2}).values
        holdout_metrics = _holdout_metrics(
            y_holdout,
            calibrator.predict_proba(X_holdout_scaled),
            list(holdout_frame['date']),
            list(holdout_frame['fwd_return']),
        )
        accuracy = holdout_metrics['accuracy']
        evaluation_mode = 'purged_holdout'
    else:
        holdout_metrics = {}
        accuracy = train_accuracy
        evaluation_mode = 'in_sample'

    return {
        'model': model,
        'scaler': scaler,
        'calibrator': calibrator,
        'calibration_method': calibration_method,
        'train_accuracy': train_accuracy,
        'accuracy': float(accuracy),
        'evaluation_mode': evaluation_mode,
        'holdout_metrics': holdout_metrics,
        'holdout_start': holdout_start,
        'holdout_status': holdout_status,
        'lgb_params': lgb_params,
        'training_samples': len(X_train),
    }


@shared_task
def train_lightgbm_models(training_start_date=None, training_end_date=None, horizons=None, version_tag='', use_snapshot_pruning=False, universe_policy=None, pit_index_codes=None, activate=True, feature_set='v4'):
    """
    Train LightGBM models for 3, 7, 30-day horizons.
    Invoke manually or from an explicit operational workflow.

    ``activate=False`` trains and registers without switching the serving fleet:
    previously active artifacts and ModelVersions keep ``is_active=True``, the
    newly trained rows are written with ``is_active=False``, and
    ``_refresh_ensemble_weights`` is skipped — weights computed while a wrong
    artifact is still serving would encode that artifact's inflated accuracy
    (docs/how-to/retrain.md, "Ensemble weights").

    Two known traps, deliberately not handled here:
    - ``artifact_path`` records the absolute path on the training host; an
      artifact trained elsewhere does not resolve locally, and with the s3
      store backend a cold load pulls the files from MinIO
      (docs/how-to/retrain.md, "Artifact path portability").
    - ``(horizon_days, version)`` is unique, so retraining against the same
      cutoff date without a new ``version_tag`` overwrites the previous
      family instead of adding to it (docs/how-to/retrain.md, "Version tags").
    """
    default_horizons = [3, 7, 30]
    if horizons is None:
        selected_horizons = default_horizons
    else:
        selected_horizons = []
        for value in horizons:
            try:
                parsed = int(value)
            except (TypeError, ValueError):
                continue
            if parsed in default_horizons and parsed not in selected_horizons:
                selected_horizons.append(parsed)
        if not selected_horizons:
            selected_horizons = default_horizons

    if not LIGHTGBM_AVAILABLE:
        return {
            horizon: {
                'status': 'unavailable',
                'reason': 'lightgbm_not_installed',
                'training_samples': 0,
            }
            for horizon in selected_horizons
        }

    if training_end_date:
        try:
            training_end = date.fromisoformat(str(training_end_date))
        except ValueError:
            training_end = timezone.now().date() - timedelta(days=1)
    else:
        training_end = timezone.now().date() - timedelta(days=1)

    stock_floor = max(get_historical_data_floor(), STOCK_TRAINING_START)
    if training_start_date:
        try:
            training_start = max(date.fromisoformat(str(training_start_date)), stock_floor)
        except ValueError:
            training_start = stock_floor
    else:
        training_start = stock_floor

    normalized_version_tag = _normalize_version_tag(version_tag)
    if normalized_version_tag:
        print(f'Training LightGBM models from {training_start} to {training_end} with version tag {normalized_version_tag}')
    else:
        print(f'Training LightGBM models from {training_start} to {training_end}')

    # Create feature and label matrices
    missing_value_strategy = MISSING_VALUE_STRATEGY_NATIVE_NAN
    base_features, interaction_specs = resolve_stock_feature_set(feature_set)
    X_df = _create_feature_matrix(
        training_start,
        training_end,
        missing_value_strategy=missing_value_strategy,
        universe_policy=universe_policy,
        pit_index_codes=pit_index_codes,
        base_features=base_features,
        interaction_specs=interaction_specs,
    )
    feature_names = list(X_df.attrs.get('feature_names') or [col for col in X_df.columns if col not in ['date', 'asset_id']])
    # Say it at retrain time, which is the only moment it can still change anything.
    degenerate = degenerate_feature_columns(X_df[feature_names])
    if degenerate:
        print(
            f'Feature degeneracy: {len(degenerate)} of {len(feature_names)} training '
            'column(s) carry no ranking information: '
            + ', '.join(f'{name}({reason})' for name, reason in sorted(degenerate.items()))
        )
    else:
        print(f'Feature degeneracy: none of {len(feature_names)} training columns is constant.')

    results = {
        horizon: {
            'status': 'pending',
            'training_samples': 0,
            'feature_count': 0,
            'artifact_id': None,
            'model_version': None,
        }
        for horizon in selected_horizons
    }

    for horizon in selected_horizons:
        print(f'Training model for {horizon}-day horizon...')
        try:
            pruning_plan = _get_feature_pruning_plan(
                horizon,
                feature_names,
                use_snapshot_pruning=use_snapshot_pruning,
            )
            selected_feature_names = pruning_plan['kept_features']
            pruned_feature_names = pruning_plan['pruned_features']
            pruning_audit = pruning_plan['audit']

            label_records = _label_records_for_training(
                training_start, training_end, horizon,
                universe_policy=universe_policy, pit_index_codes=pit_index_codes,
            )
            if label_records:
                labels_df = pd.DataFrame([
                    {'date': key[0], 'asset_id': key[1],
                     'label': record[0], 'fwd_return': record[1]}
                    for key, record in label_records.items()
                ])
                X_train_aligned = X_df.merge(labels_df, on=['date', 'asset_id'], how='left')
            else:
                X_train_aligned = X_df.copy()
                X_train_aligned['label'] = None
                X_train_aligned['fwd_return'] = None
            X_train_aligned = X_train_aligned.dropna(subset=['label', 'fwd_return'])
            training_samples = len(X_train_aligned)
            results[horizon].update({
                'training_samples': training_samples,
                'feature_count': len(selected_feature_names),
                'pruned_feature_count': len(pruned_feature_names),
            })

            if training_samples < 100:
                print(f'Insufficient training data for {horizon}-day horizon (n={training_samples})')
                results[horizon].update({
                    'status': 'insufficient_data',
                    'reason': 'training_samples_below_threshold',
                })
                continue

            fit = _fit_lightgbm_horizon(X_train_aligned, horizon, selected_feature_names)
            model = fit['model']
            scaler = fit['scaler']
            calibrator = fit['calibrator']
            calibration_method = fit['calibration_method']
            lgb_params = fit['lgb_params']
            train_accuracy = fit['train_accuracy']
            accuracy = fit['accuracy']
            evaluation_mode = fit['evaluation_mode']
            holdout_metrics = fit['holdout_metrics']
            holdout_start = fit['holdout_start']
            results[horizon]['holdout_status'] = fit['holdout_status']
            results[horizon]['train_accuracy'] = train_accuracy
            results[horizon]['evaluation_mode'] = evaluation_mode
            results[horizon]['holdout_start'] = (
                holdout_start.isoformat() if holdout_start is not None else None)
            results[horizon]['metrics'] = {
                'accuracy': float(accuracy),
                'train_accuracy': train_accuracy,
                **holdout_metrics,
            }

            importance = model.feature_importance('gain')
            top_features = sorted(
                [(feature_name, float(importance_score)) for feature_name, importance_score in zip(selected_feature_names, importance)],
                key=lambda x: x[1],
                reverse=True
            )[:10]

            model_version = _build_lightgbm_model_version(horizon, training_end, normalized_version_tag)
            provenance = _model_provenance(training_start, training_end, selected_feature_names)
            artifact_metadata = {
                'engineered_feature_version': 'v3',
                'feature_set': feature_set,
                'calibration_method': calibration_method,
                MISSING_VALUE_STRATEGY_METADATA_KEY: missing_value_strategy,
                'interaction_features': [name for name in selected_feature_names if '_x_' in name],
                'pruned_features': pruned_feature_names,
                'pruning': pruning_audit,
                'feature_schema_size': len(selected_feature_names),
                'feature_schema': {
                    'names': list(selected_feature_names),
                    'dtype': 'float64',
                    'schema_version': 1,
                },
                'effective_universe_policy': universe_policy or 'default',
                'pit_index_codes': list(pit_index_codes) if pit_index_codes else list(DEFAULT_PIT_INDEX_CODES),
                'universe_version': 'v1',
                'pit_benchmark_code': pit_benchmark_code_for(pit_index_codes, policy=universe_policy),
                'version_tag': normalized_version_tag,
                'lgb_params': dict(lgb_params),
                **provenance,
            }
            artifacts = {
                'model': model,
                'scaler': scaler,
                'calibrator': calibrator,
                'feature_names': selected_feature_names,
            }
            _save_model_artifacts(
                model_dict=artifacts,
                horizon_days=horizon,
                version=model_version,
                extra_metadata={
                    'training_window_start': training_start.isoformat(),
                    'training_window_end': training_end.isoformat(),
                    MISSING_VALUE_STRATEGY_METADATA_KEY: missing_value_strategy,
                    'version_tag': normalized_version_tag,
                    'lgb_params': dict(lgb_params),
                    'pruning': pruning_audit,
                    'evaluation_mode': evaluation_mode,
                    'holdout_start': (holdout_start.isoformat()
                                      if holdout_start is not None else None),
                    'purge_sessions': horizon,
                    **provenance,
                },
            )

            if activate:
                LightGBMModelArtifact.objects.filter(
                    horizon_days=horizon,
                    is_active=True,
                ).exclude(version=model_version).update(is_active=False)

            artifact_defaults = {
                'status': LightGBMModelArtifact.Status.READY,
                'artifact_path': _get_model_relative_path(horizon, model_version),
                'metrics_json': {
                    'accuracy': float(accuracy),
                    'train_accuracy': train_accuracy,
                    'training_samples': fit['training_samples'],
                    'feature_count': len(selected_feature_names),
                    'evaluation_mode': evaluation_mode,
                    'holdout_start': (holdout_start.isoformat()
                                      if holdout_start is not None else None),
                    'purge_sessions': horizon,
                    **holdout_metrics,
                },
                'feature_names': selected_feature_names,
                'training_window_start': training_start,
                'training_window_end': training_end,
                'trained_at': timezone.now(),
                'is_active': activate,
                'feature_importance': dict(top_features),
                'metadata': artifact_metadata,
            }
            artifact, _ = LightGBMModelArtifact.objects.update_or_create(
                horizon_days=horizon,
                version=model_version,
                defaults=artifact_defaults,
            )

            FeatureImportanceSnapshot.objects.filter(model_artifact=artifact).delete()
            _store_feature_importance_snapshots(artifact, selected_feature_names, importance)
            model_version_row = _register_lightgbm_model_version(
                horizon_days=horizon,
                model_version=model_version,
                training_start=training_start,
                training_end=training_end,
                metrics={
                    'accuracy': float(accuracy),
                    # test_accuracy is the explicit alias the activation guard and the
                    # cross-arm comparisons look for; accuracy already holds the holdout
                    # number, and train_accuracy is deliberately NOT in ACCURACY_KEYS so
                    # the honest gap stays visible without tripping the bound.
                    'test_accuracy': float(accuracy),
                    'train_accuracy': train_accuracy,
                    'training_samples': fit['training_samples'],
                    'feature_count': len(selected_feature_names),
                    'evaluation_mode': evaluation_mode,
                    'holdout_start': (holdout_start.isoformat()
                                      if holdout_start is not None else None),
                    'purge_sessions': horizon,
                    **holdout_metrics,
                },
                feature_names=selected_feature_names,
                metadata={
                    'artifact_id': artifact.id,
                    **artifact_metadata,
                    'top_features': dict(top_features),
                },
                activate=activate,
            )

            results[horizon].update({
                'status': 'success',
                'accuracy': float(accuracy),
                'artifact_id': artifact.id,
                'model_version': model_version_row.version,
            })
            print(f'Trained {horizon}-day model: accuracy={accuracy:.4f}')
        except Exception as exc:
            results[horizon].update({
                'status': 'failed',
                'reason': str(exc),
            })
            print(f'Failed to train {horizon}-day model: {exc}')

    if activate:
        _refresh_ensemble_weights(training_end, results)

    return results


# ============================================================================
# LightGBM Inference
# ============================================================================

def _predict_with_lightgbm(asset_id, target_date, horizon_days, cache=None):
    """Generate a single LightGBM prediction for an asset on a date."""
    # Load active model
    model_cache_key = _runtime_cache_key('active_model_artifact', int(horizon_days))
    if cache is not None and model_cache_key in cache:
        model_artifact = cache[model_cache_key]
    else:
        model_artifact = LightGBMModelArtifact.objects.filter(
            horizon_days=horizon_days,
            is_active=True,
            status=LightGBMModelArtifact.Status.READY,
        ).order_by('-trained_at').first()
        if cache is not None:
            cache[model_cache_key] = model_artifact

    if not model_artifact:
        return None

    # Load artifacts from disk
    artifact_cache_key = _runtime_cache_key('loaded_model_artifacts', int(horizon_days), str(model_artifact.version))
    if cache is not None and artifact_cache_key in cache:
        artifacts = cache[artifact_cache_key]
    else:
        artifacts = _load_model_artifacts(horizon_days, model_artifact.version)
        if cache is not None:
            cache[artifact_cache_key] = artifacts
    if not artifacts:
        return None

    # Extract features
    missing_value_strategy = _resolve_missing_value_strategy(model_artifact, artifacts)
    features_dict = _extract_features_for_asset(
        asset_id,
        target_date,
        missing_value_strategy=missing_value_strategy,
        cache=cache,
    )
    feature_names = artifacts['metadata']['feature_names']
    X = np.asarray(
        [
            _resolve_prediction_feature_value(
                features_dict,
                name,
                missing_value_strategy=missing_value_strategy,
            )
            for name in feature_names
        ],
        dtype=np.float64,
    ).reshape(1, -1)

    # Scale
    X_scaled = artifacts['scaler'].transform(X)

    # Predict
    prediction_result = _predict_lightgbm_probabilities_for_scaled_matrix(artifacts, X_scaled)
    raw_probs = prediction_result['raw_probabilities'][0]
    calibrated_probs = prediction_result['calibrated_probabilities'][0]

    down_prob, flat_prob, up_prob = calibrated_probs
    confidence = max(calibrated_probs)
    label_idx = np.argmax(calibrated_probs)
    predicted_label = ['DOWN', 'FLAT', 'UP'][label_idx]
    trade_decision = estimate_trade_decision(
        asset_id=asset_id,
        as_of=target_date,
        horizon_days=horizon_days,
        up_probability=Decimal(str(up_prob)),
        predicted_label=predicted_label,
        cache=cache,
    )

    return {
        'up_probability': Decimal(str(up_prob)),
        'flat_probability': Decimal(str(flat_prob)),
        'down_probability': Decimal(str(down_prob)),
        'confidence': Decimal(str(confidence)),
        'predicted_label': predicted_label,
        'target_price': trade_decision['target_price'],
        'stop_loss_price': trade_decision['stop_loss_price'],
        'risk_reward_ratio': trade_decision['risk_reward_ratio'],
        'trade_score': trade_decision['trade_score'],
        'suggested': trade_decision['suggested'],
        'feature_snapshot': _sanitize_feature_snapshot(features_dict),
        'raw_scores': {'down': float(raw_probs[0]), 'flat': float(raw_probs[1]), 'up': float(raw_probs[2])},
        'calibrated_scores': {'down': float(down_prob), 'flat': float(flat_prob), 'up': float(up_prob)},
        'model_artifact': model_artifact,
        'metadata': {
            'source': 'phase14_lightgbm_prediction',
            'trade_decision_engine': 'v1',
            MISSING_VALUE_STRATEGY_METADATA_KEY: missing_value_strategy,
        },
    }


# Budget override for the same reason as generate_predictions_for_date: the 60s
# global soft limit truncated the universe sweep.
@shared_task(soft_time_limit=3600, time_limit=3900)
def generate_lightgbm_predictions_for_date(target_date=None, horizons=None):
    """Generate LightGBM predictions for all assets on a given date."""
    if target_date:
        try:
            as_of = date.fromisoformat(str(target_date))
        except ValueError:
            as_of = timezone.now().date()
    else:
        as_of = timezone.now().date()

    horizons = horizons or [3, 7, 30]
    processed = 0
    runtime_cache = {}

    for asset in effective_universe_tradeable_assets(as_of, context=f'LightGBM daily prediction for {as_of}'):
        for horizon in horizons:
            pred = _predict_with_lightgbm(asset.id, as_of, horizon, cache=runtime_cache)

            if pred is None:
                continue

            LightGBMPrediction.objects.update_or_create(
                asset=asset,
                date=as_of,
                horizon_days=horizon,
                model_artifact=pred['model_artifact'],
                defaults={
                    'up_probability': pred['up_probability'],
                    'flat_probability': pred['flat_probability'],
                    'down_probability': pred['down_probability'],
                    'confidence': pred['confidence'],
                    'predicted_label': pred['predicted_label'],
                    'target_price': pred['target_price'],
                    'stop_loss_price': pred['stop_loss_price'],
                    'risk_reward_ratio': pred['risk_reward_ratio'],
                    'trade_score': pred['trade_score'],
                    'suggested': pred['suggested'],
                    'feature_snapshot': pred['feature_snapshot'],
                    'raw_scores': pred['raw_scores'],
                    'calibrated_scores': pred['calibrated_scores'],
                    'metadata': pred['metadata'],
                },
            )
            processed += 1

    if processed:
        # The payload cache key is the factor date, which does not change when the
        # day's prediction rows land, so a prewarm on a fixed clock later races
        # this sweep. Chaining here means the first dashboard request of the day
        # reads a payload built from the day's stored predictions.
        from apps.analytics.tasks import prewarm_dashboard_stocks_cache

        prewarm_dashboard_stocks_cache.delay()

    return f'LightGBM predictions generated for {processed} asset-horizon pairs on {as_of}'


@shared_task
def generate_lightgbm_prediction_for_asset(asset_id, target_date=None, horizons=None):
    """Generate LightGBM predictions for a single asset."""
    if target_date:
        try:
            as_of = date.fromisoformat(str(target_date))
        except ValueError:
            as_of = timezone.now().date()
    else:
        as_of = timezone.now().date()

    horizons = horizons or [3, 7, 30]
    processed = 0
    runtime_cache = {}

    try:
        asset = Asset.objects.get(id=asset_id)
    except Asset.DoesNotExist:
        return f'Asset not found: {asset_id}'

    for horizon in horizons:
        pred = _predict_with_lightgbm(asset_id, as_of, horizon, cache=runtime_cache)

        if pred is None:
            continue

        LightGBMPrediction.objects.update_or_create(
            asset=asset,
            date=as_of,
            horizon_days=horizon,
            model_artifact=pred['model_artifact'],
            defaults={
                'up_probability': pred['up_probability'],
                'flat_probability': pred['flat_probability'],
                'down_probability': pred['down_probability'],
                'confidence': pred['confidence'],
                'predicted_label': pred['predicted_label'],
                'target_price': pred['target_price'],
                'stop_loss_price': pred['stop_loss_price'],
                'risk_reward_ratio': pred['risk_reward_ratio'],
                'trade_score': pred['trade_score'],
                'suggested': pred['suggested'],
                'feature_snapshot': pred['feature_snapshot'],
                'raw_scores': pred['raw_scores'],
                'calibrated_scores': pred['calibrated_scores'],
                'metadata': pred['metadata'],
            },
        )
        processed += 1

    return f'LightGBM predictions generated for asset {asset.symbol}, {processed} horizons, date {as_of}'
