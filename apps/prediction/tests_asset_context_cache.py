from datetime import date

from django.test import TestCase

from apps.analytics.technical_staleness import clear_ordered_trading_dates_cache
from apps.markets.models import Asset, ExchangeTradingCalendar, Market


class AssetContextCacheSharingTests(TestCase):
    def setUp(self):
        clear_ordered_trading_dates_cache()
        market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.asset = Asset.objects.create(
            market=market, symbol='600001', ts_code='600001.SH', name='Asset',
        )
        ExchangeTradingCalendar.objects.create(
            exchange_code='SSE', trade_date=date(2024, 9, 30), is_open=True,
        )

    def test_prediction_and_historical_contexts_share_one_cache_entry(self):
        from apps.prediction import historical_features, tasks_lightgbm

        cache = {}
        with self.assertNumQueries(2):
            first = historical_features._asset_trading_context(self.asset.id, date(2024, 9, 30), cache=cache)
            second = tasks_lightgbm._asset_trading_context(self.asset.id, date(2024, 9, 30), cache=cache)
        self.assertEqual(first, second)

    def test_the_two_entry_points_are_the_same_function(self):
        from apps.prediction import historical_features, tasks_lightgbm

        self.assertIs(
            tasks_lightgbm._asset_trading_context,
            historical_features._asset_trading_context,
        )
