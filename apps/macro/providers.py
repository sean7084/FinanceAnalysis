from datetime import date, datetime
from decimal import Decimal
from time import sleep

import pandas as pd
from django.conf import settings
from django.utils import timezone

from apps.core.date_floor import get_historical_data_floor


MACRO_FIELDS = [
    'fxcm_usdollar',
    'cny_usd',
    'cn6m_yield',
    'cn1y_yield',
    'cn3y_yield',
    'cn5y_yield',
    'cn7y_yield',
    'cn10y_yield',
    'cn30y_yield',
    'pmi_manufacturing',
    'pmi_non_manufacturing',
    'cpi_yoy',
    'ppi_yoy',
]

FXCM_USDOLLAR_TUSHARE_CODES = ['USDOLLAR.FXCM', 'USDOLLAR']
TUSHARE_YIELD_CURVE_TYPE = '0'
YIELD_TENOR_SPECS = (
    (0.5, 'cn6m_yield', 'yield_6m'),
    (1, 'cn1y_yield', 'yield_1y'),
    (3, 'cn3y_yield', 'yield_3y'),
    (5, 'cn5y_yield', 'yield_5y'),
    (7, 'cn7y_yield', 'yield_7y'),
    (10, 'cn10y_yield', 'yield_10y'),
    (30, 'cn30y_yield', 'yield_30y'),
)

CRITICAL_MACRO_FIELDS = [
    'pmi_manufacturing',
    'pmi_non_manufacturing',
    'cn10y_yield',
    'cn3y_yield',
    'cpi_yoy',
]


def _project_floor_date():
    return get_historical_data_floor()


def _parse_decimal(value):
    if value in (None, '', 'nan'):
        return None
    try:
        if value != value:
            return None
    except Exception:
        pass
    try:
        parsed = Decimal(str(value))
        if parsed.is_nan():
            return None
        return parsed
    except Exception:
        return None


def _yyyymm(dt):
    return dt.strftime('%Y%m')


def _month_start_from_yyyymm(value):
    token = str(value or '').strip()
    if len(token) < 6:
        return None
    try:
        return date(int(token[:4]), int(token[4:6]), 1)
    except ValueError:
        return None


def _month_start_from_any(value):
    if isinstance(value, date):
        return value.replace(day=1)

    token = str(value or '').strip()
    if not token:
        return None

    if len(token) == 6 and token.isdigit():
        return _month_start_from_yyyymm(token)

    for fmt in ['%Y-%m-%d', '%Y/%m/%d', '%Y%m%d', '%Y-%m', '%Y/%m']:
        try:
            return datetime.strptime(token, fmt).date().replace(day=1)
        except ValueError:
            continue

    try:
        parsed = datetime.fromisoformat(token)
        return parsed.date().replace(day=1)
    except ValueError:
        return None


def _pick_value(row, keys):
    # The vendor re-cased ``cn_pmi``'s columns at some point (``PMI010000`` became
    # ``pmi010000``); an exact match silently returns None for every PMI value, so a
    # case-insensitive second pass keeps both spellings working.
    for key in keys:
        if key in row and row[key] not in (None, ''):
            return row[key]
    lowered = {str(k).lower(): v for k, v in row.items()}
    for key in keys:
        value = lowered.get(str(key).lower())
        if value not in (None, ''):
            return value
    return None


def extract_pmi_month(row):
    if not isinstance(row, dict):
        return None

    month_value = _pick_value(row, ['month', 'MONTH'])
    month_dt = _month_start_from_any(month_value)
    if month_dt is not None:
        return month_dt

    create_time = _pick_value(row, ['CREATE_TIME', 'create_time'])
    return _month_start_from_any(create_time)


def normalize_cny_usd_from_usd_quote(value):
    quote = _parse_decimal(value)
    if quote in (None, Decimal('0')):
        return None
    try:
        return (Decimal('1') / quote).quantize(Decimal('0.0001'))
    except Exception:
        return None


def normalize_fxcm_usdollar_quote(value):
    quote = _parse_decimal(value)
    if quote is None:
        return None
    if quote >= Decimal('1000'):
        quote = quote / Decimal('100')
    try:
        return quote.quantize(Decimal('0.0001'))
    except Exception:
        return quote


