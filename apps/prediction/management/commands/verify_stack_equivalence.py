"""Stack-equivalence verification harness for the Python 3.15 migration.

The migration replaces the runtime and every numerical dependency at once (torch, numpy,
pandas, LightGBM, scikit-learn, TA-Lib, Django). Unit tests can prove the repository's own
code still runs; they cannot prove the serving fleet produces the same numbers. This command
produces a stack fingerprint plus the serving fleet's outputs on fixed inputs, so the old venv
and the new venv can each emit one JSON report and ``--compare`` can decide equivalence.

Design constraints carried from the plan:

* **Read-only.** Every ORM read (and any read path inside serving helpers that might write)
  runs inside ``apps.backtest.decision_replay.run_in_rolled_back_transaction``. The command
  never appends to an evidence ledger, never writes a pre-registration, never uploads to the
  artifact store, and never activates a model.
* **Fleet pinning.** The active/READY serving fleet is asserted against the version strings
  measured before the campaign. If the registry's active set drifts, the run fails loudly
  (exit 3) instead of silently measuring a different fleet.
* **Predeclared tolerances.** The constants below are copied from the approved plan's
  tolerance table and are part of the evidence: changing them after a run is moving the
  goalposts and must be a new owner decision.
* **A check that cannot fail is worse than none.** The comparator is pure and the command
  carries ``--self-test``, which injects the exact failures the comparison exists to catch
  (perturbed probabilities, NaN-mask drift, artifact byte changes, label/top-K changes and
  missing keys). No database or GPU is touched by ``--self-test`` or by the unit tests.

Exit codes: ``0`` equivalent / report generated, ``2`` tolerance drift (compare mode),
``3`` load failure or malformed report.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import sys
from datetime import date, datetime, timezone

from django.core.management.base import BaseCommand, CommandError

# ---------------------------------------------------------------------------
# Fleet identity (measured 2026-12-26; verified read-only at runtime)
# ---------------------------------------------------------------------------

FLEET_STOCK_LIGHTGBM = {
    3: 'lgb-3d-2026-11-09',
    7: 'lgb-7d-2026-11-09',
    30: 'lgb-30d-2026-11-09',
}
FLEET_STOCK_LSTM = 'lstm-2026-11-03-adj-fix'
FLEET_ETF_LIGHTGBM = 'etf-lgb-20d-lambdarank-2026-10-08'
FLEET_ETF_LSTM = 'etf-lstm-2026-09-29-adj-fix'
FLEET_ENSEMBLE = 'ensemble-2026-11-09'
FLEET_ETF_ENSEMBLE = 'etf-ensemble-2026-11-06-adj-fix'

#: Last complete trading session before the migration kicked off (2026-12-26 is Saturday).
#: OHLCV, ETFFeatureSnapshot and LightGBMPrediction all have data through this date.
FIXED_AS_OF = date(2026, 12, 25)
ENSEMBLE_WEIGHT_SNAPSHOT_DATE = date(2026, 11, 9)

#: 20 stocks from the executable point-in-time universe on FIXED_AS_OF. GEM (300/301) and
#: STAR (688) are disabled by the default universe policy for every serving consumer
#: (apps/markets/universe_policy.py), so a stock LSTM sequence cannot exist for them; the
#: panel spans SH main (600/601/603) and SZ main/SME (000/002/003) boards instead.
STOCK_PANEL = (
    '601236', '601808', '600256', '603290', '600637',
    '603077', '601966', '600884', '603000', '600563',
    '000050', '000155', '000537', '000629', '000983',
    '000009', '002508', '003035', '002409', '002841',
)

ETF_MOMENTUM_LOOKBACK = 60

REPORT_FORMAT = 'stack-equivalence-v1'

# ---------------------------------------------------------------------------
# Predeclared tolerances (approved plan, 2026-12-26). Do not edit after a run.
# ---------------------------------------------------------------------------

# T0 loading: zero tolerance (any load failure exits 3 before comparison).
TOL_T0_LOAD = 0.0
# T1 stock LightGBM: raw/calibrated probability max abs <= 1e-9; labels 100%;
# model_to_string() verbatim equal (hard criterion).
TOL_STOCK_LGB_PROB = 1e-9
# T1 stock LSTM: CPU probability <= 1e-5; labels 100%; state_dict bit-equal.
TOL_STOCK_LSTM_PROB = 1e-5
# T1 ETF LightGBM (lambdarank score is a percentile/margin, not a probability):
# score <= 1e-6; per-day cross-section Spearman >= 0.999; top-K set equal.
TOL_ETF_LGB_SCORE = 1e-6
MIN_ETF_LGB_DAILY_SPEARMAN = 0.999
# T1 / CUDA ETF LSTM: CPU score <= 1e-5; rank/top-K equal.
TOL_ETF_LSTM_SCORE = 1e-5
# CUDA-vs-CPU within the candidate stack. Revised 1e-4 -> 1e-3 by owner decision
# (2026-12-26, gate #1) after the first campaign run: cuDNN TF32 is on by default and
# makes the SAME stack differ by 7.85e-4 on both the old and the new stack (cross-stack
# CUDA-vs-CUDA is 5.96e-8; with allow_tf32 off the within-stack gap is 1.6e-6). The
# check's purpose is a within-stack consistency floor, not a cross-stack drift bound,
# so the tolerance sits above the measured TF32 baseline.
TOL_ETF_LSTM_CUDA_VS_CPU = 1e-3
# TA-Lib: NaN mask bitwise equality is a hard criterion; price-like <= 1e-9,
# oscillators/bands <= 1e-8.
TOL_TALIB_PRICE_LIKE = 1e-9
TOL_TALIB_OSCILLATOR = 1e-8
# T2 serving: probabilities/features <= 1e-6; labels/top-K 100%.
TOL_T2_SERVING_PROB = 1e-6
TOL_T2_SERVING_FEATURE = 1e-6
# T2 decision-level (predeclared; the campaign command records the fixed-as-of serving
# layers only, so these constants exist for the companion decision-level comparison).
TOL_T2_DECISION_ETF_MEAN_RANK_IC = 0.005
NW_T_STAT_FLOOR = 2.0
TOL_T2_DECISION_STOCK_ACCURACY = 0.005  # 0.5pp
TOL_T2_DECISION_STOCK_CLASS_PROB_MEAN = 1e-3

# Deterministic synthetic inputs for Tier 1.
TIER1_SEED = 20261226
TIER1_STOCK_LGB_SAMPLES = 64
TIER1_STOCK_LSTM_SAMPLES = 8
TIER1_ETF_LGB_DATES = ('2030-01-01', '2030-01-02', '2030-01-03')
TIER1_ETF_LGB_ETFS = 40
TIER1_ETF_LGB_TOP_K = 3
TIER1_TALIB_ASSETS = 10
TIER1_TALIB_BARS = 250

PACKAGE_NAMES = (
    'lightgbm', 'torch', 'numpy', 'pandas', 'scikit-learn', 'TA-Lib', 'django',
)


class StackLoadError(RuntimeError):
    """A required artifact or model could not be loaded; the run is a NO-GO (exit 3)."""


class FleetDriftError(StackLoadError):
    """The active/READY registry no longer matches the pinned serving fleet."""


# ---------------------------------------------------------------------------
# Pure encoding / comparison helpers (no Django, no DB, no ML libraries)
# ---------------------------------------------------------------------------


def _pack_nan_mask(values):
    """Bit-pack NaN positions (None values) into hex, MSB-first, for exact comparison."""
    bits = bytearray((len(values) + 7) // 8)
    for index, value in enumerate(values):
        if value is None:
            bits[index // 8] |= 0x80 >> (index % 8)
    return bits.hex()


def encode_array(values):
    """Encode a numeric sequence as JSON-safe values plus an exact NaN mask.

    Infinity is rejected: TA-Lib and probability outputs are finite or NaN, and silently
    coercing an infinity into ``None`` would make two different failures compare equal.
    """
    cleaned = []
    for value in values:
        if value is None:
            cleaned.append(None)
            continue
        number = float(value)
        if math.isnan(number):
            cleaned.append(None)
        elif math.isinf(number):
            raise ValueError('non-finite infinity in equivalence output')
        else:
            cleaned.append(number)
    return {'n': len(cleaned), 'values': cleaned, 'nan_mask': _pack_nan_mask(cleaned)}


def _decode_encoded(value, path):
    """Validate an encoded array's shape and mask consistency; return its values list."""
    if not isinstance(value, dict):
        raise _StructuralError(f'{path}: expected encoded array object')
    for key in ('n', 'values', 'nan_mask'):
        if key not in value:
            raise _StructuralError(f'{path}: missing key {key}')
    values = value['values']
    if not isinstance(values, list) or len(values) != value['n']:
        raise _StructuralError(f'{path}: values length does not match n')
    expected_mask = _pack_nan_mask(values)
    if value['nan_mask'] != expected_mask:
        raise _StructuralError(f'{path}: nan_mask does not match values')
    for item in values:
        if item is not None and not isinstance(item, (int, float)):
            raise _StructuralError(f'{path}: non-numeric value {item!r}')
    return values


class _StructuralError(Exception):
    """Malformed report or missing key: comparison cannot proceed (exit 3)."""


def _require(obj, *path):
    current = obj
    prefix = []
    for key in path:
        prefix.append(str(key))
        if not isinstance(current, dict) or key not in current:
            raise _StructuralError('missing key: ' + '.'.join(prefix))
        current = current[key]
    return current


def _average_ranks(values):
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2.0 + 1.0
        for cursor in range(position, end + 1):
            ranks[order[cursor]] = average
        position = end + 1
    return ranks


def spearman_correlation(left, right):
    """Spearman rank correlation over paired values; ``None`` with <3 pairs or zero spread."""
    pairs = [(a, b) for a, b in zip(left, right) if a is not None and b is not None]
    if len(pairs) < 3:
        return None
    xs = [float(pair[0]) for pair in pairs]
    ys = [float(pair[1]) for pair in pairs]
    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    mean_x = sum(rx) / len(rx)
    mean_y = sum(ry) / len(ry)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(rx, ry))
    spread_x = sum((x - mean_x) ** 2 for x in rx) ** 0.5
    spread_y = sum((y - mean_y) ** 2 for y in ry) ** 0.5
    if spread_x == 0.0 or spread_y == 0.0:
        return None
    return numerator / (spread_x * spread_y)


def _compare_encoded_arrays(result, layer, name, old_enc, new_enc, tolerance):
    """Compare two encoded arrays: exact NaN mask, then finite max abs difference."""
    records = result['checks']

    def add(check_name, passed, *, tol=None, max_abs_diff=None, detail=None):
        records.append({
            'layer': layer,
            'name': check_name,
            'passed': bool(passed),
            'tolerance': tol,
            'max_abs_diff': max_abs_diff,
            'detail': detail,
        })

    old_values = _decode_encoded(old_enc, f'old.{name}')
    new_values = _decode_encoded(new_enc, f'new.{name}')
    old_n = old_enc['n']
    new_n = new_enc['n']
    mask_equal = old_enc['nan_mask'] == new_enc['nan_mask'] and old_n == new_n
    mask_detail = None
    if not mask_equal:
        if old_n != new_n:
            mask_detail = f'length mismatch old={old_n} new={new_n}'
        else:
            first = None
            for index in range(old_n):
                if (old_values[index] is None) != (new_values[index] is None):
                    first = index
                    break
            mask_detail = f'first differing NaN-mask index: {first}'
        # Hard criterion: a warmup-window or missingness change is never a numeric tolerance.
    add(f'{name}.nan_mask', mask_equal, detail=mask_detail)
    if old_n != new_n:
        add(f'{name}.max_abs_diff', False, tol=tolerance, max_abs_diff=None,
            detail='length mismatch')
        return None
    max_diff = 0.0
    mismatched_presence = 0
    for old_value, new_value in zip(old_values, new_values):
        if old_value is None and new_value is None:
            continue
        if old_value is None or new_value is None:
            mismatched_presence += 1
            continue
        diff = abs(old_value - new_value)
        if diff > max_diff:
            max_diff = diff
    if mismatched_presence:
        # Only reachable when the mask check already failed; do not hide a numeric failure.
        add(f'{name}.max_abs_diff', False, tol=tolerance, max_abs_diff=None,
            detail=f'{mismatched_presence} position(s) have a value on only one stack')
        return max_diff
    if not mask_equal:
        # Mask drift is already recorded; the numeric comparison still reports the finite range.
        add(f'{name}.max_abs_diff', False, tol=tolerance, max_abs_diff=max_diff,
            detail='NaN mask differs; numeric comparison is not admissible')
        return max_diff
    add(f'{name}.max_abs_diff', max_diff <= tolerance, tol=tolerance, max_abs_diff=max_diff)
    return max_diff


def _check_exact(result, layer, name, old_value, new_value, detail=None):
    passed = old_value == new_value
    result['checks'].append({
        'layer': layer,
        'name': name,
        'passed': passed,
        'tolerance': None,
        'max_abs_diff': None,
        'detail': detail if passed else (detail or f'old={old_value!r} new={new_value!r}')[:500],
    })


def _check_max_abs(result, layer, name, old_value, new_value, tolerance, detail=None):
    if old_value is None or new_value is None:
        passed = old_value is None and new_value is None
        diff = None
    else:
        diff = abs(float(old_value) - float(new_value))
        passed = diff <= tolerance
    result['checks'].append({
        'layer': layer,
        'name': name,
        'passed': passed,
        'tolerance': tolerance,
        'max_abs_diff': diff,
        'detail': detail,
    })


