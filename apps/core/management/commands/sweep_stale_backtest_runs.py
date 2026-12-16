"""Report or clear backtest rows whose worker is gone (#6).

``apps/core/task_health`` already decides whether a ``RUNNING`` row is orphaned; it just
never had a caller. This command is that caller, for both the stock ``BacktestRun`` and the
ETF ``ETFRotationBacktest`` row type. It is dry-run unless an explicit verb is given: changing
a shared run's state by default would be a much larger blast radius than the gap it fixes.

``--delete`` removes the row outright. It is the strictest verb: the row must be orphaned
AND its progress must be cold, the decision is re-checked under a row lock, and the owner is
cleared before the row goes so a late continuation cannot claim it. There is no soft delete
and no undo.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.backtest.models import BacktestRun
from apps.core.task_health import get_backtest_run_task_owner_state
from apps.etf_rotation.models import ETFRotationBacktest


def _delete_orphaned(model, pk, get_state):
    """Delete one row if it is still provably dead, re-checked under a row lock.

    The survey pass and the delete are separate moments; a worker can claim the
    row in between, so the predicate is evaluated again after ``select_for_update``.
    Clearing the owner before the delete is what makes a late continuation skip.
    """
    with transaction.atomic():
        run = model.objects.select_for_update().filter(pk=pk).first()
        if run is None:
            return False
        state = get_state(run)
        if not state.get('has_stale_task_owner') or state.get('progress_is_fresh'):
            return False
        run.current_task_id = ''
        run.pending_control_action = 'NONE'
        run.save(update_fields=['current_task_id', 'pending_control_action', 'updated_at'])
        run.delete()
        return True


class Command(BaseCommand):
    help = 'Report or clear RUNNING backtest rows whose Celery task is gone.'

    def add_arguments(self, parser):
        parser.add_argument('--fail', action='store_true',
                            help='Mark orphaned rows FAILED and clear their task owner.')
        parser.add_argument('--restart', action='store_true',
                            help='Mark orphaned rows PENDING and clear their task owner so the '
                                 'normal dispatcher can start them again.')
        parser.add_argument('--delete', action='store_true',
                            help='Delete orphaned rows whose progress is also cold. '
                                 'Irreversible: no soft delete, no undo.')
        parser.add_argument('--dry-run', action='store_true',
                            help='Report only. This is the default when no verb is given.')

    def handle(self, *args, **options):
        verbs = [name for name in ('fail', 'restart', 'delete') if options[name]]
        if len(verbs) > 1:
            raise ValueError('--fail, --restart and --delete are mutually exclusive.')
        verb = verbs[0] if verbs else 'dry-run'
        rows = []
        for model in (BacktestRun, ETFRotationBacktest):
            for run in model.objects.filter(status='RUNNING').order_by('id'):
                state = get_backtest_run_task_owner_state(run)
                if state.get('has_stale_task_owner'):
                    rows.append((model, run, state))
        if not rows:
            self.stdout.write('no orphaned RUNNING rows')
            return
        self.stdout.write(f'{len(rows)} orphaned RUNNING row(s); verb={verb}')
        removed = 0
        skipped = 0
        for model, run, state in rows:
            self.stdout.write(
                f'  {model.__name__} id={run.id} task={run.current_task_id or "-"!r} '
                f'state={state.get("task_state") or "-"} '
                f'age={state.get("task_age_seconds")}s'
            )
            if verb == 'delete':
                if state.get('progress_is_fresh'):
                    skipped += 1
                    self.stdout.write('    skipped: progress is fresh; a worker may still be writing')
                    continue
                if _delete_orphaned(
                    model, run.pk,
                    get_state=get_backtest_run_task_owner_state,
                ):
                    removed += 1
                else:
                    skipped += 1
                    self.stdout.write('    skipped: the re-check under the row lock no longer matched')
                continue
            if verb == 'fail':
                run.status = 'FAILED'
            elif verb == 'restart':
                run.status = 'PENDING'
            else:
                continue
            run.current_task_id = ''
            run.pending_control_action = 'NONE'
            run.save(update_fields=['status', 'current_task_id', 'pending_control_action',
                                    'updated_at'])
        if verb == 'dry-run':
            self.stdout.write('dry run: nothing changed; pass --fail, --restart or --delete to act')
        elif verb == 'delete':
            self.stdout.write(f'deleted {removed} row(s); skipped {skipped}')