def extract_fx_quote(row):
    bid_close = _parse_decimal(row.get('bid_close')) if isinstance(row, dict) else None
    ask_close = _parse_decimal(row.get('ask_close')) if isinstance(row, dict) else None
    if bid_close is not None and ask_close is not None:
        try:
            return ((bid_close + ask_close) / Decimal('2')).quantize(Decimal('0.0001'))
        except Exception:
            return (bid_close + ask_close) / Decimal('2')
    return _pick_value(row, ['close', 'bid_close', 'ask_close', 'price', 'last'])


def _normalize_curve_type(value):
    if value in (None, '', 'nan'):
        return ''
    try:
        if value != value:
            return ''
    except Exception:
        pass

    token = str(value).strip()
    if token.endswith('.0'):
        token = token[:-2]
    return token


def _curve_type_rank(value):
    token = _normalize_curve_type(value)
    return 0 if token == TUSHARE_YIELD_CURVE_TYPE else 1


def select_preferred_yield_rows(yield_df, *, required_curve_type=None):
    if yield_df is None or yield_df.empty:
        return yield_df

    working = yield_df.copy()
    working['trade_date_token'] = working['trade_date'].astype(str)
    if 'curve_type' in working.columns:
        working['curve_type_token'] = working['curve_type'].map(_normalize_curve_type)
    else:
        working['curve_type_token'] = ''

    if required_curve_type is not None:
        required_token = _normalize_curve_type(required_curve_type)
        if 'curve_type' not in working.columns:
            return working.iloc[0:0]
        working = working[working['curve_type_token'] == required_token]
        if working.empty:
            return working

    working['curve_type_rank'] = working['curve_type_token'].map(_curve_type_rank)
    working = working.sort_values(['trade_date_token', 'curve_type_rank'], ascending=[True, True])
    return working.drop_duplicates(subset=['trade_date_token'], keep='first')


def build_monthly_yield_points(yield_df, *, required_curve_type=None):
    preferred_rows = select_preferred_yield_rows(yield_df, required_curve_type=required_curve_type)
    if preferred_rows is None or preferred_rows.empty:
        return {}

    points = {}
    for row in preferred_rows.to_dict(orient='records'):
        trade_date = str(row.get('trade_date') or '').strip()
        month = trade_date[:6]
        if len(month) != 6 or month in points:
            continue

        yield_value = _parse_decimal(row.get('yield'))
        if yield_value is None:
            continue

        point = {
            'yield': yield_value,
            'trade_date': trade_date,
        }
        curve_type = _normalize_curve_type(row.get('curve_type'))
        if curve_type:
            point['curve_type'] = curve_type
        points[month] = point

    return points


CHINABOND_GOV_CURVE = '中债国债收益率曲线'
#: akshare's 中债国债收益率曲线 columns -> our MacroSnapshot fields. ``3月`` has no field here.
CHINABOND_TENOR_COLUMNS = (
    ('6月', 'cn6m_yield'),
    ('1年', 'cn1y_yield'),
    ('3年', 'cn3y_yield'),
    ('5年', 'cn5y_yield'),
    ('7年', 'cn7y_yield'),
    ('10年', 'cn10y_yield'),
    ('30年', 'cn30y_yield'),
)
CHINABOND_TENOR_COLUMNS_BY_FIELD = {field: column for column, field in CHINABOND_TENOR_COLUMNS}
YIELD_SOURCE_CHINABOND = 'chinabond_akshare'

EASTMONEY_CROSS_CHECK_COLUMNS = (
    ('cn5y_yield', '中国国债收益率5年'),
    ('cn10y_yield', '中国国债收益率10年'),
    ('cn30y_yield', '中国国债收益率30年'),
)
#: 1 bp. Measured 2026-12-05 over every session both sources cover in 2026-06 and 2026-11:
#: 126 of 126 tenor-days identical to 4 dp, so this is ten times the observed disagreement and
#: still catches a genuinely different curve, which differs by tens of bp.
YIELD_CROSS_CHECK_TOLERANCE = Decimal('0.0001')


