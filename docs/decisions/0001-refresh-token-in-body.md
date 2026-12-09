# 0001: Refresh token travels in the JSON body

Status: accepted (revisit in the hardening phase)

## Context
The SPA needs a refresh token. Options: JSON body, or an HttpOnly cookie.

## Decision
JSON body. The SPA keeps tokens in module memory only, never localStorage or sessionStorage.

## Consequences
- No CSRF surface and no cookie or CORS-credentials configuration.
- JavaScript can read the token, so an XSS bug could steal it. Memory-only storage limits the
  window but does not remove the risk.
- A page reload signs the user out.
- Revisit: move to an HttpOnly, SameSite cookie with CSRF protection when hardening.