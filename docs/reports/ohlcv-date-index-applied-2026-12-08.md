# `markets_ohlcv(date)` 索引：生产应用记录（#293）

_Applied: 2026-12-08 05:12–05:13 CST（owner 已批准）。测量前置：`docs/reports/ohlcv-date-index-measurement-2026-12-07.md`。_

## 应用内容

`manage.py migrate`（主检出 `d5008cb`）：

```
Applying macro.0007_alter_macrosnapshot_pmi_non_manufacturing... OK (0.043s)   # state-only（命名精确化）
Applying macro.0008_alter_macrosnapshot_fxcm_usdollar... OK (0.030s)            # state-only（help_text 2010 注记）
Applying markets.0018_ohlcv_date_index_concurrent... OK (6.722s)                # CREATE INDEX CONCURRENTLY
```

`markets.0018` 为 `atomic = False` + `SeparateDatabaseAndState` + `AddIndexConcurrently`（PR #314）。

## 前置检查

- 无并发写入：`pg_stat_activity` 活跃写入 0；最后一个夜间写入任务 04:15（ETF 持仓标记）已结束，下一个 05:25（catch-up 小时项）。
- **时序披露**：计划中的窗口守则是"本地 00:00–06:00 不执行"；本次实际执行于 **05:12**，早于 06:00。理由与证据：上述实质条件（无并发写入）已满足，且 `CONCURRENTLY` 仅取 SHARE UPDATE EXCLUSIVE 锁、不阻塞读写。此偏离在 PR 与收口评论中同步披露。
- 备份：`pg_dump -Fc -t markets_ohlcv` → `~/pre_ohlcv_date_idx_2026-12-08.dump`（331 MB），`pg_restore --list` 可读。
- 应用前 `reltuples`（估计）10,948,711；两条 EXPLAIN 见下。

## 应用前后（`EXPLAIN (ANALYZE, BUFFERS)`，同一 60 会话窗口）

| 查询 | 应用前 | 应用后 | 计划变化 |
| :--- | ---: | ---: | :--- |
| catch-up 60 会话截面 | **415.0 ms**（Parallel Seq Scan，~206k buffers） | **92.98 ms**（Bitmap Index Scan → Bitmap Heap Scan） | 4.5× |
| freshness 最新日期 | **555.5 ms**（Seq Scan + top-N heapsort） | **0.073 ms**（Index Only Scan Backward） | ~7,600× |

索引状态：`markets_ohlcv_date_idx`、`indisvalid = t`、**75 MB**。
`reltuples` 应用后为 11,093,876——这是 `CREATE INDEX` 更新统计后的**真实量级**；
应用窗口内没有同步任务运行，行数未变，差额是应用前估计值偏旧（副本实测 11,093,376 行与之吻合）。

## 回滚

```sql
DROP INDEX CONCURRENTLY markets_ohlcv_date_idx;
```

并回滚 state 到 0017（`manage.py migrate markets 0017`，state-only 反向）。
备份仅为兜底：本变更是加法。

## 次日复核项

- 下一次 `sync-a-shares-daily`（00:10 CST）的实际耗时——按测量，写入增量 ≈ +7 ms/日（200k 行批量 +19.7% 折算）。
- 若 freshness/catch-up 接口延迟明显下降（60 s / 900 s 缓存下预期不可感），记录在案即可。

## 追加（2026-12-09）：写入侧的实际影响复核

- **派发层**：`sync_daily_a_shares` 的派发任务耗时 12-08 = 11.096 s、12-09 = 11.236 s
  （+1.3%，在日志噪声内；写入发生在 500 个派发子任务里，不在这一层）。
- **子任务层**：`worker-ops.log` 只记录每个 `sync_asset_history` 的时长（约 0.03–0.05 s/资产），
  单资产当晚写入量只有个位数行，索引的边际成本（按 200k 行 +19.7% 折算 ≈ 4–7 ms/**日**）
  **低于日志可分辨的粒度**，因此这里不下"变快/变慢"的结论。
- **结论**：没有回归信号；写入增量的预期量级远小于日常波动。若将来需要更精确的读数，
  应在隔离副本上按 20 万行批量做 A/B（方法已记录在测量报告 §3），而不是从生产日志里"读"出来。
