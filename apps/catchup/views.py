"""HTTP surface for the backfill page: the audit trail, the live survey, the trigger.

Nothing in this project authenticates a caller -- ``DEFAULT_AUTHENTICATION_CLASSES``
is empty and every viewset allows any request. On the read side that is the same
exposure as the rest of the API, but ``POST catchup/runs/trigger/`` spends real
TuShare quota, so it carries three guardrails: a server-side clamp of the per-run
budget (an anonymous body can shrink a pass, never enlarge it), a 409 while a pass
is already in flight, and a scoped throttle of six passes per hour.

The residual risk, in plain words: **with no authentication anywhere in this app,
anyone who can reach the port can spend up to six runs x the per-run call budget
(``CATCHUP_MAX_CALLS_PER_RUN``, 200 by default) of TuShare quota per hour.** The
real fix is API authentication, which is a separate decision for the whole
project; these guardrails only bound the damage a missing one can do.
"""

from collections.abc import Mapping

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from . import registry, service
from .models import CatchUpRun
from .serializers import CatchUpRunSerializer
from .tasks import catch_up_missed_runs

# Must match a key in ``REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']``; the rate lives
# in settings so the operational knob is not buried in a view.
THROTTLE_SCOPE = 'catchup-trigger'


def _clamped_budget(payload, field, ceiling):
    """One budget figure from the request body, clamped into ``[1, ceiling]``.

    The ceiling is the settings value, never the request: a body may ask for a
    shorter or smaller pass (an operator in a hurry), but enlarging one from an
    unauthenticated POST would let the endpoint amplify provider spend.
    ``OverflowError`` is caught alongside the obvious pair because a JSON body of
    ``1e999`` parses to ``float('inf')`` and ``int(inf)`` raises it -- an
    uncaught exception here would 500 an unauthenticated endpoint.
    """
    raw = payload.get(field)
    if raw in (None, ''):
        return int(ceiling), None
    try:
        value = int(raw)
    except (OverflowError, TypeError, ValueError):
        return None, f'{field} must be an integer'
    return min(max(value, 1), int(ceiling)), None


