from datetime import date, timedelta
import time

import pandas as pd
import tushare as ts
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.date_floor import get_historical_data_floor
from apps.factors.fundamental_materialization import (
    iter_date_windows,
    materialize_fundamental_snapshot_rows,
    normalize_daily_basic_frame,
    normalize_fina_indicator_frame,
)
from apps.factors.models import FundamentalFactorSnapshot
from apps.markets.benchmarking import point_in_time_union_asset_ids_by_dates
from apps.markets.models import Asset, ExchangeTradingCalendar, OHLCV


FINA_INDICATOR_LOOKBACK_DAYS = 400

#: Above this many assets, an unscoped run is almost certainly the full-market
#: Asset table rather than the serving universe; warn loudly on stderr.
PIT_UNION_WARN_ASSET_THRESHOLD = 4000

# Any of these null in a stored row makes the asset incomplete, for the skip in
# ``handle`` and for the incomplete-first asset ordering alike -- one definition,
# because an asset the ordering calls complete while the skip reprocesses it (or
# the reverse) is how a backlog stops converging.
CORE_FIELDS_REQUIRED = ('pe', 'pe_ttm', 'pb', 'roe', 'free_share', 'circ_mv')


def _missing_core_field_q():
    query = Q()
    for field in CORE_FIELDS_REQUIRED:
        query |= Q(**{f'{field}__isnull': True})
    return query


def _parse_date(value, name):
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise CommandError(f'Invalid {name}: {value}. Expected YYYY-MM-DD.') from exc


def _parse_optional_iso_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _pit_union_asset_ids_for_window(start_date, end_date):
    """Asset ids in the serving PIT union on any session in ``[start_date, end_date]``.

    ``point_in_time_union_asset_ids_by_dates`` maps each evaluation date to the
    as-of union, so the window's union is the union of those per-date sets. The
    official trading calendar supplies the sessions; when it has no rows in the
    window the OHLCV dates stand in, so scoping still tracks real sessions.
    """
    trade_dates = list(
        ExchangeTradingCalendar.objects.filter(
            trade_date__gte=start_date,
            trade_date__lte=end_date,
            is_open=True,
        )
        .order_by('trade_date')
        .values_list('trade_date', flat=True)
        .distinct()
    )
    if not trade_dates:
        trade_dates = sorted({
            start_date,
            end_date,
            *OHLCV.objects.filter(date__gte=start_date, date__lte=end_date)
            .values_list('date', flat=True)
            .distinct(),
        })
    membership_by_date = point_in_time_union_asset_ids_by_dates(trade_dates)
    return {
        asset_id
        for asset_ids in membership_by_date.values()
        for asset_id in asset_ids
    }


