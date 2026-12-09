# Candidate-day batching measured on a real replay (2026-12-09)

Scope: the remaining per-asset reads inside one backtest candidate day, after PR #170's
`ArraySubquery` indicator prime. Measurement window `2026-10-08 .. 2026-10-28` with the
matrix's default `holding_period_days=20`: only the first session satisfies the exit-date
resolution, so each of the 18 matrix runs (2 variants × 3 horizons × 3 policies) executes
exactly one candidate day and the query bill is that day's, multiplied by 18. Every
measurement ran through `run_core_backtest_matrix --execute-inline` inside
`run_in_rolled_back_transaction`; every run asserted `BacktestRun` row count unchanged.

## Baseline (unmodified main, same day, same process)

| measure | cold run | warm run |
| :--- | ---: | ---: |
| wall clock | 468.2 s | 472.4 s |
| queries | 147,984 | 147,984 |
| SQL seconds | 241.0 | 241.1 |
| prefetch hits / fallbacks | 81,644 / 71,286 | same |

Top per-signature counts (whole 18-run replay):

| count | SQL s | read |
| ---: | ---: | :--- |
| 72,466 | 131.6 | `analytics_technicalindicator` full-row SELECT (unprimed decision indicators) |
| 22,458 | 24.2 | `markets_asset` full-row SELECT (`_asset_trading_context`) |
| 14,270 | 18.6 | `factors_factorscore` full-row (latest FactorScore per asset) |
| 14,270 | 14.5 | `markets_ohlcv` full-row (`latest_ohlcv` latest-bar) |
| 14,270 | 15.0 | `markets_ohlcv` high/low 60 (odds recent rows) |
| 7,135 | 7.5 | `markets_ohlcv` date/close/volume 25 (`_get_recent_ohlcv_rows`) |
| 1,180 | 21.2 | indicator prime ArraySubqueries (the existing 18-date prime) |

Heuristic source on the same window: 98.9 s / 37,910 queries (cold), 95.9 s (warm).

## After, class by class

Equivalence oracle: inside the rollback, the full `StockCandidateCrossSection` rows and
`BacktestTrade` rows of the **18 runs of this window** are serialised per row, sorted by
content and hashed (sha256). The first oracle version included every historical run and
ordered rows by SQL only; two runs of identical code produced different digests, so it
was replaced before any verdict was read (ties in the SQL ordering, not code, were
hashing). Baseline digest `01aa8268acd2…`; every accepted class reproduced it.

| class | queries | SQL s | wall clock | fallback | digest |
| :--- | ---: | ---: | ---: | ---: | :--- |
| A: 9 decision indicator signatures primed at the candidate date | 84,196 (−43%) | 159.4 | 341.1 s (−28%) | 7,135 | `01aa8268…` equal |
| A+B+C/D combined | **55,836 (−62%)** | 134.4 | **298.6 s (−37%)** | 7,135 | `01aa8268…` equal |

Phase sub-timers (`run.report['lightgbm_runtime']`, summed over 18 runs):

| phase | baseline | A | A+B+C/D |
| :--- | ---: | ---: | ---: |
| `asset_loop_seconds` | 244.3 | 98.5 | **62.7** |
| `feature_extraction_seconds` | 169.3 | 71.9 | **47.8** |
| `prediction_map_build_seconds` | — | 241.8 | 208.7 |

Classes:

- **A** — `LIGHTGBM_DECISION_INDICATOR_SIGNATURES` (BBANDS/20, SMA/60, SMA/50,
  RETURN_3D/5D/10D, RELATIVE_VOLUME_5D/20D, REALIZED_VOLATILITY_5D) primed at the
  candidate date only. The 18-date expansion was measured at 22.5 → 71.8 s in an earlier
  round (comment in `tasks.py`), so this primed one date instead; the fallback count
  fell 71,286 → 7,135, i.e. the whole unprimed decision set.
- **B** — odds `recent_rows` (high/low 60) primed for the whole eligible list in two
  ArraySubqueries; installed under the odds reader's own cache key.
- **C** — `_get_recent_ohlcv_rows(limit=25)` primed in one query per column
  (date/close/volume), zipped under the cache keyed reader.
- **D** — the extractor's `FactorScore...order_by('-date').first()` became
  `_latest_factor_score`, cache-keyed and primed with one ArraySubquery of pks plus one
  hydration query.

Residual: 7,135 fallbacks remain (≈396 per run), not attributed in this round — the
candidate reads outside the nine signatures (lag-window reads served from the existing
18-date prime still miss for assets whose history is shorter than the lag, and a few
paths read indicators this listing does not cover). The oracle proves this residue does
not change any output.

## Equivalence and tests

- Candidate list + trade payload digest identical at every accepted class (A alone, and
  A+B+C/D): 120 cross-section rows, 336 trade rows, same digest `01aa8268acd2…`.
- New module `apps/backtest/tests_decision_prefetch.py` (7 tests): each primed class is
  compared to the exact single-asset read it replaces (odds high/low, recent rows,
  latest FactorScore incl. the None case, the nine decision reads served with
  `fallback == 0`), the nine-signature set is pinned, and source-wiring pins make the
  call sites themselves fail when a prime is dropped.
- Mutations, each confirmed red then restored byte-identically (`sha256 a7d908d1…`):
  dropping the extractor prime call (wiring test), reversing the lows array (odds
  equivalence), slicing the recent-row window to 1 (extractor equivalence).

## Caveats

- One window, one day per run, 18 runs. Query counts and digests are deterministic;
  the wall-clock pair is cold-vs-warm of the same window, single sample each. The
  unchanged-phase swing recorded for #138 (up to 10× between sessions) applies to any
  wall-clock read of a different window.
- The A run and the A+B+C/D run are separate executions on the same day; each is
  compared against the same-day baseline digest, not against each other's wall clock.
