import logging
import time
from collections import defaultdict
from celery import chain, chord, shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
import pandas as pd
from decimal import Decimal
from datetime import date, timedelta
from typing import NamedTuple

import tushare as ts

from apps.analytics.indicator_warmup import technical_indicator_warmup_prefill_start_date
from apps.analytics.tasks import calculate_indicators_step, calculate_signals_step
from apps.core.date_floor import get_historical_data_floor
from apps.factors.tasks import calculate_factor_scores_step, derive_capital_flow_step
from .benchmarking import ACTIVE_PIT_BENCHMARK_SPECS, refresh_latest_point_in_time_union_benchmark

from .models import Asset, AssetSuspension, BenchmarkIndexDaily, ExchangeTradingCalendar, IndexMembership, OHLCV, Market


logger = logging.getLogger(__name__)


# H00905.CSI is the CSI 500 total-return series (000905.SH's constituents with dividends
# reinvested) and the ETF-rotation module's alpha benchmark. It is a BenchmarkIndexDaily
# series only: TuShare does publish an index_weight feed for it (500 rows for a sample month,
# identical to 000905.SH), so letting it reach membership sync would rewrite every
# IndexMembership row a second time under a different index_code -- the uniqueness key is
# ['asset', 'index_code', 'trade_date'] -- and tag ~500 assets with CSI500TR. The PIT
# universe contract in apps/markets/benchmarking.py therefore resolves from the price index
# alone. See DEFAULT_MEMBERSHIP_INDEX_CODES.
DEFAULT_INDEX_CODES = ('000905.SH', 'H00905.CSI')
DEFAULT_MEMBERSHIP_INDEX_CODES = ('000905.SH',)
INDEX_CODE_SPECS = {
    '000905.SH': {'name': 'CSI 500', 'tag': 'CSI500'},
    '000852.SH': {'name': 'CSI 1000', 'tag': 'CSI1000'},
    'H00905.CSI': {'name': 'CSI 500 Total Return', 'tag': 'CSI500TR'},
}
INDEX_WEIGHT_PROVIDER_CODES = {}
MONTHLY_INDEX_SYNC_LOOKBACK_DAYS = 45
DEFAULT_TRADING_CALENDAR_EXCHANGE_CODES = ('SSE', 'SZSE')
TRADE_CAL_SYNC_WINDOW_DAYS = 365
# TuShare's trade_cal can mark near-term dates provisionally open (e.g. a holiday window
# before the official exchange schedule is published). The daily dispatcher used to sync
# only "today", so a provisional row was never revisited and a stale open-flag persisted
# indefinitely; downstream coverage validators then report phantom benchmark/PIT gaps for
# days the market was actually closed. Re-sync a trailing window each day so corrected
# upstream data overwrites the stale rows without a manual backfill.
TRADING_CALENDAR_SYNC_LOOKBACK_DAYS = 60
SUSPEND_D_SYNC_WINDOW_DAYS = 60
SUSPEND_D_PAGE_LIMIT = 5000
FULL_DAY_SUSPEND_TYPE = 'S'
INDEX_CODE_ALIASES = {
    '000905.CSI': '000905.SH',
}
MARKET_SUFFIX_TO_CODE = {
    'SH': 'SSE',
    'SZ': 'SZSE',
    'BJ': 'BSE',
}
# TuShare caps index_weight responses at 7000 rows and does NOT mark truncation
# (measured 2026-11-09: a 27-month CSI1000 request returned only the tail 7000 rows).
# Window size is a performance knob; _fetch_index_weight_frames is the correctness
# net: a full page bisects the window, and a single day still at the cap raises.
INDEX_WEIGHT_PAGE_LIMIT = 7000
INDEX_WEIGHT_SYNC_WINDOW_DAYS = 10
#: Overrides for indices whose member count needs a smaller window (CSI1000 = 1000
#: rows/snapshot). Indices absent here use INDEX_WEIGHT_SYNC_WINDOW_DAYS, so the
#: base knob stays patchable for tests and operators.
INDEX_WEIGHT_SYNC_WINDOW_DAYS_BY_INDEX = {
    '000852.SH': 5,
}
INDEX_WEIGHT_REQUEST_SLEEP_SECONDS = 0.4
INDEX_WEIGHT_RETRY_SLEEP_SECONDS = 15.0
INDEX_WEIGHT_MAX_RETRIES = 5
# TuShare publishes index_weight snapshots periodically rather than daily, so a pull that
# starts exactly on the requested start date can begin after the last published snapshot
# and leave the earliest requested trading dates with nothing to forward-fill from. Pull a
# month of lead-in so a snapshot always exists at or before the requested start; those rows
# may legitimately predate HISTORICAL_DATA_FLOOR, the same way the technical-indicator
# warm-up prefill does.
MEMBERSHIP_PREFILL_CALENDAR_DAYS = 31


def _historical_floor_date():
    return get_historical_data_floor()


def _resolve_target_date(target_date=None):
    if target_date:
        try:
            return date.fromisoformat(str(target_date))
        except ValueError:
            return timezone.now().date()  # UTC date == A-share session date; see apps/core/timez.py
    return timezone.now().date()


def _resolve_date_range(start_date=None, end_date=None, default_start_date=None):
    resolved_end_date = _resolve_target_date(end_date)
    if start_date:
        try:
            resolved_start_date = date.fromisoformat(str(start_date))
        except ValueError:
            resolved_start_date = default_start_date or resolved_end_date
    else:
        resolved_start_date = default_start_date or resolved_end_date

    if resolved_start_date > resolved_end_date:
        raise ValueError('start_date must be on or before end_date.')
    return resolved_start_date, resolved_end_date


def _safe_decimal(value, default=None):
    if pd.isna(value):
        return default
    try:
        return Decimal(str(value))
    except Exception:
        return default


def _safe_int(value, default=0):
    if pd.isna(value):
        return default
    try:
        return int(float(value))
    except Exception:
        return default


def _parse_tushare_date(value):
    if value in (None, ''):
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass

    parsed = pd.to_datetime(str(value), format='%Y%m%d', errors='coerce')
    if pd.isna(parsed):
        parsed = pd.to_datetime(str(value), errors='coerce')
    if pd.isna(parsed):
        return None
    return parsed.date()


def _normalize_listing_status(value):
    token = str(value or '').strip().upper()
    if token == 'D':
        return Asset.ListingStatus.DELISTED
    return Asset.ListingStatus.ACTIVE


def _parse_exchange_codes(raw_value):
    if raw_value in (None, ''):
        values = list(DEFAULT_TRADING_CALENDAR_EXCHANGE_CODES)
    elif isinstance(raw_value, (list, tuple, set)):
        values = list(raw_value)
    else:
        values = [token.strip() for token in str(raw_value).split(',') if token.strip()]

    normalized = []
    for value in values:
        exchange_code = str(value or '').strip().upper()
        if exchange_code not in DEFAULT_TRADING_CALENDAR_EXCHANGE_CODES:
            raise ValueError(f'Unsupported exchange code: {exchange_code}')
        if exchange_code not in normalized:
            normalized.append(exchange_code)
    return normalized


def _parse_ts_codes(raw_value):
    if raw_value in (None, ''):
        return []
    if isinstance(raw_value, (list, tuple, set)):
        values = raw_value
    else:
        values = [token.strip() for token in str(raw_value).split(',') if token.strip()]

    normalized = []
    for value in values:
        ts_code = str(value or '').strip().upper()
        if ts_code and ts_code not in normalized:
            normalized.append(ts_code)
    return normalized


def _ensure_default_markets():
    Market.objects.get_or_create(code='SSE', defaults={'name': 'Shanghai Stock Exchange'})
    Market.objects.get_or_create(code='SZSE', defaults={'name': 'Shenzhen Stock Exchange'})
    Market.objects.get_or_create(code='BSE', defaults={'name': 'Beijing Stock Exchange'})


def _normalize_index_code(value):
    token = str(value or '').strip().upper()
    if not token:
        raise ValueError('Index code cannot be empty.')
    token = INDEX_CODE_ALIASES.get(token, token)
    if token not in INDEX_CODE_SPECS:
        raise ValueError(f'Unsupported index code: {token}')
    return token


def _parse_index_codes(raw_value):
    if raw_value in (None, ''):
        values = list(DEFAULT_INDEX_CODES)
    elif isinstance(raw_value, (list, tuple, set)):
        values = list(raw_value)
    else:
        values = [token.strip() for token in str(raw_value).split(',') if token.strip()]

    normalized = []
    for value in values:
        index_code = _normalize_index_code(value)
        if index_code not in normalized:
            normalized.append(index_code)
    return normalized


def _provider_index_code_for_membership(index_code):
    return INDEX_WEIGHT_PROVIDER_CODES.get(index_code, index_code)


