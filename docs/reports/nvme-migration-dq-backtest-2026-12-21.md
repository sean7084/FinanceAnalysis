# NVMe 迁移前后对比：#138 DQ 冷读与回测探针（2026-12-21）

Question: #139 closed 2026-12-14 时，owner 把 #138 的剩余冷读成本路由到「数据库迁移至 SSD」。
本日报价该迁移的实测效果。迁移本身（HomeServer `docs/runbooks/nvme-fastmirror.md`）：
PGDATA 从 `DefaultMirror/psql`（SAS HDD 池）迁到 NVMe ZFS 池 `FastMirror/psql`（**单盘** Samsung
PM9A1 512GB，PCH SLOT4；CPU SLOT6 双盘卡盘位 PCIe 报错 → owner 决定单盘无 mirror），
原生 Redis 同日迁到 `FastMirror/redis`，PG 调优三件套同窗口生效
（`random_page_cost=1.1`、`effective_io_concurrency=200`、`wal_compression=on`）。
PG 切换停机 7 秒（2026-12-21 16:47:19→16:47:26 UTC，干净 shutdown → 无 WAL replay），
数据目录路径不变（`/DefaultMirror/psql`，新数据集挂载其上）；旧数据集
`DefaultMirror/psql` 保持 `mountpoint=legacy` 原样保留作回滚。

## Method

同窗口、同 flags、同顺序，冷对冷 / 热对热：
- HDD 基线：2026-12-21 13:16–13:31 UTC，NAS 12:54 重启后真冷（ARC 0.34 GiB）。
- NVMe 复测：2026-12-21 16:49–17:05 UTC，NAS 16:48 重启后真冷。
- `manage.py validate_data_quality --effective-universe-only`；6m = 2026-05-01..2026-11-06，
  2y = 2024-11-06..2026-11-06。每窗口先 cold（每侧第一跑，仅此一格真冷），6m 随后一次，
  再 warm ×3 交替。`phase_timings` 取自各自 `metadata.json`；wall clock 为命令整体耗时。
- 回测探针：`run_core_backtest_matrix --start-date 2026-10-01 --end-date 2026-11-06 --variants top-n
  --sources lightgbm --execute-inline --chunk-trading-days 60 --lightgbm-inference-backend cpu_serial`，
  22 交易日 × 9 配置，共享信号缓存；两侧各建 9 条 BacktestRun（HDD runs 2290–2298；
  NVMe `nvme_nvm_bt_probe`）。
- `replay_decision_day` 单日窗口不可用（18 条 run 全 FAILED：Not enough OHLCV data）——不是基线。

## DQ per_asset_scans（秒；wall 在括号内）

| 窗口 | 模式 | HDD | NVMe | Δ |
| :--- | :--- | ---: | ---: | ---: |
| 2y | **真冷** | **421.24** (480) | **72.20** (100) | **−83% / −79% wall** |
| 2y | warm ×3 | 60.41 / 61.01 / 58.36 (80–84) | 49.03 / 54.89 / 57.82 (67–80) | 中位 −9% |
| 6m | second-touch | 17.11 (28) | 11.99 (20) | −30% |
| 6m | warm ×3 | 15.88 / 16.43 / 15.05 (25–27) | 12.45 / 15.72 / 12.78 (21–26) | 中位 −20% |

分量（2y 真冷）：`per_asset_prefetch` 406.97 → 60.09；`per_asset_loop_body` 14.27 → 12.11。
`universe_and_audit_writes` 36.07 → 6.18；`null_field_scans` 4.97 → 3.44；`default_bucket_scans` 2.0 → 1.79。
2y warm：prefetch 43.9–44.1 → 35.9–42.4，loop_body 16.3–17.1 → 13.1–16.2（Python 主体不变）。

## 回测探针

| | HDD | NVMe | Δ |
| :--- | ---: | ---: | ---: |
| wall（9/9 COMPLETED） | 952 s | **522 s** | **−45%（1.82×）** |

## 解读

- **#138 的冷读成本基本消除**：2y 真冷 per_asset 421→72 s，NVMe 的「冷」已接近 HDD 的「热」（60 s）。
  残余 72 s 里 loop_body 12 s 是 Python，prefetch 60 s 是首读 + 解包/物化的固定工作，不再由盘决定。
- warm 收益小（−9%）是预期的：热态主要落在 `shared_buffers` 8GB / page cache 与 Python 侧，
  与存储介质弱相关；`loop_body` 几乎不变佐证这一点。
- 回测探针 −45%：每个 build 周期的随机读（预测 map 构建 ~98% 成本）受益最大。
- 口径注意（沿用 2026-12-10 报告）：本侧每窗口只有第一格是真冷；HDD 冷端（421 s）比 12-10 的冷端
  （134.82 s）更冷，因为本次是整机重启后的全冷（ARC + page cache 空）。两侧各自「重启后第一跑」，
  可比的是冷对冷与热对热，不跨温度比较。
- 迁移后的调优三件套与存储变更同窗口生效（owner 决定），效果未拆分归因。

## Provenance

- 原始产物（gitignored）：`reports/nvme_hdd_{2y_cold,6m_second,2y_warm1..3,6m_warm1..3}/metadata.json`、
  `reports/nvme_nvm_{2y_cold,6m_second,2y_warm1..3,6m_warm1..3}/metadata.json`、
  `reports/nvme_hdd_bt_probe/`、`reports/nvme_nvm_bt_probe/`。
- 脚本：`tmp/nvme_baseline.sh`（HDD）、`tmp/nvme_after_baseline.sh`（NVMe）、`tmp/nvme_bt_probe.sh`（探针）。
- 迁移 runbook：HomeServer `docs/runbooks/nvme-fastmirror.md`。
