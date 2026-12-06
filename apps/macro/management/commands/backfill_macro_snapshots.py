from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import sleep

import pandas as pd
import tushare as ts
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.core.date_floor import get_historical_data_floor
from apps.macro.models import MacroSnapshot
from apps.macro.providers import (
    FXCM_USDOLLAR_TUSHARE_CODES,
    MACRO_FIELDS,
    YIELD_TENOR_SPECS,
    _pick_value,
    _sleep_if_needed,
    build_monthly_yield_points,
    call_tushare_with_retries,
    extract_pmi_month,
    extract_fx_quote,
    fetch_macro_snapshot_from_akshare,
    normalize_fxcm_usdollar_quote,
    normalize_cny_usd_from_usd_quote,
)
from apps.macro.providers import (
    YIELD_SOURCE_CHINABOND,
    fetch_chinabond_yield_frame,
    monthly_yield_points_from_chinabond_frame,
)
from apps.macro.tasks import refresh_current_market_context


CSV_YIELD_MONTH_END = date(2016, 6, 1)
TUSHARE_YIELD_MONTH_START = date(2016, 7, 1)
CSV_YIELD_SOURCE = 'chinabond_gov_yield_csv'
CSV_CNY_USD_MONTH_END = date(2012, 2, 1)
CSV_CNY_USD_SOURCE = 'yahoo_cnyusd_monthly_csv'
CSV_YIELD_COLUMN_SPECS = (
    ('6M', 0.5, 'cn6m_yield', 'yield_6m'),
    ('1Y', 1, 'cn1y_yield', 'yield_1y'),
    ('3Y', 3, 'cn3y_yield', 'yield_3y'),
    ('5Y', 5, 'cn5y_yield', 'yield_5y'),
    ('7Y', 7, 'cn7y_yield', 'yield_7y'),
    ('10Y', 10, 'cn10y_yield', 'yield_10y'),
    ('30Y', 30, 'cn30y_yield', 'yield_30y'),
)

# The columns the monthly TuShare pass can write. Yields are excluded on purpose: they are
# written by the CSV / ChinaBond passes, where every point is already addressed by month.
NON_YIELD_FIELDS = (
    'fxcm_usdollar',
    'cny_usd',
    'pmi_manufacturing',
    'pmi_non_manufacturing',
    'cpi_yoy',
    'ppi_yoy',
)

# Which fetched series a non-yield column comes from: (map key, sub-key or None).
FIELD_SOURCE_GROUP = {
    'fxcm_usdollar': ('fxcm_usdollar', None),
    'cny_usd': ('cny_usd', None),
    'pmi_manufacturing': ('pmi', 'pmi_manufacturing'),
    'pmi_non_manufacturing': ('pmi', 'pmi_non_manufacturing'),
    'cpi_yoy': ('cpi', None),
    'ppi_yoy': ('ppi', None),
}


def _parse_date(value, name):
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise CommandError(f'Invalid {name}: {value}. Expected YYYY-MM-DD.') from exc


def _month_start_iter(start_date, end_date):
    cursor = start_date.replace(day=1)
    end_month = end_date.replace(day=1)
    while cursor <= end_month:
        yield cursor
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)


def _month_window_end(start_month, months_per_window):
    month_index = (start_month.year * 12 + start_month.month - 1) + max(int(months_per_window), 1) - 1
    year = month_index // 12
    month = month_index % 12 + 1
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - pd.Timedelta(days=1)


def _iter_fetch_windows(start_date, end_date, months_per_window=36):
    cursor = start_date.replace(day=1)
    final_date = end_date
    while cursor <= final_date:
        window_end = min(_month_window_end(cursor, months_per_window), final_date)
        yield cursor, window_end
        next_month = window_end.replace(day=1)
        if next_month.month == 12:
            cursor = date(next_month.year + 1, 1, 1)
        else:
            cursor = date(next_month.year, next_month.month + 1, 1)


def _to_decimal(value):
    if value in (None, '', 'nan'):
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    try:
        return str(value)
    except Exception:
        return None


def _next_month_start(month_date):
    if month_date.month == 12:
        return date(month_date.year + 1, 1, 1)
    return date(month_date.year, month_date.month + 1, 1)


def _month_start_from_token(token):
    value = str(token or '').strip()
    if len(value) < 6:
        return None
    try:
        return date(int(value[:4]), int(value[4:6]), 1)
    except ValueError:
        return None