def _compare_map_max_abs(result, layer, name, old_map, new_map, tolerance):
    """Compare two flat ``{key: number|None}`` maps; missing keys are structural errors."""
    if not isinstance(old_map, dict) or not isinstance(new_map, dict):
        raise _StructuralError(f'{name}: expected mapping')
    old_keys = set(old_map)
    new_keys = set(new_map)
    if old_keys != new_keys:
        missing = sorted(old_keys - new_keys)[:5]
        extra = sorted(new_keys - old_keys)[:5]
        result['checks'].append({
            'layer': layer, 'name': f'{name}.key_set', 'passed': False, 'tolerance': None,
            'max_abs_diff': None,
            'detail': f'missing={missing} extra={extra}',
        })
        return None
    max_diff = 0.0
    presence_mismatch = 0
    worst_key = None
    for key in sorted(old_keys):
        old_value = old_map[key]
        new_value = new_map[key]
        if old_value is None and new_value is None:
            continue
        if old_value is None or new_value is None:
            presence_mismatch += 1
            continue
        diff = abs(float(old_value) - float(new_value))
        if diff > max_diff:
            max_diff = diff
            worst_key = key
    if presence_mismatch:
        result['checks'].append({
            'layer': layer, 'name': f'{name}.values', 'passed': False, 'tolerance': tolerance,
            'max_abs_diff': None,
            'detail': f'{presence_mismatch} key(s) present on only one stack',
        })
        return None
    result['checks'].append({
        'layer': layer, 'name': f'{name}.values', 'passed': max_diff <= tolerance,
        'tolerance': tolerance, 'max_abs_diff': max_diff,
        'detail': None if worst_key is None else f'worst key={worst_key}',
    })
    return max_diff


def _compare_score_blocks(result, layer, name, old_block, new_block, tolerance,
                          spearman_floor=MIN_ETF_LGB_DAILY_SPEARMAN):
    """Compare an ETF score block: key set, scores, ranking Spearman, top-K set."""
    old_scores = _require(old_block, 'scores')
    new_scores = _require(new_block, 'scores')
    _compare_map_max_abs(result, layer, f'{name}.scores', old_scores, new_scores, tolerance)
    old_ranking = _require(old_block, 'ranking')
    new_ranking = _require(new_block, 'ranking')
    if not isinstance(old_ranking, list) or not isinstance(new_ranking, list):
        raise _StructuralError(f'{name}.ranking: expected list')
    _check_exact(result, layer, f'{name}.ranking_codes', sorted(old_ranking), sorted(new_ranking))
    # Rank correlation over common codes: compute ranks from the stored ordering so a tie
    # inside the score frame cannot hide a reordering.
    old_rank = {code: index for index, code in enumerate(old_ranking)}
    new_rank = {code: index for index, code in enumerate(new_ranking)}
    common = sorted(set(old_rank) & set(new_rank))
    if old_ranking == new_ranking:
        rho = 1.0
    else:
        rho = spearman_correlation(
            [-old_rank[code] for code in common],
            [-new_rank[code] for code in common],
        )
    passed = rho is not None and rho >= spearman_floor
    result['checks'].append({
        'layer': layer, 'name': f'{name}.ranking_spearman', 'passed': passed,
        'tolerance': spearman_floor, 'max_abs_diff': None,
        'detail': f'spearman={rho}',
    })
    old_top = _require(old_block, 'top_k')
    new_top = _require(new_block, 'top_k')
    if not isinstance(old_top, list) or not isinstance(new_top, list):
        raise _StructuralError(f'{name}.top_k: expected list')
    _check_exact(result, layer, f'{name}.top_k_sets', sorted(old_top), sorted(new_top))
    _check_exact(result, layer, f'{name}.k', _require(old_block, 'k'), _require(new_block, 'k'))


# ---------------------------------------------------------------------------
# Comparator (pure: two report dicts in, one decision dict out)
# ---------------------------------------------------------------------------


