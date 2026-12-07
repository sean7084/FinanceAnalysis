# Sensitivity grid `2df8eb39e422`

Panel starts: 2020-01-02, 2021-01-04. End: 2023-12-31. Blocks: 3. Baseline arm: `rule`.
Pre-registration: `docs/reports/preregistration/etf-icir-verdict-2026-12-08-rev3.md` (sha256 2df8eb39e422).

| arm | panel start | median Sharpe | positive blocks | maxDD median | legs won | passed |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- |
| rule | 2020-01-02 | 0.0117 | 66.67% | 24.87% | - | no |
| lgb-veto | 2020-01-02 | -0.5149 | 33.33% | 29.21% | lose/lose/lose | no |
| lstm-veto | 2020-01-02 | -0.5728 | 33.33% | 26.66% | lose/lose/win | no |
| rule | 2021-01-04 | -0.1366 | 33.33% | 21.61% | - | no |
| lgb-veto | 2021-01-04 | -0.1217 | 33.33% | 23.20% | win/win/win | yes |
| lstm-veto | 2021-01-04 | -0.5256 | 0.00% | 22.04% | lose/lose/win | no |

## Replication

- `lgb-veto`: passed in **1/2** panel start(s). Not reproduced across contexts.
- `lstm-veto`: passed in **0/2** panel start(s). Not reproduced across contexts.

## Pre-registered ICIR verdict (#136)

Primary criterion is REJECT-not-select: an arm must clear Newey-West t >= 2.0 AND mean daily IC > 0 on a panel start to avoid rejection. Clearing it selects nothing. The block-median table above is a robustness view and carries no adjudication authority.

Frozen constants: NW_LAG=20, T_MIN=2.0, SHARPE_CI_Z=1.96. Autocorrelation is handled by Newey-West, not by inflating the threshold; the choice is pre-registered.

| arm | panel start | n ICs | mean IC | NW t | naive t | avoids rejection | Sharpe gate |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| rule | 2020-01-02 | 950 | -0.0134 | -0.3396 | -1.1846 | no | pass |
| lgb-veto | 2020-01-02 | 950 | 0.0017 | 0.0627 | 0.2142 | no | fail |
| lstm-veto | 2020-01-02 | 950 | 0.0124 | 0.3801 | 1.4029 | no | fail |
| rule | 2021-01-04 | 707 | -0.0595 | -1.3381 | -4.6206 | no | fail |
| lgb-veto | 2021-01-04 | 707 | -0.0140 | -0.4656 | -1.5459 | no | fail |
| lstm-veto | 2021-01-04 | 707 | 0.0242 | 0.8940 | 2.9094 | no | fail |

### Paired differences vs baseline (same blocks, same days)

- `lgb-veto@2020-01-02`: shared=950 arm-only=0 baseline-only=0 mean diff=0.0151 NW t=0.2792
- `lgb-veto@2021-01-04`: shared=707 arm-only=0 baseline-only=0 mean diff=0.0455 NW t=0.7968
- `lgb-veto` random-effects pool across 2 start(s): pooled=0.0295 SE=0.0393 tau2=0.0000 I2=0.0000
- `lstm-veto@2020-01-02`: shared=950 arm-only=0 baseline-only=0 mean diff=0.0258 NW t=0.4325
- `lstm-veto@2021-01-04`: shared=707 arm-only=0 baseline-only=0 mean diff=0.0837 NW t=1.7314
- `lstm-veto` random-effects pool across 2 start(s): pooled=0.0607 SE=0.0375 tau2=0.0000 I2=0.0000

Heterogeneity caveat, frozen: when tau2 dominates, pooling cannot manufacture independence. A large I2 means the starts measure different things, and the pooled number describes that heterogeneity rather than sharpening one common effect. tau2 and I2 are reported above for exactly this reason.

