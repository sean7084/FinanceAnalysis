# Backlog — index

This file is a **thin index**. It is deliberately not a work queue and not a notebook.

- **Open, actionable work** → GitHub issues (table below). Anything that needs a decision from
  the owner is marked as such.
- **Resolved work, measurement evidence, and decision records** → [`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md), verbatim.
- **What shipped** → [`CHANGELOG.md`](CHANGELOG.md).

The split is the point: an item used to stay open in prose long after it was fixed, and the file
grew to ~1,800 lines with finished work mixed into live work. Nothing was deleted in the 2026-11-12
restructure without either shipping into `CHANGELOG.md`, moving into an issue body with its evidence
intact, or being archived verbatim.

---

## Current state

**2026-11-20 — universe campaign.** The CSI500 → CSI1000 executable-universe comparison opened (KB spec `notes/2026-11-09_csi500_vs_csi1000_comparison_spec.md` in investment-kb). W0-1 re-verification passed; this index was reconciled to GitHub issue state (#185). Campaign evidence: `docs/reports/stock/universe-campaign-evidence-2026.md`.

**2026-11-19 — indicator storage.** Campaign A landed: uniqueness moved to `param_key`, the covering unique index `(asset_id, indicator_type, timestamp, param_key) INCLUDE (value)` is live, the 13 GB hot index is gone, and `pg_database_size` fell **132.46 GiB → 51.2 GiB** (target ≤66.23 GiB met, −58%). The pre-registered per-phase A/B returned **~1.0x on every registered arm** because those arms execute code campaign A never changed — measured, not assumed: `validate_data_quality.py` and `apps/backtest/tasks.py` are byte-identical across the arms, and the decision-day path never calls `prime_indicator_candidates`. The record, the cold-vs-warm correction (a 2.4x first-run ratio was cache warm-up, not code), and the schema-side evidence are in `docs/reports/indicator-storage-evidence-2026-11-18.md`. Campaign B (SMA-60 storage, DQ variant key, dashboard `DISTINCT ON`) is registered separately in `docs/reports/preregistration/technical-storage-campaign-b-2026-11-19.md`; its measurements are in `CHANGELOG.md`.

**Executed 2026-11-12, merged 2026-11-17:** #162 (this restructure), #163 (#143), #164 (#151), #165 and #169 (#138), #166 (#155), #167 (#152), #168 (#153), #170 (#139), plus #172 which wired the two backlog gates into CI and added `docs/reports/decisions-2026-11-17.md`. The three predicted `CHANGELOG.md` conflicts were resolved as proven bullet unions (resolved set == main ∪ branch, 0 missing / 0 extra) with `BACKLOG.md` and `BACKLOG_ARCHIVE.md` asserted untouched at every step; no code conflicts occurred. On `main`: verbatim gate 0 paraphrases over 1,239 lines, reference gate 0 failures, generated sheets current. #156 closed on measurement (zero-row legacy class). **#138 stays open** — its residual is attributed to the bulk read's I/O (prefetch 77.2–86.6 s vs loop body 39–41 s) but not fixed, and it was twice auto-closed by GitHub's keyword parser reading a negated instruction; both times reopened. #141 closed 2026-11-18 via PR #174 (the daily feed scope is documented in README); the universe-scope question re-opens with the CSI1000 comparison campaign. #136, #154, #150 are costed with facts, options, recommendations and counter-arguments — they need a decision, not a diff.

Phases A–C (reliability and closure) are merged as PRs #129–#135: the NAS-Redis cache resilience,
the `ETFFeatureSnapshot` `NameError`, the freshness rule for immortal `RUNNING` rows, the dead
event-impact surface, the `--check` verdict ordering, and the BACKLOG triage itself. The frozen
`RUNNING` rows are now *detectable* (#131); the `--fail`/`--restart` verb that clears them is an
owner-gated production write, not code.

What remains is organised as three milestones. The ordering is a principle, not a preference:
**fix the measuring instrument before adding signal.** Much of what reads as "no edge" in the ETF
results is currently indistinguishable from "the instrument cannot resolve the edge".

- **M1 — measurement power** (Phase D): #136, #138, #139, #171, #189, #281, #283
- **M2 — model quality** (Phase E): #137, #144–#148, #198
- **M3 — hygiene and micro-tasks**: #154, #160, #257 — #154 needs a semantic decision, not code; #160 remains open
- **Owner decisions** — deployment hygiene, not diffs: #150
- **Blocked on a data source** (not schedulable): #157–#159

Seven PRs came out of executing the milestones: [#163](https://github.com/sean7084/FinanceAnalysis/pull/163) (#143 schema faults now raise, mutation-checked), [#164](https://github.com/sean7084/FinanceAnalysis/pull/164) (#151 lazy-import rationale), [#165](https://github.com/sean7084/FinanceAnalysis/pull/165) (#138 per-asset bulk read — equivalence proven, timing claim narrowed), [#169](https://github.com/sean7084/FinanceAnalysis/pull/169) (chunk size becomes a setting, stacked on #165), [#166](https://github.com/sean7084/FinanceAnalysis/pull/166) (#155 entitlement-flag eviction), [#167](https://github.com/sean7084/FinanceAnalysis/pull/167) (#152 engine decision rules), [#168](https://github.com/sean7084/FinanceAnalysis/pull/168) (#153 orphaned i18n keys, closed). Three issues were found to describe work already shipped and were corrected rather than implemented — #142 (watchdog built, wired, observed), #156 (unit already in `help_text`), #161 (temp fixture already in place, then closed). A roadmap that schedules finished work is the defect this restructure exists to remove; it took executing the milestones to find three more instances of it.

---

## M1 — measurement power

| Issue | One line | Gate |
|---|---|---|
| [#136](https://github.com/sean7084/FinanceAnalysis/issues/136) | ETF instrument. Computed from the recorded `blocks[]` (36 rows, every reading k=6): median within-start **sd(block Sharpe) = 1.006 → SE = 0.411**, and that is a **lower bound** because the verdict statistic is a median of 6, not a mean. Resolving 0.3 needs 11 blocks, 0.2 needs 25, 0.1 needs 101 — while the panel holds only ~210 rebalance events, so 25 blocks means ~8 rebalances each. The plan's "coarser blocks with 60+ rebalances" moves SE the wrong way | choose (a) accept ~0.8-Sharpe resolution and keep P38 closed by design, (b) **change the statistic** to a panel aggregate with a real standard error — the only option the arithmetic supports, or (c) enlarge the data. Between-start spread (LIGHTGBM 0.465, LSTM 0.632) is a different population, not block noise, so no layout touches it. **blocks #137** |
| [#138](https://github.com/sean7084/FinanceAnalysis/issues/138) | DQ gate: bulk-read the per-asset phase — [PR #165](https://github.com/sean7084/FinanceAnalysis/pull/165), [PR #169](https://github.com/sean7084/FinanceAnalysis/pull/169) (sizing), the timestamp-column removal, and in-process sub-timers. **4.4× win at 6 months** (149.0 → 34.1 s). Two-year penalty **+10.6 s** (105.05 → 115.67 s), ~12 s of which was one prefetched column no consumer read. Byte-identical everywhere. **The residual IS in the reads** — `per_asset_prefetch` 77.2 / 86.6 s against `per_asset_loop_body` 39.1 / 40.7 s on two adjacent cold passes; the replay that showed bulk reads 6.85 s *cheaper* measured SELECT shapes with no loop, no writer and no link contention around them | gating prefetch off above a session count is what the numbers support, but #165 deleted the per-asset path, so that needs restoring and re-proving, not a flag. Caveat for anyone re-measuring: unchanged phases swing up to 10× between sessions — `universe_and_audit_writes` was 7.4 s in the A/B pair and 77.8–83.5 s here |
| [#139](https://github.com/sean7084/FinanceAnalysis/issues/139) | Backtest engine: candidate indicator IO — **fixed in [PR #170](https://github.com/sean7084/FinanceAnalysis/pull/170)** (stacked on #167). Run 1468 is **58 sessions** (not 28), 1,805.8 s = 31.1 s/day; a cold candidate day was 20.72 s / **5,490 queries** (2,994 of them `analytics_technicalindicator`). One `ArraySubquery` per read signature now replaces the per-asset reads: **5,490 → 3,001 queries/day**, adjacent cold pairs **-4.21 / -4.63 / -0.69 s**, projected 1,806 → ~1,626 s. Equivalence proven by payload hash (`067fd96138d90882` unchanged; `4ca3472d2df0f4ec` off-vs-on same day) plus **2,495 ordered-id comparisons, 0 mismatches** | the ~99 ms/query the plan inherited was DQ *server-side aggregate* cost, not link latency — these read at ~1.7 ms, which caps any query-count fix. The other ~3,000 queries/day (OHLCV recent-rows, factors, calendar staleness) are untouched and are now the majority; run 1468 also made **0 trades over 58 sessions**, which is #136's question, not an IO one |
| [#171](https://github.com/sean7084/FinanceAnalysis/issues/171) | `MacroSnapshot` coverage holes found while costing #154: `fxcm_usdollar` NULL on **12 of 202 months (5.9%)**, every yield on 4–5, `cny_usd` on none. Two different shapes, so two attributions are needed — the yield set is the same size across tenors (calendar/fetch-window), `fxcm_usdollar` is 2.4× worse and is the only two-code fallback column | name the months and their cause; then either backfill or declare NULL expected in `help_text` with a DQ check that can fail. Blocks #154 item 2: "shift to the previous month" is undefined on a gapped series |
| [#189](https://github.com/sean7084/FinanceAnalysis/issues/189) | #136 evidence run (PR-7): execute the pre-registered 9-cell grid and record the verdict | rev2 digest `7cb8179bc078`; REJECT-not-select primary criterion; no candidate arm measured yet |
| [#281](https://github.com/sean7084/FinanceAnalysis/issues/281) | Macro lag-0 alignment: rows keyed to the data month — A1–A7 shipped (#282/#285/#286/#287/#289/#290), the 2026 normalisation executed (203 → 204 rows, 2026-07 added, gate `{}` from 2026-04-01), runbook and record in #291 | remaining: the non-manufacturing column's **name** should be made precise — `pmi020100` is the vendor's 非制造业PMI:商务活动 (the value is correct; `pmi030000` is the composite output index) |
| [#283](https://github.com/sean7084/FinanceAnalysis/issues/283) | Walk-forward ledger rows carry an empty `verdict` field — 60 rows under digest `cabcf49a3c67`, the verdict lives only in the comparison report | backfill from the pre-registered rule and make the runner write it; a test that an incomplete cell gets no verdict |

#138 and #139 look like the same trap — per-asset fetches, one round trip at a time — but they
are not the same size of problem, and the shared number that made them look alike turned out to
be wrong. The named-cursor problem was already removed by the `db_scans` rewrite, so the
expectation was query *count* — and on a short window that is what it was: the per-asset phase
measured **149.0 s of 165 s (90%)**, and the bulk read took it to **34.1 s** with every detail
CSV byte-identical. At two years the same change was *slower*, which is how the real term got
found: two terms, not one. **Per-row materialisation cost** — one prefetched column no consumer
read, worth ~12 s — and, once that was gone, **the bulk read's own I/O**: in-process sub-timers put
prefetch at 77.2–86.6 s against a 39–41 s loop body, where an isolated SELECT replay had said the
bulk reads were 6.85 s cheaper. The replay measured queries; the phase measures interleaving. #139's candidate day costs 3.8 ms per query, so batching there buys ~1.5–3×, not 4.4×;
treating the ~99 ms link profile as general was the error. An earlier full-range profile had
attributed **47.8%** to per-asset scans and **44.6%** to the universe/audit writes; both
readings are true of their own window, and neither licenses quoting a full-range speedup before
measuring one (the warning is in `db_scans.py:71`). #138 is a release gate, where the failure
mode is a silent miss rather than a slow run — which is why its acceptance was output equality
at every window, not a timing.

## M2 — model quality

| Issue | One line | Gate |
|---|---|---|
| [#137](https://github.com/sean7084/FinanceAnalysis/issues/137) | ETF ML rematch + RULE-default re-arbitration under the new instrument | `blocked`, by #136 |
| [#144](https://github.com/sean7084/FinanceAnalysis/issues/144) | Stock 7d: purged-holdout t-stat and provenance shipped (#292), and the feature audit is published (`docs/reports/stock/feature-audit-2026-12.md`): seven features are 99.91% missing in the v3 matrix and zero-gain in the serving fleet — dead, not merely unhelpful; `yield_curve` is gain #1 on every horizon | owner rulings before any retrain: keep or drop `yield_curve` (v3 removed it on a rationale #273 falsified), the non-manufacturing column's **name** (the second-ranked feature reads `pmi020100` = 非制造业PMI:商务活动; value correct), and fix-or-drop the seven dead columns under a new pre-registration |
| [#145](https://github.com/sean7084/FinanceAnalysis/issues/145) | Provenance fields on artifacts and backtest runs | two windows distinguishable from their rows alone |
| [#147](https://github.com/sean7084/FinanceAnalysis/issues/147) | Per-date candidate snapshots across the full cross-section | closes the zero-trade reference blind spot |
| [#148](https://github.com/sean7084/FinanceAnalysis/issues/148) | Prediction audit: predictions vs realised returns by horizon | stored predictions only, no re-training |
| [#198](https://github.com/sean7084/FinanceAnalysis/issues/198) | As-of ST layer: built and enabled; three acceptance gaps remain (ST-enabled-but-empty fail-closed; a named "ST never a model feature" test; `reconcile_st_history --explain`) | the gaps are listed in the 2026-12-06 issue comment; the two-variant sensitivity was exempted under the issue's "all diffs explained" branch |

The purged holdout (#144) exists, **has been run** (fleet `lgb-*-2026-11-09`: 30d rank_ic 0.0559 / t 3.96, 7d t 1.97, 3d t 0.36), and reaches the artifact metrics; what is missing is surfacing `holdout_start`/`purge_sessions` on `ModelVersion.metrics` and `models.md`, plus the 36-feature audit. #137 must not run before #136's grid run (#189) records its verdict — a rematch on the current layout re-measures the harness, not the strategy.

## M3 — hygiene and micro-tasks

| Issue | One line |
|---|---|
| [#154](https://github.com/sean7084/FinanceAnalysis/issues/154) | Macro semantics: `fxcm_usdollar` name, publication-date alignment, where northbound flow belongs |
| [#160](https://github.com/sean7084/FinanceAnalysis/issues/160) | Operator model-version selection — and which surface absorbs it |
| [#265](https://github.com/sean7084/FinanceAnalysis/issues/265) | STOCH/ADX `param_key` embeds computed outputs: ~1,000 aborted transactions per burst, 2,994 polluted rows. Writers fixed in #267, bounded repair command in #268, gate replay key in #269; running the repair and restarting the worker/watcher are operator-gated |
| [#257](https://github.com/sean7084/FinanceAnalysis/issues/257) | catchup: register non-RS signal events as a repairable series — priority 82, detector class A, exclude `HIGH_RS_SCORE` so the two series cannot mask each other | spec, constraints and test impact are in the issue body |

## From the backfill page (PR-4) — filed 2026-12-06

Two follow-ups from the `/backfill` work. Neither is a code-only change that can
land without a decision or a measurement of its own; filed as issues now that the
reasoning is stable.

| Item | Why it matters | What it needs |
|---|---|---|
| [#293](https://github.com/sean7084/FinanceAnalysis/issues/293) — `CREATE INDEX CONCURRENTLY` on `markets_ohlcv(date)` | `GET /catchup/runs/gaps/` (and the freshness report's OHLCV probe) aggregates a 60-session window by `date`, and the only index is the `(asset, date)` uniqueness pair — the `date`-leading scan is why the survey carries a 60 s cache and the freshness report a 900 s one | A measured `EXPLAIN (ANALYZE, BUFFERS)` before/after on the real table. That is the bar `apps/analytics/migrations/0017_remove_hot_index.py` set when it dropped the 13 GB hot index, and the 2026-11-19 storage campaign is the cautionary tale: its registered arms returned ~1.0x because they executed code the change never touched. `CONCURRENTLY` so the nightly write path is not blocked, and the index's insert cost is part of the measurement |
| [#294](https://github.com/sean7084/FinanceAnalysis/issues/294) — API authentication for the catch-up trigger | `POST /api/v1/catchup/runs/trigger/` is unauthenticated like the rest of the API. The server-side clamp (200 calls / 900 s), the 409 while a pass runs and the 6/hour throttle bound the damage, but an anonymous caller can still spend up to six runs × the per-run call budget of TuShare quota per hour | A project-wide authentication decision, not a one-route patch. Once one exists, the trigger is the first route that has to require it |

## Owner decisions — deployment hygiene

#150 needs a runtime decision before it closes with a PR.

| Issue | The mismatch | What has to be chosen |
|---|---|---|
| [#150](https://github.com/sean7084/FinanceAnalysis/issues/150) | `torch==2.12.0` resolves from the default index with **no** `--index-url` / `--extra-index-url` / `--find-links` anywhere, and the hashed closure proves that wheel is the CUDA flavour: `cuda-toolkit[…]`, fifteen `nvidia-*` packages, `triton==3.7.0` — while nothing documents which runtime has a driver, and the inference backend string is now `cuda` (hard rename from `windows_gpu`, no alias) | name the GPU-bearing runtimes (this host, the NAS, CI, any Windows worker), then either support GPU inference and pin the CUDA deps by intent, or drop the `cuda` backend and stop shipping ~GB of CUDA wheels that CI downloads to run GPU-less tests |

#150 keeps the `blocked` label until the runtime question is answered.
## Dated checkpoints

| Issue | One line |
|---|---|
| [#200](https://github.com/sean7084/FinanceAnalysis/issues/200) | UNI-V2A checkpoint 2027-07-01: verify the STAR 500k threshold before board unlock — no work before the date |

## Blocked on a data source

These are **not schedulable code work**. Each re-opens only on a purchasing decision or on a
declared re-baseline that invalidates existing readings.

| Issue | Evidence | Re-opens on |
|---|---|---|
| [#157](https://github.com/sean7084/FinanceAnalysis/issues/157) index valuation | 12.1% pool coverage (`index_dailybasic`: 6 broad indices); the earlier valuation probe terminated the family at 2.01% of mapped indices | a source covering thematic indices (CSIndex direct, Wind), re-measured against the 70% floor |
| [#158](https://github.com/sean7084/FinanceAnalysis/issues/158) P30 constituent breadth | 53.2% of eligible rows vs the 70% floor; `idx_share_above_ma60` is 0.83-correlated with `ma60_ratio`; `idx_mom_consistency` ICIR 0.13 | monthly weights back to 2016, or a declared post-2020 window — which invalidates every reading since P18 |
| [#159](https://github.com/sean7084/FinanceAnalysis/issues/159) news / sentiment | deleted with the sentiment decommission: the feature was non-zero on 151 of 181,130 rows; `sentiment_score` held one distinct value across 2,043,000 rows; retraining without it *improved* 30d `rank_ic` | a provider/entitlement decision, treated as a new subsystem with its own pre-registered criterion |

---

## Deferred ideas

Unprioritised, unvalidated, and with no commitment attached. Kept here rather than filed as issues
because none is actionable as written; the reasoning that made it a deferral is in
[`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md) §D and §F.