def _call_tushare_with_retry(fn, label):
    attempts = 0
    while True:
        try:
            result = fn()
            if INDEX_WEIGHT_REQUEST_SLEEP_SECONDS > 0:
                time.sleep(INDEX_WEIGHT_REQUEST_SLEEP_SECONDS)
            return result
        except Exception as exc:
            message = str(exc)
            attempts += 1
            if '频率超限' not in message or attempts >= INDEX_WEIGHT_MAX_RETRIES:
                raise
            logger.warning(
                '%s: TuShare rate limit encountered, sleeping %.0fs before retry %s/%s.',
                label,
                INDEX_WEIGHT_RETRY_SLEEP_SECONDS,
                attempts,
                INDEX_WEIGHT_MAX_RETRIES,
            )
            time.sleep(INDEX_WEIGHT_RETRY_SLEEP_SECONDS)


def _iter_date_windows(start_date, end_date, window_days):
    current_start = start_date
    max_span = max(int(window_days), 1)
    while current_start <= end_date:
        current_end = min(current_start + timedelta(days=max_span - 1), end_date)
        yield current_start, current_end
        current_start = current_end + timedelta(days=1)


def _market_code_for_ts_code(ts_code):
    token = str(ts_code or '').strip().upper()
    if '.' not in token:
        return None
    _, suffix = token.split('.', 1)
    return MARKET_SUFFIX_TO_CODE.get(suffix)


def _fetch_stock_basic_map(pro):
    frames = []
    for list_status in ['L', 'D', 'P']:
        frame = pro.stock_basic(
            exchange='',
            list_status=list_status,
            fields='ts_code,symbol,name,exchange,list_date,delist_date,list_status',
        )
        if frame is not None and not frame.empty:
            frames.append(frame)

    if not frames:
        return {}

    basics_df = pd.concat(frames, ignore_index=True)
    basics_df = basics_df.drop_duplicates(subset=['ts_code'], keep='first')
    basic_map = {}
    for _, row in basics_df.iterrows():
        ts_code = str(row['ts_code']).strip().upper()
        basic_map[ts_code] = {
            'symbol': str(row.get('symbol') or ts_code.split('.', 1)[0]),
            'name': str(row.get('name') or ts_code.split('.', 1)[0]),
            'exchange': str(row.get('exchange') or ''),
            'list_date': row.get('list_date'),
            'delist_date': row.get('delist_date'),
            'listing_status': row.get('list_status'),
        }
    return basic_map


def sync_exchange_trading_calendar(exchange_codes=None, start_date=None, end_date=None):
    normalized_exchange_codes = _parse_exchange_codes(exchange_codes)
    resolved_start_date, resolved_end_date = _resolve_date_range(start_date=start_date, end_date=end_date)

    token = getattr(settings, 'TUSHARE_TOKEN', None)
    if not token:
        raise ValueError('TUSHARE_TOKEN is not configured.')

    pro = ts.pro_api(token)
    rows_written = 0
    latest_trade_dates = {exchange_code: None for exchange_code in normalized_exchange_codes}

    for exchange_code in normalized_exchange_codes:
        for window_start, window_end in _iter_date_windows(
            resolved_start_date,
            resolved_end_date,
            TRADE_CAL_SYNC_WINDOW_DAYS,
        ):
            calendar_df = _call_tushare_with_retry(
                lambda exchange_code=exchange_code, window_start=window_start, window_end=window_end: pro.trade_cal(
                    exchange=exchange_code,
                    start_date=window_start.strftime('%Y%m%d'),
                    end_date=window_end.strftime('%Y%m%d'),
                ),
                label=f'trade_cal:{exchange_code}:{window_start}:{window_end}',
            )

            if calendar_df is None or calendar_df.empty:
                continue

            if 'cal_date' not in calendar_df.columns or 'is_open' not in calendar_df.columns:
                raise ValueError(
                    f'TuShare trade_cal response for {exchange_code} is missing cal_date/is_open; refusing to persist calendar rows.'
                )

            calendar_rows = []
            for _, row in calendar_df.iterrows():
                trade_date = _parse_tushare_date(row.get('cal_date'))
                if trade_date is None:
                    continue
                is_open = _safe_int(row.get('is_open'), default=0) == 1
                calendar_rows.append(
                    ExchangeTradingCalendar(
                        exchange_code=exchange_code,
                        trade_date=trade_date,
                        is_open=is_open,
                        source='tushare_trade_cal',
                    )
                )
                if is_open:
                    latest_trade_dates[exchange_code] = max(latest_trade_dates[exchange_code] or trade_date, trade_date)

            if not calendar_rows:
                continue

            expected_trade_dates = {
                window_start + timedelta(days=offset)
                for offset in range((window_end - window_start).days + 1)
            }
            observed_trade_dates = {row.trade_date for row in calendar_rows}
            missing_trade_dates = sorted(expected_trade_dates - observed_trade_dates)
            if missing_trade_dates:
                sample = ', '.join(trade_date.isoformat() for trade_date in missing_trade_dates[:5])
                raise ValueError(
                    f'TuShare trade_cal response for {exchange_code} {window_start}..{window_end} '
                    f'is missing {len(missing_trade_dates)} calendar dates; first missing: {sample}. '
                    'Refusing to replace existing calendar rows.'
                )

            ExchangeTradingCalendar.objects.filter(
                exchange_code=exchange_code,
                trade_date__gte=window_start,
                trade_date__lte=window_end,
            ).delete()
            ExchangeTradingCalendar.objects.bulk_create(calendar_rows, batch_size=2000)
            rows_written += len(calendar_rows)

    return {
        'exchange_codes': normalized_exchange_codes,
        'start_date': resolved_start_date.isoformat(),
        'end_date': resolved_end_date.isoformat(),
        'latest_trade_dates': {
            exchange_code: latest_trade_dates[exchange_code].isoformat() if latest_trade_dates[exchange_code] else None
            for exchange_code in normalized_exchange_codes
        },
        'rows_written': rows_written,
    }


def sync_asset_suspensions(start_date=None, end_date=None, ts_codes=None):
    resolved_start_date, resolved_end_date = _resolve_date_range(start_date=start_date, end_date=end_date)
    normalized_ts_codes = _parse_ts_codes(ts_codes)

    target_assets_qs = Asset.objects.order_by('ts_code')
    if normalized_ts_codes:
        target_assets_qs = target_assets_qs.filter(ts_code__in=normalized_ts_codes)

    target_assets = list(target_assets_qs)
    asset_map = {asset.ts_code.upper(): asset for asset in target_assets}
    asset_ids = [asset.id for asset in target_assets]
    if not asset_ids:
        return {
            'asset_count': 0,
            'start_date': resolved_start_date.isoformat(),
            'end_date': resolved_end_date.isoformat(),
            'rows_written': 0,
            'full_day_rows': 0,
        }

    token = getattr(settings, 'TUSHARE_TOKEN', None)
    if not token:
        raise ValueError('TUSHARE_TOKEN is not configured.')

    pro = ts.pro_api(token)
    rows_written = 0
    full_day_rows = 0

    for window_start, window_end in _iter_date_windows(
        resolved_start_date,
        resolved_end_date,
        SUSPEND_D_SYNC_WINDOW_DAYS,
    ):
        suspension_frames = []
        offset = 0
        while True:
            suspension_df = _call_tushare_with_retry(
                lambda window_start=window_start, window_end=window_end, offset=offset: pro.suspend_d(
                    start_date=window_start.strftime('%Y%m%d'),
                    end_date=window_end.strftime('%Y%m%d'),
                    # Pull all suspend_d rows; timed suspensions also excuse continuity gaps.
                    suspend_type='',
                    offset=offset,
                    limit=SUSPEND_D_PAGE_LIMIT,
                ),
                label=f'suspend_d:{window_start}:{window_end}:offset={offset}',
            )
            if suspension_df is None or suspension_df.empty:
                break
            suspension_frames.append(suspension_df)
            if len(suspension_df) < SUSPEND_D_PAGE_LIMIT:
                break
            offset += SUSPEND_D_PAGE_LIMIT

        AssetSuspension.objects.filter(
            asset_id__in=asset_ids,
            trade_date__gte=window_start,
            trade_date__lte=window_end,
        ).delete()

        if not suspension_frames:
            continue

        suspension_df = pd.concat(suspension_frames, ignore_index=True)

        deduped_suspension_rows = {}
        for _, row in suspension_df.iterrows():
            ts_code = str(row.get('ts_code') or '').strip().upper()
            asset = asset_map.get(ts_code)
            if asset is None:
                continue

            trade_date = _parse_tushare_date(row.get('trade_date'))
            if trade_date is None:
                continue

            suspend_type = str(row.get('suspend_type') or FULL_DAY_SUSPEND_TYPE).strip().upper()
            raw_timing = row.get('suspend_timing')
            suspend_timing = None if pd.isna(raw_timing) else str(raw_timing).strip() or None
            if suspend_timing == 'None':
                suspend_timing = None
            is_full_day = suspend_type == FULL_DAY_SUSPEND_TYPE and suspend_timing is None
            row_key = (asset.id, trade_date)
            row_payload = {
                'asset': asset,
                'trade_date': trade_date,
                'suspend_type': suspend_type,
                'suspend_timing': suspend_timing,
                'is_full_day': is_full_day,
                'source': 'tushare_suspend_d',
            }
            existing_payload = deduped_suspension_rows.get(row_key)
            if existing_payload is None:
                deduped_suspension_rows[row_key] = row_payload
                continue

            if row_payload['is_full_day'] and not existing_payload['is_full_day']:
                deduped_suspension_rows[row_key] = row_payload
                continue
            if existing_payload['is_full_day']:
                continue

            merged_timings = []
            for timing_value in (existing_payload['suspend_timing'], row_payload['suspend_timing']):
                if not timing_value:
                    continue
                for timing_part in timing_value.split(';'):
                    normalized_part = timing_part.strip()
                    if normalized_part and normalized_part not in merged_timings:
                        merged_timings.append(normalized_part)
            deduped_suspension_rows[row_key] = {
                **existing_payload,
                'suspend_timing': '; '.join(merged_timings)[:40] if merged_timings else None,
            }

        if not deduped_suspension_rows:
            continue

        suspension_rows = []
        for row_payload in deduped_suspension_rows.values():
            if row_payload['is_full_day']:
                full_day_rows += 1
            suspension_rows.append(AssetSuspension(**row_payload))

        AssetSuspension.objects.bulk_create(suspension_rows, batch_size=2000)
        rows_written += len(suspension_rows)

    return {
        'asset_count': len(asset_ids),
        'start_date': resolved_start_date.isoformat(),
        'end_date': resolved_end_date.isoformat(),
        'rows_written': rows_written,
        'full_day_rows': full_day_rows,
    }


