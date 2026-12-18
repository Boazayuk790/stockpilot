# 0009: Direct model outcome (protocol: decision 0008)

## Result
`direct_past` failed the protocol on the 13 earlier windows (d_1074 to d_1437). MA28 remains
the forecaster to ship. The holdout (d_1914 to d_1941) was not used. No threshold, window or
rule was changed after the run. Report: `experiments/direct_backtest_d1074_d1437.md`
(run at commit 45578c8, clean tree, one pass).

| # | Criterion | Result | Detail |
|---|---|---|---|
| 1 | MAE | failed | +1.86% vs ma28, +0.83% vs ma28_adjusted (needs 1%), wins 13/13 vs ma28 |
| 2 | RMSSE | failed | mean 0.6690 vs ma28 0.6671 and ma28_adjusted 0.6651 |
| 3 | Segments | failed | intermittent / low +11.29% vs ma28 on pooled MAE (limit 2%) |
| 4 | Bias | passed | mean absolute bias 0.0215 vs ma28 0.0308 |
| 5 | Weekday bias | passed | worst weekday 7: 0.0342 vs ma28 0.0326 (+0.01 allowed) |
| 6 | Inventory | failed | 2% simulated saving in 8/13 windows vs ma28, 6/13 vs ma28_adjusted (needs 9) |

## Observations
- The model beat MA28 on MAE in every window, but its gain over ma28_adjusted is only 0.83%.
  Weekday and bias corrections capture much of the improvement at far lower cost.
- Low-volume intermittent series are forecast worse than by MA28 (+11.29% pooled MAE). The
  known risk in 0008 also appeared: no_sales / low is worse (0.2186 vs 0.1498).
- Bias and weekday bias are better than MA28's.
- Limit of the inventory criterion: in several windows no safety multiplier on the 0 to 3.0
  grid reached a 95% fill rate for ma28 or ma28_adjusted (shown as n/a). Under the frozen
  reading those windows are not wins for the model. This did not decide the verdict, because
  criteria 1, 2 and 3 failed independently, but criterion 6 partly measures grid coverage.
- This is an earlier historical backtest, not a prospective test. Stock figures are simulated.
- Cost: each fit took 51 to 69 s and peaked at 3.01 GB, inside the 15 minute and 5 GB limits.
  The sample size of 5,000 series was not changed.

## Consequences
- MA28 ships. A direct model does not justify a training pipeline on this evidence.
- ma28_adjusted is a cheap candidate worth its own pre-written protocol on StockPilot data.
- A grid reaching higher safety multipliers should be fixed in any future inventory protocol.
- Any new candidate needs a new protocol. d_1074 to d_1437 are now used for decisions.
- The holdout stays reserved for one final check of one frozen candidate.