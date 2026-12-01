# 选股口径对照回测：P(UP) vs P(UP)−P(DOWN)（h7）

日期：2026-11-30。预声明规则在开跑前写死（见下），无 hashed 预注册（业主选择「直接改 + 对照回测」）。

## 预声明验收规则（原文）

> 当且仅当以下全部成立才翻转默认：
> **(a)** B 臂 `annualized_return` ≥ A 臂；
> **(b)** B 臂 `max_drawdown` ≤ A 臂 + 2 pp；
> **(c)** B 臂成交笔数落在 A 臂的 [0.5×, 2×] 区间（排序未退化、未静默选不出票）；
> **(d)** B 臂 ledger 行已写入且报告已合并。

分支处置（预声明）：(a) 失败但 (b)(c) 成立 → metric 上线为**可选**、默认不翻，这是可接受结果而非失败；(c) 失败 → 阻断。

## 两臂构造

| | A 臂 | B 臂 |
| :--- | :--- | :--- |
| run | 1571（既有，不重跑） | 1587（新建） |
| `top_n_metric` | `up_prob_7d` | `up_minus_down_7d` |
| `directional_threshold` | 缺省（等价 `None`） | `null` |
| `prediction_universe` | `superset`（矩阵格子） | `arm`（单臂） |
| 其余参数 | 逐字相同：h7 / `default` / `st_layer=true` / `next_day_open` / `top_n=5` / `up_threshold=0.45` / artifact 47 / `cpu_serial` / chunk 20 / macro on | 同左 |
| 窗口 | 2018-01-02..2026-11-20 | 同左 |

- `prediction_universe` 的差异不影响选股：60-session 等价闸（`stk10-superset-equivalence-2026-11-24.md`）已证明同一 run 的 arm 与 superset 曲线逐点相同（最大 NAV 差 0.0 bp）。
- `directional_threshold` 缺省与显式 `null` 在 `_directional_threshold` 中都解析为「不设门」，参数层面无行为差异。
- 执行可审计：`_pick_candidates` 将 `top_n_metric` 写入每条候选的 `signal_payload`；B 臂成交记录在 trade 级别确认方向分数确实生效（见「执行核验」）。

## 执行环境

- artifact 47 `lgb-7d-2026-11-09` 钉死；开跑前 `check_pin_drift.py` rc=0，artifact READY。
- 进程内 inline 驱动（tmux `score_control`），`chunk_trading_days=20` 与 `runtime_state` 续跑；未包回滚事务。
- `db_wedge_watch.py --dry-run` observe-only 全程运行，禁用 `--terminate`；`pg_stat_activity` 全程 clean。
- 墙钟：2026-11-30 11:42:06 UTC → 2026-12-01 03:05:46 UTC，**15.40 h**；108 个 chunk，500–684 s/个；RSS 约 13.2–13.6 GiB 平台，未触 24 GiB 上限。

## 结果

| 指标 | A（1571） | B（1587） | B − A |
| :--- | ---: | ---: | ---: |
| 总收益 | 322.86% | 279.06% | −43.80 pp |
| 年化收益 | 17.6134% | 16.1751% | −1.44 pp |
| 最大回撤 | 27.0289% | 25.0203% | −2.01 pp |
| Sharpe | 1.4288 | 1.3219 | −0.107 |
| 胜率 | 60.90% | 61.28% | +0.37 pp |
| 成交笔数 | 3,251 | 3,215 | −36（−1.1%） |
| 期末市值 | 845,720.27 | 758,114.27 | −87,606.00 |
| 状态 | COMPLETED | COMPLETED | — |

## 逐条裁决

- **(a) FAIL**：B 年化 16.1751% < A 17.6134%（−1.44 pp）。
- **(b) PASS**：B 最大回撤 25.0203% ≤ A 27.0289% + 2 pp = 29.0289%，且实际低 2.01 pp。
- **(c) PASS**：B 成交 3,215 笔，落在 [1,625.5, 6,502] 内；相对 A 仅 −1.1%，排序未退化。
- **(d) PASS（ledger 已写）**：B 臂 ledger 行 `d98113a3880d` 已写入（A 臂 `401088c82b94`）；报告合并后该项完全成立。

**结论：按预声明分支，(a) 失败而 (b)(c) 成立 → `up_minus_down_{h}d` 保持可选、serving 默认不翻。** 这不是实验失败：方向分数在回撤与胜率上更好、成交数不退化，但年化低 1.44 pp，不支持改变默认。G7（默认翻转 PR）不行使。

## 执行核验（trade 级）

- 成交表共 6,430 行（3,215 个回合，每回合入/出两行），与 `total_trades=3215` 一致。
- 首笔与末笔成交的 `signal_payload` 均为 `top_n_metric='up_minus_down_7d'`，且 `rank_value` 与 `P(UP)−P(DOWN)` 精确相等（浮点差 < 1e-9），证明方向分数是实际排序键，未静默回退到 P(UP)。
- 中期（`current_index=80`）已见 120 笔成交（1.50 笔/session），与 A 臂全程 1.51 笔/session 一致。

## 限制与解释

- 1587 从 1571 复用了 `preregistration_digest=504688d8bfb1`，该 digest **不覆盖**本对照实验；本实验没有 hashed 预注册，验收规则以本文原文为准。
- 只比较一个 metric 对、一个窗口、一个 horizon（h7）；不外推到 h3/h30。
- 未做 `directional_threshold` 扫描/标定（0.0 留作后续独立评估）。
- `_macro_rank_multiplier` 仍以 P(UP) 为输入标度，乘到各自的 `rank_value` 上（计划内约定）。
- D10 simulator 对账的 417 bp 差异不在本实验范围；本实验只用 full engine。

## Ledger

- A 臂：`401088c82b94`（复述 1571，`baseline_ledger_id=3c737973e180`）
- B 臂：`d98113a3880d`（新跑 1587）
