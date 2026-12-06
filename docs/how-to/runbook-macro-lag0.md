# Macro snapshots: lag-0 alignment and normalisation

`MacroSnapshot` is one row per calendar month (`date` is that month's first day). The owner
ruling of 2026-12-06 is that **the row date is the month the data belongs to** — lag 0 — and the
publication delay is expressed only by `release_lag_days`, never by hiding the delay in the row
key. A month whose data is not published yet still gets its row; the unpublished columns are
`NULL` with `metadata['release_pending']`, and they are **never** filled with an earlier month's
value.

This replaced two coexisting conventions that had mixed in the same table: the monthly beat
keyed the row by the wall-clock month and filled it with `cn_cpi(limit=1)`-style "newest
published" answers (so 2026-05 shipped March CPI/PPI/PMI and 2026-11 shipped September's), while
the backfill command wrote lag-0 values. The measured reconciliation is in issue #281.

## The invariant

Every live-synced row records:

- `metadata['month']` — `YYYYMM`, equal to the row's own month;
- `metadata['field_months']` — `{field: YYYYMM}` for every populated PMI/CPI/PPI column.

`macro_month_alignment(rows, today)` (apps/macro/models.py) reports three violation classes, and
`validate_data_quality` records each as a **critical** `macro_month_misalignment` issue:

| Class | Meaning |
| :--- | :--- |
| `month_key_mismatch` | `metadata['month']` missing or different from the row month |
| `field_month_mismatch` | a populated PMI/CPI/PPI column whose `field_months` entry is missing or points elsewhere |
| `release_overdue` | a NULL whose `date + release_lag_days(field)` has passed — missing, not unpublished |

Yield and FX columns are intra-month series: yields take the month's earliest trade date and FX
the month's last quote. They are outside the `field_months` contract and are checked only when
they do appear there.

`macro_column_outage` is lag-aware: it judges the newest `consecutive` rows **that are due**, so
a current-month row inside its release window cannot establish an outage.

## Normalising a misaligned table (owner-gated)

The normalisation writes production history; it is a separately approved step every time.

1. **Back up** outside the repository, following `csi500-migration-runbook.md`:
   `set -a; source .env; set +a; pg_dump "$DATABASE_URL" -Fc -f ~/macro_lag0_pre_<date>.dump`,
   then accept it with `pg_restore --list | grep -c 'TABLE DATA'` and `grep macro_snapshot`.
2. **Rehearse on an isolated copy**: restore into a scratch database and run the command there
   first; the copy's per-row checksums must equal production's before and after (see
   `runbook-sync-failure.md`).
3. **Dry run, then apply**, using the hardened command (issue #276):

   ```
   manage.py backfill_macro_snapshots \
       --start-date 2026-05-01 --end-date 2026-12-31 \
       --only-fields cpi_yoy,ppi_yoy,pmi_manufacturing,pmi_non_manufacturing \
       --disable-fallback --dry-run
   ```

   Review the per-column before → after diff, then repeat without `--dry-run`. For the missing
   2026-07 row, run the same window **without** `--only-fields` so FX and the seven yields are
   filled too.
4. **Verify by effect**: the expected-value table below, cell by cell; every row and column not
   named must be byte-identical; the `macro_month_alignment` gate must return only the
   `release_overdue` entries for genuinely unpublished months.
5. **Record the regime change**: export `session_labels` and the six regime inputs for a fixed
   window before and after, run `report_etf_rotation_evidence --regime-table` both times, and
   explain every flipped session from the expected-value table. A flip that cannot be explained
   stops the run and is rolled back.

## Expected values for the 2026 normalisation

`—` means "not checked here"; **unchanged** means byte-identical. TuShare is the authority.

| Row date | cpi_yoy | ppi_yoy | pmi_mfg | pmi_non_mfg | metadata.month | FX / 7 yields |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-03-01 | 1.0 unchanged | 0.5 unchanged | 50.4 unchanged | — | 202603 present | unchanged |
| 2026-04-01 | 1.2 (was NULL) | 2.8 (was NULL) | 50.3 (was 49.4) | 202604 true | 202604 present | unchanged |
| 2026-05-01 | 1.2 (was 1.0) | 3.9 (was 0.5) | 50.0 (was 50.4) | 202605 true | add 202605 | unchanged |
| 2026-06-01 | 1.0 (was 1.2) | 4.1 (was 2.8) | 50.3 | 202606 true | add 202606 | unchanged |
| 2026-07-01 | 0.5 (new row) | 3.5 | 49.2 | 202607 true | 202607 | new July points |
| 2026-08-01 | 0.8 unchanged | 3.8 unchanged | 49.8 (was NULL) | 202608 true | 202608 present | unchanged |
| 2026-09-01 | 0.9 unchanged | 5.0 unchanged | 50.1 (was NULL) | 50.2 | 202609 present | unchanged |
| 2026-10-01 | 0.7 (was NULL) | 5.7 (was NULL) | 49.3 (was NULL) | 49.7 | 202610 present | unchanged |
| 2026-11-01 | NULL (was 0.9) | NULL (was 5.0) | 49.4 unchanged | 49.7 | add 202611 | unchanged |
| 2026-12-01 | NULL (was 0.7) | NULL (was 5.7) | NULL (was 49.4) | NULL | add 202612 | month-to-date, note in metadata |

A NULL in this table is the correct value: TuShare has not published 2026-11 CPI/PPI or 2026-11
in the December row's columns yet. Writing anything else re-creates the defect.

## Traps

- The AkShare fallback reads `iloc[-1]` with no month parameter. The live sync accepts it only
  when the frame proves the target month (`fallback_month_unverifiable` otherwise), and the
  backfill refuses it unless the payload proves the month; normalisation runs pass
  `--disable-fallback`.
- `m='202609,202610'` (comma-joined) is documented but returns an empty frame. Use one `m=` or a
  `start_m`/`end_m` window.
- 2026-07's **row is absent entirely** — the July 2026 beat outage (`runbook-sync-failure.md`),
  not a NULL column. It needs the full-field pass, not the four-field whitelist.
- `MACRO_RELEASE_LAG_DAYS` still carries the pre-lag-0 values (CPI/PPI 9, PMI 1, counted from the
  publication month's start). Under lag-0 they must be re-measured from the data month's start;
  until then the `release_overdue` class can flag a month that is genuinely not published yet.
