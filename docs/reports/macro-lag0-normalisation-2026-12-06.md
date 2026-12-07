# Macro lag-0 normalisation — 2026-12-06

Executed under issue #281 with the owner's per-step approval. This records what was done, what the
rehearsal caught, and what changed.

## Procedure

1. **Baseline and backup.** `dumpdata macro.MacroSnapshot` (203 rows, 524 KB) and
   `pg_dump --table=macro_macrosnapshot --table=macro_marketcontext -Fc` (38 KB, 2 `TABLE DATA`
   entries) to `~/macro_lag0_pre_20261206.dump`.
2. **Prerequisite.** No `MacroSnapshot` field appears in `features.FEATURE_COLUMNS` (`overlap:
   NONE`), so no materialised training feature is affected.
3. **Isolated rehearsal.** Schema cloned into `macro_rehearsal`, the two tables restored, row count
   equal (203). The hardened command ran there first; its dry-run diff is what caught the PMI
   defect below. The rehearsal was then normalised for real and its rows matched the expected
   table before production was touched.
4. **Production.** Dry-run reviewed (identical to the rehearsal), then: a four-field pass over
   2026-04..2026-12 (CPI/PPI/PMI), and full-field passes for 2026-07 and 2026-08..2026-12 (FX,
   yields, six dozen yield points).
5. **Verification.** Full-table diff against the baseline; `macro_month_alignment` on the live
   table.

## What the rehearsal caught

`pro.cn_pmi` now returns **lowercase** column names (`pmi010000`), while both write paths looked up
`PMI010000`; the mismatch is silent — the row is created, the month is right, PMI is NULL. The
first rehearsal dry-run would have blanked 2026-05/06/08/09/11. Fixed in #289 (`_pick_value` gains a
case-insensitive pass), verified by a lowercase-column test at the provider and command boundaries.

## Final state (gate `{}` for every row from 2026-04-01)

| Row | CPI | PPI | PMI mfg | PMI non-mfg | field_months | FX / yields |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-03 | 1.0 | 0.5 | 50.4 | 50.1 | — (pre-scope) | unchanged |
| 2026-04 | 1.2 | 2.8 | 50.3 | 49.4 | four fields | unchanged |
| 2026-05 | 1.2 | 3.9 | 50.0 | 50.1 | four fields | unchanged |
| 2026-06 | 1.0 | 4.1 | 50.3 | 50.2 | four fields | unchanged |
| 2026-07 | 0.5 | 3.5 | 49.2 | 49.0 | four fields | **new row** |
| 2026-08 | 0.8 | 3.8 | 49.8 | 49.0 | four + FX | **yields filled** |
| 2026-09 | 0.9 | 5.0 | 50.1 | 50.2 | four + FX | unchanged |
| 2026-10 | 0.7 | 5.7 | 49.3 | 49.7 | four + FX | unchanged |
| 2026-11 | NULL | NULL | 49.4 | 49.7 | four + FX | **FX corrected (see below)** |
| 2026-12 | NULL | NULL | NULL | NULL | FX only | **yields filled** |

Rows 203 → 204 (2026-07 added). No other row or column changed: the full diff over all 204 rows
shows exactly the cells above.

### Two changes beyond the pre-approved expectation table, both disclosed

1. **2026-11 `fxcm_usdollar` 127.60 → 130.01 and `cny_usd` 0.1500 → 0.1501.** The expected table
   marked FX "unchanged", assuming the earlier yield-only pass had already set November's values;
   it had not — only yields were written then. The full-field pass needed to fill the yield gaps
   wrote November's **true last quote**, with `field_months` proving the source month. The old
   value was an as-of-October quote, i.e. the same misalignment this work removes.
2. **2026-08 and 2026-12 yields filled** (35 points). The gate had flagged both as overdue; the
   values come from ChinaBond's same curve, earliest trade date of the month.

## Regime impact (the plan required every flip to be explainable)

199 sessions in 2026-01-01..2026-12-05; labels change on **65** of them
(before: neutral 140 / risk_off 17 / risk_on 42; after: neutral 75 / risk_off 62 / risk_on 62).

Both drivers are declared changes:

- the eight rows' corrected CPI/PPI/PMI values (pmi_level, pmi_delta_3m, cpi_ppi_scissors);
- the **new 2026-07 row** becoming the as-of snapshot for sessions after it, which is why
  yield_slope and the FX trends also move from 2026-07-31 onward — the full-table diff above
  proves no other row's yields or FX changed, so the July row is the only possible source.

There is no flip whose inputs differ in a field that the normalisation did not touch.

## Observations for the owner

- **`pmi_non_manufacturing` is read from `pmi020100`**, which the vendor's field list
  (TuShare `cn_pmi`, doc_id=325) defines as **非制造业PMI:商务活动**. The mapping is correct; the
  column's name is what is imprecise. `pmi030000` is the composite output index (中国综合PMI:
  产出指数), not the non-manufacturing series. The database has used `pmi020100` historically
  (202603 stores 50.1 = `pmi020100`), so the normalisation preserved continuity. See the correction
  record in `docs/reports/stock/feature-audit-2026-12.md`.
- The `release_overdue` gate is now clean on the live table: genuinely unpublished months (2026-11
  CPI/PPI, 2026-12 GDP-side series) are inside the newly calibrated 39/31-day windows.