def compare_reports(old, new):
    """Compare two stack reports. Pure, deterministic and tolerant of malformed input.

    Returns ``{'equivalent', 'checks', 'drift', 'errors', 'not_evaluated'}``. Missing keys
    become ``errors`` (exit 3); tolerance, NaN-mask, label, top-K and digest mismatches become
    failed checks and therefore ``drift`` (exit 2).
    """
    result = {
        'equivalent': False,
        'checks': [],
        'drift': [],
        'errors': [],
        'not_evaluated': [],
    }

    def run_check(name, operation):
        try:
            operation()
        except _StructuralError as exc:
            result['errors'].append(f'{name}: {exc}')
        except Exception as exc:  # noqa: BLE001 - comparator must report, never crash
            result['errors'].append(f'{name}: unexpected {type(exc).__name__}: {exc}')

    # --- structure + stack fingerprint + integrity -------------------------
    def check_stack():
        for label, report in (('old', old), ('new', new)):
            _require(report, 'format')
            if report['format'] != REPORT_FORMAT:
                raise _StructuralError(
                    f'{label}: unsupported format {report["format"]!r}, expected {REPORT_FORMAT!r}'
                )
            for key in ('stack', 'tier0_load', 'tier1_numeric', 'tier2_serving', 'integrity'):
                _require(report, key)
        old_manifest = _require(old, 'stack', 'artifact_sha256')
        new_manifest = _require(new, 'stack', 'artifact_sha256')
        _check_exact(result, 'stack', 'stack.artifact_sha256', old_manifest, new_manifest)
        for label, report in (('old', old), ('new', new)):
            torch_info = _require(report, 'stack', 'torch')
            cuda_ok = _require(torch_info, 'cuda_available') is True
            result['checks'].append({
                'layer': 'stack',
                'name': f'stack.{label}.cuda_available',
                'passed': cuda_ok,
                'tolerance': None,
                'max_abs_diff': None,
                'detail': f"device={torch_info.get('device_name')} cap={torch_info.get('compute_capability')}",
            })
        old_torch = _require(old, 'stack', 'torch')
        new_torch = _require(new, 'stack', 'torch')
        _check_exact(
            result, 'stack', 'stack.cuda_device',
            [old_torch.get('device_name'), old_torch.get('compute_capability')],
            [new_torch.get('device_name'), new_torch.get('compute_capability')],
        )
        for label, report in (('old', old), ('new', new)):
            integrity = _require(report, 'integrity')
            _check_exact(result, 'integrity', f'integrity.{label}.unchanged',
                         True, _require(integrity, 'unchanged'))
            before = _require(integrity, 'sha256_before')
            after = _require(integrity, 'sha256_after')
            _check_exact(result, 'integrity', f'integrity.{label}.sha256_before_vs_after',
                         before, after)
            _check_exact(result, 'integrity', f'integrity.{label}.sha256_vs_stack',
                         before, _require(report, 'stack', 'artifact_sha256'))
            _check_exact(result, 'integrity', f'integrity.{label}.registry_unchanged',
                         True, _require(integrity, 'registry_unchanged'))
        _check_exact(
            result, 'integrity', 'integrity.registry_fingerprint_before',
            _require(old, 'integrity', 'registry_fingerprint_before'),
            _require(new, 'integrity', 'registry_fingerprint_before'),
        )
        _check_exact(
            result, 'integrity', 'integrity.registry_fingerprint_after',
            _require(old, 'integrity', 'registry_fingerprint_after'),
            _require(new, 'integrity', 'registry_fingerprint_after'),
        )

    run_check('stack', check_stack)

    # --- Tier 0 loading -----------------------------------------------------
    def check_tier0():
        old_t0 = _require(old, 'tier0_load')
        new_t0 = _require(new, 'tier0_load')
        _check_exact(
            result, 'tier0', 'tier0.registry',
            _require(old_t0, 'registry', 'actual_versions'),
            _require(new_t0, 'registry', 'actual_versions'),
        )
        for label, tier in (('old', old_t0), ('new', new_t0)):
            _check_exact(result, 'tier0', f'tier0.{label}.registry_check',
                         'ok', _require(tier, 'registry', 'active_check'))
        # Stock LightGBM structural fields.
        for horizon in ('3', '7', '30'):
            old_entry = _require(old_t0, 'stock_lgb', horizon)
            new_entry = _require(new_t0, 'stock_lgb', horizon)
            fields = (
                'version', 'status', 'feature_names', 'feature_count', 'horizon_days',
                'missing_value_strategy', 'booster_class', 'scaler_class', 'calibrator_class',
                'booster_num_feature', 'model_string_sha256', 'metadata_version',
            )
            mismatches = [
                field for field in fields
                if _require(old_entry, field) != _require(new_entry, field)
            ]
            result['checks'].append({
                'layer': 'tier0', 'name': f'tier0.stock_lgb.{horizon}', 'passed': not mismatches,
                'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
                'detail': None if not mismatches else f'mismatched fields: {mismatches}',
            })
            _check_exact(result, 'tier0', f'tier0.stock_lgb.{horizon}.status',
                         'ok', _require(new_entry, 'status'))
        # Stock LSTM.
        old_lstm = _require(old_t0, 'stock_lstm')
        new_lstm = _require(new_t0, 'stock_lstm')
        fields = ('version', 'status')
        mismatches = [field for field in fields if old_lstm.get(field) != new_lstm.get(field)]
        result['checks'].append({
            'layer': 'tier0', 'name': 'tier0.stock_lstm', 'passed': not mismatches,
            'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
            'detail': None if not mismatches else f'mismatched fields: {mismatches}',
        })
        for horizon in ('3', '7', '30'):
            old_h = _require(old_lstm, 'horizons', horizon)
            new_h = _require(new_lstm, 'horizons', horizon)
            fields = (
                'feature_names', 'feature_count', 'sequence_length', 'hidden_size',
                'num_layers', 'dropout', 'missing_value_strategy', 'state_dict_digest',
                'state_dict_tensors', 'scaler_mean_sha256', 'scaler_scale_sha256',
            )
            mismatches = [
                field for field in fields
                if _require(old_h, field) != _require(new_h, field)
            ]
            result['checks'].append({
                'layer': 'tier0', 'name': f'tier0.stock_lstm.{horizon}.structure',
                'passed': not mismatches, 'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
                'detail': None if not mismatches else f'mismatched fields: {mismatches}',
            })
        # ETF LightGBM.
        old_etf_lgb = _require(old_t0, 'etf_lgb')
        new_etf_lgb = _require(new_t0, 'etf_lgb')
        fields = ('version', 'status', 'feature_names', 'objective', 'horizon_days', 'booster_class')
        mismatches = [f for f in fields if _require(old_etf_lgb, f) != _require(new_etf_lgb, f)]
        result['checks'].append({
            'layer': 'tier0', 'name': 'tier0.etf_lgb', 'passed': not mismatches,
            'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
            'detail': None if not mismatches else f'mismatched fields: {mismatches}',
        })
        # ETF LSTM.
        old_etf_lstm = _require(old_t0, 'etf_lstm')
        new_etf_lstm = _require(new_t0, 'etf_lstm')
        fields = (
            'version', 'status', 'feature_names', 'base_feature_names', 'sequence_length',
            'hidden_size', 'num_layers', 'dropout', 'horizon_days', 'loss_mode',
            'state_dict_digest', 'state_dict_tensors',
        )
        mismatches = [f for f in fields if _require(old_etf_lstm, f) != _require(new_etf_lstm, f)]
        result['checks'].append({
            'layer': 'tier0', 'name': 'tier0.etf_lstm', 'passed': not mismatches,
            'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
            'detail': None if not mismatches else f'mismatched fields: {mismatches}',
        })
        # Ensemble + latest.json.
        old_ensemble = _require(old_t0, 'ensemble')
        new_ensemble = _require(new_t0, 'ensemble')
        fields = ('version', 'status', 'snapshot_date', 'metadata_weights')
        mismatches = [f for f in fields if _require(old_ensemble, f) != _require(new_ensemble, f)]
        result['checks'].append({
            'layer': 'tier0', 'name': 'tier0.ensemble', 'passed': not mismatches,
            'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
            'detail': None if not mismatches else f'mismatched fields: {mismatches}',
        })
        old_latest = _require(old_ensemble, 'latest_json')
        new_latest = _require(new_ensemble, 'latest_json')
        presence_equal = (
            _require(old_latest, 'present') == _require(new_latest, 'present')
        )
        result['checks'].append({
            'layer': 'tier0', 'name': 'tier0.ensemble.latest_json.present',
            'passed': bool(presence_equal), 'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
            'detail': f'old={old_latest.get("present")} new={new_latest.get("present")}',
        })
        if old_latest.get('present') and new_latest.get('present'):
            _check_exact(result, 'tier0', 'tier0.ensemble.latest_json.sha256',
                         old_latest.get('sha256'), new_latest.get('sha256'))
            _check_exact(result, 'tier0', 'tier0.ensemble.latest_json.text',
                         old_latest.get('text'), new_latest.get('text'))
        # ETF ensemble (DB-only).
        old_etf_ens = _require(old_t0, 'etf_ensemble')
        new_etf_ens = _require(new_t0, 'etf_ensemble')
        fields = ('version', 'status', 'db_only', 'weights', 'engine_weights', 'members')
        mismatches = [f for f in fields if _require(old_etf_ens, f) != _require(new_etf_ens, f)]
        result['checks'].append({
            'layer': 'tier0', 'name': 'tier0.etf_ensemble', 'passed': not mismatches,
            'tolerance': TOL_T0_LOAD, 'max_abs_diff': None,
            'detail': None if not mismatches else f'mismatched fields: {mismatches}',
        })

    run_check('tier0', check_tier0)

    # --- Tier 1 pure numeric ------------------------------------------------
    def check_tier1():
        old_t1 = _require(old, 'tier1_numeric')
        new_t1 = _require(new, 'tier1_numeric')
        _check_exact(result, 'tier1', 'tier1.seed', _require(old_t1, 'seed'), _require(new_t1, 'seed'))

        for horizon in ('3', '7', '30'):
            old_entry = _require(old_t1, 'stock_lgb', horizon)
            new_entry = _require(new_t1, 'stock_lgb', horizon)
            _check_exact(result, 'tier1', f'tier1.stock_lgb.{horizon}.version',
                         _require(old_entry, 'version'), _require(new_entry, 'version'))
            _check_exact(result, 'tier1', f'tier1.stock_lgb.{horizon}.input_digest',
                         _require(old_entry, 'input_digest'), _require(new_entry, 'input_digest'))
            old_text = _require(old_entry, 'model_string')
            new_text = _require(new_entry, 'model_string')
            detail = None
            if old_text != new_text:
                mismatch_at = next(
                    (i for i in range(min(len(old_text), len(new_text)))
                     if old_text[i] != new_text[i]),
                    min(len(old_text), len(new_text)),
                )
                detail = f'first differing char: {mismatch_at}; len old={len(old_text)} new={len(new_text)}'
            _check_exact(result, 'tier1', f'tier1.stock_lgb.{horizon}.model_string',
                         old_text, new_text, detail=detail)
            _check_exact(result, 'tier1', f'tier1.stock_lgb.{horizon}.model_string_sha256',
                         _require(old_entry, 'model_string_sha256'),
                         _require(new_entry, 'model_string_sha256'))
            _compare_encoded_arrays(
                result, 'tier1', f'tier1.stock_lgb.{horizon}.raw',
                _require(old_entry, 'raw'), _require(new_entry, 'raw'), TOL_STOCK_LGB_PROB,
            )
            _compare_encoded_arrays(
                result, 'tier1', f'tier1.stock_lgb.{horizon}.calibrated',
                _require(old_entry, 'calibrated'), _require(new_entry, 'calibrated'),
                TOL_STOCK_LGB_PROB,
            )
            _check_exact(result, 'tier1', f'tier1.stock_lgb.{horizon}.labels',
                         _require(old_entry, 'labels'), _require(new_entry, 'labels'))

            old_lstm = _require(old_t1, 'stock_lstm', horizon)
            new_lstm = _require(new_t1, 'stock_lstm', horizon)
            _check_exact(result, 'tier1', f'tier1.stock_lstm.{horizon}.input_digest',
                         _require(old_lstm, 'input_digest'), _require(new_lstm, 'input_digest'))
            _check_exact(result, 'tier1', f'tier1.stock_lstm.{horizon}.state_dict_digest',
                         _require(old_lstm, 'state_dict_digest'),
                         _require(new_lstm, 'state_dict_digest'))
            _check_exact(result, 'tier1', f'tier1.stock_lstm.{horizon}.state_dict_tensors',
                         _require(old_lstm, 'state_dict_tensors'),
                         _require(new_lstm, 'state_dict_tensors'))
            _compare_encoded_arrays(
                result, 'tier1', f'tier1.stock_lstm.{horizon}.probabilities',
                _require(old_lstm, 'probabilities'), _require(new_lstm, 'probabilities'),
                TOL_STOCK_LSTM_PROB,
            )
            _check_exact(result, 'tier1', f'tier1.stock_lstm.{horizon}.labels',
                         _require(old_lstm, 'labels'), _require(new_lstm, 'labels'))

        # ETF LightGBM fixed synthetic cross-sections.
        old_etf = _require(old_t1, 'etf_lgb')
        new_etf = _require(new_t1, 'etf_lgb')
        _check_exact(result, 'tier1', 'tier1.etf_lgb.version',
                     _require(old_etf, 'version'), _require(new_etf, 'version'))
        _check_exact(result, 'tier1', 'tier1.etf_lgb.input_digest',
                     _require(old_etf, 'input_digest'), _require(new_etf, 'input_digest'))
        dates = _require(old_etf, 'dates')
        if dates != _require(new_etf, 'dates'):
            raise _StructuralError('tier1.etf_lgb.dates differ between stacks')
        codes = _require(old_etf, 'ts_codes')
        if codes != _require(new_etf, 'ts_codes'):
            raise _StructuralError('tier1.etf_lgb.ts_codes differ between stacks')
        _compare_encoded_arrays(
            result, 'tier1', 'tier1.etf_lgb.scores',
            _require(old_etf, 'scores'), _require(new_etf, 'scores'), TOL_ETF_LGB_SCORE,
        )
        old_scores = _decode_encoded(_require(old_etf, 'scores'), 'old.tier1.etf_lgb.scores')
        new_scores = _decode_encoded(_require(new_etf, 'scores'), 'new.tier1.etf_lgb.scores')
        daily_rhos = []
        for day in sorted(set(dates)):
            indices = [i for i, value in enumerate(dates) if value == day]
            rho = spearman_correlation(
                [old_scores[i] for i in indices], [new_scores[i] for i in indices],
            )
            if rho is not None:
                daily_rhos.append(rho)
        min_rho = min(daily_rhos) if len(daily_rhos) == len(set(dates)) else None
        passed = min_rho is not None and min_rho >= MIN_ETF_LGB_DAILY_SPEARMAN
        result['checks'].append({
            'layer': 'tier1', 'name': 'tier1.etf_lgb.daily_spearman',
            'passed': passed, 'tolerance': MIN_ETF_LGB_DAILY_SPEARMAN, 'max_abs_diff': None,
            'detail': f'min_rho={min_rho} per_day={daily_rhos}',
        })
        _check_exact(result, 'tier1', 'tier1.etf_lgb.top_k',
                     _require(old_etf, 'top_k'), _require(new_etf, 'top_k'))

        # TA-Lib outputs: exact NaN masks plus function-class numeric tolerance.
        old_talib = _require(old_t1, 'talib')
        new_talib = _require(new_t1, 'talib')
        _check_exact(result, 'tier1', 'tier1.talib.input_digest',
                     _require(old_talib, 'input_digest'), _require(new_talib, 'input_digest'))
        old_outputs = _require(old_talib, 'outputs')
        new_outputs = _require(new_talib, 'outputs')
        if not isinstance(old_outputs, dict) or not isinstance(new_outputs, dict):
            raise _StructuralError('tier1.talib.outputs: expected mapping')
        missing = sorted(set(old_outputs) - set(new_outputs))
        extra = sorted(set(new_outputs) - set(old_outputs))
        if missing or extra:
            raise _StructuralError(f'tier1.talib.outputs key mismatch: missing={missing} extra={extra}')
        for leaf in sorted(old_outputs):
            function_name = leaf.split('[', 1)[0]
            tolerance = (
                TOL_TALIB_PRICE_LIKE if function_name in ('SMA', 'EMA', 'OBV')
                else TOL_TALIB_OSCILLATOR
            )
            _compare_encoded_arrays(
                result, 'tier1', f'tier1.talib.{leaf}',
                old_outputs[leaf], new_outputs[leaf], tolerance,
            )

    run_check('tier1', check_tier1)

    # --- Tier 2 serving path -------------------------------------------------
    def check_tier2():
        old_t2 = _require(old, 'tier2_serving')
        new_t2 = _require(new, 'tier2_serving')
        _check_exact(result, 'tier2', 'tier2.as_of',
                     _require(old_t2, 'as_of'), _require(new_t2, 'as_of'))
        _check_exact(result, 'tier2', 'tier2.stock_panel',
                     _require(old_t2, 'stock_panel'), _require(new_t2, 'stock_panel'))
        _check_exact(result, 'tier2', 'tier2.stock_asset_ids',
                     _require(old_t2, 'stock_asset_ids'), _require(new_t2, 'stock_asset_ids'))
        old_pool = _require(old_t2, 'etf_pool')
        new_pool = _require(new_t2, 'etf_pool')
        _check_exact(result, 'tier2', 'tier2.etf_pool',
                     _require(old_pool, 'codes'), _require(new_pool, 'codes'))

        # Feature attribution layer: per-feature diff across the panel.
        old_features = _require(old_t2, 'stock_features')
        new_features = _require(new_t2, 'stock_features')
        if not isinstance(old_features, dict) or not isinstance(new_features, dict):
            raise _StructuralError('tier2.stock_features: expected mapping')
        if sorted(old_features) != sorted(new_features):
            raise _StructuralError('tier2.stock_features symbols differ between stacks')
        old_columns = set()
        new_columns = set()
        for symbol in old_features:
            old_columns.update(old_features[symbol])
            new_columns.update(new_features[symbol])
        if old_columns != new_columns:
            raise _StructuralError(
                f'tier2.stock_features columns differ: missing={sorted(old_columns - new_columns)} '
                f'extra={sorted(new_columns - old_columns)}'
            )
        for symbol in sorted(old_features):
            if sorted(old_features[symbol]) != sorted(new_features[symbol]):
                raise _StructuralError(
                    f'tier2.stock_features[{symbol}] keys differ between stacks'
                )
        for column in sorted(old_columns):
            max_diff = 0.0
            mask_mismatch = 0
            worst = None
            for symbol in sorted(old_features):
                old_value = old_features[symbol][column]
                new_value = new_features[symbol][column]
                if old_value is None and new_value is None:
                    continue
                if old_value is None or new_value is None:
                    mask_mismatch += 1
                    continue
                diff = abs(float(old_value) - float(new_value))
                if diff > max_diff:
                    max_diff = diff
                    worst = symbol
            passed = mask_mismatch == 0 and max_diff <= TOL_T2_SERVING_FEATURE
            result['checks'].append({
                'layer': 'tier2', 'name': f'tier2.stock_features.{column}',
                'passed': passed, 'tolerance': TOL_T2_SERVING_FEATURE,
                'max_abs_diff': max_diff,
                'detail': None if passed else
                f'worst_symbol={worst} nan_mask_mismatch={mask_mismatch}',
            })

        # Stock predictions (per horizon, per symbol).
        for family, layer_name in (('stock_lgb', 'tier2.stock_lgb'),
                                   ('stock_lstm', 'tier2.stock_lstm')):
            for horizon in ('3', '7', '30'):
                old_block = _require(old_t2, family, horizon)
                new_block = _require(new_t2, family, horizon)
                if sorted(old_block) != sorted(new_block):
                    raise _StructuralError(f'{layer_name}.{horizon} symbols differ')
                presence_mismatch = []
                label_mismatch = []
                max_diff = 0.0
                worst = None
                field_names = ('down', 'flat', 'up', 'confidence', 'raw_down', 'raw_flat', 'raw_up')
                for symbol in sorted(old_block):
                    old_pred = old_block[symbol]
                    new_pred = new_block[symbol]
                    if old_pred is None or new_pred is None:
                        if not (old_pred is None and new_pred is None):
                            presence_mismatch.append(symbol)
                        continue
                    if old_pred.get('label') != new_pred.get('label'):
                        label_mismatch.append(symbol)
                    for field in field_names:
                        old_value = old_pred.get(field)
                        new_value = new_pred.get(field)
                        if old_value is None and new_value is None:
                            continue
                        if old_value is None or new_value is None:
                            presence_mismatch.append(f'{symbol}:{field}')
                            continue
                        diff = abs(float(old_value) - float(new_value))
                        if diff > max_diff:
                            max_diff = diff
                            worst = f'{symbol}:{field}'
                result['checks'].append({
                    'layer': 'tier2', 'name': f'{layer_name}.{horizon}.presence',
                    'passed': not presence_mismatch, 'tolerance': None, 'max_abs_diff': None,
                    'detail': None if not presence_mismatch else f'presence mismatch: {presence_mismatch[:5]}',
                })
                result['checks'].append({
                    'layer': 'tier2', 'name': f'{layer_name}.{horizon}.labels',
                    'passed': not label_mismatch, 'tolerance': None, 'max_abs_diff': None,
                    'detail': None if not label_mismatch else f'label mismatch: {label_mismatch[:5]}',
                })
                result['checks'].append({
                    'layer': 'tier2', 'name': f'{layer_name}.{horizon}.probabilities',
                    'passed': max_diff <= TOL_T2_SERVING_PROB,
                    'tolerance': TOL_T2_SERVING_PROB, 'max_abs_diff': max_diff,
                    'detail': None if max_diff <= TOL_T2_SERVING_PROB else f'worst={worst}',
                })

        # ETF scores: LightGBM, LSTM CPU/CUDA, ENSEMBLE.
        _compare_score_blocks(
            result, 'tier2', 'tier2.etf_lgb',
            _require(old_t2, 'etf_lgb'), _require(new_t2, 'etf_lgb'), TOL_ETF_LGB_SCORE,
        )
        _compare_score_blocks(
            result, 'tier2', 'tier2.etf_lstm_cpu',
            _require(old_t2, 'etf_lstm_cpu'), _require(new_t2, 'etf_lstm_cpu'),
            TOL_ETF_LSTM_SCORE,
        )
        _compare_score_blocks(
            result, 'tier2', 'tier2.etf_lstm_cuda',
            _require(old_t2, 'etf_lstm_cuda'), _require(new_t2, 'etf_lstm_cuda'),
            TOL_ETF_LSTM_SCORE,
        )
        for label, report in (('old', old_t2), ('new', new_t2)):
            _check_exact(result, 'tier2', f'tier2.{label}.etf_lstm_cpu.device',
                         'cpu', _require(report, 'etf_lstm_cpu', 'device'))
            _check_exact(result, 'tier2', f'tier2.{label}.etf_lstm_cuda.device',
                         'cuda', _require(report, 'etf_lstm_cuda', 'device'))
        # New-stack evidence: CUDA vs CPU on the same fixed panel (not interchangeable with
        # CPU-only evidence). The old stack's CUDA-vs-CPU is recorded but the plan's check is
        # on the candidate stack.
        new_cpu = _require(new_t2, 'etf_lstm_cpu')
        new_cuda = _require(new_t2, 'etf_lstm_cuda')
        _compare_score_blocks(
            result, 'tier2', 'tier2.etf_lstm_cuda_vs_cpu_block',
            new_cuda, new_cpu, TOL_ETF_LSTM_CUDA_VS_CPU,
        )
        _compare_score_blocks(
            result, 'tier2', 'tier2.etf_ensemble',
            _require(old_t2, 'etf_ensemble'), _require(new_t2, 'etf_ensemble'),
            TOL_T2_SERVING_PROB,
        )
        old_ens = _require(old_t2, 'etf_ensemble')
        new_ens = _require(new_t2, 'etf_ensemble')
        _compare_map_max_abs(
            result, 'tier2', 'tier2.etf_ensemble.weights_engine',
            _require(old_ens, 'weights_engine'), _require(new_ens, 'weights_engine'), 1e-12,
        )
        _compare_map_max_abs(
            result, 'tier2', 'tier2.etf_ensemble.final_weights',
            _require(old_ens, 'final_weights'), _require(new_ens, 'final_weights'), 1e-12,
        )
        _check_exact(result, 'tier2', 'tier2.etf_ensemble.weights_source',
                     _require(old_ens, 'weights_source'), _require(new_ens, 'weights_source'))
        _check_exact(result, 'tier2', 'tier2.ensemble_weights_snapshot',
                     _require(old_t2, 'ensemble_weights_snapshot'),
                     _require(new_t2, 'ensemble_weights_snapshot'))
        old_latest = _require(old_t2, 'ensemble_latest_json')
        new_latest = _require(new_t2, 'ensemble_latest_json')
        _check_exact(result, 'tier2', 'tier2.ensemble_latest_json.present',
                     _require(old_latest, 'present'), _require(new_latest, 'present'))
        if old_latest.get('present') and new_latest.get('present'):
            _check_exact(result, 'tier2', 'tier2.ensemble_latest_json.sha256',
                         old_latest.get('sha256'), new_latest.get('sha256'))
            _check_exact(result, 'tier2', 'tier2.ensemble_latest_json.text',
                         old_latest.get('text'), new_latest.get('text'))

    run_check('tier2', check_tier2)

    # Decision-level campaign rows are predeclared constants, but this fixed-as-of serving
    # command does not compute them; if a companion report carries them, compare them.
    old_decision = old.get('tier2_decision') if isinstance(old, dict) else None
    new_decision = new.get('tier2_decision') if isinstance(new, dict) else None
    if old_decision is None and new_decision is None:
        result['not_evaluated'].append('tier2_decision (fixed 60-session campaign runs separately)')
    else:
        def check_decision():
            for label, decision in (('old', old_decision), ('new', new_decision)):
                if not isinstance(decision, dict):
                    raise _StructuralError(f'{label}.tier2_decision missing')
            old_etf = _require(old_decision, 'etf')
            new_etf = _require(new_decision, 'etf')
            _check_max_abs(
                result, 'tier2_decision', 'tier2_decision.etf.mean_rank_ic',
                _require(old_etf, 'mean_rank_ic'), _require(new_etf, 'mean_rank_ic'),
                TOL_T2_DECISION_ETF_MEAN_RANK_IC,
            )
            old_shape = (
                float(_require(old_etf, 'nw_t_stat')) >= NW_T_STAT_FLOOR
                and float(_require(old_etf, 'mean_rank_ic')) > 0.0
            )
            new_shape = (
                float(_require(new_etf, 'nw_t_stat')) >= NW_T_STAT_FLOOR
                and float(_require(new_etf, 'mean_rank_ic')) > 0.0
            )
            _check_exact(result, 'tier2_decision', 'tier2_decision.etf.verdict_shape',
                         old_shape, new_shape)
            old_stock = _require(old_decision, 'stock')
            new_stock = _require(new_decision, 'stock')
            _check_max_abs(
                result, 'tier2_decision', 'tier2_decision.stock.accuracy',
                _require(old_stock, 'accuracy'), _require(new_stock, 'accuracy'),
                TOL_T2_DECISION_STOCK_ACCURACY,
            )
            _compare_map_max_abs(
                result, 'tier2_decision', 'tier2_decision.stock.class_prob_means',
                _require(old_stock, 'class_prob_means'),
                _require(new_stock, 'class_prob_means'),
                TOL_T2_DECISION_STOCK_CLASS_PROB_MEAN,
            )

        run_check('tier2_decision', check_decision)

    result['drift'] = [
        check['name'] for check in result['checks'] if not check['passed']
    ]
    attribution = set()
    for name in result['drift']:
        if name.startswith('tier2.stock_features'):
            attribution.add('feature_layer (pandas/TA-Lib)')
        if name.startswith('tier1.talib'):
            attribution.add('talib')
        if (
            name.startswith(('tier1.stock_', 'tier1.etf_lgb', 'tier2.stock_'))
            or name.startswith(('tier2.etf_lgb', 'tier2.etf_lstm', 'tier2.etf_ensemble'))
        ):
            attribution.add('model_layer (lightgbm/sklearn/torch)')
        if name.startswith(('stack.artifact_sha256', 'integrity.')):
            attribution.add('artifact_integrity')
    result['attribution'] = sorted(attribution)
    result['equivalent'] = not result['errors'] and not result['drift']
    return result


