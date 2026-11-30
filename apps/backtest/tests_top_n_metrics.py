from datetime import date

from django.test import SimpleTestCase, TestCase

from apps.backtest.metrics import (
    DEFAULT_TOP_N_METRIC_BY_HORIZON,
    TOP_N_METRIC_HORIZON_MAP,
    VALID_TOP_N_METRICS,
)
from apps.backtest.models import BacktestRun
from apps.backtest.serializers import BacktestRunSerializer
from apps.backtest.tasks import _top_n_metric


class TopNMetricContractTests(SimpleTestCase):
    def test_both_score_families_are_valid(self):
        for metric in ('up_prob_7d', 'up_minus_down_7d'):
            self.assertIn(metric, VALID_TOP_N_METRICS)
        self.assertIn('trade_score', VALID_TOP_N_METRICS)

    def test_every_horizon_metric_has_a_horizon_and_a_default(self):
        for metric, horizon in TOP_N_METRIC_HORIZON_MAP.items():
            self.assertIn(metric, VALID_TOP_N_METRICS)
        for horizon, default in DEFAULT_TOP_N_METRIC_BY_HORIZON.items():
            self.assertEqual(TOP_N_METRIC_HORIZON_MAP[default], horizon)
        self.assertEqual(set(TOP_N_METRIC_HORIZON_MAP) | {'trade_score'}, VALID_TOP_N_METRICS)

    def test_engine_reads_the_directional_metric(self):
        run = BacktestRun(parameters={'top_n_metric': 'up_minus_down_7d'})
        metric, horizon = _top_n_metric(run, 7)
        self.assertEqual(metric, 'up_minus_down_7d')
        self.assertEqual(horizon, 7)


class TopNMetricSerializerTests(TestCase):
    def _payload(self, **params):
        base = {
            'top_n': 5,
            'horizon_days': 7,
            'up_threshold': 0.45,
            'prediction_source': 'lightgbm',
        }
        base.update(params)
        return {
            'name': 'top-n-metric-test',
            'strategy_type': BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            'start_date': date(2020, 1, 2),
            'end_date': date(2020, 6, 30),
            'parameters': base,
        }

    def test_directional_metric_is_accepted_and_aligns_the_horizon(self):
        serializer = BacktestRunSerializer(data=self._payload(
            top_n_metric='up_minus_down_30d', horizon_days=7,
        ))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data['parameters']['top_n_metric'], 'up_minus_down_30d')
        self.assertEqual(serializer.validated_data['parameters']['horizon_days'], 30)

    def test_unknown_directional_horizon_is_rejected(self):
        serializer = BacktestRunSerializer(data=self._payload(top_n_metric='up_minus_down_8d'))
        self.assertFalse(serializer.is_valid())
        self.assertIn('parameters', serializer.errors)

    def test_directional_threshold_accepts_zero_and_none(self):
        for value in (None, 0.0, -0.5, 0.5):
            serializer = BacktestRunSerializer(data=self._payload(
                top_n_metric='up_minus_down_7d', directional_threshold=value,
            ))
            self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_directional_threshold_rejects_out_of_range_and_non_numeric(self):
        for value in (1.5, -1.5, 'x'):
            serializer = BacktestRunSerializer(data=self._payload(
                top_n_metric='up_minus_down_7d', directional_threshold=value,
            ))
            self.assertFalse(serializer.is_valid())
            self.assertIn('parameters', serializer.errors)
