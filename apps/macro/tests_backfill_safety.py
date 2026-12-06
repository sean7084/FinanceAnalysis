"""Safety nets for ``backfill_macro_snapshots``, issue #276 / #281.

The command is a historical *writer*: every value it stores claims to belong to the month of
the row it lands in. These tests pin the four properties that make that claim true -- month
provenance, per-month atomicity, a read-only dry run, and a structural column whitelist -- and
each one is written so that reverting the fix makes it fail.

Deliberately a separate module from ``tests.py``: that file is being rewritten for the month
alignment work, and this file must be readable on its own.
"""

from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

import pandas as pd
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from .models import MacroSnapshot

COMMAND_PATH = 'apps.macro.management.commands.backfill_macro_snapshots'
CHINABOND_COLUMNS = {
    '6月': 1.80,
    '1年': 1.90,
    '3年': 2.10,
    '5年': 2.20,
    '7年': 2.30,
    '10年': 2.50,
    '30年': 2.85,
}


def _chinabond_frame(trade_date='20240531', **overrides):
    row = {'trade_date': trade_date}
    row.update(CHINABOND_COLUMNS)
    row.update(overrides)
    return pd.DataFrame([row])


def _maps(cpi=None, ppi=None, pmi=None, fxcm_usdollar=None, cny_usd=None, source_months=None):
    """A ``maps`` dict with the shape ``_fetch_tushare_monthly_maps`` returns."""
    source_months = source_months or {}
    return {
        'cpi': dict(cpi or {}),
        'ppi': dict(ppi or {}),
        'pmi': dict(pmi or {}),
        'fxcm_usdollar': dict(fxcm_usdollar or {}),
        'cny_usd': dict(cny_usd or {}),
        'source_months': {
            'cpi': dict(source_months.get('cpi') or {}),
            'ppi': dict(source_months.get('ppi') or {}),
            'pmi': dict(source_months.get('pmi') or {}),
            'fxcm_usdollar': dict(source_months.get('fxcm_usdollar') or {}),
            'cny_usd': dict(source_months.get('cny_usd') or {}),
        },
        'fx_sources': {'fxcm_usdollar': {}, 'cny_usd': {}},
        'errors': {},
        'retries': {},
        'retry_errors': {},
    }


class StubPro:
    """Records the kwargs of every TuShare call so the window can be asserted."""

    def __init__(self, cpi_rows=(), ppi_rows=(), pmi_rows=(), fx_rows=()):
        self.cpi_rows = list(cpi_rows)
        self.ppi_rows = list(ppi_rows)
        self.pmi_rows = list(pmi_rows)
        self.fx_rows = list(fx_rows)
        self.cpi_kwargs = None
        self.ppi_kwargs = None
        self.pmi_kwargs = None
        self.fx_calls = []

    def cn_cpi(self, **kwargs):
        self.cpi_kwargs = kwargs
        return pd.DataFrame(self.cpi_rows)

    def cn_ppi(self, **kwargs):
        self.ppi_kwargs = kwargs
        return pd.DataFrame(self.ppi_rows)

    def cn_pmi(self, **kwargs):
        self.pmi_kwargs = kwargs
        return pd.DataFrame(self.pmi_rows)

    def fx_daily(self, ts_code, **kwargs):
        self.fx_calls.append((ts_code, kwargs))
        return pd.DataFrame(self.fx_rows)


class BackfillSafetyTestBase(TestCase):
    def _patch(self, target, *, absolute=False, **kwargs):
        name = target if absolute else f'{COMMAND_PATH}.{target}'
        patcher = patch(name, **kwargs)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def setUp(self):
        self.pro = StubPro()
        self.pro_api = self._patch('ts.pro_api')
        self.pro_api.return_value = self.pro
        self.fallback = self._patch('fetch_macro_snapshot_from_akshare')
        self.fallback.return_value = {}
        self.chinabond = self._patch('fetch_chinabond_yield_frame')
        self.chinabond.return_value = pd.DataFrame([])
        self._patch('_sleep_if_needed')
        self._patch('_yield_sleep_if_needed')
        self._patch('refresh_current_market_context')
        self._patch('apps.macro.providers.sleep', absolute=True)

    def run_command(self, **options):
        options.setdefault('start_date', '2024-05-01')
        options.setdefault('end_date', '2024-05-31')
        output = StringIO()
        call_command('backfill_macro_snapshots', stdout=output, stderr=StringIO(), **options)
        return output.getvalue()

    def snapshot_rows(self):
        """Every concrete column of every row, for exact before/after comparison."""
        return list(MacroSnapshot.objects.order_by('date').values())


