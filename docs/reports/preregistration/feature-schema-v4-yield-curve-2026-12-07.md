# Pre-registration — stock feature schema v4 (`yield_curve` reinstated)

**Write-once.** This file records a schema decision before any model is trained against it. If a
later measurement contradicts it, a NEW file supersedes this one; this file is not edited.

Registered: 2026-12-07. Supersedes the schema decision in `#195`/A5 (PR #205) with respect to
`yield_curve` only; every other A5 decision stands.

## Why this reverses part of A5

A5 (2026-11-20, `TRAINING_BASE_FEATURES_V3`) removed `northbound_flow` and `yield_curve`:

- `northbound_flow` is the constant 0.5 by construction, and its interaction was exactly
  `0.5 × mom_5d`. Both remain removed: a constant cannot rank assets, and the gain-zero reading
  was a property of the column, not of the data feed.
- `yield_curve` was removed because the `yc_cb` entitlement was denied since 2026-09 (#183), so
  the column "could not be computed live". **That premise is false as of #273**: the curve is read
  from its publisher again (ChinaBond via akshare), with continuity proven on 2026-06-01 to the
  last decimal on all seven tenors.

The serving fleet's own recorded gain table (`FeatureImportanceSnapshot`, artifacts 46/47/48,
fleet `lgb-*-2026-11-09`) ranks `yield_curve` **first on every horizon**:

| Horizon | `yield_curve` gain | Next best | Rank |
| :--- | :--- | :--- | :--- |
| 3d | 226,054.7 | `pmi_non_manufacturing` 191,159.7 | 1 of 36 |
| 7d | 337,370.5 | `pmi_non_manufacturing` 239,331.9 | 1 of 36 |
| 30d | 815,017.7 | `pmi_non_manufacturing` 445,073.0 | 1 of 36 |

Removing the single most-used feature on a premise that no longer holds is not a decision the
evidence supports. See `docs/reports/stock/feature-audit-2026-12.md` (and its correction record
for the `pmi020100` semantics).

## The schema (34 columns)

Base (31), in tuple order:

```
rsi, mom_5d, rs_score,
rsi_lag_3d, rsi_delta_3d, mom_5d_delta_3d, rs_score_delta_3d,
rsi_lag_5d, rsi_delta_5d, mom_5d_delta_5d, rs_score_delta_5d,
rsi_lag_10d, rsi_delta_10d, mom_5d_delta_10d, rs_score_delta_10d,
return_3d, return_5d, return_10d,
relative_volume_5d, relative_volume_20d, realized_volatility_5d,
pe_ttm_percentile, pb_percentile, roe_trend,
main_force_flow, margin_flow, factor_composite,
macro_phase, pmi_manufacturing, pmi_non_manufacturing, yield_curve
```

Interactions (3), unchanged from A5:

```
rsi_x_relative_volume_5d, rsi_x_macro_phase, pe_ttm_percentile_x_macro_phase
```

`yield_curve` is computed as `cn10y_yield − cn3y_yield` from the monthly snapshot. Under the
training strategy `native_nan` the difference propagates NaN when either tenor is missing (it is
**not** filled with 0.0; the `fillna` path exists only for the legacy strategy).

## Boundary of this registration

- **No model is trained in this round, and the serving default does not move.** The active fleet
  remains `lgb-3d/7d/30d-2026-11-09` (36 declared names, strategy `native_nan`); the single-asset
  extractor keeps producing the legacy keys so those artifacts keep passing the schema guard.
- A training run against v4 is a separate, owner-approved step. When it happens, it must also
  account for the six engineered features that were effectively absent from the v3 matrix
  (99.91% NaN due to an index-alignment bug in the matrix builder, diagnosed and fixed separately
  — `docs/reports/stock/dead-columns-diagnosis-2026-12-07.md`). The v3-era "26 effective
  features" premise therefore understates what the fixed builder will produce.
- `pmi020100` semantics: it is the vendor's 非制造业PMI:商务活动 (non-manufacturing business
  activity); the column's value is correct and only its name is imprecise. No column is swapped.
