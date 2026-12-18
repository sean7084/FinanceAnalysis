"""Coverage of the sealed forward window: which open sessions have a signal row.

The sealed window (``FORWARD_WINDOW_START``) is the only honest out-of-sample evidence the
ETF rotation book has. Its rows are produced by a beat task, and nothing in the system
noticed that 18 of the first 40 open sessions carried no signal at all -- so the loss was
silent and (because ``settle_beat_watermarks`` advances ``last_run_at``) the beat-outage
evidence was erased as well.

This module is the missing measurement. It is deliberately **not** a catch-up repair: the
single-unit detector in ``apps.catchup.detectors.detect_etf_signal_gap`` is right that
replaying missed sessions would "write a trade history that never happened". Here a
backfilled row is recorded but never counted as covered -- it says what the strategy *would*
have said, not what it decided.

``dispatch_coverage_alert`` reuses the asset-less alert plumbing of
``live_track.dispatch_drift_alert`` (``AlertRule(asset=None)`` + ``AlertEvent`` +
``send_alert_notifications``). The price loop skips this event: the rule's ``indicator_type``
is not a freshness domain, so ``analytics.tasks._freshness_domain`` returns ``None`` and the
loop ``continue``s.
"""

from __future__ import annotations

from datetime import date

from django.utils import timezone

from apps.etf_rotation.models import ETFRotationSignal, ETFRotationSignalRun
from apps.markets.models import ExchangeTradingCalendar

#: The rule is evaluated by the out-of-band watchdog (``scripts/beat_watchdog.py``) rather
#: than by a beat entry. A beat-scheduled alert could not fire in the one situation it
#: exists for: django-celery-beat's schedule lives in the database and a dead beat or a
#: wedged pool has no worker to run the alert.
COVERAGE_INDICATOR_TYPE = 'etf_signal_coverage'
COVERAGE_RULE_NAME = 'ETF rotation signal session coverage'


def forward_window_start() -> date:
    """The sealed window's first day, from its single existing definition."""
    from apps.etf_rotation.management.commands.report_etf_rotation_live_track import (
        FORWARD_WINDOW_START,
    )
    return FORWARD_WINDOW_START


def open_sessions(window_start: date, as_of: date) -> list[date]:
    """Every open session in ``[window_start, as_of]``, deduplicated across exchanges."""
    return sorted(set(
        ExchangeTradingCalendar.objects.filter(
            trade_date__gte=window_start, trade_date__lte=as_of, is_open=True,
        ).values_list('trade_date', flat=True)
    ))


def signal_session_coverage(as_of: date | None = None,
                            window_start: date | None = None) -> dict:
    """Coverage of the sealed window up to ``as_of``.

    ``as_of=None`` is the default the alert uses: today's session is excluded because its
    signal is written at 03:45 CST the *next* morning, so counting today would page every
    afternoon until the next-day job runs. An explicit ``as_of`` is honoured verbatim --
    a replay or a test wants exactly what it asked for.
    """
    today = timezone.localdate()
    explicit = as_of is not None
    as_of = as_of or today
    window_start = window_start or forward_window_start()

    sessions = open_sessions(window_start, as_of)
    if not explicit:
        sessions = [day for day in sessions if day < today]
        if sessions:
            as_of = sessions[-1]

    rows = ETFRotationSignal.objects.filter(
        date__gte=window_start, date__lte=as_of,
    ).exclude(
        signal_type=ETFRotationSignal.SignalType.SHADOW,
    ).values_list('date', 'backfilled')

    covered: set[date] = set()
    backfilled: set[date] = set()
    for day, is_backfilled in rows:
        if is_backfilled:
            backfilled.add(day)
        else:
            covered.add(day)

    missing = [day for day in sessions if day not in covered]

    # The forward-leg clock restarts at the first day after which *every* open session is
    # covered -- walking back from as_of until the first uncovered session.
    contiguous_start = None
    for day in reversed(sessions):
        if day in covered:
            contiguous_start = day
        else:
            break

    runs = {}
    for outcome in ETFRotationSignalRun.objects.filter(
        created_at__date__gte=window_start,
    ).values_list('outcome', flat=True):
        runs[outcome] = runs.get(outcome, 0) + 1

    return {
        'window_start': window_start,
        'as_of': as_of,
        'expected': len(sessions),
        'covered': len(covered & set(sessions)),
        'missing': missing,
        'backfilled': sorted(backfilled & set(sessions)),
        'first_contiguous_covered': contiguous_start,
        'coverage_ratio': (len(covered & set(sessions)) / len(sessions)) if sessions else None,
        'runs_by_outcome': runs,
    }


def dispatch_coverage_alert(coverage: dict) -> int | None:
    """Write one ``DATA_STALE`` alert event when the sealed window has a hole.

    Returns the event id, or ``None`` when every session is covered.
    """
    missing = coverage.get('missing') or []
    if not missing:
        return None
    from decimal import Decimal

    from apps.analytics.models import AlertEvent, AlertRule
    from apps.analytics.tasks import alert_notification_channels, send_alert_notifications

    rule = AlertRule.objects.filter(
        condition_type=AlertRule.ConditionType.DATA_STALE,
        indicator_type=COVERAGE_INDICATOR_TYPE,
    ).first()
    if rule is None:
        rule = AlertRule.objects.create(
            asset=None,
            name=COVERAGE_RULE_NAME,
            condition_type=AlertRule.ConditionType.DATA_STALE,
            indicator_type=COVERAGE_INDICATOR_TYPE,
            threshold=Decimal('0'),
            channels=alert_notification_channels(),
            cooldown_minutes=60,
            is_active=True,
        )
    lines = ', '.join(day.isoformat() for day in missing[:10])
    if len(missing) > 10:
        lines += f', ... (+{len(missing) - 10} more)'
    message = (
        f'The sealed ETF rotation window has {len(missing)} uncovered session(s) up to '
        f'{coverage["as_of"].isoformat()}: {lines}. The forward-leg clock restarts at '
        f'{coverage["first_contiguous_covered"]}.'
    )
    event = AlertEvent.objects.create(
        alert_rule=rule,
        asset=None,
        trigger_value=len(missing),
        message=message,
        metadata={
            'condition_type': AlertRule.ConditionType.DATA_STALE,
            'indicator_type': COVERAGE_INDICATOR_TYPE,
            'as_of': coverage['as_of'].isoformat(),
            'window_start': coverage['window_start'].isoformat(),
            'missing': [day.isoformat() for day in missing],
            'first_contiguous_covered': (
                coverage['first_contiguous_covered'].isoformat()
                if coverage['first_contiguous_covered'] else None
            ),
        },
    )
    rule.last_triggered_at = event.created_at
    rule.save(update_fields=['last_triggered_at'])
    send_alert_notifications.delay(event.id)
    return event.pk
