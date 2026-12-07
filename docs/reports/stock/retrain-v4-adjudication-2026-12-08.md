# Stock v4 retrain — adjudication report（2026-12-08）

_预登记：`docs/reports/preregistration/stock-retrain-v4-adjudication-2026-12-08.md`（digest `b37823ed394a`）。训练已完成；**本报告不触发任何 serving 变更**。_

## 执行

```
manage.py rebuild_lightgbm_pipeline --start-date 2016-06-01 --end-date 2026-11-09 \
  --horizons 3,7,30 --version-tag v4-deadcol --no-activate --skip-backfill
```

产物 `lgb-{3,7,30}d-2026-11-09-v4-deadcol`，**34 特征**（v4 schema），`is_active=False`；
现役 `lgb-{3,7,30}d-2026-11-09`（36 特征）三行仍为 active。训练 peak RSS ≈ 4.2 GB。

## 逐规则判定（预登记五条，按 horizon）

| horizon | 规则1 rank_ic ≥ 旧 | 规则2 t ≥ 旧 | 规则3 holdout 一致 | 规则4 六个修复列 gain>0 | 规则5 激活守卫 | 结论 |
| ---: | :--- | :--- | :--- | :--- | :--- | :--- |
| 3 | ✅ 0.0041 → **0.0343** | ✅ 0.36 → **3.32** | ❌ 2025-10-23 → 2025-10-29 | ✅（volatility rank 1） | ✅ acc 0.509 | **不可比** |
| 7 | ✅ 0.0234 → **0.0476** | ✅ 1.97 → **4.57** | ❌ 2025-10-21 → 2025-10-29 | ✅（volatility rank 2） | ✅ acc 0.442 | **不可比** |
| 30 | ✅ 0.0559 → **0.0642** | ✅ 3.96 → **4.83** | ❌ 2025-09-18 → 2025-10-28 | ✅（volatility rank 4） | ✅ acc 0.454 | **不可比** |

新模型在**它自己的 holdout 上**各项都更强（IC 3d ×8.3、7d ×2.0、30d ×1.15；t 全面过 2），
六个修复列的 gain 全部为正，且 `realized_volatility_5d` 成为三个 horizon 的 rank 1/2/4 级特征——
修复确实进入了训练矩阵。**但规则 3 不成立，按预登记该对照无效。**

## 为什么不可比（两个时间性混杂，均为时间点效应，不是 schema 效应）

1. **holdout 尾巴后移 ≈ 一个 horizon 的会话数。** 现役机群训练于 2026-11-09，当时
   信号日 2026-10-末 之后的前向收益尚未存在，面板尾部被当作 label-incomplete 截掉；
   今天（数据到 2026-12-05）同样的窗口尾部已经完整，250 日 holdout 自然后移：
   30d 移 ≈28 个会话（purge 30）、7d 移 ≈8（purge 7）、3d 移 ≈4–6（purge 3）。
   两次 run 评估的**不是同一段 holdout**。
2. **宇宙不同（ST 层）。** 现役产物 metadata 无 `effective_universe_policy`/`pit_benchmark_code`
   （早于 #305 provenance），而训练于 2026-11-09 早于 ST 层启用（B3，2026-11-20）；
   本次 run 按 serving 默认训练，记为 `CSI500_PIT_EXBOARD_ST`（**ex-ST**）。
   这解释了训练样本 1,120,907 → 985,174（**−12%**）：
   旧机群在 ST-inclusive 宇宙上训练，新模型在 ex-ST 宇宙上训练。

预登记的控制假设是"只让 schema/代码不同"，而历史产物无法在当前数据条件下复现，
所以该假设**在原理上无法满足**——这是预登记设计时未预见的，记录在此。

## 判决

**NOT COMPARABLE — 不建议在任何 horizon 上激活。** 观测到的提升是真实的（在更晚、
更小宇宙的 holdout 上），但**不是**同一 holdout 上对 36 特征机群的对照，不能据此翻 serving。
激活仍是单独的一次 owner 决策；本报告不触发任何写。

## 建议的下一步（任选其一，均需新预登记）

1. **同日对照**：在新预登记下于"今天"重训一个 36 特征基线（例如以 `--use-snapshot-pruning`
   不可行时，改用上一版代码的冻结分支做一次性研究 run），与 v4 在同一 holdout 上比较——
   唯一能回答"schema 切换是否值得"的干净设计；代价是一次额外训练。
2. **前瞻实验**：接受"在更晚 holdout 上大幅改善"为前瞻证据，激活 v4 并回滚就绪
   （`is_active` 翻转 + 重新激活旧版本 + `_refresh_ensemble_weights`），用后续预测审计
   （`audit_prediction_outcomes`）作为真实世界的验证；风险是激活后才发现不可比因素。
3. **不切换**：维持现役机群；新产物以 inactive 形式留在 registry 里备查。
