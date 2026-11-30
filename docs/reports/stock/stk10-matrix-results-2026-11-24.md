# STK-10 executable-universe matrix results — v3 `504688d8bfb1`

**Descriptive measurement. No verdict and no default changes.**

> **Selection-score caveat (recorded before the score fix landed).** All 18 cells rank
> candidates by raw `P(UP)` (`apps/backtest/tasks.py:1882-1887`,
> `rank_value = payload['up_probability']`), while model evaluation uses
> `P(UP) − P(DOWN)` (`apps/prediction/walk_forward_runner.py:38-47`). The planned
> selection-score fix adds a separate `up_minus_down_{h}d` metric. **This matrix is therefore
> not reproducible under that newer metric**; re-measuring under it requires a new
> registration and a fresh run, not a reinterpretation of these 18 cells.

## Matrix completion

- 18/18 cells `COMPLETED`; no `runtime_state` remains.
- Window: 2018-01-02..2026-11-20 (2,150 open sessions).
- Superset prediction sharing: the first cell of each horizon built the surface; every later cell recorded 2,140–2,150 matrix-cache hits.
- One NAS Postgres interruption was resumed from `runtime_state`; no matrix rows were recreated.

## Strategy results

| horizon | policy | ST | execution | run | trades | final value | total return | max DD | Sharpe | cache hits |
| --: | :-- | :-- | :-- | --: | --: | --: | --: | --: | --: | --: |
| 7 | research_full | false | next_day_open | 1567 | 3548 | 858971.25 | 329.49% | 34.23% | 1.27 | 0 |
| 7 | research_full | false | same_day_close | 1568 | 3519 | 821246.17 | 310.62% | 41.10% | 1.14 | 2147 |
| 7 | default | false | next_day_open | 1569 | 3264 | 821128.41 | 310.56% | 29.87% | 1.36 | 2147 |
| 7 | default | false | same_day_close | 1570 | 3322 | 796252.37 | 298.13% | 30.81% | 1.26 | 2147 |
| 7 | default | true | next_day_open | 1571 | 3251 | 845720.27 | 322.86% | 27.03% | 1.43 | 2147 |
| 7 | default | true | same_day_close | 1572 | 3258 | 828745.75 | 314.37% | 28.62% | 1.35 | 2147 |
| 3 | research_full | false | next_day_open | 1573 | 1663 | 477439.27 | 138.72% | 18.49% | 1.12 | 0 |
| 3 | research_full | false | same_day_close | 1574 | 1665 | 488311.63 | 144.16% | 19.07% | 1.08 | 2150 |
| 3 | default | false | next_day_open | 1575 | 1509 | 428791.68 | 114.40% | 16.83% | 1.02 | 2150 |
| 3 | default | false | same_day_close | 1576 | 1509 | 429170.77 | 114.59% | 18.17% | 0.95 | 2150 |
| 3 | default | true | next_day_open | 1577 | 1496 | 416671.03 | 108.34% | 16.24% | 0.97 | 2150 |
| 3 | default | true | same_day_close | 1578 | 1496 | 417550.65 | 108.78% | 17.13% | 0.91 | 2150 |
| 30 | research_full | false | next_day_open | 1579 | 3517 | 1226585.37 | 513.29% | 32.45% | 1.28 | 0 |
| 30 | research_full | false | same_day_close | 1580 | 3227 | 1021764.64 | 410.88% | 37.58% | 1.08 | 2140 |
| 30 | default | false | next_day_open | 1581 | 3545 | 1235024.61 | 517.51% | 30.43% | 1.35 | 2140 |
| 30 | default | false | same_day_close | 1582 | 3157 | 1016983.64 | 408.49% | 36.88% | 1.15 | 2140 |
| 30 | default | true | next_day_open | 1583 | 3780 | 1510762.22 | 655.38% | 30.98% | 1.57 | 2140 |
| 30 | default | true | same_day_close | 1584 | 3667 | 1358236.89 | 579.12% | 35.78% | 1.37 | 2140 |

## Strategy-level conclusion

The benchmark-level permission price (1.45 pp/year) is **not** what the strategy experiences.
Computed from the 18 runs' `annualized_return` (descriptive; no default changes):

| horizon | execution | permission price<br>(research_full − executable) | ST cost<br>(ex-board − ex-board+ST) |
| :-- | :-- | --: | --: |
| 7 | next_day_open | **+0.21 pp** | −0.39 pp |
| 7 | same_day_close | **−0.12 pp** | −0.53 pp |
| 3 | next_day_open | +1.68 pp | +0.35 pp |
| 3 | same_day_close | +1.93 pp | +0.34 pp |
| 30 | next_day_open | **−2.91 pp** | −2.81 pp |
| 30 | same_day_close | **−3.91 pp** | −3.97 pp |

Interpretation:

- At the production-consumed **h7**, the board-permission constraint costs approximately
  **zero** (+0.21 / −0.12 pp; the sign flips with the execution model, so the honest reading
  is "indistinguishable from zero").
- At **h3** the constraint costs about **1.8 pp/year**.
- At **h30** restricting to the executable boards **improves** returns by **3–4 pp/year**.
- Excluding ST helps at h7 and h30 (−0.4 to −4.0 pp) and slightly hurts at h3 (+0.34 pp).
- These are strategy results under raw `P(UP)` ranking and the pinned 2026-11-09 fleet. They are
  not a licence to change the default universe: the preregistration is descriptive and the
  selection-score caveat above still applies.

## Runtime and memory

