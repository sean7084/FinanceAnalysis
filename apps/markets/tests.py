import json
import tempfile
import csv
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
from celery import chord
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from .admin import AssetAdmin
from apps.analytics.indicator_warmup import (
    MINIMUM_HISTORY_PREFILL_CALENDAR_DAYS,
    technical_indicator_warmup_prefill_start_date,
)
from apps.analytics.technical_staleness import ordered_trading_dates_for_exchange
from .benchmarking import PITMembershipCoverageError, build_point_in_time_union_benchmark_rows, ensure_pit_membership_coverage, point_in_time_union_asset_ids, refresh_latest_point_in_time_union_benchmark, refresh_point_in_time_union_benchmark, required_pit_index_codes_for_date, resolve_point_in_time_union_membership
from .models import Asset, AssetSuspension, BenchmarkIndexDaily, ExchangeTradingCalendar, IndexMembership, Market, OHLCV, PointInTimeBenchmarkDaily
from apps.analytics.tasks import calculate_indicators_step, calculate_signals_step
from apps.factors.tasks import calculate_factor_scores_step, derive_capital_flow_step, sync_capital_flow_step
from config.celery import app as project_app
from .tasks import TRADING_CALENDAR_SYNC_LOOKBACK_DAYS, _build_asset_history_warmup_signatures, _post_sync_chain, refresh_pit_benchmarks_step, sync_asset_suspensions, sync_benchmark_index_history, sync_daily_a_shares, sync_exchange_trading_calendar, sync_full_market_by_date, sync_monthly_index_memberships
from .test_sentinels import remove_st_sentinel


class MarketApiPaginationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='600001',
            ts_code='600001.SH',
            name='Alpha Asset',
        )

        for index in range(3):
            OHLCV.objects.create(
                asset=self.asset,
                date=date(2024, 1, index + 1),
                open=Decimal('10.00'),
                high=Decimal('11.00'),
                low=Decimal('9.00'),
                close=Decimal('10.50'),
                adj_close=Decimal('10.50'),
                volume=1000 + index,
                amount=Decimal('10500.00'),
            )

    def test_asset_list_honors_page_size_query_param(self):
        Asset.objects.create(
            market=self.market,
            symbol='600002',
            ts_code='600002.SH',
            name='Beta Asset',
        )

        response = self.client.get('/api/v1/assets/?page_size=1')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['results']), 1)

    def test_ohlcv_list_honors_page_size_query_param(self):
        response = self.client.get(f'/api/v1/ohlcv/?asset={self.asset.id}&ordering=-date&page_size=2')

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload['results']), 2)
        self.assertIsNotNone(payload['next'])


class MarketAdminAndBackfillTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.active_asset = Asset.objects.create(
            market=self.market,
            symbol='600001',
            ts_code='600001.SH',
            name='Active Asset',
        )
        self.delisted_asset = Asset.objects.create(
            market=self.market,
            symbol='600002',
            ts_code='600002.SH',
            name='Delisted Asset',
            listing_status=Asset.ListingStatus.ACTIVE,
        )
        # The backfill command enumerates every asset; drop the suite sentinel so
        # the counts below reflect only this fixture (rehomed to keep ST coverage).
        remove_st_sentinel(rehome_asset=self.active_asset)

    def test_asset_admin_exposes_lifecycle_dates(self):
        self.assertIn('list_date', AssetAdmin.list_display)
        self.assertIn('delist_date', AssetAdmin.list_display)
        self.assertIn('list_date', AssetAdmin.list_filter)
        self.assertIn('delist_date', AssetAdmin.list_filter)

    @patch('apps.markets.management.commands.backfill_asset_list_dates._get_akshare_module')
    @patch('apps.markets.management.commands.backfill_asset_list_dates.ts.pro_api')
    def test_backfill_skips_akshare_when_tushare_covers_every_asset(self, mock_pro_api, mock_get_akshare):
        class StubPro:
            def stock_basic(self, **kwargs):
                list_status = kwargs['list_status']
                if list_status == 'L':
                    return pd.DataFrame([
                        {'ts_code': '600001.SH', 'list_date': '20100105', 'delist_date': None, 'list_status': 'L'},
                    ])
                if list_status == 'D':
                    return pd.DataFrame([
                        {'ts_code': '600002.SH', 'list_date': '20040315', 'delist_date': '20221230', 'list_status': 'D'},
                    ])
                return pd.DataFrame([])

        mock_pro_api.return_value = StubPro()
        mock_get_akshare.return_value = None
        output = StringIO()
        with patch('apps.markets.management.commands.backfill_asset_list_dates.settings.TUSHARE_TOKEN', 'test-token'):
            call_command('backfill_asset_list_dates', stdout=output)

        mock_get_akshare.assert_not_called()
        self.assertIn('processed=2', output.getvalue())
        self.assertIn('akshare_fallback_hits=0', output.getvalue())

    @patch('apps.markets.management.commands.backfill_asset_list_dates.ts.pro_api')
    def test_backfill_asset_list_dates_populates_existing_assets(self, mock_pro_api):
        class StubPro:
            def stock_basic(self, **kwargs):
                list_status = kwargs['list_status']
                if list_status == 'L':
                    return pd.DataFrame([
                        {'ts_code': '600001.SH', 'list_date': '20100105', 'delist_date': None, 'list_status': 'L'},
                    ])
                if list_status == 'D':
                    return pd.DataFrame([
                        {'ts_code': '600002.SH', 'list_date': '20040315', 'delist_date': '20221230', 'list_status': 'D'},
                    ])
                return pd.DataFrame([])

        mock_pro_api.return_value = StubPro()

        output = StringIO()
        with patch('apps.markets.management.commands.backfill_asset_list_dates.settings.TUSHARE_TOKEN', 'test-token'):
            call_command('backfill_asset_list_dates', stdout=output)

        self.active_asset.refresh_from_db()
        self.delisted_asset.refresh_from_db()

        self.assertEqual(self.active_asset.list_date.isoformat(), '2010-01-05')
        self.assertIsNone(self.active_asset.delist_date)
        self.assertEqual(self.active_asset.listing_status, Asset.ListingStatus.ACTIVE)
        self.assertEqual(self.delisted_asset.list_date.isoformat(), '2004-03-15')
        self.assertEqual(self.delisted_asset.delist_date.isoformat(), '2022-12-30')
        self.assertEqual(self.delisted_asset.listing_status, Asset.ListingStatus.DELISTED)
        self.assertIn('processed=2', output.getvalue())
        self.assertIn('updated=2', output.getvalue())
        self.assertIn('akshare_fallback_hits=0', output.getvalue())

    @patch('apps.markets.management.commands.backfill_asset_list_dates._get_akshare_module')
    @patch('apps.markets.management.commands.backfill_asset_list_dates.ts.pro_api')
    def test_backfill_asset_list_dates_uses_akshare_fallback_when_tushare_missing(self, mock_pro_api, mock_get_akshare_module):
        class StubPro:
            def stock_basic(self, **kwargs):
                return pd.DataFrame([])

        class StubAk:
            @staticmethod
            def stock_info_sh_name_code():
                return pd.DataFrame([
                    {'证券代码': '600001', '上市日期': '2010-01-05'},
                ])

            @staticmethod
            def stock_info_sz_name_code():
                return pd.DataFrame([])

            @staticmethod
            def stock_info_bj_name_code():
                return pd.DataFrame([])

        mock_pro_api.return_value = StubPro()
        mock_get_akshare_module.return_value = StubAk()

        output = StringIO()
        with patch('apps.markets.management.commands.backfill_asset_list_dates.settings.TUSHARE_TOKEN', 'test-token'):
            call_command('backfill_asset_list_dates', symbols='600001', stdout=output)

        self.active_asset.refresh_from_db()

        self.assertEqual(self.active_asset.list_date.isoformat(), '2010-01-05')
        self.assertEqual(self.active_asset.listing_status, Asset.ListingStatus.ACTIVE)
        self.assertIn('processed=1', output.getvalue())
        self.assertIn('updated=1', output.getvalue())
        self.assertIn('missing=0', output.getvalue())
        self.assertIn('akshare_fallback_hits=1', output.getvalue())

    @patch('apps.markets.management.commands.backfill_ohlcv_history.sync_asset_history')
    def test_backfill_ohlcv_history_passes_explicit_repair_window(self, mock_sync_asset_history):
        Asset.objects.filter(pk=self.active_asset.pk).update(list_date=date(2010, 1, 5))
        self.active_asset.refresh_from_db()
        output = StringIO()

        call_command(
            'backfill_ohlcv_history',
            start_date='2024-01-02',
            end_date='2024-01-05',
            symbols='600001',
            stdout=output,
        )

        mock_sync_asset_history.assert_called_once_with(
            '600001',
            'Active Asset',
            'SSE',
            True,
            list_date='2010-01-05',
            listing_status=Asset.ListingStatus.ACTIVE,
            delist_date=None,
            repair_start_date='2024-01-02',
            repair_end_date='2024-01-05',
        )
        self.assertIn('2024-01-02..2024-01-05', output.getvalue())

    @patch('apps.markets.management.commands.backfill_ohlcv_history.sync_asset_history')
    def test_backfill_ohlcv_history_can_extend_repair_window_for_technical_indicator_warmup(self, mock_sync_asset_history):
        output = StringIO()

        call_command(
            'backfill_ohlcv_history',
            start_date='2010-01-04',
            end_date='2010-01-05',
            symbols='600001',
            technical_indicator_warmup=True,
            stdout=output,
        )

        expected_effective_start = technical_indicator_warmup_prefill_start_date(date(2010, 1, 4))
        self.assertEqual((date(2010, 1, 4) - expected_effective_start).days, MINIMUM_HISTORY_PREFILL_CALENDAR_DAYS)
        mock_sync_asset_history.assert_called_once_with(
            '600001',
            'Active Asset',
            'SSE',
            True,
            list_date=None,
            listing_status=Asset.ListingStatus.ACTIVE,
            delist_date=None,
            repair_start_date=expected_effective_start.isoformat(),
            repair_end_date='2010-01-05',
            allow_pre_floor_repair=True,
        )
        self.assertIn('lookback_trading_days=33', output.getvalue())
        self.assertIn(f'calendar_prefill_days={MINIMUM_HISTORY_PREFILL_CALENDAR_DAYS}', output.getvalue())
        self.assertIn(f'effective_start={expected_effective_start}', output.getvalue())

    @patch('apps.markets.management.commands.backfill_ohlcv_history.point_in_time_union_asset_ids_by_dates')
    @patch('apps.markets.management.commands.backfill_ohlcv_history.sync_asset_history')
    def test_backfill_ohlcv_history_can_dispatch_effective_universe_entry_warmup_repairs(self, mock_sync_asset_history, mock_effective_universe_by_dates):
        Asset.objects.filter(pk=self.delisted_asset.pk).update(
            list_date=date(1993, 1, 1),
            listing_status=Asset.ListingStatus.DELISTED,
            delist_date=date(2012, 12, 31),
        )
        self.delisted_asset.refresh_from_db()

        ExchangeTradingCalendar.objects.create(exchange_code='SSE', trade_date='2011-01-04')
        ExchangeTradingCalendar.objects.create(exchange_code='SSE', trade_date='2011-01-05')
        mock_effective_universe_by_dates.return_value = {
            date(2011, 1, 4): {self.active_asset.id, self.delisted_asset.id},
            date(2011, 1, 5): {self.active_asset.id},
        }

        output = StringIO()
        call_command(
            'backfill_ohlcv_history',
            start_date='2011-01-04',
            end_date='2011-01-05',
            effective_universe_entry_warmup=True,
            stdout=output,
        )

        expected_effective_start = technical_indicator_warmup_prefill_start_date(date(2011, 1, 4))
        self.assertEqual((date(2011, 1, 4) - expected_effective_start).days, MINIMUM_HISTORY_PREFILL_CALENDAR_DAYS)
        self.assertEqual(mock_sync_asset_history.call_count, 2)
        mock_sync_asset_history.assert_any_call(
            '600001',
            'Active Asset',
            'SSE',
            True,
            list_date=None,
            listing_status=Asset.ListingStatus.ACTIVE,
            delist_date=None,
            repair_start_date=expected_effective_start.isoformat(),
            repair_end_date='2011-01-04',
            allow_pre_floor_repair=True,
        )
        mock_sync_asset_history.assert_any_call(
            '600002',
            'Delisted Asset',
            'SSE',
            True,
            list_date='1993-01-01',
            listing_status=Asset.ListingStatus.DELISTED,
            delist_date='2012-12-31',
            repair_start_date=expected_effective_start.isoformat(),
            repair_end_date='2011-01-04',
            allow_pre_floor_repair=True,
        )
        self.assertIn('first_effective_universe_date=2011-01-04', output.getvalue())
        self.assertIn('lookback_trading_days=33', output.getvalue())
        self.assertIn(f'calendar_prefill_days={MINIMUM_HISTORY_PREFILL_CALENDAR_DAYS}', output.getvalue())

    @patch('apps.markets.management.commands.backfill_ohlcv_history.sync_asset_history.delay')
    def test_backfill_ohlcv_history_can_dispatch_merged_csv_repairs_for_delisted_assets(self, mock_delay):
        Asset.objects.filter(pk=self.delisted_asset.pk).update(listing_status=Asset.ListingStatus.DELISTED)

        with tempfile.TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir) / 'ohlcv_continuity_gaps.csv'
            csv_path.write_text(
                '\n'.join([
                    'metric_family,metric_name,rule_name,report_scope,asset_id,asset_symbol,asset_ts_code,asset_name,list_date,delist_date,expected_start,expected_end,first_observed_date,last_observed_date,expected_count,actual_count,missing_count,missing_pct,gap_start,gap_end,gap_missing_count',
                    'ohlcv,daily_bar,continuity_gap,asset_window,1,600001,600001.SH,Active Asset,1993-01-01,,2024-01-02,2024-01-10,,,7,0,7,1.0,2024-01-02,2024-01-05,4',
                    'ohlcv,daily_bar,continuity_gap,asset_window,1,600001,600001.SH,Active Asset,1993-01-01,,2024-01-02,2024-01-10,,,7,0,7,1.0,2024-01-06,2024-01-08,3',
                    'ohlcv,daily_bar,continuity_gap,asset_window,2,600002,600002.SH,Delisted Asset,1993-01-01,2024-01-31,2024-01-02,2024-01-10,,,7,0,7,1.0,2024-01-03,2024-01-04,2',
                ]),
                encoding='utf-8',
            )

            output = StringIO()
            call_command(
                'backfill_ohlcv_history',
                csv_file=str(csv_path),
                queue=True,
                stdout=output,
            )

        self.assertEqual(mock_delay.call_count, 2)
        first_call = mock_delay.call_args_list[0]
        second_call = mock_delay.call_args_list[1]
        self.assertEqual(first_call.args[:4], ('600001', 'Active Asset', 'SSE', True))
        self.assertEqual(first_call.kwargs, {
            'list_date': '1993-01-01',
            'listing_status': Asset.ListingStatus.ACTIVE,
            'delist_date': None,
            'repair_start_date': '2024-01-02',
            'repair_end_date': '2024-01-08',
        })
        self.assertEqual(second_call.args[:4], ('600002', 'Delisted Asset', 'SSE', True))
        self.assertEqual(second_call.kwargs, {
            'list_date': '1993-01-01',
            'listing_status': Asset.ListingStatus.DELISTED,
            'delist_date': '2024-01-31',
            'repair_start_date': '2024-01-03',
            'repair_end_date': '2024-01-04',
        })
        self.assertIn('600001.SH 2024-01-02..2024-01-08: queued', output.getvalue())
        self.assertIn('600002.SH 2024-01-03..2024-01-04: queued', output.getvalue())

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_asset_history_honors_explicit_repair_window(self, mock_pro_api):
        daily_kwargs = []

        class StubPro:
            def daily(self, **kwargs):
                daily_kwargs.append(kwargs)
                return pd.DataFrame([{
                    'trade_date': '20240103',
                    'open': 10.0,
                    'high': 11.0,
                    'low': 9.5,
                    'close': 10.5,
                    'vol': 12.0,
                    'amount': 345.0,
                }])

            def adj_factor(self, **kwargs):
                return pd.DataFrame([{'trade_date': '20240103', 'adj_factor': 1.05}])

        mock_pro_api.return_value = StubPro()
        OHLCV.objects.create(
            asset=self.active_asset,
            date='2024-01-10',
            open=Decimal('10.0'),
            high=Decimal('11.0'),
            low=Decimal('9.5'),
            close=Decimal('10.5'),
            volume=1000,
            adj_close=Decimal('10.5'),
            amount=Decimal('10000.0'),
        )

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            from .tasks import sync_asset_history

            result = sync_asset_history(
                '600001',
                'Active Asset',
                'SSE',
                False,
                repair_start_date='2024-01-02',
                repair_end_date='2024-01-05',
            )

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['ts_code'], '600001')
        self.assertEqual(daily_kwargs[0]['start_date'], '20240102')
        self.assertEqual(daily_kwargs[0]['end_date'], '20240105')
        self.assertTrue(OHLCV.objects.filter(asset=self.active_asset, date='2024-01-03').exists())

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_asset_history_can_honor_pre_floor_repair_window_when_allowed(self, mock_pro_api):
        daily_kwargs = []

        class StubPro:
            def daily(self, **kwargs):
                daily_kwargs.append(kwargs)
                return pd.DataFrame([{
                    'trade_date': '20091102',
                    'open': 10.0,
                    'high': 11.0,
                    'low': 9.5,
                    'close': 10.5,
                    'vol': 12.0,
                    'amount': 345.0,
                }])

            def adj_factor(self, **kwargs):
                return pd.DataFrame([{'trade_date': '20091102', 'adj_factor': 1.0}])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            from .tasks import sync_asset_history

            result = sync_asset_history(
                '600001',
                'Active Asset',
                'SSE',
                False,
                repair_start_date='2009-10-30',
                repair_end_date='2010-01-05',
                allow_pre_floor_repair=True,
            )

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['ts_code'], '600001')
        self.assertEqual(daily_kwargs[0]['start_date'], '20091030')
        self.assertEqual(daily_kwargs[0]['end_date'], '20100105')