@shared_task
def sync_asset_suspensions_weekly():
    """Weekly bounded-range suspension backfill (#140).

    The daily dispatcher only writes TODAY's suspensions for the CSI500 union, and the
    catch-up path replays gap windows event-driven from a watermark. Neither guarantees that
    a window which was never detected as a gap gets walked. This job re-walks a trailing
    90-day range on a fixed cadence, whole market, idempotently.

    90 days is ~2 of the 60-day sync windows, i.e. a handful of paginated suspend_d calls --
    two orders of magnitude below CATCHUP_MAX_CALLS_PER_RUN. It deliberately does NOT touch
    the daily dispatcher's watermark, so the event-driven path keeps its own grace semantics.
    """
    from datetime import timedelta

    from django.utils import timezone

    end_date = timezone.localdate()
    start_date = end_date - timedelta(days=90)
    return sync_asset_suspensions(start_date=start_date, end_date=end_date)


def sync_benchmark_index_history(index_codes=None, start_date=None, end_date=None):
    normalized_index_codes = _parse_index_codes(index_codes)
    resolved_end_date = _resolve_target_date(end_date)
    if start_date:
        try:
            resolved_start_date = date.fromisoformat(str(start_date))
        except ValueError:
            resolved_start_date = resolved_end_date - timedelta(days=30)
    else:
        resolved_start_date = resolved_end_date - timedelta(days=30)

    token = getattr(settings, 'TUSHARE_TOKEN', None)
    if not token:
        raise ValueError('TUSHARE_TOKEN is not configured.')

    pro = ts.pro_api(token)
    latest_trade_dates = {}
    rows_written = 0

    start_token = resolved_start_date.strftime('%Y%m%d')
    end_token = resolved_end_date.strftime('%Y%m%d')

    for index_code in normalized_index_codes:
        daily_df = pro.index_daily(ts_code=index_code, start_date=start_token, end_date=end_token)
        if daily_df is None or daily_df.empty:
            latest_trade_dates[index_code] = None
            continue

        daily_df = daily_df.copy()
        daily_df['trade_date'] = daily_df['trade_date'].astype(str)
        daily_df = daily_df.dropna(subset=['trade_date', 'close'])
        latest_trade_dates[index_code] = str(daily_df['trade_date'].max())

        benchmark_rows = []
        for _, row in daily_df.iterrows():
            trade_date = _parse_tushare_date(row.get('trade_date'))
            close_value = _safe_decimal(row.get('close'))
            if trade_date is None or close_value is None:
                continue

            benchmark_rows.append(
                BenchmarkIndexDaily(
                    index_code=index_code,
                    index_name=INDEX_CODE_SPECS[index_code]['name'],
                    trade_date=trade_date,
                    open=_safe_decimal(row.get('open')),
                    high=_safe_decimal(row.get('high')),
                    low=_safe_decimal(row.get('low')),
                    close=close_value,
                    source='tushare_index_daily',
                )
            )

        if not benchmark_rows:
            continue

        existing_count = BenchmarkIndexDaily.objects.filter(
            index_code=index_code,
            trade_date__gte=resolved_start_date,
            trade_date__lte=resolved_end_date,
        ).count()

        BenchmarkIndexDaily.objects.bulk_create(
            benchmark_rows,
            batch_size=2000,
            update_conflicts=True,
            update_fields=['index_name', 'open', 'high', 'low', 'close', 'source'],
            unique_fields=['index_code', 'trade_date'],
        )

        updated_count = BenchmarkIndexDaily.objects.filter(
            index_code=index_code,
            trade_date__gte=resolved_start_date,
            trade_date__lte=resolved_end_date,
        ).count()
        rows_written += max(existing_count, updated_count)

    return {
        'index_codes': normalized_index_codes,
        'start_date': resolved_start_date.isoformat(),
        'end_date': resolved_end_date.isoformat(),
        'latest_trade_dates': latest_trade_dates,
        'rows_written': rows_written,
    }


def _dispatch_asset_history_for_ts_codes(asset_map, ts_codes, force_floor_backfill=False):
    dispatched_assets = 0
    for ts_code in sorted(set(ts_codes)):
        asset = asset_map.get(ts_code)
        market_code = _market_code_for_ts_code(ts_code)
        if asset is None or market_code is None:
            continue
        sync_asset_history.delay(
            asset.symbol,
            asset.name,
            market_code,
            force_floor_backfill,
            asset.list_date,
            asset.listing_status,
            asset.delist_date,
        )
        dispatched_assets += 1
    return dispatched_assets


def _build_asset_history_signatures(asset_map, ts_codes, force_floor_backfill=False):
    signatures = []
    for ts_code in sorted(set(ts_codes)):
        asset = asset_map.get(ts_code)
        market_code = _market_code_for_ts_code(ts_code)
        if asset is None or market_code is None:
            continue
        signatures.append(
            sync_asset_history.s(
                asset.symbol,
                asset.name,
                market_code,
                force_floor_backfill,
                asset.list_date.isoformat() if asset.list_date else None,
                asset.listing_status,
                asset.delist_date.isoformat() if asset.delist_date else None,
            )
        )
    return signatures


def _build_asset_history_warmup_signatures(asset_map, ts_codes, target_date):
    signatures = []
    floor_date = _historical_floor_date()
    resolved_target_date = _resolve_target_date(target_date)
    repair_start_date = technical_indicator_warmup_prefill_start_date(resolved_target_date).isoformat()
    repair_end_date = resolved_target_date.isoformat()

    for ts_code in sorted(set(ts_codes)):
        asset = asset_map.get(ts_code)
        market_code = _market_code_for_ts_code(ts_code)
        if asset is None or market_code is None or asset.list_date is None:
            continue
        if asset.list_date >= floor_date:
            continue
        signatures.append(
            sync_asset_history.s(
                asset.symbol,
                asset.name,
                market_code,
                True,
                asset.list_date.isoformat(),
                asset.listing_status,
                asset.delist_date.isoformat() if asset.delist_date else None,
                repair_start_date=repair_start_date,
                repair_end_date=repair_end_date,
                allow_pre_floor_repair=True,
            )
        )
    return signatures


def _fetch_index_weight_frames(pro, provider_index_code, window_start, window_end):
    """Fetch one window's index_weight rows, bisecting any full page.

    A response at INDEX_WEIGHT_PAGE_LIMIT means the window was silently cut, so it
    is split in half and re-fetched until every piece is below the cap. A single
    day still at the cap is a loud error: that index's constituent history would
    be partial, and the fail-closed universe contract must not be fed partial months.
    """
    weights_df = _call_tushare_with_retry(
        lambda: pro.index_weight(
            index_code=provider_index_code,
            start_date=window_start.strftime('%Y%m%d'),
            end_date=window_end.strftime('%Y%m%d'),
        ),
        label=f'index_weight:{provider_index_code}:{window_start}:{window_end}',
    )
    if weights_df is None or weights_df.empty:
        return []
    if len(weights_df) >= INDEX_WEIGHT_PAGE_LIMIT:
        if window_start >= window_end:
            raise ValueError(
                f'index_weight:{provider_index_code}:{window_start} returned {len(weights_df)} rows '
                f'at the {INDEX_WEIGHT_PAGE_LIMIT}-row page cap for a single day; constituent '
                'history would be partial. Refusing to sync silently.'
            )
        middle = window_start + (window_end - window_start) // 2
        return (
            _fetch_index_weight_frames(pro, provider_index_code, window_start, middle)
            + _fetch_index_weight_frames(pro, provider_index_code, middle + timedelta(days=1), window_end)
        )
    return [weights_df.copy()]