# ---------------------------------------------------------------------------
# Report generation helpers (lazy imports; DB paths are rolled back)
# ---------------------------------------------------------------------------


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_path(path):
    from django.conf import settings

    base = str(settings.BASE_DIR).rstrip(os.sep)
    text = str(path)
    if text.startswith(base):
        return text[len(base):].lstrip(os.sep).lstrip('/').replace(os.sep, '/')
    return text.replace(os.sep, '/')


def _artifact_dirs():
    dirs = []
    for horizon, version in sorted(FLEET_STOCK_LIGHTGBM.items()):
        dirs.append((f'models/lightgbm/{horizon}d_{version}', (
            'model.pkl', 'scaler.pkl', 'calibrator.pkl', 'metadata.json',
        )))
    lstm_files = []
    for horizon in (3, 7, 30):
        lstm_files.extend([f'{horizon}d_model.pt', f'{horizon}d_metrics.json'])
    dirs.append((f'models/lstm/{FLEET_STOCK_LSTM}', tuple(lstm_files)))
    dirs.append((f'models/etf_rotation/lightgbm/{FLEET_ETF_LIGHTGBM}', (
        'model.pkl', 'metadata.json', 'folds.json',
    )))
    dirs.append((f'models/etf_rotation/lstm/{FLEET_ETF_LSTM}', ('model.pt', 'metrics.json')))
    return dirs


def _local_artifact_dir(relative_dir):
    from django.conf import settings

    return os.path.join(str(settings.BASE_DIR), relative_dir.replace('/', os.sep))


def _ensure_artifact_cache():
    """Pull each fleet artifact family (and the optional ensemble file) if cache is cold.

    Mirrors the loaders' ``store.ensure_dir_local`` seam; never uploads.
    """
    from apps.prediction.artifact_store import get_artifact_store, to_store_key

    store = get_artifact_store()
    if not store.is_remote:
        return
    for relative_dir, _required in _artifact_dirs():
        local_dir = _local_artifact_dir(relative_dir)
        if not os.path.isdir(local_dir):
            store.ensure_dir_local(to_store_key(local_dir), local_dir)
    local_ensemble = _local_artifact_dir('models/ensemble')
    if not os.path.isfile(os.path.join(local_ensemble, 'latest.json')):
        store.ensure_dir_local('models/ensemble', local_ensemble)


def _collect_artifact_manifest():
    """sha256 of every artifact file in the serving fleet (and absent optional files)."""
    manifest = {}
    for relative_dir, required in _artifact_dirs():
        local_dir = _local_artifact_dir(relative_dir)
        for filename in required:
            full_path = os.path.join(local_dir, filename)
            if not os.path.isfile(full_path):
                raise StackLoadError(
                    f'required artifact file missing: {relative_dir}/{filename}'
                )
        if os.path.isdir(local_dir):
            for dirpath, _dirnames, filenames in os.walk(local_dir):
                for filename in sorted(filenames):
                    full_path = os.path.join(dirpath, filename)
                    key = _relative_path(full_path)
                    manifest[key] = _sha256_file(full_path)
    ensemble_path = _local_artifact_dir('models/ensemble/latest.json')
    if os.path.isfile(ensemble_path):
        manifest['models/ensemble/latest.json'] = _sha256_file(ensemble_path)
    else:
        manifest['models/ensemble/latest.json'] = None
    return dict(sorted(manifest.items()))


def _build_stack_fingerprint():
    import torch

    try:
        import talib
    except Exception:  # noqa: BLE001 - report the absence; T0 load will fail later
        talib = None

    packages = {}
    for name in PACKAGE_NAMES:
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None

    cuda_available = False
    device_name = None
    capability = None
    device_count = 0
    cudnn_version = None
    try:
        cuda_available = bool(torch.cuda.is_available())
        if cuda_available:
            device_count = int(torch.cuda.device_count())
            device_name = str(torch.cuda.get_device_name(0))
            capability = list(torch.cuda.get_device_capability(0))
            try:
                import torch.backends.cudnn as cudnn
                cudnn_version = int(cudnn.version())
            except Exception:  # noqa: BLE001 - not every build exposes cudnn
                cudnn_version = None
    except Exception:  # noqa: BLE001 - probe must not crash report fingerprinting
        cuda_available = False

    ta_version = None
    if talib is not None:
        raw = getattr(talib, '__ta_version__', None)
        if isinstance(raw, bytes):
            ta_version = raw.decode('utf-8', errors='replace')
        elif raw is not None:
            ta_version = str(raw)

    return {
        'python': {
            'version': sys.version,
            'implementation': platform.python_implementation(),
            'version_info': list(sys.version_info[:3]),
        },
        'packages': packages,
        'torch': {
            '__version__': str(torch.__version__),
            'version_cuda': torch.version.cuda,
            'cuda_available': cuda_available,
            'device_name': device_name,
            'compute_capability': capability,
            'device_count': device_count,
            'cudnn_version': cudnn_version,
            'matmul_allow_tf32': bool(torch.backends.cuda.matmul.allow_tf32),
            'cudnn_allow_tf32': bool(torch.backends.cudnn.allow_tf32),
        },
        'talib': {'__ta_version__': ta_version},
    }


def _state_dict_info(state_dict):
    """Per-tensor sha256 + combined digest, so load_state_dict bit-equality is provable."""
    tensors = {}
    combined = hashlib.sha256()
    for key in sorted(state_dict):
        tensor = state_dict[key].detach().cpu().contiguous()
        dtype = str(tensor.dtype)
        shape = list(tensor.shape)
        raw = tensor.numpy().tobytes()
        digest = _sha256_bytes(raw)
        tensors[str(key)] = {'dtype': dtype, 'shape': shape, 'sha256': digest}
        combined.update(str(key).encode('utf-8'))
        combined.update(dtype.encode('utf-8'))
        combined.update(json.dumps(shape).encode('utf-8'))
        combined.update(raw)
    return {'state_dict_digest': combined.hexdigest(), 'state_dict_tensors': tensors}


def _array_sha256(array):
    import numpy as np

    contiguous = np.ascontiguousarray(array)
    payload = contiguous.tobytes()
    return _sha256_bytes(
        f'{contiguous.dtype.str}:{list(contiguous.shape)}:'.encode('utf-8') + payload
    )


def _labels_from_indices(indices):
    return [['DOWN', 'FLAT', 'UP'][int(index)] for index in indices]


def _label_str(label):
    value = getattr(label, 'value', label)
    return str(value)


def _optional_float(value):
    if value is None:
        return None
    number = float(value)
    return None if math.isnan(number) else number


def _expected_versions_map():
    return {
        'LightGBMModelArtifact': {
            str(horizon): version for horizon, version in sorted(FLEET_STOCK_LIGHTGBM.items())
        },
        'LIGHTGBM': sorted(FLEET_STOCK_LIGHTGBM.values()),
        'LSTM': [FLEET_STOCK_LSTM],
        'ENSEMBLE': [FLEET_ENSEMBLE],
        'ETF_LIGHTGBM': [FLEET_ETF_LIGHTGBM],
        'ETF_LSTM': [FLEET_ETF_LSTM],
        'ETF_ENSEMBLE': [FLEET_ETF_ENSEMBLE],
    }


