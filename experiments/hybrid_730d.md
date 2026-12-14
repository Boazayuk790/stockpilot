# Controlled hybrid forecasting experiment (730d)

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
| 1 | d_1802 to d_1829 | 853,272 | 3,259 | lgbm_planned | 1.0233 | 0.7064 | -0.0457 |
| 1 | d_1802 to d_1829 | 853,272 | 3,259 | hybrid | 0.9921 | 0.6915 | -0.1293 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | moving_average_14 | 1.0319 | 0.7353 | -0.0913 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | moving_average_28 | 1.0334 | 0.7301 | -0.0697 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | lgbm_planned | 1.0735 | 0.7470 | -0.0522 |
| 2 | d_1830 to d_1857 | 853,496 | 3,358 | hybrid | 1.0274 | 0.7340 | -0.0885 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | moving_average_14 | 1.0394 | 0.7409 | -0.0194 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | moving_average_28 | 1.0458 | 0.7375 | -0.0002 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | lgbm_planned | 1.0612 | 0.7495 | -0.0344 |
| 3 | d_1858 to d_1885 | 853,720 | 3,441 | hybrid | 1.0345 | 0.7404 | -0.0485 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | moving_average_14 | 1.0381 | 0.7481 | -0.0286 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | moving_average_28 | 1.0411 | 0.7405 | -0.0064 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | lgbm_planned | 1.0497 | 0.7494 | -0.0172 |
| 4 | d_1886 to d_1913 | 853,720 | 3,503 | hybrid | 1.0246 | 0.7456 | -0.0453 |

## Equal-weight summary across windows

| Forecast | Mean MAE | Mean RMSSE | Mean bias | Mean absolute bias | MAE wins vs MA28 | RMSSE wins vs MA28 |
|---|---:|---:|---:|---:|---:|---:|
| moving_average_14 | 1.0295 | 0.7299 | -0.0646 | 0.0646 | 4 / 4 | 0 / 4 |
| moving_average_28 | 1.0339 | 0.7246 | -0.0387 | 0.0387 | 0 / 4 | 0 / 4 |
| lgbm_planned | 1.0519 | 0.7381 | -0.0374 | 0.0374 | 0 / 4 | 0 / 4 |
| hybrid | 1.0196 | 0.7279 | -0.0779 | 0.0779 | 4 / 4 | 0 / 4 |
