"""By-date full-market cross-section sync for the five TuShare daily feeds.

One trade date is one cross-section of each provider feed, five calls total:

    daily         -> OHLCV rows (with adj_factor)
    adj_factor    -> the adjustment factor for the same date
    daily_basic   -> AssetDailyBasic (valuation / share capital)
    moneyflow     -> AssetMoneyFlowSnapshot (raw)
    margin        -> AssetMarginDetailSnapshot (raw, via margin_detail)

TuShare's page cap is ~6000 rows per call and the A-share market is ~5400 tickers
today, so a response *at* the cap may be silently truncated. Every frame is
checked against ``FULL_MARKET_PAGE_CAP``; ``margin_detail`` alone can be split by
``exchange_id`` (SSE / SZSE), the other four raise ``FullMarketPageCapError`` with
an instruction to chunk by ``ts_code``.

This module owns the pure logic: fetch, write, derive, and the date loop. The
Celery task (``apps.markets.tasks.sync_full_market_by_date``), the backfill
command (``backfill_full_market_history``) and later catch-up repairs all call
``sync_full_market_date`` / ``backfill_dates`` / ``fetch_cross_sections``.

Write order matters: OHLCV first, then daily_basic, then moneyflow/margin, and
only then the derived ``CapitalFlowSnapshot`` (``derive_capital_flow_for_date``),
because the derivation reads the raw tables just written.
"""
from __future__ import annotations

import logging
from datetime import date, datetime

import pandas as pd
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.date_floor import get_historical_data_floor
from apps.core.tushare_client import call_with_retry
from apps.factors import capital_flow_io
from apps.factors.capital_flow_io import derive_capital_flow_for_date
from apps.markets.models import (
    Asset,
    AssetDailyBasic,
    ExchangeTradingCalendar,
    Market,
    OHLCV,
)
from apps.markets.tasks import (
    _market_code_for_ts_code,
    _parse_tushare_date,
    _rebase_pre_window_bars,
    _safe_decimal,
    build_ohlcv_rows,
    latest_bars_by_asset,
)

logger = logging.getLogger(__name__)

ALL_FAMILIES = ('daily', 'adj_factor', 'daily_basic', 'moneyflow', 'margin')
CALLS_PER_DATE = 5

#: TuShare method name per family (``margin`` maps to ``margin_detail``).
FAMILY_API_METHOD = {
    'daily': 'daily',
    'adj_factor': 'adj_factor',
    'daily_basic': 'daily_basic',
    'moneyflow': 'moneyflow',
    'margin': 'margin_detail',
}
DEFAULT_REQUEST_SLEEP_SECONDS = 0.35
DEFAULT_RETRY_SLEEP_SECONDS = 65.0
DEFAULT_MAX_RETRIES = 5
DEFAULT_PAGE_CAP = 6000

SUPPORTED_MARKET_CODES = ('SSE', 'SZSE')
MARKET_NAMES = {
    'SSE': 'Shanghai Stock Exchange',
    'SZSE': 'Shenzhen Stock Exchange',
}
#: Shanghai B-shares trade under 900xxx; Shenzhen B-shares under 200xxx.
B_SHARE_SYMBOL_PREFIXES = ('900', '200')
#: margin_detail's only splitting dimension (the other four feeds have none).
MARGIN_EXCHANGE_IDS = ('SSE', 'SZSE')

#: Fields mapped from TuShare ``daily_basic`` onto ``AssetDailyBasic``.
DAILY_BASIC_FIELDS = (
    'close',
    'turnover_rate',
    'turnover_rate_f',
    'volume_ratio',
    'pe',
    'pe_ttm',
    'pb',
    'ps',
    'ps_ttm',
    'dv_ratio',
    'dv_ttm',
    'total_share',
    'float_share',
    'free_share',
    'total_mv',
    'circ_mv',
)