class CatchUpRunViewSet(viewsets.ReadOnlyModelViewSet):
    """What past passes found and did. Evidence, so the surface is read-only.

    The filters mirror the admin's ``list_filter`` rather than inventing a second
    vocabulary, and ``CatchUpRun.Meta.ordering`` supplies newest-first so the
    first row of the history table is the last thing that happened.
    """

    queryset = CatchUpRun.objects.all()
    serializer_class = CatchUpRunSerializer
    filterset_fields = ['series', 'outcome', 'triggered_by']
    # A class attribute rather than an action-only one: DRF's router rejects an
    # action kwarg that is not already an attribute of the viewset, and the
    # trigger action below is the only route that overrides it.
    throttle_scope = None

    @action(detail=False, methods=['get'], url_path='gaps')
    def gaps(self, request):
        """Every series' current verdict, plus the holder of the repair lock.

        Each entry in ``domains`` carries exactly ten keys: ``series``,
        ``priority``, ``layer``, ``depends_on``, ``outcome``, ``gap_start``,
        ``gap_end``, ``units_remaining``, ``estimated_calls`` and ``detail``.
        ``outcome`` is ``NO_GAP``, ``PARTIAL``, or ``PROBE_FAILED`` -- the last
        with ``units_remaining`` ``null`` -- when that series' detector raised and
        the entry reports the error instead of a verdict.

        ``as_of`` and ``generated_at`` are the survey payload's own stamps, served
        from whatever payload the cache holds: they describe when the verdicts
        were computed, not when this request was answered. ``cached`` says whether
        this response reused a memoised payload, and ``served_at`` is this
        request's own instant, the only request-time clock in the body.

        ``lock_holder`` is read here on every request, after ``survey_gaps``
        returns and outside the payload it memoises: a cached holder would let the
        page claim a pass is running after it finished, while a holder read before
        a slow cache-miss survey would miss a pass that started during it. It is
        read, never probed by taking and releasing the lock: an acquire/release
        pair would briefly block the hourly beat, and a survey that skipped while
        a pass ran would be answering "no gaps" by omission.
        """
        survey = service.survey_gaps()
        holder = cache.get(service.LOCK_KEY)
        return Response({
            'as_of': survey['as_of'].isoformat(),
            'generated_at': survey['generated_at'].isoformat(timespec='seconds'),
            'served_at': timezone.now().isoformat(timespec='seconds'),
            'cached': survey['cached'],
            'lock_holder': holder,
            'domains': survey['domains'],
        })

    @action(detail=False, methods=['get'], url_path='current')
    def current(self, request):
        """The pass in flight, its evidence so far, and the registry walk it implies.

        Deliberately a separate action rather than more keys on ``gaps/``: ``gaps/`` is
        memoised for 60 s while ``lock_holder`` is read live on every request, and
        mixing a live field into a cached payload re-creates exactly the split that
        comment warns about. This action has its own 10 s cache for the evidence rows
        and overlays the lock the same way ``gaps/`` does.

        Three things a reader will look for and this payload refuses to invent:

        * **time remaining** -- the deadline is ``time.monotonic() + max_seconds``
          inside the process. The lock TTL is not a countdown: ``Budget.spend``
          re-arms it on every provider call, so a pass 25 minutes in still reports
          roughly ``CATCHUP_LOCK_SECONDS`` of life left.
        * **task id and percentage** -- ``CELERY_TASK_IGNORE_RESULT`` is on, and the
          cold-start pass is not a Celery task at all (it runs under ``setsid``), so
          neither ``AsyncResult`` nor ``inspect`` can name or measure it.
        * **a completion ratio** -- ``progress`` is the tail of evidence rows the
          holder has already written, not a fraction of the work: the same series can
          appear once per pass inside the evidence window.
        """
        payload = service.current_pass()
        holder = cache.get(service.LOCK_KEY)
        return Response({**payload, 'in_flight': bool(holder), 'lock_holder': holder})

    @action(detail=False, methods=['post'], url_path='trigger',
            throttle_classes=[ScopedRateThrottle],
            throttle_scope=THROTTLE_SCOPE)
    def trigger(self, request):
        """Queue one bounded repair pass, or say honestly why it did not start.

        A 409 is not a failure to enqueue twice -- the worker-side ``cache.add``
        in ``run_catch_up`` remains the real mutual exclusion. It is the honest
        answer to a caller who asked while a pass was running, and the body names
        the holder so the page can explain which pass is ahead of it.

        A body that is not a JSON object (a list, a bare string, ``null``) is a
        400 rather than a silent default: the request was not the shape this
        endpoint documents, and answering 202 to it would report that a pass was
        queued with budgets the caller never supplied.
        """
        payload = request.data
        if not isinstance(payload, Mapping):
            return Response(
                {'detail': 'request body must be a JSON object'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        max_calls, error = _clamped_budget(
            payload, 'max_calls', settings.CATCHUP_MAX_CALLS_PER_RUN)
        if error is None:
            max_seconds, error = _clamped_budget(
                payload, 'max_seconds', settings.CATCHUP_MAX_SECONDS_PER_RUN)
        if error is not None:
            return Response({'detail': error}, status=status.HTTP_400_BAD_REQUEST)

        holder = cache.get(service.LOCK_KEY)
        if holder:
            return Response(
                {
                    'detail': 'a catch-up pass is already in flight',
                    'lock_holder': holder,
                },
                status=status.HTTP_409_CONFLICT,
            )

        result = catch_up_missed_runs.delay(
            max_calls=max_calls, max_seconds=max_seconds,
            trigger=CatchUpRun.Trigger.API,
        )
        return Response(
            {
                'task_id': getattr(result, 'id', None),
                'max_calls': max_calls,
                'max_seconds': max_seconds,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class CatchUpSeriesViewSet(viewsets.ViewSet):
    """The registry as data: what this system can detect and how it is repaired.

    Not a model viewset -- there is no table behind it -- so the router needs an
    explicit basename, exactly like ``SystemInfoViewSet``. ``max_calls_per_run``
    is read with ``getattr`` because a descriptor may or may not cap its own
    share of the run budget; the key is always present so the page can render a
    stable table.
    """

    def list(self, request):
        return Response([
            {
                'name': descriptor.name,
                'priority': descriptor.priority,
                'layer': descriptor.layer,
                'depends_on': list(descriptor.depends_on),
                'cost_shape': descriptor.cost_shape,
                'calls_per_unit': descriptor.calls_per_unit,
                'detector_class': descriptor.detector_class,
                'beat_task_name': descriptor.beat_task_name,
                'max_calls_per_run': getattr(descriptor, 'max_calls_per_run', None),
            }
            for descriptor in registry.ordered()
        ])