def yield_cross_check_failures(metadata):
    """A human-readable reason when the recorded eastmoney cross-check failed, else None.

    Pure, so the DQ command can call it on a stored snapshot and a test can exercise it
    without a database.
    """
    check = (metadata or {}).get('yield_cross_check') or {}
    if check.get('ok') is not False:
        return None
    tenors = ', '.join(
        f"{field}={point.get('delta')}"
        for field, point in (check.get('tenors') or {}).items()
    )
    return (
        f"eastmoney cross-check exceeded {check.get('tolerance')} "
        f"(max |delta| {check.get('max_abs_delta')}; {tenors or 'no tenor compared'})"
    )


def _akshare_module():
    """The akshare module behind one seam, the way ``_safe_tushare_client`` wraps TuShare.

    Tests patch this instead of mocking the HTTP layer, and it keeps the import lazy so a
    host without akshare can still import this module.
    """
    import akshare as ak

    return ak


def fetch_chinabond_yield_frame(start_date, end_date):
    """Daily treasury curve from 中国债券信息网 (chinabond), via akshare.

    akshare returns THREE curves per day; only ``中债国债收益率曲线`` is ours. The provider
    rejects windows of a year or longer. Failures **raise**: returning an empty frame here would
    recreate the silent-failure shape this change exists to remove.
    """
    client = _akshare_module()

    if (pd.Timestamp(end_date) - pd.Timestamp(start_date)).days >= 365:
        raise ValueError('chinabond requires a window shorter than one year')
    raw = client.bond_china_yield(start_date=start_date, end_date=end_date)
    if raw is None or len(raw) == 0:
        raise RuntimeError('chinabond returned no rows')
    gov = raw[raw['曲线名称'] == CHINABOND_GOV_CURVE]
    if len(gov) == 0:
        raise RuntimeError(f'chinabond returned no {CHINABOND_GOV_CURVE} rows')
    working = gov.copy()
    working['trade_date'] = pd.to_datetime(working['日期']).dt.strftime('%Y%m%d')
    return working


def monthly_yield_points_from_chinabond_frame(frame):
    """``{field: {YYYYMM: point}}`` using the SAME rule as the TuShare path.

    ``build_monthly_yield_points`` takes the earliest ``trade_date`` in the month, which is also
    what #154 means by "each month's first-day data". Unpivoting and handing it the frame keeps
    that rule byte-for-byte instead of restating it.
    """
    monthly = {}
    for column, field in CHINABOND_TENOR_COLUMNS:
        if column not in frame.columns:
            continue
        points = frame[['trade_date', column]].rename(columns={column: 'yield'})
        points = points.assign(curve_type=TUSHARE_YIELD_CURVE_TYPE)
        points['yield'] = pd.to_numeric(points['yield'], errors='coerce')
        monthly[field] = build_monthly_yield_points(points)
    return monthly


def cross_check_yields_against_eastmoney(payload, *, start_date):
    """A second opinion on 5y/10y/30y from 东方财富. Records deltas; never raises.

    This is a cross-check, not a second source: on the measured window the two were identical,
    so a divergence means one of them moved. It must not be able to fail the sync.
    """
    sources = (payload.get('metadata') or {}).get('yield_sources') or {}
    targets = {
        field: sources[field]['trade_date']
        for field, _column in EASTMONEY_CROSS_CHECK_COLUMNS
        if payload.get(field) is not None and sources.get(field, {}).get('trade_date')
    }
    if not targets:
        return
    try:
        client = _akshare_module()

        raw = client.bond_zh_us_rate(start_date=start_date)
        working = raw.copy()
        working['trade_date'] = pd.to_datetime(working['日期']).dt.strftime('%Y%m%d')
        by_date = working.drop_duplicates('trade_date').set_index('trade_date')
    except Exception as exc:  # noqa: BLE001 - a second opinion must not break the sync
        payload['metadata']['yield_cross_check'] = {
            'ok': None, 'error': f'{type(exc).__name__}: {exc}',
        }
        return

    tenors = {}
    worst = Decimal('0')
    for field, column in EASTMONEY_CROSS_CHECK_COLUMNS:
        reference = targets.get(field)
        if reference is None or reference not in by_date.index or column not in by_date.columns:
            continue
        other = _parse_decimal(by_date.at[reference, column])
        if other is None:
            continue
        delta = abs(Decimal(str(payload[field])) - other)
        worst = max(worst, delta)
        tenors[field] = {
            'chinabond': str(payload[field]), 'eastmoney': str(other), 'delta': str(delta),
        }
    payload['metadata']['yield_cross_check'] = {
        'ok': bool(worst <= YIELD_CROSS_CHECK_TOLERANCE),
        'tolerance': str(YIELD_CROSS_CHECK_TOLERANCE),
        'max_abs_delta': str(worst),
        'tenors': tenors,
    }


