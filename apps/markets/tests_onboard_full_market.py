"""Full-market asset onboarding: exclusions, lifecycle fields, idempotence.

The exclusions are the point: ``board_for`` classifies B-shares (900/200) as main
board, so only the explicit prefix check keeps them out, and ``membership_tags``
must never be written by onboarding -- an onboarded asset enters the serving
universe only through an index-membership sync.
"""

from datetime import date
from io import StringIO
from unittest.mock import ANY, call, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.markets.management.commands.onboard_full_market_assets import exclusion_reason
from apps.markets.models import Asset, Market


def basic(symbol, name, list_date, delist_date=None, listing_status='L', exchange='SSE'):
    return {
        'symbol': symbol,
        'name': name,
        'exchange': exchange,
        'list_date': list_date,
        'delist_date': delist_date,
        'listing_status': listing_status,
    }


BASIC_MAP = {
    '600000.SH': basic('600000', '浦发银行', '19991110'),
    '688001.SH': basic('688001', '华兴源创', '20190722'),
    '000001.SZ': basic('000001', '平安银行', '19910403', exchange='SZSE'),
    '300001.SZ': basic('300001', '特锐德', '20091030', exchange='SZSE'),
    # B-shares: board_for calls these 'main', so they need an explicit exclusion.
    '900901.SH': basic('900901', '云赛B股', '19920101'),
    '200002.SZ': basic('200002', '万科B', '19930501', exchange='SZSE'),
    # Beijing exchange tickers, excluded by suffix.
    '430047.BJ': basic('430047', '诺思兰德', '20201124', exchange='BSE'),
    '830799.BJ': basic('830799', '艾融软件', '20200727', exchange='BSE'),
    '920001.BJ': basic('920001', '北交所新股', '20240101', exchange='BSE'),
    # Delisted after the historical data floor.
    '600001.SH': basic('600001', '退市甲', '20000101', delist_date='20200630', listing_status='D'),
    # Delisted before the historical data floor (never has in-window history).
    '600002.SH': basic('600002', '退市乙', '19980101', delist_date='20090515', listing_status='D'),
}


def expected_board_codes():
    return {'600000.SH', '688001.SH', '000001.SZ', '300001.SZ', '600001.SH', '600002.SH'}


