# 0011: Reorder suggestion from the forecast, stock, incoming orders and supplier lead time

Status: accepted

## Context
Decision 0010 made MA28 the product forecaster and exposed it as `GET /forecast`. Nothing
uses it yet: alerts still compare stock with a fixed `reorder_point`. Migration 0006 added an
optional `lead_time_days` (0 to 365) to suppliers. This record defines a read-only reorder
suggestion that combines the forecast, stock, stock already on order and the lead time. It
changes no data and does not change alerts.

## Decision
For every active product, with `F` the MA28 daily forecast, `L` the lead time of the
product's supplier and `R = 7` days (a fixed review period, a constant in the code):

- Stock `S`: the sum of the ledger over all locations, as in `/stock/levels`.
- Incoming `I`: the unreceived quantity (`quantity - received_quantity`) of every line on
  purchase orders whose status is `ordered` or `partially_received`. Drafts, cancelled and
  fully received orders count for nothing. It is added for the product on any order, whichever
  supplier that order is with.
- Position `P = S + I`. Days of cover `C = P / F`.
- A suggestion is made when `C <= L`. The suggested quantity is `ceil(F * (L + R) - P)`.
  Because `P <= F * L` at that point, the quantity is always at least 1.
- Otherwise the product is `ok`.

When a suggestion cannot be made, the response says which input is missing, and nothing is
guessed. The first of these that applies is reported:

1. `no_supplier`: the product has no supplier, or its supplier is inactive.
2. `no_lead_time`: the supplier has no `lead_time_days`.
3. `no_forecast`: MA28 gives no forecast (no day counts).
4. `no_demand`: the forecast is 0, so cover is undefined and nothing is suggested.

Each item reports the figures behind the result: `on_hand`, `incoming`, `daily_forecast`,
`counted_days`, `lead_time_days`, `days_of_cover`, a status (`reorder`, `ok` or
`no_suggestion`), the reason and the suggested quantity. The endpoint is read-only, open to any
signed-in member of the tenant, paged and ordered like `/forecast`, and takes its date from
the same server-side dependency. Its exact field names are fixed when it is built, and any
change goes in an amendment.

## Worked cases (these become tests)
- F = 2, S = 10, I = 0, L = 7: P = 10, C = 5, which is at most 7. Reorder, quantity
  ceil(2 * 14 - 10) = 18.
- Same, with I = 10: P = 20, C = 10. Ok.
- Same, with I = 4: P = 14, C = 7, exactly the lead time. Reorder, quantity 28 - 14 = 14.
- F = 1.5, S = 0, I = 0, L = 3: C = 0. Reorder, quantity ceil(1.5 * 10) = 15.
- F = 5/11, S = 0, I = 0, L = 7: quantity ceil(5/11 * 14) = ceil(6.36) = 7.
- F = 5/11, S = 63, I = 0, L = 7: C = 138.6. Ok.

## Consequences
- Option chosen for the quantity: cover the lead time plus a fixed 7-day review period. It
  uses only data that exists and every figure can be checked by hand. The review period is a
  code constant, not a setting. Making it a setting is a later, separate decision.
- There is no safety stock. A sound one needs an error estimate from this forecaster's own
  history, which StockPilot does not have yet.
- Known limits:
  - The forecast is one flat daily rate over the last 28 days. It has no trend, weekday
    pattern, event or price effect (the limits of decision 0010 apply in full).
  - Stockouts censor demand, so a product that keeps selling out is under-ordered.
  - `counted_days` is shown but nothing is withheld for low evidence. A suggestion built on 3
    counted days is shown like one built on 28, so the reader must look at the figure.
  - One fixed lead time per supplier. Delays and variation are ignored, and
    `expected_date` on orders is not used.
  - An order stuck in `ordered`, or a partially received order that is never completed, counts
    as incoming for as long as it stays open. A partially received order cannot be
    cancelled, so its remainder cannot be removed. Someone has to close such orders.
  - The supplier is the one linked to the product. An order placed with another supplier still
    counts as incoming, but the lead time used is the product's own supplier's.
  - No minimum order quantity, pack size, budget or storage limit is applied.
  - Alerts keep using the fixed `reorder_point`. The two can disagree.
- These suggestions have not been evaluated. Before saying they work, they need their own
  pre-written protocol, for example a simulation of stockouts and excess stock against the
  current reorder points on real StockPilot history. This record claims only that the
  arithmetic is correct and testable.

## Amendment: the endpoint as built

`GET /reorder-suggestions` takes `limit` (1 to 100, default 50) and `offset`. It returns
`as_of`, `window_days`, `review_days`, `items`, `total`, `limit` and `offset`. Each item has
`product_id`, `sku`, `name`, `on_hand`, `incoming`, `daily_forecast`, `counted_days`,
`lead_time_days`, `days_of_cover`, `status`, `reason` and `suggested_quantity`.

- `days_of_cover` is reported whenever the forecast is positive, also when there is no
  suggestion. `lead_time_days` is null when there is no active supplier.
- Differences are rounded to 9 decimals before they are compared or rounded up, so float
  noise cannot flip the boundary or add a unit.
- Stock and incoming sums are limited to the products on the page. Daily demand is still
  computed for every active product on each call, as in `/forecast`.

## Amendment 2: top up to a target, for weekly checks

The original rule orders only when cover has fallen to the lead time. With a weekly check, stock
can be just above that point at one check and far below it at the next, so the order comes too
late. This replaces the trigger and the suggested quantity. MA28, stock, incoming and the
reasons for no suggestion are unchanged.

- `R = 7` review days (the gap between checks) and `B = 3` buffer days. Both are constants.
- Target `T = ceil(F * (L + R + B))`, rounding `F * (L + R + B)` to 9 decimals first.
- Position `P = S + I`. When `P < T` the status is `reorder` and the quantity is `T - P`.
  Otherwise the status is `ok`.
- The response adds `buffer_days` and, per item, `target_stock` (null when there is no
  suggestion). `days_of_cover` is still reported.

Worked cases with `L = 7` unless stated (these replace the earlier ones as tests):

- F = 1: T = 17. P = 8 orders 9. P = 16 orders 1. P = 17 is ok.
- F = 2: T = 34. P = 10 orders 24. P = 20 orders 14. P = 34 is ok.
- F = 1.5, L = 3, P = 0: T = ceil(19.5) = 20, orders 20.
- F = 5/11: T = ceil(7.73) = 8. P = 0 orders 8. P = 63 is ok.

Consequences:

- The buffer is a judgement, not a calculated safety stock. It is not evaluated and may be too
  high or too low.
- More products are flagged, earlier, and more stock is held than before.
- The rule assumes a check every 7 days. A longer gap can still run out.
