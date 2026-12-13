# 0004: Price inputs for demand forecasting

## Decision

Use planned prices (`planned`) and keep a `past_only` configuration to compare against.
The model evaluation must report both on the same windows and cells.

## Rules

- A missing price stays NaN. It is never zero and never filled from another week.
- `past_only` reads only price weeks finished 28 days before the target day.
- Train and score only on on-sale cells, so a missing target price cannot signal zero sales.

## Limits of M5 prices

- `sell_price` is a weekly average, not a price planned in advance. It can reflect
  discounts decided during the week, so `planned` results may be optimistic.
- A week's average can include days after a forecast origin, or in the final holdout.
- A price row's presence depends on the item being sold that week. The on-sale mask
  therefore carries a little later information when an origin falls inside a week.

## Requirement before production use

StockPilot must store planned selling prices with their effective dates, recorded before
the forecast is made, before `planned` is used in production. Until then only `past_only`
is valid. Whether the application already stores this has not been checked.
## Measured on the four rolling windows

- Series first priced in the week still running at the forecast origin: 0, 3, 0, 0.
- The 3 in window 2 cover at most 84 of 853,436 scored cells. The mask is unchanged.
  The effect on the scores is expected to be negligible but has not been measured.
