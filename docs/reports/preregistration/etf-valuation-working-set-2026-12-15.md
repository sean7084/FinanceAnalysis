# Pre-registration — index valuation working set and declared re-baseline (#157)

**Write-once.** This file records the acceptance criteria and the denominator for the index
valuation family before any sync or measurement runs against them. If a later measurement
contradicts it, a NEW file supersedes this one quoting this file's digest; this file is not
edited. The digest is the sha256[:12] of this file's text via
`apps.etf_rotation.evidence.preregistration_file_digest`.

Registered: 2026-12-15. This is the **first** write-once pre-registration for the valuation
family: the 70% floor previously lived only in code (`valuation_qc.MIN_INDEX_COVERAGE`) and in
the comparison report lineage, never in a frozen file. It supersedes the #66 termination
decision ("6/299 = 2.01% → family terminated") and the original verdict of the 2026-12-09
source survey with respect to the valuation family's **denominator** only.

## What changed

The 2026-12-09 survey concluded from TuShare's documentation (≈9 broad indices) and our stored
rows (6 codes) that the valuation family could not reach the 70% floor at any TuShare tier. The
2026-12-15 re-enumeration (PR #329, `docs/reports/stock/index-valuation-source-survey-2026-12-09.md`
addendum) measured live API coverage:

- `index_dailybasic` returns **38 distinct codes** on 20261211 (CSI codes included, `000985.CSI`
  history from 2015-01-05), not the documented ~9;
- **20 of the 38 are among our 299 mapped codes**, and those 20 are mapped from **580 ETFs**
  (`ETFUniverse` 3009; `ETFIndexMapping` 1966 rows);
- the stored table holds 6 codes / 17,168 rows, last date 2026-10-23 — the vendor's coverage at
  the last sync, not a limit of `sync_index_valuation` (which iterates every mapped code);
- `sw_daily` carries pe/pb but only for the 申万 `.SI` family (0/299 overlap) and the token has
  no `sw_daily` permission (40203); `ci_daily` and `idx_factor_pro` carry no valuation fields.

## The working set W

Frozen at registration. The pin test (`ValuationWorkingSetTests`) parses the fenced block and
requires `valuation_qc.VALUATION_WORKING_SET` to equal it. Extending W later requires a NEW
pre-registration quoting this file's digest; this file is never edited.

<!-- WORKING_SET -->
```
000001.SH
000016.SH
000510.SH
000922.CSI
000941.CSI
000985.CSI
000986.SH
000989.SH
000991.SH
000993.SH
399001.SZ
399300.SZ
399303.SZ
399673.SZ
399905.SZ
399967.SZ
399975.SZ
399986.SZ
399998.SZ
932000.CSI
```

Per-code depth probe (2026-12-15, `index_dailybasic(ts_code, start_date=20040101,
end_date=20261215)`; the API caps one call at 3000 rows, so a 3000-row row means *at least*
3000 sessions available and the shown first date is the cap boundary, not the true start):

| code | first date in the 3000-row window | non-null pe_ttm+pb sessions | non-null turnover sessions |
| :--- | :--- | ---: | ---: |
| 000001.SH | 20140812 | 3000 | 3000 |
| 000016.SH | 20140812 | 3000 | 3000 |
| 000510.SH | 20240923 | 540 | 540 |
| 000922.CSI | 20140812 | 3000 | 3000 |
| 000941.CSI | 20140812 | 3000 | 3000 |
| 000985.CSI | 20140812 | 3000 | 3000 |
| 000986.SH | 20140812 | 3000 | 3000 |
| 000989.SH | 20140812 | 3000 | 3000 |
| 000991.SH | 20140812 | 3000 | 3000 |
| 000993.SH | 20140812 | 3000 | 3000 |
| 399001.SZ | 20140812 | 3000 | 3000 |
| 399300.SZ | 20140811 | 3000 | 3000 |
| 399303.SZ | 20140812 | 3000 | 3000 |
| 399673.SZ | 20140812 | 3000 | 3000 |
| 399905.SZ | 20140626 | 3000 | 3000 |
| 399967.SZ | 20140812 | 3000 | 3000 |
| 399975.SZ | 20140812 | 3000 | 3000 |
| 399986.SZ | 20140812 | 3000 | 3000 |
| 399998.SZ | 20150213 | 2875 | 2875 |
| 932000.CSI | 20230811 | 810 | 810 |

Minimum depth in W: 540 sessions (`000510.SH`), above the 250-session floor below.

## Acceptance criteria

Gate denominator = the registered working set W. `quality_report` takes `working_set` and
`min_index_coverage` (default 0.7).

- **A1 coverage** (critical `etf_index_valuation_index_coverage`): `|covered ∩ W| / |W| ≥ 0.70`.
  Pre-sync 6/20 = 30% and any partial sync below 14/20 fail; 20/20 is expected after the sync.
