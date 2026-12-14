# Controlled hybrid forecasting experiment (365d)

## Method

- MA14 and MA28 are moving-average baselines.
- Hybrid uses LightGBM planned-price forecasts for regular/high-demand
  series and MA14 for all other series.
- Routing profiles use the last 365 training days only.
- Every forecast is evaluated on exactly the same scored cells.
- RMSSE is the existing unweighted per-series metric.
- Four chronological 28-day windows; no tuning.
- Final holdout d_1914 to d_1941 remains untouched.
- Caution: MA14, the routing rule and the planned-price configuration were chosen
  after reading diagnostics on these same four windows. Results here are
  optimistic and are not a clean out-of-sample test.
- Scored cells are those where all four forecasts exist, so MA28 scores can differ
  slightly from model_365d.md, which also required seasonal naive and every
  LightGBM configuration.

## Results by window

| Window | Days | Scored cells | Routed series | Forecast | MAE | RMSSE | Bias |
|---|---|---:|---:|---|---:|---:|---:|
| 1 | d_1802 to d_1829 | 853,272 | 3,259 | moving_average_14 | 1.0088 | 0.6953 | -0.1190 |
| 1 | d_1802 to d_1829 | 853,272 | 3,259 | moving_average_28 | 1.0154 | 0.6901 | -0.0783 |
| 1 | d_1802 to d_1829 | 853,272 | 3,259 | lgbm_planned | 1.0246 | 0.7070 | -0.0496 |
| 1 | d_1802 to d_1829 | 853,272 | 3,259 | hybrid | 0.9925 | 0.6915 | -0.1324 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | moving_average_14 | 1.0319 | 0.7353 | -0.0913 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | moving_average_28 | 1.0334 | 0.7301 | -0.0697 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | lgbm_planned | 1.0723 | 0.7465 | -0.0519 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | hybrid | 1.0279 | 0.7342 | -0.0849 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | moving_average_14 | 1.0394 | 0.7409 | -0.0194 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | moving_average_28 | 1.0458 | 0.7375 | -0.0002 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | lgbm_planned | 1.0628 | 0.7493 | -0.0425 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | hybrid | 1.0370 | 0.7407 | -0.0530 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | moving_average_14 | 1.0381 | 0.7481 | -0.0286 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | moving_average_28 | 1.0411 | 0.7405 | -0.0064 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | lgbm_planned | 1.0495 | 0.7494 | -0.0099 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | hybrid | 1.0256 | 0.7457 | -0.0403 |

## Equal-weight summary across windows

| Forecast | Mean MAE | Mean RMSSE | Mean bias | Mean absolute bias | MAE wins vs MA28 | RMSSE wins vs MA28 |
|---|---:|---:|---:|---:|---:|---:|
| moving_average_14 | 1.0295 | 0.7299 | -0.0646 | 0.0646 | 4 / 4 | 0 / 4 |
| moving_average_28 | 1.0339 | 0.7246 | -0.0387 | 0.0387 | 0 / 4 | 0 / 4 |
| lgbm_planned | 1.0523 | 0.7380 | -0.0385 | 0.0385 | 0 / 4 | 0 / 4 |
| hybrid | 1.0208 | 0.7280 | -0.0777 | 0.0777 | 4 / 4 | 0 / 4 |
