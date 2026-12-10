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

**2026-12-10 — S7 no-action on #138, S6 shipped on #139.** The DQ per-asset phase was re-measured (6 cells + interleaved A,B,B,A at 2y): per-asset is a tie warm and ~1.5–2% slower interleaved, so the pre-registered gating criterion fails and the production path is unchanged (`docs/reports/dq-bulk-vs-per-asset-2026-12-10.md`). The candidate-day decision reads shipped in PR #325: queries −62% (147,987 → 55,836 over an 18-run replay window), wall clock −37%, payload digest identical (`docs/reports/stock/candidate-day-batching-2026-12-09.md`).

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

- **M1 — measurement power** (Phase D): #138, #139
- **M2 — model quality** (Phase E): #137
- **M3 — hygiene and micro-tasks**: #160
- **Owner decisions** — deployment hygiene, not diffs: #150
- **Blocked on a data source** (not schedulable): #157–#159

Seven PRs came out of executing the milestones: [#163](https://github.com/sean7084/FinanceAnalysis/pull/163) (#143 schema faults now raise, mutation-checked), [#164](https://github.com/sean7084/FinanceAnalysis/pull/164) (#151 lazy-import rationale), [#165](https://github.com/sean7084/FinanceAnalysis/pull/165) (#138 per-asset bulk read — equivalence proven, timing claim narrowed), [#169](https://github.com/sean7084/FinanceAnalysis/pull/169) (chunk size becomes a setting, stacked on #165), [#166](https://github.com/sean7084/FinanceAnalysis/pull/166) (#155 entitlement-flag eviction), [#167](https://github.com/sean7084/FinanceAnalysis/pull/167) (#152 engine decision rules), [#168](https://github.com/sean7084/FinanceAnalysis/pull/168) (#153 orphaned i18n keys, closed). Three issues were found to describe work already shipped and were corrected rather than implemented — #142 (watchdog built, wired, observed), #156 (unit already in `help_text`), #161 (temp fixture already in place, then closed). A roadmap that schedules finished work is the defect this restructure exists to remove; it took executing the milestones to find three more instances of it.

---

## M1 — measurement power

| Issue | One line | Gate |
|---|---|---|
| [#138](https://github.com/sean7084/FinanceAnalysis/issues/138) | DQ gate: bulk-read the per-asset phase — [PR #165](https://github.com/sean7084/FinanceAnalysis/pull/165), [PR #169](https://github.com/sean7084/FinanceAnalysis/pull/169) (sizing), the timestamp-column removal, and in-process sub-timers. **4.4× win at 6 months** (149.0 → 34.1 s). Two-year penalty **+10.6 s** (105.05 → 115.67 s), ~12 s of which was one prefetched column no consumer read. Byte-identical everywhere. **The residual IS in the reads** — `per_asset_prefetch` 77.2 / 86.6 s against `per_asset_loop_body` 39.1 / 40.7 s on two adjacent cold passes; the replay that showed bulk reads 6.85 s *cheaper* measured SELECT shapes with no loop, no writer and no link contention around them | **Closed by measurement 2026-12-10**: per-asset is not stably faster anywhere measured — warm-state ties at 6m/1y/2y and an interleaved A,B,B,A pair puts it ~1.5–2% slower (43.75/43.64 vs 42.54/42.81 s) — so no gating was implemented and the per-asset path stays deleted. What remains open is the cold bulk read itself: 122–135 s of the per-asset phase at every window. `bulk_2y_cold` = 134.82 s reproduces the recorded 134.5 s. Report: `docs/reports/dq-bulk-vs-per-asset-2026-12-10.md`. Caveat for anyone re-measuring: sequential cells can only make the first cell per window cold, and unchanged phases swing up to 10× between sessions |
| [#139](https://github.com/sean7084/FinanceAnalysis/issues/139) | Backtest engine: candidate indicator IO — **fixed in [PR #170](https://github.com/sean7084/FinanceAnalysis/pull/170)** (stacked on #167). Run 1468 is **58 sessions** (not 28), 1,805.8 s = 31.1 s/day; a cold candidate day was 20.72 s / **5,490 queries** (2,994 of them `analytics_technicalindicator`). One `ArraySubquery` per read signature now replaces the per-asset reads: **5,490 → 3,001 queries/day**, adjacent cold pairs **-4.21 / -4.63 / -0.69 s**, projected 1,806 → ~1,626 s. Equivalence proven by payload hash (`067fd96138d90882` unchanged; `4ca3472d2df0f4ec` off-vs-on same day) plus **2,495 ordered-id comparisons, 0 mismatches** | the ~99 ms/query the plan inherited was DQ *server-side aggregate* cost, not link latency — these read at ~1.7 ms, which caps any query-count fix. the other ~3,000 queries/day (OHLCV recent-rows, factors, calendar staleness) are now addressed too: [PR #325](https://github.com/sean7084/FinanceAnalysis/pull/325) primes the decision-side reads (9 indicator signatures at the candidate date, the odds high/low window, the recent OHLCV window, the latest FactorScore) — on an 18-run replay window (one candidate day each) **147,987 → 55,836 queries (−62%)**, wall −37%, `asset_loop` 244 → 63 s, content-sorted payload digest identical; residual 7,135 fallbacks (≈396/run) unattributed, oracle shows no output change (`docs/reports/stock/candidate-day-batching-2026-12-09.md`). Run 1468 also made **0 trades over 58 sessions**, which was the instrument's question (adjudicated in the rev3 grid), not an IO one |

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
| [#137](https://github.com/sean7084/FinanceAnalysis/issues/137) | ETF ML rematch + RULE-default re-arbitration under the new instrument | the rev3 grid adjudicated **REJECT** (no arm clears; `docs/reports/sensitivity/etf-grid-rev3-verdict-2026-12-08.md`), and the power analysis (`docs/reports/sensitivity/etf-power-analysis-2026-12-09.md`) shows the rematch is not reachable as a promise inside the available panel (needed n up to ×51 the current sessions, and the longest LSTM panel starts at 2020 where the measured effect is 3.2× smaller) — the issue is re-scoped on GitHub; what it needs now is a new instrument, not another run |
| — (owner decision) | **Stock v4 retrain activation**: the same-window v4 run improves every horizon on its own holdout but is **not comparable** to the serving fleet (holdout shifted by ~one horizon; ST-era universe changes samples −12%); the three next designs are in `docs/reports/stock/retrain-v4-adjudication-2026-12-08.md` | choose a same-day registered A/B, a forward experiment with rollback, or no switch |
| — (known gap) | **Candidate cross-section coverage**: the two remaining candidate paths (LSTM inline, BOTTOM_CANDIDATE) do not write the per-day cross-section yet, so their rejected candidates stay untraceable | extend the writer when a run actually uses those paths |

The purged holdout exists and **has been run** (fleet `lgb-*-2026-11-09`: 30d rank_ic 0.0559 / t 3.96, 7d t 1.97, 3d t 0.36), and reaches the artifact metrics; `holdout_start`/`purge_sessions` now surface on `ModelVersion.metrics` and the audit is published (`docs/reports/stock/feature-audit-2026-12.md`). The ETF instrument question is adjudicated and closed; the stock model comparison question is now the live one (see the two follow-up rows above).

## M3 — hygiene and micro-tasks

| Issue | One line |
|---|---|
| [#160](https://github.com/sean7084/FinanceAnalysis/issues/160) | Operator model-version selection — and which surface absorbs it |

## From the backfill page (PR-4) — filed 2026-12-06

One follow-up remains from the `/backfill` work (the date-leading OHLCV index was
measured and applied on 2026-12-08). It is not a code-only change that can land
without a decision of its own.

| Item | Why it matters | What it needs |
|---|---|---|
| [#294](https://github.com/sean7084/FinanceAnalysis/issues/294) — API authentication for the catch-up trigger | `POST /api/v1/catchup/runs/trigger/` is unauthenticated like the rest of the API. The server-side clamp (200 calls / 900 s), the 409 while a pass runs and the 6/hour throttle bound the damage, but an anonymous caller can still spend up to six runs × the per-run call budget of TuShare quota per hour | A project-wide authentication decision, not a one-route patch. Once one exists, the trigger is the first route that has to require it |

## Owner decisions — deployment hygiene

#150 needs a runtime decision before it closes with a PR.

| Issue | The mismatch | What has to be chosen |
|---|---|---|
| [#150](https://github.com/sean7084/FinanceAnalysis/issues/150) | `torch==2.12.0` resolves from the default index with **no** `--index-url` / `--extra-index-url` / `--find-links` anywhere, and the hashed closure proves that wheel is the CUDA flavour: `cuda-toolkit[…]`, fifteen `nvidia-*` packages, `triton==3.7.0` — while nothing documents which runtime has a driver, and the inference backend string is now `cuda` (hard rename from `windows_gpu`, no alias) | `docs/reference/ml-runtime.md` now records each runtime's accelerator state (the venv measures `torch.cuda.is_available() = True`, CUDA 13.0) and the existing recorded fallback between backend request and capability, with the three options spelled out; still open: the owner's "all devices have CUDA" answer must be reconciled with what CI and the NAS actually have before the refusal bullet can land — either pin the CUDA deps by intent or drop the `cuda` backend |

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
| [#157](https://github.com/sean7084/FinanceAnalysis/issues/157) index valuation | 12.1% pool coverage (`index_dailybasic`: 6 broad indices); the earlier valuation probe terminated the family at 2.01% of mapped indices. The 2026-12-09 source survey (`docs/reports/stock/index-valuation-source-survey-2026-12-09.md`) found no free source with comparable history: TuShare `index_dailybasic` covers ~9 broad indices (a product boundary), akshare-csindex carries ~20 sessions, funddb ~12 names; the two viable paths are a paid history source or a re-scoped family | a purchase decision or a re-scoped valuation family, re-measured against the 70% floor |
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

- **Re-runs awaiting a signal**: the `no_flow` feature-set panel batch, the dedup-off rerun of rows 354 and 356–361, and the Kelly floor sweep — all three gated on an arm clearing the pre-registered criteria first (the rev3 grid adjudicated REJECT; see `docs/reports/sensitivity/etf-grid-rev3-verdict-2026-12-08.md`), with their evidence in §C and §D of the archive.

---

## Archive

[`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md) — resolved narratives, measurement evidence, and
no-action decisions, copied verbatim from the pre-restructure file (commit `c225c0d`). Sections:
**A** resolved-general, **B** resolved-correctness, **C** research programme P18–P37, **D** ETF
measurement results and decisions, **E** data-correctness forensics, **F** no-action decisions,
**G** the retired/stale log (what was deleted rather than archived, and why).

Convention: when an issue closes, its record goes to `CHANGELOG.md`; a research finding that is not
a fix goes to `BACKLOG_ARCHIVE.md`; this file loses the row. Prose does not come back here.