@override_settings(TUSHARE_TOKEN='test-token')
class ModuleTests(BackfillSafetyTestBase):
    def test_month_fetch_passes_the_window_to_tushare(self):
        """The three monthly series are fetched with start_m/end_m, not with a bare limit."""
        self.run_command(start_date='2024-04-01', end_date='2024-06-30')

        self.assertEqual(self.pro.cpi_kwargs.get('start_m'), '202404')
        self.assertEqual(self.pro.cpi_kwargs.get('end_m'), '202406')
        self.assertEqual(self.pro.ppi_kwargs.get('start_m'), '202404')
        self.assertEqual(self.pro.ppi_kwargs.get('end_m'), '202406')
        self.assertEqual(self.pro.pmi_kwargs.get('start_m'), '202404')
        self.assertEqual(self.pro.pmi_kwargs.get('end_m'), '202406')


@override_settings(TUSHARE_TOKEN='test-token')
class MonthProvenanceTests(BackfillSafetyTestBase):
    def test_cpi_from_the_adjacent_month_aborts_and_leaves_the_row_alone(self):
        """A provider that answers with another month must fail the run, not fill the row."""
        MacroSnapshot.objects.create(
            date=date(2024, 5, 1),
            cpi_yoy=Decimal('0.1'),
            ppi_yoy=Decimal('2.2'),
            metadata={'marker': 'untouched'},
        )
        self.pro.cpi_rows = [{'month': '202404', 'nt_yoy': 9.9}]

        with self.assertRaises(CommandError) as raised:
            self.run_command()

        message = str(raised.exception)
        self.assertIn('cpi_yoy', message)
        self.assertIn('202405', message)
        self.assertIn('202404', message)

        row = MacroSnapshot.objects.get(date=date(2024, 5, 1))
        self.assertEqual(row.cpi_yoy, Decimal('0.1'))
        self.assertEqual(row.ppi_yoy, Decimal('2.2'))
        self.assertEqual(row.metadata, {'marker': 'untouched'})
        self.assertEqual(MacroSnapshot.objects.count(), 1)

    def test_write_pass_refuses_a_value_whose_provenance_is_another_month(self):
        """The write-time guard, with a month-mismatched map injected at the fetch boundary."""
        maps = _maps(cpi={'202404': '1.5'}, source_months={'cpi': {'202404': '202403'}})
        with patch(f'{COMMAND_PATH}.Command._fetch_tushare_monthly_maps', return_value=maps):
            with self.assertRaises(CommandError) as raised:
                self.run_command(start_date='2024-04-01', end_date='2024-05-31')

        message = str(raised.exception)
        self.assertIn('cpi_yoy', message)
        self.assertIn('202404', message)
        self.assertIn('202403', message)

    def test_failed_month_is_rolled_back_and_later_months_are_not_written(self):
        """One bad month leaves no partial row and stops the run with a non-zero exit."""
        maps = _maps(cpi={'202404': '1.5'}, source_months={'cpi': {'202404': '202403'}})
        with patch(f'{COMMAND_PATH}.Command._fetch_tushare_monthly_maps', return_value=maps):
            with self.assertRaises(CommandError) as raised:
                self.run_command(start_date='2024-04-01', end_date='2024-05-31')

        self.assertIn('2024-04-01', str(raised.exception))
        # The row for the failing month was created inside the transaction and must be gone.
        self.assertFalse(MacroSnapshot.objects.filter(date=date(2024, 4, 1)).exists())
        # Fail fast: the second month was never attempted.
        self.assertFalse(MacroSnapshot.objects.filter(date=date(2024, 5, 1)).exists())
        self.assertEqual(MacroSnapshot.objects.count(), 0)

    def test_fallback_value_without_a_month_is_rejected_and_listed(self):
        """No proof of month means no write, and the summary names the rejected columns."""
        self.fallback.return_value = {
            'date': date(2024, 5, 1),
            'fxcm_usdollar': Decimal('104.2'),
            'cny_usd': Decimal('0.1389'),
            'pmi_manufacturing': Decimal('50.1'),
            'pmi_non_manufacturing': Decimal('51.2'),
            'cpi_yoy': Decimal('0.3'),
            'ppi_yoy': Decimal('-1.1'),
            'metadata': {'source': 'akshare', 'source_used': 'akshare'},
        }

        output = self.run_command()

        row = MacroSnapshot.objects.get(date=date(2024, 5, 1))
        for field in (
            'fxcm_usdollar', 'cny_usd', 'pmi_manufacturing',
            'pmi_non_manufacturing', 'cpi_yoy', 'ppi_yoy',
        ):
            self.assertIsNone(getattr(row, field), f'{field} was filled without a month proof')
        self.assertNotIn('fallback_fields', row.metadata)
        self.assertIn('fallback_used=1', output)
        self.assertIn('fallback_rejected=', output)
        self.assertIn('cpi_yoy@202405(no month proof)', output)
        self.assertIn('fxcm_usdollar@202405(no month proof)', output)

    def test_fallback_value_proven_to_be_another_month_aborts(self):
        """A provable but wrong month is a contradiction: abort instead of rejecting quietly."""
        self.fallback.return_value = {
            'fxcm_usdollar': Decimal('104.2'),
            'metadata': {'source': 'akshare', 'month': '202404'},
        }

        with self.assertRaises(CommandError) as raised:
            self.run_command()

        message = str(raised.exception)
        self.assertIn('fxcm_usdollar', message)
        self.assertIn('202405', message)
        self.assertIn('202404', message)
        self.assertFalse(MacroSnapshot.objects.exists())

    def test_disable_fallback_never_consults_the_provider(self):
        self.fallback.return_value = {
            'cpi_yoy': Decimal('0.3'),
            'metadata': {'source': 'akshare', 'month': '202405'},
        }

        self.run_command(disable_fallback=True)

        self.fallback.assert_not_called()
        row = MacroSnapshot.objects.get(date=date(2024, 5, 1))
        self.assertIsNone(row.cpi_yoy)