OHLCV_UPDATE_FIELDS = [
    'open', 'high', 'low', 'close', 'adj_close', 'volume',
    'amount', 'raw_close', 'adj_factor',
]


class FullMarketPageCapError(RuntimeError):
    """A by-date cross-section came back at TuShare's page cap and is truncated."""


# --- Settings knobs (read at call time so override_settings/tests work) --------


def _request_sleep_seconds():
    return float(getattr(settings, 'FULL_MARKET_REQUEST_SLEEP_SECONDS', DEFAULT_REQUEST_SLEEP_SECONDS))


def _retry_sleep_seconds():
    return float(getattr(settings, 'FULL_MARKET_RETRY_SLEEP_SECONDS', DEFAULT_RETRY_SLEEP_SECONDS))


def _max_retries():
    return int(getattr(settings, 'FULL_MARKET_MAX_RETRIES', DEFAULT_MAX_RETRIES))


def _page_cap():
    return int(getattr(settings, 'FULL_MARKET_PAGE_CAP', DEFAULT_PAGE_CAP))


# --- Calendar helpers ----------------------------------------------------------


def _coerce_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def is_open_session(trade_date):
    """Whether the local exchange calendar marks ``trade_date`` as open."""
    resolved = _coerce_date(trade_date)
    return ExchangeTradingCalendar.objects.filter(trade_date=resolved, is_open=True).exists()


def open_session_dates(start_date, end_date):
    """Distinct open sessions in ``[start_date, end_date]``, oldest first.

    Distinct across exchanges (SSE and SZSE share sessions); the rows are
    per-exchange, so without ``.distinct()`` every date would appear twice.
    """
    return list(
        ExchangeTradingCalendar.objects.filter(
            is_open=True,
            trade_date__gte=_coerce_date(start_date),
            trade_date__lte=_coerce_date(end_date),
        )
        .values_list('trade_date', flat=True)
        .distinct()
        .order_by('trade_date')
    )


def latest_open_session(as_of=None):
    """Newest open session on or before ``as_of`` (default: today), or ``None``."""
    resolved = _coerce_date(as_of) if as_of is not None else timezone.now().date()
    return (
        ExchangeTradingCalendar.objects.filter(is_open=True, trade_date__lte=resolved)
        .values_list('trade_date', flat=True)
        .distinct()
        .order_by('-trade_date')
        .first()
    )


# --- Family selection and row filtering ----------------------------------------


def normalize_families(families):
    """Validate a family selection and return it in ``ALL_FAMILIES`` order."""
    if families is None:
        return ALL_FAMILIES
    if isinstance(families, str):
        tokens = [token.strip().lower() for token in families.split(',') if token.strip()]
    else:
        tokens = [str(token).strip().lower() for token in families if str(token).strip()]
    unknown = sorted({token for token in tokens if token not in ALL_FAMILIES})
    if unknown:
        raise ValueError(
            f'Unknown full-market famil{"y" if len(unknown) == 1 else "ies"}: '
            f'{", ".join(unknown)}. Supported: {", ".join(ALL_FAMILIES)}.'
        )
    requested = set(tokens)
    selected = tuple(family for family in ALL_FAMILIES if family in requested)
    if not selected:
        raise ValueError(f'At least one family must be requested from: {", ".join(ALL_FAMILIES)}.')
    return selected


def is_supported_ts_code(ts_code):
    """SSE/SZSE A-shares only: BSE (.BJ) is unsupported and 900/200 are B-shares."""
    token = str(ts_code or '').strip().upper()
    if _market_code_for_ts_code(token) not in SUPPORTED_MARKET_CODES:
        return False
    symbol = token.split('.', 1)[0]
    return not symbol.startswith(B_SHARE_SYMBOL_PREFIXES)


