# ETF rotation sensitivity grid — revision 3 verdict（#136 / #189）

_Generated: 2026-12-08。预登记：`docs/reports/preregistration/etf-icir-verdict-2026-12-08-rev3.md`（digest `2df8eb39e422`）。机器可读报告：`docs/reports/sensitivity/grid-2026-12-08/etf-icir-verdict-2026-12-08-rev3-2df8eb39e422.md`。_

## 网格与执行

6 格 = {rule, lgb-veto, lstm-veto} × {2020-01-02, 2021-01-04}，panel end 2023-12-31，blocks 3，BIWEEKLY / max_positions 3 / momentum_lookback 120。全部 cell 以 `allow_pre_contract_history=True` 运行（两个起点均早于 `ETF_BACKTEST_START = 2021-01-13`，research-only）。

**块规模（预登记的薄块算术被证实）**：2020 起点三块各 **35** 次调仓；2021 起点为 **25 / 27 / 26**。全部 ≥ `WALK_FORWARD_MIN_FOLD_REBALANCES = 20`，**没有触发薄块警告**。6 行 ledger（`docs/reports/evidence/etf-rotation-measurements.jsonl`）digest 均为 `2df8eb39e422`。

## 判据结果

### 主判据 — REJECT-not-select（NW t ≥ 2.0 且 mean daily IC > 0）

| arm | panel start | n ICs | mean IC | NW t | naive t | avoids rejection |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| rule | 2020-01-02 | 950 | −0.0134 | −0.3396 | −1.1846 | no |
| lgb-veto | 2020-01-02 | 950 | 0.0017 | 0.0627 | 0.2142 | no |
| lstm-veto | 2020-01-02 | 950 | 0.0124 | 0.3801 | 1.4029 | no |
| rule | 2021-01-04 | 707 | −0.0595 | −1.3381 | −4.6206 | no |
| lgb-veto | 2021-01-04 | 707 | −0.0140 | −0.4656 | −1.5459 | no |
| lstm-veto | 2021-01-04 | 707 | 0.0242 | 0.8940 | 2.9094 | no |

**没有一格通过主判据。** 最高的 NW t 是 `lstm-veto@2021-01-04` 的 **0.894**，距离 2.0 很远；rule 基线自身的绝对 IC 为负或接近零。

### 次判据 — Sharpe gate（点估 > 0 且 95%CI 下界 > 0）

只有 `rule@2020-01-02` 通过（基线自己，median Sharpe 0.0117）；**所有 arm 在两端均 fail**。

### 稳健性视图（块中位 Sharpe，无裁决权）

块视图里 `lgb-veto@2021-01-04` 显示 `win/win/win`（三块均跑赢基线），但它的**中位 Sharpe 是 −0.1217**、官方 Sharpe gate 为 fail。这与 rev2 的教训一致：块胜率是相对基线的记账，不是绝对收益证据；预登记明确该视图不携带裁决权。

### 配对差（同块同日，arm − baseline）

| 臂 | 起点 | 共享日 | 平均差 | NW t |
| :--- | :--- | ---: | ---: | ---: |
| lgb-veto | 2020-01-02 | 950 | +0.0151 | 0.2792 |
| lgb-veto | 2021-01-04 | 707 | +0.0455 | 0.7968 |
| lstm-veto | 2020-01-02 | 950 | +0.0258 | 0.4325 |
| lstm-veto | 2021-01-04 | 707 | +0.0837 | **1.7314** |

跨起点随机效应：lgb-veto pooled +0.0295（SE 0.0393）、lstm-veto pooled +0.0607（SE 0.0375）；tau2 = I2 = 0（两起点未显示异质，但都远未达显著）。`lstm-veto` 在 2021 起点的 +0.084/日 IC 差是全集里最接近信号的一项，仍低于 2.0 的门槛——记录下来，但它**不构成通过**。

## 判决

**REJECT（无臂通过）**。按预登记语义：未通过主判据的臂"不被拒绝"不成立，也不被选中；网格**不提拔任何臂**。在这套仪器与这两个起点上，lgb-veto / lstm-veto 没有可检出的 IC 信号，也没有可支撑的净收益。

与 rev2 不可比：rev2 只有 `rule@2016-01-29` 一格（digest `7cb8179bc078`），起点、块划分与 purge 都不同；本报告不引用它的数字。

## 对 issue 的后果

- **#136**（instrument）：仪器已可执行、已裁决。结论是"无臂通过"，不是"仪器无效"——薄块、配对、池化都按预登记产出。
- **#189**（evidence run）：6 格完成，ledger 6 行，机器报告已归档；关闭。
- **#137**（ML rematch / RULE-default 再仲裁）：其前提是"新仪器下重赛"。裁决显示没有任何 ML 臂通过预登记判据，因此**按原样重赛没有意义**；若仍要推进，应先提出新的臂设计或更强的信号，而不是重跑同一套网格。
