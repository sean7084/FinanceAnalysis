"""Onboard the full SSE/SZSE A-share market into ``Asset`` from TuShare stock_basic.

The full-market primitives read raw tables by asset id, but an asset has to exist
before a sync can attach OHLCV / daily-basic history to it. This command is that
onboarding step, and it is deliberately narrow:

* SSE/SZSE only. ``.BJ`` tickers (and any other suffix) are excluded.
* B-shares are excluded by symbol prefix ``900`` (Shanghai) / ``200`` (Shenzhen).
  ``board_for`` classifies those as ``main`` because they trade under the
  main-board price-limit regime, so only an explicit prefix check keeps them out.
* ``membership_tags`` is never written. Onboarded assets stay outside the serving
  universe until an index-membership sync tags them; onboarding is not a shortcut
  into the active constituent set.

Idempotent: a second run over unchanged ``stock_basic`` updates nothing.
"""

import tushare as ts
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from apps.core.date_floor import get_historical_data_floor
from apps.markets.models import Asset, Market
from apps.markets.tasks import (
    _fetch_stock_basic_map,
    _market_code_for_ts_code,
    _normalize_listing_status,
    _parse_tushare_date,
)

SUPPORTED_MARKET_CODES = ('SSE', 'SZSE')
MARKET_NAMES = {
    'SSE': 'Shanghai Stock Exchange',
    'SZSE': 'Shenzhen Stock Exchange',
}
#: Shanghai B-shares trade under 900xxx; Shenzhen B-shares under 200xxx.
B_SHARE_SYMBOL_PREFIXES = ('900', '200')
EXCLUSION_REASONS = ('non_sse_szse', 'b_share', 'pre_floor_delist')


def exclusion_reason(ts_code, basic, *, floor_date, skip_pre_floor_delist=False):
    """Why one ``stock_basic`` row stays out of the full-market table; ``None`` keeps it."""
    market_code = _market_code_for_ts_code(ts_code)
    if market_code not in SUPPORTED_MARKET_CODES:
        return 'non_sse_szse'
    symbol = str(basic.get('symbol') or str(ts_code).split('.', 1)[0]).strip()
    if symbol.startswith(B_SHARE_SYMBOL_PREFIXES):
        return 'b_share'
    if skip_pre_floor_delist:
        delist_date = _parse_tushare_date(basic.get('delist_date'))
        if delist_date is not None and delist_date < floor_date:
            return 'pre_floor_delist'
    return None


