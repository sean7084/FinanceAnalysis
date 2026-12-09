# Stock same-day feature-schema A/B — verdict（2026-12-09）

_Registration: `docs/reports/preregistration/stock-same-day-ab-2026-12-09.md`（digest `8a25227eabbf`）。本报告不触发任何 serving 变更。_

## Execution

```
manage.py rebuild_lightgbm_pipeline --start-date 2016-06-01 --end-date 2026-11-09 \
  --horizons 3,7,30 --feature-set v4            --version-tag ab-v4     --no-activate --skip-backfill
manage.py rebuild_lightgbm_pipeline --start-date 2016-06-01 --end-date 2026-11-09 \
  --horizons 3,7,30 --feature-set legacy-2026-11 --version-tag ab-legacy --no-activate --skip-backfill
```

产物：`lgb-{3,7,30}d-2026-11-09-ab-v4`（34 列）与 `…-ab-legacy`（36 列），全部 `is_active=False`；
现役 `lgb-{3,7,30}d-2026-11-09` 三行未动。
（过程披露：legacy 臂第一次启动时 tag 误写为 `ab-legacy-2026-11`，与登记不符，已*在矩阵构建阶段*停止并以 `ab-legacy` 重跑；未产生任何注册行。）

## R0 — comparability: pass on every horizon

| horizon | holdout_start | purge | holdout_dates | training_samples |
| ---: | :--- | ---: | ---: | ---: |
| 3 | 2025-10-29 | 3 | 250 | 985,174 |
| 7 | 2025-10-29 | 7 | 250 | 983,660 |
| 30 | 2025-10-29 | 30 | 250 | 974,937 |

两臂逐项完全一致——同一代码、同一宇宙、同一窗口、同一 purge，对比有效。

## R1–R3 — per horizon

| horizon | rank_ic v4 | rank_ic legacy | t v4 | t legacy | R1 v4 胜 | R2 绝对门槛 | R3 守卫 | **裁决** |
| ---: | ---: | ---: | ---: | ---: | :--- | :--- | :--- | :--- |
| 3 | **0.03430** | 0.03196 | **3.320** | 3.089 | ✅ | ✅ | ✅ | **recommended** |
| 7 | 0.04756 | **0.05384** | 4.570 | **5.259** | ❌ | — | ✅ | not recommended |
| 30 | 0.06190 | **0.06334** | 4.576 | **4.709** | ❌ | — | ✅ | not recommended |

**结论：更长的特征名单（36 列）在 7d/30d 上略胜，3d 上略负于 v4。** 两者都远好于现役机群
（30d 现役 t=3.96、7d 1.97、3d 0.36）——这部分提升来自**死列修复**（两臂共有），不是 schema。

## R4 — recorded diagnostics

- v4 臂六个修复列 gain 全为正，`realized_volatility_5d` 为 **rank 1 / 2 / 4**（3d/7d/30d）。
- legacy 臂 `northbound_flow` gain = **0.0**、rank 36（与预披露一致：常量 0.5，模型不用它）；
  `northbound_flow_x_mom_5d` gain 小、rank 34/35（也是预披露的线性冗余）。

## What this means

1. **删除 northbound 两列没有换来更好的模型**——7d/30d 上反而略差，3d 略好。差异都在小量级。
2. **死列修复是真正的提升来源**：两臂的 t 值相对现役机群成倍提高，修复列成为头部特征。
3. 因此 schema 切换（36→34）本身**缺乏证据支持**，不建议按 schema 切换机群；
   若只按 horizon 激活 3d 的 v4，会造成同一机群两个 schema 并存——预登记只判 horizon，
   但工程上是否接受混合机群需要 owner 决定。

## Recommendation to the owner

- **本轮不激活任何产物**（与"先 A/B 再前瞻激活"的决策一致：A/B 没有给出"v4 全面更好"的结论）。
- 若目标是吃到"修复红利"：更合理的前瞻实验是**用 legacy-36 名单 + 当前代码**重训一版
  （即本次的 `ab-legacy` 产物就是）并激活它，因为它在 7d/30d 上不劣于 v4、3d 与现役比也大幅改善。
  这仍需要单独的一次 owner yes（备份 + 回滚锚点 + 回滚演练，流程见计划 S4）。
- 若坚持只上 v4：3d 可单独激活（R2 达标），7d/30d 维持现役或 legacy 重训——混合机群的
  成本与收益由 owner 权衡。
