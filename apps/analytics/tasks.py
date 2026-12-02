from celery import shared_task
from django.utils import timezone
from django.conf import settings
from django.core.mail import send_mail
import logging
import pandas as pd
import numpy as np
import talib
from datetime import date, timedelta
from decimal import Decimal
from urllib import request as urllib_request
from urllib import error as urllib_error
import json

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from apps.core.date_floor import session_key_timestamp
from apps.markets.benchmarking import ensure_pit_membership_coverage, point_in_time_union_asset_ids
from apps.markets.models import Asset, OHLCV
from .consumers import ALERTS_GROUP
from .indicator_params import canonical_param_key
from .models import TechnicalIndicator, AlertRule, AlertEvent, SignalEvent
from .technical_staleness import (
    exact_trading_window_available,
    latest_official_trade_date,
    ordered_trading_dates_for_asset,
    trading_date_positions,
    trailing_indicator_window_is_fresh,
)

logger = logging.getLogger(__name__)


def _resolve_target_date(target_date=None):
    """The session day a caller asked about, in the shape ``apps.markets.tasks`` uses.

    ``timezone.now().date()`` is the A-share session date by construction -- the UTC
    day boundary is 08:00 Beijing, which is exactly ``SESSION_DAY_BOUNDARY`` -- so it
    is the right fallback and equals ``session_today()`` at every instant.
    Deliberately not ``session_today()`` itself: that cannot be overridden, so a
    historical replay handed an explicit date would keep computing today.
    """
    if target_date:
        try:
            return date.fromisoformat(str(target_date))
        except ValueError:
            return timezone.now().date()
    return timezone.now().date()


def get_ohlcv_df(asset_id, days_history=200, end_date=None):
    """
    Fetches the last N days of OHLCV data for an asset and returns a DataFrame.
    """
    end_date = end_date or timezone.now().date()
    start_date = end_date - timedelta(days=days_history)
    
    ohlcv_qs = OHLCV.objects.filter(
        asset_id=asset_id,
        date__gte=start_date,
        date__lte=end_date,
    ).order_by('date').values('date', 'open', 'high', 'low', 'close', 'volume')
    
    if not ohlcv_qs.exists():
        return pd.DataFrame()
        
    df = pd.DataFrame.from_records(ohlcv_qs)
    df.set_index('date', inplace=True)
    
    # Ensure dtypes are correct for TA-Lib
    df['open'] = df['open'].astype(float)
    df['high'] = df['high'].astype(float)
    df['low'] = df['low'].astype(float)
    df['close'] = df['close'].astype(float)
    df['volume'] = df['volume'].astype(float)
    
    return df


def _asset_ohlcv_context(asset_id, days_history=200, end_date=None):
    asset = Asset.objects.select_related('market').get(id=asset_id)
    as_of = end_date or timezone.now().date()
    df = get_ohlcv_df(asset_id, days_history=days_history, end_date=as_of)
    ordered_trading_dates = ordered_trading_dates_for_asset(asset, as_of)
    position_map = trading_date_positions(ordered_trading_dates)
    current_trade_date = latest_official_trade_date(ordered_trading_dates, as_of)
    actual_dates = list(df.index) if not df.empty else []
    return asset, df, actual_dates, current_trade_date, position_map

@shared_task
def calculate_rsi_for_asset(asset_id, timeperiod=14):
    """
    Calculates the Relative Strength Index (RSI) for a given asset and saves it.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    if df.empty or len(df) < timeperiod:
        print(f"Not enough data for RSI calculation for asset {asset_id}.")
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='RSI',
        parameters={'timeperiod': timeperiod},
    ):
        print(f"Skipping stale RSI calculation for asset {asset_id}.")
        return

    rsi_values = talib.RSI(df['close'], timeperiod=timeperiod)
    
    last_valid_index = rsi_values.last_valid_index()
    if last_valid_index is None:
        print(f"RSI calculation resulted in all NaNs for asset {asset_id}.")
        return
        
    latest_rsi = rsi_values[last_valid_index]
    latest_date = last_valid_index
    
    # Convert date to datetime for TechnicalIndicator model
    latest_timestamp = session_key_timestamp(latest_date)
    
    obj, created = TechnicalIndicator.objects.get_or_create(
        asset=asset,
        timestamp=latest_timestamp,
        indicator_type='RSI',
        parameters={'timeperiod': timeperiod},
        defaults={'value': latest_rsi}
    )
    action = "Created" if created else "Updated"
    print(f"{action} RSI for {asset.symbol} on {latest_date}: {latest_rsi}")


@shared_task
def calculate_macd_for_asset(asset_id, fastperiod=12, slowperiod=26, signalperiod=9):
    """
    Calculates the Moving Average Convergence Divergence (MACD) for a given asset and saves it.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    if df.empty or len(df) < slowperiod:
        print(f"Not enough data for MACD calculation for asset {asset_id}.")
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='MACD',
        parameters={
            'fastperiod': fastperiod,
            'slowperiod': slowperiod,
            'signalperiod': signalperiod,
        },
    ):
        print(f"Skipping stale MACD calculation for asset {asset_id}.")
        return

    macd, macdsignal, macdhist = talib.MACD(
        df['close'], fastperiod=fastperiod, slowperiod=slowperiod, signalperiod=signalperiod
    )
    
    last_valid_index = macd.last_valid_index()
    if last_valid_index is None:
        print(f"MACD calculation resulted in all NaNs for asset {asset_id}.")
        return
        
    latest_macd = macd[last_valid_index]
    latest_date = last_valid_index
    
    # Convert date to datetime for TechnicalIndicator model
    latest_timestamp = session_key_timestamp(latest_date)

    obj, created = TechnicalIndicator.objects.get_or_create(
        asset=asset,
        timestamp=latest_timestamp,
        indicator_type='MACD',
        parameters={'fastperiod': fastperiod, 'slowperiod': slowperiod, 'signalperiod': signalperiod},
        defaults={'value': latest_macd}
    )
    action = "Created" if created else "Updated"
    print(f"{action} MACD for {asset.symbol} on {latest_date}: {latest_macd}")


