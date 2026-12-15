# 0006: Hybrid backtest protocol (frozen before any scoring)

## Purpose
Test whether a LightGBM/moving-average hybrid beats MA28 on windows never scored before.
Windows d_1438 to d_1801 (13 windows of 28 days, expanding training) are a backtest on
earlier data, not a forward test. The holdout d_1914 to d_1941 is not touched.

## Frozen candidates (past_only prices, 365-day history, decision 0005 settings)
- Reference: MA28 for every series.
- Benchmark: MA14 for every series.
- A (primary): LightGBM past_only where ADI < 1.32 on the last 365 training days, else MA28.
- B (secondary): same routing, MA14 as the fallback.
- No tuning, no bias correction, no change to routing after seeing results.

## Population and mask
- Eligible population: all on-sale cells in the validation windows.
- Common mask: eligible cells where MA28, MA14, LightGBM and both candidates have a forecast.
- Report per window and pooled: coverage (common / eligible), and the series and cells
  excluded, with their count by demand type and volume tier. All gates use the common mask.

## Metrics
MAE, unweighted per-series RMSSE (training-data scale), bias = sum(f - a) / sum(a).
Window score = metric on that window's common mask. Means are equal-weight over 13 windows.
Segments come from the last 365 training days: intermittent = ADI >= 1.32,
low volume = lowest tercile of mean sales.

## Pass gates (candidate must pass all)
1. Mean relative MAE improvement over MA28 >= 1.0%, candidate better in >= 10 of 13 windows.
2. Paired bootstrap, resampling series, 2,000 draws, seed 42, statistic = 1 - sum|err candidate|
   / sum|err MA28| on pooled common cells. The 95% percentile CI must exclude 0.
3. Mean RMSSE <= MA28's.
4. Mean bias no more than 0.02 below MA28's (more negative), overall and on routed series.
5. Intermittent and low-volume segments: pooled MAE no worse than +0.5% vs MA28 and the
   same 0.02 bias limit.
6. No window with MAE more than 1% worse than MA28.

## Rules
- One pass over the 13 windows. No reruns that change anything. A failed run is reported.
- Step 1 (RMSSE by segment on the saved 365d forecasts, old windows) is exploratory and
  cannot change candidates, routing or thresholds.
- Step 4 (inventory simulation) is excluded this round: M5 has censored sales and no
  lead times, stock or costs.
- Holdout: used once, only for one frozen candidate that passes all gates. If A passes it is A,
  else B if B passes. Holdout gate: MAE better than MA28, gates 3 to 5 unchanged.
- Two candidates are tested without multiplicity correction. This is noted in the report.
- Each saved forecast file carries metadata: series IDs, days, config, git SHA, whether the
  working tree was clean, and a SHA-256 fingerprint of the three raw M5 CSV files.
- If neither passes: MA28 stays the reference, MA14 is the simple alternative (caveat:
  chosen on the old windows), and the staleness hypothesis needs a separately approved test.

## Known limits
- Sales are not demand. Planned prices are not stored in StockPilot, so only past_only is valid.
- "High volume" and tercile cutoffs are relative to M5.