class Command(BaseCommand):
    help = (
        'Onboard the full SSE/SZSE A-share market into Asset from TuShare stock_basic '
        '(excludes BSE .BJ tickers and B-shares 900/200; never touches membership_tags).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Report created/updated/excluded counts without writing to the database.',
        )
        parser.add_argument(
            '--skip-pre-floor-delist', action='store_true',
            help='Skip assets delisted before HISTORICAL_DATA_FLOOR; they can never have in-window history.',
        )
        parser.add_argument(
            '--with-namechanges', action='store_true',
            help='After onboarding, run the full-history sync_asset_namechanges command and then '
                 'reconcile_st_history.',
        )
        parser.add_argument(
            '--with-suspensions', action='store_true',
            help='Owner-gated and quota-heavy: after onboarding, run the full-history '
                 'backfill_asset_suspensions command (one paginated TuShare suspend_d pull per 60-day '
                 'window across every asset). Off by default.',
        )

    def _resolve_markets(self, dry_run):
        existing = {market.code: market for market in Market.objects.all()}
        markets = {}
        for code in SUPPORTED_MARKET_CODES:
            market = existing.get(code)
            if market is None:
                name = MARKET_NAMES[code]
                market = Market(code=code, name=name) if dry_run else Market.objects.create(code=code, name=name)
            markets[code] = market
        return markets

    def _run_namechange_stage(self):
        self.stdout.write(self.style.NOTICE('Syncing full-history namechange records...'))
        call_command('sync_asset_namechanges', stdout=self.stdout)
        try:
            call_command('reconcile_st_history', stdout=self.stdout)
        except CommandError as exc:
            # reconcile_st_history is the ST-enablement gate (card B3): an unexplained
            # diff fails that gate, not the onboarding itself.
            self.stderr.write(self.style.WARNING(f'ST reconciliation reported a diff: {exc}'))

    def handle(self, *args, **options):
        token = getattr(settings, 'TUSHARE_TOKEN', None)
        if not token:
            raise CommandError('TUSHARE_TOKEN is not configured.')

        dry_run = bool(options['dry_run'])
        floor_date = get_historical_data_floor()
        skip_pre_floor_delist = bool(options['skip_pre_floor_delist'])

        pro = ts.pro_api(token)
        basic_map = _fetch_stock_basic_map(pro)

        markets = self._resolve_markets(dry_run)
        existing_by_ts_code = {
            str(ts_code).strip().upper(): asset
            for ts_code, asset in Asset.objects.select_related('market').in_bulk(field_name='ts_code').items()
        }

        created = 0
        updated = 0
        unchanged = 0
        excluded = {reason: 0 for reason in EXCLUSION_REASONS}

        for raw_ts_code in sorted(basic_map):
            ts_code = str(raw_ts_code).strip().upper()
            basic = basic_map[raw_ts_code] or {}
            reason = exclusion_reason(
                ts_code,
                basic,
                floor_date=floor_date,
                skip_pre_floor_delist=skip_pre_floor_delist,
            )
            if reason is not None:
                excluded[reason] += 1
                continue

            market_code = _market_code_for_ts_code(ts_code)
            symbol = str(basic.get('symbol') or ts_code.split('.', 1)[0]).strip()
            name = str(basic.get('name') or symbol).strip()
            list_date = _parse_tushare_date(basic.get('list_date'))
            delist_date = _parse_tushare_date(basic.get('delist_date'))
            listing_status = _normalize_listing_status(basic.get('listing_status'))

            existing = existing_by_ts_code.get(ts_code)
            if existing is None:
                created += 1
                if not dry_run:
                    Asset.objects.create(
                        market=markets[market_code],
                        symbol=symbol,
                        ts_code=ts_code,
                        name=name,
                        listing_status=listing_status,
                        list_date=list_date,
                        delist_date=delist_date,
                    )
                continue

            update_values = {}
            if existing.market.code != market_code:
                update_values['market'] = markets[market_code]
            if existing.symbol != symbol:
                update_values['symbol'] = symbol
            if existing.name != name:
                update_values['name'] = name
            if existing.list_date != list_date:
                update_values['list_date'] = list_date
            if existing.delist_date != delist_date:
                update_values['delist_date'] = delist_date
            if existing.listing_status != listing_status:
                update_values['listing_status'] = listing_status
            if update_values:
                updated += 1
                if not dry_run:
                    # membership_tags is deliberately absent from every update path:
                    # onboarding must never pull an asset into the serving universe.
                    Asset.objects.filter(pk=existing.pk).update(**update_values)
            else:
                unchanged += 1

        excluded_total = sum(excluded.values())
        self.stdout.write(self.style.SUCCESS(
            'Full-market asset onboarding'
            f"{' (dry-run)' if dry_run else ''} complete: fetched={len(basic_map)}, "
            f'created={created}, updated={updated}, unchanged={unchanged}, '
            f'excluded={excluded_total} '
            f"(non_sse_szse={excluded['non_sse_szse']}, b_share={excluded['b_share']}, "
            f"pre_floor_delist={excluded['pre_floor_delist']})"
        ))

        if options['with_namechanges']:
            if dry_run:
                self.stdout.write('Dry run: skipping --with-namechanges (sync_asset_namechanges, reconcile_st_history).')
            else:
                self._run_namechange_stage()

        if options['with_suspensions']:
            if dry_run:
                self.stdout.write('Dry run: skipping --with-suspensions (backfill_asset_suspensions).')
            else:
                self.stdout.write(self.style.NOTICE(
                    'Backfilling asset suspensions (owner-gated, quota-heavy)...'
                ))
                call_command('backfill_asset_suspensions', stdout=self.stdout)
