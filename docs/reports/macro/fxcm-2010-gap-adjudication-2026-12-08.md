# `fxcm_usdollar` 2010 缺口裁决（#171）

_Generated: 2026-12-08。探测全部只读（`--dry-run`），未写任何行。_

## 背景（2026-12-07 实测）

`macro_macrosnapshot` 共 204 行；`fxcm_usdollar` 在 **2010 年 12 个月全空**，2011 年起
12/12 齐全。同时核对：`cn1y/cn3y/cn10y_yield` 自 2010-01 连续，全表 203/204 行有
`cn10y`（唯一空值是当月，lag-0 语义下属预期）；2026-07 行已由 A5 规范化补入。
即：#171 只剩 2010 这一个洞。

## 探测（两个源分别测）

```bash
# 带 AkShare 回退
manage.py backfill_macro_snapshots --start-date 2010-01-01 --end-date 2010-12-31 \
  --only-fields fxcm_usdollar --dry-run
# 仅 TuShare
manage.py backfill_macro_snapshots --start-date 2010-01-01 --end-date 2010-12-31 \
  --only-fields fxcm_usdollar --dry-run --disable-fallback
```

两次输出一致，12 个月全部：

```
[dry-run] 2010-MM-01 (existing row)
    fxcm_usdollar: (null) -> (null)  [unchanged]
```

**结论：已接入的两个源（TuShare `USDOLLAR.FXCM` 与 AkShare 回退）对 2010 年都不返回数据。**
技术性附注：该命令即使指定 `--only-fields fxcm_usdollar` 仍会尝试装载历史收益率 CSV
（`source_data/CGBYieldCurve_2010to2016.csv` 缺失时报一条 `CommandError` 后继续）——
与本裁决无关，但它是命令层面的一个小噪音，记录在此备查。

## 裁决：声明不可得（不编造、不回填）

1. `MacroSnapshot.fxcm_usdollar` 的 `help_text` 明确：**2010 年全年 NULL 是预期值**，
   无已接入来源覆盖该年（2026-12-08 探测）。
2. DQ 的逐日 NULL 扫描为这一列设**历史起点 2011-01-01**
   （`validate_data_quality.MACRO_FIELD_HISTORY_STARTS`）：2010 的 NULL 不再产生
   `missing_macro_field` 警告，2011 起的任何 NULL 仍照常报告。
3. 测试 `apps/core/tests_macro_fx_floor.py` 钉住该行为（2010 沉默、2011 报告）；
   变异（把起点表清空）→ 测试红，已证。

## 什么会推翻这个裁决

出现可核验的 2010 美元指数来源（例如 TuShare 新增历史字段或有据可查的官方序列）。
届时按 `backfill_macro_snapshots` 的窗口参数回填 2010-01..2010-12 的 12 行，
**需要 owner 单独批准**（生产写）；回填后把 `MACRO_FIELD_HISTORY_STARTS` 的起点改回
2010-01-01 并更新本报告的结论。