#: Per-snapshot row-count bands for continuity verification (index size +/- 5%).
MEMBERSHIP_CONTINUITY_BANDS = {
    '000852.SH': (950, 1050),
    '000905.SH': (475, 525),
}
#: First month each index's index_weight history is expected to cover.
MEMBERSHIP_CONTINUITY_FLOORS = {
    '000852.SH': date(2014, 10, 1),
    '000905.SH': date(2009, 12, 1),
}


def _membership_continuity_violations(snapshot_counts, *, start_date, end_date, band):
    """Violations for {snapshot_date: row_count}: thin snapshots and missing months.

    Bands apply per snapshot, not per month: recent months carry several snapshots,
    so a month-sum would exceed the band even when every snapshot is complete.
    """
    low, high = band
    violations = []
    for snapshot_date, count in sorted(snapshot_counts.items()):
        if not low <= count <= high:
            violations.append(f'snapshot {snapshot_date.isoformat()} has {count} rows, outside [{low}, {high}]')
    months_with_data = {(d.year, d.month) for d in snapshot_counts}
    cursor = date(start_date.year, start_date.month, 1)
    last_month = date(end_date.year, end_date.month, 1)
    while cursor <= last_month:
        if (cursor.year, cursor.month) not in months_with_data:
            violations.append(f'month {cursor.strftime("%Y-%m")} has no snapshot')
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return violations


def sync_index_constituent_universe(
    index_codes=DEFAULT_MEMBERSHIP_INDEX_CODES,
    start_date=None,
    end_date=None,
    dispatch_assets=True,
    force_floor_backfill=False,
    dispatch_changed_assets_only=False,
    membership_prefill_days=MEMBERSHIP_PREFILL_CALENDAR_DAYS,
):
    _ensure_default_markets()

    normalized_index_codes = _parse_index_codes(index_codes)
    resolved_end_date = end_date or timezone.now().date()
    resolved_start_date = start_date or (resolved_end_date - timedelta(days=30))
    prefill_days = max(int(membership_prefill_days or 0), 0)
    pull_start_date = resolved_start_date - timedelta(days=prefill_days)

    token = getattr(settings, 'TUSHARE_TOKEN', None)
    if not token:
        raise ValueError('TUSHARE_TOKEN is not configured.')

    pro = ts.pro_api(token)
    basic_map = _fetch_stock_basic_map(pro)

    all_ts_codes = set()
    current_tags_by_ts_code = defaultdict(set)
    current_counts = {}
    latest_trade_dates = {}
    membership_snapshots = []

    for index_code in normalized_index_codes:
        provider_index_code = _provider_index_code_for_membership(index_code)
        weight_frames = []
        window_days = INDEX_WEIGHT_SYNC_WINDOW_DAYS_BY_INDEX.get(index_code, INDEX_WEIGHT_SYNC_WINDOW_DAYS)
        for window_start, window_end in _iter_date_windows(
            pull_start_date,
            resolved_end_date,
            window_days,
        ):
            weight_frames.extend(
                _fetch_index_weight_frames(pro, provider_index_code, window_start, window_end)
            )

        if not weight_frames:
            latest_trade_dates[index_code] = None
            current_counts[index_code] = 0
            continue

        weights_df = pd.concat(weight_frames, ignore_index=True)
        weights_df['con_code'] = weights_df['con_code'].astype(str).str.upper()
        weights_df['trade_date'] = weights_df['trade_date'].astype(str)
        weights_df = weights_df.dropna(subset=['con_code', 'trade_date'])
        weights_df = weights_df.drop_duplicates(subset=['trade_date', 'con_code'])

        latest_trade_date = str(weights_df['trade_date'].max())
        latest_trade_dates[index_code] = latest_trade_date

        latest_df = weights_df[weights_df['trade_date'] == latest_trade_date].copy()
        latest_df = latest_df.drop_duplicates(subset=['con_code'])
        current_counts[index_code] = len(latest_df)

        for ts_code in latest_df['con_code'].tolist():
            current_tags_by_ts_code[ts_code].add(INDEX_CODE_SPECS[index_code]['tag'])

        for _, row in weights_df.iterrows():
            ts_code = str(row['con_code']).strip().upper()
            if _market_code_for_ts_code(ts_code) is None:
                continue
            trade_date = _parse_tushare_date(row.get('trade_date'))
            if trade_date is None:
                continue
            all_ts_codes.add(ts_code)
            membership_snapshots.append({
                'ts_code': ts_code,
                'index_code': index_code,
                'index_name': INDEX_CODE_SPECS[index_code]['name'],
                'trade_date': trade_date,
                'weight': _safe_decimal(row.get('weight')),
            })

    if not all_ts_codes:
        return {
            'index_codes': normalized_index_codes,
            'latest_trade_dates': latest_trade_dates,
            'current_constituent_counts': current_counts,
            'membership_prefill_days': prefill_days,
            'membership_pull_start_date': pull_start_date.isoformat(),
            'overlap_count': 0,
            'current_union_count': 0,
            'new_assets': 0,
            'existing_assets': 0,
            'historical_membership_rows_seen': 0,
            'membership_rows_created': 0,
            'tagged_assets_updated': 0,
            'dispatched_assets': 0,
        }

    existing_assets = Asset.objects.in_bulk(all_ts_codes, field_name='ts_code')
    existing_ts_codes = set(existing_assets.keys())
    markets = {market.code: market for market in Market.objects.filter(code__in=MARKET_SUFFIX_TO_CODE.values())}
    asset_map = {}
    new_assets = 0

    for ts_code in sorted(all_ts_codes):
        market_code = _market_code_for_ts_code(ts_code)
        if market_code is None:
            continue
        market = markets[market_code]
        basic_info = basic_map.get(ts_code, {})
        symbol = str(basic_info.get('symbol') or ts_code.split('.', 1)[0])
        name = str(basic_info.get('name') or symbol)
        list_date = _parse_tushare_date(basic_info.get('list_date'))
        delist_date = _parse_tushare_date(basic_info.get('delist_date'))
        listing_status = _normalize_listing_status(basic_info.get('listing_status'))

        asset = existing_assets.get(ts_code)
        if asset is None:
            asset = Asset.objects.create(
                market=market,
                symbol=symbol,
                ts_code=ts_code,
                name=name,
                list_date=list_date,
                delist_date=delist_date,
                listing_status=listing_status,
            )
            new_assets += 1
        else:
            update_values = {}
            if asset.market_id != market.id:
                update_values['market'] = market
            if asset.symbol != symbol:
                update_values['symbol'] = symbol
            if asset.name != name:
                update_values['name'] = name
            if asset.list_date != list_date:
                update_values['list_date'] = list_date
            if asset.delist_date != delist_date:
                update_values['delist_date'] = delist_date
            if asset.listing_status != listing_status:
                update_values['listing_status'] = listing_status
            if update_values:
                Asset.objects.filter(pk=asset.pk).update(**update_values)
                for field_name, field_value in update_values.items():
                    setattr(asset, field_name, field_value)
        asset_map[ts_code] = asset

    membership_rows_created = 0
    if membership_snapshots:
        before_count = IndexMembership.objects.filter(
            index_code__in=normalized_index_codes,
            trade_date__gte=resolved_start_date,
            trade_date__lte=resolved_end_date,
        ).count()

        membership_rows = []
        for snapshot in membership_snapshots:
            asset = asset_map.get(snapshot['ts_code'])
            if asset is None:
                continue
            membership_rows.append(
                IndexMembership(
                    asset=asset,
                    index_code=snapshot['index_code'],
                    index_name=snapshot['index_name'],
                    trade_date=snapshot['trade_date'],
                    weight=snapshot['weight'],
                    source='tushare_index_weight',
                )
            )

        if membership_rows:
            IndexMembership.objects.bulk_create(
                membership_rows,
                batch_size=2000,
                update_conflicts=True,
                update_fields=['index_name', 'weight', 'source'],
                unique_fields=['asset', 'index_code', 'trade_date'],
            )

        after_count = IndexMembership.objects.filter(
            index_code__in=normalized_index_codes,
            trade_date__gte=resolved_start_date,
            trade_date__lte=resolved_end_date,
        ).count()
        membership_rows_created = max(0, after_count - before_count)

    managed_tags = {INDEX_CODE_SPECS[index_code]['tag'] for index_code in normalized_index_codes}
    affected_assets = Asset.objects.filter(
        Q(ts_code__in=all_ts_codes) | Q(index_memberships__index_code__in=normalized_index_codes)
    ).distinct()

    changed_current_ts_codes = set()
    new_current_union_ts_codes = set()
    tagged_assets_updated = 0
    for asset in affected_assets:
        current_tags = set(asset.membership_tags or [])
        current_managed_tags = current_tags.intersection(managed_tags)
        desired_managed_tags = current_tags_by_ts_code.get(asset.ts_code, set())
        desired_tags = sorted((current_tags - managed_tags) | desired_managed_tags)
        if current_managed_tags != desired_managed_tags and desired_managed_tags:
            changed_current_ts_codes.add(asset.ts_code)
            if not current_managed_tags:
                new_current_union_ts_codes.add(asset.ts_code)
        if list(asset.membership_tags or []) != desired_tags:
            Asset.objects.filter(pk=asset.pk).update(membership_tags=desired_tags)
            tagged_assets_updated += 1
            if asset.ts_code in asset_map:
                asset_map[asset.ts_code].membership_tags = desired_tags

    dispatched_assets = 0
    if dispatch_assets:
        dispatch_ts_codes = changed_current_ts_codes if dispatch_changed_assets_only else current_tags_by_ts_code.keys()
        dispatched_assets = _dispatch_asset_history_for_ts_codes(
            asset_map,
            dispatch_ts_codes,
            force_floor_backfill=force_floor_backfill,
        )

    current_union_count = len(current_tags_by_ts_code)
    overlap_count = sum(1 for tags in current_tags_by_ts_code.values() if len(tags) > 1)
    new_current_assets = sum(1 for ts_code in current_tags_by_ts_code if ts_code not in existing_ts_codes)

    return {
        'index_codes': normalized_index_codes,
        'latest_trade_dates': latest_trade_dates,
        'current_constituent_counts': current_counts,
        'membership_prefill_days': prefill_days,
        'membership_pull_start_date': pull_start_date.isoformat(),
        'current_union_ts_codes': sorted(current_tags_by_ts_code.keys()),
        'new_current_union_ts_codes': sorted(new_current_union_ts_codes),
        'overlap_count': overlap_count,
        'current_union_count': current_union_count,
        'new_assets': new_current_assets,
        'existing_assets': max(0, current_union_count - new_current_assets),
        'historical_membership_rows_seen': len(membership_snapshots),
        'membership_rows_created': membership_rows_created,
        'tagged_assets_updated': tagged_assets_updated,
        'dispatched_assets': dispatched_assets,
    }


