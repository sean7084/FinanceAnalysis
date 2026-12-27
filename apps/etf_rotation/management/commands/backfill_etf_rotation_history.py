"""Reconstruct ETF rotation signals for open sessions the job never ran.

A reconstructed row is written with ``backfilled=True`` and is excluded from every
forward-evidence read: ``previous_book``, ``live_track``, the coverage watermark and the
freshness probe all filter it. It records what the strategy *would* have said for a session
it never decided -- it never restores the forward-leg clock, which restarts at the first
contiguously covered session (see ``apps.etf_rotation.coverage``).

The default is to do nothing: reconstructing decisions needs ``--reconstruct-signals``
explicitly. ``--explain`` lists what would be reconstructed without writing anything.
"""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.etf_rotation import coverage, signals
from apps.etf_rotation.models import ETFRotationSignal


def _as_date(value, name):
    try:
        return date.fromisoformat(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise CommandError(f'--{name} must be YYYY-MM-DD, got {value!r}.') from exc


class Command(BaseCommand):
    help = ('Reconstruct ETF rotation signals for open sessions with no signal row, marked '
            'backfilled and excluded from forward evidence.')

    def add_arguments(self, parser):
        parser.add_argument('--start', required=True, help='First session (YYYY-MM-DD).')
        parser.add_argument('--end', required=True, help='Last session (YYYY-MM-DD).')
        parser.add_argument('--dry-run', action='store_true', help='Score and rank; write nothing.')
        parser.add_argument('--explain', action='store_true',
                            help='List the sessions that would be reconstructed and exit.')
        parser.add_argument('--reconstruct-signals', action='store_true',
                            help='Actually write the backfilled signal rows. Without it nothing '
                                 'is written: a reconstructed decision is not a made one.')

    def handle(self, *args, **options):
        start = _as_date(options['start'], 'start')
        end = _as_date(options['end'], 'end')
        if end < start:
            raise CommandError('--end must be on or after --start.')
        if options['reconstruct_signals'] and not options['dry_run']:
            pass
        elif not options['explain'] and not options['dry_run']:
            raise CommandError(
                'refusing to reconstruct without --reconstruct-signals; pass --explain to '
                'list the uncovered sessions.'
            )

        sessions = coverage.open_sessions(start, end)
        covered = set(
            ETFRotationSignal.objects
            .filter(date__gte=start, date__lte=end)
            .exclude(signal_type=ETFRotationSignal.SignalType.SHADOW)
            .exclude(backfilled=True)
            .values_list('date', flat=True)
        )
        missing = [day for day in sessions if day not in covered]
        self.stdout.write(
            f'{len(missing)} uncovered session(s) of {len(sessions)} in {start} .. {end}.'
        )
        for day in missing:
            self.stdout.write(f'  {day.isoformat()}')
        if options['explain'] or not options['reconstruct_signals']:
            return None

        written = 0
        for day in missing:
            try:
                summary = signals.generate_rotation_signal(
                    trade_date=day.isoformat(), signal_type='MONTHLY', model_type='RULE',
                    backfilled=True, dry_run=options['dry_run'],
                )
            except signals.SignalGenerationError as exc:
                self.stderr.write(f'{day.isoformat()}: {exc}')
                continue
            written += 1
            if options['verbosity']:
                self.stdout.write(
                    f'{day.isoformat()}: backfilled {len(summary.get("legs") or [])} leg(s)'
                )
        self.stdout.write(
            f'{"Would reconstruct" if options["dry_run"] else "Reconstructed"} {written} session(s).'
        )
        return None