def filter_supported_rows(frame):
    """Drop BSE and B-share rows from a provider cross-section."""
    if frame is None:
        return pd.DataFrame()
    if frame.empty:
        return frame.reset_index(drop=True)
    if 'ts_code' not in frame.columns:
        return frame.reset_index(drop=True)
    ts_codes = frame['ts_code'].astype(str).str.strip().str.upper()
    symbols = ts_codes.str.split('.').str[0]
    suffixes = ts_codes.str.split('.').str[-1]
    keep = (
        suffixes.isin(('SH', 'SZ'))
        & ~symbols.str.startswith(B_SHARE_SYMBOL_PREFIXES[0])
        & ~symbols.str.startswith(B_SHARE_SYMBOL_PREFIXES[1])
    )
    return frame.loc[keep].reset_index(drop=True)


# --- Fetch ---------------------------------------------------------------------


def _call_family(pro, family, trade_date, *, label_suffix='', **extra):
    method = getattr(pro, FAMILY_API_METHOD[family])
    token = trade_date.strftime('%Y%m%d')
    return call_with_retry(
        lambda: method(trade_date=token, **extra),
        f'{FAMILY_API_METHOD[family]}(trade_date={token}{label_suffix})',
        max_retries=_max_retries(),
        sleep_seconds=_request_sleep_seconds(),
        retry_sleep_seconds=_retry_sleep_seconds(),
    )


def _fetch_margin_split(pro, trade_date, cap):
    """``margin_detail`` at the page cap: re-fetch split by exchange_id."""
    token = trade_date.strftime('%Y%m%d')
    pieces = []
    for exchange_id in MARGIN_EXCHANGE_IDS:
        piece = _call_family(
            pro, 'margin', trade_date,
            label_suffix=f', exchange_id={exchange_id}',
            exchange_id=exchange_id,
        )
        if piece is not None and len(piece) >= cap:
            raise FullMarketPageCapError(
                f'margin_detail(trade_date={token}, exchange_id={exchange_id}) returned '
                f'{len(piece)} rows at the {cap}-row TuShare page cap even after splitting by '
                'exchange_id; the cross-section is truncated. Refusing to sync partial data: '
                'chunk by ts_code before re-running.'
            )
        if piece is not None and not piece.empty:
            pieces.append(piece)
    if not pieces:
        return pd.DataFrame()
    return pd.concat(pieces, ignore_index=True)


def fetch_cross_sections(pro, trade_date, families):
    """Fetch the requested by-date cross-sections, guarded against truncation.

    Pacing and throttling go through the shared ``call_with_retry`` helper with
    this feature's settings (``FULL_MARKET_REQUEST_SLEEP_SECONDS``,
    ``FULL_MARKET_RETRY_SLEEP_SECONDS``, ``FULL_MARKET_MAX_RETRIES``). A frame at
    or above ``FULL_MARKET_PAGE_CAP`` is treated as truncated: ``margin_detail``
    is split by ``exchange_id``, the other four raise
    ``FullMarketPageCapError``. BSE and B-share rows are dropped before returning.
    """
    resolved_date = _coerce_date(trade_date)
    selected = normalize_families(families)
    cap = _page_cap()
    token = resolved_date.strftime('%Y%m%d')
    frames = {}
    for family in selected:
        frame = _call_family(pro, family, resolved_date)
        if frame is not None and len(frame) >= cap:
            if family == 'margin':
                frame = _fetch_margin_split(pro, resolved_date, cap)
            else:
                raise FullMarketPageCapError(
                    f'{FAMILY_API_METHOD[family]}(trade_date={token}) returned {len(frame)} '
                    f'rows at the {cap}-row TuShare page cap; the cross-section is truncated. '
                    f'{FAMILY_API_METHOD[family]} has no exchange_id split, so chunk by ts_code '
                    f'(iterate symbol ranges calling pro.{FAMILY_API_METHOD[family]}('
                    f'ts_code=..., trade_date={token}), each below the cap) before re-running.'
                )
        frames[family] = filter_supported_rows(frame)
    return frames


