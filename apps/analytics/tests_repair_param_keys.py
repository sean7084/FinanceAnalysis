"""The bounded repair for rows whose stored param_key no longer canonicalises.

``backfill_indicator_param_key`` fills NULL keys; it cannot see these rows, which carry a
key that was derived before STOCH/ADX were stripped. The repair finds them by comparing
the stored key with ``KEY_SQL`` over its own payload, refuses to write when a rewrite would
collide, and trims the payload so the row matches what the fixed writer produces.
"""
from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.analytics.models import TechnicalIndicator
from apps.core.date_floor import session_key_timestamp
from apps.markets.models import Asset, Market

STOCH_CLEAN_KEY = 'fastk_period=14,slowd_period=3,slowk_period=3'
ADX_CLEAN_KEY = 'timeperiod=14'
STOCH_POLLUTED_KEY = ('fastk_period=14,slowd=65.69136452487474,slowd_period=3,'
                      'slowk=60.62212796041016,slowk_period=3')
ADX_POLLUTED_KEY = ('adx=15.342694062668945,minus_di=17.239283296712856,'
                    'plus_di=24.000348495729174,timeperiod=14')


class RepairIndicatorParamKeyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.market = Market.objects.create(code='CN', name='China')
        cls.asset = Asset.objects.create(
            market=cls.market, symbol='600200', ts_code='600200.SH', name='Repair',
            list_date=date(2015, 1, 1),
        )
        cls.polluted_stamp = session_key_timestamp(date(2026, 12, 2))
        cls.clean_stamp = session_key_timestamp(date(2026, 12, 3))
        # bulk_create bypasses save(), so these keep the exact keys production held.
        TechnicalIndicator.objects.bulk_create([
            TechnicalIndicator(
                asset=cls.asset, timestamp=cls.polluted_stamp, indicator_type='STOCH',
                value=Decimal('60.62212796'),
                parameters={'fastk_period': 14, 'slowk_period': 3, 'slowd_period': 3,
                            'slowk': 60.62212796041016, 'slowd': 65.69136452487474},
                param_key=STOCH_POLLUTED_KEY,
            ),
            TechnicalIndicator(
                asset=cls.asset, timestamp=cls.polluted_stamp, indicator_type='ADX',
                value=Decimal('15.34269406'),
                parameters={'timeperiod': 14, 'adx': 15.342694062668945,
                            'plus_di': 24.000348495729174,
                            'minus_di': 17.239283296712856},
                param_key=ADX_POLLUTED_KEY,
            ),
            # Clean and in-window: the repair must not touch it.
            TechnicalIndicator(
                asset=cls.asset, timestamp=cls.clean_stamp, indicator_type='STOCH',
                value=Decimal('50.00000000'),
                parameters={'fastk_period': 14, 'slowk_period': 3, 'slowd_period': 3},
                param_key=STOCH_CLEAN_KEY,
            ),
        ])
        cls.polluted = {'STOCH': cls.polluted_stamp, 'ADX': cls.polluted_stamp}

    def setUp(self):
        self.stdout_buffer = StringIO()
        self.stderr_buffer = StringIO()

    def _run(self, *extra):
        call_command(
            'repair_technical_indicator_param_keys',
            '--start-date', '2026-12-01', '--end-date', '2026-12-31', *extra,
            stdout=self.stdout_buffer, stderr=self.stderr_buffer,
        )

    def _row(self, indicator_type, stamp):
        return TechnicalIndicator.objects.get(
            asset=self.asset, indicator_type=indicator_type, timestamp=stamp
        )

    def test_dry_run_writes_nothing(self):
        self._run()
        self.assertIn('candidates=2', self.stdout_buffer.getvalue())
        self.assertEqual(self._row('STOCH', self.polluted_stamp).param_key, STOCH_POLLUTED_KEY)
        self.assertEqual(self._row('ADX', self.polluted_stamp).param_key, ADX_POLLUTED_KEY)
        self.assertIn('slowk', self._row('STOCH', self.polluted_stamp).parameters)

    def test_execute_rewrites_only_drifted_keys(self):
        clean_before = self._row('STOCH', self.clean_stamp)
        clean_parameters = dict(clean_before.parameters)

        self._run('--execute')

        stoch = self._row('STOCH', self.polluted_stamp)
        self.assertEqual(stoch.param_key, STOCH_CLEAN_KEY)
        self.assertEqual(set(stoch.parameters), {'fastk_period', 'slowk_period', 'slowd_period'})
        adx = self._row('ADX', self.polluted_stamp)
        self.assertEqual(adx.param_key, ADX_CLEAN_KEY)
        self.assertEqual(set(adx.parameters), {'timeperiod'})

        clean_after = self._row('STOCH', self.clean_stamp)
        self.assertEqual(clean_after.param_key, STOCH_CLEAN_KEY)
        self.assertEqual(dict(clean_after.parameters), clean_parameters)
        self.assertEqual(clean_after.value, clean_before.value)

    def test_second_run_is_a_noop(self):
        self._run('--execute')
        self.stdout_buffer.seek(0)
        self.stdout_buffer.truncate(0)
        self._run('--execute')
        self.assertIn('candidates=0', self.stdout_buffer.getvalue())

    def test_collision_is_reported_and_nothing_is_written(self):
        # A clean row already holds the canonical key at the polluted row's timestamp.
        TechnicalIndicator.objects.create(
            asset=self.asset, timestamp=self.polluted_stamp, indicator_type='STOCH',
            value=Decimal('1.00000000'),
            parameters={'fastk_period': 14, 'slowk_period': 3, 'slowd_period': 3},
        )
        with self.assertRaises(CommandError):
            self._run('--execute')
        self.assertIn('COLLISION', self.stderr_buffer.getvalue())
        # Two rows share this (asset, type, timestamp) by construction; the polluted one
        # must still hold its old key.
        self.assertTrue(
            TechnicalIndicator.objects.filter(
                asset=self.asset, indicator_type='STOCH', timestamp=self.polluted_stamp,
                param_key=STOCH_POLLUTED_KEY,
            ).exists()
        )

    def test_verify_sample_aborts_on_divergence(self):
        # compare_sql_and_python lives in the backfill module and resolves
        # canonical_param_key there, so that is the name to break.
        from apps.analytics.management.commands import backfill_indicator_param_key as module
        original = module.canonical_param_key
        module.canonical_param_key = lambda kind, params: 'DELIBERATELY_WRONG'
        try:
            with self.assertRaises(CommandError):
                self._run('--execute')
        finally:
            module.canonical_param_key = original
        self.assertEqual(self._row('STOCH', self.polluted_stamp).param_key, STOCH_POLLUTED_KEY)
