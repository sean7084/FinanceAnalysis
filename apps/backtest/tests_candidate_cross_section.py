"""#147: the full candidate cross-section is persisted before the top-n truncation."""
from datetime import date
from decimal import Decimal

from django.test import TestCase

from apps.backtest.models import BacktestRun, StockCandidateCrossSection
from apps.backtest.tasks import _record_candidate_cross_section


def _row(asset_id, rank_value, up_probability=0.6, trade_score=None):
    payload = {'up_probability': up_probability}
    if trade_score is not None:
        payload['trade_score'] = trade_score
    return {'asset_id': asset_id, 'rank_value': Decimal(str(rank_value)), 'signal_payload': payload}


class CandidateCrossSectionTests(TestCase):
    def setUp(self):
        self.run = BacktestRun.objects.create(
            name='cross-section unit run',
            strategy_type=BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            start_date=date(2024, 1, 2),
            end_date=date(2024, 1, 5),
            initial_capital=Decimal('100000'),
        )

    def test_full_list_is_stored_and_the_selected_prefix_marked(self):
        rows = [
            _row(asset_id, score)
            for asset_id, score in ((11, 0.9), (12, 0.8), (13, 0.7), (14, 0.6), (15, 0.5))
        ]

        _record_candidate_cross_section(self.run, date(2024, 1, 3), rows, 3)

        stored = StockCandidateCrossSection.objects.get(run=self.run)
        self.assertEqual(stored.candidate_count, 5)
        self.assertEqual(len(stored.rankings), 5)
        self.assertEqual([r['asset_id'] for r in stored.rankings], [11, 12, 13, 14, 15])
        self.assertEqual(
            [r['candidate_selected'] for r in stored.rankings],
            [True, True, True, False, False],
        )
        self.assertEqual([r['rank'] for r in stored.rankings], [1, 2, 3, 4, 5])
        self.assertEqual(stored.rankings[0]['up_probability'], 0.6)

    def test_a_second_write_for_the_same_day_updates_instead_of_duplicating(self):
        _record_candidate_cross_section(self.run, date(2024, 1, 3), [_row(11, 0.9)], 1)
        _record_candidate_cross_section(
            self.run, date(2024, 1, 3), [_row(11, 0.9), _row(12, 0.8)], 1)

        self.assertEqual(StockCandidateCrossSection.objects.filter(run=self.run).count(), 1)
        self.assertEqual(StockCandidateCrossSection.objects.get(run=self.run).candidate_count, 2)

    def test_without_a_run_nothing_is_written(self):
        _record_candidate_cross_section(None, date(2024, 1, 3), [_row(11, 0.9)], 1)
        self.assertFalse(StockCandidateCrossSection.objects.exists())