def _fleet_assert():
    """Assert the active/READY registry equals the pinned fleet; return pinned rows."""
    from apps.prediction.models import ModelVersion
    from apps.prediction.models_lightgbm import LightGBMModelArtifact

    actual = {}
    pinned = {}

    lgb_active = {}
    for horizon in (3, 7, 30):
        rows = list(
            LightGBMModelArtifact.objects.filter(horizon_days=horizon, is_active=True)
            .values('horizon_days', 'version', 'status', 'artifact_path')
        )
        versions = sorted(row['version'] for row in rows)
        expected_version = FLEET_STOCK_LIGHTGBM[horizon]
        actual.setdefault('LightGBMModelArtifact', {})[str(horizon)] = versions
        if versions != [expected_version]:
            raise FleetDriftError(
                f'LightGBMModelArtifact {horizon}d active set is {versions}, expected '
                f'[{expected_version!r}]; the serving fleet drifted mid-campaign.'
            )
        row = rows[0]
        if row['status'] != LightGBMModelArtifact.Status.READY:
            raise FleetDriftError(
                f'LightGBMModelArtifact {horizon}d active {expected_version!r} is '
                f'{row["status"]!r}, expected READY.'
            )
        expected_path = f'models/lightgbm/{horizon}d_{expected_version}'
        if str(row['artifact_path']).replace(os.sep, '/') != expected_path:
            raise FleetDriftError(
                f'LightGBMModelArtifact {horizon}d artifact_path {row["artifact_path"]!r} '
                f'does not match expected {expected_path!r}.'
            )
        pinned[f'stock_lgb_{horizon}'] = LightGBMModelArtifact.objects.get(
            horizon_days=horizon, version=expected_version, status=LightGBMModelArtifact.Status.READY,
        )

    expected_sets = {
        ModelVersion.ModelType.LIGHTGBM: sorted(FLEET_STOCK_LIGHTGBM.values()),
        ModelVersion.ModelType.LSTM: [FLEET_STOCK_LSTM],
        ModelVersion.ModelType.ENSEMBLE: [FLEET_ENSEMBLE],
        ModelVersion.ModelType.ETF_LIGHTGBM: [FLEET_ETF_LIGHTGBM],
        ModelVersion.ModelType.ETF_LSTM: [FLEET_ETF_LSTM],
        ModelVersion.ModelType.ETF_ENSEMBLE: [FLEET_ETF_ENSEMBLE],
    }
    expected_paths = {
        ModelVersion.ModelType.LSTM: f'models/lstm/{FLEET_STOCK_LSTM}',
        ModelVersion.ModelType.ENSEMBLE: 'models/ensemble/latest.json',
        ModelVersion.ModelType.ETF_LIGHTGBM:
            f'models/etf_rotation/lightgbm/{FLEET_ETF_LIGHTGBM}',
        ModelVersion.ModelType.ETF_LSTM: f'models/etf_rotation/lstm/{FLEET_ETF_LSTM}',
        ModelVersion.ModelType.ETF_ENSEMBLE: '',
    }
    for model_type, expected_versions in expected_sets.items():
        rows = list(
            ModelVersion.objects.filter(model_type=model_type, is_active=True)
            .values('version', 'status', 'artifact_path')
        )
        versions = sorted(row['version'] for row in rows)
        actual[str(model_type)] = versions
        if versions != expected_versions:
            raise FleetDriftError(
                f'ModelVersion({model_type}) active set is {versions}, expected '
                f'{expected_versions}; the serving fleet drifted mid-campaign.'
            )
        for row in rows:
            if row['status'] != ModelVersion.Status.READY:
                raise FleetDriftError(
                    f'ModelVersion({model_type}) active {row["version"]!r} is '
                    f'{row["status"]!r}, expected READY.'
                )
            expected_path = expected_paths.get(model_type)
            if expected_path is not None:
                actual_path = str(row['artifact_path'] or '').replace(os.sep, '/')
                if actual_path != expected_path:
                    raise FleetDriftError(
                        f'ModelVersion({model_type}) {row["version"]!r} artifact_path '
                        f'{actual_path!r} does not match expected {expected_path!r}.'
                    )
    pinned['stock_lstm'] = ModelVersion.objects.get(
        model_type=ModelVersion.ModelType.LSTM, version=FLEET_STOCK_LSTM,
        status=ModelVersion.Status.READY,
    )
    pinned['ensemble'] = ModelVersion.objects.get(
        model_type=ModelVersion.ModelType.ENSEMBLE, version=FLEET_ENSEMBLE,
        status=ModelVersion.Status.READY,
    )
    pinned['etf_lgb'] = ModelVersion.objects.get(
        model_type=ModelVersion.ModelType.ETF_LIGHTGBM, version=FLEET_ETF_LIGHTGBM,
        status=ModelVersion.Status.READY,
    )
    pinned['etf_lstm'] = ModelVersion.objects.get(
        model_type=ModelVersion.ModelType.ETF_LSTM, version=FLEET_ETF_LSTM,
        status=ModelVersion.Status.READY,
    )
    pinned['etf_ensemble'] = ModelVersion.objects.get(
        model_type=ModelVersion.ModelType.ETF_ENSEMBLE, version=FLEET_ETF_ENSEMBLE,
        status=ModelVersion.Status.READY,
    )
    return pinned, {'expected_versions': _expected_versions_map(), 'actual_versions': actual}


def _registry_fingerprint():
    from django.db.models import Count, Max

    from apps.prediction.models import ModelVersion
    from apps.prediction.models_lightgbm import EnsembleWeightSnapshot, LightGBMModelArtifact

    output = {}
    for model_type in (
        ModelVersion.ModelType.LIGHTGBM, ModelVersion.ModelType.LSTM,
        ModelVersion.ModelType.ENSEMBLE, ModelVersion.ModelType.ETF_LIGHTGBM,
        ModelVersion.ModelType.ETF_LSTM, ModelVersion.ModelType.ETF_ENSEMBLE,
    ):
        agg = ModelVersion.objects.filter(model_type=model_type).aggregate(
            count=Count('id'), max_updated=Max('updated_at'), max_id=Max('id'),
        )
        output[f'ModelVersion:{model_type}'] = {
            'count': int(agg['count'] or 0),
            'max_id': agg['max_id'],
            'max_updated_at': agg['max_updated'].isoformat() if agg['max_updated'] else None,
        }
    agg = LightGBMModelArtifact.objects.aggregate(
        count=Count('id'), max_updated=Max('updated_at'), max_id=Max('id'),
    )
    output['LightGBMModelArtifact'] = {
        'count': int(agg['count'] or 0),
        'max_id': agg['max_id'],
        'max_updated_at': agg['max_updated'].isoformat() if agg['max_updated'] else None,
    }
    agg = EnsembleWeightSnapshot.objects.aggregate(
        count=Count('id'), max_created=Max('created_at'), max_id=Max('id'),
    )
    output['EnsembleWeightSnapshot'] = {
        'count': int(agg['count'] or 0),
        'max_id': agg['max_id'],
        'max_created_at': agg['max_created'].isoformat() if agg['max_created'] else None,
    }
    return output


def _read_ensemble_latest():
    path = _local_artifact_dir('models/ensemble/latest.json')
    if not os.path.isfile(path):
        return {'present': False, 'sha256': None, 'text': None, 'parsed': None}
    with open(path, 'rb') as handle:
        raw = handle.read()
    text = raw.decode('utf-8')
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    return {'present': True, 'sha256': _sha256_bytes(raw), 'text': text, 'parsed': parsed}


def _tier0_in_transaction():
    """Load every serving family inside a rolled-back transaction and record structure."""
    from apps.etf_rotation import train_lightgbm as etf_lgb_trainer
    from apps.etf_rotation import train_lstm as etf_lstm_trainer
    from apps.prediction import tasks_lightgbm as stock_lgb
    from apps.prediction import tasks_lstm as stock_lstm

    pinned, registry_info = _fleet_assert()
    info = {
        'registry': {
            'active_check': 'ok',
            'expected_versions': registry_info['expected_versions'],
            'actual_versions': registry_info['actual_versions'],
        },
        'registry_fingerprint_before': _registry_fingerprint(),
    }

    stock_lgb_info = {}
    for horizon, version in sorted(FLEET_STOCK_LIGHTGBM.items()):
        artifacts = stock_lgb._load_model_artifacts(horizon, version)
        if not artifacts:
            raise StackLoadError(f'stock LightGBM {horizon}d artifact failed to load ({version})')
        model = artifacts['model']
        scaler = artifacts['scaler']
        calibrator = artifacts['calibrator']
        metadata = artifacts['metadata']
        model_text = model.model_to_string()
        stock_lgb_info[str(horizon)] = {
            'version': version,
            'status': 'ok',
            'feature_names': list(metadata.get('feature_names') or []),
            'feature_count': len(metadata.get('feature_names') or []),
            'horizon_days': int(metadata.get('horizon_days') or horizon),
            'missing_value_strategy': metadata.get('missing_value_strategy'),
            'booster_class': type(model).__name__,
            'scaler_class': type(scaler).__name__,
            'calibrator_class': type(calibrator).__name__,
            'booster_num_feature': int(model.num_feature()),
            'model_string_sha256': _sha256_bytes(model_text.encode('utf-8')),
            'metadata_version': metadata.get('version'),
        }
    info['stock_lgb'] = stock_lgb_info

    lstm_row = pinned['stock_lstm']
    lstm_horizons = {}
    for horizon in (3, 7, 30):
        artifact = stock_lstm._load_lstm_artifact(lstm_row, horizon)
        if artifact is None:
            raise StackLoadError(
                f'stock LSTM {horizon}d artifact failed to load ({FLEET_STOCK_LSTM})'
            )
        state_info = _state_dict_info(artifact['model'].state_dict())
        lstm_horizons[str(horizon)] = {
            'status': 'ok',
            'feature_names': list(artifact['feature_names']),
            'feature_count': len(artifact['feature_names']),
            'sequence_length': int(artifact['sequence_length']),
            'hidden_size': int(artifact['model'].lstm.hidden_size),
            'num_layers': int(artifact['model'].lstm.num_layers),
            'dropout': float(artifact['model'].classifier[2].p),
            'missing_value_strategy': artifact['missing_value_strategy'],
            'state_dict_digest': state_info['state_dict_digest'],
            'state_dict_tensors': state_info['state_dict_tensors'],
            'scaler_mean_sha256': _array_sha256(artifact['scaler_mean']),
            'scaler_scale_sha256': _array_sha256(artifact['scaler_scale']),
            'file': _relative_path(artifact['file_path']),
        }
    info['stock_lstm'] = {
        'version': FLEET_STOCK_LSTM,
        'status': 'ok',
        'horizons': lstm_horizons,
    }

    etf_lgb_predictor = etf_lgb_trainer.load_predictor_for_version(FLEET_ETF_LIGHTGBM)
    if etf_lgb_predictor is None:
        raise StackLoadError(f'ETF LightGBM predictor failed to load ({FLEET_ETF_LIGHTGBM})')
    etf_lgb_artifacts = etf_lgb_trainer._load_artifacts(
        f'models/etf_rotation/lightgbm/{FLEET_ETF_LIGHTGBM}'
    )
    if etf_lgb_artifacts is None:
        raise StackLoadError(f'ETF LightGBM artifacts failed to load ({FLEET_ETF_LIGHTGBM})')
    etf_lgb_metadata = etf_lgb_artifacts['metadata']
    info['etf_lgb'] = {
        'version': FLEET_ETF_LIGHTGBM,
        'status': 'ok',
        'feature_names': list(etf_lgb_metadata.get('feature_names') or []),
        'objective': etf_lgb_metadata.get('objective'),
        'horizon_days': int(etf_lgb_metadata.get('horizon_days') or 0),
        'booster_class': type(etf_lgb_artifacts['model']).__name__,
        'model_version_attr': getattr(etf_lgb_predictor, 'model_version', None),
    }

    etf_lstm_predictor = etf_lstm_trainer.load_predictor_for_version(
        FLEET_ETF_LSTM, device='cpu',
    )
    if etf_lstm_predictor is None:
        raise StackLoadError(f'ETF LSTM predictor failed to load ({FLEET_ETF_LSTM})')
    etf_lstm_artifact = etf_lstm_trainer._load_artifact(pinned['etf_lstm'], 'cpu')
    if etf_lstm_artifact is None:
        raise StackLoadError(f'ETF LSTM artifact failed to load ({FLEET_ETF_LSTM})')
    etf_lstm_state = _state_dict_info(etf_lstm_artifact['model'].state_dict())
    info['etf_lstm'] = {
        'version': FLEET_ETF_LSTM,
        'status': 'ok',
        'feature_names': list(etf_lstm_artifact['feature_names']),
        'base_feature_names': list(etf_lstm_artifact['base_feature_names']),
        'sequence_length': int(etf_lstm_artifact['sequence_length']),
        'hidden_size': int(etf_lstm_artifact['model'].lstm.hidden_size),
        'num_layers': int(etf_lstm_artifact['model'].lstm.num_layers),
        'dropout': float(etf_lstm_artifact['payload'].get('dropout') or 0.2),
        'horizon_days': int(etf_lstm_artifact['horizon_days']),
        'loss_mode': etf_lstm_artifact['payload'].get('loss_mode'),
        'state_dict_digest': etf_lstm_state['state_dict_digest'],
        'state_dict_tensors': etf_lstm_state['state_dict_tensors'],
        'model_version_attr': getattr(etf_lstm_predictor, 'model_version', None),
    }

    ensemble_row = pinned['ensemble']
    ensemble_metadata = dict(ensemble_row.metadata or {})
    info['ensemble'] = {
        'version': FLEET_ENSEMBLE,
        'status': 'ok',
        'snapshot_date': ensemble_metadata.get('snapshot_date'),
        'metadata_weights': ensemble_metadata.get('weights'),
        'latest_json': _read_ensemble_latest(),
    }

    etf_ensemble_row = pinned['etf_ensemble']
    etf_ensemble_metadata = dict(etf_ensemble_row.metadata or {})
    info['etf_ensemble'] = {
        'version': FLEET_ETF_ENSEMBLE,
        'status': 'ok',
        'db_only': not bool(etf_ensemble_row.artifact_path),
        'weights': etf_ensemble_metadata.get('weights'),
        'engine_weights': etf_ensemble_metadata.get('engine_weights'),
        'members': etf_ensemble_metadata.get('members'),
    }
    return info


def _run_tier0():
    from apps.backtest.decision_replay import run_in_rolled_back_transaction

    return run_in_rolled_back_transaction(_tier0_in_transaction)


def _generate_ohlcv_panel():
    """Deterministic synthetic OHLCV panel for the TA-Lib layer (10 assets x 250 bars)."""
    import numpy as np

    rng = np.random.default_rng(TIER1_SEED)
    shocks = rng.normal(0.0, 0.02, size=(TIER1_TALIB_ASSETS, TIER1_TALIB_BARS))
    close = 10.0 * np.exp(np.cumsum(shocks, axis=1))
    upper_wick = np.abs(rng.normal(0.0, 0.01, size=close.shape))
    lower_wick = np.abs(rng.normal(0.0, 0.01, size=close.shape))
    high = np.maximum(close * (1.0 + upper_wick), close)
    low = np.minimum(close * (1.0 - lower_wick), close)
    volume = rng.integers(1000, 100000, size=close.shape).astype('float64')
    return {
        'close': np.ascontiguousarray(close, dtype='float64'),
        'high': np.ascontiguousarray(high, dtype='float64'),
        'low': np.ascontiguousarray(low, dtype='float64'),
        'volume': np.ascontiguousarray(volume, dtype='float64'),
    }


