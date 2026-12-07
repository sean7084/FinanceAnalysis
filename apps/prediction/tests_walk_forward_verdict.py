"""The walk-forward verdict is computed at write time, not left empty (#283).

Thresholds are the pre-registered acceptance
(docs/reports/preregistration/csi500-vs-csi1000-executable-universe-2026-11-22-v3.md).
The load-bearing rule is the incomplete-cell one: a partial run must not be given a FAIL
that reads like a measured outcome.
"""
from django.test import SimpleTestCase

from apps.prediction.walk_forward_runner import _verdict

GOOD = {
    'n_folds': 7,
    'folds_beating': 5,
    'mean_oos_sharpe': 0.6,
    'mean_is_sharpe': 0.7,
    'mean_rank_ic': 0.05,
    'mean_icir': 0.4,
    'alpha_executable': 0.06,
}


class VerdictTests(SimpleTestCase):
    def test_a_cell_clearing_every_criterion_passes(self):
        self.assertEqual(_verdict(GOOD), 'PASS')

    def test_an_incomplete_cell_receives_no_verdict(self):
        # Six folds is not a measured verdict, even with excellent numbers.
        self.assertEqual(_verdict({**GOOD, 'n_folds': 6}), '')
        self.assertEqual(_verdict({}), '')

    def test_each_criterion_can_fail_alone(self):
        cases = [
            ('folds_beating', 4),          # 5/7 required
            ('mean_oos_sharpe', 0.5),      # strictly greater than 0.5
            ('mean_is_sharpe', 0.5),
            ('mean_rank_ic', 0.03),        # strictly greater than 0.03
            ('mean_icir', 0.3),
            ('alpha_executable', 0.05),    # strictly greater than 5%
            ('alpha_executable', None),    # an absent metric is not a pass
        ]
        for key, bad in cases:
            with self.subTest(key=key, bad=bad):
                self.assertEqual(_verdict({**GOOD, key: bad}), 'FAIL')

    def test_folds_beating_six_of_seven_still_passes(self):
        self.assertEqual(_verdict({**GOOD, 'folds_beating': 6}), 'PASS')