@shared_task
def calculate_bollinger_bands_for_asset(asset_id, timeperiod=20, nbdevup=2, nbdevdn=2):
    """
    Calculates Bollinger Bands (upper, middle, lower) for a given asset.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    if df.empty or len(df) < timeperiod:
        print(f"Not enough data for Bollinger Bands calculation for asset {asset_id}.")
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='BBANDS',
        parameters={'timeperiod': timeperiod, 'nbdevup': nbdevup, 'nbdevdn': nbdevdn},
    ):
        print(f"Skipping stale Bollinger Bands calculation for asset {asset_id}.")
        return

    upper, middle, lower = talib.BBANDS(
        df['close'], timeperiod=timeperiod, nbdevup=nbdevup, nbdevdn=nbdevdn
    )
    
    last_valid_index = upper.last_valid_index()
    if last_valid_index is None:
        print(f"Bollinger Bands calculation resulted in all NaNs for asset {asset_id}.")
        return
        
    latest_date = last_valid_index
    latest_timestamp = session_key_timestamp(latest_date)
    
    # Look up by the canonical INPUT key, not by the payload. The payload carries the
    # computed bands, so a payload-keyed lookup can never match the row it just wrote:
    # every run inserted a new row and the update branch below was dead code.
    band_inputs = {'timeperiod': timeperiod, 'nbdevup': nbdevup, 'nbdevdn': nbdevdn}
    band_payload = {
        **band_inputs,
        'upper': float(upper[last_valid_index]),
        'middle': float(middle[last_valid_index]),
        'lower': float(lower[last_valid_index]),
    }
    obj, created = TechnicalIndicator.objects.get_or_create(
        asset=asset,
        timestamp=latest_timestamp,
        indicator_type='BBANDS',
        param_key=canonical_param_key('BBANDS', band_inputs),
        defaults={
            'value': float(middle[last_valid_index]),
            'parameters': band_payload,
        }
    )
    if not created:
        obj.value = float(middle[last_valid_index])
        obj.parameters = band_payload
        obj.save()
    
    action = "Created" if created else "Updated"
    print(f"{action} Bollinger Bands for {asset.symbol} on {latest_date}")


@shared_task
def calculate_sma_for_asset(asset_id, timeperiods=[5, 10, 20, 50, 100, 200]):
    """
    Calculates Simple Moving Averages for multiple periods.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    if df.empty:
        print(f"Not enough data for SMA calculation for asset {asset_id}.")
        return

    
    for period in timeperiods:
        if len(df) < period:
            continue
        if not trailing_indicator_window_is_fresh(
            actual_dates,
            current_trade_date,
            position_map,
            indicator_type='SMA',
            parameters={'timeperiod': period},
        ):
            continue
            
        sma_values = talib.SMA(df['close'], timeperiod=period)
        last_valid_index = sma_values.last_valid_index()
        
        if last_valid_index is None:
            continue
            
        latest_sma = sma_values[last_valid_index]
        latest_date = last_valid_index
        latest_timestamp = session_key_timestamp(latest_date)
        
        obj, created = TechnicalIndicator.objects.get_or_create(
            asset=asset,
            timestamp=latest_timestamp,
            indicator_type=f'SMA',
            parameters={'timeperiod': period},
            defaults={'value': latest_sma}
        )
        if not created:
            obj.value = latest_sma
            obj.save()
        
        print(f"{'Created' if created else 'Updated'} SMA-{period} for {asset.symbol}")


@shared_task
def calculate_ema_for_asset(asset_id, timeperiods=[5, 10, 20, 50, 100, 200]):
    """
    Calculates Exponential Moving Averages for multiple periods.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    if df.empty:
        print(f"Not enough data for EMA calculation for asset {asset_id}.")
        return

    
    for period in timeperiods:
        if len(df) < period:
            continue
        if not trailing_indicator_window_is_fresh(
            actual_dates,
            current_trade_date,
            position_map,
            indicator_type='EMA',
            parameters={'timeperiod': period},
        ):
            continue
            
        ema_values = talib.EMA(df['close'], timeperiod=period)
        last_valid_index = ema_values.last_valid_index()
        
        if last_valid_index is None:
            continue
            
        latest_ema = ema_values[last_valid_index]
        latest_date = last_valid_index
        latest_timestamp = session_key_timestamp(latest_date)
        
        obj, created = TechnicalIndicator.objects.get_or_create(
            asset=asset,
            timestamp=latest_timestamp,
            indicator_type=f'EMA',
            parameters={'timeperiod': period},
            defaults={'value': latest_ema}
        )
        if not created:
            obj.value = latest_ema
            obj.save()
        
        print(f"{'Created' if created else 'Updated'} EMA-{period} for {asset.symbol}")


@shared_task
def calculate_stochastic_for_asset(asset_id, fastk_period=14, slowk_period=3, slowd_period=3):
    """
    Calculates Stochastic Oscillator (%K and %D lines).
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    required_period = max(fastk_period, slowk_period) + slowd_period
    if df.empty or len(df) < required_period:
        print(f"Not enough data for Stochastic calculation for asset {asset_id}.")
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='STOCH',
        parameters={
            'fastk_period': fastk_period,
            'slowk_period': slowk_period,
            'slowd_period': slowd_period,
        },
    ):
        print(f"Skipping stale Stochastic calculation for asset {asset_id}.")
        return

    slowk, slowd = talib.STOCH(
        df['high'], df['low'], df['close'],
        fastk_period=fastk_period,
        slowk_period=slowk_period,
        slowk_matype=0,
        slowd_period=slowd_period,
        slowd_matype=0
    )
    
    last_valid_index = slowk.last_valid_index()
    if last_valid_index is None:
        print(f"Stochastic calculation resulted in all NaNs for asset {asset_id}.")
        return
        
    latest_date = last_valid_index
    latest_timestamp = session_key_timestamp(latest_date)
    
    obj, created = TechnicalIndicator.objects.get_or_create(
        asset=asset,
        timestamp=latest_timestamp,
        indicator_type='STOCH',
        parameters={
            'fastk_period': fastk_period,
            'slowk_period': slowk_period,
            'slowd_period': slowd_period
        },
        defaults={
            'value': float(slowk[last_valid_index]),
            'parameters': {
                'fastk_period': fastk_period,
                'slowk_period': slowk_period,
                'slowd_period': slowd_period,
                'slowk': float(slowk[last_valid_index]),
                'slowd': float(slowd[last_valid_index])
            }
        }
    )
    if not created:
        obj.value = float(slowk[last_valid_index])
        obj.parameters = {
            'fastk_period': fastk_period,
            'slowk_period': slowk_period,
            'slowd_period': slowd_period,
            'slowk': float(slowk[last_valid_index]),
            'slowd': float(slowd[last_valid_index])
        }
        obj.save()
    
    action = "Created" if created else "Updated"
    print(f"{action} Stochastic for {asset.symbol} on {latest_date}")


@shared_task
def calculate_adx_for_asset(asset_id, timeperiod=14):
    """
    Calculates Average Directional Index (ADX) for trend strength.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    if df.empty or len(df) < timeperiod * 2:
        print(f"Not enough data for ADX calculation for asset {asset_id}.")
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='ADX',
        parameters={'timeperiod': timeperiod},
    ):
        print(f"Skipping stale ADX calculation for asset {asset_id}.")
        return

    adx = talib.ADX(df['high'], df['low'], df['close'], timeperiod=timeperiod)
    plus_di = talib.PLUS_DI(df['high'], df['low'], df['close'], timeperiod=timeperiod)
    minus_di = talib.MINUS_DI(df['high'], df['low'], df['close'], timeperiod=timeperiod)
    
    last_valid_index = adx.last_valid_index()
    if last_valid_index is None:
        print(f"ADX calculation resulted in all NaNs for asset {asset_id}.")
        return
        
    latest_date = last_valid_index
    latest_timestamp = session_key_timestamp(latest_date)
    
    obj, created = TechnicalIndicator.objects.get_or_create(
        asset=asset,
        timestamp=latest_timestamp,
        indicator_type='ADX',
        parameters={'timeperiod': timeperiod},
        defaults={
            'value': float(adx[last_valid_index]),
            'parameters': {
                'timeperiod': timeperiod,
                'adx': float(adx[last_valid_index]),
                'plus_di': float(plus_di[last_valid_index]),
                'minus_di': float(minus_di[last_valid_index])
            }
        }
    )
    if not created:
        obj.value = float(adx[last_valid_index])
        obj.parameters = {
            'timeperiod': timeperiod,
            'adx': float(adx[last_valid_index]),
            'plus_di': float(plus_di[last_valid_index]),
            'minus_di': float(minus_di[last_valid_index])
        }
        obj.save()
    
    action = "Created" if created else "Updated"
    print(f"{action} ADX for {asset.symbol} on {latest_date}")


@shared_task
def calculate_obv_for_asset(asset_id):
    """
    Calculates On-Balance Volume (OBV) indicator.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id)
    if df.empty or len(df) < 2:
        print(f"Not enough data for OBV calculation for asset {asset_id}.")
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='OBV',
        parameters={},
    ):
        print(f"Skipping stale OBV calculation for asset {asset_id}.")
        return

    obv_values = talib.OBV(df['close'], df['volume'])
    
    last_valid_index = obv_values.last_valid_index()
    if last_valid_index is None:
        print(f"OBV calculation resulted in all NaNs for asset {asset_id}.")
        return
        
    latest_obv = obv_values[last_valid_index]
    latest_date = last_valid_index
    latest_timestamp = session_key_timestamp(latest_date)
    
    obj, created = TechnicalIndicator.objects.get_or_create(
        asset=asset,
        timestamp=latest_timestamp,
        indicator_type='OBV',
        parameters={},
        defaults={'value': latest_obv}
    )
    if not created:
        obj.value = latest_obv
        obj.save()
    
    action = "Created" if created else "Updated"
    print(f"{action} OBV for {asset.symbol} on {latest_date}: {latest_obv}")


