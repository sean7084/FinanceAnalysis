"""A constant column is the sentiment_score failure mode: populated, auditable, useless.
The audit must catch it and must NOT flag a sparse-but-varying feature."""
import numpy as np
import pandas as pd
from django.test import SimpleTestCase

from apps.prediction.tasks_lightgbm import (
    MIN_FEATURE_DISPERSION, degenerate_feature_columns,
)


class DegenerateFeatureColumnTests(SimpleTestCase):

    def test_a_constant_column_is_reported(self):
        frame = pd.DataFrame({'rsi': [0.5, 0.5, 0.5, 0.5]})
        self.assertEqual(degenerate_feature_columns(frame), {'rsi': 'constant'})

    def test_an_all_nan_column_is_reported(self):
        frame = pd.DataFrame({'macro_phase': [np.nan, np.nan, np.nan]})
        self.assertEqual(degenerate_feature_columns(frame), {'macro_phase': 'no values'})

    def test_float_noise_is_reported_as_flat(self):
        base = 1.0
        frame = pd.DataFrame({'rsi': [base, base + MIN_FEATURE_DISPERSION / 10,
                                     base - MIN_FEATURE_DISPERSION / 10]})
        self.assertEqual(degenerate_feature_columns(frame), {'rsi': 'numerically flat'})

    def test_a_varying_column_is_not_reported(self):
        frame = pd.DataFrame({'rsi': [0.2, 0.5, 0.9]})
        self.assertEqual(degenerate_feature_columns(frame), {})

    def test_a_sparse_but_varying_column_is_not_reported(self):
        # Half the rows missing is normal for a slow-moving macro feature; where it exists it
        # still separates names, so flagging it would be noise.
        frame = pd.DataFrame({'pmi': [50.1, np.nan, 51.2, np.nan]})
        self.assertEqual(degenerate_feature_columns(frame), {})

    def test_several_columns_are_classified_independently(self):
        frame = pd.DataFrame({
            'rsi': [0.2, 0.5, 0.9],
            'constant': [1.0, 1.0, 1.0],
            'empty': [np.nan, np.nan, np.nan],
        })
        self.assertEqual(
            degenerate_feature_columns(frame),
            {'constant': 'constant', 'empty': 'no values'},
        )