ADJ_FACTOR_QUANT = Decimal('0.000001')
PRICE_QUANT = Decimal('0.0001')
VOL_HAND_TO_SHARES = 100


def _adj_factor_by_date(factor_frame):
    """``trade_date -> adj_factor`` with blank and non-finite rows dropped.

    pandas widens a column that holds a null to float and fills it with NaN, and a
    NaN read back as ``Decimal('NaN')`` compares unequal to every other value -- so
    an unfiltered blank would later look like an ex-dividend event on that date.
    """
    factors = {}
    if factor_frame is None or factor_frame.empty:
        return factors
    for record in factor_frame.sort_values('trade_date').itertuples(index=False):
        factor = _safe_decimal(getattr(record, 'adj_factor', None))
        if factor is None or not factor.is_finite():
            continue
        trade_date = _parse_tushare_date(record.trade_date)
        if trade_date is not None:
            factors[trade_date] = factor
    return factors


def _carry_forward_factors(dates, factors, seed_factor):
    """Fill sessions TuShare has no factor for by inheriting the previous one.

    ``adj_factor`` only moves on a distribution, so an absent date is not a new
    factor. Same reasoning as ``apps.etf_rotation.tasks._carry_forward_adj_factors``.
    """
    carried = {}
    last = seed_factor
    for trade_date in dates:
        factor = factors.get(trade_date, last)
        if factor is not None:
            last = factor
            carried[trade_date] = factor
    return carried


def _resolve_adj_basis(window_dates, carried_factors, latest_bar):
    """The adjustment basis every row of this asset must share.

    Prefer the stored newest bar when it is newer than the window: a repair window
    reaching back to 2010 must still write rows on the *current* basis, or the
    repaired prefix and the untouched suffix land on different scales and the sync
    manufactures the very seam it is meant to avoid.
    """
    newest_window_date = window_dates[-1]
    if (latest_bar is not None and latest_bar.date > newest_window_date
            and latest_bar.adj_factor is not None):
        return latest_bar.adj_factor
    return carried_factors.get(newest_window_date)


class OhlcvRowsBuild(NamedTuple):
    """What ``build_ohlcv_rows`` hands the writer: rows plus the basis decision."""

    rows: list
    basis: Decimal | None
    prior_basis: Decimal | None
    dropped_ohlc: int
    dropped_nofactor: int


def build_ohlcv_rows(*, asset, raw_df, factor_df, latest_bar, window_dates):
    """The per-asset forward-adjustment transform: provider frames in, OHLCV rows out.

    Lifted verbatim out of ``sync_asset_history`` so batch primitives reuse exactly
    the same math. A pure function of its inputs apart from constructing unsaved
    model instances, so the transform can be checked against a reference
    computation without a database. The invariants carried over unchanged:

    * The carry-forward is seeded from ``latest_bar.adj_factor`` -- the newest
      stored bar -- so a repair window and the untouched suffix share one basis.
    * ``basis is None`` means no factor covered the window; the caller must refuse
      to write rather than guess a basis.

    Returns ``(rows, basis, prior_basis, dropped_ohlc, dropped_nofactor)``;
    ``prior_basis`` is the stored basis the rebase decision compares against.
    """
    adj_factors = _carry_forward_factors(
        window_dates,
        _adj_factor_by_date(factor_df),
        latest_bar.adj_factor if latest_bar is not None else None,
    )
    basis = _resolve_adj_basis(window_dates, adj_factors, latest_bar)
    prior_basis = latest_bar.adj_factor if latest_bar is not None else None
    rows = []
    dropped_incomplete_ohlc = 0
    dropped_no_factor = 0
    if basis is None:
        # Guessing a basis is how the series drifted in the first place, so refuse
        # rather than write another silently mis-scaled row.
        return OhlcvRowsBuild(rows, None, prior_basis, dropped_incomplete_ohlc, dropped_no_factor)

    for _, ohlcv_row in raw_df.iterrows():
        open_value = _safe_decimal(ohlcv_row.get('open'))
        high_value = _safe_decimal(ohlcv_row.get('high'))
        low_value = _safe_decimal(ohlcv_row.get('low'))
        close_value = _safe_decimal(ohlcv_row.get('close'))
        amount_value = _safe_decimal(ohlcv_row.get('amount'), Decimal('0'))
        if None in (open_value, high_value, low_value, close_value):
            dropped_incomplete_ohlc += 1
            continue

        trade_date = _parse_tushare_date(ohlcv_row['trade_date'])
        factor = adj_factors.get(trade_date)
        if trade_date is None or factor is None:
            # A session the factor feed never covered. Carrying forward only fills
            # gaps *after* the first known factor, so a factor feed starting late
            # drops the earliest sessions -- which would otherwise vanish silently
            # and leave a hole indistinguishable from a suspension.
            dropped_no_factor += 1
            continue

        scale = factor / basis
        adjusted_close = (close_value * scale).quantize(PRICE_QUANT)
        rows.append(
            OHLCV(
                asset=asset,
                date=trade_date,
                open=(open_value * scale).quantize(PRICE_QUANT),
                high=(high_value * scale).quantize(PRICE_QUANT),
                low=(low_value * scale).quantize(PRICE_QUANT),
                close=adjusted_close,
                volume=_safe_int(ohlcv_row.get('vol'), default=0) * VOL_HAND_TO_SHARES,
                adj_close=adjusted_close,
                amount=amount_value,
                raw_close=close_value,
                adj_factor=factor.quantize(ADJ_FACTOR_QUANT),
            )
        )
    return OhlcvRowsBuild(
        rows, basis, prior_basis, dropped_incomplete_ohlc, dropped_no_factor,
    )


