# 0006: Evaluation protocol for the direct model (frozen before any run)

Status: approved by the project owner on 2026-12-17. No number below changes after this
point. A later change is written as an amendment with a reason, and any run it affects is
marked invalid for pass/fail.

## Why

The first LightGBM and the hybrid did not beat the 28-day moving average (MA28) on RMSSE and
bias. Diagnostics showed the model's gap to MA28 shrinking from +5.0% to -1.6% across the
four horizon weeks. Its features end 28 days before each target day, so they are stalest
where it loses. This is a hypothesis, and the experiment below tests it. MA14, the routing
rule and the planned-price choice were selected on the four old windows, so those windows
can no longer be used for pass/fail decisions. They informed hypotheses and design only.

## Windows

- 13 windows of 28 days, d_1438 to d_1801, expanding training from d_1.
- No forecast has been scored on them before.
- This is a backtest on earlier data, not a forward test.
- The four old windows (d_1802 to d_1913) are never used for a pass/fail decision.
- Holdout d_1914 to d_1941: see "Holdout".

## Frozen candidates

1. `ma28`: the 28-day moving average (existing code).
2. `ma28_adjusted`: MA28 with a weekday profile and a bias correction, both fitted on
   training days only.
   - Weekday factor: per demand and volume segment, the mean sales on each weekday divided
     by the mean over all days, over on-sale cells of the last 56 training days, normalised
     so the seven factors average 1.
   - Bias factor: per segment, sum of actual divided by sum of forecast, where the forecast
     is MA28 with weekday factors computed at origin-28 for the 28 days before the origin.
     Clipped to [0.5, 2.0].
   - Forecast = MA28 x weekday factor x bias factor.
3. `hybrid`: the existing hybrid, run for the record only. It cannot pass or fail.
4. `direct_past`: the direct model with past-only prices. This is the candidate.
5. `direct_planned`: the direct model with planned prices, for reference only. It cannot
   pass or fail, and is not usable in production until StockPilot stores planned prices.

## Direct model design (frozen)

- One global LightGBM per window, Tweedie variance power 1.1, 300 rounds, learning rate
  0.05, 63 leaves, min 100 rows per leaf, seed 42, deterministic (the earlier settings).
- One row per series, origin and horizon day h (1 to 28). Every feature uses data up to the
  origin only, except calendar fields of the target day, which are published in advance.
- Features:
  - on-sale means of the last 7, 14, 28 and 56 days ending at the origin, with counts;
  - the mean of the last 4 and last 8 same-weekday on-sale days before the origin;
  - the last on-sale value, and days since the last sale;
  - horizon day h;
  - target-day weekday, month, event flag and SNAP flag for the series' own state;
  - department and store as categories, no item ID;
  - past-only price: the price of the last finished week and its change against 4 weeks
    earlier. `direct_planned` adds the target-week price and its change.
- Missing values stay NaN. Predictions are clipped at zero.
- No tuning on any window.

## Compute plan (estimates, unmeasured)

- Using all series, every origin and 28 horizons would give about 28 times the current rows.
- Training sample: 5,000 series drawn with seed 42, stratified by demand and volume segment
  in proportion to segment size at the window's origin, from series with at least one
  on-sale day in the last 365 training days. Origins every 7 days over the 365 days before
  the window, all 28 horizons, on-sale cells only. About 7M rows.
- Scoring covers every eligible series. The sampling is documented in the run report.
- Before the 13-window run, one window is run to measure time and peak memory. If it takes
  more than 15 minutes per configuration or more than 5 GB, the run stops and the sample
  size is reduced once, with the new value recorded here as an amendment before any scoring.
- The estimated total is about 2 hours for both direct configurations across 13 windows.

## Scored cells

A cell is scored if the series is on sale on that day and every candidate has a forecast
there. The set is built once per window, before scoring, and is identical for every metric
and candidate. RMSSE scales use training days only (existing code).

## Segments

Segments are demand type x volume tier, from the last 365 training days of each window.
On the 13 windows, a training-only profile showed four large segments (regular/high,
intermittent/high, medium and low) with about 3,000 to 10,000 series and at least 80,000
on-sale cells in every window. The `no_sales` segment (161 to 414 series) reaches 10,000
cells in only 3 of 13 windows. `no_history` is smaller still.

