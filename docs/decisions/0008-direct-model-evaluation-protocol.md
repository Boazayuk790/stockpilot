# 0008: Evaluation protocol for the direct model on d_1074 to d_1437 (frozen before any run)

Status: approved by the project owner on 2026-12-18. No number below changes after this
point. A later change is written as an amendment with a reason, and any run it affects is
marked invalid for pass/fail.

Supersedes `0006-direct-model-evaluation-protocol.md` (commit b11551d, never run). That
file stays unchanged. It said d_1438 to d_1801 had never been scored. That was wrong:
decision 0007 scored the hybrid there and treats those windows as used for decisions.
`0006-hybrid-backtest-protocol.md` and decision 0007 are also unchanged.
## Why

The first LightGBM and the hybrid did not beat the 28-day moving average (MA28) on RMSSE and
bias. Diagnostics showed the model's gap to MA28 shrinking from +5.0% to -1.6% across the
four horizon weeks. Its features end 28 days before each target day, so they are stalest
where it loses. This is a hypothesis, and the experiment below tests it. MA14, the routing rule and the planned-price choice were selected on d_1802 to d_1913. The
hybrid was then scored on d_1438 to d_1801 (decision 0007). Neither range is used for
pass/fail here. They informed hypotheses and design only.

## Windows

- 13 windows of 28 days, d_1074 to d_1437 (first d_1074 to d_1101, last d_1410 to d_1437),
  expanding training from d_1. In the code this is end_offset = 476 on 1,913 days.
- This is an earlier historical backtest, not a prospective test. All the data already
  existed, and the design and thresholds were chosen knowing the results on other windows.
- d_1438 to d_1801 and d_1802 to d_1913 are never used for a pass/fail decision.
- Holdout d_1914 to d_1941: see "Holdout".

## Verification that these windows were not used before (2026-12-18)

- A text search of tracked and untracked source, report and data-description files found
  no reference to any day from d_1074 to d_1437.
- Git history, all branches: no changed line names those days, and no experiment or ml
  file was ever deleted.
- Every window builder in the code: the default four windows (d_1802 to d_1913), the
  chronological split (d_1886 to d_1913) and the backtest runner (d_1438 to d_1801).
- Every experiment report and saved forecast file names only those ranges.

Not excluded by this check:

- These days were training data for earlier models (365-day and 730-day histories), so
  they shaped fitted models, though nothing was scored on them.
- Early data checks (zero share, first sale day) may have looked at all days. They are not
  forecasts.
- A run that left no file, commit or report cannot be ruled out.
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

Segments are demand type x volume tier, computed for each window from the last 365 training
days before that window's origin only. No profile from any other window is used.

- A segment is binding if it has at least 10,000 scored cells and at least 100 series in
  every one of the 13 windows.
- The binding set is fixed before any model is trained or any forecast is scored. A
  profile-only step counts, per window and segment, the series and the cells where the
  series is on sale (price-based mask) and has an `ma28` forecast. It reads no sales from
  the window and no forecast value. Its output is committed as an amendment to this record
  before the run, and the binding set never changes afterwards.