@shared_task
def calculate_fibonacci_retracement_for_asset(asset_id, lookback_days=60):
    """
    Calculates Fibonacci retracement levels using the recent high/low range.
    """
    if lookback_days <= 1:
        print(f"Invalid lookback_days={lookback_days} for Fibonacci calculation.")
        return

    asset = Asset.objects.select_related('market').get(id=asset_id)
    candles = list(
        OHLCV.objects.filter(asset_id=asset_id, date__lte=timezone.now().date()).order_by('-date')[:lookback_days]
    )
    if len(candles) < 2:
        print(f"Not enough data for Fibonacci calculation for asset {asset_id}.")
        return

    ordered_trading_dates = ordered_trading_dates_for_asset(asset, timezone.now().date())
    current_trade_date = latest_official_trade_date(ordered_trading_dates, timezone.now().date())
    position_map = trading_date_positions(ordered_trading_dates)
    actual_dates = [candle.date for candle in reversed(candles)]
    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='FIB_RET',
        parameters={'lookback_days': lookback_days},
    ):
        print(f"Skipping stale Fibonacci calculation for asset {asset_id}.")
        return

    period_high = max(float(c.high) for c in candles)
    period_low = min(float(c.low) for c in candles)
    price_range = period_high - period_low
    if price_range <= 0:
        print(f"Invalid price range for Fibonacci calculation for asset {asset_id}.")
        return

    latest = candles[0]
    latest_date = latest.date
    latest_timestamp = session_key_timestamp(latest_date)

    levels = {
        '0.236': period_high - price_range * 0.236,
        '0.382': period_high - price_range * 0.382,
        '0.500': period_high - price_range * 0.500,
        '0.618': period_high - price_range * 0.618,
        '0.786': period_high - price_range * 0.786,
    }

    params = {
        'lookback_days': lookback_days,
        'high': period_high,
        'low': period_low,
        'range': price_range,
        'levels': levels,
        'close': float(latest.close),
    }

    # Same defect as BBANDS: the payload carries high/low/range/levels/close, so a
    # payload-keyed lookup never matches and the update branch was dead. The nested
    # levels dict also made a payload-derived key exceed the column width.
    obj, created = TechnicalIndicator.objects.get_or_create(
        asset=asset,
        timestamp=latest_timestamp,
        indicator_type='FIB_RET',
        param_key=canonical_param_key('FIB_RET', {'lookback_days': lookback_days}),
        defaults={
            'value': levels['0.500'],
            'parameters': params,
        }
    )
    if not created:
        obj.value = levels['0.500']
        obj.parameters = params
        obj.save()

    action = "Created" if created else "Updated"
    print(f"{action} Fibonacci retracement for {asset.symbol} on {latest_date}")


@shared_task
def calculate_indicators_for_all_assets(ts_codes=None, target_date=None):
    """Queue every indicator calculator for the assets ``ts_codes`` names.

    ``ts_codes=None`` keeps the whole-table sweep the manual recalculate endpoint
    relies on; the daily chain passes the dispatcher's current union, i.e. the exact
    set of assets whose bars the header just wrote. Narrowing matters because the
    unnarrowed path is ~17,000 broker publishes per night.

    ``target_date`` is carried only so every link of the post-sync chain has one
    shape. Nothing below this step takes an explicit as-of -- the per-asset
    calculators read the newest bar themselves -- so it is not forwarded.
    """
    target_assets = Asset.objects.order_by('id')
    if ts_codes is not None:
        target_assets = target_assets.filter(ts_code__in=ts_codes)
    asset_ids = list(target_assets.values_list('id', flat=True))
    print(f"Queueing indicator calculations for {len(asset_ids)} assets.")
    
    for asset_id in asset_ids:
        # Original indicators
        calculate_rsi_for_asset.delay(asset_id=asset_id)
        calculate_macd_for_asset.delay(asset_id=asset_id)
        
        # New Phase 8 indicators
        calculate_bollinger_bands_for_asset.delay(asset_id=asset_id)
        calculate_sma_for_asset.delay(asset_id=asset_id)
        calculate_ema_for_asset.delay(asset_id=asset_id)
        calculate_stochastic_for_asset.delay(asset_id=asset_id)
        calculate_adx_for_asset.delay(asset_id=asset_id)
        calculate_obv_for_asset.delay(asset_id=asset_id)
        calculate_fibonacci_retracement_for_asset.delay(asset_id=asset_id)
    
    return f"Successfully queued calculations for {len(asset_ids)} assets."


@shared_task(soft_time_limit=600, time_limit=660)
def calculate_indicators_step(previous=None, target_date=None):
    """Post-sync chain link 2: fan out the indicator jobs, then pass the day onward.

    ``previous`` is first and defaulted because celery invokes a chain link with its
    predecessor's return value as positional argument 0; every business argument is
    a kwarg so that value can never land in one. The incoming dict is merged rather
    than replaced: the links behind this one still need ``ts_codes`` and
    ``target_date``, and the chain has no other channel to carry them.

    Why 600 s / 660 s instead of the global 60 s / 300 s pair: narrowed, this step is
    ~4,500 publishes at 1-3 ms over the LAN (5-14 s), but the unnarrowed path the
    recalculate endpoint uses is ~17,000 (17-52 s) of pure broker round trips before
    a single calculation starts. 300 s would leave almost no margin on a busy host.
    """
    summary = dict(previous) if isinstance(previous, dict) else {}
    summary['indicators'] = calculate_indicators_for_all_assets(
        ts_codes=summary.get('ts_codes'),
        target_date=target_date,
    )
    return summary


# ---------------------------------------------------------------------------
# Phase 10: Signal Event helpers and tasks
# ---------------------------------------------------------------------------

