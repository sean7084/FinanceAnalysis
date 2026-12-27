from collections.abc import Mapping

from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView  # noqa: F401  (kept for spectacular type hints)

from django.db import transaction

from .models import StockLedgerConfig, StockPosition, StockSelectionSignal
from .serializers import (
    StockLedgerConfigSerializer,
    StockPositionSerializer,
    StockSelectionSignalSerializer,
)


class StockSelectionSignalViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = StockSelectionSignal.objects.all().order_by('-date')
    serializer_class = StockSelectionSignalSerializer

    @action(detail=False, methods=['get'])
    def latest(self, request):
        row = self.get_queryset().first()
        if row is None:
            return Response({'detail': 'No stock selection signal yet.'},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(self.get_serializer(row).data)


class StockPositionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = StockPositionSerializer

    def get_queryset(self):
        qs = StockPosition.objects.select_related('asset').all()
        params = self.request.query_params
        status_q = params.get('status')
        if status_q:
            values = [part.strip().upper() for part in status_q.split(',') if part.strip()]
            if len(values) == 1:
                qs = qs.filter(status=values[0])
            elif values:
                qs = qs.filter(status__in=values)
        symbol = params.get('symbol') or params.get('asset_symbol')
        if symbol:
            qs = qs.filter(asset__symbol=symbol.upper())
        return qs

    @action(detail=False, methods=['get'])
    def equity_curve(self, request):
        """Read-only reconstruction of the live book's daily equity vs benchmark."""
        from .live_equity import build_stock_live_equity
        return Response(build_stock_live_equity())


class StockLedgerConfigViewSet(viewsets.ViewSet):
    """The singleton ledger config. GET creates-on-read; POST replaces it.

    There is no auth on this app, so the optimistic-concurrency revision is the
    guard against two tabs clobbering each other: a mismatch answers 409 with the
    stored row.
    """
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'stock-ledger-config'

    def list(self, request):
        config = StockLedgerConfig.load()
        return Response(StockLedgerConfigSerializer(config).data)

    def create(self, request):
        if not isinstance(request.data, Mapping):
            return Response({'detail': 'request body must be an object'},
                            status=status.HTTP_400_BAD_REQUEST)
        revision = request.data.get('revision')
        if revision is None:
            return Response({'revision': ['This field is required.']},
                            status=status.HTTP_400_BAD_REQUEST)
        serializer = StockLedgerConfigSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            config = StockLedgerConfig.load()
            config = StockLedgerConfig.objects.select_for_update().get(pk=config.pk)
            try:
                incoming = int(revision)
            except (TypeError, ValueError):
                return Response({'revision': ['Must be an integer.']},
                                status=status.HTTP_400_BAD_REQUEST)
            if incoming != config.revision:
                return Response(
                    {'detail': 'config was modified elsewhere',
                     'config': StockLedgerConfigSerializer(config).data},
                    status=status.HTTP_409_CONFLICT,
                )
            for field, value in serializer.validated_data.items():
                if field == 'revision':
                    continue
                setattr(config, field, value)
            config.revision += 1
            config.save()

        return Response(StockLedgerConfigSerializer(config).data)
