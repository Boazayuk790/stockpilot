# 0005: First learned model (configuration fixed before evaluation)

## Model

- One global LightGBM model for all series, retrained for each window.
- Tweedie objective, variance power 1.1, 300 rounds, learning rate 0.05,
  63 leaves, at least 100 rows per leaf, seed 42, deterministic.
- No tuning against the four evaluation windows.

## Data

- Training rows: on-sale days in the last 365 days before the window. 730 days is a
  second experiment on the same windows.
- Inputs: lags, rolling means and counts, weekday, month, event flag, SNAP,
  department and store. Item ID is not an input.
- Price configurations: no_price, past_only, planned (see 0004).
- Unavailable features stay NaN (LightGBM missing values), never zero.
- Predictions are non-negative.

## Scoring

- The same four windows and cells as the baselines. MAE, RMSSE and bias per window
  and as an equal-weight mean.
- Bias = sum(forecast - actual) / sum(actual). Positive means over-forecasting.
- Primary comparison: RMSSE and bias against the 28-day moving average.
- A worse result is reported as it is. The holdout (d_1914 to d_1941) is not used.