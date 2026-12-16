"""Daily stock selection: LightGBM predictions -> ranked signal -> ledger legs.

The carry-forward rule is the subtle part (the ETF ledger's double-count bug lived
here): an asset that is already OPEN is carried, never reopened, so a re-run of the
same day cannot duplicate a leg.
"""
from django.db import transaction

from apps.markets.models import OHLCV
from apps.prediction.models_lightgbm import LightGBMPrediction

from .models import StockLedgerConfig, StockPosition, StockSelectionSignal


def _latest_prediction_date(horizon_days):
    return (
        LightGBMPrediction.objects.filter(horizon_days=horizon_days)
        .order_by('-date').values_list('date', flat=True).first()
    )


def _rank_key(config):
    if config.rank_metric == StockLedgerConfig.RankMetric.TRADE_SCORE:
        return lambda p: (-(float(p.trade_score or 0.0)), p.id)
    return lambda p: (-float(p.up_probability), p.id)


def generate_stock_selection_signal(trade_date=None, config=None):
    config = config or StockLedgerConfig.load()
    if config.driver != StockLedgerConfig.Driver.LIGHTGBM:
        raise ValueError(f'Unsupported driver: {config.driver}')
    horizon = int(config.horizon_days)
    if trade_date is None:
        trade_date = _latest_prediction_date(horizon)
    if trade_date is None:
        return {'status': 'no_predictions', 'date': None, 'selected': 0, 'opened': 0}

    predictions = list(
        LightGBMPrediction.objects.filter(date=trade_date, horizon_days=horizon)
        .select_related('asset')
    )
    eligible = [p for p in predictions if float(p.up_probability) >= float(config.min_up_probability)]
    eligible.sort(key=_rank_key(config))
    top = eligible[: int(config.top_n)]
    selected = top[: int(config.max_positions)]

    rankings = [
        {
            'asset_id': p.asset_id,
            'symbol': p.asset.symbol,
            'name': p.asset.name,
            'up_probability': float(p.up_probability),
            'trade_score': None if p.trade_score is None else float(p.trade_score),
            'rank': index + 1,
        }
        for index, p in enumerate(eligible[: int(config.top_n)])
    ]
    selected_assets = [
        {'asset_id': p.asset_id, 'symbol': p.asset.symbol, 'name': p.asset.name}
        for p in selected
    ]

    opened = 0
    carried = 0
    legs_without_price = []
    with transaction.atomic():
        signal, _ = StockSelectionSignal.objects.update_or_create(
            date=trade_date, driver=config.driver, horizon_days=horizon,
            defaults={
                'rankings': rankings,
                'selected_assets': selected_assets,
                'max_positions': int(config.max_positions),
                'metadata': {'rank_metric': config.rank_metric,
                             'min_up_probability': float(config.min_up_probability),
                             'top_n': int(config.top_n)},
            },
        )
        open_positions = {
            pos.asset_id: pos
            for pos in StockPosition.objects.select_for_update().filter(status=StockPosition.Status.OPEN)
        }
        weight = (1.0 / len(selected)) if selected else 0.0
        for prediction in selected:
            if prediction.asset_id in open_positions:
                carried += 1
                continue
            close = (
                OHLCV.objects.filter(asset_id=prediction.asset_id, date__lte=trade_date)
                .order_by('-date').values_list('close', flat=True).first()
            )
            if close is None:
                legs_without_price.append(prediction.asset.symbol)
                continue
            entry_price = float(close)
            shares = None
            if config.capital_base > 0 and entry_price > 0:
                shares = int((float(config.capital_base) * weight) // entry_price)
            StockPosition.objects.create(
                signal=signal,
                asset_id=prediction.asset_id,
                entry_date=trade_date,
                entry_price=close,
                weight=weight,
                shares=shares,
                status=StockPosition.Status.OPEN,
                metadata={'driver': config.driver, 'horizon_days': horizon},
            )
            opened += 1

    return {
        'status': 'ok',
        'date': trade_date.isoformat(),
        'selected': len(selected),
        'opened': opened,
        'carried': carried,
        'legs_without_price': legs_without_price,
    }
