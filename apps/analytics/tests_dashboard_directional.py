from decimal import Decimal

from django.test import SimpleTestCase

from apps.analytics.views import _dashboard_rank_value
from apps.backtest.metrics import VALID_TOP_N_METRICS


class DashboardDirectionalRankTests(SimpleTestCase):
    ROW = {
        'up_probability': Decimal('0.60'),
        'down_probability': Decimal('0.10'),
        'trade_score': Decimal('1.20'),
    }

    def test_up_prob_metric_ranks_on_p_up(self):
        self.assertEqual(_dashboard_rank_value(self.ROW, 'up_prob_7d'), Decimal('0.60'))

    def test_directional_metric_ranks_on_up_minus_down(self):
        self.assertEqual(_dashboard_rank_value(self.ROW, 'up_minus_down_7d'), Decimal('0.50'))

    def test_trade_score_metric_still_ranks_on_trade_score(self):
        self.assertEqual(_dashboard_rank_value(self.ROW, 'trade_score'), Decimal('1.20'))

    def test_dashboard_accepts_both_metric_families(self):
        self.assertIn('up_minus_down_7d', VALID_TOP_N_METRICS)
        self.assertIn('up_prob_7d', VALID_TOP_N_METRICS)