class TradingCalendarAndSuspensionSyncTests(TestCase):
    def setUp(self):
        self.sse = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.szse = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')
        self.asset_sse = Asset.objects.create(
            market=self.sse,
            symbol='600001',
            ts_code='600001.SH',
            name='SSE Asset',
        )
        self.asset_szse = Asset.objects.create(
            market=self.szse,
            symbol='000001',
            ts_code='000001.SZ',
            name='SZSE Asset',
        )

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_exchange_trading_calendar_persists_open_days(self, mock_pro_api):
        class StubPro:
            def trade_cal(self, **kwargs):
                if kwargs['exchange'] == 'SSE':
                    return pd.DataFrame([
                        {'exchange': 'SSE', 'cal_date': '20260424', 'is_open': '1'},
                        {'exchange': 'SSE', 'cal_date': '20260425', 'is_open': '0'},
                        {'exchange': 'SSE', 'cal_date': '20260426', 'is_open': '0'},
                        {'exchange': 'SSE', 'cal_date': '20260427', 'is_open': '1'},
                    ])
                if kwargs['exchange'] == 'SZSE':
                    return pd.DataFrame([
                        {'exchange': 'SZSE', 'cal_date': '20260424', 'is_open': '1'},
                        {'exchange': 'SZSE', 'cal_date': '20260425', 'is_open': '0'},
                        {'exchange': 'SZSE', 'cal_date': '20260426', 'is_open': '0'},
                        {'exchange': 'SZSE', 'cal_date': '20260427', 'is_open': '0'},
                    ])
                return pd.DataFrame([])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            summary = sync_exchange_trading_calendar(
                exchange_codes=('SSE', 'SZSE'),
                start_date='2026-04-24',
                end_date='2026-04-27',
            )

        self.assertEqual(summary['rows_written'], 8)
        self.assertEqual(summary['latest_trade_dates']['SSE'], '2026-04-27')
        self.assertEqual(summary['latest_trade_dates']['SZSE'], '2026-04-24')
        self.assertTrue(ExchangeTradingCalendar.objects.filter(exchange_code='SSE', trade_date='2026-04-24', is_open=True).exists())
        self.assertTrue(ExchangeTradingCalendar.objects.filter(exchange_code='SSE', trade_date='2026-04-27', is_open=True).exists())
        self.assertTrue(ExchangeTradingCalendar.objects.filter(exchange_code='SZSE', trade_date='2026-04-24', is_open=True).exists())

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_exchange_trading_calendar_records_open_status_from_mixed_response(self, mock_pro_api):
        trade_cal_kwargs = []

        class StubPro:
            def trade_cal(self, **kwargs):
                trade_cal_kwargs.append(kwargs)
                return pd.DataFrame([
                    {'exchange': 'SSE', 'cal_date': '20260311', 'is_open': '1'},
                    {'exchange': 'SSE', 'cal_date': '20260312', 'is_open': '1'},
                    {'exchange': 'SSE', 'cal_date': '20260313', 'is_open': '1'},
                    {'exchange': 'SSE', 'cal_date': '20260314', 'is_open': '0'},
                    {'exchange': 'SSE', 'cal_date': '20260315', 'is_open': '0'},
                    {'exchange': 'SSE', 'cal_date': '20260316', 'is_open': '1'},
                ])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            summary = sync_exchange_trading_calendar(
                exchange_codes=('SSE',),
                start_date='2026-03-11',
                end_date='2026-03-16',
            )

        self.assertEqual(summary['rows_written'], 6)
        self.assertNotIn('is_open', trade_cal_kwargs[0])
        self.assertTrue(ExchangeTradingCalendar.objects.filter(exchange_code='SSE', trade_date='2026-03-14', is_open=False).exists())
        self.assertTrue(ExchangeTradingCalendar.objects.filter(exchange_code='SSE', trade_date='2026-03-15', is_open=False).exists())
        self.assertTrue(
            ExchangeTradingCalendar.objects.filter(
                exchange_code='SSE',
                trade_date='2026-03-16',
                is_open=True,
            ).exists()
        )
        self.assertEqual(
            ordered_trading_dates_for_exchange('SSE', date(2026, 3, 16)),
            (date(2026, 3, 11), date(2026, 3, 12), date(2026, 3, 13), date(2026, 3, 16)),
        )

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_exchange_trading_calendar_rejects_partial_calendar_payload(self, mock_pro_api):
        ExchangeTradingCalendar.objects.create(
            exchange_code='SSE',
            trade_date=date(2026, 3, 14),
            is_open=False,
        )

        class StubPro:
            def trade_cal(self, **kwargs):
                return pd.DataFrame([
                    {'exchange': 'SSE', 'cal_date': '20260313', 'is_open': '1'},
                    {'exchange': 'SSE', 'cal_date': '20260316', 'is_open': '1'},
                ])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            with self.assertRaisesRegex(ValueError, 'missing 2 calendar dates'):
                sync_exchange_trading_calendar(
                    exchange_codes=('SSE',),
                    start_date='2026-03-13',
                    end_date='2026-03-16',
                )

        self.assertTrue(
            ExchangeTradingCalendar.objects.filter(
                exchange_code='SSE',
                trade_date='2026-03-14',
                is_open=False,
            ).exists()
        )

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_asset_suspensions_persists_full_day_flags(self, mock_pro_api):
        suspend_kwargs = {}

        class StubPro:
            def suspend_d(self, **kwargs):
                suspend_kwargs.update(kwargs)
                return pd.DataFrame([
                    {'ts_code': '600001.SH', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': None},
                    {'ts_code': '000001.SZ', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': '09:30-10:00'},
                ])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            summary = sync_asset_suspensions(start_date='2026-04-25', end_date='2026-04-25')

        self.assertEqual(summary['rows_written'], 2)
        self.assertEqual(summary['full_day_rows'], 1)
        self.assertEqual(suspend_kwargs['suspend_type'], '')
        self.assertTrue(AssetSuspension.objects.filter(asset=self.asset_sse, trade_date='2026-04-25', is_full_day=True).exists())
        self.assertTrue(AssetSuspension.objects.filter(asset=self.asset_szse, trade_date='2026-04-25', is_full_day=False).exists())

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_asset_suspensions_paginates_results(self, mock_pro_api):
        offsets = []

        class StubPro:
            def suspend_d(self, **kwargs):
                offsets.append(kwargs['offset'])
                if kwargs['offset'] == 0:
                    return pd.DataFrame([
                        {'ts_code': '600001.SH', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': None},
                    ])
                if kwargs['offset'] == 1:
                    return pd.DataFrame([
                        {'ts_code': '000001.SZ', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': '09:30-10:00'},
                    ])
                return pd.DataFrame([])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'), patch('apps.markets.tasks.SUSPEND_D_PAGE_LIMIT', 1):
            summary = sync_asset_suspensions(start_date='2026-04-25', end_date='2026-04-25')

        self.assertEqual(offsets, [0, 1, 2])
        self.assertEqual(summary['rows_written'], 2)
        self.assertTrue(AssetSuspension.objects.filter(asset=self.asset_sse, trade_date='2026-04-25').exists())
        self.assertTrue(AssetSuspension.objects.filter(asset=self.asset_szse, trade_date='2026-04-25').exists())

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_asset_suspensions_deduplicates_same_day_rows(self, mock_pro_api):
        class StubPro:
            def suspend_d(self, **kwargs):
                return pd.DataFrame([
                    {'ts_code': '600001.SH', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': '09:30-10:00'},
                    {'ts_code': '600001.SH', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': None},
                    {'ts_code': '000001.SZ', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': '09:30-10:00'},
                    {'ts_code': '000001.SZ', 'trade_date': '20260425', 'suspend_type': 'S', 'suspend_timing': '13:00-14:00'},
                ])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            summary = sync_asset_suspensions(start_date='2026-04-25', end_date='2026-04-25')

        self.assertEqual(summary['rows_written'], 2)
        self.assertEqual(summary['full_day_rows'], 1)

        sse_row = AssetSuspension.objects.get(asset=self.asset_sse, trade_date='2026-04-25')
        self.assertTrue(sse_row.is_full_day)
        self.assertIsNone(sse_row.suspend_timing)

        szse_row = AssetSuspension.objects.get(asset=self.asset_szse, trade_date='2026-04-25')
        self.assertFalse(szse_row.is_full_day)
        self.assertEqual(szse_row.suspend_timing, '09:30-10:00; 13:00-14:00')


class SuspensionOverlapReconciliationCommandTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='600001',
            ts_code='600001.SH',
            name='Suspension Test Asset',
        )
        self.trade_date = date(2026, 4, 30)
        AssetSuspension.objects.create(
            asset=self.asset,
            trade_date=self.trade_date,
            suspend_type='S',
            suspend_timing=None,
            is_full_day=True,
            source='tushare_suspend_d',
        )
        OHLCV.objects.create(
            asset=self.asset,
            date=self.trade_date,
            open=Decimal('10.0'),
            high=Decimal('10.2'),
            low=Decimal('9.8'),
            close=Decimal('10.1'),
            adj_close=Decimal('10.1'),
            volume=100000,
            amount=Decimal('1010000.0'),
        )

    def _write_report(self, temp_dir):
        report_path = Path(temp_dir) / 'asset_lifecycle_issues.csv'
        with report_path.open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=[
                'metric_family',
                'metric_name',
                'rule_name',
                'report_scope',
                'issue_type',
                'severity',
                'asset_id',
                'asset_symbol',
                'asset_ts_code',
                'asset_name',
                'listing_status',
                'list_date',
                'delist_date',
                'field_name',
                'first_observed_date',
                'last_observed_date',
                'details',
            ])
            writer.writeheader()
            writer.writerow({
                'metric_family': 'asset_lifecycle',
                'metric_name': 'trade_date',
                'rule_name': 'ohlcv_on_full_day_suspension',
                'report_scope': 'asset_lifecycle',
                'issue_type': 'ohlcv_on_full_day_suspension',
                'severity': 'warning',
                'asset_id': '1',
                'asset_symbol': '600001',
                'asset_ts_code': '600001.SH',
                'asset_name': 'Suspension Test Asset',
                'listing_status': 'A',
                'list_date': '',
                'delist_date': '',
                'field_name': 'trade_date',
                'first_observed_date': '2026-04-30',
                'last_observed_date': '2026-04-30',
                'details': 'OHLCV exists on full-day suspension dates: 2026-04-30..2026-04-30 (1 rows).',
            })
        return report_path

    @patch('apps.markets.management.commands.reconcile_suspension_ohlcv_overlaps._get_akshare_module')
    def test_reconcile_suspension_ohlcv_overlaps_reports_verified_rows_without_deleting(self, mock_get_akshare_module):
        class StubAk:
            @staticmethod
            def news_trade_notify_suspend_baidu(date, cookie=None):
                return pd.DataFrame([
                    {
                        '股票代码': '600001',
                        '股票简称': 'Suspension Test Asset',
                        '交易所代码': 'SH',
                        '停牌时间': '2026-04-30',
                        '复牌时间': '2026-05-06',
                        '停牌事项说明': '重要公告',
                        '市值': '100000000',
                        '公告日期': '2026-04-30',
                        '公告时间': '--',
                        '证券类型': 'stock',
                        '市场类型': 'ab',
                        '是否跳过': '1',
                    }
                ])

        mock_get_akshare_module.return_value = StubAk()

        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = self._write_report(temp_dir)
            output_path = Path(temp_dir) / 'reconciliation.csv'

            call_command(
                'reconcile_suspension_ohlcv_overlaps',
                csv_file=str(report_path),
                output_file=str(output_path),
            )

            with output_path.open(newline='', encoding='utf-8') as handle:
                rows = list(csv.DictReader(handle))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['trade_date'], '2026-04-30')
        self.assertEqual(rows[0]['akshare_verified'], 'True')
        self.assertEqual(rows[0]['action'], 'would_delete')
        self.assertTrue(OHLCV.objects.filter(asset=self.asset, date=self.trade_date).exists())

    @patch('apps.markets.management.commands.reconcile_suspension_ohlcv_overlaps._get_akshare_module')
    def test_reconcile_suspension_ohlcv_overlaps_execute_deletes_verified_rows(self, mock_get_akshare_module):
        class StubAk:
            @staticmethod
            def news_trade_notify_suspend_baidu(date, cookie=None):
                return pd.DataFrame([
                    {
                        '股票代码': '600001',
                        '股票简称': 'Suspension Test Asset',
                        '交易所代码': 'SH',
                        '停牌时间': '2026-04-30',
                        '复牌时间': '2026-05-06',
                        '停牌事项说明': '重要公告',
                        '市值': '100000000',
                        '公告日期': '2026-04-30',
                        '公告时间': '--',
                        '证券类型': 'stock',
                        '市场类型': 'ab',
                        '是否跳过': '1',
                    }
                ])

        mock_get_akshare_module.return_value = StubAk()

        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = self._write_report(temp_dir)
            output_path = Path(temp_dir) / 'reconciliation.csv'

            call_command(
                'reconcile_suspension_ohlcv_overlaps',
                csv_file=str(report_path),
                output_file=str(output_path),
                execute=True,
            )

            with output_path.open(newline='', encoding='utf-8') as handle:
                rows = list(csv.DictReader(handle))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['action'], 'deleted')
        self.assertEqual(rows[0]['deleted_rows'], '1')
        self.assertFalse(OHLCV.objects.filter(asset=self.asset, date=self.trade_date).exists())


class IndexConstituentSyncTests(TestCase):
    def setUp(self):
        self.sse = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.szse = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')
        self.existing_asset = Asset.objects.create(
            market=self.sse,
            symbol='600001',
            ts_code='600001.SH',
            name='Existing Overlap Asset',
        )

    def _stub_pro(self):
        class StubPro:
            def stock_basic(self, **kwargs):
                if kwargs['list_status'] == 'L':
                    return pd.DataFrame([
                        {'ts_code': '600001.SH', 'symbol': '600001', 'name': 'Existing Member Asset', 'list_date': '20100105', 'list_status': 'L'},
                        {'ts_code': '600002.SH', 'symbol': '600002', 'name': 'New Member Asset', 'list_date': '20120608', 'list_status': 'L'},
                    ])
                return pd.DataFrame([])

            def index_weight(self, **kwargs):
                index_code = kwargs['index_code']
                if index_code == '000905.SH':
                    return pd.DataFrame([
                        {'trade_date': '20260325', 'con_code': '600001.SH', 'weight': 4.2},
                        {'trade_date': '20260425', 'con_code': '600001.SH', 'weight': 4.8},
                        {'trade_date': '20260425', 'con_code': '600002.SH', 'weight': 3.9},
                    ])
                return pd.DataFrame([])

        return StubPro()

    @patch('apps.markets.tasks.sync_asset_history.delay')
    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_index_constituents_persists_membership_tags_and_dedupes_dispatch(self, mock_pro_api, mock_delay):
        mock_pro_api.return_value = self._stub_pro()

        output = StringIO()
        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            call_command(
                'sync_index_constituents',
                start_date='2026-03-25',
                end_date='2026-04-25',
                stdout=output,
            )

        self.existing_asset.refresh_from_db()
        new_member_asset = Asset.objects.get(ts_code='600002.SH')

        self.assertCountEqual(self.existing_asset.membership_tags, ['CSI500'])
        self.assertCountEqual(new_member_asset.membership_tags, ['CSI500'])

        self.assertEqual(IndexMembership.objects.filter(asset=self.existing_asset, trade_date='2026-04-25').count(), 1)
        self.assertEqual(IndexMembership.objects.filter(index_code='000905.SH').count(), 3)

        self.assertEqual(mock_delay.call_count, 2)
        dispatched_symbols = {call.args[0] for call in mock_delay.call_args_list}
        self.assertEqual(dispatched_symbols, {'600001', '600002'})

        rendered_output = output.getvalue()
        self.assertIn('current_union_count=2', rendered_output)
        self.assertIn('overlap_count=0', rendered_output)
        self.assertIn('new_assets=1', rendered_output)
        self.assertIn('dispatched_assets=2', rendered_output)

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_index_constituent_universe_chunks_large_index_weight_ranges(self, mock_pro_api):
        class StubPro:
            def __init__(self):
                self.index_weight_calls = []

            def stock_basic(self, **kwargs):
                if kwargs['list_status'] == 'L':
                    return pd.DataFrame([
                        {'ts_code': '600001.SH', 'symbol': '600001', 'name': 'Existing Overlap Asset', 'list_date': '20100105', 'list_status': 'L'},
                        {'ts_code': '600002.SH', 'symbol': '600002', 'name': 'New Member Asset', 'list_date': '20120608', 'list_status': 'L'},
                    ])
                return pd.DataFrame([])

            def index_weight(self, **kwargs):
                self.index_weight_calls.append((kwargs['index_code'], kwargs['start_date'], kwargs['end_date']))
                if kwargs['start_date'] == '20260101':
                    return pd.DataFrame([
                        {'trade_date': '20260102', 'con_code': '600001.SH', 'weight': 4.2},
                    ])
                if kwargs['start_date'] == '20260103':
                    return pd.DataFrame([
                        {'trade_date': '20260105', 'con_code': '600002.SH', 'weight': 3.9},
                    ])
                return pd.DataFrame([])

        stub_pro = StubPro()
        mock_pro_api.return_value = stub_pro

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'), patch('apps.markets.tasks.INDEX_WEIGHT_SYNC_WINDOW_DAYS', 2):
            from .tasks import sync_index_constituent_universe

            summary = sync_index_constituent_universe(
                index_codes=('000905.SH',),
                start_date=date(2026, 1, 1),
                end_date=date(2026, 1, 5),
                dispatch_assets=False,
                membership_prefill_days=0,
            )

        self.assertEqual(
            stub_pro.index_weight_calls,
            [
                ('000905.SH', '20260101', '20260102'),
                ('000905.SH', '20260103', '20260104'),
                ('000905.SH', '20260105', '20260105'),
            ],
        )
        self.assertEqual(summary['historical_membership_rows_seen'], 2)
        self.assertEqual(summary['membership_rows_created'], 2)
        self.assertEqual(summary['latest_trade_dates']['000905.SH'], '20260105')
        self.assertTrue(IndexMembership.objects.filter(index_code='000905.SH', trade_date='2026-01-02').exists())
        self.assertTrue(IndexMembership.objects.filter(index_code='000905.SH', trade_date='2026-01-05').exists())

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_index_constituent_universe_prefills_membership_before_requested_start(self, mock_pro_api):
        class StubPro:
            def __init__(self):
                self.index_weight_calls = []

            def stock_basic(self, **kwargs):
                if kwargs['list_status'] == 'L':
                    return pd.DataFrame([
                        {'ts_code': '600001.SH', 'symbol': '600001', 'name': 'Departed Member Asset', 'list_date': '20090105', 'list_status': 'L'},
                        {'ts_code': '600002.SH', 'symbol': '600002', 'name': 'Current Member Asset', 'list_date': '20090105', 'list_status': 'L'},
                    ])
                return pd.DataFrame([])

            def index_weight(self, **kwargs):
                self.index_weight_calls.append((kwargs['start_date'], kwargs['end_date']))
                rows = []
                if kwargs['start_date'] <= '20091231' <= kwargs['end_date']:
                    rows.append({'trade_date': '20091231', 'con_code': '600001.SH', 'weight': 4.0})
                if kwargs['start_date'] <= '20100129' <= kwargs['end_date']:
                    rows.append({'trade_date': '20100129', 'con_code': '600002.SH', 'weight': 3.9})
                return pd.DataFrame(rows)

        stub_pro = StubPro()
        mock_pro_api.return_value = stub_pro

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'), patch('apps.markets.tasks.INDEX_WEIGHT_SYNC_WINDOW_DAYS', 62):
            from .tasks import sync_index_constituent_universe

            summary = sync_index_constituent_universe(
                index_codes=('000905.SH',),
                start_date=date(2010, 1, 1),
                end_date=date(2010, 1, 31),
                dispatch_assets=False,
            )

        self.assertEqual(stub_pro.index_weight_calls, [('20091201', '20100131')])
        self.assertEqual(summary['membership_prefill_days'], 31)
        self.assertEqual(summary['membership_pull_start_date'], '2009-12-01')

        # The pre-start snapshot is what lets the earliest requested trading dates resolve.
        self.assertTrue(IndexMembership.objects.filter(index_code='000905.SH', trade_date='2009-12-31').exists())
        ensure_pit_membership_coverage([date(2010, 1, 4)], context='membership prefill test')

        # Current-membership tags stay anchored to the latest snapshot, not the prefilled one.
        self.assertEqual(summary['latest_trade_dates']['000905.SH'], '20100129')
        self.assertEqual(summary['current_union_ts_codes'], ['600002.SH'])
        self.assertCountEqual(Asset.objects.get(ts_code='600002.SH').membership_tags, ['CSI500'])
        self.assertCountEqual(Asset.objects.get(ts_code='600001.SH').membership_tags, [])

    @patch('apps.markets.tasks.time.sleep')
    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_index_constituent_universe_retries_tushare_rate_limit(self, mock_pro_api, mock_sleep):
        class StubPro:
            def __init__(self):
                self.index_weight_calls = 0

            def stock_basic(self, **kwargs):
                if kwargs['list_status'] == 'L':
                    return pd.DataFrame([
                        {'ts_code': '600001.SH', 'symbol': '600001', 'name': 'Existing Overlap Asset', 'list_date': '20100105', 'list_status': 'L'},
                    ])
                return pd.DataFrame([])

            def index_weight(self, **kwargs):
                self.index_weight_calls += 1
                if self.index_weight_calls == 1:
                    raise Exception('频率超限')
                return pd.DataFrame([
                    {'trade_date': '20260104', 'con_code': '600001.SH', 'weight': 4.2},
                ])

        stub_pro = StubPro()
        mock_pro_api.return_value = stub_pro

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'), patch('apps.markets.tasks.INDEX_WEIGHT_REQUEST_SLEEP_SECONDS', 0), patch('apps.markets.tasks.INDEX_WEIGHT_RETRY_SLEEP_SECONDS', 0):
            from .tasks import sync_index_constituent_universe

            summary = sync_index_constituent_universe(
                index_codes=('000905.SH',),
                start_date=date(2026, 1, 4),
                end_date=date(2026, 1, 4),
                dispatch_assets=False,
                membership_prefill_days=0,
            )

        self.assertEqual(stub_pro.index_weight_calls, 2)
        self.assertEqual(mock_sleep.call_count, 1)
        self.assertEqual(summary['membership_rows_created'], 1)
        self.assertEqual(summary['latest_trade_dates']['000905.SH'], '20260104')

    @patch('apps.markets.tasks.sync_asset_suspensions')
    @patch('apps.markets.tasks.sync_exchange_trading_calendar')
    @patch('apps.markets.tasks.sync_benchmark_index_history')
    @patch('apps.markets.tasks._post_sync_chain')
    @patch('apps.markets.tasks.chord')
    @patch('apps.markets.tasks.sync_asset_history.s')
    @patch('apps.markets.tasks.sync_index_constituent_universe')
    def test_sync_daily_a_shares_queues_post_sync_refresh_after_by_date_sync(
        self,
        mock_sync_universe,
        mock_signature,
        mock_chord,
        mock_post_sync_chain,
        mock_benchmark_sync,
        mock_calendar_sync,
        mock_suspension_sync,
    ):
        mock_calendar_sync.return_value = {
            'latest_trade_dates': {'SSE': '2026-04-25', 'SZSE': '2026-04-25'},
            'rows_written': 2,
        }
        mock_benchmark_sync.return_value = {
            'latest_trade_dates': {'000905.SH': '20260425'},
            'rows_written': 3,
        }
        mock_suspension_sync.return_value = {
            'rows_written': 1,
            'full_day_rows': 1,
        }
        mock_sync_universe.return_value = {
            'current_union_count': 3,
            'overlap_count': 0,
            'current_constituent_counts': {'000905.SH': 3},
            'current_union_ts_codes': ['000001.SZ', '600001.SH', '600002.SH'],
            'new_current_union_ts_codes': [],
        }
        mock_body = MagicMock()
        mock_post_sync_chain.return_value = mock_body

        Asset.objects.create(
            market=self.sse,
            symbol='600002',
            ts_code='600002.SH',
            name='Member Asset B',
        )
        Asset.objects.create(
            market=self.szse,
            symbol='000001',
            ts_code='000001.SZ',
            name='Member Asset C',
        )

        result = sync_daily_a_shares(target_date='2026-04-25')

        self.assertIn('Queued post-sync refresh', result)
        self.assertIn('0 warmup repair(s)', result)
        # The ~500-task per-asset chord is gone: standard assets are covered by the
        # by-date chain head, so no sync_asset_history signature is built for them.
        self.assertEqual(mock_signature.call_count, 0)
        mock_chord.assert_not_called()
        mock_calendar_sync.assert_called_once_with(
            exchange_codes=('SSE', 'SZSE'),
            start_date=date(2026, 4, 25) - timedelta(days=TRADING_CALENDAR_SYNC_LOOKBACK_DAYS),
            end_date=date(2026, 4, 25),
        )
        mock_benchmark_sync.assert_called_once()
        # Whole-market suspensions: no union ts_codes filter.
        mock_suspension_sync.assert_called_once_with(
            start_date=date(2026, 4, 25), end_date=date(2026, 4, 25), ts_codes=None,
        )
        mock_post_sync_chain.assert_called_once_with(
            date(2026, 4, 25), ['000001.SZ', '600001.SH', '600002.SH'],
        )
        mock_body.apply_async.assert_called_once_with()

    @patch('apps.markets.tasks.sync_asset_suspensions')
    @patch('apps.markets.tasks.sync_exchange_trading_calendar')
    @patch('apps.markets.tasks.sync_benchmark_index_history')
    @patch('apps.markets.tasks._post_sync_chain')
    @patch('apps.markets.tasks.chord')
    @patch('apps.markets.tasks.sync_asset_history.s')
    @patch('apps.markets.tasks.sync_index_constituent_universe')
    def test_sync_daily_a_shares_keeps_a_warmup_only_chord_for_new_pre_floor_assets(
        self,
        mock_sync_universe,
        mock_signature,
        mock_chord,
        mock_post_sync_chain,
        mock_benchmark_sync,
        mock_calendar_sync,
        mock_suspension_sync,
    ):
        mock_calendar_sync.return_value = {
            'latest_trade_dates': {'SSE': '2026-04-25', 'SZSE': '2026-04-25'},
            'rows_written': 2,
        }
        mock_benchmark_sync.return_value = {
            'latest_trade_dates': {'000905.SH': '20260425'},
            'rows_written': 3,
        }
        mock_suspension_sync.return_value = {
            'rows_written': 0,
            'full_day_rows': 0,
        }
        mock_sync_universe.return_value = {
            'current_union_count': 1,
            'overlap_count': 0,
            'current_constituent_counts': {'000905.SH': 1},
            'current_union_ts_codes': ['600001.SH'],
            'new_current_union_ts_codes': ['600001.SH'],
        }
        mock_signature.side_effect = ['sig-warmup']
        mock_body = MagicMock()
        mock_post_sync_chain.return_value = mock_body
        mock_chord_runner = MagicMock()
        mock_chord.return_value = mock_chord_runner

        Asset.objects.filter(pk=self.existing_asset.pk).update(list_date=date(1993, 1, 1))
        self.existing_asset.refresh_from_db()

        result = sync_daily_a_shares(target_date='2026-04-25')

        self.assertIn('Queued post-sync refresh', result)
        self.assertIn('1 warmup repair(s)', result)
        # Only the warmup repair is fanned out; standard OHLCV comes from the head.
        self.assertEqual(mock_signature.call_count, 1)

        warmup_call = mock_signature.call_args_list[0]
        self.assertEqual(warmup_call.args[:4], ('600001', 'Existing Overlap Asset', 'SSE', True))
        self.assertEqual(warmup_call.kwargs['repair_end_date'], '2026-04-25')
        self.assertTrue(warmup_call.kwargs['allow_pre_floor_repair'])
        self.assertLess(warmup_call.kwargs['repair_start_date'], '2026-04-25')

        mock_chord.assert_called_once_with(['sig-warmup'])
        mock_chord_runner.assert_called_once_with(mock_body)
        mock_body.apply_async.assert_not_called()

    @patch('apps.markets.tasks.sync_asset_suspensions')
    @patch('apps.markets.tasks.sync_exchange_trading_calendar')
    @patch('apps.markets.tasks.sync_benchmark_index_history')
    @patch('apps.markets.tasks._post_sync_chain')
    @patch('apps.markets.tasks.sync_index_constituent_universe')
    def test_sync_daily_a_shares_runs_post_sync_chain_directly_when_no_warmup(
        self,
        mock_sync_universe,
        mock_post_sync_chain,
        mock_benchmark_sync,
        mock_calendar_sync,
        mock_suspension_sync,
    ):
        mock_calendar_sync.return_value = {
            'latest_trade_dates': {'SSE': '2026-04-25', 'SZSE': '2026-04-25'},
            'rows_written': 2,
        }
        mock_benchmark_sync.return_value = {
            'latest_trade_dates': {'000905.SH': '20260425'},
            'rows_written': 2,
        }
        mock_suspension_sync.return_value = {
            'rows_written': 0,
            'full_day_rows': 0,
        }
        mock_sync_universe.return_value = {
            'current_union_count': 1,
            'overlap_count': 0,
            'current_constituent_counts': {'000905.SH': 1},
            'current_union_ts_codes': ['600999.SH'],
            'new_current_union_ts_codes': [],
        }
        mock_body = MagicMock()
        mock_post_sync_chain.return_value = mock_body

        result = sync_daily_a_shares(target_date='2026-04-25')

        self.assertIn('Queued post-sync refresh', result)
        mock_calendar_sync.assert_called_once_with(
            exchange_codes=('SSE', 'SZSE'),
            start_date=date(2026, 4, 25) - timedelta(days=TRADING_CALENDAR_SYNC_LOOKBACK_DAYS),
            end_date=date(2026, 4, 25),
        )
        mock_benchmark_sync.assert_called_once()
        mock_suspension_sync.assert_called_once_with(
            start_date=date(2026, 4, 25), end_date=date(2026, 4, 25), ts_codes=None,
        )
        mock_post_sync_chain.assert_called_once_with(date(2026, 4, 25), ['600999.SH'])
        # No warmup header at all: the chain starts itself at the by-date head.
        mock_body.apply_async.assert_called_once_with()

    def test_post_sync_chain_head_is_the_by_date_sync_and_capital_flow_derives_last(self):
        body = _post_sync_chain(date(2026, 4, 25), ['600000.SH', '000001.SZ'])

        self.assertEqual(
            [link.task for link in body.tasks],
            [
                'apps.markets.tasks.sync_full_market_by_date',
                'apps.markets.tasks.refresh_pit_benchmarks_step',
                'apps.analytics.tasks.calculate_indicators_step',
                'apps.analytics.tasks.calculate_signals_step',
                'apps.factors.tasks.calculate_factor_scores_step',
                'apps.factors.tasks.derive_capital_flow_step',
            ],
        )
        # The by-date head is immutable so a warmup chord's header results cannot
        # clobber target_date; its own return dict flows to link 1 as ``previous``.
        head = body.tasks[0]
        self.assertTrue(head.immutable)
        self.assertEqual(head.args, ())
        self.assertEqual(head.kwargs, {
            'target_date': '2026-04-25',
            'derive_capital_flow': False,
        })
        # Capital flow derivation last is the whole point of the shape: the head
        # writes the raw moneyflow/margin rows, factor scores still read the previous
        # session's CapitalFlowSnapshot exactly as before, and the provider-free
        # derivation runs last. It used to sit second in the single old task and eat
        # the entire 1800s budget, so factor scores, indicators and signals never ran
        # on any recorded night (2026-11-20, three SoftTimeLimitExceeded tracebacks
        # inside backfill_capital_flow_snapshots).
        self.assertEqual(body.tasks[-1].task, 'apps.factors.tasks.derive_capital_flow_step')
        self.assertEqual(body.tasks[1].kwargs, {
            'target_date': '2026-04-25',
            'ts_codes': ['600000.SH', '000001.SZ'],
        })
        for link in body.tasks[1:]:
            # A business positional would silently receive the predecessor's return
            # value, and an immutable signature would never receive it at all.
            self.assertEqual(link.args, (), link.task)
            self.assertFalse(link.immutable, link.task)
            self.assertEqual(link.kwargs.get('target_date'), '2026-04-25', link.task)

    def test_post_sync_chain_steps_declare_their_own_time_limits(self):
        """The only defence against the 60s regression.

        Every step is now a dispatched chain link, so the global 60s/300s pair applies
        for real; while they were inline calls inside one 1800s task it never did. A
        step without a declaration is killed mid-night, and because a chain stops at
        the failing link, everything behind it is lost with it.
        """
        expected = {
            'apps.markets.tasks.sync_full_market_by_date': (sync_full_market_by_date, 900, 1000),
            'apps.markets.tasks.refresh_pit_benchmarks_step': (refresh_pit_benchmarks_step, 600, 660),
            'apps.analytics.tasks.calculate_indicators_step': (calculate_indicators_step, 600, 660),
            'apps.analytics.tasks.calculate_signals_step': (calculate_signals_step, 600, 660),
            'apps.factors.tasks.calculate_factor_scores_step': (calculate_factor_scores_step, 600, 660),
            'apps.factors.tasks.derive_capital_flow_step': (derive_capital_flow_step, 600, 660),
        }
        self.assertEqual(set(expected), {link.task for link in _post_sync_chain(date(2026, 4, 25), []).tasks})
        for name, (task, soft_limit, hard_limit) in expected.items():
            self.assertEqual((task.soft_time_limit, task.time_limit), (soft_limit, hard_limit), name)

    @patch('apps.factors.tasks.derive_capital_flow_for_date', return_value=7)
    def test_derive_capital_flow_step_is_provider_free_and_merges_the_envelope(self, mock_derive):
        envelope = derive_capital_flow_step(
            {'target_date': '2026-04-25', 'ts_codes': ['600000.SH']},
            target_date='2026-04-25',
        )

        mock_derive.assert_called_once_with(date(2026, 4, 25))
        self.assertEqual(envelope['target_date'], '2026-04-25')
        self.assertEqual(envelope['ts_codes'], ['600000.SH'])
        self.assertEqual(envelope['capital_flow'], 'Derived 7 capital-flow row(s) for 2026-04-25')

    @patch('apps.factors.tasks.call_command')
    def test_capital_flow_step_refreshes_one_session_not_the_lookback_window(self, mock_call):
        """The per-asset task stays defined for manual/back-compat use.

        Measured at 300 assets over a single session the backfill costs ~1.05 s per
        asset, so the full universe fits the 3000 s limit; over the wrapper's 20-day
        lookback it does not. It is no longer the nightly chain link -- the chain's
        provider-free derivation is ``derive_capital_flow_step``.
        """
        sync_capital_flow_step({'target_date': '2026-04-25'}, target_date='2026-04-25')

        args, kwargs = mock_call.call_args
        self.assertEqual(args[0], 'backfill_capital_flow_snapshots')
        self.assertEqual(kwargs['start_date'], '2026-04-25')
        self.assertEqual(kwargs['end_date'], '2026-04-25')


    @patch('apps.markets.tasks.sync_asset_history.delay')
    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_index_constituents_can_dispatch_only_current_membership_changes(self, mock_pro_api, mock_delay):
        mock_pro_api.return_value = self._stub_pro()

        Asset.objects.create(
            market=self.sse,
            symbol='600002',
            ts_code='600002.SH',
            name='Existing Member Asset',
            membership_tags=['CSI500'],
        )
        removed_asset = Asset.objects.create(
            market=self.sse,
            symbol='600003',
            ts_code='600003.SH',
            name='Removed Asset',
            membership_tags=['CSI500'],
        )
        IndexMembership.objects.create(
            asset=removed_asset,
            index_code='000905.SH',
            index_name='CSI 500',
            trade_date='2026-03-25',
            weight=1.1,
        )

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            from .tasks import sync_index_constituent_universe
            summary = sync_index_constituent_universe(
                start_date=date(2026, 3, 25),
                end_date=date(2026, 4, 25),
                dispatch_assets=True,
                dispatch_changed_assets_only=True,
            )

        self.existing_asset.refresh_from_db()
        removed_asset.refresh_from_db()

        self.assertEqual(summary['dispatched_assets'], 1)
        dispatched_symbols = {call.args[0] for call in mock_delay.call_args_list}
        self.assertEqual(dispatched_symbols, {'600001'})
        self.assertCountEqual(self.existing_asset.membership_tags, ['CSI500'])
        self.assertEqual(removed_asset.membership_tags, [])

    @patch('apps.markets.tasks.sync_index_constituent_universe')
    def test_sync_monthly_index_memberships_uses_change_only_dispatch(self, mock_sync):
        mock_sync.return_value = {
            'current_union_count': 3,
            'overlap_count': 0,
            'current_constituent_counts': {'000905.SH': 3},
            'dispatched_assets': 2,
        }

        result = sync_monthly_index_memberships()

        self.assertIn('Dispatched 2 membership-change tasks', result)
        self.assertEqual(mock_sync.call_args.kwargs['index_codes'], ('000905.SH',))
        self.assertTrue(mock_sync.call_args.kwargs['dispatch_assets'])
        self.assertFalse(mock_sync.call_args.kwargs['force_floor_backfill'])
        self.assertTrue(mock_sync.call_args.kwargs['dispatch_changed_assets_only'])

    @patch('apps.markets.tasks.ts.pro_api')
    def test_sync_benchmark_index_history_persists_rows(self, mock_pro_api):
        class StubPro:
            def index_daily(self, **kwargs):
                index_code = kwargs['ts_code']
                if index_code == '000905.SH':
                    return pd.DataFrame([
                        {'trade_date': '20260425', 'open': 3900.0, 'high': 3950.0, 'low': 3890.0, 'close': 3940.0},
                        {'trade_date': '20260424', 'open': 3880.0, 'high': 3910.0, 'low': 3870.0, 'close': 3900.0},
                    ])
                return pd.DataFrame([])

        mock_pro_api.return_value = StubPro()

        with patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            summary = sync_benchmark_index_history(start_date='2026-04-24', end_date='2026-04-25')

        # Both CSI 500 series are benchmark prices, so the default sync covers the price index
        # and the total-return index. The stub feeds bars for the price index only, which is why
        # the row assertions below stay scoped to 000905.SH.
        self.assertEqual(summary['index_codes'], ['000905.SH', 'H00905.CSI'])
        self.assertEqual(BenchmarkIndexDaily.objects.filter(index_code='000905.SH').count(), 2)
        self.assertEqual(
            BenchmarkIndexDaily.objects.get(index_code='000905.SH', trade_date='2026-04-25').close,
            Decimal('3940.0'),
        )


class PostSyncChainLinkContractTests(TestCase):
    """The chain's link contract, exercised through celery rather than by hand.

    ``trace.py`` hands each link its predecessor's return value as positional
    argument 0. Getting a step's signature backwards does not raise: the step
    silently receives a dict where it expects ``target_date``, the fan-outs end up
    with an empty ``ts_codes``, and the night looks like it ran. Only executing the
    real chain shows that, so this runs it eagerly instead of asserting on the
    signatures alone.
    """

    #: A by-date head summary with every family ok.
    BY_DATE_OK = {
        'trade_date': '2026-04-25',
        'families': {
            'daily': {'status': 'ok', 'rows': 2},
            'adj_factor': {'status': 'ok', 'rows': 2},
            'daily_basic': {'status': 'ok', 'rows': 2},
            'moneyflow': {'status': 'ok', 'rows': 2},
            'margin': {'status': 'ok', 'rows': 2},
        },
        'capital_flow_rows': 0,
        'failures': [],
    }

    def setUp(self):
        self._original_eager_settings = (
            project_app.conf.task_always_eager,
            project_app.conf.task_eager_propagates,
        )
        project_app.conf.task_always_eager = True
        project_app.conf.task_eager_propagates = True
        self.addCleanup(self._restore_eager_settings)

    def _restore_eager_settings(self):
        # Process-wide, so it has to be put back even when an assertion fails.
        project_app.conf.task_always_eager = self._original_eager_settings[0]
        project_app.conf.task_eager_propagates = self._original_eager_settings[1]

    @patch('apps.factors.tasks.derive_capital_flow_for_date', return_value=4)
    @patch('apps.factors.tasks.calculate_factor_scores_for_date', return_value='factor-scores-ok')
    @patch('apps.analytics.tasks.calculate_signals_for_all_assets', return_value='signals-ok')
    @patch('apps.analytics.tasks.calculate_indicators_for_all_assets', return_value='indicators-ok')
    @patch('apps.markets.tasks.refresh_latest_point_in_time_union_benchmark', return_value={
        'benchmark_code': 'CSI500_PIT', 'refresh_mode': 'incremental',
    })
    @patch('apps.markets.tasks.sync_full_market_by_date.run', return_value=BY_DATE_OK)
    def test_every_link_carries_forward_the_ts_codes_the_first_link_was_given(
        self,
        mock_by_date,
        mock_pit_benchmark,
        mock_indicators,
        mock_signals,
        mock_factor_scores,
        mock_derive,
    ):
        source_ts_codes = ['600000.SH', '000001.SZ']

        final = _post_sync_chain(date(2026, 4, 25), source_ts_codes).apply_async().get()

        # The by-date head receives its business kwargs only and hands its summary
        # dict to the first post-sync link as ``previous``: all five ok families
        # count as synced, and the envelope is still JSON scalars.
        mock_by_date.assert_called_once_with(target_date='2026-04-25', derive_capital_flow=False)
        self.assertEqual(final['synced_assets'], 5)
        self.assertEqual(final['sync_failures'], 0)
        self.assertEqual(final['ts_codes'], source_ts_codes)
        self.assertEqual(mock_indicators.call_args.kwargs['ts_codes'], source_ts_codes)
        self.assertEqual(mock_signals.call_args.kwargs['ts_codes'], source_ts_codes)
        # The date has to survive every hop, including the two that only forward it.
        for mock in (mock_pit_benchmark, mock_indicators, mock_signals, mock_factor_scores):
            self.assertEqual(mock.call_args.kwargs['target_date'], '2026-04-25')
        # Link 5 is now the provider-free derivation from the raw rows the head wrote.
        mock_derive.assert_called_once_with(date(2026, 4, 25))
        self.assertEqual(final['capital_flow'], 'Derived 4 capital-flow row(s) for 2026-04-25')
        self.assertEqual(
            sorted(final),
            ['capital_flow', 'factor_scores', 'indicators', 'pit_benchmarks', 'signals',
             'sync_failures', 'synced_assets', 'target_date', 'ts_codes'],
        )
        for value in final.values():
            self.assertIsInstance(value, (str, int, list), f'not a JSON scalar: {value!r}')

    @patch('apps.markets.tasks.sync_full_market_by_date.run', return_value={
        'trade_date': '2026-04-25',
        'families': {
            'daily': {'status': 'ok', 'rows': 2},
            'adj_factor': {'status': 'ok', 'rows': 2},
            'daily_basic': {'status': 'ok', 'rows': 2},
        },
        'capital_flow_rows': 0,
        'failures': [],
    })
    @patch('apps.markets.tasks.sync_asset_history.run',
           return_value={'ts_code': 'warmup', 'status': 'ok'})
    @patch('apps.factors.tasks.derive_capital_flow_for_date', return_value=2)
    @patch('apps.factors.tasks.calculate_factor_scores_for_date', return_value='factor-scores-ok')
    @patch('apps.analytics.tasks.calculate_signals_for_all_assets', return_value='signals-ok')
    @patch('apps.analytics.tasks.calculate_indicators_for_all_assets', return_value='indicators-ok')
    @patch('apps.markets.tasks.refresh_latest_point_in_time_union_benchmark', return_value={
        'benchmark_code': 'CSI500_PIT', 'refresh_mode': 'incremental',
    })
    def test_warmup_chord_header_results_do_not_clobber_the_by_date_head(
        self,
        mock_pit_benchmark,
        mock_indicators,
        mock_signals,
        mock_factor_scores,
        mock_derive,
        mock_warmup,
        mock_by_date,
    ):
        """The production path: ``chord(warmup)(chain)``, not a bare chain.

        The warmup header's results are prepended to the chain's first link, which is
        why that head must be immutable: otherwise the list would land in
        ``target_date`` and the by-date sync would run for the wrong day. What must
        arrive as ``previous`` at link 1 is the by-date task's summary dict (3 ok
        families here), never the warmup result list (2 items here).
        """
        market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        ts_codes = ['600001.SH', '600002.SH']
        for ts_code in ts_codes:
            Asset.objects.create(
                market=market, symbol=ts_code.split('.')[0], ts_code=ts_code,
                name=ts_code, list_date=date(2000, 1, 1),
            )
        asset_map = Asset.objects.in_bulk(ts_codes, field_name='ts_code')
        signatures = _build_asset_history_warmup_signatures(
            asset_map, ts_codes, date(2026, 4, 25),
        )
        self.assertEqual(len(signatures), 2)

        final = chord(signatures)(_post_sync_chain(date(2026, 4, 25), ts_codes)).get()

        self.assertEqual(mock_warmup.call_count, 2)
        # The chord header's list got nowhere near target_date: the head is immutable
        # and ran with its own kwargs only.
        mock_by_date.assert_called_once_with(target_date='2026-04-25', derive_capital_flow=False)
        self.assertEqual(final['synced_assets'], 3)
        self.assertEqual(final['sync_failures'], 0)
        self.assertEqual(final['ts_codes'], ts_codes)
        self.assertEqual(mock_indicators.call_args.kwargs['ts_codes'], ts_codes)
        self.assertEqual(mock_pit_benchmark.call_args.kwargs['target_date'], '2026-04-25')
        mock_derive.assert_called_once_with(date(2026, 4, 25))


class PointInTimeUniverseResolutionTests(TestCase):
    def setUp(self):
        self.sse = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.szse = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')
        self.member_asset = Asset.objects.create(
            market=self.sse,
            symbol='600001',
            ts_code='600001.SH',
            name='Member Asset',
        )
        self.second_member_asset = Asset.objects.create(
            market=self.sse,
            symbol='600002',
            ts_code='600002.SH',
            name='Second Member Asset',
        )
        self.dropped_asset = Asset.objects.create(
            market=self.szse,
            symbol='000001',
            ts_code='000001.SZ',
            name='Dropped Asset',
        )

        IndexMembership.objects.bulk_create([
            IndexMembership(
                asset=self.member_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date='2026-04-01',
                weight=Decimal('4.20'),
            ),
            IndexMembership(
                asset=self.second_member_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date='2026-04-01',
                weight=Decimal('3.10'),
            ),
            IndexMembership(
                asset=self.dropped_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date='2026-04-01',
                weight=Decimal('2.60'),
            ),
            IndexMembership(
                asset=self.member_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date='2026-04-15',
                weight=Decimal('4.80'),
            ),
            IndexMembership(
                asset=self.second_member_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date='2026-04-15',
                weight=Decimal('3.40'),
            ),
        ])

    def test_resolve_point_in_time_union_membership_uses_latest_snapshot_on_or_before_date(self):
        payload = resolve_point_in_time_union_membership(date(2026, 4, 20))

        self.assertEqual(payload['snapshot_dates']['000905.SH'], '2026-04-15')
        self.assertEqual(payload['constituent_count'], 2)
        self.assertEqual(payload['overlap_count'], 0)
        self.assertCountEqual(
            payload['asset_ids'],
            [self.member_asset.id, self.second_member_asset.id],
        )

    def test_resolve_point_in_time_union_membership_uses_earlier_snapshot_before_rebalance(self):
        payload = resolve_point_in_time_union_membership(date(2026, 4, 10))

        self.assertEqual(payload['snapshot_dates']['000905.SH'], '2026-04-01')
        self.assertEqual(payload['constituent_count'], 3)
        self.assertCountEqual(
            payload['asset_ids'],
            [self.member_asset.id, self.second_member_asset.id, self.dropped_asset.id],
        )

    def test_resolve_point_in_time_union_membership_reports_weight_and_snapshot_per_constituent(self):
        payload = resolve_point_in_time_union_membership(date(2026, 4, 20))

        member_row = next(item for item in payload['constituents'] if item['asset_id'] == self.member_asset.id)
        self.assertCountEqual(member_row['index_codes'], ['000905.SH'])
        self.assertEqual(member_row['snapshot_dates']['000905.SH'], '2026-04-15')
        self.assertEqual(member_row['membership_weights']['000905.SH'], 4.8)

    def test_point_in_time_union_asset_ids_returns_empty_when_no_prior_snapshot_exists(self):
        self.assertEqual(point_in_time_union_asset_ids(date(2026, 3, 1)), [])

    def test_required_pit_index_codes_uses_inclusive_2010_floor(self):
        self.assertEqual(required_pit_index_codes_for_date(date(2009, 12, 31)), ())
        self.assertEqual(required_pit_index_codes_for_date(date(2010, 1, 1)), ('000905.SH',))
        self.assertEqual(required_pit_index_codes_for_date(date(2024, 9, 23)), ('000905.SH',))

    def test_ensure_pit_membership_coverage_requires_csi500_from_floor(self):
        target_date = date(2024, 9, 23)

        with self.assertRaisesMessage(
            PITMembershipCoverageError,
            'missing point-in-time membership coverage for 000905.SH on 2024-09-23',
        ):
            ensure_pit_membership_coverage([target_date], context='PIT test')

        IndexMembership.objects.create(
            asset=self.member_asset,
            index_code='000905.SH',
            index_name='CSI 500',
            trade_date=target_date,
            weight=Decimal('4.20'),
        )

        ensure_pit_membership_coverage([target_date], context='PIT test')

    def test_point_in_time_benchmark_daily_persists_internal_benchmark_rows(self):
        row = PointInTimeBenchmarkDaily.objects.create(
            benchmark_code='CSI500_PIT',
            benchmark_name='CSI 500 PIT',
            trade_date='2026-04-20',
            daily_return=Decimal('0.01234567'),
            nav=Decimal('101234.56780000'),
            constituent_count=3,
            overlap_count=0,
            metadata={'snapshot_dates': {'000905.SH': '2026-04-15'}},
        )

        self.assertEqual(str(row), 'CSI500_PIT on 2026-04-20')


class PointInTimeBenchmarkPrecomputeTests(TestCase):
    def setUp(self):
        self.sse = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.szse = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')
        self.overlap_asset = Asset.objects.create(
            market=self.sse,
            symbol='600001',
            ts_code='600001.SH',
            name='Overlap Asset',
        )
        self.csi300_only_asset = Asset.objects.create(
            market=self.sse,
            symbol='600002',
            ts_code='600002.SH',
            name='Second Member Asset',
        )

        IndexMembership.objects.bulk_create([
            IndexMembership(
                asset=self.overlap_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date='2026-04-20',
                weight=Decimal('4.80'),
            ),
            IndexMembership(
                asset=self.csi300_only_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date='2026-04-20',
                weight=Decimal('3.40'),
            ),
        ])

        for trade_date, overlap_close, csi300_close in [
            ('2026-04-20', '10.0', '20.0'),
            ('2026-04-21', '12.0', '18.0'),
        ]:
            OHLCV.objects.create(
                asset=self.overlap_asset,
                date=trade_date,
                open=Decimal(overlap_close),
                high=Decimal(overlap_close),
                low=Decimal(overlap_close),
                close=Decimal(overlap_close),
                adj_close=Decimal(overlap_close),
                volume=1000000,
                amount=Decimal(overlap_close) * Decimal('1000000'),
            )
            OHLCV.objects.create(
                asset=self.csi300_only_asset,
                date=trade_date,
                open=Decimal(csi300_close),
                high=Decimal(csi300_close),
                low=Decimal(csi300_close),
                close=Decimal(csi300_close),
                adj_close=Decimal(csi300_close),
                volume=1000000,
                amount=Decimal(csi300_close) * Decimal('1000000'),
            )

        from apps.factors.models import FundamentalFactorSnapshot

        FundamentalFactorSnapshot.objects.bulk_create([
            FundamentalFactorSnapshot(
                asset=self.overlap_asset,
                date='2026-04-20',
                pe=Decimal('8.0'),
                pb=Decimal('1.1'),
                free_share=Decimal('60.0'),
                circ_mv=Decimal('600.0'),
                roe=Decimal('0.1'),
                roe_qoq=Decimal('0.01'),
            ),
            FundamentalFactorSnapshot(
                asset=self.csi300_only_asset,
                date='2026-04-20',
                pe=Decimal('9.0'),
                pb=Decimal('1.2'),
                free_share=Decimal('40.0'),
                circ_mv=Decimal('800.0'),
                roe=Decimal('0.1'),
                roe_qoq=Decimal('0.01'),
            ),
            FundamentalFactorSnapshot(
                asset=self.overlap_asset,
                date='2026-04-21',
                pe=Decimal('8.2'),
                pb=Decimal('1.1'),
                free_share=Decimal('60.0'),
                circ_mv=Decimal('720.0'),
                roe=Decimal('0.1'),
                roe_qoq=Decimal('0.01'),
            ),
            FundamentalFactorSnapshot(
                asset=self.csi300_only_asset,
                date='2026-04-21',
                pe=Decimal('8.8'),
                pb=Decimal('1.2'),
                free_share=Decimal('40.0'),
                circ_mv=Decimal('720.0'),
                roe=Decimal('0.1'),
                roe_qoq=Decimal('0.01'),
            ),
        ])

    def test_build_point_in_time_union_benchmark_rows_uses_free_float_market_cap_weights(self):
        rows = build_point_in_time_union_benchmark_rows(
            start_date=date(2026, 4, 20),
            end_date=date(2026, 4, 21),
            initial_nav=Decimal('100000'),
        )

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].trade_date.isoformat(), '2026-04-20')
        self.assertEqual(rows[0].nav, Decimal('100000'))
        self.assertEqual(rows[1].trade_date.isoformat(), '2026-04-21')
        self.assertAlmostEqual(float(rows[1].daily_return), 0.05, places=8)
        self.assertAlmostEqual(float(rows[1].nav), 105000.0, places=6)
        self.assertEqual(rows[1].constituent_count, 2)
        self.assertEqual(rows[1].overlap_count, 0)
        self.assertEqual(rows[1].metadata['weighted_constituent_count'], 2)

    def test_build_pit_union_benchmark_command_persists_rows(self):
        output = StringIO()

        call_command(
            'build_pit_union_benchmark',
            start_date='2026-04-20',
            end_date='2026-04-21',
            initial_nav='100000',
            stdout=output,
        )

        rows = list(PointInTimeBenchmarkDaily.objects.order_by('trade_date'))
        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(float(rows[1].daily_return), 0.05, places=8)
        self.assertIn('rows_written=2', output.getvalue())

    def test_refresh_point_in_time_union_benchmark_updates_existing_rows(self):
        refresh_point_in_time_union_benchmark(
            start_date='2026-04-20',
            end_date='2026-04-21',
            initial_nav=Decimal('100000'),
        )

        OHLCV.objects.filter(asset=self.csi300_only_asset, date='2026-04-21').update(close=Decimal('20.0'))
        summary = refresh_point_in_time_union_benchmark(
            start_date='2026-04-20',
            end_date='2026-04-21',
            initial_nav=Decimal('100000'),
        )

        refreshed = PointInTimeBenchmarkDaily.objects.get(trade_date='2026-04-21')
        self.assertEqual(summary['rows_written'], 2)
        self.assertAlmostEqual(float(refreshed.daily_return), 0.09473684, places=8)

    def test_refresh_latest_point_in_time_union_benchmark_continues_from_previous_nav(self):
        refresh_point_in_time_union_benchmark(
            start_date='2026-04-20',
            end_date='2026-04-21',
            initial_nav=Decimal('100000'),
        )

        OHLCV.objects.create(
            asset=self.overlap_asset,
            date='2026-04-22',
            open=Decimal('13.2'),
            high=Decimal('13.2'),
            low=Decimal('13.2'),
            close=Decimal('13.2'),
            adj_close=Decimal('13.2'),
            volume=1000000,
            amount=Decimal('13200000'),
        )
        OHLCV.objects.create(
            asset=self.csi300_only_asset,
            date='2026-04-22',
            open=Decimal('19.8'),
            high=Decimal('19.8'),
            low=Decimal('19.8'),
            close=Decimal('19.8'),
            adj_close=Decimal('19.8'),
            volume=1000000,
            amount=Decimal('19800000'),
        )

        from apps.factors.models import FundamentalFactorSnapshot

        FundamentalFactorSnapshot.objects.bulk_create([
            FundamentalFactorSnapshot(
                asset=self.overlap_asset,
                date='2026-04-22',
                pe=Decimal('8.1'),
                pb=Decimal('1.1'),
                free_share=Decimal('60.0'),
                circ_mv=Decimal('792.0'),
                roe=Decimal('0.1'),
                roe_qoq=Decimal('0.01'),
            ),
            FundamentalFactorSnapshot(
                asset=self.csi300_only_asset,
                date='2026-04-22',
                pe=Decimal('8.7'),
                pb=Decimal('1.2'),
                free_share=Decimal('40.0'),
                circ_mv=Decimal('792.0'),
                roe=Decimal('0.1'),
                roe_qoq=Decimal('0.01'),
            ),
        ])

        seed_before = PointInTimeBenchmarkDaily.objects.get(trade_date='2026-04-21')
        seed_return_before = seed_before.daily_return
        seed_nav_before = seed_before.nav

        summary = refresh_latest_point_in_time_union_benchmark(target_date='2026-04-22')

        latest_row = PointInTimeBenchmarkDaily.objects.get(trade_date='2026-04-22')
        self.assertEqual(summary['refresh_mode'], 'incremental')
        self.assertEqual(summary['seed_trade_date'], '2026-04-21')
        self.assertEqual(summary['rows_written'], 1)
        self.assertAlmostEqual(float(latest_row.daily_return), 0.1, places=8)
        self.assertAlmostEqual(float(latest_row.nav), 115500.0, places=6)

        # The seed row is the price/nav anchor, not a row to rewrite. Re-emitting it
        # used to upsert daily_return back to zero while leaving nav untouched, which
        # destroyed a return that was already correct and was never revisited.
        seed_after = PointInTimeBenchmarkDaily.objects.get(trade_date='2026-04-21')
        self.assertEqual(seed_after.daily_return, seed_return_before)
        self.assertEqual(seed_after.nav, seed_nav_before)
        self.assertNotEqual(float(seed_after.daily_return), 0.0)

    def _seed_ohlcv_and_fundamentals(self, trade_date, overlap_close, csi300_close):
        from apps.factors.models import FundamentalFactorSnapshot

        for asset, close in ((self.overlap_asset, overlap_close), (self.csi300_only_asset, csi300_close)):
            OHLCV.objects.create(
                asset=asset,
                date=trade_date,
                open=Decimal(close),
                high=Decimal(close),
                low=Decimal(close),
                close=Decimal(close),
                adj_close=Decimal(close),
                volume=1000000,
                amount=Decimal(close) * Decimal('1000000'),
            )
            FundamentalFactorSnapshot.objects.create(
                asset=asset,
                date=trade_date,
                pe=Decimal('8.1'),
                pb=Decimal('1.1'),
                free_share=Decimal('60.0'),
                circ_mv=Decimal('792.0'),
                roe=Decimal('0.1'),
                roe_qoq=Decimal('0.01'),
            )

    def test_incremental_refresh_preserves_nav_return_chain(self):
        """Only the true series start may carry a zero return, and nav must chain."""
        refresh_point_in_time_union_benchmark(
            start_date='2026-04-20', end_date='2026-04-21', initial_nav=Decimal('100000'),
        )
        self._seed_ohlcv_and_fundamentals('2026-04-22', '13.2', '19.8')
        self._seed_ohlcv_and_fundamentals('2026-04-23', '14.0', '19.0')

        refresh_latest_point_in_time_union_benchmark(target_date='2026-04-22')
        refresh_latest_point_in_time_union_benchmark(target_date='2026-04-23')
        # Re-running the same target must be a no-op, not another seed rewrite.
        again = refresh_latest_point_in_time_union_benchmark(target_date='2026-04-23')
        self.assertEqual(again['rows_written'], 1)

        rows = list(
            PointInTimeBenchmarkDaily.objects.order_by('trade_date')
            .values_list('trade_date', 'daily_return', 'nav')
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0][0].isoformat(), '2026-04-20')
        self.assertEqual(float(rows[0][1]), 0.0)
        for trade_date, daily_return, nav in rows[1:]:
            self.assertNotEqual(float(daily_return), 0.0, f'{trade_date} lost its return')
        for (_, _, prev_nav), (trade_date, daily_return, nav) in zip(rows, rows[1:]):
            expected = prev_nav * (Decimal(1) + daily_return)
            self.assertLess(
                abs(nav - expected) / nav, Decimal('1e-7'),
                f'{trade_date}: nav {nav} != prev_nav*(1+r) {expected}',
            )

    def test_whole_range_refresh_still_emits_its_zero_return_seed(self):
        """A range build legitimately seeds its first date; only incremental skips it."""
        summary = refresh_point_in_time_union_benchmark(
            start_date='2026-04-20', end_date='2026-04-21', initial_nav=Decimal('100000'),
        )
        self.assertEqual(summary['rows_written'], 2)
        first = PointInTimeBenchmarkDaily.objects.get(trade_date='2026-04-20')
        self.assertEqual(float(first.daily_return), 0.0)
        self.assertEqual(first.nav, Decimal('100000'))

        skipped = build_point_in_time_union_benchmark_rows(
            start_date='2026-04-20', end_date='2026-04-21',
            initial_nav=Decimal('100000'), emit_seed_row=False,
        )
        self.assertEqual([r.trade_date.isoformat() for r in skipped], ['2026-04-21'])
        # The anchor still drove the chain: the emitted row's nav is seeded from 100000.
        self.assertEqual(skipped[0].nav, PointInTimeBenchmarkDaily.objects.get(
            trade_date='2026-04-21').nav)