def _empty_payload(snapshot_date, source):
    # The row is one calendar month and ``date`` is that month's first day: it names the
    # month the data belongs to (lag-0), not the month it was requested/published in.
    # It is set exactly once, here; no provider may overwrite it with the month it answered.
    return {
        'date': snapshot_date.replace(day=1),
        'fxcm_usdollar': None,
        'cny_usd': None,
        'cn6m_yield': None,
        'cn1y_yield': None,
        'cn3y_yield': None,
        'cn5y_yield': None,
        'cn7y_yield': None,
        'cn10y_yield': None,
        'cn30y_yield': None,
        'pmi_manufacturing': None,
        'pmi_non_manufacturing': None,
        'cpi_yoy': None,
        'ppi_yoy': None,
        'metadata': {
            'source': source,
            'source_used': source,
        },
    }


def _payload_has_critical_values(payload):
    return any(
        payload.get(field) is not None
        for field in CRITICAL_MACRO_FIELDS
    )


def _safe_tushare_client():
    import tushare as ts

    token = getattr(settings, 'TUSHARE_TOKEN', None)
    if not token:
        return None
    return ts.pro_api(token)


def _sleep_if_needed():
    delay = float(getattr(settings, 'MACRO_SYNC_PROVIDER_SLEEP_SECONDS', 0) or 0)
    if delay > 0:
        sleep(delay)


#: Provider messages that mean "this token will never be allowed this interface".
#: Retrying cannot change them; treating them like a transient error burns the retry budget
#: and records the same failure three times.
ENTITLEMENT_ERROR_MARKERS = ('没有接口', '访问权限')
RATE_LIMIT_ERROR_MARKERS = ('频率超限', '最多访问')


def classify_provider_error(exc) -> str:
    """``entitlement`` | ``rate_limit`` | ``other``, from the provider's own message."""
    text = str(exc)
    if any(marker in text for marker in ENTITLEMENT_ERROR_MARKERS):
        return 'entitlement'
    if any(marker in text for marker in RATE_LIMIT_ERROR_MARKERS):
        return 'rate_limit'
    return 'other'


def call_tushare_with_retries(fetcher, *, metadata=None, error_key=None, attempts=None, retry_sleep_seconds=None):
    max_attempts = attempts
    if max_attempts is None:
        max_attempts = getattr(settings, 'MACRO_SYNC_TUSHARE_MAX_RETRIES', 3)
    attempts = max(int(max_attempts or 3), 1)

    retry_sleep = retry_sleep_seconds
    if retry_sleep is None:
        retry_sleep = getattr(
            settings,
            'MACRO_SYNC_TUSHARE_RETRY_SLEEP_SECONDS',
            getattr(settings, 'MACRO_SYNC_PROVIDER_SLEEP_SECONDS', 0.2),
        )
    retry_sleep = float(retry_sleep or 0.2)
    last_exc = None

    for attempt in range(1, attempts + 1):
        try:
            result = fetcher()
            if metadata is not None and error_key and attempt > 1:
                metadata.setdefault('retries', {})[error_key] = attempt - 1
            return result
        except Exception as exc:
            last_exc = exc
            error_class = classify_provider_error(exc)
            if metadata is not None and error_key:
                metadata.setdefault('retry_errors', {}).setdefault(error_key, []).append(str(exc))
                metadata.setdefault('error_classes', {})[error_key] = error_class
            if error_class == 'entitlement':
                # Permanent: a second attempt gets the same answer. Record and stop.
                raise
            if attempt >= attempts:
                raise
            if retry_sleep > 0:
                sleep(retry_sleep * attempt)

    raise last_exc


