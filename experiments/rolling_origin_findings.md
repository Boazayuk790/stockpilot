# Findings from the rolling-origin evaluation

Hand-written from `rolling_origin.md` (four 28-day windows, 2016-01-04 to 2016-04-24).

## Consistency

- The 28-day moving average has the lowest MAE and RMSSE in all four windows.
- Its MAE is 14 to 16% below seasonal naive in each window. Its range is 1.0154 to 1.0458.
- Seasonal naive beats naive on MAE in every window. On RMSSE each wins two.

## Where each baseline struggles

- Highest MAE: naive and moving average in window 3, seasonal naive in window 4.
- Highest RMSSE: naive in window 3, seasonal naive and moving average in window 4.
- The three worst days of every baseline are all Saturdays or Sundays with no event.
  Mean sales are high on those days and WAPE is mostly not elevated, so volume explains
  much of the absolute error. This was not analysed further.

## Limits

- One season only. No Thanksgiving or Christmas, and window 4 has no event days.
- Event-day performance has not been analysed separately.
- RMSSE is unweighted.
- The final holdout (d_1914 to d_1941) remains unscored.

## Bar for a learned model

Compare on the same four windows and cells. The moving average averages MAE 1.0339 and
RMSSE 0.7246. Use the holdout once, after the model has been chosen.