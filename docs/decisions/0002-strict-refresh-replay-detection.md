# 0002: Strict refresh-token replay detection

Status: accepted

## Context
Refresh tokens rotate on every use. A reused token is either theft or a client double-submit.

## Decision
Rotation is one atomic `UPDATE ... WHERE used_at IS NULL ... RETURNING`. Any reuse revokes the
entire token family. There is no grace window.

## Consequences
- Exactly one of N concurrent refreshes wins (proven by a concurrency test).
- A legitimate double-submit, such as two tabs, logs that session out. The frontend avoids this
  with a single-flight refresh.
- A short grace window would reduce false positives but weaken theft detection.