def _annotate_field_sources(payload, source_key):
    if payload is None:
        return None

    metadata = payload.setdefault('metadata', {})
    field_sources = dict(metadata.get('field_sources') or {})
    for field in MACRO_FIELDS:
        if payload.get(field) is not None and field not in field_sources:
            field_sources[field] = source_key
    metadata['field_sources'] = field_sources
    metadata['source_used'] = metadata.get('source_used') or source_key
    return payload


def _missing_macro_fields(payload):
    if not payload:
        return list(MACRO_FIELDS)
    return [field for field in MACRO_FIELDS if payload.get(field) is None]


def _merge_missing_fields(primary_payload, fallback_payload, fallback_key):
    if not primary_payload:
        return _annotate_field_sources(fallback_payload, fallback_key)
    if not fallback_payload:
        return primary_payload

    metadata = primary_payload.setdefault('metadata', {})
    field_sources = dict(metadata.get('field_sources') or {})
    fallback_metadata = fallback_payload.get('metadata', {}) if fallback_payload else {}
    fallback_source = fallback_metadata.get('source_used') or fallback_key
    filled_fields = []

    for field in MACRO_FIELDS:
        if primary_payload.get(field) is None and fallback_payload.get(field) is not None:
            primary_payload[field] = fallback_payload[field]
            field_sources[field] = fallback_source
            filled_fields.append(field)

    metadata['field_sources'] = field_sources
    if filled_fields:
        metadata['fallback_source'] = fallback_key
        metadata['fallback_fields'] = filled_fields
        metadata['fallback_payload'] = fallback_metadata
        source_used = metadata.get('source_used') or metadata.get('source') or 'none'
        metadata['source_used'] = fallback_source if source_used == 'none' else f'{source_used}+{fallback_source}'

    return primary_payload


def _month_matches_target(payload, error_key, month_dt, target_month):
    """True when the provider row belongs to ``target_month``; otherwise record it.

    A row for any other month is at least one release cycle away from the row it would
    be written into. Storing it there silently re-creates the publication lag this row
    key exists to remove, so the caller keeps the column NULL and this records why.
    """
    returned_month = _yyyymm(month_dt) if month_dt is not None else None
    if returned_month == target_month:
        return True
    payload['metadata'][f'{error_key}_month_mismatch'] = {
        'target': target_month,
        'returned': returned_month,
    }
    return False


def _mark_release_pending(payload, *fields):
    """An empty answer is not an error: the target month is simply not published yet."""
    pending = payload['metadata'].setdefault('release_pending', {})
    today = timezone.localdate().isoformat()
    for field in fields:
        pending[field] = today


