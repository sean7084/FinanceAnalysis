# PMI candidate measurement — 2026-12-07

Read-only. Nothing was written to the database and no schema change accompanies this report.

## Why

The feature audit (#144) found `pmi_non_manufacturing` to be the second-ranked feature on every
horizon. Its values come from `pmi020100`, which the vendor's field list (TuShare `cn_pmi`,
doc_id=325) defines as **非制造业PMI:商务活动**. The owner asked whether two other columns should
be added — `pmi020200` (非制造业PMI:新订单指数) and `pmi030000` (中国综合PMI:产出指数) — with the
rule: **measure before deciding; do not introduce this round.**

## Method (reproducible commands)

```
pro.cn_pmi(limit=5000)                         # 263 months, 2005-01..2026-11
BenchmarkIndexDaily(index_code='000905.SH')    # CSI500, serving official benchmark, 4,109 rows
```

- **Coverage / dispersion:** per column, non-null months, first/last month, mean, std, min, max.
- **Redundancy:** pairwise Pearson correlation across the four columns.
- **Coarse predictive screen:** `next_month_return(M) = close(last trading day of M+1) /
  close(last trading day of M) − 1`; Pearson and Spearman correlation of each PMI column with it
  over the overlapping months.

The screen is deliberately coarse: the trainer's actual label is a per-asset forward return
(`_label_records_for_training`), not an index next-month return. A near-zero linear correlation
here rules out an *obvious* linear monthly signal; it does not rule out nonlinear or
interaction-based value in the model.

## Results

Coverage and dispersion:

| Column | Meaning | Months | Window | Mean | Std | Min | Max |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `pmi010000` | 制造业PMI | 263 | 2005-01..2026-11 | 51.15 | 2.60 | 35.7 | 59.2 |
| `pmi020100` | 非制造业PMI:商务活动 | 239 | 2007-01..2026-11 | 54.12 | 3.54 | 29.6 | 62.2 |
| `pmi020200` | 非制造业PMI:新订单 | 239 | 2007-01..2026-11 | 50.53 | 4.10 | 26.5 | 58.7 |
| `pmi030000` | 中国综合PMI:产出 | 119 | 2017-01..2026-11 | 51.91 | 3.12 | 28.9 | 57.0 |

All four are non-constant with material dispersion (std 2.6–4.1) — none is degenerate.

Redundancy (pairwise Pearson):

| | 010000 | 020100 | 020200 | 030000 |
| :--- | :--- | :--- | :--- | :--- |
| **010000** | 1.000 | 0.743 | 0.716 | 0.901 |
| **020100** | 0.743 | 1.000 | 0.889 | 0.984 |
| **020200** | 0.716 | 0.889 | 1.000 | 0.942 |
| **030000** | 0.901 | 0.984 | 0.942 | 1.000 |

`pmi030000` is **0.984** correlated with the column already in the schema, and its history is the
shortest (119 months starting 2017).

Coarse predictive screen against the next month's CSI500 return:

| Column | n | Pearson | Spearman |
| :--- | :--- | :--- | :--- |
| `pmi010000` | 203 | −0.005 | −0.030 |
| `pmi020100` | 203 | −0.014 | −0.064 |
| `pmi020200` | 203 | −0.021 | −0.029 |
| `pmi030000` | 119 | 0.001 | −0.070 |

All four are indistinguishable from zero at this resolution (|ρ| ≤ 0.07).

## Recommendation (for the owner; not decided here)

- **Do not introduce `pmi030000`**: 0.984 redundancy with an existing column, the shortest history,
  and no linear next-month signal.
- **`pmi020200` is the only defensible candidate** if a third PMI family member is wanted: full
  2007-onward overlap and the lowest correlation with the incumbent (0.889) among the candidates —
  but the coarse screen gives it no standalone edge, so the case would have to rest on nonlinear /
  interaction value in the model, which requires the retrain comparison, not this measurement.
- **This round introduces nothing.** `TRAINING_BASE_FEATURES_V3` is unchanged by this report; the
  separately approved v4 pre-registration only reinstates `yield_curve`.

Caveat for whoever re-runs this: the index series used is `000905.SH` because it is the serving
official benchmark (4,109 rows); `000300.SH` is absent from `BenchmarkIndexDaily` on this host and
was not substituted.
