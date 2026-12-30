# 0014: Confirmation of twice-weekly ordering (the last reorder test)

Status: accepted. Committed before the run. Run once.

## Why
0013 failed the weekly rule. Exploration on d_710 to d_1073 suggested ordering twice a week.
That setting was chosen after seeing results, so it needs a test on other days.

## Frozen comparison
- Current: rule B of 0013, checks weekly, 3 buffer days.
- Candidate: rule B, checks on days 1 and 4 of each week, 4 buffer days. The review period is
  the longest gap, 4 days. No run-out warning in either.
- Lead time 7 days. Forecast, stock, lost sales and warm-up as in 0013 and its amendment.

## Days
History d_318 to d_345, simulation d_346 to d_709, first 28 days not measured. Series: at least
one sale in the history. d_345 to d_709 were read before only to group products and to start
forecasts, and were training history for models. Nothing was scored on them.

## Pass marks (both must hold)
1. The candidate loses at least 15% less demand than current.
2. The candidate holds no more average stock than current.
Orders are reported. No setting changes after the run. This is the last reorder test.

## Limits
M5 is not this shop, and this is an earlier period with fewer products on sale. It assumes the
supplier accepts two orders a week. A pass does not change the failure recorded in 0013.

## Result
The candidate PASSED. Simulated figures: experiments/reorder_confirm_0014.md. The app still orders weekly.