@override_settings(TUSHARE_TOKEN='test-token')
class OnboardFullMarketAssetsTests(TestCase):
    def setUp(self):
        self.basic_map = {code: dict(payload) for code, payload in BASIC_MAP.items()}

    def run_command(self, basic_map=None, **options):
        basic_map = self.basic_map if basic_map is None else basic_map
        out = StringIO()
        with patch(
            'apps.markets.management.commands.onboard_full_market_assets._fetch_stock_basic_map',
            return_value=basic_map,
        ), patch(
            'apps.markets.management.commands.onboard_full_market_assets.ts.pro_api',
            return_value=object(),
        ):
            call_command('onboard_full_market_assets', stdout=out, **options)
        return out.getvalue()

    def test_bse_and_b_share_tickers_are_excluded(self):
        output = self.run_command()

        onboarded = set(
            Asset.objects.filter(ts_code__in=self.basic_map).values_list('ts_code', flat=True)
        )
        self.assertEqual(onboarded, expected_board_codes())
        self.assertFalse(
            Asset.objects.filter(
                ts_code__in=['900901.SH', '200002.SZ', '430047.BJ', '830799.BJ', '920001.BJ']
            ).exists()
        )
        self.assertIn('created=6', output)
        self.assertIn('excluded=5', output)
        self.assertIn('non_sse_szse=3', output)
        self.assertIn('b_share=2', output)

    def test_b_share_prefix_check_sits_above_board_classification(self):
        floor = date(2010, 1, 1)
        self.assertEqual(
            exclusion_reason('900901.SH', {'symbol': '900901'}, floor_date=floor),
            'b_share',
        )
        self.assertEqual(
            exclusion_reason('200002.SZ', {'symbol': '200002'}, floor_date=floor),
            'b_share',
        )
        self.assertEqual(
            exclusion_reason('830799.BJ', {'symbol': '830799'}, floor_date=floor),
            'non_sse_szse',
        )
        self.assertEqual(
            exclusion_reason('920001.BJ', {'symbol': '920001'}, floor_date=floor),
            'non_sse_szse',
        )
        self.assertIsNone(exclusion_reason('000001.SZ', {'symbol': '000001'}, floor_date=floor))

    def test_delisted_assets_onboard_with_lifecycle_fields(self):
        self.run_command()

        delisted = Asset.objects.select_related('market').get(ts_code='600001.SH')
        self.assertEqual(delisted.market.code, 'SSE')
        self.assertEqual(delisted.symbol, '600001')
        self.assertEqual(delisted.name, '退市甲')
        self.assertEqual(delisted.listing_status, Asset.ListingStatus.DELISTED)
        self.assertEqual(delisted.list_date, date(2000, 1, 1))
        self.assertEqual(delisted.delist_date, date(2020, 6, 30))

        active = Asset.objects.select_related('market').get(ts_code='000001.SZ')
        self.assertEqual(active.market.code, 'SZSE')
        self.assertEqual(active.listing_status, Asset.ListingStatus.ACTIVE)
        self.assertIsNone(active.delist_date)

    def test_skip_pre_floor_delist_omits_assets_delisted_before_the_floor(self):
        output = self.run_command(skip_pre_floor_delist=True)

        self.assertFalse(Asset.objects.filter(ts_code='600002.SH').exists())
        self.assertTrue(Asset.objects.filter(ts_code='600001.SH').exists())
        self.assertIn('created=5', output)
        self.assertIn('pre_floor_delist=1', output)
        self.assertIn('excluded=6', output)

    def test_membership_tags_are_never_touched(self):
        market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        existing = Asset.objects.create(
            market=market, symbol='600000', ts_code='600000.SH', name='Old Name',
            membership_tags=['CSI500', 'CSI1000'],
        )

        output = self.run_command()

        existing.refresh_from_db()
        self.assertEqual(existing.membership_tags, ['CSI500', 'CSI1000'])
        self.assertEqual(existing.name, '浦发银行')
        self.assertEqual(existing.list_date, date(1999, 11, 10))
        self.assertIn('updated=1', output)
        # Newly onboarded assets start outside the serving universe.
        self.assertEqual(Asset.objects.get(ts_code='000001.SZ').membership_tags, [])

    def test_unrelated_membership_tags_survive_update(self):
        market = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')
        existing = Asset.objects.create(
            market=market, symbol='000001', ts_code='000001.SZ', name='平安银行',
            membership_tags=['CUSTOM_TAG'],
        )

        self.run_command()

        existing.refresh_from_db()
        self.assertEqual(existing.membership_tags, ['CUSTOM_TAG'])

    def test_second_run_is_idempotent(self):
        first = self.run_command()
        self.assertIn('created=6', first)
        count_after_first = Asset.objects.filter(ts_code__in=self.basic_map).count()

        second = self.run_command()

        self.assertIn('created=0', second)
        self.assertIn('updated=0', second)
        self.assertIn('unchanged=6', second)
        self.assertEqual(Asset.objects.filter(ts_code__in=self.basic_map).count(), count_after_first)
        # Market rows are not duplicated either.
        self.assertEqual(Market.objects.filter(code__in=['SSE', 'SZSE']).count(), 2)

    def test_dry_run_reports_counts_without_writing(self):
        output = self.run_command(dry_run=True)

        self.assertIn('(dry-run)', output)
        self.assertIn('created=6', output)
        self.assertIn('updated=0', output)
        self.assertIn('excluded=5', output)
        self.assertFalse(Asset.objects.filter(ts_code__in=self.basic_map).exists())
        self.assertFalse(Market.objects.filter(code__in=['SSE', 'SZSE']).exists())

    def test_with_namechanges_runs_sync_and_reconcile(self):
        with patch(
            'apps.markets.management.commands.onboard_full_market_assets.call_command'
        ) as mocked_call:
            self.run_command(with_namechanges=True)

        self.assertEqual(
            mocked_call.call_args_list,
            [
                call('sync_asset_namechanges', stdout=ANY),
                call('reconcile_st_history', stdout=ANY),
            ],
        )

    def test_st_reconcile_diff_is_reported_not_fatal(self):
        err = StringIO()
        with patch(
            'apps.markets.management.commands.onboard_full_market_assets.call_command',
            side_effect=[None, CommandError('ST reconciliation diff: 1 missing')],
        ) as mocked_call:
            out = StringIO()
            with patch(
                'apps.markets.management.commands.onboard_full_market_assets._fetch_stock_basic_map',
                return_value=self.basic_map,
            ), patch(
                'apps.markets.management.commands.onboard_full_market_assets.ts.pro_api',
                return_value=object(),
            ):
                call_command(
                    'onboard_full_market_assets', stdout=out, stderr=err, with_namechanges=True,
                )

        self.assertEqual(mocked_call.call_count, 2)
        self.assertIn('ST reconciliation reported a diff', err.getvalue())
        self.assertIn('created=6', out.getvalue())

    def test_with_suspensions_runs_backfill_asset_suspensions(self):
        with patch(
            'apps.markets.management.commands.onboard_full_market_assets.call_command'
        ) as mocked_call:
            self.run_command(with_suspensions=True)

        mocked_call.assert_called_once_with('backfill_asset_suspensions', stdout=ANY)

    def test_dry_run_skips_the_optional_stages(self):
        with patch(
            'apps.markets.management.commands.onboard_full_market_assets.call_command'
        ) as mocked_call:
            output = self.run_command(dry_run=True, with_namechanges=True, with_suspensions=True)

        mocked_call.assert_not_called()
        self.assertIn('Dry run: skipping --with-namechanges', output)
        self.assertIn('Dry run: skipping --with-suspensions', output)

    def test_missing_token_is_a_command_error(self):
        with self.settings(TUSHARE_TOKEN=''), patch(
            'apps.markets.management.commands.onboard_full_market_assets._fetch_stock_basic_map'
        ) as fetch_mock:
            with self.assertRaises(CommandError):
                call_command('onboard_full_market_assets', stdout=StringIO())

        fetch_mock.assert_not_called()
