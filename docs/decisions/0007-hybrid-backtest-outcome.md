# 0007: Hybrid backtest outcome (protocol: decision 0006)

## Result
Neither candidate passed all gates on the 13 unscored windows (d_1438 to d_1801).
MA28 remains the reference and the forecaster to ship. The holdout (d_1914 to d_1941)
was not used, because no candidate passed. Thresholds were not changed after the run.

| Gate | hybrid_a | hybrid_b |
|---|---|---|
| MAE (1% and 10 of 13 windows) | failed: +0.89%, 13/13 | passed: +1.33%, 12/13 |
| Bootstrap CI excludes 0 | passed | passed |
| Mean RMSSE <= MA28 | passed: 0.6948 vs 0.6959 | failed: 0.6987 |
| Bias within 0.02 of MA28 | failed: overall -0.0266, routed -0.0620 | failed: -0.0283, -0.0620 |
| Segments | passed | passed |
| Worst window | passed | passed |

## Observations
- Common-mask coverage was 99.7% to 99.99%. Only series with no history were excluded.
- hybrid_a beat MA28 on MAE in all 13 windows, but by under 1%, and it under-forecasts more
  than MA28 (routed-series bias -0.0436 against +0.0184).
- hybrid_b's MAE gain comes mostly from MA14, which lost to MA28 on RMSSE in all 13 windows.
- The past_only model alone lost to MA28 on MAE in 12 of 13 windows.
- This is a backtest on earlier data, not a forward test. Two candidates, no multiplicity correction.

## Consequences
- MA28 ships. The gain of hybrid_a does not justify a training pipeline and the extra under-forecasting.
- Any new candidate (for example a weekday index, error-based safety stock, or features ending
  at t-1) needs its own pre-written protocol. These 13 windows are now used for decisions.
- The holdout stays reserved for one final check of one frozen candidate.