- No segment is assumed to qualify. Profiles on other windows are not evidence for these.
- Non-binding segments are reported in full and cannot fail the experiment.
- Known risk: on d_1802 to d_1913 the model forecast demand for `no_sales` series (+86% MAE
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
- The thresholds were proposed after two earlier experiments, and carried over unchanged
  from the superseded plan for d_1438 to d_1801, which was written after the hybrid result
  (decision 0007) was known. They are not neutral. They are frozen before any run on
  d_1074 to d_1437.
- A pass here is evidence from earlier data only. It needs a check on StockPilot's own data
  and the single holdout run before anything ships.
## Amendments before the first run

- Criterion 5 reads as: judge each weekday by its mean across the 13 windows.
- "Initial cover" is defined above as the forecaster's own 14-day forecast demand.
- Experimental assumptions and simulation limits are separate sections.
- Windows moved from d_1438 to d_1801 to d_1074 to d_1437, because d_1438 to d_1801 were
  scored in decision 0007.
- Segment profiles are computed per window from training days, and the binding set is fixed
  by a profile-only step before scoring.

- Binding set fixed on 2026-12-18 by the profile-only step (commit 8879a75, report
  `experiments/profile_d1074_d1437.md`, dataset fingerprint
  5be674c1e3cafd663f5bdbb12646a6f27ab307bc96799cc8b445b1648bb94342). It read training-day
  sales and the price mask only, no forecasts and no model.
- Binding segments, with their smallest window (scored cells / scored series):
  intermittent / high 151,900 / 5,425; intermittent / low 232,400 / 8,300;
  intermittent / medium 243,124 / 8,683; regular / high 86,072 / 3,074.
- Not binding, reported in full, cannot fail the experiment: no_sales / low (8,596 cells in
  window 7, below 10,000), regular / medium (28 cells in window 4, none elsewhere) and
  no_history / none (no scored cells).
- Three of the four binding segments are intermittent demand. This set does not change
  after any run.

- Readings fixed before the first model run (2026-12-18, approved by the project owner).
  They fill gaps in this record and change no threshold. They are implemented and tested in
  `inventory_sim.py` and `direct_criteria.py` (commits 58b2bef and 3e47ba9).
  - Inventory: orders are simulated on window days 1, 8 and 15 only, because the order on
    day 22 would arrive on day 29, after the window. Unmet demand is lost, with no
    backorders. Series with no scored cell are left out for every forecaster. An undefined
    error scale means no safety stock. Average stock is end-of-day stock summed over series
    and divided by 28. If no k on the grid reaches the 95% fill rate, that window is not a
    win.
  - Criterion 1: MAE gain is 1 - mean(candidate MAE) / mean(reference MAE), equal weight per
    window, against both ma28 and ma28_adjusted. The 9-of-13 win count applies to ma28 only.
  - Criterion 3: pooled over the 13 windows, as total absolute error over total scored cells
    per binding segment.
  - Criteria 4 and 5: judged against ma28 only, on the absolute value of bias. Criterion 5
    averages each weekday's absolute bias across the 13 windows.
  - Criterion 6: judged against both ma28 and ma28_adjusted. A window is a win only if both
    stock figures exist and the saving is at least 2%.
  - Reorder-quality share (orders differing from ma28's by more than 20%) is reported at
    k = 1.0. It is information only and cannot pass or fail the experiment.
  - direct_planned is scored on forecast metrics only. It gets no inventory simulation, to
    avoid two more model fits per window.
- Error scale for the direct model (option A). Safety stock uses each forecaster's own RMSE
  on the 28 days before the origin. For the direct model that needs a second model per
  window, trained as if the origin were 28 days earlier and forecasting those 28 days. It
  uses the same recipe, parameters and seed 42, with every date shifted back 28 days, so it
  reads nothing from the last 28 training days. Its forecasts are used only for the error
  scale. They are never scored in a criterion.
  - Cost: two fits per window, 26 in total. The one-window measurement covers both fits.
    The limits of 15 minutes and 5 GB apply to each fit. If either fit exceeds them, the
    sample size is reduced once, for both fits and every window, and recorded as an
    amendment before any scoring.
  - Rejected alternative: using ma28's error scale for the direct model. It would credit the
    model with a safety-stock rule it did not earn from its own errors.
- No model has been trained or scored when this amendment is committed.

- Feature readings fixed before the first model run (2026-12-18). They fill gaps in the
  feature list above and change no threshold. They are implemented and tested in
  `direct_rows.py`.
  - Same-weekday means: the mean of the last 4 and last 8 on-sale days that share the
    target day's weekday, counting back from the origin and including it. Off-sale days are
    skipped. A series with none gets NaN.
  - Last on-sale value: the sales on the most recent on-sale day up to the origin. NaN if
    the series has none.
  - Days since last sale: origin day minus the most recent day with sales above 0. 0 means
    it sold on the origin day. NaN if it never sold.
  - Past-only price: the price of the last week that had finished by the origin, and its
    change against the price 4 weeks earlier. `direct_planned` adds the target week's price
    and its change against the week 28 days before the target day.
  - Training origins: the last training day L minus 28, then every 7 days back to L-364 (49
    origins), so every target day is a training day. Cells where the target is off sale are
    not rows. Features are NaN, never zero, when evidence is missing.
  - The origin-28 model for the error scale uses the same rules with every date shifted back
    28 days, and its context holds training days up to L-28 only.
  - Sampling: largest-remainder allocation across segments in proportion to their size
    among eligible series, then a seeded draw inside each segment (seed 42).

- Runner readings fixed before the first model run (2026-12-18). They fill gaps in this
  record and change no threshold. They are implemented in `direct_run.py`.
  - Error scale of `ma28_adjusted`: its backcast is the full `ma28_adjusted` forecaster run
    as of origin-28, with segment labels recomputed from training days up to origin-28, so
    it reads nothing from the last 28 training days.
  - Error scale of `ma28`: plain MA28 as of origin-28.
  - The hybrid is not run. It cannot pass or fail and would need an extra fit of the old
    model per window. The report says so.
  - `direct_planned` gets one fit per window (main only) and forecast metrics only.
  - Weekday bias is computed per weekday from the scored cells of that weekday in each
    window, as sum of (forecast - actual) over sum of actual.
  - Segment tables use the segment labels computed from the last 365 training days of each
    window. A segment absent from a window counts as 0 cells there.
  - Sample-size check: `--measure-one-window` trains window 1 for `direct_past` (main and
    origin-28 fits) and reports seconds and peak memory against 15 minutes and 5 GB. It
    writes no report and no forecast file. It is run in a fresh process.