# --- Asset resolution shared by the writers ------------------------------------


def _resolve_assets_for_ts_codes(ts_codes):
    """Resolve or defensively create ``Asset`` rows for supported ts_codes.

    Mirrors ``sync_asset_history``'s ``get_or_create`` defaults (market from the
    suffix, symbol from the code, ACTIVE listing status) without a ``stock_basic``
    lookup: the cross-sections carry no names or lifecycle fields. Unknown
    suffixes, BSE and B-shares are skipped (absent from the returned map).
    """
    normalized = sorted({str(code).strip().upper() for code in ts_codes if str(code).strip()})
    supported = [code for code in normalized if is_supported_ts_code(code)]
    if not supported:
        return {}, 0

    resolved = {
        ts_code: asset
        for ts_code, asset in Asset.objects.in_bulk(supported, field_name='ts_code').items()
    }
    markets = {}
    created = 0
    for ts_code in supported:
        if ts_code in resolved:
            continue
        market_code = _market_code_for_ts_code(ts_code)
        market = markets.get(market_code)
        if market is None:
            market, _ = Market.objects.get_or_create(
                code=market_code,
                defaults={'name': MARKET_NAMES.get(market_code, market_code)},
            )
            markets[market_code] = market
        symbol = ts_code.split('.', 1)[0]
        asset, was_created = Asset.objects.get_or_create(
            ts_code=ts_code,
            defaults={
                'market': market,
                'symbol': symbol,
                'name': symbol,
                'listing_status': Asset.ListingStatus.ACTIVE,
            },
        )
        if was_created:
            created += 1
        resolved[ts_code] = asset
    return resolved, created


def _frame_for_date(frame, trade_date):
    """Rows of ``frame`` whose ``trade_date`` parses to ``trade_date``, normalized."""
    if frame is None or len(frame) == 0:
        return pd.DataFrame()
    if 'ts_code' not in frame.columns or 'trade_date' not in frame.columns:
        return pd.DataFrame()
    normalized = frame.copy()
    normalized['ts_code'] = normalized['ts_code'].astype(str).str.strip().str.upper()
    parsed_dates = normalized['trade_date'].map(_parse_tushare_date)
    return normalized[parsed_dates == trade_date].reset_index(drop=True)


def _safe_finite_decimal(value):
    """Decimal or ``None``; non-finite floats would abort the whole batch insert."""
    parsed = _safe_decimal(value)
    if parsed is None or not parsed.is_finite():
        return None
    return parsed


# --- Writers -------------------------------------------------------------------


