"""Advance the ETF beat watermarks a cold start would otherwise publish all at once.

``DatabaseScheduler`` publishes every entry whose ``last_run_at`` is overdue the moment beat
starts, so after a long outage the whole nightly ETF chain fires in the same second. That is
what happened on 2026-11-29 (9.6 days down): bars, benchmark, features and signal all left at
23:30, the feature job read a panel before the 11-23..11-27 bars landed, and the signal job
ranked a cross-section six sessions stale. The clock order the chain depends on held for none
of them because there was no clock order to hold.

This command settles the mapped entries whose catch-up series can repair the missed fires
from the data, so beat waits for each entry's next scheduled occurrence instead.
``scripts/restart_cold_stack.sh`` calls it before starting beat, and ``manage.py catch_up
--trigger startup`` then owns the repair -- in the registry's dependency order, not in the
order the overdue entries happened to fire.

Whether settling an entry is safe is read from ``apps.catchup.registry.BY_NAME`` at run
time, never assumed from the mapping below or from a PR merge order. Two kinds of mapped
series are refused, each with its own status:

* ``series_missing`` -- the series is not registered, so nothing on the branch that is
  running can repair the missed sessions. Today that is ``etf_rotation_signal``, which
  arrives together with the catch-up series that repairs it.
* ``watermark_driven`` -- the descriptor is ``detector_class == 'B'``. A class-B detector
  answers from ``PeriodicTask.last_run_at``, the exact field this command writes, so
  settling the entry would make the gap look fresh to the very series meant to repair it.
  ``etf_features`` is class B on this branch, so ``compute-etf-features-daily`` is left
  unsettled; once the data-level detector replaces its watermark detector the class changes
  and this command starts settling it on its own.

Class ``A`` (row-presence) and ``C`` (cross-sectional count) detectors read the data, so an
advanced watermark cannot hide the gap from them; those entries settle as before.

Deliberately not settled (absent from the mapping entirely):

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

from apps.catchup import registry

#: beat entry -> catch-up series that repairs what the missed fires would have produced. Kept
#: as data so "what does this settle, and against which series?" is answerable from this file
#: alone. Whether settling is *safe* is not answerable here: the registry's descriptor decides
#: (see the module docstring), so the guard holds whichever PR lands first.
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
SERIES_MISSING = 'series_missing'
WATERMARK_DRIVEN = 'watermark_driven'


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
                status = self._settle_status(series)
            rows.append({
                'beat_entry': name,
                'repaired_by': series,
                'status': status,
                'previous_last_run_at': previous.isoformat() if previous else None,
            })
        return rows

    @staticmethod
    def _settle_status(series):
        """SETTLE only when the mapped series can still see the gap after the write.

        A class-B detector reads the beat watermark itself, and an unregistered series has
        no detector at all; in both cases advancing ``last_run_at`` would hide the gap until
        the next real fire instead of letting catch-up repair it.
        """
        descriptor = registry.BY_NAME.get(series)
        if descriptor is None:
            return SERIES_MISSING
        if descriptor.detector_class == 'B':
            return WATERMARK_DRIVEN
        return SETTLE

    def _settle(self, plan, now):
        for row in plan:
            if row['status'] != SETTLE:
                continue
            self._record_outage(row, now)
            task = PeriodicTask.objects.get(name=row['beat_entry'])
            task.last_run_at = now
            # save(update_fields=...), not queryset.update: PeriodicTask.save bumps the
            # PeriodicTasks change row a running scheduler polls, so a beat that is already up
            # cannot keep the stale watermark in memory.
            task.save(update_fields=['last_run_at'])

    @staticmethod
    def _record_outage(row, now):
        """Leave the outage in the ledger before the watermark that proves it is advanced.

        ``last_run_at`` is the only thing ``replay.missed_window`` can read to name a beat
        outage. Advancing it -- which class A settling legitimately does, to let cold-start
        ordering proceed -- erases that evidence. So the previous value and the unsettled
        window are written first, as a HEALTH/FEED_STALE row on the feed-health ledger path
        the operator already reads.
        """
        if row.get('repaired_by') != 'etf_rotation_signal':
            return
        previous = row.get('previous_last_run_at')
        if not previous:
            return
        from apps.etf_rotation.models import ETFRotationSignalRun
        from apps.etf_rotation.signal_runs import record_attempt

        try:
            record_attempt(
                day=timezone.localdate(now),
                signal_type=ETFRotationSignalRun.SignalType.HEALTH,
                outcome=ETFRotationSignalRun.Outcome.FEED_STALE,
                reason_code='beat_outage',
                message=(
                    f"Settling {row['beat_entry']}: last_run_at advanced from {previous} "
                    f'with the gap still open.'
                ),
                diagnostics={
                    'series': row['repaired_by'],
                    'beat_entry': row['beat_entry'],
                    'previous_last_run_at': previous,
                    'settled_at': now.isoformat(),
                },
            )
        except Exception:  # pragma: no cover - a ledger write must not block settling
            pass

    def _render(self, plan, *, dry_run):
        self.stdout.write(f'{"beat entry":<40}{"repaired by":<24}{"last_run_at":<34}status')
        for row in plan:
            self.stdout.write(
                f'{row["beat_entry"]:<40}{row["repaired_by"]:<24}'
                f'{row["previous_last_run_at"] or "-":<34}{row["status"]}'
            )
        if dry_run:
            self.stdout.write(self.style.WARNING('dry run: nothing written'))
