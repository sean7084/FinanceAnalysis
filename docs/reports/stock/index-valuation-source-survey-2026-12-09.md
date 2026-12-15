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

---

## Addendum 2026-12-15 — full interface enumeration + live coverage probe

The original survey checked `index_dailybasic` against its documentation and our stored rows,
plus two free alternatives; it did **not** enumerate the rest of TuShare's index family or
re-probe the live full-list coverage. The owner challenged that gap; this addendum closes it.
Every number below is a live API probe on 2026-12-15 unless marked otherwise.

### What the 指数专题 (doc_id=93) actually contains

| interface | valuation fields? | coverage / gate | verdict for our 299 |
| :--- | :--- | :--- | :--- |
| `index_dailybasic` (128) | pe, pe_ttm, pb, turnover, mv | **38 codes live on 20261211** — not the doc's ~9 nor the MCP description's 6; our token has access | 20/299 overlap; thematic CSI still empty |
| `sw_daily` (327) | **pe, pb**, float_mv, total_mv | 申万 `.SI` family (~439 codes); 5000 points; **our token: 40203 no permission** | 0/299 (mapping has no `.SI` codes) |
| `ci_daily` (308) | none (OHLCV + vol/amount) | 中信 `.CI` family | no valuation to offer |
| `idx_factor_pro` (358) | none (~90 technical factors) | 大盘 / 申万 / 中信 | technical only |
| `index_daily`/`weekly`/`monthly`/mins (95/171/172/419/403/420), `index_global` (211), `vix_index` (498) | none | price only | — |
| `index_basic` (94), `index_member`/`index_weight` (96), `etf_index` (386) | none | metadata / membership | — |
| `daily_info` (215), 深圳市场每日交易情况 (268) | market-level stats | whole-exchange, not per-index | not per-index valuation |
| 量化因子库 (485/486/490) | 未核实 | stock-factor library, not probed | out of scope until checked |

### Live coverage vs our mapping (measured)

- `index_dailybasic(trade_date=20261211)` returns **38** distinct codes, including CSI ones
  (`000918/000919/000922/000941/000985/000988/000990/000994/000995/932000/H30184/H30269.CSI`).
- **20 of the 38 are among our 299 mapped codes**; the other 18 are not (e.g. `000300.SH`,
  `000905.SH`, `000852.SH` — suffix variants of indices we map under another code).
- A thematic mapped code (`000859.CSI`) returns **empty** for 20261201–20261211.
- `000985.CSI` (中证全指) has history back to **20150105** — the expanded coverage is not
  forward-only.
- Our DB holds 6 codes / 17,168 rows, last date 2026-10-23. `sync_index_valuation` iterates
  **all** mapped codes (no hardcoded list), so the 6-code state reflects vendor coverage at the
  last sync, not a limit in our code.

### Corrected verdict

1. The original "≈9 broad indices, a product boundary no tier can widen" claim is
   **falsified**: live coverage is 38 and includes CSI codes with deep history. The doc text
   and the MCP tool description are both stale; the local-row count (6) was true of our last
   sync, not of the vendor today.
2. Coverage against our pool is still **20/299 ≈ 6.7%**, far below the 70% floor; the thematic
   CSI codes that make up most of the 188 remain uncovered.
3. New actionable free step: **re-run `sync_index_valuation`** — expected to lift stored
   coverage from 6 to ~20 codes with full history. It is a production write and needs the
   owner's separate yes; nothing was executed in this survey.
4. The purchase / declared-re-baseline decision for the remaining ~279 codes is unchanged.
5. The stale comment at `apps/etf_rotation/features.py` ("only covers six broad indices …
   12%") is corrected in the same PR to cite the measured 20/299.
