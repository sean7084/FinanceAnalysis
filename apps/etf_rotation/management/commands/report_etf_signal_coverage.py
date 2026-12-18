"""Report open-session coverage of the sealed ETF rotation forward window.

Read-only unless ``--alert`` is passed. The count this prints is the one that was silent for
18 of the first 40 open sessions: ``expected`` open sessions, how many carry a non-backfilled
signal row, and the day the forward-leg clock now restarts from.
"""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.etf_rotation import coverage


def _as_date(value, name):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise CommandError(f'--{name} must be YYYY-MM-DD, got {value!r}.') from exc


class Command(BaseCommand):
    help = ('Report which open sessions in the sealed ETF rotation window have no signal row, '
            'and which day the forward-leg clock restarts from.')

    def add_arguments(self, parser):
        parser.add_argument('--as-of', default=None, help='Coverage through this date (YYYY-MM-DD).')
        parser.add_argument('--window-start', default=None,
                            help='Window start (YYYY-MM-DD). Default: FORWARD_WINDOW_START.')
        parser.add_argument('--alert', action='store_true',
                            help='Dispatch a DATA_STALE alert when any session is uncovered.')

    def handle(self, *args, **options):
        cov = coverage.signal_session_coverage(
            as_of=_as_date(options['as_of'], 'as-of'),
            window_start=_as_date(options['window_start'], 'window-start'),
        )
        missing = cov['missing']
        self.stdout.write(
            f"ETF rotation forward window {cov['window_start']} .. {cov['as_of']}: "
            f"{cov['covered']}/{cov['expected']} open sessions covered."
        )
        if missing:
            self.stdout.write('Uncovered sessions: ' + ', '.join(day.isoformat() for day in missing))
            self.stdout.write(
                f"Forward-leg clock restarts at {cov['first_contiguous_covered']}. "
                f"Backfilled (not counted as covered): {len(cov['backfilled'])}."
            )
        else:
            self.stdout.write(
                f"No hole. Forward-leg clock runs from {cov['first_contiguous_covered']}."
            )
        self.stdout.write(f"Run rows by outcome: {cov['runs_by_outcome']}")
        if options['alert']:
            event_id = coverage.dispatch_coverage_alert(cov)
            self.stdout.write(f'Alert event: {event_id}' if event_id else 'No alert dispatched.')
        return None