- **Market rules**: limit-up / limit-down regimes (10% / 20% / ST; main board vs ChiNext vs STAR vs BSE) are not modelled, and limit-up days are not marked.
- **Features**: promote the stored macro series (`fxcm_usdollar`, `cny_usd`, `cpi_yoy`, `ppi_yoy`) into features; decide whether `technical_score` should read the stored analytics (MACD, ADX, OBV, SMA/EMA, RS score) instead of the reversal scorer, and say so where a reader will look.
- **Architecture**: replace the heuristic in the ensemble with a tuned multi-factor linear model; replace LSTM with a Transformer / TFT; add a 14-day horizon.
- **Pipeline**: backfill as a validation-only step, off the model-rebuild path.
- **Execution**: entry price at the close is not achievable (intraday minute data would model real cost); the Tuesday/Thursday entry weekday is unjustified as far as anyone has measured; position sizing from binary `suggested` to half-Kelly or a `trade_score` tier map.
- **Product**: sector/theme rotation context; CSRC/NDRC policy text analysis; personal holdings (cost basis + size) for portfolio-specific suggestions.
- **Quality bar** the model work aims at, against the 3.2 baseline:

  | Metric | Baseline | Target |
  | --- | --- | --- |
  | Out-of-sample return | +10.66% | > 20% (approach or beat benchmark) |
  | Out-of-sample Sharpe | 0.81 | > 1.0 |
  | Out-of-sample win rate | 50.56% | > 55% |
  | In/out-of-sample alpha gap | ~44% | < 20% |

- **Re-runs awaiting an instrument**: the `no_flow` feature-set panel batch, the dedup-off rerun of rows 354 and 356–361, and the Kelly floor sweep — all three gated on #136, with their evidence in §C and §D of the archive.

---

## Archive

[`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md) — resolved narratives, measurement evidence, and
no-action decisions, copied verbatim from the pre-restructure file (commit `c225c0d`). Sections:
**A** resolved-general, **B** resolved-correctness, **C** research programme P18–P37, **D** ETF
measurement results and decisions, **E** data-correctness forensics, **F** no-action decisions,
**G** the retired/stale log (what was deleted rather than archived, and why).

Convention: when an issue closes, its record goes to `CHANGELOG.md`; a research finding that is not
a fix goes to `BACKLOG_ARCHIVE.md`; this file loses the row. Prose does not come back here.
