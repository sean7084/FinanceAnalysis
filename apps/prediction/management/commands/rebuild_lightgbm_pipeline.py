import json
from datetime import date, timedelta

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.core.date_contract import (
    ASSET_STOCKS,
    STAGE_TRAINING,
    STOCK_TRAINING_START,
    enforce_date_contract,
)
from apps.markets.benchmarking import PITMembershipCoverageError, ensure_pit_membership_coverage
from apps.markets.models import OHLCV
from apps.prediction.tasks_lightgbm import STOCK_FEATURE_SETS, train_lightgbm_models


class Command(BaseCommand):
    help = 'Backfill features and retrain 3/7/30-day LightGBM models end-to-end.'

    @staticmethod
    def _default_start_date():
        return STOCK_TRAINING_START

    def add_arguments(self, parser):
        parser.add_argument(
            '--start-date',
            default=self._default_start_date().isoformat(),
            help='Training start date (YYYY-MM-DD). Defaults to the stocks date-contract boundary.',
        )
        parser.add_argument(
            '--allow-pre-contract-history',
            action='store_true',
            help='Train from before the stocks date-contract boundary. Research only.',
        )
        parser.add_argument(
            '--end-date',
            default=(timezone.now().date() - timedelta(days=1)).isoformat(),
            help='Training end date (YYYY-MM-DD). Defaults to yesterday.',
        )
        parser.add_argument(
            '--horizons',
            default='3,7,30',
            help='Comma-separated horizons to train (subset of 3,7,30).',
        )
        parser.add_argument(
            '--skip-backfill',
            action='store_true',
            help='Skip model data backfill and retrain directly.',
        )
        parser.add_argument(
            '--version-tag',
            default='',
            help='Optional suffix added to the LightGBM model version to preserve existing artifact families.',
        )
        parser.add_argument(
            '--use-snapshot-pruning',
            action='store_true',
            help='Prune features from the latest active FeatureImportanceSnapshot before retraining.',
        )
        parser.add_argument(
            '--universe-policy',
            default=None,
            help='Executable-universe policy for training (default / research_full / research_cap). Default: serving default.',
        )
        parser.add_argument(
            '--pit-index-codes',
            default=None,
            help='Comma-separated PIT index codes for training (e.g. 000852.SH). Default: serving default.',
        )
        parser.add_argument(
            '--no-activate',
            action='store_true',
            help='Train without touching the serving fleet: new artifacts and ModelVersions are registered inactive and ensemble weights are not refreshed.',
        )
        parser.add_argument(
            '--feature-set',
            default='v4',
            choices=sorted(STOCK_FEATURE_SETS),
            help='Named feature list (v4 = serving schema, 34 columns; legacy-2026-11 = the '
                 'pre-A5 36-column list, research-only and requires --no-activate).',
        )

    def _parse_date(self, value, name):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise CommandError(f'Invalid {name}: {value}. Expected YYYY-MM-DD.') from exc

    def _parse_horizons(self, raw):
        allowed = {3, 7, 30}
        values = []
        for token in (raw or '').split(','):
            token = token.strip()
            if not token:
                continue
            try:
                horizon = int(token)
            except ValueError as exc:
                raise CommandError(f'Invalid horizon value: {token}') from exc
            if horizon not in allowed:
                raise CommandError('Only horizons 3, 7, and 30 are supported.')
            if horizon not in values:
                values.append(horizon)
        if not values:
            raise CommandError('At least one horizon must be provided.')
        return values

    def handle(self, *args, **options):
        start_date = self._parse_date(options['start_date'], 'start-date')
        end_date = self._parse_date(options['end_date'], 'end-date')
        start_date = enforce_date_contract(
            asset_class=ASSET_STOCKS,
            stage=STAGE_TRAINING,
            requested_start=start_date,
            allow_pre_contract=options['allow_pre_contract_history'],
        )
        if end_date < start_date:
            raise CommandError('end-date must be on or after start-date.')

        trading_dates = list(
            OHLCV.objects.filter(date__gte=start_date, date__lte=end_date)
            .values_list('date', flat=True)
            .distinct()
            .order_by('date')
        )
        if trading_dates:
            try:
                ensure_pit_membership_coverage(
                    trading_dates,
                    context=f'LightGBM rebuild window {start_date}..{end_date}',
                )
            except PITMembershipCoverageError as exc:
                raise CommandError(str(exc)) from exc

        horizons = self._parse_horizons(options['horizons'])

        feature_set = str(options['feature_set'] or 'v4')
        if feature_set != 'v4' and not options['no_activate']:
            raise CommandError(
                f'--feature-set {feature_set} is research-only (it can contain constant or '
                'redundant columns); pair it with --no-activate so it cannot reach serving.'
            )

        if not options['skip_backfill']:
            self.stdout.write('Running model data backfill...')
            backfill_kwargs = {
                'start_date': start_date.isoformat(),
                'end_date': end_date.isoformat(),
            }
            call_command('backfill_model_data', **backfill_kwargs)

        version_tag = str(options.get('version_tag') or '').strip()
        tag_suffix = f' version_tag={version_tag}' if version_tag else ''
        pruning_suffix = ' snapshot_pruning=on' if options['use_snapshot_pruning'] else ''
        activate = not options['no_activate']
        activation_suffix = '' if activate else ' activation=off'
        self.stdout.write(
            f'Retraining LightGBM horizons={horizons} for window {start_date.isoformat()} -> {end_date.isoformat()}...{tag_suffix}{pruning_suffix}{activation_suffix}'
        )

        results = train_lightgbm_models(
            training_start_date=start_date.isoformat(),
            training_end_date=end_date.isoformat(),
            horizons=horizons,
            version_tag=version_tag,
            use_snapshot_pruning=options['use_snapshot_pruning'],
            universe_policy=options['universe_policy'] or None,
            pit_index_codes=(
                [code.strip() for code in options['pit_index_codes'].split(',') if code.strip()]
                if options['pit_index_codes'] else None
            ),
            activate=activate,
            feature_set=feature_set,
        )

        self.stdout.write(json.dumps(results, ensure_ascii=True, indent=2, sort_keys=True))

        failed = [
            horizon for horizon, payload in results.items()
            if payload.get('status') not in {'success', 'insufficient_data'}
        ]
        if failed:
            raise CommandError(f'Retrain failed for horizons: {failed}')

        self.stdout.write(self.style.SUCCESS('LightGBM rebuild completed.'))
