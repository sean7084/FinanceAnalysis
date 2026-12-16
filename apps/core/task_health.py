"""Detection of backtest runs whose worker has gone away.

Shared by ``apps.backtest`` and ``apps.etf_rotation``. Both row types carry the same
five attributes -- ``report``, ``updated_at``, ``started_at``, ``current_task_id`` and a
``status`` whose running member is the string ``'RUNNING'`` -- and the comparison below is
written against that string rather than ``BacktestRun.Status.RUNNING`` precisely so ETF
correctness does not depend on an enum imported from a sibling app's models module.

A chunked run re-queues its own continuation, so ``RUNNING`` is a normal state that
can persist for a long time. That makes "is this run actually progressing?" a real
question, and the answer cannot come from ``status`` alone.

The distinction that matters is between a run whose Celery task reached a terminal
state while the row still says ``RUNNING`` -- genuinely orphaned -- and a run whose
continuation is queued and simply waiting for a free worker. The second case looks
identical from the outside: ``PENDING`` task state, ``RUNNING`` row.

What separates them is ``runtime_state`` / ``progress`` in the report. A chunked
continuation always carries resume state, so ``PENDING`` **with** progress is
legitimate, while ``PENDING`` with no progress and an age past the threshold is
orphaned. Getting this backwards either restarts healthy runs or leaves dead ones
stuck forever.

The threshold is ``BACKTEST_STALE_TASK_MAX_AGE_SECONDS`` (default 2400), read from
the environment via ``config/settings/base.py``.
"""

from celery.result import AsyncResult
from django.conf import settings
from django.utils import timezone

from config.celery import app as celery_app


RUNNING_STATUS = 'RUNNING'
DEFAULT_STALE_TASK_MAX_AGE_SECONDS = 2400
# A chunked suite writes progress at least once per chunk, and each chunk is
# time-limited (~35 min), so a full day without a progress write is a dead run,
# not a slow one. This bounds the chunked-suite exemption below; it is deliberately
# far above the 2-hour continuation case the exemption exists to protect, and far
# below the multi-day corpses it used to let live forever.
DEFAULT_STALE_PROGRESS_MAX_AGE_SECONDS = 86400
TERMINAL_TASK_STATES = {'FAILURE', 'REVOKED', 'SUCCESS'}


def _stale_task_max_age_seconds():
    raw_value = getattr(settings, 'BACKTEST_STALE_TASK_MAX_AGE_SECONDS', DEFAULT_STALE_TASK_MAX_AGE_SECONDS)
    try:
        return max(int(raw_value), 60)
    except (TypeError, ValueError):
        return DEFAULT_STALE_TASK_MAX_AGE_SECONDS


def _progress_freshness_seconds():
    raw_value = getattr(settings, 'BACKTEST_STALE_PROGRESS_MAX_AGE_SECONDS', DEFAULT_STALE_PROGRESS_MAX_AGE_SECONDS)
    try:
        return max(int(raw_value), 60)
    except (TypeError, ValueError):
        return DEFAULT_STALE_PROGRESS_MAX_AGE_SECONDS


def get_backtest_run_task_owner_state(run):
    report = dict(getattr(run, 'report', {}) or {})
    has_runtime_progress = 'runtime_state' in report or 'progress' in report

    reference_dt = getattr(run, 'updated_at', None)
    if not has_runtime_progress and getattr(run, 'started_at', None) is not None:
        reference_dt = run.started_at

    age_seconds = None
    if reference_dt is not None:
        age_seconds = max(0, int((timezone.now() - reference_dt).total_seconds()))

    # Whether the row's progress was written recently enough that a worker could
    # still be mid-chunk. Exposed so the sweep's delete verb can refuse a row whose
    # task is terminal while its progress is still fresh.
    #
    # The chunked-suite exemption protects a run whose progress is RECENT, not one
    # that merely has a progress key. When progress exists, reference_dt is
    # updated_at, so age_seconds measures time since the last progress write. A
    # corpse that stopped writing days ago is not "mid-chunk" and must be sweepable.
    progress_is_fresh = (
        has_runtime_progress
        and age_seconds is not None
        and age_seconds < _progress_freshness_seconds()
    )

    if str(run.status) != RUNNING_STATUS:
        return {
            'task_state': '',
            'task_age_seconds': age_seconds,
            'has_stale_task_owner': False,
            'progress_is_fresh': progress_is_fresh,
        }

    task_id = (run.current_task_id or '').strip()
    if not task_id:
        return {
            'task_state': '',
            'task_age_seconds': age_seconds,
            'has_stale_task_owner': age_seconds is not None and age_seconds >= _stale_task_max_age_seconds(),
            'progress_is_fresh': progress_is_fresh,
        }

    try:
        task_state = AsyncResult(task_id, app=celery_app).state
    except Exception:
        task_state = 'UNKNOWN'

    has_stale_task_owner = False
    if task_state in TERMINAL_TASK_STATES:
        has_stale_task_owner = True
    # Chunked backtests queue the next task id before a worker owns it, so a
    # long-running suite can legitimately leave the next owner in PENDING while
    # earlier runs are still consuming worker slots -- but only while its progress
    # is fresh (see progress_is_fresh above).
    elif (
        task_state == 'PENDING'
        and not progress_is_fresh
        and age_seconds is not None
        and age_seconds >= _stale_task_max_age_seconds()
    ):
        has_stale_task_owner = True

    return {
        'task_state': task_state,
        'task_age_seconds': age_seconds,
        'has_stale_task_owner': has_stale_task_owner,
        'progress_is_fresh': progress_is_fresh,
    }