def _save_signal_event(asset, signal_type, timestamp, description, metadata):
    """Create or update a SignalEvent record (idempotent on unique_together)."""
    obj, created = SignalEvent.objects.get_or_create(
        asset=asset,
        timestamp=timestamp,
        signal_type=signal_type,
        defaults={'description': description, 'metadata': metadata},
    )
    return obj, created


def persist_ranked_rs_scores(ranked_scores, timestamp, update_existing=False):
    """Persist RS_SCORE indicators and HIGH_RS_SCORE events from a descending ranking."""
    total = len(ranked_scores)
    if total == 0:
        return {
            'indicator_rows': 0,
            'signal_rows': 0,
            'top_cutoff': 0,
            'total_ranked_assets': 0,
        }

    top_cutoff = max(1, int(total * 0.2))
    asset_map = Asset.objects.in_bulk([int(asset_id) for asset_id, _ in ranked_scores])

    if update_existing:
        indicator_rows = 0
        signal_rows = 0
        for rank, (asset_id, momentum_20d) in enumerate(ranked_scores, start=1):
            asset = asset_map.get(int(asset_id))
            if asset is None:
                continue

            rs_score = Decimal(str(1.0 - ((rank - 1) / total)))
            obj, created = TechnicalIndicator.objects.get_or_create(
                asset=asset,
                timestamp=timestamp,
                indicator_type='RS_SCORE',
                parameters={},
                defaults={'value': rs_score},
            )
            if not created:
                obj.value = rs_score
                obj.save(update_fields=['value'])
            indicator_rows += 1

            if rank <= top_cutoff:
                _, signal_created = _save_signal_event(
                    asset,
                    'HIGH_RS_SCORE',
                    timestamp,
                    f'Top 20% RS: rank #{rank}/{total}, 20d return={momentum_20d:.1%}, score={float(rs_score):.3f}',
                    {
                        'rank': rank,
                        'total': total,
                        'momentum_20d': momentum_20d,
                        'rs_score': float(rs_score),
                    },
                )
                signal_rows += int(signal_created)

        return {
            'indicator_rows': indicator_rows,
            'signal_rows': signal_rows,
            'top_cutoff': top_cutoff,
            'total_ranked_assets': total,
        }

    indicators = []
    signals = []
    for rank, (asset_id, momentum_20d) in enumerate(ranked_scores, start=1):
        asset_id = int(asset_id)
        if asset_id not in asset_map:
            continue

        rs_score = Decimal(str(1.0 - ((rank - 1) / total)))
        indicators.append(
            TechnicalIndicator(
                asset_id=asset_id,
                timestamp=timestamp,
                indicator_type='RS_SCORE',
                value=rs_score,
                parameters={},
            )
        )

        if rank <= top_cutoff:
            signals.append(
                SignalEvent(
                    asset_id=asset_id,
                    signal_type='HIGH_RS_SCORE',
                    timestamp=timestamp,
                    description=(
                        f'Top 20% RS: rank #{rank}/{total}, '
                        f'20d return={momentum_20d:.1%}, score={float(rs_score):.3f}'
                    ),
                    metadata={
                        'rank': rank,
                        'total': total,
                        'momentum_20d': momentum_20d,
                        'rs_score': float(rs_score),
                    },
                )
            )

    if indicators:
        # bulk_create bypasses save(), so the derived key is set at the choke point.
        for row in indicators:
            row.param_key = canonical_param_key(row.indicator_type, row.parameters)
        TechnicalIndicator.objects.bulk_create(indicators, batch_size=5000, ignore_conflicts=True)
    if signals:
        SignalEvent.objects.bulk_create(signals, batch_size=5000, ignore_conflicts=True)

    return {
        'indicator_rows': len(indicators),
        'signal_rows': len(signals),
        'top_cutoff': top_cutoff,
        'total_ranked_assets': total,
    }


@shared_task
def calculate_ma_signals_for_asset(asset_id):
    """
    Computes MA5/10/20/60 and detects golden cross, death cross, and alignment signals.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id, days_history=200)
    if df.empty or len(df) < 62:
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='SMA',
        parameters={'timeperiod': 60},
    ):
        return


    ma5 = talib.SMA(df['close'], timeperiod=5)
    ma10 = talib.SMA(df['close'], timeperiod=10)
    ma20 = talib.SMA(df['close'], timeperiod=20)
    ma60 = talib.SMA(df['close'], timeperiod=60)

    if pd.isna(ma5.iloc[-1]) or pd.isna(ma20.iloc[-1]):
        return
    if pd.isna(ma5.iloc[-2]) or pd.isna(ma20.iloc[-2]):
        return

    today_ma5 = float(ma5.iloc[-1])
    today_ma20 = float(ma20.iloc[-1])
    prev_ma5 = float(ma5.iloc[-2])
    prev_ma20 = float(ma20.iloc[-2])
    today_ma10 = float(ma10.iloc[-1]) if not pd.isna(ma10.iloc[-1]) else None
    today_ma60 = float(ma60.iloc[-1]) if not pd.isna(ma60.iloc[-1]) else None

    latest_date = df.index[-1]
    latest_timestamp = session_key_timestamp(latest_date)
    close_today = float(df['close'].iloc[-1])

    # Golden cross: MA5 crosses above MA20
    if prev_ma5 <= prev_ma20 and today_ma5 > today_ma20:
        _save_signal_event(
            asset, 'GOLDEN_CROSS', latest_timestamp,
            f'Golden Cross: MA5={today_ma5:.2f} crossed above MA20={today_ma20:.2f}',
            {'ma5': today_ma5, 'ma20': today_ma20, 'close': close_today},
        )

    # Death cross: MA5 crosses below MA20
    if prev_ma5 >= prev_ma20 and today_ma5 < today_ma20:
        _save_signal_event(
            asset, 'DEATH_CROSS', latest_timestamp,
            f'Death Cross: MA5={today_ma5:.2f} crossed below MA20={today_ma20:.2f}',
            {'ma5': today_ma5, 'ma20': today_ma20, 'close': close_today},
        )

    # Bull / bear MA alignment
    if today_ma10 and today_ma60:
        if today_ma5 > today_ma10 > today_ma20 > today_ma60:
            _save_signal_event(
                asset, 'MA_BULL_ALIGN', latest_timestamp,
                (f'Bull MA Alignment: MA5={today_ma5:.2f} > MA10={today_ma10:.2f} '
                 f'> MA20={today_ma20:.2f} > MA60={today_ma60:.2f}'),
                {'ma5': today_ma5, 'ma10': today_ma10, 'ma20': today_ma20, 'ma60': today_ma60},
            )
        elif today_ma5 < today_ma10 < today_ma20 < today_ma60:
            _save_signal_event(
                asset, 'MA_BEAR_ALIGN', latest_timestamp,
                (f'Bear MA Alignment: MA5={today_ma5:.2f} < MA10={today_ma10:.2f} '
                 f'< MA20={today_ma20:.2f} < MA60={today_ma60:.2f}'),
                {'ma5': today_ma5, 'ma10': today_ma10, 'ma20': today_ma20, 'ma60': today_ma60},
            )

    print(f"MA signals calculated for {asset.symbol}")


@shared_task
def calculate_bollinger_signals_for_asset(asset_id, timeperiod=20, nbdevup=2, nbdevdn=2):
    """
    Detects Bollinger Band squeeze, price breakouts, and combined RSI+BB overbought/oversold.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id, days_history=100)
    if df.empty or len(df) < timeperiod + 14:
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='BBANDS',
        parameters={'timeperiod': timeperiod, 'nbdevup': nbdevup, 'nbdevdn': nbdevdn},
    ):
        return


    upper, middle, lower = talib.BBANDS(
        df['close'], timeperiod=timeperiod, nbdevup=nbdevup, nbdevdn=nbdevdn
    )
    rsi = None
    if trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='RSI',
        parameters={'timeperiod': 14},
    ):
        rsi = talib.RSI(df['close'], timeperiod=14)

    latest_date = df.index[-1]
    if pd.isna(upper[latest_date]) or pd.isna(lower[latest_date]):
        return

    close = float(df['close'][latest_date])
    u = float(upper[latest_date])
    m = float(middle[latest_date])
    l = float(lower[latest_date])
    bandwidth = (u - l) / m if m > 0 else 0
    rsi_val = float(rsi[latest_date]) if rsi is not None and not pd.isna(rsi[latest_date]) else None
    latest_timestamp = session_key_timestamp(latest_date)

    if bandwidth < 0.05:
        _save_signal_event(
            asset, 'BB_SQUEEZE', latest_timestamp,
            f'Bollinger Band Squeeze: bandwidth={bandwidth:.4f} (< 5%)',
            {'upper': u, 'middle': m, 'lower': l, 'bandwidth': bandwidth, 'close': close},
        )

    if close > u:
        _save_signal_event(
            asset, 'BB_BREAKOUT_UP', latest_timestamp,
            f'Price breakout above upper band: close={close:.2f} > upper={u:.2f}',
            {'upper': u, 'middle': m, 'lower': l, 'close': close},
        )

    if close < l:
        _save_signal_event(
            asset, 'BB_BREAKOUT_DOWN', latest_timestamp,
            f'Price breakout below lower band: close={close:.2f} < lower={l:.2f}',
            {'upper': u, 'middle': m, 'lower': l, 'close': close},
        )

    if rsi_val is not None and close >= u * 0.98 and rsi_val > 70:
        _save_signal_event(
            asset, 'BB_RSI_OVERBOUGHT', latest_timestamp,
            f'Overbought: close={close:.2f} near upper={u:.2f}, RSI={rsi_val:.1f}',
            {'upper': u, 'lower': l, 'close': close, 'rsi': rsi_val},
        )

    if rsi_val is not None and close <= l * 1.02 and rsi_val < 30:
        _save_signal_event(
            asset, 'BB_RSI_OVERSOLD', latest_timestamp,
            f'Oversold: close={close:.2f} near lower={l:.2f}, RSI={rsi_val:.1f}',
            {'upper': u, 'lower': l, 'close': close, 'rsi': rsi_val},
        )

    print(f"Bollinger Band signals calculated for {asset.symbol}")