def _yield_sleep_if_needed(delay_seconds):
    delay = float(delay_seconds or 0)
    if delay > 0:
        sleep(delay)


class Command(BaseCommand):
    help = 'Backfill MacroSnapshot monthly data from TuShare plus historical ChinaBond yield CSV, with AkShare fallback.'

    def add_arguments(self, parser):
        parser.add_argument('--start-date', default=get_historical_data_floor().isoformat())
        parser.add_argument('--end-date', default=timezone.localdate().isoformat())
        parser.add_argument(
            '--disable-fallback',
            action='store_true',
            help=(
                'Never consult the AkShare fallback. Normalised runs must pass this: the fallback '
                'answers with the newest published value and cannot be addressed to a month, so '
                'anything it returns is rejectable.'
            ),
        )
        parser.add_argument('--resume-yields', action='store_true')
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help=(
                'Print the planned per-row, per-column before -> after diff and write nothing. '
                'No row is created, and no yield point is persisted.'
            ),
        )
        parser.add_argument(
            '--only-fields',
            default=None,
            help=(
                'Comma separated column whitelist. Columns outside it are neither fetched, '
                'nor computed, nor written. Default: every column.'
            ),
        )

    def _yield_window_months(self):
        return max(int(getattr(settings, 'MACRO_YIELD_BACKFILL_WINDOW_MONTHS', 36) or 36), 1)

    def _yield_retry_attempts(self):
        return max(int(getattr(settings, 'MACRO_YIELD_BACKFILL_MAX_RETRIES', 3) or 3), 1)

    def _yield_retry_sleep_seconds(self):
        return float(getattr(settings, 'MACRO_YIELD_BACKFILL_RETRY_SLEEP_SECONDS', 65.0) or 65.0)

    def _yield_call_sleep_seconds(self):
        return float(getattr(settings, 'MACRO_YIELD_BACKFILL_CALL_SLEEP_SECONDS', 31.0) or 0)

    def _csv_yield_history_path(self):
        configured_path = getattr(settings, 'MACRO_YIELD_CSV_PATH', None)
        if configured_path:
            return Path(configured_path)
        return Path(settings.BASE_DIR) / 'source_data' / 'CGBYieldCurve_2010to2016.csv'

    def _csv_cny_usd_history_path(self):
        configured_path = getattr(settings, 'MACRO_CNYUSD_CSV_PATH', None)
        if configured_path:
            return Path(configured_path)
        return Path(settings.BASE_DIR) / 'source_data' / 'cnyusd_yahoo_201001to201202.csv'

    def _yield_resume_start(self, field_name, start_date, end_date, resume_yields):
        start_month = start_date.replace(day=1)
        if not resume_yields:
            return start_month

        last_completed = (
            MacroSnapshot.objects
            .filter(date__gte=start_month, date__lte=end_date.replace(day=1))
            .exclude(**{field_name: None})
            .order_by('-date')
            .values_list('date', flat=True)
            .first()
        )
        if last_completed is None:
            return start_month

        next_month = _next_month_start(last_completed)
        if next_month > end_date.replace(day=1):
            return None
        return max(next_month, start_month)

    def _resolve_only_fields(self, only_fields):
        """Turn ``--only-fields`` into a set, or ``None`` for "every column"."""
        raw = only_fields
        if isinstance(raw, str):
            raw = [token for token in (part.strip() for part in raw.split(',')) if token]
        if not raw:
            return None

        requested = [str(token).strip() for token in raw if str(token).strip()]
        unknown = [token for token in requested if token not in MACRO_FIELDS]
        if unknown:
            raise CommandError(
                f'Unknown --only-fields column(s): {", ".join(sorted(unknown))}. '
                f'Allowed columns: {", ".join(MACRO_FIELDS)}.'
            )
        return set(requested)

    @staticmethod
    def _field_allowed(field, allowed_fields):
        return allowed_fields is None or field in allowed_fields

    @staticmethod
    def _assert_month(column, expected_month, fetched_month):
        """Refuse to write a value that was not proven to belong to ``expected_month``.

        This is the guard that the 2026-12-05 incident needed: a stale run wrote the newest
        published value into a historical row because nothing compared the month of the source
        row with the month of the destination row.
        """
        if expected_month == fetched_month:
            return
        raise CommandError(
            f'Month mismatch for column {column}: expected {expected_month}, '
            f'fetched {fetched_month or "unknown"}. Nothing was written for that month.'
        )

    def _assert_rows_in_window(self, column, frame, start_month, end_month, month_of):
        """Fail closed when the provider returns rows outside the window it was asked for.

        ``start_m``/``end_m`` are a request, not a promise: if the vendor ignores them and
        answers with the newest row, that row's month cannot be attributed to any month in the
        window, so the whole fetch is untrustworthy.
        """
        if frame is None or getattr(frame, 'empty', True):
            return

        for row in frame.to_dict(orient='records'):
            row_month = month_of(row)
            if not row_month:
                continue
            if not (start_month <= row_month <= end_month):
                raise CommandError(
                    f'Month mismatch for column {column}: the provider was asked for '
                    f'{start_month}..{end_month} but returned {row_month}. '
                    f'Refusing to attribute it to any month.'
                )

    def _yield_map_value(self, field, month, maps):
        key, sub_key = FIELD_SOURCE_GROUP[field]
        value = (maps.get(key) or {}).get(month)
        if sub_key is not None and value is not None:
            value = value.get(sub_key)
        source_month = ((maps.get('source_months') or {}).get(key) or {}).get(month)
        return value, source_month

    def _value_for_month(self, field, month, maps):
        """Return the value for ``field`` at ``month``, asserting its provenance month.

        ``None`` means "no proven value", which is a legitimate outcome (the month may not be
        published yet). A non-``None`` value is only returned when the source row's own month
        equals the destination month.
        """
        value, source_month = self._yield_map_value(field, month, maps)
        if value is None:
            return None
        # Fail closed: an unrecorded provenance is not a proof of the month.
        self._assert_month(field, month, source_month)
        return value

    @staticmethod
    def _proven_fallback_month(payload, field):
        """The month an AkShare payload claims for ``field``, or ``None`` if it claims none.

        The custom provider never answers for a month (it reads ``iloc[-1]``), so today this
        returns ``None`` for every column and nothing is filled. The ``month`` /
        ``field_months`` keys are honoured so a month-aware payload can be accepted once the
        provider grows one.
        """
        metadata = (payload or {}).get('metadata') or {}
        field_months = metadata.get('field_months') or {}
        if field in field_months:
            claimed = field_months.get(field)
        else:
            claimed = metadata.get('month', (payload or {}).get('month'))
        claimed = str(claimed).replace('-', '') if claimed else ''
        return claimed[:6] if len(claimed) >= 6 else None

    def _persist_yield_points(
        self, field_name, retry_key, curve_term, points, retry_metadata,
        *, source='tushare_yc_cb', dry_run=False,
    ):
        updated = 0
        retry_count = int((retry_metadata.get('retries') or {}).get(retry_key, 0) or 0)
        retry_messages = list((retry_metadata.get('retry_errors') or {}).get(retry_key, []))

        for month, point in points.items():
            month_date = _month_start_from_token(month)
            if month_date is None:
                continue

            if dry_run:
                # Read-only: a dry run must not create the row it is only describing.
                snapshot = MacroSnapshot.objects.filter(date=month_date).first()
                created = snapshot is None
                if created:
                    snapshot = MacroSnapshot(date=month_date, metadata={})
            else:
                snapshot, created = MacroSnapshot.objects.get_or_create(date=month_date, defaults={'metadata': {}})
            metadata = dict(snapshot.metadata or {})
            yield_sources = dict(metadata.get('yield_sources') or {})
            yield_sources[field_name] = {
                'source': source,
                'curve_term': curve_term,
                'trade_date': point.get('trade_date'),
            }
            if point.get('curve_type'):
                yield_sources[field_name]['curve_type'] = point['curve_type']
            metadata['yield_sources'] = yield_sources

            retries = dict(metadata.get('retries') or {})
            if retry_count:
                retries[retry_key] = int(retries.get(retry_key, 0) or 0) + retry_count
            if retries:
                metadata['retries'] = retries

            retry_errors = dict(metadata.get('retry_errors') or {})
            if retry_messages:
                merged_messages = list(retry_errors.get(retry_key) or [])
                for message in retry_messages:
                    if message not in merged_messages:
                        merged_messages.append(message)
                retry_errors[retry_key] = merged_messages
            if retry_errors:
                metadata['retry_errors'] = retry_errors

            has_changed = getattr(snapshot, field_name) != point['yield'] or snapshot.metadata != metadata
            if not has_changed:
                continue

            before = getattr(snapshot, field_name)
            if dry_run:
                self.stdout.write(
                    f'[dry-run] {month_date.isoformat()} {"(new row)" if created else ""} '
                    f'{field_name}: {before if before is not None else "(null)"} -> {point["yield"]}'
                )
            else:
                setattr(snapshot, field_name, point['yield'])
                snapshot.metadata = metadata
                snapshot.save(update_fields=[field_name, 'metadata', 'updated_at'])
            updated += 1

        return updated

    def _backfill_csv_yields(self, start_date, end_date, resume_yields=False, allowed_fields=None, dry_run=False):
        csv_end = min(end_date.replace(day=1), CSV_YIELD_MONTH_END)
        if start_date.replace(day=1) > csv_end:
            return 0

        csv_path = self._csv_yield_history_path()
        if not csv_path.exists():
            raise CommandError(f'Historical yield CSV not found: {csv_path}')

        yield_df = pd.read_csv(csv_path)
        if yield_df is None or yield_df.empty:
            return 0

        working = yield_df.copy()
        working['trade_date'] = pd.to_datetime(working.get('Date'), format='%Y/%m/%d', errors='coerce')
        working = working.dropna(subset=['trade_date']).sort_values('trade_date')
        updated = 0

        for column_name, curve_term, field_name, retry_key in CSV_YIELD_COLUMN_SPECS:
            if not self._field_allowed(field_name, allowed_fields):
                continue
            term_start = self._yield_resume_start(field_name, start_date, csv_end, resume_yields)
            if term_start is None:
                continue
            if column_name not in working.columns:
                continue

            points_df = working[['trade_date', column_name]].rename(columns={column_name: 'yield'}).copy()
            points_df['trade_date'] = points_df['trade_date'].dt.strftime('%Y%m%d')
            monthly_points = build_monthly_yield_points(points_df)
            filtered_points = {
                month: point
                for month, point in monthly_points.items()
                if term_start.strftime('%Y%m') <= month <= csv_end.strftime('%Y%m')
            }
            updated += self._persist_yield_points(
                field_name,
                retry_key,
                curve_term,
                filtered_points,
                {},
                source=CSV_YIELD_SOURCE,
                dry_run=dry_run,
            )

        return updated

    def _load_csv_cny_usd_monthly_map(self, start_date, end_date):
        csv_end = min(end_date.replace(day=1), CSV_CNY_USD_MONTH_END)
        if start_date.replace(day=1) > csv_end:
            return {}, {}

        csv_path = self._csv_cny_usd_history_path()
        if not csv_path.exists():
            raise CommandError(f'Historical CNY/USD CSV not found: {csv_path}')

        cny_df = pd.read_csv(csv_path)
        if cny_df is None or cny_df.empty:
            return {}, {}

        working = cny_df.copy()
        working.columns = [str(column).strip() for column in working.columns]
        working['month_date'] = pd.to_datetime(working['month'].astype(str) + '-01', format='%Y-%m-%d', errors='coerce')
        working = working.dropna(subset=['month_date']).sort_values('month_date')

        monthly_values = {}
        monthly_sources = {}
        start_month = start_date.strftime('%Y%m')
        end_month = csv_end.strftime('%Y%m')

        for row in working.to_dict(orient='records'):
            month_date = row.get('month_date')
            if month_date is None:
                continue

            month = month_date.strftime('%Y%m')
            if not (start_month <= month <= end_month):
                continue

            month_open = _to_decimal(row.get('open'))
            if month_open is None:
                continue

            monthly_values[month] = month_open
            monthly_sources[month] = {
                'source': CSV_CNY_USD_SOURCE,
                'quote_field': 'open',
                'trade_month': month,
            }

        return monthly_values, monthly_sources

    def _backfill_chinabond_yields(
        self, start_date, end_date, resume_yields=False, allowed_fields=None, dry_run=False,
    ):
        """Backfill the curve from 中国债券信息网 (via akshare).

        The provider rejects windows of a year or longer, and ``_month_window_end`` returns an
        inclusive month end, so the configured window is clamped to 11 months. The loop is
        window-outer: one fetch answers all seven tenors, where the TuShare band needed one call
        per tenor per window.
        """
        if allowed_fields is not None and not any(
            field_name in allowed_fields for _, field_name, _ in YIELD_TENOR_SPECS
        ):
            return 0, 0
        if end_date.replace(day=1) < TUSHARE_YIELD_MONTH_START:
            return 0, 0

        updated = 0
        windows_completed = 0
        curve_start_date = max(start_date.replace(day=1), TUSHARE_YIELD_MONTH_START)
        months_per_window = min(self._yield_window_months(), 11)

        for window_start, window_end in _iter_fetch_windows(
            curve_start_date,
            end_date,
            months_per_window=months_per_window,
        ):
            retry_metadata = {'retries': {}, 'retry_errors': {}}
            frame = fetch_chinabond_yield_frame(
                window_start.strftime('%Y%m%d'), window_end.strftime('%Y%m%d'),
            )
            _yield_sleep_if_needed(self._yield_call_sleep_seconds())

            monthly_by_field = monthly_yield_points_from_chinabond_frame(frame)
            for curve_term, field_name, retry_key in YIELD_TENOR_SPECS:
                if not self._field_allowed(field_name, allowed_fields):
                    continue
                term_start = self._yield_resume_start(
                    field_name, curve_start_date, end_date, resume_yields,
                )
                if term_start is None:
                    continue
                filtered_points = {
                    month: point
                    for month, point in (monthly_by_field.get(field_name) or {}).items()
                    if term_start.strftime('%Y%m') <= month <= end_date.strftime('%Y%m')
                }
                updated += self._persist_yield_points(
                    field_name, retry_key, curve_term, filtered_points, retry_metadata,
                    source=YIELD_SOURCE_CHINABOND,
                    dry_run=dry_run,
                )
            windows_completed += 1

        return updated, windows_completed

    def _fetch_tushare_monthly_maps(self, start_date, end_date, allowed_fields=None):
        token = getattr(settings, 'TUSHARE_TOKEN', None)
        if not token:
            raise CommandError('TUSHARE_TOKEN is not configured.')

        pro = ts.pro_api(token)
        start_month = start_date.strftime('%Y%m')
        end_month = end_date.strftime('%Y%m')

        maps = {
            'cpi': {},
            'ppi': {},
            'pmi': {},
            'fxcm_usdollar': {},
            'cny_usd': {},
            # Provenance: the row month that supplied maps[group][month]. The write pass
            # refuses any value whose provenance is not the destination month.
            'source_months': {
                'cpi': {},
                'ppi': {},
                'pmi': {},
                'fxcm_usdollar': {},
                'cny_usd': {},
            },
            'fx_sources': {
                'fxcm_usdollar': {},
                'cny_usd': {},
            },
            'errors': {},
            'retries': {},
            'retry_errors': {},
        }

        if self._field_allowed('cny_usd', allowed_fields):
            csv_cny_usd_values, csv_cny_usd_sources = self._load_csv_cny_usd_monthly_map(start_date, end_date)
            maps['cny_usd'].update(csv_cny_usd_values)
            maps['source_months']['cny_usd'].update({month: month for month in csv_cny_usd_values})
            maps['fx_sources']['cny_usd'].update(csv_cny_usd_sources)

        if self._field_allowed('cpi_yoy', allowed_fields):
            cpi_df = None
            try:
                # start_m/end_m are passed through to TuShare as a single-month..month range.
                # A comma separated m= is not used: it returns an empty frame.
                cpi_df = call_tushare_with_retries(
                    lambda: pro.cn_cpi(start_m=start_month, end_m=end_month, limit=5000),
                    metadata=maps,
                    error_key='cpi',
                )
                _sleep_if_needed()
            except Exception as exc:
                maps['errors']['cpi'] = str(exc)
            self._assert_rows_in_window(
                'cpi_yoy', cpi_df, start_month, end_month,
                month_of=lambda row: str(row.get('month') or ''),
            )
            if cpi_df is not None and not cpi_df.empty:
                for row in cpi_df.to_dict(orient='records'):
                    month = str(row.get('month') or '')
                    if start_month <= month <= end_month:
                        maps['cpi'][month] = _to_decimal(row.get('nt_yoy'))
                        maps['source_months']['cpi'][month] = month

        if self._field_allowed('ppi_yoy', allowed_fields):
            ppi_df = None
            try:
                ppi_df = call_tushare_with_retries(
                    lambda: pro.cn_ppi(start_m=start_month, end_m=end_month, limit=5000),
                    metadata=maps,
                    error_key='ppi',
                )
                _sleep_if_needed()
            except Exception as exc:
                maps['errors']['ppi'] = str(exc)
            self._assert_rows_in_window(
                'ppi_yoy', ppi_df, start_month, end_month,
                month_of=lambda row: str(row.get('month') or ''),
            )
            if ppi_df is not None and not ppi_df.empty:
                for row in ppi_df.to_dict(orient='records'):
                    month = str(row.get('month') or '')
                    if start_month <= month <= end_month:
                        maps['ppi'][month] = _to_decimal(row.get('ppi_yoy'))
                        maps['source_months']['ppi'][month] = month

        if (
            self._field_allowed('pmi_manufacturing', allowed_fields)
            or self._field_allowed('pmi_non_manufacturing', allowed_fields)
        ):
            pmi_df = None
            try:
                pmi_df = call_tushare_with_retries(
                    lambda: pro.cn_pmi(start_m=start_month, end_m=end_month, limit=5000),
                    metadata=maps,
                    error_key='pmi',
                )
                _sleep_if_needed()
            except Exception as exc:
                maps['errors']['pmi'] = str(exc)

            def _pmi_month(row):
                month_dt = extract_pmi_month(row)
                return month_dt.strftime('%Y%m') if month_dt is not None else ''

            self._assert_rows_in_window('pmi_manufacturing', pmi_df, start_month, end_month, month_of=_pmi_month)
            if pmi_df is not None and not pmi_df.empty:
                for row in pmi_df.to_dict(orient='records'):
                    month = _pmi_month(row)
                    if month and start_month <= month <= end_month:
                        maps['pmi'][month] = {
                            'pmi_manufacturing': _to_decimal(_pick_value(row, ['PMI010000'])),
                            'pmi_non_manufacturing': _to_decimal(_pick_value(row, ['PMI020100'])),
                        }
                        maps['source_months']['pmi'][month] = month

        fx_specs = [
            ('fxcm_usdollar', FXCM_USDOLLAR_TUSHARE_CODES, normalize_fxcm_usdollar_quote),
            ('cny_usd', ['USDCNH.FXCM'], normalize_cny_usd_from_usd_quote),
        ]
        csv_cny_usd_month_end = CSV_CNY_USD_MONTH_END.strftime('%Y%m')
        for key, ts_codes, normalizer in fx_specs:
            if not self._field_allowed(key, allowed_fields):
                continue
            field_errors = []
            for ts_code in ts_codes:
                try:
                    for window_start, window_end in _iter_fetch_windows(start_date, end_date, months_per_window=36):
                        fx_df = call_tushare_with_retries(
                            lambda ts_code=ts_code, window_start=window_start, window_end=window_end: pro.fx_daily(
                                ts_code=ts_code,
                                start_date=window_start.strftime('%Y%m%d'),
                                end_date=window_end.strftime('%Y%m%d'),
                                limit=2000,
                            ),
                            metadata=maps,
                            error_key=f'{key}_{ts_code}',
                        )
                        _sleep_if_needed()
                        if fx_df is not None and not fx_df.empty:
                            fx_sorted = fx_df.sort_values('trade_date')
                            for row in fx_sorted.to_dict(orient='records'):
                                month = str(row.get('trade_date') or '')[:6]
                                if start_month <= month <= end_month:
                                    if key == 'cny_usd' and month <= csv_cny_usd_month_end and maps[key].get(month) is not None:
                                        continue

                                    close_value = extract_fx_quote(row)
                                    normalized_value = normalizer(close_value)
                                    if normalized_value is not None:
                                        maps[key][month] = _to_decimal(normalized_value)
                                        maps['source_months'][key][month] = month
                                        maps['fx_sources'][key][month] = {
                                            'source': 'tushare_fx_daily',
                                            'ts_code': ts_code,
                                            'trade_date': str(row.get('trade_date') or ''),
                                        }
                except Exception as exc:
                    field_errors.append(f'{ts_code}: {exc}')

            if not maps[key] and field_errors:
                maps['errors'][key] = '; '.join(field_errors)

        return maps

    @staticmethod
    def _same_value(left, right):
        if left is None or right is None:
            return left is None and right is None
        try:
            return Decimal(str(left)) == Decimal(str(right))
        except (InvalidOperation, ValueError, TypeError):
            return str(left) == str(right)

    @staticmethod
    def _format_value(value):
        return '(null)' if value is None else str(value)

    def _build_metadata(self, base_metadata, month, maps, allowed_fields):
        preserved_retries = {
            key: value
            for key, value in dict(base_metadata.get('retries') or {}).items()
            if str(key).startswith('yield_')
        }
        preserved_retry_errors = {
            key: value
            for key, value in dict(base_metadata.get('retry_errors') or {}).items()
            if str(key).startswith('yield_')
        }
        metadata = dict(base_metadata)
        metadata.pop('fallback_source', None)
        metadata.pop('fallback_fields', None)
        metadata.pop('fallback_payload', None)
        metadata['source'] = 'tushare'
        metadata['month'] = month
        # Provenance for every whitelisted non-yield column this run could prove: the live
        # sync records the same key, and ``macro_month_alignment`` treats it as the
        # invariant's source of truth. A column whose source month is not this row's month
        # is removed rather than carried over.
        field_months = dict(metadata.get('field_months') or {})
        for field in NON_YIELD_FIELDS:
            if not self._field_allowed(field, allowed_fields):
                continue
            key, _sub_key = FIELD_SOURCE_GROUP[field]
            source_month = ((maps.get('source_months') or {}).get(key) or {}).get(month)
            if source_month == month:
                field_months[field] = month
            else:
                field_months.pop(field, None)
        if field_months:
            metadata['field_months'] = field_months
        else:
            metadata.pop('field_months', None)
        metadata['errors'] = maps['errors']
        field_sources = dict(metadata.get('field_sources') or {})
        fx_sources = dict(metadata.get('fx_sources') or {})
        for fx_field in ('fxcm_usdollar', 'cny_usd'):
            if not self._field_allowed(fx_field, allowed_fields):
                # Out of the whitelist: leave whatever the row already recorded untouched.
                continue
            source_metadata = ((maps.get('fx_sources') or {}).get(fx_field) or {}).get(month)
            if source_metadata is None:
                field_sources.pop(fx_field, None)
                fx_sources.pop(fx_field, None)
                continue

            field_sources[fx_field] = source_metadata.get('source') or 'unknown'
            fx_sources[fx_field] = source_metadata
        if field_sources:
            metadata['field_sources'] = field_sources
        else:
            metadata.pop('field_sources', None)
        if fx_sources:
            metadata['fx_sources'] = fx_sources
        else:
            metadata.pop('fx_sources', None)
        retries = dict(preserved_retries)
        retries.update(maps['retries'])
        metadata['retries'] = retries
        retry_errors = dict(preserved_retry_errors)
        retry_errors.update(maps['retry_errors'])
        metadata['retry_errors'] = retry_errors
        return metadata

    def _print_month_diff(self, month_date, created, values, before, after_source, *, dry_run):
        label = 'new row' if created else 'existing row'
        prefix = '[dry-run] ' if dry_run else ''
        self.stdout.write(f'{prefix}{month_date.isoformat()} ({label})')
        for field, planned in values.items():
            old = before.get(field)
            new = planned if dry_run else getattr(after_source, field)
            marker = '' if not self._same_value(old, new) else '  [unchanged]'
            self.stdout.write(
                f'    {field}: {self._format_value(old)} -> {self._format_value(new)}{marker}'
            )

    def _write_month(self, month_date, maps, allowed_fields, *, dry_run, disable_fallback, latest_requested_month):
        """Write one month, all columns that are allowed, and only if the month is proven.

        The caller wraps this in ``transaction.atomic()``: everything here belongs to one month,
        so a failure on a later column must not leave the earlier columns of the same row behind.
        """
        month = month_date.strftime('%Y%m')
        if dry_run:
            # A dry run must not create the row it only describes.
            snapshot = MacroSnapshot.objects.filter(date=month_date).first()
            created = snapshot is None
            if created:
                snapshot = MacroSnapshot(date=month_date, metadata={})
        else:
            snapshot, created = MacroSnapshot.objects.get_or_create(
                date=month_date, defaults={'metadata': {}},
            )

        before = {field: getattr(snapshot, field) for field in NON_YIELD_FIELDS}
        metadata = self._build_metadata(dict(snapshot.metadata or {}), month, maps, allowed_fields)

        values = {}
        for field in NON_YIELD_FIELDS:
            if self._field_allowed(field, allowed_fields):
                values[field] = self._value_for_month(field, month, maps)

        fallback_called = False
        fallback_filled = []
        fallback_rejected = []
        missing_fields = [field for field, value in values.items() if value is None]
        if missing_fields and not disable_fallback and month_date == latest_requested_month:
            fallback_payload = fetch_macro_snapshot_from_akshare(snapshot_date=month_date) or {}
            fallback_called = True
            for field in missing_fields:
                if fallback_payload.get(field) is None:
                    continue
                claimed_month = self._proven_fallback_month(fallback_payload, field)
                if claimed_month is None:
                    # Unprovable: refuse to fill rather than guess, and name the column.
                    fallback_rejected.append(f'{field}@{month}(no month proof)')
                    continue
                # Provable but a different month is a contradiction, not a rejection.
                self._assert_month(field, month, claimed_month)
                values[field] = fallback_payload[field]
                fallback_filled.append(field)
            if fallback_filled:
                metadata['fallback_source'] = 'akshare'
                metadata['fallback_fields'] = fallback_filled
                metadata['fallback_payload'] = fallback_payload.get('metadata', {})

        update_fields = [
            field for field, value in values.items() if not self._same_value(before[field], value)
        ]
        for field in update_fields:
            setattr(snapshot, field, values[field])
        metadata_changed = dict(snapshot.metadata or {}) != metadata
        if metadata_changed:
            snapshot.metadata = metadata

        result = {
            'created': created,
            'changed': bool(update_fields) or metadata_changed,
            'fallback_called': fallback_called,
            'fallback_filled': fallback_filled,
            'fallback_rejected': fallback_rejected,
        }

        if dry_run:
            self._print_month_diff(month_date, created, values, before, snapshot, dry_run=True)
            return result

        if result['changed']:
            # Only the columns that actually change, plus the bookkeeping fields: a row that
            # already holds a good value must not be rewritten just because it was visited.
            snapshot.save(update_fields=update_fields + ['metadata', 'updated_at'])
            snapshot.refresh_from_db()
        self._print_month_diff(month_date, created, values, before, snapshot, dry_run=False)
        return result

    def handle(self, *args, **options):
        floor_date = get_historical_data_floor()
        start_date = max(_parse_date(options['start_date'], 'start-date'), floor_date)
        end_date = _parse_date(options['end_date'], 'end-date')
        if end_date < start_date:
            raise CommandError('end-date must be on or after start-date.')

        dry_run = bool(options.get('dry_run'))
        allowed_fields = self._resolve_only_fields(options.get('only_fields'))
        disable_fallback = bool(options.get('disable_fallback'))

        maps = self._fetch_tushare_monthly_maps(start_date, end_date, allowed_fields=allowed_fields)

        created_count = 0
        updated_count = 0
        fallback_count = 0
        csv_yield_updated_count = 0
        yield_updated_count = 0
        yield_window_count = 0
        rejected_notes = []
        latest_requested_month = end_date.replace(day=1)

        for month_date in _month_start_iter(start_date, end_date):
            try:
                with transaction.atomic():
                    result = self._write_month(
                        month_date,
                        maps,
                        allowed_fields,
                        dry_run=dry_run,
                        disable_fallback=disable_fallback,
                        latest_requested_month=latest_requested_month,
                    )
            except CommandError as exc:
                self.stderr.write(self.style.ERROR(
                    f'Backfill aborted at {month_date.isoformat()}: {exc} '
                    f'The whole month was rolled back; no partial write remains.'
                ))
                raise CommandError(
                    f'Backfill failed at {month_date.isoformat()}: {exc}'
                ) from exc
            except Exception as exc:  # noqa: BLE001 - re-raised as CommandError with the month named
                raise CommandError(
                    f'Backfill failed at {month_date.isoformat()}: the month was rolled back ({exc}).'
                ) from exc

            if result['created']:
                created_count += 1
            elif result['changed']:
                updated_count += 1
            if result['fallback_called']:
                fallback_count += 1
            rejected_notes.extend(result['fallback_rejected'])

        csv_yield_updated_count = self._backfill_csv_yields(
            start_date,
            end_date,
            resume_yields=options['resume_yields'],
            allowed_fields=allowed_fields,
            dry_run=dry_run,
        )
        yield_updated_count, yield_window_count = self._backfill_chinabond_yields(
            start_date,
            end_date,
            resume_yields=options['resume_yields'],
            allowed_fields=allowed_fields,
            dry_run=dry_run,
        )

        if not dry_run:
            latest = MacroSnapshot.objects.order_by('-date').first()
            latest_id = getattr(latest, 'id', None) if latest is not None else None
            if latest_id is not None:
                refresh_current_market_context(snapshot_id=latest_id)

        rejected_summary = ','.join(rejected_notes) if rejected_notes else 'none'
        self.stdout.write(self.style.SUCCESS(
            f'MacroSnapshot backfill completed: created={created_count}, updated={updated_count}, '
            f'csv_yield_updates={csv_yield_updated_count}, yield_updates={yield_updated_count}, '
            f'yield_windows={yield_window_count}, fallback_used={fallback_count}, '
            f'fallback_rejected={rejected_summary}, dry_run={dry_run}, '
            f'range={start_date}..{end_date}'
        ))