- **A2 history depth** (critical `etf_index_valuation_history_depth`): every covered W code has
  ≥ 250 sessions with non-null `pe_ttm` **and** `pb`, and ≥ 120 sessions with non-null
  `turnover_rate` (mirrors `attach_index_valuation`'s rolling min_periods). Codes with no rows
  at all are reported by A1, not by A2.
- **A3 null rate** (warning `etf_index_valuation_null_rate`): ≤ 5% per field, unchanged.
- **A4 staleness** (warnings): global latest row ≤ 7 days old **and** every covered W code's own
  latest row ≤ 7 days old (`etf_index_valuation_index_stale`) — the global rule alone cannot see
  one code left behind at 2026-10-23.
- **A5 spot check** (human column, unchanged): PE in 0–200, PB in 0–50 on the latest rows.
- **Verdict**: pass = zero critical issues and all spot checks plausible.

## Denominator re-baseline

The 70% floor is moved from the two old denominators to W:

- the **299 mapped indices** (QC's 2.01%) — the question "does the family cover every mapped
  index" is retired for this family;
- the **ADV-eligible pool** (comparison report §34: 207/1715 = 12.1% rows, 14.5% `has_index_valuation`
  flag) — superseded as a gate for this family.

Readings that quote the old denominators are **invalid for this family** and are not edited in
place (bytes untouched; superseded by citation): the original verdict of
`docs/reports/stock/index-valuation-source-survey-2026-12-09.md`, the addendum's "far below the
70% floor" as a *gate* sentence, `docs/reports/etf-index-valuation-quality-2026-10-27.md`,
`docs/reports/etf-rotation-cpcv-model-comparison-2026-10-25.md` §14/§23/§34/§35,
`docs/reports/etf-coverage-bias.md` (14.5%), `docs/reports/tushare-entitlement-2026-10-27.md`,
historical `CHANGELOG.md` bullets, `BACKLOG.md` #157 wording before this re-baseline, and
`BACKLOG_ARCHIVE.md` (frozen by the archive-verbatim gate; not edited).

## Declared limitations (not gates)

- Pool coverage after the sync: **20/299 mapped indices (6.69%)**, **580/3009 ETFs (19.28%)**.
  The family is partial by construction; models that consume it must handle missingness through
  the existing `has_index_valuation` flag.
- Stored `ETFFeatureSnapshot.has_index_valuation` flags are 6-code-era. They refresh nightly via
  `compute_etf_features_daily` for new dates; historical flags are not recomputed this round.
- `sw_daily` would add a different index family (.SI), not our 299 codes; `ci_daily` and
  `idx_factor_pro` carry no valuation.

## Boundaries

- **No `FEATURE_COLUMNS` change.** Moving `INDEX_VALUATION_COLUMNS` into the model schema changes
  the schema hash and requires a retrain plus a registered A/B; explicitly deferred.
- The ETF rotation universe, the ETF→index mapping, and the 299-code mapping are unchanged.
- The **299-full-coverage goal is marked pending** (not deleted).
- Re-running the valuation sync is a **production write** and needs the owner's separate yes.
- Extending W (e.g. when the vendor covers more codes) requires a new pre-registration quoting
  this file's digest and a new constant value; the pin test follows the new file.

## Execution plan (recorded before the run)

1. Registration baseline (before any write): `manage.py report_etf_index_valuation_quality
   --preregistration <this file>` — expected to fail A1 (6/20) and A2 for the missing codes, and
   to append a ledger row carrying this file's digest.
2. Backup: `pg_dump "$DATABASE_URL" -Fc -t public.etf_rotation_indexvaluationdaily -f
   ~/valuation_rebaseline_pre_<date>.dump`; record the stored counts (6 codes / 17,168 rows /
   last 2026-10-23).
3. Dry run: `manage.py sync_index_valuation --working-set --dry-run` prints exactly W∩mapped (20).
4. Sync: `manage.py sync_index_valuation --working-set --start 20040101 --pause 1.2`. The
   command pages backwards in 3000-row API windows so the vendor's full history is fetched
   (a single call caps at 3000 rows; the stored 6-code rows were capped that way). Upsert on
   `(index_code, date)` is idempotent: after an empty-frame throttle the whole command is rerun;
   partial coverage is not accepted.
5. Verification: stored codes = 20 (or 6 ∪ 20 if a legacy code outside W exists — coverage uses
   ∩W either way and legacy rows are retained, not deleted); per-code first date at or before the
   probe table; every code ≥ 250 pe/pb sessions; `report_etf_index_valuation_quality
   --preregistration <this file>` shows zero critical issues and appends the post-sync ledger row.
6. Rollback (only on owner instruction): truncate the table and `pg_restore --clean --if-exists
   --no-owner` the backup; re-check 6 codes / 17,168 rows / last 2026-10-23.
7. The coverage-bias historical re-measurement is **deferred** (the stored flag is 6-code-era; it
   refreshes nightly for new dates). A flag-bias follow-up is scheduled once ≥20 post-sync
   sessions exist.

## Post-sync verdict

Recorded in the ledger (`docs/reports/evidence/etf-rotation-measurements.jsonl`) by the report
command's post-sync run, with this file's digest. The verdict line and the report instance
`docs/reports/etf-index-valuation-quality-<date>.md` are the evidence; they do not modify this
file.