def write_ohlcv_cross_section(trade_date, daily_df, adj_df):
    """Write one date's whole-market OHLCV rows with the PR1 adjustment helpers.

    Per asset the call is exactly ``sync_asset_history``'s window write with
    ``window_dates=[trade_date]``:

    * ``build_ohlcv_rows`` resolves the adjustment basis (preferring a stored
      newest bar newer than the window, so a descending backfill pins every older
      session to the newest session's factor);
    * rows are bulk-upserted on ``(asset, date)`` in one short transaction for
      the whole date;
    * when the basis moved, ``_rebase_pre_window_bars`` rescales the pre-window
      prefix (the ascending / nightly ex-dividend case). Descending backfill
      never rebases because ``prior_basis == basis`` by construction.
    """
    trade_date = _coerce_date(trade_date)
    summary = {
        'trade_date': trade_date.isoformat(),
        'assets': 0,
        'written': 0,
        'dropped_no_ohlc': 0,
        'dropped_no_factor': 0,
        'rebased': 0,
        'stale_legacy': 0,
        'skipped_no_basis': 0,
    }
    daily_frame = _frame_for_date(daily_df, trade_date)
    if daily_frame.empty:
        return summary
    adj_frame = _frame_for_date(adj_df, trade_date)

    resolved_assets, _ = _resolve_assets_for_ts_codes(daily_frame['ts_code'].unique())
    daily_groups = {
        ts_code: group
        for ts_code, group in daily_frame.groupby('ts_code', sort=True)
        if ts_code in resolved_assets
    }
    if not daily_groups:
        return summary
    adj_groups = {}
    if not adj_frame.empty:
        adj_groups = {
            ts_code: group for ts_code, group in adj_frame.groupby('ts_code', sort=False)
        }

    asset_ids = sorted({resolved_assets[ts_code].id for ts_code in daily_groups})
    latest_bars = latest_bars_by_asset(asset_ids)

    pending = []
    for ts_code in sorted(daily_groups):
        asset = resolved_assets[ts_code]
        built = build_ohlcv_rows(
            asset=asset,
            raw_df=daily_groups[ts_code],
            factor_df=adj_groups.get(ts_code),
            latest_bar=latest_bars.get(asset.id),
            window_dates=[trade_date],
        )
        summary['dropped_no_ohlc'] += built.dropped_ohlc
        summary['dropped_no_factor'] += built.dropped_nofactor
        if built.basis is None:
            # No factor covered the window and no stored bar seeds one; guessing
            # is how the series drifts, so refuse to write (as sync_asset_history).
            summary['skipped_no_basis'] += 1
            continue
        pending.append((asset, built))

    summary['assets'] = len(pending)
    all_rows = [row for _, built in pending for row in built.rows]
    summary['written'] = len(all_rows)
    with transaction.atomic():
        # One batched upsert for the whole cross-section rather than one statement
        # per asset: ~5,400 single-row writes per date would dominate a long
        # backfill, and (asset, date) is unique across the batch.
        if all_rows:
            OHLCV.objects.bulk_create(
                all_rows,
                batch_size=2000,
                update_conflicts=True,
                unique_fields=['asset', 'date'],
                update_fields=OHLCV_UPDATE_FIELDS,
            )
        for asset, built in pending:
            if built.prior_basis != built.basis:
                rebase = _rebase_pre_window_bars(asset, trade_date, built.prior_basis, built.basis)
                summary['rebased'] += rebase['rebased']
                summary['stale_legacy'] += rebase['stale_legacy_rows']
                if rebase['rebased']:
                    logger.info(
                        'Re-based %s pre-window OHLCV row(s) for %s onto factor %s.',
                        rebase['rebased'], asset.ts_code, built.basis,
                    )
                if rebase['stale_legacy_rows']:
                    logger.warning(
                        '%s: %s pre-window row(s) predate raw_close and cannot be re-based '
                        'locally, so the asset stays internally inconsistent until a full re-fetch.',
                        asset.ts_code, rebase['stale_legacy_rows'],
                    )
    if summary['dropped_no_ohlc'] or summary['dropped_no_factor']:
        logger.warning(
            'write_ohlcv_cross_section %s: dropped %s session(s) with incomplete OHLC and %s '
            'with no adjustment factor coverage.',
            summary['trade_date'], summary['dropped_no_ohlc'], summary['dropped_no_factor'],
        )
    return summary


def write_daily_basic_cross_section(trade_date, df):
    """Upsert one date's ``daily_basic`` cross-section into ``AssetDailyBasic``."""
    trade_date = _coerce_date(trade_date)
    summary = {
        'trade_date': trade_date.isoformat(),
        'assets': 0,
        'written': 0,
        'skipped_unsupported': 0,
    }
    frame = _frame_for_date(df, trade_date)
    if frame.empty:
        return summary
    resolved_assets, _ = _resolve_assets_for_ts_codes(frame['ts_code'].unique())
    metadata = {'source': 'tushare_daily_basic', 'trade_date': trade_date.isoformat()}
    rows = []
    for record in frame.to_dict('records'):
        asset = resolved_assets.get(str(record.get('ts_code') or '').strip().upper())
        if asset is None:
            summary['skipped_unsupported'] += 1
            continue
        rows.append(
            AssetDailyBasic(
                asset=asset,
                date=trade_date,
                metadata=metadata,
                **{field: _safe_finite_decimal(record.get(field)) for field in DAILY_BASIC_FIELDS},
            )
        )
    if not rows:
        return summary
    with transaction.atomic():
        AssetDailyBasic.objects.bulk_create(
            rows,
            batch_size=2000,
            update_conflicts=True,
            unique_fields=['asset', 'date'],
            update_fields=[*DAILY_BASIC_FIELDS, 'metadata'],
        )
    summary['written'] = len(rows)
    summary['assets'] = len({row.asset_id for row in rows})
    return summary


