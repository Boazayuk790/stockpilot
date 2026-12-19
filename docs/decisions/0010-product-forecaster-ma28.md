# 0010: MA28 is the product forecaster

Status: accepted

## Context
Decision 0007 (hybrid models) and decision 0009 (direct LightGBM model, protocol 0008) tested
learned forecasters against MA28 on earlier M5 windows. Neither passed its pre-written
protocol, and the holdout (d_1914 to d_1941) was never used. MA28 is the mean of the days that
count in the last 28 days, and no forecast when there are none. It needs no training pipeline.
StockPilot has no forecast yet: alerts use a fixed reorder point per product.

## Decision
MA28 is the forecaster of the product. It is implemented in `backend/app/forecasting/service.py`
in plain Python. The backend does not import the `ml` research package.

- `ma28(daily, window=28)` is a pure function. It takes the last 28 positions of a daily
  series where `None` marks a day that does not count. An excluded day still occupies its
  place in the window, so it never pulls an older day in. It returns the mean of the counted
  days, or None ("no forecast"), never 0. A counted day with no sales is a real 0. Negative
  or non-finite demand raises ValueError, because it can only come from a bug upstream.
- `daily_demand(session, tenant_id, today, window=28)` builds that series for every active
  product from the stock ledger, under the caller's tenant context. It covers the 28
  complete UTC days before `today`, oldest first. `today` is a parameter, so the function
  never reads the clock.

## Demand definition
- Demand for a product and UTC day is the units sold across all locations: the `sale`
  movements, minus the receipts that cancelled them.
- A cancel receipt (a `receipt` with `source_type = 'sales_order'`) is taken off on the day of
  the original sale of the same order, product and location, not on the day of the
  cancellation. A reversal of a sale from before the window changes nothing.
- Receipts, adjustments and transfers are never demand.
- A day does not count (None) when it is before the product's first movement, or when the
  stock at the start of the day was 0 or less, no stock was added that day and nothing sold,
  because a sale was impossible. Every other day counts.
- Products that are not active are left out. A product with no movement has a series of None.

## Consequences
- Alerts, reorder points and the API are unchanged. Nothing uses the forecast yet. Using it
  for reorder suggestions needs its own decision.
- The ledger is the only source, so there is no separate sales table to keep in step.
- Known limits:
  - Stockouts censor demand. A day that starts with stock and sells out counts at the units
    sold, not the demand that was lost.
  - Stock is summed across locations. A product with stock in one location counts as
    available everywhere.
  - Any positive movement (a receipt, a cancel receipt, a transfer in, a positive adjustment)
    counts as stock arriving, so such a day is not excluded.
  - Sales are dated at confirmation. Draft orders are not demand. Sales recorded without an
    order count as demand too.
  - StockPilot has no price or on-sale data, so the M5 on-sale rule is replaced by the stock
    rule above. This is a different rule from the one the experiments tested.
  - The evidence for MA28 comes from M5, which is not StockPilot's shop. MA28 has not been
    evaluated on StockPilot data.
  - MA28 shows weekday bias in the backtests. `ma28_adjusted` (weekday and bias factors) is a
    cheap candidate, but it needs its own pre-written protocol on StockPilot data, once there
    is enough history. This decision does not adopt it.
- The holdout (d_1914 to d_1941) stays reserved for one final check of one frozen candidate.

## Amendment: the forecast endpoint (2026-12-19)
`GET /forecast` exposes the forecast. It changes nothing above.
- Any signed-in member of the tenant can read it, like `/stock/levels`. It writes nothing.
- It returns a page of active products, ordered by SKU and then id, with `limit` (1 to 100)
  and `offset`. Each item has `product_id`, `sku`, `name`, `daily_forecast` and `counted_days`.
  The page carries `as_of` (the UTC date the window ends before) and `window_days` (28).
- `daily_forecast` is null when no day counts, never 0. `counted_days` is the number of days
  that counted, so a forecast built on 3 days is not read like one built on 28.
- The date comes from the server's UTC clock through a dependency, so tests can fix it.
- Known limit: the demand query covers every active product of the tenant, and the page is
  cut afterwards. That is fine for a small catalog. A catalog of tens of thousands of products
  needs the product filter pushed into the query, to be done once it is measured.
- Nothing else uses the forecast yet. Alerts still use the fixed reorder point.