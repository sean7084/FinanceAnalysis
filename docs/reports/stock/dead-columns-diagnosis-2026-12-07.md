# Six engineered features were silently blanked for every asset but the first — diagnosis and fix

Date: 2026-12-07. Read-only diagnosis proven by a minimal experiment and an end-to-end rescan;
the fix is code + tests only (no training, no writes).

## The finding

The v3 panel scan (2016-06-01..2026-11-30, 1,083,193 rows, 33 features) showed six engineered
features at **99.91% missing**: `return_3d`, `return_5d`, `return_10d`, `relative_volume_5d`,
`relative_volume_20d`, `realized_volatility_5d`. Their source reads had millions of kept rows, and
the same names had **gain exactly 0 on all three horizons** in the serving fleet's stored
importance table. 99.91% ≈ 1/1034 — exactly one asset's worth of the 1,034 eligible assets.

That arithmetic is the signature: **only the first asset in the per-asset loop kept its values**.

## Root cause

`apps/prediction/tasks_lightgbm.py:1270` (old code):

```python
resolved_valid_mask = pd.Series(valid_mask, index=asset_df.index)
```

- The mask is computed at `:1677-1690` from `asset_df['trade_position']` **before** the
  `merge_asof` calls, so it carries the groupby's original RangeIndex labels (asset 2 \>\> position
  0, asset 3 \>\> 0 again, …).
- `merge_asof` at `:1699/:1719` resets the frame's index to `0..n-1`.
- `pd.Series(valid_mask, index=asset_df.index)` then **reindexes by label**: every label in the
  new `0..n-1` range that did not exist in the old label space becomes NaN. Only the first asset,
  whose labels were already `0..n-1`, survived.
- `.where(NaN & age_valid)` yields NaN silently — no exception is raised.

The only six columns that go through `_merge_same_day_indicator_frame` (`:1259`) are these six.
`rsi`/`mom_5d` escaped because their masks were stored as **columns** first (`:1691-1692`), which
ride through `merge_asof` positionally. `rsi_x_relative_volume_5d` is an interaction of
`rsi × relative_volume_5d`, so its absence is explained by `relative_volume_5d`.

`northbound_flow`'s zero gain is a **different** cause (it is the constant 0.5 by construction)
and is not part of this bug.

### Minimal experiment (run before the fix)

Same frame, same mask, only the index start differs:

```
index_base 0 → return_3d non-null: 1 of 4
index_base 4 → return_3d non-null: 0 of 4   (no exception)
```

## Impact

- **Training matrix only.** The serving extractor (`_extract_features_for_asset`, `:851`) computes
  these features from scalars (`:940-1037`) with no merge and no index, so live predictions carry
  **real values** while training carried NaN — a train/serve distribution divergence that makes
  the models unable to learn from the six features.
- Why nothing failed loudly: under `native_nan` the missing values stay NaN, LightGBM's default
  `use_missing=true` never splits on an all-NaN column (gain 0), and
  `degenerate_feature_columns` judges only the values present — the first asset's few thousand
  real values kept it quiet.

## The fix

The six masks are now stored as **columns** before the merges (the pattern `rsi`/`mom_5d` already
used), and `_merge_same_day_indicator_frame` takes the **column name** instead of a Series:

- `asset_df['_return_3d_window_valid'] = return_3d_valid` (and the other five), at `:1693-1701`;
- the helper reads `resolved_valid_mask = asset_df[valid_mask_column]` **after** the merge, where
  it is positionally aligned with `age_valid`;
- the six helper columns are dropped from the output alongside `_rsi_window_valid`
  / `_mom_5d_window_valid`;
- the other 26 feature columns never pass through this helper and are untouched.

## Evidence

- **Regression tests:** `apps/prediction/tests_engineered_mask_alignment.py` pins the unit contract
  under a non-zero index start; `tests_lightgbm.LightGBMPredictionTests.
  test_engineered_features_survive_for_every_asset_not_only_the_first` builds a real matrix for two
  seeded assets and requires non-null values for **each** asset.
- **Mutation:** restoring the old label-reindex shape makes the integration test fail with
  `{'return_3d': {asset A: 11, asset B: 0}, …}` — the exact bug signature. Restored afterwards.
- **End-to-end rescan** (same window and strategy, 194.2 s, peak RSS 2,529 MB):

| Column | Before | After |
| :--- | :--- | :--- |
| `return_3d` | 0.9991 | **0.0107** |
| `return_5d` | 0.9991 | **0.0139** |
| `return_10d` | 0.9991 | **0.0207** |
| `relative_volume_5d` | 0.9991 | **0.0119** |
| `relative_volume_20d` | 0.9991 | **0.0255** |
| `realized_volatility_5d` | 0.9991 | **0.0139** |
| `rsi` (reference) | 0.0214 | 0.0214 |
| `mom_5d` (reference) | 0.0139 | 0.0139 |
| `rs_score` (reference) | 0.0253 | 0.0253 |

The six now sit in the same band as their neighbours; the reference columns are unchanged.

## What this does not decide

Whether the models actually *use* the recovered features is a retrain question. No model was
trained and no serving default changed. The v4 pre-registration
(`feature-schema-v4-yield-curve-2026-12-07.md`) records that a future retrain must be judged
against the fixed builder.
