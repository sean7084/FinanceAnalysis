"""Read-only replay defaults for the 模拟持仓 page's stock replay panel.

The preset is cloned from the STK-10 preregistered run's parameters (identified by its
preregistration digest). Provenance-scoped keys are stripped because they describe that
specific computation, not the strategy: cloning them would make a new replay claim
someone else's preregistration and share its signal cache. The model artifact id and
version stay, so the replay is pinned to the same lightgbm model.
"""
from django.conf import settings

from apps.backtest.models import BacktestRun
from apps.core.date_contract import STOCK_BACKTEST_START

from .models import StockLedgerConfig

PREREGISTRATION_DIGEST = '504688d8bfb1'
STRIPPED_PARAMETER_KEYS = (
    'preregistration_digest',
    'matrix_signal_cache_key',
    'compare_backtest_run_id',
    'allow_pre_contract_history',
    'model_provenance',
)
REQUIRED_PARAMETER_KEYS = ('top_n', 'horizon_days', 'up_threshold')


def _preset_anchor():
    """The row whose parameters the preset clones: the designated replay run, else the
    newest completed run carrying the STK-10 preregistration digest."""
    configured_id = int(getattr(settings, 'STOCK_SIM_REPLAY_BACKTEST_ID', 0) or 0)
    if configured_id:
        run = BacktestRun.objects.filter(
            pk=configured_id, status=BacktestRun.Status.COMPLETED,
        ).first()
        if run is not None:
            return run
    for run in BacktestRun.objects.filter(status=BacktestRun.Status.COMPLETED).order_by('-id'):
        if (run.parameters or {}).get('preregistration_digest') == PREREGISTRATION_DIGEST:
            return run
    return None


def _live_capital_base():
    config = StockLedgerConfig.objects.filter(singleton_key='default').first()
    if config is not None:
        return float(config.capital_base)
    return float(StockLedgerConfig().capital_base)


def build_stock_replay_config():
    """The replay preset, the first-round defaults and the designated default run."""
    anchor = _preset_anchor()
    preset = None
    source = None
    message = None
    if anchor is not None:
        raw = dict(anchor.parameters or {})
        for key in STRIPPED_PARAMETER_KEYS:
            raw.pop(key, None)
        if all(raw.get(key) is not None for key in REQUIRED_PARAMETER_KEYS):
            preset = raw
            source = {
                'kind': 'backtest_run',
                'run_id': anchor.id,
                'name': anchor.name,
                'status': anchor.status,
            }
        else:
            message = 'The replay preset anchor is missing required strategy parameters.'
    else:
        message = 'No STK-10 preregistered run found; a replay needs explicit strategy parameters.'

    return {
        'asset': 'stock',
        'preset_source': source,
        'preset_parameters': preset,
        'defaults': {
            'initial_capital': int(getattr(settings, 'SIM_REPLAY_CAPITAL_DEFAULT', 400_000)),
            'start_date': str(getattr(settings, 'SIM_REPLAY_START_DEFAULT', '2026-01-01')),
            'end_date': str(getattr(settings, 'SIM_REPLAY_END_DEFAULT', '2026-10-23')),
        },
        'benchmark_code': '000905.SH',
        'default_run_id': int(getattr(settings, 'STOCK_SIM_REPLAY_BACKTEST_ID', 0) or 0) or None,
        'date_contract_floor': STOCK_BACKTEST_START.isoformat(),
        'live_capital_base': _live_capital_base(),
        'message': message,
    }