def _run_tier1():
    """DB-free deterministic numeric checks driven by fixed-seed synthetic inputs."""
    import numpy as np
    import pandas as pd
    import talib
    import torch

    from apps.etf_rotation import train_lightgbm as etf_lgb_trainer
    from apps.prediction import tasks_lightgbm as stock_lgb
    from apps.prediction import tasks_lstm as stock_lstm

    result = {'seed': TIER1_SEED}

    # -- Stock LightGBM: fixed X -> scaler -> booster -> calibrator -----------
    stock_lgb_result = {}
    for horizon, version in sorted(FLEET_STOCK_LIGHTGBM.items()):
        artifacts = stock_lgb._load_model_artifacts(horizon, version)
        if not artifacts:
            raise StackLoadError(f'Tier1 stock LightGBM {horizon}d artifacts missing')
        feature_count = len(artifacts['metadata']['feature_names'])
        rng = np.random.default_rng(TIER1_SEED)
        features = rng.normal(0.0, 1.0, size=(TIER1_STOCK_LGB_SAMPLES, feature_count))
        # Exercise LightGBM's native missing-value branch on a fixed pattern.
        features[::11, ::7] = np.nan
        features_float64 = np.ascontiguousarray(features, dtype='float64')
        input_digest = _sha256_bytes(
            f'{features_float64.dtype.str}:{list(features_float64.shape)}:'.encode('utf-8')
            + features_float64.tobytes()
        )
        scaled = artifacts['scaler'].transform(features_float64)
        raw = np.asarray(artifacts['model'].predict(scaled))
        if raw.ndim == 1:
            raw = raw.reshape(1, -1)
        calibrated = np.asarray(artifacts['calibrator'].predict_proba(scaled))
        if calibrated.ndim == 1:
            calibrated = calibrated.reshape(1, -1)
        model_text = artifacts['model'].model_to_string()
        stock_lgb_result[str(horizon)] = {
            'version': version,
            'input_digest': input_digest,
            'model_string': model_text,
            'model_string_sha256': _sha256_bytes(model_text.encode('utf-8')),
            'raw': encode_array(raw.reshape(-1).tolist()),
            'calibrated': encode_array(calibrated.reshape(-1).tolist()),
            'labels': _labels_from_indices(np.argmax(calibrated, axis=1)),
        }
    result['stock_lgb'] = stock_lgb_result

    # -- Stock LSTM: fixed (N, seq, F) float32 -> forward -> softmax ----------
    import types

    lstm_namespace = types.SimpleNamespace(
        artifact_path=f'models/lstm/{FLEET_STOCK_LSTM}', version=FLEET_STOCK_LSTM,
    )
    stock_lstm_result = {}
    for horizon in (3, 7, 30):
        artifact = stock_lstm._load_lstm_artifact(lstm_namespace, horizon)
        if artifact is None:
            raise StackLoadError(f'Tier1 stock LSTM {horizon}d artifact missing')
        state_info = _state_dict_info(artifact['model'].state_dict())
        sequence_length = int(artifact['sequence_length'])
        feature_count = len(artifact['feature_names'])
        rng = np.random.default_rng(TIER1_SEED + 1000 + horizon)
        features = rng.normal(0.0, 1.0, size=(
            TIER1_STOCK_LSTM_SAMPLES, sequence_length, feature_count,
        )).astype('float32')
        features[0, 0, 0] = np.nan
        input_digest = _sha256_bytes(
            f'{features.dtype.str}:{list(features.shape)}:'.encode('utf-8') + features.tobytes()
        )
        tensor = torch.from_numpy(np.nan_to_num(features, nan=0.0))
        model = artifact['model']
        with torch.no_grad():
            logits = model(tensor)
            probabilities = torch.softmax(logits, dim=1).cpu().numpy()
        stock_lstm_result[str(horizon)] = {
            'version': FLEET_STOCK_LSTM,
            'input_digest': input_digest,
            'state_dict_digest': state_info['state_dict_digest'],
            'state_dict_tensors': state_info['state_dict_tensors'],
            'probabilities': encode_array(probabilities.reshape(-1).tolist()),
            'labels': _labels_from_indices(np.argmax(probabilities, axis=1)),
        }
    result['stock_lstm'] = stock_lstm_result

    # -- ETF LightGBM: pinned artifact path (no DB), synthetic cross-sections --
    etf_artifacts = etf_lgb_trainer._load_artifacts(
        f'models/etf_rotation/lightgbm/{FLEET_ETF_LIGHTGBM}'
    )
    if etf_artifacts is None:
        raise StackLoadError('Tier1 ETF LightGBM artifacts missing')
    feature_columns = list(etf_artifacts['metadata'].get('feature_names') or [])
    scorer = etf_lgb_trainer._booster_scorer(
        etf_artifacts['model'], feature_columns, label=FLEET_ETF_LIGHTGBM,
    )
    rng = np.random.default_rng(TIER1_SEED + 7)
    n_rows = len(TIER1_ETF_LGB_DATES) * TIER1_ETF_LGB_ETFS
    matrix = rng.normal(0.0, 1.0, size=(n_rows, len(feature_columns)))
    matrix[::13, ::5] = np.nan
    codes = [f'T{index:04d}.SZ' for index in range(TIER1_ETF_LGB_ETFS)]
    dates = [day for day in TIER1_ETF_LGB_DATES for _ in range(TIER1_ETF_LGB_ETFS)]
    frame_codes = codes * len(TIER1_ETF_LGB_DATES)
    snapshots_df = pd.DataFrame(matrix, columns=feature_columns)
    snapshots_df.insert(0, 'date', dates)
    snapshots_df.insert(0, 'ts_code', frame_codes)
    matrix_contiguous = np.ascontiguousarray(matrix, dtype='float64')
    etf_input_digest = _sha256_bytes(
        f'{matrix_contiguous.dtype.str}:{list(matrix_contiguous.shape)}:'.encode('utf-8')
        + matrix_contiguous.tobytes()
        + '|'.join(feature_columns).encode('utf-8')
        + '|'.join(dates).encode('utf-8')
        + '|'.join(frame_codes).encode('utf-8')
    )
    scored = scorer(snapshots_df)
    scores_list = [float(value) for value in scored['score'].tolist()]
    top_k = {}
    for day in TIER1_ETF_LGB_DATES:
        row_indices = [i for i, value in enumerate(dates) if value == day]
        ordered = sorted(row_indices, key=lambda i: (-scores_list[i], frame_codes[i]))
        top_k[day] = [frame_codes[i] for i in ordered[:TIER1_ETF_LGB_TOP_K]]
    result['etf_lgb'] = {
        'version': FLEET_ETF_LIGHTGBM,
        'input_digest': etf_input_digest,
        'dates': dates,
        'ts_codes': frame_codes,
        'scores': encode_array(scores_list),
        'top_k': top_k,
    }

    # -- TA-Lib: the exact call signatures used by the repo call sites -------
    panel = _generate_ohlcv_panel()
    talib_outputs = {}

    def add_leaf(name, chunks):
        talib_outputs[name] = encode_array(chunks)

    sma_periods = (5, 10, 20, 50, 60, 100, 200)
    ema_periods = (5, 10, 20, 50, 100, 200)
    for period in sma_periods:
        values = []
        for asset_index in range(TIER1_TALIB_ASSETS):
            values.extend(talib.SMA(panel['close'][asset_index], timeperiod=period).tolist())
        add_leaf(f'SMA[{period}]', values)
    for period in ema_periods:
        values = []
        for asset_index in range(TIER1_TALIB_ASSETS):
            values.extend(talib.EMA(panel['close'][asset_index], timeperiod=period).tolist())
        add_leaf(f'EMA[{period}]', values)
    values = []
    for asset_index in range(TIER1_TALIB_ASSETS):
        values.extend(talib.RSI(panel['close'][asset_index], timeperiod=14).tolist())
    add_leaf('RSI[14]', values)
    upper_values, middle_values, lower_values = [], [], []
    for asset_index in range(TIER1_TALIB_ASSETS):
        upper, middle, lower = talib.BBANDS(
            panel['close'][asset_index], timeperiod=20, nbdevup=2, nbdevdn=2,
        )
        upper_values.extend(upper.tolist())
        middle_values.extend(middle.tolist())
        lower_values.extend(lower.tolist())
    add_leaf('BBANDS[20,2,2].upper', upper_values)
    add_leaf('BBANDS[20,2,2].middle', middle_values)
    add_leaf('BBANDS[20,2,2].lower', lower_values)
    values = []
    for asset_index in range(TIER1_TALIB_ASSETS):
        values.extend(talib.OBV(
            panel['close'][asset_index], panel['volume'][asset_index],
        ).tolist())
    add_leaf('OBV', values)
    slowk_values, slowd_values = [], []
    for asset_index in range(TIER1_TALIB_ASSETS):
        slowk, slowd = talib.STOCH(
            panel['high'][asset_index], panel['low'][asset_index], panel['close'][asset_index],
            fastk_period=14, slowk_period=3, slowk_matype=0,
            slowd_period=3, slowd_matype=0,
        )
        slowk_values.extend(slowk.tolist())
        slowd_values.extend(slowd.tolist())
    add_leaf('STOCH[14,3,3,matype=0].slowk', slowk_values)
    add_leaf('STOCH[14,3,3,matype=0].slowd', slowd_values)
    macd_values, signal_values, hist_values = [], [], []
    for asset_index in range(TIER1_TALIB_ASSETS):
        macd, signal, hist = talib.MACD(
            panel['close'][asset_index], fastperiod=12, slowperiod=26, signalperiod=9,
        )
        macd_values.extend(macd.tolist())
        signal_values.extend(signal.tolist())
        hist_values.extend(hist.tolist())
    add_leaf('MACD[12,26,9].macd', macd_values)
    add_leaf('MACD[12,26,9].signal', signal_values)
    add_leaf('MACD[12,26,9].hist', hist_values)
    values = []
    for asset_index in range(TIER1_TALIB_ASSETS):
        values.extend(talib.ADX(
            panel['high'][asset_index], panel['low'][asset_index], panel['close'][asset_index],
            timeperiod=14,
        ).tolist())
    add_leaf('ADX[14]', values)
    result['talib'] = {
        'version': getattr(talib, '__ta_version__', None).decode('utf-8')
        if isinstance(getattr(talib, '__ta_version__', None), bytes)
        else str(getattr(talib, '__ta_version__', None)),
        'input_digest': {
            key: _sha256_bytes(
                f'{panel[key].dtype.str}:{list(panel[key].shape)}:'.encode('utf-8')
                + panel[key].tobytes()
            )
            for key in ('close', 'high', 'low', 'volume')
        },
        'outputs': talib_outputs,
    }
    return result


def _score_block(scored, k):
    scores = {
        str(row['ts_code']): float(row['score'])
        for _, row in scored.iterrows()
    }
    ranking = [str(code) for code in scored['ts_code'].tolist()]
    return {
        'scores': scores,
        'ranking': ranking,
        'top_k': ranking[:k],
        'k': int(k),
        'n_scored': int(len(ranking)),
    }


