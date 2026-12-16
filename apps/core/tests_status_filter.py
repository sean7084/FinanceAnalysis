"""Comma-separated status filters on both backtest list endpoints."""
from datetime import date

from rest_framework.test import APITestCase

from apps.backtest.models import BacktestRun
from apps.etf_rotation.models import ETFRotationBacktest


class _StatusFilterCases:
    url = ''
    model = None

    def _make(self, name, status):
        return self.model.objects.create(
            name=name, start_date=date(2026, 1, 1), end_date=date(2026, 2, 1),
            status=status,
        )

    def test_a_single_value_matches_only_that_status(self):
        self._make('r-un', 'RUNNING')
        self._make('f-one', 'FAILED')
        response = self.client.get(f'{self.url}?status=FAILED')
        self.assertEqual(response.status_code, 200)
        names = [row['name'] for row in response.json()['results']]
        self.assertEqual(names, ['f-one'])

    def test_a_comma_list_returns_the_union(self):
        self._make('r-un', 'RUNNING')
        self._make('f-one', 'FAILED')
        self._make('done', 'COMPLETED')
        response = self.client.get(f'{self.url}?status=RUNNING,FAILED')
        self.assertEqual(response.status_code, 200)
        names = sorted(row['name'] for row in response.json()['results'])
        self.assertEqual(names, ['f-one', 'r-un'])

    def test_a_blank_status_is_ignored(self):
        self._make('r-un', 'RUNNING')
        response = self.client.get(f'{self.url}?status=')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['count'], 1)


class StockStatusFilterTests(_StatusFilterCases, APITestCase):
    url = '/api/v1/backtest/'
    model = BacktestRun


class EtfStatusFilterTests(_StatusFilterCases, APITestCase):
    url = '/api/v1/etf/backtests/'
    model = ETFRotationBacktest


class EtfPositionTsCodeFilterTests(APITestCase):
    def test_ts_code_filter_is_case_insensitive_and_exact(self):
        from apps.etf_rotation.models import ETFRotationPosition, ETFRotationSignal, ETFUniverse

        fund_a = ETFUniverse.objects.create(ts_code='512890.SH', symbol='512890', name='Bank ETF')
        fund_b = ETFUniverse.objects.create(ts_code='510500.SH', symbol='510500', name='CSI 500 ETF')
        # A production signal: rows with signal=None are dropped by the viewset's
        # SHADOW exclusion (NOT(NULL) is not true in SQL).
        signal = ETFRotationSignal.objects.create(
            date=date(2026, 9, 1), signal_type=ETFRotationSignal.SignalType.WEEKLY,
            model_version='rule-v1',
        )
        for fund in (fund_a, fund_b):
            ETFRotationPosition.objects.create(
                etf=fund, signal=signal, entry_date=date(2026, 9, 1),
                entry_price='1.0000', weight=0.5,
                metadata={'signal_type': 'WEEKLY'},
            )

        response = self.client.get('/api/v1/etf/positions/?ts_code=512890.sh')

        self.assertEqual(response.status_code, 200)
        codes = [row['etf_ts_code'] for row in response.json()['results']]
        self.assertEqual(codes, ['512890.SH'])