def fetch_macro_snapshot_from_tushare(snapshot_date=None):
    client = _safe_tushare_client()
    if client is None:
        return None

    as_of = snapshot_date or timezone.localdate()
    payload = _empty_payload(as_of, 'tushare')
    target_month = _yyyymm(as_of)

    # Every series is requested for the target month explicitly. ``limit=1`` returned
    # "the newest published month", which is a different month whenever the target one
    # is not out yet. Comma-joined months are documented but return [] in practice, so
    # this stays one call per month.
    try:
        cpi_df = call_tushare_with_retries(
            lambda: client.cn_cpi(m=target_month),
            metadata=payload['metadata'],
            error_key='cpi',
        )
        _sleep_if_needed()
        if cpi_df is None or cpi_df.empty:
            _mark_release_pending(payload, 'cpi_yoy')
        else:
            row = cpi_df.iloc[0].to_dict()
            if _month_matches_target(payload, 'cpi', _month_start_from_any(row.get('month')), target_month):
                cpi_yoy = _parse_decimal(_pick_value(row, ['nt_yoy', 'town_yoy', 'cnt_yoy']))
                if cpi_yoy is not None:
                    payload['cpi_yoy'] = cpi_yoy
                    payload['metadata'].setdefault('field_months', {})['cpi_yoy'] = target_month
    except Exception as exc:
        payload['metadata']['cpi_error'] = str(exc)

    try:
        ppi_df = call_tushare_with_retries(
            lambda: client.cn_ppi(m=target_month),
            metadata=payload['metadata'],
            error_key='ppi',
        )
        _sleep_if_needed()
        if ppi_df is None or ppi_df.empty:
            _mark_release_pending(payload, 'ppi_yoy')
        else:
            row = ppi_df.iloc[0].to_dict()
            if _month_matches_target(payload, 'ppi', _month_start_from_any(row.get('month')), target_month):
                ppi_yoy = _parse_decimal(_pick_value(row, ['ppi_yoy']))
                if ppi_yoy is not None:
                    payload['ppi_yoy'] = ppi_yoy
                    payload['metadata'].setdefault('field_months', {})['ppi_yoy'] = target_month
    except Exception as exc:
        payload['metadata']['ppi_error'] = str(exc)

    try:
        pmi_df = call_tushare_with_retries(
            lambda: client.cn_pmi(m=target_month),
            metadata=payload['metadata'],
            error_key='pmi',
        )
        _sleep_if_needed()
        if pmi_df is None or pmi_df.empty:
            _mark_release_pending(payload, 'pmi_manufacturing', 'pmi_non_manufacturing')
        else:
            row = pmi_df.iloc[0].to_dict()
            if _month_matches_target(payload, 'pmi', extract_pmi_month(row), target_month):
                pmi_fields = (
                    ('pmi_manufacturing', ['PMI010000']),
                    ('pmi_non_manufacturing', ['PMI020100']),
                )
                for field, keys in pmi_fields:
                    value = _parse_decimal(_pick_value(row, keys))
                    if value is not None:
                        payload[field] = value
                        payload['metadata'].setdefault('field_months', {})[field] = target_month
    except Exception as exc:
        payload['metadata']['pmi_error'] = str(exc)

    start_date = as_of.replace(day=1).strftime('%Y%m01')
    end_date = as_of.strftime('%Y%m%d')
    current_month = _yyyymm(as_of)
    # The curve no longer comes from TuShare: the yc_cb entitlement was lost in 2026-09, and
    # 中国债券信息网 is where that curve is published. The stored 2026-06-01 row and chinabond's
    # same-day 中债国债收益率曲线 agree to the last decimal on all seven tenors, so this is a
    # source change, not a re-baseline.
    yield_frame = None
    try:
        yield_frame = fetch_chinabond_yield_frame(start_date, end_date)
    except Exception as exc:
        error_class = classify_provider_error(exc)
        for _term, field, error_key in YIELD_TENOR_SPECS:
            payload['metadata'][f'{error_key}_error'] = str(exc)
            payload['metadata'].setdefault('error_classes', {})[error_key] = error_class

    if yield_frame is not None:
        monthly_by_field = monthly_yield_points_from_chinabond_frame(yield_frame)
        for term, field, error_key in YIELD_TENOR_SPECS:
            point = (monthly_by_field.get(field) or {}).get(current_month)
            if point is None:
                continue
            payload[field] = point['yield']
            payload['metadata'].setdefault('yield_sources', {})[field] = {
                'source': YIELD_SOURCE_CHINABOND,
                'curve': CHINABOND_GOV_CURVE,
                'curve_column': CHINABOND_TENOR_COLUMNS_BY_FIELD[field],
                'curve_term': term,
                'trade_date': point.get('trade_date') or '',
            }
        cross_check_yields_against_eastmoney(payload, start_date=start_date)

    fx_specs = [
        ('fxcm_usdollar', FXCM_USDOLLAR_TUSHARE_CODES, normalize_fxcm_usdollar_quote),
        ('cny_usd', ['USDCNH.FXCM'], normalize_cny_usd_from_usd_quote),
    ]
    for field, ts_codes, normalizer in fx_specs:
        field_errors = []
        for ts_code in ts_codes:
            if payload.get(field) is not None:
                # An earlier provider already answered. Letting a later fallback overwrite it
                # masked provenance: the value looked like it came from whichever code ran last.
                break
            try:
                fx_df = call_tushare_with_retries(
                    lambda ts_code=ts_code: client.fx_daily(
                        ts_code=ts_code,
                        start_date=start_date,
                        end_date=end_date,
                        limit=50,
                    ),
                    metadata=payload['metadata'],
                    error_key=f'{field}_{ts_code}',
                )
                _sleep_if_needed()
                if fx_df is None or fx_df.empty:
                    continue

                sorted_df = fx_df.sort_values('trade_date', ascending=False)
                close_value = extract_fx_quote(sorted_df.iloc[0].to_dict())
                normalized_value = normalizer(close_value)
                if normalized_value is None:
                    continue

                payload[field] = normalized_value
                payload['metadata'].setdefault('fx_quote_sources', {})[field] = ts_code
            except Exception as exc:
                field_errors.append(f'{ts_code}: {exc}')

        if payload.get(field) is None and field_errors:
            payload['metadata'][f'{field}_error'] = '; '.join(field_errors)

    return _annotate_field_sources(payload, 'tushare')


