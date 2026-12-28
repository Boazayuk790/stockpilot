# 0012: Run-out warning between weekly checks

Status: accepted

## Context
Orders are placed at a weekly check (decision 0011, amendment 2). A sales rush between checks
can leave too little stock before the next one. The existing scan only compares stock with the
fixed `reorder_point`.

## Decision
- A second kind of alert, `run_out_risk`, beside `low_stock`. A product can have one active
  alert of each kind.
- With `F` the MA28 forecast, `L` the supplier lead time and `P` = on hand + incoming, the
  warning applies when `F > 0` and `P <= F * L` (the difference rounded to 9 decimals).
- It needs an active product, an active supplier with a lead time and a forecast. Otherwise
  there is no warning.
- It is checked in the existing scan, every 15 minutes, using the current UTC date. It runs in
  its own transaction, so its failure cannot block low-stock alerts.
- It opens, refreshes and resolves like a low-stock alert. It resolves when the condition no
  longer holds, including when an input disappears. Staff can acknowledge it, and an
  acknowledged warning is not opened again while the condition lasts.
- The alert stores on hand, incoming, forecast and lead time. `reorder_point` is empty for
  this kind.
- It appears in the Alerts tab. No email or phone message.

## Consequences
- A late delivery is NOT detected: an open order counts as incoming however old it is, and can
  hide a real shortage. Stale orders must be closed.
- MA28 reacts slowly to a rush. The warning reacts through the falling stock.
- It runs only while the worker and scheduler are running.
- Downgrading the migration deletes the run-out alerts.
- The benefit is not evaluated. The simulation (planned as 0013) has to test it.