def _rebase_pre_window_bars(asset, window_start, prior_basis, basis):
    """Move the rows this sync did not rewrite onto the new adjustment basis.

    Re-basing is all-or-nothing per asset. Forward adjustment is a property of the
    whole series, so re-scaling only the rows that happen to carry ``raw_close``
    while leaving legacy rows on the old basis does not remove a seam -- it adds one
    and leaves the asset worse than before the sync ran.

    The step is a single uniform multiply rather than a per-row recomputation: every
    re-basable row shares one basis by construction, which is also why the raw
    open/high/low columns were not needed.
    """
    if prior_basis is None or prior_basis == basis:
        return {'rebased': 0, 'stale_legacy_rows': 0}

    outside = OHLCV.objects.filter(asset=asset, date__lt=window_start)
    stale = outside.filter(raw_close__isnull=True).count()
    if stale:
        return {'rebased': 0, 'stale_legacy_rows': stale}

    ratio = prior_basis / basis
    return {
        'rebased': outside.update(
            open=F('open') * ratio,
            high=F('high') * ratio,
            low=F('low') * ratio,
            close=F('close') * ratio,
            adj_close=F('adj_close') * ratio,
        ),
        'stale_legacy_rows': 0,
    }


def latest_bars_by_asset(asset_ids, before_date=None):
    """Newest stored OHLCV bar for each asset, in one query per cross-section.

    ``DISTINCT ON (asset_id) ... ORDER BY asset_id, date DESC`` walks the
    ``(asset, date)`` unique index once for the whole batch, replacing the
    per-asset ``filter(asset=...).order_by('-date').first()`` loop that issued
    one statement per asset (~5,400 on a full-market pass). ``before_date`` is
    exclusive: it returns the newest bar *before* that date, matching the
    pre-window slice a repair rebase has to move.
    """
    normalized_ids = [asset_id for asset_id in (asset_ids or ()) if asset_id is not None]
    if not normalized_ids:
        return {}
    queryset = OHLCV.objects.filter(asset_id__in=normalized_ids)
    if before_date is not None:
        queryset = queryset.filter(date__lt=before_date)
    return {
        bar.asset_id: bar
        for bar in queryset.order_by('asset_id', '-date').distinct('asset_id')
    }


def _sync_result(ts_code, status, **extra):
    """One asset's sync outcome, as structured data the caller can count.

    Returning a string -- the old behaviour -- made a swallowed timeout indistinguishable
    from a success, because the only consumer did ``len(previous)``. ``status`` is one of
    ok / empty / skipped / failed / timeout; only ``ok`` means rows were written.
    """
    return {'ts_code': ts_code, 'status': status, **extra}


@shared_task(soft_time_limit=120, time_limit=150)
def sync_asset_history(
    stock_code,
    stock_name,
    market_code,
    force_floor_backfill=False,
    list_date=None,
    listing_status=Asset.ListingStatus.ACTIVE,
    delist_date=None,
    repair_start_date=None,
    repair_end_date=None,
    allow_pre_floor_repair=False,
):
    """
    Synchronizes historical data for a single stock.
    This is a worker task that processes one asset at a time.
    """
    try:
        token = getattr(settings, 'TUSHARE_TOKEN', None)
        if not token:
            return _sync_result(stock_code, 'failed', reason='TUSHARE_TOKEN is not configured.')

        pro = ts.pro_api(token)

        market = Market.objects.get(code=market_code)

        market_suffix = 'SH' if market_code == 'SSE' else 'SZ' if market_code == 'SZSE' else 'BJ'
        ts_code = f"{stock_code}.{market_suffix}"
        resolved_list_date = _parse_tushare_date(list_date)
        resolved_delist_date = _parse_tushare_date(delist_date)
        resolved_listing_status = _normalize_listing_status(listing_status)

        asset, created = Asset.objects.get_or_create(
            ts_code=ts_code,
            defaults={
                'market': market,
                'symbol': stock_code,
                'name': stock_name,
                'listing_status': resolved_listing_status,
                'list_date': resolved_list_date,
                'delist_date': resolved_delist_date,
            }
        )

        if created:
            print(f"Created new asset: {asset}")
        else:
            update_values = {}
            if asset.listing_status != resolved_listing_status:
                update_values['listing_status'] = resolved_listing_status
            if asset.list_date != resolved_list_date:
                update_values['list_date'] = resolved_list_date
            if asset.delist_date != resolved_delist_date:
                update_values['delist_date'] = resolved_delist_date
            if update_values:
                Asset.objects.filter(pk=asset.pk).update(**update_values)
                for field_name, field_value in update_values.items():
                    setattr(asset, field_name, field_value)

        floor_date = _historical_floor_date()
        requested_start_dt = _parse_tushare_date(repair_start_date)
        requested_end_dt = _parse_tushare_date(repair_end_date)
        if requested_start_dt and requested_start_dt < floor_date and not allow_pre_floor_repair:
            requested_start_dt = floor_date

        latest = OHLCV.objects.filter(asset=asset).order_by('-date').first()
        if requested_start_dt is not None:
            start_dt = requested_start_dt
        elif latest and not force_floor_backfill:
            start_dt = latest.date + timedelta(days=1)
        else:
            start_dt = floor_date

        end_dt = requested_end_dt or timezone.now().date()
        if asset.delist_date and asset.delist_date < end_dt:
            end_dt = asset.delist_date

        if end_dt < start_dt:
            return _sync_result(stock_code, 'skipped',
                                reason=f'no sync window: start={start_dt} end={end_dt}')

        start_date = start_dt.strftime('%Y%m%d')
        end_date = end_dt.strftime('%Y%m%d')

        raw_df = _call_tushare_with_retry(
            lambda: pro.daily(ts_code=ts_code, start_date=start_date, end_date=end_date),
            f'ohlcv_daily:{ts_code}',
        )

        if raw_df is None or raw_df.empty:
            print(f"No historical data found for {ts_code}. Skipping.")
            return _sync_result(stock_code, 'empty', reason='provider returned no rows')

        factor_df = _call_tushare_with_retry(
            lambda: pro.adj_factor(ts_code=ts_code, start_date=start_date, end_date=end_date),
            f'ohlcv_adj_factor:{ts_code}',
        )

        window_dates = sorted({
            parsed for parsed in (_parse_tushare_date(value) for value in raw_df['trade_date'])
            if parsed is not None
        })
        built = build_ohlcv_rows(
            asset=asset,
            raw_df=raw_df,
            factor_df=factor_df,
            latest_bar=latest,
            window_dates=window_dates,
        )
        rows = built.rows
        basis = built.basis
        prior_basis = built.prior_basis
        dropped_incomplete_ohlc = built.dropped_ohlc
        dropped_no_factor = built.dropped_nofactor
        if basis is None:
            # Guessing a basis is how the series drifted in the first place, so refuse
            # rather than write another silently mis-scaled row.
            return _sync_result(stock_code, 'skipped', reason='no adjustment factor')

        before = OHLCV.objects.filter(asset=asset).count()
        OHLCV.objects.bulk_create(
            rows,
            batch_size=2000,
            update_conflicts=True,
            unique_fields=['asset', 'date'],
            update_fields=['open', 'high', 'low', 'close', 'adj_close', 'volume',
                           'amount', 'raw_close', 'adj_factor'],
        )
        after = OHLCV.objects.filter(asset=asset).count()
        ohlcv_count = max(0, after - before)

        rebase = _rebase_pre_window_bars(asset, start_dt, prior_basis, basis)
        if rebase['rebased']:
            logger.info('Re-based %s pre-window OHLCV row(s) for %s onto factor %s.',
                        rebase['rebased'], ts_code, basis)
        if rebase['stale_legacy_rows']:
            logger.warning(
                '%s: %s pre-window row(s) predate raw_close and cannot be re-based '
                'locally, so the asset stays internally inconsistent until a full re-fetch.',
                ts_code, rebase['stale_legacy_rows'],
            )

        if dropped_incomplete_ohlc or dropped_no_factor:
            logger.warning(
                '%s: dropped %s session(s) with incomplete OHLC and %s with no '
                'adjustment factor coverage out of %s fetched.',
                ts_code, dropped_incomplete_ohlc, dropped_no_factor, len(raw_df),
            )

        # "new" here is net inserts; with upsert semantics a sync that repairs every
        # existing row reports 0 new, which reads as "nothing happened" unless the
        # written total is stated alongside it.
        print(f"Processed {ts_code}: wrote {len(rows)} OHLCV row(s), "
              f"{ohlcv_count} newly inserted.")
        return _sync_result(
            stock_code, 'ok', written=len(rows), inserted=ohlcv_count,
            rebased=rebase['rebased'], stale_legacy=rebase['stale_legacy_rows'],
            dropped_ohlc=dropped_incomplete_ohlc, dropped_nofactor=dropped_no_factor,
        )

    except SoftTimeLimitExceeded:
        # Not a generic error: the worker interrupted us at the soft limit. Report it as its
        # own status so the caller can count it, instead of letting it look like a success.
        logger.warning("sync_asset_history hit the soft time limit for %s", stock_code)
        return _sync_result(stock_code, 'timeout', reason='soft time limit exceeded')
    except Exception as e:  # noqa: BLE001 - one bad asset must not kill the chord
        logger.warning("sync_asset_history failed for %s: %s", stock_code, e)
        return _sync_result(stock_code, 'failed', reason=f'{type(e).__name__}: {e}')


