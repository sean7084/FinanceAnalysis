# Pre-registration — ETF rotation ICIR verdict (`#136`), revision 3

**Write-once.** This file is hashed (`evidence.preregistration_digest`, sha256[:12]) into every
ledger row it governs and into the report filename. Editing it after a measurement voids it;
a changed criterion or grid requires a NEW file, not an edit to this one.

Registered: 2026-12-08, revision 3. **Supersedes revision 2's grid declaration**
(`etf-icir-verdict-2026-11-18-rev2.md`, digest `7cb8179bc078`), which is **left untouched** and
continues to govern its own historical rows. Revision 2's criteria, frozen constants and
statistic are carried over **unchanged**; only the panel starts and the number of blocks change,
for the reason below. No cell has been measured under this revision yet.

## Why there is a revision 3

Revision 2 declared 9 cells = {rule, lgb-veto, lstm-veto} × {2016-01-29, 2017-01-03, 2018-01-02}.
On 2026-12-07 the grid was executed for the first time and **the LSTM arm cannot run under those
starts**:

- The LSTM trainer resolves its training window through `train_lstm._resolve_window`, which floors
  the start at `ETF_TRAINING_START = 2020-01-02` (`apps/core/date_contract.py`). Feature snapshots
  themselves exist from 2016-01-29, so this is a training-panel policy, not a data gap.
- With a 2016–2018 panel start, the **first 1–3 of the 6 combinatorial folds validate entirely
  before 2020-01-02**. `_train_fold` therefore returns `empty fold date range after purge` and the
  engine refuses to build the cell.
- The failure surfaced as `fold 0: could not train a LSTM model on its training dates (ok).` —
  the trainer's capture mode returned `status='ok'` while a fold had no predictor, hiding the
  reason. A companion fix landed with this registration: capture-mode runs now return
  `incomplete_folds` naming each skipped fold, its reason, and the `ETF_TRAINING_START` floor.

Also disclosed: **revision 2 never produced its 9-cell grid.** The only rev2 report on disk is
`etf-icir-verdict-2026-11-18-rev2-7cb8179bc078.md`, containing the single baseline cell
`rule@2016-01-29`. No candidate arm (lgb-veto, lstm-veto) has ever been measured under rev2.
The two cells that did run on 2026-12-07 (`rule@2016-01-29`, `lgb-veto@2016-01-29`) are ledger
rows under rev2's digest and are **not** reused or compared here.

## Grid — every cell that may run (unchanged dimensions except where stated)

```
rule@2020-01-02
rule@2021-01-04
lgb-veto@2020-01-02
lgb-veto@2021-01-04
lstm-veto@2020-01-02
lstm-veto@2021-01-04
```