class Command(BaseCommand):
    help = 'Backfill FundamentalFactorSnapshot from TuShare daily_basic and fina_indicator onto trading dates.'

    def add_arguments(self, parser):
        parser.add_argument('--start-date', default=get_historical_data_floor().isoformat())
        parser.add_argument('--end-date', default=timezone.localdate().isoformat())
        parser.add_argument('--symbols', default='')
        parser.add_argument(
            '--pit-union',
            action='store_true',
            help='Restrict asset selection to the CSI 500 point-in-time union for the date window.',
        )
        parser.add_argument('--limit-assets', type=int, default=0)
        parser.add_argument(
            '--repair-same-announcement-roe',
            action='store_true',
            help='Reprocess assets whose stored roe rows point at an older report_end_date for the same fina_indicator announcement date.',
        )

    def handle(self, *args, **options):
        token = getattr(settings, 'TUSHARE_TOKEN', None)
        if not token:
            raise CommandError('TUSHARE_TOKEN is not configured.')

        floor_date = get_historical_data_floor()
        start_date = max(_parse_date(options['start_date'], 'start-date'), floor_date)
        end_date = _parse_date(options['end_date'], 'end-date')
        if end_date < start_date:
            raise CommandError('end-date must be on or after start-date.')

        symbols = [token.strip() for token in str(options['symbols'] or '').split(',') if token.strip()]
        pit_union = bool(options['pit_union'])
        asset_scope = Asset.objects.all()
        if symbols:
            asset_scope = asset_scope.filter(symbol__in=symbols)
        if pit_union:
            asset_scope = asset_scope.filter(id__in=_pit_union_asset_ids_for_window(start_date, end_date))
        asset_count = asset_scope.count()
        # Incomplete assets first, then ts_code. With --limit-assets a plain
        # ts_code ordering re-reads the same head of the list every run and a
        # backlog never converges. "Incomplete" is the same judgment the loop
        # below makes -- a bar date without a snapshot row, or a row with a null
        # core field -- so the ordering can never disagree with what the skip
        # considers done.
        window = {'date__gte': start_date, 'date__lte': end_date}
        bar_count = (OHLCV.objects.filter(asset=OuterRef('pk'), **window)
                     .order_by().values('asset').annotate(n=Count('pk')).values('n'))
        snapshot_count = (FundamentalFactorSnapshot.objects
                          .filter(asset=OuterRef('pk'), **window)
                          .order_by().values('asset').annotate(n=Count('pk')).values('n'))
        incomplete_row = FundamentalFactorSnapshot.objects.filter(
            asset=OuterRef('pk'), **window,
        ).filter(_missing_core_field_q())
        assets = (
            asset_scope
            .annotate(
                # Coalesce to 0: a subquery count returns NULL for an asset with
                # no rows, and a NULL comparison never matches -- every asset
                # would then sort as complete.
                _bar_count=Coalesce(Subquery(bar_count, output_field=IntegerField()), Value(0)),
                _snapshot_count=Coalesce(Subquery(snapshot_count, output_field=IntegerField()), Value(0)),
                _incomplete_row=Exists(incomplete_row),
            )
            .annotate(_incomplete=Case(
                When(Q(_incomplete_row=True) | Q(_snapshot_count__lt=F('_bar_count')),
                     then=Value(0)),
                default=Value(1), output_field=IntegerField(),
            ))
            .order_by('_incomplete', 'ts_code')
        )

        limit_assets = int(options['limit_assets'] or 0)
        if limit_assets > 0:
            assets = assets[:limit_assets]
            asset_count = min(asset_count, limit_assets)
        if not pit_union and asset_count > PIT_UNION_WARN_ASSET_THRESHOLD:
            self.stderr.write(self.style.WARNING(
                f'WARNING: backfill_fundamental_snapshots will process {asset_count} assets without '
                f'--pit-union (threshold {PIT_UNION_WARN_ASSET_THRESHOLD}). The serving universe is '
                'the CSI 500 point-in-time union; pass --pit-union to keep the backfill scoped to it.'
            ))

        pro = ts.pro_api(token)
        self.request_sleep_seconds = float(getattr(settings, 'FUNDAMENTAL_BACKFILL_REQUEST_SLEEP_SECONDS', 0.35))
        self.retry_sleep_seconds = float(getattr(settings, 'FUNDAMENTAL_BACKFILL_RETRY_SLEEP_SECONDS', 65.0))
        self.repair_same_announcement_roe = bool(options['repair_same_announcement_roe'])

        processed = 0
        inserted_or_updated = 0
        for asset in assets:
            trading_dates = list(
                OHLCV.objects.filter(asset=asset, date__gte=start_date, date__lte=end_date)
                .values_list('date', flat=True)
                .order_by('date')
            )
            if not trading_dates:
                continue

            existing_count = FundamentalFactorSnapshot.objects.filter(
                asset=asset,
                date__gte=trading_dates[0],
                date__lte=trading_dates[-1],
            ).count()
            has_missing_core_fields = FundamentalFactorSnapshot.objects.filter(
                asset=asset,
                date__gte=trading_dates[0],
                date__lte=trading_dates[-1],
            ).filter(_missing_core_field_q()).exists()
            if existing_count >= len(trading_dates) and not has_missing_core_fields:
                if self.repair_same_announcement_roe and self._has_stale_same_announcement_roe_rows(pro, asset, trading_dates):
                    self.stdout.write(
                        f'[{processed + 1}] {asset.ts_code}: stale same-announcement roe rows detected, reprocessing'
                    )
                else:
                    processed += 1
                    self.stdout.write(f'[{processed}] {asset.ts_code}: already complete, skipped')
                    continue

            asset_count = self._backfill_asset(pro, asset, trading_dates)
            processed += 1
            inserted_or_updated += asset_count
            self.stdout.write(f'[{processed}] {asset.ts_code}: upserted {asset_count} fundamental snapshots')

        self.stdout.write(
            self.style.SUCCESS(
                f'Fundamental snapshot backfill complete: processed_assets={processed}, upserted_rows={inserted_or_updated}, range={start_date}..{end_date}'
            )
        )

    def _backfill_asset(self, pro, asset, trading_dates):
        trade_start = trading_dates[0]
        trade_end = trading_dates[-1]

        daily_df = self._fetch_daily_basic(pro, asset.ts_code, trade_start, trade_end)
        fina_df = self._fetch_fina_indicator(pro, asset.ts_code, trade_start, trade_end)

        rows = []
        for payload in materialize_fundamental_snapshot_rows(trading_dates, daily_df, fina_df):
            metadata = {
                'source': 'tushare_daily_basic_fina_indicator',
                'daily_basic_trade_date': payload['daily_basic_trade_date'].isoformat() if payload['daily_basic_trade_date'] else None,
                'fina_indicator_ann_date': payload['fina_indicator_ann_date'].isoformat() if payload['fina_indicator_ann_date'] else None,
                'fina_indicator_end_date': payload['fina_indicator_end_date'].isoformat() if payload['fina_indicator_end_date'] else None,
            }
            rows.append(
                FundamentalFactorSnapshot(
                    asset=asset,
                    date=payload['date'],
                    pe=payload['pe'],
                    pe_ttm=payload['pe_ttm'],
                    pb=payload['pb'],
                    total_share=payload['total_share'],
                    float_share=payload['float_share'],
                    free_share=payload['free_share'],
                    total_mv=payload['total_mv'],
                    circ_mv=payload['circ_mv'],
                    roe=payload['roe'],
                    roe_qoq=payload['roe_qoq'],
                    metadata=metadata,
                )
            )

        if not rows:
            return 0

        FundamentalFactorSnapshot.objects.bulk_create(
            rows,
            batch_size=2000,
            update_conflicts=True,
            unique_fields=['asset', 'date'],
            update_fields=['pe', 'pe_ttm', 'pb', 'total_share', 'float_share', 'free_share', 'total_mv', 'circ_mv', 'roe', 'roe_qoq', 'metadata'],
        )
        return len(rows)

    def _has_stale_same_announcement_roe_rows(self, pro, asset, trading_dates):
        stored_latest_end_by_ann_date = {}
        for metadata in FundamentalFactorSnapshot.objects.filter(
            asset=asset,
            date__gte=trading_dates[0],
            date__lte=trading_dates[-1],
        ).values_list('metadata', flat=True):
            metadata = metadata or {}
            ann_date = _parse_optional_iso_date(metadata.get('fina_indicator_ann_date'))
            end_date = _parse_optional_iso_date(metadata.get('fina_indicator_end_date'))
            if ann_date is None or end_date is None:
                continue

            existing_end_date = stored_latest_end_by_ann_date.get(ann_date)
            if existing_end_date is None or end_date > existing_end_date:
                stored_latest_end_by_ann_date[ann_date] = end_date

        if not stored_latest_end_by_ann_date:
            return False

        fina_df = self._fetch_fina_indicator(pro, asset.ts_code, trading_dates[0], trading_dates[-1])
        if fina_df.empty:
            return False

        latest_upstream_end_by_ann_date = {}
        for ann_date, report_end_date in fina_df[['ann_date', 'report_end_date']].itertuples(index=False, name=None):
            if pd.isna(ann_date) or pd.isna(report_end_date):
                continue

            ann_date = ann_date.date()
            report_end_date = report_end_date.date()
            latest_report_end_date = latest_upstream_end_by_ann_date.get(ann_date)
            if latest_report_end_date is None or report_end_date > latest_report_end_date:
                latest_upstream_end_by_ann_date[ann_date] = report_end_date

        return any(
            stored_end_date < latest_upstream_end_by_ann_date.get(ann_date, stored_end_date)
            for ann_date, stored_end_date in stored_latest_end_by_ann_date.items()
        )

    def _fetch_daily_basic(self, pro, ts_code, start_date, end_date):
        fields = 'trade_date,pe,pe_ttm,pb,total_share,float_share,free_share,total_mv,circ_mv'
        daily_df = self._call_tushare(
            lambda: pro.daily_basic(
                ts_code=ts_code,
                start_date=start_date.strftime('%Y%m%d'),
                end_date=end_date.strftime('%Y%m%d'),
                fields=fields,
            ),
            f'daily_basic:{ts_code}:{start_date}:{end_date}',
        )
        return normalize_daily_basic_frame(daily_df)

    def _fetch_fina_indicator(self, pro, ts_code, start_date, end_date):
        frames = []
        fetch_start = start_date - timedelta(days=FINA_INDICATOR_LOOKBACK_DAYS)
        for window_start, window_end in iter_date_windows(fetch_start, end_date):
            frame = self._call_tushare(
                lambda ws=window_start, we=window_end: pro.fina_indicator(
                    ts_code=ts_code,
                    start_date=ws.strftime('%Y%m%d'),
                    end_date=we.strftime('%Y%m%d'),
                    fields='ann_date,end_date,roe',
                ),
                f'fina_indicator:{ts_code}:{window_start}:{window_end}',
            )
            if frame is not None and not frame.empty:
                frames.append(frame)

        if not frames:
            return normalize_fina_indicator_frame(None)

        return normalize_fina_indicator_frame(pd.concat(frames, ignore_index=True))

    def _call_tushare(self, fn, label):
        attempts = 0
        while True:
            try:
                result = fn()
                if self.request_sleep_seconds > 0:
                    time.sleep(self.request_sleep_seconds)
                return result
            except Exception as exc:
                message = str(exc)
                attempts += 1
                if '频率超限' not in message or attempts >= 5:
                    raise
                self.stdout.write(
                    self.style.WARNING(
                        f'{label}: TuShare rate limit encountered, sleeping {self.retry_sleep_seconds:.0f}s before retry {attempts}/5.'
                    )
                )
                time.sleep(self.retry_sleep_seconds)