def _record_sync_shortfall(previous):
    """Count non-ok sync results and persist them where a human can see them.

    ``CatchUpRun`` already carries a ``task_failure`` cause and PARTIAL/units semantics;
    it just was never reachable -- ``classify_cause`` cannot return TASK_FAILURE and the
    nightly dispatch wrote no row at all. This is that row.

    Two predecessor shapes arrive here:

    * a list/tuple of per-asset ``sync_asset_history`` results (the old chord header);
    * a dict from the by-date head ``sync_full_market_by_date`` -- family failures live
      in ``previous['failures']``, and a pre-floor/non-open precondition returns
      ``status == 'skipped'`` with no failures (never a crash, never a row).

    The same ``ohlcv_daily_dispatch`` catch-up series carries both, because both are
    the nightly OHLCV dispatcher's shortfall ledger.
    """
    if isinstance(previous, dict):
        return _record_by_date_shortfall(previous)
    if not isinstance(previous, (list, tuple)):
        return 0
    # Anything that is not an explicit {'status': 'ok'} counts as not-ok: a legacy string
    # result in flight during a deploy could be either, so never report it as success.
    failed = [item for item in previous
              if not (isinstance(item, dict) and item.get('status') == 'ok')]
    if not failed:
        return 0
    from apps.catchup.models import CatchUpRun

    def _describe(item):
        if isinstance(item, dict):
            return f"{item.get('ts_code')}={item.get('status')}"
        return f'legacy-result={str(item)[:40]}'

    detail = ', '.join(_describe(item) for item in failed[:20])
    CatchUpRun.objects.create(
        series='ohlcv_daily_dispatch',
        triggered_by=CatchUpRun.Trigger.BEAT,
        outcome=CatchUpRun.Outcome.PARTIAL,
        cause=CatchUpRun.Cause.TASK_FAILURE,
        units_done=len(previous) - len(failed),
        units_remaining=len(failed),
        detail=f'{len(failed)} of {len(previous)} asset syncs did not succeed: {detail}',
        finished_at=timezone.now(),
    )
    logger.warning('OHLCV dispatch: %d of %d asset syncs did not succeed: %s',
                   len(failed), len(previous), detail)
    return len(failed)


def _record_by_date_shortfall(result):
    """Record family failures from the by-date full-market summary, if any."""
    if result.get('status') == 'skipped':
        return 0  # precondition skip (pre-floor / non-open session): nothing failed
    failures = result.get('failures') or []
    if not failures:
        return 0
    from apps.catchup.models import CatchUpRun

    families = result.get('families') or {}
    failed_families = {
        failure.get('family') for failure in failures if isinstance(failure, dict)
    }
    total = len(families) or len(failures)
    units_done = sum(
        1 for name, info in families.items()
        if name not in failed_families
        and isinstance(info, dict) and info.get('status') == 'ok'
    )

    def _describe_family(failure):
        if isinstance(failure, dict):
            return f"{failure.get('family')}={str(failure.get('error', ''))[:80]}"
        return str(failure)[:80]

    detail = ', '.join(_describe_family(failure) for failure in failures[:20])
    trade_date = result.get('trade_date') or '?'
    CatchUpRun.objects.create(
        series='ohlcv_daily_dispatch',
        triggered_by=CatchUpRun.Trigger.BEAT,
        outcome=CatchUpRun.Outcome.PARTIAL,
        cause=CatchUpRun.Cause.TASK_FAILURE,
        units_done=units_done,
        units_remaining=len(failures),
        detail=f'{len(failures)} of {total} full-market families failed on {trade_date}: {detail}',
        finished_at=timezone.now(),
    )
    logger.warning('Full-market sync %s: %d of %d families failed: %s',
                   trade_date, len(failures), total, detail)
    return len(failures)


def _count_synced_assets(previous):
    """How many sync units the predecessor reported ok (list or by-date dict)."""
    if isinstance(previous, (list, tuple)):
        return sum(
            1 for item in previous
            if isinstance(item, dict) and item.get('status') == 'ok'
        )
    if isinstance(previous, dict):
        if previous.get('status') == 'skipped':
            return 0
        families = previous.get('families') or {}
        return sum(
            1 for info in families.values()
            if isinstance(info, dict) and info.get('status') == 'ok'
        )
    return 0


@shared_task(soft_time_limit=600, time_limit=660)
def refresh_pit_benchmarks_step(previous=None, target_date=None, ts_codes=None):
    """Post-sync chain link 1: refresh every PIT benchmark series for the day.

    ``previous`` comes first and defaults because celery hands a chain link its
    predecessor's return value as positional argument 0. The by-date chain head
    (``sync_full_market_by_date``) returns its summary dict there; the legacy
    per-asset chord path delivered a list of ``sync_asset_history`` results, and a
    bare chain has no predecessor at all -- all three shapes are accepted. A dict
    may be a ``status:'skipped'`` precondition result (pre-floor / non-open
    session); that is not a failure and writes no shortfall row. Every business
    argument is a kwarg for the same reason: a business positional would silently
    receive that value, and ``ts_codes`` would quietly become the wrong thing.

    What it returns is the chain's envelope, so it holds JSON scalars only
    (``CELERY_TASK_SERIALIZER`` is json). ``ts_codes`` is the dispatcher's own current
    union -- the exact assets whose bars the head just wrote, and the only narrowing
    the fan-outs behind it can trust. Re-deriving it from
    ``effective_universe_tradeable_assets`` would return model objects, full-scan
    ``OHLCV.date`` and raise ``PITMembershipCoverageError`` when membership coverage is
    short, turning "stale data" into "the whole derived layer is down".

    600 s / 660 s over the global pair, mirroring ``sync_etf_daily_recent``: three
    incremental specs of local compute, but a series with no rows yet builds its seed
    from scratch.
    """
    as_of = _resolve_target_date(target_date)
    refreshed_series = []
    for spec_index_codes, spec_policy, spec_code in ACTIVE_PIT_BENCHMARK_SPECS:
        result = refresh_latest_point_in_time_union_benchmark(
            target_date=as_of.isoformat(),
            index_codes=spec_index_codes,
            policy=spec_policy,
            benchmark_code=spec_code,
        )
        refreshed_series.append(f"{result.get('benchmark_code')}={result.get('refresh_mode')}")
    return {
        'target_date': as_of.isoformat(),
        'ts_codes': [str(ts_code) for ts_code in (ts_codes or ())],
        'synced_assets': _count_synced_assets(previous),
        'sync_failures': _record_sync_shortfall(previous),
        'pit_benchmarks': ', '.join(refreshed_series),
    }


def _post_sync_chain(as_of, ts_codes):
    """The nightly sync as one dependency-ordered chain, one step per link.

    The head is the by-date full-market sync (five TuShare calls for the whole market
    instead of ~500 per-asset chords), immutable so a warmup chord's header results
    cannot clobber its business kwargs; its summary dict flows to the first post-sync
    step as ``previous``. The warmup-only chord that precedes it on nights with new
    pre-floor entrants is built by ``sync_daily_a_shares``.

    It used to be a single task holding five inline calls, which meant one 1800 s
    budget shared by all of them and one exception losing the rest: a slow indicator
    fan-out starved the signal and factor steps, and only the whole-task timeout ever
    reported it. A chain gives every step its own limit and its own failure line.

    No ``group`` anywhere: a group inside a chain becomes a chord, and a chord barrier
    is what silently lost the 2026-11-08 night -- one header task's Redis
    ``ConnectionError`` raised ``ChordError`` and the callback was never delivered.

    ``chain`` is safe under ``CELERY_TASK_IGNORE_RESULT=True`` because ``trace.py``
    hands the predecessor's in-process return value straight to the next link instead
    of reading it back from the result backend, so no result is stored for any link.

    The order is load-bearing. ``calculate_factor_scores_step`` reads
    ``CapitalFlowSnapshot`` (apps/factors/tasks.py, ``latest_flows``), so the head
    passes ``derive_capital_flow=False`` and the derivation stays last as the
    provider-free ``derive_capital_flow_step`` -- preserving the exact old ordering
    where factor scores saw the previous session's derived rows, and keeping the
    expensive leg off the critical path (see ``derive_capital_flow_step``).
    """
    iso_date = _resolve_target_date(as_of).isoformat()
    return chain(
        sync_full_market_by_date.si(target_date=iso_date, derive_capital_flow=False),
        refresh_pit_benchmarks_step.s(target_date=iso_date, ts_codes=list(ts_codes)),
        calculate_indicators_step.s(target_date=iso_date),
        calculate_signals_step.s(target_date=iso_date),
        calculate_factor_scores_step.s(target_date=iso_date),
        derive_capital_flow_step.s(target_date=iso_date),
    )


