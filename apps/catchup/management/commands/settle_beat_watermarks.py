"""Advance the ETF beat watermarks a cold start would otherwise publish all at once.

``DatabaseScheduler`` publishes every entry whose ``last_run_at`` is overdue the moment beat
starts, so after a long outage the whole nightly ETF chain fires in the same second. That is
what happened on 2026-11-29 (9.6 days down): bars, benchmark, features and signal all left at
23:30, the feature job read a panel before the 11-23..11-27 bars landed, and the signal job
ranked a cross-section six sessions stale. The clock order the chain depends on held for none
of them because there was no clock order to hold.

This command settles the four entries a catch-up series can repair, so beat waits for each
entry's next scheduled occurrence instead. ``scripts/restart_cold_stack.sh`` calls it before
starting beat, and ``manage.py catch_up --trigger startup`` then owns the repair -- in the
registry's dependency order, not in the order the overdue entries happened to fire.

Deliberately not settled:

* ``check-etf-rotation-feed-health-daily`` is a pure observation. An early fire is harmless and
  informative -- it reports the true state of the feed.
* ``generate-etf-rotation-shadow-signal-daily`` is a book nobody consumes while
  ``ETF_ML_SHADOW_MODEL`` is empty (the default), so its timing carries no downstream contract.
* ``mark-etf-rotation-positions-daily`` is a consumer whose early fire is idempotent, while
  delaying it by a day would leave the live book unmarked -- the opposite of what we want.
"""

import json
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

#: beat entry -> catch-up series that repairs what the missed fires would have produced. Kept
#: as data so "what did this settle, and why is it safe?" is answerable from this file alone.
SETTLE_AS = {
    'sync-etf-daily-bars-daily': 'etf_daily',
    'sync-etf-benchmark-index-daily': 'benchmark_index',
    'compute-etf-features-daily': 'etf_features',
    'generate-etf-rotation-signal-daily': 'etf_rotation_signal',
}

SETTLE = 'settle'
FRESH = 'fresh'
NEVER_RAN = 'never_run'
DISABLED = 'disabled'
MISSING = 'missing'


class Command(BaseCommand):
    help = (
        'Advance the last_run_at of the ETF beat entries catch-up can repair, so a cold '
        'start does not publish the overdue nightly chain in one second.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--min-age-hours', type=float, default=24,
            help='Settle an entry only when its last_run_at is older than this many hours. '
                 'Default 24: a midday restart must not skip the coming night\'s chain.',
        )
        parser.add_argument(
            '--dry-run', action='store_true', help='Print the plan; write nothing.',
        )
        parser.add_argument(
            '--json', action='store_true', dest='as_json', help='Machine-readable output.',
        )

    def handle(self, *args, **options):
        now = timezone.now()
        plan = self._plan(now - timedelta(hours=options['min_age_hours']))
        # The old value is printed before the write because the write is irreversible and this
        # line is the only record of it. --json carries the same field, so both readers see it.
        if not options['as_json'] and options['verbosity'] >= 1:
            self._render(plan, dry_run=options['dry_run'])
        if not options['dry_run']:
            self._settle(plan, now)
        if options['as_json']:
            self.stdout.write(json.dumps(plan, indent=2))

    def _plan(self, cutoff):
        rows = []
        for name, series in SETTLE_AS.items():
            task = PeriodicTask.objects.filter(name=name).first()
            previous = None if task is None else task.last_run_at
            if task is None:
                status = MISSING
            elif not task.enabled:
                status = DISABLED
            elif previous is None:
                # A fresh install has never fired these; there is no overdue occurrence.
                status = NEVER_RAN
            elif previous > cutoff:
                status = FRESH
            else:
                status = SETTLE
            rows.append({
                'beat_entry': name,
                'repaired_by': series,
                'status': status,
                'previous_last_run_at': previous.isoformat() if previous else None,
            })
        return rows

    def _settle(self, plan, now):
        for row in plan:
            if row['status'] != SETTLE:
                continue
            task = PeriodicTask.objects.get(name=row['beat_entry'])
            task.last_run_at = now
            # save(update_fields=...), not queryset.update: PeriodicTask.save bumps the
            # PeriodicTasks change row a running scheduler polls, so a beat that is already up
            # cannot keep the stale watermark in memory.
            task.save(update_fields=['last_run_at'])

    def _render(self, plan, *, dry_run):
        self.stdout.write(f'{"beat entry":<40}{"repaired by":<24}{"last_run_at":<34}status')
        for row in plan:
            self.stdout.write(
                f'{row["beat_entry"]:<40}{row["repaired_by"]:<24}'
                f'{row["previous_last_run_at"] or "-":<34}{row["status"]}'
            )
        if dry_run:
            self.stdout.write(self.style.WARNING('dry run: nothing written'))
