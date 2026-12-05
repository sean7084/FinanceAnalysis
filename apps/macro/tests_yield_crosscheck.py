"""The eastmoney cross-check must be able to say what went wrong, and must stay silent when
nothing did. Pure: no database, no network."""
from django.test import SimpleTestCase

from apps.macro.providers import yield_cross_check_failures


class YieldCrossCheckDescriberTests(SimpleTestCase):

    def test_an_absent_check_is_not_a_failure(self):
        self.assertIsNone(yield_cross_check_failures({}))
        self.assertIsNone(yield_cross_check_failures({'yield_cross_check': {'ok': None}}))

    def test_a_passing_check_is_not_a_failure(self):
        metadata = {'yield_cross_check': {'ok': True, 'tolerance': '0.0001'}}
        self.assertIsNone(yield_cross_check_failures(metadata))

    def test_a_failed_check_names_the_tenors_and_the_delta(self):
        metadata = {
            'yield_cross_check': {
                'ok': False,
                'tolerance': '0.0001',
                'max_abs_delta': '0.0310',
                'tenors': {'cn10y_yield': {'delta': '0.0310'}},
            },
        }
        reason = yield_cross_check_failures(metadata)
        self.assertIsNotNone(reason)
        self.assertIn('0.0001', reason)
        self.assertIn('0.0310', reason)
        self.assertIn('cn10y_yield=0.0310', reason)
