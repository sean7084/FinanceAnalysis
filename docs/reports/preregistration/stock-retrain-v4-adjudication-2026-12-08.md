# Pre-registration — stock v4 retrain adjudication (2026-12-08)

**Write-once.** This file is hashed (`evidence.preregistration_digest`, sha256[:12]) and quoted
in the adjudication report. Editing it after the training run voids it; a changed window, tag or
rule requires a NEW file, not an edit to this one.

Registered: 2026-12-08, **before any v4-model training run exists**.

## Why

Two schema-level changes landed since the serving fleet was trained on 2026-11-09:

1. **`yield_curve` returned to the feature schema** (PR #300): `TRAINING_BASE_FEATURES_V3` is now
   31 base + 3 interactions = **34 columns**. The A5 removal premise had been falsified by #273
   (the CGB source was restored) and `yield_curve` was gain #1 on every horizon in the audit.
2. **Six engineered features were fixed** (PR #303): `return_3d`, `return_5d`, `return_10d`,
   `relative_volume_5d`, `relative_volume_20d`, `realized_volatility_5d` were 99.91% NaN in the
   training matrix because a mask was reindexed by label after `merge_asof` reset the index
   (≈1 of 1,034 assets survived). They are populated now (missing share 1.07–2.55%).

The serving fleet (`lgb-{3,7,30}d-2026-11-09`) predates both. The question this registration
adjudicates: **should a v4 model trained with the same window replace it per horizon?**

## Control design

The only clean A/B keeps everything except the schema/code fixed, so the comparison isolates the
change:

| item | value |
| :--- | :--- |
| training window | **2016-06-01 .. 2026-11-09** — byte-identical to the serving fleet's recorded `training_window_start/end` |
| horizons | 3, 7, 30 |
| command | `manage.py rebuild_lightgbm_pipeline --start-date 2016-06-01 --end-date 2026-11-09 --horizons 3,7,30 --version-tag v4-deadcol --no-activate --skip-backfill` |
| version tag | `v4-deadcol` ⇒ artifacts `lgb-{h}d-2026-11-09-v4-deadcol`, never overwriting the serving version strings |
| activation | **none** — `--no-activate` registers inactive artifacts, leaves the serving fleet and ensemble weights untouched |
| backfill | `--skip-backfill` — the six engineered features are computed from indicator rows that already exist (the 2026-12-07 re-scan proved it); no production data write is needed |

## Serving baseline (recorded before the run; the comparison's fixed side)

| horizon | version | features | `rank_ic` | `rank_ic_tstat` | `icir` | `accuracy` | `holdout_start` | `purge_sessions` | `holdout_dates` | `training_samples` |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | ---: | ---: |
| 30 | `lgb-30d-2026-11-09` | 36 | 0.055947430422276546 | 3.9600240474305006 | 0.2504539115783808 | 0.38897342666303597 | 2025-09-18 | 30 | 250 | 1,097,810 |
| 7 | `lgb-7d-2026-11-09` | 36 | 0.023425059800029336 | 1.9679510583777697 | 0.12446415336425479 | 0.40551168490012973 | 2025-10-21 | 7 | 250 | 1,117,898 |
| 3 | `lgb-3d-2026-11-09` | 36 | 0.004109426439005 | 0.36384272515990107 | 0.023011434431758772 | 0.4763632286636395 | 2025-10-23 | 3 | 250 | 1,120,907 |

These values were read from `LightGBMModelArtifact.metrics_json` on 2026-12-08 (`is_active=True`
rows) and are quoted verbatim; the report does not recompute them.

## Adjudication rule (fixed now, per horizon, all five must hold)

A new horizon artifact is **recommended for activation** if and only if:

1. `rank_ic` ≥ the serving artifact's `rank_ic` for the same horizon (strictly: new − old ≥ 0);
2. `rank_ic_tstat` ≥ the serving artifact's `rank_ic_tstat` for the same horizon;
3. `holdout_start`, `purge_sessions` and `holdout_dates` are **identical** to the serving row —
   same window must produce the same purged holdout; any difference means the comparison is
   invalid and the run stops there (reported as "not comparable", not as pass/fail);
4. all six repaired engineered features have **gain > 0** in the new artifact's
   `feature_importance` (a zero would mean the fix did not reach the training matrix — a new
   defect, reported and stopped);
5. the artifact passes the existing activation guard (`accuracy ≤ 0.75`, `IC ≤ 0.30`; enforced by
   `LightGBMModelArtifact.save`).

Otherwise the recommendation is **no activation**, per horizon. **The three horizons are
adjudicated independently** — the serving 3d model's t-statistic is 0.36, and a v4 3d artifact is
expected to need a real improvement to justify touching it.

**Nothing in this registration authorizes activation.** Flipping `is_active`, refreshing ensemble
weights, or otherwise touching the serving fleet is a separate owner decision with its own
rollback plan (deactivate the new artifact, reactivate the recorded previous versions,
`_refresh_ensemble_weights`).

## Reporting

`docs/reports/stock/retrain-v4-adjudication-2026-12-08.md` must contain: this file's digest; the
command actually run; the five rules judged per horizon with the numbers; a new-vs-old table
(rank_ic / t / icir / accuracy / train_accuracy / samples); the gain table for the six repaired
features (new artifact) and a statement of what the serving fleet recorded for them (zero); and
per-horizon recommendations. The report states explicitly that no serving change was made.

## What would void this registration

Changing the window, the version tag, any of the five rules, or running a second training with a
different configuration and choosing between results — each requires a new write-once file. If
the training run fails mid-way (OOM, timeout), the report records the horizons that completed and
declares the rest unmeasured; it does not rerun them with different parameters under this
registration.