Measured from the 18 rows' `started_at` / `completed_at` and `report.lightgbm_runtime`:

- Whole matrix wall: **66.5 h** (2026-11-24 13:43:01 UTC → 2026-11-27 08:13:50 UTC), including
  one NAS Postgres outage and its resume.
- Prediction-surface builds: h7 **21.09 h**, h3 **19.10 h**, h30 **19.39 h**;
  **59.58 h total (2.48 days)** across the three surfaces. The other cells report zero build
  time because they hit the shared superset surface.
- Feature extraction inside those builds: h7 58,620 s; h3 54,083 s; h30 54,856 s.
- Per-run elapsed is 21–23 h because the six cells of a horizon are round-robin interleaved
  across chunks; it is not per-cell compute.
- **RSS was not captured by the matrix harness**, so no peak is reported here. The observe-only
  `db_wedge_watch.py` stayed clean in `pg_stat_activity`; the pre-run 150-session probe measured
  a flat ~13.9 GiB working set.
- h30 was interrupted when the NAS Postgres refused connections at `current_index=2020`; it
  resumed from `runtime_state` without recreating any matrix row.

Full per-run equity curves (2,155 points each) are exported under
`docs/reports/stock/stk10-equity-curves-2026-11-24/`.

## Benchmark-level quantities

| series | CAGR | cumulative | constituents first → last (min–max) |
| :-- | --: | --: | :-- |
| CSI500_PIT | 15.25% | 253.03% | 500 → 500 (500–500) |
| CSI500_PIT_EXBOARD | 13.72% | 213.41% | 465 → 358 (358–465) |
| CSI500_PIT_EXBOARD_ST | 13.81% | 215.61% | 464 → 358 (358–464) |

- **Permission price:** 1.44 pp/year; 37.42 pp cumulative.
- **ST cost:** -0.09 pp/year.
- These benchmark-level numbers are a separate descriptive measurement; they are not produced by the 18-cell matrix.

## D10 reconciliation

D10 used source run **1571**, window **2026-10-26..2026-11-20** (20 sessions).

- Simulator filled positions: 10; compared points: 10; coverage gap: false.
- Simulator return: **+7.1045%**; engine return: **+1.4413%**.
- Max absolute normalized-NAV difference: **0.0416586** (≈417 bp); all 10 points breach 1 bp.
- **D10 does not meet the 1 bp target.** The difference is structurally attributed to the
  simulator's flat start, single-rebalance equal-weight construction, and omitted minimum
  commission/exchange fees; see `stk10-d10-reconciliation-2026-11-24.md`. All strategy
  results above come from the full engine, not the simulator.

## Ledger evidence

Every cell's full 2,155-point equity curve is persisted in its run's
`report.equity_curve`; the 18 ledger rows are:

| horizon | policy | ST | execution | run | ledger id |
| --: | :-- | :-- | :-- | --: | :-- |
| 7 | research_full | false | next_day_open | 1567 | bd4ebd10b547 |
| 7 | research_full | false | same_day_close | 1568 | 886b40167ed3 |
| 7 | default | false | next_day_open | 1569 | de0154e4f360 |
| 7 | default | false | same_day_close | 1570 | d5cbb05bc607 |
| 7 | default | true | next_day_open | 1571 | 3c737973e180 |
| 7 | default | true | same_day_close | 1572 | 6a03339e36c1 |
| 3 | research_full | false | next_day_open | 1573 | d1aa7b931ca8 |
| 3 | research_full | false | same_day_close | 1574 | fcf9b1187b92 |
| 3 | default | false | next_day_open | 1575 | 44a00ceff8d1 |
| 3 | default | false | same_day_close | 1576 | cd41309c738b |
| 3 | default | true | next_day_open | 1577 | 15d939851560 |
| 3 | default | true | same_day_close | 1578 | 90f4ee841e37 |
| 30 | research_full | false | next_day_open | 1579 | 795b09227004 |
| 30 | research_full | false | same_day_close | 1580 | 62c4776e588c |
| 30 | default | false | next_day_open | 1581 | 25cc1dfa3996 |
| 30 | default | false | same_day_close | 1582 | 8cd04c9ae733 |
| 30 | default | true | next_day_open | 1583 | b42715e8ae1a |
| 30 | default | true | same_day_close | 1584 | 7e98f894f641 |

## Bias register D1–D10

- D1 universe: PIT membership and as-of ST; nested arms verified on five dates.
- D2 execution model: both `next_day_open` and `same_day_close` reported.
- D3 ST layer: explicit per-run override; ST cut measured 1/0/0/0/0 on five dates.
- D4 board permission: full/research vs ex-board arms separated.
- D5 model pin: active artifacts 46/47/48; no retrain.
- D6 date contract: window starts exactly at `STOCK_BACKTEST_START`; override absent.
- D7 fees: engine defaults with CNY-5 minimum commission retained.
- D8 benchmark handling: cumulative returns use `daily_return`; re-based `nav` is not used.
- D9 ledger: v3 registration precedes all runs; 18 result rows carry the digest.
- D10 simulator/engine reconciliation: see above.

## Interpretation

Before this matrix, **no run in the 444-row `BacktestRun` table had `universe_policy` or
`execution_model` set**: every prior reading used the default policy and
`same_day_close`. These 18 cells are the first full-engine readings under explicit
universe and execution axes.

The matrix quantifies how the existing strategy reading changes under executable-universe constraints. Negative or positive gaps are recorded as numbers; no default is changed from this measurement alone.