def write_moneyflow_cross_section(trade_date, df):
    """Upsert one date's ``moneyflow`` cross-section via ``capital_flow_io``."""
    trade_date = _coerce_date(trade_date)
    summary = {
        'trade_date': trade_date.isoformat(),
        'assets': 0,
        'written': 0,
        'skipped_unsupported': 0,
    }
    frame = _frame_for_date(df, trade_date)
    if frame.empty:
        return summary
    resolved_assets, _ = _resolve_assets_for_ts_codes(frame['ts_code'].unique())
    rows = []
    for record in frame.to_dict('records'):
        asset = resolved_assets.get(str(record.get('ts_code') or '').strip().upper())
        if asset is None:
            summary['skipped_unsupported'] += 1
            continue
        payload = {field: record.get(field) for field in capital_flow_io.MONEYFLOW_FIELDS}
        payload['date'] = trade_date
        rows.append(capital_flow_io.build_moneyflow_row(asset, payload))
    summary['written'] = capital_flow_io.bulk_upsert_moneyflow_rows(rows)
    if rows:
        summary['assets'] = len({row.asset_id for row in rows})
    return summary


def write_margin_cross_section(trade_date, df):
    """Upsert one date's ``margin_detail`` cross-section via ``capital_flow_io``."""
    trade_date = _coerce_date(trade_date)
    summary = {
        'trade_date': trade_date.isoformat(),
        'assets': 0,
        'written': 0,
        'skipped_unsupported': 0,
    }
    frame = _frame_for_date(df, trade_date)
    if frame.empty:
        return summary
    resolved_assets, _ = _resolve_assets_for_ts_codes(frame['ts_code'].unique())
    rows = []
    for record in frame.to_dict('records'):
        asset = resolved_assets.get(str(record.get('ts_code') or '').strip().upper())
        if asset is None:
            summary['skipped_unsupported'] += 1
            continue
        payload = {field: record.get(field) for field in capital_flow_io.MARGIN_FIELDS}
        payload['date'] = trade_date
        rows.append(capital_flow_io.build_margin_row(asset, payload))
    summary['written'] = capital_flow_io.bulk_upsert_margin_rows(rows)
    if rows:
        summary['assets'] = len({row.asset_id for row in rows})
    return summary


# --- Sync core -----------------------------------------------------------------


WRITE_ORDER = ('daily_basic', 'moneyflow', 'margin')


def _precondition_skip_reason(trade_date):
    floor_date = get_historical_data_floor()
    if trade_date < floor_date:
        return f'before HISTORICAL_DATA_FLOOR={floor_date.isoformat()}'
    if not is_open_session(trade_date):
        return 'not an open session'
    return None


def _skipped_result(trade_date, reason, families):
    return {
        'trade_date': trade_date.isoformat(),
        'status': 'skipped',
        'reason': reason,
        'families': {family: {'status': 'skipped', 'rows': 0} for family in families},
        'capital_flow_rows': 0,
        'failures': [],
    }


