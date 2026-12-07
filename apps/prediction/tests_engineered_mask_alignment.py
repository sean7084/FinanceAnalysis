"""The engineered-feature masks must travel with the frame, not be reindexed by label.

Regression for the 2026-12-07 diagnosis: ``_merge_same_day_indicator_frame`` built
``pd.Series(valid_mask, index=asset_df.index)`` from a mask computed **before**
``merge_asof`` reset the index. The reindex-by-label blanked six engineered features for
every asset except the first (99.91% ≈ 1/1034 in the v3 matrix scan). The mask now
arrives as a column that rides through the merge positionally.
"""
import pandas as pd
from django.test import SimpleTestCase

from apps.prediction.tasks_lightgbm import (
    MISSING_VALUE_STRATEGY_NATIVE_NAN,
    _exact_window_valid_mask,
    _merge_same_day_indicator_frame,
)

DATES = pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03", "2020-01-06"])


class EngineeredMaskAlignmentTests(SimpleTestCase):
    def _frame(self, base):
        position = {day.date(): index for index, day in enumerate(DATES)}
        frame = pd.DataFrame(
            {"date": DATES, "close": [1.0, 2.0, 3.0, 4.0]},
            index=range(base, base + len(DATES)),
        )
        frame["trade_position"] = frame["date"].dt.date.map(position).astype("float64")
        frame["_return_3d_window_valid"] = _exact_window_valid_mask(frame["trade_position"], 3)
        return frame, position

    def test_a_non_zero_index_start_still_fills_the_feature(self):
        indicator = pd.DataFrame({"date": DATES, "return_3d": [0.1, 0.2, 0.3, 0.4]})
        for base in (0, 4):
            frame, position = self._frame(base)
            out = _merge_same_day_indicator_frame(
                frame, indicator, "return_3d", "return_3d", position,
                "_return_3d_window_valid", 0.0, MISSING_VALUE_STRATEGY_NATIVE_NAN, True,
            )
            with self.subTest(index_base=base):
                self.assertGreater(
                    int(out["return_3d"].notna().sum()), 0,
                    f"index base {base} blanked the feature",
                )
