"""The research-only named feature sets used by the same-day v4-vs-legacy A/B.

The default path must stay byte-identical (34 columns); the legacy arm must produce
all 36 columns it declares — including the interaction, which a base-list-only
injection would silently drop — and must never be activatable.
"""
import inspect

import pandas as pd
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from apps.prediction import tasks_lightgbm as t


class StockFeatureSetTests(SimpleTestCase):
    def test_v4_set_is_the_module_constants(self):
        base, specs = t.resolve_stock_feature_set('v4')
        self.assertEqual(base, t.TRAINING_BASE_FEATURES_V3)
        self.assertEqual(specs, t.INTERACTION_FEATURE_SPECS)

    def test_legacy_set_arithmetic_and_contents(self):
        base, specs = t.resolve_stock_feature_set('legacy-2026-11')
        self.assertEqual(len(base), 32)
        self.assertEqual(len(specs), 4)
        self.assertIn('yield_curve', base)
        # The difference against v4 is exactly the two pre-A5 northbound columns.
        self.assertEqual(
            sorted(set(base) - set(t.TRAINING_BASE_FEATURES_V3)), ['northbound_flow'])
        self.assertIn('northbound_flow_x_mom_5d', [name for name, _, _ in specs])

    def test_unknown_name_is_refused_by_name(self):
        with self.assertRaises(ValueError) as raised:
            t.resolve_stock_feature_set('nope')
        self.assertIn('nope', str(raised.exception))

    def test_legacy_base_builds_thirty_six_columns(self):
        base, specs = t.resolve_stock_feature_set('legacy-2026-11')
        df = pd.DataFrame({name: [0.5] for name in base})
        df, names = t._build_interaction_features(df, list(base), specs=specs)
        self.assertEqual(len(names), 36)
        self.assertIn('northbound_flow_x_mom_5d', names)
        self.assertIn('northbound_flow_x_mom_5d', df.columns)

    def test_default_build_stays_at_thirty_four(self):
        df = pd.DataFrame({name: [0.5] for name in t.TRAINING_BASE_FEATURES_V3})
        df, names = t._build_interaction_features(df, list(t.TRAINING_BASE_FEATURES_V3))
        self.assertEqual(len(names), 34)
        self.assertNotIn('northbound_flow_x_mom_5d', names)

    def test_missing_columns_are_refused_by_name(self):
        with self.assertRaises(ValueError) as raised:
            t._ensure_feature_columns_present(['rsi'], ['rsi', 'no_such_feature'])
        self.assertIn('no_such_feature', str(raised.exception))

    def test_present_columns_pass_the_guard(self):
        t._ensure_feature_columns_present(['rsi', 'mom_5d'], ['rsi', 'mom_5d'])

    def test_matrix_and_trainer_are_wired_to_the_named_set(self):
        # The behavioural tests above cover the helpers; these pin the two call sites
        # that connect them. Dropping either wire leaves every helper test green while
        # the legacy arm silently trains 35 columns or the guard never runs — the exact
        # blind spot that made a previous round's fix look proven when it was not.
        matrix_src = inspect.getsource(t._create_feature_matrix)
        self.assertIn('_ensure_feature_columns_present(asset_df.columns, requested_base)', matrix_src)
        self.assertIn('specs=interaction_specs', matrix_src)
        self.assertIn('base_features or TRAINING_BASE_FEATURES_V3', matrix_src)
        train_src = inspect.getsource(t.train_lightgbm_models)
        self.assertIn('resolve_stock_feature_set(feature_set)', train_src)
        self.assertIn('base_features=base_features', train_src)
        self.assertIn('interaction_specs=interaction_specs', train_src)


class FeatureSetCliGuardTests(TestCase):
    def test_legacy_feature_set_requires_no_activate(self):
        with self.assertRaises(CommandError) as raised:
            call_command(
                'rebuild_lightgbm_pipeline',
                '--feature-set', 'legacy-2026-11',
                '--start-date', '2026-01-01',
                '--end-date', '2026-02-01',
                '--skip-backfill',
            )
        self.assertIn('research-only', str(raised.exception))