def _tier2_in_transaction():
    """Read-only serving path inside a rolled-back transaction (T2)."""
    from django.conf import settings

    import torch

    from apps.etf_rotation import rotation_engine as engine
    from apps.etf_rotation import train_lightgbm as etf_lgb_trainer
    from apps.etf_rotation import train_lstm as etf_lstm_trainer
    from apps.etf_rotation.backtest_engine import DatabaseDataSource
    from apps.markets.models import Asset
    from apps.prediction import tasks_lightgbm as stock_lgb
    from apps.prediction import tasks_lstm as stock_lstm
    from apps.prediction.models_lightgbm import EnsembleWeightSnapshot

    pinned, _ = _fleet_assert()
    errors = []
    out = {
        'as_of': FIXED_AS_OF.isoformat(),
        'stock_panel': list(STOCK_PANEL),
    }

    asset_rows = list(
        Asset.objects.filter(symbol__in=STOCK_PANEL).values('id', 'symbol')
    )
    asset_by_symbol = {str(row['symbol']): int(row['id']) for row in asset_rows}
    missing_symbols = [symbol for symbol in STOCK_PANEL if symbol not in asset_by_symbol]
    if missing_symbols:
        raise StackLoadError(f'fixed stock panel assets missing: {missing_symbols}')
    out['stock_asset_ids'] = {symbol: asset_by_symbol[symbol] for symbol in STOCK_PANEL}
    asset_ids = [asset_by_symbol[symbol] for symbol in STOCK_PANEL]

    # Stock feature attribution layer + LightGBM predictions.
    try:
        feature_cache = {}
        features_out = {}
        for symbol in STOCK_PANEL:
            asset_id = asset_by_symbol[symbol]
            features = stock_lgb._extract_features_for_asset(
                asset_id, FIXED_AS_OF,
                missing_value_strategy=stock_lgb.MISSING_VALUE_STRATEGY_NATIVE_NAN,
                cache=feature_cache,
            )
            cleaned = {}
            for key, value in features.items():
                if value is None:
                    cleaned[key] = None
                else:
                    number = float(value)
                    cleaned[key] = None if math.isnan(number) else number
            features_out[symbol] = cleaned
        out['stock_features'] = features_out

        lgb_out = {}
        prediction_cache = {}
        for horizon in (3, 7, 30):
            horizon_out = {}
            for symbol in STOCK_PANEL:
                asset_id = asset_by_symbol[symbol]
                prediction = stock_lgb._predict_with_lightgbm(
                    asset_id, FIXED_AS_OF, horizon, cache=prediction_cache,
                )
                if prediction is None:
                    horizon_out[symbol] = None
                    continue
                raw_scores = prediction.get('raw_scores') or {}
                horizon_out[symbol] = {
                    'down': float(prediction['down_probability']),
                    'flat': float(prediction['flat_probability']),
                    'up': float(prediction['up_probability']),
                    'confidence': float(prediction['confidence']),
                    'label': str(prediction['predicted_label']),
                    'raw_down': _optional_float(raw_scores.get('down')),
                    'raw_flat': _optional_float(raw_scores.get('flat')),
                    'raw_up': _optional_float(raw_scores.get('up')),
                }
            lgb_out[str(horizon)] = horizon_out
        lgb_out['device'] = 'cpu'  # LightGBM serving runs on CPU
        out['stock_lgb'] = lgb_out
    except Exception as exc:  # noqa: BLE001 - record and fail the run, never write
        out['stock_lgb'] = {'error': f'{type(exc).__name__}: {exc}'}
        errors.append(f'tier2.stock_lgb: {type(exc).__name__}: {exc}')

    # Stock LSTM serving path (pinned version; primed asset ids like the daily task).
    try:
        version_row = pinned['stock_lstm']
        lstm_cache = {}
        stock_lstm._prime_lstm_inference_asset_ids(lstm_cache, FIXED_AS_OF, asset_ids)
        lstm_out = {}
        for horizon in (3, 7, 30):
            horizon_out = {}
            for symbol in STOCK_PANEL:
                asset_id = asset_by_symbol[symbol]
                prediction = stock_lstm._predict_with_lstm(
                    asset_id, FIXED_AS_OF, horizon,
                    model_version=version_row, cache=lstm_cache,
                )
                if prediction is None:
                    horizon_out[symbol] = None
                    continue
                raw_scores = prediction.get('raw_scores') or {}
                horizon_out[symbol] = {
                    'down': float(prediction['down_probability']),
                    'flat': float(prediction['flat_probability']),
                    'up': float(prediction['up_probability']),
                    'confidence': float(prediction['confidence']),
                    'label': _label_str(prediction['predicted_label']),
                    'raw_down': _optional_float(raw_scores.get('down')),
                    'raw_flat': _optional_float(raw_scores.get('flat')),
                    'raw_up': _optional_float(raw_scores.get('up')),
                }
            lstm_out[str(horizon)] = horizon_out
        lstm_out['device'] = 'cpu'  # stock LSTM serving is fixed CPU
        out['stock_lstm'] = lstm_out
    except Exception as exc:  # noqa: BLE001 - record and fail the run, never write
        out['stock_lstm'] = {'error': f'{type(exc).__name__}: {exc}'}
        errors.append(f'tier2.stock_lstm: {type(exc).__name__}: {exc}')

    # ETF cross-section and serving scorers.
    try:
        snapshots = DatabaseDataSource().snapshots(FIXED_AS_OF)
        if snapshots is None or len(snapshots) == 0:
            raise StackLoadError(f'no eligible ETFFeatureSnapshot rows on {FIXED_AS_OF}')
        pool_codes = sorted(str(code) for code in snapshots['ts_code'].tolist())
        out['etf_pool'] = {'size': int(len(snapshots)), 'codes': pool_codes}
        k = int(getattr(settings, 'ETF_MAX_POSITIONS', 3))

        lgb_predictor = etf_lgb_trainer.load_predictor_for_version(FLEET_ETF_LIGHTGBM)
        if lgb_predictor is None:
            raise StackLoadError(f'ETF LightGBM loader returned None ({FLEET_ETF_LIGHTGBM})')
        scored_lgb = engine.score_snapshots(
            snapshots, model_type='LIGHTGBM', momentum_lookback=ETF_MOMENTUM_LOOKBACK,
            lgb_predictor=lgb_predictor,
        )
        lgb_block = _score_block(scored_lgb, k)
        lgb_block['device'] = 'cpu'
        lgb_block['model_version'] = getattr(lgb_predictor, 'model_version', None)
        out['etf_lgb'] = lgb_block

        cuda_available = bool(torch.cuda.is_available())
        if not cuda_available:
            raise StackLoadError('torch.cuda.is_available() is False; CUDA evidence unavailable')
        lstm_cpu_predictor = None
        for label, device in (('etf_lstm_cpu', 'cpu'), ('etf_lstm_cuda', 'cuda')):
            predictor = etf_lstm_trainer.load_predictor_for_version(
                FLEET_ETF_LSTM, device=device,
            )
            if predictor is None:
                raise StackLoadError(
                    f'ETF LSTM loader returned None ({FLEET_ETF_LSTM}, device={device})'
                )
            if device == 'cpu':
                lstm_cpu_predictor = predictor
            scored = engine.score_snapshots(
                snapshots, model_type='LSTM', momentum_lookback=ETF_MOMENTUM_LOOKBACK,
                lstm_predictor=predictor,
            )
            block = _score_block(scored, k)
            block['device'] = device
            block['model_version'] = getattr(predictor, 'model_version', None)
            out[label] = block

        ensemble_row = pinned['etf_ensemble']
        ensemble_metadata = dict(ensemble_row.metadata or {})
        engine_weights = dict(ensemble_metadata.get('engine_weights') or {})
        weights_source = 'ETF_ENSEMBLE.metadata.engine_weights'
        if not engine_weights:
            engine_weights = dict(engine.DEFAULT_ENSEMBLE_WEIGHTS)
            weights_source = 'rotation_engine.DEFAULT_ENSEMBLE_WEIGHTS'
        scored_ensemble = engine.score_snapshots(
            snapshots, model_type='ENSEMBLE', momentum_lookback=ETF_MOMENTUM_LOOKBACK,
            lgb_predictor=lgb_predictor, lstm_predictor=lstm_cpu_predictor,
            ensemble_weights=engine_weights,
        )
        ensemble_block = _score_block(scored_ensemble, k)
        rotation_meta = dict(getattr(scored_ensemble, 'attrs', {}).get('rotation') or {})
        ensemble_meta = dict(rotation_meta.get('ensemble') or {})
        final_weights = {
            str(name): float(value)
            for name, value in (ensemble_meta.get('final_weights') or {}).items()
        }
        ensemble_block.update({
            'device': 'cpu',
            'weights_engine': {str(name): float(value) for name, value in engine_weights.items()},
            'weights_source': weights_source,
            'final_weights': final_weights,
        })
        out['etf_ensemble'] = ensemble_block

        snapshot_row = EnsembleWeightSnapshot.objects.filter(
            date=ENSEMBLE_WEIGHT_SNAPSHOT_DATE,
        ).values(
            'date', 'lightgbm_weight', 'lstm_weight', 'heuristic_weight',
            'basis_lookback_days', 'basis_metrics',
        ).first()
        if snapshot_row is None:
            out['ensemble_weights_snapshot'] = {'present': False}
        else:
            out['ensemble_weights_snapshot'] = {
                'present': True,
                'date': snapshot_row['date'].isoformat(),
                'lightgbm_weight': str(snapshot_row['lightgbm_weight']),
                'lstm_weight': str(snapshot_row['lstm_weight']),
                'heuristic_weight': str(snapshot_row['heuristic_weight']),
                'basis_lookback_days': int(snapshot_row['basis_lookback_days']),
                'basis_metrics': snapshot_row['basis_metrics'],
            }
        out['ensemble_latest_json'] = _read_ensemble_latest()
    except Exception as exc:  # noqa: BLE001 - record and fail the run, never write
        out['etf_error'] = f'{type(exc).__name__}: {exc}'
        errors.append(f'tier2.etf: {type(exc).__name__}: {exc}')

    return {
        'tier2': out,
        'errors': errors,
        'registry_fingerprint_after': _registry_fingerprint(),
    }


def _run_tier2():
    from apps.backtest.decision_replay import run_in_rolled_back_transaction

    return run_in_rolled_back_transaction(_tier2_in_transaction)


def generate_report():
    """Build one stack report; returns ``(report, exit_code)`` and never raises for load errors."""
    errors = []
    report = {
        'format': REPORT_FORMAT,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'stack': {},
        'tier0_load': {},
        'tier1_numeric': {},
        'tier2_serving': {},
        'integrity': {},
        'errors': errors,
    }

    try:
        _ensure_artifact_cache()
        manifest_before = _collect_artifact_manifest()
    except Exception as exc:  # noqa: BLE001 - report load failure as exit 3
        errors.append(f'artifact_manifest: {type(exc).__name__}: {exc}')
        try:
            report['stack'] = _build_stack_fingerprint()
        except Exception as inner:  # noqa: BLE001
            errors.append(f'stack_fingerprint: {type(inner).__name__}: {inner}')
        return report, 3

    try:
        stack_fingerprint = _build_stack_fingerprint()
    except Exception as exc:  # noqa: BLE001
        errors.append(f'stack_fingerprint: {type(exc).__name__}: {exc}')
        stack_fingerprint = {}
    stack_fingerprint['artifact_sha256'] = manifest_before
    report['stack'] = stack_fingerprint

    tier0_ok = True
    try:
        report['tier0_load'] = _run_tier0()
    except Exception as exc:  # noqa: BLE001
        tier0_ok = False
        report['tier0_load'] = {'error': f'{type(exc).__name__}: {exc}'}
        errors.append(f'tier0_load: {type(exc).__name__}: {exc}')

    if tier0_ok:
        try:
            report['tier1_numeric'] = _run_tier1()
        except Exception as exc:  # noqa: BLE001
            report['tier1_numeric'] = {'error': f'{type(exc).__name__}: {exc}'}
            errors.append(f'tier1_numeric: {type(exc).__name__}: {exc}')

        try:
            tier2_result = _run_tier2()
            report['tier2_serving'] = tier2_result['tier2']
            errors.extend(tier2_result['errors'])
            registry_after = tier2_result['registry_fingerprint_after']
        except Exception as exc:  # noqa: BLE001
            report['tier2_serving'] = {'error': f'{type(exc).__name__}: {exc}'}
            errors.append(f'tier2_serving: {type(exc).__name__}: {exc}')
            registry_after = None
    else:
        registry_after = None

    try:
        manifest_after = _collect_artifact_manifest()
    except Exception as exc:  # noqa: BLE001
        manifest_after = None
        errors.append(f'artifact_manifest_after: {type(exc).__name__}: {exc}')

    registry_before = (
        report['tier0_load'].get('registry_fingerprint_before')
        if isinstance(report.get('tier0_load'), dict) else None
    )
    unchanged = manifest_after is not None and manifest_before == manifest_after
    if manifest_after is not None and not unchanged:
        errors.append('artifact sha256 manifest changed during the run')
    registry_unchanged = (
        registry_before is not None and registry_before == registry_after
    )
    if registry_before is not None and not registry_unchanged:
        errors.append('registry fingerprint changed during the run; rerun the campaign')

    report['integrity'] = {
        'sha256_before': manifest_before,
        'sha256_after': manifest_after,
        'unchanged': bool(unchanged),
        'registry_fingerprint_before': registry_before,
        'registry_fingerprint_after': registry_after,
        'registry_unchanged': bool(registry_unchanged),
    }
    return report, (0 if not errors else 3)


# ---------------------------------------------------------------------------
# Self-test: synthetic report + negative controls (no DB, no GPU)
# ---------------------------------------------------------------------------


