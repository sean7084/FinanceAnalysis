"""The bounded catch-up loop.

Shaped after ``reconcile_prediction_coverage``: oldest hole first, one unit per
series per run, a hard budget, and a resumable design that needs no checkpoint
file. The detectors are data-level, so the database *is* the checkpoint -- the next
run re-detects whatever is still missing. ``CatchUpRun.units_remaining`` is
reporting, not state.

Two budgets bound a run because the failure modes differ. TuShare quotas are per
minute and per tier, and runbook-provider-blackout.md §3 is explicit that a
throttled half-finished backfill is worse than no backfill: it "leaves partial
coverage that looks like a blackout". The wall-clock budget exists so the hourly
beat entry fits inside its Celery time limit.
"""

import logging
import time
from dataclasses import replace
from datetime import timedelta

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.core.tushare_client import is_throttle_error
from apps.markets.calendar_utils import open_trading_dates
from apps.core.timez import session_has_closed, session_today

from . import registry
from .detectors import KIND_RANGE, CatchUpContext, calendar_scan_start
from .models import CatchUpRun
from .replay import classify_cause
from .repairs import RepairResult

logger = logging.getLogger(__name__)

LOCK_KEY = 'catchup_run_lock'

# Extra seconds of lock life beyond the run's own wall clock. The lock must outlive
# the run: a TTL shorter than max_seconds lets the hourly beat entry start a second
# pass while the startup hook is still working, and both then spend the same
# per-minute TuShare quota.
LOCK_MARGIN_SECONDS = 300

# Seconds kept in hand when deciding whether to start another unit, so a repair
# that runs long is stopped by the budget rather than by the worker's hard limit.
TIME_MARGIN_SECONDS = 60

# The survey never writes a row, so this value exists only to label the context a
# detector sees -- it is deliberately not a ``CatchUpRun.Trigger`` choice.
SURVEY_TRIGGER = 'survey'

# Prefix for a downstream verdict computed against a calendar this function could
# not repair. Without it the page would present those verdicts as equally
# trustworthy as the ones taken against a complete calendar.
CALENDAR_INCOMPLETE_PREFIX = 'calendar incomplete, verdict unreliable: '

# One key, one survey payload. The page-load ``gaps/`` action runs the OHLCV
# cross-section detector over a 60-session window, and ``markets_ohlcv.date`` has no
# index beyond the ``(asset, date)`` uniqueness pair, so that leg is a large scan.
# 60 s keeps a reload burst from paying it repeatedly while leaving a verdict at
# most a minute behind a repair. The repair lock is deliberately not in this
# payload -- see ``CatchUpRunViewSet.gaps``.
SURVEY_CACHE_KEY = 'catchup_survey_gaps'
DEFAULT_SURVEY_CACHE_SECONDS = 60

# Survey-only outcome for a detector that raised. Deliberately not a
# ``CatchUpRun.Outcome``: the survey writes no row, so there is nothing for the
# choice list to validate, and no repair ever reports it.
SURVEY_PROBE_FAILED = 'PROBE_FAILED'

# Longest detector error kept in an entry detail. ``_repair_series`` already bounds
# a failed repair's detail at the same width, so an entry and its audit row truncate
# identically.
ERROR_DETAIL_LIMIT = 1000


class _StopCatchUp(Exception):
    """Raised internally to abandon the rest of this run.

    Carries the row that caused the stop: the repair was recorded before the raise,
    and a caller that only appends on a normal return would silently drop the one
    piece of evidence explaining why the run ended.
    """

    def __init__(self, row):
        super().__init__(f'{row.series}: {row.outcome}')
        self.row = row


