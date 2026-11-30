from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from apps.backtest.metrics import (
    DEFAULT_TOP_N_METRIC_BY_HORIZON,
    TOP_N_METRIC_HORIZON_MAP,
    VALID_TOP_N_METRICS,
)
from apps.backtest.models import BacktestRun
from apps.backtest.serializers import BacktestRunSerializer
from apps.backtest.tasks import _build_lightgbm_candidates, _top_n_metric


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


class DirectionalCandidateRankingTests(SimpleTestCase):
    MAPPING = {
        1: {'up_probability': 0.80, 'down_probability': 0.70},
        2: {'up_probability': 0.60, 'down_probability': 0.10},
    }

    def _candidates(self, metric, directional_threshold=None, top_n=1):
        cache = {
            'prediction_universe': 'arm',
            'universe_policy': 'default',
            'st_layer': True,
            'pit_index_codes': ['000905.SH'],
        }
        run = BacktestRun(parameters={
            'top_n_metric': metric,
            'directional_threshold': directional_threshold,
        })
        with patch('apps.backtest.tasks._build_lightgbm_prediction_map', return_value=self.MAPPING):
            return _build_lightgbm_candidates(
                date(2024, 9, 30), 7, Decimal('0.45'), top_n, cache, None, run=run,
                top_n_metric=metric,
            )

    def test_directional_metric_ranks_by_up_minus_down(self):
        rows = self._candidates('up_minus_down_7d')
        self.assertEqual([row['asset_id'] for row in rows], [2])
        self.assertEqual(rows[0]['rank_value'], Decimal('0.5'))

    def test_up_prob_metric_keeps_the_legacy_order(self):
        rows = self._candidates('up_prob_7d')
        self.assertEqual([row['asset_id'] for row in rows], [1])

    def test_directional_threshold_filters_on_the_directional_score(self):
        rows = self._candidates('up_minus_down_7d', directional_threshold=0.3)
        self.assertEqual([row['asset_id'] for row in rows], [2])
        self.assertIn('passed_directional_threshold', rows[0]['signal_payload'])
        self.assertTrue(rows[0]['signal_payload']['passed_directional_threshold'])

    def test_up_threshold_still_applies_to_p_up(self):
        mapping = {3: {'up_probability': 0.40, 'down_probability': 0.0}}
        cache = {
            'prediction_universe': 'arm',
            'universe_policy': 'default',
            'st_layer': True,
            'pit_index_codes': ['000905.SH'],
        }
        run = BacktestRun(parameters={'top_n_metric': 'up_minus_down_7d'})
        with patch('apps.backtest.tasks._build_lightgbm_prediction_map', return_value=mapping):
            rows = _build_lightgbm_candidates(
                date(2024, 9, 30), 7, Decimal('0.45'), 1, cache, None, run=run,
                top_n_metric='up_minus_down_7d',
            )
        self.assertEqual(rows, [])
