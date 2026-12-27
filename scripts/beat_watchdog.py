#!/usr/bin/env python
"""Out-of-band watchdog for the ETF rotation forward window.

**Not a Celery beat task.** The ETF domains are deliberately excluded from the four-minute
freshness alert loop (``apps/analytics/freshness.py`` ALERTED_DOMAINS), on the reasoning
that they already alert through the ``FEED_STALE`` ledger path -- but that row is produced by
a beat task, so when beat stops the alerter stops too. django-celery-beat keeps its schedule
in the database and a dead beat has no worker to run the thing that would report it.

This is the same argument as ``scripts/db_wedge_watch.py`` ("the thing that needs rescuing
would be the thing asked to do the rescuing"), so it is started with the stack by
``scripts/run_local_stack.sh`` rather than scheduled.

It only observes: it calls ``apps.etf_rotation.coverage`` and dispatches an alert event
through the existing asset-less plumbing. It never writes a signal and never replays one.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
os.environ.setdefault('DJANGO_READ_DOT_ENV_FILE', 'True')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


def check(alert: bool) -> int:
    """One pass. Returns the number of uncovered sessions."""
    from apps.etf_rotation import coverage

    cov = coverage.signal_session_coverage()
    missing = cov['missing']
    if missing:
        print(
            f'beat-watchdog: {len(missing)} uncovered session(s) in '
            f'{cov["window_start"]} .. {cov["as_of"]}; '
            f'covered {cov["covered"]}/{cov["expected"]}; '
            f'clock restarts {cov["first_contiguous_covered"]}',
            flush=True,
        )
        if alert:
            print(f'beat-watchdog: alert event {coverage.dispatch_coverage_alert(cov)}', flush=True)
    else:
        print(f'beat-watchdog: coverage ok {cov["covered"]}/{cov["expected"]}', flush=True)
    return len(missing)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='Run one pass and exit.')
    parser.add_argument('--interval', type=int, default=3600,
                        help='Seconds between passes when looping (default 3600).')
    parser.add_argument('--no-alert', action='store_true',
                        help='Observe only: print coverage without dispatching an alert.')
    args = parser.parse_args()

    import django
    django.setup()

    if args.once:
        return 0 if check(not args.no_alert) >= 0 else 1

    while True:
        try:
            check(not args.no_alert)
        except Exception as exc:  # keep the watchdog alive across a transient DB error
            print(f'beat-watchdog: pass failed: {type(exc).__name__}: {exc}', flush=True)
        time.sleep(max(int(args.interval), 60))


if __name__ == '__main__':
    raise SystemExit(main())
