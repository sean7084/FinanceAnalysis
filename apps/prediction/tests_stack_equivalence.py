"""Comparator tests for the stack-equivalence harness.

The harness exists to sign off a runtime/dependency migration, so a comparator that cannot
fail would produce a fake green. These cases are the negative controls the plan requires:
perturbed probabilities, NaN-mask drift, artifact byte changes, label/top-K changes and
missing keys must all be caught, while values exactly on a predeclared tolerance boundary
must pass. ``--self-test`` must exit 0 without touching the database or a GPU.
"""
import copy
import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from apps.prediction.management.commands import verify_stack_equivalence as harness


class ToleranceConstantsTests(SimpleTestCase):
    def test_predeclared_tolerances_match_the_plan(self):
        """These values are the predeclared tolerance table; editing them is a new decision."""
        self.assertEqual(harness.TOL_STOCK_LGB_PROB, 1e-9)
        self.assertEqual(harness.TOL_STOCK_LSTM_PROB, 1e-5)
        self.assertEqual(harness.TOL_ETF_LGB_SCORE, 1e-6)
        self.assertEqual(harness.MIN_ETF_LGB_DAILY_SPEARMAN, 0.999)
        self.assertEqual(harness.TOL_ETF_LSTM_SCORE, 1e-5)
        self.assertEqual(harness.TOL_ETF_LSTM_CUDA_VS_CPU, 1e-3)
        self.assertEqual(harness.TOL_TALIB_PRICE_LIKE, 1e-9)
        self.assertEqual(harness.TOL_TALIB_OSCILLATOR, 1e-8)
        self.assertEqual(harness.TOL_T2_SERVING_PROB, 1e-6)
        self.assertEqual(harness.TOL_T2_SERVING_FEATURE, 1e-6)
        self.assertEqual(harness.TOL_T2_DECISION_ETF_MEAN_RANK_IC, 0.005)
        self.assertEqual(harness.NW_T_STAT_FLOOR, 2.0)
        self.assertEqual(harness.TOL_T2_DECISION_STOCK_ACCURACY, 0.005)
        self.assertEqual(harness.TOL_T2_DECISION_STOCK_CLASS_PROB_MEAN, 1e-3)

    def test_fleet_constants_are_pinned(self):
        self.assertEqual(harness.FLEET_STOCK_LIGHTGBM[3], 'lgb-3d-2026-11-09')
        self.assertEqual(harness.FLEET_STOCK_LIGHTGBM[7], 'lgb-7d-2026-11-09')
        self.assertEqual(harness.FLEET_STOCK_LIGHTGBM[30], 'lgb-30d-2026-11-09')
        self.assertEqual(harness.FLEET_STOCK_LSTM, 'lstm-2026-11-03-adj-fix')
        self.assertEqual(harness.FLEET_ETF_LIGHTGBM, 'etf-lgb-20d-lambdarank-2026-10-08')
        self.assertEqual(harness.FLEET_ETF_LSTM, 'etf-lstm-2026-09-29-adj-fix')
        self.assertEqual(harness.FLEET_ENSEMBLE, 'ensemble-2026-11-09')
        self.assertEqual(harness.FLEET_ETF_ENSEMBLE, 'etf-ensemble-2026-11-06-adj-fix')
        self.assertEqual(harness.FIXED_AS_OF.isoformat(), '2026-12-25')
        self.assertEqual(len(harness.STOCK_PANEL), 20)