@shared_task
def calculate_volume_signals_for_asset(asset_id, avg_period=20, spike_multiplier=2.0):
    """
    Detects volume spikes and volume-price divergence signals using OBV.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id, days_history=60)
    if df.empty or len(df) < avg_period + 2:
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        required_points=avg_period,
        max_gap=5,
    ):
        return


    avg_volume = df['volume'].iloc[-(avg_period + 1):-1].mean()
    latest_volume = float(df['volume'].iloc[-1])
    latest_close = float(df['close'].iloc[-1])
    latest_date = df.index[-1]
    latest_timestamp = session_key_timestamp(latest_date)

    if avg_volume > 0:
        volume_ratio = latest_volume / avg_volume
        if volume_ratio >= spike_multiplier:
            _save_signal_event(
                asset, 'VOLUME_SPIKE', latest_timestamp,
                f'Volume spike: {volume_ratio:.1f}x average ({latest_volume:.0f} vs avg {avg_volume:.0f})',
                {'volume': latest_volume, 'avg_volume': avg_volume, 'ratio': volume_ratio, 'close': latest_close},
            )

    # Volume-price divergence via 5-day OBV trend vs price trend
    if len(df) >= 7 and exact_trading_window_available(actual_dates, current_trade_date, position_map, 5):
        obv = talib.OBV(df['close'], df['volume'])
        obv_5d_ago = float(obv.iloc[-6])
        obv_now = float(obv.iloc[-1])
        close_5d_ago = float(df['close'].iloc[-6])
        price_5d_return = (latest_close - close_5d_ago) / close_5d_ago if close_5d_ago > 0 else 0
        obv_change = obv_now - obv_5d_ago

        if price_5d_return >= 0.03 and obv_change < 0:
            _save_signal_event(
                asset, 'VOLUME_PRICE_DIVERGENCE', latest_timestamp,
                f'Bearish divergence: price +{price_5d_return:.1%} over 5d but OBV declining',
                {'price_5d_return': price_5d_return, 'obv_change': obv_change, 'type': 'bearish'},
            )
        elif price_5d_return <= -0.03 and obv_change > 0:
            _save_signal_event(
                asset, 'VOLUME_PRICE_DIVERGENCE', latest_timestamp,
                f'Bullish divergence: price {price_5d_return:.1%} over 5d but OBV rising',
                {'price_5d_return': price_5d_return, 'obv_change': obv_change, 'type': 'bullish'},
            )

    print(f"Volume signals calculated for {asset.symbol}")


@shared_task
def calculate_momentum_signals_for_asset(asset_id):
    """
    Calculates 5/10/20-day momentum as TechnicalIndicator values.
    Flags MOMENTUM_UP_5D / MOMENTUM_DOWN_5D when 5-day move exceeds ±5%.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id, days_history=60)
    if df.empty or len(df) < 22:
        return


    latest_close = float(df['close'].iloc[-1])
    latest_date = df.index[-1]
    latest_timestamp = session_key_timestamp(latest_date)

    for n_days in [5, 10, 20]:
        if len(df) <= n_days:
            continue
        if not exact_trading_window_available(actual_dates, current_trade_date, position_map, n_days):
            continue
        past_close = float(df['close'].iloc[-(n_days + 1)])
        if past_close <= 0:
            continue
        momentum = (latest_close - past_close) / past_close

        obj, created = TechnicalIndicator.objects.get_or_create(
            asset=asset,
            timestamp=latest_timestamp,
            indicator_type=f'MOM_{n_days}D',
            parameters={'n_days': n_days},
            defaults={'value': momentum},
        )
        if not created:
            obj.value = momentum
            obj.save()

    # Signal flags for 5-day momentum
    if exact_trading_window_available(actual_dates, current_trade_date, position_map, 5):
        past_close_5d = float(df['close'].iloc[-6])
    else:
        past_close_5d = 0.0
    if past_close_5d > 0:
        momentum_5d = (latest_close - past_close_5d) / past_close_5d
        if momentum_5d >= 0.05:
            _save_signal_event(
                asset, 'MOMENTUM_UP_5D', latest_timestamp,
                f'Strong upward 5-day momentum: +{momentum_5d:.1%}',
                {'momentum': momentum_5d, 'close': latest_close, 'close_5d_ago': past_close_5d},
            )
        elif momentum_5d <= -0.05:
            _save_signal_event(
                asset, 'MOMENTUM_DOWN_5D', latest_timestamp,
                f'Strong downward 5-day momentum: {momentum_5d:.1%}',
                {'momentum': momentum_5d, 'close': latest_close, 'close_5d_ago': past_close_5d},
            )

    print(f"Momentum signals calculated for {asset.symbol}")


