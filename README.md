# StockPilot

Multi-tenant inventory management with demand forecasting and reorder suggestions.

## What it does
- Accounts with roles, tenant isolation by PostgreSQL row-level security, and an audit log.
- Catalog, locations and an append-only stock ledger that cannot go negative.
- Sales orders and purchase orders (API), with idempotent receiving.
- A daily demand forecast per product: a 28-day moving average (decision 0010).
- A weekly reorder list from forecast, stock, open orders and supplier lead time (0011).
- Low-stock alerts, and a warning when a product may run out before a new order could
  arrive (0012). Both need the worker and scheduler running.
- A React app: inventory, alerts, reorder, purchase orders, products, suppliers, locations, team.

## What testing showed
All reorder figures are simulated on the public M5 sales data. Nothing has been tested on
the outcomes of a real shop.

- Forecasting: two learned models did not beat the moving average under pre-written
  protocols (decisions 0007 and 0009).
- Weekly reorder rule, the one in the app: **failed** two of four pass marks (0013). It lost
  10.74% of demand (target 5%) and held 56% more stock than the first rule (limit 35%). It
  did lose much less than that rule (33.36%) and a fixed reorder point (29.47%).
- Run-out warning: passed, assuming it is acted on the same day (0013).
- Twice-weekly ordering did better than weekly on other days (0014): 7.48% lost demand
  against 9.83%, with 9% less stock and 68% more orders. It is still above the 5% target and
  is **not built** into the app.

Treat reorder suggestions as advice to check.

## Known limits
- The forecast has no weekday, season, price or event effects.
- An open purchase order counts as incoming however late it is. A partly received order
  cannot be cancelled.
- No pack sizes, minimum orders, budgets or spoilage.

## Run locally (PowerShell)

    Copy-Item .env.example .env        # then set real values
    docker compose up -d --build
    docker compose run --rm migrate
    curl.exe localhost:8000/health/ready

Frontend:

    cd frontend
    npm install
    npm run dev                        # http://localhost:5173

## Checks

    docker compose run --rm test                  # backend tests
    docker compose exec api ruff check .
    docker compose exec api mypy app
    cd frontend; npm run lint; npm test; npm run build

## Design decisions
See `docs/decisions/`. Simulation and model reports are in `experiments/`.
