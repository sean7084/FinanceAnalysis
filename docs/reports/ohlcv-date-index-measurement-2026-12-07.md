# markets_ohlcv 的 `date` 前导索引：测量报告（#293）

_Generated: 2026-12-07（实测数据见下文各节；生产侧只读，副本侧建索引）_

## 结论（先给结论）

**测量达标，建议在获批后建索引；本轮不执行任何 DDL。** 当前无 `date` 前导索引时，
两个消费查询分别为 **382.9 ms**（catch-up 60 会话截面）与 **500.7 ms**（freshness），
均为全表扫描。整表副本实测：加 `date` 索引后变为 **105.7 ms（3.1×）** 与
**0.032 ms（约 1.6 万×，Index Only Scan）**；索引本身仅 **75 MB**、构建 **4.66 s**
（11.09M 行）；写成本实测 20 万行批量插入 **1513 → 1811 ms（+19.7%）**，
按每日新增约 4.5k 行折算约 **+7 ms/日**，相对现有唯一索引维护可忽略。

判断：读收益真实且索引代价小；但两条查询都不是用户面向的热路径（catch-up 小时级、
freshness 900 s 缓存），所以也**不紧急**。按计划纪律：**生产
`CREATE INDEX CONCURRENTLY (date)` 需 owner 另行批准**；本报告只完成测量与迁移形状设计。

## 1. 目标查询与现状

| 消费方 | 查询形状 | 频率 |
| :--- | :--- | :--- |
| `apps/catchup/detectors.py`（OHLCV 截面缺口检测） | `WHERE date BETWEEN w0 AND w1 GROUP BY date`，窗口 = 最近 60 个 SSE 交易日 | 每次 catch-up 检测（小时级） |
| `apps/analytics/freshness.py:_probe_stock_ohlcv` | `ORDER BY date DESC LIMIT 1` | 900 s 缓存 + 按需 |

索引现状（`pg_index`，只读查询）：

```
markets_ohlcv_asset_id_date_69e4c730_uniq  UNIQUE (asset_id, date)
markets_ohlcv_pkey                         UNIQUE (id)
```

`unique_together('asset','date')` 只给 `asset_id` 前导顺序；对 `date` 单列的
范围/排序没有任何可用边界 —— 两条查询都是 `Parallel Seq Scan`。

## 2. 生产实测（只读，2026-12-07）

环境：`finance_analysis`，`reltuples ≈ 10,948,711`，总大小 2657 MB（heap 1612 MB）。
窗口：**2026-09-04 .. 2026-12-04**（SSE 最近 60 个交易日，实时取自
`markets_exchangetradingcalendar`）。

### ① catch-up 截面计数（60 会话）

```
Finalize GroupAggregate  (actual time=313.0..365.5 rows=60)
  ->  Parallel Seq Scan on markets_ohlcv  (actual time=4.1..270.0 rows=58989 loops=3)
        Filter: ((date >= $0) AND (date <= $1))
        Rows Removed by Filter: 3638803
Buffers: shared hit=206490
Execution Time: 382.943 ms
```

### ② freshness 最新日期

```
Limit  (actual time=454.4..500.5 rows=1)
  ->  Gather Merge
        ->  Sort  (Sort Key: date DESC, Sort Method: top-N heapsort)
              ->  Parallel Seq Scan on markets_ohlcv  (actual time=1.5..312.0 rows=3697792 loops=3)
Buffers: shared hit=206452
Execution Time: 500.665 ms
```

两条查询都扫满了整表（~10.9M 行 / ~206k buffers），与「无 date 前导索引」的
预期一致。注意：**当前绝对延迟并不高**——这是本报告给出 no-action 的主要依据。

## 3. 副本实测（整表拷贝，索引前后对比）

方法：`pg_dump -Fc -t markets_ohlcv`（schema+data+既有两个索引）恢复到 scratch 库
`ohlcv_index_probe`，`ANALYZE` 后先测基线，再 `CREATE INDEX (date)` 重测；
插入成本用两张 20 万行的对照表（均含 `(asset_id,date)` 唯一索引，B 额外含 `date` 索引）
在副本上同批插入计时。**生产表本身从未被写入或建索引。**

（数字见下节表格，取自 `/tmp/p6_replica.log`。）

副本规模：**11,093,376 行**（整表 `pg_dump -Fc -t markets_ohlcv` → `pg_restore`，含
原有两个索引；因单表 dump 不带 `markets_asset`，恢复时 FK 约束未能建立——只影响
参照完整性，不影响访问路径与统计，故不修正）。`ANALYZE` 后测基线。

### 查询前后对比

| 查询 | 无 date 索引 | 有 date 索引 | 变化 |
| :--- | :--- | :--- | :--- |
| ① catch-up 截面（60 会话，177k 行） | 328.2 ms（Parallel Seq Scan，170k buffers） | **105.7 ms**（Bitmap Index Scan → Bitmap Heap Scan，8.9k buffers） | 3.1× |
| ② freshness（最新日期） | 515.9 ms（Seq Scan + top-N heapsort） | **0.032 ms**（Index Only Scan Backward） | ~16,000× |

### 建索引与插入成本

| 项 | 数值 |
| :--- | :--- |
| `CREATE INDEX (date)` 全量构建耗时 | 4,658 ms（11.09M 行） |
| 索引大小 | **75 MB** |
| 20 万行批量插入：仅既有唯一索引 | 1,513.3 ms（1,259,009 buffers） |
| 20 万行批量插入：+ date 索引 | 1,810.8 ms（1,659,079 buffers） → **+19.7%** |

每日增量口径：`sync_daily_a_shares` 约 4.5k 行/日 ≈ 上表批量的 1/44，
折算 **+~7 ms/日**。`CREATE INDEX CONCURRENTLY` 的生产构建预算按副本的
4.66 s × 约 1.5（并发写下的额外 I/O 与等待）估算，运维窗口 ~10 s 量级。

## 4. 建议

- **测量达标，建议推进**：读路径收益明确（3.1× 与 ~16,000×）、索引小（75 MB）、
  构建快（4.66 s 副本全量）、写增量可忽略（~7 ms/日）。三条查询都不是热路径，
  因此**不紧急**，但也没有理由长期保留全表扫描。
- **生产 DDL 需 owner 另行批准**（本轮不执行）。获批后的迁移形状：
  `SeparateDatabaseAndState` 包装 `django.contrib.postgres.operations.AddIndexConcurrently`
  （参照 `apps/analytics/migrations/0016/0017` 的非原子纪律），索引名建议
  `markets_ohlcv_date_idx`；应用前后各跑一次本报告的 §2 查询留档。
- **`markets_ohlcv` 上还需同时考虑**：`unique_together('asset','date')` 已提供
  `asset_id` 前导路径；新增 `(date)` 单列索引与它互补，不冗余。
- 本报告的测量脚本随 PR 描述给出，生产只读部分可随时复算。

## 5. 复算命令

```bash
# 生产只读（EXPLAIN ANALYZE，无写入）
bash /tmp/p6_measure_prod.sh
# 副本（创建 scratch 库 + 整表拷贝 + 建索引对比）
bash /tmp/p6_measure_replica.sh
```

（脚本内容随 PR 描述给出；`/tmp` 路径为本次运行的机器状态。）
