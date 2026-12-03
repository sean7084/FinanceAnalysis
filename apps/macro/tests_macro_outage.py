"""#183: a column that has gone dark must be nameable, and a permanent provider error must
not be retried like a transient one."""
from datetime import date
from unittest.mock import patch

from django.test import TestCase

from apps.macro.models import MacroSnapshot, macro_column_outage
from apps.macro.providers import call_tushare_with_retries, classify_provider_error

YIELDS = ['cn6m_yield', 'cn1y_yield', 'cn3y_yield', 'cn5y_yield',
          'cn7y_yield', 'cn10y_yield', 'cn30y_yield']


def _snapshot(day, **fields):
    return MacroSnapshot.objects.create(date=day, **fields)


class MacroColumnOutageTests(TestCase):

    def test_a_column_null_on_every_recent_row_is_reported(self):
        # One row per date: `date` is unique on MacroSnapshot.
        _snapshot(date(2026, 9, 1), cn10y_yield=None)
        _snapshot(date(2026, 10, 1), cn10y_yield=None)
        _snapshot(date(2026, 11, 1), cn10y_yield=None,
                  metadata={'error_classes': {'yield_10y': 'entitlement'}})
        dark = macro_column_outage(['cn10y_yield'], consecutive=3)
        self.assertIn('cn10y_yield', dark)
        self.assertEqual(
            dark['cn10y_yield'].get('error_classes', {}).get('yield_10y'), 'entitlement'
        )

    def test_a_column_with_a_recent_value_is_not_reported(self):
        for day, value in ((date(2026, 9, 1), None), (date(2026, 10, 1), None),
                           (date(2026, 11, 1), 2.31)):
            _snapshot(day, cn10y_yield=value)
        self.assertNotIn('cn10y_yield', macro_column_outage(['cn10y_yield'], consecutive=3))

    def test_too_few_rows_cannot_establish_an_outage(self):
        _snapshot(date(2026, 11, 1), cn10y_yield=None)
        self.assertEqual(macro_column_outage(['cn10y_yield'], consecutive=3), {})

    def test_the_window_looks_at_the_newest_rows_only(self):
        # An old hole must not be reported when the recent months are healthy.
        _snapshot(date(2026, 1, 1), cn10y_yield=None)
        for day in (date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)):
            _snapshot(day, cn10y_yield=2.0)
        self.assertEqual(macro_column_outage(['cn10y_yield'], consecutive=3), {})


class ProviderErrorClassTests(TestCase):

    def test_the_provider_messages_are_classified(self):
        self.assertEqual(classify_provider_error(RuntimeError('抱歉，您没有接口(yc_cb)访问权限')),
                         'entitlement')
        self.assertEqual(classify_provider_error(RuntimeError('抱歉，您每分钟最多访问该接口200次')),
                         'rate_limit')
        self.assertEqual(classify_provider_error(RuntimeError('connection reset')), 'other')

    def test_an_entitlement_error_is_not_retried(self):
        calls = []
        metadata = {}

        def fetcher():
            calls.append(1)
            raise RuntimeError('抱歉，您没有接口(yc_cb)访问权限')

        with self.assertRaises(RuntimeError):
            call_tushare_with_retries(fetcher, metadata=metadata, error_key='yield_10y',
                                      attempts=3, retry_sleep_seconds=0)
        self.assertEqual(len(calls), 1, 'a permanent error must be attempted once, not three times')
        self.assertEqual(metadata['error_classes']['yield_10y'], 'entitlement')

    def test_a_rate_limit_error_is_still_retried(self):
        calls = []
        metadata = {}

        def fetcher():
            calls.append(1)
            raise RuntimeError('抱歉，您每分钟最多访问该接口200次')

        with self.assertRaises(RuntimeError):
            call_tushare_with_retries(fetcher, metadata=metadata, error_key='yield_10y',
                                      attempts=3, retry_sleep_seconds=0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(metadata['error_classes']['yield_10y'], 'rate_limit')

    def test_a_transient_error_still_succeeds_on_a_later_attempt(self):
        calls = []

        def fetcher():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('connection reset')
            return 'ok'

        self.assertEqual(
            call_tushare_with_retries(fetcher, metadata={}, error_key='x',
                                      attempts=3, retry_sleep_seconds=0),
            'ok',
        )
        self.assertEqual(len(calls), 2)