class Budget:
    """Per-run provider-call and wall-clock accounting."""

    def __init__(self, max_calls, deadline, lock_ttl, holder):
        self.remaining_calls = int(max_calls)
        self.deadline = deadline
        self.lock_ttl = lock_ttl
        self.holder = holder
        self.spent_calls = 0

    def can_afford(self, calls, margin_seconds=TIME_MARGIN_SECONDS):
        return (self.remaining_calls >= int(calls)
                and time.monotonic() + margin_seconds < self.deadline)

    def spend(self, calls):
        self.remaining_calls -= int(calls)
        self.spent_calls += int(calls)
        # Refresh rather than re-add: this run already holds the lock, and letting
        # it lapse mid-run is exactly what the margin exists to prevent.
        cache.set(LOCK_KEY, self.holder, self.lock_ttl)
        return self.remaining_calls

    def affordable_assets(self, calls_per_asset):
        return max(1, self.remaining_calls // max(int(calls_per_asset), 1))

    def take_dates(self, dates, cost_per_unit):
        limit = max(1, self.remaining_calls // max(int(cost_per_unit), 1))
        return list(dates[:limit])


class _SeriesBudget:
    """A view of ``Budget`` with its own ceiling, for one series.

    A per-asset series on a backlog has no natural bound besides the run budget:
    ``capital_flow`` alone spent 180 of the 200 calls, the loop broke at
    ``fundamentals`` and the whole derived layer was never visited. The wrapper
    caps what one series may spend while every ``spend`` still debits the parent,
    so the loop's affordability gate and the run total stay honest.
    """

    def __init__(self, parent, max_calls):
        self.parent = parent
        self.remaining_calls = min(parent.remaining_calls, int(max_calls))

    def can_afford(self, calls, margin_seconds=TIME_MARGIN_SECONDS):
        return (self.remaining_calls >= int(calls)
                and self.parent.can_afford(calls, margin_seconds))

    def spend(self, calls):
        self.parent.spend(calls)
        self.remaining_calls -= int(calls)
        return self.remaining_calls

    def affordable_assets(self, calls_per_asset):
        return max(1, self.remaining_calls // max(int(calls_per_asset), 1))

    def take_dates(self, dates, cost_per_unit):
        limit = max(1, self.remaining_calls // max(int(cost_per_unit), 1))
        return list(dates[:limit])


def lock_ttl_for(max_seconds):
    """The lock lifetime for a run of ``max_seconds``. Never shorter than the run."""
    return max(int(getattr(settings, 'CATCHUP_LOCK_SECONDS', 1500)),
               int(max_seconds) + LOCK_MARGIN_SECONDS)


def run_catch_up(*, as_of=None, series=None, max_calls=None, max_seconds=None,
                 dry_run=False, trigger=CatchUpRun.Trigger.MANUAL):
    """Repair what the outage cost, oldest first, within budget.

    Returns one ``CatchUpRun`` per series considered. Under ``dry_run`` the rows are
    built but not saved and no provider call is made.
    """
    as_of = as_of or session_today()
    max_calls = settings.CATCHUP_MAX_CALLS_PER_RUN if max_calls is None else int(max_calls)
    max_seconds = (settings.CATCHUP_MAX_SECONDS_PER_RUN if max_seconds is None
                   else int(max_seconds))
    lock_ttl = lock_ttl_for(max_seconds)

    if not cache.add(LOCK_KEY, trigger, lock_ttl):
        logger.info('catch-up already in flight (holder=%s); skipping trigger=%s',
                    cache.get(LOCK_KEY), trigger)
        return []

    budget = Budget(max_calls=max_calls, deadline=time.monotonic() + max_seconds,
                    lock_ttl=lock_ttl, holder=trigger)
    # Detector results are memoised per run because dependency gating re-asks about
    # upstream series, and a cross-sectional count over the universe is not free.
    memo = {}
    runs = []
    try:
        ctx = CatchUpContext(
            as_of=as_of, open_dates=(), window_start=calendar_scan_start(as_of),
            dry_run=dry_run, trigger=trigger,
        )
        # Calendar first, unconditionally: every other detector scans open trading
        # days, so a calendar hole makes their answers meaningless.
        calendar = registry.BY_NAME[registry.CALENDAR_SERIES]
        if _selected(calendar, series):
            try:
                runs.append(_repair_series(calendar, ctx, budget, memo))
            except _StopCatchUp as stop:
                runs.append(stop.row)
                return runs
        ctx = _with_open_dates(ctx)
        if not ctx.open_dates:
            logger.warning('no open trading dates up to %s; nothing downstream can be '
                           'scanned until the calendar is repaired', as_of)
            return runs

        for descriptor in registry.ordered(series):
            if descriptor.name == registry.CALENDAR_SERIES:
                continue
            if not budget.can_afford(descriptor.calls_per_unit):
                runs.append(_record(descriptor, ctx, None, memo, RepairResult(
                    units_done=0, units_remaining=1, estimated_calls_spent=0,
                    outcome=CatchUpRun.Outcome.PARTIAL,
                    detail='budget exhausted; next run continues')))
                break
            # Dry run is a survey, not a plan: nothing gets repaired, so gating on
            # upstream would report every dependent as blocked and hide the gaps the
            # run was asked to show.
            blocked = [] if ctx.dry_run else _blocking_upstream(descriptor, ctx, memo)
            if blocked:
                runs.append(_record(descriptor, ctx, None, memo, RepairResult(
                    units_done=0, units_remaining=1, estimated_calls_spent=0,
                    outcome=CatchUpRun.Outcome.BLOCKED_UPSTREAM,
                    detail=f'waiting on {", ".join(blocked)}')))
                continue
            try:
                runs.append(_repair_series(descriptor, ctx, budget, memo))
            except _StopCatchUp as stop:
                runs.append(stop.row)
                break
        return runs
    finally:
        cache.delete(LOCK_KEY)


def _selected(descriptor, series):
    return not series or descriptor.name in set(series)


def survey_gaps(*, as_of=None, series=None, refresh=False):
    """The whole page payload: the survey's ``as_of``, ``generated_at``, ``cached``
    flag and one verdict per selected series -- taken without repairing anything.

    ``run_catch_up(dry_run=True)`` looks like a survey and is not one. It takes
    ``LOCK_KEY`` for the whole pass, so it holds off the hourly beat; and while a
    real pass is in flight its ``cache.add`` fails and the dry run answers ``[]``,
    which a page would render as "no gaps" -- the one answer this function must
    never guess. Detection needs none of that machinery, so this mirrors the
    two-phase shape of ``run_catch_up`` (calendar first, then open dates) and
    stops before the budget, the repairs and the audit rows.

    The full payload is memoised under ``SURVEY_CACHE_KEY`` for
    ``CATCHUP_SURVEY_CACHE_SECONDS`` because ``gaps/`` is a page-load path and the
    OHLCV leg aggregates a 60-session window by date, which the ``(asset, date)``
    index cannot serve. ``as_of`` and ``generated_at`` live *inside* that payload
    so they describe when the verdicts were computed, never the instant a request
    happened to read them: a request-time restamp would assert a scan that never
    happened, and at the 08:00 Beijing boundary it would pair the new session with
    verdicts built for the previous one. ``cached`` describes this call, so it is
    overwritten on a cache hit rather than trusted from the stored payload.

    ``refresh=True`` bypasses the cache read but still writes, so a caller forcing
    a fresh look leaves the next page load the same answer. An injected ``as_of``
    and a narrowed ``series`` are never cached: a payload built for a simulated
    clock, or for part of the registry, must not be served to a page asking about
    all of today. The repair lock is never part of the payload; the view reads it
    on every request, after this function returns.

    Each descriptor is isolated: a detector that raises yields a ``PROBE_FAILED``
    entry for that series alone, because one series whose prerequisites are absent
    -- e.g. ``detect_prediction_gap`` on a database with no PIT membership history
    -- must not hide the other verdicts this function exists to show.

    Zero provider calls and zero database writes: the result is a property of the
    database being read, not an action taken on it.
    """
    injected = as_of is not None
    as_of = as_of or session_today()
    cacheable = not injected and not series
    if cacheable and not refresh:
        cached_payload = cache.get(SURVEY_CACHE_KEY)
        # An intermediate build of this branch cached a bare list of domains under
        # this key; ``{**list}`` raises TypeError and would 500 the page for up to
        # one TTL after a deploy. Anything that is not the documented dict is a
        # miss, and the write below overwrites it.
        if isinstance(cached_payload, dict):
            return {**cached_payload, 'cached': True}
    domains = _survey(as_of, series)
    payload = {
        'as_of': as_of,
        'generated_at': timezone.now(),
        'cached': False,
        'domains': domains,
    }
    if cacheable:
        ttl = _survey_cache_seconds()
        if ttl > 0:
            cache.set(SURVEY_CACHE_KEY, payload, ttl)
    return payload


def _survey_cache_seconds():
    return max(int(getattr(settings, 'CATCHUP_SURVEY_CACHE_SECONDS',
                           DEFAULT_SURVEY_CACHE_SECONDS) or 0), 0)


# --- the pass in flight ------------------------------------------------------

#: One key, one in-flight report. Short on purpose: the payload's ``progress`` is
#: evidence the pass writes seconds apart, and a report that lagged it by a minute
#: would show a finished series as still missing its row.
CURRENT_CACHE_KEY = 'catchup_current_pass'
DEFAULT_CURRENT_CACHE_SECONDS = 10

#: How far back the report may claim evidence. A pass is bounded by
#: ``CATCHUP_MAX_SECONDS_PER_RUN`` (900 s by default) but a manual ``manage.py
#: catch_up`` may run its own larger budget; two hours covers any legal pass and is
#: short enough that a previous day's rows never masquerade as the current one.
CURRENT_EVIDENCE_SECONDS = 2 * 60 * 60

#: One pass writes at most one row per registered series, and two hourly beat passes
#: both fit inside the evidence window with the same ``triggered_by``, so the cap is a
#: little over twice the registry. It bounds the payload, not the truth: the count of
#: rows actually present is never reported as a share of anything.
CURRENT_PROGRESS_LIMIT = 40

#: The entry the page quotes as "next attempt". Named here rather than in the view so
#: the registry, the beat table and this report are read through one constant.
CATCH_UP_BEAT_ENTRY = 'catch-up-missed-series-hourly'


def current_pass(*, as_of=None, series=None, refresh=False):
    """The pass in flight right now, as evidence -- never as a completion ratio.

    ``CatchUpRun`` is post-hoc evidence: ``_record`` stamps ``finished_at`` at
    construction and saves the row only after the series is repaired, so no row is
    ever in flight. What the page can honestly show is the tail of rows the current
    holder has already written, the registry position the pass has reached, and the
    budget it is allowed to spend -- which is why this payload has no percentage, no
    task id and no time remaining (see ``CatchUpRunViewSet.current``).

    Cached for ``CATCHUP_CURRENT_CACHE_SECONDS`` (10 s) after the shape of
    ``freshness_report``: an injected ``as_of`` or a narrowed ``series`` is never
    cached, because a report built for a simulated clock or part of the registry must
    not be served to a page asking about all of the present. ``refresh=True`` bypasses
    the cache read but still writes, so a caller forcing a fresh look leaves the next
    page load the same answer. A TTL of 0 disables the cache entirely.

    The repair lock is read inside this function so the returned mapping is complete
    for a non-HTTP caller, but the view re-reads it and overlays the live value: a
    cached holder could otherwise claim a pass is running after it finished.
    """
    injected = as_of is not None
    now = as_of or timezone.now()
    cacheable = not injected and not series
    if cacheable and not refresh:
        cached_payload = cache.get(CURRENT_CACHE_KEY)
        if isinstance(cached_payload, dict):
            return {**cached_payload}
    payload = _build_current_pass(now, series)
    if cacheable:
        ttl = _current_cache_seconds()
        if ttl > 0:
            cache.set(CURRENT_CACHE_KEY, payload, ttl)
    return payload


def _current_cache_seconds():
    return max(int(getattr(settings, 'CATCHUP_CURRENT_CACHE_SECONDS',
                           DEFAULT_CURRENT_CACHE_SECONDS) or 0), 0)


def _build_current_pass(now, series):
    holder = cache.get(LOCK_KEY)
    progress = _current_progress(holder, now, series)
    sequence = [descriptor.name for descriptor in registry.ordered()]
    current = None
    if progress:
        reached = progress[0]
        current = {
            'series': reached['series'],
            'priority': reached['priority'],
            'sequence': sequence,
        }
    return {
        'in_flight': bool(holder),
        'lock_holder': holder,
        'progress': progress,
        'current_series': current,
        'budget': {
            'max_calls': int(settings.CATCHUP_MAX_CALLS_PER_RUN),
            'max_seconds': int(settings.CATCHUP_MAX_SECONDS_PER_RUN),
            'lock_seconds': int(settings.CATCHUP_LOCK_SECONDS),
        },
        'next_beat_fire': _next_beat_fire(now),
        'generated_at': now.isoformat(timespec='seconds'),
    }


def _current_progress(holder, now, series):
    """The rows the current holder has written recently, newest first.

    Filtered by ``triggered_by`` rather than by time alone so an unrelated manual pass
    that overlapped the window cannot appear under a beat holder. Ordered by
    ``finished_at`` because the pass repairs series in ``started_at`` order but
    finishes them in dependency order, and "reached X" means the last series whose row
    was written. Idle means idle: with no holder there is no current pass, and the
    finished one it followed is the run history's business.
    """
    if not holder:
        return []
    rows = CatchUpRun.objects.filter(
        triggered_by=holder,
        finished_at__gt=now - timedelta(seconds=CURRENT_EVIDENCE_SECONDS),
    ).order_by('-finished_at')
    if series:
        rows = rows.filter(series__in=set(series))
    progress = []
    for row in rows[:CURRENT_PROGRESS_LIMIT]:
        descriptor = registry.BY_NAME.get(row.series)
        progress.append({
            'series': row.series,
            'priority': None if descriptor is None else descriptor.priority,
            'outcome': row.outcome,
            'units_done': row.units_done,
            'units_remaining': row.units_remaining,
            'estimated_calls': row.estimated_calls,
            'finished_at': None if row.finished_at is None else row.finished_at.isoformat(),
        })
    return progress


def _next_beat_fire(now):
    """When beat will next offer the catch-up entry, or ``None`` when it will not.

    ``is_due(...).next`` is seconds from *now* once the entry is overdue and the exact
    remaining delta otherwise, so adding it to ``now`` is the documented way to place
    the next check without re-implementing the crontab. ``None`` -- never a made-up
    time -- when the row is missing, disabled, has never run, or its schedule refuses
    the question: a page that invented a time would be reporting a promise to a reader
    who cannot verify it.
    """
    from django_celery_beat.models import PeriodicTask

    task = PeriodicTask.objects.filter(name=CATCH_UP_BEAT_ENTRY, enabled=True).first()
    if task is None or task.last_run_at is None:
        return None
    try:
        seconds = float(task.schedule.is_due(task.last_run_at).next)
    except Exception:  # noqa: BLE001 - an unreadable schedule is unknown, not a guess
        return None
    return (now + timedelta(seconds=max(seconds, 0))).isoformat()


def _survey(as_of, series):
    ctx = CatchUpContext(
        as_of=as_of, open_dates=(), window_start=calendar_scan_start(as_of),
        dry_run=True, trigger=SURVEY_TRIGGER,
    )
    memo = {}
    survey = []
    calendar = registry.BY_NAME[registry.CALENDAR_SERIES]
    calendar_incomplete = False
    if _selected(calendar, series):
        gap, error = _probe(calendar, ctx, memo)
        if error is not None:
            # An unanswerable calendar is as unverified as an incomplete one: the
            # downstream verdicts scan dates this function could not confirm.
            calendar_incomplete = True
            survey.append(_failed_survey_entry(calendar, error))
        else:
            # The flag must describe the same gap the calendar's own entry is built
            # from -- the narrowed one. A raw hole consisting only of the still
            # trading ``as_of`` renders that entry as NO_GAP ("the nightly sync owns
            # it"); deriving the flag from the raw gap would keep prefixing every
            # downstream row "calendar incomplete", contradicting the row above it.
            narrowed = _without_unclosed_session(gap, ctx)
            calendar_incomplete = not narrowed.is_empty
            survey.append(_survey_entry(calendar, ctx, gap, narrowed))
    ctx = _with_open_dates(ctx)
    if not ctx.open_dates:
        logger.warning('no open trading dates up to %s; downstream verdicts cannot '
                       'see any session', as_of)
    for descriptor in registry.ordered(series):
        if descriptor.name == registry.CALENDAR_SERIES:
            continue
        gap, error = _probe(descriptor, ctx, memo)
        entry = (_failed_survey_entry(descriptor, error) if error is not None
                 else _survey_entry(descriptor, ctx, gap))
        if calendar_incomplete:
            entry['detail'] = f'{CALENDAR_INCOMPLETE_PREFIX}{entry["detail"]}'
        survey.append(entry)
    return survey


def _probe(descriptor, ctx, memo):
    """The detector's verdict, or ``(None, exc)`` when it raised.

    One series must not take the survey down with it: the page exists to show which
    series are repairable, and a probe whose prerequisites are missing (e.g. PIT
    membership history on a fresh database) is exactly one of the answers it should
    render. ``BaseException`` is deliberately not caught -- an interrupt is an
    operator action, not a verdict, and swallowing it would keep the survey running
    through a shutdown.
    """
    try:
        return _detect(descriptor, ctx, memo), None
    except Exception as exc:  # noqa: BLE001 - one verdict, not the whole survey
        logger.warning('Catch-up survey probe for %s failed: %s', descriptor.name, exc)
        return None, exc


def _survey_entry(descriptor, ctx, gap, narrowed=None):
    """One JSON-ready verdict, narrowed to what is actually due.

    ``outcome`` speaks the ``CatchUpRun.Outcome`` vocabulary so the page reuses
    one badge set; PARTIAL is what a repair aimed at this gap would return, since
    a survey never claims work it did not do. ``_without_unclosed_session`` is
    what keeps a still-trading session out of the count: between 08:00 and 15:00
    Beijing every detector reports today as missing, and reporting that as a hole
    would make the page red for seven hours a day on healthy data. Callers that
    already narrowed the gap (the calendar, which also derives the
    ``calendar_incomplete`` flag from the narrowed form) pass it in so the entry
    and the flag cannot disagree.
    """
    if narrowed is None:
        narrowed = _without_unclosed_session(gap, ctx)
    if narrowed.is_empty:
        outcome = CatchUpRun.Outcome.NO_GAP
        units_remaining = 0
        estimated_calls = 0
        detail = narrowed.detail or 'complete'
        if not gap.is_empty:
            detail = f'{ctx.as_of} has not closed trading; the nightly sync owns it'
    else:
        outcome = CatchUpRun.Outcome.PARTIAL
        units_remaining = narrowed.unit_count
        estimated_calls = narrowed.estimated_calls
        detail = narrowed.detail
    gap_start, gap_end = narrowed.span
    return {
        'series': descriptor.name,
        'priority': descriptor.priority,
        'layer': descriptor.layer,
        'depends_on': list(descriptor.depends_on),
        'outcome': outcome,
        'gap_start': gap_start,
        'gap_end': gap_end,
        'units_remaining': units_remaining,
        'estimated_calls': estimated_calls,
        'detail': detail,
    }


def _failed_survey_entry(descriptor, exc):
    """The entry for a detector that raised: unknown, not healthy and not a gap.

    ``units_remaining`` is ``None`` rather than zero because the probe could not
    count anything; a page that rendered 0 would be claiming completeness from an
    exception. ``estimated_calls`` stays 0: a failed probe costs no provider calls.
    """
    return {
        'series': descriptor.name,
        'priority': descriptor.priority,
        'layer': descriptor.layer,
        'depends_on': list(descriptor.depends_on),
        'outcome': SURVEY_PROBE_FAILED,
        'gap_start': None,
        'gap_end': None,
        'units_remaining': None,
        'estimated_calls': 0,
        'detail': f'{type(exc).__name__}: {exc}'[:ERROR_DETAIL_LIMIT],
    }


def _with_open_dates(ctx):
    lookback = int(getattr(settings, 'CATCHUP_LOOKBACK_TRADING_DAYS', 60))
    dates = tuple(open_trading_dates(ctx.as_of, lookback, ctx.exchange_code))
    window_start = dates[0] if dates else calendar_scan_start(ctx.as_of)
    return replace(ctx, open_dates=dates, window_start=window_start)


def _detect(descriptor, ctx, memo):
    if descriptor.name not in memo:
        memo[descriptor.name] = descriptor.detector(ctx)
    return memo[descriptor.name]


def _blocking_upstream(descriptor, ctx, memo):
    """Upstream series that still have a gap after their own repair attempt."""
    blocked = []
    for name in descriptor.depends_on:
        upstream = registry.BY_NAME.get(name)
        if upstream is None:
            continue
        gap = _detect(upstream, ctx, memo)
        if gap is not None and not gap.is_empty:
            blocked.append(name)
    return blocked


def _series_budget(descriptor, budget):
    """``budget`` capped to the descriptor's per-series ceiling, when it has one."""
    if descriptor.max_calls_per_run is None:
        return budget
    return _SeriesBudget(budget, descriptor.max_calls_per_run)


def _without_unclosed_session(gap, ctx):
    """Drop the still-trading session from a gap, keeping any genuine hole behind it.

    ``ctx.as_of`` comes from ``session_today()``, which names the in-progress
    session from 08:00 Beijing until it closes at 15:00. Detectors report that date
    as missing because no daily bar can exist for it yet -- correctly, as a matter
    of row presence, but it is not a hole an outage left. Repairing it spends
    TuShare quota on a guaranteed miss and writes a permanent FAILED / PROVIDER_GAP
    evidence row every hour, for a hole the 00:10 nightly sync fills by itself.

    Narrowing rather than skipping the whole series matters: a real multi-day hole
    with today appended must still repair the real days.
    """
    if session_has_closed(ctx.as_of):
        return gap
    if gap.kind == KIND_RANGE:
        if gap.window_end != ctx.as_of:
            return gap
        prior = [day for day in ctx.open_dates if day < ctx.as_of]
        end = prior[-1] if prior else None
        start = gap.window_start
        if end is None or (start is not None and start > end):
            return replace(gap, window_start=None, window_end=None)
        return replace(gap, window_end=end)
    kept = tuple(day for day in gap.missing_dates if day != ctx.as_of)
    if len(kept) == len(gap.missing_dates):
        return gap
    return replace(gap, missing_dates=kept)


def _repair_series(descriptor, ctx, budget, memo):
    gap = _detect(descriptor, ctx, memo)
    if gap.is_empty:
        return _record(descriptor, ctx, gap, memo, RepairResult(
            units_done=0, units_remaining=0, estimated_calls_spent=0,
            outcome=CatchUpRun.Outcome.NO_GAP, detail=gap.detail or 'complete'))
    if ctx.dry_run:
        return _record(descriptor, ctx, gap, memo, RepairResult(
            units_done=0, units_remaining=gap.unit_count, estimated_calls_spent=0,
            outcome=CatchUpRun.Outcome.SKIPPED, detail=f'dry run: {gap.detail}'))
    narrowed = _without_unclosed_session(gap, ctx)
    if narrowed.is_empty:
        # SKIPPED, not NO_GAP: the data is not complete, it is not due yet. SKIPPED
        # is in DEDUPED_OUTCOMES, so the hourly tick leaves no permanent evidence row.
        # Dependents gate on the memo, so it must carry the narrowed form; the record
        # keeps the raw gap, because the evidence row reports the true window.
        memo[descriptor.name] = narrowed
        return _record(descriptor, ctx, gap, memo, RepairResult(
            units_done=0, units_remaining=0, estimated_calls_spent=0,
            outcome=CatchUpRun.Outcome.SKIPPED,
            detail=f'{ctx.as_of} has not closed trading; the nightly sync owns it'))
    if narrowed is not gap:
        memo[descriptor.name] = narrowed
        gap = narrowed
    try:
        result = descriptor.repair(ctx, gap, _series_budget(descriptor, budget))
    except SoftTimeLimitExceeded:
        raise _StopCatchUp(_record(descriptor, ctx, gap, memo, RepairResult(
            units_done=0, units_remaining=gap.unit_count, estimated_calls_spent=0,
            outcome=CatchUpRun.Outcome.PARTIAL,
            detail='soft time limit; next run continues')))
    except Exception as exc:
        # Being throttled and then continuing to spend quota is precisely how a
        # backfill ends up half-written and mistaken for a provider blackout.
        throttled = is_throttle_error(exc)
        row = _record(descriptor, ctx, gap, memo, RepairResult(
            units_done=0, units_remaining=gap.unit_count, estimated_calls_spent=0,
            outcome=CatchUpRun.Outcome.FAILED,
            cause=CatchUpRun.Cause.THROTTLED if throttled else '',
            detail=f'{type(exc).__name__}: {exc}'[:ERROR_DETAIL_LIMIT]))
        if throttled:
            raise _StopCatchUp(row)
        return row
    # The gap this detector found is now stale -- the repair acted on it. Drop it so
    # a downstream dependency check re-detects against the repaired data instead of
    # blocking on a hole that was just filled.
    memo.pop(descriptor.name, None)
    return _record(descriptor, ctx, gap, memo, result)


def _record(descriptor, ctx, gap, memo, result):
    """Persist one ``CatchUpRun``, deduping the outcomes that mean "nothing happened".

    An hourly tick across seventeen series would otherwise write hundreds of
    identical NO_GAP rows a day. Everything that is evidence -- OK, PARTIAL,
    BLOCKED_UPSTREAM, FAILED -- always inserts.
    """
    gap_start, gap_end = gap.span if gap is not None else (None, None)
    row = CatchUpRun(
        series=descriptor.name,
        triggered_by=ctx.trigger,
        outcome=result.outcome,
        cause=result.cause or classify_cause(
            descriptor.beat_task_name, ctx.as_of, 1, gap),
        gap_start=gap_start,
        gap_end=gap_end,
        repaired_dates=[day.isoformat() for day in result.repaired_dates],
        units_done=result.units_done,
        units_remaining=result.units_remaining,
        estimated_calls=result.estimated_calls_spent,
        detail=result.detail,
        finished_at=timezone.now(),
    )
    if not ctx.dry_run and not _already_recorded_today(row):
        row.save()
    memo[('__row__', descriptor.name)] = row
    return row


def _already_recorded_today(row):
    if row.outcome not in CatchUpRun.DEDUPED_OUTCOMES:
        return False
    return CatchUpRun.objects.filter(
        series=row.series,
        outcome=row.outcome,
        started_at__date=timezone.localdate(),
    ).exists()