- A segment is binding if it has at least 10,000 scored cells and at least 100 series in
  every one of the 13 windows. The four large segments are expected to qualify.
- Non-binding segments are reported in full and cannot fail the experiment.
- Known risk: on the old windows the model forecast demand for `no_sales` series (+86% MAE
  against MA28). It does not fail the protocol, but it is a product defect to review.

## Pass criteria (all must hold; means are equal-weight across the 13 windows)

| # | Criterion | Rule for `direct_past` |
|---|---|---|
| 1 | MAE | At least 1% below `ma28` and below `ma28_adjusted`, and better than `ma28` in at least 9 of 13 windows |
| 2 | RMSSE | Mean no worse than `ma28` and `ma28_adjusted` |
| 3 | Segments | No binding segment more than 2% worse than `ma28` on pooled MAE |
| 4 | Bias | Mean absolute bias at most `ma28`'s plus 0.01 |
| 5 | Weekday bias | For each of the seven weekdays, the mean across the 13 windows of the absolute bias is at most `ma28`'s plus 0.01. The per-window table is shown but not judged |
| 6 | Inventory | At least 2% less average stock than `ma28` and `ma28_adjusted` at 95% fill rate, in at least 9 of 13 windows |

Everything else (RMSE, MASE, WAPE, per-horizon tables) is reported, not judged.

## Experimental assumptions for the inventory simulation

These are experimental assumptions chosen to compare forecasters on equal terms. They are
not proven business requirements, and StockPilot's real values may differ.

- Fill-rate target: 95%.
- Lead time 7 days and review period 7 days.
- Initial cover: on-hand stock at day 1 equals the forecaster's own 14-day forecast demand
  at the origin, with no safety stock.
- Required saving: at least 2% less average stock at equal fill rate.
- Holding cost: 1 relative unit per unit-day.
- Safety stock error window: the 28 days before the origin.
- Safety multiplier grid: k from 0 to 3.0 in steps of 0.25.

## Inventory simulation (identical for every forecaster)

- Demand proxy: observed sales on on-sale days.
- Orders are placed on window days 1, 8, 15 and 22. Order-up-to level = forecast demand for
  the next 14 days + safety stock. No order is counted after the window ends.
- Safety stock = k x sqrt(14) x the forecaster's own daily RMSE on the 28 days before the
  origin (backcast from origin-28).
- Each forecaster is simulated on the fixed k grid. Average stock is compared by
  interpolation at a 95% fill rate, computed on validation cells.
- Reorder-quality outputs: fill rate, stockout days, average stock, and the share of
  review days where the order quantity differs from `ma28`'s by more than 20%.
- No input is tuned per forecaster.

## Limits of the inventory simulation

- M5 records sales, not demand. Sales are censored when stock runs out, so true demand is
  higher on those days and the data cannot show it.
- M5 has no stock levels, lead times, costs, shelf life, substitution or supplier minimums.
  The values above are assumptions.
- The simulation compares forecasters under identical rules. Its stock savings are relative
  and simulated. They must never be reported as guaranteed or real-world savings.
- A pass shows that, under these assumptions, the model needs less stock at the same
  simulated fill rate. It does not show that StockPilot customers would save money.
- Reports of this experiment must say "simulated" next to every stock or cost figure.

## Holdout

d_1914 to d_1941 is used once, only if criteria 1 to 6 all pass, with nothing changed after
seeing it. If any criterion fails, it stays unused and the result is reported as a failure.

## Documented limits

- M5 prices are weekly averages. `planned` assumes known prices that StockPilot may not have.
- "Regular" means ADI below 1.32 only, so it includes erratic series (CV^2 is not used).
- RMSSE is unweighted and dominated by small series.
- M5 is not StockPilot's shop. A pass here needs a check on StockPilot's own data.
- The thresholds were proposed after two earlier experiments, so they are not neutral. They
  are frozen before any run on the 13 windows.

## Amendments before the first run

- Criterion 5 reads as: judge each weekday by its mean across the 13 windows.
- The four old windows are excluded from every pass/fail decision.
- "Initial cover" is defined above as the forecaster's own 14-day forecast demand.
- The `no_sales` segment reaches 10,000 cells in 3 of 13 windows, not 2.
- Experimental assumptions and simulation limits were added as separate sections.