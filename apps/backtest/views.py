"""Backtest API surface.

``BacktestRunViewSet`` is not read-only. Beyond create/list/retrieve it exposes the
run lifecycle -- pause, resume, restart, delete, rerun -- plus the benchmark
comparison payload, and ``BacktestTradeViewSet`` serves the trade ledger.

Lifecycle transitions are **intent-based**, not immediate. A pause or restart on a
running task records ``pending_control_action`` and revokes the Celery task; the
worker or the next chunk boundary applies the intent. This is why a run can be
``RUNNING`` with a pending action, and why ``task_health`` exists to distinguish a
run that is genuinely executing from one whose worker disappeared.

Creation enqueues asynchronously onto the ``backtest`` queue; a worker consuming
only ``ops`` will accept the run and never execute it.

Note that ``queue_backtest_run`` is defined here and in ``tasks.py``. The two must
stay in sync.
"""

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .comparison import build_backtest_comparison_payload, build_backtest_yearly_returns
from .models import BacktestRun, BacktestTrade
from .serializers import BacktestRunSerializer, BacktestTradeSerializer
from apps.core.task_health import get_backtest_run_task_owner_state
from apps.stock_ledger.replay_config import build_stock_replay_config
from .tasks import reset_backtest_run_for_restart, revoke_backtest_task, run_backtest


def queue_backtest_run(run):
    result = run_backtest.delay(run.id)
    next_task_id = getattr(result, 'id', '') or ''
    run.current_task_id = str(next_task_id) if next_task_id else ''
    run.pending_control_action = BacktestRun.ControlAction.NONE
    run.updated_at = timezone.now()
    run.save(update_fields=['current_task_id', 'pending_control_action', 'updated_at'])
    return result


def _parse_extra_compare_run_ids(query_params):
    raw_values = []
    raw_values.extend(query_params.getlist('extra_compare_run_id'))
    csv_value = query_params.get('extra_compare_run_ids')
    if csv_value:
        raw_values.extend(csv_value.split(','))

    parsed_ids = []
    seen_ids = set()
    for raw_value in raw_values:
        try:
            run_id = int(str(raw_value).strip())
        except (TypeError, ValueError):
            continue
        if run_id <= 0 or run_id in seen_ids:
            continue
        seen_ids.add(run_id)
        parsed_ids.append(run_id)
    return parsed_ids


def _has_stale_task_owner(run):
    return get_backtest_run_task_owner_state(run)['has_stale_task_owner']


# Terminal statuses whose payloads can no longer change, so they are worth caching.
_BACKTEST_CACHEABLE_STATUSES = frozenset({
    BacktestRun.Status.COMPLETED,
    BacktestRun.Status.FAILED,
})


def _backtest_payload_cache_key(run, suffix, extra_compare_run_ids=()):
    """Cache key for a run's derived payload.

    Includes status and ``updated_at`` so any transition or write produces a new
    key rather than serving a stale body. Returns None for non-terminal runs,
    whose trades and curve are still being written.
    """
    if run.status not in _BACKTEST_CACHEABLE_STATUSES:
        return None
    compare_fragment = ','.join(str(run_id) for run_id in sorted(extra_compare_run_ids))
    return f'backtest_{suffix}:{run.id}:{run.status}:{run.updated_at.isoformat()}:{compare_fragment}'


class BacktestRunPagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 100


