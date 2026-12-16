"""Celery tasks that live in the core app."""
from celery import shared_task
from django.core.management import call_command


@shared_task(name='apps.core.tasks.sweep_stale_backtest_runs')
def sweep_stale_backtest_runs():
    """Delete RUNNING backtest rows whose Celery owner is provably gone.

    The command keeps its dry-run default for humans; this task passes --delete
    explicitly. Production activation of the beat entry stays owner-gated.
    """
    call_command('sweep_stale_backtest_runs', '--delete')
