# StockPilot

AI-powered inventory management and demand intelligence platform. Work in progress.

## Status
- Phase 0: repo, Docker Compose, CI.
- Phase 1: multi-tenant auth. Argon2 passwords, short-lived JWT, rotating refresh tokens with
  replay detection, PostgreSQL row-level security with a dedicated non-bypass app role,
  append-only audit log, RBAC, rate limiting, React login shell.
- Inventory core (migrations 0002 to 0004): catalog, locations and an append-only stock
  ledger that can never go negative. Sales orders with confirm and cancel; a cancel posts
  compensating ledger entries.
- Phase 3.3: purchase orders (drafts, place and cancel, receiving with idempotent
  submission and traceable stock).
- Phase 3.4: low-stock alerts per tenant (open, refresh, resolve, staff acknowledge) and a
  Celery beat schedule that scans every 15 minutes.
- Frontend: login shell, alerts tab, purchase orders tab, a receive-goods dialog, a Reorder tab, a Suppliers tab and a supplier
  picker on products, with Vitest tests.
- Phase 4, forecasting research (`ml/`, `experiments/`): backtests on the M5 dataset. The
  hybrid and direct learned models did not beat the moving-average baseline under
  pre-written protocols (decisions 0007 and 0009).
- Forecasting in the backend (`backend/app/forecasting/`): MA28 (decision 0010) and a daily
  demand series built from the stock ledger. `GET /forecast` returns it per product.
- Reorder suggestions (decision 0011): suppliers have an optional lead time, and the read-only
  `GET /reorder-suggestions` combines forecast, stock, open purchase orders and lead time. Shown
  in the Reorder tab. In a simulation on M5 data (decision 0013)
  the weekly rule failed two of its four pass marks. A follow-up simulation of twice-weekly ordering (decision 0014) PASSED; the app still orders weekly. Not tested on real shop outcomes. Low-stock alerts
  still use a fixed reorder point. A second warning (decision 0012) flags products that may run
  out before a new order could arrive. It needs the worker and scheduler running.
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

    docker compose exec api ruff check .
    docker compose exec api mypy app
    docker compose run --rm test

## Design decisions
See `docs/decisions/`.
