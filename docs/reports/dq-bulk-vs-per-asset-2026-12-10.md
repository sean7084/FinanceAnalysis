# DQ per-asset phase: bulk vs per-asset prefetch re-measured (2026-12-10)

Question (#138): the bulk prefetch wins 4.4× at six months but was measured *slower*
at two years (+10.6 s, `per_asset_scans` 105.05 vs 115.67 s in the isolated A/B). The
issue's judgement was that the residual is the bulk read's own I/O, and that any
session-count gating needs a proven per-asset path restored first, not a flag. This
round re-measured the six registered cells on today's database, plus an interleaved
A,B,B,A pair at two years, before deciding whether to restore the per-asset path.

Pre-registered decision rule (written before the numbers): **only if per-asset beats
bulk at the long window in two independent measurements** does gating get implemented;
otherwise a no-action report and stop.

## Cells

`per_asset_scans` seconds (wall clock in parentheses), `--effective-universe-only`:
6m = 2026-05-01..2026-11-06, 1y = 2025-11-06..2026-11-06, 2y = 2024-11-06..2026-11-06.

| window | bulk cold | bulk hot | per-asset first | per-asset second |
| :--- | ---: | ---: | ---: | ---: |
| 6 months | 122.70 (132.3) | 11.52 (20.2) | 12.79 (21.7)¹ | 11.72 (19.8) |
| 1 year | 85.36 (114.8) | 21.15 (32.1) | 21.04 (31.9)¹ | 21.26 (32.1) |
| 2 years | 134.82 (154.4) | 43.76 (60.3) | 43.52 (59.6)¹ | 42.38 (58.5) |

¹ the sequential matrix can only make the first cell of a window genuinely cold — the
per-asset "cold" cell ran after both bulk cells and the OS/page cache was already warm.
Only the bulk arms have a true cold reading; the per-asset arms are warm measurements.

Interleaved A,B,B,A at two years (the same day, alternating execution):

| run | mode | `per_asset_scans` | wall |
| :--- | :--- | ---: | ---: |
| 1 | bulk | 42.54 | 58.39 |
| 2 | per-asset | 43.75 | 59.95 |
| 3 | per-asset | 43.64 | 59.44 |
| 4 | bulk | 42.81 | 58.45 |

## Verdict

**No gating; no per-asset restore.** The pre-registered condition — per-asset stably
faster at the long window in two independent measurements — is not met: the interleaved
pairs put per-asset consistently ~1.5–2% *slower* than bulk (43.75/43.64 vs
42.54/42.81), and every warm-state cell across all three windows is a tie within noise
(6m 11.72 vs 11.52; 1y 21.26 vs 21.15; 2y 42.4–43.5 vs 43.8). The earlier isolated
A/B's per-asset advantage (105.05 vs 115.67 s) did not reproduce under today's
conditions, and those numbers were themselves taken in a session whose unchanged phases
swung up to 10× — the caveat this file's predecessor recorded.

Instrument sanity: today's `bulk_2y_cold` = 134.82 s reproduces the 134.5 s recorded in
the #165 comment block almost exactly, so the bulk arm is measuring the same thing it
measured then.

## What this does and does not say

- It does **not** say the bulk read is cheap: cold reads are 122–135 s of the per-asset
  phase at every window, and that remains #138's open cost.
- It does say the fix of record is **not** "restore the per-asset path above N
  sessions": on this database, warm or interleaved, per-asset is at best equal. The
  bulk-side I/O and the cold-cache cost stand as the open item; nothing in this round
  changes the production path.
- The per-asset implementation used for measurement lives only in the worktree (an
  env-gated switch) and is deliberately not committed.

## Provenance

Twelve matrix cells + one interleaved four-cell pair, all through
`manage.py validate_data_quality --effective-universe-only` on 2026-12-09/10. Raw
logs: `/tmp/s7_run_*.log`, `/tmp/s7_abba.log` on the host (scratch, not committed).