def sync_full_market_date(trade_date, *, families=ALL_FAMILIES, pro=None, derive_capital_flow=None):
    """Pull and persist one session's whole-market cross-sections.

    Fatal preconditions (pre-floor date, non-open session) return
    ``{'trade_date': iso, 'status': 'skipped', ...}`` before any provider call.
    Each requested family is fetched and written independently: an exception is
    caught per family and recorded as ``{'status': 'failed', 'rows': 0,
    'error': ...}`` in ``families[fam]`` and in ``failures``, never raised, so one
    throttled endpoint cannot discard the other four. The OHLCV pair (``daily`` +
    ``adj_factor``) is written together; if either half failed neither is
    persisted and both are marked failed. ``derive_capital_flow`` defaults to
    ``True`` iff ``moneyflow`` and ``margin`` are both requested, and is skipped
    when either raw family failed (it would otherwise write all-null snapshots
    from missing raw rows).
    """
    resolved_date = _coerce_date(trade_date)
    selected = normalize_families(families)
    reason = _precondition_skip_reason(resolved_date)
    if reason is not None:
        return _skipped_result(resolved_date, reason, selected)

    if derive_capital_flow is None:
        derive_capital_flow = 'moneyflow' in selected and 'margin' in selected
    if pro is None:
        from apps.core.tushare_client import pro as tushare_pro

        pro = tushare_pro()

    family_results = {}
    frames = {}
    for family in selected:
        try:
            frames.update(fetch_cross_sections(pro, resolved_date, (family,)))
        except Exception as exc:  # noqa: BLE001 - one family's failure must not lose the rest
            family_results[family] = {
                'status': 'failed',
                'rows': 0,
                'error': f'{type(exc).__name__}: {exc}',
            }

    # ohlcv: daily + adj_factor jointly. Neither frame is persisted on its own.
    pair_requested = [family for family in ('daily', 'adj_factor') if family in selected]
    if pair_requested:
        unpaired = [family for family in ('daily', 'adj_factor') if family not in selected]
        pair_ok = not unpaired and 'daily' in frames and 'adj_factor' in frames
        if unpaired:
            error = 'daily and adj_factor must be requested together to write OHLCV rows'
            for family in pair_requested:
                family_results[family] = {'status': 'failed', 'rows': 0, 'error': error}
        elif pair_ok:
            try:
                ohlcv_summary = write_ohlcv_cross_section(
                    resolved_date, frames['daily'], frames['adj_factor'],
                )
            except Exception as exc:  # noqa: BLE001
                error = f'{type(exc).__name__}: {exc}'
                for family in pair_requested:
                    family_results[family] = {'status': 'failed', 'rows': 0, 'error': error}
            else:
                for family in pair_requested:
                    family_results[family] = {'status': 'ok', 'rows': ohlcv_summary['written']}
        else:
            missing = [family for family in ('daily', 'adj_factor') if family not in frames]
            dependency_error = (
                f'skipped: {" and ".join(missing)} fetch failed; OHLCV rows were not written'
            )
            for family in pair_requested:
                if family in family_results:
                    continue  # its own fetch error is already recorded
                family_results[family] = {'status': 'failed', 'rows': 0, 'error': dependency_error}

    writers = {
        'daily_basic': write_daily_basic_cross_section,
        'moneyflow': write_moneyflow_cross_section,
        'margin': write_margin_cross_section,
    }
    for family in WRITE_ORDER:
        if family not in selected or family not in frames:
            continue
        try:
            writer_summary = writers[family](resolved_date, frames[family])
        except Exception as exc:  # noqa: BLE001
            family_results[family] = {
                'status': 'failed',
                'rows': 0,
                'error': f'{type(exc).__name__}: {exc}',
            }
        else:
            family_results[family] = {'status': 'ok', 'rows': writer_summary['written']}

    ordered_families = {}
    failures = []
    for family in selected:
        entry = family_results.get(family) or {'status': 'skipped', 'rows': 0}
        ordered_families[family] = entry
        if entry['status'] == 'failed':
            failures.append({'family': family, 'error': entry.get('error', '')})

    capital_flow_rows = 0
    if derive_capital_flow:
        raw_failures = [
            family for family in ('moneyflow', 'margin')
            if ordered_families.get(family, {}).get('status') == 'failed'
        ]
        if raw_failures:
            logger.warning(
                'sync_full_market_date %s: skipping capital-flow derivation because %s failed.',
                resolved_date.isoformat(), ', '.join(raw_failures),
            )
        else:
            capital_flow_rows = derive_capital_flow_for_date(resolved_date)

    return {
        'trade_date': resolved_date.isoformat(),
        'families': ordered_families,
        'capital_flow_rows': capital_flow_rows,
        'failures': failures,
    }


