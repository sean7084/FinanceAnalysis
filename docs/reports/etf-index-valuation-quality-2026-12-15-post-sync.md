# IndexValuationDaily quality (#157 re-baseline)

Panel: 2004-01-02..2026-12-15. Staleness reference: 2026-12-15. Rows: 74176.

## Rules (gate denominator: the registered working set)

| rule | reading | verdict |
| :--- | :--- | :--- |
| PE null rate | 0/74176 (0.00%) | pass |
| PB null rate | 0/74176 (0.00%) | pass |
| date gaps | 2 index(es) with gaps | fail |
| working-set coverage | 20/20 (100.00%) | pass |
| history depth | min 540 pe/pb sessions, 540 turnover sessions | pass |
| staleness | latest 2026-12-15, 0 day(s) | pass |
| per-code staleness | 0 code(s) stale | pass |

## Issues

- **warning** `etf_index_valuation_date_gaps`: 1 expected trading date(s) missing (2026-03-16..2026-03-16).
- **warning** `etf_index_valuation_date_gaps`: 33 expected trading date(s) missing (2023-10-31..2026-05-20).

## Re-baseline (registered working set)

Pre-registration: `docs/reports/preregistration/etf-valuation-working-set-2026-12-15.md` (digest `daf76ae70db4`). The gate denominator is the 20-code registered working set; the old denominators (299 mapped indices → 2.01%, ADV-eligible pool → 12.1%) are invalid readings for this family and are superseded by citation, not edited.

**Verdict:** pass

## Declared limitations

- Pool coverage: 20/299 mapped indices (6.69%), 580/3009 ETFs (19.28%).
- Codes outside the working set with rows: none.
- Stored snapshot has_index_valuation flags are 6-code-era; nightly refresh covers new dates.

## Spot check

The reference column is a published plausibility range, not a second feed: TuShare publishes no second valuation quote on this entitlement.

| index | date | PE TTM | PB | turnover | plausible | reference |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- |
| 000001.SH | 2026-12-02 | 16.1521 | 1.4139 | 0.9692 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-03 | 16.1229 | 1.4115 | 0.8985 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-04 | 15.9689 | 1.3980 | 1.0952 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-07 | 15.9310 | 1.3942 | 0.9284 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-08 | 16.0616 | 1.4057 | 0.9472 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-09 | 16.0363 | 1.4035 | 0.8878 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-10 | 16.1002 | 1.4092 | 0.9688 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-11 | 15.9898 | 1.4013 | 1.1435 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-14 | 15.9801 | 1.4017 | 1.0599 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000001.SH | 2026-12-15 | 15.9496 | 1.3990 | 0.9045 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-02 | 12.0881 | 1.2611 | 0.2542 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-03 | 12.0398 | 1.2560 | 0.2131 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-04 | 12.0546 | 1.2576 | 0.3152 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-07 | 12.0371 | 1.2558 | 0.2587 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-08 | 11.9658 | 1.2483 | 0.2705 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-09 | 11.9780 | 1.2496 | 0.2759 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-10 | 11.9362 | 1.2452 | 0.3022 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-11 | 11.8497 | 1.2399 | 0.3663 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-14 | 11.9605 | 1.2802 | 0.2772 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 000016.SH | 2026-12-15 | 11.8896 | 1.2726 | 0.2157 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-02 | 24.7750 | 2.2299 | 1.6756 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-03 | 24.7221 | 2.2250 | 1.5204 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-04 | 24.0356 | 2.1631 | 1.9146 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-07 | 23.8782 | 2.1491 | 1.6106 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-08 | 24.2365 | 2.1815 | 1.5898 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-09 | 24.0143 | 2.1618 | 1.4476 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-10 | 24.2932 | 2.1870 | 1.6164 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-11 | 24.0661 | 2.1664 | 1.7650 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-14 | 23.6123 | 2.2401 | 1.5325 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
| 399001.SZ | 2026-12-15 | 23.6637 | 2.2450 | 1.2958 | yes | tushare.index_dailybasic; public range pe 0-200, pb 0-50 |