def _build_self_test_report():
    """A small but structurally complete report used by ``--self-test`` and unit tests."""
    manifest = {'models/example/model.pkl': 'a' * 64, 'models/ensemble/latest.json': None}
    encoded = encode_array([0.1, 0.2, 0.7, 0.3, 0.3, 0.4])
    labels = ['UP', 'FLAT']
    score_encoded = encode_array([0.9, 0.8, 0.7, 0.6, 0.5, 0.4])
    talib_encoded = encode_array([float('nan'), 1.0, 2.0, 3.0])
    top_k = {'2030-01-01': ['T0000.SZ', 'T0001.SZ', 'T0002.SZ']}
    registry_fingerprint = {
        'ModelVersion:LSTM': {'count': 1, 'max_id': 1, 'max_updated_at': '2026-12-25T00:00:00+00:00'},
    }
    report = {
        'format': REPORT_FORMAT,
        'generated_at': '2026-12-26T00:00:00+00:00',
        'stack': {
            'python': {'version': '3.12.3', 'implementation': 'CPython', 'version_info': [3, 12, 3]},
            'packages': {'lightgbm': '4.7.0'},
            'torch': {
                '__version__': '2.16.0', 'version_cuda': '13.2', 'cuda_available': True,
                'device_name': 'Test GPU', 'compute_capability': [12, 0], 'device_count': 1,
                'cudnn_version': 92801, 'matmul_allow_tf32': False, 'cudnn_allow_tf32': True,
            },
            'talib': {'__ta_version__': '0.8.4'},
            'artifact_sha256': copy.deepcopy(manifest),
        },
        'tier0_load': {
            'registry': {
                'active_check': 'ok',
                'expected_versions': {'LSTM': ['lstm-x']},
                'actual_versions': {'LSTM': ['lstm-x']},
            },
            'stock_lgb': {
                horizon: {
                    'version': f'lgb-{horizon}d', 'status': 'ok',
                    'feature_names': ['f1', 'f2'], 'feature_count': 2,
                    'horizon_days': int(horizon), 'missing_value_strategy': 'native_nan',
                    'booster_class': 'Booster', 'scaler_class': 'StandardScaler',
                    'calibrator_class': 'IdentityCalibrator', 'booster_num_feature': 2,
                    'model_string_sha256': 'b' * 64, 'metadata_version': f'lgb-{horizon}d',
                }
                for horizon in ('3', '7', '30')
            },
            'stock_lstm': {
                'version': 'lstm-x', 'status': 'ok',
                'horizons': {
                    horizon: {
                        'status': 'ok', 'feature_names': ['f1', 'f2'], 'feature_count': 2,
                        'sequence_length': 2, 'hidden_size': 4, 'num_layers': 2, 'dropout': 0.2,
                        'missing_value_strategy': 'mask_and_zero_impute',
                        'state_dict_digest': 'c' * 64,
                        'state_dict_tensors': {'lstm.weight': {'dtype': 'torch.float32', 'shape': [4, 2], 'sha256': 'd' * 64}},
                        'scaler_mean_sha256': 'e' * 64, 'scaler_scale_sha256': 'f' * 64,
                    }
                    for horizon in ('3', '7', '30')
                },
            },
            'etf_lgb': {
                'version': 'etf-lgb-x', 'status': 'ok', 'feature_names': ['f1', 'f2'],
                'objective': 'lambdarank', 'horizon_days': 20, 'booster_class': 'Booster',
            },
            'etf_lstm': {
                'version': 'etf-lstm-x', 'status': 'ok', 'feature_names': ['f1', 'f2'],
                'base_feature_names': ['f1', 'f2'], 'sequence_length': 2, 'hidden_size': 4,
                'num_layers': 2, 'dropout': 0.2, 'horizon_days': 20,
                'loss_mode': 'bce_top_bucket', 'state_dict_digest': '1' * 64,
                'state_dict_tensors': {'lstm.weight': {'dtype': 'torch.float32', 'shape': [4, 2], 'sha256': '2' * 64}},
            },
            'ensemble': {
                'version': 'ensemble-x', 'status': 'ok', 'snapshot_date': '2026-11-09',
                'metadata_weights': {'lightgbm': '0.3', 'lstm': '0.3', 'heuristic': '0.4'},
                'latest_json': {'present': False, 'sha256': None, 'text': None, 'parsed': None},
            },
            'etf_ensemble': {
                'version': 'etf-ensemble-x', 'status': 'ok', 'db_only': True,
                'weights': {'ETF_LIGHTGBM': 0.5, 'ETF_LSTM': 0.5},
                'engine_weights': {'LIGHTGBM': 0.5, 'LSTM': 0.5},
                'members': {'ETF_LIGHTGBM': {'version': 'etf-lgb-x'}},
            },
        },
        'tier1_numeric': {
            'seed': TIER1_SEED,
            'stock_lgb': {
                horizon: {
                    'version': f'lgb-{horizon}d', 'input_digest': '3' * 64,
                    'model_string': 'model text', 'model_string_sha256': 'b' * 64,
                    'raw': copy.deepcopy(encoded), 'calibrated': copy.deepcopy(encoded),
                    'labels': list(labels),
                }
                for horizon in ('3', '7', '30')
            },
            'stock_lstm': {
                horizon: {
                    'version': 'lstm-x', 'input_digest': '4' * 64,
                    'state_dict_digest': 'c' * 64,
                    'state_dict_tensors': {'lstm.weight': {'dtype': 'torch.float32', 'shape': [4, 2], 'sha256': 'd' * 64}},
                    'probabilities': copy.deepcopy(encoded), 'labels': list(labels),
                }
                for horizon in ('3', '7', '30')
            },
            'etf_lgb': {
                'version': 'etf-lgb-x', 'input_digest': '5' * 64,
                'dates': ['2030-01-01'] * 6, 'ts_codes': [f'T{i:04d}.SZ' for i in range(6)],
                'scores': copy.deepcopy(score_encoded),
                'top_k': copy.deepcopy(top_k),
            },
            'talib': {
                'version': '0.8.4',
                'input_digest': {'close': '6' * 64},
                'outputs': {'SMA[5]': copy.deepcopy(talib_encoded)},
            },
        },
        'tier2_serving': {
            'as_of': FIXED_AS_OF.isoformat(),
            'stock_panel': ['X', 'Y'],
            'stock_asset_ids': {'X': 1, 'Y': 2},
            'stock_features': {
                'X': {'rsi': 50.0, 'mom_5d': None},
                'Y': {'rsi': 55.0, 'mom_5d': 0.01},
            },
            'stock_lgb': {
                horizon: {
                    symbol: {
                        'down': 0.2, 'flat': 0.5, 'up': 0.3, 'confidence': 0.5,
                        'label': 'FLAT', 'raw_down': 0.2, 'raw_flat': 0.5, 'raw_up': 0.3,
                    }
                    for symbol in ('X', 'Y')
                }
                for horizon in ('3', '7', '30')
            },
            'stock_lstm': {
                horizon: {
                    symbol: {
                        'down': 0.25, 'flat': 0.45, 'up': 0.3, 'confidence': 0.45,
                        'label': 'FLAT', 'raw_down': 0.1, 'raw_flat': 0.2, 'raw_up': 0.3,
                    }
                    for symbol in ('X', 'Y')
                }
                for horizon in ('3', '7', '30')
            },
            'etf_pool': {'size': 2, 'codes': ['T0000.SZ', 'T0001.SZ']},
            'etf_lgb': {
                'scores': {'T0000.SZ': 0.9, 'T0001.SZ': 0.8},
                'ranking': ['T0000.SZ', 'T0001.SZ'],
                'top_k': ['T0000.SZ', 'T0001.SZ'], 'k': 3,
                'device': 'cpu',
            },
            'etf_lstm_cpu': {
                'scores': {'T0000.SZ': 0.7, 'T0001.SZ': 0.6},
                'ranking': ['T0000.SZ', 'T0001.SZ'],
                'top_k': ['T0000.SZ', 'T0001.SZ'], 'k': 3, 'device': 'cpu',
            },
            'etf_lstm_cuda': {
                'scores': {'T0000.SZ': 0.7, 'T0001.SZ': 0.6},
                'ranking': ['T0000.SZ', 'T0001.SZ'],
                'top_k': ['T0000.SZ', 'T0001.SZ'], 'k': 3, 'device': 'cuda',
            },
            'etf_ensemble': {
                'scores': {'T0000.SZ': 0.95, 'T0001.SZ': 0.85},
                'ranking': ['T0000.SZ', 'T0001.SZ'],
                'top_k': ['T0000.SZ', 'T0001.SZ'], 'k': 3,
                'weights_engine': {'LIGHTGBM': 0.5, 'LSTM': 0.5},
                'weights_source': 'ETF_ENSEMBLE.metadata.engine_weights',
                'final_weights': {'LIGHTGBM': 0.5, 'LSTM': 0.5},
            },
            'ensemble_weights_snapshot': {
                'present': True, 'date': '2026-11-09',
                'lightgbm_weight': '0.3', 'lstm_weight': '0.3', 'heuristic_weight': '0.4',
                'basis_lookback_days': 60, 'basis_metrics': {'lightgbm_accuracy': 0.5},
            },
            'ensemble_latest_json': {'present': False, 'sha256': None, 'text': None, 'parsed': None},
        },
        'integrity': {
            'sha256_before': copy.deepcopy(manifest),
            'sha256_after': copy.deepcopy(manifest),
            'unchanged': True,
            'registry_fingerprint_before': copy.deepcopy(registry_fingerprint),
            'registry_fingerprint_after': copy.deepcopy(registry_fingerprint),
            'registry_unchanged': True,
        },
        'errors': [],
    }
    return report


def _self_test_set_value(report, path, value):
    target = report
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


def _self_test_set_array_value(report, path, index, value):
    target = report
    for key in path[:-1]:
        target = target[key]
    encoded = target[path[-1]]
    encoded['values'][index] = value
    encoded['nan_mask'] = _pack_nan_mask(encoded['values'])


def run_self_test():
    """Prove the comparator fails when it must; returns a summary or raises CommandError."""
    base = _build_self_test_report()
    cases = []

    def expect(name, old_report, new_report, *, equivalent, expect_error=False,
               expect_drift=None):
        outcome = compare_reports(old_report, new_report)
        problems = []
        if outcome['equivalent'] is not equivalent:
            problems.append(f"equivalent={outcome['equivalent']} expected {equivalent}")
        if expect_error and not outcome['errors']:
            problems.append('expected structural errors, got none')
        if expect_error is False and outcome['errors']:
            problems.append(f"unexpected errors: {outcome['errors']}")
        if expect_drift is not None:
            if expect_drift not in outcome['drift']:
                problems.append(
                    f'expected drift check {expect_drift!r}, got {outcome["drift"]}'
                )
        cases.append({
            'name': name, 'passed': not problems, 'problems': problems,
            'equivalent': outcome['equivalent'], 'errors': outcome['errors'][:3],
            'drift': outcome['drift'][:5],
        })

    identical_old = copy.deepcopy(base)
    identical_new = copy.deepcopy(base)
    expect('identical reports compare equivalent', identical_old, identical_new,
           equivalent=True)

    # 1. Perturbed calibrated probability beyond 1e-9 must be caught.
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_array_value(
        old_report, ['tier1_numeric', 'stock_lgb', '3', 'calibrated'], 0, 0.5,
    )
    _self_test_set_array_value(
        new_report, ['tier1_numeric', 'stock_lgb', '3', 'calibrated'], 0,
        0.5 + 10 * TOL_STOCK_LGB_PROB,
    )
    expect('perturbed probability beyond tolerance is caught', old_report, new_report,
           equivalent=False, expect_drift='tier1.stock_lgb.3.calibrated.max_abs_diff')

    # 2. NaN mask difference must be caught (hard criterion).
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_array_value(
        old_report, ['tier1_numeric', 'talib', 'outputs', 'SMA[5]'], 1, 1.0,
    )
    _self_test_set_array_value(
        new_report, ['tier1_numeric', 'talib', 'outputs', 'SMA[5]'], 1, None,
    )
    expect('NaN mask difference is caught', old_report, new_report,
           equivalent=False, expect_drift='tier1.talib.SMA[5].nan_mask')

    # 3. Artifact sha256 change must be caught.
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_value(
        new_report, ['stack', 'artifact_sha256', 'models/example/model.pkl'], '9' * 64,
    )
    expect('artifact sha256 change is caught', old_report, new_report,
           equivalent=False, expect_drift='stack.artifact_sha256')

    # 4. Label change must be caught.
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_value(
        new_report, ['tier1_numeric', 'stock_lgb', '3', 'labels'], ['DOWN', 'FLAT'],
    )
    expect('label change is caught', old_report, new_report,
           equivalent=False, expect_drift='tier1.stock_lgb.3.labels')

    # 5. Top-K change must be caught.
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_value(
        new_report, ['tier2_serving', 'etf_lgb', 'top_k'], ['T0000.SZ', 'T9999.SZ'],
    )
    expect('top-K change is caught', old_report, new_report,
           equivalent=False, expect_drift='tier2.etf_lgb.top_k_sets')

    # 6. Missing key must be reported as an error, not silently skipped.
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    del new_report['tier1_numeric']['stock_lgb']['3']['raw']
    expect('missing key produces an error', old_report, new_report,
           equivalent=False, expect_error=True)

    # 7. Tolerance boundary: exactly equal passes; just above fails.
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_array_value(
        old_report, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0, 0.0,
    )
    _self_test_set_array_value(
        new_report, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0, TOL_STOCK_LGB_PROB,
    )
    expect('exact tolerance boundary passes', old_report, new_report, equivalent=True)

    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_array_value(
        old_report, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0, 0.0,
    )
    _self_test_set_array_value(
        new_report, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0,
        TOL_STOCK_LGB_PROB * 1.0001,
    )
    expect('slightly above tolerance fails', old_report, new_report,
           equivalent=False, expect_drift='tier1.stock_lgb.3.raw.max_abs_diff')

    # 8. Model text drift must be caught even at bit-identical probabilities.
    old_report = copy.deepcopy(base)
    new_report = copy.deepcopy(base)
    _self_test_set_value(
        new_report, ['tier1_numeric', 'stock_lgb', '3', 'model_string'], 'model text (drifted)',
    )
    expect('model_to_string drift is caught', old_report, new_report,
           equivalent=False, expect_drift='tier1.stock_lgb.3.model_string')

    failures = [case for case in cases if not case['passed']]
    summary = {
        'self_test': 'ok' if not failures else 'failed',
        'cases': cases,
    }
    if failures:
        raise CommandError(
            f'self-test failed: {[case["name"] for case in failures]}', returncode=1,
        )
    return summary


# ---------------------------------------------------------------------------
# Management command
# ---------------------------------------------------------------------------


def _write_json(path, payload):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write('\n')


class Command(BaseCommand):
    # The self-test and compare paths must not touch the database; skipping system checks
    # keeps ``--self-test`` usable from a SimpleTestCase (no test DB).
    requires_system_checks = []

    help = (
        'Produce a stack-equivalence JSON report (or compare two reports / run the '
        'comparator self-test). Exit 0 equivalent, 2 tolerance drift, 3 load failure.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--output', default=None,
            help='Write the JSON report to this path (stdout when omitted).',
        )
        parser.add_argument(
            '--compare', nargs=2, default=None, metavar=('OLD_JSON', 'NEW_JSON'),
            help='Compare two reports produced by old and new stacks.',
        )
        parser.add_argument(
            '--self-test', action='store_true',
            help='Exercise the comparator with injected failures; no DB or GPU is touched.',
        )

    def handle(self, *args, **options):
        if options.get('self_test'):
            summary = run_self_test()
            self.stdout.write(json.dumps(summary, indent=2, sort_keys=True))
            return

        if options.get('compare'):
            old_path, new_path = options['compare']
            try:
                with open(old_path, 'r', encoding='utf-8') as handle:
                    old_report = json.load(handle)
                with open(new_path, 'r', encoding='utf-8') as handle:
                    new_report = json.load(handle)
            except Exception as exc:  # noqa: BLE001 - report parse/read failure as exit 3
                raise CommandError(
                    f'failed to load comparison input: {type(exc).__name__}: {exc}',
                    returncode=3,
                ) from exc
            result = compare_reports(old_report, new_report)
            if options.get('output'):
                _write_json(options['output'], result)
            self.stdout.write(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
            if result['errors']:
                raise CommandError(
                    f'comparison could not be evaluated ({len(result["errors"])} error(s)): '
                    + '; '.join(result['errors'][:5]),
                    returncode=3,
                )
            if result['drift']:
                raise CommandError(
                    f'tolerance drift in {len(result["drift"])} check(s): '
                    + ', '.join(result['drift'][:10]),
                    returncode=2,
                )
            self.stdout.write(self.style.SUCCESS(f'{len(result["checks"])} checks passed.'))
            return

        report, exit_code = generate_report()
        if options.get('output'):
            _write_json(options['output'], report)
            self.stdout.write(
                f'wrote {options["output"]} (errors={len(report.get("errors") or [])})'
            )
        else:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False))
        if exit_code:
            raise CommandError(
                f'equivalence run failed with exit {exit_code}: '
                + '; '.join((report.get('errors') or [])[:5]),
                returncode=exit_code,
            )