@shared_task
def calculate_reversal_signals_for_asset(asset_id, timeperiod_bb=20, timeperiod_rsi=14):
    """
    Detects oversold reversal combinations: RSI < 30 AND price near lower BB AND low volume.
    """
    asset, df, actual_dates, current_trade_date, position_map = _asset_ohlcv_context(asset_id, days_history=100)
    if df.empty or len(df) < max(timeperiod_bb, timeperiod_rsi) + 5:
        return

    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='BBANDS',
        parameters={'timeperiod': timeperiod_bb},
    ):
        return
    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        indicator_type='RSI',
        parameters={'timeperiod': timeperiod_rsi},
    ):
        return
    if not trailing_indicator_window_is_fresh(
        actual_dates,
        current_trade_date,
        position_map,
        required_points=21,
        max_gap=5,
    ):
        return


    upper, middle, lower = talib.BBANDS(df['close'], timeperiod=timeperiod_bb)
    rsi = talib.RSI(df['close'], timeperiod=timeperiod_rsi)

    latest_date = df.index[-1]
    if pd.isna(lower[latest_date]) or pd.isna(rsi[latest_date]):
        return

    close = float(df['close'][latest_date])
    l = float(lower[latest_date])
    rsi_val = float(rsi[latest_date])
    avg_volume = df['volume'].iloc[-21:-1].mean()
    latest_volume = float(df['volume'].iloc[-1])
    latest_timestamp = session_key_timestamp(latest_date)

    near_lower = close <= l * 1.02
    volume_contraction = avg_volume > 0 and (latest_volume < avg_volume * 0.8)

    if rsi_val < 30 and near_lower and volume_contraction:
        _save_signal_event(
            asset, 'OVERSOLD_COMBINATION', latest_timestamp,
            (f'Oversold combination: RSI={rsi_val:.1f} < 30, '
             f'close={close:.2f} near lower BB={l:.2f}, '
             f'volume={latest_volume:.0f} < 80% avg={avg_volume:.0f}'),
            {'rsi': rsi_val, 'close': close, 'lower_bb': l,
             'volume': latest_volume, 'avg_volume': avg_volume},
        )

    print(f"Reversal signals calculated for {asset.symbol}")


@shared_task
def calculate_rs_scores_for_all_assets(target_date=None):
    """Cross-asset task: ranks all assets by 20-day return and assigns RS_SCORE.
    Top 20% also receive a HIGH_RS_SCORE SignalEvent.

    ``target_date`` is here because RS is the only signal whose as-of day cannot be
    read off the bars: the ranking is cross-asset and has to name a session, so the
    date has to survive the whole chain or a historical replay would keep ranking
    today. A ``None`` default keeps the four existing tests on exactly the path they
    exercise.
    """

    today = _resolve_target_date(target_date)
    ensure_pit_membership_coverage([today], context=f'Daily RS refresh for {today}')
    union_asset_ids = point_in_time_union_asset_ids(today)
    asset_ids = list(union_asset_ids)
    if not asset_ids:
        return

    asset_map = {
        asset.id: asset
        for asset in Asset.objects.select_related('market').filter(id__in=asset_ids)
    }

    scores = []

    for asset_id in asset_ids:
        asset = asset_map.get(asset_id)
        if asset is None:
            continue
        candles = list(OHLCV.objects.filter(asset_id=asset_id, date__lte=today).order_by('-date')[:21])
        if len(candles) < 21:
            continue

        ordered_trading_dates = ordered_trading_dates_for_asset(asset, today)
        current_trade_date = latest_official_trade_date(ordered_trading_dates, today)
        position_map = trading_date_positions(ordered_trading_dates)
        actual_dates = sorted(candle.date for candle in candles)
        if not exact_trading_window_available(actual_dates, current_trade_date, position_map, 20):
            continue

        close_today = float(candles[0].close)
        close_20d = float(candles[20].close)
        if close_20d <= 0:
            continue
        momentum_20d = (close_today - close_20d) / close_20d
        scores.append((asset_id, momentum_20d, close_today))

    if not scores:
        return

    scores.sort(key=lambda x: x[1], reverse=True)
    latest_timestamp = session_key_timestamp(today)
    result = persist_ranked_rs_scores(
        [(asset_id, momentum_20d) for asset_id, momentum_20d, _close in scores],
        latest_timestamp,
        update_existing=True,
    )

    print(
        f"RS Scores: {result['top_cutoff']} top assets flagged out of {result['total_ranked_assets']}"
    )


@shared_task
def calculate_signals_for_all_assets(ts_codes=None, target_date=None):
    """Phase 10 dispatcher: queue the per-asset signal tasks for ``ts_codes``.

    Narrowing contract is the same as ``calculate_indicators_for_all_assets``:
    ``None`` means the whole table, which is what the manual recalculate endpoint
    passes.

    ``target_date`` is forwarded to the RS step instead of being resolved here, since
    RS is the one signal that picks its own as-of day; dropping it at this hop would
    pin a historical replay to today while every per-asset task kept using its own
    newest bar, and the two halves of the night would disagree about the date.
    """
    target_assets = Asset.objects.order_by('id')
    if ts_codes is not None:
        target_assets = target_assets.filter(ts_code__in=ts_codes)
    asset_ids = list(target_assets.values_list('id', flat=True))
    for asset_id in asset_ids:
        calculate_ma_signals_for_asset.delay(asset_id)
        calculate_bollinger_signals_for_asset.delay(asset_id)
        calculate_volume_signals_for_asset.delay(asset_id)
        calculate_momentum_signals_for_asset.delay(asset_id)
        calculate_reversal_signals_for_asset.delay(asset_id)
    calculate_rs_scores_for_all_assets.delay(target_date=target_date)
    return f"Queued signal calculations for {len(asset_ids)} assets"


@shared_task(soft_time_limit=600, time_limit=660)
def calculate_signals_step(previous=None, target_date=None):
    """Post-sync chain link 3: fan out the signal jobs, then hand the day onward.

    Same link contract as ``calculate_indicators_step``: ``previous`` is the
    predecessor's return value, arriving positionally, and is merged into the
    summary this step returns so the factor and capital-flow links still know which
    day and which assets they are working on.

    Why 600 s / 660 s: same shape as the indicator step -- publishing, not computing,
    but 17,000 unnarrowed publishes outweigh a 300 s hard limit on a busy host.
    """
    summary = dict(previous) if isinstance(previous, dict) else {}
    summary['signals'] = calculate_signals_for_all_assets(
        ts_codes=summary.get('ts_codes'),
        target_date=target_date,
    )
    return summary


def _latest_price(asset_id):
    latest = OHLCV.objects.filter(asset_id=asset_id).order_by('-date').first()
    if not latest:
        return None
    return Decimal(str(latest.close))


def _latest_indicator_value(asset_id, indicator_type):
    latest = TechnicalIndicator.objects.filter(
        asset_id=asset_id,
        indicator_type=indicator_type,
    ).order_by('-timestamp').first()
    if not latest:
        return None
    return Decimal(str(latest.value))


def _is_cooldown_passed(rule):
    if rule.last_triggered_at is None:
        return True
    cooldown_delta = timedelta(minutes=rule.cooldown_minutes)
    return timezone.now() >= (rule.last_triggered_at + cooldown_delta)


