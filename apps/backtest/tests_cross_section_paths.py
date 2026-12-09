"""#147 follow-up: the BOTTOM_CANDIDATE and inline-LSTM paths record the cross-section.

The four candidate builders already wrote the per-day cross-section; these two paths
truncated without recording. Each test drives `_pick_candidates` down one path and
asserts the full ranked list (losers included) was stored before the slice.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from apps.backtest.models import BacktestRun, StockCandidateCrossSection
from apps.backtest.tasks import _pick_candidates
from apps.factors.models import FactorScore
from apps.markets.models import Asset, Market


class _Fixture(TestCase):
    def setUp(self):
        market = Market.objects.create(code='XS', name='Cross Section Market')
        self.a1 = Asset.objects.create(
            market=market, symbol='600001', ts_code='600001.SH', name='A1')
        self.a2 = Asset.objects.create(
            market=market, symbol='600002', ts_code='600002.SH', name='A2')
        self.dt = date(2024, 3, 5)


class BottomCandidateCrossSectionTests(_Fixture):
    def test_bottom_candidate_path_records_the_full_list_before_truncation(self):
        for asset, score in ((self.a1, '0.90'), (self.a2, '0.70')):
            FactorScore.objects.create(
                asset=asset, date=self.dt, mode=FactorScore.FactorMode.COMPOSITE,
                bottom_probability_score=Decimal(score),
            )
        run = BacktestRun.objects.create(
            name='bottom cross-section', strategy_type=BacktestRun.StrategyType.BOTTOM_CANDIDATE,
            start_date=self.dt, end_date=self.dt, initial_capital=Decimal('100000'),
            parameters={'top_n': 1, 'bottom_threshold': '0.60'},
        )
        with patch(
            'apps.backtest.tasks._eligible_backtest_asset_ids',
            return_value=[self.a1.id, self.a2.id],
        ):
            rows = _pick_candidates(run, self.dt, {})

        self.assertEqual([row['asset_id'] for row in rows], [self.a1.id])
        stored = StockCandidateCrossSection.objects.get(run=run, date=self.dt)
        self.assertEqual(stored.candidate_count, 2)
        self.assertEqual([r['asset_id'] for r in stored.rankings], [self.a1.id, self.a2.id])
        self.assertEqual([r['candidate_selected'] for r in stored.rankings], [True, False])
        self.assertEqual(stored.rankings[0]['bottom_probability_score'], 0.9)


class LstmInlineCrossSectionTests(_Fixture):
    def test_lstm_path_records_the_full_list_before_truncation(self):
        run = BacktestRun.objects.create(
            name='lstm cross-section', strategy_type=BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            start_date=self.dt, end_date=self.dt, initial_capital=Decimal('100000'),
            parameters={
                'top_n': 1, 'up_threshold': '0.45', 'horizon_days': 7,
                'prediction_source': 'lstm',
            },
        )
        mapping = {
            self.a1.id: {'up_probability': 0.80, 'trade_score': 0.9},
            self.a2.id: {'up_probability': 0.60, 'down_probability': 0.1, 'trade_score': 0.5},
        }
        with patch('apps.backtest.tasks._build_lstm_prediction_map', return_value=mapping):
            rows = _pick_candidates(run, self.dt, {})

        self.assertEqual([row['asset_id'] for row in rows], [self.a1.id])
        stored = StockCandidateCrossSection.objects.get(run=run, date=self.dt)
        self.assertEqual(stored.candidate_count, 2)
        self.assertEqual([r['asset_id'] for r in stored.rankings], [self.a1.id, self.a2.id])
        self.assertEqual([r['candidate_selected'] for r in stored.rankings], [True, False])
