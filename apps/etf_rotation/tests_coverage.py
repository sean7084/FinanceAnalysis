"""Tests for the forward-window coverage report, its alert, and the counting units."""

from __future__ import annotations

from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.etf_rotation import coverage, live_track
from apps.etf_rotation.models import ETFRotationSignal
from apps.markets.models import ExchangeTradingCalendar


def _seed_calendar(days):
    for day in days:
        ExchangeTradingCalendar.objects.create(
            exchange_code='SSE', trade_date=day, is_open=True,
        )


class SignalSessionCoverageTests(TestCase):
    def setUp(self):
        self.days = [
            date(2026, 10, 26), date(2026, 10, 27), date(2026, 10, 28),
            date(2026, 10, 29), date(2026, 10, 30),
        ]
        _seed_calendar(self.days)
        for day in self.days[:3]:
            ETFRotationSignal.objects.create(date=day, signal_type='MONTHLY')

    def test_counts_missing_and_contiguous_start(self):
        cov = coverage.signal_session_coverage(
            as_of=date(2026, 10, 30), window_start=date(2026, 10, 26))
        self.assertEqual(cov['expected'], 5)
        self.assertEqual(cov['covered'], 3)
        self.assertEqual(cov['missing'], [date(2026, 10, 29), date(2026, 10, 30)])
        # No contiguous covered suffix while the newest session is itself uncovered.
        self.assertIsNone(cov['first_contiguous_covered'])

    def test_contiguous_start_is_the_suffix_after_the_last_hole(self):
        ETFRotationSignal.objects.create(date=date(2026, 10, 30), signal_type='MONTHLY')
        cov = coverage.signal_session_coverage(
            as_of=date(2026, 10, 30), window_start=date(2026, 10, 26))
        self.assertEqual(cov['missing'], [date(2026, 10, 29)])
        self.assertEqual(cov['first_contiguous_covered'], date(2026, 10, 30))

    def test_backfilled_row_is_recorded_but_not_covered(self):
        ETFRotationSignal.objects.create(
            date=date(2026, 10, 29), signal_type='MONTHLY', backfilled=True)
        cov = coverage.signal_session_coverage(
            as_of=date(2026, 10, 30), window_start=date(2026, 10, 26))
        self.assertEqual(cov['covered'], 3)
        self.assertIn(date(2026, 10, 29), cov['missing'])
        self.assertEqual(cov['backfilled'], [date(2026, 10, 29)])


class SignalCoverageAlertTests(TestCase):
    def test_alert_dispatched_for_a_hole(self):
        cov = {
            'missing': [date(2026, 10, 29)],
            'as_of': date(2026, 10, 30),
            'window_start': date(2026, 10, 26),
            'first_contiguous_covered': date(2026, 10, 28),
        }
        with patch('apps.analytics.tasks.send_alert_notifications') as send, \
                patch('apps.analytics.tasks.alert_notification_channels', return_value=[]):
            event_id = coverage.dispatch_coverage_alert(cov)
        self.assertIsNotNone(event_id)
        self.assertTrue(send.delay.called)
        from apps.analytics.models import AlertEvent
        event = AlertEvent.objects.get(pk=event_id)
        self.assertEqual(event.metadata['condition_type'], 'DATA_STALE')

    def test_no_alert_when_fully_covered(self):
        self.assertIsNone(coverage.dispatch_coverage_alert({'missing': []}))


class RebalanceCountsTests(TestCase):
    def test_selection_changes_ignore_backfilled(self):
        a = [{'ts_code': '512800.SH'}]
        b = [{'ts_code': '512800.SH'}, {'ts_code': '515300.SH'}]
        for day, selected, backfilled in [
            (date(2026, 10, 26), a, False),
            (date(2026, 10, 27), a, False),
            (date(2026, 10, 28), b, False),
            (date(2026, 10, 29), a, True),
        ]:
            ETFRotationSignal.objects.create(
                date=day, signal_type='MONTHLY', selected_etfs=selected,
                backfilled=backfilled,
            )
        counts = live_track.rebalance_counts()
        self.assertEqual(counts['signal_sessions'], 3)
        self.assertEqual(counts['selection_changes'], 1)
        self.assertEqual(counts['closed_trades'], 0)
        self.assertFalse(counts['decidable'])


class BackfillCommandTests(TestCase):
    def setUp(self):
        _seed_calendar([date(2026, 10, 26), date(2026, 10, 27)])

    def test_explain_lists_and_writes_nothing(self):
        out = StringIO()
        call_command('backfill_etf_rotation_history', start='2026-10-26', end='2026-10-27',
                     explain=True, stdout=out)
        self.assertIn('2026-10-27', out.getvalue())
        self.assertEqual(ETFRotationSignal.objects.count(), 0)

    def test_refuses_without_reconstruct_flag(self):
        with self.assertRaises(CommandError):
            call_command('backfill_etf_rotation_history', start='2026-10-26',
                         end='2026-10-27')
