<!--
  GENERATED FILE - DO NOT EDIT BY HAND.
  Regenerate: python manage.py export_documentation_facts
  Source of truth: the prediction registry tables plus models/*/metadata.json on disk.
-->

# Model Registry and Artifacts

_Generated: 2026-12-09T09:39:37Z_

Read this sheet before trusting any accuracy or feature count quoted in prose. `LightGBMModelArtifact` is the authority for per-horizon LightGBM deployment; `ModelVersion` is a higher-level registry that does **not** keep one simultaneously active row per horizon. The rationale for that split, and the version-tag naming convention, are explained in `TECHNICAL_GUIDE.md`; the promote/rollback procedure is in `docs/how-to/retrain.md`.

## Active LightGBM artifacts

| Horizon | Version | Status | Trained at | Window | Samples | Accuracy | Eval mode | Rank IC | IC t-stat | ICIR | Holdout start | Features | Pruning rule | Missing-value strategy | Present in store? |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 3 | `lgb-3d-2026-11-09` | READY | 2026-11-10 16:41:40 | 2016-06-01 → 2026-11-09 | 1,120,907 | 0.476363 | purged_holdout | 0.004109 | 0.363843 | 0.023011 | 2025-10-23 | 36 | none | native_nan | yes |
| 7 | `lgb-7d-2026-11-09` | READY | 2026-11-10 16:42:24 | 2016-06-01 → 2026-11-09 | 1,117,898 | 0.405512 | purged_holdout | 0.023425 | 1.967951 | 0.124464 | 2025-10-21 | 36 | none | native_nan | yes |
| 30 | `lgb-30d-2026-11-09` | READY | 2026-11-10 16:43:04 | 2016-06-01 → 2026-11-09 | 1,097,810 | 0.388973 | purged_holdout | 0.055947 | 3.960024 | 0.250454 | 2025-09-18 | 36 | none | native_nan | yes |

**Reading the IC t-stat.** A |t| below 2 is not distinguishable from zero at that threshold; it is **not** evidence of an inverted signal. Active fleet: 3d t=0.364 (not distinguishable from zero); 7d t=1.968 (borderline, not distinguishable from zero); 30d t=3.960 (clears).


Registry totals: **263** `LightGBMModelArtifact` rows, **3** active.


## ModelVersion registry

| ID | Type | Version | Active | Status | Trained at | Accuracy | Eval mode | Rank IC | IC t | Holdout start | Artifact path |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 126 | ENSEMBLE | `ensemble-2026-11-09` | ACTIVE | READY | 2026-11-10 16:43:05 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 110 | ETF_ENSEMBLE | `etf-ensemble-2026-11-06-adj-fix` | ACTIVE | READY | 2026-11-06 03:54:37 | &mdash; | &mdash; |  |  | &mdash; | &mdash; |
| 111 | ETF_LIGHTGBM | `etf-lgb-20d-lambdarank-2026-10-08` | ACTIVE | READY | 2026-11-06 09:43:09 | &mdash; | &mdash; | 0.048864 |  | &mdash; | models/etf_rotation/lightgbm/etf-lgb-20d-lambdarank-2026-10-08 |
| 109 | ETF_LSTM | `etf-lstm-2026-09-29-adj-fix` | ACTIVE | READY | 2026-11-06 03:54:37 | &mdash; | &mdash; | 0.031768 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2026-09-29-adj-fix |
| 125 | LIGHTGBM | `lgb-30d-2026-11-09` | ACTIVE | READY | 2026-11-10 16:43:04 | 0.388973 | purged_holdout | 0.055947 | 3.960024 | 2025-09-18 | models/lightgbm/30d_lgb-30d-2026-11-09 |
| 124 | LIGHTGBM | `lgb-7d-2026-11-09` | ACTIVE | READY | 2026-11-10 16:42:24 | 0.405512 | purged_holdout | 0.023425 | 1.967951 | 2025-10-21 | models/lightgbm/7d_lgb-7d-2026-11-09 |
| 123 | LIGHTGBM | `lgb-3d-2026-11-09` | ACTIVE | READY | 2026-11-10 16:41:41 | 0.476363 | purged_holdout | 0.004109 | 0.363843 | 2025-10-23 | models/lightgbm/3d_lgb-3d-2026-11-09 |
| 107 | LSTM | `lstm-2026-11-03-adj-fix` | ACTIVE | READY | 2026-11-05 17:50:18 | 0.452167 | &mdash; |  |  | &mdash; | models/lstm/lstm-2026-11-03-adj-fix |
| 119 | ENSEMBLE | `ensemble-2026-11-08` |  | READY | 2026-11-09 14:43:43 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 113 | ENSEMBLE | `ensemble-2026-11-05` |  | READY | 2026-11-06 11:14:06 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 106 | ENSEMBLE | `ensemble-2026-11-03` |  | READY | 2026-11-05 17:50:19 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 58 | ENSEMBLE | `ensemble-2020-01-01` |  | ARCHIVED | 2026-09-25 12:17:32 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 53 | ENSEMBLE | `ensemble-2026-09-21` |  | ARCHIVED | 2026-09-22 06:30:02 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 42 | ENSEMBLE | `ensemble-2026-05-23` |  | ARCHIVED | 2026-05-24 05:17:21 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 33 | ENSEMBLE | `ensemble-2026-05-16` |  | ARCHIVED | 2026-05-16 04:00:00 | 0.5 | &mdash; |  |  | &mdash; | models/ensemble/2026-05-16.bin |
| 30 | ENSEMBLE | `ensemble-2026-05-09` |  | ARCHIVED | 2026-05-09 09:08:44 | 0.5 | &mdash; |  |  | &mdash; | models/ensemble/2026-05-09.bin |
| 27 | ENSEMBLE | `ensemble-2026-05-02` |  | ARCHIVED | 2026-05-02 04:00:00 | 0.5 | &mdash; |  |  | &mdash; | models/ensemble/2026-05-02.bin |
| 18 | ENSEMBLE | `ensemble-2026-04-25` |  | ARCHIVED | 2026-04-25 04:00:00 | 0.5 | &mdash; |  |  | &mdash; | models/ensemble/2026-04-25.bin |
| 14 | ENSEMBLE | `ensemble-2024-12-31` |  | ARCHIVED | 2026-05-23 16:41:47 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 9 | ENSEMBLE | `ensemble-2026-04-18` |  | ARCHIVED | 2026-04-18 04:00:00 | 0.5 | &mdash; |  |  | &mdash; | models/ensemble/2026-04-18.bin |
| 1 | ENSEMBLE | `ensemble-2026-04-15` |  | ARCHIVED | 2026-04-15 01:45:38 | &mdash; | &mdash; |  |  | &mdash; | models/ensemble/latest.json |
| 65 | ETF_ENSEMBLE | `etf-ensemble-2026-10-20-oos23` |  | ARCHIVED | 2026-10-20 18:35:45 | &mdash; | &mdash; |  |  | &mdash; | &mdash; |
| 62 | ETF_ENSEMBLE | `etf-ensemble-2026-10-20` |  | ARCHIVED | 2026-10-20 18:22:16 | &mdash; | &mdash; |  |  | &mdash; | &mdash; |
| 108 | ETF_LIGHTGBM | `etf-lgb-20d-lambdarank-2026-09-29-adj-fix` |  | READY | 2026-11-06 03:51:41 | &mdash; | &mdash; | 0.068073 |  | &mdash; | models/etf_rotation/lightgbm/etf-lgb-20d-lambdarank-2026-09-29-adj-fix |
| 101 | ETF_LIGHTGBM | `etf-lgb-20d-lambdarank-2026-09-17-post-release` |  | ARCHIVED | 2026-10-25 06:58:26 | &mdash; | &mdash; | 0.064848 |  | &mdash; | models/etf_rotation/lightgbm/etf-lgb-20d-lambdarank-2026-09-17-post-release |
| 63 | ETF_LIGHTGBM | `etf-lgb-20d-lambdarank-2023-11-30-oos23` |  | ARCHIVED | 2026-10-20 18:33:58 | &mdash; | &mdash; | 0.030671 |  | &mdash; | models/etf_rotation/lightgbm/etf-lgb-20d-lambdarank-2023-11-30-oos23 |
| 60 | ETF_LIGHTGBM | `etf-lgb-20d-lambdarank-2026-09-14` |  | ARCHIVED | 2026-10-20 18:07:01 | &mdash; | &mdash; | 0.064903 |  | &mdash; | models/etf_rotation/lightgbm/etf-lgb-20d-lambdarank-2026-09-14 |
| 102 | ETF_LSTM | `etf-lstm-2026-09-17-post-release` |  | ARCHIVED | 2026-10-25 07:03:14 | &mdash; | &mdash; | 0.031836 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2026-09-17-post-release |
| 100 | ETF_LSTM | `etf-lstm-2023-12-29-oos-lstm-v2` |  | ARCHIVED | 2026-10-22 20:48:05 | &mdash; | &mdash; | 0.065 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-oos-lstm-v2 |
| 99 | ETF_LSTM | `etf-lstm-2023-12-29-t-4da7ba13` |  | ARCHIVED | 2026-10-22 20:40:56 | &mdash; | &mdash; | 0.05743 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-4da7ba13 |
| 98 | ETF_LSTM | `etf-lstm-2023-12-29-t-3764f738` |  | ARCHIVED | 2026-10-22 20:39:21 | &mdash; | &mdash; | 0.036337 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-3764f738 |
| 97 | ETF_LSTM | `etf-lstm-2023-12-29-t-894273e9` |  | ARCHIVED | 2026-10-22 20:37:26 | &mdash; | &mdash; | 0.049905 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-894273e9 |
| 96 | ETF_LSTM | `etf-lstm-2023-12-29-t-d0086700` |  | ARCHIVED | 2026-10-22 20:36:01 | &mdash; | &mdash; | 0.04327 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-d0086700 |
| 95 | ETF_LSTM | `etf-lstm-2023-12-29-t-3ddb961e` |  | ARCHIVED | 2026-10-22 20:34:35 | &mdash; | &mdash; | 0.057368 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-3ddb961e |
| 94 | ETF_LSTM | `etf-lstm-2023-12-29-t-3b39a23e` |  | ARCHIVED | 2026-10-22 20:32:58 | &mdash; | &mdash; | 0.03906 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-3b39a23e |
| 93 | ETF_LSTM | `etf-lstm-2023-12-29-t-43a584d6` |  | ARCHIVED | 2026-10-22 20:31:22 | &mdash; | &mdash; | 0.049201 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-43a584d6 |
| 92 | ETF_LSTM | `etf-lstm-2023-12-29-t-2fd85c66` |  | ARCHIVED | 2026-10-22 20:29:55 | &mdash; | &mdash; | 0.041094 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-2fd85c66 |
| 91 | ETF_LSTM | `etf-lstm-2023-12-29-t-cb1ae1d7` |  | ARCHIVED | 2026-10-22 20:28:29 | &mdash; | &mdash; | 0.040283 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-cb1ae1d7 |
| 90 | ETF_LSTM | `etf-lstm-2023-12-29-t-ea816a41` |  | ARCHIVED | 2026-10-22 20:26:58 | &mdash; | &mdash; | 0.061064 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-ea816a41 |
| 89 | ETF_LSTM | `etf-lstm-2023-12-29-t-9ac4dfba` |  | ARCHIVED | 2026-10-22 20:25:27 | &mdash; | &mdash; | 0.055814 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-9ac4dfba |
| 88 | ETF_LSTM | `etf-lstm-2023-12-29-t-15bc3f78` |  | ARCHIVED | 2026-10-22 20:24:06 | &mdash; | &mdash; | 0.02501 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-15bc3f78 |
| 87 | ETF_LSTM | `etf-lstm-2023-12-29-t-48a3a44f` |  | ARCHIVED | 2026-10-22 20:22:46 | &mdash; | &mdash; | 0.042758 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-48a3a44f |
| 86 | ETF_LSTM | `etf-lstm-2023-12-29-t-d4c0f43f` |  | ARCHIVED | 2026-10-22 20:21:15 | &mdash; | &mdash; | 0.053959 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-d4c0f43f |
| 85 | ETF_LSTM | `etf-lstm-2023-12-29-t-526e79aa` |  | ARCHIVED | 2026-10-22 20:19:32 | &mdash; | &mdash; | 0.055105 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-526e79aa |
| 84 | ETF_LSTM | `etf-lstm-2023-12-29-t-465b242a` |  | ARCHIVED | 2026-10-22 20:18:11 | &mdash; | &mdash; | 0.02505 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-465b242a |
| 83 | ETF_LSTM | `etf-lstm-2023-12-29-t-9a8eee8c` |  | ARCHIVED | 2026-10-22 20:16:50 | &mdash; | &mdash; | 0.055208 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-9a8eee8c |
| 82 | ETF_LSTM | `etf-lstm-2023-12-29-t-9d712399` |  | ARCHIVED | 2026-10-22 20:15:15 | &mdash; | &mdash; | 0.062597 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-9d712399 |
| 81 | ETF_LSTM | `etf-lstm-2023-12-29-t-c6514865` |  | ARCHIVED | 2026-10-22 20:13:44 | &mdash; | &mdash; | 0.046198 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-c6514865 |
| 80 | ETF_LSTM | `etf-lstm-2023-12-29-t-6ef67633` |  | ARCHIVED | 2026-10-22 20:12:17 | &mdash; | &mdash; | 0.042039 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-6ef67633 |
| 79 | ETF_LSTM | `etf-lstm-2023-12-29-t-9fa1140b` |  | ARCHIVED | 2026-10-22 20:10:51 | &mdash; | &mdash; | 0.050705 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-9fa1140b |
| 78 | ETF_LSTM | `etf-lstm-2023-12-29-t-ac65802d` |  | ARCHIVED | 2026-10-22 20:09:16 | &mdash; | &mdash; | 0.060482 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-ac65802d |
| 77 | ETF_LSTM | `etf-lstm-2023-12-29-t-3ca96e66` |  | ARCHIVED | 2026-10-22 20:07:39 | &mdash; | &mdash; | 0.047765 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-3ca96e66 |
| 76 | ETF_LSTM | `etf-lstm-2023-12-29-t-84dc6607` |  | ARCHIVED | 2026-10-22 20:06:13 | &mdash; | &mdash; | 0.042429 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-84dc6607 |
| 75 | ETF_LSTM | `etf-lstm-2023-12-29-t-d9d06d3d` |  | ARCHIVED | 2026-10-22 20:04:48 | &mdash; | &mdash; | 0.023127 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-d9d06d3d |
| 74 | ETF_LSTM | `etf-lstm-2023-12-29-t-27c2548a` |  | ARCHIVED | 2026-10-22 20:03:13 | &mdash; | &mdash; | 0.038938 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-27c2548a |
| 73 | ETF_LSTM | `etf-lstm-2023-12-29-t-ca3d925e` |  | ARCHIVED | 2026-10-22 20:01:28 | &mdash; | &mdash; | 0.049383 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-ca3d925e |
| 72 | ETF_LSTM | `etf-lstm-2023-12-29-t-95ab0141` |  | ARCHIVED | 2026-10-22 20:00:02 | &mdash; | &mdash; | 0.050736 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-95ab0141 |
| 71 | ETF_LSTM | `etf-lstm-2023-12-29-t-3cd95031` |  | ARCHIVED | 2026-10-22 19:58:39 | &mdash; | &mdash; | 0.026403 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-3cd95031 |
| 70 | ETF_LSTM | `etf-lstm-2023-12-29-t-1becb8db` |  | ARCHIVED | 2026-10-22 19:56:52 | &mdash; | &mdash; | 0.065 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-1becb8db |
| 69 | ETF_LSTM | `etf-lstm-2023-12-29-t-625c11fd` |  | ARCHIVED | 2026-10-22 19:55:09 | &mdash; | &mdash; | 0.047294 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-625c11fd |
| 68 | ETF_LSTM | `etf-lstm-2023-12-29-t-cf1276f1` |  | ARCHIVED | 2026-10-22 19:53:46 | &mdash; | &mdash; | 0.050366 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-cf1276f1 |
| 67 | ETF_LSTM | `etf-lstm-2023-12-29-t-50cbd9f4` |  | ARCHIVED | 2026-10-22 19:50:27 | &mdash; | &mdash; | 0.040032 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-50cbd9f4 |
| 66 | ETF_LSTM | `etf-lstm-2023-12-29-t-fd4deb21` |  | ARCHIVED | 2026-10-22 19:49:39 | &mdash; | &mdash; | 0.028158 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-12-29-t-fd4deb21 |
| 64 | ETF_LSTM | `etf-lstm-2023-11-30-oos23` |  | ARCHIVED | 2026-10-20 18:35:40 | &mdash; | &mdash; | 0.038336 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2023-11-30-oos23 |
| 61 | ETF_LSTM | `etf-lstm-2026-09-14` |  | ARCHIVED | 2026-10-20 18:13:05 | &mdash; | &mdash; | 0.031707 |  | &mdash; | models/etf_rotation/lstm/etf-lstm-2026-09-14 |
| 135 | LIGHTGBM | `lgb-30d-2026-11-09-ab-legacy` |  | READY | 2026-12-09 09:30:20 | 0.451861 | purged_holdout | 0.063344 | 4.709418 | 2025-10-29 | models/lightgbm/30d_lgb-30d-2026-11-09-ab-legacy |
| 134 | LIGHTGBM | `lgb-7d-2026-11-09-ab-legacy` |  | READY | 2026-12-09 09:29:44 | 0.439248 | purged_holdout | 0.053844 | 5.259443 | 2025-10-29 | models/lightgbm/7d_lgb-7d-2026-11-09-ab-legacy |
| 133 | LIGHTGBM | `lgb-3d-2026-11-09-ab-legacy` |  | READY | 2026-12-09 09:29:07 | 0.510528 | purged_holdout | 0.03196 | 3.089359 | 2025-10-29 | models/lightgbm/3d_lgb-3d-2026-11-09-ab-legacy |
| 132 | LIGHTGBM | `lgb-30d-2026-11-09-ab-v4` |  | READY | 2026-12-09 09:20:22 | 0.450025 | purged_holdout | 0.0619 | 4.576199 | 2025-10-29 | models/lightgbm/30d_lgb-30d-2026-11-09-ab-v4 |
| 131 | LIGHTGBM | `lgb-7d-2026-11-09-ab-v4` |  | READY | 2026-12-09 09:19:44 | 0.441652 | purged_holdout | 0.047561 | 4.569572 | 2025-10-29 | models/lightgbm/7d_lgb-7d-2026-11-09-ab-v4 |
| 130 | LIGHTGBM | `lgb-3d-2026-11-09-ab-v4` |  | READY | 2026-12-09 09:19:06 | 0.509042 | purged_holdout | 0.034304 | 3.320109 | 2025-10-29 | models/lightgbm/3d_lgb-3d-2026-11-09-ab-v4 |
| 129 | LIGHTGBM | `lgb-30d-2026-11-09-v4-deadcol` |  | READY | 2026-12-07 20:27:36 | 0.453515 | purged_holdout | 0.064195 | 4.831965 | 2025-10-28 | models/lightgbm/30d_lgb-30d-2026-11-09-v4-deadcol |
| 128 | LIGHTGBM | `lgb-7d-2026-11-09-v4-deadcol` |  | READY | 2026-12-07 20:27:00 | 0.441652 | purged_holdout | 0.047562 | 4.569627 | 2025-10-29 | models/lightgbm/7d_lgb-7d-2026-11-09-v4-deadcol |
| 127 | LIGHTGBM | `lgb-3d-2026-11-09-v4-deadcol` |  | READY | 2026-12-07 20:26:22 | 0.509042 | purged_holdout | 0.034304 | 3.320124 | 2025-10-29 | models/lightgbm/3d_lgb-3d-2026-11-09-v4-deadcol |
| 122 | LIGHTGBM | `lgb-30d-2026-11-08-post-p49-holdout` |  | READY | 2026-11-09 14:43:43 | 0.389598 | purged_holdout | 0.049524 | 3.581332 | &mdash; | models/lightgbm/30d_lgb-30d-2026-11-08-post-p49-holdout |
| 121 | LIGHTGBM | `lgb-7d-2026-11-08-post-p49-holdout` |  | READY | 2026-11-09 14:42:58 | 0.403654 | purged_holdout | 0.015027 | 1.292664 | &mdash; | models/lightgbm/7d_lgb-7d-2026-11-08-post-p49-holdout |
| 120 | LIGHTGBM | `lgb-3d-2026-11-08-post-p49-holdout` |  | READY | 2026-11-09 14:42:18 | 0.478165 | purged_holdout | 0.008021 | 0.735145 | &mdash; | models/lightgbm/3d_lgb-3d-2026-11-08-post-p49-holdout |
| 118 | LIGHTGBM | `lgb-30d-2026-11-08-post-sentiment-holdout` |  | READY | 2026-11-09 11:36:13 | 0.389598 | purged_holdout | 0.049524 | 3.581332 | &mdash; | models/lightgbm/30d_lgb-30d-2026-11-08-post-sentiment-holdout |
| 117 | LIGHTGBM | `lgb-7d-2026-11-08-post-sentiment-holdout` |  | READY | 2026-11-09 11:35:37 | 0.403654 | purged_holdout | 0.015027 | 1.292664 | &mdash; | models/lightgbm/7d_lgb-7d-2026-11-08-post-sentiment-holdout |
| 116 | LIGHTGBM | `lgb-3d-2026-11-08-post-sentiment-holdout` |  | READY | 2026-11-09 11:35:00 | 0.478165 | purged_holdout | 0.008021 | 0.735145 | &mdash; | models/lightgbm/3d_lgb-3d-2026-11-08-post-sentiment-holdout |
| 115 | LIGHTGBM | `lgb-30d-2026-11-05` |  | ARCHIVED | 2026-11-06 11:14:05 | 0.57442 | &mdash; |  |  | &mdash; | models/lightgbm/30d_lgb-30d-2026-11-05 |
| 114 | LIGHTGBM | `lgb-7d-2026-11-05` |  | ARCHIVED | 2026-11-06 11:13:25 | 0.487352 | &mdash; |  |  | &mdash; | models/lightgbm/7d_lgb-7d-2026-11-05 |
| 112 | LIGHTGBM | `lgb-3d-2026-11-05` |  | ARCHIVED | 2026-11-06 11:06:40 | 0.549247 | &mdash; |  |  | &mdash; | models/lightgbm/3d_lgb-3d-2026-11-05 |
| 105 | LIGHTGBM | `lgb-30d-2026-11-03-adj-fix` |  | ARCHIVED | 2026-11-05 17:43:37 | 0.59844 | &mdash; |  |  | &mdash; | models/lightgbm/30d_lgb-30d-2026-11-03-adj-fix |
| 104 | LIGHTGBM | `lgb-7d-2026-11-03-adj-fix` |  | ARCHIVED | 2026-11-05 17:42:50 | 0.483502 | &mdash; |  |  | &mdash; | models/lightgbm/7d_lgb-7d-2026-11-03-adj-fix |
| 103 | LIGHTGBM | `lgb-3d-2026-11-03-adj-fix` |  | ARCHIVED | 2026-11-05 17:42:00 | 0.522605 | &mdash; |  |  | &mdash; | models/lightgbm/3d_lgb-3d-2026-11-03-adj-fix |
| 57 | LIGHTGBM | `lgb-30d-2020-01-01` |  | ARCHIVED | 2026-09-25 12:16:10 | 0.630868 | &mdash; |  |  | &mdash; | models/lightgbm/30d_lgb-30d-2020-01-01 |
| 56 | LIGHTGBM | `lgb-7d-2020-01-01` |  | ARCHIVED | 2026-09-25 12:15:43 | 0.501229 | &mdash; |  |  | &mdash; | models/lightgbm/7d_lgb-7d-2020-01-01 |
| 55 | LIGHTGBM | `lgb-3d-2020-01-01` |  | ARCHIVED | 2026-09-25 12:15:20 | 0.521064 | &mdash; |  |  | &mdash; | models/lightgbm/3d_lgb-3d-2020-01-01 |
| 52 | LIGHTGBM | `lgb-30d-2026-09-21` |  | ARCHIVED | 2026-09-22 06:28:49 | 0.563817 | &mdash; |  |  | &mdash; | models/lightgbm/30d_lgb-30d-2026-09-21 |
| 51 | LIGHTGBM | `lgb-7d-2026-09-21` |  | ARCHIVED | 2026-09-22 06:28:21 | 0.480272 | &mdash; |  |  | &mdash; | models/lightgbm/7d_lgb-7d-2026-09-21 |
| 50 | LIGHTGBM | `lgb-3d-2026-09-21` |  | ARCHIVED | 2026-09-22 06:27:51 | 0.54648 | &mdash; |  |  | &mdash; | models/lightgbm/3d_lgb-3d-2026-09-21 |
| 45 | LIGHTGBM | `lgb-30d-2024-12-31-stored-ti-v2` |  | ARCHIVED | 2026-05-23 16:39:18 | 0.577996 | &mdash; |  |  | &mdash; | C:\Users\sean_\Documents\FinanceAnalysis\models\lightgbm\30d_lgb-30d-2024-12-31-stored-ti-v2 |
| 44 | LIGHTGBM | `lgb-7d-2024-12-31-stored-ti-v2` |  | ARCHIVED | 2026-05-23 16:39:03 | 0.49292 | &mdash; |  |  | &mdash; | C:\Users\sean_\Documents\FinanceAnalysis\models\lightgbm\7d_lgb-7d-2024-12-31-stored-ti-v2 |
| 43 | LIGHTGBM | `lgb-3d-2024-12-31-stored-ti-v2` |  | ARCHIVED | 2026-05-23 16:38:49 | 0.566561 | &mdash; |  |  | &mdash; | C:\Users\sean_\Documents\FinanceAnalysis\models\lightgbm\3d_lgb-3d-2024-12-31-stored-ti-v2 |
| 40 | LIGHTGBM | `lgb-30d-2024-12-31-stored-ti-v1` |  | ARCHIVED | 2026-05-18 13:59:35 | 0.577996 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lightgbm/30d_lgb-30d-2024-12-31-stored-ti-v1 |
| 39 | LIGHTGBM | `lgb-7d-2024-12-31-stored-ti-v1` |  | ARCHIVED | 2026-05-18 13:59:19 | 0.49292 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lightgbm/7d_lgb-7d-2024-12-31-stored-ti-v1 |
| 38 | LIGHTGBM | `lgb-3d-2024-12-31-stored-ti-v1` |  | ARCHIVED | 2026-05-18 13:59:02 | 0.566561 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lightgbm/3d_lgb-3d-2024-12-31-stored-ti-v1 |
| 36 | LIGHTGBM | `lgb-30d-2024-12-31-sec5b-v1` |  | ARCHIVED | 2026-05-17 05:44:30 | 0.58009 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lightgbm/30d_lgb-30d-2024-12-31-sec5b-v1 |
| 35 | LIGHTGBM | `lgb-7d-2024-12-31-sec5b-v1` |  | ARCHIVED | 2026-05-17 05:44:13 | 0.498743 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lightgbm/7d_lgb-7d-2024-12-31-sec5b-v1 |
| 34 | LIGHTGBM | `lgb-3d-2024-12-31-sec5b-v1` |  | ARCHIVED | 2026-05-17 05:43:57 | 0.569895 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lightgbm/3d_lgb-3d-2024-12-31-sec5b-v1 |
| 31 | LIGHTGBM | `lightgbm-2026-05-16` |  | ARCHIVED | 2026-05-16 04:00:00 | 0.5 | &mdash; |  |  | &mdash; | models/lightgbm/2026-05-16.bin |
| 24 | LIGHTGBM | `lgb-30d-2024-12-31-core80-v1` |  | ARCHIVED | 2026-04-26 09:43:51 | 0.571041 | &mdash; |  |  | &mdash; | /app/models/lightgbm/30d_lgb-30d-2024-12-31-core80-v1 |
| 23 | LIGHTGBM | `lgb-7d-2024-12-31-core80-v1` |  | ARCHIVED | 2026-04-26 09:43:40 | 0.490223 | &mdash; |  |  | &mdash; | /app/models/lightgbm/7d_lgb-7d-2024-12-31-core80-v1 |
| 22 | LIGHTGBM | `lgb-3d-2024-12-31-core80-v1` |  | ARCHIVED | 2026-04-26 09:43:27 | 0.557191 | &mdash; |  |  | &mdash; | /app/models/lightgbm/3d_lgb-3d-2024-12-31-core80-v1 |
| 21 | LIGHTGBM | `lgb-30d-2024-12-31-regstrong-v1` |  | ARCHIVED | 2026-04-26 08:38:57 | 0.57023 | &mdash; |  |  | &mdash; | /app/models/lightgbm/30d_lgb-30d-2024-12-31-regstrong-v1 |
| 20 | LIGHTGBM | `lgb-7d-2024-12-31-regstrong-v1` |  | ARCHIVED | 2026-04-26 08:38:39 | 0.49182 | &mdash; |  |  | &mdash; | /app/models/lightgbm/7d_lgb-7d-2024-12-31-regstrong-v1 |
| 19 | LIGHTGBM | `lgb-3d-2024-12-31-regstrong-v1` |  | ARCHIVED | 2026-04-26 08:38:25 | 0.557241 | &mdash; |  |  | &mdash; | /app/models/lightgbm/3d_lgb-3d-2024-12-31-regstrong-v1 |
| 12 | LIGHTGBM | `lgb-30d-2024-12-31` |  | ARCHIVED | 2026-05-02 00:59:35 | 0.57203 | &mdash; |  |  | &mdash; | /app/models/lightgbm/30d_lgb-30d-2024-12-31 |
| 11 | LIGHTGBM | `lgb-7d-2024-12-31` |  | ARCHIVED | 2026-05-02 00:59:11 | 0.482195 | &mdash; |  |  | &mdash; | /app/models/lightgbm/7d_lgb-7d-2024-12-31 |
| 10 | LIGHTGBM | `lgb-3d-2024-12-31` |  | ARCHIVED | 2026-05-02 00:58:45 | 0.534723 | &mdash; |  |  | &mdash; | /app/models/lightgbm/3d_lgb-3d-2024-12-31 |
| 6 | LIGHTGBM | `lgb-30d-2026-04-15` |  | ARCHIVED | 2026-04-16 08:57:22 | 0.481488 | &mdash; |  |  | &mdash; | /app/models/lightgbm/30d_lgb-30d-2026-04-15 |
| 5 | LIGHTGBM | `lgb-7d-2026-04-15` |  | ARCHIVED | 2026-04-16 08:57:02 | 0.468084 | &mdash; |  |  | &mdash; | /app/models/lightgbm/7d_lgb-7d-2026-04-15 |
| 4 | LIGHTGBM | `lgb-3d-2026-04-15` |  | ARCHIVED | 2026-04-16 08:56:36 | 0.585669 | &mdash; |  |  | &mdash; | /app/models/lightgbm/3d_lgb-3d-2026-04-15 |
| 3 | LIGHTGBM | `lgb-7d-2026-04-11` |  | ARCHIVED | 2026-04-15 14:24:09 | 0.882889 | &mdash; |  |  | &mdash; | /app/models/lightgbm/7d_lgb-7d-2026-04-11 |
| 2 | LIGHTGBM | `lgb-3d-2026-04-11` |  | ARCHIVED | 2026-04-15 14:24:06 | 0.949667 | &mdash; |  |  | &mdash; | /app/models/lightgbm/3d_lgb-3d-2026-04-11 |
| 59 | LSTM | `lstm-2020-01-01` |  | ARCHIVED | 2026-09-25 12:17:32 | 0.447333 | &mdash; |  |  | &mdash; | models/lstm/lstm-2020-01-01 |
| 54 | LSTM | `lstm-2026-09-21` |  | ARCHIVED | 2026-09-22 06:30:02 | 0.476111 | &mdash; |  |  | &mdash; | models/lstm/lstm-2026-09-21 |
| 46 | LSTM | `lstm-2024-12-31-stored-ti-v2` |  | ARCHIVED | 2026-05-23 16:41:47 | 0.476722 | &mdash; |  |  | &mdash; | C:\Users\sean_\Documents\FinanceAnalysis\models\lstm\lstm-2024-12-31-stored-ti-v2 |
| 41 | LSTM | `lstm-2024-12-31-stored-ti-v1` |  | ARCHIVED | 2026-05-18 14:01:40 | 0.472 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lstm/lstm-2024-12-31-stored-ti-v1 |
| 37 | LSTM | `lstm-2024-12-31-sec5b-v1` |  | ARCHIVED | 2026-05-17 05:49:25 | 0.480556 | &mdash; |  |  | &mdash; | /home/chang-liu/Documents/FinanceAnalysis/models/lstm/lstm-2024-12-31-sec5b-v1 |
| 32 | LSTM | `lstm-2026-05-16` |  | ARCHIVED | 2026-05-16 04:00:00 | 0.5 | &mdash; |  |  | &mdash; | models/lstm/2026-05-16.bin |
| 15 | LSTM | `lstm-2024-12-31` |  | ARCHIVED | 2026-05-02 01:00:45 | 0.460611 | &mdash; |  |  | &mdash; | /app/models/lstm/lstm-2024-12-31 |

## Ensemble and diagnostics

| ID | Date | LightGBM weight | LSTM weight | Heuristic weight | Lookback (d) | basis: LightGBM acc | basis: LSTM acc | basis: heuristic acc |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 10 | 2026-11-09 | 0.3079 | 0.3287 | 0.3634 | 60 | 0.423616 | 0.452167 | 0.5 |
| 9 | 2026-11-08 | 0.3080 | 0.3286 | 0.3634 | 60 | 0.423806 | 0.452167 | 0.5 |
| 8 | 2026-11-05 | 0.3580 | 0.3049 | 0.3371 | 60 | 0.530886 | 0.452167 | 0.5 |
| 7 | 2026-11-03 | 0.3597 | 0.3041 | 0.3362 | 60 | 0.534849 | 0.452167 | 0.5 |
| 5 | 2026-09-21 | 0.3520 | 0.3161 | 0.3319 | 60 | 0.53019 | 0.476111 | 0.5 |

`FeatureImportanceSnapshot`: **1,842** rows, latest id `2554`.


## On-disk LightGBM artifacts

| Directory | Version | Horizon | Trained at | Window | Features | Pruning rule | Missing-value strategy |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `30d_lgb-30d-2020-01-01` | lgb-30d-2020-01-01 | 30 | 2026-09-25 12:16:09 | 2010-01-01 → 2020-01-01 | 39 | none | native_nan |
| `30d_lgb-30d-2024-12-31` | lgb-30d-2024-12-31 | 30 | 2026-05-02 00:59:35 | 2016-06-01 → 2024-12-31 | 39 | none | ABSENT |
| `30d_lgb-30d-2024-12-31-core80-v1` | lgb-30d-2024-12-31-core80-v1 | 30 | 2026-04-26 09:43:51 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | ABSENT |
| `30d_lgb-30d-2024-12-31-regstrong-v1` | lgb-30d-2024-12-31-regstrong-v1 | 30 | 2026-04-26 08:38:57 | 2016-06-01 → 2024-12-31 | 37 | &mdash; | ABSENT |
| `30d_lgb-30d-2024-12-31-sec5b-v1` | lgb-30d-2024-12-31-sec5b-v1 | 30 | 2026-05-17 05:44:30 | 2016-06-01 → 2024-12-31 | 39 | none | native_nan |
| `30d_lgb-30d-2024-12-31-stored-ti-v1` | lgb-30d-2024-12-31-stored-ti-v1 | 30 | 2026-05-18 13:59:35 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | native_nan |
| `30d_lgb-30d-2024-12-31-stored-ti-v2` | lgb-30d-2024-12-31-stored-ti-v2 | 30 | 2026-05-23 16:39:18 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | native_nan |
| `30d_lgb-30d-2026-04-15` |  | 30 | 2026-04-16 08:57:22 |  →  | 39 | &mdash; | ABSENT |
| `30d_lgb-30d-2026-05-23` | lgb-30d-2026-05-23 | 30 | 2026-05-24 05:17:21 | 2010-01-01 → 2026-05-23 | 39 | none | native_nan |
| `30d_lgb-30d-2026-09-21` | lgb-30d-2026-09-21 | 30 | 2026-09-22 06:28:49 | 2016-06-01 → 2026-09-21 | 39 | none | native_nan |
| `30d_lgb-30d-2026-11-03-adj-fix` | lgb-30d-2026-11-03-adj-fix | 30 | 2026-11-05 17:43:36 | 2010-01-01 → 2026-11-03 | 39 | none | native_nan |
| `30d_lgb-30d-2026-11-05` | lgb-30d-2026-11-05 | 30 | 2026-11-06 11:14:05 | 2016-06-01 → 2026-11-05 | 39 | none | native_nan |
| `30d_lgb-30d-2026-11-08-post-p49-holdout` | lgb-30d-2026-11-08-post-p49-holdout | 30 | 2026-11-09 14:43:42 | 2016-06-01 → 2026-11-08 | 39 | none | native_nan |
| `30d_lgb-30d-2026-11-08-post-sentiment-holdout` | lgb-30d-2026-11-08-post-sentiment-holdout | 30 | 2026-11-09 11:36:12 | 2016-06-01 → 2026-11-08 | 39 | none | native_nan |
| `30d_lgb-30d-2026-11-09` | lgb-30d-2026-11-09 | 30 | 2026-11-10 16:43:03 | 2016-06-01 → 2026-11-09 | 36 | none | native_nan |
| `30d_lgb-30d-2026-11-09-ab-legacy` | lgb-30d-2026-11-09-ab-legacy | 30 | 2026-12-09 09:30:20 | 2016-06-01 → 2026-11-09 | 36 | none | native_nan |
| `30d_lgb-30d-2026-11-09-ab-v4` | lgb-30d-2026-11-09-ab-v4 | 30 | 2026-12-09 09:20:21 | 2016-06-01 → 2026-11-09 | 34 | none | native_nan |
| `30d_lgb-30d-2026-11-09-v4-deadcol` | lgb-30d-2026-11-09-v4-deadcol | 30 | 2026-12-07 20:27:36 | 2016-06-01 → 2026-11-09 | 34 | none | native_nan |
| `30d_wf-board_only-2018-01-02-f0-h30` | wf-board_only-2018-01-02-f0-h30 | 30 | 2026-11-21 19:27:46 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2018-01-02-f1-h30` | wf-board_only-2018-01-02-f1-h30 | 30 | 2026-11-21 19:28:12 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2018-01-02-f2-h30` | wf-board_only-2018-01-02-f2-h30 | 30 | 2026-11-21 19:28:40 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2018-01-02-f3-h30` | wf-board_only-2018-01-02-f3-h30 | 30 | 2026-11-21 19:29:13 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2018-01-02-f4-h30` | wf-board_only-2018-01-02-f4-h30 | 30 | 2026-11-21 19:29:51 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2018-01-02-f5-h30` | wf-board_only-2018-01-02-f5-h30 | 30 | 2026-11-21 19:30:34 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2018-01-02-f6-h30` | wf-board_only-2018-01-02-f6-h30 | 30 | 2026-11-21 19:31:22 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2019-01-02-f0-h30` | wf-board_only-2019-01-02-f0-h30 | 30 | 2026-11-21 19:45:32 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2019-01-02-f1-h30` | wf-board_only-2019-01-02-f1-h30 | 30 | 2026-11-21 19:46:00 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2019-01-02-f2-h30` | wf-board_only-2019-01-02-f2-h30 | 30 | 2026-11-21 19:46:31 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2019-01-02-f3-h30` | wf-board_only-2019-01-02-f3-h30 | 30 | 2026-11-21 19:47:06 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2019-01-02-f4-h30` | wf-board_only-2019-01-02-f4-h30 | 30 | 2026-11-21 19:47:46 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2019-01-02-f5-h30` | wf-board_only-2019-01-02-f5-h30 | 30 | 2026-11-21 19:48:28 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2019-01-02-f6-h30` | wf-board_only-2019-01-02-f6-h30 | 30 | 2026-11-21 19:49:16 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2020-01-02-f0-h30` | wf-board_only-2020-01-02-f0-h30 | 30 | 2026-11-21 20:03:43 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2020-01-02-f1-h30` | wf-board_only-2020-01-02-f1-h30 | 30 | 2026-11-21 20:04:14 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2020-01-02-f2-h30` | wf-board_only-2020-01-02-f2-h30 | 30 | 2026-11-21 20:04:46 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2020-01-02-f3-h30` | wf-board_only-2020-01-02-f3-h30 | 30 | 2026-11-21 20:05:21 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2020-01-02-f4-h30` | wf-board_only-2020-01-02-f4-h30 | 30 | 2026-11-21 20:06:00 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2020-01-02-f5-h30` | wf-board_only-2020-01-02-f5-h30 | 30 | 2026-11-21 20:06:42 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2020-01-02-f6-h30` | wf-board_only-2020-01-02-f6-h30 | 30 | 2026-11-21 20:07:28 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2021-01-04-f0-h30` | wf-board_only-2021-01-04-f0-h30 | 30 | 2026-11-21 20:22:14 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2021-01-04-f1-h30` | wf-board_only-2021-01-04-f1-h30 | 30 | 2026-11-21 20:22:45 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2021-01-04-f2-h30` | wf-board_only-2021-01-04-f2-h30 | 30 | 2026-11-21 20:23:19 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2021-01-04-f3-h30` | wf-board_only-2021-01-04-f3-h30 | 30 | 2026-11-21 20:23:56 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2021-01-04-f4-h30` | wf-board_only-2021-01-04-f4-h30 | 30 | 2026-11-21 20:24:37 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2021-01-04-f5-h30` | wf-board_only-2021-01-04-f5-h30 | 30 | 2026-11-21 20:25:20 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2021-01-04-f6-h30` | wf-board_only-2021-01-04-f6-h30 | 30 | 2026-11-21 20:26:07 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2022-01-04-f0-h30` | wf-board_only-2022-01-04-f0-h30 | 30 | 2026-11-21 20:41:15 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2022-01-04-f1-h30` | wf-board_only-2022-01-04-f1-h30 | 30 | 2026-11-21 20:41:49 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2022-01-04-f2-h30` | wf-board_only-2022-01-04-f2-h30 | 30 | 2026-11-21 20:42:25 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2022-01-04-f3-h30` | wf-board_only-2022-01-04-f3-h30 | 30 | 2026-11-21 20:43:05 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2022-01-04-f4-h30` | wf-board_only-2022-01-04-f4-h30 | 30 | 2026-11-21 20:43:46 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2022-01-04-f5-h30` | wf-board_only-2022-01-04-f5-h30 | 30 | 2026-11-21 20:44:30 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_only-2022-01-04-f6-h30` | wf-board_only-2022-01-04-f6-h30 | 30 | 2026-11-21 20:45:17 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2018-01-02-f0-h30` | wf-board_st-2018-01-02-f0-h30 | 30 | 2026-11-21 20:58:49 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2018-01-02-f1-h30` | wf-board_st-2018-01-02-f1-h30 | 30 | 2026-11-21 20:59:13 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2018-01-02-f2-h30` | wf-board_st-2018-01-02-f2-h30 | 30 | 2026-11-21 20:59:42 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2018-01-02-f3-h30` | wf-board_st-2018-01-02-f3-h30 | 30 | 2026-11-21 21:00:16 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2018-01-02-f4-h30` | wf-board_st-2018-01-02-f4-h30 | 30 | 2026-11-21 21:00:53 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2018-01-02-f5-h30` | wf-board_st-2018-01-02-f5-h30 | 30 | 2026-11-21 21:01:35 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2018-01-02-f6-h30` | wf-board_st-2018-01-02-f6-h30 | 30 | 2026-11-21 21:02:22 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2019-01-02-f0-h30` | wf-board_st-2019-01-02-f0-h30 | 30 | 2026-11-21 21:16:12 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2019-01-02-f1-h30` | wf-board_st-2019-01-02-f1-h30 | 30 | 2026-11-21 21:16:40 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2019-01-02-f2-h30` | wf-board_st-2019-01-02-f2-h30 | 30 | 2026-11-21 21:17:10 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2019-01-02-f3-h30` | wf-board_st-2019-01-02-f3-h30 | 30 | 2026-11-21 21:17:43 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2019-01-02-f4-h30` | wf-board_st-2019-01-02-f4-h30 | 30 | 2026-11-21 21:18:20 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2019-01-02-f5-h30` | wf-board_st-2019-01-02-f5-h30 | 30 | 2026-11-21 21:19:02 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2019-01-02-f6-h30` | wf-board_st-2019-01-02-f6-h30 | 30 | 2026-11-21 21:19:49 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2020-01-02-f0-h30` | wf-board_st-2020-01-02-f0-h30 | 30 | 2026-11-21 21:34:08 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2020-01-02-f1-h30` | wf-board_st-2020-01-02-f1-h30 | 30 | 2026-11-21 21:34:37 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2020-01-02-f2-h30` | wf-board_st-2020-01-02-f2-h30 | 30 | 2026-11-21 21:35:09 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2020-01-02-f3-h30` | wf-board_st-2020-01-02-f3-h30 | 30 | 2026-11-21 21:35:44 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2020-01-02-f4-h30` | wf-board_st-2020-01-02-f4-h30 | 30 | 2026-11-21 21:36:25 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2020-01-02-f5-h30` | wf-board_st-2020-01-02-f5-h30 | 30 | 2026-11-21 21:37:08 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2020-01-02-f6-h30` | wf-board_st-2020-01-02-f6-h30 | 30 | 2026-11-21 21:37:56 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2021-01-04-f0-h30` | wf-board_st-2021-01-04-f0-h30 | 30 | 2026-11-21 21:52:33 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2021-01-04-f1-h30` | wf-board_st-2021-01-04-f1-h30 | 30 | 2026-11-21 21:53:06 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2021-01-04-f2-h30` | wf-board_st-2021-01-04-f2-h30 | 30 | 2026-11-21 21:53:40 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2021-01-04-f3-h30` | wf-board_st-2021-01-04-f3-h30 | 30 | 2026-11-21 21:54:18 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2021-01-04-f4-h30` | wf-board_st-2021-01-04-f4-h30 | 30 | 2026-11-21 21:54:59 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2021-01-04-f5-h30` | wf-board_st-2021-01-04-f5-h30 | 30 | 2026-11-21 21:55:44 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2021-01-04-f6-h30` | wf-board_st-2021-01-04-f6-h30 | 30 | 2026-11-21 21:56:33 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2022-01-04-f0-h30` | wf-board_st-2022-01-04-f0-h30 | 30 | 2026-11-21 22:11:30 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2022-01-04-f1-h30` | wf-board_st-2022-01-04-f1-h30 | 30 | 2026-11-21 22:12:05 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2022-01-04-f2-h30` | wf-board_st-2022-01-04-f2-h30 | 30 | 2026-11-21 22:12:39 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2022-01-04-f3-h30` | wf-board_st-2022-01-04-f3-h30 | 30 | 2026-11-21 22:13:17 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2022-01-04-f4-h30` | wf-board_st-2022-01-04-f4-h30 | 30 | 2026-11-21 22:13:59 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2022-01-04-f5-h30` | wf-board_st-2022-01-04-f5-h30 | 30 | 2026-11-21 22:14:44 |  →  | 33 | &mdash; | ABSENT |
| `30d_wf-board_st-2022-01-04-f6-h30` | wf-board_st-2022-01-04-f6-h30 | 30 | 2026-11-21 22:15:31 |  →  | 33 | &mdash; | ABSENT |
| `3d_lgb-3d-2020-01-01` | lgb-3d-2020-01-01 | 3 | 2026-09-25 12:15:18 | 2010-01-01 → 2020-01-01 | 39 | none | native_nan |
| `3d_lgb-3d-2024-12-31` | lgb-3d-2024-12-31 | 3 | 2026-05-02 00:58:45 | 2016-06-01 → 2024-12-31 | 39 | none | ABSENT |
| `3d_lgb-3d-2024-12-31-core80-v1` | lgb-3d-2024-12-31-core80-v1 | 3 | 2026-04-26 09:43:27 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | ABSENT |
| `3d_lgb-3d-2024-12-31-regstrong-v1` | lgb-3d-2024-12-31-regstrong-v1 | 3 | 2026-04-26 08:38:25 | 2016-06-01 → 2024-12-31 | 37 | &mdash; | ABSENT |
| `3d_lgb-3d-2024-12-31-sec5b-v1` | lgb-3d-2024-12-31-sec5b-v1 | 3 | 2026-05-17 05:43:56 | 2016-06-01 → 2024-12-31 | 39 | none | native_nan |
| `3d_lgb-3d-2024-12-31-stored-ti-v1` | lgb-3d-2024-12-31-stored-ti-v1 | 3 | 2026-05-18 13:59:02 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | native_nan |
| `3d_lgb-3d-2024-12-31-stored-ti-v2` | lgb-3d-2024-12-31-stored-ti-v2 | 3 | 2026-05-23 16:38:49 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | native_nan |
| `3d_lgb-3d-2026-04-11` |  | 3 | 2026-04-15 14:24:06 |  →  | 39 | &mdash; | ABSENT |
| `3d_lgb-3d-2026-04-15` |  | 3 | 2026-04-16 08:56:36 |  →  | 39 | &mdash; | ABSENT |
| `3d_lgb-3d-2026-05-23` | lgb-3d-2026-05-23 | 3 | 2026-05-24 05:15:24 | 2010-01-01 → 2026-05-23 | 39 | none | native_nan |
| `3d_lgb-3d-2026-09-21` | lgb-3d-2026-09-21 | 3 | 2026-09-22 06:27:50 | 2016-06-01 → 2026-09-21 | 39 | none | native_nan |
| `3d_lgb-3d-2026-11-03-adj-fix` | lgb-3d-2026-11-03-adj-fix | 3 | 2026-11-05 17:41:58 | 2010-01-01 → 2026-11-03 | 39 | none | native_nan |
| `3d_lgb-3d-2026-11-05` | lgb-3d-2026-11-05 | 3 | 2026-11-06 11:06:39 | 2016-06-01 → 2026-11-05 | 39 | none | native_nan |
| `3d_lgb-3d-2026-11-08-post-p49-holdout` | lgb-3d-2026-11-08-post-p49-holdout | 3 | 2026-11-09 14:42:16 | 2016-06-01 → 2026-11-08 | 39 | none | native_nan |
| `3d_lgb-3d-2026-11-08-post-sentiment-holdout` | lgb-3d-2026-11-08-post-sentiment-holdout | 3 | 2026-11-09 11:34:58 | 2016-06-01 → 2026-11-08 | 39 | none | native_nan |
| `3d_lgb-3d-2026-11-09` | lgb-3d-2026-11-09 | 3 | 2026-11-10 16:41:38 | 2016-06-01 → 2026-11-09 | 36 | none | native_nan |
| `3d_lgb-3d-2026-11-09-ab-legacy` | lgb-3d-2026-11-09-ab-legacy | 3 | 2026-12-09 09:29:07 | 2016-06-01 → 2026-11-09 | 36 | none | native_nan |
| `3d_lgb-3d-2026-11-09-ab-v4` | lgb-3d-2026-11-09-ab-v4 | 3 | 2026-12-09 09:19:05 | 2016-06-01 → 2026-11-09 | 34 | none | native_nan |
| `3d_lgb-3d-2026-11-09-v4-deadcol` | lgb-3d-2026-11-09-v4-deadcol | 3 | 2026-12-07 20:26:21 | 2016-06-01 → 2026-11-09 | 34 | none | native_nan |
| `3d_wf-board_only-2018-01-02-f0-h3` | wf-board_only-2018-01-02-f0-h3 | 3 | 2026-11-21 19:19:26 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2018-01-02-f1-h3` | wf-board_only-2018-01-02-f1-h3 | 3 | 2026-11-21 19:19:52 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2018-01-02-f2-h3` | wf-board_only-2018-01-02-f2-h3 | 3 | 2026-11-21 19:20:22 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2018-01-02-f3-h3` | wf-board_only-2018-01-02-f3-h3 | 3 | 2026-11-21 19:20:57 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2018-01-02-f4-h3` | wf-board_only-2018-01-02-f4-h3 | 3 | 2026-11-21 19:21:36 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2018-01-02-f5-h3` | wf-board_only-2018-01-02-f5-h3 | 3 | 2026-11-21 19:22:19 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2018-01-02-f6-h3` | wf-board_only-2018-01-02-f6-h3 | 3 | 2026-11-21 19:23:07 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2019-01-02-f0-h3` | wf-board_only-2019-01-02-f0-h3 | 3 | 2026-11-21 19:36:56 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2019-01-02-f1-h3` | wf-board_only-2019-01-02-f1-h3 | 3 | 2026-11-21 19:37:24 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2019-01-02-f2-h3` | wf-board_only-2019-01-02-f2-h3 | 3 | 2026-11-21 19:37:56 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2019-01-02-f3-h3` | wf-board_only-2019-01-02-f3-h3 | 3 | 2026-11-21 19:38:32 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2019-01-02-f4-h3` | wf-board_only-2019-01-02-f4-h3 | 3 | 2026-11-21 19:39:12 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2019-01-02-f5-h3` | wf-board_only-2019-01-02-f5-h3 | 3 | 2026-11-21 19:39:57 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2019-01-02-f6-h3` | wf-board_only-2019-01-02-f6-h3 | 3 | 2026-11-21 19:40:45 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2020-01-02-f0-h3` | wf-board_only-2020-01-02-f0-h3 | 3 | 2026-11-21 19:54:50 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2020-01-02-f1-h3` | wf-board_only-2020-01-02-f1-h3 | 3 | 2026-11-21 19:55:20 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2020-01-02-f2-h3` | wf-board_only-2020-01-02-f2-h3 | 3 | 2026-11-21 19:55:54 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2020-01-02-f3-h3` | wf-board_only-2020-01-02-f3-h3 | 3 | 2026-11-21 19:56:32 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2020-01-02-f4-h3` | wf-board_only-2020-01-02-f4-h3 | 3 | 2026-11-21 19:57:12 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2020-01-02-f5-h3` | wf-board_only-2020-01-02-f5-h3 | 3 | 2026-11-21 19:57:56 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2020-01-02-f6-h3` | wf-board_only-2020-01-02-f6-h3 | 3 | 2026-11-21 19:58:44 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2021-01-04-f0-h3` | wf-board_only-2021-01-04-f0-h3 | 3 | 2026-11-21 20:12:59 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2021-01-04-f1-h3` | wf-board_only-2021-01-04-f1-h3 | 3 | 2026-11-21 20:13:30 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2021-01-04-f2-h3` | wf-board_only-2021-01-04-f2-h3 | 3 | 2026-11-21 20:14:06 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2021-01-04-f3-h3` | wf-board_only-2021-01-04-f3-h3 | 3 | 2026-11-21 20:14:43 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2021-01-04-f4-h3` | wf-board_only-2021-01-04-f4-h3 | 3 | 2026-11-21 20:15:24 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2021-01-04-f5-h3` | wf-board_only-2021-01-04-f5-h3 | 3 | 2026-11-21 20:16:09 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2021-01-04-f6-h3` | wf-board_only-2021-01-04-f6-h3 | 3 | 2026-11-21 20:16:58 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2022-01-04-f0-h3` | wf-board_only-2022-01-04-f0-h3 | 3 | 2026-11-21 20:31:42 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2022-01-04-f1-h3` | wf-board_only-2022-01-04-f1-h3 | 3 | 2026-11-21 20:32:16 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2022-01-04-f2-h3` | wf-board_only-2022-01-04-f2-h3 | 3 | 2026-11-21 20:32:53 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2022-01-04-f3-h3` | wf-board_only-2022-01-04-f3-h3 | 3 | 2026-11-21 20:33:34 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2022-01-04-f4-h3` | wf-board_only-2022-01-04-f4-h3 | 3 | 2026-11-21 20:34:16 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2022-01-04-f5-h3` | wf-board_only-2022-01-04-f5-h3 | 3 | 2026-11-21 20:35:01 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_only-2022-01-04-f6-h3` | wf-board_only-2022-01-04-f6-h3 | 3 | 2026-11-21 20:35:48 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2018-01-02-f0-h3` | wf-board_st-2018-01-02-f0-h3 | 3 | 2026-11-21 20:50:40 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2018-01-02-f1-h3` | wf-board_st-2018-01-02-f1-h3 | 3 | 2026-11-21 20:51:05 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2018-01-02-f2-h3` | wf-board_st-2018-01-02-f2-h3 | 3 | 2026-11-21 20:51:33 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2018-01-02-f3-h3` | wf-board_st-2018-01-02-f3-h3 | 3 | 2026-11-21 20:52:08 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2018-01-02-f4-h3` | wf-board_st-2018-01-02-f4-h3 | 3 | 2026-11-21 20:52:45 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2018-01-02-f5-h3` | wf-board_st-2018-01-02-f5-h3 | 3 | 2026-11-21 20:53:27 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2018-01-02-f6-h3` | wf-board_st-2018-01-02-f6-h3 | 3 | 2026-11-21 20:54:16 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2019-01-02-f0-h3` | wf-board_st-2019-01-02-f0-h3 | 3 | 2026-11-21 21:07:49 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2019-01-02-f1-h3` | wf-board_st-2019-01-02-f1-h3 | 3 | 2026-11-21 21:08:16 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2019-01-02-f2-h3` | wf-board_st-2019-01-02-f2-h3 | 3 | 2026-11-21 21:08:47 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2019-01-02-f3-h3` | wf-board_st-2019-01-02-f3-h3 | 3 | 2026-11-21 21:09:21 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2019-01-02-f4-h3` | wf-board_st-2019-01-02-f4-h3 | 3 | 2026-11-21 21:10:00 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2019-01-02-f5-h3` | wf-board_st-2019-01-02-f5-h3 | 3 | 2026-11-21 21:10:44 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2019-01-02-f6-h3` | wf-board_st-2019-01-02-f6-h3 | 3 | 2026-11-21 21:11:31 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2020-01-02-f0-h3` | wf-board_st-2020-01-02-f0-h3 | 3 | 2026-11-21 21:25:22 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2020-01-02-f1-h3` | wf-board_st-2020-01-02-f1-h3 | 3 | 2026-11-21 21:25:50 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2020-01-02-f2-h3` | wf-board_st-2020-01-02-f2-h3 | 3 | 2026-11-21 21:26:23 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2020-01-02-f3-h3` | wf-board_st-2020-01-02-f3-h3 | 3 | 2026-11-21 21:26:59 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2020-01-02-f4-h3` | wf-board_st-2020-01-02-f4-h3 | 3 | 2026-11-21 21:27:39 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2020-01-02-f5-h3` | wf-board_st-2020-01-02-f5-h3 | 3 | 2026-11-21 21:28:24 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2020-01-02-f6-h3` | wf-board_st-2020-01-02-f6-h3 | 3 | 2026-11-21 21:29:10 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2021-01-04-f0-h3` | wf-board_st-2021-01-04-f0-h3 | 3 | 2026-11-21 21:43:25 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2021-01-04-f1-h3` | wf-board_st-2021-01-04-f1-h3 | 3 | 2026-11-21 21:43:56 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2021-01-04-f2-h3` | wf-board_st-2021-01-04-f2-h3 | 3 | 2026-11-21 21:44:30 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2021-01-04-f3-h3` | wf-board_st-2021-01-04-f3-h3 | 3 | 2026-11-21 21:45:09 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2021-01-04-f4-h3` | wf-board_st-2021-01-04-f4-h3 | 3 | 2026-11-21 21:45:50 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2021-01-04-f5-h3` | wf-board_st-2021-01-04-f5-h3 | 3 | 2026-11-21 21:46:35 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2021-01-04-f6-h3` | wf-board_st-2021-01-04-f6-h3 | 3 | 2026-11-21 21:47:23 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2022-01-04-f0-h3` | wf-board_st-2022-01-04-f0-h3 | 3 | 2026-11-21 22:02:06 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2022-01-04-f1-h3` | wf-board_st-2022-01-04-f1-h3 | 3 | 2026-11-21 22:02:41 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2022-01-04-f2-h3` | wf-board_st-2022-01-04-f2-h3 | 3 | 2026-11-21 22:03:17 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2022-01-04-f3-h3` | wf-board_st-2022-01-04-f3-h3 | 3 | 2026-11-21 22:03:57 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2022-01-04-f4-h3` | wf-board_st-2022-01-04-f4-h3 | 3 | 2026-11-21 22:04:38 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2022-01-04-f5-h3` | wf-board_st-2022-01-04-f5-h3 | 3 | 2026-11-21 22:05:24 |  →  | 33 | &mdash; | ABSENT |
| `3d_wf-board_st-2022-01-04-f6-h3` | wf-board_st-2022-01-04-f6-h3 | 3 | 2026-11-21 22:06:10 |  →  | 33 | &mdash; | ABSENT |
| `7d_lgb-7d-2020-01-01` | lgb-7d-2020-01-01 | 7 | 2026-09-25 12:15:43 | 2010-01-01 → 2020-01-01 | 39 | none | native_nan |
| `7d_lgb-7d-2024-12-31` | lgb-7d-2024-12-31 | 7 | 2026-05-02 00:59:11 | 2016-06-01 → 2024-12-31 | 39 | none | ABSENT |
| `7d_lgb-7d-2024-12-31-core80-v1` | lgb-7d-2024-12-31-core80-v1 | 7 | 2026-04-26 09:43:40 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | ABSENT |
| `7d_lgb-7d-2024-12-31-regstrong-v1` | lgb-7d-2024-12-31-regstrong-v1 | 7 | 2026-04-26 08:38:39 | 2016-06-01 → 2024-12-31 | 37 | &mdash; | ABSENT |
| `7d_lgb-7d-2024-12-31-sec5b-v1` | lgb-7d-2024-12-31-sec5b-v1 | 7 | 2026-05-17 05:44:13 | 2016-06-01 → 2024-12-31 | 39 | none | native_nan |
| `7d_lgb-7d-2024-12-31-stored-ti-v1` | lgb-7d-2024-12-31-stored-ti-v1 | 7 | 2026-05-18 13:59:19 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | native_nan |
| `7d_lgb-7d-2024-12-31-stored-ti-v2` | lgb-7d-2024-12-31-stored-ti-v2 | 7 | 2026-05-23 16:39:03 | 2016-06-01 → 2024-12-31 | 20 | latest_snapshot_cumulative_80_core20_25 | native_nan |
| `7d_lgb-7d-2026-04-11` |  | 7 | 2026-04-15 14:24:09 |  →  | 39 | &mdash; | ABSENT |
| `7d_lgb-7d-2026-04-15` |  | 7 | 2026-04-16 08:57:02 |  →  | 39 | &mdash; | ABSENT |
| `7d_lgb-7d-2026-05-23` | lgb-7d-2026-05-23 | 7 | 2026-05-24 05:16:22 | 2010-01-01 → 2026-05-23 | 39 | none | native_nan |
| `7d_lgb-7d-2026-09-21` | lgb-7d-2026-09-21 | 7 | 2026-09-22 06:28:21 | 2016-06-01 → 2026-09-21 | 39 | none | native_nan |
| `7d_lgb-7d-2026-11-03-adj-fix` | lgb-7d-2026-11-03-adj-fix | 7 | 2026-11-05 17:42:49 | 2010-01-01 → 2026-11-03 | 39 | none | native_nan |
| `7d_lgb-7d-2026-11-05` | lgb-7d-2026-11-05 | 7 | 2026-11-06 11:13:24 | 2016-06-01 → 2026-11-05 | 39 | none | native_nan |
| `7d_lgb-7d-2026-11-08-post-p49-holdout` | lgb-7d-2026-11-08-post-p49-holdout | 7 | 2026-11-09 14:42:57 | 2016-06-01 → 2026-11-08 | 39 | none | native_nan |
| `7d_lgb-7d-2026-11-08-post-sentiment-holdout` | lgb-7d-2026-11-08-post-sentiment-holdout | 7 | 2026-11-09 11:35:36 | 2016-06-01 → 2026-11-08 | 39 | none | native_nan |
| `7d_lgb-7d-2026-11-09` | lgb-7d-2026-11-09 | 7 | 2026-11-10 16:42:22 | 2016-06-01 → 2026-11-09 | 36 | none | native_nan |
| `7d_lgb-7d-2026-11-09-ab-legacy` | lgb-7d-2026-11-09-ab-legacy | 7 | 2026-12-09 09:29:43 | 2016-06-01 → 2026-11-09 | 36 | none | native_nan |
| `7d_lgb-7d-2026-11-09-ab-v4` | lgb-7d-2026-11-09-ab-v4 | 7 | 2026-12-09 09:19:44 | 2016-06-01 → 2026-11-09 | 34 | none | native_nan |
| `7d_lgb-7d-2026-11-09-v4-deadcol` | lgb-7d-2026-11-09-v4-deadcol | 7 | 2026-12-07 20:26:59 | 2016-06-01 → 2026-11-09 | 34 | none | native_nan |
| `7d_wf-board_only-2018-01-02-f0-h7` | wf-board_only-2018-01-02-f0-h7 | 7 | 2026-11-21 19:23:36 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2018-01-02-f1-h7` | wf-board_only-2018-01-02-f1-h7 | 7 | 2026-11-21 19:24:02 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2018-01-02-f2-h7` | wf-board_only-2018-01-02-f2-h7 | 7 | 2026-11-21 19:24:32 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2018-01-02-f3-h7` | wf-board_only-2018-01-02-f3-h7 | 7 | 2026-11-21 19:25:06 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2018-01-02-f4-h7` | wf-board_only-2018-01-02-f4-h7 | 7 | 2026-11-21 19:25:45 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2018-01-02-f5-h7` | wf-board_only-2018-01-02-f5-h7 | 7 | 2026-11-21 19:26:29 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2018-01-02-f6-h7` | wf-board_only-2018-01-02-f6-h7 | 7 | 2026-11-21 19:27:17 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2019-01-02-f0-h7` | wf-board_only-2019-01-02-f0-h7 | 7 | 2026-11-21 19:41:16 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2019-01-02-f1-h7` | wf-board_only-2019-01-02-f1-h7 | 7 | 2026-11-21 19:41:44 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2019-01-02-f2-h7` | wf-board_only-2019-01-02-f2-h7 | 7 | 2026-11-21 19:42:15 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2019-01-02-f3-h7` | wf-board_only-2019-01-02-f3-h7 | 7 | 2026-11-21 19:42:51 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2019-01-02-f4-h7` | wf-board_only-2019-01-02-f4-h7 | 7 | 2026-11-21 19:43:30 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2019-01-02-f5-h7` | wf-board_only-2019-01-02-f5-h7 | 7 | 2026-11-21 19:44:15 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2019-01-02-f6-h7` | wf-board_only-2019-01-02-f6-h7 | 7 | 2026-11-21 19:45:02 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2020-01-02-f0-h7` | wf-board_only-2020-01-02-f0-h7 | 7 | 2026-11-21 19:59:17 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2020-01-02-f1-h7` | wf-board_only-2020-01-02-f1-h7 | 7 | 2026-11-21 19:59:47 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2020-01-02-f2-h7` | wf-board_only-2020-01-02-f2-h7 | 7 | 2026-11-21 20:00:19 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2020-01-02-f3-h7` | wf-board_only-2020-01-02-f3-h7 | 7 | 2026-11-21 20:00:57 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2020-01-02-f4-h7` | wf-board_only-2020-01-02-f4-h7 | 7 | 2026-11-21 20:01:38 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2020-01-02-f5-h7` | wf-board_only-2020-01-02-f5-h7 | 7 | 2026-11-21 20:02:22 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2020-01-02-f6-h7` | wf-board_only-2020-01-02-f6-h7 | 7 | 2026-11-21 20:03:11 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2021-01-04-f0-h7` | wf-board_only-2021-01-04-f0-h7 | 7 | 2026-11-21 20:17:33 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2021-01-04-f1-h7` | wf-board_only-2021-01-04-f1-h7 | 7 | 2026-11-21 20:18:05 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2021-01-04-f2-h7` | wf-board_only-2021-01-04-f2-h7 | 7 | 2026-11-21 20:18:42 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2021-01-04-f3-h7` | wf-board_only-2021-01-04-f3-h7 | 7 | 2026-11-21 20:19:20 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2021-01-04-f4-h7` | wf-board_only-2021-01-04-f4-h7 | 7 | 2026-11-21 20:20:03 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2021-01-04-f5-h7` | wf-board_only-2021-01-04-f5-h7 | 7 | 2026-11-21 20:20:54 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2021-01-04-f6-h7` | wf-board_only-2021-01-04-f6-h7 | 7 | 2026-11-21 20:21:41 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2022-01-04-f0-h7` | wf-board_only-2022-01-04-f0-h7 | 7 | 2026-11-21 20:36:25 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2022-01-04-f1-h7` | wf-board_only-2022-01-04-f1-h7 | 7 | 2026-11-21 20:37:02 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2022-01-04-f2-h7` | wf-board_only-2022-01-04-f2-h7 | 7 | 2026-11-21 20:37:40 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2022-01-04-f3-h7` | wf-board_only-2022-01-04-f3-h7 | 7 | 2026-11-21 20:38:20 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2022-01-04-f4-h7` | wf-board_only-2022-01-04-f4-h7 | 7 | 2026-11-21 20:39:03 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2022-01-04-f5-h7` | wf-board_only-2022-01-04-f5-h7 | 7 | 2026-11-21 20:39:48 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_only-2022-01-04-f6-h7` | wf-board_only-2022-01-04-f6-h7 | 7 | 2026-11-21 20:40:37 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2018-01-02-f0-h7` | wf-board_st-2018-01-02-f0-h7 | 7 | 2026-11-21 20:54:44 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2018-01-02-f1-h7` | wf-board_st-2018-01-02-f1-h7 | 7 | 2026-11-21 20:55:09 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2018-01-02-f2-h7` | wf-board_st-2018-01-02-f2-h7 | 7 | 2026-11-21 20:55:37 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2018-01-02-f3-h7` | wf-board_st-2018-01-02-f3-h7 | 7 | 2026-11-21 20:56:12 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2018-01-02-f4-h7` | wf-board_st-2018-01-02-f4-h7 | 7 | 2026-11-21 20:56:49 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2018-01-02-f5-h7` | wf-board_st-2018-01-02-f5-h7 | 7 | 2026-11-21 20:57:33 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2018-01-02-f6-h7` | wf-board_st-2018-01-02-f6-h7 | 7 | 2026-11-21 20:58:21 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2019-01-02-f0-h7` | wf-board_st-2019-01-02-f0-h7 | 7 | 2026-11-21 21:12:01 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2019-01-02-f1-h7` | wf-board_st-2019-01-02-f1-h7 | 7 | 2026-11-21 21:12:28 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2019-01-02-f2-h7` | wf-board_st-2019-01-02-f2-h7 | 7 | 2026-11-21 21:12:59 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2019-01-02-f3-h7` | wf-board_st-2019-01-02-f3-h7 | 7 | 2026-11-21 21:13:34 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2019-01-02-f4-h7` | wf-board_st-2019-01-02-f4-h7 | 7 | 2026-11-21 21:14:13 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2019-01-02-f5-h7` | wf-board_st-2019-01-02-f5-h7 | 7 | 2026-11-21 21:14:55 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2019-01-02-f6-h7` | wf-board_st-2019-01-02-f6-h7 | 7 | 2026-11-21 21:15:43 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2020-01-02-f0-h7` | wf-board_st-2020-01-02-f0-h7 | 7 | 2026-11-21 21:29:43 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2020-01-02-f1-h7` | wf-board_st-2020-01-02-f1-h7 | 7 | 2026-11-21 21:30:14 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2020-01-02-f2-h7` | wf-board_st-2020-01-02-f2-h7 | 7 | 2026-11-21 21:30:47 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2020-01-02-f3-h7` | wf-board_st-2020-01-02-f3-h7 | 7 | 2026-11-21 21:31:24 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2020-01-02-f4-h7` | wf-board_st-2020-01-02-f4-h7 | 7 | 2026-11-21 21:32:04 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2020-01-02-f5-h7` | wf-board_st-2020-01-02-f5-h7 | 7 | 2026-11-21 21:32:49 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2020-01-02-f6-h7` | wf-board_st-2020-01-02-f6-h7 | 7 | 2026-11-21 21:33:36 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2021-01-04-f0-h7` | wf-board_st-2021-01-04-f0-h7 | 7 | 2026-11-21 21:47:58 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2021-01-04-f1-h7` | wf-board_st-2021-01-04-f1-h7 | 7 | 2026-11-21 21:48:32 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2021-01-04-f2-h7` | wf-board_st-2021-01-04-f2-h7 | 7 | 2026-11-21 21:49:07 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2021-01-04-f3-h7` | wf-board_st-2021-01-04-f3-h7 | 7 | 2026-11-21 21:49:46 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2021-01-04-f4-h7` | wf-board_st-2021-01-04-f4-h7 | 7 | 2026-11-21 21:50:26 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2021-01-04-f5-h7` | wf-board_st-2021-01-04-f5-h7 | 7 | 2026-11-21 21:51:12 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2021-01-04-f6-h7` | wf-board_st-2021-01-04-f6-h7 | 7 | 2026-11-21 21:51:59 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2022-01-04-f0-h7` | wf-board_st-2022-01-04-f0-h7 | 7 | 2026-11-21 22:06:47 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2022-01-04-f1-h7` | wf-board_st-2022-01-04-f1-h7 | 7 | 2026-11-21 22:07:22 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2022-01-04-f2-h7` | wf-board_st-2022-01-04-f2-h7 | 7 | 2026-11-21 22:08:00 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2022-01-04-f3-h7` | wf-board_st-2022-01-04-f3-h7 | 7 | 2026-11-21 22:08:41 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2022-01-04-f4-h7` | wf-board_st-2022-01-04-f4-h7 | 7 | 2026-11-21 22:09:22 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2022-01-04-f5-h7` | wf-board_st-2022-01-04-f5-h7 | 7 | 2026-11-21 22:10:07 |  →  | 33 | &mdash; | ABSENT |
| `7d_wf-board_st-2022-01-04-f6-h7` | wf-board_st-2022-01-04-f6-h7 | 7 | 2026-11-21 22:10:53 |  →  | 33 | &mdash; | ABSENT |

## On-disk LSTM artifacts

| Directory | Version | Window | Aggregate accuracy | Features | Missing-value strategy | Present in store? |
| --- | --- | --- | --- | --- | --- | --- |
| `lstm-2020-01-01` | lstm-2020-01-01 | 2010-01-01 → 2020-01-01 | 0.447333 | 78 | mask_and_zero_impute | yes |
| `lstm-2024-12-31` | lstm-2024-12-31 | 2016-06-01 → 2024-12-31 | 0.460611 | 39 | ABSENT | NO |
| `lstm-2024-12-31-sec5b-v1` | lstm-2024-12-31-sec5b-v1 | 2016-06-01 → 2024-12-31 | 0.480556 | 78 | mask_and_zero_impute | NO |
| `lstm-2024-12-31-stored-ti-v1` | lstm-2024-12-31-stored-ti-v1 | 2016-06-01 → 2024-12-31 | 0.472 | 78 | mask_and_zero_impute | NO |
| `lstm-2024-12-31-stored-ti-v2` | lstm-2024-12-31-stored-ti-v2 | 2016-06-01 → 2024-12-31 | 0.476722 | 78 | mask_and_zero_impute | NO |
| `lstm-2026-09-21` | lstm-2026-09-21 | 2016-06-01 → 2026-09-21 | 0.476111 | 78 | mask_and_zero_impute | yes |
| `lstm-2026-11-03-adj-fix` | lstm-2026-11-03-adj-fix | 2010-01-01 → 2026-11-03 | 0.452167 | 78 | mask_and_zero_impute | yes |

> **Portability warning.** Stored `artifact_path` values are absolute and were written on the host that trained them. 4 of 7 do not resolve on this machine. Retraining rewrites them; see `docs/how-to/retrain.md`.

