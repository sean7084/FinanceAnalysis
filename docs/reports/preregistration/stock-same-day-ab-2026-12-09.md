# Pre-registration — stock same-day feature-schema A/B (2026-12-09)

**Write-once.** This file is hashed (sha256[:12] of its text, the same rule as
`evidence.preregistration_digest`) into the verdict report. Editing it after the training
run voids it; a changed window, tag or rule requires a NEW file, not an edit.

Registered: 2026-12-09, **before either arm has been trained**.

## Why this registration exists

The previous round's v4-vs-fleet adjudication (`stock-retrain-v4-adjudication-2026-12-08.md`,
digest `b37823ed394a`) was declared **not comparable**: the fleet trained on 2026-11-09 could
not be reproduced today because (a) its purged holdout sat earlier — the window's tail forward
returns did not exist at its training time — and (b) its universe predates the ST layer
(B3, 2026-11-20), so its sample count is 12% larger. Both are time-of-training effects, not
schema effects.

The only clean control is: **both arms trained today, on the same code, the same universe, the
same window and the same purged holdout, differing only in the feature list.** The legacy list
is still producible (the `--feature-set` switch landed with this round's tooling PR):
`northbound_flow` is the constant 0.5 and
`northbound_flow_x_mom_5d` is `0.5 × mom_5d` — a linear redundancy of `mom_5d`, not an
interaction. That is **disclosed up front**: the legacy arm is expected to gain nothing from
those two columns; the A/B measures whether the v4 schema is at least as good without them, and
whether the fixed engineered features (populated in both arms — the fix is code, not schema)
carry their weight.

## The two arms

| arm | feature list | columns |
| :--- | :--- | ---: |
| `v4` | `STOCK_FEATURE_SETS['v4']` — 31 base (incl. `yield_curve`) + 3 interactions | **34** |
| `legacy-2026-11` | `STOCK_FEATURE_SETS['legacy-2026-11']` — v4 + `northbound_flow` + the legacy interaction | **36** |

## Execution (fixed)

| item | value |
| :--- | :--- |
| window | **2016-06-01 .. 2026-11-09** (the serving fleet's recorded window; both arms share it) |
| horizons | 3, 7, 30 |
| commands | `manage.py rebuild_lightgbm_pipeline --start-date 2016-06-01 --end-date 2026-11-09 --horizons 3,7,30 --feature-set <arm> --version-tag ab-<arm> --no-activate --skip-backfill` |
| artifact versions | `lgb-{h}d-2026-11-09-ab-v4` and `lgb-{h}d-2026-11-09-ab-legacy` (`(horizon_days, version)` unique; the `v4-deadcol` family is not reused) |
| activation | both arms `--no-activate`; **this registration authorizes no activation** |

## Adjudication rules (fixed now, judged per horizon)

- **R0 — comparability.** The arms must agree **exactly** on `holdout_start`, `purge_sessions`,
  `holdout_dates` and `training_samples`. Any difference means the comparison is invalid: the
  verdict is "not comparable" and the run stops there — it is not a pass or a fail.
- **R1 — v4 wins** iff `rank_ic(v4) ≥ rank_ic(legacy)` **and**
  `rank_ic_tstat(v4) ≥ rank_ic_tstat(legacy)`.
- **R2 — absolute floor.** A winning arm is recommended for activation only if it also clears
  `rank_ic_tstat ≥ 2.0` **and** `rank_ic > 0`. Otherwise the verdict is "wins but not
  recommended".
- **R3 — guards.** `accuracy ≤ 0.75` and `IC ≤ 0.30` (already enforced by the activation guard).
- **R4 — recorded diagnostics.** The six repaired engineered features
  (`return_3d`, `return_5d`, `return_10d`, `relative_volume_5d`, `relative_volume_20d`,
  `realized_volatility_5d`) are reported by gain and rank from `FeatureImportanceSnapshot` in
  **both** arms; `northbound_flow` and `northbound_flow_x_mom_5d` are reported in the legacy arm,
  where a near-zero gain is the **expected** outcome per the disclosure above.

Verdict per horizon, one of: **recommended / wins-but-not-recommended / not recommended /
not comparable**.

## What would void this registration

Changing the window, either tag, any rule above, or training a third variant and choosing
between results. Any of these requires a new write-once file. If a training run fails mid-way,
the report records the horizons that completed and declares the rest unmeasured; it does not
re-run them with different parameters under this registration.

## What this registration does not do

It does not activate, deactivate, or otherwise change the serving fleet. Activation of a winning
horizon is a separate owner decision, taken after the verdict report, with its own backup,
rollback anchor and rollback rehearsal.
