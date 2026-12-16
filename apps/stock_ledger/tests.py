from datetime import date

from django.test import TestCase
from rest_framework.test import APIClient

from apps.markets.models import Asset, Market, OHLCV
from apps.prediction.models_lightgbm import LightGBMPrediction
from apps.stock_ledger.models import StockLedgerConfig, StockPosition, StockSelectionSignal
from apps.stock_ledger.position_ledger import mark_positions
from apps.stock_ledger.signals import generate_stock_selection_signal


class StockLedgerTestBase(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai')
        self.asset = self._asset('600519', '600519.SH', 'Asset One')
        self.asset2 = self._asset('600000', '600000.SH', 'Asset Two')
        self.asset3 = self._asset('601318', '601318.SH', 'Asset Three')
        self.day1 = date(2026, 9, 1)
        self.day2 = date(2026, 9, 2)
        self.config = StockLedgerConfig.load()
        self.config.top_n = 2
        self.config.max_positions = 1
        self.config.min_up_probability = 0.5
        self.config.capital_base = 100000.0
        self.config.horizon_days = 7
        self.config.driver = StockLedgerConfig.Driver.LIGHTGBM
        self.config.rank_metric = StockLedgerConfig.RankMetric.UP_PROBABILITY
        self.config.save()

    def _asset(self, symbol, ts_code, name):
        return Asset.objects.create(market=self.market, symbol=symbol, ts_code=ts_code, name=name)

    def _pred(self, asset, prob, day=None, trade_score=None):
        return LightGBMPrediction.objects.create(
            asset=asset, date=day or self.day1, horizon_days=7,
            up_probability=prob, flat_probability=0.1, down_probability=0.1,
            predicted_label='UP', confidence=0.8, trade_score=trade_score,
        )

    def _bar(self, asset, day, close):
        return OHLCV.objects.create(
            asset=asset, date=day, open=close, high=close, low=close,
            close=close, adj_close=close, volume=1000, amount=1000,
        )


class StockSignalTests(StockLedgerTestBase):
    def test_signal_ranks_filters_and_opens_legs(self):
        self._pred(self.asset, 0.6)
        self._pred(self.asset2, 0.9)
        self._pred(self.asset3, 0.1)  # below threshold
        self._bar(self.asset2, self.day1, 20)

        result = generate_stock_selection_signal(self.day1, self.config)

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['selected'], 1)
        self.assertEqual(result['opened'], 1)
        signal = StockSelectionSignal.objects.get(date=self.day1)
        self.assertEqual(len(signal.selected_assets), 1)
        self.assertEqual(signal.selected_assets[0]['symbol'], '600000')
        pos = StockPosition.objects.get(status=StockPosition.Status.OPEN)
        self.assertEqual(pos.asset_id, self.asset2.id)
        self.assertEqual(float(pos.entry_price), 20.0)
        self.assertEqual(pos.shares, 5000)

    def test_rerun_overwrites_and_carries_the_open_leg(self):
        self._pred(self.asset2, 0.9)
        self._bar(self.asset2, self.day1, 20)
        generate_stock_selection_signal(self.day1, self.config)

        again = generate_stock_selection_signal(self.day1, self.config)

        self.assertEqual(again['opened'], 0)
        self.assertEqual(again['carried'], 1)
        self.assertEqual(StockSelectionSignal.objects.filter(date=self.day1).count(), 1)
        self.assertEqual(StockPosition.objects.filter(status=StockPosition.Status.OPEN).count(), 1)

    def test_a_leg_without_a_price_is_not_booked(self):
        self._pred(self.asset3, 0.9)

        result = generate_stock_selection_signal(self.day1, self.config)

        self.assertEqual(result['opened'], 0)
        self.assertIn('601318', result['legs_without_price'])
        self.assertFalse(StockPosition.objects.exists())


class StockPositionLedgerTests(StockLedgerTestBase):
    def test_mark_marks_open_legs_and_closes_displaced_ones_with_fees(self):
        self._pred(self.asset, 0.9)
        self._pred(self.asset2, 0.2)
        self._bar(self.asset, self.day1, 10)
        generate_stock_selection_signal(self.day1, self.config)

        # Day 2: asset two is now the pick; asset one is displaced.
        self._pred(self.asset2, 0.95, day=self.day2)
        self._pred(self.asset, 0.1, day=self.day2)
        self._bar(self.asset, self.day2, 11)
        self._bar(self.asset2, self.day2, 20)
        generate_stock_selection_signal(self.day2, self.config)

        result = mark_positions(self.day2, self.config)

        self.assertEqual(result['closed'], 1)
        closed = StockPosition.objects.get(asset=self.asset, status=StockPosition.Status.CLOSED)
        self.assertEqual(closed.exit_reason, StockPosition.ExitReason.DISPLACED_BY_SIGNAL)
        self.assertEqual(float(closed.exit_price), 11.0)
        # shares 10000: 110000 - 100000 - buy fees 11 - sell fees 67.1
        self.assertAlmostEqual(closed.pnl, 9921.9, places=2)
        self.assertAlmostEqual(closed.return_pct, 0.1, places=4)

        still_open = StockPosition.objects.get(asset=self.asset2, status=StockPosition.Status.OPEN)
        self.assertEqual(still_open.metadata['live_mark']['price'], 20.0)


class StockLedgerConfigTests(TestCase):
    def test_load_is_idempotent(self):
        first = StockLedgerConfig.load()
        second = StockLedgerConfig.load()
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(StockLedgerConfig.objects.count(), 1)

    def test_config_endpoint_reads_and_optimistically_updates(self):
        client = APIClient()
        current = client.get('/api/v1/stock/ledger-config/').json()
        self.assertIn('driver', current)
        payload = {
            'revision': current['revision'],
            'driver': 'LIGHTGBM',
            'horizon_days': 7,
            'rank_metric': 'UP_PROBABILITY',
            'top_n': 8,
            'min_up_probability': 0.5,
            'max_positions': 4,
            'capital_base': 100000.0,
            'exit_mode': 'DISPLACED_BY_SIGNAL',
            'holding_period_days': 20,
            'stop_loss_pct': None,
            'take_profit_pct': None,
            'enable_stop_target_exit': False,
            'commission_rate_per_mille': 0.1,
            'commission_min': 5.0,
            'stamp_duty_rate_per_mille': 0.5,
            'transfer_fee_rate_per_mille': 0.01,
        }
        updated = client.post('/api/v1/stock/ledger-config/', payload, format='json')
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()['top_n'], 8)
        self.assertEqual(updated.json()['revision'], current['revision'] + 1)

        stale = client.post('/api/v1/stock/ledger-config/', payload, format='json')
        self.assertEqual(stale.status_code, 409)

        invalid = client.post(
            '/api/v1/stock/ledger-config/',
            {**payload, 'revision': updated.json()['revision'], 'top_n': 0},
            format='json',
        )
        self.assertEqual(invalid.status_code, 400)
