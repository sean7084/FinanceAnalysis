"""#157: the valuation sync selects the registered working set, honours --dry-run and pages."""
from unittest.mock import MagicMock, patch

import pandas as pd
from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.etf_rotation.models import IndexValuationDaily

SYNC = 'apps.etf_rotation.management.commands.sync_index_valuation'


def _frame(ts_code='000001.SH', trade_date='20261211'):
    return pd.DataFrame([{
        'ts_code': ts_code, 'trade_date': trade_date, 'pe_ttm': 10.0, 'pb': 1.0,
        'turnover_rate': 0.5, 'total_mv': 100.0, 'float_mv': 50.0,
    }])


def _mapping(codes):
    mapping = MagicMock()
    chain = mapping.objects.order_by.return_value.values_list.return_value.distinct
    chain.return_value = list(codes)
    return mapping


class SyncIndexValuationWorkingSetTests(TestCase):
    def _fake_api(self, calls, frame_factory=None):
        def api(token):
            pro = MagicMock()

            def index_dailybasic(**kwargs):
                calls.append((kwargs['ts_code'], kwargs.get('end_date')))
                if frame_factory is not None:
                    return frame_factory(kwargs)
                return _frame(kwargs['ts_code'])

            pro.index_dailybasic.side_effect = index_dailybasic
            return pro

        return api

    @override_settings(TUSHARE_TOKEN='test-token')
    def test_working_set_syncs_only_the_intersection_with_the_mapping(self):
        mapped = ['000001.SH', '399905.SZ', '600000.SH']
        calls = []
        with patch(f'{SYNC}.ETFIndexMapping', _mapping(mapped)), \
                patch(f'{SYNC}.ts.pro_api', side_effect=self._fake_api(calls)), \
                patch(f'{SYNC}.time.sleep'):
            call_command('sync_index_valuation', working_set=True, start='20040101',
                         end='20261215', pause=0, verbosity=0)
        self.assertEqual([code for code, _end in calls], ['000001.SH', '399905.SZ'])
        self.assertTrue(IndexValuationDaily.objects.filter(index_code='399905.SZ').exists())
        self.assertFalse(IndexValuationDaily.objects.filter(index_code='600000.SH').exists())

    @override_settings(TUSHARE_TOKEN='test-token')
    def test_default_path_still_iterates_every_mapped_code(self):
        mapped = ['000001.SH', '399905.SZ', '600000.SH']
        calls = []
        with patch(f'{SYNC}.ETFIndexMapping', _mapping(mapped)), \
                patch(f'{SYNC}.ts.pro_api', side_effect=self._fake_api(calls)), \
                patch(f'{SYNC}.time.sleep'):
            call_command('sync_index_valuation', start='20040101', end='20261215',
                         pause=0, verbosity=0)
        self.assertEqual([code for code, _end in calls], mapped)

    @override_settings(TUSHARE_TOKEN='test-token')
    def test_dry_run_makes_no_api_call_and_writes_nothing(self):
        mapped = ['000001.SH', '399905.SZ']
        with patch(f'{SYNC}.ETFIndexMapping', _mapping(mapped)), \
                patch(f'{SYNC}.ts.pro_api') as pro_api, \
                patch(f'{SYNC}.time.sleep'):
            call_command('sync_index_valuation', working_set=True, dry_run=True,
                         start='20040101', end='20261215', pause=0, verbosity=0)
        pro_api.assert_not_called()
        self.assertFalse(IndexValuationDaily.objects.exists())

    @override_settings(TUSHARE_TOKEN='test-token')
    def test_a_3000_row_window_pages_backwards_until_a_short_page(self):
        dates = pd.date_range('2010-01-01', periods=3000).strftime('%Y%m%d')
        page_one = pd.DataFrame([{
            'ts_code': '000001.SH', 'trade_date': date,
            'pe_ttm': 10.0, 'pb': 1.0, 'turnover_rate': 0.5,
            'total_mv': 100.0, 'float_mv': 50.0,
        } for date in dates])
        page_two = _frame('000001.SH', '20091231')
        ends = []

        def factory(kwargs):
            ends.append(kwargs['end_date'])
            return page_one if len(ends) == 1 else page_two

        calls = []
        with patch(f'{SYNC}.ETFIndexMapping', _mapping(['000001.SH'])), \
                patch(f'{SYNC}.ts.pro_api', side_effect=self._fake_api(calls, factory)), \
                patch(f'{SYNC}.IndexValuationDaily') as model, \
                patch(f'{SYNC}.time.sleep'):
            call_command('sync_index_valuation', working_set=True, start='20040101',
                         end='20261215', pause=0, verbosity=0)
        self.assertEqual(len(ends), 2)
        self.assertLess(ends[1], ends[0])
        self.assertEqual(len(model.objects.bulk_create.call_args.args[0]), 3001)
