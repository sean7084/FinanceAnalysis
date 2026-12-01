"""Tests for ``settle_beat_watermarks``.

After an outage beat publishes every overdue entry in the same second, so the ETF nightly
chain races itself instead of running in its clock order. The command advances the watermark
of the four entries a catch-up series can repair and leaves everything else alone; these
tests pin exactly that boundary, because settling one entry too many would skip a night's
real run and settling one too few re-opens the race.
"""

import io
import json
from datetime import timedelta

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from django_celery_beat.models import CrontabSchedule, PeriodicTask

from apps.catchup.management.commands.settle_beat_watermarks import SETTLE_AS

ETF_ENTRIES_NOT_SETTLED = (
    'check-etf-rotation-feed-health-daily',
    'generate-etf-rotation-shadow-signal-daily',
    'mark-etf-rotation-positions-daily',
)
STOCK_ENTRY = 'sync-a-shares-daily-from-tushare'


class SettleBeatWatermarksTests(TestCase):
    def setUp(self):
        self.schedule, _ = CrontabSchedule.objects.get_or_create(
            minute='45', hour='0', day_of_week='*', day_of_month='*',
            month_of_year='*', timezone='UTC',
        )

    def _task(self, name, last_run_at, enabled=True):
        # Some entries are seeded by migrations, so take the existing row when there is one;
        # PeriodicTask rejects a second row with the same name.
        task = PeriodicTask.objects.filter(name=name).first()
        if task is None:
            task = PeriodicTask(
                name=name,
                task=f'apps.some.tasks.{name.replace("-", "_")}',
                crontab=self.schedule,
            )
        task.last_run_at = last_run_at
        task.enabled = enabled
        task.save()
        return task

    def _seed_chain(self, *, last_run_at):
        tasks = {name: self._task(name, last_run_at) for name in SETTLE_AS}
        for name in ETF_ENTRIES_NOT_SETTLED:
            tasks[name] = self._task(name, last_run_at)
        tasks[STOCK_ENTRY] = self._task(STOCK_ENTRY, last_run_at)
        return tasks

    def _run(self, **options):
        stdout = io.StringIO()
        call_command('settle_beat_watermarks', stdout=stdout, **options)
        return stdout.getvalue()

    def test_dry_run_json_prints_the_four_entries_and_their_old_values_without_writing(self):
        old = timezone.now() - timedelta(days=9)
        tasks = self._seed_chain(last_run_at=old)

        output = json.loads(self._run(dry_run=True, as_json=True))

        self.assertEqual([row['beat_entry'] for row in output], list(SETTLE_AS))
        self.assertEqual({row['repaired_by'] for row in output}, set(SETTLE_AS.values()))
        for row in output:
            self.assertEqual(row['status'], 'settle')
            self.assertEqual(row['previous_last_run_at'], old.isoformat())
        for name in (*SETTLE_AS, *ETF_ENTRIES_NOT_SETTLED, STOCK_ENTRY):
            tasks[name].refresh_from_db()
            self.assertEqual(tasks[name].last_run_at, old, name)

    def test_a_real_run_advances_the_four_and_nothing_else(self):
        old = timezone.now() - timedelta(days=9)
        tasks = self._seed_chain(last_run_at=old)
        started = timezone.now()

        output = json.loads(self._run(as_json=True))

        for name in SETTLE_AS:
            tasks[name].refresh_from_db()
            self.assertGreaterEqual(tasks[name].last_run_at, started, name)
        for name in (*ETF_ENTRIES_NOT_SETTLED, STOCK_ENTRY):
            tasks[name].refresh_from_db()
            self.assertEqual(tasks[name].last_run_at, old, name)
        self.assertEqual([row['status'] for row in output], ['settle'] * len(SETTLE_AS))

    def test_min_age_hours_leaves_a_two_hour_old_entry_alone(self):
        recent = timezone.now() - timedelta(hours=2)
        task = self._task('sync-etf-daily-bars-daily', recent)

        output = json.loads(self._run(as_json=True))

        rows = [row for row in output if row['beat_entry'] == task.name]
        self.assertEqual(rows[0]['status'], 'fresh')
        self.assertEqual(rows[0]['previous_last_run_at'], recent.isoformat())
        task.refresh_from_db()
        self.assertEqual(task.last_run_at, recent)

    def test_missing_and_disabled_entries_are_skipped_and_reported(self):
        disabled = self._task(
            'compute-etf-features-daily', timezone.now() - timedelta(days=9), enabled=False)

        output = json.loads(self._run(as_json=True))
        statuses = {row['beat_entry']: row['status'] for row in output}

        self.assertEqual(statuses['compute-etf-features-daily'], 'disabled')
        self.assertEqual(statuses['sync-etf-daily-bars-daily'], 'missing')
        disabled.refresh_from_db()
        self.assertIsNone(disabled.last_run_at)

    def test_a_never_run_entry_is_left_alone(self):
        task = self._task('sync-etf-benchmark-index-daily', None)

        output = json.loads(self._run(as_json=True))

        rows = [row for row in output if row['beat_entry'] == task.name]
        self.assertEqual(rows[0]['status'], 'never_run')
        task.refresh_from_db()
        self.assertIsNone(task.last_run_at)

    def test_the_human_output_prints_the_previous_value_before_the_write(self):
        old = timezone.now() - timedelta(days=9)
        self._seed_chain(last_run_at=old)

        output = self._run(verbosity=1)

        self.assertIn(old.isoformat(), output)
        records = [line for line in output.splitlines() if 'sync-etf-daily-bars-daily' in line]
        self.assertEqual(len(records), 1, output)
        self.assertIn('etf_daily', records[0])
        self.assertIn('settle', records[0])
