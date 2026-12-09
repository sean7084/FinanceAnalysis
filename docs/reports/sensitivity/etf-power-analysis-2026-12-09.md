# ETF rotation instrument — power analysis of the rev3 readings (#137 re-scope)

_Generated: 2026-12-09. Inputs: the six rev3 ledger rows and the machine report
`docs/reports/sensitivity/grid-2026-12-08/etf-icir-verdict-2026-12-08-rev3-2df8eb39e422.md`
(pre-registration digest `2df8eb39e422`). This report runs no new grid and changes no data._

## What is being asked

The rev3 grid adjudicated **REJECT** — no arm cleared the pre-registered primary criterion
(NW t ≥ 2.0 and mean daily IC > 0). #137's "veto rematch" half therefore completed with a
negative result. Before leaving that as a dead end, this analysis asks: **is the observed
effect, if real, resolvable at all within the data the instrument is allowed to use?**

## Inputs (paired differences vs the RULE baseline, same blocks and dates)

| arm @ start | n ICs | mean diff | NW t | implied SE |
| :--- | ---: | ---: | ---: | ---: |
| lgb-veto @2020-01-02 | 950 | +0.0151 | 0.2792 | ≈0.0541 |
| lgb-veto @2021-01-04 | 707 | +0.0455 | 0.7968 | ≈0.0571 |
| lstm-veto @2020-01-02 | 950 | +0.0258 | 0.4325 | ≈0.0597 |
| lstm-veto @2021-01-04 | 707 | +0.0837 | 1.7314 | ≈0.0483 |
| lgb-veto pooled (DL) | — | +0.0295 | 0.751 | 0.0393 |
| lstm-veto pooled (DL) | — | +0.0607 | **1.619** | 0.0375 |

SE is implied as |mean / t|; the pooled rows are quoted from the report. Every number here is
re-derivable from the machine report with the same arithmetic.

## Required sample for t ≥ 2.0 at the observed effect

At a fixed effect, t ∝ √n. Scaling each cell to the t ≥ 2.0 threshold:

| cell | n needed | have | multiple |
| :--- | ---: | ---: | ---: |
| lstm-veto @2021-01-04 | 943 | 707 | **×1.33** |
| lstm-veto @2020-01-02 | 20,315 | 950 | ×21.4 |
| lgb-veto @2021-01-04 | 4,454 | 707 | ×6.3 |
| lgb-veto @2020-01-02 | 48,748 | 950 | ×51.3 |

## Reachability against the instrument's limits

- The LSTM training panel is floored at `ETF_TRAINING_START = 2020-01-02`; the pre-registered
  panel end is 2023-12-31 (2024-01-01 opened the released holdout into the tuning pool — using
  it for OOS evidence would void the claim). The **longest single LSTM-capable panel is
  ≈970 sessions**, so 943 is *arithmetically* inside the window — by a margin of ~3%.
- But the two starts **measure different effects**: the 2021 start's +0.0837/day is 3.2× the
  2020 start's +0.0258/day on the same instrument. The "1.33× shortfall" is closed only by
  stretching the 2021 panel back toward 2020 — i.e. by changing what is measured, and the same
  wider panel already told us the effect is small there.
- Stacking more overlapping starts inside the same calendar does not add independent
  observations (the daily ICs are the same dates), and DL pooling across two starts already
  yields t = 1.62 < 2.0.

**Conclusion: not reachable as a promise.** The only layout that could hit n≈943 on paper
(single 2020-start panel, effect held at 0.084/day) is contradicted by that panel's own
reading (0.026/day). No layout inside [2020-01-02, 2023-12-29] can be pre-registered with a
defensible expectation of clearing t ≥ 2.0 on this instrument.

## Recommendation for #137

- **Item 1 (veto rematch)** — completed by rev3 (digest `2df8eb39e422`): REJECT. No promotion.
- **Item 3 (LSTM rolling folds)** — measurable since 2026-10-25; measured in the grid; close.
- **Item 2 (re-arbitrate RULE defaults on the post-contract window)** — still open and
  independent of the veto result; keep.
- **Item 4 (Kelly floor sweep)** — gated on an arm that clears the instrument; none does. Keep
  open but mark blocked-on-new-arm (dormant), not blocked-on-#136.

Re-opening the rematch would require a genuinely different arm (features/labels/structure) or
new data, each with its own pre-registration — not a re-run of this grid.
