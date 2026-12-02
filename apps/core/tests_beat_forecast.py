"""The beat forecast must enumerate the same instants the schedule tests pin.

``apps/core/tests_beat_schedule.py`` proves the Asia/Shanghai rewrite kept every
firing instant by enumerating a fixed window against the settings table. The
``/system/schedule/`` endpoint needs the same enumeration against the *database*
table, in each entry's own zone, over the next 48 hours. The helpers were extracted
from the test into ``apps.core.beat_forecast`` so one implementation serves both;
these tests pin the forecast side of that extraction -- same instants, the
high-frequency fold, the never-run and non-crontab fallbacks -- while the schedule
test keeps validating the instants the rewrite promised.
"""

from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from zoneinfo import ZoneInfo

from celery.schedules import crontab
from django.test import TestCase
from django_celery_beat.models import CrontabSchedule, IntervalSchedule, PeriodicTask

from apps.core import beat_forecast
from apps.core.beat_forecast import _matching_minutes, _wall_clock_keys, beat_forecast as forecast

BEIJING = ZoneInfo('Asia/Shanghai')
# A weekday morning well clear of any midnight, so a midnight entry has somewhere to
# land on both sides of the window instead of straddling its edge.
NOW = datetime(2026, 12, 1, 9, 7, tzinfo=dt_timezone.utc)
WINDOW_START = NOW.replace(second=0, microsecond=0) + timedelta(minutes=1)


def _task(name, *, crontab_row=None, interval=None, last_run_at=NOW - timedelta(minutes=5),
          enabled=True):
    return PeriodicTask.objects.create(
        name=name,
        task=f'apps.some.tasks.{name.replace("-", "_")}',
        crontab=crontab_row,
        interval=interval,
        last_run_at=last_run_at,
        enabled=enabled,
    )


def _entry(payload, name):
    return next(entry for entry in payload['entries'] if entry['name'] == name)


class BeatForecastTests(TestCase):
    def setUp(self):
        # The window cache is keyed by start minute and shared across tests; clearing it
        # keeps one test's injected clock from being served to the next.
        beat_forecast._WINDOW_CACHE.clear()

    def _beijing_crontab(self, **fields):
        return CrontabSchedule.objects.create(
            timezone='Asia/Shanghai',
            **{'minute': '*', 'hour': '*', 'day_of_week': '*', 'day_of_month': '*',
               'month_of_year': '*', **fields},
        )

    def test_occurrences_match_the_schedule_harness_enumeration(self):
        """The forecast's instants are the ones the schedule tests already trust.

        The row's crontab is Asia/Shanghai and the expected set is enumerated by the
        same two helpers over the same window, which is what makes this a check of the
        database path (row -> ``TzAwareCrontab`` -> wall clock) rather than of the
        helpers against themselves.
        """
        schedule = self._beijing_crontab(hour='0', minute='10')
        _task('nightly-a-shares', crontab_row=schedule)

        payload = forecast(now=NOW, hours=48)
        entry = _entry(payload, 'nightly-a-shares')

        instants = tuple(WINDOW_START + timedelta(minutes=m) for m in range(48 * 60))
        expected = [
            instants[index].isoformat()
            for index in _matching_minutes(
                crontab(hour='0', minute='10'), _wall_clock_keys(instants, BEIJING))
        ]

        self.assertEqual(payload['window']['start'], WINDOW_START.isoformat())
        self.assertEqual(entry['occurrences'], expected)
        self.assertEqual(entry['occurrence_count'], len(expected))
        self.assertEqual(entry['occurrence_count'], 2)
        self.assertEqual(entry['next_fire'], expected[0])
        self.assertTrue(entry['predicted'])
        self.assertFalse(entry['never_ran'])

    def test_high_frequency_entries_are_folded_to_one_row(self):
        """A */5 entry fires 576 times in 48 h and must not list them all."""
        schedule = self._beijing_crontab(minute='*/5')
        _task('check-alert-rules-every-5-min', crontab_row=schedule)

        entry = _entry(forecast(now=NOW, hours=48), 'check-alert-rules-every-5-min')

        self.assertEqual(entry['occurrence_count'], 576)
        self.assertEqual(len(entry['occurrences']), 20)
        self.assertTrue(entry['occurrences_truncated'])
        # The instants that are shown are the first ones, so the list agrees with
        # ``next_fire`` rather than being an arbitrary sample.
        self.assertEqual(entry['occurrences'][0], entry['next_fire'])

    def test_a_never_run_entry_is_labelled_not_guessed(self):
        schedule = self._beijing_crontab(hour='12', minute='0')
        _task('never-scheduled', crontab_row=schedule, last_run_at=None)

        entry = _entry(forecast(now=NOW, hours=48), 'never-scheduled')

        self.assertTrue(entry['never_ran'])
        self.assertIsNone(entry['last_run_at'])
        self.assertIsNotNone(entry['next_fire'])
        self.assertEqual(entry['next_fire'], entry['occurrences'][0])

    def test_non_crontab_entries_fall_back_to_is_due(self):
        """An interval row has no calendar to enumerate, so ``is_due`` answers."""
        interval = IntervalSchedule.objects.create(every=30, period=IntervalSchedule.MINUTES)
        _task('every-thirty-minutes', interval=interval,
              last_run_at=NOW - timedelta(minutes=40))

        entry = _entry(forecast(now=NOW, hours=48), 'every-thirty-minutes')

        self.assertFalse(entry['predicted'])
        self.assertEqual(entry['occurrences'], [])
        self.assertEqual(entry['occurrence_count'], 0)
        self.assertIsNotNone(entry['next_fire'])
        next_fire = datetime.fromisoformat(entry['next_fire'])
        self.assertIsNotNone(next_fire.tzinfo)
        self.assertGreaterEqual(next_fire, NOW)
        self.assertLessEqual(next_fire, NOW + timedelta(minutes=31))

    def test_an_interval_row_that_never_ran_cannot_be_forecast(self):
        interval = IntervalSchedule.objects.create(every=30, period=IntervalSchedule.MINUTES)
        _task('interval-never-run', interval=interval, last_run_at=None)

        entry = _entry(forecast(now=NOW, hours=48), 'interval-never-run')

        self.assertTrue(entry['never_ran'])
        self.assertIsNone(entry['next_fire'])

    def test_disabled_rows_are_dropped(self):
        schedule = self._beijing_crontab(minute='*')
        _task('disabled-entry', crontab_row=schedule, enabled=False)

        names = {entry['name'] for entry in forecast(now=NOW, hours=2)['entries']}

        self.assertNotIn('disabled-entry', names)

    def test_every_returned_instant_carries_an_offset(self):
        """A bare wall-clock string would be read in the browser's zone, not the entry's."""
        _task('offset-check', crontab_row=self._beijing_crontab(minute='0'))

        entry = _entry(forecast(now=NOW, hours=4), 'offset-check')

        for value in [entry['next_fire'], *entry['occurrences'], entry['last_run_at']]:
            if value is None:
                continue
            with self.subTest(value=value):
                self.assertIsNotNone(datetime.fromisoformat(value).tzinfo)
