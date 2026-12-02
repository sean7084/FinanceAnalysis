"""When, exactly, the next 48 hours of beat entries will fire.

The live schedule is the ``PeriodicTask`` table, not ``settings.CELERY_BEAT_SCHEDULE``:
``CELERY_BEAT_SCHEDULER`` is ``DatabaseScheduler`` and the settings dict is only the
seed a fresh install or a data migration copies in. A forecast built from settings
would describe a schedule beat may not be running, so every row here comes from the
database and carries the row's own crontab timezone.

The enumeration -- every minute of the window read as wall-clock fields in the
entry's own zone, then matched against the parsed crontab -- began life inside
``apps/core/tests_beat_schedule.py``, where it proves the Asia/Shanghai rewrite kept
every firing instant. It lives here so that test imports the code that ships instead
of validating a copy that can drift from it. ``crontab.remaining_estimate`` is still
unusable for this: it measures from the real wall clock, so it cannot describe an
arbitrary future window, and mixing the two reference frames reports a drift that
does not exist.

One row per entry, never one per occurrence. In 48 hours
``check-alert-rules-every-5-min`` alone fires 576 times and the two hourly entries 48
each -- 672 of roughly 705 instants -- so a page listing every occurrence would bury
the eighteen entries that actually matter under one poll.
"""

from datetime import timedelta

from celery.schedules import crontab
from django.utils import timezone

DEFAULT_WINDOW_HOURS = 48
#: How many instants one row may carry. The count column is the folded truth; the list
#: is there so a user can see *when* a high-frequency entry lands, not to be complete.
DEFAULT_OCCURRENCE_LIMIT = 20

#: One window per (start minute, length), holding the instants and a per-zone cache of
#: their wall-clock readings. Nineteen entries x 2880 minutes is ~55k set-membership
#: tests per request, so the wall-clock tuples are built once per zone rather than once
#: per entry; keying on the start minute lets a long-lived worker advance the window
#: instead of pinning it to the minute of first use.
_WINDOW_CACHE = {}
_WINDOW_CACHE_LIMIT = 8


def _wall_clock_keys(instants, zone):
    """``(month, day, dow, hour, minute)`` for every instant read in ``zone``.

    Celery numbers Sunday as 0, hence ``isoweekday() % 7``. The tuples are what a
    parsed crontab is tested against, which is why they are precomputed: parsing is
    cheap, but seventeen thousand ``astimezone`` calls per entry are not.
    """
    return [
        (wall.month, wall.day, wall.isoweekday() % 7, wall.hour, wall.minute)
        for wall in (instant.astimezone(zone) for instant in instants)
    ]


def _matching_minutes(parsed, wall_clock_keys):
    """Window offsets at which ``parsed`` selects the wall-clock reading.

    A crontab decides by testing each calendar field against the wall-clock reading
    of a candidate minute in its own timezone, so the set of matching minutes *is*
    the schedule. Comparing those sets is exact.
    """
    return [
        index for index, (month, day, dow, hour, minute) in enumerate(wall_clock_keys)
        if month in parsed.month_of_year and day in parsed.day_of_month
        and dow in parsed.day_of_week and hour in parsed.hour and minute in parsed.minute
    ]


def _window(now, hours):
    """The cached ``(instants, keys_by_zone)`` pair for a window starting after ``now``.

    The window starts at the next whole minute: an instant in the current partial
    minute may already have fired, and a page that lists it as "next" is off by up to
    a minute in the one direction a forecast must never be wrong.
    """
    start = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    key = (start, int(hours))
    window = _WINDOW_CACHE.get(key)
    if window is None:
        if len(_WINDOW_CACHE) >= _WINDOW_CACHE_LIMIT:
            # One entry per start minute; an unbounded dict would grow for the life of
            # the process even though only the newest window is ever asked for.
            _WINDOW_CACHE.clear()
        instants = tuple(start + timedelta(minutes=offset) for offset in range(int(hours) * 60))
        window = (instants, {})
        _WINDOW_CACHE[key] = window
    return window


def _keys_for(window, zone):
    instants, keys_by_zone = window
    if zone not in keys_by_zone:
        keys_by_zone[zone] = _wall_clock_keys(instants, zone)
    return keys_by_zone[zone]