def sync_recent_namechanges(today, lookback_days=60):
    """Trailing-window namechange refresh + ST divergence check (B2, no new beat row).

    Runs inside the existing daily dispatcher. Ingests through the shared
    look-ahead gate, rebuilds touched assets' intervals, and logs (never fails
    the dispatch on) divergences between open ST intervals and current names.
    """
    from apps.markets.models import AssetSTInterval
    from apps.markets.price_limits import is_st_name
    from apps.markets.st_history import ingest_namechange_records, rebuild_asset_st_intervals

    token = getattr(settings, 'TUSHARE_TOKEN', None)
    if not token:
        return {'rows_stored': 0, 'quarantined': 0, 'divergences': 0}
    pro = ts.pro_api(token)
    start = today - timedelta(days=lookback_days)
    frame = pro.namechange(start_date=start.strftime('%Y%m%d'), end_date=today.strftime('%Y%m%d'))
    records = [] if frame is None or frame.empty else frame.to_dict('records')
    asset_map = dict(Asset.objects.values_list('ts_code', 'id'))
    stored, quarantined, touched = ingest_namechange_records(records, asset_map)
    for asset_id in sorted(touched):
        with transaction.atomic():
            rebuild_asset_st_intervals(asset_id)
    open_ids = set(AssetSTInterval.objects.filter(end_date__isnull=True).values_list('asset_id', flat=True))
    check_ids = open_ids | touched
    names = dict(Asset.objects.filter(id__in=check_ids).values_list('id', 'name'))
    divergences = sum(1 for aid, name in names.items() if (aid in open_ids) != is_st_name(name))
    if divergences:
        print(f'WARNING: ST divergence check: {divergences} asset(s) disagree between intervals and current names')
    return {'rows_stored': stored, 'quarantined': len(quarantined), 'divergences': divergences}


@shared_task
def sync_daily_a_shares(target_date=None):
    """Dispatcher task: calendar/benchmark/membership syncs, then the by-date chain.

    The ~500-task per-asset OHLCV chord is gone: ``sync_full_market_by_date`` is the
    head of the post-sync chain and pulls every A-share's bars for the date in five
    cross-section calls. Suspensions are refreshed whole-market (same single provider
    call, no union filter). The only remaining per-asset chord is the pre-floor
    indicator warm-up for new current-union entrants, and when that list is empty
    the chain starts directly at the by-date task.
    """
    print("Starting CSI 500 synchronization dispatcher from TuShare...")

    try:
        today = _resolve_target_date(target_date)
        calendar_summary = sync_exchange_trading_calendar(
            exchange_codes=DEFAULT_TRADING_CALENDAR_EXCHANGE_CODES,
            start_date=today - timedelta(days=TRADING_CALENDAR_SYNC_LOOKBACK_DAYS),
            end_date=today,
        )
        benchmark_summary = sync_benchmark_index_history(
            index_codes=DEFAULT_INDEX_CODES,
            start_date=today - timedelta(days=30),
            end_date=today,
        )
        summary = sync_index_constituent_universe(
            index_codes=DEFAULT_MEMBERSHIP_INDEX_CODES,
            start_date=today - timedelta(days=30),
            end_date=today,
            dispatch_assets=False,
            force_floor_backfill=False,
        )
        if summary['current_union_count'] == 0:
            return 'Dispatch failed: no CSI 500 constituents from TuShare.'

        # Whole-market: sync_asset_suspensions with ts_codes=None covers every Asset,
        # at the same one suspend_d provider call as the old union-filtered pull.
        suspension_summary = sync_asset_suspensions(
            start_date=today,
            end_date=today,
            ts_codes=None,
        )

        namechange_summary = sync_recent_namechanges(today)

        current_union_ts_codes = summary.get('current_union_ts_codes', [])
        asset_map = Asset.objects.in_bulk(current_union_ts_codes, field_name='ts_code')
        warmup_signatures = _build_asset_history_warmup_signatures(
            asset_map,
            summary.get('new_current_union_ts_codes', []),
            today,
        )

        body = _post_sync_chain(today, current_union_ts_codes)
        if warmup_signatures:
            chord(warmup_signatures)(body)
        else:
            body.apply_async()

        print(
            f"Fetched current constituents: union={summary['current_union_count']} overlap={summary['overlap_count']} "
            f"counts={summary['current_constituent_counts']}"
        )
        print(
            f"Synchronized benchmark series: latest_trade_dates={benchmark_summary['latest_trade_dates']} "
            f"rows_written={benchmark_summary['rows_written']}"
        )
        print(
            f"Synchronized official calendars: latest_trade_dates={calendar_summary['latest_trade_dates']} "
            f"rows_written={calendar_summary['rows_written']}"
        )
        print(
            f"Synchronized suspension days: rows_written={suspension_summary['rows_written']} "
            f"full_day_rows={suspension_summary['full_day_rows']}"
        )
        print(
            f"Refreshed namechanges: rows_stored={namechange_summary['rows_stored']} "
            f"quarantined={namechange_summary['quarantined']} divergences={namechange_summary['divergences']}"
        )
        print(
            f"Queued {len(warmup_signatures)} warmup repair(s) before the by-date synced post-sync chain."
        )
        return (
            f"Queued post-sync refresh at {timezone.now()} with {len(warmup_signatures)} warmup repair(s); "
            f"calendar_rows={calendar_summary['rows_written']}; suspension_rows={suspension_summary['rows_written']}"
        )

    except Exception as e:
        print(f"An unexpected error occurred during dispatch: {e}")
        return f"Dispatch failed: {str(e)}"


@shared_task(soft_time_limit=900, time_limit=1000)
def sync_full_market_by_date(target_date=None, derive_capital_flow=None):
    """Nightly whole-market sync for one session, by trade date (5 provider calls).

    The target resolves the way the dispatcher resolves its session: an explicit
    ``target_date`` wins; otherwise the newest open date on
    ``ExchangeTradingCalendar`` on or before today (distinct dates across SSE/SZSE).
    A resolved or explicit date that is not an open session -- or is before
    ``HISTORICAL_DATA_FLOOR`` -- returns the skipped summary from
    ``sync_full_market_date`` without spending quota or building a provider client.

    ``derive_capital_flow`` is forwarded to ``sync_full_market_date``; the nightly
    chain passes ``False`` because its last link derives ``CapitalFlowSnapshot``
    after factor scores (preserving the old ordering), while the standalone/manual
    invocation keeps the default (derive iff moneyflow and margin are requested).

    Family-level failures are returned in the summary's ``failures`` list, never
    raised: the caller (the post-sync chain callback) records the shortfall from it.
    """
    from apps.core.tushare_client import pro as tushare_pro
    from apps.markets.full_market_sync import (
        is_open_session,
        latest_open_session,
        sync_full_market_date,
    )

    today = timezone.now().date()
    if target_date:
        resolved_date = _resolve_target_date(target_date)
    else:
        resolved_date = latest_open_session(as_of=today) or today
    if not is_open_session(resolved_date):
        # Precondition skip: sync_full_market_date returns the skipped summary
        # before resolving ``pro``, so no token or provider client is needed here.
        return sync_full_market_date(resolved_date, derive_capital_flow=derive_capital_flow)
    return sync_full_market_date(
        resolved_date, pro=tushare_pro(), derive_capital_flow=derive_capital_flow,
    )


@shared_task
def sync_monthly_index_memberships():
    """
    Refresh benchmark memberships at month open and enqueue history syncs only for
    assets whose current managed membership changed.
    """
    print("Starting monthly CSI 500 membership refresh from TuShare...")

    try:
        today = timezone.now().date()
        summary = sync_index_constituent_universe(
            index_codes=DEFAULT_MEMBERSHIP_INDEX_CODES,
            start_date=today - timedelta(days=MONTHLY_INDEX_SYNC_LOOKBACK_DAYS),
            end_date=today,
            dispatch_assets=True,
            force_floor_backfill=False,
            dispatch_changed_assets_only=True,
        )
        if summary['current_union_count'] == 0:
            return 'Monthly membership sync failed: no CSI 500 constituents from TuShare.'

        print(
            f"Refreshed current constituents: union={summary['current_union_count']} overlap={summary['overlap_count']} "
            f"counts={summary['current_constituent_counts']}"
        )
        print(f"Dispatched {summary['dispatched_assets']} membership-change sync tasks.")
        return f"Dispatched {summary['dispatched_assets']} membership-change tasks at {timezone.now()}"

    except Exception as e:
        print(f"An unexpected error occurred during monthly membership refresh: {e}")
        return f"Monthly membership sync failed: {str(e)}"


@shared_task
def sync_official_benchmark_index_history(index_codes=None, start_date=None, end_date=None):
    summary = sync_benchmark_index_history(index_codes=index_codes, start_date=start_date, end_date=end_date)
    return (
        f"Synchronized official benchmark history for {', '.join(summary['index_codes'])}; "
        f"window={summary['start_date']}..{summary['end_date']}; rows_written={summary['rows_written']}"
    )

