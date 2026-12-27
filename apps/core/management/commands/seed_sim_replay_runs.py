"""Seed the first-round 模拟持仓 replay runs (one per asset class).

Creates a fresh backtest run from the replay preset with the first-round capital and
window, going through the same serializer / fingerprint-dedupe / concurrency guards the
API create endpoint uses. Enqueue-only: a worker on the ``backtest`` / ``etf-rotation``
queue must be running. The command never edits .env; it prints the two settings lines
for the operator to paste. ``--dry-run`` validates the payload without creating or
queueing anything.
"""
from datetime import date, datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from rest_framework.exceptions import ValidationError as DRFValidationError


class Command(BaseCommand):
    help = 'Create the first-round 模拟持仓 replay backtest runs from the replay presets.'

    def add_arguments(self, parser):
        parser.add_argument('--asset', choices=['etf', 'stock', 'both'], default='both')
        parser.add_argument('--capital', type=float, default=None,
                            help='Replay capital (default: SIM_REPLAY_CAPITAL_DEFAULT).')
        parser.add_argument('--start', default=None, help='YYYY-MM-DD (default: SIM_REPLAY_START_DEFAULT).')
        parser.add_argument('--end', default=None, help='YYYY-MM-DD (default: SIM_REPLAY_END_DEFAULT).')
        parser.add_argument('--force', action='store_true',
                            help='Create a new run even when a same-named run already exists.')
        parser.add_argument('--dry-run', action='store_true',
                            help='Validate and print the payloads without creating or queueing.')

    def handle(self, *args, **options):
        assets = ['etf', 'stock'] if options['asset'] == 'both' else [options['asset']]
        capital = (
            options['capital'] if options['capital'] is not None
            else float(settings.SIM_REPLAY_CAPITAL_DEFAULT)
        )
        start = self._parse_date(options['start'] or settings.SIM_REPLAY_START_DEFAULT, '--start')
        end = self._parse_date(options['end'] or settings.SIM_REPLAY_END_DEFAULT, '--end')
        if capital <= 0:
            raise CommandError('--capital must be positive.')
        if start > end:
            raise CommandError('--start must not be after --end.')
        if end > timezone.localdate():
            raise CommandError(
                f'--end {end.isoformat()} is in the future; the backtest engines reject future ends.'
            )
        for asset in assets:
            if asset == 'etf':
                self._seed_etf(start, end, capital, force=options['force'], dry_run=options['dry_run'])
            else:
                self._seed_stock(start, end, capital, force=options['force'], dry_run=options['dry_run'])

    @staticmethod
    def _parse_date(value, flag):
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        try:
            return date.fromisoformat(str(value))
        except ValueError as error:
            raise CommandError(f'{flag} is not a YYYY-MM-DD date: {value!r}') from error

    def _seed_etf(self, start, end, capital, *, force, dry_run):
        from apps.etf_rotation import views as etf_views
        from apps.etf_rotation.models import ETFRotationBacktest
        from apps.etf_rotation.replay_config import build_etf_replay_config
        from apps.etf_rotation.serializers import ETFRotationBacktestSerializer

        preset = build_etf_replay_config()['preset_parameters']
        if not preset:
            raise CommandError('No ETF replay preset is available.')
        name = f'sim-replay-etf-{start.isoformat()}-{end.isoformat()}'
        existing = (
            ETFRotationBacktest.objects.filter(name=name)
            .exclude(status=ETFRotationBacktest.Status.FAILED)
            .order_by('-id').first()
        )
        if existing is not None and not force:
            self._report_existing('ETF', existing.id, 'ETF_SIM_REPLAY_BACKTEST_ID')
            return
        payload = {
            'name': name,
            'start_date': start,
            'end_date': end,
            'initial_capital': float(capital),
        }
        payload.update(preset)
        serializer = ETFRotationBacktestSerializer(data=payload)
        try:
            serializer.is_valid(raise_exception=True)
        except DRFValidationError as error:
            raise CommandError(f'ETF replay payload rejected: {error.detail}') from error
        if dry_run:
            self.stdout.write(f'[dry-run] ETF replay payload: {payload}')
            return

        candidate = ETFRotationBacktest(**serializer.validated_data)
        config = etf_views._backtest_config_for(candidate)
        duplicate = etf_views._find_in_flight_duplicate(config)
        if duplicate is not None:
            self.stdout.write(f'ETF: an identical in-flight run exists (#{duplicate.id}); reusing it.')
            self._print_env_line('ETF_SIM_REPLAY_BACKTEST_ID', duplicate.id)
            return
        in_flight = ETFRotationBacktest.objects.filter(
            status__in=etf_views._ETF_INFLIGHT_STATUSES,
        ).count()
        cap = etf_views._etf_max_concurrent_backtests()
        if in_flight >= cap:
            raise CommandError(
                f'ETF concurrency cap reached ({in_flight}/{cap}); '
                'ETF_MAX_CONCURRENT_BACKTESTS refuses a new run until one finishes.'
            )
        run = serializer.save(parameters=config.to_parameters())
        etf_views._queue_etf_rotation_run(run)
        self.stdout.write(f'ETF: queued replay run #{run.id} ({name}).')
        self._print_env_line('ETF_SIM_REPLAY_BACKTEST_ID', run.id)

    def _seed_stock(self, start, end, capital, *, force, dry_run):
        from apps.backtest import views as backtest_views
        from apps.backtest.models import BacktestRun
        from apps.backtest.serializers import BacktestRunSerializer
        from apps.prediction.models_lightgbm import LightGBMModelArtifact
        from apps.stock_ledger.replay_config import build_stock_replay_config

        preset = build_stock_replay_config()['preset_parameters']
        if not preset:
            raise CommandError(
                'No stock replay preset is available (no STK-10 preregistered run found).'
            )
        artifact_id = preset.get('lightgbm_model_artifact_id')
        if artifact_id is not None:
            artifact = LightGBMModelArtifact.objects.filter(pk=int(artifact_id)).first()
            if artifact is None or artifact.status != LightGBMModelArtifact.Status.READY:
                raise CommandError(
                    f'lightgbm artifact {artifact_id} is not READY; the run would fail closed.'
                )
        name = f'sim-replay-stock-{start.isoformat()}-{end.isoformat()}'
        existing = (
            BacktestRun.objects.filter(name=name)
            .exclude(status=BacktestRun.Status.FAILED)
            .order_by('-id').first()
        )
        if existing is not None and not force:
            self._report_existing('STOCK', existing.id, 'STOCK_SIM_REPLAY_BACKTEST_ID')
            return
        payload = {
            'name': name,
            'strategy_type': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            'start_date': start,
            'end_date': end,
            # Stock's create contract types initial_capital as a string (DecimalField).
            'initial_capital': str(capital),
            'parameters': dict(preset),
        }
        serializer = BacktestRunSerializer(data=payload)
        try:
            serializer.is_valid(raise_exception=True)
        except DRFValidationError as error:
            raise CommandError(f'STOCK replay payload rejected: {error.detail}') from error
        if dry_run:
            self.stdout.write(f'[dry-run] stock replay payload: {payload}')
            return
        run = serializer.save()
        backtest_views.queue_backtest_run(run)
        self.stdout.write(f'STOCK: queued replay run #{run.id} ({name}).')
        self._print_env_line('STOCK_SIM_REPLAY_BACKTEST_ID', run.id)

    def _report_existing(self, label, run_id, env_name):
        self.stdout.write(f'{label}: reuse existing replay run #{run_id}.')
        self._print_env_line(env_name, run_id)

    def _print_env_line(self, env_name, run_id):
        self.stdout.write(f'{env_name}={run_id}')
