# Index valuation family (#157) — source survey

_Generated: 2026-12-09. Read-only survey: no database write, no schema change, no purchase.
Every number below is either measured locally or quoted from the vendor/community documentation
named beside it; anything unverified is marked **未核实**._

## What the data layer already has (measured 2026-12-09)

- `IndexValuationDaily` holds **17,168 rows**, first date **2015-01-05**, last **2026-10-23**.
- The ETF mapping references **299 distinct index codes**; only **6** carry any valuation row:
  `000001.SH`, `000016.SH`, `399001.SZ`, `399300.SZ`, `399673.SZ`, `399905.SZ`.
- Coverage is therefore **6/299 = 2.0%**, against the 70% floor — unchanged from the issue.

## Why: the incumbent source covers only the broad indices

TuShare `index_dailybasic` (doc_id=128, the interface the sync uses) states its coverage
explicitly: **上证综指、深证成指、上证50、中证500、中证1000、中小板指、创业板50、创业板指、科创50**
— roughly nine broad indices, history from **2004-01**, **≥2000 积分** required, 3,000 rows per
call. That is the vendor's *product boundary*, not a tier gate: paying for a higher TuShare
tier does not add PE/PB for thematic indices (the documentation lists the same coverage
regardless of points).

## Candidate sources (each measured or documented; unverified items marked)

| source | history depth | coverage | fields | cost / gate | verifiability | verdict for our 299 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| TuShare `index_dailybasic` (current) | 2004-01 → | **≈9 broad indices** (doc 128) | pe, pe_ttm, pb, turnover, mv, shares | 2000 积分 | vendor docs + local rows | **cannot reach 70% at any tier** |
| 中证官网估值, via akshare `stock_zh_index_value_csindex` | **≈近 20 个交易日** (measured by an independent project, fundmate #1407) | 中证系 (`xxxxxx.CSI`) indices per request | P/E1, P/E2, D/P1, D/P2 | free | official csindex.com.cn data | **history too short to backfill**; usable only for **forward accumulation** |
| 韭圈儿 via akshare `index_value_hist_funddb` | long (per its docs) | **≈12 mainstream indices**, keyed by **name**（"大盘成长"等）, not ts_code | 市盈率/市净率/股息率/风险溢价 + 分位带 | free | third-party aggregator, name-keyed | **does not map to our 299 codes** |
| 深交所/上交所指数的自有估值发布 | 未核实 | 深证/上证系列 | 未核实 | free (website) | official exchange publications | **需单独核实**；口径与频率未确认 |
| Wind / Choice / 中证指数公司数据服务 | full history expected | full universe (contract-dependent) | PE/PB/股息率等 | **商业报价，未核实**（需询价） | vendor contract | the only path that plausibly meets 70% **retroactively** |

## What this means for the 70% floor

1. **No free API reaches the floor with history.** The two free historical-ish sources are either
   too short (csindex, ~20 sessions) or keyed to ~12 index *names* (funddb), not to 299 codes.
2. **Forward accumulation is possible but cannot fix the past.** Daily collection from
   `stock_zh_index_value_csindex` would take ~1 year to produce a 250-session window for
   CSI-suffixed indices only — and the mapped set also contains `000xxx.SH` / `399xxx.SZ`
   exchange indices whose PE/PB publication cadence is **未核实**. Even then, the 70% floor
   measured over history would still fail unless the reports are re-baselined to the
   accumulation window (a declared re-baseline, per the issue's acceptance).
3. **A single purchase decision could settle it**, but price, contract terms and exact coverage
   are **未核实** here and would require a vendor quote.

## Recommendation (owner decision; nothing executed)

- If the valuation family is wanted **with history now**: request quotes from Wind / Choice /
  中证指数公司数据服务, and verify that the contract covers the *specific* 299 codes (not only
  CSI family). This is the only path that can satisfy the 70% floor retroactively.
- If a **free forward-only** path is acceptable: register a collection task against the csindex
  source, record its start date in `metadata`, and pre-register a **declared re-baseline** of any
  measurement that would quote valuation features — the historical reports stay invalid for that
  family, exactly as the issue's acceptance requires.
- Otherwise keep #157 **parked**; this survey changes no data and closes nothing.
