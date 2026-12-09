# 0003: Rate limiter fails open

Status: accepted

## Context
Login, register and refresh are rate limited with Redis counters. Redis can be unavailable.

## Decision
If Redis errors, the request proceeds and the failure is logged. Readiness reports Redis
separately.

## Consequences
- A Redis outage does not take authentication down.
- During an outage, brute-force protection is off. Password hashing cost and argon2 still apply.
- Known gaps: fixed windows allow bursts at window edges, limits are per IP only (no per-account
  limit), and behind a proxy the IP is the proxy's until trusted-proxy handling is added.