def _safe_call_akshare(function_name, **kwargs):
    try:
        import akshare as ak
    except Exception:
        return None

    fn = getattr(ak, function_name, None)
    if fn is None:
        return None

    try:
        return fn(**kwargs)
    except TypeError:
        try:
            return fn()
        except Exception:
            return None
    except Exception:
        return None


def fetch_macro_snapshot_from_akshare(snapshot_date=None):
    as_of = snapshot_date or timezone.localdate().replace(day=1)
    payload = _empty_payload(as_of, 'akshare')

    target_month = _yyyymm(as_of)

    def _frame_month(row):
        for key in ('日期', '月份', '月度', 'date', 'month', '统计时间'):
            value = row.get(key)
            if value not in (None, ''):
                return _month_start_from_any(value)
        return None

    def _fill_from_latest(field, frame, value_keys):
        """Fill one field only when the frame's newest row proves the target month.

        The fallback reads ``iloc[-1]`` with no month parameter; writing that row into a
        historical snapshot is how the May row received March's values (#281). A row whose
        month cannot be read is refused, never guessed.
        """
        if frame is None or frame.empty:
            return
        row = frame.iloc[-1].to_dict()
        month_dt = _frame_month(row)
        if month_dt is None:
            payload['metadata'].setdefault('fallback_month_unverifiable', {})[field] = True
            return
        if not _month_matches_target(payload, 'fallback', month_dt, target_month):
            return
        value = _parse_decimal(_pick_value(row, value_keys))
        if value is not None:
            payload[field] = value
            payload['metadata'].setdefault('field_months', {})[field] = target_month

    _fill_from_latest('cpi_yoy', _safe_call_akshare('macro_china_cpi_yearly'),
                      ['value', '今值', '同比增长'])
    _fill_from_latest('ppi_yoy', _safe_call_akshare('macro_china_ppi_yearly'),
                      ['value', '今值', '同比增长'])
    _fill_from_latest('pmi_manufacturing', _safe_call_akshare('macro_china_pmi_yearly'),
                      ['value', '今值', '制造业PMI'])

    # A spot quote has no month: it cannot honestly fill any month's row, and the row
    # convention for this column is "the month's last quote". Refuse and record it.
    fx_df = _safe_call_akshare('fx_spot_quote')
    if fx_df is not None and not fx_df.empty:
        payload['metadata'].setdefault('fallback_month_unverifiable', {})['cny_usd'] = True

    payload['metadata']['fallback_note'] = 'AkShare coverage may be partial for some fields.'
    return _annotate_field_sources(payload, 'akshare')