class BacktestRunViewSet(viewsets.ModelViewSet):
    serializer_class = BacktestRunSerializer
    pagination_class = BacktestRunPagination

    def get_queryset(self):
        qs = BacktestRun.objects.all().order_by('-created_at')
        strategy = self.request.query_params.get('strategy_type')
        status_q = self.request.query_params.get('status')
        if strategy:
            qs = qs.filter(strategy_type=strategy.upper())
        if status_q:
            statuses = [part.strip().upper() for part in status_q.split(',') if part.strip()]
            if len(statuses) == 1:
                qs = qs.filter(status=statuses[0])
            elif statuses:
                qs = qs.filter(status__in=statuses)
        return qs

    def perform_create(self, serializer):
        run = serializer.save()
        transaction.on_commit(lambda: queue_backtest_run(run))

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        response.status_code = status.HTTP_202_ACCEPTED
        return response

    def _queue_existing_run(self, run):
        transaction.on_commit(lambda: queue_backtest_run(run))

    def _restart_run(self, run):
        stale_task_owner = run.status == BacktestRun.Status.RUNNING and _has_stale_task_owner(run)
        revoke_backtest_task(run, terminate=True)

        if run.status == BacktestRun.Status.RUNNING and not stale_task_owner:
            run.pending_control_action = BacktestRun.ControlAction.RESTART
            run.error_message = ''
            run.save(update_fields=['pending_control_action', 'error_message', 'updated_at'])
            return Response(
                {'message': 'Backtest restart requested. It will restart after the current chunk.', 'id': run.id},
                status=status.HTTP_202_ACCEPTED,
            )

        reset_backtest_run_for_restart(run)
        self._queue_existing_run(run)
        if stale_task_owner:
            return Response(
                {'message': 'Backtest restart queued after recovering dead task ownership.', 'id': run.id},
                status=status.HTTP_202_ACCEPTED,
            )
        return Response({'message': 'Backtest restart queued.', 'id': run.id}, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=['post'])
    def rerun(self, request, pk=None):
        run = self.get_object()
        return self._restart_run(run)

    @action(detail=True, methods=['post'])
    def restart(self, request, pk=None):
        run = self.get_object()
        return self._restart_run(run)

    @action(detail=True, methods=['post'])
    def pause(self, request, pk=None):
        run = self.get_object()
        stale_task_owner = run.status == BacktestRun.Status.RUNNING and _has_stale_task_owner(run)
        if run.status not in {BacktestRun.Status.PENDING, BacktestRun.Status.RUNNING}:
            return Response({'message': 'Only pending or running backtests can be paused.'}, status=status.HTTP_400_BAD_REQUEST)

        if run.status == BacktestRun.Status.PENDING or stale_task_owner:
            run.status = BacktestRun.Status.PAUSED
            run.pending_control_action = BacktestRun.ControlAction.NONE
            update_fields = ['status', 'pending_control_action', 'updated_at']
            if stale_task_owner:
                run.current_task_id = ''
                run.completed_at = None
                run.error_message = ''
                update_fields.extend(['current_task_id', 'completed_at', 'error_message'])
            run.save(update_fields=update_fields)
            revoke_backtest_task(run, terminate=False)
            if stale_task_owner:
                return Response(
                    {'message': 'Backtest paused after recovering dead task ownership.', 'id': run.id},
                    status=status.HTTP_202_ACCEPTED,
                )
            return Response({'message': 'Backtest paused.', 'id': run.id}, status=status.HTTP_202_ACCEPTED)

        run.pending_control_action = BacktestRun.ControlAction.PAUSE
        run.save(update_fields=['pending_control_action', 'updated_at'])
        revoke_backtest_task(run, terminate=False)
        return Response(
            {'message': 'Backtest pause requested. It will pause after the current chunk.', 'id': run.id},
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=['post'])
    def resume(self, request, pk=None):
        run = self.get_object()
        if run.status != BacktestRun.Status.PAUSED:
            return Response({'message': 'Only paused backtests can be resumed.'}, status=status.HTTP_400_BAD_REQUEST)

        run.status = BacktestRun.Status.PENDING
        run.pending_control_action = BacktestRun.ControlAction.NONE
        run.error_message = ''
        run.completed_at = None
        run.save(update_fields=['status', 'pending_control_action', 'error_message', 'completed_at', 'updated_at'])
        self._queue_existing_run(run)
        return Response({'message': 'Backtest resume queued.', 'id': run.id}, status=status.HTTP_202_ACCEPTED)

    def destroy(self, request, *args, **kwargs):
        run = self.get_object()
        stale_task_owner = run.status == BacktestRun.Status.RUNNING and _has_stale_task_owner(run)

        if run.status == BacktestRun.Status.RUNNING and not stale_task_owner:
            run.pending_control_action = BacktestRun.ControlAction.DELETE
            run.save(update_fields=['pending_control_action', 'updated_at'])
            revoke_backtest_task(run, terminate=True)
            return Response(
                {'message': 'Backtest removal requested. It will be removed after the current chunk.', 'id': run.id},
                status=status.HTTP_202_ACCEPTED,
            )

        revoke_backtest_task(run, terminate=True)
        self.perform_destroy(run)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['get'])
    def trades(self, request, pk=None):
        run = self.get_object()
        cache_key = _backtest_payload_cache_key(run, 'trades')
        if cache_key is not None:
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached)

        rows = run.trades.select_related('asset').all().order_by('trade_date', 'id')
        # Stays a bare list: fetchBacktestTrades types it as an array, so wrapping
        # it in a paginated envelope would ripple through BacktestWorkbenchPage.
        payload = BacktestTradeSerializer(rows, many=True).data
        if cache_key is not None:
            cache.set(cache_key, payload, settings.BACKTEST_PAYLOAD_CACHE_SECONDS)
        return Response(payload)

    @action(detail=True, methods=['get'])
    def comparison_curve(self, request, pk=None):
        run = self.get_object()
        extra_compare_run_ids = _parse_extra_compare_run_ids(request.query_params)
        cache_key = _backtest_payload_cache_key(run, 'comparison_curve', extra_compare_run_ids)
        if cache_key is not None:
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached)

        payload = build_backtest_comparison_payload(run, extra_compare_run_ids=extra_compare_run_ids)
        if cache_key is not None:
            cache.set(cache_key, payload, settings.BACKTEST_PAYLOAD_CACHE_SECONDS)
        return Response(payload)

    @action(detail=True, methods=['get'])
    def yearly_returns(self, request, pk=None):
        """Calendar-year book vs benchmark returns for the 模拟持仓 YoY table."""
        run = self.get_object()
        cache_key = _backtest_payload_cache_key(run, 'yearly_returns')
        if cache_key is not None:
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached)

        payload = build_backtest_yearly_returns(run)
        if cache_key is not None:
            cache.set(cache_key, payload, settings.BACKTEST_PAYLOAD_CACHE_SECONDS)
        return Response(payload)

    @action(detail=False, methods=['get'])
    def replay_config(self, request):
        """Read-only replay defaults for the 模拟持仓 replay panel."""
        return Response(build_stock_replay_config())


class BacktestTradeViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = BacktestTradeSerializer

    def get_queryset(self):
        qs = BacktestTrade.objects.select_related('asset', 'backtest_run').all().order_by('trade_date', 'id')
        run_id = self.request.query_params.get('backtest_run')
        if run_id and run_id.isdigit():
            qs = qs.filter(backtest_run_id=int(run_id))
        return qs
