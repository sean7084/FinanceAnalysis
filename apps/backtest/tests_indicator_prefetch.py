from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase

from apps.backtest.models import BacktestRun
from apps.backtest.tasks import _build_lightgbm_prediction_map
from apps.markets.models import ExchangeTradingCalendar
from apps.prediction.models_lightgbm import LightGBMModelArtifact


class LightGBMIndicatorPrimingTests(TestCase):
    def setUp(self):
        self.start = date(2024, 9, 2)
        self.dates = [self.start + timedelta(days=index) for index in range(20)]
        for day in self.dates:
            ExchangeTradingCalendar.objects.create(
                exchange_code='SSE', trade_date=day, is_open=True,
            )
        self.artifact = LightGBMModelArtifact(
            id=47, version='lgb-7d-2026-11-09', horizon_days=7,
        )

    def test_prediction_map_primes_extractor_indicator_signatures_over_lag_window(self):
        cache = {
            'universe_policy': 'default',
            'st_layer': True,
            'pit_index_codes': ['000905.SH'],
            'prediction_universe': 'arm',
        }
        run = BacktestRun(parameters={
            'matrix_signal_cache_key': 'indicator-prime-test',
            'prediction_universe': 'arm',
        })
        with patch('apps.backtest.tasks._get_lightgbm_runtime', return_value={'model_artifact': self.artifact}), \
                patch('apps.backtest.tasks._resolved_lightgbm_inference_backend', return_value='cpu_serial'), \
                patch('apps.backtest.tasks._prediction_eligible_asset_ids', return_value=[1]), \
                patch('apps.backtest.tasks.prime_indicator_candidates') as prime, \
                patch('apps.backtest.tasks._predict_lightgbm_for_asset', return_value={'up_probability': 0.6}):
            _build_lightgbm_prediction_map(self.dates[-1], 7, cache, run=run)

        self.assertEqual(prime.call_count, 18)
        primed_dates = [call.args[1] for call in prime.call_args_list]
        self.assertEqual(primed_dates, self.dates[-18:])
        for call in prime.call_args_list:
            self.assertEqual(call.args[0], [1])
            self.assertEqual(
                call.args[2],
                (
                    ('RSI', 'timeperiod', 14, 1),
                    ('MOM_5D', 'n_days', 5, 1),
                    ('RS_SCORE', None, None, 1),
                ),
            )