def _evaluate_alert_rule(rule):
    threshold = Decimal(str(rule.threshold))
    current_value = None
    should_trigger = False
    label = ''

    if rule.asset_id is None:
        # FEED_STALE is evaluated by its own branch; an asset condition without an asset
        # cannot be judged and must not crash the whole rule loop.
        return False, None, ''

    if rule.condition_type == AlertRule.ConditionType.PRICE_ABOVE:
        current_value = _latest_price(rule.asset_id)
        should_trigger = current_value is not None and current_value > threshold
        label = 'price'
    elif rule.condition_type == AlertRule.ConditionType.PRICE_BELOW:
        current_value = _latest_price(rule.asset_id)
        should_trigger = current_value is not None and current_value < threshold
        label = 'price'
    elif rule.condition_type == AlertRule.ConditionType.INDICATOR_ABOVE:
        current_value = _latest_indicator_value(rule.asset_id, rule.indicator_type)
        should_trigger = current_value is not None and current_value > threshold
        label = rule.indicator_type
    elif rule.condition_type == AlertRule.ConditionType.INDICATOR_BELOW:
        current_value = _latest_indicator_value(rule.asset_id, rule.indicator_type)
        should_trigger = current_value is not None and current_value < threshold
        label = rule.indicator_type

    return should_trigger, current_value, label