class UniverseOnboardingCommandTests(TestCase):
    def setUp(self):
        self.sse = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.szse = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')
        Asset.objects.create(
            market=self.sse,
            symbol='600001',
            ts_code='600001.SH',
            name='Member Asset',
            membership_tags=['CSI500'],
        )
        Asset.objects.create(
            market=self.szse,
            symbol='000001',
            ts_code='000001.SZ',
            name='Second Member Asset',
            membership_tags=['CSI500'],
        )

    @patch('apps.markets.management.commands.onboard_csi500_universe.call_command')
    def test_onboard_csi500_universe_runs_expected_subcommands(self, mock_call_command):
        output = StringIO()
        with tempfile.TemporaryDirectory() as temp_dir:
            call_command(
                'onboard_csi500_universe',
                start_date='2020-01-01',
                end_date='2020-12-31',
                benchmark_start_date='2020-07-01',
                benchmark_end_date='2020-12-31',
                report_label='csi500_onboarding_test',
                report_root_dir=temp_dir,
                stdout=output,
            )

            manifest_path = Path(temp_dir) / 'csi500_onboarding_test' / 'rollout_manifest.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))

        command_names = [call.args[0] for call in mock_call_command.call_args_list]
        self.assertEqual(
            command_names,
            [
                'sync_index_constituents',
                'sync_benchmark_index_history',
                'backfill_ohlcv_history',
                'backfill_ohlcv_history',
                'backfill_fundamental_snapshots',
                'backfill_capital_flow_snapshots',
                'backfill_technical_indicators',
                'build_pit_union_benchmark',
                'backfill_model_data',
                'rebuild_lightgbm_pipeline',
                'rebuild_lstm_pipeline',
                'run_reference_benchmark_suite',
            ],
        )

        sync_kwargs = mock_call_command.call_args_list[0].kwargs
        self.assertTrue(sync_kwargs['skip_sync_dispatch'])
        self.assertEqual(sync_kwargs['index_codes'], '000905.SH')

        benchmark_sync_kwargs = mock_call_command.call_args_list[1].kwargs
        self.assertEqual(benchmark_sync_kwargs['index_codes'], '000905.SH')

        targeted_ohlcv_kwargs = mock_call_command.call_args_list[2].kwargs
        self.assertEqual(targeted_ohlcv_kwargs['symbols'], '000001,600001')
        self.assertTrue(targeted_ohlcv_kwargs['technical_indicator_warmup'])

        entry_warmup_kwargs = mock_call_command.call_args_list[3].kwargs
        self.assertTrue(entry_warmup_kwargs['effective_universe_entry_warmup'])
        self.assertEqual(entry_warmup_kwargs['start_date'], '2020-01-01')
        self.assertEqual(entry_warmup_kwargs['end_date'], '2020-12-31')

        for call_args in mock_call_command.call_args_list[4:6]:
            self.assertEqual(call_args.kwargs['symbols'], '000001,600001')

        technical_backfill_kwargs = mock_call_command.call_args_list[6].kwargs
        self.assertEqual(technical_backfill_kwargs['start_date'], '2020-01-01')
        self.assertEqual(technical_backfill_kwargs['end_date'], '2020-12-31')

        pit_benchmark_kwargs = mock_call_command.call_args_list[7].kwargs
        self.assertEqual(pit_benchmark_kwargs['start_date'], '2020-01-01')
        self.assertEqual(pit_benchmark_kwargs['end_date'], '2020-12-31')

        self.assertTrue(mock_call_command.call_args_list[9].kwargs['skip_backfill'])
        self.assertTrue(mock_call_command.call_args_list[10].kwargs['skip_backfill'])

        self.assertEqual(manifest['universe_symbols'], ['000001', '600001'])
        self.assertEqual(manifest['pit_benchmark_window']['start_date'], '2020-01-01')
        self.assertEqual(manifest['pit_benchmark_window']['end_date'], '2020-12-31')
        self.assertTrue(manifest['benchmark_output_dir'].endswith('post_onboarding'))
        self.assertIn('CSI 500 onboarding workflow complete.', output.getvalue())