"""#258: a sync timeout must not be reportable as a success.

The old task returned a string on every path, so `SoftTimeLimitExceeded` became
`"Error for 600001: ..."` and the only consumer read `len(previous)` -- a count of results,
not of successes. These tests pin the structured contract and the shortfall record.
"""
from unittest.mock import patch

from celery.exceptions import SoftTimeLimitExceeded
from django.test import TestCase, override_settings

from apps.catchup.models import CatchUpRun
from apps.markets.tasks import refresh_pit_benchmarks_step, sync_asset_history


@override_settings(TUSHARE_TOKEN='fake-token')
class SyncAssetHistoryOutcomeTests(TestCase):

    def test_the_task_declares_its_own_limits_and_keeps_its_result(self):
        # It inherited the global 60 s / 300 s pair and CELERY_TASK_IGNORE_RESULT=True.
        self.assertEqual(sync_asset_history.soft_time_limit, 120)
        self.assertEqual(sync_asset_history.time_limit, 150)
        # Deliberately NOT ignore_result=False: the chord already delivers the header results,
        # and test_only_the_two_task_health_consumers_store_results forbids extra writers.

    def test_a_soft_time_limit_returns_a_timeout_result(self):
        with patch('apps.markets.tasks.ts.pro_api', side_effect=SoftTimeLimitExceeded()):
            result = sync_asset_history('600001', 'name', 'SH', False)
        self.assertIsInstance(result, dict, 'a timeout must not be a bare string')
        self.assertEqual(result['status'], 'timeout')
        self.assertEqual(result['ts_code'], '600001')  # stock_code, as supplied

    def test_a_generic_exception_returns_a_failed_result(self):
        with patch('apps.markets.tasks.ts.pro_api', side_effect=RuntimeError('boom')):
            result = sync_asset_history('600001', 'name', 'SH', False)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('RuntimeError', result['reason'])

    def test_a_missing_token_is_a_failure_not_a_success(self):
        with override_settings(TUSHARE_TOKEN=''):
            result = sync_asset_history('600001', 'name', 'SH', False)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('TUSHARE_TOKEN', result['reason'])


class PostSyncShortfallTests(TestCase):

    def _run(self, previous):
        with patch('apps.markets.tasks.refresh_latest_point_in_time_union_benchmark',
                   return_value={'benchmark_code': 'X', 'refresh_mode': 'noop'}):
            return refresh_pit_benchmarks_step(previous=previous)

    def test_a_mixed_header_records_a_task_failure_row(self):
        previous = [
            {'ts_code': '600001', 'status': 'ok', 'written': 5},
            {'ts_code': '600002', 'status': 'timeout', 'reason': 'soft time limit exceeded'},
            {'ts_code': '600003', 'status': 'failed', 'reason': 'RuntimeError: boom'},
        ]
        envelope = self._run(previous)
        self.assertEqual(envelope['synced_assets'], 1)
        self.assertEqual(envelope['sync_failures'], 2)

        row = CatchUpRun.objects.get(series='ohlcv_daily_dispatch')
        self.assertEqual(row.outcome, CatchUpRun.Outcome.PARTIAL)
        self.assertEqual(row.cause, CatchUpRun.Cause.TASK_FAILURE)
        self.assertEqual(row.units_done, 1)
        self.assertEqual(row.units_remaining, 2)
        self.assertIn('600002=timeout', row.detail)

    def test_an_all_ok_header_writes_no_row(self):
        envelope = self._run([
            {'ts_code': '600001', 'status': 'ok'},
            {'ts_code': '600002', 'status': 'ok'},
        ])
        self.assertEqual(envelope['synced_assets'], 2)
        self.assertEqual(envelope['sync_failures'], 0)
        self.assertFalse(CatchUpRun.objects.exists())

    def test_the_no_signatures_path_still_works(self):
        # previous is None on the path where the chord is skipped entirely.
        envelope = self._run(None)
        self.assertEqual(envelope['synced_assets'], 0)
        self.assertEqual(envelope['sync_failures'], 0)
        self.assertFalse(CatchUpRun.objects.exists())

    def test_legacy_string_results_count_as_failures_not_successes(self):
        # A deploy can have old-shape results in flight; they must not be counted as ok.
        envelope = self._run(['Completed 600001: 3 written', 'Error for 600002: boom'])
        self.assertEqual(envelope['synced_assets'], 0)
        self.assertEqual(envelope['sync_failures'], 2)

    def test_a_by_date_summary_with_failures_records_the_shortfall_row(self):
        previous = {
            'trade_date': '2026-04-25',
            'families': {
                'daily': {'status': 'ok', 'rows': 10},
                'adj_factor': {'status': 'ok', 'rows': 10},
                'daily_basic': {'status': 'ok', 'rows': 10},
                'moneyflow': {'status': 'failed', 'rows': 0, 'error': 'RuntimeError: boom'},
                'margin': {'status': 'failed', 'rows': 0, 'error': 'TimeoutError: slow'},
            },
            'capital_flow_rows': 0,
            'failures': [
                {'family': 'moneyflow', 'error': 'RuntimeError: boom'},
                {'family': 'margin', 'error': 'TimeoutError: slow'},
            ],
        }
        envelope = self._run(previous)

        self.assertEqual(envelope['synced_assets'], 3)
        self.assertEqual(envelope['sync_failures'], 2)
        row = CatchUpRun.objects.get(series='ohlcv_daily_dispatch')
        self.assertEqual(row.outcome, CatchUpRun.Outcome.PARTIAL)
        self.assertEqual(row.cause, CatchUpRun.Cause.TASK_FAILURE)
        self.assertEqual(row.units_done, 3)
        self.assertEqual(row.units_remaining, 2)
        self.assertIn('moneyflow=RuntimeError: boom', row.detail)
        self.assertIn('2026-04-25', row.detail)

    def test_a_by_date_summary_without_failures_writes_no_row(self):
        envelope = self._run({
            'trade_date': '2026-04-25',
            'families': {
                'daily': {'status': 'ok', 'rows': 10},
                'adj_factor': {'status': 'ok', 'rows': 10},
            },
            'capital_flow_rows': 0,
            'failures': [],
        })
        self.assertEqual(envelope['synced_assets'], 2)
        self.assertEqual(envelope['sync_failures'], 0)
        self.assertFalse(CatchUpRun.objects.exists())

    def test_a_skipped_by_date_summary_is_not_a_failure(self):
        # Pre-floor or non-open session: status skipped, every family skipped.
        envelope = self._run({
            'trade_date': '2026-04-25',
            'status': 'skipped',
            'reason': 'not an open session',
            'families': {
                'daily': {'status': 'skipped', 'rows': 0},
                'adj_factor': {'status': 'skipped', 'rows': 0},
            },
            'capital_flow_rows': 0,
            'failures': [],
        })
        self.assertEqual(envelope['synced_assets'], 0)
        self.assertEqual(envelope['sync_failures'], 0)
        self.assertFalse(CatchUpRun.objects.exists())