def backfill_dates(
    dates,
    *,
    families=ALL_FAMILIES,
    pro=None,
    checkpoint=None,
    derive_capital_flow=None,
    dry_run=False,
    max_dates=None,
    on_date=None,
):
    """Sync explicit dates in the order given, skipping checkpoint-complete ones.

    ``dates`` is iterated as passed -- the command passes them DESCENDING
    (newest first) so every asset's adjustment basis is pinned by its newest row.
    ``checkpoint`` (``{iso_date: {family: 'ok'}}``) is mutated in place: a date
    whose requested families are all marked ``'ok'`` is skipped, and each date's
    successful families are marked after its sync. ``dry_run`` plans without any
    provider call, database write or checkpoint mutation. ``max_dates`` stops
    after that many synced (or planned) dates; ``on_date(record)`` is called for
    every considered date after its checkpoint entry is updated (the command uses
    it to print progress and persist the checkpoint file).
    """
    selected = normalize_families(families)
    checkpoint_data = checkpoint if checkpoint is not None else {}
    limit = int(max_dates or 0)
    totals = {
        'dates_total': 0,
        'dates_processed': 0,
        'dates_skipped_checkpoint': 0,
        'dates_precondition_skipped': 0,
        'dates_dry_run': 0,
        'dates_with_failures': 0,
        'family_rows': {family: 0 for family in selected},
        'capital_flow_rows': 0,
    }
    results = []
    failures = []
    counted = 0

    for raw_date in dates:
        trade_date = _coerce_date(raw_date)
        iso = trade_date.isoformat()
        totals['dates_total'] += 1

        entry = checkpoint_data.get(iso) or {}
        if all(entry.get(family) == 'ok' for family in selected):
            record = _skipped_result(trade_date, 'checkpoint', selected)
            totals['dates_skipped_checkpoint'] += 1
            results.append(record)
            if on_date is not None:
                on_date(record)
            continue

        if dry_run:
            record = {
                'trade_date': iso,
                'status': 'dry_run',
                'families': {family: {'status': 'planned', 'rows': 0} for family in selected},
                'capital_flow_rows': 0,
                'failures': [],
            }
            totals['dates_dry_run'] += 1
            counted += 1
            results.append(record)
            if on_date is not None:
                on_date(record)
            if limit and counted >= limit:
                break
            continue

        result = sync_full_market_date(
            trade_date,
            families=selected,
            pro=pro,
            derive_capital_flow=derive_capital_flow,
        )
        results.append(result)
        if result.get('status') == 'skipped':
            totals['dates_precondition_skipped'] += 1
        else:
            totals['dates_processed'] += 1
            counted += 1
            date_checkpoint = checkpoint_data.setdefault(iso, {})
            for family, info in result['families'].items():
                if info['status'] == 'ok':
                    date_checkpoint[family] = 'ok'
                totals['family_rows'][family] += int(info.get('rows', 0))
            totals['capital_flow_rows'] += int(result.get('capital_flow_rows', 0))
            if result['failures']:
                totals['dates_with_failures'] += 1
                for failure in result['failures']:
                    failures.append({'trade_date': iso, **failure})
        if on_date is not None:
            on_date(result)
        if limit and counted >= limit:
            break

    totals['failures'] = failures
    totals['results'] = results
    return totals