def fetch_macro_snapshot_with_fallback(snapshot_date=None, primary='tushare', fallback='akshare'):
    primary_key = str(primary or 'tushare').strip().lower()
    fallback_key = str(fallback or 'akshare').strip().lower()

    source_fetchers = {
        'tushare': fetch_macro_snapshot_from_tushare,
        'akshare': fetch_macro_snapshot_from_akshare,
    }

    primary_payload = None
    primary_error = None
    fetch_primary = source_fetchers.get(primary_key)
    if fetch_primary:
        try:
            primary_payload = fetch_primary(snapshot_date=snapshot_date)
        except Exception as exc:
            primary_error = str(exc)

    if primary_payload:
        primary_payload = _annotate_field_sources(primary_payload, primary_key)
        if primary_error:
            primary_payload['metadata']['primary_error'] = primary_error
        missing_fields = _missing_macro_fields(primary_payload)
        if not missing_fields:
            primary_payload['metadata']['source_used'] = primary_key
            return primary_payload
    else:
        missing_fields = list(MACRO_FIELDS)

    fallback_payload = None
    fallback_error = None
    fetch_fallback = source_fetchers.get(fallback_key)
    if fetch_fallback and missing_fields:
        try:
            fallback_payload = fetch_fallback(snapshot_date=snapshot_date)
        except Exception as exc:
            fallback_error = str(exc)

    if fallback_payload:
        fallback_payload = _annotate_field_sources(fallback_payload, fallback_key)
        if primary_payload:
            merged_payload = _merge_missing_fields(primary_payload, fallback_payload, fallback_key)
            merged_payload['metadata']['primary_source'] = primary_key
            if fallback_error:
                merged_payload['metadata']['fallback_error'] = fallback_error
            return merged_payload
        fallback_payload['metadata']['source_used'] = fallback_key
        fallback_payload['metadata']['primary_source'] = primary_key
        if primary_error:
            fallback_payload['metadata']['primary_error'] = primary_error
        if fallback_error:
            fallback_payload['metadata']['fallback_error'] = fallback_error
        return fallback_payload

    if primary_payload:
        primary_payload['metadata']['source_used'] = primary_key
        primary_payload['metadata']['primary_source'] = primary_key
        primary_payload['metadata']['fallback_source'] = fallback_key
        if fallback_error:
            primary_payload['metadata']['fallback_error'] = fallback_error
        return primary_payload

    floor_dt = _project_floor_date()
    resolved = snapshot_date or timezone.localdate().replace(day=1)
    if resolved < floor_dt:
        resolved = floor_dt

    payload = _empty_payload(resolved, 'none')
    payload['metadata']['source_used'] = 'none'
    payload['metadata']['primary_source'] = primary_key
    payload['metadata']['fallback_source'] = fallback_key
    if primary_error:
        payload['metadata']['primary_error'] = primary_error
    if fallback_error:
        payload['metadata']['fallback_error'] = fallback_error
    return payload


def fetch_earliest_macro_availability(primary='tushare'):
    primary_key = str(primary or 'tushare').strip().lower()
    result = {
        'source': primary_key,
        'project_floor': str(_project_floor_date()),
    }

    if primary_key != 'tushare':
        result['error'] = 'Earliest probe currently supports tushare only.'
        return result

    client = _safe_tushare_client()
    if client is None:
        result['error'] = 'TUSHARE_TOKEN is not configured.'
        return result

    try:
        cpi_df = client.cn_cpi(limit=5000)
        if cpi_df is not None and not cpi_df.empty:
            result['cpi_min_month'] = str(cpi_df['month'].astype(str).min())
            result['cpi_max_month'] = str(cpi_df['month'].astype(str).max())
    except Exception as exc:
        result['cpi_error'] = str(exc)

    try:
        ppi_df = client.cn_ppi(limit=5000)
        if ppi_df is not None and not ppi_df.empty:
            result['ppi_min_month'] = str(ppi_df['month'].astype(str).min())
            result['ppi_max_month'] = str(ppi_df['month'].astype(str).max())
    except Exception as exc:
        result['ppi_error'] = str(exc)

    try:
        pmi_df = client.cn_pmi(limit=5000)
        if pmi_df is not None and not pmi_df.empty:
            if 'month' in pmi_df.columns:
                result['pmi_min_month'] = str(pmi_df['month'].astype(str).min())
                result['pmi_max_month'] = str(pmi_df['month'].astype(str).max())
            elif 'CREATE_TIME' in pmi_df.columns:
                parsed = pmi_df['CREATE_TIME'].astype(str)
                result['pmi_min_create_time'] = str(parsed.min())
                result['pmi_max_create_time'] = str(parsed.max())
    except Exception as exc:
        result['pmi_error'] = str(exc)

    return result