@override_settings(TUSHARE_TOKEN='test-token')
class DryRunTests(BackfillSafetyTestBase):
    def test_dry_run_writes_nothing_and_creates_no_row(self):
        MacroSnapshot.objects.create(
            date=date(2024, 5, 1),
            cpi_yoy=Decimal('0.1'),
            ppi_yoy=Decimal('2.2'),
            cn10y_yield=Decimal('2.4000'),
            metadata={'marker': 'untouched'},
        )
        self.pro.cpi_rows = [{'month': '202405', 'nt_yoy': 9.9}]
        self.pro.ppi_rows = [{'month': '202405', 'ppi_yoy': 8.8}]
        self.chinabond.return_value = _chinabond_frame(**{'10年': 2.77})
        before = self.snapshot_rows()

        output = self.run_command(start_date='2024-04-01', end_date='2024-05-31', dry_run=True)

        self.assertEqual(self.snapshot_rows(), before)
        self.assertFalse(MacroSnapshot.objects.filter(date=date(2024, 4, 1)).exists())
        self.assertIn('[dry-run]', output)
        self.assertIn('2024-04-01 (new row)', output)
        self.assertIn('9.9', output)

        # Counterfactual: without --dry-run the exact same window does write.
        self.run_command(start_date='2024-04-01', end_date='2024-05-31')
        self.assertEqual(
            MacroSnapshot.objects.get(date=date(2024, 5, 1)).cpi_yoy, Decimal('9.900'),
        )
        self.assertTrue(MacroSnapshot.objects.filter(date=date(2024, 4, 1)).exists())