def _send_sms_via_webhook(payload):
    sms_enabled = getattr(settings, 'ALERTS_ENABLE_SMS', False)
    webhook_url = getattr(settings, 'SMS_WEBHOOK_URL', '')
    if not sms_enabled or not webhook_url:
        return False

    req = urllib_request.Request(
        webhook_url,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with urllib_request.urlopen(req, timeout=10) as response:
            return 200 <= response.status < 300
    except urllib_error.URLError:
        return False


@shared_task
def send_alert_notifications(event_id):
    event = AlertEvent.objects.select_related('alert_rule', 'asset').get(id=event_id)
    rule = event.alert_rule
    channels = rule.channels or []
    sent_channels = []

    recipients = list(getattr(settings, 'ALERT_NOTIFY_EMAILS', []))
    if 'email' in channels and recipients:
        send_mail(
            subject=f'Alert Triggered: {rule.name}',
            message=event.message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipients,
            fail_silently=True,
        )
        sent_channels.append('email')

    if 'sms' in channels:
        sms_ok = _send_sms_via_webhook(
            {
                'alert_rule_id': rule.id,
                'asset': event.asset.symbol if event.asset_id else None,
                'alert_name': rule.name,
                'message': event.message,
            }
        )
        if sms_ok:
            sent_channels.append('sms')

    if 'websocket' in channels:
        channel_layer = get_channel_layer()
        if channel_layer:
            async_to_sync(channel_layer.group_send)(
                ALERTS_GROUP,
                {
                    'type': 'alert.message',
                    'event_id': event.id,
                    'asset_symbol': event.asset.symbol if event.asset_id else None,
                    'alert_name': rule.name,
                    'message': event.message,
                    'created_at': event.created_at.isoformat(),
                },
            )
            sent_channels.append('websocket')

    event.dispatched_channels = sent_channels
    event.notified_at = timezone.now()
    event.status = AlertEvent.Status.SENT if sent_channels else AlertEvent.Status.FAILED
    event.save(update_fields=['dispatched_channels', 'notified_at', 'status'])


def alert_notification_channels():
    """Channels available for an asset-less alert, from what this deployment configured.

    No ``websocket`` baseline. Every startup path is ``manage.py runserver`` (WSGI) -- the
    ``daphne`` override was deliberately removed and ``check_pin_drift.py`` keeps it out --
    so ``/ws/`` answers 404 and the ``group_send`` inside ``send_alert_notifications``
    succeeds into a Redis pub/sub channel with no subscriber. Listing websocket here marked
    every event ``SENT`` while nothing on earth could receive it. With nothing configured
    this returns ``[]`` and the event lands ``FAILED``, which is the honest verdict; the
    websocket branch in ``send_alert_notifications`` stays for the day an ASGI server runs.

    Public because the ETF forward-track report creates its own ``LIVE_DRIFT`` rule and must
    derive the same channel list as the feed-health rule; two copies is how one of them ends
    up silently emailing nobody.
    """
    channels = []
    if getattr(settings, 'ALERT_NOTIFY_EMAILS', []):
        channels.append('email')
    if getattr(settings, 'ALERTS_ENABLE_SMS', False) and getattr(settings, 'SMS_WEBHOOK_URL', ''):
        channels.append('sms')
    return channels


def _ensure_feed_stale_rule():
    """Seed the asset-less health rule once; the alert centre owns it afterwards."""
    if AlertRule.objects.filter(
        condition_type=AlertRule.ConditionType.FEED_STALE,
    ).exists():
        return
    AlertRule.objects.create(
        asset=None,
        name='ETF data feed health',
        condition_type=AlertRule.ConditionType.FEED_STALE,
        threshold=Decimal('0'),
        channels=alert_notification_channels(),
        cooldown_minutes=60,
        is_active=True,
    )


def _latest_stale_feed_run():
    from apps.etf_rotation.signal_runs import latest_feed_stale

    return latest_feed_stale()


def _ensure_data_stale_rules():
    """Seed one DATA_STALE rule per stock/macro freshness domain.

    One rule per domain, not one rule for the report: cooldown is per rule, so a single
    shared rule would silence domain B for an hour because domain A fired first. The
    contract matches ``_ensure_feed_stale_rule`` -- create only what is missing by
    (condition_type, indicator_type), and let the alert centre own the rules afterwards.

    The ETF domains are deliberately absent: they already page through the ``FEED_STALE``
    ledger, and a second rule for one defect is how an operator learns to mute the pager.
    """
    from .freshness import ALERTED_DOMAINS, DOMAIN_LABELS

    for domain in ALERTED_DOMAINS:
        if AlertRule.objects.filter(
            condition_type=AlertRule.ConditionType.DATA_STALE,
            indicator_type=domain,
        ).exists():
            continue
        AlertRule.objects.create(
            asset=None,
            name=f'Data freshness: {DOMAIN_LABELS[domain]}',
            condition_type=AlertRule.ConditionType.DATA_STALE,
            indicator_type=domain,
            threshold=Decimal('0'),
            channels=alert_notification_channels(),
            cooldown_minutes=60,
            is_active=True,
        )


def _freshness_report_for_alerts():
    """The cached report, or ``None`` when it cannot be built this cycle.

    The report is a diagnostic; a failure building it must not take the ``FEED_STALE``
    branch (and every price rule) down with it on every five-minute tick.
    """
    from .freshness import freshness_report

    try:
        return freshness_report()
    except Exception:
        logger.exception('Data freshness report failed; skipping DATA_STALE rules this cycle.')
        return None


def _freshness_domain(report, key):
    for domain in report.get('domains', ()):
        if domain.get('key') == key:
            return domain
    return None


def _data_stale_message(rule, domain):
    if domain['status'] == 'missing':
        return (
            f"{rule.name}: {domain['label']} has no stored rows at all "
            f"(expected {domain['expected']}, reason {domain['reason_code']})."
        )
    unit = 'natural day(s)' if domain['key'] == 'macro' else 'session(s)'
    return (
        f"{rule.name}: {domain['label']} is {domain['lag_sessions']} {unit} behind "
        f"{domain['expected']} (latest {domain['latest']}, threshold "
        f"{domain['stale_after_sessions']}, reason {domain['reason_code']})."
    )


@shared_task
def check_alert_rules():
    _ensure_feed_stale_rule()
    _ensure_data_stale_rules()
    rules = AlertRule.objects.filter(is_active=True).select_related('asset')
    triggered_count = 0
    freshness = None
    freshness_built = False

    for rule in rules:
        if not _is_cooldown_passed(rule):
            continue

        if rule.condition_type == AlertRule.ConditionType.FEED_STALE:
            stale = _latest_stale_feed_run()
            if stale is None:
                continue
            message = f"{rule.name}: {stale.message}"
            event = AlertEvent.objects.create(
                alert_rule=rule,
                asset=None,
                trigger_value=None,
                message=message,
                metadata={
                    'condition_type': rule.condition_type,
                    'signal_run_id': stale.pk,
                    'reason_code': stale.reason_code,
                    'diagnostics': stale.diagnostics,
                },
            )
        elif rule.condition_type == AlertRule.ConditionType.DATA_STALE:
            # Built at most once per run, and only when a DATA_STALE rule is actually
            # eligible: the 900 s report cache bounds the cost on the */5 path.
            if not freshness_built:
                freshness = _freshness_report_for_alerts()
                freshness_built = True
            if freshness is None:
                continue
            domain = _freshness_domain(freshness, rule.indicator_type)
            # ``missing`` pages as well as ``stale``: a table that stops advancing entirely
            # (truncate, failed migration) never runs a lag check, and that total-loss case
            # is exactly what this report exists to catch. ``reason_code`` and a ``None``
            # ``lag_sessions`` let the two be told apart downstream.
            if domain is None or domain['status'] not in ('stale', 'missing'):
                continue
            event = AlertEvent.objects.create(
                alert_rule=rule,
                asset=None,
                trigger_value=domain['lag_sessions'],
                message=_data_stale_message(rule, domain),
                metadata={
                    'condition_type': rule.condition_type,
                    'domain': domain['key'],
                    'latest': domain['latest'],
                    'expected': domain['expected'],
                    'lag_sessions': domain['lag_sessions'],
                    'stale_after_sessions': domain['stale_after_sessions'],
                    'reason_code': domain['reason_code'],
                },
            )
        elif rule.condition_type == AlertRule.ConditionType.LIVE_DRIFT:
            # Evaluated by ``report_etf_rotation_live_track`` on its own cadence. The price
            # loop must not fall through to ``_evaluate_alert_rule``, which needs an asset
            # this rule deliberately does not have.
            continue
        else:
            should_trigger, current_value, current_label = _evaluate_alert_rule(rule)
            if not should_trigger:
                continue
            message = (
                f"{rule.name}: {rule.asset.symbol} {current_label} {current_value} "
                f"met condition {rule.condition_type} with threshold {rule.threshold}."
            )
            event = AlertEvent.objects.create(
                alert_rule=rule,
                asset=rule.asset,
                trigger_value=current_value,
                message=message,
                metadata={
                    'condition_type': rule.condition_type,
                    'indicator_type': rule.indicator_type,
                    'threshold': str(rule.threshold),
                },
            )

        rule.last_triggered_at = timezone.now()
        rule.save(update_fields=['last_triggered_at'])
        send_alert_notifications.delay(event.id)
        triggered_count += 1

    return f"Triggered {triggered_count} alert events"


# The SPA's default Dashboard request: createDefaultDashboardCandidateFilters()
# as sent by fetchDashboardStocks. Kept in sync with
# frontend/src/lib/dashboardCandidateFilters.ts.
DASHBOARD_PREWARM_QUERY_STRINGS = (
    'prediction_horizon=7&page_size=120&prediction_source=lightgbm&horizon_days=7'
    '&candidate_mode=top_n&up_threshold=0.45&top_n=8&top_n_metric=up_prob_7d'
    '&trade_score_scope=independent&trade_score_threshold=1&max_positions=5'
    '&use_macro_context=true',
    # Indicator Board: no candidate filters. Its wide row over the universe used
    # to measure ~195s cold because the technical-indicator lookup sorted every
    # historical row per asset; the bounded window in build_stocks_payload made it
    # a normal query, and this entry is what keeps it warm on the first click.
    'prediction_horizon=7&page_size=120',
)


@shared_task(soft_time_limit=300, time_limit=330)
def prewarm_dashboard_stocks_cache(query_strings=None):
    """Build and cache the dashboard stocks payloads ahead of the first request.

    The view cache is Redis-backed and so shared across processes, which means
    warming it here lets the first user of the day get a hit instead of paying
    for the payload assembly. That payment is now small: candidate ranking reads
    stored prediction rows, so the task measures ~4.4s cold (mostly the 500-row
    Indicator Board payload) where it used to be a ~27-minute inference sweep,
    and the limit was cut to match.

    The matrix-signal inference cache in ``apps/backtest/tasks`` is a
    process-local ``OrderedDict`` and is deliberately not warmed or shared. After
    this task's own path stopped needing it, only backtests do, and moving a
    universe-wide mapping into Redis would buy a large payload and an invalidation
    surface for nothing.

    The combos below are not generated from the SPA's filter panel: that panel
    takes free-form thresholds, counts and horizons, so there is no closed set to
    enumerate. These are the two shapes the dashboard actually sends -- the
    default bundle and the Indicator Board's filterless request -- and any other
    combination is a plain DB read rather than something worth pre-warming.
    """
    # Deferred: apps/analytics/views.py imports this module at load time.
    from django.core.cache import cache
    from django.db.models import Max
    from django.http import QueryDict

    from apps.factors.models import FactorScore

    from .views import (
        DashboardStockViewSet,
        _dashboard_stocks_cache_key,
        _parse_dashboard_list_params,
    )

    latest_date = FactorScore.objects.filter(
        mode=FactorScore.FactorMode.COMPOSITE
    ).aggregate(latest=Max('date'))['latest']
    if latest_date is None:
        # A scheduler that quietly returns here is how the dashboard goes cold
        # unnoticed: no payload means the first request pays for it, and the
        # operator sees a green beat entry.
        logger.critical(
            'Dashboard prewarm found no COMPOSITE FactorScore rows; the dashboard '
            'cache stays cold and the first request of the day pays for the payload.'
        )
        return {'status': 'skipped', 'reason': 'no_composite_factor_score'}

    viewset = DashboardStockViewSet()
    entries = []
    for query_string in tuple(query_strings or DASHBOARD_PREWARM_QUERY_STRINGS):
        params = _parse_dashboard_list_params(QueryDict(query_string))
        payload = viewset.build_stocks_payload(latest_date, params)
        cache.set(
            _dashboard_stocks_cache_key(latest_date, params),
            payload,
            settings.DASHBOARD_STOCKS_CACHE_SECONDS,
        )
        entries.append({'query': query_string, 'count': payload.get('count')})

    logger.info('Warmed dashboard stocks cache for %s: %s', latest_date, entries)
    return {'status': 'warmed', 'date': latest_date.isoformat(), 'entries': entries}
