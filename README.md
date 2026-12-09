# StockPilot

AI-powered inventory management and demand intelligence platform. Work in progress.

## Status
- Phase 0: repo, Docker Compose, CI.
- Phase 1: multi-tenant auth. Argon2 passwords, short-lived JWT, rotating refresh tokens with
  replay detection, PostgreSQL row-level security with a dedicated non-bypass app role,
  append-only audit log, RBAC, rate limiting, React login shell.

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