def _schedule_zone(schedule):
    """The zone a crontab's wall clock is read in.

    ``CrontabSchedule.schedule`` returns a ``TzAwareCrontab`` carrying the row's
    stored timezone, which is the only place the real firing clock is recorded. A
    schedule with no zone of its own (interval, solar) is read in the project's
    timezone, which is the same clock ``CELERY_TIMEZONE`` runs beat on.
    """
    return getattr(schedule, 'tz', None) or timezone.get_current_timezone()


def _fallback_next_fire(schedule, last_run_at, now):
    """``schedule.is_due(...).next`` seconds from ``now``, for schedules this module
    cannot enumerate.

    ``is_due`` returns the seconds until the next check, not the exact firing instant
    for every schedule type, so the value is an estimate. It is still the honest
    answer for an interval or clocked row, which has no calendar to enumerate, and it
    is better than a blank cell that reads as "never again".
    """
    if schedule is None or last_run_at is None:
        return None
    try:
        seconds = float(schedule.is_due(last_run_at).next)
    except Exception:  # noqa: BLE001 - one unschedulable row must not blank the page
        return None
    return (now + timedelta(seconds=max(seconds, 0))).isoformat()


def _entry(task, window, occurrence_limit, now):
    """One forecast row: the folded occurrence count plus a capped instant list."""
    try:
        schedule = task.schedule
        # The compact schedule caption ("*/5 * * * * (m/h/d/dM/MY) Asia/Shanghai")
        # comes from the schedule row; ``str(task.schedule)`` would be the crontab's
        # multi-line repr, which a table cell renders as noise.
        label = str(task.scheduler)
    except AttributeError:
        # A PeriodicTask with no schedule attached: the model exposes no schedule at
        # all, so the row is real but has nothing to predict.
        schedule = None
        label = ''
    zone = _schedule_zone(schedule)
    occurrences = []
    if isinstance(schedule, crontab):
        instants, _keys = window
        occurrences = [
            instants[index].isoformat()
            for index in _matching_minutes(schedule, _keys_for(window, zone))
        ]
    next_fire = occurrences[0] if occurrences else _fallback_next_fire(
        schedule, task.last_run_at, now)
    return {
        'name': task.name,
        'task': task.task,
        'schedule': label,
        'predicted': isinstance(schedule, crontab),
        'never_ran': task.last_run_at is None,
        'last_run_at': None if task.last_run_at is None else task.last_run_at.isoformat(),
        'next_fire': next_fire,
        'occurrence_count': len(occurrences),
        'occurrences': occurrences[:occurrence_limit],
        'occurrences_truncated': len(occurrences) > occurrence_limit,
    }


def beat_forecast(*, now=None, hours=DEFAULT_WINDOW_HOURS,
                  occurrence_limit=DEFAULT_OCCURRENCE_LIMIT):
    """Every enabled ``PeriodicTask`` row, with its next fire and folded occurrences.

    ``now`` is injectable so a test can pin the window; production passes nothing and
    the shared module-level window is reused. Disabled rows are dropped rather than
    shown as "never": beat will not dispatch them either, and a page that lists them
    would promise work the scheduler has been told not to do.

    Rows are ordered by ``next_fire`` with the unforecastable last, so the top of the
    page is what happens next.
    """
    from django_celery_beat.models import PeriodicTask

    now = now or timezone.now()
    window = _window(now, hours)
    instants, _keys = window
    # select_related on all four schedule types: reading ``task.schedule`` and the
    # caption each chase a nullable FK, which without this is two queries per row on
    # an endpoint that must stay a single read.
    tasks = PeriodicTask.objects.filter(enabled=True).select_related(
        'crontab', 'interval', 'solar', 'clocked').order_by('name')
    entries = [_entry(task, window, occurrence_limit, now) for task in tasks]
    entries.sort(key=lambda entry: (
        entry['next_fire'] is None, entry['next_fire'] or '', entry['name']))
    return {
        'window': {
            'start': instants[0].isoformat(),
            'end': (instants[0] + timedelta(minutes=int(hours) * 60)).isoformat(),
            'hours': int(hours),
        },
        'generated_at': now.isoformat(),
        'occurrence_limit': int(occurrence_limit),
        'total_occurrences': sum(entry['occurrence_count'] for entry in entries),
        'entries': entries,
    }
