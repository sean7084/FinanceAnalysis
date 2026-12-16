"""Daily mark-to-market and displacement close for the stock ledger.

Fees follow the stock backtest model, not the ETF one: commission on both sides,
stamp duty and transfer fee on the sell side only.
"""
from django.utils import timezone

from apps.markets.models import OHLCV

from .models import StockLedgerConfig, StockPosition, StockSelectionSignal


def _buy_fees(amount, config):
    return (
        max(amount * config.commission_rate_per_mille / 1000.0, config.commission_min)
        + amount * config.transfer_fee_rate_per_mille / 1000.0
    )


def _sell_fees(amount, config):
    return (
        max(amount * config.commission_rate_per_mille / 1000.0, config.commission_min)
        + amount * config.stamp_duty_rate_per_mille / 1000.0
        + amount * config.transfer_fee_rate_per_mille / 1000.0
    )


def mark_positions(mark_date=None, config=None):
    config = config or StockLedgerConfig.load()
    if mark_date is None:
        mark_date = OHLCV.objects.order_by('-date').values_list('date', flat=True).first()
    if mark_date is None:
        return {'marked': 0, 'closed': 0, 'unmarked': 0, 'date': None}

    latest_signal = StockSelectionSignal.objects.order_by('-date').first()
    selected_ids = set()
    if latest_signal is not None:
        selected_ids = {item['asset_id'] for item in (latest_signal.selected_assets or [])}

    marked = 0
    closed = 0
    unmarked = 0
    for pos in StockPosition.objects.filter(status=StockPosition.Status.OPEN).order_by('id'):
        close = (
            OHLCV.objects.filter(asset_id=pos.asset_id, date__lte=mark_date)
            .order_by('-date').values_list('close', flat=True).first()
        )
        if close is None:
            unmarked += 1
            continue
        price = float(close)
        entry_price = float(pos.entry_price)
        metadata = dict(pos.metadata or {})
        metadata['live_mark'] = {
            'date': mark_date.isoformat(),
            'price': price,
            'unrealized_return_pct': (price / entry_price - 1.0) if entry_price else None,
        }
        displaced = (
            latest_signal is not None
            and latest_signal.date >= pos.entry_date
            and pos.asset_id not in selected_ids
        )
        if displaced:
            shares = pos.shares
            pnl = None
            if shares:
                buy_amount = entry_price * shares
                sell_amount = price * shares
                pnl = sell_amount - buy_amount - _buy_fees(buy_amount, config) - _sell_fees(sell_amount, config)
            pos.exit_date = mark_date
            pos.exit_price = close
            pos.status = StockPosition.Status.CLOSED
            pos.exit_reason = StockPosition.ExitReason.DISPLACED_BY_SIGNAL
            pos.return_pct = (price / entry_price - 1.0) if entry_price else None
            pos.pnl = pnl
            pos.metadata = metadata
            pos.save(update_fields=['exit_date', 'exit_price', 'status', 'exit_reason',
                                    'return_pct', 'pnl', 'metadata'])
            closed += 1
        else:
            pos.metadata = metadata
            pos.save(update_fields=['metadata'])
            marked += 1

    return {'marked': marked, 'closed': closed, 'unmarked': unmarked,
            'date': mark_date.isoformat()}
