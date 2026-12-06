"""The live macro sync is lag-0: a row's ``date`` is the month the data belongs to.

Each provider answer is requested for one explicit month and is accepted only if the
row's own ``month`` matches it. An unpublished month yields NULL columns, never the
previous month's values, and the task derives the row key from ``payload['date']``
instead of the wall clock.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pandas as pd
from django.test import TestCase
from django.utils import timezone

from . import providers
from .models import MacroSnapshot
from .tasks import sync_macro_data_monthly


def _previous_month(day):
    first = day.replace(day=1)
    if first.month == 1:
        return date(first.year - 1, 12, 1)
    return date(first.year, first.month - 1, 1)


class _StubClient:
    """TuShare stand-in whose answers are chosen per test via ``responses``.

    Every live-sync call must name the target month explicitly; anything else (notably
    the old ``limit=1``) is a regression this stub refuses to answer.
    """

    def __init__(self, cpi=None, ppi=None, pmi=None, expected_month='202604'):
        self.responses = {'cn_cpi': cpi, 'cn_ppi': ppi, 'cn_pmi': pmi}
        self.expected_month = expected_month

    def _frame(self, name, kwargs):
        assert kwargs.get('m') == self.expected_month, (
            f'{name} was asked {kwargs!r}, expected m={self.expected_month}'
        )
        answer = self.responses[name]
        if callable(answer):
            return answer(kwargs)
        return answer

    def cn_cpi(self, **kwargs):
        return self._frame('cn_cpi', kwargs)

    def cn_ppi(self, **kwargs):
        return self._frame('cn_ppi', kwargs)

    def cn_pmi(self, **kwargs):
        return self._frame('cn_pmi', kwargs)

    def fx_daily(self, ts_code, **kwargs):
        return pd.DataFrame([])


def _frame(*rows):
    return pd.DataFrame(list(rows))


class Lag0LiveSyncTests(TestCase):
    def _fetch(self, client, snapshot_date):
        with patch('apps.macro.providers._safe_tushare_client', return_value=client), \
                patch('apps.macro.providers._sleep_if_needed'), \
                patch('apps.macro.providers.fetch_chinabond_yield_frame', return_value=None):
            return providers.fetch_macro_snapshot_from_tushare(snapshot_date=snapshot_date)

    @patch('apps.macro.tasks.refresh_current_market_context.delay')
    def test_published_target_month_pins_row_and_field_months_to_the_data_month(self, mock_refresh_delay):
        client = _StubClient(
            cpi=_frame({'month': '202604', 'nt_yoy': 0.8}),
            ppi=_frame({'month': '202604', 'ppi_yoy': -1.1}),
            pmi=_frame({'month': '202604', 'PMI010000': 50.2, 'PMI020100': 51.0}),
        )
        payload = self._fetch(client, date(2026, 4, 1))

        self.assertEqual(payload['date'], date(2026, 4, 1))
        self.assertEqual(payload['cpi_yoy'], Decimal('0.8'))
        self.assertEqual(payload['ppi_yoy'], Decimal('-1.1'))
        self.assertEqual(payload['pmi_manufacturing'], Decimal('50.2'))
        self.assertEqual(payload['pmi_non_manufacturing'], Decimal('51.0'))
        self.assertEqual(payload['metadata']['field_months'], {
            'cpi_yoy': '202604',
            'ppi_yoy': '202604',
            'pmi_manufacturing': '202604',
            'pmi_non_manufacturing': '202604',
        })
        self.assertNotIn('release_pending', payload['metadata'])
        self.assertFalse(any(key.endswith('_month_mismatch') for key in payload['metadata']))

        # End to end: the stored row is the data month, and metadata says the same.
        sync_macro_data_monthly(payload=payload)
        snapshot = MacroSnapshot.objects.get(date=date(2026, 4, 1))
        mock_refresh_delay.assert_called_once_with(snapshot.id)
        self.assertEqual(snapshot.metadata['month'], '202604')
        self.assertEqual(snapshot.cpi_yoy, Decimal('0.8'))
        self.assertEqual(snapshot.ppi_yoy, Decimal('-1.1'))
        self.assertEqual(snapshot.pmi_manufacturing, Decimal('50.2'))
        self.assertEqual(snapshot.pmi_non_manufacturing, Decimal('51.0'))

    @patch('apps.macro.tasks.refresh_current_market_context.delay')
    def test_unpublished_target_month_stays_null_and_never_falls_back(self, mock_refresh_delay):
        # An empty answer for the target month must stay NULL: the stub rejects any call
        # that does not name m=202604, so a return of the previous month's row would have
        # to go through the old limit=1 query and fail before it could leak into a value.
        client = _StubClient(
            cpi=_frame(),
            ppi=_frame(),
            pmi=_frame(),
        )
        payload = self._fetch(client, date(2026, 4, 1))

        self.assertEqual(payload['date'], date(2026, 4, 1))
        for field in ('cpi_yoy', 'ppi_yoy', 'pmi_manufacturing', 'pmi_non_manufacturing'):
            self.assertIsNone(payload[field], field)
        self.assertEqual(payload['metadata']['release_pending'], {
            'cpi_yoy': timezone.localdate().isoformat(),
            'ppi_yoy': timezone.localdate().isoformat(),
            'pmi_manufacturing': timezone.localdate().isoformat(),
            'pmi_non_manufacturing': timezone.localdate().isoformat(),
        })
        self.assertNotIn('cpi_month_mismatch', payload['metadata'])
        self.assertNotIn('cpi_error', payload['metadata'])

        sync_macro_data_monthly(payload=payload)
        snapshot = MacroSnapshot.objects.get(date=date(2026, 4, 1))
        self.assertIsNone(snapshot.cpi_yoy)
        self.assertIsNone(snapshot.ppi_yoy)
        self.assertIsNone(snapshot.pmi_manufacturing)
        self.assertFalse(MacroSnapshot.objects.filter(date=date(2026, 3, 1)).exists())

    def test_provider_row_for_a_neighbouring_month_is_discarded(self):
        client = _StubClient(
            cpi=_frame({'month': '202603', 'nt_yoy': 0.8}),
            ppi=_frame({'month': '202603', 'ppi_yoy': -1.1}),
            pmi=_frame({'month': '202603', 'PMI010000': 50.2, 'PMI020100': 51.0}),
        )
        payload = self._fetch(client, date(2026, 4, 1))

        for field in ('cpi_yoy', 'ppi_yoy', 'pmi_manufacturing', 'pmi_non_manufacturing'):
            self.assertIsNone(payload[field], field)
        for error_key in ('cpi', 'ppi', 'pmi'):
            self.assertEqual(
                payload['metadata'][f'{error_key}_month_mismatch'],
                {'target': '202604', 'returned': '202603'},
            )
        self.assertNotIn('field_months', payload['metadata'])
        self.assertNotIn('release_pending', payload['metadata'])

    def test_payload_date_keeps_the_requested_month_whatever_the_providers_answer(self):
        # Three providers answer three different months; none of them owns ``date``.
        client = _StubClient(
            cpi=_frame({'month': '202603', 'nt_yoy': 0.8}),
            ppi=_frame({'month': '202602', 'ppi_yoy': -1.1}),
            pmi=_frame({'month': '202601', 'PMI010000': 50.2, 'PMI020100': 51.0}),
        )
        payload = self._fetch(client, date(2026, 4, 23))

        self.assertEqual(payload['date'], date(2026, 4, 1))
        self.assertEqual(payload['metadata']['cpi_month_mismatch'], {'target': '202604', 'returned': '202603'})
        self.assertEqual(payload['metadata']['ppi_month_mismatch'], {'target': '202604', 'returned': '202602'})
        self.assertEqual(payload['metadata']['pmi_month_mismatch'], {'target': '202604', 'returned': '202601'})

    @patch('apps.macro.tasks.refresh_current_market_context.delay')
    @patch('apps.macro.tasks.fetch_macro_snapshot_with_fallback')
    def test_task_takes_the_row_month_from_payload_date_not_the_wall_clock(self, mock_fetch, mock_refresh_delay):
        payload_month = _previous_month(timezone.localdate())
        mock_fetch.return_value = {
            'date': payload_month,
            'cpi_yoy': Decimal('0.8'),
            'metadata': {'source': 'tushare'},
        }

        sync_macro_data_monthly()

        self.assertFalse(MacroSnapshot.objects.filter(date=timezone.localdate().replace(day=1)).exists())
        snapshot = MacroSnapshot.objects.get(date=payload_month)
        self.assertEqual(snapshot.metadata['month'], payload_month.strftime('%Y%m'))
        mock_refresh_delay.assert_called_once_with(snapshot.id)

    @patch('apps.macro.tasks.refresh_current_market_context.delay')
    def test_task_refuses_a_payload_whose_metadata_month_disagrees_with_its_date(self, mock_refresh_delay):
        with self.assertRaises(ValueError):
            sync_macro_data_monthly(payload={
                'date': '2026-05-01',
                'cpi_yoy': Decimal('0.8'),
                'metadata': {'source': 'tushare', 'month': '202604'},
            })

        self.assertFalse(MacroSnapshot.objects.exists())
        mock_refresh_delay.assert_not_called()


class AkShareFallbackMonthTests(TestCase):
    """The fallback reads iloc[-1] with no month parameter.

    It may only fill a row whose month the frame itself proves; an answer with no month
    is refused and recorded, never guessed (#281).
    """

    @patch("apps.macro.providers._safe_call_akshare")
    def test_a_monthless_frame_is_refused_and_recorded(self, mock_akshare):
        def fake(name, **kwargs):
            if name == "macro_china_cpi_yearly":
                return pd.DataFrame([{"今值": 1.0}])
            if name == "fx_spot_quote":
                return pd.DataFrame([{"名称": "USD/CNY", "最新价": 7.1}])
            return pd.DataFrame([])

        mock_akshare.side_effect = fake
        payload = providers.fetch_macro_snapshot_from_akshare(snapshot_date=date(2026, 5, 1))

        self.assertIsNone(payload["cpi_yoy"])
        self.assertIsNone(payload["cny_usd"])
        recorded = payload["metadata"]["fallback_month_unverifiable"]
        self.assertTrue(recorded["cpi_yoy"])
        self.assertTrue(recorded["cny_usd"])

    @patch("apps.macro.providers._safe_call_akshare")
    def test_a_frame_for_the_target_month_is_accepted_with_provenance(self, mock_akshare):
        def fake(name, **kwargs):
            if name == "macro_china_cpi_yearly":
                return pd.DataFrame([{"月份": "202605", "今值": 1.2}])
            return pd.DataFrame([])

        mock_akshare.side_effect = fake
        payload = providers.fetch_macro_snapshot_from_akshare(snapshot_date=date(2026, 5, 1))

        self.assertEqual(payload["cpi_yoy"], Decimal("1.2"))
        self.assertEqual(payload["metadata"]["field_months"]["cpi_yoy"], "202605")

    @patch("apps.macro.providers._safe_call_akshare")
    def test_a_frame_for_a_neighbouring_month_is_discarded(self, mock_akshare):
        def fake(name, **kwargs):
            if name == "macro_china_cpi_yearly":
                return pd.DataFrame([{"月份": "202603", "今值": 1.0}])
            return pd.DataFrame([])

        mock_akshare.side_effect = fake
        payload = providers.fetch_macro_snapshot_from_akshare(snapshot_date=date(2026, 5, 1))

        self.assertIsNone(payload["cpi_yoy"])
        self.assertEqual(
            payload["metadata"]["fallback_month_mismatch"],
            {"target": "202605", "returned": "202603"},
        )


class PmiColumnCaseTests(TestCase):
    @patch("apps.macro.providers._safe_tushare_client")
    def test_lowercase_pmi_columns_reach_the_payload(self, client_stub):
        client_stub.return_value = _StubClient(
            pmi=pd.DataFrame([{"month": "202604", "pmi010000": 50.3, "pmi020100": 50.4}]),
            expected_month="202604",
        )

        payload = providers.fetch_macro_snapshot_from_tushare(snapshot_date=date(2026, 4, 15))

        self.assertEqual(payload["pmi_manufacturing"], Decimal("50.3"))
        self.assertEqual(payload["pmi_non_manufacturing"], Decimal("50.4"))
