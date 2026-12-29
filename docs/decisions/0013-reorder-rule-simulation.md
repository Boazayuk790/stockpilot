# 0013: Simulation protocol for the reorder rule and the run-out warning

Status: accepted. After acceptance no rule, number or pass mark
changes; a change is an amendment with a reason, made before any result is seen.

## Question
Do the weekly rule (0011, amendment 2) and the run-out warning (0012) lose less demand, and at
what cost in stock and orders?

## Data
- M5 sales_train_validation, days d_710 to d_1073 (52 weeks). d_682 to d_709 give the first
  forecast. The holdout d_1914 to d_1941 is not loaded.
- Before the run, search the repository for earlier scoring on these days and report it.
- Series: every item-store with at least one sale in d_682 to d_709.
- Demand: recorded sales. Off-sale days have no demand.

## Simulation
- Each day: deliveries arrive, checks and orders happen using data up to the day before, then
  demand is served. Unmet demand is lost. Stock is in whole units.
- F is MA28 recalculated from the SIMULATED sales, with the counted-day rule of 0010.
  Off-sale days are not counted.
- Lead time 7 days. Every rule starts with ceil(F0 * 17) units and nothing on order, where F0
  is F on the first day. The first 4 weeks are warm-up and are not measured.

## Rules (P = on hand + incoming)
- A, original: weekly; when P <= F * 7, order ceil(F * 14 - P).
- B, current: weekly; T = ceil(F * 17); when P < T, order T - P.
- C, B plus warning: as B; also on any day when F > 0 and P <= F * 7, order up to T. This
  assumes every warning is acted on the same day, so it is the best case for the warning.
- D, fixed point: weekly; when P <= ceil(F0 * 7), order ceil(F0 * 14). Never updated.
- E, daily, reported only: every day; T = ceil(F * 11); when P < T, order T - P.

## Measures, over all series
Lost demand share (lost units / demanded units), average end-of-day stock in units, orders
placed, and days with lost demand. Also reported by demand type and volume tier, and for lead
times of 3 and 14 days (with 17, 14, 11 and 7 adjusted by the same number of days).

## Pass marks (lead time 7 only)
Weekly rule B passes if all hold:
1. Lost demand share at least 25% lower than A.
2. Average stock at most 35% higher than A.
3. Lost demand share at most 5%.
4. Lost demand share lower than D.
The warning passes if C, compared with B, has at least 10% less lost demand and at most 5%
more average stock. The extra orders are reported.

## If something fails
The failure is reported. The buffer or a rule is not tuned on these days. Any change needs a
new record and different days.

## Limits
M5 is not this shop. Recorded sales understate demand where M5 itself ran out. Lead time is
fixed, deliveries are complete, and there are no pack sizes, budgets, spoilage or costs.
Totals in units are dominated by fast sellers. The pass marks are judgement, not business data.

## Amendment 1: readings fixed before the first run
These fill gaps and change no rule or pass mark. No simulation result has been seen.

- History days d_682 to d_709 count when on sale.
- A simulated day counts when it is on sale and there was stock before the delivery, a
  delivery or a sale.
- Rules A, B, C and E do not order when the forecast is 0 or missing, as in decision 0011.
- Checks are on simulation days 1, 8, 15 and so on. An order placed on day t arrives on t + L.
- For lead time L: A triggers at F * L and fills to F * (L + 7); B fills to F * (L + 10);
  C warns at F * L; D triggers at ceil(F0 * L) and orders ceil(F0 * (L + 7)); E fills to
  F * (L + 4); every rule starts with ceil(F0 * (L + 10)).
- Product groups come from d_345 to d_709. Orders are those placed on measured days.
- Earlier use of d_710 to d_1073: a repository search found no mention, and the earlier
  scoring windows start at d_1074. These days were training history for earlier models.

## Result (single run at commit 0144988, report experiments/reorder_sim_0013.md)
Simulated, lead time 7. The weekly rule B FAILED: it lost 10.74% of demand (mark 5%) and held
56% more stock than A (mark 35%). It passed the other two marks (A lost 33.36%, D 29.47%).
The warning passed: 19% less lost demand than B for 2% more stock and 8% more orders, assuming
it is acted on the same day.

B stays in the app because it lost less than A and D; this is not a pass. The buffer is not
tuned on these days. A new rule needs a new record and different days.