@override_settings(TUSHARE_TOKEN='test-token')
class OnlyFieldsTests(BackfillSafetyTestBase):
    def test_whitelisted_column_is_the_only_one_written(self):
        MacroSnapshot.objects.create(
            date=date(2024, 5, 1),
            fxcm_usdollar=Decimal('5.5000'),
            cny_usd=Decimal('6.6000'),
            pmi_manufacturing=Decimal('3.300'),
            pmi_non_manufacturing=Decimal('4.400'),
            cpi_yoy=Decimal('1.100'),
            ppi_yoy=Decimal('2.200'),
            cn3y_yield=Decimal('1.2340'),
            cn10y_yield=Decimal('2.0000'),
        )
        self.pro.cpi_rows = [{'month': '202405', 'nt_yoy': 9.9}]
        self.pro.ppi_rows = [{'month': '202405', 'ppi_yoy': 8.8}]
        self.pro.pmi_rows = [
            {'month': '202405', 'PMI010000': 7.7, 'PMI020100': 6.6},
        ]
        self.chinabond.return_value = _chinabond_frame(**{'10年': 2.77})

        self.run_command(only_fields='cn10y_yield')

        row = MacroSnapshot.objects.get(date=date(2024, 5, 1))
        self.assertEqual(row.cn10y_yield, Decimal('2.7700'))
        self.assertEqual(row.cn3y_yield, Decimal('1.2340'))
        self.assertEqual(row.fxcm_usdollar, Decimal('5.5000'))
        self.assertEqual(row.cny_usd, Decimal('6.6000'))
        self.assertEqual(row.pmi_manufacturing, Decimal('3.300'))
        self.assertEqual(row.pmi_non_manufacturing, Decimal('4.400'))
        self.assertEqual(row.cpi_yoy, Decimal('1.100'))
        self.assertEqual(row.ppi_yoy, Decimal('2.200'))
        # Structural, not just "it happened to be equal": out-of-whitelist series are
        # never even fetched.
        self.assertIsNone(self.pro.cpi_kwargs)
        self.assertIsNone(self.pro.ppi_kwargs)
        self.assertIsNone(self.pro.pmi_kwargs)
        self.assertEqual(self.pro.fx_calls, [])

    def test_unknown_column_is_rejected_before_any_write(self):
        with self.assertRaises(CommandError) as raised:
            self.run_command(only_fields='cn10y_yield,not_a_column')

        self.assertIn('not_a_column', str(raised.exception))
        self.assertFalse(MacroSnapshot.objects.exists())


@override_settings(TUSHARE_TOKEN='test-token')
class MetadataProvenanceTests(BackfillSafetyTestBase):
    def test_the_write_stamps_field_months_for_proven_columns(self):
        """The row records which month each value came from, not only its own month."""
        self.pro.cpi_rows = [{'month': '202405', 'nt_yoy': 0.8}]
        self.pro.ppi_rows = [{'month': '202405', 'ppi_yoy': -1.1}]
        self.pro.pmi_rows = [{'month': '202405', 'pmi010000': 50.2, 'pmi020100': 50.7}]

        self.run_command()

        row = MacroSnapshot.objects.get(date=date(2024, 5, 1))
        self.assertEqual(row.metadata['month'], '202405')
        self.assertEqual(row.metadata['field_months'], {
            'cpi_yoy': '202405',
            'ppi_yoy': '202405',
            'pmi_manufacturing': '202405',
            'pmi_non_manufacturing': '202405',
        })

    def test_a_column_the_run_cannot_prove_loses_its_field_month_entry(self):
        self.pro.cpi_rows = [{'month': '202405', 'nt_yoy': 0.8}]
        MacroSnapshot.objects.create(
            date=date(2024, 5, 1),
            cpi_yoy=Decimal('9.9'),
            ppi_yoy=Decimal('2.2'),
            metadata={'field_months': {'cpi_yoy': '202405', 'ppi_yoy': '202404'}},
        )

        self.run_command()

        row = MacroSnapshot.objects.get(date=date(2024, 5, 1))
        self.assertEqual(row.metadata['field_months'], {'cpi_yoy': '202405'})


@override_settings(TUSHARE_TOKEN="test-token")
class PmiColumnCaseTests(BackfillSafetyTestBase):
    def test_lowercase_pmi_columns_are_written(self):
        """cn_pmi answers with pmi010000/pmi020100; an exact-uppercase lookup blanks them.

        The vendor re-cased the columns, and the blanking is silent: the row is created,
        the month is correct, and the value is NULL.
        """
        self.pro.pmi_rows = [
            {"month": "202405", "pmi010000": 50.0, "pmi020100": 50.4},
        ]

        self.run_command()

        row = MacroSnapshot.objects.get(date=date(2024, 5, 1))
        self.assertEqual(row.pmi_manufacturing, Decimal("50.0"))
        self.assertEqual(row.pmi_non_manufacturing, Decimal("50.4"))
