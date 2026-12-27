"""Read-only replay defaults for the 模拟持仓 page's ETF replay panel.

The preset is the live production signal's own configuration mapped onto the writable
fields of the ETF backtest create endpoint, so a replay run reproduces the book the live
ledger trades. Nothing here writes; with no production signal the preset falls back to
the settings defaults and says so in ``message``.
"""
from django.conf import settings

from apps.core.date_contract import ETF_BACKTEST_START

from .models import ETFRotationSignal

REPLAY_PRESET_FIELDS = (
    'rebalance_frequency',
    'max_positions',
    'momentum_lookback',
    'absolute_momentum_filter',
    'weighting',
    'defensive_asset',
    'dedup_track_index',
    'max_per_category',
    'model_type',
)

_CONFIG_KEYS = (
    'max_positions',
    'momentum_lookback',
    'absolute_momentum_filter',
    'weighting',
    'defensive_asset',
    'dedup_track_index',
    'max_per_category',
)


def _default_preset():
    return {
        'rebalance_frequency': 'MONTHLY',
        'max_positions': int(getattr(settings, 'ETF_MAX_POSITIONS', 3)),
        'momentum_lookback': 60,
        'absolute_momentum_filter': True,
        'weighting': str(getattr(settings, 'ETF_WEIGHTING', 'score')),
        'defensive_asset': str(getattr(settings, 'ETF_DEFENSIVE_ASSET', '511880.SH')),
        'dedup_track_index': bool(getattr(settings, 'ETF_DEDUP_TRACK_INDEX', True)),
        'max_per_category': int(getattr(settings, 'ETF_MAX_PER_CATEGORY', 2)),
        'model_type': 'RULE',
    }


def build_etf_replay_config():
    """The replay preset, the first-round defaults and the designated default run."""
    signal = (
        ETFRotationSignal.objects.filter(signal_type='MONTHLY')
        .exclude(arm='SHADOW')
        .order_by('-date', '-id')
        .first()
    )
    preset = _default_preset()
    source = None
    message = None
    if signal is not None:
        config = (signal.metadata or {}).get('config') or {}
        preset['rebalance_frequency'] = signal.signal_type or preset['rebalance_frequency']
        preset['model_type'] = signal.model_type or preset['model_type']
        for key in _CONFIG_KEYS:
            if config.get(key) is not None:
                preset[key] = config[key]
        source = {
            'kind': 'live_signal',
            'signal_id': signal.id,
            'date': signal.date.isoformat(),
            'signal_type': signal.signal_type,
            'model_type': signal.model_type,
        }
    else:
        message = 'No production ETF signal yet; the preset falls back to the settings defaults.'

    return {
        'asset': 'etf',
        'preset_source': source,
        'preset_parameters': {key: preset.get(key) for key in REPLAY_PRESET_FIELDS},
        'defaults': {
            'initial_capital': int(getattr(settings, 'SIM_REPLAY_CAPITAL_DEFAULT', 400_000)),
            'start_date': str(getattr(settings, 'SIM_REPLAY_START_DEFAULT', '2026-01-01')),
            'end_date': str(getattr(settings, 'SIM_REPLAY_END_DEFAULT', '2026-10-23')),
        },
        'benchmark_code': str(getattr(settings, 'ETF_BENCHMARK_CODE', 'H00905.CSI')),
        'default_run_id': int(getattr(settings, 'ETF_SIM_REPLAY_BACKTEST_ID', 0) or 0) or None,
        'date_contract_floor': ETF_BACKTEST_START.isoformat(),
        'live_capital_base': int(getattr(settings, 'ETF_SIM_CAPITAL_BASE', 0) or 0),
        'message': message,
    }
