# Feature audit — 2026-12 (#144, third item)

Read-only. No model was trained; nothing was written to the database. Two instruments:

1. The **stored gain table** — `FeatureImportanceSnapshot` for the three serving artifacts
   (46/47/48, fleet `lgb-*-2026-11-09`, 36 features): the fleet's own record of what it uses.
2. The **v3 panel scan** — `_create_feature_matrix(2016-06-01..2026-11-30)` at the serving default
   policy, then `degenerate_feature_columns(matrix)` and per-column `isna().mean()`. 448.9 s,
   1,083,193 rows × 33 features, peak RSS 2,547 MB, 1,034 eligible assets. Log: `/tmp/b1_panel_scan.log`
   on the host that ran it (not committed).

The 36-column panel itself cannot be rebuilt today: `TRAINING_BASE_FEATURES_V3` (#205) replaced it.
The stored gain table is therefore the only direct record of the serving fleet; the v3 matrix is
what future training will see.

## The stored gain table

Top five per horizon, by gain:

| Horizon | 1 | 2 | 3 | 4 | 5 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 3d | `yield_curve` 226,055 | `pmi_non_manufacturing` 191,160 | `pmi_manufacturing` 152,077 | `pb_percentile` 102,341 | `mom_5d` 92,270 |
| 7d | `yield_curve` 337,371 | `pmi_non_manufacturing` 239,332 | `pmi_manufacturing` 208,034 | `pb_percentile` 85,869 | `mom_5d` 74,877 |
| 30d | `yield_curve` 815,018 | `pmi_non_manufacturing` 445,073 | `pmi_manufacturing` 367,616 | `pb_percentile` 64,860 | `rsi` 57,832 |

**Seven features have gain exactly 0 on all three horizons**: `return_3d`, `return_5d`,
`return_10d`, `relative_volume_5d`, `relative_volume_20d`, `northbound_flow`,
`rsi_x_relative_volume_5d`.

## The v3 panel scan

`degenerate_feature_columns` reports **no degenerate feature column**. Its only hit is `date`,
which is a row key, not a feature — the checker judges whatever column it is given, and on a
datetime column "no values" is what it can say. That wart is harmless here but worth knowing.

Missingness is where the finding is:

| Column group | Missing |
| :--- | :--- |
| `return_3d`, `return_5d`, `return_10d`, `relative_volume_5d`, `relative_volume_20d`, `realized_volatility_5d`, `rsi_x_relative_volume_5d` | **99.91%** |
| `margin_flow` | 14.8% |
| `pe_ttm_percentile` (+ its interaction) | 10.0% |
| everything else | ≤ 4.2% (most 0–3%) |

**The seven 99.91%-missing columns are exactly the seven zero-gain features** (the serving fleet
carries `northbound_flow` instead of `realized_volatility_5d`; the interaction is missing because
`relative_volume_5d` is). Two independent instruments, two different schemas, the same seven names.
These features are not unhelpful — they are effectively **absent**, and the models have been
training and serving around them.

## What this means for #144 and the retrain decision

- The "36 features" are effectively 29; the v3 "33 features" are effectively 26.
- `yield_curve` is the **most important feature on every horizon** and v3 removes it. The removal
  rationale — "cannot be computed live" — was falsified by #273 (the ChinaBond source was restored).
  Nothing found here argues for removing it; whether to keep it is the owner's ruling.
- `pmi_non_manufacturing` is the **#2 feature on every horizon**. Its values come from `pmi020100`,
  which the vendor's own field list defines as **非制造业PMI:商务活动** ("non-manufacturing PMI:
  business activity"). The mapping is therefore **correct**; what is imprecise is the column's name.
- The seven dead columns should be **fixed or dropped before** any comparison retrain, and either
  way the schema change needs the pre-registration that the campaign already requires. Dropping
  them is not the same as the A5 removals: those had reasons; these have a bug nobody has diagnosed.

## Correction record (2026-12-07)

An earlier revision of this report claimed that `pmi020100` was "a manufacturing sub-index" and
that the vendor's non-manufacturing PMI was `pmi030000`. That is wrong. The official field list
(TuShare `cn_pmi`, doc_id=325, read 2026-12-07) defines:

| Field | Meaning |
| :--- | :--- |
| `pmi010000` | 制造业PMI |
| `pmi020100` | **非制造业PMI:商务活动** |
| `pmi020200` | 非制造业PMI:新订单指数 |
| `pmi030000` | **中国综合PMI:产出指数** |

So `pmi020100` is the non-manufacturing business-activity index — the series the column has always
held — and `pmi030000` is the composite output index, not the non-manufacturing one. The mapping is
correct; only the name should be made precise. The erroneous claim is quoted here rather than
silently removed so that any conclusion built on it can be re-checked.

## Reproduction

```python
from apps.core.date_contract import STOCK_TRAINING_START
from apps.prediction import tasks_lightgbm as tl
matrix = tl._create_feature_matrix(
    STOCK_TRAINING_START, date(2026, 11, 30),
    missing_value_strategy=tl.MISSING_VALUE_STRATEGY_NATIVE_NAN,
)
tl.degenerate_feature_columns(matrix)
{matrix[c].isna().mean() for c in matrix.columns}
```

Gain table:

```python
FeatureImportanceSnapshot.objects.filter(model_artifact__in=[46, 47, 48])
  .values_list('model_artifact__horizon_days', 'feature_name', 'importance_score')
```