class ComparatorNegativeControlTests(SimpleTestCase):
    def setUp(self):
        self.base = harness._build_self_test_report()

    def _compare(self, old, new):
        return harness.compare_reports(old, new)

    def test_identical_reports_are_equivalent(self):
        result = self._compare(copy.deepcopy(self.base), copy.deepcopy(self.base))
        self.assertTrue(result['equivalent'], result['errors'])
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['drift'], [])

    def test_perturbed_probability_beyond_tolerance_is_caught(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        harness._self_test_set_array_value(
            old, ['tier1_numeric', 'stock_lgb', '3', 'calibrated'], 0, 0.5,
        )
        harness._self_test_set_array_value(
            new, ['tier1_numeric', 'stock_lgb', '3', 'calibrated'], 0,
            0.5 + 10 * harness.TOL_STOCK_LGB_PROB,
        )
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('tier1.stock_lgb.3.calibrated.max_abs_diff', result['drift'])

    def test_nan_mask_difference_is_caught_as_hard_failure(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        harness._self_test_set_array_value(
            old, ['tier1_numeric', 'talib', 'outputs', 'SMA[5]'], 1, 1.0,
        )
        harness._self_test_set_array_value(
            new, ['tier1_numeric', 'talib', 'outputs', 'SMA[5]'], 1, None,
        )
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('tier1.talib.SMA[5].nan_mask', result['drift'])

    def test_artifact_sha256_change_is_caught(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        new['stack']['artifact_sha256']['models/example/model.pkl'] = '9' * 64
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('stack.artifact_sha256', result['drift'])
        self.assertIn('integrity.new.sha256_vs_stack', result['drift'])

    def test_label_change_is_caught(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        new['tier1_numeric']['stock_lgb']['3']['labels'] = ['DOWN', 'FLAT']
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('tier1.stock_lgb.3.labels', result['drift'])

    def test_top_k_change_is_caught(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        new['tier2_serving']['etf_lgb']['top_k'] = ['T0000.SZ', 'T9999.SZ']
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('tier2.etf_lgb.top_k_sets', result['drift'])

    def test_missing_key_produces_structural_error(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        del new['tier1_numeric']['stock_lgb']['3']['raw']
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertTrue(result['errors'])
        self.assertIn('missing key', result['errors'][0])

    def test_exact_tolerance_boundary_passes(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        harness._self_test_set_array_value(
            old, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0, 0.0,
        )
        harness._self_test_set_array_value(
            new, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0,
            harness.TOL_STOCK_LGB_PROB,
        )
        result = self._compare(old, new)
        self.assertTrue(result['equivalent'], result['errors'] or result['drift'])

    def test_slightly_above_tolerance_fails(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        harness._self_test_set_array_value(
            old, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0, 0.0,
        )
        harness._self_test_set_array_value(
            new, ['tier1_numeric', 'stock_lgb', '3', 'raw'], 0,
            harness.TOL_STOCK_LGB_PROB * 1.0001,
        )
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('tier1.stock_lgb.3.raw.max_abs_diff', result['drift'])

    def test_model_string_drift_is_caught(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        new['tier1_numeric']['stock_lgb']['3']['model_string'] = 'model text (drifted)'
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('tier1.stock_lgb.3.model_string', result['drift'])

    def test_cuda_vs_cpu_within_new_stack_is_checked(self):
        old = copy.deepcopy(self.base)
        new = copy.deepcopy(self.base)
        new['tier2_serving']['etf_lstm_cuda']['scores']['T0000.SZ'] += (
            10 * harness.TOL_ETF_LSTM_CUDA_VS_CPU
        )
        result = self._compare(old, new)
        self.assertFalse(result['equivalent'])
        self.assertIn('tier2.etf_lstm_cuda_vs_cpu_block.scores.values', result['drift'])

    def test_encode_array_rejects_infinity(self):
        with self.assertRaises(ValueError):
            harness.encode_array([0.0, float('inf')])

    def test_spearman_identical_is_one_and_constant_is_none(self):
        self.assertAlmostEqual(harness.spearman_correlation([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)
        self.assertIsNone(harness.spearman_correlation([1, 2, 3], [5, 5, 5]))


class CommandSelfTestAndCompareTests(SimpleTestCase):
    def test_self_test_command_returns_zero(self):
        out = StringIO()
        call_command('verify_stack_equivalence', '--self-test', stdout=out)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload['self_test'], 'ok')
        self.assertTrue(all(case['passed'] for case in payload['cases']))

    def test_compare_command_exit_codes(self):
        old = harness._build_self_test_report()
        new = harness._build_self_test_report()
        with tempfile.TemporaryDirectory() as tmp:
            old_path = Path(tmp) / 'old.json'
            new_path = Path(tmp) / 'new.json'
            old_path.write_text(json.dumps(old), encoding='utf-8')
            new_path.write_text(json.dumps(new), encoding='utf-8')
            out = StringIO()
            call_command(
                'verify_stack_equivalence', '--compare', str(old_path), str(new_path),
                stdout=out,
            )
            self.assertIn('"equivalent": true', out.getvalue())

            drifted = copy.deepcopy(new)
            drifted['stack']['artifact_sha256']['models/example/model.pkl'] = '0' * 64
            drifted_path = Path(tmp) / 'drifted.json'
            drifted_path.write_text(json.dumps(drifted), encoding='utf-8')
            with self.assertRaises(CommandError) as ctx:
                call_command(
                    'verify_stack_equivalence', '--compare', str(old_path), str(drifted_path),
                    stdout=StringIO(),
                )
            self.assertEqual(ctx.exception.returncode, 2)

            malformed = copy.deepcopy(new)
            del malformed['tier1_numeric']['stock_lgb']['3']['raw']
            malformed_path = Path(tmp) / 'malformed.json'
            malformed_path.write_text(json.dumps(malformed), encoding='utf-8')
            with self.assertRaises(CommandError) as ctx:
                call_command(
                    'verify_stack_equivalence', '--compare', str(old_path), str(malformed_path),
                    stdout=StringIO(),
                )
            self.assertEqual(ctx.exception.returncode, 3)