Baseline arm: `rule`. A "win" means beating RULE on the **same** panel start. Arms are unchanged
from revision 2: `rule` (the engine's own ranking exposed as a scorer, selection untouched),
`lgb-veto` (LightGBM hybrid veto, embargo 5), `lstm-veto` (LSTM hybrid veto, embargo 20).

| constant | value | reason |
|---|---|---|
| panel starts | **2020-01-02, 2021-01-04** | both at or after the LSTM training floor |
| panel end | **2023-12-31** (last session 2023-12-29) | unchanged; 2024-01-01 opens the released holdout and is **not** touched |
| blocks | **3** (one held out per split) | see the thin-block arithmetic below |
| frequency | BIWEEKLY | frozen by `measure_etf_rotation_sensitivity.py`, not adjustable here |
| max_positions / momentum_lookback | 3 / 120 | frozen by the command |
| absolute_momentum_filter / weighting | off / equal | frozen by the command |

**Thin-block arithmetic (why 3 blocks, and why the 2022 start is excluded).** The engine warns
when a block holds fewer than `WALK_FORWARD_MIN_FOLD_REBALANCES = 20` rebalances; such a block's
reading is not independent evidence. BIWEEKLY yields ≈26 rebalances/year:

| candidate | panel length | total rebalances | 3 blocks | 6 blocks |
|---|---|---|---|---|
| start 2020-01-02 | ≈4.0 y | ≈104 | **≈35 ✓** | ≈17 ✗ |
| start 2021-01-04 | ≈3.0 y | ≈78 | **≈26 ✓** | ≈13 ✗ |
| start 2022-01-04 | ≈2.0 y | ≈52 | ≈17 ✗ | ≈9 ✗ |

Six blocks would push every block below the guardrail; the 2022 start is below it even at three
blocks. Both are therefore **pre-declared as excluded before any measurement**, not after seeing
results. The cost of three blocks is a coarser secondary Sharpe gate (a mean of three disjoint
block Sharpes); the primary criterion is unaffected — it is computed from the daily per-date IC
series (≈970 and ≈730 date observations for the two starts, far above `MIN_OBSERVATIONS = 40`).

## Criteria (identical to revisions 1 and 2, verbatim)

**Primary — REJECT, not select.** An arm avoids rejection on a panel start only if
`NW t >= 2.0` **AND** `mean daily IC > 0`. Failing to clear this selects nothing; it only
declines to reject. No arm is promoted by this grid.

**Secondary — Sharpe gate.** Net-of-fee Sharpe point estimate > 0 **AND** its 95% confidence
lower bound > 0 (`point − 1.96·SE > 0`). The point estimate is the **mean of the disjoint block
Sharpes**, and its SE is `sqrt(Σ se²)/k` where each block's `se` comes from **session-level
equity returns** (Lo 2002 IID part, inflated by the same Bartlett-weighted autocorrelation sum).
It is deliberately **not** the block median. The session-level sampling unit was confirmed by the
owner on 2026-11-18 and is unchanged.

**Paired differences.** Arm-minus-baseline IC differences on shared dates within the same blocks.
`walk_forward.combinatorial_purged_folds` guarantees `panel_tail_days` overrides the tail without
changing the purge, so arms land on the same blocks. Dropped (unshared) dates are reported, never
silently discarded.

**Pooling across starts.** DerSimonian-Laird random effects, reporting `tau2` and `I2` alongside
the pooled mean. **Frozen caveat:** when `tau2` dominates, pooling cannot manufacture independence;
a large `I2` means the starts measure different things and the pooled number describes that
heterogeneity rather than sharpening one common effect.

## Frozen constants (identical to revisions 1 and 2)

| constant | value | reason |
|---|---|---|
| `NW_LAG` | 20 | label horizon is `ETF_LABEL_HORIZON_DAYS = 20` ⇒ MA(19) overlap |
| `T_MIN` | 2.0 | primary threshold, per panel start |
| `SHARPE_CI_Z` | 1.96 | two-sided 95% normal quantile |
| `MIN_OBSERVATIONS` | 40 | below this no t-statistic is reported |
| `MIN_DISPERSION` | 1e-10 | numerically degenerate dispersion yields no statistic, not a fake one |

**Autocorrelation decision (frozen, not selectable at run time):** Newey-West with a Bartlett
kernel at lag 20; the uncorrected-t alternative (raising the threshold by √20) stays rejected for
the reasons recorded in revision 2.

## Pre-contract declaration

2020-01-02 and 2021-01-04 both precede `ETF_BACKTEST_START = 2021-01-13`. Every cell is
**research-only pre-contract history**, run with `allow_pre_contract_history=True` by the
measurement command, and **must not be reported alongside production metrics**.

## What would void this registration

Changing any frozen constant, adding or removing a grid cell, changing the panel end, changing
the block count, selecting the autocorrelation treatment after seeing results — any of these
requires a new write-once file. **Mixing rev3 readings with rev2 readings is a voided comparison,
not a voided registration:** different starts mean different blocks, different purges relative to
the starts, and different panels; the two revisions' numbers are never compared directly.
