"""Shared row builders and upserts for the raw and derived capital-flow tables.

Both write paths produce the same three tables -- ``AssetMoneyFlowSnapshot``,
``AssetMarginDetailSnapshot`` and the derived ``CapitalFlowSnapshot``:

* ``backfill_capital_flow_snapshots`` fetches per asset over a window and derives
  each snapshot from that asset's own provider-date series. That per-asset path
  stays here as the reference oracle (``derive_capital_flow_rows_for_asset``).
* ``apps.markets.full_market_sync`` fetches the whole market by trade date and
  derives the same rows vectorized (``derive_capital_flow_for_date``).

Field mapping, metadata, lookback depth and the derived formulas live here once
so the two paths cannot drift; the equivalence gate in
``apps/factors/tests_capital_flow_by_date.py`` compares them row for row.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
from django.db import transaction
from django.db.models import F, Window
from django.db.models.functions import RowNumber

from apps.factors.models import (
    AssetMarginDetailSnapshot,
    AssetMoneyFlowSnapshot,
    CapitalFlowSnapshot,
)
from apps.markets.models import Asset, OHLCV

MONEYFLOW_FIELDS = [
    'buy_sm_amount', 'sell_sm_amount', 'buy_md_amount', 'sell_md_amount',
    'buy_lg_amount', 'sell_lg_amount', 'buy_elg_amount', 'sell_elg_amount', 'net_mf_amount',
]
MARGIN_FIELDS = ['rzye', 'rqye', 'rzmre', 'rzche', 'rqyl', 'rqchl', 'rqmcl', 'rzrqye']
MAIN_FORCE_LOOKBACK_ROWS = 4
MARGIN_DIFF_LOOKBACK_ROWS = 5

MONEYFLOW_UPDATE_FIELDS = [
    'buy_sm_amount', 'sell_sm_amount', 'buy_md_amount', 'sell_md_amount',
    'buy_lg_amount', 'sell_lg_amount', 'buy_elg_amount', 'sell_elg_amount',
    'net_mf_amount', 'metadata',
]
MARGIN_UPDATE_FIELDS = ['rzye', 'rqye', 'rzmre', 'rzche', 'rqyl', 'rqchl', 'rqmcl', 'rzrqye', 'metadata']
CAPITAL_FLOW_UPDATE_FIELDS = ['main_force_net_5d', 'margin_balance_change_5d', 'metadata']

CAPITAL_FLOW_SOURCE = 'tushare_moneyflow_margin_detail'
MAIN_FORCE_FORMULA = 'rolling_sum_5d(buy_lg_amount + buy_elg_amount - sell_lg_amount - sell_elg_amount)'
MARGIN_FORMULA = 'diff_5d(rzrqye)'


def safe_decimal(value):
    if value in (None, '', 'nan'):
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    try:
        return Decimal(str(value))
    except Exception:
        return None


def moneyflow_metadata():
    return {'source': 'tushare_moneyflow'}


def margin_metadata():
    return {'source': 'tushare_margin_detail'}


def capital_flow_metadata():
    return {
        'source': CAPITAL_FLOW_SOURCE,
        'main_force_formula': MAIN_FORCE_FORMULA,
        'margin_formula': MARGIN_FORMULA,
    }


# --- Raw moneyflow / margin rows ----------------------------------------------


def build_moneyflow_row(asset, record):
    """One ``AssetMoneyFlowSnapshot`` from a record keyed by field name."""
    return AssetMoneyFlowSnapshot(
        asset=asset,
        date=pd.Timestamp(record.get('date')).date(),
        buy_sm_amount=safe_decimal(record.get('buy_sm_amount')),
        sell_sm_amount=safe_decimal(record.get('sell_sm_amount')),
        buy_md_amount=safe_decimal(record.get('buy_md_amount')),
        sell_md_amount=safe_decimal(record.get('sell_md_amount')),
        buy_lg_amount=safe_decimal(record.get('buy_lg_amount')),
        sell_lg_amount=safe_decimal(record.get('sell_lg_amount')),
        buy_elg_amount=safe_decimal(record.get('buy_elg_amount')),
        sell_elg_amount=safe_decimal(record.get('sell_elg_amount')),
        net_mf_amount=safe_decimal(record.get('net_mf_amount')),
        metadata=moneyflow_metadata(),
    )


def build_moneyflow_rows(asset, moneyflow_df):
    return [build_moneyflow_row(asset, record) for record in moneyflow_df.to_dict('records')]


def bulk_upsert_moneyflow_rows(rows):
    if not rows:
        return 0
    with transaction.atomic():
        AssetMoneyFlowSnapshot.objects.bulk_create(
            rows,
            batch_size=2000,
            update_conflicts=True,
            unique_fields=['asset', 'date'],
            update_fields=MONEYFLOW_UPDATE_FIELDS,
        )
    return len(rows)


def upsert_moneyflow_rows(asset, moneyflow_df):
    return bulk_upsert_moneyflow_rows(build_moneyflow_rows(asset, moneyflow_df))


def build_margin_row(asset, record):
    """One ``AssetMarginDetailSnapshot`` from a record keyed by field name."""
    return AssetMarginDetailSnapshot(
        asset=asset,
        date=pd.Timestamp(record.get('date')).date(),
        rzye=safe_decimal(record.get('rzye')),
        rqye=safe_decimal(record.get('rqye')),
        rzmre=safe_decimal(record.get('rzmre')),
        rzche=safe_decimal(record.get('rzche')),
        rqyl=safe_decimal(record.get('rqyl')),
        rqchl=safe_decimal(record.get('rqchl')),
        rqmcl=safe_decimal(record.get('rqmcl')),
        rzrqye=safe_decimal(record.get('rzrqye')),
        metadata=margin_metadata(),
    )


def build_margin_rows(asset, margin_df):
    return [build_margin_row(asset, record) for record in margin_df.to_dict('records')]


def bulk_upsert_margin_rows(rows):
    if not rows:
        return 0
    with transaction.atomic():
        AssetMarginDetailSnapshot.objects.bulk_create(
            rows,
            batch_size=2000,
            update_conflicts=True,
            unique_fields=['asset', 'date'],
            update_fields=MARGIN_UPDATE_FIELDS,
        )
    return len(rows)


def upsert_margin_rows(asset, margin_df):
    return bulk_upsert_margin_rows(build_margin_rows(asset, margin_df))


# --- Derived CapitalFlowSnapshot rows -----------------------------------------


def build_capital_flow_snapshot(asset, trade_date, main_force_net_5d, margin_balance_change_5d):
    return CapitalFlowSnapshot(
        asset=asset,
        date=trade_date,
        main_force_net_5d=safe_decimal(main_force_net_5d),
        margin_balance_change_5d=safe_decimal(margin_balance_change_5d),
        metadata=capital_flow_metadata(),
    )


def bulk_upsert_capital_flow_rows(rows):
    if not rows:
        return 0
    with transaction.atomic():
        CapitalFlowSnapshot.objects.bulk_create(
            rows,
            batch_size=2000,
            update_conflicts=True,
            unique_fields=['asset', 'date'],
            update_fields=CAPITAL_FLOW_UPDATE_FIELDS,
        )
    return len(rows)


def build_capital_flow_rows(asset, trading_dates, moneyflow_df, margin_df):
    """The per-asset derivation: provider-date rolling(5) sum and diff(5).

    Kept verbatim from the pre-refactor ``backfill_capital_flow_snapshots``
    command -- it is the reference oracle the by-date vectorized derivation is
    checked against.
    """
    merged = pd.DataFrame({'date': pd.to_datetime(trading_dates)}).sort_values('date')

    if not moneyflow_df.empty:
        moneyflow_derived = moneyflow_df.copy()
        for column in ['buy_lg_amount', 'buy_elg_amount', 'sell_lg_amount', 'sell_elg_amount']:
            moneyflow_derived[column] = pd.to_numeric(moneyflow_derived[column], errors='coerce')
        moneyflow_derived['main_force_daily'] = (
            moneyflow_derived['buy_lg_amount'].fillna(0) +
            moneyflow_derived['buy_elg_amount'].fillna(0) -
            moneyflow_derived['sell_lg_amount'].fillna(0) -
            moneyflow_derived['sell_elg_amount'].fillna(0)
        )
        moneyflow_derived['main_force_net_5d'] = moneyflow_derived['main_force_daily'].rolling(window=5, min_periods=1).sum()
        merged = merged.merge(
            moneyflow_derived[['date', 'main_force_net_5d']],
            on='date',
            how='left',
        )
    else:
        merged['main_force_net_5d'] = None

    if not margin_df.empty:
        margin_derived = margin_df.copy()
        margin_derived['rzrqye'] = pd.to_numeric(margin_derived['rzrqye'], errors='coerce')
        margin_derived['margin_balance_change_5d'] = margin_derived['rzrqye'].diff(periods=5)
        merged = merged.merge(
            margin_derived[['date', 'margin_balance_change_5d']],
            on='date',
            how='left',
        )
    else:
        merged['margin_balance_change_5d'] = None

    rows = []
    for row in merged.itertuples(index=False):
        rows.append(
            CapitalFlowSnapshot(
                asset=asset,
                date=pd.Timestamp(row.date).date(),
                main_force_net_5d=safe_decimal(getattr(row, 'main_force_net_5d', None)),
                margin_balance_change_5d=safe_decimal(getattr(row, 'margin_balance_change_5d', None)),
                metadata=capital_flow_metadata(),
            )
        )
    return rows


def upsert_capital_flow_rows(asset, trading_dates, moneyflow_df, margin_df):
    return bulk_upsert_capital_flow_rows(
        build_capital_flow_rows(asset, trading_dates, moneyflow_df, margin_df)
    )


def load_existing_raw_lookback(model, asset, trade_start, lookback_rows, fields):
    """The newest ``lookback_rows`` raw rows strictly before ``trade_start``."""
    columns = ['date', *fields]
    if lookback_rows <= 0:
        return pd.DataFrame(columns=columns)

    rows = list(
        model.objects.filter(asset=asset, date__lt=trade_start)
        .order_by('-date')
        .values('date', *fields)[:lookback_rows]
    )
    if not rows:
        return pd.DataFrame(columns=columns)

    history_df = pd.DataFrame(rows)
    history_df['date'] = pd.to_datetime(history_df['date'])
    history_df = history_df.sort_values('date').copy()
    return history_df[columns]


def merge_history_with_current(history_df, current_df, fields):
    columns = ['date', *fields]
    frames = []
    if history_df is not None and not history_df.empty:
        frames.append(history_df[columns])
    if current_df is not None and not current_df.empty:
        frames.append(current_df[columns])

    if not frames:
        return pd.DataFrame(columns=columns)

    merged = pd.concat(frames, ignore_index=True)
    merged['date'] = pd.to_datetime(merged['date'])
    merged = merged.sort_values('date')
    merged = merged.drop_duplicates(subset=['date'], keep='last').copy()
    return merged[columns]


def derive_capital_flow_rows_for_asset(asset, trading_dates, moneyflow_df, margin_df, *, trade_start=None):
    """The reference per-asset derivation for one window.

    Mirrors the pre-refactor command's ``_backfill_asset`` after its raw-row
    upsert: load the raw lookback before the window, merge history with the
    window's provider rows (dedup by date, current wins), then derive over the
    merged provider-date series.
    """
    if not trading_dates:
        return []
    if trade_start is None:
        trade_start = trading_dates[0]
    moneyflow_history_df = load_existing_raw_lookback(
        AssetMoneyFlowSnapshot, asset, trade_start, MAIN_FORCE_LOOKBACK_ROWS, MONEYFLOW_FIELDS,
    )
    margin_history_df = load_existing_raw_lookback(
        AssetMarginDetailSnapshot, asset, trade_start, MARGIN_DIFF_LOOKBACK_ROWS, MARGIN_FIELDS,
    )
    return build_capital_flow_rows(
        asset,
        trading_dates,
        merge_history_with_current(moneyflow_history_df, moneyflow_df, MONEYFLOW_FIELDS),
        merge_history_with_current(margin_history_df, margin_df, MARGIN_FIELDS),
    )


# --- Vectorized by-date derivation --------------------------------------------


def _load_lookback_frame(model, asset_ids, trade_date, lookback_rows, fields):
    """Last ``lookback_rows`` provider-date rows per asset before ``trade_date`` plus that date's rows.

    Provider dates, not calendar dates: a suspended asset's lookback reaches back
    to its own previous raw rows, exactly like
    ``load_existing_raw_lookback(..., trade_start=trade_date)`` does per asset.
    """
    columns = ['asset_id', 'date', *fields]
    if lookback_rows <= 0:
        return pd.DataFrame(columns=columns)

    prior_queryset = (
        model.objects.filter(asset_id__in=asset_ids, date__lt=trade_date)
        .order_by()
        .alias(
            lookback_rank=Window(
                expression=RowNumber(),
                partition_by=[F('asset_id')],
                order_by=F('date').desc(),
            )
        )
        .filter(lookback_rank__lte=lookback_rows)
    )
    prior_rows = list(prior_queryset.values('asset_id', 'date', *fields))
    current_rows = list(
        model.objects.filter(asset_id__in=asset_ids, date=trade_date)
        .order_by()
        .values('asset_id', 'date', *fields)
    )
    records = prior_rows + current_rows
    if not records:
        return pd.DataFrame(columns=columns)

    frame = pd.DataFrame(records)
    frame['date'] = pd.to_datetime(frame['date'])
    for column in fields:
        if column not in frame.columns:
            frame[column] = None
    frame = frame.sort_values(['asset_id', 'date'])
    frame = frame.drop_duplicates(subset=['asset_id', 'date'], keep='last').copy()
    return frame[columns]


def _main_force_net_5d_by_asset(frame, trade_date):
    if frame.empty:
        return {}
    moneyflow = frame.copy()
    for column in ['buy_lg_amount', 'buy_elg_amount', 'sell_lg_amount', 'sell_elg_amount']:
        moneyflow[column] = pd.to_numeric(moneyflow[column], errors='coerce')
    moneyflow['main_force_daily'] = (
        moneyflow['buy_lg_amount'].fillna(0) +
        moneyflow['buy_elg_amount'].fillna(0) -
        moneyflow['sell_lg_amount'].fillna(0) -
        moneyflow['sell_elg_amount'].fillna(0)
    )
    # Same rolling kernel as the per-asset path, per asset on the provider-date
    # series sorted by date. The frame is already sorted (asset_id, date), so each
    # group's rolling window sees the same ascending series the oracle saw.
    rolling = (
        moneyflow.groupby('asset_id', sort=False)['main_force_daily']
        .rolling(window=5, min_periods=1).sum()
        .reset_index(level=0, drop=True)
    )
    moneyflow['main_force_net_5d'] = rolling.reindex(moneyflow.index)
    target = moneyflow[moneyflow['date'] == pd.Timestamp(trade_date)]
    return dict(zip(target['asset_id'], target['main_force_net_5d']))


def _margin_balance_change_5d_by_asset(frame, trade_date):
    if frame.empty:
        return {}
    margin = frame.copy()
    margin['rzrqye'] = pd.to_numeric(margin['rzrqye'], errors='coerce')
    margin['margin_balance_change_5d'] = margin.groupby('asset_id', sort=False)['rzrqye'].diff(periods=5)
    target = margin[margin['date'] == pd.Timestamp(trade_date)]
    return dict(zip(target['asset_id'], target['margin_balance_change_5d']))


def derive_capital_flow_for_date(trade_date):
    """Vectorized ``CapitalFlowSnapshot`` derivation for one session.

    Writes one row for every asset that has an OHLCV bar on ``trade_date``
    (whether or not raw moneyflow/margin rows exist for it), replicating
    ``derive_capital_flow_rows_for_asset`` for the single-date window
    ``[trade_date, trade_date]``:

    * moneyflow series = the last ``MAIN_FORCE_LOOKBACK_ROWS`` raw rows strictly
      before the date plus the date's own row; ``main_force_daily`` fills null
      legs with 0 and ``rolling(5, min_periods=1).sum()`` is taken over that
      provider-date series;
    * margin series = the last ``MARGIN_DIFF_LOOKBACK_ROWS`` raw rows strictly
      before the date plus the date's own row; ``diff(5)`` of ``rzrqye``;
    * a missing raw row on the date leaves that measure ``None``, because the
      oracle's left merge onto the trading date yields NaN.

    Returns the number of snapshot rows upserted.
    """
    resolved = trade_date if isinstance(trade_date, date) else date.fromisoformat(str(trade_date))
    asset_ids = list(OHLCV.objects.filter(date=resolved).values_list('asset_id', flat=True))
    if not asset_ids:
        return 0

    moneyflow_frame = _load_lookback_frame(
        AssetMoneyFlowSnapshot, asset_ids, resolved, MAIN_FORCE_LOOKBACK_ROWS, MONEYFLOW_FIELDS,
    )
    margin_frame = _load_lookback_frame(
        AssetMarginDetailSnapshot, asset_ids, resolved, MARGIN_DIFF_LOOKBACK_ROWS, MARGIN_FIELDS,
    )
    main_force_by_asset = _main_force_net_5d_by_asset(moneyflow_frame, resolved)
    margin_by_asset = _margin_balance_change_5d_by_asset(margin_frame, resolved)

    asset_map = Asset.objects.in_bulk(asset_ids)
    rows = [
        build_capital_flow_snapshot(
            asset_map[asset_id],
            resolved,
            main_force_by_asset.get(asset_id),
            margin_by_asset.get(asset_id),
        )
        for asset_id in asset_ids
        if asset_id in asset_map
    ]
    return bulk_upsert_capital_flow_rows(rows)
